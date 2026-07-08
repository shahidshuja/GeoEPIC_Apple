# Before you publish this repo

A few placeholders in the code/metadata need real values — nothing here
blocks the plugin from running locally, but these should be fixed before
sharing publicly or submitting to the QGIS plugin repository.

- [ ] **`epic_kashmir_apple/metadata.txt`**
  - `author=` and `email=` are placeholders — set to your real name/contact.
  - `tracker=` and `repository=` point at `your-repo` — update to this
    repo's actual GitHub URL once created.
- [x] **`epic_kashmir_apple/core/engine_bootstrap.py`**
  - `ENGINE_SOURCE_URL` is now set to the published release asset:
    `https://github.com/shahidshuja/GeoEPIC_Apple/releases/download/engine-v1.0/epic_kashmir_engine.zip`
  - Verified end-to-end: a fresh plugin_dir with no local engine folder
    successfully downloads, extracts, flattens, and passes
    `engine_is_ready()` using this exact URL. `EPIC0810.exe`'s checksum
    matches the original upload byte-for-byte.
- [ ] **`icon.png`**
  - No icon file currently ships in `epic_kashmir_apple/`. The plugin
    falls back to a blank icon gracefully (`plugin.py` checks for its
    existence), but add a real one before submitting to the official
    QGIS Plugin Repository, which requires it.
- [ ] **Engine folder itself**
  - Not included in this repo (by design — see `.gitignore`). Decide
    where you're hosting it and confirm the download URL above actually
    resolves to a working zip before telling others to use the
    auto-download button.
