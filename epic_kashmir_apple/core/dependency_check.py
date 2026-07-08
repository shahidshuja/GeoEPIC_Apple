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
