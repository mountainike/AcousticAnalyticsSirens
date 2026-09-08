"""
ExportContoursDialog.py

QGIS-style export dialog: destination folder, output format, and a checklist
of layers to export. Knows nothing about Siren/Contour internals - callers
hand it a plain list of {'key': str, 'label': str} candidates and get back
the user's choices via get_values().

Author: Bruce (with Claude assistance)
"""

from typing import List, Dict, Tuple

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QWidget, QPushButton, QLabel,
    QLineEdit, QComboBox, QCheckBox, QDialogButtonBox, QScrollArea,
    QMessageBox, QFileDialog
)


class ExportContoursDialog(QDialog):
    """Lets the user pick a destination, format, and which layers to export."""

    FORMATS = [
        ("Shapefile (.shp)", "shp"),
        ("GeoJSON (.geojson)", "geojson"),
        ("KMZ (.kmz)", "kmz"),
    ]

    def __init__(self, parent=None, candidates: List[Dict[str, str]] = None):
        super().__init__(parent)
        self.setWindowTitle("Export Contours")
        self.setMinimumWidth(420)

        self._candidates = candidates or []
        self._checkboxes: List[Tuple[str, QCheckBox]] = []

        outer_layout = QVBoxLayout(self)

        # Destination row
        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel("Destination folder:"))
        self._dest_edit = QLineEdit()
        dest_row.addWidget(self._dest_edit)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._on_browse)
        dest_row.addWidget(browse_btn)
        outer_layout.addLayout(dest_row)

        # Format row
        format_row = QHBoxLayout()
        format_row.addWidget(QLabel("Format:"))
        self._format_combo = QComboBox()
        for display_name, _key in self.FORMATS:
            self._format_combo.addItem(display_name)
        format_row.addWidget(self._format_combo)
        format_row.addStretch()
        outer_layout.addLayout(format_row)

        # Layers checklist
        outer_layout.addWidget(QLabel("Layers to export:"))

        select_row = QHBoxLayout()
        select_all_btn = QPushButton("Select All")
        select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        select_row.addWidget(select_all_btn)
        select_none_btn = QPushButton("Select None")
        select_none_btn.clicked.connect(lambda: self._set_all_checked(False))
        select_row.addWidget(select_none_btn)
        select_row.addStretch()
        outer_layout.addLayout(select_row)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        rows_container = QWidget()
        rows_layout = QVBoxLayout(rows_container)
        for candidate in self._candidates:
            checkbox = QCheckBox(candidate['label'])
            checkbox.setChecked(True)
            rows_layout.addWidget(checkbox)
            self._checkboxes.append((candidate['key'], checkbox))
        rows_layout.addStretch()
        scroll_area.setWidget(rows_container)
        outer_layout.addWidget(scroll_area)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_ok_clicked)
        buttons.rejected.connect(self.reject)
        outer_layout.addWidget(buttons)

    def _set_all_checked(self, checked: bool):
        for _key, checkbox in self._checkboxes:
            checkbox.setChecked(checked)

    def _on_browse(self):
        chosen = QFileDialog.getExistingDirectory(self, "Select Export Folder", self._dest_edit.text())
        if chosen:
            self._dest_edit.setText(chosen)

    def _on_ok_clicked(self):
        if not self._dest_edit.text().strip():
            QMessageBox.warning(self, "No Destination", "Choose a destination folder.")
            return

        if not any(checkbox.isChecked() for _key, checkbox in self._checkboxes):
            QMessageBox.warning(self, "No Layers Selected", "Select at least one layer to export.")
            return

        self.accept()

    def get_values(self) -> Tuple[str, str, List[str]]:
        """Returns (destination_dir, format_key, selected_keys)."""
        destination_dir = self._dest_edit.text().strip()
        format_key = self.FORMATS[self._format_combo.currentIndex()][1]
        selected_keys = [key for key, checkbox in self._checkboxes if checkbox.isChecked()]
        return destination_dir, format_key, selected_keys
