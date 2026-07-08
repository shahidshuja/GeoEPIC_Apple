"""
runner.py
---------
Full grid batch simulation runner.

Generates a regular grid of points inside each input polygon at the
user's chosen resolution (minimum 250m). Each grid point gets an
independent EPIC0810 simulation with:
  - ERA5-Land weather (fetched once per 0.1-degree cell, reused)
  - SRTM elevation lapse rate correction (-0.6C per 100m)
  - Fixed Kashmir Valley soil profile (from engine folder)
  - User-defined calibration parameters (WA, HI, DMLA, TOP, TBS)

Simulation phases:
  1. Generate grid points inside polygon
  2a. Pre-fetch ERA5 weather cells (1 API call per ~9km cell)
  2b. Fetch SRTM elevations (batched, 100 points per call)
  2c. Build run folders, write lapse-corrected DLY per point
  2d. Run EPIC0810.exe in parallel (ThreadPoolExecutor)
  3.  Write CSV outputs and GeoTIFF rasters

Threading note: ThreadPoolExecutor only.
ProcessPoolExecutor spawns new Python processes which re-launch QGIS
on Windows, causing "Invalid Data Source" errors. ThreadPoolExecutor
works because the heavy lifting is done by subprocess.run() launching
EPIC0810.exe independently of Python's GIL.

Output rasters: each pixel = one independent EPIC simulation.
No interpolation - direct grid-to-raster mapping.
"""

import os
import math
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
from .epic_utils import (
    write_sit, write_epiccont, calibrate_crop_dat, parse_acy, run_epic,
    enable_auto_irrigation, write_sol, read_sol_layer_depths,
)
from .soil_fetcher import SoilFetcher


class BatchRunner(QObject):

    progress = pyqtSignal(int, str)
    log_msg  = pyqtSignal(str)
    finished = pyqtSignal(dict)  # {pt_id: stats_dict}

    def __init__(self, params, plugin_dir, wx_fetcher=None):
        super().__init__()
        self.params     = params
        self.plugin_dir = plugin_dir
        self._cancelled = False
        # Accept a shared WeatherFetcher so ERA5/elevation cache persists
        # across calibration test runs and into the full grid run.
        # If none provided, create a fresh one.
        if wx_fetcher is not None:
            self.wx_fetcher = wx_fetcher
        else:
            self.wx_fetcher = WeatherFetcher()
        self.wx_fetcher.log_msg.connect(self.log_msg)
        self.soil_fetcher = SoilFetcher(log_callback=lambda m: self.log_msg.emit(m))

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            self._run_inner()
        except Exception as e:
            self.log_msg.emit(f"\nFATAL ERROR in simulation thread: {e}")
            import traceback
            self.log_msg.emit(traceback.format_exc())
            self.progress.emit(0, "Simulation failed — see log")
            self.finished.emit({})

    def _run_inner(self):
        p         = self.params
        layer     = p["layer"]
        out_dir   = p["out_dir"]
        engine    = p["engine_dir"]
        exe_path  = os.path.join(engine, "EPIC0810.exe")
        n_workers = int(p.get("n_workers", 4))
        timeout   = int(p.get("timeout", 300))
        res_m     = float(p.get("resolution_m", 500))

        # Actual simulation period the user asked for (e.g. 2016-2020).
        # This now drives BOTH the DLY weather labels and EPICCONT.DAT's
        # NBYR/IYR record - previously only the former was updated, so the
        # engine silently kept simulating its template default (1960-1999)
        # no matter what the user configured.
        sim_start = int(p.get("sim_year_start", p.get("wx_year_start", 2016)))
        sim_end   = int(p.get("sim_year_end",   p.get("wx_year_end",   2020)))
        if sim_end < sim_start:
            sim_start, sim_end = sim_end, sim_start
        iyr  = sim_start
        nbyr = sim_end - sim_start + 1

        # Convert resolution from metres to degrees
        res_lat = res_m / 111000.0
        res_lon = res_m / (111000.0 * math.cos(math.radians(34.0)))

        # CRS transform to WGS84
        crs_wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        xform   = QgsCoordinateTransform(
            layer.crs(), crs_wgs, QgsProject.instance()
        )

        features = list(layer.getFeatures())
        id_field = p.get("id_field", "")

        self.log_msg.emit(f"Engine: {exe_path}")
        self.log_msg.emit(f"Output: {out_dir}")
        self.log_msg.emit(f"Resolution: {res_m:.0f}m grid")
        self.log_msg.emit(
            f"Simulation period: {sim_start}-{sim_end} ({nbyr} year(s)). "
            f"EPICCONT.DAT NBYR/IYR patched to match; ACY rows and output "
            f"rasters will be labelled with these real years."
        )
        wx_start = p.get("wx_year_start", sim_start)
        wx_end   = p.get("wx_year_end",   sim_end)
        if (wx_end - wx_start + 1) < nbyr:
            self.log_msg.emit(
                f"NOTE: ERA5 fetch window ({wx_start}-{wx_end}) is shorter "
                f"than the simulation period - available years will be "
                f"cycled to fill it. For a clean 1:1 year mapping, set the "
                f"ERA5 fetch range equal to the simulation period."
            )
        if p.get("irrigation_mode") == "hybrid":
            self.log_msg.emit(
                f"Irrigation: HYBRID (auto-irrigate when water-stressed). "
                f"BIR={p.get('irr_bir', 0.5)}, "
                f"implement_id={p.get('irr_implement_id', 530)}, "
                f"min application={p.get('irr_armn')}mm. "
                f"BIR/implement/site-type patched per point - see per-point "
                f"WARNINGs below if any patch fails to apply."
            )
        else:
            self.log_msg.emit("Irrigation: RAINFED (no auto-irrigation)")
        self.log_msg.emit("-" * 50)

        # ── Phase 1: Generate grid points ─────────────────────────────────

        self.log_msg.emit("Phase 1: Generating simulation grid points...")
        all_points = []
        da = QgsDistanceArea()
        da.setEllipsoid("WGS84")
        roi_area_m2 = 0.0

        for feat in features:
            poly_id  = self._get_id(feat, id_field)
            geom_wgs = feat.geometry()
            geom_wgs.transform(xform)
            bbox = geom_wgs.boundingBox()
            roi_area_m2 += da.measureArea(geom_wgs)

            lat = bbox.yMinimum() + res_lat / 2
            row = 0
            while lat <= bbox.yMaximum():
                lon = bbox.xMinimum() + res_lon / 2
                col = 0
                while lon <= bbox.xMaximum():
                    pt = QgsGeometry.fromPointXY(QgsPointXY(lon, lat))
                    if geom_wgs.contains(pt):
                        pt_id = f"{poly_id}_r{row:03d}_c{col:03d}"
                        all_points.append((pt_id, lat, lon))
                    lon += res_lon
                    col += 1
                lat += res_lat
                row += 1

        roi_area_ha = roi_area_m2 / 10000.0
        n_total = len(all_points)
        if n_total == 0:
            self.log_msg.emit(
                "No grid points generated. "
                "Try a coarser resolution or a larger polygon."
            )
            self.finished.emit({})
            return

        self.log_msg.emit(
            f"Generated {n_total} grid points across {roi_area_ha:,.2f} ha "
            f"({roi_area_m2/1e6:.3f} km2) total ROI area"
        )

        # ── Canonical pixel area (single source of truth) ──────────────────
        # Computed ONCE here from the actual grid points, then passed into
        # both the CSV writer and the raster writer, so a point's
        # production_kg in yield_summary.csv always equals that same
        # point's pixel value in the *_production_kg.tif rasters - no
        # separate/duplicated area calculation that could silently drift
        # out of sync between the two output types.
        mean_lat_all = (
            sum(pt[1] for pt in all_points) / len(all_points)
            if all_points else 34.0
        )
        m_per_deg_lat = 110540.0
        m_per_deg_lon = 111320.0 * math.cos(math.radians(mean_lat_all))
        pixel_area_ha = (res_lon * m_per_deg_lon) * (res_lat * m_per_deg_lat) / 10000.0
        self.log_msg.emit(
            f"Pixel area: {pixel_area_ha:.4f} ha per grid point "
            f"(used consistently for production_kg in both CSV and rasters)"
        )

        # ── Phase 2a: Pre-fetch ERA5 weather ──────────────────────────────

        self.log_msg.emit("\nPhase 2a: Pre-fetching ERA5 weather cells...")
        self.wx_fetcher.prefetch_cells(
            all_points,
            p.get("wx_year_start", 2000),
            p.get("wx_year_end",   2024),
        )
        if self._cancelled:
            self.finished.emit({})
            return

        # ── Phase 2b: Fetch SRTM elevations ───────────────────────────────

        self.log_msg.emit("\nPhase 2b: Fetching SRTM elevations (lapse rate)...")
        self.wx_fetcher.fetch_elevations(all_points)
        if self._cancelled:
            self.finished.emit({})
            return

        # ── Phase 2c: Build run folders ────────────────────────────────────

        self.log_msg.emit(f"\nPhase 2c: Setting up {n_total} EPIC run folders...")
        run_dirs = {}

        soil_source = p.get("soil_source", "isric")
        sol_filename = p.get("sol_filename", "EPIC.sol")
        user_soil_rasters = p.get("user_soil_rasters", {})
        template_layer_depths = read_sol_layer_depths(engine, sol_filename)

        if soil_source == "isric":
            lats = [pt[1] for pt in all_points]
            lons = [pt[2] for pt in all_points]
            soil_bbox = (min(lons), min(lats), max(lons), max(lats))
            soil_cache_dir = os.path.join(p["out_dir"], "_isric_cache")
            self.log_msg.emit(
                "Soil: ISRIC SoilGrids - downloading one clipped raster per "
                "property/depth for the whole polygon (not one query per "
                "point), then sampling every point locally. Much faster and "
                "more reliable than per-point queries for multi-point runs."
            )
            self.soil_fetcher.fetch_isric_bulk(soil_bbox, soil_cache_dir)
        elif soil_source == "user":
            self.log_msg.emit(
                f"Soil: user-supplied rasters ({len([v for v in user_soil_rasters.values() if v])} "
                f"provided) - overriding whichever properties were mapped; "
                f"other properties kept at the engine template's values."
            )
        else:
            self.log_msg.emit(
                "Soil: engine template only (no per-point variation) - "
                "every point uses the same bundled soil profile."
            )

        for i, (pt_id, lat, lon) in enumerate(all_points):
            if self._cancelled:
                break

            self.progress.emit(
                10 + int(i / n_total * 15),
                f"Setting up point {i+1}/{n_total}"
            )

            run_dir = os.path.join(out_dir, "epic_runs", pt_id)

            try:
                os.makedirs(run_dir, exist_ok=True)

                # Copy entire engine folder
                for fname in os.listdir(engine):
                    src = os.path.join(engine, fname)
                    if os.path.isfile(src):
                        shutil.copy2(src, os.path.join(run_dir, fname))

                # Write lapse-rate-corrected DLY, labelled with real years
                dly_path = os.path.join(run_dir, "TX0832.DLY")
                ok = self.wx_fetcher.write_dly_from_cache(
                    lat, lon,
                    wx_start, wx_end,
                    dly_path,
                    prcp_factor=p.get("prcp_factor", 0.206),
                    nbyr=nbyr, iyr=iyr,
                )
                if not ok:
                    self.log_msg.emit(f"  SKIP {pt_id}: no weather data")
                    continue

                # Patch EPICCONT.DAT so the engine actually runs nbyr years
                # starting at iyr, instead of its template default.
                cont_ok, cont_err = write_epiccont(run_dir, engine, nbyr, iyr)
                if i == 0:
                    if not cont_ok:
                        self.log_msg.emit(f"  WARNING: {cont_err}")
                    else:
                        try:
                            with open(os.path.join(run_dir, "EPICCONT.DAT")) as _f:
                                _line1 = _f.readline().rstrip("\n")
                            self.log_msg.emit(
                                f"  EPICCONT.DAT patched: requested "
                                f"nbyr={nbyr}, iyr={iyr} -> line 1 now reads: "
                                f"{_line1[:20]!r}..."
                            )
                        except Exception:
                            pass

                # Update coordinates in EPIC.sit
                write_sit(run_dir, lat, lon, engine)

                # Fetch/sample real per-point soil properties (ISRIC or
                # user rasters) and write a soil profile that varies by
                # location, instead of reusing one bundled profile
                # everywhere - see soil_fetcher.py for why this matters.
                soil_profile = None
                if soil_source == "isric":
                    if template_layer_depths:
                        soil_profile = self.soil_fetcher.sample_isric_bulk(
                            lat, lon, template_layer_depths
                        )
                    if soil_profile:
                        self._n_soil_ok = getattr(self, "_n_soil_ok", 0) + 1
                    else:
                        self._n_soil_fail = getattr(self, "_n_soil_fail", 0) + 1
                    if not soil_profile and i == 0:
                        self.log_msg.emit(
                            "  WARNING: no ISRIC data sampled for first point - "
                            "check the bulk download log above for failures; "
                            "falling back to template soil for points where "
                            "it fails."
                        )
                elif soil_source == "user":
                    soil_profile = self.soil_fetcher.sample_user_rasters(
                        lat, lon, user_soil_rasters
                    )
                    if soil_profile is None and i == 0:
                        self.log_msg.emit(
                            "  WARNING: no user soil raster values sampled for "
                            "first point - check raster paths/coverage."
                        )

                sol_ok, sol_err = write_sol(
                    run_dir, engine, soil_profile=soil_profile,
                    sol_filename=sol_filename
                )
                if not sol_ok and i == 0:
                    self.log_msg.emit(f"  WARNING: Soil write failed: {sol_err}")

                # Apply calibration parameters to crop.dat
                calibrate_crop_dat(run_dir, p)

                # Enable auto-irrigation (BIR + implement + site IRR code)
                # if hybrid mode was selected - rainfed (the engine's
                # default) leaves all three files untouched.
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
                    if not irr_ok and i == 0:
                        self.log_msg.emit(
                            f"  WARNING: Auto-irrigation setup failed: {irr_err}"
                        )

                # Pre-create empty ACY (required by PRNT.DAT flags)
                acy = os.path.join(run_dir, "EPIC0810.ACY")
                if not os.path.exists(acy) or os.path.getsize(acy) == 0:
                    open(acy, "w").close()

                run_dirs[pt_id] = (run_dir, lat, lon)

            except Exception as e:
                self.log_msg.emit(f"  ERROR {pt_id}: setup failed — {e}")
                continue

        self.progress.emit(25, f"Setup complete: {len(run_dirs)}/{n_total} points ready")
        self.log_msg.emit(f"  {len(run_dirs)}/{n_total} points ready")
        if soil_source == "isric":
            n_ok = self._n_soil_ok if hasattr(self, "_n_soil_ok") else 0
            n_total_soil = n_ok + getattr(self, "_n_soil_fail", 0)
            if n_total_soil:
                self.log_msg.emit(
                    f"  ISRIC soil: {n_ok}/{n_total_soil} point(s) got real "
                    f"per-point data from the bulk download; "
                    f"{n_total_soil - n_ok} fell back to template soil"
                )
        if self._cancelled:
            self.finished.emit({})
            return

        # ── Phase 2d: Run EPIC in parallel ────────────────────────────────

        self.log_msg.emit(
            f"\nPhase 2d: Running EPIC0810 ({n_workers} parallel workers)..."
        )
        results   = {}
        completed = 0

        worker_args = [
            (pt_id, rd, exe_path, timeout, iyr)
            for pt_id, (rd, lat, lon) in run_dirs.items()
        ]

        year_mismatch_warned = False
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
                pct = 25 + int(completed / len(worker_args) * 65)

                if err:
                    self.log_msg.emit(f"  FAIL {pt_id}: {err}")
                elif stats and stats["n_years"] > 0:
                    results[pt_id] = stats
                    results[pt_id]["lat"] = run_dirs[pt_id][1]
                    results[pt_id]["lon"] = run_dirs[pt_id][2]
                    # Extensive (per-pixel total) production, computed once
                    # here at the single canonical pixel_area_ha - stored
                    # on the result itself so the UI table, CSV export,
                    # and rasters all read the same number instead of each
                    # recomputing it independently.
                    results[pt_id]["yield_production_kg"] = (
                        stats["mean"] * pixel_area_ha * 1000.0
                    )
                    results[pt_id]["biomass_production_kg"] = (
                        stats["biom_mean"] * pixel_area_ha * 1000.0
                    )
                    results[pt_id]["pixel_area_ha"] = pixel_area_ha
                    if stats.get("year_mismatch") and not year_mismatch_warned:
                        year_mismatch_warned = True
                        self.log_msg.emit(
                            f"  WARNING: ACY output years {stats.get('years_seen')} "
                            f"do not match requested start year {iyr}. "
                            f"EPICCONT.DAT NBYR/IYR patch likely did not take "
                            f"effect for this engine build - check the "
                            f"'write_epiccont' warning above and verify "
                            f"EPICCONT.DAT's format manually."
                        )
                else:
                    self.log_msg.emit(f"  FAIL {pt_id}: no output")

                if completed % max(1, len(worker_args) // 20) == 0 or \
                   completed == len(worker_args):
                    self.progress.emit(
                        pct,
                        f"EPIC: {completed}/{len(worker_args)} points done"
                    )

        # ── Phase 3: Write outputs ─────────────────────────────────────────

        self.log_msg.emit(f"\nPhase 3: Writing outputs ({len(results)} points)...")
        self.progress.emit(92, "Writing CSV and rasters...")

        if results:
            self._write_summary_csv(results, out_dir, pixel_area_ha)
            self._write_annual_csv(results, out_dir)
            self._write_roi_summary_csv(results, out_dir, roi_area_ha, pixel_area_ha)
            self._write_rasters(results, out_dir, res_lat, res_lon, pixel_area_ha)
            self._write_annual_rasters(results, out_dir, res_lat, res_lon, sim_start, sim_end)
            self._copy_acy_files(results, run_dirs, out_dir)

        self.progress.emit(100, f"Done - {len(results)}/{n_total} points succeeded")
        self.log_msg.emit("=" * 50)
        self.log_msg.emit(f"Complete: {len(results)}/{n_total} grid points simulated")
        if results:
            import statistics
            mean_yield = statistics.mean(s["mean"] for s in results.values())
            total_production_t = mean_yield * roi_area_ha
            self.log_msg.emit(
                f"ROI area: {roi_area_ha:,.2f} ha  |  "
                f"Mean simulated yield: {mean_yield:.2f} t/ha  |  "
                f"Estimated total production: {total_production_t:,.1f} t"
            )
            self.log_msg.emit(
                "(Total production = mean yield x ROI area - this is the "
                "figure to compare against district/state production "
                "statistics, if reported as a total rather than per-ha rate.)"
            )
        self.log_msg.emit(f"Output folder: {out_dir}")
        self.finished.emit(results)

    # ── CSV outputs ────────────────────────────────────────────────────────

    @staticmethod
    def _write_summary_csv(results, out_dir, pixel_area_ha):
        import csv
        path = os.path.join(out_dir, "yield_summary.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "point_id", "lat", "lon",
                "mean_yield_t_ha", "std", "min", "max", "cv_pct", "n_years",
                "biomass_t_ha", "harvest_index", "n_yield_kg_ha", "p_yield_kg_ha",
                "water_use_eff_kg_mm", "avail_water_mm", "rainfall_mm",
                "runoff_mm", "irrigation_applied_mm", "production_cost_usd_ha",
                "water_stress", "n_stress", "p_stress",
                "temp_stress", "aeration_stress",
                # Extensive (per-pixel total) quantities - each equals this
                # point's own value in yield_production_kg_*.tif /
                # biomass_production_kg_*.tif rasters. mean_yield_t_ha above
                # is an INTENSITY (rate, same units regardless of pixel
                # size); these two are the EXTENSIVE total for this point's
                # own pixel_area_ha - see docs/OUTPUTS.md.
                "yield_production_kg", "biomass_production_kg",
                "pixel_area_ha",
            ])
            for pid, s in sorted(results.items()):
                w.writerow([
                    pid, round(s.get("lat", 0), 5), round(s.get("lon", 0), 5),
                    s["mean"], s["std"], s["min"], s["max"],
                    s["cv_pct"], s["n_years"],
                    s["biom_mean"], s["hi_mean"], s["yln_mean"], s["ylp_mean"],
                    s["wuef_mean"], s["caw_mean"], s["rain_mean"],
                    s["runoff_mean"], s["irga_mean"], s["cost_mean"],
                    s["ws_mean"], s["ns_mean"], s["ps_mean"],
                    s["ts_mean"], s["as_mean"],
                    round(s.get("yield_production_kg", s["mean"] * pixel_area_ha * 1000.0), 1),
                    round(s.get("biomass_production_kg", s["biom_mean"] * pixel_area_ha * 1000.0), 1),
                    round(s.get("pixel_area_ha", pixel_area_ha), 4),
                ])

    @staticmethod
    def _write_roi_summary_csv(results, out_dir, roi_area_ha, pixel_area_ha):
        """
        One-row ROI-level totals - the extensive (total production, kg/t)
        counterpart to yield_summary.csv's per-point intensity (t/ha)
        values. Sums each point's own production_kg (mean_yield x this
        point's pixel_area_ha), so the total here reconciles with summing
        the yield_production_kg_*.tif / biomass_production_kg_*.tif
        rasters directly - not a separate mean-x-area shortcut that could
        diverge from the per-pixel rasters on an irregular ROI boundary.
        """
        import csv
        import statistics
        path = os.path.join(out_dir, "roi_summary.csv")

        n_points = len(results)
        mean_yield_t_ha = statistics.mean(s["mean"] for s in results.values())
        mean_biomass_t_ha = statistics.mean(s["biom_mean"] for s in results.values())
        total_yield_kg = sum(
            s.get("yield_production_kg", s["mean"] * pixel_area_ha * 1000.0)
            for s in results.values()
        )
        total_biomass_kg = sum(
            s.get("biomass_production_kg", s["biom_mean"] * pixel_area_ha * 1000.0)
            for s in results.values()
        )
        sampled_area_ha = n_points * pixel_area_ha

        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["metric", "value", "unit"])
            w.writerow(["roi_area_ha", round(roi_area_ha, 2), "ha"])
            w.writerow(["n_grid_points", n_points, "count"])
            w.writerow(["pixel_area_ha", round(pixel_area_ha, 4), "ha per point"])
            w.writerow(["sampled_area_ha", round(sampled_area_ha, 2),
                        "ha (n_grid_points x pixel_area_ha)"])
            w.writerow(["mean_yield_intensity", round(mean_yield_t_ha, 3), "t/ha"])
            w.writerow(["mean_biomass_intensity", round(mean_biomass_t_ha, 3), "t/ha"])
            w.writerow(["total_yield_production", round(total_yield_kg, 1), "kg"])
            w.writerow(["total_yield_production", round(total_yield_kg / 1000.0, 2), "t"])
            w.writerow(["total_biomass_production", round(total_biomass_kg, 1), "kg"])
            w.writerow(["total_biomass_production", round(total_biomass_kg / 1000.0, 2), "t"])
            w.writerow([
                "note", "", (
                    "total_* rows = sum of per-point production_kg "
                    "(mean_yield_t_ha x pixel_area_ha x 1000), matching a "
                    "direct sum of the *_production_kg.tif rasters. If "
                    "sampled_area_ha differs noticeably from roi_area_ha, "
                    "grid resolution is coarse relative to ROI shape - "
                    "totals are still computed from actual sampled points, "
                    "not scaled up to the full ROI area."
                )
            ])

    @staticmethod
    def _write_annual_csv(results, out_dir):
        import csv
        path = os.path.join(out_dir, "yield_annual.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "point_id", "year", "yield_t_ha", "biomass_t_ha", "harvest_index",
                "n_yield_kg_ha", "p_yield_kg_ha",
                "avail_water_mm", "rainfall_mm", "runoff_mm",
                "irrigation_applied_mm", "production_cost_usd_ha",
                "water_stress", "n_stress", "p_stress",
                "temp_stress", "aeration_stress", "harv_date"
            ])
            for pid, s in sorted(results.items()):
                for r in s.get("records", []):
                    w.writerow([
                        pid, r["year"], r["yield"], r["biom"], r["hi"],
                        r["yln"], r["ylp"],
                        r["caw"], r["rain"], r["runoff"],
                        r["irga"], r["cost"],
                        r["ws"], r["ns"], r["ps"],
                        r["ts"], r["as_"], r["harv"]
                    ])

    # ── Raster outputs ─────────────────────────────────────────────────────

    def _write_rasters(self, results, out_dir, res_lat, res_lon, pixel_area_ha):
        """
        Write 14 GeoTIFF rasters. Each pixel = one EPIC simulation.
        No interpolation - direct grid-to-raster mapping.
        Failed points filled by nearest-neighbour from surrounding points.

        pixel_area_ha is passed in from run() (computed once, from the
        actual grid points) rather than recomputed here, so the
        production_kg rasters and yield_summary.csv / roi_summary.csv
        always agree on the exact same per-pixel area - see the comment
        at its computation site in run() for why this matters.
        """
        if not results:
            return
        try:
            import numpy as np
            from osgeo import gdal, osr

            lats = [s["lat"] for s in results.values()]
            lons = [s["lon"] for s in results.values()]

            # Build coordinate-to-index mapping
            unique_lats = sorted(set(round(la, 6) for la in lats))
            unique_lons = sorted(set(round(lo, 6) for lo in lons))
            nrows = len(unique_lats)
            ncols = len(unique_lons)

            lat_idx = {la: i for i, la in enumerate(reversed(unique_lats))}
            lon_idx = {lo: i for i, lo in enumerate(unique_lons)}

            lat_min = min(lats) - res_lat / 2
            lat_max = max(lats) + res_lat / 2
            lon_min = min(lons) - res_lon / 2

            def make_grid(key):
                grid = np.full((nrows, ncols), np.nan, dtype=np.float32)
                for s in results.values():
                    r = lat_idx.get(round(s["lat"], 6))
                    c = lon_idx.get(round(s["lon"], 6))
                    if r is not None and c is not None:
                        grid[r, c] = s[key]
                # Fill NaN with nearest neighbour if any points failed
                if np.any(np.isnan(grid)) and not np.all(np.isnan(grid)):
                    try:
                        from scipy.interpolate import griddata
                        valid   = ~np.isnan(grid)
                        pts     = np.column_stack(np.where(valid))
                        vals    = grid[valid]
                        missing = np.column_stack(np.where(~valid))
                        if len(pts) > 0 and len(missing) > 0:
                            grid[~valid] = griddata(
                                pts, vals, missing, method="nearest"
                            )
                    except Exception:
                        pass
                return grid

            def write_tif(grid, fname):
                path = os.path.join(out_dir, fname)
                drv  = gdal.GetDriverByName("GTiff")
                ds   = drv.Create(
                    path, ncols, nrows, 1, gdal.GDT_Float32,
                    options=["COMPRESS=LZW", "TILED=YES"]
                )
                ds.SetGeoTransform((lon_min, res_lon, 0, lat_max, 0, -res_lat))
                srs = osr.SpatialReference()
                srs.ImportFromEPSG(4326)
                ds.SetProjection(srs.ExportToWkt())
                band = ds.GetRasterBand(1)
                band.WriteArray(grid)
                band.SetNoDataValue(-9999.0)
                band.ComputeStatistics(False)
                ds.FlushCache()

            # Period covered by these rasters, so filenames are unambiguous
            # about the multi-year MEAN they represent (see also
            # _write_annual_rasters for one raster per individual year).
            all_years = sorted({
                r["year"] for s in results.values() for r in s.get("records", [])
            })
            period_tag = (
                f"{all_years[0]}-{all_years[-1]}" if all_years else "period"
            )

            raster_outputs = [
                (f"yield_mean_{period_tag}.tif",         "mean"),
                (f"yield_stdev_{period_tag}.tif",        "std"),
                (f"biomass_mean_{period_tag}.tif",       "biom_mean"),
                (f"harvest_index_{period_tag}.tif",      "hi_mean"),
                (f"n_in_yield_{period_tag}.tif",         "yln_mean"),
                (f"p_in_yield_{period_tag}.tif",         "ylp_mean"),
                (f"water_use_eff_{period_tag}.tif",      "wuef_mean"),
                (f"avail_water_mm_{period_tag}.tif",     "caw_mean"),
                (f"rainfall_mm_{period_tag}.tif",        "rain_mean"),
                (f"runoff_mm_{period_tag}.tif",          "runoff_mean"),
                (f"irrigation_applied_mm_{period_tag}.tif", "irga_mean"),
                (f"production_cost_usd_ha_{period_tag}.tif", "cost_mean"),
                (f"stress_water_{period_tag}.tif",       "ws_mean"),
                (f"stress_nitrogen_{period_tag}.tif",    "ns_mean"),
                (f"stress_phosphorus_{period_tag}.tif",  "ps_mean"),
                (f"stress_temp_{period_tag}.tif",        "ts_mean"),
                (f"stress_aeration_{period_tag}.tif",    "as_mean"),
            ]
            # NOTE: there is deliberately no "soil_erosion" raster anymore.
            # EPIC0810's ACY output (what this plugin parses) does not
            # contain a real soil-erosion column - the previous version of
            # this list wrote one anyway by mislabeling COST (production
            # cost, $/ha) as erosion (t/ha). Real erosion (MUST/MUSI) lives
            # in the .ANN output file, which isn't currently produced by
            # this engine's print-control settings. Add that here only
            # after EPICCONT.DAT's print flags are confirmed to emit .ANN
            # and a matching parser is written for it.

            for fname, key in raster_outputs:
                write_tif(make_grid(key), fname)

            # ── Total production rasters (EXTENSIVE quantity, kg per pixel) ──
            # The rasters above are INTENSITY values (t/ha) - correctly the
            # SAME number regardless of pixel size, since they represent a
            # rate, not a total. Summing them directly does not give a
            # meaningful ROI total. These additional rasters instead give
            # each pixel's own actual production in kg, computed as
            # intensity (t/ha) x this pixel's real ground area (ha) x 1000.
            # Summing ALL pixels of THESE rasters directly equals the ROI's
            # total production in kg - exactly the "sum the raster to get
            # the regional total" workflow requested, without needing any
            # further area-weighting afterward.
            # NOTE: pixel_area_ha is the value passed into this method from
            # run() - NOT recomputed here - so it is guaranteed identical
            # to the value used in yield_summary.csv / roi_summary.csv.
            # Read each point's own pre-computed production_kg field
            # (set once, in run(), at the same time as pixel_area_ha) so
            # these rasters are pixel-identical to the CSV columns rather
            # than a second independent calculation of the same thing.

            def make_production_grid(production_key, fallback_intensity_key):
                grid = np.full((nrows, ncols), np.nan, dtype=np.float32)
                for s in results.values():
                    r = lat_idx.get(round(s["lat"], 6))
                    c = lon_idx.get(round(s["lon"], 6))
                    if r is not None and c is not None:
                        grid[r, c] = s.get(
                            production_key,
                            s[fallback_intensity_key] * pixel_area_ha * 1000.0,
                        )
                if np.any(np.isnan(grid)) and not np.all(np.isnan(grid)):
                    try:
                        from scipy.interpolate import griddata
                        valid   = ~np.isnan(grid)
                        pts     = np.column_stack(np.where(valid))
                        vals    = grid[valid]
                        missing = np.column_stack(np.where(~valid))
                        if len(pts) > 0 and len(missing) > 0:
                            grid[~valid] = griddata(
                                pts, vals, missing, method="nearest"
                            )
                    except Exception:
                        pass
                return grid

            write_tif(make_production_grid("yield_production_kg", "mean"), f"yield_production_kg_{period_tag}.tif")
            write_tif(make_production_grid("biomass_production_kg", "biom_mean"), f"biomass_production_kg_{period_tag}.tif")

            total_yield_kg = np.nansum(make_production_grid("yield_production_kg", "mean"))
            self.log_msg.emit(
                f"  Pixel area used for production rasters: {pixel_area_ha:.4f} ha "
                f"(same value as in yield_summary.csv / roi_summary.csv)"
            )
            self.log_msg.emit(
                f"  Sum of yield_production_kg raster: {total_yield_kg:,.1f} kg "
                f"({total_yield_kg/1000:,.2f} t) - should match "
                f"'Estimated total production' reported at run completion, "
                f"within rounding."
            )

            self.log_msg.emit(
                f"  Written {len(raster_outputs) + 2} period-mean GeoTIFF "
                f"rasters ({period_tag}) to {out_dir}"
            )

        except Exception as e:
            self.log_msg.emit(f"  WARNING: Raster generation failed: {e}")

    def _write_annual_rasters(self, results, out_dir, res_lat, res_lon,
                               sim_start, sim_end):
        """
        Write one yield + one biomass GeoTIFF PER SIMULATED YEAR, e.g.
        yield_2016.tif, yield_2017.tif, ... yield_2020.tif - so it's
        unambiguous which output corresponds to which year of a multi-year
        simulation period, instead of only ever seeing a single blended
        multi-year mean.
        """
        if not results:
            return
        try:
            import numpy as np
            from osgeo import gdal, osr

            lats = [s["lat"] for s in results.values()]
            lons = [s["lon"] for s in results.values()]
            unique_lats = sorted(set(round(la, 6) for la in lats))
            unique_lons = sorted(set(round(lo, 6) for lo in lons))
            nrows = len(unique_lats)
            ncols = len(unique_lons)
            lat_idx = {la: i for i, la in enumerate(reversed(unique_lats))}
            lon_idx = {lo: i for i, lo in enumerate(unique_lons)}
            lat_max = max(lats) + res_lat / 2
            lon_min = min(lons) - res_lon / 2

            srs = osr.SpatialReference()
            srs.ImportFromEPSG(4326)

            years_dir = os.path.join(out_dir, "annual_rasters")
            os.makedirs(years_dir, exist_ok=True)

            def grid_for_year(year, value_key):
                grid = np.full((nrows, ncols), np.nan, dtype=np.float32)
                for s in results.values():
                    r = lat_idx.get(round(s["lat"], 6))
                    c = lon_idx.get(round(s["lon"], 6))
                    if r is None or c is None:
                        continue
                    rec = next(
                        (rr for rr in s.get("records", []) if rr["year"] == year),
                        None
                    )
                    if rec is not None:
                        grid[r, c] = rec[value_key]
                return grid

            def write(grid, fname):
                path = os.path.join(years_dir, fname)
                drv  = gdal.GetDriverByName("GTiff")
                ds   = drv.Create(
                    path, ncols, nrows, 1, gdal.GDT_Float32,
                    options=["COMPRESS=LZW", "TILED=YES"]
                )
                ds.SetGeoTransform((lon_min, res_lon, 0, lat_max, 0, -res_lat))
                ds.SetProjection(srs.ExportToWkt())
                band = ds.GetRasterBand(1)
                band.WriteArray(grid)
                band.SetNoDataValue(-9999.0)
                band.ComputeStatistics(False)
                ds.FlushCache()

            n_written = 0
            for year in range(sim_start, sim_end + 1):
                write(grid_for_year(year, "yield"), f"yield_{year}.tif")
                write(grid_for_year(year, "biom"),   f"biomass_{year}.tif")
                n_written += 2

            self.log_msg.emit(
                f"  Written {n_written} per-year rasters ({sim_start}-{sim_end}) "
                f"to {years_dir}/"
            )
        except Exception as e:
            self.log_msg.emit(f"  WARNING: Per-year raster generation failed: {e}")

    def _copy_acy_files(self, results, run_dirs, out_dir):
        raw_dir = os.path.join(out_dir, "raw_acy")
        os.makedirs(raw_dir, exist_ok=True)
        count = 0
        for pid in results:
            if pid in run_dirs:
                src = os.path.join(run_dirs[pid][0], "EPIC0810.ACY")
                if os.path.exists(src):
                    shutil.copy2(src, os.path.join(raw_dir, f"{pid}.ACY"))
                    count += 1
        if count:
            self.log_msg.emit(f"  Copied {count} ACY files to raw_acy/")

    @staticmethod
    def _get_id(feat, id_field):
        if id_field:
            idx = feat.fields().indexOf(id_field)
            if idx >= 0:
                val = feat[id_field]
                if val:
                    return str(val).strip().replace(" ", "_")
        return str(feat.id())
