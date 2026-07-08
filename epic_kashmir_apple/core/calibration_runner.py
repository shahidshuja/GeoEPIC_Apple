"""
calibration_runner.py
---------------------
Fast calibration test runner using N stratified random sample points.

Purpose: Allow users to quickly test calibration parameters (WA, HI, etc.)
before committing to a full grid simulation that may take hours.

Sample size (N) based on polygon area - literature basis:
  Lobell & Burke (2010)       - 15-30 points sufficient when CV < 40%
  Basso et al. (2001)         - 1 point per 25-50 ha for EPIC calibration
  IPCC LULUCF Good Practice   - minimum 20 sample units for areas < 100 ha

Formula: N = min(100, max(10, int(20 * log10(area_km2 + 1) + 10)))
  0.1 km2  ->  10 points (minimum)
  1   km2  ->  20 points
  10  km2  ->  30 points
  100 km2  ->  50 points
  1000 km2 ->  70 points
  >2000 km2 -> 100 points (maximum)

Sampling: Stratified random sampling
  - Divide polygon into N equal-area grid cells
  - Pick one random point per cell that falls inside the polygon
  - Better spatial coverage than pure random (avoids clustering)
  - Reproducible (fixed random seed)

Typical runtime: 30-120 seconds depending on N and machine speed.
"""

import os
import math
import random
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

from qgis.PyQt.QtCore import QObject, pyqtSignal
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsProject,
    QgsPointXY,
    QgsGeometry,
    QgsDistanceArea,
)

from .weather_fetcher import WeatherFetcher
from .epic_utils import write_sit, write_epiccont, calibrate_crop_dat, run_epic, enable_auto_irrigation, write_sol, read_sol_layer_depths
from .soil_fetcher import SoilFetcher


def compute_n_samples(area_m2: float) -> int:
    """
    Compute number of calibration sample points based on polygon area.
    See module docstring for literature basis and formula.
    """
    area_km2 = area_m2 / 1_000_000.0
    n = int(20 * math.log10(max(area_km2, 0.001) + 1) + 10)
    return min(100, max(10, n))


def stratified_random_points(geom_wgs, n: int, seed: int = 42) -> list:
    """
    Generate N stratified random points inside a WGS84 polygon.

    Returns list of (lat, lon) tuples.
    Falls back to cell centroid if random point misses polygon.
    """
    random.seed(seed)
    bbox = geom_wgs.boundingBox()

    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))

    lon_step = (bbox.xMaximum() - bbox.xMinimum()) / max(cols, 1)
    lat_step = (bbox.yMaximum() - bbox.yMinimum()) / max(rows, 1)

    cells = [(r, c) for r in range(rows) for c in range(cols)]
    random.shuffle(cells)

    points = []
    for row, col in cells[:n]:
        lon_min = bbox.xMinimum() + col * lon_step
        lat_min = bbox.yMinimum() + row * lat_step
        lon_max = lon_min + lon_step
        lat_max = lat_min + lat_step

        found = False
        for _ in range(20):
            lon = random.uniform(lon_min, lon_max)
            lat = random.uniform(lat_min, lat_max)
            pt  = QgsGeometry.fromPointXY(QgsPointXY(lon, lat))
            if geom_wgs.contains(pt):
                points.append((lat, lon))
                found = True
                break

        if not found:
            lat = (lat_min + lat_max) / 2
            lon = (lon_min + lon_max) / 2
            pt  = QgsGeometry.fromPointXY(QgsPointXY(lon, lat))
            if geom_wgs.contains(pt):
                points.append((lat, lon))

    return points[:n]


class CalibrationRunner(QObject):
    """
    Runs EPIC0810 for N stratified random points and returns
    aggregate statistics for calibration validation.
    """

    progress = pyqtSignal(int, str)
    log_msg  = pyqtSignal(str)
    finished = pyqtSignal(dict)

    def __init__(self, params: dict, plugin_dir: str, wx_fetcher=None):
        super().__init__()
        self.params     = params
        self.plugin_dir = plugin_dir
        self._cancelled = False
        # Accept a shared WeatherFetcher so ERA5/elevation cache persists
        # across multiple calibration test runs and into the full grid run.
        if wx_fetcher is not None:
            self.wx_fetcher = wx_fetcher
        else:
            self.wx_fetcher = WeatherFetcher()
        self.wx_fetcher.log_msg.connect(self.log_msg)
        self.soil_fetcher = SoilFetcher(log_callback=lambda m: self.log_msg.emit(m))

    def cancel(self):
        self._cancelled = True

    def run(self):
        p        = self.params
        layer    = p["layer"]
        engine   = p["engine_dir"]
        exe_path = os.path.join(engine, "EPIC0810.exe")
        out_dir  = os.path.join(p["out_dir"], "calibration_run")
        os.makedirs(out_dir, exist_ok=True)
        n_workers = min(int(p.get("n_workers", 4)), 8)
        timeout   = 180  # shorter timeout for calibration runs

        # Same real-year logic as the full BatchRunner - keeps the fast
        # calibration test run consistent with the full grid run.
        sim_start = int(p.get("sim_year_start", p.get("wx_year_start", 2016)))
        sim_end   = int(p.get("sim_year_end",   p.get("wx_year_end",   2020)))
        if sim_end < sim_start:
            sim_start, sim_end = sim_end, sim_start
        iyr, nbyr = sim_start, sim_end - sim_start + 1
        wx_start  = p.get("wx_year_start", sim_start)
        wx_end    = p.get("wx_year_end",   sim_end)

        # ── Get polygon in WGS84 ──────────────────────────────────────────

        crs_wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        xform   = QgsCoordinateTransform(
            layer.crs(), crs_wgs, QgsProject.instance()
        )

        features = list(layer.getFeatures())
        if not features:
            self.log_msg.emit("No features in selected layer")
            self.finished.emit({})
            return

        combined = features[0].geometry()
        for feat in features[1:]:
            combined = combined.combine(feat.geometry())
        combined.transform(xform)

        # ── Compute area and N ────────────────────────────────────────────

        da = QgsDistanceArea()
        da.setSourceCrs(crs_wgs, QgsProject.instance().transformContext())
        da.setEllipsoid("WGS84")
        area_m2 = da.measureArea(combined)
        n       = compute_n_samples(area_m2)

        self.log_msg.emit(
            f"Polygon area: {area_m2/1e6:.3f} km2  ->  N = {n} sample points"
        )
        self.log_msg.emit(
            "Sampling: Stratified random (Lobell & Burke 2010, Basso et al. 2001)"
        )
        self.progress.emit(5, f"Generating {n} sample points...")

        # ── Generate stratified random points ─────────────────────────────

        sample_pts = stratified_random_points(combined, n)
        if not sample_pts:
            self.log_msg.emit("Could not generate sample points inside polygon")
            self.finished.emit({})
            return

        self.log_msg.emit(f"Generated {len(sample_pts)} stratified random points")
        grid_pts = [(f"cal_{i:03d}", lat, lon)
                    for i, (lat, lon) in enumerate(sample_pts)]

        # ── Pre-fetch ERA5 weather ─────────────────────────────────────────

        self.log_msg.emit("\nFetching ERA5 weather cells...")
        self.progress.emit(10, "Fetching ERA5 weather...")
        self.wx_fetcher.prefetch_cells(grid_pts, wx_start, wx_end)
        if self._cancelled:
            self.finished.emit({})
            return

        # ── Fetch SRTM elevations ──────────────────────────────────────────

        self.log_msg.emit("\nFetching SRTM elevations...")
        self.progress.emit(20, "Fetching elevations...")
        self.wx_fetcher.fetch_elevations(grid_pts)
        if self._cancelled:
            self.finished.emit({})
            return

        # ── Build run folders ──────────────────────────────────────────────

        self.log_msg.emit(f"\nSetting up {len(grid_pts)} EPIC run folders...")
        self.progress.emit(25, "Setting up run folders...")
        run_dirs = {}

        soil_source = p.get("soil_source", "isric")
        sol_filename = p.get("sol_filename", "EPIC.sol")
        user_soil_rasters = p.get("user_soil_rasters", {})
        template_layer_depths = read_sol_layer_depths(engine, sol_filename)

        if soil_source == "isric":
            lats = [pt[1] for pt in grid_pts]
            lons = [pt[2] for pt in grid_pts]
            soil_bbox = (min(lons), min(lats), max(lons), max(lats))
            soil_cache_dir = os.path.join(p["out_dir"], "_isric_cache")
            self.log_msg.emit(
                "Soil: ISRIC SoilGrids - downloading rasters for the whole "
                "polygon once, then sampling each point locally..."
            )
            self.soil_fetcher.fetch_isric_bulk(soil_bbox, soil_cache_dir)

        for pt_id, lat, lon in grid_pts:
            if self._cancelled:
                break

            run_dir = os.path.join(out_dir, pt_id)
            os.makedirs(run_dir, exist_ok=True)

            for fname in os.listdir(engine):
                src = os.path.join(engine, fname)
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(run_dir, fname))

            dly_path = os.path.join(run_dir, "TX0832.DLY")
            ok = self.wx_fetcher.write_dly_from_cache(
                lat, lon, wx_start, wx_end,
                dly_path,
                prcp_factor=p.get("prcp_factor", 0.206),
                nbyr=nbyr, iyr=iyr,
            )
            if not ok:
                continue

            cont_ok, cont_err = write_epiccont(run_dir, engine, nbyr, iyr)
            if not cont_ok and pt_id == "cal_000":
                self.log_msg.emit(f"  WARNING: {cont_err}")

            write_sit(run_dir, lat, lon, engine)

            soil_profile = None
            if soil_source == "isric":
                if template_layer_depths:
                    soil_profile = self.soil_fetcher.sample_isric_bulk(
                        lat, lon, template_layer_depths
                    )
            elif soil_source == "user":
                soil_profile = self.soil_fetcher.sample_user_rasters(
                    lat, lon, user_soil_rasters
                )
            sol_ok, sol_err = write_sol(
                run_dir, engine, soil_profile=soil_profile,
                sol_filename=sol_filename
            )
            if not sol_ok and pt_id == "cal_000":
                self.log_msg.emit(f"  WARNING: Soil write failed: {sol_err}")

            calibrate_crop_dat(run_dir, p)

            if p.get("irrigation_mode") == "hybrid":
                irr_ok, irr_err = enable_auto_irrigation(
                    run_dir, engine,
                    p.get("irr_opc_filename", "KASH01.OPC"),
                    bir=p.get("irr_bir", 0.5),
                    implement_id=p.get("irr_implement_id", 530),
                    irr_code=p.get("irr_code", 5),
                    armn=p.get("irr_armn"),
                    armx=p.get("irr_armx"),
                    vimx=p.get("irr_vimx"),
                )
                if not irr_ok and pt_id == "cal_000":
                    self.log_msg.emit(f"  WARNING: Auto-irrigation setup failed: {irr_err}")

            acy = os.path.join(run_dir, "EPIC0810.ACY")
            if not os.path.exists(acy) or os.path.getsize(acy) == 0:
                open(acy, "w").close()

            run_dirs[pt_id] = (run_dir, lat, lon)

        self.log_msg.emit(f"  {len(run_dirs)}/{len(grid_pts)} points ready")

        # ── Run EPIC in parallel ───────────────────────────────────────────

        self.log_msg.emit(f"\nRunning EPIC0810 for {len(run_dirs)} points...")
        results   = {}
        completed = 0

        worker_args = [
            (pt_id, rd, exe_path, timeout, iyr)
            for pt_id, (rd, lat, lon) in run_dirs.items()
        ]

        with ThreadPoolExecutor(max_workers=n_workers) as executor:
            futures = {
                executor.submit(run_epic, a): a[0]
                for a in worker_args
            }
            for future in as_completed(futures):
                if self._cancelled:
                    executor.shutdown(wait=False)
                    break
                completed += 1
                pt_id, stats, err = future.result()
                pct = 30 + int(completed / len(worker_args) * 60)
                self.progress.emit(
                    pct, f"Calibration EPIC: {completed}/{len(worker_args)}"
                )
                if stats and stats.get("n_years", 0) > 0:
                    results[pt_id] = stats

        self.log_msg.emit(f"\n{len(results)}/{len(run_dirs)} points succeeded")

        if not results:
            self.log_msg.emit("No successful results from calibration run")
            self.finished.emit({})
            return

        # ── Aggregate results ──────────────────────────────────────────────

        cal_stats = self._aggregate(results, n, area_m2)
        self.progress.emit(100, "Calibration complete")
        self.finished.emit(cal_stats)

    @staticmethod
    def _aggregate(results: dict, n_requested: int, area_m2: float = 0.0) -> dict:
        """
        Aggregate N-point results into calibration statistics.
        Returns nested dict: {variable: {mean, std, min, max, cv, n}}
        """
        import statistics

        def agg(key):
            vals = [s[key] for s in results.values() if key in s]
            if not vals:
                return {"mean": 0.0, "std": 0.0, "min": 0.0,
                        "max": 0.0, "cv": 0.0, "n": 0}
            mean = statistics.mean(vals)
            std  = statistics.stdev(vals) if len(vals) > 1 else 0.0
            return {
                "mean": round(mean, 3),
                "std":  round(std, 3),
                "min":  round(min(vals), 3),
                "max":  round(max(vals), 3),
                "cv":   round(std / mean * 100, 1) if mean > 0 else 0.0,
                "n":    len(vals),
            }

        roi_area_ha = area_m2 / 10000.0
        yield_stats = agg("mean")
        return {
            "n_points":    len(results),
            "n_requested": n_requested,
            "roi_area_ha": round(roi_area_ha, 2),
            # Total production (tonnes) = mean yield (t/ha) x ROI area (ha).
            # This is a direct identity, not a separate calibration target -
            # if the per-ha yield calibration is right, this is automatically
            # right too, PROVIDED every simulated point represents an
            # equal-area cell (true for the regular grid used here). Shown
            # explicitly since district/state-level yield surveys and
            # production statistics are usually reported as totals (tonnes),
            # not as a per-ha rate, making this the natural quantity to
            # cross-check against official production figures.
            "total_production_t": round(yield_stats["mean"] * roi_area_ha, 1),
            "yield":       yield_stats,
            "biomass":     agg("biom_mean"),
            "harvest_idx": agg("hi_mean"),
            "n_yield":     agg("yln_mean"),
            "p_yield":     agg("ylp_mean"),
            "water_eff":   agg("wuef_mean"),
            "avail_water": agg("caw_mean"),
            "rainfall":    agg("rain_mean"),
            "runoff":      agg("runoff_mean"),
            "irrigation":  agg("irga_mean"),
            "cost":        agg("cost_mean"),
            "ws":          agg("ws_mean"),
            "ns":          agg("ns_mean"),
            "ps":          agg("ps_mean"),
            "ts":          agg("ts_mean"),
            "as_":         agg("as_mean"),
        }
