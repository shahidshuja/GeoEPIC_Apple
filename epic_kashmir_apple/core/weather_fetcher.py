"""
weather_fetcher.py
------------------
Fetches ERA5-Land weather from Open-Meteo and writes EPIC0810 DLY files.
Applies SRTM elevation lapse rate correction for within-cell variation.

ERA5-Land resolution: ~9km (0.1 degree)
All grid points within one ERA5 cell share the same raw weather data.
Spatial variation is introduced via elevation-based temperature correction:
  delta_T = (point_elevation - reference_elevation) * lapse_rate / 100
  Tmax_corrected = Tmax_ERA5 + delta_T
  Tmin_corrected = Tmin_ERA5 + delta_T
  lapse_rate = -0.6 C per 100m (standard environmental lapse rate)

Elevation source: Open-Meteo elevation API (same service as weather, reliable)

DLY line endings MUST be LF only (not CRLF).
EPIC0810 Fortran parser reads fields by character position.
A single carriage return character shifts all fields -> E002 crash.
"""

import time
import requests
import pandas as pd

try:
    # Real Qt signal/slot support inside QGIS.
    from qgis.PyQt.QtCore import QObject, pyqtSignal
except ImportError:
    # QGIS/PyQt not installed (e.g. a plain conda env used for standalone
    # testing via test_harness/run_epic_test.py). Fall back to a minimal
    # shim so this module - and anything importing it - works with a
    # plain `python`/`conda` install and no QGIS whatsoever. log_msg still
    # behaves like a callable signal: connect a plain function to it with
    # .connect(fn) and it will be called directly instead of queued
    # through Qt's event loop.
    class _FakeSignal:
        def __init__(self):
            self._slots = []
        def connect(self, slot):
            self._slots.append(slot)
        def emit(self, *args, **kwargs):
            for slot in self._slots:
                slot(*args, **kwargs)

    class QObject:
        def __init__(self, *a, **kw):
            pass

    def pyqtSignal(*a, **kw):
        return property(lambda self: self.__dict__.setdefault(
            "_signal_" + str(id(a)), _FakeSignal()
        ))

OPEN_METEO_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_ELEV    = "https://api.open-meteo.com/v1/elevation"
ERA5_GRID          = 0.1      # ERA5-Land native grid spacing in degrees
LAPSE_RATE         = -0.6     # degrees C per 100m elevation change
REFERENCE_ELEV     = 1650.0   # metres - Kashmir Valley floor reference


class WeatherFetcher(QObject):

    log_msg = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._wx_cache   = {}  # (cell_lat, cell_lon, yr_start, yr_end) -> DataFrame
        self._elev_cache = {}  # (lat_r, lon_r) -> elevation metres

    # -------------------------------------------------------------------------
    # Step 1: Pre-fetch ERA5 weather for all unique 0.1-degree cells
    # -------------------------------------------------------------------------

    def prefetch_cells(self, grid_points, year_start, year_end):
        """
        Fetch ERA5-Land data for all unique 0.1-degree cells.
        grid_points: list of (pt_id, lat, lon)
        Call once before simulation loop.
        """
        unique_cells = set()
        for _, lat, lon in grid_points:
            unique_cells.add(self._cell(lat, lon))

        n = len(unique_cells)
        self.log_msg.emit(
            f"  {len(grid_points)} grid points -> {n} unique ERA5 cell(s) to fetch"
        )

        for i, (cell_lat, cell_lon) in enumerate(sorted(unique_cells)):
            key = (cell_lat, cell_lon, year_start, year_end)
            if key in self._wx_cache:
                self.log_msg.emit(
                    f"  ERA5 cell {i+1}/{n} ({cell_lat:.2f}, {cell_lon:.2f}) "
                    f"already cached"
                )
                continue

            self.log_msg.emit(
                f"  Fetching ERA5 cell {i+1}/{n}: "
                f"({cell_lat:.2f}N, {cell_lon:.2f}E) {year_start}-{year_end}..."
            )

            df = self._fetch_era5(cell_lat, cell_lon, year_start, year_end)
            if df is not None:
                self._wx_cache[key] = df
                self.log_msg.emit(
                    f"  OK: {len(df)} days, "
                    f"Tmax avg {df['tmax'].mean():.1f}C"
                )
            else:
                self.log_msg.emit(
                    f"  FAILED: ERA5 cell ({cell_lat:.2f}, {cell_lon:.2f})"
                )

            if i < n - 1:
                time.sleep(1.5)  # respect rate limits between cells

    # -------------------------------------------------------------------------
    # Step 2: Fetch SRTM elevations for all grid points
    # -------------------------------------------------------------------------

    def fetch_elevations(self, grid_points):
        """
        Fetch SRTM elevation (metres) for each grid point.
        Uses Open-Meteo elevation API - reliable, same service as weather.
        Batches up to 100 points per request.
        Falls back to reference elevation on failure.
        grid_points: list of (pt_id, lat, lon)
        """
        to_fetch = [
            (pt_id, lat, lon) for pt_id, lat, lon in grid_points
            if (round(lat, 5), round(lon, 5)) not in self._elev_cache
        ]

        if not to_fetch:
            return

        self.log_msg.emit(
            f"  Fetching SRTM elevations for {len(to_fetch)} grid points..."
        )

        batch_size = 100
        for batch_start in range(0, len(to_fetch), batch_size):
            batch = to_fetch[batch_start:batch_start + batch_size]
            lats  = ",".join(str(lat) for _, lat, _ in batch)
            lons  = ",".join(str(lon) for _, _, lon in batch)

            try:
                resp = requests.get(
                    OPEN_METEO_ELEV,
                    params={"latitude": lats, "longitude": lons},
                    timeout=30
                )
                resp.raise_for_status()
                elevations = resp.json().get("elevation", [])

                for j, (_, lat, lon) in enumerate(batch):
                    elev = float(elevations[j]) if j < len(elevations) else REFERENCE_ELEV
                    self._elev_cache[(round(lat, 5), round(lon, 5))] = elev

                elev_vals = [float(e) for e in elevations if e is not None]
                if elev_vals:
                    self.log_msg.emit(
                        f"  OK: {len(batch)} elevations fetched "
                        f"(range: {min(elev_vals):.0f}-{max(elev_vals):.0f}m)"
                    )
                time.sleep(0.3)

            except Exception as e:
                self.log_msg.emit(
                    f"  WARNING: Elevation fetch failed - "
                    f"using reference {REFERENCE_ELEV:.0f}m: {e}"
                )
                for _, lat, lon in batch:
                    self._elev_cache[(round(lat, 5), round(lon, 5))] = REFERENCE_ELEV

    # -------------------------------------------------------------------------
    # Step 3: Write DLY file for one grid point from cache
    # -------------------------------------------------------------------------

    def write_dly_from_cache(self, lat, lon, year_start, year_end,
                              out_path, prcp_factor=0.206,
                              nbyr=40, iyr=1960):
        """
        Write EPIC0810 DLY file for one grid point.
        Uses cached ERA5 data + per-point elevation lapse rate correction.
        Returns True on success, False on failure.

        Lapse rate correction:
          elev    = SRTM elevation at this grid point
          delta_T = (elev - REFERENCE_ELEV) * LAPSE_RATE / 100
          Example: point at 2000m -> delta_T = (2000-1650)*(-0.6)/100 = -2.1C
          Example: point at 1200m -> delta_T = (1200-1650)*(-0.6)/100 = +2.7C
        """
        cell_lat, cell_lon = self._cell(lat, lon)
        key = (cell_lat, cell_lon, year_start, year_end)

        if key not in self._wx_cache:
            self.log_msg.emit(
                f"  WARNING: Weather cache miss for ({lat:.3f}, {lon:.3f}) - fetching..."
            )
            df_base = self._fetch_era5(cell_lat, cell_lon, year_start, year_end)
            if df_base is None:
                return False
            self._wx_cache[key] = df_base
        else:
            df_base = self._wx_cache[key]

        # Get elevation for lapse rate correction
        elev    = self._elev_cache.get((round(lat, 5), round(lon, 5)), REFERENCE_ELEV)
        delta_t = (elev - REFERENCE_ELEV) * LAPSE_RATE / 100.0

        # Apply corrections
        df = df_base.copy()
        df["prcp"] = df["prcp"] * prcp_factor
        df["tmax"] = df["tmax"] + delta_t
        df["tmin"] = df["tmin"] + delta_t

        # Cycle years to fill simulation period (iyr to iyr+nbyr-1)
        base_years = sorted(df["year"].unique())
        extended   = []
        for i, target_yr in enumerate(range(iyr, iyr + nbyr)):
            src_yr = base_years[i % len(base_years)]
            yd = df[df["year"] == src_yr].copy()
            yd["year"] = target_yr
            extended.append(yd)
        dly = pd.concat(extended, ignore_index=True)

        # Write DLY - LF line endings only (CRLF breaks EPIC field parsing)
        with open(out_path, "w", newline="") as f:
            for _, r in dly.iterrows():
                rad  = min(999.99, max(0.0,    float(r.get("rad",  10.0) or 10.0)))
                tmax = min( 99.99, max(-99.99, float(r["tmax"])))
                tmin = min( 99.99, max(-99.99, float(r["tmin"])))
                prcp = min(999.99, max(0.0,    float(r["prcp"])))
                rh   = min(  0.99, max(0.01,   float(r.get("rh",  0.6) or 0.6)))
                wind = min( 99.99, max(0.0,    float(r.get("wind", 2.0) or 2.0)))
                f.write(
                    f"  {int(r['year']):4d}  {int(r['month']):2d}  {int(r['day']):2d}"
                    f"{rad:6.2f}{tmax:6.2f}{tmin:6.2f}{prcp:6.2f}{rh:6.2f}{wind:6.2f}\n"
                )
        return True

    # -------------------------------------------------------------------------
    # Private helpers
    # -------------------------------------------------------------------------

    def _fetch_era5(self, lat, lon, year_start, year_end):
        """Fetch ERA5-Land for one cell. Returns DataFrame or None."""
        params = {
            "latitude":   lat,
            "longitude":  lon,
            "start_date": f"{year_start}-01-01",
            "end_date":   f"{year_end}-12-31",
            "daily": ",".join([
                "temperature_2m_max",
                "temperature_2m_min",
                "precipitation_sum",
                "shortwave_radiation_sum",
                "wind_speed_10m_max",
                "relative_humidity_2m_max",
            ]),
            "timezone": "auto",
        }

        for attempt in range(4):
            try:
                resp = requests.get(OPEN_METEO_ARCHIVE, params=params, timeout=60)
                if resp.status_code == 429:
                    wait = 5 * (2 ** attempt)
                    self.log_msg.emit(
                        f"  Rate limited - waiting {wait}s (attempt {attempt+1}/4)..."
                    )
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                break
            except requests.exceptions.HTTPError:
                if attempt == 3:
                    return None
                time.sleep(5)
            except Exception:
                return None
        else:
            return None

        data = resp.json().get("daily", {})
        if not data or "time" not in data:
            return None

        df = pd.DataFrame({
            "date":  pd.to_datetime(data["time"]),
            "tmax":  data.get("temperature_2m_max", []),
            "tmin":  data.get("temperature_2m_min", []),
            "prcp":  [float(p or 0) for p in data.get("precipitation_sum", [])],
            "rad":   [float(r or 10) / 1000.0
                      for r in data.get("shortwave_radiation_sum", [])],
            "wind":  [float(w or 2.0)
                      for w in data.get("wind_speed_10m_max", [])],
            "rh":    [float(h or 60) / 100.0
                      for h in data.get("relative_humidity_2m_max", [])],
        })
        df["year"]  = df["date"].dt.year
        df["month"] = df["date"].dt.month
        df["day"]   = df["date"].dt.day
        return df.dropna(subset=["tmax", "tmin"])

    @staticmethod
    def _cell(lat, lon):
        """Snap lat/lon to nearest ERA5 0.1-degree cell centre."""
        return (
            round(round(lat / ERA5_GRID) * ERA5_GRID, 4),
            round(round(lon / ERA5_GRID) * ERA5_GRID, 4),
        )
