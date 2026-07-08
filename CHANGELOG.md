# Changelog

## v2.1.4

- **Fixed a real crash introduced in v2.1.3**: `_write_annual_csv`'s
  method body had been accidentally merged into `_write_roi_summary_csv`
  during that update (lost its own `@staticmethod`/`def` header), so
  `yield_annual.csv` was never written and every full grid run crashed
  at Phase 3 with `AttributeError: 'BatchRunner' object has no attribute
  '_write_annual_csv'`. Split back into two proper methods and verified
  at runtime (not just compiled) that all three CSV writers - summary,
  annual, and ROI - now run correctly end-to-end.
- **Fixed GEE auto-install actually launching a second QGIS window**:
  the previous automatic `pip install earthengine-api` used
  `subprocess.run([sys.executable, '-m', 'pip', ...])`, which is the
  standard approach most QGIS plugins use - but on this QGIS 3.44 LTR
  Windows build, `sys.executable` reports the QGIS GUI binary itself
  (`qgis-ltr-bin.exe`), not a real Python interpreter. Running that
  binary with pip's arguments doesn't invoke pip - QGIS's own argument
  parser instead tried to open "pip", "install", "earthengine-api" as
  data source files, popping up a second QGIS window full of "Invalid
  Data Source" errors. Replaced with `core/dependency_check.install_package()`,
  which calls pip's internal API in-process (no subprocess, no
  sys.executable ambiguity at all) - verified this actually invokes pip
  and returns a proper success/failure result instead of spawning
  anything.
- **Added a raster checklist to Tab 5** (Outputs), matching the existing
  Hi-Res tab pattern: "Refresh list from output folder" populates a
  checkable list of every `.tif` in the output folder (yield_mean/
  biomass_mean pre-checked by default), and "Load CHECKED rasters into
  QGIS canvas" loads only the ones you've ticked - for when you don't
  want all 16+ rasters cluttering the canvas at once. The original
  "Load all rasters" button is unchanged and still available alongside it.

## v2.1.3

- **Fixed "Install from ZIP" failure** (`ModuleNotFoundError: No module
  named 'GeoEPIC_Apple-main/epic_kashmir_apple'`): GitHub's own
  "Download ZIP" wraps the repo in a `<repo>-main/` folder, which QGIS's
  installer can't handle - it needs `epic_kashmir_apple/` at the zip's
  top level. Added a correctly-structured, pre-built zip at
  `dist/epic_kashmir_apple_v2.1.2.zip` and updated README with the
  correct install method. Verified by simulating QGIS's own package
  resolution against both the old (broken) and new (fixed) zip layouts.
- **Automated Google Earth Engine setup**: previously, a missing
  `earthengine-api` package required the user to open the QGIS Python
  Console and manually type/run a `pip install` command themselves -
  "a hassle for people who do not know code," as reported. Both GEE
  entry points (Tab 0 authentication, Tab 6 "Test GEE connection") now
  install the package automatically via `subprocess` the moment it's
  needed, with a progress message, and continue straight into browser
  authentication - no code, console, or manual commands required from
  the user at all.
- **Fixed unit inconsistency between CSV and rasters**: `yield_summary.csv`
  previously only reported intensity values (t/ha), while
  `*_production_kg.tif` rasters reported extensive totals (kg) for the
  same parameters - with no way to cross-check one against the other, or
  to get an ROI-level total anywhere except by loading rasters into
  QGIS. Added `yield_production_kg` / `biomass_production_kg` columns to
  `yield_summary.csv` (and the on-screen results table / its CSV
  export), and a new `roi_summary.csv` giving one-row ROI-level totals
  (mean intensity in t/ha, total production in both kg and t). All three
  outputs (CSV, table, rasters) now compute production_kg from the exact
  same per-point value, set once in `run()`, instead of three separate
  calculations that could silently drift apart. Verified with a
  synthetic 2-point grid: per-point kg values, their sum, and the
  reported ROI total all reconcile exactly.

## v2.1.2

- Wired `ENGINE_SOURCE_URL` to the published GitHub Release asset
  (`engine-v1.0` / `epic_kashmir_engine.zip`). Tab 1's "Engine download
  URL" field now defaults correctly out of the box - a fresh clone +
  fresh QGIS install can click "Download / verify engine folder" and get
  a working engine with no manual configuration.
- Verified live end-to-end: downloaded the actual release asset over
  the network through `engine_bootstrap.ensure_engine()`, confirmed the
  `EPIC_KASHMIR/` wrapper folder is correctly flattened, confirmed all
  10 required engine files are present, and confirmed `EPIC0810.exe`'s
  MD5 checksum matches the original upload exactly (no corruption in
  the create-release / upload / download round trip).

## v2.1.1

- Fixed a crash-on-load risk: `pandas`/`requests` were imported at
  module top-level in a chain reachable from plugin enable time, so a
  QGIS install missing either package failed to load the plugin with a
  raw traceback. Imports are now deferred to first use, with a friendly
  dependency-check message (exact `pip install` command included) shown
  instead if something's missing. Verified end-to-end: enabling the
  plugin, downloading/extracting/flattening the real engine.zip via
  `engine_bootstrap.ensure_engine()`, and opening the dialog were all
  simulated against a fresh plugin_dir with no crashes.

## v2.1.0 (current)

- Added GEE authentication tab (Tab 0) with one-click browser auth flow
  and persisted "already authenticated" state.
- Added automated engine-folder download from GitHub (Tab 1), so the
  plugin works as a single pipeline after `git clone` without any
  terminal commands.
- Added per-point ISRIC SoilGrids fetching (and user-supplied soil
  raster support) replacing the previous single-template soil for every
  grid point.
- Added Hybrid auto-irrigation mode (previously the engine was
  hard-wired 100% rainfed), with the full BIR/implement/site-type/
  application-size parameter set exposed and documented.
- Added Hi-Res Rasters tab: Sentinel-2 spectral downscaling of any
  output raster to ~10 m via GEE (primary) or Copernicus Data Space
  (fallback), with NDVI-weighting (Option A) and regression (Option B)
  methods, auto index-matching per parameter, and production/uncertainty
  companion rasters.
- Corrected a mislabeled output: the production-cost raster was
  previously mislabeled as soil erosion. EPIC0810's `.ACY` output has no
  genuine erosion column — this plugin does not produce an erosion
  raster.
- Simulation period (start/end year) is now fully user-configurable and
  patched directly into `EPICCONT.DAT` per run, rather than assuming a
  fixed internal baseline.
- Added calibration test-run system: N stratified random sample points
  (auto-sized from polygon area) validate calibration parameters in
  under two minutes before a full grid run.
- Added "Scale WA to observed yield" helper to back-calculate radiation
  use efficiency from a real observed yield figure.

## Earlier (pre-2.0, predecessor engine)

- Initial single-crop Kashmir apple grid simulation: ERA5-Land weather
  fetch, SRTM elevation lapse-rate correction, fixed engine-template
  soil, rainfed-only management, period-mean and per-year GeoTIFF
  outputs.
