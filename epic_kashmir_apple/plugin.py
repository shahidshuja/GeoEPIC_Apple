"""
plugin.py
---------
QGIS plugin entry point.
Registers menu item and toolbar button, opens main dialog.

IMPORTANT: MainDialog (and everything it pulls in - runner, calibration_
runner, weather_fetcher, soil_fetcher) is deliberately NOT imported at
module top-level here. Those modules have hard `import pandas` / `import
requests` at their own top-level, and importing them eagerly at plugin-
enable time meant a missing package crashed plugin *loading* itself with
a raw traceback, before the user ever clicked anything. Instead, run()
below checks dependencies first and imports MainDialog lazily, so a
missing package produces one friendly QMessageBox instead of a crash.
"""
import os
from qgis.PyQt.QtWidgets import QAction, QMessageBox
from qgis.PyQt.QtGui import QIcon


class EpicKashmirPlugin:

    def __init__(self, iface):
        self.iface      = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.action     = None
        self.dialog     = None

    def initGui(self):
        icon_path = os.path.join(self.plugin_dir, "icon.png")
        icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()
        self.action = QAction(icon, "EPIC Kashmir Apple Estimator",
                              self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("EPIC Kashmir Apple", self.action)

    def unload(self):
        self.iface.removePluginMenu("EPIC Kashmir Apple", self.action)
        self.iface.removeToolBarIcon(self.action)
        if self.dialog:
            self.dialog.close()

    def run(self):
        # 1. Check hard dependencies (requests, pandas) before importing
        #    anything that needs them, so a missing package shows a clear
        #    actionable message instead of a raw traceback.
        from .core.dependency_check import check_required_dependencies
        missing = check_required_dependencies()
        if missing:
            pkgs = ", ".join(missing)
            QMessageBox.critical(
                self.iface.mainWindow(),
                "EPIC Kashmir Apple — missing required packages",
                "This plugin needs the following Python package(s), but "
                f"they are not installed in QGIS's own Python environment:\n\n"
                f"    {pkgs}\n\n"
                "To install them, open the QGIS Python Console "
                "(Plugins -> Python Console) and run:\n\n"
                "    import subprocess, sys\n"
                f"    subprocess.run([sys.executable, '-m', 'pip', 'install', "
                f"{missing!r}])\n\n"
                "Then restart QGIS and try again.\n\n"
                "(numpy, scikit-learn, and the Google Earth Engine API are "
                "optional and only needed for the Hi-Res Rasters tab - "
                "you'll be prompted separately if those are missing.)"
            )
            return

        # 2. Only now import MainDialog. Wrapped defensively so ANY other
        #    unexpected import-time failure (e.g. a QGIS API mismatch on
        #    an unsupported QGIS version) also shows a message instead of
        #    silently failing to open.
        try:
            from .ui.main_dialog import MainDialog
        except Exception as e:
            QMessageBox.critical(
                self.iface.mainWindow(),
                "EPIC Kashmir Apple — failed to load",
                "The plugin's interface could not be loaded:\n\n"
                f"{type(e).__name__}: {e}\n\n"
                "Check the QGIS Log Messages panel (Python Error tab) for "
                "the full traceback, and please report this as an issue "
                "on the plugin's GitHub repository."
            )
            return

        if self.dialog is None:
            self.dialog = MainDialog(self.iface, self.plugin_dir)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
