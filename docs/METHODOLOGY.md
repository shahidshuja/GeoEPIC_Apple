# Methodology

The scientific and modelling rationale behind design decisions that
aren't self-evident from the UI alone — useful when writing up results in
a paper, report, or MRV methodology, or when deciding whether a design
choice needs to change for your own use case.

## Why apple is simulated in EPIC's annual mode (`IDC=4`)

EPIC0810 was built primarily around annual row crops. Apple is a
perennial — it doesn't die back and re-establish each year, and it stores
carbohydrate reserves in roots and woody tissue across seasons, which
buffers year-to-year yield swings in ways EPIC's genuine perennial crop
codes (`IDC=6/7/8`) are meant to capture. In practice, those perennial
codes were found to hang the EPIC0810 executable indefinitely for apple
under this engine configuration.

The workaround adopted here: simulate apple as `IDC=4` (annual mode), and
compensate for the biology that's lost (perennial storage, warm-up
`ramp-up` growth) by **elevating `WA`** (radiation use efficiency) well
above EPIC's stock apple default and general C3-crop literature ranges —
see [`PARAMETERS.md`](PARAMETERS.md). This is a deliberate, documented
empirical correction, not an oversight. If you cite yield outputs from
this plugin, describe `WA=45` (or your recalibrated value) as *"an
annual-mode radiation-use-efficiency correction validated against Kashmir
Valley observed yields"* rather than a literature-typical apple parameter.

## Why irrigation needs two independent switches

Early testing found that enabling the auto-irrigation *trigger*
(`BIR`) and a valid irrigation *implement* in the OPC schedule was **not
sufficient** to make irrigation actually occur — a site flagged dryland
(`EPIC.sit` irrigation type = 0) silently blocked it regardless. Both the
site-level type code and the operation-level trigger/implement must be
set consistently. This plugin's Hybrid mode configures both together; if
you hand-edit an engine folder outside the plugin, remember both switches
exist.

Similarly, the engine's generic default minimum irrigation application
(~200 mm) is sized for flood/furrow irrigation of large annual-crop
fields. For drip irrigation (the realistic method for Kashmir orchards),
that threshold is far larger than any single drip event, so the model
never triggers irrigation no matter how sensitive `BIR` is set. The
plugin defaults this to 15 mm to match realistic drip behaviour.

## Why the precipitation correction factor is 0.206

ERA5-Land reanalysis has a native resolution of about 9 km. In
mountainous terrain like the Kashmir Valley, a single 9 km grid cell can
span valley floor and high ridge, and ERA5-Land systematically
overestimates precipitation in such orographic settings — comparison
against Kashmir Valley rain-gauge records shows roughly a 5× overestimate,
hence the 0.206 correction factor (~1/5×) applied to raw ERA5
precipitation before it drives the crop model. This factor is
terrain-specific: flat agricultural plains (Punjab, Gangetic plain) need
closer to 0.8–1.0; other Himalayan valleys need their own local
calibration against rain-gauge data (typically 0.15–0.35) rather than
reusing 0.206.

## Why grid points don't have fully independent weather

ERA5-Land weather is ~9 km resolution. Every grid point that falls inside
the same 9 km cell receives the *same* raw ERA5 time series — spatial
variation between such points comes entirely from the SRTM elevation
lapse-rate correction (−0.6 °C per 100 m above a 1650 m reference
elevation), not from independent weather observations. This matters when
interpreting fine (250 m) grid runs: apparent yield "patchiness" at that
scale is driven by elevation and soil, not by genuinely independent
storm-scale weather.

## Calibration test run design

Before committing to a full grid simulation (which can take hours), the
plugin runs the same simulation logic on a much smaller, **stratified
random** sample of points, sized to polygon area via:

```
N = min(100, max(10, int(20 × log10(area_km² + 1) + 10)))
```

This specific form is grounded in three overlapping recommendations
rather than an arbitrary choice:

- **Lobell & Burke (2010):** 15–30 sample points are generally sufficient
  for crop model calibration when yield CV is under ~40%.
- **Basso et al. (2001):** roughly 1 sample point per 25–50 ha is a
  reasonable density for EPIC-family model calibration.
- **IPCC LULUCF Good Practice Guidance:** a minimum of ~20 sample units
  for areas under 100 ha, to keep sampling uncertainty acceptable for
  reporting purposes.

Sampling itself divides the polygon into N equal-area cells and picks one
random point per cell (falling back to the cell centroid if the random
point misses the polygon) — this avoids the spatial clustering that pure
random sampling can produce, at a fixed random seed for reproducibility.

## Soil: per-point variation vs. a single template

Without a per-point soil source, every grid point across an entire
polygon previously shared one identical soil profile from the engine's
`.sol` template — meaning any yield variation the model produced was
driven purely by weather/elevation, never soil. ISRIC SoilGrids (default)
provides free global 250 m per-point pH, organic carbon, EC, bulk density,
N/P/K, and texture class, letting yield variation reflect real soil
differences. Only properties with genuine per-point data available
override the engine template — anything ISRIC (or your own rasters)
doesn't cover keeps the original calibrated engine values, so switching
soil source never silently zeroes out uncalibrated properties.

## Spectral downscaling (Hi-Res tab)

EPIC simulates at grid-point resolution (250 m–2000 m); real canopy
variation within a single grid cell is often visible at Sentinel-2's
~10 m resolution. Two methods redistribute the coarse EPIC output down to
10 m using Sentinel-2 spectral indices, following the general approach in
Lobell et al. (2010) and Becker-Reshef et al. (2010) — that yield within
a coarse cell is approximately proportional to canopy vigour as measured
by a vegetation index:

- **Option A — index weighting:**
  `yield_10m = yield_250m × (index_10m / mean_index_in_cell)`.
  Fast, fully transparent, mass-conserving (the sum of 10 m pixels within
  a cell reproduces the original coarse value).
- **Option B — linear regression:**
  `yield = a + b·NDVI + c·EVI`, fit across the EPIC output grid points
  themselves, then predicted at 10 m and bias-corrected so cell sums still
  conserve mass. Generally a stronger fit than Option A but requires
  `scikit-learn` and enough grid points to fit a stable regression.

Each output parameter is auto-matched (in "Auto" mode) to whichever index
the literature best supports — NDVI for canopy vigour outputs like
yield/biomass, but not necessarily the right index for soil-water or
nutrient-related outputs, where NDRE/SAVI/NDWI-NDMI variants are more
appropriate. Production-in-kg rasters and per-pixel uncertainty rasters
are produced alongside the value raster for every downscaled parameter.

## Known corrected error: production cost vs. "erosion"

EPIC0810's `.ACY` output file (parsed by this plugin) does not contain a
genuine soil-erosion column. An earlier internal version of this plugin
mislabeled the production-cost column as erosion; this has been corrected
in the current output set — there is no erosion raster, and
`production_cost_usd_ha_...tif` is labeled accurately. If you have older
outputs from a prior version, treat any "erosion" raster from that version
as production cost instead.
