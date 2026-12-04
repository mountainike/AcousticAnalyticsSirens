import os
import json
import uuid
import glob
import numpy as np
import pandas as pd
import geopandas as gpd
import zipfile
import re
from datetime import datetime
from shapely.ops import unary_union
from csv_importer import SmartCSVImporter
import config

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QDockWidget, QWidget, QVBoxLayout,
    QPushButton, QLabel, QLineEdit, QComboBox, QMessageBox, QFileDialog,
    QTabWidget, QFormLayout, QHBoxLayout, QMenu, QSpinBox, QDoubleSpinBox,
    QGroupBox, QFrame, QCheckBox, QDialog, QDialogButtonBox, QListWidget,
    QListWidgetItem, QSlider, QScrollArea, QInputDialog
)
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtCore import QUrl, QObject, pyqtSlot, QThread, pyqtSignal, Qt, QPoint, QTimer
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWebChannel import QWebChannel
from bridge import WebChannelBridge # Import the communication bridge
from SirenClass import Siren # Import the Siren class
from siren_type_loader import load_siren_types_from_folder
from SirenProgressDialog import run_siren_calculation_with_progress
from GISLayerClass import GISLayer
from ContourLevelsDialog import ContourLevelsDialog
from ExportContoursDialog import ExportContoursDialog
from ImpedancePresetDialog import ImpedancePresetDialog
from KmlExport import write_kml
import ContourColorScale

import warnings
warnings.filterwarnings('error') 

# Conversion Constants (Used internally for display/storage consistency)
FEET_TO_METERS = 0.3048
METERS_TO_FEET = 1 / FEET_TO_METERS # approx 3.28084
NUM_SAMPLES = 100

# --- New Persistent Widget for Siren Details ---
class SirenDetailsEditor(QWidget):
    """A dedicated, persistent widget for editing a single siren's properties."""
    
    # Signal to notify the main app when the user saves changes
    properties_saved = pyqtSignal(str) 

    def __init__(self, parent=None, siren_types=None, directional_types=None):
        super().__init__(parent)
        self.siren_types = siren_types or []
        # name -> bool, which siren types have a directivity table (see
        # siren_type_loader.py) - gates whether the Direction field below
        # is meaningful for the currently selected type.
        self.directional_types = directional_types or {}
        self.active_siren_data = None
        self.setup_ui()
        self.setDisabled(True) # Start disabled until a siren is selected

    def setup_ui(self):
        layout = QVBoxLayout(self)
        
        group = QGroupBox("Selected Siren Details")
        form_layout = QFormLayout(group)
        
        # 1. ID (Read-only, hidden)
        self.id_label = QLabel("ID:")
        self.id_value = QLabel("N/A")
        
        # 2. Siren Name
        self.name_input = QLineEdit()
        form_layout.addRow("Name:", self.name_input)

        # 3. Location (Editable)
        self.lat_input = QLineEdit()
        self.lat_input.setPlaceholderText("e.g., 35.595")
        self.lng_input = QLineEdit()
        self.lng_input.setPlaceholderText("e.g., -82.551")
        form_layout.addRow("Latitude:", self.lat_input)
        form_layout.addRow("Longitude:", self.lng_input)

        # 4. Height (SpinBox)
        self.height_input = QSpinBox()
        self.height_input.setRange(5, 200) # Sensible range for siren towers
        self.height_input.setSuffix(" ft")
        form_layout.addRow("Height:", self.height_input)
        
        # 5. Siren Type (Dropdown)
        self.type_combo = QComboBox()
        self.type_combo.addItems(self.siren_types)
        self.type_combo.currentTextChanged.connect(self._update_direction_enabled_state)
        form_layout.addRow("Type:", self.type_combo)

        # 5b. Direction (compass bearing the type's 0-degree directivity
        # angle points to) - only meaningful for directional siren types;
        # greyed out for omnidirectional ones, where every angle is the same.
        self.direction_input = QDoubleSpinBox()
        self.direction_input.setRange(0, 360)
        self.direction_input.setDecimals(0)
        self.direction_input.setSuffix(" deg")
        self.direction_input.setToolTip(
            "Compass bearing (0 = North, clockwise) that this siren's "
            "directivity pattern's 0-degree angle (the horn's own "
            "boresight/front) points to. Only applies to directional "
            "siren types."
        )
        form_layout.addRow("Direction:", self.direction_input)

        # 6. Button Layout
        button_container = QWidget()
        button_layout = QHBoxLayout(button_container)
        
        self.save_button = QPushButton("Save Changes")
        self.cancel_button = QPushButton("Cancel")
        
        button_layout.addWidget(self.save_button)
        button_layout.addWidget(self.cancel_button)
        
        layout.addWidget(group)
        layout.addWidget(button_container)
        layout.addStretch()
        
        # Connect signals
        self.save_button.clicked.connect(self._emit_save_data)
        self.cancel_button.clicked.connect(self._reset_editor_state)

    def load_siren_data(self, siren_data: dict):
        """Loads data from a siren dictionary into the editor fields."""
        self.active_siren_data = siren_data

        self.name_input.setText(siren_data.get('name', ''))
        self.lat_input.setText(f"{siren_data.get('lat', 0.0):.6f}")
        self.lng_input.setText(f"{siren_data.get('lng', 0.0):.6f}")

        # Convert internal height (feet) to display height (feet)
        current_height_ft = siren_data.get('height', 50.0)
        self.height_input.setValue(int(round(current_height_ft)))

        # Set siren type dropdown
        current_type = siren_data.get('sirenType', self.siren_types[0])
        self.type_combo.setCurrentText(current_type)

        self.direction_input.setValue(float(siren_data.get('facingDeg') or 0.0))
        self._update_direction_enabled_state()

        self.setDisabled(False)

    def _update_direction_enabled_state(self):
        """Greys out the Direction field unless the currently selected type has a directivity table."""
        is_directional = self.directional_types.get(self.type_combo.currentText(), False)
        self.direction_input.setEnabled(is_directional)

    def _emit_save_data(self):
        """Gathers edited data and emits a signal for the main app to send to JS."""
        if not self.active_siren_data:
            return

        # Validate latitude and longitude inputs
        try:
            new_lat = float(self.lat_input.text())
            new_lng = float(self.lng_input.text())
            
            # Basic validation (lat: -90 to 90, lng: -180 to 180)
            if not (-90 <= new_lat <= 90):
                from PyQt6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "Invalid Latitude", "Latitude must be between -90 and 90.")
                return
            if not (-180 <= new_lng <= 180):
                from PyQt6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "Invalid Longitude", "Longitude must be between -180 and 180.")
                return
                
        except ValueError:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Invalid Coordinates", "Please enter valid numeric values for latitude and longitude.")
            return

        # 1. Update the internal dictionary copy
        updated_data = self.active_siren_data.copy()
        updated_data['name'] = self.name_input.text()
        updated_data['lat'] = new_lat
        updated_data['lng'] = new_lng
        updated_data['sirenType'] = self.type_combo.currentText()
        updated_data['height'] = self.height_input.value() # Stored in feet
        updated_data['facingDeg'] = self.direction_input.value() if self.direction_input.isEnabled() else None
        
        # 2. Emit the updated data as a JSON string
        self.properties_saved.emit(json.dumps(updated_data))
        
    def _reset_editor_state(self):
        """Reverts the editor's state to the last saved siren data."""
        if self.active_siren_data:
            # Re-load the data from the internal state, discarding user changes
            self.load_siren_data(self.active_siren_data)
        else:
            self.setDisabled(True)

class GISLayerValueDialog(QDialog):
    """
    Prompts for a name and an optional single associated value for a
    generic imported GIS layer (e.g. an ambient noise region's dBC level).
    Used only for 'flat' layers - files already carrying LEVEL_DB/COLOR
    per-feature (our own contour format) skip this dialog entirely.
    """

    def __init__(self, parent=None, default_name=""):
        super().__init__(parent)
        self.setWindowTitle("Import GIS Layer")

        layout = QFormLayout(self)

        self.name_input = QLineEdit(default_name)
        layout.addRow("Name:", self.name_input)

        self.value_checkbox = QCheckBox("Has an associated value (e.g. an ambient dBC level)")
        layout.addRow(self.value_checkbox)

        self.value_input = QDoubleSpinBox()
        self.value_input.setRange(-200.0, 200.0)
        self.value_input.setDecimals(1)
        self.value_input.setValue(55.0)
        self.value_input.setEnabled(False)
        layout.addRow("Value:", self.value_input)

        self.value_checkbox.toggled.connect(self.value_input.setEnabled)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def get_values(self):
        """Returns (name, value_or_None) from the dialog's current input."""
        value = self.value_input.value() if self.value_checkbox.isChecked() else None
        return self.name_input.text().strip(), value


class AnalysisPointDialog(QDialog):
    """Prompts for a name and AGL height for an analysis point (add or edit)."""

    def __init__(self, parent=None, default_name="", default_z_agl=1.4):
        super().__init__(parent)
        self.setWindowTitle("Analysis Point Properties")

        layout = QFormLayout(self)

        self.name_input = QLineEdit(default_name)
        layout.addRow("Name:", self.name_input)

        self.height_input = QDoubleSpinBox()
        self.height_input.setRange(0.0, 200.0)
        self.height_input.setDecimals(2)
        self.height_input.setSuffix(" m")
        self.height_input.setValue(default_z_agl)
        layout.addRow("AGL Height:", self.height_input)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def get_values(self):
        """Returns (name, z_agl) from the dialog's current input."""
        return self.name_input.text().strip(), self.height_input.value()


# --- Main Application Window ---
class SirenAnalysisApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Siren Analysis Desktop App")
        self.setGeometry(100, 100, 1200, 800)
        
        self.siren_objects = []
        self.analysis_points = []  # [{'id','name','lat','lng','z_agl'}, ...] - see sync_analysis_point_list
        self.last_receivers = None  # Receiver objects from the most recent calculation (grid + analysis points)
        self.last_receivers_by_siren = {}  # siren.id -> that siren's grid+validation+user Receivers (Individual mode only) - see _get_level_at_point
        self.combined_contour = None  # Storage for combined contour object # Stores Siren class in a list
        self.fema_contour = None  # Dedicated 60/70 dBC contour, independent of display levels
        self.last_metadata_file = None  # Forensic-trail JSON from the most recent calculation - copied alongside exported contours, see _export_selected_contours
        self.active_impedance_preset = 'recommended'  # Ground impedance preset name - see ImpedancePresetDialog / Data Sources menu
        self.siren_data = {} # Stores dictionary representations for JS sync
        self.contour_levels_colors = list(ContourColorScale.TRAFFIC_LIGHT)  # [(level, hex_color), ...]

        # Load the available sirens from the appropriate folder
        self.SIREN_TYPES, self.SIREN_TYPE_FILES, self.SIREN_TYPE_DIRECTIONAL = load_siren_types_from_folder()

        # Initialize the smart CSV importer
        self.csv_importer = SmartCSVImporter(self)

        # Load HTML and inject JS (The security fix)
        self.combined_html = self._load_html_content_from_file_system()

        self._setup_web_view()

        # Setup GUI elements
        self._setup_dockable_panels()
        self._setup_status_bar()
        self._setup_menu_bar()
        self.contour_mode = 'individual'  # Default - now set via the three Calculate buttons, not a menu
        self._setup_channel()
        
    def _load_html_content_from_file_system(self):
        """
        Reads the HTML/JS files, injects the MapTiler API key, and injects
        the JS into the HTML. config.MAPTILER_API_KEY is the single source
        of truth for the key - map_logic.js references a
        <<<MAPTILER_KEY_PLACEHOLDER>>> placeholder that gets substituted
        directly here, replacing the previous approach (a hardcoded Google
        Maps key duplicated in both config.py, unused, and map_logic.js,
        extracted back out via regex and stripped before injection).
        """
        try:
            # 1. Determine absolute paths for both files
            base_dir = os.path.dirname(os.path.abspath(__file__))
            html_path = os.path.join(base_dir, "map_view.html")
            js_path = os.path.join(base_dir, "map_logic.js")
            contour_controls_path = os.path.join(base_dir, "contour_controls.js")

            # 2. Read HTML template
            with open(html_path, 'r', encoding='utf-8') as f:
                html_content = f.read()

            # 3. Read JavaScript logic
            with open(js_path, 'r', encoding='utf-8') as f:
                js_content = f.read()

            with open(contour_controls_path, 'r', encoding='utf-8') as f:
                contour_controls_content = f.read()

            # --- INJECT MAPTILER API KEY INTO JS ---
            js_content = js_content.replace('<<<MAPTILER_KEY_PLACEHOLDER>>>', config.MAPTILER_API_KEY)

            # --- INJECT JS MAP CODE INTO HTML ---
            js_injection_tag = f"<script>{js_content}</script>"
            combined_html = html_content.replace('<script src="map_logic.js"></script>', js_injection_tag)

            # --- INJECT CONTOUR CONTROLS JS ---
            contour_controls_injection = f"<script>{contour_controls_content}</script>"
            combined_html = combined_html.replace('<script src="contour_controls.js"></script>', contour_controls_injection)

            return combined_html

        except FileNotFoundError as e:
            print(f"Error: Required file not found. Ensure all files are in the same directory. {e}")
            return "<h1>File Loading Error</h1>"
        except Exception as e:
            print(f"An unexpected error occurred during file reading: {e}")
            return "<h1>Loading Error</h1>"

    def _setup_web_view(self):
        # 1. Create a custom WebEngineProfile for security settings
        profile = QWebEngineProfile(self)
        
        # 2. Create a custom WebEnginePage using the profile
        web_page = QWebEnginePage(profile, self)
        
        # 3. Capture JavaScript console messages
        web_page.javaScriptConsoleMessage = self._handle_js_console_message

        # 4. Create the view and assign the custom page
        self.web_view = QWebEngineView(self)
        self.web_view.setPage(web_page)
        
        # 5. Define a fake base URL to satisfy Google's security requirements for local files.
        base_url = QUrl("https://local-analysis.com/") 

        # 6. Load combined content directly from the string
        self.web_view.setHtml(self.combined_html, base_url)

        # 7. Store these attributes to prevent early garbage collection (fixes warning)
        self.profile = profile
        self.web_page = web_page
        
        # Set the web view as the central widget of the main window
        self.setCentralWidget(self.web_view)

        # Send the loaded siren types to JavaScript after page loads
        self.web_view.loadFinished.connect(self._send_siren_types_to_js)        
    
    def _handle_js_console_message(self, level, message, line_number, source_id):
        """Captures JavaScript console messages and prints them to Python console."""
        level_names = {0: "INFO", 1: "WARNING", 2: "ERROR"}
        level_str = level_names.get(level, "UNKNOWN")
        print(f"[JS {level_str}] Line {line_number}: {message}")
        if source_id:
            print(f"  Source: {source_id}")
        
    def _setup_channel(self):
        """Sets up the Python-JavaScript bridge (QWebChannel)."""
        self.channel = QWebChannel(self)
        self.bridge = WebChannelBridge(self)
        self.channel.registerObject("pyqtBridge", self.bridge)
        
        if hasattr(self, 'web_page'):
            self.web_page.setWebChannel(self.channel)
            
        # Connect the properties saved signal from the editor back to JS via a slot
        # self.details_editor is now guaranteed to exist due to reordering of __init__
        self.details_editor.properties_saved.connect(self._save_properties_to_js)
        
    def _wrap_scrollable(self, widget):
        """
        Wraps a dock's content widget in a QScrollArea so a tall panel
        scrolls internally instead of forcing the whole window (or a
        floated/split dock) taller than the screen - a QScrollArea's own
        minimumSizeHint is small regardless of its content's natural
        height, unlike the raw content widget's.
        """
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(widget)
        return scroll

    def _setup_dockable_panels(self):
        """
        Builds the four dockable panels replacing the old single "Controls
        and Status" dock + one 6-tab QTabWidget: Scenario Setup (Sirens,
        Analysis Points), Calculation (one consolidated tab with a model
        dropdown), Overlays & Analysis (FEMA), and Layers (the GIS Upload
        panel, promoted out of tab-hood - it's a live control surface
        people toggle constantly, not a configure-once tab). Each is a
        genuine, independently draggable/floatable/closeable QDockWidget;
        the View menu (_setup_menu_bar) can reopen any of them.

        Scenario Setup/Calculation/Overlays & Analysis start tabified
        together (a compact "few dockable windows with tabs" default,
        matching the original ask, and avoiding stacking all four docks'
        full heights on top of each other) - the user can still drag any
        one out to view side-by-side. Layers stays separate and always
        visible, since it's a live control surface, not configure-once.
        Every dock's content is wrapped in a scroll area as a second-layer
        safety net for the same reason (see _wrap_scrollable).
        """
        self.scenario_dock = QDockWidget("Scenario Setup", self)
        self.scenario_dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        self.scenario_dock.setWidget(self._wrap_scrollable(self._build_scenario_setup_tab_widget()))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.scenario_dock)

        self.calculation_dock = QDockWidget("Calculation", self)
        self.calculation_dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        self.calculation_dock.setWidget(self._wrap_scrollable(self._build_calculation_tab()))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.calculation_dock)

        self.overlays_dock = QDockWidget("Overlays & Analysis", self)
        self.overlays_dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        self.overlays_dock.setWidget(self._wrap_scrollable(self._build_overlays_tab_widget()))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.overlays_dock)

        self.layers_dock = QDockWidget("Layers", self)
        self.layers_dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        self.layers_dock.setWidget(self._wrap_scrollable(self._build_layers_panel()))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.layers_dock)

        self.tabifyDockWidget(self.scenario_dock, self.overlays_dock)
        self.tabifyDockWidget(self.overlays_dock, self.calculation_dock)
        self.scenario_dock.raise_()

        # Without this, Qt defaults the tabified group's tab strip to the
        # bottom of the dock's content instead of the top - confirmed via
        # a screenshot showing "Scenario Setup / Overlays & Analysis /
        # Calculation" rendering below the active dock's own content
        # (which, for Scenario Setup, is itself a Sirens/Analysis Points
        # QTabWidget - so the visible order was inner tabs on top, outer
        # tabs on bottom, backwards from what's wanted).
        self.setTabPosition(Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North)

    def _build_analysis_points_tab(self, tab_widget):
        """
        Builds the "Analysis Points" tab: a list of user-placed receiver
        points (added/removed via the map, same right-click UI as sirens -
        see map_logic.js's addAnalysisPoint/removeAnalysisPoint), plus a
        results panel that shows the most recent calculation's dBA/dBC/dBZ
        and full 1/3-octave spectrum for whichever point is selected.

        Modeled on the Ambient Regions tab's QListWidget + modal-dialog
        pattern rather than the siren tab's persistent side-panel editor,
        since that's the closer fit for a simple named-item list.
        """
        from PyQt6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView

        points_tab = QWidget()
        points_layout = QVBoxLayout(points_tab)

        points_layout.addWidget(QLabel(
            "Right-click the map to add a point (same as adding a siren).\n"
            "Double-click a point below to edit its name/height."
        ))

        self.analysis_points_list_widget = QListWidget()
        self.analysis_points_list_widget.setMinimumHeight(100)
        self.analysis_points_list_widget.itemDoubleClicked.connect(self._edit_analysis_point_via_list)
        self.analysis_points_list_widget.currentRowChanged.connect(self._refresh_analysis_point_results)
        points_layout.addWidget(self.analysis_points_list_widget)

        list_button_row = QHBoxLayout()
        remove_point_button = QPushButton("Remove Selected")
        remove_point_button.clicked.connect(self._remove_analysis_point_via_list)
        list_button_row.addWidget(remove_point_button)
        import_points_button = QPushButton("Import from CSV...")
        import_points_button.clicked.connect(self._import_analysis_points_csv)
        list_button_row.addWidget(import_points_button)
        points_layout.addLayout(list_button_row)

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setFrameShadow(QFrame.Shadow.Sunken)
        points_layout.addWidget(separator)

        # --- Results panel: populated after a calculation completes ---
        points_layout.addWidget(QLabel("Results (most recent calculation):"))

        self.analysis_results_siren_combo = QComboBox()
        self.analysis_results_siren_combo.setVisible(False)  # only shown in individual mode
        self.analysis_results_siren_combo.currentIndexChanged.connect(self._display_analysis_point_result)
        points_layout.addWidget(self.analysis_results_siren_combo)

        self.analysis_results_summary_label = QLabel("No results yet - run a calculation.")
        points_layout.addWidget(self.analysis_results_summary_label)

        self.analysis_results_table = QTableWidget()
        self.analysis_results_table.setColumnCount(2)
        self.analysis_results_table.setHorizontalHeaderLabels(["Frequency", "Level (dB)"])
        self.analysis_results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.analysis_results_table.verticalHeader().setVisible(False)
        self.analysis_results_table.setMinimumHeight(200)
        points_layout.addWidget(self.analysis_results_table)

        tab_widget.addTab(points_tab, "Analysis Points")

    def _build_scenario_setup_tab_widget(self):
        """Builds the Scenario Setup dock's content: Sirens + Analysis Points tabs."""
        tab_widget = QTabWidget()

        # --- Siren Management Tab ---
        siren_tab = QWidget()
        siren_layout = QVBoxLayout(siren_tab)
        
        # NEW: Persistent Details Editor at the TOP
        self.details_editor = SirenDetailsEditor(siren_types=self.SIREN_TYPES, directional_types=self.SIREN_TYPE_DIRECTIONAL)
        siren_layout.addWidget(self.details_editor)
        
        # Siren count label
        self.siren_list_label = QLabel("Active Sirens (0)")
        siren_layout.addWidget(self.siren_list_label)
        
        # Scrollable area for the siren list
        from PyQt6.QtWidgets import QScrollArea, QTextEdit
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setMinimumHeight(150)  # Minimum height for the scroll area
        
        # Use QTextEdit for the siren list (read-only, supports scrolling)
        self.siren_table_placeholder = QTextEdit()
        self.siren_table_placeholder.setReadOnly(True)
        self.siren_table_placeholder.setPlainText("No sirens added yet.")
        
        scroll_area.setWidget(self.siren_table_placeholder)
        siren_layout.addWidget(scroll_area)
        
        siren_layout.addStretch() # Push controls to the top
        tab_widget.addTab(siren_tab, "Sirens")

        # --- Analysis Points Tab ---
        self._build_analysis_points_tab(tab_widget)

        return tab_widget

    def _build_calculation_tab(self):
        """
        Builds the consolidated Calculation tab: one model dropdown (ISO
        9613-2:1996, ISO 9613-2:2024, Nord2000 - three flat/equal choices,
        not a nested edition sub-toggle, since 1996 vs 2024 results diverge
        enough to warrant separate treatment) plus one shared widget set,
        with model-specific fields greyed out (setEnabled(False), not
        hidden, so the layout stays stable) depending on the current
        selection - see _on_model_changed.
        """
        calc_tab = QWidget()
        calc_layout = QFormLayout(calc_tab)

        def add_separator():
            separator = QFrame()
            separator.setFrameShape(QFrame.Shape.HLine)
            separator.setFrameShadow(QFrame.Shadow.Sunken)
            calc_layout.addRow(separator)

        # --- Model selector ---
        self.model_combo = QComboBox()
        self.model_combo.addItem("ISO 9613-2:1996 (classic)", userData=('ISO9613', '1996'))
        self.model_combo.addItem("ISO 9613-2:2024 (updated formulas)", userData=('ISO9613', '2024'))
        self.model_combo.addItem("Nord2000", userData=('Nord2000', None))
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        calc_layout.addRow("Model:", self.model_combo)

        add_separator()

        # --- Shared fields (field-identical across all three models) ---
        self.grid_spacing_input = QLineEdit("100")
        calc_layout.addRow("Grid Spacing (meters):", self.grid_spacing_input)

        self.grid_height_input = QLineEdit("1.4")
        calc_layout.addRow("Grid Height (meters):", self.grid_height_input)

        self.calc_distance_input = QDoubleSpinBox()
        self.calc_distance_input.setRange(100, 9000)  # Min: 100m, Max: 9000m
        self.calc_distance_input.setValue(5000)
        self.calc_distance_input.setDecimals(0)  # Whole numbers only
        self.calc_distance_input.setSuffix(" m")
        calc_layout.addRow("Max Calc Dist. (meters):", self.calc_distance_input)

        # Smallest-feature filtering: drops contour pieces (and fills small
        # holes - see ContourLogic.filter_small_features) below this area.
        # "Standard" ties the default to grid resolution (2x2 grid spaces =
        # a (2*grid_spacing_m) square, so it scales with whatever spacing
        # the user has set) rather than a fixed acreage that would be too
        # permissive at coarse spacing / too strict at fine spacing.
        self.feature_size_standard_checkbox = QCheckBox("Standard Setting (2x2 grid spaces)")
        self.feature_size_standard_checkbox.setChecked(True)
        self.feature_size_standard_checkbox.toggled.connect(self._on_feature_size_standard_toggled)
        calc_layout.addRow(self.feature_size_standard_checkbox)

        self.feature_size_input = QSpinBox()
        self.feature_size_input.setRange(0, 10000)
        self.feature_size_input.setSuffix(" acres")
        self.feature_size_input.setValue(7)
        self.feature_size_input.setEnabled(False)  # standard setting is on by default
        calc_layout.addRow("Smallest Feature:", self.feature_size_input)

        self.grid_spacing_input.textChanged.connect(self._update_standard_feature_size)

        self.temperature_input = QLineEdit("20")
        calc_layout.addRow("Temperature (°C):", self.temperature_input)

        self.humidity_input = QLineEdit("50")
        calc_layout.addRow("Relative Humidity (%):", self.humidity_input)

        self.pressure_input = QLineEdit("101.325")
        calc_layout.addRow("Atm Pressure (kPa):", self.pressure_input)

        add_separator()

        # Wind direction - shared by Nord2000 and ISO9613:2024. ISO
        # 9613-2:2024 Annex C defines a real angular wind distribution term
        # (unlike 1996, which has none); the calculation isn't implemented
        # yet (see TODO.txt), but the GUI is built ready for it now. Until
        # that calc lands this behaves like foliage_enabled_checkbox below:
        # present and recorded, not yet consumed by the math.
        self.wind_direction_input = QDoubleSpinBox()
        self.wind_direction_input.setRange(0, 360)
        self.wind_direction_input.setDecimals(0)
        self.wind_direction_input.setSuffix(" deg")
        self.wind_direction_input.setToolTip(
            "Meteorological convention: direction the wind is blowing FROM "
            "(e.g. 270 = wind from the west)."
        )
        calc_layout.addRow("Wind From Direction:", self.wind_direction_input)

        add_separator()

        # --- ISO9613-only fields ---
        self.C0_input = QLineEdit("3")
        calc_layout.addRow("C0 (parameter for Cmet):", self.C0_input)

        # Foliage attenuation (ISO 9613-2 Annex A.2) - see
        # foliage_attenuation_design_spec.md for the full data/algorithm
        # writeup. Two methods, mutually exclusive (not additive):
        # A.2.2 "simplified" (Table A.1 lookup, both editions) and A.2.3
        # "detailed" (Table A.6 Light/Normal/Dense forest-density presets,
        # 2024 edition only). The presence threshold below (default 70%)
        # gates whether a cell counts as forest at all, for either method;
        # the two thresholds further down classify a *qualifying* path's
        # average canopy cover into Light/Normal/Dense for the detailed
        # method only.
        self.foliage_enabled_checkbox = QCheckBox("Use foliage model?")
        self.foliage_enabled_checkbox.setChecked(False)
        calc_layout.addRow(self.foliage_enabled_checkbox)

        self.foliage_threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.foliage_threshold_slider.setRange(0, 100)
        self.foliage_threshold_slider.setValue(70)
        self.foliage_threshold_slider.setEnabled(False)
        self.foliage_threshold_label = QLabel("70% canopy cover")
        self.foliage_threshold_slider.valueChanged.connect(
            lambda v: self.foliage_threshold_label.setText(f"{v}% canopy cover"))
        self.foliage_enabled_checkbox.toggled.connect(self._on_foliage_toggled)

        foliage_slider_row = QHBoxLayout()
        foliage_slider_row.addWidget(self.foliage_threshold_slider)
        foliage_slider_row.addWidget(self.foliage_threshold_label)
        calc_layout.addRow("Foliage canopy-cover threshold:", foliage_slider_row)

        self.foliage_method_combo = QComboBox()
        self.foliage_method_combo.addItem("Simplified (A.2.2 - Table A.1 lookup)", userData='simplified')
        self.foliage_method_combo.addItem("Detailed (A.2.3 - forest density classes, 2024 only)", userData='detailed')
        self.foliage_method_combo.setEnabled(False)
        self.foliage_method_combo.setToolTip(
            "Detailed (A.2.3) classifies each path's forest as Light/Normal/"
            "Dense using the two thresholds below, instead of the single "
            "presence threshold above. Only available under ISO 9613-2:2024 "
            "- A.2.3 is a 2024-only addition to the standard."
        )
        self.foliage_method_combo.currentIndexChanged.connect(self._on_foliage_method_changed)
        calc_layout.addRow("Foliage Calculation Method:", self.foliage_method_combo)

        self.foliage_normal_threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.foliage_normal_threshold_slider.setRange(0, 100)
        self.foliage_normal_threshold_slider.setValue(80)
        self.foliage_normal_threshold_slider.setEnabled(False)
        self.foliage_normal_threshold_label = QLabel("80% avg. canopy cover")
        self.foliage_normal_threshold_slider.valueChanged.connect(
            lambda v: self.foliage_normal_threshold_label.setText(f"{v}% avg. canopy cover"))
        self.foliage_normal_threshold_slider.setToolTip(
            "Minimum path-average canopy cover (over qualifying/in-canopy "
            "steps only) to classify a path as 'Normal' rather than 'Light' "
            "forest density (Table A.6). Detailed method only."
        )
        foliage_normal_row = QHBoxLayout()
        foliage_normal_row.addWidget(self.foliage_normal_threshold_slider)
        foliage_normal_row.addWidget(self.foliage_normal_threshold_label)
        calc_layout.addRow("Normal Forest Threshold:", foliage_normal_row)

        self.foliage_dense_threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.foliage_dense_threshold_slider.setRange(0, 100)
        self.foliage_dense_threshold_slider.setValue(90)
        self.foliage_dense_threshold_slider.setEnabled(False)
        self.foliage_dense_threshold_label = QLabel("90% avg. canopy cover")
        self.foliage_dense_threshold_slider.valueChanged.connect(
            lambda v: self.foliage_dense_threshold_label.setText(f"{v}% avg. canopy cover"))
        self.foliage_dense_threshold_slider.setToolTip(
            "Minimum path-average canopy cover (over qualifying/in-canopy "
            "steps only) to classify a path as 'Dense' rather than 'Normal' "
            "forest density (Table A.6). Detailed method only."
        )
        foliage_dense_row = QHBoxLayout()
        foliage_dense_row.addWidget(self.foliage_dense_threshold_slider)
        foliage_dense_row.addWidget(self.foliage_dense_threshold_label)
        calc_layout.addRow("Dense Forest Threshold:", foliage_dense_row)

        add_separator()

        # --- Nord2000-only fields ---
        self.wind_speed_input = QDoubleSpinBox()
        self.wind_speed_input.setRange(0, 50)
        self.wind_speed_input.setDecimals(1)
        self.wind_speed_input.setSuffix(" m/s")
        calc_layout.addRow("Wind Speed at 10m:", self.wind_speed_input)

        self.dtdz_input = QDoubleSpinBox()
        self.dtdz_input.setRange(-1000.0, 1000.0)
        self.dtdz_input.setDecimals(1)
        self.dtdz_input.setSuffix(" °C/1000m")
        self.dtdz_input.setToolTip(
            "Average temperature gradient near the surface. Positive = "
            "temperature increasing with height (stable/inversion), "
            "negative = decreasing with height (unstable). Standard "
            "atmosphere is about -6.5 °C/1000m. Converted to °C/m "
            "before being passed to the calculation."
        )
        calc_layout.addRow("Thermal Lapse Rate:", self.dtdz_input)

        self.z0_input = QDoubleSpinBox()
        self.z0_input.setRange(0.0, 5.0)
        self.z0_input.setDecimals(3)
        self.z0_input.setValue(0.1)
        self.z0_input.setSuffix(" m")
        self.z0_input.setToolTip("Ground roughness length.")
        calc_layout.addRow("Roughness Length (z0):", self.z0_input)

        self.cv2_input = QDoubleSpinBox()
        self.cv2_input.setRange(0.0, 5.0)
        self.cv2_input.setDecimals(3)
        self.cv2_input.setValue(0.12)
        self.cv2_input.setSuffix(" m^(4/3)/s^2")
        self.cv2_input.setToolTip("Turbulence structure parameter, wind.")
        calc_layout.addRow("Turbulence (Cv2):", self.cv2_input)

        self.ct2_input = QDoubleSpinBox()
        self.ct2_input.setRange(0.0, 5.0)
        self.ct2_input.setDecimals(4)
        self.ct2_input.setValue(0.008)
        self.ct2_input.setSuffix(" K/s^2")
        self.ct2_input.setToolTip("Turbulence structure parameter, temperature.")
        calc_layout.addRow("Turbulence (Ct2):", self.ct2_input)

        add_separator()

        # Three Calculate buttons, one per contour mode, replacing the old
        # single "Run Calculation" button + separate Settings > Contour
        # Types menu (which only picked a mode, requiring a second click
        # elsewhere to actually run anything). Each button sets the mode
        # and launches a full calculation in one action.
        self.calc_individual_button = QPushButton("Calculate Individual")
        self.calc_individual_button.clicked.connect(self._launch_calculation_individual)

        self.calc_combined_max_button = QPushButton("Calculate Combined (Max)")
        self.calc_combined_max_button.clicked.connect(self._launch_calculation_combined_max)

        self.calc_combined_sum_button = QPushButton("Calculate Combined (Sum)")
        self.calc_combined_sum_button.clicked.connect(self._launch_calculation_combined_sum)

        # Points-only: runs CalculationJob in contour_mode='none', which
        # computes the validation + analysis-point receivers but skips the
        # grid entirely (no _generate_contours call - see CalculationJob.
        # execute()). Needs at least one analysis point to be useful.
        self.calc_points_only_button = QPushButton("Calculate Points Only")
        self.calc_points_only_button.setToolTip(
            "Calculates only the Analysis Points, skipping the receiver grid and contour generation."
        )
        self.calc_points_only_button.clicked.connect(self._launch_calculation_points_only)

        button_container_layout = QHBoxLayout()
        button_container_layout.addStretch()
        button_container_layout.addWidget(self.calc_individual_button)
        button_container_layout.addWidget(self.calc_combined_max_button)
        button_container_layout.addWidget(self.calc_combined_sum_button)
        button_container_layout.addWidget(self.calc_points_only_button)
        button_container_layout.addStretch()
        calc_layout.addRow(button_container_layout)

        # Combining only means something with 2+ sirens - greyed out otherwise.
        self._update_calculate_buttons_state()

        # Compute the initial "Standard Setting" value from the default grid spacing.
        self._update_standard_feature_size()

        # Widget groups gated by the model dropdown - see _on_model_changed.
        self._iso_only_widgets = [self.C0_input, self.foliage_enabled_checkbox]
        self._nord2000_only_widgets = [
            self.wind_speed_input, self.dtdz_input, self.z0_input,
            self.cv2_input, self.ct2_input,
        ]

        self._on_model_changed()

        return calc_tab

    def _on_foliage_toggled(self, checked):
        """Keeps the foliage threshold slider gated by both the checkbox and the current model (ISO-only)."""
        acoustic_model, _ = self.model_combo.currentData()
        self.foliage_threshold_slider.setEnabled(checked and acoustic_model == 'ISO9613')
        self._update_foliage_method_widgets_state()

    def _on_foliage_method_changed(self):
        """Keeps the two detailed-method (A.2.3) thresholds gated by the method picker."""
        self._update_foliage_method_widgets_state()

    def _update_foliage_method_widgets_state(self):
        """Gates the foliage method picker (2024-only) and its two Table A.6 thresholds (detailed method only)."""
        acoustic_model, iso_version = self.model_combo.currentData()
        is_iso_2024 = acoustic_model == 'ISO9613' and iso_version == '2024'

        method_enabled = is_iso_2024 and self.foliage_enabled_checkbox.isChecked()
        self.foliage_method_combo.setEnabled(method_enabled)
        if not is_iso_2024 and self.foliage_method_combo.currentData() == 'detailed':
            self.foliage_method_combo.setCurrentIndex(0)  # back to Simplified - A.2.3 is 2024-only

        thresholds_enabled = method_enabled and self.foliage_method_combo.currentData() == 'detailed'
        self.foliage_normal_threshold_slider.setEnabled(thresholds_enabled)
        self.foliage_dense_threshold_slider.setEnabled(thresholds_enabled)

    def _on_model_changed(self):
        """Enables/disables model-specific fields based on the current model dropdown selection."""
        acoustic_model, iso_version = self.model_combo.currentData()
        is_iso = acoustic_model == 'ISO9613'
        is_nord = acoustic_model == 'Nord2000'
        is_iso_2024 = is_iso and iso_version == '2024'

        for w in self._iso_only_widgets:
            w.setEnabled(is_iso)
        self.foliage_threshold_slider.setEnabled(is_iso and self.foliage_enabled_checkbox.isChecked())
        self._update_foliage_method_widgets_state()

        for w in self._nord2000_only_widgets:
            w.setEnabled(is_nord)

        self.wind_direction_input.setEnabled(is_nord or is_iso_2024)

    def _build_overlays_tab_widget(self):
        """Builds the Overlays & Analysis dock's content: FEMA tab (room for more overlay/analysis tabs later)."""
        tab_widget = QTabWidget()

        # --- FEMA Tab ---
        fema_tab = QWidget()
        fema_layout = QVBoxLayout(fema_tab)
        
        # Add a title
        fema_title = QLabel("FEMA Compliance")
        fema_title.setStyleSheet("font-weight: bold; font-size: 14px;")
        fema_layout.addWidget(fema_title)
        
        # Add description of FEMA process
        fema_description = QLabel(
            "FEMA compliance requires:\n\n"
            "• 60 dBC coverage for areas with\n"
            "  population density < 2,000 per sq mi\n\n"
            "• 70 dBC coverage for areas with\n"
            "  population density ≥ 2,000 per sq mi"
        )
        fema_description.setWordWrap(True)
        fema_description.setStyleSheet("padding: 10px; background-color: #f0f0f0; border-radius: 5px;")
        fema_layout.addWidget(fema_description)
        
        # Add some spacing
        fema_layout.addSpacing(10)
        
        # EPZ Boundary section
        epz_label = QLabel("Emergency Planning Zone (EPZ) Boundary:")
        epz_label.setStyleSheet("font-weight: bold;")
        fema_layout.addWidget(epz_label)
        
        # File selection layout
        epz_file_layout = QHBoxLayout()
        self.epz_file_label = QLabel("No file selected")
        self.epz_file_label.setStyleSheet("padding: 5px; background-color: white; border: 1px solid #ccc;")
        epz_file_layout.addWidget(self.epz_file_label)
        
        self.epz_select_button = QPushButton("Select File...")
        self.epz_select_button.clicked.connect(self._select_epz_file)
        epz_file_layout.addWidget(self.epz_select_button)
        
        fema_layout.addLayout(epz_file_layout)
        
        # Show/Hide EPZ checkbox
        self.epz_show_checkbox = QCheckBox("Show EPZ Boundary on Map")
        self.epz_show_checkbox.setChecked(True)  # Default to showing the boundary
        self.epz_show_checkbox.setEnabled(False)  # Disabled until a boundary is loaded
        self.epz_show_checkbox.stateChanged.connect(self._toggle_epz_visibility)
        fema_layout.addWidget(self.epz_show_checkbox)
        
        # Add spacing
        fema_layout.addSpacing(20)
        
        # Calculate FEMA Compliance button (centered and initially disabled)
        button_container = QHBoxLayout()
        button_container.addStretch()
        
        self.fema_calc_button = QPushButton("Calculate FEMA Compliance")
        self.fema_calc_button.setEnabled(False)  # Initially disabled
        self.fema_calc_button.setStyleSheet("padding: 10px; font-weight: bold;")
        self.fema_calc_button.clicked.connect(self._calculate_fema_compliance)
        button_container.addWidget(self.fema_calc_button)
        
        button_container.addStretch()
        fema_layout.addLayout(button_container)

        # Store FEMA Layer button - wraps the compliant/non-compliant
        # results as persistent GISLayers (Layers dock), same "Store
        # Current Result -> later Export" pattern siren contours already
        # use. Complements, doesn't replace, the direct "Export FEMA
        # Data" button below (which copies files straight to disk with
        # no Layers-tab involvement at all).
        store_button_container = QHBoxLayout()
        store_button_container.addStretch()

        self.fema_store_button = QPushButton("Store FEMA Layer")
        self.fema_store_button.setEnabled(False)  # Initially disabled until analysis is run
        self.fema_store_button.setStyleSheet("padding: 10px;")
        self.fema_store_button.clicked.connect(self._store_fema_layer)
        store_button_container.addWidget(self.fema_store_button)

        store_button_container.addStretch()
        fema_layout.addLayout(store_button_container)

        # Show/Hide FEMA overlay checkbox
        self.fema_overlay_checkbox = QCheckBox("Show FEMA Compliance Overlay")
        self.fema_overlay_checkbox.setChecked(True)
        self.fema_overlay_checkbox.setEnabled(False)  # Disabled until analysis is run
        self.fema_overlay_checkbox.stateChanged.connect(self._toggle_fema_overlay_visibility)
        fema_layout.addWidget(self.fema_overlay_checkbox)
        
        # Status label for feedback
        self.fema_status_label = QLabel("")
        self.fema_status_label.setWordWrap(True)
        self.fema_status_label.setStyleSheet("padding: 10px; color: #666;")
        fema_layout.addWidget(self.fema_status_label)
        
        # Add stretch to push content to the top
        fema_layout.addStretch()
        
        tab_widget.addTab(fema_tab, "FEMA")

        # Initialize FEMA state tracking
        self.epz_boundary_path = None
        self.epz_boundary_loaded = False
        self.epz_boundary_gdf = None
        self.combined_contour_displayed = False

        return tab_widget

    def _build_layers_panel(self):
        """
        Builds the Layers dock's content: the unified GIS layer list
        (imported files + stored past-calculation contours). Replaces the
        old Ambient Noise tab - an ambient region turns out to be just a
        'flat' GISLayer (a single polygon with one associated value and one
        display color), so it's one of two layer_types this unified list
        handles rather than a separate concept.
        """
        gis_tab = QWidget()
        gis_layout = QVBoxLayout(gis_tab)

        gis_title = QLabel("GIS Layers")
        gis_title.setStyleSheet("font-weight: bold; font-size: 14px;")
        gis_layout.addWidget(gis_title)

        gis_description = QLabel(
            "Import your own GIS data (shapefile, GeoJSON, KML/KMZ) or\n"
            "store a finished calculation's contour to compare it against\n"
            "later runs. Each layer shows/hides independently and is\n"
            "never affected by running a new calculation."
        )
        gis_description.setWordWrap(True)
        gis_description.setStyleSheet("padding: 10px; background-color: #f0f0f0; border-radius: 5px;")
        gis_layout.addWidget(gis_description)

        gis_layout.addSpacing(10)

        gis_button_row = QHBoxLayout()
        self.gis_import_button = QPushButton("Import GIS Layer...")
        self.gis_import_button.clicked.connect(self._import_gis_layer)
        gis_button_row.addWidget(self.gis_import_button)

        self.gis_store_button = QPushButton("Store Current Result")
        self.gis_store_button.clicked.connect(self._store_current_contour)
        gis_button_row.addWidget(self.gis_store_button)

        self.gis_export_button = QPushButton("Export...")
        self.gis_export_button.setToolTip(
            "Export one or more layers from the list below to Shapefile, "
            "GeoJSON, or KMZ. Store or import a layer first - this exports "
            "whatever's already in the list, not the live/unsaved result."
        )
        self.gis_export_button.clicked.connect(self._export_contours_dialog)
        gis_button_row.addWidget(self.gis_export_button)
        gis_layout.addLayout(gis_button_row)

        self.gis_ab_mode_checkbox = QCheckBox("A/B Compare Mode (show only one layer at a time)")
        self.gis_ab_mode_checkbox.stateChanged.connect(self._toggle_gis_ab_mode)
        gis_layout.addWidget(self.gis_ab_mode_checkbox)

        self.gis_layers_list_widget = QListWidget()
        self.gis_layers_list_widget.setMinimumHeight(160)
        # Stretch factor 1 so this list - not the trailing status label -
        # claims all of the dock's leftover height. Previously the list had
        # no stretch and a trailing addStretch() ate the extra space instead,
        # leaving the list stuck near its minimum height with its own
        # internal scrollbar fighting the outer dock's QScrollArea
        # (_wrap_scrollable) for wheel/drag events - the list's scrollbar
        # looked like it worked but could never actually reach the last rows.
        # Reported by Bruce 2026-10-28 as rows getting cut off at the bottom.
        gis_layout.addWidget(self.gis_layers_list_widget, 1)

        self.gis_status_label = QLabel("")
        self.gis_status_label.setWordWrap(True)
        self.gis_status_label.setStyleSheet("padding: 10px; color: #666;")
        gis_layout.addWidget(self.gis_status_label)

        # Persistent GIS Upload layers (imported files + stored past
        # results) - independent of the live per-siren contour display.
        self.gis_layers = []
        self.gis_ab_mode = False

        return gis_tab

    def _setup_status_bar(self):
        self.status_label = QLabel("System Ready")
        self.statusBar().addWidget(self.status_label)
        
    def update_status(self, message):
        """Updates the status bar label."""
        self.status_label.setText(f"Status: {message}")
    
    def get_siren_objects(self):
        """Returns the dictionary of Siren class instances for external use."""
        return self.siren_objects
    
    def get_siren_by_id(self, siren_id):
        """Returns a specific Siren object by ID, or None if not found."""
        return next((s for s in self.siren_objects if s.id == siren_id), None)

    def _load_and_send_contours_to_map(self, geojson_filepath, siren):
        """Reads GeoJSON contour file and sends to JavaScript for display."""
        try:
            with open(geojson_filepath, 'r') as f:
                geojson_string = f.read()

            # Send to JavaScript - handle combined contours (None) vs individual
            if siren is None:
                self._call_js_method('displayContours', geojson_string, 'combined_contours', 'Combined Contours')
                # Combined contours are being displayed, update FEMA button state
                if self.contour_mode in ['combined_max', 'combined_sum']:
                    self.combined_contour_displayed = True
                    self._update_fema_button_state()
            else:
                self._call_js_method('displayContours', geojson_string, siren.id, siren.name)

            self.update_status(f"Contours displayed: {os.path.basename(geojson_filepath)}")
            print(f"✅ Loaded contours from: {geojson_filepath}")
        except FileNotFoundError:
            print(f"❌ Contour file not found: {geojson_filepath}")
            self.update_status(f"Error: Contour file not found")
        except Exception as e:
            print(f"❌ Error loading contours: {e}")
            self.update_status(f"Error loading contours: {e}")

    def _clear_contours(self):
        """Clears all contour layers from the map."""
        self._call_js_method('clearContours')
        self.combined_contour_displayed = False
        self._update_fema_button_state()
        self.update_status("Contours cleared from map")
    
    # --- Data Flow Handlers ---
    @pyqtSlot(str)
    def _save_properties_to_js(self, json_updated_data):
        """Slot connected to the details_editor Save button."""
        
        # Parse the updated data
        updated_data = json.loads(json_updated_data)
        siren_id = updated_data.get('id')
        
        # Update the Siren class instance in the list
        siren = next((s for s in self.siren_objects if s.id == siren_id), None)
        if siren:
            siren.name = updated_data.get('name', siren.name)
            siren.lat = updated_data.get('lat', siren.lat)
            siren.lng = updated_data.get('lng', siren.lng)
            siren.height_ft = updated_data.get('height', siren.height_ft)
            siren.siren_type = updated_data.get('sirenType', siren.siren_type)
            siren.facing_deg = updated_data.get('facingDeg', siren.facing_deg)

            # Update source level file if siren type changed
            siren.source_level_file = self.SIREN_TYPE_FILES.get(siren.siren_type, 'default.csv')
            siren.source_levels = siren._load_source_levels(siren.source_level_file)
            
            print(f"Updated Siren object: {siren}")
            self.update_status(f"Saved: {siren.name} at ({siren.lat:.6f}, {siren.lng:.6f})")
        else:
            print(f"Warning: Siren ID {siren_id} not found in siren_objects list")
        
        # Decouple the WebEngine call from the current thread using QTimer
        QTimer.singleShot(10, lambda: self._execute_js_update(json_updated_data))
        
    def _execute_js_update(self, json_updated_data):
        """Helper to run the JS call after the main thread is clear."""
        # Ensure we have a valid JSON string
        try:
            # Test that it's valid JSON
            json.loads(json_updated_data)
            # If valid, call the JS method
            self._call_js_method('updateSirenProperties', json_updated_data)
        except json.JSONDecodeError as e:
            print(f"Error: Invalid JSON data: {e}")
            print(f"Data received: {json_updated_data}")

    def _call_js_method(self, function_name, *args):
        """Utility to safely call a JavaScript function."""
        js_args = []
        
        for arg in args:
            if isinstance(arg, bool):
                # Handle booleans - convert Python True/False to JavaScript true/false
                js_args.append('true' if arg else 'false')
            elif isinstance(arg, str):
                # Check if it looks like JSON (starts with { or [)
                if arg.strip().startswith(('{', '[')):
                    # It's JSON - escape it properly for JavaScript string literal
                    # Replace backslashes first, then quotes, then newlines and other control chars
                    escaped = (arg
                        .replace('\\', '\\\\')
                        .replace('"', '\\"')
                        .replace('\n', '\\n')
                        .replace('\r', '\\r')
                        .replace('\t', '\\t'))
                    js_args.append(f'"{escaped}"')
                else:
                    # Regular string - escape and quote
                    escaped = (arg
                        .replace('\\', '\\\\')
                        .replace('"', '\\"')
                        .replace('\n', '\\n'))
                    js_args.append(f'"{escaped}"')
            else:
                js_args.append(str(arg))
        
        js_code = f"{function_name}({', '.join(js_args)});"
        
        # For debugging large payloads
        if function_name == 'displayContours':
            print(f"Sending displayContours with {len(args[0]) if args else 0} characters")
        
        self.web_view.page().runJavaScript(js_code, self._handle_js_callback)

    def _handle_js_callback(self, result):
        """Placeholder for handling results from JS if needed."""
        if result is not None:
            print(f"JS Callback Result: {result}")

    def _get_level_at_point(self, lat, lng, active_siren_id):
        """
        Looks up the last Individual-mode calculation's dBA/dBC nearest to
        (lat, lng) for the given siren (activeSirenId, as tracked in
        map_logic.js by clicking a siren marker) and pushes the result to
        the lower-left map readout via updateHoverReadout(). Shows '---'
        for both values whenever: not in Individual mode, no siren is
        selected, there's no calculation yet, or the point falls outside
        that siren's calculated grid (nearest point farther away than
        ~1.5x the grid spacing).
        """
        dBA_str, dBC_str = '---', '---'

        if self.contour_mode == 'individual' and active_siren_id:
            receivers = (self.last_receivers_by_siren or {}).get(active_siren_id)
            if receivers:
                lats = np.array([r.lat for r in receivers])
                lons = np.array([r.lon for r in receivers])

                # Planar approximation (fine at this scale - a few km at
                # most) - avoids a per-point geodesic loop for what only
                # needs to find the single nearest grid point.
                m_per_deg_lat = 111320.0
                m_per_deg_lon = 111320.0 * np.cos(np.radians(lat))
                dx = (lons - lng) * m_per_deg_lon
                dy = (lats - lat) * m_per_deg_lat
                dist_sq = dx * dx + dy * dy
                nearest_idx = int(np.argmin(dist_sq))
                nearest_dist_m = float(np.sqrt(dist_sq[nearest_idx]))

                try:
                    grid_spacing_m = float(self.grid_spacing_input.text())
                except ValueError:
                    grid_spacing_m = 100.0

                if nearest_dist_m <= grid_spacing_m * 1.5:
                    nearest = receivers[nearest_idx]
                    if nearest.dBA is not None:
                        dBA_str = f"{nearest.dBA:.1f}"
                    if nearest.dBC is not None:
                        dBC_str = f"{nearest.dBC:.1f}"

        self._call_js_method('updateHoverReadout', dBA_str, dBC_str)

    def _clear_all_sirens(self):
        """Instructs JS to clear all sirens and analysis points - used for a
        full scenario reset (New Case, Open Case). Analysis points were
        never wired into this before - confirmed via live testing that
        New Case cleared sirens but left analysis points behind."""
        self._call_js_method("clearAllMarkers")
        self._call_js_method("clearAllAnalysisPoints")

    def _clear_gis_layers(self):
        """Removes every stored/imported GIS layer from the map and the
        Layers list - used for a full scenario reset (New Case, Open Case),
        same as _clear_all_sirens above."""
        for layer in self.gis_layers:
            self._call_js_method('removeGISLayer', layer.id)
        self.gis_layers = []
        self._refresh_gis_layer_list()

    def _show_siren_properties_dialog(self, siren_data_json):
        """Loads data into the persistent editor (replaces the old modal dialog)."""
        try:
            siren_data = json.loads(siren_data_json)
            self.details_editor.load_siren_data(siren_data)
            self.update_status(f"Active siren: {siren_data.get('name', 'Unknown')}")
        except Exception as e:
            print(f"Error loading siren data: {e}")
            self.update_status("Error loading siren data")

    # --- Context Menu Handler (Called from Bridge) ---
    def show_context_menu(self, menu_items, lat, lng, marker_id, screen_x, screen_y):
        """Shows the native PyQt context menu at the cursor's screen position."""
        menu = QMenu(self) 
        
        for item in menu_items:
            action_name = item['action']
            action = menu.addAction(item['text'])
            
            # Connect the action to the dedicated handler
            action.triggered.connect(lambda checked, 
                                        action=action_name, 
                                        lat=lat, 
                                        lng=lng, 
                                        marker_id=marker_id: 
                
                # Check for the Python-side property editor action
                (
                    self._show_siren_properties_dialog(json.dumps(self.siren_data.get(marker_id)))
                    if action == 'editSirenProperties' and self.siren_data.get(marker_id)
                    else self._execute_js_action(action, lat, lng, marker_id)
                )
            )
        
        # 1. Convert the float coordinates to QPoint integers
        widget_pos = QPoint(int(screen_x), int(screen_y))
        
        # 2. Map the widget-relative position to a global screen position
        global_pos = self.web_view.mapToGlobal(widget_pos)
        
        # 3. Display the menu at the cursor's calculated global position
        menu.exec(global_pos)

    def _execute_js_action(self, action, lat, lng, marker_id):
        """Executes the final JavaScript command based on the selected menu action."""
        self._call_js_method(
            "handleContextMenuAction", 
            action, 
            lat, 
            lng, 
            marker_id
        )

    # --- Data Synchronization ---
    def sync_siren_list(self, json_siren_list):
        """Updates the internal Python siren list from JS and safely updates GUI."""
        siren_list = json.loads(json_siren_list)
        self.siren_data = {s['id']: s for s in siren_list}
        
        # Update or create Siren class instances in the list
        for siren_dict in siren_list:
            siren_id = siren_dict['id']
            
            # Find existing siren in list
            existing_siren = next((s for s in self.siren_objects if s.id == siren_id), None)
            
            if not existing_siren:
                # Create new Siren object
                # Create new Siren object
                csv_type = siren_dict.get('sirenType', self.SIREN_TYPES[0] if self.SIREN_TYPES else 'Type A')
                source_file = self.SIREN_TYPE_FILES.get(csv_type, 'default.csv')
                
                # DEBUG: Print what's happening
                print(f"\n=== Creating Siren: {siren_dict.get('name', 'Unnamed')} ===")
                print(f"  CSV siren type: '{csv_type}'")
                print(f"  Mapped to source file: '{source_file}'")
                print(f"  Available types: {list(self.SIREN_TYPE_FILES.keys())}")

                new_siren = Siren(
                    name=siren_dict.get('name', 'Unnamed'),
                    lat=siren_dict.get('lat', 0.0),
                    lng=siren_dict.get('lng', 0.0),
                    height_ft=siren_dict.get('height', 50.0),
                    source_level_file=source_file,
                    siren_type=csv_type,
                    num_samples=NUM_SAMPLES,
                    siren_id=siren_id,
                    facing_deg=siren_dict.get('facingDeg')
                )
                print(f"  Created siren with source_level_file: '{new_siren.source_level_file}'")
                print(f"="*50)

                self.siren_objects.append(new_siren)
                print(f"Created new Siren object: {new_siren}")
            else:
                # Update existing Siren object
                existing_siren.name = siren_dict.get('name', existing_siren.name)
                existing_siren.lat = siren_dict.get('lat', existing_siren.lat)
                existing_siren.lng = siren_dict.get('lng', existing_siren.lng)
                existing_siren.height_ft = siren_dict.get('height', existing_siren.height_ft)
                existing_siren.siren_type = siren_dict.get('sirenType', existing_siren.siren_type)
                existing_siren.facing_deg = siren_dict.get('facingDeg', existing_siren.facing_deg)
                existing_siren.source_level_file = self.SIREN_TYPE_FILES.get(existing_siren.siren_type, 'default.csv')
        
        # Remove Siren objects that no longer exist in JS
        current_ids = {s['id'] for s in siren_list}
        self.siren_objects = [s for s in self.siren_objects if s.id in current_ids]

        # Update the siren count label
        if self.siren_list_label:
            self.siren_list_label.setText(f"Active Sirens ({len(siren_list)})")

        # Update the siren list in the scrollable text area
        if self.siren_table_placeholder:
            if len(siren_list) > 0:
                summary = "\n".join([
                    f"• {s['name']}\n  Lat: {s['lat']:.6f}, Lng: {s['lng']:.6f}\n  Height: {s['height']}ft, Type: {s['sirenType']}\n" 
                    for s in siren_list
                ])
                self.siren_table_placeholder.setPlainText(summary)
            else:
                self.siren_table_placeholder.setPlainText("No sirens added yet.")

        # Reset the editor if all sirens were removed
        if len(siren_list) == 0 and hasattr(self, 'details_editor'):
            self.details_editor.setDisabled(True)
            self.details_editor.name_input.setText("")
            self.details_editor.lat_input.setText("")
            self.details_editor.lng_input.setText("")
            self.update_status("No sirens on map")

        self._update_calculate_buttons_state()

    # --- Analysis Points (mirrors sync_siren_list above) ---

    def sync_analysis_point_list(self, json_point_list):
        """Updates self.analysis_points from JS and refreshes the list widget."""
        point_list = json.loads(json_point_list)
        self.analysis_points = point_list

        if hasattr(self, 'analysis_points_list_widget'):
            self.analysis_points_list_widget.clear()
            for p in point_list:
                self.analysis_points_list_widget.addItem(
                    f"{p['name']}  ({p['z_agl']:.2f} m AGL)  [{p['lat']:.5f}, {p['lng']:.5f}]"
                )

        self._update_calculate_buttons_state()

    def _show_analysis_point_properties_dialog(self, point_json):
        """Opens the properties dialog for a point (new or existing) and,
        if accepted, pushes the edit back to JS via updateAnalysisPointProperties."""
        try:
            point_data = json.loads(point_json)
        except Exception as e:
            print(f"Error loading analysis point data: {e}")
            return

        dialog = AnalysisPointDialog(
            self, default_name=point_data.get('name', ''),
            default_z_agl=point_data.get('z_agl', 1.4)
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name, z_agl = dialog.get_values()
            if not name:
                QMessageBox.warning(self, "Missing Name", "Please enter a name for the analysis point.")
                return
            point_data['name'] = name
            point_data['z_agl'] = z_agl
            self._call_js_method('updateAnalysisPointProperties', json.dumps(point_data))
            self.update_status(f"Analysis point '{name}' updated.")

    def _edit_analysis_point_via_list(self, item):
        """Double-click handler on the analysis points list widget."""
        row = self.analysis_points_list_widget.row(item)
        if 0 <= row < len(self.analysis_points):
            self._show_analysis_point_properties_dialog(json.dumps(self.analysis_points[row]))

    def _remove_analysis_point_via_list(self):
        """'Remove Selected' button handler - tells JS to remove the marker,
        which will sync the list back down to Python."""
        row = self.analysis_points_list_widget.currentRow()
        if row < 0 or row >= len(self.analysis_points):
            QMessageBox.information(self, "No Selection", "Select an analysis point to remove first.")
            return
        point_id = self.analysis_points[row]['id']
        self._call_js_method('removeAnalysisPoint', point_id)

    def _import_analysis_points_csv(self):
        """
        Imports analysis points from a CSV file. Unlike siren import (which
        uses SmartCSVImporter's interactive column-mapping wizard, built
        specifically around siren fields like type/height-in-feet), this
        does simple case-insensitive header auto-detection for the much
        smaller analysis-point field set (name, lat/lon, optional height) -
        good enough for the "name, lat, lon, height" shape this data
        naturally comes in, without needing a full mapping dialog.
        """
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Import Analysis Points", "", "CSV Files (*.csv);;All Files (*)"
        )
        if not file_path:
            return

        try:
            df = pd.read_csv(file_path)
        except Exception as e:
            QMessageBox.critical(self, "Import Error", f"Could not read CSV:\n{e}")
            return

        if df.empty:
            QMessageBox.warning(self, "Empty File", "The CSV file is empty.")
            return

        def find_col(candidates):
            lower_map = {c.lower().strip(): c for c in df.columns}
            for cand in candidates:
                if cand in lower_map:
                    return lower_map[cand]
            return None

        name_col = find_col(['name', 'point name', 'point_name', 'label'])
        lat_col = find_col(['lat', 'latitude'])
        lon_col = find_col(['lon', 'lng', 'long', 'longitude'])
        # Height column may be in meters (z_agl/height_m) or feet (height_ft/height) -
        # 'height'/'height (ft)' assumed feet to match the siren CSV convention;
        # z_agl/height_m assumed meters.
        height_m_col = find_col(['z_agl', 'height_m', 'height (m)', 'agl height (m)'])
        height_ft_col = find_col(['height_ft', 'height (ft)', 'height', 'agl height (ft)'])

        if lat_col is None or lon_col is None:
            QMessageBox.critical(
                self, "Missing Columns",
                "Could not find latitude/longitude columns. Expected headers like "
                "'lat'/'latitude' and 'lon'/'lng'/'longitude'."
            )
            return

        missing_names = False
        missing_heights = False
        imported = []
        for i, row in df.iterrows():
            name = str(row[name_col]).strip() if name_col and pd.notna(row.get(name_col)) else ''
            if not name:
                name = f"Analysis Point {i + 1}"
                missing_names = True

            if height_m_col and pd.notna(row.get(height_m_col)):
                z_agl = float(row[height_m_col])
            elif height_ft_col and pd.notna(row.get(height_ft_col)):
                z_agl = float(row[height_ft_col]) * 0.3048
            else:
                z_agl = 1.4  # default: 5 ft
                missing_heights = True

            imported.append({'lat': float(row[lat_col]), 'lng': float(row[lon_col]),
                              'name': name, 'z_agl': z_agl})

        if missing_names or missing_heights:
            parts = ["Some data is missing from your CSV file.\n\nDefault values will be used:"]
            if missing_names:
                parts.append("• Names: 'Analysis Point 1', 'Analysis Point 2', etc.")
            if missing_heights:
                parts.append("• AGL Height: 1.4 m (5 ft)")
            QMessageBox.warning(self, "Missing Data - Defaults Used", "\n".join(parts))

        self._call_js_method("importAnalysisPointsFromCSV", json.dumps(imported))
        self.update_status(f"Imported {len(imported)} analysis point(s).")

    # --- Analysis Point Results Display ---

    def _refresh_analysis_point_results(self, row):
        """Called when the selected point in the list changes - highlights
        the matching marker on the map, rebuilds the siren dropdown
        (individual mode only), and shows that point's result."""
        self.analysis_results_siren_combo.blockSignals(True)
        self.analysis_results_siren_combo.clear()

        row_valid = 0 <= row < len(self.analysis_points)
        if row_valid:
            # Highlight the matching marker regardless of whether results
            # exist yet - selection and "has this been calculated" are
            # separate concerns. See _select_analysis_point_row for the
            # reverse direction (clicking the marker selects this row).
            self._call_js_method('setActiveAnalysisPoint', self.analysis_points[row]['id'])

        if not row_valid or not self.last_receivers:
            self.analysis_results_siren_combo.setVisible(False)
            self.analysis_results_siren_combo.blockSignals(False)
            self._show_no_results("No results yet - run a calculation.")
            return

        point_name = self.analysis_points[row]['name']
        matching = [
            r for r in self.last_receivers
            if r.name == point_name and not (r.id and r.id.startswith('validation_'))
        ]

        if self.contour_mode == 'individual' and len(matching) > 1:
            self.analysis_results_siren_combo.setVisible(True)
            for siren in self.siren_objects:
                for r in matching:
                    if r.id == f"{point_name}_{siren.id}":
                        self.analysis_results_siren_combo.addItem(siren.name)
                        break
        else:
            self.analysis_results_siren_combo.setVisible(False)

        self.analysis_results_siren_combo.blockSignals(False)
        self._display_analysis_point_result()

    def _select_analysis_point_row(self, point_id):
        """Selects the Analysis Points list row matching point_id - called
        when its marker is left-clicked on the map (bridge.py's
        analysisPointActivated). Triggers currentRowChanged ->
        _refresh_analysis_point_results automatically, which pushes
        setActiveAnalysisPoint back to JS too - a harmless redundant
        re-set of the same id the marker click already applied locally,
        not a loop (that push doesn't call back into Python)."""
        for row, p in enumerate(self.analysis_points):
            if p.get('id') == point_id:
                self.analysis_points_list_widget.setCurrentRow(row)
                return

    def _display_analysis_point_result(self):
        """Populates the summary label + spectrum table for the currently
        selected point (and, in individual mode, the currently selected
        siren in the dropdown)."""
        row = self.analysis_points_list_widget.currentRow()
        if row < 0 or row >= len(self.analysis_points) or not self.last_receivers:
            self._show_no_results("No results yet - run a calculation.")
            return

        point_name = self.analysis_points[row]['name']
        matching = [
            r for r in self.last_receivers
            if r.name == point_name and not (r.id and r.id.startswith('validation_'))
        ]
        if not matching:
            self._show_no_results(f"No results for '{point_name}' in the most recent calculation.")
            return

        if self.contour_mode == 'individual' and self.analysis_results_siren_combo.isVisible():
            siren_name = self.analysis_results_siren_combo.currentText()
            siren = next((s for s in self.siren_objects if s.name == siren_name), None)
            receiver = None
            if siren:
                receiver = next((r for r in matching if r.id == f"{point_name}_{siren.id}"), None)
            receiver = receiver or matching[0]
        else:
            receiver = matching[0]

        if receiver.dBA is None:
            self._show_no_results(f"'{point_name}' has no results yet.")
            return

        self.analysis_results_summary_label.setText(
            f"dBA: {receiver.dBA:.1f}   dBC: {receiver.dBC:.1f}   dBZ: {receiver.dBZ:.1f}"
        )

        from PyQt6.QtWidgets import QTableWidgetItem
        freqs = receiver.frequencies if receiver.frequencies is not None else []
        spectrum = receiver.spectrum if receiver.spectrum is not None else []
        self.analysis_results_table.setRowCount(len(freqs))
        for i, (f, level) in enumerate(zip(freqs, spectrum)):
            self.analysis_results_table.setItem(i, 0, QTableWidgetItem(f"{f:g} Hz"))
            self.analysis_results_table.setItem(i, 1, QTableWidgetItem(f"{level:.1f}"))

    def _show_no_results(self, message):
        self.analysis_results_summary_label.setText(message)
        self.analysis_results_table.setRowCount(0)

    def _on_feature_size_standard_toggled(self, checked):
        """"Standard Setting" checkbox toggled - locks/unlocks manual entry."""
        self.feature_size_input.setEnabled(not checked)
        if checked:
            self._update_standard_feature_size()

    def _update_standard_feature_size(self):
        """Recomputes the standard smallest-feature size (2x2 grid spaces,
        i.e. a (2*grid_spacing_m) square) from the current Grid Spacing
        field, and pushes it into feature_size_input. No-op when the user
        has unchecked "Standard Setting" for manual entry, or while the
        Grid Spacing field is mid-edit with invalid/empty text."""
        if not self.feature_size_standard_checkbox.isChecked():
            return
        try:
            grid_spacing_m = float(self.grid_spacing_input.text())
        except ValueError:
            return
        area_acres = (2.0 * grid_spacing_m) ** 2 / 4046.86
        self.feature_size_input.setValue(round(area_acres))

    # --- Calculation and I/O Logic ---
    def _open_contour_levels_dialog(self):
        """Opens the dialog for editing contour (level, color) pairs."""
        dialog = ContourLevelsDialog(self, levels_colors=self.contour_levels_colors)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.contour_levels_colors = dialog.get_values()
            self.update_status(f"Contour levels updated ({len(self.contour_levels_colors)} levels)")

    def _update_calculate_buttons_state(self):
        """Greys out the two Combined calculate buttons when there's only
        one (or zero) sirens - combining doesn't mean anything with just
        one - and the Points Only button when there are no analysis points
        to calculate. Called after the Calculation tab is built, whenever
        the siren list changes (sync_siren_list), and whenever the analysis
        point list changes (sync_analysis_point_list)."""
        if not hasattr(self, 'calc_combined_max_button'):
            return
        can_combine = len(self.siren_objects) > 1
        self.calc_combined_max_button.setEnabled(can_combine)
        self.calc_combined_sum_button.setEnabled(can_combine)
        if hasattr(self, 'calc_points_only_button'):
            self.calc_points_only_button.setEnabled(len(self.analysis_points) > 0)

    def _launch_calculation_individual(self):
        """"Calculate Individual" button - sets the mode then runs a full calculation."""
        self._set_individual_contours_mode()
        self._launch_calculation()

    def _launch_calculation_combined_max(self):
        """"Calculate Combined (Max)" button - sets the mode then runs a full calculation."""
        self._set_combined_max_mode()
        self._launch_calculation()

    def _launch_calculation_combined_sum(self):
        """"Calculate Combined (Sum)" button - sets the mode then runs a full calculation."""
        self._set_combined_sum_mode()
        self._launch_calculation()

    def _launch_calculation_points_only(self):
        """"Calculate Points Only" button - sets contour_mode to 'none' then
        runs a calculation. CalculationJob skips grid creation and contour
        generation entirely in this mode (see execute()), computing just the
        validation receiver and the Analysis Points."""
        self._set_points_only_mode()
        self._launch_calculation()

    def _launch_calculation(self):
        """Gathers data from the consolidated Calculation tab (per the
        model dropdown's current selection) and launches the background
        calculation process with progress dialog."""
        if not self.siren_objects:
            QMessageBox.warning(self, "Warning", "Please add at least one siren before calculating.")
            return

        # Clear existing contours before starting new calculation
        self._call_js_method('clearContours')
        self.update_status("Clearing old contours...")

        acoustic_model, iso_version = self.model_combo.currentData()

        # Gather parameters from the shared Calculation tab inputs
        parameters = {
            "grid_spacing_m": float(self.grid_spacing_input.text()),
            "calc_distance_m": float(self.calc_distance_input.value()),
            "grid_height_m": float(self.grid_height_input.text()),
            "smallest_feature_acres": float(self.feature_size_input.value()),
            "temperature_c": float(self.temperature_input.text()),
            "relative_humidity_pct": float(self.humidity_input.text()),
            "atm_pressure_kpa": float(self.pressure_input.text()),
            'contour_mode': self.contour_mode,
            'acoustic_model': acoustic_model,
            'contour_levels': [level for level, _ in self.contour_levels_colors],
            'level_colors': dict(self.contour_levels_colors),
            'metric': 'dBC',
            'output_dir': 'cached_contours',  # ADD THIS (optional - where to save files)
            'impedance_preset': self.active_impedance_preset,
        }

        if acoustic_model == 'ISO9613':
            parameters['meteorological_factor'] = float(self.C0_input.text())
            parameters['iso9613_version'] = iso_version
            parameters['foliage_enabled'] = self.foliage_enabled_checkbox.isChecked()
            parameters['foliage_threshold_pct'] = self.foliage_threshold_slider.value()
            parameters['foliage_method'] = self.foliage_method_combo.currentData()
            parameters['foliage_normal_threshold_pct'] = self.foliage_normal_threshold_slider.value()
            parameters['foliage_dense_threshold_pct'] = self.foliage_dense_threshold_slider.value()
            # wind_from_deg is GUI-ready for ISO9613:2024's Annex C angular
            # wind distribution, but not yet consumed by ISO9613.py - see
            # TODO.txt. Recorded anyway so it's captured once implemented.
            if iso_version == '2024':
                parameters['wind_from_deg'] = float(self.wind_direction_input.value())
        elif acoustic_model == 'Nord2000':
            parameters['wind_speed_ms'] = float(self.wind_speed_input.value())
            parameters['wind_from_deg'] = float(self.wind_direction_input.value())
            # GUI is in °C/1000m (human-friendly); Nord2000.py/the Fortran
            # driver expect °C/m.
            parameters['nord2000_dtdz'] = float(self.dtdz_input.value()) / 1000.0
            parameters['nord2000_z0'] = float(self.z0_input.value())
            parameters['nord2000_cv2'] = float(self.cv2_input.value())
            parameters['nord2000_ct2'] = float(self.ct2_input.value())
        # Store parameters as instance variables for later use
        self.calc_params = parameters
        
        self.update_status(f"Starting calculation for {len(self.siren_objects)} sirens...")
        
        # Analysis points ride through the same calculation as 'user_locations' -
        # CalculationJob.execute() already supports this natively (per-siren
        # duplication in individual mode, shared-instance energy/max
        # accumulation in combined mode) - see ARCHITECTURE.md.
        user_locations = [
            {'lat': p['lat'], 'lon': p['lng'], 'z_agl': p['z_agl'], 'name': p['name']}
            for p in self.analysis_points
        ] or None

        # Run calculation with progress dialog (BLOCKS until complete or cancelled)
        (success, self.combined_contour, self.fema_contour, self.study_area,
         self.last_metadata_file, self.last_receivers,
         self.last_receivers_by_siren) = run_siren_calculation_with_progress(
            siren_list=self.siren_objects,
            parameters=parameters,
            parent_widget=self,
            user_locations=user_locations
        )
        
        # Check if calculation was successful
        if not success:
            # User cancelled or error occurred. run_siren_calculation_with_progress
            # returns None (not {}) for last_receivers_by_siren in this case -
            # keep it as an empty dict so a later mouse-move over the map
            # (requestLevelAtPoint -> _get_level_at_point) doesn't crash on
            # .get() against None.
            self.last_receivers_by_siren = {}
            self.update_status("Calculation cancelled or failed")
            # Clear any partial contours
            self._call_js_method('clearContours')
            return
        
        # Print Siren objects for verification
        print(f"\n=== Calculation Complete ===")
        for siren in self.siren_objects:
            print(f"  {siren}")
        print(f"============================\n")

        # Refresh the Analysis Points results panel with this run's receivers
        if hasattr(self, 'analysis_points_list_widget'):
            self._refresh_analysis_point_results(self.analysis_points_list_widget.currentRow())

        # Load and display the generated contours
        print(f"\n=== Loading Contours ===")
        contours_loaded = 0

        if self.contour_mode == 'none':
            # Points-only run: no grid, no contour was generated (see
            # CalculationJob.execute()). Deliberately skip the per-siren
            # reload below - siren.contour_file_path, if set at all, is
            # stale from a previous individual/combined run, and reloading
            # it here would redisplay an old contour the user didn't just
            # calculate, on top of clearContours() above having just wiped it.
            pass
        elif self.contour_mode in ['combined_max', 'combined_sum']:
            # Combined mode: use the combined_contour object to get the correct filepath
            if self.combined_contour and hasattr(self.combined_contour, 'file_path'):
                combined_filename = self.combined_contour.file_path
                print(f"Looking for combined contour file: {combined_filename}")
                if os.path.exists(combined_filename):
                    print(f"✅ Found combined contour file, loading...")
                    self._load_and_send_contours_to_map(combined_filename, None)
                    contours_loaded = 1
                else:
                    print(f"❌ Combined contour file not found: {combined_filename}")
            else:
                print("❌ No combined contour object returned from calculation")
        else:
            for siren in self.siren_objects:
                # Check if siren already has the contour file path stored
                if hasattr(siren, 'contour_file_path') and siren.contour_file_path:
                    geojson_path = siren.contour_file_path
                else:
                    # Fallback: try to find it (this shouldn't normally happen)
                    print(f"Warning: No contour path stored for {siren.name}, attempting to locate...")
                    continue  # Skip this siren
                
                print(f"Looking for contour file: {geojson_path}")
                
                if os.path.exists(geojson_path):
                    print(f"✅ Found contour file, loading...")
                    self._load_and_send_contours_to_map(geojson_path, siren)
                    contours_loaded += 1
                else:
                    print(f"❌ Contour file not found: {geojson_path}")
        
        print(f"=========================\n")

        self.update_status(f"Calculation complete! Loaded {contours_loaded} contour(s).")
        
    def _export_csv_dialog(self):
        """Opens dialog to save siren data as CSV."""
        if not self.siren_data:
            QMessageBox.warning(self, "Warning", "No siren data to export.")
            return

        file_path, _ = QFileDialog.getSaveFileName(self, "Export Sirens to CSV", "siren_data.csv", "CSV Files (*.csv)")
        
        if file_path:
            try:
                data = list(self.siren_data.values())
                df = pd.DataFrame(data)
                
                export_df = df.rename(columns={
                    'name': 'Siren Name',
                    'lat': 'Lat',
                    'lng': 'Long',
                    'sirenType': 'Siren Type',
                    'height': 'Siren Height'
                })
                export_df = export_df[['Siren Name', 'Lat', 'Long', 'Siren Type', 'Siren Height']]
                
                export_df.to_csv(file_path, index=False)
                self.update_status(f"Exported {len(data)} sirens to {file_path}")
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to export CSV: {e}")

    def _import_csv_dialog(self):
            """Opens dialog to import siren data from CSV with smart column mapping."""
            file_path, _ = QFileDialog.getOpenFileName(
                self, 
                "Import Sirens from CSV", 
                "", 
                "CSV Files (*.csv)"
            )
            
            if not file_path:
                return  # User cancelled
            
            # Ask about existing sirens
            if self.siren_data:
                msg = QMessageBox()
                msg.setWindowTitle("Import Options")
                msg.setText("How should existing sirens be handled?")
                msg.setStandardButtons(
                    QMessageBox.StandardButton.Yes | 
                    QMessageBox.StandardButton.No | 
                    QMessageBox.StandardButton.Cancel
                )
                
                btn_yes = msg.button(QMessageBox.StandardButton.Yes)
                btn_yes.setText("Start Over")
                
                btn_no = msg.button(QMessageBox.StandardButton.No)
                btn_no.setText("Add to Existing")

                ret = msg.exec()
                
                if ret == QMessageBox.StandardButton.Cancel:
                    return
                
                if ret == QMessageBox.StandardButton.Yes:
                    # Clear existing sirens
                    self._call_js_method("clearAllMarkers")
            
            # Use the smart importer
            import_data = self.csv_importer.import_csv_with_mapping(file_path)
            

            # DEBUG: Check what the importer actually returned
            if import_data:
                print("\n=== CSV IMPORT DATA ===")
                for i, siren in enumerate(import_data):
                    if 'Siren - 44' in siren.get('name', ''):
                        print(f"Row {i}: {siren.get('name')} → Type: {siren.get('sirenType')}")
                print("="*50 + "\n")

            if import_data is None:
                # User cancelled or error occurred
                return
            
            if not import_data:
                QMessageBox.warning(
                    self,
                    "No Data",
                    "No valid siren data found in the file."
                )
                return
            
            # Import the sirens
            try:
                json_data = json.dumps(import_data)
                self._call_js_method("importSirensFromCSV", json_data)
                
                # Bring the Calculation dock to the front (it's a plain
                # widget now, not a tab within a shared QTabWidget - see
                # the dockable-panels restructuring in _setup_dockable_panels)
                self.calculation_dock.show()
                self.calculation_dock.raise_()
                
                self.update_status(f"Imported {len(import_data)} sirens from CSV")
                
            except Exception as e:
                QMessageBox.critical(
                    self, 
                    "Error", 
                    f"Failed to import sirens:\n{str(e)}"
                )

    def _export_contours_dialog(self):
        """
        Opens a QGIS-style export dialog for layers currently in the
        Layers tab (self.gis_layers), plus siren locations if any sirens
        exist. Export deliberately works off whatever's already stored/
        imported there, not the live/unsaved calculation - store or
        import a layer first (see _build_layers_panel's Export... button).
        """
        if not self.gis_layers and not self.siren_objects:
            QMessageBox.warning(
                self, "Nothing to Export",
                "No layers to export. Store a result or import a GIS layer "
                "in the Layers tab first."
            )
            return

        candidates = self._build_export_candidates()
        if not candidates:
            QMessageBox.warning(self, "Nothing to Export", "No exportable layers found.")
            return

        dialog = ExportContoursDialog(self, candidates)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        destination_dir, format_key, selected_keys = dialog.get_values()
        self._export_selected_contours(destination_dir, format_key, selected_keys, candidates)

    def _build_export_candidates(self):
        """
        Builds the list of exportable layers: one entry per layer
        currently in the Layers tab (self.gis_layers), plus one for siren
        locations (built live rather than read from a file, unrelated to
        the Layers tab). Which export path a layer takes is decided by
        whether it's file-backed (geojson_path set - every 'contour' layer,
        plus a file-backed 'flat' layer like a stored FEMA result) or
        geometry-embedded (a 'flat' layer imported as a single in-memory
        shape) - not by layer_type, which only controls how it's drawn.
        """
        candidates = []

        for layer in self.gis_layers:
            if layer.geojson_path:
                if not os.path.exists(layer.geojson_path):
                    print(f"⚠️ File not found for layer: {layer.name}")
                    continue
                candidates.append({
                    'key': f'layer_{layer.id}',
                    'label': layer.name,
                    'kind': 'gis_layer_contour',
                    'geojson_path': layer.geojson_path,
                    'metadata': layer.metadata,
                })
            else:
                candidates.append({
                    'key': f'layer_{layer.id}',
                    'label': layer.name,
                    'kind': 'gis_layer_flat',
                    'layer': layer,
                })

        if self.siren_objects:
            candidates.append({
                'key': 'sirens_points',
                'label': 'Siren Locations (points)',
                'kind': 'points',
            })

        return candidates

    def _export_selected_contours(self, destination_dir, format_key, selected_keys, candidates):
        """
        Exports the selected candidates to destination_dir in the chosen
        format ('shp' | 'geojson' | 'kmz').
        """
        from shapely.geometry import Point

        os.makedirs(destination_dir, exist_ok=True)

        candidates_by_key = {c['key']: c for c in candidates}
        selected = [candidates_by_key[k] for k in selected_keys if k in candidates_by_key]

        # Sanitize + dedupe filenames up front, so two layers that differ
        # only in an unsafe character (or share a display name) can't collide.
        used_names = set()
        export_filenames = {}
        for c in selected:
            if c['kind'] not in ('gis_layer_contour', 'gis_layer_flat'):
                continue
            base = self._sanitize_export_name(c['label'])
            name = base
            suffix = 2
            while name in used_names:
                name = f"{base}_{suffix}"
                suffix += 1
            used_names.add(name)
            export_filenames[c['key']] = name

        # Resolve final output paths up front so we can ask about overwrites once.
        planned = []  # list of (candidate, export_path)
        for c in selected:
            if c['kind'] in ('gis_layer_contour', 'gis_layer_flat'):
                filename = f"{export_filenames[c['key']]}.{format_key}"
            elif c['kind'] == 'points':
                filename = f"Sirens.{format_key}"
            else:
                continue
            planned.append((c, os.path.join(destination_dir, filename)))

        # Each stored contour layer carries its own calculation_metadata
        # dict (captured when it was stored/imported, see GISLayer) -
        # written out as a small sidecar JSON next to that layer's export,
        # rather than a single global "last calculation" file, since the
        # layers being exported here may be from very different runs.
        metadata_sidecars = []  # list of (metadata_dict, export_path)
        for c, export_path in planned:
            if c['kind'] == 'gis_layer_contour' and c.get('metadata'):
                sidecar_path = os.path.splitext(export_path)[0] + '_metadata.json'
                metadata_sidecars.append((c['metadata'], sidecar_path))

        existing = [path for _c, path in planned if os.path.exists(path)]
        existing += [path for _m, path in metadata_sidecars if os.path.exists(path)]
        if existing:
            reply = QMessageBox.question(
                self, "Overwrite Files?",
                f"{len(existing)} file(s) already exist in the destination folder "
                f"and will be overwritten. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        exported_count = 0
        try:
            for c, export_path in planned:
                if c['kind'] == 'points':
                    siren_data = []
                    for siren in self.siren_objects:
                        siren_data.append({
                            'geometry': Point(siren.lng, siren.lat),  # Shapefile uses (lon, lat)
                            'name': siren.name,
                            'type': siren.siren_type,
                            'height_ft': siren.height_ft,
                            'height_m': round(siren.height_ft * 0.3048, 2),
                            'latitude': siren.lat,
                            'longitude': siren.lng
                        })
                    gdf = gpd.GeoDataFrame(siren_data, crs="EPSG:4326")
                elif c['kind'] == 'gis_layer_flat':
                    layer = c['layer']
                    gdf = gpd.GeoDataFrame(
                        [{'geometry': layer.geometry, 'name': layer.name, 'value': layer.value}],
                        crs="EPSG:4326"
                    )
                else:
                    gdf = gpd.read_file(c['geojson_path'])
                    if c['kind'] == 'gis_layer_contour':
                        from ContourLogic import strip_interior_holes
                        gdf = gdf.copy()
                        gdf['geometry'] = gdf['geometry'].apply(strip_interior_holes)

                self._write_gdf(gdf, export_path, format_key)
                print(f"✅ Exported: {os.path.basename(export_path)}")
                exported_count += 1

            metadata_note = ""
            for metadata_dict, sidecar_path in metadata_sidecars:
                with open(sidecar_path, 'w') as f:
                    json.dump(metadata_dict, f, indent=2)
                print(f"✅ Wrote calculation metadata: {os.path.basename(sidecar_path)}")
            if metadata_sidecars:
                metadata_note = " plus calculation metadata"

            self.update_status(f"Exported {exported_count} layer(s){metadata_note} to {destination_dir}")
            QMessageBox.information(
                self, "Export Successful",
                f"Successfully exported {exported_count} layer(s){metadata_note} to:\n{destination_dir}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Export Error", f"Failed to export contours: {e}")
            print(f"❌ Export error: {e}")

    def _write_gdf(self, gdf, export_path, format_key):
        """Writes a GeoDataFrame to export_path in the given format ('shp'/'geojson'/'kmz')."""
        if format_key == 'shp':
            gdf.to_file(export_path, driver='ESRI Shapefile')
        elif format_key == 'geojson':
            gdf.to_file(export_path, driver='GeoJSON')
        elif format_key == 'kmz':
            # Hand-written KML (see KmlExport.py) rather than
            # gdf.to_file(driver='KML') - GDAL's plain KML driver (the only
            # one compiled into this env's GDAL build; LIBKML isn't
            # available) was verified to corrupt/drop ExtendedData fields
            # for multi-column GeoDataFrames. A KMZ is just a zipped KML, so
            # write the .kml then zip it ourselves.
            tmp_kml = export_path[:-len('.kmz')] + '.kml'
            write_kml(gdf, tmp_kml)
            with zipfile.ZipFile(export_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.write(tmp_kml, arcname='doc.kml')
            os.remove(tmp_kml)
        else:
            raise ValueError(f"Unknown export format: {format_key}")

    @staticmethod
    def _sanitize_export_name(name: str) -> str:
        """Makes a siren name safe to use as a filename."""
        cleaned = re.sub(r'[\\/:*?"<>|]', '_', name).strip()
        return cleaned or 'siren'
    
    # ===== MENU BAR AND CASE MANAGEMENT METHODS =====

    def _setup_menu_bar(self):
        """Creates the menu bar with File menu for Save/Open cases."""
        menubar = self.menuBar()
        
        # File Menu
        file_menu = menubar.addMenu("&File")
        
        # New Case Action
        new_action = QAction("&New Case", self)
        new_action.setShortcut("Ctrl+N")
        new_action.setStatusTip("Start a new case (clears all sirens)")
        new_action.triggered.connect(self._new_case)
        file_menu.addAction(new_action)
        
        file_menu.addSeparator()
        
        # Open Case Action
        open_action = QAction("&Open Case...", self)
        open_action.setShortcut("Ctrl+O")
        open_action.setStatusTip("Open a saved case file")
        open_action.triggered.connect(self._open_case_dialog)
        file_menu.addAction(open_action)
        
        # Save Case Action
        save_action = QAction("&Save Case...", self)
        save_action.setShortcut("Ctrl+S")
        save_action.setStatusTip("Save current case to file")
        save_action.triggered.connect(self._save_case_dialog)
        file_menu.addAction(save_action)
        
        file_menu.addSeparator()
        
        # Import Sirens Action
        import_action = QAction("&Import Sirens (CSV)...", self)
        import_action.setShortcut("Ctrl+I")
        import_action.setStatusTip("Import sirens from CSV file")
        import_action.triggered.connect(self._import_csv_dialog)
        file_menu.addAction(import_action)
        
        # Export Sirens Action
        export_action = QAction("&Export Sirens (CSV)...", self)
        export_action.setShortcut("Ctrl+E")
        export_action.setStatusTip("Export sirens to CSV file")
        export_action.triggered.connect(self._export_csv_dialog)
        file_menu.addAction(export_action)
        
        file_menu.addSeparator()

        # Exit Action
        exit_action = QAction("E&xit", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.setStatusTip("Exit application")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        # Settings Menu
        settings_menu = menubar.addMenu("&Settings")

        # Contour Levels action - previously a button duplicated on both
        # the old ISO9613 and Nord2000 tabs (both called the same
        # _open_contour_levels_dialog); now one shared menu item.
        contour_levels_action = QAction("&Contour Levels...", self)
        contour_levels_action.setStatusTip("Edit the dB levels and colors used for contour generation")
        contour_levels_action.triggered.connect(self._open_contour_levels_dialog)
        settings_menu.addAction(contour_levels_action)

        # Create Base Map submenu
        base_map_menu = settings_menu.addMenu("&Base Map")

        base_map_group = QActionGroup(self)
        base_map_group.setExclusive(True)

        base_map_options = [
            ("&Roadmap", "roadmap", True),
            ("&Satellite", "satellite", False),
            ("&Terrain", "terrain", False),
        ]
        self.base_map_actions = {}
        for label, type_id, is_default in base_map_options:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(is_default)
            action.setStatusTip(f"Switch base map to {label.replace('&', '')}")
            action.triggered.connect(lambda checked, t=type_id: self._set_base_map_type(t))
            base_map_group.addAction(action)
            base_map_menu.addAction(action)
            self.base_map_actions[type_id] = action

        # Data Sources Menu - ground impedance preset editor now; a future
        # "Online Data Sources..." item (alternate elevation/land-cover
        # providers - see TODO.txt) belongs here too.
        data_sources_menu = menubar.addMenu("&Data Sources")

        ground_impedance_action = QAction("&Ground Impedance...", self)
        ground_impedance_action.setStatusTip("Edit the NLCD land-cover to G/flow-resistivity translation table")
        ground_impedance_action.triggered.connect(self._open_impedance_preset_dialog)
        data_sources_menu.addAction(ground_impedance_action)

        # View Menu - one checkable action per dock (toggleViewAction is a
        # built-in Qt action that shows/hides that specific dock and stays
        # in sync with its actual visibility) so none of the four dockable
        # panels can get lost/closed permanently by accident.
        view_menu = menubar.addMenu("&View")
        for dock in (self.scenario_dock, self.calculation_dock, self.overlays_dock, self.layers_dock):
            view_menu.addAction(dock.toggleViewAction())

        # "Float" actions - a one-click alternative to dragging a tab out
        # of the tabified group to pop it into its own window (dragging
        # works fine too, as long as you grab the tab itself rather than
        # the panel content below it).
        view_menu.addSeparator()
        for dock in (self.scenario_dock, self.calculation_dock, self.overlays_dock, self.layers_dock):
            float_action = QAction(f"Open \"{dock.windowTitle()}\" in Its Own Window", self)
            float_action.setStatusTip(f"Pop the {dock.windowTitle()} panel out into its own floating window")
            float_action.triggered.connect(lambda _, d=dock: self._float_dock(d))
            view_menu.addAction(float_action)

    def _float_dock(self, dock):
        """Pops a dock out of its tab group into its own floating window - a one-click alternative to dragging its tab out."""
        dock.setFloating(True)
        dock.show()
        dock.raise_()
        dock.activateWindow()

    def _open_impedance_preset_dialog(self):
        """Opens the ground impedance preset editor (Data Sources menu)."""
        dialog = ImpedancePresetDialog(
            self,
            presets_dir=os.path.join('helper_files', 'impedance_presets'),
            active_preset_name=self.active_impedance_preset
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.active_impedance_preset = dialog.get_active_preset_name()
            self.update_status(f"Active ground impedance preset: {self.active_impedance_preset}")

    def _set_base_map_type(self, type_id):
        """Switches the map's base layer (roadmap/satellite/terrain/OSM)."""
        self._call_js_method('setBaseMapType', type_id)
        self.update_status(f"Base map switched to: {type_id}")

    def _set_individual_contours_mode(self):
        """Sets contour display mode to Individual Contours."""
        self.contour_mode = 'individual'
        self.combined_contour_displayed = False
        self._call_js_method('setContourDisplayMode', 'individual')
        self.update_status("Contour display mode: Individual")
        self._update_fema_button_state()
    
    def _set_combined_max_mode(self):
        """Sets contour display mode to Combined (Max)."""
        self.contour_mode = 'combined_max'
        self.combined_contour_displayed = True
        self._call_js_method('setContourDisplayMode', 'combined_max')
        self.update_status("Contour display mode: Combined (Max)")
        self._update_fema_button_state()
    
    def _set_combined_sum_mode(self):
        """Sets contour display mode to Combined (Sum)."""
        self.contour_mode = 'combined_sum'
        self.combined_contour_displayed = True
        self._call_js_method('setContourDisplayMode', 'combined_sum')
        self.update_status("Contour display mode: Combined (Sum)")
        self._update_fema_button_state()

    def _set_points_only_mode(self):
        """Sets contour mode to 'none' - points-only calculation, no grid/
        contour. Skips setContourDisplayMode: JS only knows the three
        contour-producing modes, and there's no contour layer to redisplay
        here anyway (see CalculationJob.execute())."""
        self.contour_mode = 'none'
        self.combined_contour_displayed = False
        self.update_status("Contour mode: Points Only (no grid/contour)")
        self._update_fema_button_state()

    # --- FEMA Compliance Methods ---

    def _load_vector_file(self, file_path, temp_kml_basename='extracted_boundary.kml'):
        """
        Loads a shapefile, GeoJSON, KML, or KMZ file into a GeoDataFrame.

        Shared by any feature that imports a boundary/region polygon (EPZ,
        ambient noise regions, etc.) so the KMZ/KML handling logic lives in
        one place.

        Args:
            file_path: Path to the vector file to load
            temp_kml_basename: Filename to use when extracting a KML from a KMZ archive

        Returns:
            geopandas.GeoDataFrame with the file's contents

        Raises:
            ValueError: If the file cannot be read or contains no features
        """
        if file_path.lower().endswith('.kmz'):
            print("\n=== Loading KMZ file ===")

            # Get path to helper_files directory
            src_dir = os.path.dirname(os.path.abspath(__file__))
            parent_dir = os.path.dirname(src_dir)
            helper_dir = os.path.join(parent_dir, 'helper_files')
            os.makedirs(helper_dir, exist_ok=True)

            # Extract KML from KMZ (which is a zip file)
            print(f"Extracting KML from KMZ: {file_path}")
            with zipfile.ZipFile(file_path, 'r') as kmz:
                # List all files in the archive
                print(f"  Files in KMZ: {kmz.namelist()}")

                # KMZ files typically contain a doc.kml file
                kml_files = [name for name in kmz.namelist() if name.lower().endswith('.kml')]

                if not kml_files:
                    raise ValueError("No KML file found in KMZ archive")

                # Extract the first KML file
                kml_file = kml_files[0]
                print(f"  Extracting: {kml_file}")
                temp_kml_path = os.path.join(helper_dir, temp_kml_basename)

                with open(temp_kml_path, 'wb') as f:  # Write as binary
                    f.write(kmz.read(kml_file))

            print(f"  KML extracted to: {temp_kml_path}")

            # Try to read the KML file
            gdf = self._read_kml_file(temp_kml_path)

            # Clean up temp file after reading
            try:
                os.unlink(temp_kml_path)
            except:
                pass  # Don't fail if cleanup fails

        elif file_path.lower().endswith('.kml'):
            print("\n=== Loading KML file ===")
            gdf = self._read_kml_file(file_path)

        else:
            # Handle regular files (shapefile, geojson)
            print(f"\n=== Loading {file_path} ===")
            gdf = gpd.read_file(file_path)

        # Validate that we got some data
        if gdf is None or len(gdf) == 0:
            raise ValueError("File loaded but contains no features")

        print(f"✅ Loaded {len(gdf)} feature(s)")
        print(f"   CRS: {gdf.crs}")
        print(f"   Bounds: {gdf.total_bounds}")

        return gdf

    def _select_epz_file(self):
        """Opens file dialog to select EPZ boundary file (shapefile, geojson, or KMZ)."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select EPZ Boundary File",
            "",
            "Shapefiles (*.shp);;GeoJSON Files (*.geojson *.json);;KML/KMZ Files (*.kml *.kmz);;All Files (*)"
        )
        
        if file_path:
            try:
                gdf = self._load_vector_file(file_path, temp_kml_basename='extracted_epz_boundary.kml')

                # Convert to GeoJSON for display
                geojson_str = gdf.to_json()
                
                # Send to JavaScript to display on map
                self._call_js_method('displayEPZBoundary', geojson_str)
                
                # Update UI state
                self.epz_boundary_path = file_path
                self.epz_boundary_loaded = True
                self.epz_boundary_gdf = gdf

                self.epz_file_label.setText(os.path.basename(file_path))
                self.fema_status_label.setText("EPZ boundary loaded successfully.")
                self.fema_status_label.setStyleSheet("padding: 10px; color: green;")
                
                # Enable and check the show/hide checkbox
                self.epz_show_checkbox.setEnabled(True)
                self.epz_show_checkbox.setChecked(True)
                
                # Update button state
                self._update_fema_button_state()
                
                self.update_status(f"Loaded EPZ boundary: {os.path.basename(file_path)}")
                
            except Exception as e:
                error_msg = f"Failed to load EPZ boundary file:\n{str(e)}"
                print(f"\n❌ Error: {error_msg}")
                import traceback
                traceback.print_exc()
                
                QMessageBox.critical(
                    self,
                    "Error",
                    error_msg
                )
                self.fema_status_label.setText(f"Error loading file: {str(e)}")
                self.fema_status_label.setStyleSheet("padding: 10px; color: red;")

    def _read_kml_file(self, kml_path):
        """
        Attempts to read a KML file using multiple methods.
        
        Args:
            kml_path: Path to KML file
            
        Returns:
            GeoDataFrame with the KML contents
            
        Raises:
            ValueError: If file cannot be read
        """
        print(f"Attempting to read KML file: {kml_path}")
        
        # Method 1: Try with fiona's LIBKML driver
        try:
            print("  Method 1: Trying with fiona LIBKML driver...")
            import fiona
            fiona.drvsupport.supported_drivers['LIBKML'] = 'rw'
            gdf = gpd.read_file(kml_path, driver='LIBKML')
            print("  ✅ Success with LIBKML driver")
            return gdf
        except Exception as e1:
            print(f"  ❌ LIBKML driver failed: {e1}")
        
        # Method 2: Try with fiona's KML driver
        try:
            print("  Method 2: Trying with fiona KML driver...")
            import fiona
            fiona.drvsupport.supported_drivers['KML'] = 'rw'
            gdf = gpd.read_file(kml_path, driver='KML')
            print("  ✅ Success with KML driver")
            return gdf
        except Exception as e2:
            print(f"  ❌ KML driver failed: {e2}")
        
        # Method 3: Try without specifying driver (let geopandas auto-detect)
        try:
            print("  Method 3: Trying auto-detection...")
            gdf = gpd.read_file(kml_path)
            print("  ✅ Success with auto-detection")
            return gdf
        except Exception as e3:
            print(f"  ❌ Auto-detection failed: {e3}")
        
        # Method 4: Parse KML as XML and extract coordinates manually
        try:
            print("  Method 4: Trying manual XML parsing...")
            gdf = self._parse_kml_xml(kml_path)
            print("  ✅ Success with XML parsing")
            return gdf
        except Exception as e4:
            print(f"  ❌ XML parsing failed: {e4}")
        
        # All methods failed
        raise ValueError(
            "Could not read KML file. Tried multiple methods:\n"
            f"  - LIBKML driver\n"
            f"  - KML driver\n"
            f"  - Auto-detection\n"
            f"  - Manual XML parsing\n"
            "Please try converting the file to GeoJSON or Shapefile format."
        )

    def _parse_kml_xml(self, kml_path):
        """
        Manually parse KML file as XML and extract geometries.
        
        This is a fallback method when fiona/geopandas can't read the KML.
        Only handles simple Polygon geometries.
        """
        import xml.etree.ElementTree as ET
        from shapely.geometry import Polygon, MultiPolygon
        
        print("  Parsing KML as XML...")
        
        # Parse the XML
        tree = ET.parse(kml_path)
        root = tree.getroot()
        
        # KML uses namespaces
        ns = {'kml': 'http://www.opengis.net/kml/2.2'}
        
        # Find all Placemark elements (features)
        placemarks = root.findall('.//kml:Placemark', ns)
        print(f"    Found {len(placemarks)} placemark(s)")
        
        if not placemarks:
            raise ValueError("No Placemark elements found in KML")
        
        geometries = []
        properties = []
        
        for pm in placemarks:
            # Get name
            name_elem = pm.find('.//kml:name', ns)
            name = name_elem.text if name_elem is not None else "Unnamed"
            
            # Try to find Polygon coordinates
            coords_elem = pm.find('.//kml:Polygon/kml:outerBoundaryIs/kml:LinearRing/kml:coordinates', ns)
            
            if coords_elem is not None:
                # Parse coordinates (format: lon,lat,alt lon,lat,alt ...)
                coords_text = coords_elem.text.strip()
                coord_pairs = []
                
                for coord_str in coords_text.split():
                    parts = coord_str.split(',')
                    if len(parts) >= 2:
                        lon, lat = float(parts[0]), float(parts[1])
                        coord_pairs.append((lon, lat))
                
                if len(coord_pairs) >= 3:
                    geom = Polygon(coord_pairs)
                    geometries.append(geom)
                    properties.append({'name': name})
                    print(f"    Extracted polygon: {name}")
        
        if not geometries:
            raise ValueError("No polygon geometries found in KML")
        
        # Create GeoDataFrame
        gdf = gpd.GeoDataFrame(properties, geometry=geometries, crs='EPSG:4326')
        print(f"    Created GeoDataFrame with {len(gdf)} feature(s)")

        return gdf

    # --- GIS Upload Layer Methods ---

    def _import_gis_layer(self):
        """
        Opens a file dialog to import a GIS layer (shapefile, geojson, KML,
        KMZ) or, pointed directly at a calculation_metadata_*.json, to
        recall a past run's stored contour(s) from disk.
        """
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import GIS Layer",
            "",
            "All Supported Files (*.shp *.geojson *.json *.kml *.kmz);;"
            "Shapefiles (*.shp);;GeoJSON Files (*.geojson *.json);;"
            "KML/KMZ Files (*.kml *.kmz);;All Files (*)"
        )

        if not file_path:
            return

        basename = os.path.basename(file_path)
        if basename.startswith('calculation_metadata_') and file_path.lower().endswith('.json'):
            self._import_stored_run_from_metadata(file_path)
            return

        try:
            gdf = self._load_vector_file(file_path, temp_kml_basename='extracted_gis_layer.kml')
            default_name = os.path.splitext(basename)[0]

            if 'LEVEL_DB' in gdf.columns:
                # Recognized contour format - levels/colors are already
                # embedded per-feature, no extra dialog needed.
                layer = GISLayer(
                    id=uuid.uuid4().hex,
                    name=default_name,
                    layer_type='contour',
                    source='imported',
                    visible=True,
                    created=datetime.now(),
                    geojson_path=file_path,
                )
                self._add_gis_layer(layer, gdf.to_json())
                self.update_status(f"Imported contour layer: {layer.name}")
            else:
                # Generic GIS data - union into one region, prompt for a
                # name and an optional single associated value (this is
                # exactly the old Ambient Noise Region import flow).
                # A single-feature file needs no merging - unary_union of a
                # one-item list is a no-op in intent, but GEOS still
                # renodes the whole geometry to compute that no-op, which
                # can silently drop a hole sitting on a seam between two
                # originally-separate source polygons (confirmed against a
                # real merged multi-site KMZ: 12 holes in, 11 out, one
                # erased near Middletown, DE - Bruce, 2026-10-29). Only
                # union when there's actually more than one feature to merge.
                geoms = gdf.geometry.tolist()
                geometry = geoms[0] if len(geoms) == 1 else unary_union(geoms)
                dialog = GISLayerValueDialog(self, default_name=default_name)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return

                name, value = dialog.get_values()
                if not name:
                    name = default_name

                layer = GISLayer(
                    id=uuid.uuid4().hex,
                    name=name,
                    layer_type='flat',
                    source='imported',
                    visible=True,
                    created=datetime.now(),
                    geometry=geometry,
                    value=value,
                )
                geojson_str = gpd.GeoSeries([geometry], crs='EPSG:4326').to_json()
                self._add_gis_layer(layer, geojson_str)
                self.update_status(f"Imported GIS layer: {layer.name}")

        except Exception as e:
            error_msg = f"Failed to import GIS layer file:\n{str(e)}"
            print(f"\n❌ Error: {error_msg}")
            import traceback
            traceback.print_exc()

            QMessageBox.critical(self, "Error", error_msg)
            self.gis_status_label.setText(f"Error loading file: {str(e)}")
            self.gis_status_label.setStyleSheet("padding: 10px; color: red;")

    def _import_stored_run_from_metadata(self, metadata_path):
        """
        Recalls a past calculation run's contour(s) from disk: given a
        calculation_metadata_*.json path, finds the sibling contour
        GeoJSON file(s) in the same folder and adds each as a contour-type
        GISLayer with the full metadata summary. This is what makes
        "store, then recall in a later session" work, since both files
        already persist wherever that run's output_dir was.
        """
        try:
            with open(metadata_path, 'r') as f:
                metadata = json.load(f)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to read metadata file:\n{str(e)}")
            return

        # Contour filenames are now stamped with this same run's id (see
        # CalculationJob.execute()/_generate_contours()) specifically so
        # this glob can scope to just this run's files - a blanket
        # '*.geojson' would otherwise now pick up every run ever written to
        # this shared folder, not only the one calculation_metadata_path
        # belongs to.
        folder = os.path.dirname(metadata_path)
        run_suffix = metadata.get('calculation_id', '')[:8]
        pattern = f'*_{run_suffix}.geojson' if run_suffix else '*.geojson'
        candidate_files = [
            p for p in glob.glob(os.path.join(folder, pattern))
            if 'fema' not in os.path.basename(p).lower()
        ]

        added = 0
        for geojson_path in candidate_files:
            try:
                gdf = gpd.read_file(geojson_path)
            except Exception:
                continue
            if 'LEVEL_DB' not in gdf.columns:
                continue

            name = os.path.splitext(os.path.basename(geojson_path))[0]
            layer = GISLayer(
                id=uuid.uuid4().hex,
                name=name,
                layer_type='contour',
                source='stored',
                visible=True,
                created=datetime.now(),
                geojson_path=geojson_path,
                metadata=metadata,
            )
            self._add_gis_layer(layer, gdf.to_json())
            added += 1

        if added == 0:
            QMessageBox.warning(
                self, "No Contours Found",
                f"No contour GeoJSON files were found alongside:\n{os.path.basename(metadata_path)}"
            )
        else:
            self.update_status(f"Recalled {added} stored contour layer(s) from {os.path.basename(metadata_path)}")

    def _store_current_contour(self):
        """
        Stores the most recently finished calculation's contour(s) as
        persistent GISLayer(s), using the files _generate_contours() and
        save_metadata() already wrote to disk - no new files are written
        here. Starts hidden (visible=False) since the live contour from
        that same run is already showing on the map; the user turns the
        stored copy on once they want to compare it against a later run.
        """
        metadata = None
        if self.last_metadata_file and os.path.exists(self.last_metadata_file):
            try:
                with open(self.last_metadata_file, 'r') as f:
                    metadata = json.load(f)
            except Exception:
                metadata = None

        summary = self._summarize_metadata(metadata) if metadata else datetime.now().strftime('%Y-%m-%d %H:%M')

        stored_any = False

        if self.combined_contour is not None and self.combined_contour.exists():
            with open(self.combined_contour.file_path, 'r') as f:
                geojson_str = f.read()
            layer = GISLayer(
                id=uuid.uuid4().hex,
                name=f"Stored: Combined ({summary})",
                layer_type='contour',
                source='stored',
                visible=False,
                created=datetime.now(),
                geojson_path=self.combined_contour.file_path,
                metadata=metadata,
            )
            self._add_gis_layer(layer, geojson_str)
            stored_any = True
        else:
            for siren in self.siren_objects:
                path = getattr(siren, 'contour_file_path', None)
                if not path or not os.path.exists(path):
                    continue
                with open(path, 'r') as f:
                    geojson_str = f.read()
                layer = GISLayer(
                    id=uuid.uuid4().hex,
                    name=f"Stored: {siren.name} ({summary})",
                    layer_type='contour',
                    source='stored',
                    visible=False,
                    created=datetime.now(),
                    geojson_path=path,
                    metadata=metadata,
                )
                self._add_gis_layer(layer, geojson_str)
                stored_any = True

        if stored_any:
            self.update_status(f"Stored current result: {summary}")
        else:
            QMessageBox.information(
                self, "No Results",
                "Run a calculation first - no contour files were found to store."
            )

    def _add_gis_layer(self, layer, geojson_str):
        """Registers a new GISLayer, displays it on the map, and refreshes the list widget."""
        self.gis_layers.append(layer)

        if self.gis_ab_mode and layer.visible:
            self._hide_other_gis_layers(layer.id)

        style_info = {'type': layer.layer_type}
        if layer.layer_type == 'flat':
            style_info['color'] = layer.color or '#3388ff'
            if layer.value is not None:
                style_info['value'] = layer.value

        self._call_js_method('displayGISLayer', layer.id, geojson_str, layer.name, json.dumps(style_info))
        if not layer.visible:
            self._call_js_method('setGISLayerVisible', layer.id, False)

        self._refresh_gis_layer_list()

    def _refresh_gis_layer_list(self):
        """Rebuilds the GIS Upload list widget's rows from self.gis_layers."""
        self.gis_layers_list_widget.clear()
        for layer in self.gis_layers:
            item = QListWidgetItem()
            row_widget = self._build_gis_layer_row_widget(layer)
            item.setSizeHint(row_widget.sizeHint())
            self.gis_layers_list_widget.addItem(item)
            self.gis_layers_list_widget.setItemWidget(item, row_widget)

    def _build_gis_layer_row_widget(self, layer):
        """
        Builds one layer's row: name, metadata summary, show/hide checkbox,
        remove button - plus, for a contour-type layer, an indented
        sub-list of per-level checkboxes so an individual dB level can be
        shown/hidden instead of only "all levels together."
        """
        outer_widget = QWidget()
        outer_layout = QVBoxLayout(outer_widget)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        widget = QWidget()
        row_layout = QHBoxLayout(widget)
        row_layout.setContentsMargins(4, 2, 4, 2)

        checkbox = QCheckBox()
        checkbox.setChecked(layer.visible)
        checkbox.stateChanged.connect(
            lambda state, lid=layer.id: self._toggle_gis_layer_visibility(
                lid, state == Qt.CheckState.Checked.value
            )
        )
        row_layout.addWidget(checkbox)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(0)
        name_label = QLabel(layer.name)
        name_label.setStyleSheet("font-weight: bold;")
        text_layout.addWidget(name_label)

        if layer.metadata:
            summary_text = self._summarize_metadata(layer.metadata)
        elif layer.layer_type == 'flat' and layer.value is not None:
            summary_text = f"Imported · value: {layer.value:g}"
        elif layer.layer_type == 'flat':
            summary_text = "Imported"
        else:
            summary_text = "Imported contour"
        summary_label = QLabel(summary_text)
        summary_label.setStyleSheet("color: #666; font-size: 11px;")
        text_layout.addWidget(summary_label)
        row_layout.addLayout(text_layout, 1)

        rename_button = QPushButton("Rename")
        rename_button.clicked.connect(lambda _, lid=layer.id: self._rename_gis_layer(lid))
        row_layout.addWidget(rename_button)

        remove_button = QPushButton("Remove")
        remove_button.clicked.connect(lambda _, lid=layer.id: self._remove_gis_layer(lid))
        row_layout.addWidget(remove_button)

        outer_layout.addWidget(widget)

        if layer.layer_type == 'contour':
            levels = self._get_contour_layer_levels(layer)
            if levels:
                levels_widget = QWidget()
                levels_layout = QVBoxLayout(levels_widget)
                levels_layout.setContentsMargins(28, 0, 4, 4)
                levels_layout.setSpacing(0)
                for level, color in levels:
                    level_row = QHBoxLayout()
                    level_row.setSpacing(4)
                    level_checkbox = QCheckBox(f"{level:g} dB")
                    level_checkbox.setChecked(True)
                    level_checkbox.setStyleSheet("font-size: 11px;")
                    level_checkbox.stateChanged.connect(
                        lambda state, lid=layer.id, lvl=level: self._toggle_gis_layer_level_visibility(
                            lid, lvl, state == Qt.CheckState.Checked.value
                        )
                    )
                    level_row.addWidget(level_checkbox)
                    if color:
                        swatch = QLabel()
                        swatch.setFixedSize(14, 10)
                        swatch.setStyleSheet(f"background-color: {color}; border: 1px solid #333;")
                        level_row.addWidget(swatch)
                    level_row.addStretch()
                    levels_layout.addLayout(level_row)
                outer_layout.addWidget(levels_widget)

        return outer_widget

    def _get_contour_layer_levels(self, layer):
        """
        Reads a contour-type GISLayer's own GeoJSON file and returns its
        distinct (LEVEL_DB, COLOR) pairs, sorted ascending, for the Layers
        dock row's per-level checkboxes. Cheap re-read on every list
        refresh rather than cached - these files are small and refreshes
        are infrequent (layer add/remove/visibility toggle).
        """
        if not layer.geojson_path or not os.path.exists(layer.geojson_path):
            return []
        try:
            with open(layer.geojson_path, 'r', encoding='utf-8') as f:
                geojson = json.load(f)
        except (OSError, ValueError):
            return []

        levels = {}
        for feature in geojson.get('features', []):
            props = feature.get('properties', {}) or {}
            level = props.get('LEVEL_DB')
            if level is None:
                continue
            levels[float(level)] = props.get('COLOR')
        return sorted(levels.items())

    def _hide_other_gis_layers(self, keep_layer_id):
        """A/B Compare Mode helper: hides every GIS layer except keep_layer_id."""
        for layer in self.gis_layers:
            if layer.id != keep_layer_id and layer.visible:
                layer.visible = False
                self._call_js_method('setGISLayerVisible', layer.id, False)

    def _toggle_gis_layer_visibility(self, layer_id, visible):
        """Shows/hides one GIS Upload layer. In A/B Compare Mode, showing one layer hides every other one first."""
        if self.gis_ab_mode and visible:
            self._hide_other_gis_layers(layer_id)

        for layer in self.gis_layers:
            if layer.id == layer_id:
                layer.visible = visible
                break
        self._call_js_method('setGISLayerVisible', layer_id, visible)

        if self.gis_ab_mode and visible:
            self._refresh_gis_layer_list()

    def _toggle_gis_layer_level_visibility(self, layer_id, level, visible):
        """Shows/hides one dB level within a contour-type GIS Upload layer, independent of its other levels."""
        self._call_js_method('setGISLayerLevelVisible', layer_id, level, visible)

    def _toggle_gis_ab_mode(self, state):
        """Enables/disables A/B Compare Mode. Turning it on hides every GIS layer as a clean starting point; checking a layer afterward hides whichever one was previously shown."""
        self.gis_ab_mode = (state == Qt.CheckState.Checked.value)
        if self.gis_ab_mode:
            for layer in self.gis_layers:
                if layer.visible:
                    layer.visible = False
                    self._call_js_method('setGISLayerVisible', layer.id, False)
            self._refresh_gis_layer_list()
            self.update_status("A/B Compare Mode enabled - select one GIS layer at a time.")
        else:
            self.update_status("A/B Compare Mode disabled.")

    def _rename_gis_layer(self, layer_id):
        """Lets the user give a stored/imported GIS layer a custom display name."""
        layer = next((l for l in self.gis_layers if l.id == layer_id), None)
        if layer is None:
            return
        new_name, ok = QInputDialog.getText(self, "Rename Layer", "Layer name:", text=layer.name)
        if ok and new_name.strip():
            layer.name = new_name.strip()
            self._refresh_gis_layer_list()
            self.update_status(f"Renamed layer to '{layer.name}'.")

    def _remove_gis_layer(self, layer_id):
        """Removes one GIS Upload layer permanently from the list and the map."""
        self.gis_layers = [l for l in self.gis_layers if l.id != layer_id]
        self._call_js_method('removeGISLayer', layer_id)
        self._refresh_gis_layer_list()
        self.update_status("Removed GIS layer.")

    def _summarize_metadata(self, metadata):
        """Builds a one-line summary from a calculation_metadata_*.json dict (or a FEMA result summary dict, see _store_fema_layer) for a stored layer's row."""
        if not metadata:
            return ""

        if metadata.get('analysis_type') == 'FEMA Compliance':
            role = metadata.get('layer_role', '?')
            pct = metadata.get('compliance_rate_pct', '?')
            timestamp = metadata.get('timestamp', '')
            try:
                ts = datetime.fromisoformat(timestamp).strftime('%Y-%m-%d %H:%M')
            except (ValueError, TypeError):
                ts = timestamp
            return f"FEMA {role} · {pct}% compliant overall · {ts}"

        params = metadata.get('parameters', {}) or {}
        model = metadata.get('acoustic_model', '?')
        iso_version = params.get('iso_version')
        model_str = f"{model} ({iso_version})" if model == 'ISO9613' and iso_version else model

        n_sirens = len(metadata.get('sirens', []) or [])
        contour_mode = params.get('contour_mode', '?')

        timestamp = metadata.get('timestamp', '')
        try:
            ts = datetime.fromisoformat(timestamp).strftime('%Y-%m-%d %H:%M')
        except (ValueError, TypeError):
            ts = timestamp

        return f"{model_str} · {n_sirens} siren{'s' if n_sirens != 1 else ''} · {contour_mode} · {ts}"

    def _calculate_fema_compliance(self):
        """Calculates FEMA compliance for the EPZ boundary using vector analysis."""
        try:
            # Update UI - starting
            self.fema_status_label.setText("Loading census data for EPZ analysis...")
            self.fema_status_label.setStyleSheet("padding: 10px; color: blue;")
            self.update_status("Starting FEMA compliance analysis...")
            
            # Import required modules
            from FEMA_vector_analysis import run_fema_compliance_from_gui
            from CensusFetcherAPI import CensusFetcherAPI
            import geopandas as gpd
            
            # Validate prerequisites
            if self.fema_contour is None or not hasattr(self.fema_contour, 'file_path'):
                raise ValueError("FEMA contour (60/70 dBC) not generated")
            
            if not self.epz_boundary_path:
                raise ValueError("EPZ boundary not loaded")
            
            print("\n" + "="*70)
            print("FEMA COMPLIANCE ANALYSIS")
            print("="*70)
            
            # Step 1: Load EPZ boundary to determine bounding box
            print("\nStep 1: Loading EPZ boundary to determine extent...")
            epz_bounds = self.epz_boundary_gdf.total_bounds  # (minx, miny, maxx, maxy)
            
            # Add buffer for census data (to catch blocks partially in EPZ)
            buffer_deg = 0.05  # ~5km buffer
            lower_left = (epz_bounds[0] - buffer_deg, epz_bounds[1] - buffer_deg)
            upper_right = (epz_bounds[2] + buffer_deg, epz_bounds[3] + buffer_deg)
            
            print(f"  EPZ bounds: {epz_bounds}")
            print(f"  Census query bounds (with buffer): {lower_left} to {upper_right}")
            
            # Step 2: Load census data for EPZ area
            print("\nStep 2: Loading census data for EPZ area...")
            census_fetcher = CensusFetcherAPI(cache_dir='tiffFiles')
            
            # Generate cache filename based on bounds
            cache_name = f"FEMA_census_{epz_bounds[0]:.4f}_{epz_bounds[1]:.4f}_{epz_bounds[2]:.4f}_{epz_bounds[3]:.4f}.pkl"
            
            census_gdf = census_fetcher.fetch_census_geodataframe(
                lower_left=lower_left,
                upper_right=upper_right,
                cache_filename=cache_name
            )
            
            if census_gdf is None or len(census_gdf) == 0:
                raise ValueError("No census data found for EPZ area")
            
            print(f"  ✅ Loaded {len(census_gdf)} census blocks")
            print(f"  Total population: {census_gdf['population'].sum():,.0f}")
            
            # Step 3: Run FEMA analysis
            result = run_fema_compliance_from_gui(
                census_gdf=census_gdf,
                combined_contour_file=self.fema_contour.file_path,
                epz_boundary_gdf=self.epz_boundary_gdf
            )
            
            # Step 4: Display results on map
            with open(result.compliant_file_path, 'r') as f:
                compliant_geojson = f.read()
            with open(result.noncompliant_file_path, 'r') as f:
                noncompliant_geojson = f.read()
            
            self._call_js_method('displayFEMACompliant', compliant_geojson)
            self._call_js_method('displayFEMANonCompliant', noncompliant_geojson)
            
            # Store the result for export functionality
            self.fema_result = result
            self.fema_overlay_visible = True
            
            # Enable the store button and overlay toggle
            self.fema_store_button.setEnabled(True)
            self.fema_overlay_checkbox.setChecked(True)
            self.fema_overlay_checkbox.setEnabled(True)
            
            # Step 5: Update UI - success
            compliance_pct = result.compliance_rate * 100
            status_msg = (
                f"FEMA Analysis Complete: {compliance_pct:.1f}% compliant\n"
                f"Total: {result.total_epz_population:,.0f} | "
                f"Compliant: {result.compliant_population:,.0f} | "
                f"Non-Compliant: {result.noncompliant_population:,.0f}"
            )
            
            self.fema_status_label.setText(status_msg)
            self.fema_status_label.setStyleSheet("padding: 10px; color: green;")
            self.update_status(f"FEMA analysis complete: {compliance_pct:.1f}% compliant")
            
            # Show detailed results
            QMessageBox.information(
                self,
                "FEMA Compliance Analysis Complete",
                f"Analysis Results:\n\n"
                f"Total EPZ Population: {result.total_epz_population:,.0f}\n\n"
                f"Compliant: {result.compliant_population:,.0f} ({compliance_pct:.1f}%)\n"
                f"Non-Compliant: {result.noncompliant_population:,.0f} ({(100-compliance_pct):.1f}%)\n\n"
                f"Low Density: {result.low_density_stats['compliance_rate']*100:.1f}% compliant\n"
                f"High Density: {result.high_density_stats['compliance_rate']*100:.1f}% compliant\n\n"
                f"Files saved:\n• {os.path.basename(result.compliant_file_path)}\n• {os.path.basename(result.noncompliant_file_path)}"
            )
            
        except Exception as e:
            error_msg = f"FEMA compliance calculation failed:\n{str(e)}"
            print(f"\n❌ Error: {error_msg}")
            
            QMessageBox.critical(self, "Error", error_msg)
            
            self.fema_status_label.setText(f"Error: {str(e)}")
            self.fema_status_label.setStyleSheet("padding: 10px; color: red;")
            self.update_status("FEMA analysis failed")
            
            import traceback
            traceback.print_exc()  

    def _toggle_epz_visibility(self, state):
        """Toggles the visibility of the EPZ boundary on the map."""
        from PyQt6.QtCore import Qt
        is_visible = (state == Qt.CheckState.Checked.value)
        self._call_js_method('toggleEPZBoundary', is_visible)
        status = "shown" if is_visible else "hidden"
        self.update_status(f"EPZ boundary {status}")

    def _toggle_fema_overlay_visibility(self, state):
        from PyQt6.QtCore import Qt
        is_visible = (state == Qt.CheckState.Checked.value)
        # 'all' - this checkbox controls both the compliant (green) and
        # non-compliant (gray) layers together; it used to target only
        # 'combined_noncompliant', so the green layer was never actually
        # affected by unchecking it.
        self._call_js_method('toggleFEMAOverlay', 'all', is_visible)
        status = "shown" if is_visible else "hidden"
        self.update_status(f"FEMA compliance overlay {status}")

    def _clear_fema_overlay(self):
        """Removes the FEMA compliance overlay from the map and resets its
        UI/state - used for a full scenario reset (New Case, Open Case),
        same as _clear_all_sirens/_clear_contours/_clear_gis_layers above.
        Previously missing entirely, which is how a completed FEMA
        analysis's green/gray overlay survived starting a new case."""
        self._call_js_method('clearFEMAOverlay')
        self.fema_result = None
        self.fema_overlay_checkbox.setChecked(False)
        self.fema_overlay_checkbox.setEnabled(False)
        self.fema_store_button.setEnabled(False)
        self.fema_status_label.setText("")
    
    def _store_fema_layer(self):
        """
        Stores the most recent FEMA compliance run's compliant/non-compliant
        results as persistent GISLayers (Layers dock) - same "Store Current
        Result" pattern siren contours already use (_store_current_contour),
        using the files run_fema_compliance_from_gui() already wrote to disk
        rather than writing anything new here. Starts hidden, since the live
        result from that same run is already showing on the map.
        """
        if not hasattr(self, 'fema_result') or self.fema_result is None:
            QMessageBox.information(
                self, "No Results",
                "Run FEMA Compliance Analysis first - no results to store."
            )
            return

        result = self.fema_result
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M')
        compliance_pct = result.compliance_rate * 100

        base_metadata = {
            'analysis_type': 'FEMA Compliance',
            'compliance_rate_pct': round(compliance_pct, 2),
            'total_epz_population': result.total_epz_population,
            'compliant_population': result.compliant_population,
            'noncompliant_population': result.noncompliant_population,
            'timestamp': datetime.now().isoformat(),
        }

        stored_any = False

        if os.path.exists(result.compliant_file_path):
            # layer_type='flat' (not 'contour'): FEMA compliance features
            # have no LEVEL_DB/COLOR properties the way siren contours do,
            # so the per-level contour rendering path finds nothing to
            # group and silently draws nothing. 'flat' renders every
            # feature in the file in one color instead - geojson_path
            # (not geometry) tells GISLayer/app.py this is a file-backed
            # flat layer, same idea as a 'contour' layer's file reference,
            # just drawn as a single color like an imported ambient region.
            # Color matches the original live-overlay's displayFEMACompliant.
            layer = GISLayer(
                id=uuid.uuid4().hex,
                name=f"Stored: FEMA Compliant ({compliance_pct:.0f}%, {timestamp})",
                layer_type='flat',
                source='stored',
                visible=False,
                created=datetime.now(),
                geojson_path=result.compliant_file_path,
                color='#00FF00',
                metadata={**base_metadata, 'layer_role': 'compliant'},
            )
            with open(result.compliant_file_path, 'r') as f:
                geojson_str = f.read()
            self._add_gis_layer(layer, geojson_str)
            stored_any = True

        if os.path.exists(result.noncompliant_file_path):
            # Color matches the original live-overlay's displayFEMANonCompliant.
            layer = GISLayer(
                id=uuid.uuid4().hex,
                name=f"Stored: FEMA Non-Compliant ({compliance_pct:.0f}%, {timestamp})",
                layer_type='flat',
                source='stored',
                visible=False,
                created=datetime.now(),
                geojson_path=result.noncompliant_file_path,
                color='#545353',
                metadata={**base_metadata, 'layer_role': 'noncompliant'},
            )
            with open(result.noncompliant_file_path, 'r') as f:
                geojson_str = f.read()
            self._add_gis_layer(layer, geojson_str)
            stored_any = True

        if stored_any:
            self.update_status(f"Stored FEMA result: {compliance_pct:.0f}% compliant ({timestamp})")
        else:
            QMessageBox.warning(
                self, "No Files Found",
                "FEMA result files were not found on disk - nothing to store."
            )


    def _new_case(self):
        """Prompts user to start a new case, clearing all sirens."""
        if not self.siren_data:
            # No sirens to clear
            self.update_status("Started new case")
            return
            
        reply = QMessageBox.question(
            self,
            "New Case",
            "Starting a new case will clear all sirens and contours. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            # Clear sirens
            self._clear_all_sirens()
            # Clear contours
            self._clear_contours()
            # Clear stored/imported GIS layers
            self._clear_gis_layers()
            # Clear the FEMA compliance overlay
            self._clear_fema_overlay()
            # Reset parameters to defaults
            self._reset_parameters_to_defaults()
            self.update_status("New case started")

    def _save_case_dialog(self):
        """Opens dialog to save the current case to a JSON file."""
        if not self.siren_data:
            QMessageBox.warning(self, "Warning", "No sirens to save.")
            return
        
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Case",
            "siren_case.json",
            "Case Files (*.json);;All Files (*)"
        )
        
        if file_path:
            try:
                self._save_case(file_path)
                QMessageBox.information(
                    self,
                    "Success",
                    f"Case saved successfully to:\n{file_path}"
                )
                self.update_status(f"Case saved: {os.path.basename(file_path)}")
            except Exception as e:
                QMessageBox.critical(
                    self,
                    "Error",
                    f"Failed to save case:\n{str(e)}"
                )

    def _save_case(self, file_path):
        """Saves the current case data to a JSON file."""
        # Gather all siren data
        sirens_list = []
        for siren in self.siren_objects:
            siren_dict = {
                "id": siren.id,
                "name": siren.name,
                "lat": siren.lat,
                "lng": siren.lng,
                "height": siren.height_ft,
                "sirenType": siren.siren_type,
                "facingDeg": siren.facing_deg,
                "contour_file_path": siren.contour_file_path if hasattr(siren, 'contour_file_path') else None
            }
            sirens_list.append(siren_dict)
        
        # Gather modeling parameters - one shared widget set now (see the
        # consolidated Calculation tab, _build_calculation_tab), so this is
        # just the model dropdown's current selection plus every field's
        # current value, regardless of which model is greyed out.
        acoustic_model, iso_version = self.model_combo.currentData()
        parameters = {
            "grid_spacing_m": float(self.grid_spacing_input.text()),
            "grid_height_m": float(self.grid_height_input.text()),
            "calc_distance_m": float(self.calc_distance_input.value()),
            "smallest_feature_acres": float(self.feature_size_input.value()),
            "smallest_feature_standard": self.feature_size_standard_checkbox.isChecked(),
            "temperature_c": float(self.temperature_input.text()),
            "relative_humidity_pct": float(self.humidity_input.text()),
            "atm_pressure_kpa": float(self.pressure_input.text()),
            "meteorological_factor": float(self.C0_input.text()),
            'acoustic_model': acoustic_model,
            'iso9613_version': iso_version,
            'foliage_enabled': self.foliage_enabled_checkbox.isChecked(),
            'foliage_threshold_pct': self.foliage_threshold_slider.value(),
            'foliage_method': self.foliage_method_combo.currentData(),
            'foliage_normal_threshold_pct': self.foliage_normal_threshold_slider.value(),
            'foliage_dense_threshold_pct': self.foliage_dense_threshold_slider.value(),
            'wind_speed_ms': float(self.wind_speed_input.value()),
            'wind_from_deg': float(self.wind_direction_input.value()),
            'nord2000_dtdz_c_per_1000m': float(self.dtdz_input.value()),
            'nord2000_z0_m': float(self.z0_input.value()),
            'nord2000_cv2': float(self.cv2_input.value()),
            'nord2000_ct2': float(self.ct2_input.value()),
            'contour_mode': self.contour_mode,
            'active_impedance_preset': self.active_impedance_preset,
        }
        
        # Create the case data structure
        case_data = {
            "version": "1.0",
            "case_name": os.path.splitext(os.path.basename(file_path))[0],
            "sirens": sirens_list,
            "parameters": parameters
        }
        
        if self.combined_contour is not None:
            case_data["combined_contours"] = [self.combined_contour.to_dict()]

        case_data["gis_layers"] = [layer.to_dict() for layer in self.gis_layers]

        # Write to file with pretty formatting
        with open(file_path, 'w') as f:
            json.dump(case_data, f, indent=2)

    def _open_case_dialog(self):
        """Opens dialog to load a case from a JSON file."""
        if self.siren_data:
            reply = QMessageBox.warning(
                self,
                "Warning",
                "Opening a case will clear all existing sirens and contours. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            
            if reply == QMessageBox.StandardButton.No:
                return
        
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Case",
            "",
            "Case Files (*.json);;All Files (*)"
        )
        
        if file_path:
            try:
                self._open_case(file_path)
                QMessageBox.information(
                    self,
                    "Success",
                    f"Case loaded successfully from:\n{file_path}"
                )
                self.update_status(f"Case opened: {os.path.basename(file_path)}")
            except Exception as e:
                QMessageBox.critical(
                    self,
                    "Error",
                    f"Failed to open case:\n{str(e)}"
                )

    def _open_case(self, file_path):
        """Loads case data from a JSON file and populates the application."""
        # Read the case file
        with open(file_path, 'r') as f:
            case_data = json.load(f)
        
        # Validate version (for future compatibility)
        if case_data.get("version") != "1.0":
            raise ValueError(f"Unsupported case file version: {case_data.get('version')}")
        
        # Clear existing data
        self._clear_all_sirens()
        self._clear_contours()
        self._clear_gis_layers()
        self._clear_fema_overlay()

        # Load parameters into GUI - one shared widget set now (see the
        # consolidated Calculation tab). Reads only the new flat key names;
        # older case files saved a separate nord2000_-prefixed set for
        # shared fields (grid spacing, temperature, etc.) - those specific
        # values fall back to defaults on load rather than being merged in,
        # matching this project's no-back-compat-shim approach elsewhere.
        parameters = case_data.get("parameters", {})
        self.grid_spacing_input.setText(str(parameters.get("grid_spacing_m", "100")))
        self.grid_height_input.setText(str(parameters.get("grid_height_m", "1.4")))
        self.calc_distance_input.setValue(float(parameters.get("calc_distance_m", 5000)))
        # Order matters: the checkbox/grid-spacing restores above can each
        # trigger a "Standard Setting" auto-recompute of feature_size_input
        # (see _update_standard_feature_size) - set the saved acres value
        # last so it always wins, whether standard was on or off.
        self.feature_size_standard_checkbox.setChecked(parameters.get("smallest_feature_standard", True))
        self.feature_size_input.setValue(int(round(float(parameters.get("smallest_feature_acres", 7)))))
        self.temperature_input.setText(str(parameters.get("temperature_c", "20")))
        self.humidity_input.setText(str(parameters.get("relative_humidity_pct", "50")))
        self.pressure_input.setText(str(parameters.get("atm_pressure_kpa", "101.325")))
        self.C0_input.setText(str(parameters.get("meteorological_factor", "3")))
        self.foliage_enabled_checkbox.setChecked(bool(parameters.get("foliage_enabled", False)))
        self.foliage_threshold_slider.setValue(int(parameters.get("foliage_threshold_pct", 70)))
        self.wind_speed_input.setValue(float(parameters.get("wind_speed_ms", 0.0)))
        self.wind_direction_input.setValue(float(parameters.get("wind_from_deg", 0.0)))
        self.dtdz_input.setValue(float(parameters.get("nord2000_dtdz_c_per_1000m", 0.0)))
        self.z0_input.setValue(float(parameters.get("nord2000_z0_m", 0.1)))
        self.cv2_input.setValue(float(parameters.get("nord2000_cv2", 0.12)))
        self.ct2_input.setValue(float(parameters.get("nord2000_ct2", 0.008)))
        self.active_impedance_preset = parameters.get("active_impedance_preset", "recommended")

        # Restore the model dropdown selection. Not using findData() here -
        # QComboBox.findData() doesn't reliably match tuple userData by
        # value (confirmed via testing), so compare manually instead.
        acoustic_model = parameters.get("acoustic_model", "ISO9613")
        iso_version = parameters.get("iso9613_version", "1996")
        target = (acoustic_model, iso_version if acoustic_model == 'ISO9613' else None)
        model_idx = 0
        for i in range(self.model_combo.count()):
            if self.model_combo.itemData(i) == target:
                model_idx = i
                break
        self.model_combo.setCurrentIndex(model_idx)

        # Restore the foliage method picker the same way (plain string
        # userData here, not a tuple, but kept consistent with the
        # model_combo pattern above).
        target_method = parameters.get("foliage_method", "simplified")
        method_idx = 0
        for i in range(self.foliage_method_combo.count()):
            if self.foliage_method_combo.itemData(i) == target_method:
                method_idx = i
                break
        self.foliage_method_combo.setCurrentIndex(method_idx)
        self.foliage_normal_threshold_slider.setValue(int(parameters.get("foliage_normal_threshold_pct", 80)))
        self.foliage_dense_threshold_slider.setValue(int(parameters.get("foliage_dense_threshold_pct", 90)))
        self._update_foliage_method_widgets_state()

        # Restore contour mode (no more menu actions to check - see the
        # three Calculate buttons on the Calculation tab)
        contour_mode = parameters.get("contour_mode", "individual")
        if contour_mode == "combined_max":
            self._set_combined_max_mode()
        elif contour_mode == "combined_sum":
            self._set_combined_sum_mode()
        else:
            self._set_individual_contours_mode()

        # Load sirens
        sirens_list = case_data.get("sirens", [])
        if sirens_list:
            # Convert to the format expected by importSirensFromCSV
            json_data = json.dumps(sirens_list)
            self._call_js_method("importSirensFromCSV", json_data)

        # Load combined contour if it exists in the case file
        combined_contours_data = case_data.get("combined_contours", [])
        if combined_contours_data:
            from ContourLogic import Contour
            # Restore the first (and only) combined contour. self.combined_contour
            # is always a ContourLogic.Contour in this app (that's what
            # CalculationJob.combined_contour actually is - see create_contour()
            # in CalculationJob._generate_contours) - not CombinedContourClass's
            # CombinedContour, which to_dict()/from_dict() here used to round-trip
            # through instead, a mismatch that broke saving entirely ('Contour'
            # object has no attribute 'to_dict') and would have broken loading
            # too (CombinedContour has no .file_path/.exists(), both used right
            # below and in _create_stored_layer).
            self.combined_contour = Contour.from_dict(combined_contours_data[0])
            print(f"Restored combined contour: {self.combined_contour.siren_name}")
        else:
            self.combined_contour = None

        # Restore stored/imported GIS layers. 'contour' layers reference a
        # file that must still exist on disk (cached_contours/GIS_out are
        # never cleaned up, but a case file moved to another machine or an
        # old case after a manual cleanup could still be missing one) -
        # skipped with a printed note rather than failing the whole load.
        # 'flat' layers carry their geometry inline, so they always restore.
        for layer_dict in case_data.get("gis_layers", []):
            try:
                layer = GISLayer.from_dict(layer_dict)
            except Exception as e:
                print(f"Skipping GIS layer - couldn't parse: {e}")
                continue

            if layer.geojson_path:
                if not os.path.exists(layer.geojson_path):
                    print(f"Skipping stored GIS layer '{layer.name}' - file no longer exists: {layer.geojson_path}")
                    continue
                with open(layer.geojson_path, 'r') as f:
                    geojson_str = f.read()
            else:
                geojson_str = gpd.GeoSeries([layer.geometry], crs='EPSG:4326').to_json()

            self._add_gis_layer(layer, geojson_str)

        QTimer.singleShot(5000, lambda: self._load_cached_contours_for_case(sirens_list, contour_mode))

    def _reset_parameters_to_defaults(self):

        """Resets all modeling parameters to their default values."""
        self.grid_spacing_input.setText("100")
        self.grid_height_input.setText("1.4")
        self.calc_distance_input.setValue(5000)
        self.feature_size_standard_checkbox.setChecked(True)
        self._update_standard_feature_size()
        self.temperature_input.setText("20")
        self.humidity_input.setText("50")
        self.pressure_input.setText("101.325")
        self.C0_input.setText("3")
        self.model_combo.setCurrentIndex(0)
        self.foliage_enabled_checkbox.setChecked(False)
        self.foliage_threshold_slider.setValue(70)
        self.foliage_method_combo.setCurrentIndex(0)
        self.foliage_normal_threshold_slider.setValue(80)
        self.foliage_dense_threshold_slider.setValue(90)
        self.wind_speed_input.setValue(0.0)
        self.wind_direction_input.setValue(0.0)
        self.dtdz_input.setValue(0.0)
        self.z0_input.setValue(0.1)
        self.cv2_input.setValue(0.12)
        self.ct2_input.setValue(0.008)
        self.active_impedance_preset = 'recommended'

    def _send_siren_types_to_js(self, ok):
    #Sends the loaded siren types to JavaScript after the page loads.
        if ok and self.SIREN_TYPES:
            # Convert the list to JSON and send to JavaScript
            siren_types_json = json.dumps(self.SIREN_TYPES)
            self._call_js_method('setSirenTypes', siren_types_json)

    def _load_cached_contours_for_case(self, sirens_list, contour_mode):
        """
        Attempts to load cached contours after opening a case.
        Uses the contour_file_path stored in the case file.
        
        Args:
            sirens_list: List of siren dictionaries from the case file (includes contour_file_path)
            contour_mode: The contour mode ('individual', 'combined_max', or 'combined_sum')
        """
        if not sirens_list:
            return
        
        # Ensure cached_contours directory exists
        os.makedirs('cached_contours', exist_ok=True)
        
        contours_loaded = 0
        
        if contour_mode in ['combined_max', 'combined_sum']:
            # Check for combined contour
            combined_path = self.combined_contour.file_path
            if os.path.exists(combined_path):
                print(f"Found cached combined contour: {combined_path}")
                self._load_and_send_contours_to_map(combined_path, None)
                contours_loaded = 1
                self.update_status(f"Loaded cached combined contour")
            else:
                print(f"No cached combined contour found")
        else:
            # Check for individual contours using stored paths
            for i, siren_dict in enumerate(sirens_list):
                siren = self.siren_objects[i]  # Get corresponding siren object
                
                # Get the stored contour path from the case file
                stored_path = siren_dict.get('contour_file_path')
                
                if stored_path and os.path.exists(stored_path):
                    print(f"Found cached contour for {siren.name}: {stored_path}")
                    siren.contour_file_path = stored_path
                    self._load_and_send_contours_to_map(stored_path, siren)
                    contours_loaded += 1
                else:
                    if stored_path:
                        print(f"Cached contour not found for {siren.name}: {stored_path}")
                    else:
                        print(f"No contour path stored for {siren.name}")
        
        if contours_loaded > 0:
            self.update_status(f"Loaded {contours_loaded} cached contour(s)")
        else:
            self.update_status("No cached contours found - run calculation to generate")

    def _update_fema_button_state(self):
        """Enables or disables the FEMA compliance button based on conditions."""
        # Check if FEMA button exists (might not be implemented yet)
        if not hasattr(self, 'fema_calc_button'):
            return  # FEMA UI not implemented yet, just skip
        
        # Button is enabled only if both conditions are met:
        # 1. EPZ boundary is loaded
        # 2. Combined contour is displayed
        should_enable = (
            hasattr(self, 'epz_boundary_loaded') and self.epz_boundary_loaded and
            hasattr(self, 'combined_contour_displayed') and self.combined_contour_displayed
        )
        self.fema_calc_button.setEnabled(should_enable)