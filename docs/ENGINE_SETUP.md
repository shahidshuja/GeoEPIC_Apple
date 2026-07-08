# EPIC Engine Setup

The plugin does not bundle EPIC0810 itself — the executable and its
calibrated support files are binary/large and don't belong committed
inside the plugin's own git history. Instead, the plugin either uses a
local folder you point it at, or downloads one automatically from a URL
you configure.

## What the engine folder must contain

At minimum, in one flat folder:

| File | Purpose |
|---|---|
| `EPIC0810.exe` | The EPIC0810 model executable (Windows) |
| `crop.dat` | Crop parameter database (Apple = crop code 82, `IDC=4` annual-mode workaround) |
| `EPICCONT.DAT` | Control file — patched per run with the simulation start/end years (`NBYR`/`IYR`) |
| `PRNT.DAT` | Output/print control |
| `fert.dat` | Fertilizer database |
| `till.dat` | Tillage/implement database (must include an irrigation implement with `IHC=8`, e.g. ID 530 for drip) |
| `parms.dat` | Model parameters |
| `KASH01.OPC` (or your named equivalent) | Management/operation schedule — planting, budbreak, harvest, irrigation triggers |
| `EPIC.sol` (or your named equivalent) | Soil template — used as fallback when ISRIC/your-own-raster soil sources don't fully cover a property |
| `EPIC.sit` | Site template — patched per run with each grid point's lat/lon and irrigation type |
| `EPICRUN.DAT` | Points EPIC at the correct `.OPC`/`.sol`/`.sit` filenames for the run |

The plugin's own generated per-run files (`TX0832.DLY` weather,
per-point `EPIC.sit`, calibrated `crop.dat`) are written into a *copy* of
this folder for each grid point — your original engine folder is never
modified.

## Preparing a calibrated engine folder

This is a scientific/agronomic step, not a software step — the Kashmir
Valley defaults documented in [`PARAMETERS.md`](PARAMETERS.md) assume a
`crop.dat` and `KASH01.OPC` calibrated the same way. If you're setting
this up from scratch:

1. Start from a stock EPIC0810 distribution's engine files.
2. Set `crop.dat`'s apple entry (or your crop of choice) to `IDC=4` — see
   [`METHODOLOGY.md`](METHODOLOGY.md) for why annual mode is required for
   perennials in this workflow.
3. Build an `.OPC` management schedule with budbreak/harvest operations at
   the dates in [`PARAMETERS.md`](PARAMETERS.md) (or your own calibrated
   dates), and an irrigation implement (`IHC=8`) if you want Hybrid mode
   available.
4. Confirm `EPIC.sit`'s site irrigation type isn't left at 0 (dryland) if
   you intend to use Hybrid irrigation — see the irrigation section of
   [`PARAMETERS.md`](PARAMETERS.md) for why this independent switch
   matters.
5. Test with a single point using [`run_epic_test.py`](../TESTING.md)
   before loading the folder into QGIS — much faster to iterate on file
   formats without reloading the plugin each time.

## Hosting the engine folder for auto-download

To let anyone who clones this repo get a working engine with one click
(Tab 1 → **Download / verify engine folder**), host a zip somewhere and
set `ENGINE_SOURCE_URL` in
`epic_kashmir_apple/core/engine_bootstrap.py` (or paste the URL directly
into that Tab 1 field — it's editable at runtime).

Two supported hosting patterns:

1. **GitHub Release asset** (recommended — keeps the main repo lean):
   ```
   https://github.com/<user>/<repo>/releases/download/v1.0/engine.zip
   ```
2. **Branch/tag archive zip** of a repo (or a separate repo dedicated to
   the engine folder):
   ```
   https://github.com/<user>/<engine-repo>/archive/refs/heads/main.zip
   ```

Both are handled identically: the plugin downloads the zip, extracts it,
locates `EPIC0810.exe` wherever it sits in the archive (GitHub archive
zips wrap everything in one top-level folder — this is auto-flattened),
and moves the containing folder into the plugin's own `engine/`
subdirectory.

If `ENGINE_SOURCE_URL` is left blank and no local engine folder exists,
the plugin fails with a clear message rather than silently doing nothing.

## Running on macOS/Linux

`EPIC0810.exe` is a native Windows executable. On macOS/Linux, install
[Wine](https://www.winehq.org/) and ensure `EPIC0810.exe` runs correctly
under it from a plain terminal before pointing the plugin at that engine
folder — the plugin itself doesn't manage Wine invocation for you beyond
calling the executable as configured.
