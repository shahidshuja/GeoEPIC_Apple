"""
engine_bootstrap.py
--------------------
Automates fetching the EPIC0810 "engine" folder (EPIC0810.exe, EPICCONT.DAT,
crop.dat, soil files, OPC management files, etc.) from a GitHub repository
into the plugin's own directory.

WHY THIS EXISTS:
The engine folder contains large/binary files (a Windows .exe, calibrated
data files) that don't belong committed inside this plugin's own git
repository. Instead, the plugin repo only ships Python source; on first run
(or on demand) it downloads the engine folder from wherever you've hosted
it - a GitHub repo, or a GitHub Release asset (zip) - so the whole thing
still works as a single automated pipeline for anyone who clones the repo,
without asking them to run any bash/cmd commands themselves.

HOW TO WIRE THIS UP FOR YOUR OWN REPO:
Set ENGINE_SOURCE_URL below (or pass repo_url into ensure_engine) to one of:
  1. A GitHub Release asset direct-download zip URL, e.g.
     "https://github.com/<user>/<repo>/releases/download/v1.0/engine.zip"
  2. A "codeload" branch/tag zip of a repo (or subfolder-only repo), e.g.
     "https://github.com/<user>/<engine-repo>/archive/refs/heads/main.zip"
Both are handled identically here (download zip -> extract -> flatten).
"""

import os
import io
import zipfile
import shutil

import requests

# Placeholder - replace with your own engine repo/release zip URL before
# pushing to GitHub. Left blank by default so the plugin fails loudly with
# a clear message instead of silently downloading nothing.
ENGINE_SOURCE_URL = "https://github.com/shahidshuja/GeoEPIC_Apple/releases/download/engine-v1.0/epic_kashmir_engine.zip"

REQUIRED_FILE = "EPIC0810.exe"


def engine_is_ready(engine_dir):
    """True if engine_dir looks like a populated EPIC engine folder."""
    return (
        os.path.isdir(engine_dir)
        and os.path.exists(os.path.join(engine_dir, REQUIRED_FILE))
    )


def ensure_engine(plugin_dir, repo_url=None, progress_cb=None):
    """
    Ensure plugin_dir/engine contains a working EPIC engine folder.
    Downloads from repo_url (or ENGINE_SOURCE_URL) if missing.

    progress_cb(pct:int, msg:str) - optional callback for UI progress.

    Returns (engine_dir, ok, message).
    """
    engine_dir = os.path.join(plugin_dir, "engine")
    url = (repo_url or ENGINE_SOURCE_URL or "").strip()

    def report(pct, msg):
        if progress_cb:
            progress_cb(pct, msg)

    if engine_is_ready(engine_dir):
        report(100, f"Engine already present: {engine_dir}")
        return engine_dir, True, None

    if not url:
        return engine_dir, False, (
            "Engine folder not found and no download URL configured.\n"
            "Set engine_bootstrap.ENGINE_SOURCE_URL (or paste a URL in the "
            "Input tab) to a GitHub Release zip / repo archive zip "
            "containing EPIC0810.exe and its support files."
        )

    report(5, f"Downloading engine from {url} ...")
    try:
        resp = requests.get(url, timeout=120, stream=True)
        resp.raise_for_status()
        buf = io.BytesIO()
        total = int(resp.headers.get("content-length", 0)) or None
        downloaded = 0
        for chunk in resp.iter_content(chunk_size=1024 * 256):
            if not chunk:
                continue
            buf.write(chunk)
            downloaded += len(chunk)
            if total:
                report(5 + int(downloaded / total * 60),
                       f"Downloading engine... {downloaded/1e6:.1f}/{total/1e6:.1f} MB")
    except Exception as e:
        return engine_dir, False, f"Download failed: {e}"

    report(70, "Extracting engine archive...")
    tmp_extract = os.path.join(plugin_dir, "_engine_download_tmp")
    if os.path.isdir(tmp_extract):
        shutil.rmtree(tmp_extract, ignore_errors=True)
    os.makedirs(tmp_extract, exist_ok=True)

    try:
        buf.seek(0)
        with zipfile.ZipFile(buf) as zf:
            zf.extractall(tmp_extract)
    except Exception as e:
        shutil.rmtree(tmp_extract, ignore_errors=True)
        return engine_dir, False, f"Could not extract engine archive: {e}"

    # GitHub archive zips wrap everything in a single top-level folder
    # (e.g. "myrepo-main/"). Flatten so engine_dir directly holds the files,
    # regardless of whether EPIC0810.exe sits at the archive root or one
    # level down.
    report(85, "Locating engine files inside archive...")
    exe_path = None
    for root, _dirs, files in os.walk(tmp_extract):
        if REQUIRED_FILE in files:
            exe_path = os.path.join(root, REQUIRED_FILE)
            break

    if exe_path is None:
        shutil.rmtree(tmp_extract, ignore_errors=True)
        return engine_dir, False, (
            f"Downloaded archive did not contain {REQUIRED_FILE} anywhere. "
            "Check ENGINE_SOURCE_URL points at the right release/repo."
        )

    src_dir = os.path.dirname(exe_path)
    if os.path.isdir(engine_dir):
        shutil.rmtree(engine_dir, ignore_errors=True)
    shutil.move(src_dir, engine_dir)
    shutil.rmtree(tmp_extract, ignore_errors=True)

    if engine_is_ready(engine_dir):
        report(100, f"Engine ready at {engine_dir}")
        return engine_dir, True, None

    return engine_dir, False, "Extraction completed but EPIC0810.exe still not found."
