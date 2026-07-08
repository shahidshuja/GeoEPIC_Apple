# Before you publish this repo

A few placeholders in the code/metadata need real values — nothing here
blocks the plugin from running locally, but these should be fixed before
sharing publicly or submitting to the QGIS plugin repository.

- [ ] **`epic_kashmir_apple/metadata.txt`**
  - `author=` and `email=` are placeholders — set to your real name/contact.
  - `tracker=` and `repository=` point at `your-repo` — update to this
    repo's actual GitHub URL once created.
- [ ] **`epic_kashmir_apple/core/engine_bootstrap.py`**
  - `ENGINE_SOURCE_URL = ""` is intentionally blank. Host your calibrated
    engine folder as a GitHub Release zip (see
    [`docs/ENGINE_SETUP.md`](docs/ENGINE_SETUP.md)) and set this to that
    URL, so the "Download / verify engine folder" button in Tab 1 works
    out of the box for anyone who clones the repo.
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
