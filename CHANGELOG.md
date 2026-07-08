# Changelog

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
