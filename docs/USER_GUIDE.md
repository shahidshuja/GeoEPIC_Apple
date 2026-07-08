# User Guide

A tab-by-tab walkthrough of the plugin, in the order you'll actually use
it.

## Before you start

You need a working **EPIC engine folder** — `EPIC0810.exe` plus its
calibrated support files (soil template, crop.dat, OPC management file,
control files). See [`ENGINE_SETUP.md`](ENGINE_SETUP.md). Without this,
nothing else in the plugin can run.

## Tab 0 — GEE Auth (optional, one-time)

Only needed if you plan to use **Tab 6 (Hi-Res Rasters)** with Google
Earth Engine as the Sentinel-2 source. Enter a GEE cloud project ID (free
to create at https://code.earthengine.google.com) and click **Authenticate
Google Earth Engine** — a browser window opens for Google sign-in. Once
done, the tab locks itself; use **Reset / re-authenticate** to switch
accounts. If you skip this entirely, Hi-Res still works via the Copernicus
Data Space API fallback (no login required).

## Tab 1 — Input

1. **Orchard polygons:** pick an already-loaded vector layer, load one
   from a file (Shapefile/KML/GeoJSON/GPKG), draw one directly on the
   canvas, or use the current canvas extent as a rectangle. Multiple
   polygons are fine — all are included.
2. **ID field:** choose an attribute to label results by; leave blank to
   use QGIS feature IDs.
3. **Engine folder:** point at your prepared EPIC engine folder, or use
   **Download / verify engine folder** if it's hosted on GitHub (see
   [`ENGINE_SETUP.md`](ENGINE_SETUP.md) for hosting instructions).
4. **Output folder:** where results are written.

## Tab 2 — Settings

Set the **simulation period** first — this drives everything else
(weather fetch window defaults to match it automatically). Then:

- Pick a **grid resolution**. Start coarse (1000–2000 m) for a first pass
  over a large area; refine to 250–500 m once you've confirmed the
  calibration looks right.
- Decide **irrigation mode**. Hybrid (default) lets EPIC apply water only
  when the crop is actually stressed; Rainfed disables irrigation
  entirely.
- Decide **soil source**. ISRIC SoilGrids (default) gives free per-point
  global soil data; use your own rasters if you have better local soil
  survey data; use "engine template only" if you specifically want every
  point to share one soil profile.
- Adjust **parallel workers** and **timeout** to your machine — more
  workers finishes faster but uses more RAM/CPU simultaneously.

## Tab 3 — Calibration ⚠️ don't skip this

The defaults are the Kashmir Valley validated calibration — hover any
field to see its literature range and reasoning (also documented in full
in [`PARAMETERS.md`](PARAMETERS.md)).

**If you have a real observed yield** for your study area, enter it under
**Scale WA to observed yield** and click **Calculate WA from observed
yield** — this back-calculates a more realistic `WA` for your specific
orchard before running anything.

**Always run the calibration test** before the full grid simulation. It
runs the exact same simulation logic on a handful of stratified random
sample points (auto-sized to your polygon area) and finishes in under two
minutes. Check the resulting mean/std/min/max table against expectations
before committing to a full run that might take hours.

Use **Reset all to Kashmir validated defaults** at any point to undo
manual edits.

## Tab 4 — Run

Runs the full grid simulation across every point in your polygon(s) at the
chosen resolution. Progress bar and log show live status; cancel at any
time with the Cancel button. Runtime scales with polygon area ÷ grid
resolution² × simulation years — a coarse 2000 m grid over a large area
finishes in minutes; a 250 m grid over the same area can take hours.

## Tab 5 — Outputs

- **Results table:** every parameter, per grid point — export to CSV for
  external analysis.
- **Load all rasters into QGIS canvas:** one click to bring every output
  GeoTIFF into your map.
- **Open output folder:** jump straight to the files on disk.

See [`OUTPUTS.md`](OUTPUTS.md) for what every column and raster means.

## Tab 6 — Hi-Res Rasters (optional)

Run this **after** Tab 4 completes. It sharpens chosen output rasters from
your grid resolution down to ~10 m using Sentinel-2 spectral indices.

1. Set the GEE project ID (or leave blank for Copernicus fallback).
2. Set the imagery date range to your growing season peak (June–September
   for Kashmir apple) and a workable cloud-cover ceiling.
3. Click **Refresh from output folder** to list available rasters, then
   check the ones you want downscaled.
4. Choose Option A (fast, NDVI-weighted) and/or Option B (regression,
   needs `scikit-learn`).
5. Leave index selection on **Auto** unless you have a specific reason to
   force one spectral index for every parameter.
6. **Run spectral downscaling**, then check outputs in the results list
   and **Load selected hi-res rasters into QGIS canvas**.

See [`METHODOLOGY.md`](METHODOLOGY.md) for the science behind the two
methods.

## Typical first-run checklist

- [ ] Engine folder verified (`EPIC0810.exe` present)
- [ ] Polygon loaded/drawn
- [ ] Output folder set
- [ ] Simulation period set
- [ ] Grid resolution chosen (start coarse)
- [ ] Calibration reviewed — scaled to observed yield if available
- [ ] **Calibration test run completed and results look sane**
- [ ] Full grid run completed
- [ ] Outputs inspected in Tab 5 before drawing conclusions
- [ ] (optional) Hi-Res downscaling for presentation-quality maps

## Troubleshooting

- **"EPIC0810.exe not found"** — the engine folder path in Tab 1 doesn't
  contain the executable; re-check the path or re-run the download.
- **Simulation runs but rasters look identical across most of the area** —
  ERA5 weather resolution (~9 km) means points inside the same ERA5 cell
  only differ via elevation-driven temperature correction; this is
  expected at fine grid resolutions.
- **No Sentinel-2 scenes found in Hi-Res** — widen the date range or raise
  the max cloud cover percentage.
- **Irrigation never fires despite Hybrid mode** — check that the site
  irrigation type (IRR) isn't set to 0 (dryland); it's a second,
  independent switch from the BIR trigger (see
  [`PARAMETERS.md`](PARAMETERS.md)).
