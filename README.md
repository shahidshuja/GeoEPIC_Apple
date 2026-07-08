# EPIC Kashmir Apple Yield Estimator

A QGIS plugin that runs batch [EPIC0810](https://epicapex.tamu.edu/) crop
simulations over a grid of points inside apple orchard polygons in the
Kashmir Valley, and turns the results into GeoTIFF yield/biomass/stress
maps — with an optional Sentinel-2 spectral-downscaling step to sharpen
outputs from 250–2000 m grid resolution down to ~10 m.

It is built specifically for **traditional low-density Kashmir apple
orchards**, using calibration parameters validated against SKUAST-K field
data and published literature. It is not a generic EPIC front-end — the
defaults encode a specific, documented calibration (see
[`docs/PARAMETERS.md`](docs/PARAMETERS.md)).

---

## What it does, in one picture

```
Your orchard polygon(s)
        │
        ▼
Grid of points (250 m – 2000 m spacing)
        │
        ├─ ERA5-Land weather (Open-Meteo, free, auto-fetched)
        ├─ SRTM elevation → lapse-rate temperature correction
        ├─ Soil: ISRIC SoilGrids (free, global) or your own rasters
        └─ Calibrated apple crop parameters (WA, HI, DMLA, TOP, TBS, PHU...)
        │
        ▼
One EPIC0810 simulation per grid point
        │
        ▼
GeoTIFF rasters (yield, biomass, water/nutrient stress, economics...)
        │
        ▼
(optional) Sentinel-2 NDVI/NDRE/SAVI spectral downscaling → ~10 m rasters
```

## Requirements

- **QGIS ≥ 3.16** (Windows, macOS, or Linux)
- **EPIC0810.exe** and a calibrated "engine" folder (soil templates,
  management/OPC file, crop.dat, etc.) — see
  [`docs/ENGINE_SETUP.md`](docs/ENGINE_SETUP.md). EPIC0810 itself only runs
  natively on Windows; macOS/Linux users need Wine (see that doc).
- Python packages available to QGIS's own Python: `requests`, `pandas`,
  `numpy`. Optional: `scikit-learn` (only for Hi-Res "Option B" regression
  downscaling) and the `earthengine-api` / `google-cloud` GEE stack (only
  for Hi-Res Google Earth Engine imagery — otherwise it falls back to the
  Copernicus Data Space API automatically).
- Internet access (Open-Meteo, ISRIC SoilGrids, and optionally Sentinel-2
  imagery are all fetched live — nothing is bundled).

## Install

**Important:** GitHub's own green "Code → Download ZIP" button wraps the
repo in a folder like `GeoEPIC_Apple-main/`, which breaks QGIS's "Install
from ZIP" (QGIS requires the plugin folder itself, `epic_kashmir_apple/`,
to sit at the zip's top level — otherwise it fails with
`ModuleNotFoundError: No module named 'GeoEPIC_Apple-main/epic_kashmir_apple'`).
Use one of the two correct methods below instead.

**Method A — Install from ZIP (recommended, no manual file copying):**

1. Download [`dist/epic_kashmir_apple_v2.1.4.zip`](dist/epic_kashmir_apple_v2.1.4.zip)
   from this repo (click the file → **Download raw file**) — this zip is
   pre-built with the correct folder structure.
2. In QGIS: **Plugins → Manage and Install Plugins → Install from ZIP**,
   browse to the downloaded file, click **Install Plugin**.
3. Enable it under **Installed** if it isn't already checked.

**Method B — manual copy (if you cloned the full repo):**

1. Clone or download this repository.
2. Copy (or symlink) **only the inner `epic_kashmir_apple/` folder**
   (not the repo root) into your QGIS plugins directory:
   - Windows: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\`
   - macOS/Linux: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`

**Either way, then:**

4. Restart QGIS, then enable **EPIC Kashmir Apple Yield Estimator** in
   *Plugins → Manage and Install Plugins → Installed*.
5. Open it from the toolbar icon or **Plugins → EPIC Kashmir Apple**.
6. On first run, use **Tab 1 → Download / verify engine folder** to fetch
   the EPIC engine automatically, or point **Engine folder** at a local
   copy you already have.

## Documentation

| Document | What's in it |
|---|---|
| [`docs/PARAMETERS.md`](docs/PARAMETERS.md) | Every calibration/settings parameter: definition, valid range, Kashmir-validated default, literature source |
| [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) | Tab-by-tab walkthrough, typical workflow, first-run checklist |
| [`docs/OUTPUTS.md`](docs/OUTPUTS.md) | What every output raster/column means and how to interpret it |
| [`docs/ENGINE_SETUP.md`](docs/ENGINE_SETUP.md) | How to prepare/host the EPIC "engine" folder the plugin needs |
| [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md) | Scientific basis: why apple is run in annual mode, hybrid irrigation, spectral downscaling, calibration test design |
| [`TESTING.md`](TESTING.md) | Command-line test harness (`run_epic_test.py`) for iterating without reloading QGIS |
| [`CHANGELOG.md`](CHANGELOG.md) | Version history |

## Quick start

1. **Tab 1 (Input):** load or draw your orchard polygon(s); point at your
   EPIC engine folder; choose an output folder.
2. **Tab 2 (Settings):** set the simulation years, grid resolution, and
   irrigation/soil source.
3. **Tab 3 (Calibration):** review the default Kashmir-validated
   parameters (hover any field for literature ranges), optionally scale
   `WA` to a known observed yield, then run the **calibration test** (30–120
   s) on a handful of sample points before committing to the full grid.
4. **Tab 4 (Run):** run the full grid simulation.
5. **Tab 5 (Outputs):** inspect the results table, load rasters into QGIS,
   export to CSV.
6. **Tab 6 (Hi-Res Rasters):** optionally sharpen any output raster to
   ~10 m using Sentinel-2.

See [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) for the full walkthrough.

## Known limitations

- EPIC0810.exe is Windows-only; running the plugin on macOS/Linux requires
  Wine with the engine folder configured accordingly.
- Apple is a perennial crop simulated in EPIC's **annual mode** (`IDC=4`)
  as a documented workaround — see
  [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md) for why, and what it means
  for interpreting `WA`.
- There is no soil-erosion output — EPIC0810's `.ACY` file (what this
  plugin parses) does not contain a genuine erosion column. An earlier
  version of this plugin mislabeled production cost as erosion; this has
  been corrected in the current output set (see
  [`docs/OUTPUTS.md`](docs/OUTPUTS.md)).
- Default calibration values (WA, HI, DMLA, TOP, TBS, PHU, dates) are
  specific to traditional low-density Kashmir Red Delicious-type orchards.
  Using them for other regions/cultivars without re-calibration will give
  misleading results — see [`docs/PARAMETERS.md`](docs/PARAMETERS.md) for
  guidance on adapting them.

## Citation / scientific basis

If you use this plugin's outputs in a paper, report, or MRV
methodology, please cite:

- EPIC0810 model: Williams, J.R. et al., *EPIC — Environmental Policy
  Integrated Climate model.*
- Calibration parameter sources: see per-parameter citations in
  [`docs/PARAMETERS.md`](docs/PARAMETERS.md).
- Weather: Open-Meteo ERA5-Land archive (Copernicus Climate Change Service).
- Soil: ISRIC SoilGrids v2.0 (250 m, global).
- Spectral downscaling: Lobell et al. (2010); Becker-Reshef et al. (2010).

## License

MIT — see [`LICENSE`](LICENSE).

## Contact / issues

Open an issue on this repository's tracker, or contact the maintainer
listed in `epic_kashmir_apple/metadata.txt`.
