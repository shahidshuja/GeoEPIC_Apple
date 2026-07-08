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

Export the whole table via **Export table to CSV...**.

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
