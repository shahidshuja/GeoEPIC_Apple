# Parameter Reference

Every user-adjustable parameter in the plugin, grouped by tab, with its
definition, valid range, Kashmir-validated default, and literature basis.
Hovering any field in the plugin itself shows this same information as a
tooltip.

> **Convention:** "Kashmir validated value" means the value has been
> checked against SKUAST-K field observations and/or published Kashmir
> Valley-specific studies. Values without that label are literature ranges
> provided for context or for adapting the plugin to other regions/cultivars.

---

## Tab 1 — Input

| Parameter | Definition | Notes |
|---|---|---|
| Orchard polygons | The vector layer (or hand-drawn/canvas-extent polygon) defining where grid points are placed | Any CRS; reprojected internally |
| ID field | Attribute used to label output rows/filenames per polygon | Defaults to QGIS feature ID if left blank |
| Engine folder | Path to a prepared EPIC "engine" folder (`EPIC0810.exe` + support files) | See [`ENGINE_SETUP.md`](ENGINE_SETUP.md) |
| Engine download URL | GitHub release/archive zip URL the plugin can auto-download the engine from | Blank by default — must be configured by whoever hosts the engine (see that doc) |
| Output folder | Where result tables and rasters are written | Created if it doesn't exist |

---

## Tab 2 — Settings

### Simulation period

| Parameter | Range | Default | Definition |
|---|---|---|---|
| Simulation start year | 1980–2035 | 2016 | First calendar year EPIC actually simulates. Patched directly into `EPICCONT.DAT` (`NBYR`/`IYR`) for every run — not a fixed internal baseline. |
| Simulation end year | 1980–2035 | 2020 | Last calendar year simulated. Must be ≥ start year. |

### Weather (Open-Meteo ERA5-Land)

| Parameter | Range | Default | Definition |
|---|---|---|---|
| ERA5 fetch from/to year | 1940–2024 | matches simulation period | Years of ERA5-Land archive weather to pull. Defaults to a 1:1 mapping with the simulation period (no cycling). Only widen this if you deliberately want extra climate variability cycled into a period ERA5 can't cover directly (e.g. pre-1940). |
| Precipitation correction factor | 0.01–5.0 | **0.206** (Kashmir Valley) | ERA5-Land's 9 km grid systematically overestimates precipitation in mountainous terrain because it misses narrow valleys. Multiplies raw ERA5 precipitation. **Kashmir Valley: 0.206** (≈5× overestimate vs rain gauges). Flat agricultural plains (Punjab, Gangetic): 0.8–1.0. Other Himalayan valleys: 0.15–0.35 — recalibrate with local rain-gauge data before trusting these. |

### Grid resolution

| Parameter | Options | Default | Definition |
|---|---|---|---|
| Grid resolution | 250 m / 500 m / 1000 m / 2000 m | 500 m | Spacing between simulation points inside the polygon. 250 m matches ISRIC SoilGrids' native resolution (max detail, most runs). 500 m is the recommended orchard-scale balance. 1000–2000 m are fast district/regional overviews. ERA5 weather itself is ~9 km resolution regardless of grid choice — grid points inside the same ERA5 cell differ only via the elevation lapse-rate correction, not independent weather. |

### Irrigation

| Parameter | Range | Default | Definition |
|---|---|---|---|
| Irrigation mode | Hybrid / Rainfed | **Hybrid** | The engine's management file has no irrigation operation — orchards are 100% rainfed unless Hybrid mode is enabled. Hybrid turns on EPIC's auto-irrigation trigger so water is applied only when the crop is actually water-stressed (opportunistic), not on a fixed schedule. |
| Management file | filename | `KASH01.OPC` | The `.OPC` operation-schedule file inside the engine folder that `EPICRUN.DAT` points at. |
| Auto-irrigation trigger (BIR) | 0.0–1.0 | 0.5 | `(1 − BIR)` = fraction of plant water stress *allowed* before irrigating. Higher BIR → triggers sooner (less stress tolerated, more water used). Lower BIR → more rainfed-leaning. 0.5 is a validated *starting point* for sensible opportunistic behaviour — not a field-calibrated value for any specific orchard. |
| Irrigation implement ID | 1–9999 | 530 | `TILL0810.DAT` implement ID applied when auto-irrigation fires. 530 = drip irrigation in this engine's `till.dat`. Any implement with `IHC=8` (irrigate) works. |
| Site irrigation type (IRR) | 0–5 | 5 (drip) | `EPIC.sit` site-level irrigation type — a **second, independent** switch from BIR/implement that must also be set correctly. Confirmed by testing: a site flagged dryland (0) blocks auto-irrigation regardless of the other two settings. Codes: `0`=dryland, `1`=sprinkler, `2`=furrow, `3`=fertigation, `4`=lagoon, `5`=drip. |
| Min single application (mm) | 1–5000 | 15.0 | Smallest irrigation event EPIC will apply. The engine's generic ~200 mm default is sized for flood/furrow irrigation and was confirmed to silently block *all* drip irrigation (the model never fires an event that small). 15 mm is a realistic single drip event. |
| Max single application (mm) | 1–5000 | 1000.0 | Ceiling per irrigation event. |
| Max annual volume (mm/yr) | 1–10000 | 2000.0 | Ceiling on total irrigation applied per year. |

> All irrigation fields above (except mode) are disabled when Rainfed mode is selected.

### Soil

| Parameter | Options | Default | Definition |
|---|---|---|---|
| Soil source | ISRIC SoilGrids / My own raster(s) / Engine template only | **ISRIC SoilGrids** | Without per-point soil data, every grid point across a polygon used the identical engine-template soil profile — no spatial soil variation. ISRIC SoilGrids (250 m, global, free) or your own rasters fix this; only the properties with real per-point data override the engine's calibrated template — everything else keeps the original values. |
| Soil filename | filename | `EPIC.sol` | The `.sol` file inside the engine folder that `EPICRUN.DAT` points at. |
| pH / OC / EC / BD / N / P / K / Texture rasters | GeoTIFF paths | none | Only used when "My own soil raster(s)" is selected. Texture must be USDA classes 1–12. |

### Run settings

| Parameter | Range | Default | Definition |
|---|---|---|---|
| Parallel workers | 1–32 | 4 | Number of simultaneous `EPIC0810.exe` processes. Recommended: CPU cores − 1. |
| Timeout per point (seconds) | 30–3600 | 300 | Time allowed per grid point before it's marked failed/timed out. 300 s covers 40-year simulations comfortably on typical hardware. |

---

## Tab 3 — Calibration

All calibration values below override the engine's `crop.dat` for Apple
(EPIC crop code **82**), run in **annual mode (`IDC=4`)** as a documented
workaround for simulating a perennial crop — see
[`METHODOLOGY.md`](METHODOLOGY.md).

### Yield parameters

| Parameter | Range | Kashmir default | Definition & literature |
|---|---|---|---|
| **WA** — radiation use efficiency (kg/ha per MJ/m²) | 1.0–100.0 | **45.0** | Controls biomass accumulation per unit intercepted solar radiation. EPIC's stock apple default is 15.0; general C3-crop literature range is 10–30 g/MJ. The Kashmir value of 45.0 is deliberately elevated to compensate for the missing perennial carbohydrate storage (roots, woody tissue) that annual-mode simulation can't represent. Higher WA → more biomass → higher yield. Use "Scale WA to observed yield" (below) to calibrate against real data. |
| **HI** — harvest index (0–1) | 0.01–0.99 | **0.40** | Fraction of above-ground biomass that becomes harvestable fruit: `Yield = Biomass × HI`. Literature for apple: 0.25–0.45 (Lakso & Marius 1988). European high-density orchards: 0.35–0.50. Traditional low-density Kashmir orchards: 0.25–0.40. Don't exceed 0.50 without field data. |
| **DMLA** — max leaf area index (m²/m²) | 0.5–10.0 | **3.0** | Peak LAI at full canopy development. Traditional low-density Kashmir orchards: 2.5–3.5 (SKUAST-K measurements: 2.8–3.2). High-density modern orchards: 4.0–6.0. Higher DMLA → more radiation interception → more biomass. |

### Temperature parameters

| Parameter | Range | Kashmir default | Definition & literature |
|---|---|---|---|
| **TOP** — optimal growth temperature (°C) | 5.0–45.0 | **22.0** | Temperature of fastest growth; growth slows above and below it. Literature for apple: 18–24 °C (Tromp 2005). Red Delicious (Kashmir): 20–24 °C. Golden Delicious: 18–22 °C. |
| **TBS** — base temperature (°C) | 0.0–20.0 | **6.0** | Temperature below which no growth occurs; also the base for accumulating plant heat units (PHU). Literature for apple: 4–7 °C (Zavalloni et al. 2006); most apple phenology models use 4–6 °C. Lower TBS → more heat units accumulate → earlier simulated maturity; higher TBS → delayed harvest. |

### Phenology parameters

| Parameter | Range | Kashmir default | Definition & literature |
|---|---|---|---|
| **PHU** — heat units to maturity (degree-days) | 100–5000 | **1200** | Total heat units (degrees above TBS) from budbreak to harvest. Early cultivars (Ambri, Early Shanbursa): 900–1100. Mid-season (Red Delicious, Kashmir): 1150–1250. Late cultivars (Fuji, Granny Smith): 1300–1600. Controls harvest timing — calibrate against your cultivar's observed harvest date. |
| Budbreak date (month/day) | any | **March 10** | Start of the growing season in annual-mode simulation (not literal tree planting). SKUAST-K phenology data: March 5–20 for the Valley. Low elevation (<1500 m): ~March 1–10. High elevation (>2000 m): ~March 15–25. |
| Harvest date (month/day) | any | **September 20** | Target harvest date in the OPC schedule. Red Delicious clones: Sept 15–30. Ambri/Maharaji (early): Aug 15–Sept 1. American Apricot (very early): late July–early Aug. Late Delicious clones: Sept 25–Oct 10. |

### Scale WA to observed yield (optional)

| Field | Definition |
|---|---|
| Observed mean yield (t/ha) | Enter a real observed yield (0 = skip) to back-calculate `WA` at the current `HI`: `WA = (observed_yield / HI / 10) × 15`. Typical Kashmir Valley yields — traditional orchards: 4–8 t/ha; improved management: 8–15 t/ha; high-density modern: 15–30 t/ha. |
| Data source | Free-text citation for the observed yield (e.g. "J&K Horticulture Dept. 2022, district mean"). Always document this in your MRV methodology. |

### Calibration test run

Runs the full simulation logic on **N stratified random sample points**
inside your polygon before committing to the full grid — typical runtime
30–120 seconds.

`N` is computed from polygon area:

```
N = min(100, max(10, int(20 × log10(area_km² + 1) + 10)))
```

| Polygon area | N sample points |
|---|---|
| < 1 km² | 10 (minimum) |
| 1 km² | 20 |
| 10 km² | 30 |
| 100 km² | 50 |
| 1000 km² | 70 |
| > 2000 km² | 100 (maximum) |

Sampling method: one random point per equal-area grid cell (stratified
random), fixed seed for reproducibility. Literature basis: Lobell & Burke
(2010) — 15–30 points sufficient when CV < 40%; Basso et al. (2001) — 1
point per 25–50 ha for EPIC calibration; IPCC LULUCF Good Practice Guidance
— minimum 20 sample units for areas < 100 ha.

---

## Tab 6 — Hi-Res Rasters (spectral downscaling)

| Parameter | Options / Range | Default | Definition |
|---|---|---|---|
| GEE project ID | text | blank | Google Earth Engine cloud project for Sentinel-2 access. Leave blank to use the Copernicus Data Space API fallback instead (no auth needed). |
| Date from / to | YYYY-MM-DD | 2023-06-01 / 2023-09-30 | Sentinel-2 scene search window. Use peak growing season (June–September for Kashmir apple) for the strongest yield–NDVI correlation. |
| Max cloud cover (%) | 1–100 | 20 | Maximum per-scene cloud percentage. Lower = cleaner but fewer scenes. Kashmir's monsoon cloud cover typically needs 20–30%; raise this if no scenes are found. |
| Downscaling method — Option A (NDVI weighting) | on/off | on | Fast, transparent: `yield_10m = yield_250m × (NDVI_10m / mean_NDVI_in_cell)`. Each 10 m pixel is scaled relative to its NDVI within the parent EPIC cell. |
| Downscaling method — Option B (regression) | on/off | off | `yield = a + b·NDVI + c·EVI`, trained on EPIC outputs, predicted at 10 m, bias-corrected. Requires `scikit-learn`. |
| Index selection | Auto / Force NDVI / Force SAVI / Force NDRE / Force NDWI-NDMI | Auto | NDVI correlates well with canopy vigour (yield, biomass) but poorly with soil-water or nutrient outputs. "Auto" matches each output parameter to a literature-supported index; override only if you have a specific reason. |

See [`METHODOLOGY.md`](METHODOLOGY.md) for the scientific basis of the
downscaling methods.

---

## Adapting these defaults to a different region or cultivar

Every "Kashmir validated" value above is specific to **traditional
low-density Red Delicious-type orchards in the Kashmir Valley**. If you
adapt this plugin elsewhere:

1. Start from the literature ranges (not the Kashmir defaults) for WA, HI,
   DMLA, TOP, TBS, PHU, and phenology dates.
2. Recalibrate the **precipitation correction factor** using local
   rain-gauge data — ERA5-Land's overestimate is terrain-dependent, so
   0.206 will not transfer to flat terrain or a different mountain range.
3. Use the **calibration test run** and **Scale WA to observed yield**
   feature against real local yield data before trusting full-grid output.
4. Document every deviation from the shipped defaults in your own
   methodology write-up — this is required practice for any MRV/carbon or
   government-facing use of the results.
