"""
spectral_downscaler.py
----------------------
Downscales EPIC 250/500m parameter rasters to ~10m using Sentinel-2 spectral
indices, with mass-conserving redistribution and per-pixel uncertainty maps.

Data sources (tried in order):
  1. GEE - if project ID provided
  2. Copernicus Data Space - free, no auth for basic access
  3. Synthetic index proxy - for testing/demonstration only

Downscaling methods:
  Option A: index-weighted redistribution, renormalized so the AREA-WEIGHTED
            MEAN of every fine pixel inside a coarse cell exactly reproduces
            the coarse cell's original value (mass/quantity conservation).
  Option B: linear regression against the chosen index, bias-corrected
            GLOBALLY and then residual-corrected PER CELL so each coarse
            cell's fine-pixel mean also exactly matches the coarse value.

Both methods write a companion "_uncertainty.tif" raster alongside the
value raster, quantifying confidence at each 10m pixel.

Spectral index per parameter (issue: not everything correlates with NDVI):
  yield, biomass                          -> NDVI  (canopy vigour proxy)
  nitrogen-related (n_in_yield, stress_n)  -> NDRE  (red-edge, N-sensitive)
  water-related (avail_water, runoff,
    water_use_eff, stress_water)          -> NDWI/NDMI (canopy/soil moisture)
  erosion, phosphorus, aeration/temp
    stress (sparser-canopy / soil signal) -> SAVI  (soil-adjusted, reduces
                                                     background soil noise)
  See SPECTRAL_INDEX_LOOKUP below; can be overridden via params["index_mode"].
"""

import os
import numpy as np
import requests
from qgis.PyQt.QtCore import QObject, pyqtSignal


# Keyword -> spectral index, based on literature associations between
# vegetation/soil indices and the physical process each EPIC output
# represents. This is a best-effort mapping, not a substitute for a
# site-specific validation against ground truth.
SPECTRAL_INDEX_LOOKUP = [
    (("yield", "biomass"),                                   "NDVI"),
    (("nitrogen", "n_in_yield", "stress_nitrogen", "n_stress"), "NDRE"),
    (("water", "runoff", "avail_water", "wue", "water_use"),  "NDWI"),
    (("phosphorus", "erosion", "aeration", "temp"),           "SAVI"),
]
DEFAULT_INDEX = "NDVI"


def pick_index_for_param(param_name, index_mode="auto"):
    if index_mode and index_mode != "auto":
        return index_mode.upper()
    name = param_name.lower()
    for keywords, index in SPECTRAL_INDEX_LOOKUP:
        if any(k in name for k in keywords):
            return index
    return DEFAULT_INDEX


class SpectralDownscaler(QObject):

    log_msg  = pyqtSignal(str)
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(dict)   # {param_name: {method: {"value":p,"uncertainty":p}}}

    def __init__(self, params):
        super().__init__()
        self.params     = params
        self._cancelled = False
        self._index_cache = {}   # (bbox, date_start, date_end) -> {index_name: (arr,gt)}

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            self._run_inner()
        except Exception as e:
            import traceback
            self.log_msg.emit(f"FATAL ERROR: {e}")
            self.log_msg.emit(traceback.format_exc())
            self.finished.emit({})

    def _run_inner(self):
        p = self.params

        raster_paths = p.get("yield_raster_paths")
        if not raster_paths:
            single = p.get("yield_raster_path")
            raster_paths = [single] if single else []
        if not raster_paths:
            self.log_msg.emit("ERROR: no input raster(s) provided")
            self.finished.emit({})
            return

        out_dir     = p["out_dir"]
        os.makedirs(out_dir, exist_ok=True)
        gee_project = p.get("gee_project", "").strip()
        date_start  = p.get("date_start", "2023-06-01")
        date_end    = p.get("date_end",   "2023-09-30")
        cloud_pct   = float(p.get("cloud_pct", 20))
        methods     = p.get("methods", ["A"])
        index_mode  = p.get("index_mode", "auto")

        self.log_msg.emit(
            f"Hi-Res downscaling started for {len(raster_paths)} raster(s)"
        )

        all_outputs = {}
        n_rasters = len(raster_paths)

        for i, raster_path in enumerate(raster_paths):
            if self._cancelled:
                break

            param_name = self._param_name_from_path(raster_path)
            base_pct   = int(i / n_rasters * 100)
            self.progress.emit(base_pct, f"[{param_name}] Loading raster...")

            result = self._load_raster(raster_path)
            if result is None:
                self.log_msg.emit(f"ERROR: Could not load {raster_path}")
                continue

            coarse_arr, gt, proj, nodata = result
            rows, cols = coarse_arr.shape

            if rows <= 1 and cols <= 1:
                self.log_msg.emit(
                    f"WARNING: [{param_name}] raster is only {cols}x{rows} "
                    f"pixel(s) - this almost never matches a real multi-point "
                    f"grid simulation and usually means a stale/leftover file "
                    f"from an older run is sitting in the output folder. "
                    f"Processing it anyway, but double-check "
                    f"'{os.path.basename(raster_path)}' is the file you meant "
                    f"to select."
                )

            lon_min = gt[0]
            lat_max = gt[3]
            lon_max = lon_min + cols * gt[1]
            lat_min = lat_max + rows * gt[5]
            bbox    = (lon_min, lat_min, lon_max, lat_max)

            valid = coarse_arr[~np.isnan(coarse_arr) & (coarse_arr != 0)]
            mean_val = float(np.mean(valid)) if len(valid) > 0 else 0
            self.log_msg.emit(
                f"[{param_name}] {cols}x{rows} px, mean={mean_val:.3f}"
            )

            index_name = pick_index_for_param(param_name, index_mode)
            self.log_msg.emit(f"[{param_name}] Using spectral index: {index_name}")

            self.progress.emit(base_pct + 5, f"[{param_name}] Fetching {index_name}...")
            index_arr, index_gt = self._fetch_index(
                bbox, date_start, date_end, cloud_pct,
                gee_project, out_dir, index_name
            )
            if index_arr is None:
                self.log_msg.emit(f"ERROR: could not fetch {index_name} for {param_name}")
                continue

            if self._cancelled:
                break

            param_outputs = {}
            if "A" in methods:
                self.progress.emit(base_pct + 10, f"[{param_name}] Option A...")
                val_path, unc_path, prod_path = self._option_a(
                    coarse_arr, index_arr, index_gt, out_dir, param_name
                )
                if val_path:
                    param_outputs["A"] = {
                        "value": val_path, "uncertainty": unc_path,
                        "production": prod_path,
                    }
                    self.log_msg.emit(
                        f"[{param_name}] Written Option A + uncertainty + production (kg)"
                    )

            if "B" in methods and not self._cancelled:
                self.progress.emit(base_pct + 15, f"[{param_name}] Option B...")
                val_path, unc_path, prod_path = self._option_b(
                    coarse_arr, index_arr, index_gt, out_dir, param_name
                )
                if val_path:
                    param_outputs["B"] = {
                        "value": val_path, "uncertainty": unc_path,
                        "production": prod_path,
                    }
                    self.log_msg.emit(
                        f"[{param_name}] Written Option B + uncertainty + production (kg)"
                    )

            if param_outputs:
                if param_name in all_outputs:
                    self.log_msg.emit(
                        f"WARNING: '{param_name}' already processed from a "
                        f"different input file - this result OVERWRITES the "
                        f"earlier one. Rename one of the input rasters if "
                        f"you need both kept."
                    )
                all_outputs[param_name] = param_outputs

        self.progress.emit(100, f"Done — {len(all_outputs)} parameter(s) processed")
        self.finished.emit(all_outputs)

    @staticmethod
    def _param_name_from_path(path):
        """
        Use the full filename stem as the parameter key, with NO year-suffix
        stripping. An earlier version stripped trailing "_2016-2020" /
        "_2017" tags to make output names look cleaner, but that caused
        different input files (e.g. "biomass_mean_2016-2020.tif" and an
        older leftover "biomass_mean.tif") to collapse onto the same key -
        the second one silently overwrote the first's result in the
        outputs dict, discarding it with no error. Keeping the full stem
        guarantees every distinct input file gets its own distinct output,
        even if two files happen to share a common prefix.
        """
        return os.path.splitext(os.path.basename(path))[0]

    # ── Spectral index fetch orchestrator ───────────────────────────────────

    def _fetch_index(self, bbox, date_start, date_end, cloud_pct,
                      gee_project, out_dir, index_name):
        cache_key = (bbox, date_start, date_end, gee_project)
        cached = self._index_cache.get(cache_key, {})
        if index_name in cached:
            return cached[index_name]

        lon_min, lat_min, lon_max, lat_max = bbox
        # Longitude degrees span LESS ground distance than latitude degrees
        # at any latitude away from the equator (a degree of longitude is
        # ~111km * cos(latitude), not a flat 111km) - using the same
        # 111000 constant for both was distorting the aspect ratio,
        # especially at higher latitudes like Kashmir (~33-34N, where
        # cos(lat) ~0.83, a ~17% error in the width calculation alone).
        import math
        mean_lat = (lat_min + lat_max) / 2.0
        m_per_deg_lon = 111320.0 * math.cos(math.radians(mean_lat))
        m_per_deg_lat = 110540.0  # ~constant, varies <1% globally

        width  = max(128, min(2048, int((lon_max - lon_min) * m_per_deg_lon / 10)))
        height = max(128, min(2048, int((lat_max - lat_min) * m_per_deg_lat / 10)))
        out_gt = (
            lon_min, (lon_max - lon_min) / width, 0,
            lat_max, 0, -(lat_max - lat_min) / height
        )

        arr = None
        real_gt = None
        if gee_project:
            self.log_msg.emit(f"  Trying GEE for {index_name} (project: {gee_project})...")
            gee_result = self._fetch_gee_index(
                bbox, date_start, date_end, cloud_pct,
                gee_project, out_dir, index_name
            )
            if gee_result is not None:
                arr, real_gt = gee_result

        if arr is None:
            self.log_msg.emit(f"  Trying Copernicus Data Space for {index_name}...")
            arr = self._fetch_copernicus_index(
                bbox, date_start, date_end, cloud_pct, out_dir, index_name
            )

        if arr is None:
            self.log_msg.emit(
                f"  Both sources failed for {index_name}. Using synthetic proxy "
                "for demonstration only - not for production use."
            )
            arr = self._synthetic_index(height, width, index_name)

        # Use the REAL geotransform from the downloaded file when we have
        # one (GEE path) - our own hand-estimated out_gt (based on an
        # approximate pixel-count formula) does not necessarily match
        # exactly how many pixels GEE actually returned for the requested
        # region+scale, and pairing a real array with a mismatched
        # geotransform was confirmed (via comparing actual layer extents in
        # QGIS) to distort the output's aspect ratio - width overshooting
        # while height fell short, anchored at the same top-left corner.
        final_gt = real_gt if real_gt is not None else out_gt

        self.log_msg.emit(
            f"  {index_name}: {arr.shape[1]}x{arr.shape[0]}px, "
            f"mean={np.nanmean(arr[arr > -1]):.3f}"
        )
        cached[index_name] = (arr, final_gt)
        self._index_cache[cache_key] = cached
        return arr, final_gt

    # ── GEE fetch ────────────────────────────────────────────────────────────

    _GEE_INDEX_FORMULAS = {
        "NDVI": ("B8",  "B4"),
        "NDRE": ("B8",  "B5"),
        "NDWI": ("B3",  "B8"),
        "SAVI": None,
    }

    def _fetch_gee_index(self, bbox, date_start, date_end, cloud_pct,
                          project, out_dir, index_name):
        try:
            import ee
            ee.Initialize(project=project)

            lon_min, lat_min, lon_max, lat_max = bbox
            aoi = ee.Geometry.Rectangle([lon_min, lat_min, lon_max, lat_max])

            s2 = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
                  .filterBounds(aoi)
                  .filterDate(date_start, date_end)
                  .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", cloud_pct)))

            count = s2.size().getInfo()
            if count == 0:
                self.log_msg.emit(
                    "  GEE: no scenes found. Try wider date range or higher cloud %."
                )
                return None
            self.log_msg.emit(f"  GEE: {count} scene(s) found")

            composite = s2.median()

            if index_name == "SAVI":
                L = 0.5
                nir = composite.select("B8")
                red = composite.select("B4")
                band = (nir.subtract(red)
                        .multiply(1 + L)
                        .divide(nir.add(red).add(L))
                        .rename(index_name))
            else:
                b_a, b_b = self._GEE_INDEX_FORMULAS.get(index_name, ("B8", "B4"))
                band = composite.normalizedDifference([b_a, b_b]).rename(index_name)

            url = band.getDownloadURL({
                "region": aoi, "scale": 10,
                "format": "GEO_TIFF", "crs": "EPSG:4326",
            })
            resp = requests.get(url, timeout=300)
            resp.raise_for_status()

            tif_path = os.path.join(out_dir, f"_{index_name.lower()}_gee.tif")
            with open(tif_path, "wb") as f:
                f.write(resp.content)

            data = self._load_raster(tif_path)
            return data[:2] if data else None

        except ImportError:
            self.log_msg.emit("  earthengine-api not installed")
            return None
        except Exception as e:
            self.log_msg.emit(f"  GEE error: {e}")
            return None

    # ── Copernicus fetch ─────────────────────────────────────────────────────

    def _fetch_copernicus_index(self, bbox, date_start, date_end, cloud_pct,
                                 out_dir, index_name):
        lon_min, lat_min, lon_max, lat_max = bbox
        try:
            stac_url = "https://catalogue.dataspace.copernicus.eu/stac/v1/search"
            payload  = {
                "collections": ["SENTINEL-2"],
                "bbox":        [lon_min, lat_min, lon_max, lat_max],
                "datetime":    f"{date_start}T00:00:00Z/{date_end}T23:59:59Z",
                "query":       {"eo:cloud_cover": {"lte": cloud_pct}},
                "limit":       5,
            }
            resp = requests.post(stac_url, json=payload, timeout=30)
            resp.raise_for_status()
            features = resp.json().get("features", [])

            if not features:
                self.log_msg.emit("  Copernicus: no scenes found")
                return None

            scene_id = features[0].get("id", "unknown")
            self.log_msg.emit(
                f"  Copernicus: {len(features)} scene(s) found. "
                f"Latest: {scene_id[:50]}"
            )
            self.log_msg.emit(
                "  Full band download requires a Copernicus account token "
                "(Process API) - not configured, falling back."
            )
            return None
        except Exception as e:
            self.log_msg.emit(f"  Copernicus error: {e}")
            return None

    # ── Synthetic proxy ──────────────────────────────────────────────────────

    def _synthetic_index(self, height, width, index_name):
        from scipy.ndimage import gaussian_filter
        np.random.seed(hash(index_name) % (2**31))
        lo, hi = {
            "NDVI": (0.3, 0.8), "NDRE": (0.1, 0.5),
            "NDWI": (-0.3, 0.3), "SAVI": (0.2, 0.6),
        }.get(index_name, (0.3, 0.8))
        base = np.random.uniform(lo, hi, (height, width))
        try:
            smooth = gaussian_filter(base, sigma=max(height, width) / 15)
            arr = lo + (hi - lo) * (smooth - smooth.min()) / (smooth.ptp() + 1e-6)
        except Exception:
            arr = base
        return arr.astype(np.float32)

    # ── Option A: index-weighted, mass-conserving ───────────────────────────

    def _option_a(self, coarse_arr, index_arr, index_gt, out_dir, param_name):
        coarse_rows, coarse_cols = coarse_arr.shape
        fine_rows,   fine_cols   = index_arr.shape
        out  = np.full((fine_rows, fine_cols), -9999.0, dtype=np.float32)
        unc  = np.full((fine_rows, fine_cols), -9999.0, dtype=np.float32)

        row_scale = fine_rows / coarse_rows
        col_scale = fine_cols / coarse_cols

        for cr in range(coarse_rows):
            for cc in range(coarse_cols):
                cval = coarse_arr[cr, cc]
                if np.isnan(cval) or cval == 0:
                    continue

                fr_s = int(cr * row_scale); fr_e = max(fr_s + 1, int((cr + 1) * row_scale))
                fc_s = int(cc * col_scale); fc_e = max(fc_s + 1, int((cc + 1) * col_scale))

                cell  = index_arr[fr_s:fr_e, fc_s:fc_e]
                valid = cell[cell > -1]

                if len(valid) == 0:
                    out[fr_s:fr_e, fc_s:fc_e] = cval
                    unc[fr_s:fr_e, fc_s:fc_e] = 1.0
                    continue

                idx_mean = float(np.mean(valid))
                idx_std  = float(np.std(valid))
                cv       = (idx_std / idx_mean) if idx_mean != 0 else 1.0

                if idx_mean == 0:
                    out[fr_s:fr_e, fc_s:fc_e] = cval
                    unc[fr_s:fr_e, fc_s:fc_e] = 1.0
                    continue

                weights  = np.where(cell > -1, cell / idx_mean, 1.0)
                raw      = cval * weights
                raw_clip = np.clip(raw, 0, cval * 3)
                clip_valid = raw_clip[cell > -1]
                clip_mean  = float(np.mean(clip_valid)) if len(clip_valid) else cval
                if clip_mean > 0:
                    fine_final = raw_clip * (cval / clip_mean)
                else:
                    fine_final = np.full_like(raw_clip, cval)

                out[fr_s:fr_e, fc_s:fc_e] = fine_final.astype(np.float32)
                unc[fr_s:fr_e, fc_s:fc_e] = np.float32(min(1.0, cv))

        val_path = os.path.join(out_dir, f"{param_name}_10m_optionA.tif")
        unc_path = os.path.join(out_dir, f"{param_name}_10m_optionA_uncertainty.tif")
        prod_path = os.path.join(out_dir, f"{param_name}_10m_optionA_production_kg.tif")
        self._write_tif(out, index_gt, val_path)
        self._write_tif(unc, index_gt, unc_path)
        self._write_production_tif(out, index_gt, prod_path)
        self._log_conservation_check(coarse_arr, out, coarse_rows, coarse_cols,
                                      row_scale, col_scale, param_name, "A")
        return val_path, unc_path, prod_path

    # ── Option B: regression, per-cell mass-conserving ──────────────────────

    def _option_b(self, coarse_arr, index_arr, index_gt, out_dir, param_name):
        try:
            from sklearn.linear_model import LinearRegression
        except ImportError:
            self.log_msg.emit(
                "  scikit-learn not installed. Falling back to Option A.\n"
                "  Install: pip install scikit-learn"
            )
            return self._option_a(coarse_arr, index_arr, index_gt, out_dir, param_name)

        coarse_rows, coarse_cols = coarse_arr.shape
        fine_rows,   fine_cols   = index_arr.shape
        row_scale = fine_rows / coarse_rows
        col_scale = fine_cols / coarse_cols

        index_coarse = np.full((coarse_rows, coarse_cols), np.nan)
        for cr in range(coarse_rows):
            for cc in range(coarse_cols):
                fr_s = int(cr * row_scale); fr_e = max(fr_s + 1, int((cr + 1) * row_scale))
                fc_s = int(cc * col_scale); fc_e = max(fc_s + 1, int((cc + 1) * col_scale))
                cell  = index_arr[fr_s:fr_e, fc_s:fc_e]
                valid = cell[cell > -1]
                if len(valid) > 0:
                    index_coarse[cr, cc] = np.mean(valid)

        y_flat  = coarse_arr.flatten()
        x_flat  = index_coarse.flatten()
        mask    = (~np.isnan(y_flat)) & (~np.isnan(x_flat)) & (y_flat != 0)

        if mask.sum() < 3:
            self.log_msg.emit("  Too few training points for regression. Using Option A.")
            return self._option_a(coarse_arr, index_arr, index_gt, out_dir, param_name)

        reg = LinearRegression()
        reg.fit(x_flat[mask].reshape(-1, 1), y_flat[mask])
        r2  = reg.score(x_flat[mask].reshape(-1, 1), y_flat[mask])
        resid = y_flat[mask] - reg.predict(x_flat[mask].reshape(-1, 1))
        global_rmse = float(np.sqrt(np.mean(resid ** 2))) if len(resid) else 0.0
        self.log_msg.emit(
            f"  [{param_name}] Regression R2={r2:.3f}, coef={reg.coef_[0]:.4f}, "
            f"RMSE={global_rmse:.3f}"
        )

        pred_fine = reg.predict(index_arr.flatten().reshape(-1, 1))
        pred_fine = pred_fine.reshape(fine_rows, fine_cols).astype(np.float32)

        out = np.full((fine_rows, fine_cols), -9999.0, dtype=np.float32)
        unc = np.full((fine_rows, fine_cols), -9999.0, dtype=np.float32)

        for cr in range(coarse_rows):
            for cc in range(coarse_cols):
                cval = coarse_arr[cr, cc]
                if np.isnan(cval) or cval == 0:
                    continue
                fr_s = int(cr * row_scale); fr_e = max(fr_s + 1, int((cr + 1) * row_scale))
                fc_s = int(cc * col_scale); fc_e = max(fc_s + 1, int((cc + 1) * col_scale))

                cell_idx  = index_arr[fr_s:fr_e, fc_s:fc_e]
                cell_pred = pred_fine[fr_s:fr_e, fc_s:fc_e]
                valid_mask = cell_idx > -1

                if not np.any(valid_mask):
                    out[fr_s:fr_e, fc_s:fc_e] = cval
                    unc[fr_s:fr_e, fc_s:fc_e] = global_rmse
                    continue

                pred_mean = float(np.mean(cell_pred[valid_mask]))
                correction = cval - pred_mean
                fine_final = np.where(valid_mask, cell_pred + correction, cval)
                fine_final = np.clip(fine_final, 0, None)

                out[fr_s:fr_e, fc_s:fc_e] = fine_final.astype(np.float32)
                local_spread = float(np.std(cell_idx[valid_mask])) if valid_mask.any() else 0.0
                unc[fr_s:fr_e, fc_s:fc_e] = max(global_rmse, global_rmse + local_spread * abs(reg.coef_[0]))

        val_path = os.path.join(out_dir, f"{param_name}_10m_optionB.tif")
        unc_path = os.path.join(out_dir, f"{param_name}_10m_optionB_uncertainty.tif")
        prod_path = os.path.join(out_dir, f"{param_name}_10m_optionB_production_kg.tif")
        self._write_tif(out, index_gt, val_path)
        self._write_tif(unc, index_gt, unc_path)
        self._write_production_tif(out, index_gt, prod_path)
        self._log_conservation_check(coarse_arr, out, coarse_rows, coarse_cols,
                                      row_scale, col_scale, param_name, "B")
        return val_path, unc_path, prod_path

    # ── Conservation self-check ──────────────────────────────────────────────

    def _log_conservation_check(self, coarse_arr, fine_arr, coarse_rows, coarse_cols,
                                 row_scale, col_scale, param_name, method):
        max_err_pct = 0.0
        n_checked = 0
        for cr in range(coarse_rows):
            for cc in range(coarse_cols):
                cval = coarse_arr[cr, cc]
                if np.isnan(cval) or cval == 0:
                    continue
                fr_s = int(cr * row_scale); fr_e = max(fr_s + 1, int((cr + 1) * row_scale))
                fc_s = int(cc * col_scale); fc_e = max(fc_s + 1, int((cc + 1) * col_scale))
                fine_cell = fine_arr[fr_s:fr_e, fc_s:fc_e]
                fine_valid = fine_cell[fine_cell > -9998]
                if len(fine_valid) == 0:
                    continue
                fine_mean = float(np.mean(fine_valid))
                err_pct = abs(fine_mean - cval) / cval * 100 if cval else 0
                max_err_pct = max(max_err_pct, err_pct)
                n_checked += 1
        if n_checked:
            self.log_msg.emit(
                f"  [{param_name}] Option {method} conservation check: "
                f"max per-cell mean error = {max_err_pct:.4f}% across "
                f"{n_checked} cells (should be ~0%)"
            )

        # ROI-WIDE aggregate check: since every coarse cell subdivides into
        # the same fixed number of fine cells (row_scale x col_scale, equal
        # area each), the area-weighted average over the WHOLE raster is
        # conserved if and only if the simple mean of all valid coarse
        # values equals the simple mean of all valid fine values - this is
        # the direct "does total production/tonnage over the whole ROI
        # match between the coarse and downscaled outputs" check.
        coarse_valid = coarse_arr[~np.isnan(coarse_arr) & (coarse_arr != 0)]
        fine_valid_all = fine_arr[fine_arr > -9998]
        if len(coarse_valid) and len(fine_valid_all):
            coarse_mean = float(np.mean(coarse_valid))
            fine_mean_all = float(np.mean(fine_valid_all))
            roi_err_pct = (
                abs(fine_mean_all - coarse_mean) / coarse_mean * 100
                if coarse_mean else 0
            )
            self.log_msg.emit(
                f"  [{param_name}] Option {method} ROI-WIDE total check: "
                f"coarse mean={coarse_mean:.3f}, downscaled mean={fine_mean_all:.3f} "
                f"({roi_err_pct:.3f}% difference) - since total production = "
                f"mean value x ROI area, this % difference is also the error "
                f"in total production (tonnes) between the original and "
                f"downscaled outputs across the whole ROI."
            )

    # ── Helpers ────────────────────────────────────────────────────────────

    def _load_raster(self, path):
        try:
            from osgeo import gdal
            ds   = gdal.Open(path)
            if ds is None: return None
            band = ds.GetRasterBand(1)
            arr  = band.ReadAsArray().astype(np.float32)
            gt   = ds.GetGeoTransform()
            proj = ds.GetProjection()
            nd   = band.GetNoDataValue()
            if nd is not None:
                arr[arr == nd] = np.nan
            return arr, gt, proj, nd
        except Exception as e:
            self.log_msg.emit(f"  Raster load error: {e}")
            return None

    def _write_tif(self, arr, gt, out_path):
        from osgeo import gdal, osr
        rows, cols = arr.shape
        drv  = gdal.GetDriverByName("GTiff")
        ds   = drv.Create(out_path, cols, rows, 1, gdal.GDT_Float32,
                          options=["COMPRESS=LZW", "TILED=YES"])
        ds.SetGeoTransform(gt)
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)
        ds.SetProjection(srs.ExportToWkt())
        band = ds.GetRasterBand(1)
        band.WriteArray(arr)
        band.SetNoDataValue(-9999.0)
        band.ComputeStatistics(False)
        ds.FlushCache()

    def _write_production_tif(self, intensity_arr, gt, out_path):
        """
        Companion output alongside the intensity (t/ha) raster: each pixel
        here is that pixel's own actual production in kg, computed as
        intensity (t/ha) x this pixel's real ground area (ha) x 1000.
        Summing ALL pixels of this raster directly gives the ROI's total
        production in kg, with no further area-weighting needed - unlike
        the intensity raster, which is correctly the same value regardless
        of pixel size and should NOT be summed directly.
        """
        import math
        pixel_w_deg = gt[1]
        pixel_h_deg = abs(gt[5])
        # Use the raster's own latitude extent for the cos(latitude)
        # correction on longitude distance - same principle as elsewhere
        # in this module, just applied at the fine (10m) pixel scale here.
        rows, cols = intensity_arr.shape
        lat_top = gt[3]
        lat_bottom = gt[3] + rows * gt[5]
        mean_lat = (lat_top + lat_bottom) / 2.0
        m_per_deg_lon = 111320.0 * math.cos(math.radians(mean_lat))
        m_per_deg_lat = 110540.0
        pixel_area_ha = (pixel_w_deg * m_per_deg_lon) * (pixel_h_deg * m_per_deg_lat) / 10000.0

        production = np.where(
            intensity_arr > -9998,
            intensity_arr * pixel_area_ha * 1000.0,  # t/ha -> kg for this pixel
            -9999.0
        ).astype(np.float32)
        self._write_tif(production, gt, out_path)
        return pixel_area_ha
