import json
from PyQt6.QtCore import QObject, pyqtSlot, pyqtSignal

# --- PyQt/JavaScript Communication Bridge ---
# This class acts as the Python side of the communication bridge.
class WebChannelBridge(QObject):
    # Signals (Python -> JavaScript): Python uses these to send commands/data to the map.
    # sirenListUpdated/statusUpdated used to be declared here too, but each
    # was immediately shadowed by an identically-named @pyqtSlot method
    # below (JS -> Python is the direction those two actually use) - the
    # signal declarations were dead code (nothing ever called .emit() on
    # them) and a landmine for anyone who later tried to, since a slot
    # doesn't need a same-named signal to work. Removed; see git history
    # if a genuine Python -> JS push under a new name is ever needed.
    contextMenuRequested = pyqtSignal(str, float, float, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.main_window = parent

    @pyqtSlot(str)
    def sirenPropertiesReceived(self, siren_json):
        """Receives request from JS to show properties and forwards to the main window."""
        self.main_window._show_siren_properties_dialog(siren_json)

    @pyqtSlot(str)
    def statusUpdated(self, message):
        """Receives status messages from JavaScript."""
        self.main_window.update_status(message)

    @pyqtSlot(float, float, str)
    def requestLevelAtPoint(self, lat, lng, active_siren_id):
        """Called (throttled in JS) as the mouse moves over the map, to look up the last calculation's dBA/dBC at that point for the given active siren."""
        self.main_window._get_level_at_point(lat, lng, active_siren_id)

    @pyqtSlot()
    def mapReady(self):
        """Called by JavaScript when the map and bridge are fully loaded."""
        self.main_window.update_status("Map initialized. Right-click to add a siren.")
       # self.main_window.clear_btn.setEnabled(True)

    @pyqtSlot(str, float, float, str, float, float)
    def showContextMenu(self, json_menu_items, lat, lng, marker_id, screen_x, screen_y):
        """Receives context menu request and shows custom Python context menu."""
        menu_items = json.loads(json_menu_items)
        self.main_window.show_context_menu(menu_items, lat, lng, marker_id, screen_x, screen_y)
    
    @pyqtSlot(str)
    def sirenRemoved(self, siren_id):
        """Called when a siren is removed in JavaScript."""
        self.main_window.update_status(f"Siren ID {siren_id} removed.")
        
    @pyqtSlot(float, float)
    def sirenMoveCompleted(self, lat, lng):
        """Called when a siren has finished being dragged on the map."""
        self.main_window.update_status(f"Siren moved to {lat:.4f}, {lng:.4f}")
        
    @pyqtSlot(str, float, float)
    def markerMoved(self, siren_id, lat, lng):
        """Called constantly while a marker is being dragged."""
        self.main_window.update_status(f"Siren ID {siren_id} dragged to: {lat:.4f}, {lng:.4f}")

    @pyqtSlot(str)
    def sirenListUpdated(self, json_siren_list):
        """Called by JavaScript whenever the full list of siren properties is updated."""
        self.main_window.sync_siren_list(json_siren_list)

    # --- Analysis points (mirrors the siren slots above) ---

    @pyqtSlot(str)
    def analysisPointPropertiesReceived(self, point_json):
        """Receives request from JS to show/edit an analysis point's properties."""
        self.main_window._show_analysis_point_properties_dialog(point_json)

    @pyqtSlot(str)
    def analysisPointRemoved(self, point_id):
        """Called when an analysis point is removed in JavaScript."""
        self.main_window.update_status(f"Analysis point ID {point_id} removed.")

    @pyqtSlot(str)
    def analysisPointActivated(self, point_id):
        """Called when an analysis point marker is left-clicked on the map - selects the matching row in the Analysis Points list."""
        self.main_window._select_analysis_point_row(point_id)

    @pyqtSlot(str)
    def analysisPointListUpdated(self, json_point_list):
        """Called by JavaScript whenever the full list of analysis points is updated."""
        self.main_window.sync_analysis_point_list(json_point_list)

    @pyqtSlot()
    def _clear_contours(self):
        """Called when user confirms removal of all contours"""
        print("All contours cleared by user")        