# Output Reference

Everything the plugin produces after a run, and what each column/raster
means.

## Results table (Tab 5)

One row per grid point. All values are means/summary stats over the
simulated year range (Tab 2 → Simulation start/end year).

| Column | Units | Definition |
|---|---|---|
| Point ID | — | From your chosen ID field (Tab 1), or QGIS feature ID |
| Lat / Lon | degrees (WGS84) | Grid point location |
| Yield mean | t/ha | Mean simulated fruit yield across all simulated years |
| Yield std | t/ha | Standard deviation of yield across years |
| Yield min / max | t/ha | Lowest / highest single-year yield |
| CV% | % | Coefficient of variation of yield (std/mean × 100) — a rough indicator of inter-annual reliability |
| Years | count | Number of years actually simulated at this point |
| Biomass | t/ha | Mean above-ground biomass (yield = biomass × harvest index) |
| Harvest Index | 0–1 | Realized harvest index from the simulation (may differ slightly from the input HI due to stress effects) |
| N yield | kg/ha | Nitrogen removed in harvested fruit |
| P yield | kg/ha | Phosphorus removed in harvested fruit |
| Water use eff | kg/mm | Yield produced per mm of water used (biomass or yield per unit water — a water productivity indicator) |
| Avail water | mm | Plant-available water over the season |
| Rainfall | mm | Total precipitation (after the precipitation correction factor is applied) |
| Runoff | mm | Surface runoff |
| Irrigation applied | mm | Water added by the auto-irrigation trigger (0 if Rainfed mode) |
| Water / N / P / Temp / Aeration stress | 0–1 (fraction) | Growth-limiting stress indices — 0 = no stress, higher = more growth reduction from that factor. Useful for diagnosing *why* yield is low at a given point (e.g. high water stress → consider irrigation; high N stress → consider fertigation) |
| **Yield production (kg)** | **kg** | **This point's own actual production**: `yield mean (t/ha) × this point's pixel area (ha) × 1000`. This is an EXTENSIVE (total) quantity — pixel-identical to that same point's value in `yield_production_kg_*.tif`. Sum this column across all points to get the ROI's total yield production (also given directly in `roi_summary.csv`). |
| **Biomass production (kg)** | **kg** | Same idea, for biomass: `biomass mean (t/ha) × pixel area (ha) × 1000`. Pixel-identical to `biomass_production_kg_*.tif`. |
| Pixel area (ha) | ha | This point's grid-cell ground area, used to compute both production columns above. Same value across all points for a regular lat/lon grid at a given resolution, up to small latitude-dependent variation. |

Export the whole table via **Export table to CSV...** — the exported file includes all of the above columns, matching `yield_summary.csv` on disk.

## ROI-level summary (`roi_summary.csv`)

A one-row-per-metric file giving the whole-ROI totals — the direct
extensive-quantity counterpart to the per-point table above. Written
alongside `yield_summary.csv` on every full grid run.

| Metric | Unit | Definition |
|---|---|---|
| roi_area_ha | ha | Your polygon's true geometric area |
| n_grid_points | count | Number of grid points successfully simulated |
| pixel_area_ha | ha per point | Same pixel area used throughout (CSV columns and rasters) |
| sampled_area_ha | ha | `n_grid_points × pixel_area_ha` — the area actually covered by simulated points. Compare against `roi_area_ha`: if these differ a lot, your grid resolution is coarse relative to the polygon's shape (e.g. a thin/irregular polygon at a wide grid spacing under-samples the true area) |
| mean_yield_intensity | t/ha | Same as the mean of the per-point "Yield mean" column |
| mean_biomass_intensity | t/ha | Same as the mean of the per-point "Biomass" column |
| total_yield_production | kg and t (two rows) | Sum of every point's own yield production_kg — equals summing the `yield_production_kg_*.tif` raster directly |
| total_biomass_production | kg and t (two rows) | Same, for biomass |

**Why both a rate (t/ha) and a total (kg/t) are reported everywhere:**
t/ha is what you calibrate and compare against literature/field yields
with (see `PARAMETERS.md`) — it doesn't change if you use a bigger
polygon or finer grid. kg/t totals are what you'd report to a funder,
government scheme, or MRV methodology as "how much fruit did this
orchard/district actually produce" — these DO scale with area, and are
only meaningful as a total, not per-pixel. Before this version, only the
rate was in the CSV and only the raster carried the total, which made it
easy to accidentally compare a rate against a total. Both are now given
consistently in the CSV, the on-screen results table, and the rasters.

## GeoTIFF rasters (output folder)

All rasters are in EPSG:4326, one pixel per simulated grid point (no
interpolation between points — a coarse-looking raster is expected at low
grid resolutions).

Period-mean files cover the full simulated year range (filename includes
the year range, e.g. `yield_mean_2016-2020.tif`). Per-year versions of the
same variables are written to `annual_rasters/`.

| File | Definition |
|---|---|
| `yield_mean_YYYY-YYYY.tif` | Mean yield (t/ha) across simulated years |
| `yield_stdev_YYYY-YYYY.tif` | Standard deviation of yield across years |
| `biomass_mean_...tif` | Mean above-ground biomass (t/ha) |
| `harvest_index_...tif` | Realized harvest index |
| `n_in_yield_...tif` | Nitrogen removed in harvest (kg/ha) |
| `p_in_yield_...tif` | Phosphorus removed in harvest (kg/ha) |
| `avail_water_mm_...tif` | Plant-available water (mm) |
| `rainfall_mm_...tif` | Corrected precipitation (mm) |
| `runoff_mm_...tif` | Surface runoff (mm) |
| `irrigation_applied_mm_...tif` | Auto-irrigation water applied (mm) |
| `water_use_eff_...tif` | Water use efficiency (kg yield per mm water) |
| `production_cost_usd_ha_...tif` | Estimated production cost (USD/ha) — **note:** an earlier plugin version mislabeled this as a soil-erosion raster. EPIC0810's `.ACY` output file (what this plugin parses) has no genuine erosion column, so there is no erosion raster in this version. |
| `stress_water.tif` / `stress_nitrogen.tif` / `stress_phosphorus.tif` / `stress_temp.tif` / `stress_aeration.tif` | Growth-limiting stress indices (0–1), see table above |

Load them all at once with **Load all rasters into QGIS canvas** (Tab 5).

## Hi-Res outputs (Tab 6, `hires_rasters/` subfolder)

For each raster you choose to downscale, and each method (A and/or B) you
run:

| Output | Definition |
|---|---|
| `{parameter}_10m_option{A/B}` | The downscaled ~10 m raster (Sentinel-2 resolution) |
| `{parameter}_10m_option{A/B}_production_kg` | Per-pixel production in kg — sum this raster's pixels directly to get total production over an area (do **not** sum the value raster, which is a rate in t/ha) |
| `{parameter}_10m_option{A/B}_uncertainty` | Per-pixel uncertainty/confidence raster (unchecked by default when loading — check it explicitly if you want it in the canvas) |

Method A (NDVI weighting) and Method B (regression) are described in
[`METHODOLOGY.md`](METHODOLOGY.md).

## Interpreting stress indices for diagnosis

The five stress rasters are the fastest way to understand *why* a
particular area under-yields relative to its neighbours:

- High **water stress** + low irrigation applied → candidate for switching
  that area from Rainfed to Hybrid irrigation mode, or lowering the BIR
  trigger.
- High **N or P stress** → candidate for a fertigation/nutrient
  intervention, independent of water.
- High **temperature stress** → check elevation/lapse-rate assumptions, or
  whether TOP/TBS need recalibrating for that micro-climate.
- High **aeration stress** → usually a soil drainage/waterlogging signal —
  worth checking the soil source (ISRIC vs. your own rasters) at that point.
