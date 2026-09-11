"""
ImpedancePresetDialog.py

Dialog for editing the NLCD land-cover -> ISO9613 G / Nord2000 flow
resistivity translation table, and for saving/loading it as named presets
(see helper_files/impedance_presets/). Reachable from the "Data Sources"
menu ("Ground Impedance...").

Preset files are plain CSV, the same shape as
helper_files/NLCD_Impedance_Combined.csv itself (NLCD Classification,
G (ISO9613), Flow Resistivity (Rayls, Nord2000), Description), so no new
parsing code is needed elsewhere - StudyArea_class.py's
_load_nlcd_impedance_map() already reads this shape.

Author: Bruce (with Claude assistance)
"""

import csv
import os
from typing import Optional

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QTableWidget, QTableWidgetItem, QDialogButtonBox, QMessageBox,
    QInputDialog, QHeaderView
)
from PyQt6.QtCore import Qt

FIELDNAMES = ['NLCD Classification', 'G (ISO9613)', 'Flow Resistivity (Rayls, Nord2000)', 'Description']
COL_CODE, COL_DESC, COL_G, COL_RAYLS = range(4)


class ImpedancePresetDialog(QDialog):
    """Lets the user pick, edit, and save/load named ground-impedance presets."""

    def __init__(self, parent=None, presets_dir: str = None, active_preset_name: str = 'recommended'):
        super().__init__(parent)
        self.setWindowTitle("Ground Impedance")
        self.setMinimumSize(720, 480)

        self.presets_dir = presets_dir
        os.makedirs(self.presets_dir, exist_ok=True)

        self._dirty = False
        self._loading = False  # suppresses itemChanged/dirty tracking while we populate the table
        self._active_preset_name = active_preset_name

        outer_layout = QVBoxLayout(self)

        # Preset selector row
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset:"))
        self._preset_combo = QComboBox()
        self._preset_combo.currentTextChanged.connect(self._on_preset_selected)
        preset_row.addWidget(self._preset_combo, stretch=1)

        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self._on_save)
        preset_row.addWidget(save_btn)

        save_as_btn = QPushButton("Save As...")
        save_as_btn.clicked.connect(self._on_save_as)
        preset_row.addWidget(save_as_btn)

        delete_btn = QPushButton("Delete Preset")
        delete_btn.clicked.connect(self._on_delete_preset)
        preset_row.addWidget(delete_btn)

        outer_layout.addLayout(preset_row)

        # Table
        self._table = QTableWidget()
        self._table.setColumnCount(4)
        self._table.setHorizontalHeaderLabels(["NLCD Code", "Description", "G (ISO9613)", "Flow Resistivity (Rayls)"])
        self._table.horizontalHeader().setSectionResizeMode(COL_DESC, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(COL_CODE, QHeaderView.ResizeMode.ResizeToContents)
        self._table.verticalHeader().setVisible(False)
        self._table.itemChanged.connect(self._on_item_changed)
        outer_layout.addWidget(self._table)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_ok_clicked)
        buttons.rejected.connect(self.reject)
        outer_layout.addWidget(buttons)

        self._refresh_preset_list(select=active_preset_name)

    # ------------------------------------------------------------------
    # Preset list / load / save
    # ------------------------------------------------------------------

    def _available_presets(self):
        """Preset names (without .csv) found in presets_dir, sorted."""
        if not os.path.isdir(self.presets_dir):
            return []
        return sorted(
            os.path.splitext(f)[0] for f in os.listdir(self.presets_dir)
            if f.lower().endswith('.csv')
        )

    def _refresh_preset_list(self, select: str):
        self._preset_combo.blockSignals(True)
        self._preset_combo.clear()
        self._preset_combo.addItems(self._available_presets())
        self._preset_combo.blockSignals(False)

        index = self._preset_combo.findText(select)
        if index < 0 and self._preset_combo.count() > 0:
            index = 0
        if index >= 0:
            self._preset_combo.setCurrentIndex(index)
            self._load_preset(self._preset_combo.itemText(index))

    def _preset_path(self, name: str) -> str:
        return os.path.join(self.presets_dir, f"{name}.csv")

    def _load_preset(self, name: str):
        path = self._preset_path(name)
        try:
            with open(path, encoding='utf-8-sig', newline='') as f:
                rows = list(csv.DictReader(f))
        except OSError as e:
            QMessageBox.critical(self, "Load Error", f"Could not load preset '{name}':\n{e}")
            return

        self._loading = True
        self._table.setRowCount(len(rows))
        for row_idx, row in enumerate(rows):
            code_item = QTableWidgetItem(row.get('NLCD Classification', ''))
            code_item.setFlags(code_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            desc_item = QTableWidgetItem(row.get('Description', ''))
            desc_item.setFlags(desc_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            g_item = QTableWidgetItem(row.get('G (ISO9613)', ''))
            rayls_item = QTableWidgetItem(row.get('Flow Resistivity (Rayls, Nord2000)', ''))

            self._table.setItem(row_idx, COL_CODE, code_item)
            self._table.setItem(row_idx, COL_DESC, desc_item)
            self._table.setItem(row_idx, COL_G, g_item)
            self._table.setItem(row_idx, COL_RAYLS, rayls_item)
        self._loading = False

        self._active_preset_name = name
        self._dirty = False

    def _table_to_rows(self):
        rows = []
        for row_idx in range(self._table.rowCount()):
            rows.append({
                'NLCD Classification': self._table.item(row_idx, COL_CODE).text(),
                'G (ISO9613)': self._table.item(row_idx, COL_G).text(),
                'Flow Resistivity (Rayls, Nord2000)': self._table.item(row_idx, COL_RAYLS).text(),
                'Description': self._table.item(row_idx, COL_DESC).text(),
            })
        return rows

    def _validate_table(self) -> Optional[str]:
        """Returns an error message if the table has invalid values, else None."""
        for row_idx in range(self._table.rowCount()):
            code = self._table.item(row_idx, COL_CODE).text()
            try:
                float(self._table.item(row_idx, COL_G).text())
            except ValueError:
                return f"Row {row_idx + 1} (NLCD {code}): G (ISO9613) must be a number."
            try:
                rayls = float(self._table.item(row_idx, COL_RAYLS).text())
            except ValueError:
                return f"Row {row_idx + 1} (NLCD {code}): Flow Resistivity must be a number."
            if rayls <= 0:
                return f"Row {row_idx + 1} (NLCD {code}): Flow Resistivity must be positive."
        return None

    def _write_preset(self, name: str):
        with open(self._preset_path(name), 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()
            writer.writerows(self._table_to_rows())

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    def _on_item_changed(self, item):
        if not self._loading:
            self._dirty = True

    def _on_preset_selected(self, name: str):
        if not name:
            return
        if self._dirty and not self._confirm_discard():
            # Revert the combo box selection back to the still-active preset.
            self._preset_combo.blockSignals(True)
            self._preset_combo.setCurrentText(self._active_preset_name)
            self._preset_combo.blockSignals(False)
            return
        self._load_preset(name)

    def _confirm_discard(self) -> bool:
        reply = QMessageBox.question(
            self, "Unsaved Changes",
            f"'{self._active_preset_name}' has unsaved changes. Discard them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        return reply == QMessageBox.StandardButton.Yes

    def _on_save(self):
        error = self._validate_table()
        if error:
            QMessageBox.warning(self, "Invalid Value", error)
            return
        self._write_preset(self._active_preset_name)
        self._dirty = False
        QMessageBox.information(self, "Saved", f"Saved '{self._active_preset_name}'.")

    def _on_save_as(self):
        error = self._validate_table()
        if error:
            QMessageBox.warning(self, "Invalid Value", error)
            return
        name, ok = QInputDialog.getText(self, "Save Preset As", "Preset name:")
        name = name.strip()
        if not ok or not name:
            return
        if os.path.exists(self._preset_path(name)):
            reply = QMessageBox.question(
                self, "Overwrite?", f"A preset named '{name}' already exists. Overwrite it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self._active_preset_name = name
        self._write_preset(name)
        self._dirty = False
        self._refresh_preset_list(select=name)

    def _on_delete_preset(self):
        name = self._active_preset_name
        if self._preset_combo.count() <= 1:
            QMessageBox.warning(self, "Can't Delete", "At least one preset must remain.")
            return
        reply = QMessageBox.question(
            self, "Delete Preset", f"Permanently delete preset '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            os.remove(self._preset_path(name))
        except OSError as e:
            QMessageBox.critical(self, "Delete Error", f"Could not delete '{name}':\n{e}")
            return
        self._dirty = False
        self._refresh_preset_list(select=self._available_presets()[0])

    def _on_ok_clicked(self):
        if self._dirty:
            reply = QMessageBox.question(
                self, "Unsaved Changes",
                f"'{self._active_preset_name}' has unsaved changes. Save before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Save
            )
            if reply == QMessageBox.StandardButton.Cancel:
                return
            if reply == QMessageBox.StandardButton.Save:
                error = self._validate_table()
                if error:
                    QMessageBox.warning(self, "Invalid Value", error)
                    return
                self._write_preset(self._active_preset_name)
        self.accept()

    # ------------------------------------------------------------------
    # Result
    # ------------------------------------------------------------------

    def get_active_preset_name(self) -> str:
        """The preset that should be used for future calculations."""
        return self._active_preset_name
