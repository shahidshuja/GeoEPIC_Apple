# Testing without reinstalling the QGIS plugin

`run_epic_test.py` (at the repo root, next to `epic_kashmir_apple/`) runs one
EPIC simulation point end-to-end using the *exact same* `core/epic_utils.py`
and `core/weather_fetcher.py` the QGIS plugin uses - but from a plain conda
environment, with no QGIS install at all. Use this to iterate on
weather/DLY/EPICCONT.DAT/ACY logic quickly, then only reload the actual QGIS
plugin once you're confident the core logic is right.

## One-time setup

```
conda create -n epic_test python=3.9 -y
conda activate epic_test
pip install requests pandas numpy
```

(scikit-learn is only needed for the Hi-Res "Option B" regression path, not
for this harness - `pip install scikit-learn` if you want to test that too.)

## Basic usage

```
conda activate epic_test
python run_epic_test.py --engine "E:\EPIC_KASHMIR" --lat 34.05 --lon 74.80 --sim-start 2016 --sim-end 2020 --out .\test_out
```

This will:
1. Fetch ERA5-Land weather for that point/date range (Open-Meteo)
2. Fetch SRTM elevation and apply the lapse-rate correction
3. Copy the engine folder into `--out`, write `TX0832.DLY`
4. Print the `EPICCONT.DAT` line 1 **before and after** patching NBYR/IYR -
   this is the key diagnostic for "why did it simulate the wrong years"
5. Run `EPIC0810.exe`
6. Parse `EPIC0810.ACY` and report whether the actual output years match
   what you requested, plus mean yield/biomass

## Useful flags

- `--skip-run` — write all input files (DLY, EPICCONT.DAT, EPIC.sit,
  crop.dat) and stop *before* invoking EPIC0810.exe, so you can inspect them
  by hand in a text editor first.
- `--verbose` — print the full per-year ACY breakdown, not just the mean.
- `--wx-start` / `--wx-end` — only needed if you deliberately want the ERA5
  fetch window to differ from the simulation period (e.g. cycling more
  years of real climate variability into a shorter/longer run). By default
  these match `--sim-start`/`--sim-end` exactly (1:1 year mapping, no
  cycling).

## If EPICCONT.DAT patching fails

The script prints the raw line-1 text from `EPICCONT.DAT` both before and
after the patch attempt. If your engine's file layout doesn't match the
confirmed format documented in `core/epic_utils.py`'s `write_epiccont()`
docstring (`NBYR` = 2 chars, `IYR` = 4 chars, glued together with no space,
e.g. `"401960"`), paste that raw line-1 text so the column offsets can be
corrected for your specific engine build.
