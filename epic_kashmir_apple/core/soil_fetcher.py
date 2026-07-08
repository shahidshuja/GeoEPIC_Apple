"""
soil_fetcher.py
----------------
Per-point soil property fetching for EPIC0810's .SOL file, mirroring how
weather_fetcher.py fetches ERA5 per point instead of reusing one location's
weather everywhere.

WHY THIS EXISTS:
The engine's .SOL file was previously copied byte-for-byte into every grid
point's run folder, unchanged - meaning every single simulated point across
an entire polygon used the exact same soil profile regardless of location.
This module fetches (or samples from user rasters) REAL per-point soil
properties, so spatial variation in yield can actually come from soil, not
just from elevation (temperature lapse rate) and weather-cell boundaries.

NOTE ON RESOLUTION: unlike weather (a daily time series is required), soil
only needs ONE spatial snapshot - EPIC's own internal nutrient/organic-
carbon cycling handles how soil changes during the simulation. This module
fetches a single profile per point, not a time series.

TWO SOURCES (selectable per project, ISRIC is default):

1. ISRIC SoilGrids - global 250m product, provides 6 standard depth
   intervals (0-5, 5-15, 15-30, 30-60, 60-100, 100-200 cm) for: bdod
   (bulk density), phh2o, soc (organic carbon), sand, silt, clay, cec,
   cfvo (coarse fragments), nitrogen.

   TWO WAYS TO FETCH FROM ISRIC:
   (a) Per-point REST "query" endpoint (rest.isric.org) - simple, but
       does a live server-side computation for EVERY point requested,
       which is slow (can take 30-90+ seconds per point) and unreliable
       for anything beyond a handful of points. Kept as fetch_isric()
       for small tests / single-point use via run_epic_test.py.
   (b) Bulk WCS (Web Coverage Service) download - downloads ONE clipped
       GeoTIFF per property/depth covering the ENTIRE polygon/area of
       interest in a single request, then samples every grid point
       LOCALLY from that file - exactly like the user-raster path below.
       This is the recommended approach for real multi-point runs: it
       turns "N requests for N points" into "~48 requests total for the
       whole project, done once" (9 properties x 6 depths, though clay
       is derived not fetched = 8 real fetches x 6 depths = 48). See
       download_isric_area() / fetch_isric_bulk().

2. User-supplied rasters - one GeoTIFF per property (pH, OC, EC, BD, N, P,
   K, Texture), each pixel holding that property's value directly. These
   are typically SINGLE-LAYER (no depth resolution) - sampled once per
   point and applied to all output soil layers, unlike ISRIC's 6 depths.
   Texture is expected to be a classified USDA texture code (1-12), which
   is converted to representative sand/silt/clay % via TEXTURE_CLASS_LOOKUP
   below - if your texture raster is something else (e.g. already sand/silt
   percentages as separate bands), this mapping needs adjusting.

HYBRID OVERRIDE STRATEGY (see epic_utils.write_sol):
Only the soil properties we actually have real per-point data for are
overridden; everything else is kept at the engine's original calibrated
template values rather than fabricated. When texture (sand/silt/clay)
changes, wilting point (U) and field capacity (FC) are re-estimated via a
simplified Saxton-Rawls-style pedotransfer function, since leaving the
template's original U/FC unchanged would silently mismatch a new texture
(e.g. sandy soil with clay-soil water-holding values) - this is a
reasonable approximation, not a substitute for site-specific measurements
if you have them.
"""

import os
import requests

ISRIC_BASE = "https://rest.isric.org/soilgrids/v2.0/properties/query"
ISRIC_WCS_BASE = "https://maps.isric.org/mapserv"

# ISRIC's 6 standard depth intervals, as (top_cm, bottom_cm) -> label
ISRIC_DEPTHS = [
    (0, 5, "0-5cm"), (5, 15, "5-15cm"), (15, 30, "15-30cm"),
    (30, 60, "30-60cm"), (60, 100, "60-100cm"), (100, 200, "100-200cm"),
]

# ISRIC property name -> (unit conversion factor to .SOL's expected unit, .SOL variable)
# ISRIC returns most properties as integers scaled by a conversion factor
# (documented per-property in their API); values below convert ISRIC's
# native units to what EPIC0810's .SOL file expects.
ISRIC_PROPERTY_MAP = {
    # ISRIC name: (scale_to_real_units, target .SOL variable, target unit)
    "bdod":     (0.01,  "BD",   "T/m3 (ISRIC cg/cm3 /100)"),
    "phh2o":    (0.1,   "PH",   "pH (ISRIC pH*10 /10)"),
    "soc":      (0.01,  "WOC",  "%  (ISRIC dg/kg: raw*0.1=g/kg, /10 for % = raw*0.01)"),
    "sand":     (0.1,   "SAN",  "%  (ISRIC g/kg /10)"),
    "silt":     (0.1,   "SIL",  "%  (ISRIC g/kg /10)"),
    "clay":     (0.1,   "CLAY", "%  (ISRIC g/kg /10, derived only)"),
    "cec":      (0.1,   "CEC",  "cmol/kg (ISRIC mmol/kg /10)"),
    "cfvo":     (0.1,   "ROK",  "%  (ISRIC cm3/dm3 /10)"),
    "nitrogen": (10.0,  "WN",   "g/T  (ISRIC cg/kg: raw*0.01=g/kg, *1000 for g/T = raw*10)"),
}

# Standard USDA texture class codes -> representative (sand%, silt%, clay%)
# midpoints from the USDA texture triangle. Adjust here if your Texture
# raster uses a different class numbering/scheme.
TEXTURE_CLASS_LOOKUP = {
    1:  ("Sand",            86, 8,  6),
    2:  ("Loamy Sand",      81, 12, 7),
    3:  ("Sandy Loam",      62, 25, 13),
    4:  ("Loam",            41, 40, 19),
    5:  ("Silt Loam",       20, 65, 15),
    6:  ("Silt",             8, 86, 6),
    7:  ("Sandy Clay Loam", 60, 13, 27),
    8:  ("Clay Loam",       33, 33, 34),
    9:  ("Silty Clay Loam", 10, 56, 34),
    10: ("Sandy Clay",      52, 6,  42),
    11: ("Silty Clay",       6, 47, 47),
    12: ("Clay",            22, 20, 58),
}


class SoilFetcher:
    """
    Fetches soil properties per point from ISRIC (default) or user-supplied
    rasters. Mirrors WeatherFetcher's caching pattern to avoid redundant
    ISRIC API calls for points that round to the same location.
    """

    def __init__(self, log_callback=None):
        self._cache = {}   # (lat_r, lon_r) -> profile dict
        self._log = log_callback or (lambda msg: None)
        self._n_failed = 0
        self._n_success = 0
        self._consecutive_failures = 0
        self._isric_disabled = False
        # After this many CONSECUTIVE failures, stop trying ISRIC entirely
        # for the rest of the run - a broken network path (firewall/proxy
        # blocking rest.isric.org) would otherwise silently burn up to
        # ~180s PER REMAINING POINT with nothing to show for it, which is
        # exactly what looks like the plugin being "stuck".
        self.MAX_CONSECUTIVE_FAILURES = 3

    def fetch_summary(self):
        """Call after a run to report how many points got real ISRIC data
        vs. fell back to the engine's template soil (e.g. due to timeouts)."""
        total = self._n_success + self._n_failed
        if total == 0:
            return None
        msg = (
            f"ISRIC soil: {self._n_success}/{total} point(s) got real "
            f"per-point data; {self._n_failed} fell back to template soil"
        )
        if self._isric_disabled:
            msg += (
                " (ISRIC was disabled part-way through this run after "
                f"{self.MAX_CONSECUTIVE_FAILURES} consecutive failures - "
                "check network access to rest.isric.org before your next run)"
            )
        elif self._n_success == 0 and self._n_failed > 0:
            msg += " (all failed - check network/firewall access to rest.isric.org)"
        return msg

    # ── ISRIC fetch ──────────────────────────────────────────────────────

    def fetch_isric(self, lat, lon):
        """
        Query ISRIC SoilGrids for one point, all 6 standard depths.
        Returns {depth_label: {SOL_var: value, ...}, ...} or None on failure.
        Cached per rounded (0.001 deg, ~100m) coordinate.

        ISRIC's query endpoint is known to be slow (it computes weighted
        means across depth intervals server-side for every property/depth
        requested in one call) - a 30s timeout was too aggressive and
        caused frequent read-timeouts even on valid requests. This now
        uses a longer timeout with one retry before giving up and falling
        back to the engine's template soil for that point.
        """
        key = (round(lat, 3), round(lon, 3))
        if key in self._cache:
            return self._cache[key]

        if self._isric_disabled:
            return None

        properties = list(ISRIC_PROPERTY_MAP.keys())
        params = {
            "lon": lon, "lat": lat,
            "property": properties,
            "depth": [d[2] for d in ISRIC_DEPTHS],
            "value": "mean",
        }

        self._log(f"  Fetching ISRIC soil for ({lat:.4f},{lon:.4f})...")
        data = None
        last_err = None
        for attempt in range(1, 3):  # 1 initial try + 1 retry
            try:
                resp = requests.get(ISRIC_BASE, params=params, timeout=90)
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as e:
                last_err = e
                if attempt == 1:
                    self._log(
                        f"  ISRIC slow/timed out for ({lat:.4f},{lon:.4f}), "
                        f"retrying once..."
                    )

        if data is None:
            self._log(
                f"  ISRIC fetch failed for ({lat:.4f},{lon:.4f}) after retry: "
                f"{last_err}. Falling back to engine template soil for this point."
            )
            self._n_failed += 1
            self._consecutive_failures += 1
            if self._consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
                self._isric_disabled = True
                self._log(
                    f"  *** ISRIC failed {self._consecutive_failures} times in a "
                    f"row - disabling ISRIC for the REST of this run and falling "
                    f"back to template soil for all remaining points, instead of "
                    f"waiting up to ~3 minutes per point with no result. This "
                    f"usually means rest.isric.org is unreachable from this "
                    f"network (firewall/proxy) rather than the API just being "
                    f"slow. Check network access to rest.isric.org, or switch "
                    f"Soil source to 'My own soil raster(s)' / 'Engine template "
                    f"only' if ISRIC isn't reachable from here. ***"
                )
            return None

        self._consecutive_failures = 0

        profile = {}
        try:
            for layer in data["properties"]["layers"]:
                prop_name = layer["name"]
                if prop_name not in ISRIC_PROPERTY_MAP:
                    continue
                scale, sol_var, _unit = ISRIC_PROPERTY_MAP[prop_name]
                for depth_entry in layer["depths"]:
                    depth_label = depth_entry["label"]
                    raw_val = depth_entry["values"].get("mean")
                    if raw_val is None:
                        continue
                    profile.setdefault(depth_label, {})[sol_var] = raw_val * scale
        except (KeyError, TypeError) as e:
            self._log(f"  ISRIC response parsing failed: {e}")
            self._n_failed += 1
            return None

        if not profile:
            self._log(f"  ISRIC returned no usable data for ({lat:.4f},{lon:.4f})")
            self._n_failed += 1
            return None

        self._n_success += 1
        self._cache[key] = profile
        return profile

    # ── ISRIC bulk WCS download (recommended for multi-point runs) ──────

    def download_isric_area(self, bbox, out_dir, properties=None, depths=None):
        """
        Download ONE clipped GeoTIFF per property/depth covering the given
        bounding box, via ISRIC's WCS GetCoverage endpoint - instead of one
        slow live-computed request PER POINT. This is the recommended path
        for any run with more than a couple of points.

        bbox: (lon_min, lat_min, lon_max, lat_max), in degrees. A buffer is
        added automatically so edge points aren't right at the raster
        boundary.

        Returns {(sol_var, depth_label): local_geotiff_path} for whichever
        downloads succeeded - missing entries mean that property/depth
        failed and should fall back to template values for the layers
        that depend on it.

        CONFIRMED via live testing: requesting a very small area (e.g. a
        single point + ~1km buffer) from ISRIC's WCS produces a sparse,
        mostly-zero pixel grid - ISRIC's native data is stored in a
        Homolosine projection, and reprojecting on-the-fly to WGS84 for a
        tiny request doesn't have enough native-grid samples to resample
        properly, so most output pixels fall in gaps and get filled with
        0 (with no NoData tag set, so this can't be caught by a simple
        nodata check - see the plausibility-range validation in
        _sample_point_validated() for the actual safety net). A ~0.05 deg
        (~5km) buffer was confirmed to avoid this for a single test point;
        real multi-point polygon requests are naturally larger than this
        already and are less likely to hit it, but the buffer here is
        sized generously regardless.
        """
        os.makedirs(out_dir, exist_ok=True)
        lon_min, lat_min, lon_max, lat_max = bbox
        buf = 0.05
        lon_min, lat_min = lon_min - buf, lat_min - buf
        lon_max, lat_max = lon_max + buf, lat_max + buf

        properties = properties or [
            p for p in ISRIC_PROPERTY_MAP if p != "clay"  # clay is derived, not fetched
        ]
        depths = depths or [d[2] for d in ISRIC_DEPTHS]

        results = {}
        for prop in properties:
            scale, sol_var, _unit = ISRIC_PROPERTY_MAP[prop]
            for depth_label in depths:
                out_path = os.path.join(out_dir, f"{prop}_{depth_label}.tif")
                if os.path.exists(out_path):
                    results[(sol_var, depth_label)] = out_path
                    continue

                coverage_id = f"{prop}_{depth_label}_mean"
                params = {
                    "map": f"/map/{prop}.map",
                    "SERVICE": "WCS",
                    "VERSION": "2.0.1",
                    "REQUEST": "GetCoverage",
                    "COVERAGEID": coverage_id,
                    "FORMAT": "image/tiff",
                    "SUBSET": [f"X({lon_min},{lon_max})", f"Y({lat_min},{lat_max})"],
                    "SUBSETTINGCRS": "http://www.opengis.net/def/crs/EPSG/0/4326",
                    "OUTPUTCRS": "http://www.opengis.net/def/crs/EPSG/0/4326",
                }
                try:
                    resp = requests.get(ISRIC_WCS_BASE, params=params, timeout=60)
                    resp.raise_for_status()
                    content_type = resp.headers.get("Content-Type", "")
                    if "tif" not in content_type.lower() and "octet-stream" not in content_type.lower():
                        self._log(
                            f"  ISRIC WCS unexpected response for {coverage_id} "
                            f"(Content-Type: {content_type}) - saving anyway for "
                            f"inspection: {out_path}.error.txt"
                        )
                        with open(out_path + ".error.txt", "wb") as f:
                            f.write(resp.content[:2000])
                        continue
                    with open(out_path, "wb") as f:
                        f.write(resp.content)
                    results[(sol_var, depth_label)] = out_path
                    self._log(f"  Downloaded {coverage_id} ({len(resp.content)/1024:.0f} KB)")
                except Exception as e:
                    self._log(f"  ISRIC WCS download failed for {coverage_id}: {e}")

        return results

    def fetch_isric_bulk(self, bbox, cache_dir):
        """
        Downloads (or reuses cached) ISRIC rasters covering the whole area
        once, returning a per-point sampling function. Use this instead of
        fetch_isric() for any multi-point run.
        """
        area_rasters = self.download_isric_area(bbox, cache_dir)
        if not area_rasters:
            return None
        self._area_rasters = area_rasters
        return area_rasters

    def sample_isric_bulk(self, lat, lon, layer_bottom_depths_m):
        """
        Sample per-point values from the previously bulk-downloaded ISRIC
        area rasters (call fetch_isric_bulk() once first), mapped onto the
        template's actual layer depths - same mapping logic as
        map_isric_to_layers(), just reading from local files instead of a
        live per-point API response.
        """
        if not getattr(self, "_area_rasters", None):
            return None

        isric_midpoints_cm = [((t + b) / 2.0, lbl) for t, b, lbl in ISRIC_DEPTHS]
        layer_tops_m = [0.0] + layer_bottom_depths_m[:-1]

        result = {}
        for top_m, bottom_m in zip(layer_tops_m, layer_bottom_depths_m):
            mid_cm = (top_m + bottom_m) / 2.0 * 100.0
            closest_label = min(isric_midpoints_cm, key=lambda x: abs(x[0] - mid_cm))[1]

            for (sol_var, depth_label), path in self._area_rasters.items():
                if depth_label != closest_label:
                    continue
                # Reverse-lookup the ISRIC property name (for plausibility
                # bounds) and scale factor from the .SOL variable name.
                isric_prop_name, scale = next(
                    ((p, s) for p, (s, sv, _u) in ISRIC_PROPERTY_MAP.items() if sv == sol_var),
                    (None, 1.0),
                )
                raw = self._sample_point_validated(path, lat, lon, isric_prop_name)
                if raw is None:
                    continue
                result.setdefault(sol_var, []).append(raw * scale)

        # Flatten single-value lists (one value per layer, in order)
        return {k: v for k, v in result.items() if v}

    # ── User raster sampling ─────────────────────────────────────────────

    def sample_user_rasters(self, lat, lon, raster_paths):
        """
        Sample user-supplied single-layer soil rasters at one point.
        raster_paths: dict like {"ph": "path/to/ph.tif", "oc": "...",
        "ec": "...", "bd": "...", "n": "...", "p": "...", "k": "...",
        "texture": "..."} - any subset is fine, missing keys are skipped.

        Returns a single-layer profile dict: {SOL_var: value, ...}
        (no depth resolution - the same values apply to every output
        layer, since these rasters are assumed to represent one
        representative depth, typically topsoil).
        """
        from osgeo import gdal

        result = {}
        texture_path = raster_paths.get("texture")
        if texture_path:
            san, sil, clay = self._sample_texture(lat, lon, texture_path)
            if san is not None:
                result["SAN"] = san
                result["SIL"] = sil
                result["CLAY"] = clay

        simple_map = {
            "ph": "PH", "oc": "WOC", "ec": "ECND", "bd": "BD",
            "n": "WN", "p": "PKRZ", "k": "EXCK",
        }
        for key, sol_var in simple_map.items():
            path = raster_paths.get(key)
            if not path or not os.path.exists(path):
                continue
            val = self._sample_point(path, lat, lon)
            if val is not None:
                result[sol_var] = val

        return result if result else None

    def _sample_texture(self, lat, lon, path):
        raw = self._sample_point(path, lat, lon)
        if raw is None:
            return None, None, None
        cls = int(round(raw))
        if cls not in TEXTURE_CLASS_LOOKUP:
            self._log(
                f"  WARNING: texture class {cls} not in lookup table "
                f"(expected 1-12) - skipping texture override at "
                f"({lat:.4f},{lon:.4f})"
            )
            return None, None, None
        name, san, sil, clay = TEXTURE_CLASS_LOOKUP[cls]
        return san, sil, clay

    # Plausible raw-value ranges per ISRIC property, BEFORE unit scaling -
    # used to reject clearly-invalid samples (e.g. a WCS-clipped tile
    # padding out-of-coverage edges with literal 0 without a proper NoData
    # tag in the file's metadata, which our nodata check then can't catch).
    # A bulk density or pH of exactly 0 is physically impossible and was
    # confirmed to hang/crash EPIC0810.exe rather than fail cleanly - this
    # is a safety net independent of why the raw sample came back invalid.
    PLAUSIBLE_RAW_RANGES = {
        "bdod":     (10, 250),     # -> BD 0.1-2.5 T/m3
        "phh2o":    (20, 100),     # -> PH 2.0-10.0
        "soc":      (1, 5000),     # -> WOC 0.01-50%
        "sand":     (1, 1000),     # -> SAN 0.1-100% (100% pure clay with
        "silt":     (1, 1000),     # -> SIL 0.1-100%  exactly 0% sand+silt
                                    #  is extremely rare - a raw 0 here is
                                    #  almost certainly the same nodata
                                    #  artifact confirmed via live testing,
                                    #  not real soil data)
        "clay":     (0, 1000),
        "cec":      (1, 1000),     # -> CEC 0.1-100 cmol/kg
        "cfvo":     (0, 800),      # -> ROK 0-80% - NOTE: 0% coarse
                                    #  fragments is common and legitimate in
                                    #  real soils, so this can't distinguish
                                    #  genuine 0 from the nodata artifact the
                                    #  way sand/silt/bdod/etc can. A rock-
                                    #  fragment override of exactly 0 should
                                    #  be treated with mild suspicion if
                                    #  other properties at the same point
                                    #  also failed validation.
        "nitrogen": (1, 5000),     # -> WN meaningfully nonzero
    }

    @staticmethod
    def _sample_point(raster_path, lat, lon):
        from osgeo import gdal
        ds = gdal.Open(raster_path)
        if ds is None:
            return None
        gt = ds.GetGeoTransform()
        col = int((lon - gt[0]) / gt[1])
        row = int((lat - gt[3]) / gt[5])
        band = ds.GetRasterBand(1)
        if col < 0 or row < 0 or col >= ds.RasterXSize or row >= ds.RasterYSize:
            return None
        arr = band.ReadAsArray(col, row, 1, 1)
        if arr is None:
            return None
        val = float(arr[0, 0])
        nodata = band.GetNoDataValue()
        if nodata is not None and val == nodata:
            return None
        return val

    def _sample_point_validated(self, raster_path, lat, lon, isric_prop_name):
        """
        Same as _sample_point, but additionally rejects values outside
        PLAUSIBLE_RAW_RANGES for the given ISRIC property - a defense
        against silently-unflagged NoData padding (e.g. WCS edge-clipping)
        returning a literal 0 or other impossible value that would
        otherwise get written straight into the .SOL file and crash/hang
        EPIC0810.exe.
        """
        val = self._sample_point(raster_path, lat, lon)
        if val is None:
            return None
        bounds = self.PLAUSIBLE_RAW_RANGES.get(isric_prop_name)
        if bounds and not (bounds[0] <= val <= bounds[1]):
            self._log(
                f"  WARNING: {isric_prop_name} sample at ({lat:.4f},{lon:.4f}) "
                f"= {val} is outside plausible range {bounds} - treating as "
                f"invalid/nodata rather than writing an impossible soil value."
            )
            return None
        return val

    # ── Map ISRIC's 6 fixed depths onto the template's actual layers ────

    @staticmethod
    def map_isric_to_layers(isric_profile, layer_bottom_depths_m):
        """
        ISRIC returns 6 fixed depth intervals; the engine's .SOL template
        may use a different number of layers with different boundaries
        (this project's template uses 3 layers at 0.23/0.80/1.50 m). This
        picks, for each template layer, whichever ISRIC depth interval's
        midpoint is closest to that layer's own midpoint.

        layer_bottom_depths_m: e.g. [0.23, 0.80, 1.50] (from the
        template's own Z row - read once per engine, not guessed).

        Returns {SOL_var: [layer1_val, layer2_val, ...]}.
        """
        isric_midpoints_cm = []
        for top, bottom, label in ISRIC_DEPTHS:
            isric_midpoints_cm.append(((top + bottom) / 2.0, label))

        layer_tops_m = [0.0] + layer_bottom_depths_m[:-1]
        result = {}
        for top_m, bottom_m in zip(layer_tops_m, layer_bottom_depths_m):
            mid_cm = (top_m + bottom_m) / 2.0 * 100.0
            closest_label = min(
                isric_midpoints_cm, key=lambda x: abs(x[0] - mid_cm)
            )[1]
            layer_data = isric_profile.get(closest_label, {})
            for sol_var, val in layer_data.items():
                result.setdefault(sol_var, []).append(val)

        return result

    # ── Pedotransfer estimate for wilting point / field capacity ────────

    @staticmethod
    def estimate_u_fc(sand_pct, clay_pct):
        """
        Simplified Saxton-Rawls (1986) estimate of wilting point (U) and
        field capacity (FC), used only when texture is being overridden -
        otherwise the template's original U/FC (calibrated for its
        original texture) would silently mismatch a new sand/silt/clay
        mix. This is an approximation for consistency, not a substitute
        for measured water-retention data if you have it.

        The full Saxton-Rawls regression also includes organic-matter
        interaction terms (S*OM, C*OM), which are dropped here since this
        function only receives sand/clay - not a bug-compensating
        substitution, just an honest simplification given the inputs
        available. An earlier version of this function mistakenly
        invented a clay-squared term in place of the missing OM terms,
        which has been removed.
        """
        s = sand_pct / 100.0
        c = clay_pct / 100.0
        wp = max(0.01, -0.024 * s + 0.487 * c + 0.068 * (s * c) + 0.031)
        fc = max(wp + 0.02, -0.251 * s + 0.195 * c + 0.452 * (s * c) + 0.299)
        return round(wp, 3), round(fc, 3)
