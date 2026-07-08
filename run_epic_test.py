"""
run_epic_test.py
-----------------
Standalone, QGIS-free test harness for the EPIC Kashmir Apple plugin's core
simulation logic. Runs a SINGLE grid point end-to-end (ERA5 fetch -> lapse
rate correction -> DLY write -> EPICCONT.DAT patch -> EPIC0810.exe -> ACY
parse) using the exact same core/*.py modules the QGIS plugin imports.

WHY THIS EXISTS:
Reinstalling/reloading the QGIS plugin for every small change to
epic_utils.py / weather_fetcher.py / runner.py is slow. This script lets
you test that same code directly from a plain conda environment - no QGIS
install, no plugin reload, just `python run_epic_test.py ...`. Since
weather_fetcher.py's QGIS/Qt import is optional (falls back to a no-op
shim when qgis isn't importable), the exact same source files run
identically here and inside QGIS.

SETUP (one-time):
    conda create -n epic_test python=3.9 -y
    conda activate epic_test
    pip install requests pandas numpy

USAGE:
    python run_epic_test.py --engine "E:\\EPIC_KASHMIR" --lat 34.05 --lon 74.80 ^
        --sim-start 2016 --sim-end 2020 --out .\\test_out

    Add --verbose to also print the full ACY parse (all years).
    Add --skip-run to only write DLY/EPICCONT/sit and stop (inspect files
    by hand before actually invoking EPIC0810.exe).

This deliberately bypasses QGIS's polygon/grid-generation logic in
runner.py (which needs qgis.core for geometry) - it drives epic_utils.py
and weather_fetcher.py directly for one point, which is where the
DLY/EPICCONT/ACY correctness questions actually live.
"""

import os
import sys
import argparse
import shutil

# Make the plugin's core/ package importable without installing it or
# needing QGIS on the path - this file is expected to sit next to the
# epic_kashmir_apple/ folder (i.e. at the plugin repo root).
THIS_DIR   = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.join(THIS_DIR, "epic_kashmir_apple")
if PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, THIS_DIR)

from epic_kashmir_apple.core.weather_fetcher import WeatherFetcher
from epic_kashmir_apple.core.epic_utils import (
    write_sit, write_epiccont, calibrate_crop_dat, parse_acy, run_epic,
    enable_auto_irrigation, write_sol, read_sol_layer_depths,
)
from epic_kashmir_apple.core.soil_fetcher import SoilFetcher


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--engine", required=True, help="Path to EPIC engine folder")
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--sim-start", type=int, default=2016)
    ap.add_argument("--sim-end",   type=int, default=2020)
    ap.add_argument("--wx-start",  type=int, default=None,
                     help="ERA5 fetch start year (default: same as --sim-start)")
    ap.add_argument("--wx-end",    type=int, default=None,
                     help="ERA5 fetch end year (default: same as --sim-end)")
    ap.add_argument("--prcp-factor", type=float, default=0.206)
    ap.add_argument("--irrigation", choices=["rainfed", "hybrid"], default="rainfed",
                     help="rainfed = no change (default, matches current engine setup). "
                          "hybrid = enable EPIC's auto-irrigation trigger so water is "
                          "applied only when the crop becomes stressed, using --bir "
                          "and --implement-id.")
    ap.add_argument("--bir", type=float, default=0.6,
                     help="Auto-irrigation trigger (0-1 plant water-stress factor). "
                          "Higher = irrigates sooner/more readily. Only used with "
                          "--irrigation hybrid. NOT a validated value - a starting "
                          "assumption to test.")
    ap.add_argument("--implement-id", type=int, default=530,
                     help="TILL0810.dat implement ID to use for auto-irrigation "
                          "(default 530 = drip irrigation in this engine's till.dat). "
                          "Only used with --irrigation hybrid.")
    ap.add_argument("--irr-code", type=int, default=5,
                     help="EPIC.sit site-level irrigation type code: "
                          "0=dryland 1=sprinkler 2=furrow 3=fertigation 4=lagoon "
                          "5=drip. Must be nonzero for auto-irrigation to actually "
                          "occur, even with --bir set - a site flagged dryland (0) "
                          "appears to override BIR/IAUI. Default 5 (drip) matches "
                          "the default --implement-id 530.")
    ap.add_argument("--opc-file", default="KASH01.OPC",
                     help="Management/operation-schedule filename inside the engine "
                          "folder (only needed for --irrigation hybrid).")
    ap.add_argument("--armn", type=float, default=None,
                     help="Override MIN SINGLE APPL VOL (mm). The engine's default "
                          "(~200mm) is sized for large-field flood/furrow irrigation "
                          "and may be far too high for drip - if BIR=1.0 still shows "
                          "IRGA=0, try a realistic drip event size like 15-30mm here.")
    ap.add_argument("--armx", type=float, default=None,
                     help="Override MAX SINGLE APPL VOL (mm).")
    ap.add_argument("--vimx", type=float, default=None,
                     help="Override MAX ANNUAL VOL APPL TO A CROP (mm/yr).")
    ap.add_argument("--soil-source", choices=["template", "isric", "user"],
                     default="template",
                     help="template = engine's bundled .SOL unchanged (default, "
                          "matches all prior test harness runs). isric = fetch "
                          "real per-point ISRIC data for this single point. "
                          "user = sample your own rasters (needs --soil-* paths).")
    ap.add_argument("--sol-filename", default="EPIC.sol")
    ap.add_argument("--soil-ph", default=None, help="Path to pH raster (--soil-source user)")
    ap.add_argument("--soil-oc", default=None, help="Path to organic carbon raster")
    ap.add_argument("--soil-ec", default=None, help="Path to EC raster")
    ap.add_argument("--soil-bd", default=None, help="Path to bulk density raster")
    ap.add_argument("--soil-n",  default=None, help="Path to nitrogen raster")
    ap.add_argument("--soil-p",  default=None, help="Path to phosphorus raster")
    ap.add_argument("--soil-k",  default=None, help="Path to potassium raster")
    ap.add_argument("--soil-texture", default=None, help="Path to USDA texture-class raster")
    ap.add_argument("--out", default="./test_out")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--skip-run", action="store_true",
                     help="Write input files but don't invoke EPIC0810.exe")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    engine = os.path.abspath(args.engine)
    exe_path = os.path.join(engine, "EPIC0810.exe")
    if not os.path.isdir(engine):
        print(f"ERROR: engine folder not found: {engine}")
        sys.exit(1)
    if not args.skip_run and not os.path.exists(exe_path):
        print(f"ERROR: EPIC0810.exe not found in: {engine}")
        sys.exit(1)

    sim_start, sim_end = args.sim_start, args.sim_end
    if sim_end < sim_start:
        sim_start, sim_end = sim_end, sim_start
    nbyr, iyr = sim_end - sim_start + 1, sim_start
    wx_start = args.wx_start if args.wx_start is not None else sim_start
    wx_end   = args.wx_end   if args.wx_end   is not None else sim_end

    print("=" * 60)
    print(f"Engine:            {engine}")
    print(f"Point:              lat={args.lat}, lon={args.lon}")
    print(f"Simulation period:  {sim_start}-{sim_end}  (nbyr={nbyr}, iyr={iyr})")
    print(f"ERA5 fetch window:  {wx_start}-{wx_end}")
    print("=" * 60)

    run_dir = os.path.abspath(args.out)
    os.makedirs(run_dir, exist_ok=True)

    wx = WeatherFetcher()
    wx.log_msg.connect(lambda m: print(f"  [wx] {m}"))

    print("\n[1/5] Fetching ERA5 weather...")
    wx.prefetch_cells([("p0", args.lat, args.lon)], wx_start, wx_end)

    print("\n[2/5] Fetching SRTM elevation...")
    wx.fetch_elevations([("p0", args.lat, args.lon)])

    print("\n[3/5] Copying engine files + writing DLY/EPICCONT/sit...")
    for fname in os.listdir(engine):
        src = os.path.join(engine, fname)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(run_dir, fname))

    dly_path = os.path.join(run_dir, "TX0832.DLY")
    ok = wx.write_dly_from_cache(
        args.lat, args.lon, wx_start, wx_end, dly_path,
        prcp_factor=args.prcp_factor, nbyr=nbyr, iyr=iyr,
    )
    if not ok:
        print("ERROR: failed to write DLY file (no weather data)")
        sys.exit(1)
    print(f"  Wrote {dly_path}")

    # Show exactly what's in EPICCONT.DAT before and after patching -
    # this is the key diagnostic for "why did it simulate the wrong years".
    orig_cont = os.path.join(engine, "EPICCONT.DAT")
    if os.path.exists(orig_cont):
        with open(orig_cont) as f:
            print(f"  EPICCONT.DAT BEFORE (line 1): {f.readline().rstrip()!r}")

    cont_ok, cont_err = write_epiccont(run_dir, engine, nbyr, iyr)
    if not cont_ok:
        print(f"  *** EPICCONT.DAT PATCH FAILED: {cont_err} ***")
        print("  Simulation will run with the ENGINE'S DEFAULT years, not "
              "the ones requested above - this is almost certainly why "
              "output years don't match what you asked for.")
    else:
        with open(os.path.join(run_dir, "EPICCONT.DAT")) as f:
            print(f"  EPICCONT.DAT AFTER  (line 1): {f.readline().rstrip()!r}")

    write_sit(run_dir, args.lat, args.lon, engine)

    print("\n[soil] Setting up soil profile...")
    soil_profile = None
    if args.soil_source == "isric":
        print(f"  Fetching ISRIC (bulk WCS, single-point bbox) for ({args.lat},{args.lon})...")
        sf = SoilFetcher(log_callback=lambda m: print(f"  {m}"))
        template_depths = read_sol_layer_depths(engine, args.sol_filename)
        # Small bbox around the single test point - same bulk-download-then
        # -sample-locally approach the actual plugin uses for a whole
        # polygon, just sized for one point here.
        # download_isric_area() adds its own buffer internally, so pass the
        # single point as a zero-size bbox here rather than double-buffering.
        bbox = (args.lon, args.lat, args.lon, args.lat)
        soil_cache_dir = os.path.join(run_dir, "_isric_cache")
        area_rasters = sf.fetch_isric_bulk(bbox, soil_cache_dir)
        if area_rasters and template_depths:
            soil_profile = sf.sample_isric_bulk(args.lat, args.lon, template_depths)
        if not soil_profile:
            print("  ISRIC fetch failed - using template soil.")
    elif args.soil_source == "user":
        sf = SoilFetcher(log_callback=lambda m: print(f"  {m}"))
        raster_paths = {
            "ph": args.soil_ph, "oc": args.soil_oc, "ec": args.soil_ec,
            "bd": args.soil_bd, "n": args.soil_n, "p": args.soil_p,
            "k": args.soil_k, "texture": args.soil_texture,
        }
        soil_profile = sf.sample_user_rasters(args.lat, args.lon, raster_paths)
        if soil_profile is None:
            print("  No user soil raster values sampled - using template soil.")
    else:
        print("  Using engine template soil unchanged.")

    if soil_profile:
        print(f"  Soil properties overridden: {list(soil_profile.keys())}")
        for var, vals in soil_profile.items():
            vals_str = vals if isinstance(vals, (list, tuple)) else [vals]
            print(f"    {var}: {[round(v,3) if isinstance(v,(int,float)) else v for v in vals_str]}")

    sol_ok, sol_err = write_sol(run_dir, engine, soil_profile=soil_profile,
                                 sol_filename=args.sol_filename)
    if not sol_ok:
        print(f"  *** SOIL WRITE FAILED: {sol_err} ***")

    calibrate_crop_dat(run_dir, {})

    if args.irrigation == "hybrid":
        irr_ok, irr_msg = enable_auto_irrigation(
            run_dir, engine, args.opc_file,
            bir=args.bir, implement_id=args.implement_id, irr_code=args.irr_code,
            armn=args.armn, armx=args.armx, vimx=args.vimx,
        )
        if irr_ok:
            print(f"  {irr_msg}")
        else:
            print(f"  *** AUTO-IRRIGATION SETUP FAILED: {irr_msg} ***")
            print("  Simulation will proceed rainfed - EPICCONT.DAT/OPC layout "
                  "may differ from the confirmed format for this engine build.")

    acy = os.path.join(run_dir, "EPIC0810.ACY")
    if not os.path.exists(acy) or os.path.getsize(acy) == 0:
        open(acy, "w").close()

    if args.skip_run:
        print(f"\n--skip-run set: input files written to {run_dir}, stopping "
              f"before EPIC0810.exe. Inspect them by hand, then re-run "
              f"without --skip-run.")
        return

    print("\n[4/5] Running EPIC0810.exe...")
    pt_id, stats, err = run_epic(("p0", run_dir, exe_path, args.timeout, iyr))

    print("\n[5/5] Results:")
    if err:
        print(f"  FAILED: {err}")
        sys.exit(1)
    if stats is None:
        print("  FAILED: no stats parsed from ACY")
        sys.exit(1)

    print(f"  Years actually in ACY output: {stats['years_seen']}")
    print(f"  Requested start year (iyr):   {iyr}")
    if stats.get("year_mismatch"):
        print("  *** MISMATCH: ACY years do NOT match the requested "
              "simulation period - EPICCONT.DAT patch did not take "
              "effect for this engine build. ***")
    else:
        print("  OK: ACY years match the requested start year.")

    print(f"\n  Mean yield:   {stats['mean']:.3f} t/ha  (std={stats['std']:.3f}, "
          f"n_years={stats['n_years']})")
    print(f"  Mean biomass: {stats['biom_mean']:.3f} t/ha")
    print(f"  Mean irrigation applied: {stats['irga_mean']:.1f} mm/yr")

    if args.verbose:
        print("\n  Full per-year records (parsed):")
        for r in stats["records"]:
            print(
                f"    {r['year']}: yield={r['yield']:.3f}  biom={r['biom']:.3f}  "
                f"irga={r['irga']:.1f}mm  "
                f"| stress water={r['ws']:.1f} N={r['ns']:.1f} P={r['ps']:.1f} "
                f"temp={r['ts']:.1f} aeration={r['as_']:.1f}  "
                f"| avail_water={r['caw']:.1f}mm rain={r['rain']:.1f}mm "
                f"runoff={r['runoff']:.1f}mm"
            )

        # Raw ACY lines too - if you run this once with --irrigation rainfed
        # and once with --irrigation hybrid (same point/years) and diff the
        # two dumps, whichever column changes from ~0 to a nonzero mm value
        # is IRGA (irrigation applied) - more reliable than trusting a
        # guessed column index, given EPICCONT.DAT/OPC already taught us
        # the manual's abstract column numbers don't always match the real
        # file for this engine build.
        print("\n  Raw ACY lines (for comparing rainfed vs hybrid column-by-column):")
        with open(acy) as f:
            for line in f:
                if line.strip():
                    print(f"    {line.rstrip()}")

    print(f"\nAll files written to: {run_dir}")


if __name__ == "__main__":
    main()
