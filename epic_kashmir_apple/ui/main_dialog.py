"""
main_dialog.py
--------------
Main 5-tab dialog for EPIC Kashmir Apple Yield Estimator.

Tab 1 - Input:       polygon layer, engine folder, output folder
Tab 2 - Settings:    weather years, precipitation factor, grid resolution
Tab 3 - Calibration: crop parameters with descriptions, test run system
Tab 4 - Run:         progress bar, log, full grid simulation
Tab 5 - Outputs:     results table (all parameters), raster loader
"""

import os
from qgis.PyQt.QtWidgets import (
    QDialog, QTabWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QFileDialog, QLineEdit,
    QSpinBox, QDoubleSpinBox, QGroupBox, QFormLayout,
    QTextEdit, QProgressBar, QTableWidget, QTableWidgetItem,
    QWidget, QMessageBox, QHeaderView, QScrollArea, QComboBox
)
from qgis.PyQt.QtCore import Qt, QThread, QSettings
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtCore import QVariant
from qgis.core import (
    QgsVectorLayer, QgsProject, QgsMapLayerProxyModel,
    QgsFeature, QgsField, QgsGeometry, QgsPointXY,
    QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsDistanceArea,
)
from qgis.gui import QgsMapLayerComboBox

from ..core.runner import BatchRunner
from ..core.calibration_runner import CalibrationRunner, compute_n_samples


class MainDialog(QDialog):

    def __init__(self, iface, plugin_dir, parent=None):
        super().__init__(parent)
        self.iface       = iface
        self.plugin_dir  = plugin_dir
        self.runner      = None
        self.thread      = None
        self.cal_runner  = None
        self.cal_thread  = None
        self._draw_layer = None
        self._prev_tool  = None
        self._draw_tool  = None

        # Shared WeatherFetcher — ERA5 and elevation cache persists
        # across calibration test runs and into the full grid simulation.
        # Re-running calibration with the same study area costs zero extra API calls.
        from ..core.weather_fetcher import WeatherFetcher
        self._wx_fetcher = WeatherFetcher()

        self.setWindowTitle("EPIC Kashmir Apple Yield Estimator")

        # By default a plain QDialog on Windows only shows a close button
        # and can feel "stuck" at a fixed size even though nothing forces
        # a fixed size - the missing maximize button and lack of an
        # explicit resize grip make it easy to assume it can't be resized.
        # Explicitly enable minimize/maximize and a system menu, and treat
        # this as a normal resizable top-level window.
        self.setWindowFlags(
            Qt.Window
            | Qt.WindowSystemMenuHint
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowCloseButtonHint
        )
        self.setSizeGripEnabled(True)

        self.setMinimumWidth(740)
        self.setMinimumHeight(640)
        # Sensible default size well above the minimum - drag any edge or
        # corner to resize further, or use the maximize button / titlebar
        # double-click to fill the screen.
        self.resize(900, 760)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._tab_gee_auth(),    "0. GEE Auth")
        self.tabs.addTab(self._tab_input(),       "1. Input")
        self.tabs.addTab(self._tab_settings(),    "2. Settings")
        self.tabs.addTab(self._tab_calibration(), "3. Calibration")
        self.tabs.addTab(self._tab_run(),         "4. Run")
        self.tabs.addTab(self._tab_outputs(),     "5. Outputs")
        self.tabs.addTab(self._tab_hires(),       "6. Hi-Res Rasters")
        layout.addWidget(self.tabs)
        self._refresh_gee_auth_ui()

    # =========================================================================
    # TAB 0 - GEE AUTHENTICATION
    # =========================================================================

    GEE_SETTINGS_KEY = "epic_kashmir_apple/gee_authenticated"

    def _tab_gee_auth(self):
        w = QWidget()
        layout = QVBoxLayout(w)

        note = QLabel(
            "<b>One-time Google Earth Engine authentication.</b><br><br>"
            "Google Earth Engine (used by Tab 6 - Hi-Res Rasters) needs your "
            "Google account linked once per machine. This normally requires "
            "running <code>earthengine authenticate</code> in a terminal - "
            "this tab does it for you with one click, no command line needed.<br><br>"
            "A browser window will open asking you to sign in to Google and "
            "approve access. Once done, this tab remembers it and locks "
            "itself so you don't need to repeat this step."
        )
        note.setWordWrap(True)
        note.setStyleSheet(
            "background:#f0f4f8; padding:8px; border-radius:4px; font-size:11px;"
        )
        layout.addWidget(note)

        grp = QGroupBox("Earth Engine account")
        fg = QFormLayout(grp)

        self.gee_auth_project = QLineEdit()
        self.gee_auth_project.setPlaceholderText(
            "e.g. ee-yourname-project (a GEE cloud project ID)"
        )
        self.gee_auth_project.setToolTip(
            "Every GEE account needs a registered cloud project.\n"
            "Create one free at https://code.earthengine.google.com then\n"
            "paste its project ID here."
        )
        fg.addRow("GEE project ID:", self.gee_auth_project)
        layout.addWidget(grp)

        self.gee_auth_status = QLabel("Status: not yet authenticated on this machine.")
        self.gee_auth_status.setWordWrap(True)
        self.gee_auth_status.setStyleSheet("font-size:11px; padding:4px;")
        layout.addWidget(self.gee_auth_status)

        btn_row = QHBoxLayout()
        self.btn_gee_authenticate = QPushButton("🔑  Authenticate Google Earth Engine")
        self.btn_gee_authenticate.setStyleSheet("font-weight:bold; padding:6px 20px;")
        self.btn_gee_authenticate.clicked.connect(self._run_gee_authenticate)
        btn_row.addWidget(self.btn_gee_authenticate)

        self.btn_gee_reset = QPushButton("Reset / re-authenticate")
        self.btn_gee_reset.clicked.connect(self._reset_gee_auth)
        btn_row.addWidget(self.btn_gee_reset)
        layout.addLayout(btn_row)

        layout.addStretch()
        return w

    def _refresh_gee_auth_ui(self):
        """Freeze the auth tab if a prior session already authenticated."""
        settings = QSettings()
        already = settings.value(self.GEE_SETTINGS_KEY, False, type=bool)
        if already:
            self.gee_auth_status.setText(
                "✓ Already authenticated on this machine. "
                "This tab is locked to prevent re-running authentication "
                "unnecessarily - use 'Reset / re-authenticate' if you need "
                "to switch Google accounts."
            )
            self.gee_auth_status.setStyleSheet(
                "color:#267326; font-size:11px; padding:4px;"
            )
            self.gee_auth_project.setEnabled(False)
            self.btn_gee_authenticate.setEnabled(False)
            saved_project = settings.value(
                self.GEE_SETTINGS_KEY + "_project", "", type=str
            )
            if saved_project and hasattr(self, "gee_project"):
                self.gee_project.setText(saved_project)
            if saved_project:
                self.gee_auth_project.setText(saved_project)

    def _run_gee_authenticate(self):
        from qgis.PyQt.QtWidgets import QApplication
        project = self.gee_auth_project.text().strip()
        if not project:
            QMessageBox.warning(
                self, "Project ID required",
                "Enter a GEE cloud project ID first (see tooltip)."
            )
            return

        self.btn_gee_authenticate.setEnabled(False)
        self.gee_auth_status.setText("Opening browser for Google sign-in...")
        self.gee_auth_status.setStyleSheet("font-size:11px; padding:4px;")

        try:
            import ee
        except ImportError:
            # Automatically install earthengine-api into QGIS's own Python
            # instead of asking the user to open a console and type pip
            # commands themselves. Uses install_package() (in-process pip,
            # NOT subprocess) - see core/dependency_check.py for why:
            # spawning sys.executable as a subprocess can actually launch
            # a second QGIS window instead of running pip, on installs
            # where sys.executable points at the QGIS GUI binary itself.
            self.gee_auth_status.setText(
                "Installing earthengine-api package (one-time, ~10-30s)..."
            )
            self.gee_auth_status.setStyleSheet("font-size:11px; padding:4px;")
            QApplication.processEvents()

            from ..core.dependency_check import install_package
            ok, msg = install_package("earthengine-api")
            if not ok:
                self.gee_auth_status.setText(f"✗ {msg}")
                self.gee_auth_status.setStyleSheet(
                    "color:#c0392b; font-size:11px; padding:4px;"
                )
                self.btn_gee_authenticate.setEnabled(True)
                return

            self.gee_auth_status.setText(
                "Package installed. Opening browser for Google sign-in..."
            )
            QApplication.processEvents()
            try:
                import ee
            except ImportError as e:
                self.gee_auth_status.setText(
                    "✗ Package installed but still not importable in this "
                    f"QGIS session ({e}). Please restart QGIS once and try "
                    "again - Python needs a restart to see a package that "
                    "was just installed."
                )
                self.gee_auth_status.setStyleSheet(
                    "color:#c0392b; font-size:11px; padding:4px;"
                )
                self.btn_gee_authenticate.setEnabled(True)
                return

        try:
            # ee.Authenticate() opens a browser / prints a URL and blocks
            # until the user completes sign-in and pastes back a code (or
            # completes it in-browser depending on earthengine-api version).
            ee.Authenticate()
            ee.Initialize(project=project)
            # Confirms the credentials + project actually work together.
            ee.String("ok").getInfo()

            settings = QSettings()
            settings.setValue(self.GEE_SETTINGS_KEY, True)
            settings.setValue(self.GEE_SETTINGS_KEY + "_project", project)

            if hasattr(self, "gee_project"):
                self.gee_project.setText(project)

            self.gee_auth_status.setText(
                "✓ Authentication successful. Tab locked - you will not need "
                "to do this again on this machine."
            )
            self.gee_auth_status.setStyleSheet(
                "color:#267326; font-size:11px; padding:4px;"
            )
            self.gee_auth_project.setEnabled(False)
        except Exception as e:
            self.gee_auth_status.setText(f"✗ Authentication failed: {e}")
            self.gee_auth_status.setStyleSheet("color:#c0392b; font-size:11px; padding:4px;")
            self.btn_gee_authenticate.setEnabled(True)

    def _reset_gee_auth(self):
        confirm = QMessageBox.question(
            self, "Reset authentication",
            "This unlocks the tab so you can authenticate a different "
            "Google account. Continue?"
        )
        if confirm != QMessageBox.Yes:
            return
        settings = QSettings()
        settings.remove(self.GEE_SETTINGS_KEY)
        settings.remove(self.GEE_SETTINGS_KEY + "_project")
        self.gee_auth_project.setEnabled(True)
        self.btn_gee_authenticate.setEnabled(True)
        self.gee_auth_status.setText("Status: not yet authenticated on this machine.")
        self.gee_auth_status.setStyleSheet("font-size:11px; padding:4px;")

    # =========================================================================
    # TAB 1 - INPUT
    # =========================================================================

    def _tab_input(self):
        w = QWidget()
        outer = QVBoxLayout(w)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner_w = QWidget()
        layout  = QVBoxLayout(inner_w)

        # ── Polygon layer ──────────────────────────────────────────────────
        grp = QGroupBox("Orchard polygons")
        f = QFormLayout(grp)

        self.layer_combo = QgsMapLayerComboBox()
        self.layer_combo.setFilters(QgsMapLayerProxyModel.VectorLayer)
        self.layer_combo.layerChanged.connect(self._on_layer_changed)
        f.addRow("Active layer:", self.layer_combo)

        btn_load = QPushButton(
            "Load from file  (Shapefile / KML / GeoJSON / GPKG)..."
        )
        btn_load.setToolTip(
            "Load a polygon layer from disk.\n"
            "Supported formats: .shp, .kml, .geojson, .gpkg\n"
            "The polygon(s) define the area where EPIC grid points are placed."
        )
        btn_load.clicked.connect(self._load_file)
        f.addRow("", btn_load)

        # Draw on canvas and canvas extent buttons
        draw_row = QHBoxLayout()
        self.btn_draw = QPushButton("  Draw polygon on canvas")
        self.btn_draw.setCheckable(True)
        self.btn_draw.setToolTip(
            "Click to start drawing. Click points on the map to trace the polygon.\n"
            "Double-click to finish each polygon.\n"
            "You can draw multiple polygons - all will be included in the simulation."
        )
        self.btn_draw.clicked.connect(self._toggle_draw)

        btn_extent = QPushButton("  Use current canvas extent")
        btn_extent.setToolTip(
            "Creates a single rectangular polygon matching the current map view.\n"
            "Each click REPLACES the previous extent polygon (does not accumulate).\n"
            "Zoom to your study area first, then click this button."
        )
        btn_extent.clicked.connect(self._use_extent)
        draw_row.addWidget(self.btn_draw)
        draw_row.addWidget(btn_extent)
        f.addRow("", draw_row)

        self.draw_status = QLabel("")
        self.draw_status.setStyleSheet("color:#267326; font-size:11px;")
        f.addRow("", self.draw_status)

        self.field_id = QComboBox()
        self.field_id.setToolTip(
            "Field to use as polygon ID in output filenames and tables.\n"
            "Leave blank to use QGIS feature IDs (1, 2, 3...)."
        )
        f.addRow("ID field:", self.field_id)
        self._on_layer_changed(self.layer_combo.currentLayer())

        layout.addWidget(grp)

        # ── EPIC engine folder ─────────────────────────────────────────────
        grp_eng = QGroupBox("EPIC engine folder")
        fe = QFormLayout(grp_eng)

        eng_note = QLabel(
            "Point to your calibrated EPIC folder (e.g. E:\\EPIC_KASHMIR).\n"
            "The plugin copies this folder for each grid point and only "
            "replaces TX0832.DLY (weather) and EPIC.sit (coordinates).\n"
            "All other files (soil, OPC, crop.dat, CMOD.DAT) are used as-is."
        )
        eng_note.setWordWrap(True)
        eng_note.setStyleSheet("color:#444; font-size:11px;")
        fe.addRow("", eng_note)

        self.engine_dir = QLineEdit()
        self.engine_dir.setPlaceholderText("e.g. E:\\EPIC_KASHMIR")
        btn_eng = QPushButton("Browse...")
        btn_eng.clicked.connect(self._browse_engine)
        eng_row = QHBoxLayout()
        eng_row.addWidget(self.engine_dir)
        eng_row.addWidget(btn_eng)
        fe.addRow("Engine folder:", eng_row)

        # ── Automated engine download (so this works as a single pipeline
        # after `git clone`, without the user running any bash/cmd) ───────
        from ..core.engine_bootstrap import ENGINE_SOURCE_URL, engine_is_ready
        default_engine_dir = os.path.join(self.plugin_dir, "engine")

        dl_note = QLabel(
            "Don't have the engine folder locally? The plugin can download "
            "it automatically from GitHub into its own folder - no terminal "
            "required."
        )
        dl_note.setWordWrap(True)
        dl_note.setStyleSheet("color:#444; font-size:11px;")
        fe.addRow("", dl_note)

        self.engine_download_url = QLineEdit(ENGINE_SOURCE_URL)
        self.engine_download_url.setPlaceholderText(
            "https://github.com/<user>/<repo>/releases/download/v1/engine.zip"
        )
        fe.addRow("Engine download URL:", self.engine_download_url)

        self.btn_download_engine = QPushButton("⬇  Download / verify engine folder")
        self.btn_download_engine.clicked.connect(self._download_engine)
        fe.addRow("", self.btn_download_engine)

        self.engine_download_status = QLabel(
            "Ready." if not engine_is_ready(default_engine_dir)
            else f"✓ Found existing engine at {default_engine_dir}"
        )
        self.engine_download_status.setWordWrap(True)
        self.engine_download_status.setStyleSheet("font-size:11px;")
        fe.addRow("", self.engine_download_status)

        if engine_is_ready(default_engine_dir) and not self.engine_dir.text():
            self.engine_dir.setText(default_engine_dir)

        layout.addWidget(grp_eng)

        # ── Output folder ──────────────────────────────────────────────────
        grp_out = QGroupBox("Output folder")
        fo = QFormLayout(grp_out)
        self.out_dir = QLineEdit()
        self.out_dir.setPlaceholderText("Choose where to save results...")
        btn_out = QPushButton("Browse...")
        btn_out.clicked.connect(self._browse_output)
        out_row = QHBoxLayout()
        out_row.addWidget(self.out_dir)
        out_row.addWidget(btn_out)
        fo.addRow("Output folder:", out_row)
        layout.addWidget(grp_out)

        layout.addStretch()
        scroll.setWidget(inner_w)
        outer.addWidget(scroll)
        return w

    # =========================================================================
    # TAB 2 - SETTINGS
    # =========================================================================

    def _tab_settings(self):
        w = QWidget()
        outer = QVBoxLayout(w)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner_w = QWidget()
        layout  = QVBoxLayout(inner_w)

        # ── Simulation period ─────────────────────────────────────────────
        grp_sim = QGroupBox("Simulation period  (the years EPIC actually simulates)")
        fsim = QFormLayout(grp_sim)

        sim_note = QLabel(
            "This is the real calendar period your outputs will represent.\n"
            "EPICCONT.DAT (NBYR/IYR) and every ACY/raster year label follow this - "
            "not a fixed internal baseline."
        )
        sim_note.setWordWrap(True)
        sim_note.setStyleSheet("color:#444; font-size:11px;")
        fsim.addRow("", sim_note)

        self.sim_start = QSpinBox()
        self.sim_start.setRange(1980, 2035)
        self.sim_start.setValue(2016)
        self.sim_start.setToolTip("First year of the simulation (e.g. 2016).")
        fsim.addRow("Simulation start year:", self.sim_start)

        self.sim_end = QSpinBox()
        self.sim_end.setRange(1980, 2035)
        self.sim_end.setValue(2020)
        self.sim_end.setToolTip("Last year of the simulation (e.g. 2020).")
        fsim.addRow("Simulation end year:", self.sim_end)

        self.sim_start.valueChanged.connect(self._sync_wx_to_sim)
        self.sim_end.valueChanged.connect(self._sync_wx_to_sim)

        layout.addWidget(grp_sim)

        # ── Weather ────────────────────────────────────────────────────────
        grp_wx = QGroupBox("Weather  (Open-Meteo ERA5-Land, free)")
        fw = QFormLayout(grp_wx)

        self.wx_start = QSpinBox()
        self.wx_start.setRange(1940, 2024)
        self.wx_start.setValue(2016)
        self.wx_start.setToolTip(
            "First year to fetch from Open-Meteo ERA5-Land archive.\n"
            "Defaults to match the simulation start year above (1:1 mapping,\n"
            "no cycling). Only widen this range if you specifically want more\n"
            "climate variability cycled into a simulation period ERA5 can't\n"
            "cover directly (e.g. simulating years before ERA5's 1940 start)."
        )
        fw.addRow("ERA5 fetch from year:", self.wx_start)

        self.wx_end = QSpinBox()
        self.wx_end.setRange(1941, 2024)
        self.wx_end.setValue(2020)
        self.wx_end.setToolTip(
            "Last year to fetch from Open-Meteo ERA5-Land archive.\n"
            "Defaults to match the simulation end year above."
        )
        fw.addRow("ERA5 fetch to year:", self.wx_end)

        self.prcp_factor = QDoubleSpinBox()
        self.prcp_factor.setRange(0.01, 5.0)
        self.prcp_factor.setDecimals(3)
        self.prcp_factor.setValue(0.206)
        self.prcp_factor.setToolTip(
            "ERA5-Land systematically overestimates precipitation in orographic\n"
            "(mountain) regions due to coarse 9km resolution missing valleys.\n\n"
            "Kashmir Valley calibrated value: 0.206\n"
            "(ERA5 raw / rain gauge measured = ~5x overestimate)\n\n"
            "Flat agricultural plains (Punjab, Gangetic): 0.8-1.0\n"
            "Other Himalayan valleys: 0.15-0.35 (calibrate with rain gauge data)"
        )
        fw.addRow("Precipitation correction factor:", self.prcp_factor)

        layout.addWidget(grp_wx)

        # ── Grid resolution ────────────────────────────────────────────────
        grp_res = QGroupBox("Simulation grid resolution")
        fr = QFormLayout(grp_res)

        res_note = QLabel(
            "Each grid point inside the polygon receives one independent EPIC0810 simulation.\n"
            "Minimum 250m matches ISRIC SoilGrids soil data resolution.\n"
            "ERA5 weather resolution is ~9km - all grid points in the same 9km cell\n"
            "get the same ERA5 data, but different temperatures via lapse rate correction.\n\n"
            "Warning: 250m over a large district = thousands of EPIC runs."
        )
        res_note.setWordWrap(True)
        res_note.setStyleSheet("color:#444; font-size:11px;")
        fr.addRow("", res_note)

        self.resolution = QComboBox()
        self.resolution.addItem("250m   - maximum detail (matches ISRIC soil)",  250)
        self.resolution.addItem("500m   - recommended for orchard-scale work",   500)
        self.resolution.addItem("1000m  - district overview, fast",             1000)
        self.resolution.addItem("2000m  - regional overview, very fast",        2000)
        self.resolution.setCurrentIndex(1)  # default 500m
        fr.addRow("Grid resolution:", self.resolution)

        layout.addWidget(grp_res)

        # ── Irrigation ───────────────────────────────────────────────────
        grp_irr = QGroupBox("Irrigation")
        fi = QFormLayout(grp_irr)

        irr_note = QLabel(
            "Investigation confirmed this engine's management file has NO "
            "irrigation operation at all - the crop is 100% rainfed by "
            "default. 'Hybrid' mode enables EPIC's auto-irrigation trigger, "
            "so water is applied only when the crop actually becomes "
            "stressed (opportunistic), rather than a fixed calendar "
            "schedule or leaving it purely rainfed."
        )
        irr_note.setWordWrap(True)
        irr_note.setStyleSheet("color:#444; font-size:11px;")
        fi.addRow("", irr_note)

        self.irrigation_mode = QComboBox()
        self.irrigation_mode.addItem("Hybrid (auto-irrigate only when water-stressed)", "hybrid")
        self.irrigation_mode.addItem("Rainfed (no irrigation)", "rainfed")
        fi.addRow("Irrigation mode:", self.irrigation_mode)

        self.irr_opc_filename = QLineEdit("KASH01.OPC")
        self.irr_opc_filename.setToolTip(
            "Management/operation-schedule filename inside the engine folder "
            "(the .OPC file EPICRUN.dat points at for this crop)."
        )
        fi.addRow("Management file:", self.irr_opc_filename)

        self.irr_bir = QDoubleSpinBox()
        self.irr_bir.setRange(0.0, 1.0)
        self.irr_bir.setSingleStep(0.05)
        self.irr_bir.setDecimals(2)
        self.irr_bir.setValue(0.5)
        self.irr_bir.setToolTip(
            "Auto-irrigation trigger: (1-BIR) = fraction of plant water "
            "stress ALLOWED before irrigating. Higher BIR = triggers sooner "
            "(less stress tolerated, more water used); lower BIR = tolerates "
            "more stress before irrigating (more rainfed-leaning).\n"
            "0.5 is a reasonable STARTING point, validated in testing to "
            "give sensible opportunistic behaviour (wet years get little/no "
            "irrigation, dry years get topped up) - not a scientifically "
            "calibrated value for this specific orchard."
        )
        fi.addRow("Auto-irrigation trigger (BIR):", self.irr_bir)

        self.irr_implement_id = QSpinBox()
        self.irr_implement_id.setRange(1, 9999)
        self.irr_implement_id.setValue(530)
        self.irr_implement_id.setToolTip(
            "TILL0810.dat implement ID to use when auto-irrigation fires. "
            "530 = drip irrigation in this engine's till.dat - a reasonable "
            "match for a limited/opportunistic water source. Any implement "
            "ID with IHC=8 (irrigate) in till.dat works."
        )
        fi.addRow("Irrigation implement ID:", self.irr_implement_id)

        self.irr_code = QSpinBox()
        self.irr_code.setRange(0, 5)
        self.irr_code.setValue(5)
        self.irr_code.setToolTip(
            "EPIC.sit site-level irrigation TYPE code - a second, independent "
            "switch from BIR/implement that must also be set for irrigation "
            "to actually occur (confirmed via testing: a site flagged "
            "dryland/0 blocks auto-irrigation regardless of BIR/implement).\n"
            "0=dryland  1=sprinkler  2=furrow  3=fertigation  4=lagoon  5=drip\n"
            "Default 5 (drip) matches the default implement ID above."
        )
        fi.addRow("Site irrigation type (IRR):", self.irr_code)

        self.irr_armn = QDoubleSpinBox()
        self.irr_armn.setRange(1, 5000)
        self.irr_armn.setDecimals(1)
        self.irr_armn.setValue(15.0)
        self.irr_armn.setToolTip(
            "Minimum single irrigation application (mm). The engine's "
            "generic default (~200mm) is sized for large-field flood/furrow "
            "irrigation and was confirmed in testing to silently block ALL "
            "auto-irrigation for drip - the model never applies a single "
            "event that small, so irrigation never fires no matter how "
            "sensitive the trigger is. 15mm is a realistic drip event size."
        )
        fi.addRow("Min single application (mm):", self.irr_armn)

        self.irr_armx = QDoubleSpinBox()
        self.irr_armx.setRange(1, 5000)
        self.irr_armx.setDecimals(1)
        self.irr_armx.setValue(1000.0)
        fi.addRow("Max single application (mm):", self.irr_armx)

        self.irr_vimx = QDoubleSpinBox()
        self.irr_vimx.setRange(1, 10000)
        self.irr_vimx.setDecimals(1)
        self.irr_vimx.setValue(2000.0)
        fi.addRow("Max annual volume (mm/yr):", self.irr_vimx)

        irr_fields = [
            self.irr_opc_filename, self.irr_bir, self.irr_implement_id,
            self.irr_code, self.irr_armn, self.irr_armx, self.irr_vimx,
        ]

        def _toggle_irr_fields(index):
            hybrid = self.irrigation_mode.currentData() == "hybrid"
            for w in irr_fields:
                w.setEnabled(hybrid)

        self.irrigation_mode.currentIndexChanged.connect(_toggle_irr_fields)
        _toggle_irr_fields(0)  # hybrid is now the default -> fields start enabled

        layout.addWidget(grp_irr)

        # ── Soil source ──────────────────────────────────────────────────
        grp_soil = QGroupBox("Soil")
        fs = QFormLayout(grp_soil)

        soil_note = QLabel(
            "The engine's soil file was previously copied unchanged into "
            "every grid point - meaning every point across an entire "
            "polygon used the exact same soil profile regardless of "
            "location. This fetches (or samples) REAL per-point soil "
            "properties instead, so spatial yield variation can come from "
            "soil, not just elevation/weather. Only properties with real "
            "per-point data are overridden; everything else keeps the "
            "engine's original calibrated values."
        )
        soil_note.setWordWrap(True)
        soil_note.setStyleSheet("color:#444; font-size:11px;")
        fs.addRow("", soil_note)

        self.soil_source = QComboBox()
        self.soil_source.addItem("ISRIC SoilGrids (per-point, free, global 250m)", "isric")
        self.soil_source.addItem("My own soil raster(s)", "user")
        self.soil_source.addItem("Engine template only (no spatial variation)", "template")
        fs.addRow("Soil source:", self.soil_source)

        self.sol_filename = QLineEdit("EPIC.sol")
        self.sol_filename.setToolTip(
            "Soil filename inside the engine folder (the .sol file "
            "EPICRUN.dat points at)."
        )
        fs.addRow("Soil filename:", self.sol_filename)

        # User raster pickers - one per property, only relevant when
        # "My own soil raster(s)" is selected above.
        self.soil_raster_fields = {}
        soil_props = [
            ("ph",      "pH raster:"),
            ("oc",      "Organic carbon (OC) raster:"),
            ("ec",      "Electrical conductivity (EC) raster:"),
            ("bd",      "Bulk density (BD) raster:"),
            ("n",       "Nitrogen (N) raster:"),
            ("p",       "Phosphorus (P) raster:"),
            ("k",       "Potassium (K) raster:"),
            ("texture", "Texture class raster (USDA 1-12):"),
        ]
        for key, label in soil_props:
            row = QHBoxLayout()
            field = QLineEdit()
            field.setPlaceholderText(f"Optional - path to {key.upper()} GeoTIFF...")
            btn = QPushButton("Browse...")
            btn.clicked.connect(lambda _, f=field: self._browse_soil_raster(f))
            row.addWidget(field)
            row.addWidget(btn)
            fs.addRow(label, row)
            self.soil_raster_fields[key] = field

        def _toggle_soil_fields():
            src = self.soil_source.currentData()
            self.sol_filename.setEnabled(src != "template")
            for f in self.soil_raster_fields.values():
                f.setEnabled(src == "user")

        self.soil_source.currentIndexChanged.connect(_toggle_soil_fields)
        _toggle_soil_fields()

        layout.addWidget(grp_soil)

        # ── Run settings ───────────────────────────────────────────────────
        grp_run = QGroupBox("Run settings")
        frr = QFormLayout(grp_run)

        self.n_workers = QSpinBox()
        self.n_workers.setRange(1, 32)
        self.n_workers.setValue(4)
        self.n_workers.setToolTip(
            "Number of EPIC0810.exe processes to run simultaneously.\n"
            "Recommended: number of CPU cores minus 1.\n"
            "Setting too high may slow things if RAM is exhausted."
        )
        frr.addRow("Parallel workers:", self.n_workers)

        self.timeout = QSpinBox()
        self.timeout.setRange(30, 3600)
        self.timeout.setValue(300)
        self.timeout.setToolTip(
            "Seconds to wait per grid point before declaring a timeout.\n"
            "300s (5 minutes) is adequate for 40-year simulations.\n"
            "Increase if simulations are timing out on a slow machine."
        )
        frr.addRow("Timeout per point (seconds):", self.timeout)

        layout.addWidget(grp_run)

        # ── Fixed simulation info ──────────────────────────────────────────
        info = QLabel(
            "<b>Fixed simulation configuration (Kashmir apple):</b><br>"
            "Crop: Apple EPIC #82 (IDC=4 annual-mode workaround for perennial)<br>"
            "Simulation period: set above (EPICCONT.DAT NBYR/IYR patched per run)<br>"
            "Soil: set above (ISRIC per-point / your own rasters / engine template)<br>"
            "Management: from KASH01.OPC in engine folder (rainfed by default; "
            "see Irrigation section above)<br>"
            "Elevation correction: -0.6 C per 100m above 1650m reference"
        )
        info.setWordWrap(True)
        info.setStyleSheet(
            "background:#f0f4f0; padding:8px; border-radius:4px; font-size:11px;"
        )
        layout.addWidget(info)

        layout.addStretch()
        scroll.setWidget(inner_w)
        outer.addWidget(scroll)
        return w

    # =========================================================================
    # TAB 3 - CALIBRATION
    # =========================================================================

    def _tab_calibration(self):
        w = QWidget()
        outer = QVBoxLayout(w)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner_w = QWidget()
        layout  = QVBoxLayout(inner_w)

        note = QLabel(
            "<b>Calibration parameters override values in crop.dat for each simulation run.</b><br>"
            "Default values are the Kashmir Valley validated calibration.<br>"
            "Hover over any field for literature ranges, validated values, and guidance.<br>"
            "Use the <b>Calibration test run</b> section below to validate before the full simulation."
        )
        note.setWordWrap(True)
        note.setStyleSheet(
            "background:#f0f4f8; padding:8px; border-radius:4px; font-size:11px;"
        )
        layout.addWidget(note)

        # ── Yield parameters ──────────────────────────────────────────────
        grp_yield = QGroupBox("Yield parameters")
        fy = QFormLayout(grp_yield)

        self.cal_wa = self._cspin(45.0, 1.0, 100.0, 1,
            "<b>WA - Radiation use efficiency (kg/ha per MJ/m2)</b><br><br>"
            "Controls biomass accumulation per unit of intercepted solar radiation.<br><br>"
            "<b>Kashmir validated value: 45.0</b><br>"
            "EPIC crop.dat default for apple: 15.0<br>"
            "Literature for C3 crops: 10-30 g/MJ<br><br>"
            "<i>Why 45.0?</i> Apple is a perennial simulated in annual mode "
            "(IDC=4 workaround). The elevated WA compensates for missing "
            "perennial carbohydrate storage in roots and woody tissue.<br><br>"
            "Effect: Higher WA -> more biomass -> higher yield.<br>"
            "Scale using the 'Calculate WA from observed yield' button below."
        )
        fy.addRow("WA  (radiation use efficiency):", self.cal_wa)

        self.cal_hi = self._cspin(0.40, 0.01, 0.99, 2,
            "<b>HI - Harvest index (dimensionless, 0-1)</b><br><br>"
            "Fraction of total above-ground biomass that becomes harvestable fruit.<br>"
            "Yield (t/ha) = Biomass (t/ha) x HI<br><br>"
            "<b>Kashmir validated value: 0.40</b><br>"
            "Literature for apple: 0.25-0.45 (Lakso and Marius 1988)<br>"
            "European high-density orchards: 0.35-0.50<br>"
            "Traditional low-density orchards (Kashmir): 0.25-0.40<br><br>"
            "Effect: Higher HI -> more fruit per unit biomass.<br>"
            "Do not exceed 0.50 without field calibration data."
        )
        fy.addRow("HI  (harvest index):", self.cal_hi)

        self.cal_dmla = self._cspin(3.0, 0.5, 10.0, 1,
            "<b>DMLA - Maximum leaf area index (m2/m2)</b><br><br>"
            "Peak LAI reached at full canopy development during growing season.<br><br>"
            "<b>Kashmir validated value: 3.0</b><br>"
            "Traditional low-density orchards (Kashmir): 2.5-3.5<br>"
            "Measured values at SKUAST-K: 2.8-3.2<br>"
            "High-density modern orchards: 4.0-6.0<br><br>"
            "Effect: Higher DMLA -> more radiation interception -> higher biomass.<br>"
            "Set lower for sparse or degraded orchards."
        )
        fy.addRow("DMLA  (max leaf area index):", self.cal_dmla)

        layout.addWidget(grp_yield)

        # ── Temperature parameters ────────────────────────────────────────
        grp_temp = QGroupBox("Temperature parameters")
        ft = QFormLayout(grp_temp)

        self.cal_top = self._cspin(22.0, 5.0, 45.0, 1,
            "<b>TOP - Optimal temperature for growth (degrees C)</b><br><br>"
            "Temperature at which the crop grows fastest.<br>"
            "Growth rate decreases above and below this value.<br><br>"
            "<b>Kashmir validated value: 22.0 C</b><br>"
            "Literature for apple: 18-24 C (Tromp 2005)<br>"
            "Red Delicious (Kashmir): 20-24 C<br>"
            "Golden Delicious: 18-22 C<br><br>"
            "Effect: Days near TOP produce maximum growth.<br>"
            "Adjust for different cultivars or significantly different elevations."
        )
        ft.addRow("TOP  (optimal temperature C):", self.cal_top)

        self.cal_tbs = self._cspin(6.0, 0.0, 20.0, 1,
            "<b>TBS - Base temperature (degrees C)</b><br><br>"
            "Temperature below which no crop growth occurs.<br>"
            "Also used as base for calculating plant heat units (PHU).<br><br>"
            "<b>Kashmir validated value: 6.0 C</b><br>"
            "Literature for apple: 4-7 C (Zavalloni et al. 2006)<br>"
            "Standard value in most apple phenology models: 4-6 C<br><br>"
            "Effect: Lower TBS -> more heat units accumulated -> "
            "model matures earlier.<br>"
            "Higher TBS -> fewer heat units -> delayed harvest in simulation."
        )
        ft.addRow("TBS  (base temperature C):", self.cal_tbs)

        layout.addWidget(grp_temp)

        # ── Phenology ─────────────────────────────────────────────────────
        grp_phen = QGroupBox("Phenology parameters")
        fp = QFormLayout(grp_phen)

        self.cal_phu = self._cspin(1200.0, 100.0, 5000.0, 0,
            "<b>PHU - Plant heat units to maturity (degree-days)</b><br><br>"
            "Total heat units (accumulated degrees above TBS) from budbreak "
            "to harvest maturity.<br><br>"
            "<b>Kashmir validated value: 1200 degree-days</b><br>"
            "Early cultivars (Ambri, Early Shanbursa): 900-1100<br>"
            "Mid-season (Red Delicious, Kashmir): 1150-1250<br>"
            "Late cultivars (Fuji, Granny Smith): 1300-1600<br><br>"
            "Effect: Controls harvest date. Higher PHU -> later harvest.<br>"
            "Calibrate against observed harvest date for your specific cultivar."
        )
        fp.addRow("PHU  (heat units to maturity):", self.cal_phu)

        plant_row = QHBoxLayout()
        self.cal_plant_mo = QSpinBox(); self.cal_plant_mo.setRange(1, 12)
        self.cal_plant_mo.setValue(3)
        self.cal_plant_da = QSpinBox(); self.cal_plant_da.setRange(1, 31)
        self.cal_plant_da.setValue(10)
        plant_row.addWidget(self.cal_plant_mo)
        plant_row.addWidget(QLabel("/"))
        plant_row.addWidget(self.cal_plant_da)
        plant_row.addWidget(QLabel("   (month / day)"))
        plant_row.addStretch()
        self.cal_plant_mo.setToolTip(
            "<b>Budbreak date (month / day)</b><br><br>"
            "For apple in annual simulation mode, this is the budbreak date -<br>"
            "the start of the growing season, NOT when a new tree is planted.<br><br>"
            "<b>Kashmir validated value: March 10</b><br>"
            "SKUAST-K phenology data: March 5-20 for Kashmir Valley<br>"
            "Low elevation orchards (below 1500m): earlier, ~March 1-10<br>"
            "High elevation orchards (above 2000m): later, ~March 15-25"
        )
        fp.addRow("Budbreak date:", plant_row)

        harv_row = QHBoxLayout()
        self.cal_harv_mo = QSpinBox(); self.cal_harv_mo.setRange(1, 12)
        self.cal_harv_mo.setValue(9)
        self.cal_harv_da = QSpinBox(); self.cal_harv_da.setRange(1, 31)
        self.cal_harv_da.setValue(20)
        harv_row.addWidget(self.cal_harv_mo)
        harv_row.addWidget(QLabel("/"))
        harv_row.addWidget(self.cal_harv_da)
        harv_row.addWidget(QLabel("   (month / day)"))
        harv_row.addStretch()
        self.cal_harv_mo.setToolTip(
            "<b>Harvest date (month / day)</b><br><br>"
            "Target harvest date in the OPC management schedule.<br><br>"
            "<b>Kashmir validated value: September 20</b><br>"
            "Red Delicious clones (Kashmir): September 15-30<br>"
            "Ambri / Maharaji (early cultivar): August 15 - September 1<br>"
            "American Apricot (very early): late July - early August<br>"
            "Late Delicious clones: September 25 - October 10"
        )
        fp.addRow("Harvest date:", harv_row)

        layout.addWidget(grp_phen)

        # ── Observed yield scaling ────────────────────────────────────────
        grp_obs = QGroupBox("Scale WA to observed yield  (optional)")
        fo = QFormLayout(grp_obs)

        fo.addRow("", QLabel(
            "Enter observed mean yield to auto-calculate WA.\n"
            "Sources: J&K Directorate of Horticulture, NHB district data,\n"
            "SKUAST-K surveys, or your own field measurements."
        ))

        self.cal_obs_yield = self._cspin(0.0, 0.0, 200.0, 2,
            "<b>Observed mean yield (t/ha)</b><br><br>"
            "Enter 0 to skip. The plugin back-calculates WA to approximately "
            "match this yield given the current HI value.<br><br>"
            "Formula: WA = (observed_yield / HI / 10) x 15<br><br>"
            "Typical Kashmir Valley apple yields:<br>"
            "  Traditional orchards: 4-8 t/ha<br>"
            "  Improved management:  8-15 t/ha<br>"
            "  High-density modern:  15-30 t/ha<br><br>"
            "Always document the observed yield source in your MRV methodology."
        )
        fo.addRow("Observed mean yield (t/ha):", self.cal_obs_yield)

        self.cal_obs_source = QLineEdit()
        self.cal_obs_source.setPlaceholderText(
            "e.g. J&K Horticulture Dept. 2022, district mean"
        )
        fo.addRow("Data source:", self.cal_obs_source)

        btn_scale = QPushButton("Calculate WA from observed yield")
        btn_scale.clicked.connect(self._scale_wa)
        fo.addRow("", btn_scale)

        self.cal_preview = QLabel("Yield estimate: set WA and HI above")
        self.cal_preview.setStyleSheet(
            "color:#267326; font-style:italic; font-size:11px;"
        )
        fo.addRow("", self.cal_preview)

        layout.addWidget(grp_obs)

        # Reset button
        btn_reset = QPushButton("Reset all to Kashmir validated defaults")
        btn_reset.clicked.connect(self._reset_calibration)
        layout.addWidget(btn_reset)

        # ── Calibration test run ──────────────────────────────────────────
        grp_test = QGroupBox("Calibration test run")
        ftest = QVBoxLayout(grp_test)

        ftest.addWidget(QLabel(
            "Test your calibration parameters on N random points before the full simulation.\n"
            "N is auto-calculated from polygon area:\n"
            "  <1 km2: 10 points  |  1 km2: 20  |  10 km2: 30  |  "
            "100 km2: 50  |  >2000 km2: 100\n"
            "Sampling: stratified random (one point per grid cell) - "
            "ensures spatial coverage.\n"
            "Typical runtime: 30-120 seconds."
        ))

        self.cal_n_label = QLabel("N sample points: (calculated from polygon area on run)")
        self.cal_n_label.setStyleSheet("font-weight:bold; color:#267326;")
        ftest.addWidget(self.cal_n_label)

        self.cal_progress = QProgressBar()
        self.cal_progress.setRange(0, 100)
        ftest.addWidget(self.cal_progress)

        self.cal_status = QLabel("")
        ftest.addWidget(self.cal_status)

        cal_btn_row = QHBoxLayout()
        self.btn_cal_run = QPushButton("▶  Run calibration test")
        self.btn_cal_run.setStyleSheet("font-weight:bold; padding:6px 20px;")
        self.btn_cal_run.clicked.connect(self._start_cal_run)
        self.btn_cal_cancel = QPushButton("■  Cancel")
        self.btn_cal_cancel.setEnabled(False)
        self.btn_cal_cancel.clicked.connect(self._cancel_cal_run)
        cal_btn_row.addWidget(self.btn_cal_run)
        cal_btn_row.addWidget(self.btn_cal_cancel)
        ftest.addLayout(cal_btn_row)

        # Results panel (hidden until test completes)
        self.cal_results_grp = QGroupBox("Test run results")
        self.cal_results_grp.setVisible(False)
        rv = QVBoxLayout(self.cal_results_grp)

        self.cal_result_table = QTableWidget(0, 5)
        self.cal_result_table.setHorizontalHeaderLabels([
            "Parameter", "Mean", "Std", "Min", "Max"
        ])
        self.cal_result_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch
        )
        self.cal_result_table.setMaximumHeight(280)
        rv.addWidget(self.cal_result_table)

        self.cal_verdict = QLabel("")
        self.cal_verdict.setWordWrap(True)
        self.cal_verdict.setStyleSheet("padding:8px; border-radius:4px; font-size:11px;")
        rv.addWidget(self.cal_verdict)

        ftest.addWidget(self.cal_results_grp)
        layout.addWidget(grp_test)

        layout.addStretch()
        scroll.setWidget(inner_w)
        outer.addWidget(scroll)
        return w

    # =========================================================================
    # TAB 4 - RUN
    # =========================================================================

    def _tab_run(self):
        w = QWidget()
        layout = QVBoxLayout(w)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        self.progress_label = QLabel("Ready - configure inputs then click Run")
        layout.addWidget(self.progress_label)

        btn_row = QHBoxLayout()
        self.btn_run = QPushButton("▶   Run full grid simulation")
        self.btn_run.setStyleSheet("font-weight:bold; padding:8px 24px;")
        self.btn_run.clicked.connect(self._start_run)
        self.btn_cancel = QPushButton("■   Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_run)
        btn_row.addWidget(self.btn_run)
        btn_row.addWidget(self.btn_cancel)
        layout.addLayout(btn_row)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QFont("Courier New", 9))
        layout.addWidget(self.log)
        return w

    # =========================================================================
    # TAB 5 - OUTPUTS
    # =========================================================================

    def _tab_outputs(self):
        w = QWidget()
        layout = QVBoxLayout(w)

        # Results table
        grp = QGroupBox("Simulation results  (mean values per grid point, all parameters)")
        tv = QVBoxLayout(grp)

        self.yield_table = QTableWidget(0, 25)
        self.yield_table.setHorizontalHeaderLabels([
            "Point ID", "Lat", "Lon",
            "Yield mean\n(t/ha)", "Yield std\n(t/ha)", "Yield min\n(t/ha)",
            "Yield max\n(t/ha)", "CV%", "Years",
            "Biomass\n(t/ha)", "Harvest\nIndex", "N yield\n(kg/ha)", "P yield\n(kg/ha)",
            "Water use\neff (kg/mm)", "Avail water\n(mm)", "Rainfall\n(mm)",
            "Runoff\n(mm)", "Irrigation\napplied (mm)",
            "Water\nstress", "N\nstress", "P\nstress", "Temp\nstress",
            "Aeration\nstress",
            "Yield production\n(kg, this pixel)", "Biomass production\n(kg, this pixel)",
        ])
        self.yield_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeToContents
        )
        self.yield_table.setAlternatingRowColors(True)
        tv.addWidget(self.yield_table)

        btn_export = QPushButton("Export table to CSV...")
        btn_export.clicked.connect(self._export_table_csv)
        tv.addWidget(btn_export)
        layout.addWidget(grp)

        # Raster outputs
        grp_r = QGroupBox("GeoTIFF raster outputs  (EPSG:4326, one pixel per simulation)")
        rv = QVBoxLayout(grp_r)
        rv.addWidget(QLabel(
            "After a successful run, period-mean GeoTIFFs are written to the "
            "output folder (filenames include the simulated year range), "
            "plus one file per individual year in annual_rasters/:\n\n"
            "Yield:       yield_mean_YYYY-YYYY.tif  |  yield_stdev_...tif\n"
            "Biomass:     biomass_mean_...tif  |  harvest_index_...tif\n"
            "Nutrients:   n_in_yield_...tif  |  p_in_yield_...tif\n"
            "Water:       avail_water_mm_...tif  |  rainfall_mm_...tif  |  "
            "runoff_mm_...tif  |  irrigation_applied_mm_...tif  |  "
            "water_use_eff_...tif\n"
            "Economics:   production_cost_usd_ha_...tif\n"
            "Stress:      stress_water.tif  |  stress_nitrogen.tif  |  "
            "stress_phosphorus.tif\n"
            "             stress_temp.tif  |  stress_aeration.tif\n\n"
            "Note: there is no soil-erosion raster - EPIC0810's ACY output "
            "(what this plugin reads) doesn't contain a real erosion column; "
            "an earlier version mislabeled production cost as erosion, which "
            "has been corrected.\n\n"
            "Each pixel = one independent EPIC0810 simulation (no interpolation)."
        ))
        btn_load = QPushButton("Load all rasters into QGIS canvas")
        btn_load.clicked.connect(self._load_rasters)
        rv.addWidget(btn_load)

        # Selective raster loading - same checkbox-list pattern as the
        # Hi-Res tab, for when you only want a few specific rasters in
        # the canvas instead of all ~16+ of them at once.
        rv.addWidget(QLabel("Or select specific rasters to load:"))
        from qgis.PyQt.QtWidgets import QListWidget
        self.output_raster_list = QListWidget()
        self.output_raster_list.setMaximumHeight(160)
        rv.addWidget(self.output_raster_list)

        btn_refresh_list = QPushButton("Refresh list from output folder")
        btn_refresh_list.clicked.connect(self._refresh_output_raster_list)
        rv.addWidget(btn_refresh_list)

        btn_load_checked = QPushButton("Load CHECKED rasters into QGIS canvas")
        btn_load_checked.clicked.connect(self._load_checked_output_rasters)
        rv.addWidget(btn_load_checked)

        layout.addWidget(grp_r)

        btn_open = QPushButton("Open output folder")
        btn_open.clicked.connect(self._open_folder)
        layout.addWidget(btn_open)

        layout.addStretch()
        return w

    # =========================================================================
    # HELPER METHODS
    # =========================================================================

    def _cspin(self, val, lo, hi, decimals=2, tip=""):
        """Create a QDoubleSpinBox with tooltip. Connects to yield preview."""
        sb = QDoubleSpinBox()
        sb.setRange(lo, hi)
        sb.setDecimals(decimals)
        sb.setValue(val)
        if tip:
            sb.setToolTip(tip)
        sb.valueChanged.connect(self._update_yield_preview)
        return sb

    def _update_yield_preview(self):
        """Rough yield preview based on WA and HI only."""
        try:
            wa  = self.cal_wa.value()
            hi  = self.cal_hi.value()
            est = round((wa / 15.0) * 10.0 * hi, 2)
            self.cal_preview.setText(
                f"Rough yield estimate: ~{est:.1f} t/ha  "
                f"(preview only - run calibration test for accurate results)"
            )
        except Exception:
            pass

    def _scale_wa(self):
        """Back-calculate WA from observed yield."""
        obs = self.cal_obs_yield.value()
        if obs <= 0:
            QMessageBox.information(
                self, "No yield entered",
                "Enter an observed mean yield (t/ha) first."
            )
            return
        hi = self.cal_hi.value()
        if hi <= 0:
            return
        wa_new = min(100.0, round((obs / hi / 10.0) * 15.0, 1))
        self.cal_wa.setValue(wa_new)
        self.log.append(
            f"WA set to {wa_new} to target observed yield {obs:.2f} t/ha "
            f"(HI={hi:.2f}). Document this scaling in your MRV report."
        )

    def _sync_wx_to_sim(self):
        """
        Keep the ERA5 fetch window defaulted to the simulation period so
        DLY years map 1:1 onto EPICCONT.DAT's NBYR/IYR with no cycling,
        unless the user has deliberately widened the ERA5 range themselves.
        """
        if not hasattr(self, "wx_start"):
            return
        self.wx_start.blockSignals(True)
        self.wx_end.blockSignals(True)
        self.wx_start.setValue(max(self.wx_start.minimum(), self.sim_start.value()))
        self.wx_end.setValue(min(self.wx_end.maximum(), self.sim_end.value()))
        self.wx_start.blockSignals(False)
        self.wx_end.blockSignals(False)

    def _reset_calibration(self):
        """Reset all calibration values to Kashmir validated defaults."""
        self.cal_wa.setValue(45.0)
        self.cal_hi.setValue(0.40)
        self.cal_dmla.setValue(3.0)
        self.cal_top.setValue(22.0)
        self.cal_tbs.setValue(6.0)
        self.cal_phu.setValue(1200.0)
        self.cal_plant_mo.setValue(3)
        self.cal_plant_da.setValue(10)
        self.cal_harv_mo.setValue(9)
        self.cal_harv_da.setValue(20)
        self.cal_obs_yield.setValue(0.0)

    def _collect_params(self):
        """Gather all UI values into params dict. Raises ValueError on missing input."""
        layer = self.layer_combo.currentLayer()
        if not layer:
            raise ValueError("No polygon layer selected.")
        engine = self.engine_dir.text().strip()
        if not engine or not os.path.isdir(engine):
            raise ValueError("EPIC engine folder not found.")
        if not os.path.exists(os.path.join(engine, "EPIC0810.exe")):
            raise ValueError(f"EPIC0810.exe not found in:\n{engine}")
        out = self.out_dir.text().strip()
        if not out:
            raise ValueError("No output folder selected.")
        os.makedirs(out, exist_ok=True)

        if self.sim_end.value() < self.sim_start.value():
            raise ValueError("Simulation end year is before start year.")

        return {
            "layer":         layer,
            "id_field":      self.field_id.currentText(),
            "engine_dir":    engine,
            "out_dir":       out,
            "sim_year_start": self.sim_start.value(),
            "sim_year_end":   self.sim_end.value(),
            "wx_year_start": self.wx_start.value(),
            "wx_year_end":   self.wx_end.value(),
            "prcp_factor":   self.prcp_factor.value(),
            "resolution_m":  self.resolution.currentData(),
            "n_workers":     self.n_workers.value(),
            "timeout":       self.timeout.value(),
            "irrigation_mode": self.irrigation_mode.currentData(),
            "irr_opc_filename": self.irr_opc_filename.text().strip(),
            "irr_bir":         self.irr_bir.value(),
            "irr_implement_id": self.irr_implement_id.value(),
            "irr_code":        self.irr_code.value(),
            "irr_armn":        self.irr_armn.value(),
            "irr_armx":        self.irr_armx.value(),
            "irr_vimx":        self.irr_vimx.value(),
            "soil_source":     self.soil_source.currentData(),
            "sol_filename":    self.sol_filename.text().strip() or "EPIC.sol",
            "user_soil_rasters": {
                key: field.text().strip()
                for key, field in self.soil_raster_fields.items()
                if field.text().strip()
            },
            "cal_wa":        self.cal_wa.value(),
            "cal_hi":        self.cal_hi.value(),
            "cal_dmla":      self.cal_dmla.value(),
            "cal_top":       self.cal_top.value(),
            "cal_tbs":       self.cal_tbs.value(),
            "cal_phu":       self.cal_phu.value(),
            "cal_plant_mo":  self.cal_plant_mo.value(),
            "cal_plant_da":  self.cal_plant_da.value(),
            "cal_harv_mo":   self.cal_harv_mo.value(),
            "cal_harv_da":   self.cal_harv_da.value(),
        }

    # ── Full grid run ──────────────────────────────────────────────────────

    def _start_run(self):
        try:
            params = self._collect_params()
        except ValueError as e:
            QMessageBox.warning(self, "Missing input", str(e))
            return

        self.tabs.setCurrentIndex(3)
        self.log.clear()
        self.progress_bar.setValue(0)
        self.btn_run.setEnabled(False)
        self.btn_cancel.setEnabled(True)

        self.runner = BatchRunner(params, self.plugin_dir, self._wx_fetcher)
        self.thread = QThread()
        self.runner.moveToThread(self.thread)
        self.thread.started.connect(self.runner.run)
        self.runner.progress.connect(self._on_progress)
        self.runner.log_msg.connect(self.log.append)
        self.runner.finished.connect(self._on_finished)
        self.runner.finished.connect(self.thread.quit)
        self.thread.start()

    def _cancel_run(self):
        if self.runner:
            self.runner.cancel()
        self.btn_cancel.setEnabled(False)

    def _on_progress(self, pct, msg):
        self.progress_bar.setValue(pct)
        self.progress_label.setText(msg)

    def _on_finished(self, results):
        self.btn_run.setEnabled(True)
        self.btn_cancel.setEnabled(False)

        self.yield_table.setRowCount(len(results))
        for row, (pid, s) in enumerate(sorted(results.items())):
            def cell(val, d=2):
                return QTableWidgetItem(
                    f"{val:.{d}f}" if isinstance(val, float) else str(val)
                )
            self.yield_table.setItem(row,  0, cell(pid, 0))
            self.yield_table.setItem(row,  1, cell(s.get("lat", 0), 5))
            self.yield_table.setItem(row,  2, cell(s.get("lon", 0), 5))
            self.yield_table.setItem(row,  3, cell(s["mean"]))
            self.yield_table.setItem(row,  4, cell(s["std"]))
            self.yield_table.setItem(row,  5, cell(s["min"]))
            self.yield_table.setItem(row,  6, cell(s["max"]))
            self.yield_table.setItem(row,  7, cell(s["cv_pct"], 1))
            self.yield_table.setItem(row,  8, cell(s["n_years"], 0))
            self.yield_table.setItem(row,  9, cell(s["biom_mean"]))
            self.yield_table.setItem(row, 10, cell(s["hi_mean"], 3))
            self.yield_table.setItem(row, 11, cell(s["yln_mean"], 1))
            self.yield_table.setItem(row, 12, cell(s["ylp_mean"], 1))
            self.yield_table.setItem(row, 13, cell(s["wuef_mean"], 3))
            self.yield_table.setItem(row, 14, cell(s["caw_mean"], 1))
            self.yield_table.setItem(row, 15, cell(s["rain_mean"], 1))
            self.yield_table.setItem(row, 16, cell(s["runoff_mean"], 1))
            self.yield_table.setItem(row, 17, cell(s["irga_mean"], 1))
            self.yield_table.setItem(row, 18, cell(s["ws_mean"], 1))
            self.yield_table.setItem(row, 19, cell(s["ns_mean"], 1))
            self.yield_table.setItem(row, 20, cell(s["ps_mean"], 1))
            self.yield_table.setItem(row, 21, cell(s["ts_mean"], 1))
            self.yield_table.setItem(row, 22, cell(s["as_mean"], 1))
            self.yield_table.setItem(row, 23, cell(
                s.get("yield_production_kg", 0.0), 1
            ))
            self.yield_table.setItem(row, 24, cell(
                s.get("biomass_production_kg", 0.0), 1
            ))

        self.tabs.setCurrentIndex(4)

    # ── Calibration test run ───────────────────────────────────────────────

    def _start_cal_run(self):
        try:
            params = self._collect_params()
        except ValueError as e:
            QMessageBox.warning(self, "Missing input", str(e))
            return

        # Calculate N from polygon area
        crs_wgs = QgsCoordinateReferenceSystem("EPSG:4326")
        xform   = QgsCoordinateTransform(
            params["layer"].crs(), crs_wgs, QgsProject.instance()
        )
        total_area = 0.0
        for feat in params["layer"].getFeatures():
            g = feat.geometry()
            g.transform(xform)
            da = QgsDistanceArea()
            da.setSourceCrs(crs_wgs, QgsProject.instance().transformContext())
            da.setEllipsoid("WGS84")
            total_area += da.measureArea(g)

        n = compute_n_samples(total_area)
        self.cal_n_label.setText(
            f"N = {n} sample points  (area: {total_area/1e6:.3f} km2)"
        )

        self.btn_cal_run.setEnabled(False)
        self.btn_cal_cancel.setEnabled(True)
        self.cal_progress.setValue(0)
        self.cal_status.setText("Starting calibration test run...")
        self.cal_results_grp.setVisible(False)

        self.cal_runner = CalibrationRunner(params, self.plugin_dir, self._wx_fetcher)
        self.cal_thread = QThread()
        self.cal_runner.moveToThread(self.cal_thread)
        self.cal_thread.started.connect(self.cal_runner.run)
        self.cal_runner.progress.connect(self._on_cal_progress)
        self.cal_runner.log_msg.connect(self.log.append)
        self.cal_runner.finished.connect(self._on_cal_finished)
        self.cal_runner.finished.connect(self.cal_thread.quit)
        self.cal_thread.start()

    def _cancel_cal_run(self):
        if self.cal_runner:
            self.cal_runner.cancel()
        self.btn_cal_cancel.setEnabled(False)

    def _on_cal_progress(self, pct, msg):
        self.cal_progress.setValue(pct)
        self.cal_status.setText(msg)

    def _on_cal_finished(self, cal_stats):
        self.btn_cal_run.setEnabled(True)
        self.btn_cal_cancel.setEnabled(False)

        if not cal_stats:
            self.cal_status.setText("Calibration test failed - check Run tab log")
            return

        n = cal_stats.get("n_points", 0)
        self.cal_status.setText(f"Complete - {n} points simulated")
        self.cal_results_grp.setVisible(True)

        rows = [
            ("Yield (t/ha)",              cal_stats["yield"]),
            ("Biomass (t/ha)",             cal_stats["biomass"]),
            ("Harvest index",              cal_stats["harvest_idx"]),
            ("N in yield (kg/ha)",         cal_stats["n_yield"]),
            ("P in yield (kg/ha)",         cal_stats["p_yield"]),
            ("Avail water (mm)",           cal_stats["avail_water"]),
            ("Rainfall (mm)",              cal_stats["rainfall"]),
            ("Runoff (mm)",                cal_stats["runoff"]),
            ("Irrigation applied (mm)",    cal_stats["irrigation"]),
            ("Water stress",               cal_stats["ws"]),
            ("N stress",                   cal_stats["ns"]),
            ("Temp stress",                cal_stats["ts"]),
        ]

        self.cal_result_table.setRowCount(len(rows))
        for i, (label, s) in enumerate(rows):
            self.cal_result_table.setItem(i, 0, QTableWidgetItem(label))
            self.cal_result_table.setItem(i, 1, QTableWidgetItem(f"{s['mean']:.2f}"))
            self.cal_result_table.setItem(i, 2, QTableWidgetItem(f"{s['std']:.2f}"))
            self.cal_result_table.setItem(i, 3, QTableWidgetItem(f"{s['min']:.2f}"))
            self.cal_result_table.setItem(i, 4, QTableWidgetItem(f"{s['max']:.2f}"))

        # Calibration verdict
        obs = self.cal_obs_yield.value()
        sim = cal_stats["yield"]["mean"]
        std = cal_stats["yield"]["std"]
        roi_area_ha = cal_stats.get("roi_area_ha", 0.0)
        sim_total_t = cal_stats.get("total_production_t", 0.0)
        obs_total_t = round(obs * roi_area_ha, 1) if obs > 0 else 0.0

        production_line = (
            f"ROI area: {roi_area_ha:.2f} ha.  "
            f"Estimated total production: {sim_total_t:,.1f} t"
            + (f"  (vs. {obs_total_t:,.1f} t expected from observed yield x "
               f"ROI area)" if obs > 0 else "")
            + "\n"
        )

        if obs > 0:
            diff_pct = abs(sim - obs) / obs * 100
            if diff_pct <= 10:
                text  = (
                    production_line +
                    f"GOOD CALIBRATION  - "
                    f"Simulated {sim:.2f} t/ha vs observed {obs:.2f} t/ha "
                    f"({diff_pct:.1f}% difference). "
                    f"Proceed to full grid simulation."
                )
                color = "#d4edda"
            elif diff_pct <= 25:
                direction = "above" if sim > obs else "below"
                text  = (
                    production_line +
                    f"ACCEPTABLE  - "
                    f"Simulated {sim:.2f} t/ha vs observed {obs:.2f} t/ha "
                    f"({diff_pct:.1f}% difference, {direction}). "
                    f"Consider adjusting WA (current: {self.cal_wa.value():.1f})."
                )
                color = "#fff3cd"
            else:
                action = "Decrease" if sim > obs else "Increase"
                text  = (
                    production_line +
                    f"POOR CALIBRATION  - "
                    f"Simulated {sim:.2f} t/ha vs observed {obs:.2f} t/ha "
                    f"({diff_pct:.1f}% difference). "
                    f"{action} WA (current: {self.cal_wa.value():.1f}) and re-run test."
                )
                color = "#f8d7da"
            self.cal_verdict.setText(text)
            self.cal_verdict.setStyleSheet(
                f"padding:8px; border-radius:4px; background:{color}; font-size:11px;"
            )
        else:
            self.cal_verdict.setText(
                production_line +
                f"Simulated mean yield: {sim:.2f} +/- {std:.2f} t/ha  "
                f"({n} points, 40-year mean). "
                f"Enter observed yield above for calibration verdict."
            )
            self.cal_verdict.setStyleSheet(
                "padding:8px; border-radius:4px; background:#e8f4f8; font-size:11px;"
            )

    # ── Layer / polygon tools ──────────────────────────────────────────────

    def _on_layer_changed(self, layer):
        self.field_id.clear()
        if layer:
            self.field_id.addItem("(use feature ID)")
            for field in layer.fields():
                self.field_id.addItem(field.name())

    def _load_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open orchard layer", "",
            "Vector files (*.shp *.kml *.geojson *.gpkg)"
        )
        if not path:
            return
        name  = os.path.splitext(os.path.basename(path))[0]
        layer = QgsVectorLayer(path, name, "ogr")
        if not layer.isValid():
            QMessageBox.warning(self, "Error", f"Could not load:\n{path}")
            return
        QgsProject.instance().addMapLayer(layer)
        self.layer_combo.setLayer(layer)

    def _download_engine(self):
        from ..core.engine_bootstrap import ensure_engine
        url = self.engine_download_url.text().strip()
        self.btn_download_engine.setEnabled(False)
        self.engine_download_status.setText("Starting download...")

        def progress_cb(pct, msg):
            self.engine_download_status.setText(msg)
            from qgis.PyQt.QtWidgets import QApplication
            QApplication.processEvents()

        engine_dir, ok, msg = ensure_engine(
            self.plugin_dir, repo_url=url, progress_cb=progress_cb
        )
        self.btn_download_engine.setEnabled(True)
        if ok:
            self.engine_dir.setText(engine_dir)
            self.engine_download_status.setText(f"✓ Engine ready at {engine_dir}")
            self.engine_download_status.setStyleSheet("color:#267326; font-size:11px;")
        else:
            self.engine_download_status.setText(f"✗ {msg}")
            self.engine_download_status.setStyleSheet("color:#c0392b; font-size:11px;")

    def _browse_soil_raster(self, field):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select soil raster", "", "GeoTIFF (*.tif *.tiff)"
        )
        if path:
            field.setText(path)

    def _browse_engine(self):
        path = QFileDialog.getExistingDirectory(self, "Select EPIC engine folder")
        if path:
            self.engine_dir.setText(path)

    def _browse_output(self):
        path = QFileDialog.getExistingDirectory(self, "Select output folder")
        if path:
            self.out_dir.setText(path)

    def _toggle_draw(self, checked):
        from qgis.gui import QgsMapToolCapture
        canvas = self.iface.mapCanvas()
        if checked:
            layer = self._ensure_draw_layer()
            canvas.setCurrentLayer(layer)
            self._prev_tool = canvas.mapTool()
            self._draw_tool = QgsMapToolCapture(
                canvas, self.iface.cadDockWidget(),
                QgsMapToolCapture.CapturePolygon
            )
            self._draw_tool.captureComplete.connect(self._on_captured)
            canvas.setMapTool(self._draw_tool)
            self.btn_draw.setText("  Drawing... (double-click to finish)")
            self.draw_status.setText(
                "Click map to place vertices. Double-click to finish polygon."
            )
        else:
            self._stop_draw()

    def _stop_draw(self):
        canvas = self.iface.mapCanvas()
        if self._prev_tool:
            canvas.setMapTool(self._prev_tool)
        self.btn_draw.setChecked(False)
        self.btn_draw.setText("  Draw polygon on canvas")
        n = self._draw_layer.featureCount() if self._draw_layer else 0
        self.draw_status.setText(f"{n} polygon(s) in 'Drawn orchards' layer.")

    def _on_captured(self):
        from qgis.gui import QgsMapToolCapture
        canvas = self.iface.mapCanvas()
        if not self._draw_tool or not self._draw_layer:
            return
        try:
            ring = [self._draw_tool.mapToLayerCoordinates(self._draw_layer, p)
                    for p in self._draw_tool.points()]
            geom = QgsGeometry.fromPolygonXY([ring])
        except Exception:
            return
        if geom.isEmpty():
            return
        layer = self._draw_layer
        layer.startEditing()
        feat = QgsFeature(layer.fields())
        feat.setAttribute("id", f"drawn_{layer.featureCount()+1}")
        feat.setGeometry(geom)
        layer.addFeature(feat)
        layer.commitChanges()
        layer.triggerRepaint()
        self.draw_status.setText(
            f"{layer.featureCount()} polygon(s) drawn. "
            "Keep drawing or click button to stop."
        )
        # Re-arm tool for next polygon
        self._draw_tool = QgsMapToolCapture(
            canvas, self.iface.cadDockWidget(),
            QgsMapToolCapture.CapturePolygon
        )
        self._draw_tool.captureComplete.connect(self._on_captured)
        canvas.setMapTool(self._draw_tool)

    def _use_extent(self):
        """
        Create single polygon from current canvas extent.
        Each click REPLACES the previous extent polygon.
        Uses dedicated 'Canvas extent' layer separate from drawn polygons.
        """
        canvas = self.iface.mapCanvas()
        extent = canvas.extent()
        if extent.isEmpty():
            return

        # Find or create dedicated extent layer
        extent_layer = None
        for lyr in QgsProject.instance().mapLayers().values():
            if lyr.name() == "Canvas extent":
                extent_layer = lyr
                break
        if extent_layer is None:
            crs_str = QgsProject.instance().crs().authid() or "EPSG:4326"
            extent_layer = QgsVectorLayer(
                f"Polygon?crs={crs_str}", "Canvas extent", "memory"
            )
            provider = extent_layer.dataProvider()
            provider.addAttributes([QgsField("id", QVariant.String)])
            extent_layer.updateFields()
            QgsProject.instance().addMapLayer(extent_layer)

        # Delete previous extent polygon (reset - always 1 feature)
        extent_layer.startEditing()
        extent_layer.deleteFeatures(
            [f.id() for f in extent_layer.getFeatures()]
        )

        ring = [
            QgsPointXY(extent.xMinimum(), extent.yMinimum()),
            QgsPointXY(extent.xMaximum(), extent.yMinimum()),
            QgsPointXY(extent.xMaximum(), extent.yMaximum()),
            QgsPointXY(extent.xMinimum(), extent.yMaximum()),
            QgsPointXY(extent.xMinimum(), extent.yMinimum()),
        ]
        geom = QgsGeometry.fromPolygonXY([ring])
        feat = QgsFeature(extent_layer.fields())
        feat.setAttribute("id", "extent_1")
        feat.setGeometry(geom)
        extent_layer.addFeature(feat)
        extent_layer.commitChanges()
        extent_layer.triggerRepaint()

        self.layer_combo.setLayer(extent_layer)
        self.draw_status.setText(
            "Canvas extent set (1 polygon). "
            "Click again to update to new extent."
        )

    def _ensure_draw_layer(self):
        """Get or create the 'Drawn orchards' layer."""
        if self._draw_layer is not None:
            return self._draw_layer
        crs_str = QgsProject.instance().crs().authid() or "EPSG:4326"
        layer = QgsVectorLayer(
            f"Polygon?crs={crs_str}", "Drawn orchards", "memory"
        )
        provider = layer.dataProvider()
        provider.addAttributes([QgsField("id", QVariant.String)])
        layer.updateFields()
        QgsProject.instance().addMapLayer(layer)
        self._draw_layer = layer
        self.layer_combo.setLayer(layer)
        return layer

    # ── Output tab methods ─────────────────────────────────────────────────

    def _export_table_csv(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export results", "simulation_results.csv", "CSV (*.csv)"
        )
        if not path:
            return
        import csv
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            headers = [
                self.yield_table.horizontalHeaderItem(c).text().replace("\n", " ")
                for c in range(self.yield_table.columnCount())
            ]
            w.writerow(headers)
            for row in range(self.yield_table.rowCount()):
                w.writerow([
                    self.yield_table.item(row, c).text()
                    for c in range(self.yield_table.columnCount())
                ])
        self.log.append(f"Table exported: {path}")

    def _refresh_output_raster_list(self):
        out = self.out_dir.text()
        self.output_raster_list.clear()
        if not out or not os.path.isdir(out):
            QMessageBox.information(self, "No output folder",
                "Set/browse to an output folder first (Tab 1).")
            return
        from qgis.PyQt.QtWidgets import QListWidgetItem
        found = sorted(f for f in os.listdir(out) if f.endswith(".tif"))
        for fname in found:
            item = QListWidgetItem(fname)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            # Same sensible default as the Hi-Res tab: pre-check the two
            # most commonly wanted rasters, leave the rest unchecked so
            # loading everything still requires an explicit action.
            default_checked = fname.startswith(("yield_mean", "biomass_mean"))
            item.setCheckState(Qt.Checked if default_checked else Qt.Unchecked)
            item.setData(Qt.UserRole, os.path.join(out, fname))
            self.output_raster_list.addItem(item)
        if not found:
            QMessageBox.information(self, "Nothing found",
                f"No .tif rasters found in:\n{out}\n\nRun the full simulation first.")
        else:
            self.log.append(f"Raster list refreshed: {len(found)} file(s) found.")

    def _load_checked_output_rasters(self):
        paths = []
        for i in range(self.output_raster_list.count()):
            item = self.output_raster_list.item(i)
            if item.checkState() == Qt.Checked:
                paths.append(item.data(Qt.UserRole))
        if not paths:
            QMessageBox.warning(self, "Nothing checked",
                "Check at least one raster in the list above "
                "(click 'Refresh list from output folder' if the list is empty).")
            return
        from qgis.core import QgsRasterLayer
        count = 0
        for path in paths:
            fname = os.path.basename(path)
            layer = QgsRasterLayer(path, fname[:-4], "gdal")
            if layer.isValid():
                QgsProject.instance().addMapLayer(layer)
                count += 1
        self.log.append(f"Loaded {count}/{len(paths)} checked raster(s) into QGIS canvas.")

    def _load_rasters(self):
        out = self.out_dir.text()
        if not out or not os.path.isdir(out):
            return
        from qgis.core import QgsRasterLayer
        count = 0
        for fname in sorted(os.listdir(out)):
            if fname.endswith(".tif"):
                layer = QgsRasterLayer(
                    os.path.join(out, fname), fname[:-4], "gdal"
                )
                if layer.isValid():
                    QgsProject.instance().addMapLayer(layer)
                    count += 1
        self.log.append(f"Loaded {count} rasters into QGIS canvas.")

    def _open_folder(self):
        import subprocess, sys
        out = self.out_dir.text()
        if not out:
            return
        if sys.platform == "win32":
            subprocess.Popen(["explorer", out])

    # =========================================================================
    # TAB 6 - HI-RES RASTERS (Spectral Downscaling)
    # =========================================================================

    def _tab_hires(self):
        w = QWidget()
        outer = QVBoxLayout(w)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner_w = QWidget()
        layout  = QVBoxLayout(inner_w)

        # Info note
        note = QLabel(
            "<b>Spectral downscaling using Sentinel-2 NDVI (10m resolution).</b><br><br>"
            "EPIC simulates at 250m/500m — this tab uses Sentinel-2 spectral indices "
            "to redistribute yield spatially within each coarse pixel, producing "
            "10m output rasters.<br><br>"
            "<b>Scientific basis:</b> Lobell et al. (2010), Becker-Reshef et al. (2010)<br>"
            "Assumes yield is proportional to canopy NDVI within each EPIC grid cell.<br><br>"
            "<b>Run the full simulation in Tab 4 first</b>, then use this tab."
        )
        note.setWordWrap(True)
        note.setStyleSheet(
            "background:#f0f4f8; padding:8px; border-radius:4px; font-size:11px;"
        )
        layout.addWidget(note)

        # Data source
        grp_src = QGroupBox("Sentinel-2 data source")
        fs = QFormLayout(grp_src)

        src_note = QLabel(
            "Primary: Google Earth Engine (GEE) — requires project ID\n"
            "Fallback: Copernicus Data Space API — no authentication needed\n"
            "Plugin tries GEE first; falls back to Copernicus automatically."
        )
        src_note.setStyleSheet("color:#444; font-size:11px;")
        fs.addRow("", src_note)

        self.gee_project = QLineEdit()
        self.gee_project.setPlaceholderText(
            "e.g. ee-yourname-project  (leave blank to use Copernicus only)"
        )
        self.gee_project.setToolTip(
            "Your Google Earth Engine project ID.\n"
            "Find it at: https://code.earthengine.google.com (top-left dropdown)\n"
            "Leave blank to skip GEE and use Copernicus Data Space directly."
        )
        fs.addRow("GEE project ID:", self.gee_project)

        btn_test_gee = QPushButton("Test GEE connection")
        btn_test_gee.clicked.connect(self._test_gee)
        fs.addRow("", btn_test_gee)
        self.gee_status = QLabel("")
        self.gee_status.setStyleSheet("font-size:11px;")
        fs.addRow("", self.gee_status)

        layout.addWidget(grp_src)

        # Date range and cloud filter
        grp_date = QGroupBox("Imagery parameters")
        fd = QFormLayout(grp_date)

        date_note = QLabel(
            "Select the growing season period for Sentinel-2 imagery.\n"
            "For Kashmir apple: June-September gives peak canopy NDVI.\n"
            "Use peak growing season for best yield-NDVI correlation."
        )
        date_note.setStyleSheet("color:#444; font-size:11px;")
        fd.addRow("", date_note)

        self.hires_date_start = QLineEdit("2023-06-01")
        self.hires_date_start.setToolTip(
            "Start date for Sentinel-2 scene search (YYYY-MM-DD).\n"
            "Use peak growing season: June for Kashmir apple orchards."
        )
        fd.addRow("Date from (YYYY-MM-DD):", self.hires_date_start)

        self.hires_date_end = QLineEdit("2023-09-30")
        self.hires_date_end.setToolTip(
            "End date for Sentinel-2 scene search (YYYY-MM-DD).\n"
            "Use end of growing season before harvest."
        )
        fd.addRow("Date to (YYYY-MM-DD):", self.hires_date_end)

        self.hires_cloud = QSpinBox()
        self.hires_cloud.setRange(1, 100)
        self.hires_cloud.setValue(20)
        self.hires_cloud.setToolTip(
            "Maximum cloud cover percentage per scene.\n"
            "Lower = fewer but cleaner scenes.\n"
            "For Kashmir: 20-30% is realistic due to monsoon cloud cover.\n"
            "If no scenes found, increase this value."
        )
        fd.addRow("Max cloud cover (%):", self.hires_cloud)

        layout.addWidget(grp_date)

        # Downscaling method
        grp_method = QGroupBox("Downscaling method")
        fm = QFormLayout(grp_method)

        method_note = QLabel(
            "<b>Option A — NDVI weighting</b> (fast, transparent):\n"
            "  yield_10m = yield_250m × (NDVI_10m / mean_NDVI_in_cell)\n"
            "  Each 10m pixel scaled relative to its NDVI within the EPIC cell.\n\n"
            "<b>Option B — Linear regression</b> (stronger, requires sklearn):\n"
            "  yield = a + b×NDVI + c×EVI\n"
            "  Trained on EPIC outputs, predicted at 10m. Bias-corrected.\n"
            "  Requires: pip install scikit-learn"
        )
        method_note.setStyleSheet("color:#333; font-size:11px;")
        fm.addRow("", method_note)

        from qgis.PyQt.QtWidgets import QCheckBox
        self.method_a = QCheckBox("Option A — NDVI weighting")
        self.method_a.setChecked(True)
        fm.addRow("", self.method_a)

        self.method_b = QCheckBox("Option B — Regression (NDVI + EVI)")
        self.method_b.setChecked(False)
        fm.addRow("", self.method_b)

        layout.addWidget(grp_method)

        # Input raster(s) — multi-select, same spirit as the low-res
        # multi-raster outputs in Tab 5. Each checked raster is downscaled
        # independently (own NDVI/spectral-index fetch skipped/reused,
        # own conservation + uncertainty outputs).
        grp_inp = QGroupBox("Input EPIC raster(s)")
        fi = QFormLayout(grp_inp)

        fi.addRow("", QLabel(
            "Select one or more EPIC output rasters to downscale (yield_mean,\n"
            "biomass_mean, per-year rasters in annual_rasters/, stress maps, etc.)\n"
            "Each parameter uses the spectral index best suited to it (see below)."
        ))

        from qgis.PyQt.QtWidgets import QListWidget, QAbstractItemView
        self.hires_raster_list = QListWidget()
        self.hires_raster_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.hires_raster_list.setMinimumHeight(140)
        fi.addRow("Available rasters:", self.hires_raster_list)

        btn_refresh = QPushButton("Refresh from output folder")
        btn_refresh.setToolTip(
            "Scan the Tab 1 output folder (including annual_rasters/) for "
            ".tif files and list them here with checkboxes."
        )
        btn_refresh.clicked.connect(self._refresh_hires_list)
        btn_add_file = QPushButton("Add file manually...")
        btn_add_file.clicked.connect(self._browse_hires_input)
        btn_row = QHBoxLayout()
        btn_row.addWidget(btn_refresh)
        btn_row.addWidget(btn_add_file)
        fi.addRow("", btn_row)

        layout.addWidget(grp_inp)

        # Spectral index selection
        grp_idx = QGroupBox("Spectral index per parameter")
        fx = QFormLayout(grp_idx)
        fx.addRow("", QLabel(
            "NDVI correlates well with canopy vigour (yield, biomass) but poorly\n"
            "with soil-water or nutrient-related outputs. Each parameter is\n"
            "auto-matched to a literature-supported index; override if needed."
        ))
        self.hires_index_mode = QComboBox()
        self.hires_index_mode.addItem(
            "Auto — match index to parameter (recommended)", "auto"
        )
        self.hires_index_mode.addItem("Force NDVI for all parameters", "ndvi")
        self.hires_index_mode.addItem("Force SAVI for all parameters", "savi")
        self.hires_index_mode.addItem("Force NDRE for all parameters", "ndre")
        self.hires_index_mode.addItem("Force NDWI/NDMI for all parameters", "ndwi")
        fx.addRow("Index selection:", self.hires_index_mode)
        layout.addWidget(grp_idx)

        # Run
        self.hires_progress = QProgressBar()
        self.hires_progress.setRange(0, 100)
        layout.addWidget(self.hires_progress)

        self.hires_status = QLabel("Ready — run full simulation first, then downscale here.")
        layout.addWidget(self.hires_status)

        btn_hires_row = QHBoxLayout()
        self.btn_hires_run = QPushButton("▶  Run spectral downscaling")
        self.btn_hires_run.setStyleSheet("font-weight:bold; padding:6px 20px;")
        self.btn_hires_run.clicked.connect(self._start_hires)
        self.btn_hires_cancel = QPushButton("■  Cancel")
        self.btn_hires_cancel.setEnabled(False)
        self.btn_hires_cancel.clicked.connect(self._cancel_hires)
        btn_hires_row.addWidget(self.btn_hires_run)
        btn_hires_row.addWidget(self.btn_hires_cancel)
        layout.addLayout(btn_hires_row)

        # Results - a checkable list of what was actually processed, so
        # loading into the canvas is a deliberate per-file choice rather
        # than an all-or-nothing button.
        self.hires_results_grp = QGroupBox("Processed hi-res outputs")
        self.hires_results_grp.setVisible(False)
        hr = QVBoxLayout(self.hires_results_grp)
        self.hires_results_label = QLabel("")
        self.hires_results_label.setWordWrap(True)
        hr.addWidget(self.hires_results_label)

        hr.addWidget(QLabel("Select which outputs to load into the QGIS canvas:"))
        self.hires_output_list = QListWidget()
        self.hires_output_list.setMinimumHeight(120)
        hr.addWidget(self.hires_output_list)

        load_btn_row = QHBoxLayout()
        btn_load_hires = QPushButton("Load selected into QGIS canvas")
        btn_load_hires.clicked.connect(self._load_hires_rasters)
        btn_select_all_hires = QPushButton("Select all")
        btn_select_all_hires.clicked.connect(lambda: self._set_all_hires_output_checks(True))
        btn_select_none_hires = QPushButton("Select none")
        btn_select_none_hires.clicked.connect(lambda: self._set_all_hires_output_checks(False))
        load_btn_row.addWidget(btn_load_hires)
        load_btn_row.addWidget(btn_select_all_hires)
        load_btn_row.addWidget(btn_select_none_hires)
        hr.addLayout(load_btn_row)

        layout.addWidget(self.hires_results_grp)

        layout.addStretch()
        scroll.setWidget(inner_w)
        outer.addWidget(scroll)
        return w

    # ── Tab 6 slots ────────────────────────────────────────────────────────

    def _refresh_hires_list(self):
        out = self.out_dir.text().strip()
        if not out or not os.path.isdir(out):
            QMessageBox.information(self, "No output folder",
                "Set output folder in Tab 1 first.")
            return
        self.hires_raster_list.clear()
        found = []
        for fname in sorted(os.listdir(out)):
            if fname.lower().endswith((".tif", ".tiff")):
                found.append(os.path.join(out, fname))
        annual_dir = os.path.join(out, "annual_rasters")
        if os.path.isdir(annual_dir):
            for fname in sorted(os.listdir(annual_dir)):
                if fname.lower().endswith((".tif", ".tiff")):
                    found.append(os.path.join(annual_dir, fname))

        from qgis.PyQt.QtWidgets import QListWidgetItem
        for path in found:
            item = QListWidgetItem(os.path.relpath(path, out))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            default_checked = os.path.basename(path).startswith(
                ("yield_mean", "biomass_mean")
            )
            item.setCheckState(Qt.Checked if default_checked else Qt.Unchecked)
            item.setData(Qt.UserRole, path)
            self.hires_raster_list.addItem(item)

        if not found:
            QMessageBox.information(self, "Nothing found",
                f"No .tif rasters found in:\n{out}\n\nRun the full simulation first.")
        else:
            self.hires_status.setText(f"Found {len(found)} raster(s). Check the ones to downscale.")

    def _get_checked_hires_rasters(self):
        paths = []
        for i in range(self.hires_raster_list.count()):
            item = self.hires_raster_list.item(i)
            if item.checkState() == Qt.Checked:
                paths.append(item.data(Qt.UserRole))
        return paths

    def _test_gee(self):
        """Test GEE connection with the provided project ID."""
        from qgis.PyQt.QtWidgets import QApplication
        project = self.gee_project.text().strip()
        try:
            import ee
        except ImportError:
            # In-process pip install (NOT subprocess) - see
            # core/dependency_check.install_package for why: spawning
            # sys.executable as a subprocess can launch a second QGIS
            # window instead of running pip, on installs where
            # sys.executable points at the QGIS GUI binary itself.
            self.gee_status.setText(
                "Installing earthengine-api package (one-time, ~10-30s)..."
            )
            self.gee_status.setStyleSheet("font-size:11px;")
            QApplication.processEvents()

            from ..core.dependency_check import install_package
            ok, msg = install_package("earthengine-api")
            if not ok:
                self.gee_status.setText(f"✗ {msg}")
                self.gee_status.setStyleSheet("color:#c0392b; font-size:11px;")
                return

            try:
                import ee
            except ImportError as e:
                self.gee_status.setText(
                    "✗ Package installed but not importable yet in this "
                    f"session ({e}). Please restart QGIS once and retry."
                )
                self.gee_status.setStyleSheet("color:#c0392b; font-size:11px;")
                return

        try:
            if project:
                ee.Initialize(project=project)
            else:
                ee.Initialize()
            result = ee.String("GEE connected").getInfo()
            self.gee_status.setText(f"✓ {result}")
            self.gee_status.setStyleSheet("color:#267326; font-size:11px;")
        except Exception as e:
            self.gee_status.setText(f"✗ GEE error: {e}")
            self.gee_status.setStyleSheet("color:#c0392b; font-size:11px;")

    def _browse_hires_input(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Select EPIC raster(s)", "", "GeoTIFF (*.tif *.tiff)"
        )
        if not paths:
            return
        from qgis.PyQt.QtWidgets import QListWidgetItem
        out = self.out_dir.text().strip()
        for path in paths:
            label = os.path.relpath(path, out) if out else path
            item = QListWidgetItem(label)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            # Match Refresh's convention: only auto-check yield_mean/
            # biomass_mean by default - manually adding several files at
            # once in the file dialog (e.g. Ctrl+A) should NOT silently
            # select all of them for processing.
            default_checked = os.path.basename(path).startswith(
                ("yield_mean", "biomass_mean")
            )
            item.setCheckState(Qt.Checked if default_checked else Qt.Unchecked)
            item.setData(Qt.UserRole, path)
            self.hires_raster_list.addItem(item)

    def _start_hires(self):
        from ..core.spectral_downscaler import SpectralDownscaler

        rasters = self._get_checked_hires_rasters()
        if not rasters:
            QMessageBox.warning(self, "Error",
                "Check at least one raster in the list above "
                "(click 'Refresh from output folder' if the list is empty).")
            return

        methods = []
        if self.method_a.isChecked():
            methods.append("A")
        if self.method_b.isChecked():
            methods.append("B")
        if not methods:
            QMessageBox.warning(self, "Error", "Select at least one downscaling method.")
            return

        out = self.out_dir.text().strip()
        if not out:
            QMessageBox.warning(self, "Error", "No output folder set in Tab 1.")
            return

        hires_out = os.path.join(out, "hires_rasters")
        os.makedirs(hires_out, exist_ok=True)

        params = {
            "yield_raster_paths": rasters,
            "out_dir":           hires_out,
            "gee_project":       self.gee_project.text().strip(),
            "date_start":        self.hires_date_start.text().strip(),
            "date_end":          self.hires_date_end.text().strip(),
            "cloud_pct":         self.hires_cloud.value(),
            "methods":           methods,
            "index_mode":        self.hires_index_mode.currentData(),
        }
        self.btn_hires_run.setEnabled(False)
        self.btn_hires_cancel.setEnabled(True)
        self.hires_progress.setValue(0)
        self.hires_status.setText(
            f"Starting spectral downscaling for {len(rasters)} raster(s)..."
        )
        self.hires_results_grp.setVisible(False)

        self._hires_runner = SpectralDownscaler(params)
        self._hires_thread = QThread()
        self._hires_runner.moveToThread(self._hires_thread)
        self._hires_thread.started.connect(self._hires_runner.run)
        self._hires_runner.progress.connect(self._on_hires_progress)
        self._hires_runner.log_msg.connect(self.log.append)
        self._hires_runner.finished.connect(self._on_hires_finished)
        self._hires_runner.finished.connect(self._hires_thread.quit)
        self._hires_thread.start()

    def _cancel_hires(self):
        if hasattr(self, "_hires_runner"):
            self._hires_runner.cancel()
        self.btn_hires_cancel.setEnabled(False)

    def _on_hires_progress(self, pct, msg):
        self.hires_progress.setValue(pct)
        self.hires_status.setText(msg)

    def _on_hires_finished(self, outputs):
        self.btn_hires_run.setEnabled(True)
        self.btn_hires_cancel.setEnabled(False)

        if not outputs:
            self.hires_status.setText(
                "Downscaling failed — check Run tab log for details."
            )
            return

        self.hires_results_grp.setVisible(True)
        lines = ["Downscaled rasters written:\n"]
        self.hires_output_list.clear()
        from qgis.PyQt.QtWidgets import QListWidgetItem

        for param_name, methods_dict in outputs.items():
            lines.append(f"  {param_name}:")
            for method, paths in methods_dict.items():
                out_path = paths.get("value") if isinstance(paths, dict) else paths
                unc_path = paths.get("uncertainty") if isinstance(paths, dict) else None
                prod_path = paths.get("production") if isinstance(paths, dict) else None
                if out_path and os.path.exists(out_path):
                    size_mb = os.path.getsize(out_path) / 1024 / 1024
                    lines.append(
                        f"    Option {method}: {os.path.basename(out_path)} ({size_mb:.1f} MB)"
                    )
                    item = QListWidgetItem(
                        f"{param_name}  [Option {method}]  ({size_mb:.1f} MB)"
                    )
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Checked)
                    item.setData(Qt.UserRole, (
                        f"{param_name}_10m_option{method}", out_path
                    ))
                    self.hires_output_list.addItem(item)
                if prod_path and os.path.exists(prod_path):
                    lines.append(
                        f"      + production (kg): {os.path.basename(prod_path)} "
                        f"- sum this raster's pixels directly for total production"
                    )
                    prod_item = QListWidgetItem(
                        f"{param_name}  [Option {method}]  production (kg)"
                    )
                    prod_item.setFlags(prod_item.flags() | Qt.ItemIsUserCheckable)
                    prod_item.setCheckState(Qt.Checked)
                    prod_item.setData(Qt.UserRole, (
                        f"{param_name}_10m_option{method}_production_kg", prod_path
                    ))
                    self.hires_output_list.addItem(prod_item)
                if unc_path and os.path.exists(unc_path):
                    lines.append(f"      + uncertainty: {os.path.basename(unc_path)}")
                    unc_item = QListWidgetItem(
                        f"{param_name}  [Option {method}]  uncertainty"
                    )
                    unc_item.setFlags(unc_item.flags() | Qt.ItemIsUserCheckable)
                    unc_item.setCheckState(Qt.Unchecked)
                    unc_item.setData(Qt.UserRole, (
                        f"{param_name}_10m_option{method}_uncertainty", unc_path
                    ))
                    self.hires_output_list.addItem(unc_item)

        lines.append(
            "\nResolution: ~10m (Sentinel-2)\n"
            "Method A: index-weighted, mass-conserving spatial redistribution\n"
            "Method B: regression-predicted, per-cell mass-conserving\n"
            "Uncertainty rasters quantify confidence at each 10m pixel - "
            "unchecked by default below, check to load them too."
        )
        self.hires_results_label.setText("\n".join(lines))
        self._hires_outputs = outputs

    def _set_all_hires_output_checks(self, checked):
        state = Qt.Checked if checked else Qt.Unchecked
        for i in range(self.hires_output_list.count()):
            self.hires_output_list.item(i).setCheckState(state)

    def _load_hires_rasters(self):
        from qgis.core import QgsRasterLayer
        count = 0
        for i in range(self.hires_output_list.count()):
            item = self.hires_output_list.item(i)
            if item.checkState() != Qt.Checked:
                continue
            name, path = item.data(Qt.UserRole)
            if path and os.path.exists(path):
                layer = QgsRasterLayer(path, name, "gdal")
                if layer.isValid():
                    QgsProject.instance().addMapLayer(layer)
                    count += 1
        if count == 0:
            QMessageBox.information(
                self, "Nothing selected",
                "Check at least one output in the list above before loading."
            )
        else:
            self.log.append(f"Loaded {count} selected hi-res raster(s) into QGIS canvas.")

    # =========================================================================
    # TAB 6 - HI-RES RASTERS
    # =========================================================================

    def closeEvent(self, event):
        if self.btn_draw.isChecked():
            self._stop_draw()
        super().closeEvent(event)
