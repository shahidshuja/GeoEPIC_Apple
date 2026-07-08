"""
dependency_check.py
--------------------
Checks that the hard (non-optional) third-party packages this plugin needs
are importable in QGIS's own Python environment, BEFORE anything else in
the plugin is imported.

Why this exists: several core modules (weather_fetcher.py, soil_fetcher.py,
engine_bootstrap.py) import `pandas` / `requests` at module top-level,
because they're required for basically every feature (ERA5 weather,
ISRIC soil, engine download). If either package is missing from QGIS's
Python environment - common on a stock QGIS install that hasn't had extra
packages installed - importing main_dialog.py used to throw an
uncaught ImportError the instant the user clicked the toolbar icon,
which QGIS displays as a raw traceback dialog.

plugin.py now calls check_required_dependencies() first and shows a
friendly, actionable message instead, if anything is missing. numpy,
scikit-learn, and earthengine-api are NOT included here because they are
already imported lazily (only inside the Hi-Res tab code paths that need
them) with their own friendly fallback messages - see
core/spectral_downscaler.py and ui/main_dialog.py's GEE auth handlers.
"""

def check_required_dependencies():
    """
    Returns a list of pip package names that are required but not
    importable in the current Python environment. Empty list = all good.

    Uses plain `import` statements (not importlib.import_module) since
    that's the most portable way to trigger the exact same import path
    QGIS's own Python interpreter will use.
    """
    missing = []

    try:
        import requests  # noqa: F401
    except ImportError:
        missing.append("requests")

    try:
        import pandas  # noqa: F401
    except ImportError:
        missing.append("pandas")

    return missing


def install_package(package_name):
    """
    Installs a package into the CURRENTLY RUNNING Python interpreter,
    without spawning a subprocess.

    Why: the obvious approach - subprocess.run([sys.executable, '-m',
    'pip', 'install', package]) - is what most QGIS plugin guides
    recommend, but it silently breaks on some Windows QGIS installs
    (observed on QGIS 3.44 LTR / qgis-ltr-bin.exe) where sys.executable
    inside QGIS's embedded Python reports the path to the QGIS GUI
    executable itself, not a real python.exe. Running THAT with
    '-m pip install earthengine-api' does not invoke pip at all - QGIS's
    own argument parser instead treats 'pip', 'install', 'earthengine-api'
    etc. as files to open, and a second QGIS window pops up showing
    "Invalid Data Source" for each word.

    Calling pip's internal API directly, in-process, sidesteps this
    entirely: there is no second process, so it does not matter what
    sys.executable points to.

    Returns (success: bool, message: str).
    """
    try:
        from pip._internal.cli.main import main as _pip_main
    except ImportError:
        try:
            import pip  # very old pip fallback (pip < 10)
            _pip_main = pip.main
        except Exception:
            return False, (
                "pip itself is not available inside QGIS's Python "
                "environment, so this package cannot be auto-installed. "
                "Please install it using the OSGeo4W Shell (Windows) or "
                "your system terminal (macOS/Linux) instead: "
                f"'python3 -m pip install {package_name}', then restart QGIS."
            )

    try:
        exit_code = _pip_main(["install", package_name])
    except SystemExit as e:
        # Some pip versions call sys.exit() instead of returning
        exit_code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except Exception as e:
        return False, f"pip raised an unexpected error: {e}"

    if exit_code == 0:
        return True, f"{package_name} installed successfully."

    # Some Linux distro Python builds (PEP 668 "externally-managed-
    # environment") refuse a plain pip install even inside QGIS's bundled
    # interpreter. Retry once with the override flag before giving up -
    # this is safe here because QGIS's own bundled Python is exactly the
    # kind of isolated environment --break-system-packages is meant for
    # (as opposed to the OS's system Python).
    try:
        exit_code = _pip_main(["install", "--break-system-packages", package_name])
        if exit_code == 0:
            return True, f"{package_name} installed successfully."
    except SystemExit as e:
        exit_code = e.code if isinstance(e.code, int) else 1
    except Exception:
        pass

    return False, (
        f"pip exited with code {exit_code} while installing "
        f"{package_name}. See the QGIS Log Messages panel (Python "
        "Error tab) for pip's full output."
    )
