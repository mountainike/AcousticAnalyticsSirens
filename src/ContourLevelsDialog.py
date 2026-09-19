"""
ContourLevelsDialog.py

Dialog for editing the (dB level, color) pairs used to generate and display
acoustic contours. Replaces the old hardcoded fixed-interval level list with
a user-editable one - any number of arbitrary levels, including just one.

Author: Bruce (with Claude assistance)
"""

from typing import List, Optional, Tuple

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QWidget, QPushButton, QLabel,
    QDoubleSpinBox, QDialogButtonBox, QScrollArea, QMessageBox, QColorDialog,
    QComboBox
)
from PyQt6.QtGui import QColor
from PyQt6.QtCore import Qt

import ContourColorScale


class ContourLevelsDialog(QDialog):
    """Lets the user add/remove (dB level, color) rows for contour generation."""

    def __init__(self, parent=None, levels_colors: Optional[List[Tuple[float, str]]] = None):
        super().__init__(parent)
        self.setWindowTitle("Contour Levels")
        self.setMinimumWidth(320)

        self.rows: List[dict] = []

        outer_layout = QVBoxLayout(self)

        outer_layout.addWidget(QLabel("Contour levels and their display colors:"))

        # Scrollable row list - the number of levels is user-controlled and
        # unbounded, so this shouldn't force the dialog to grow indefinitely.
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        self._rows_container = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_container)
        self._rows_layout.addStretch()
        scroll_area.setWidget(self._rows_container)
        outer_layout.addWidget(scroll_area)

        initial = levels_colors if levels_colors else list(ContourColorScale.TRAFFIC_LIGHT)
        for level, color in sorted(initial, key=lambda pair: pair[0]):
            self._add_row(level, color)

        add_button = QPushButton("+ Add Level")
        add_button.clicked.connect(self._on_add_level)
        outer_layout.addWidget(add_button)

        # Palette picker - bulk-reassigns every row's color at once via
        # ContourColorScale.colors_for_levels(); per-row manual override
        # (the swatch button below) still works afterward.
        palette_row = QHBoxLayout()
        palette_row.addWidget(QLabel("Color Palette:"))
        self.palette_combo = QComboBox()
        self.palette_combo.addItems(list(ContourColorScale.PALETTES.keys()))
        palette_row.addWidget(self.palette_combo, 1)
        outer_layout.addLayout(palette_row)

        apply_palette_button = QPushButton("Apply Palette to All")
        apply_palette_button.clicked.connect(self._on_apply_palette)
        outer_layout.addWidget(apply_palette_button)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_ok_clicked)
        buttons.rejected.connect(self.reject)
        outer_layout.addWidget(buttons)

    # ------------------------------------------------------------------
    # Row management
    # ------------------------------------------------------------------

    def _add_row(self, level: float, color: str):
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)

        spin = QDoubleSpinBox()
        spin.setRange(-50.0, 300.0)
        spin.setDecimals(1)
        spin.setSuffix(" dB")
        spin.setValue(level)
        row_layout.addWidget(spin)

        color_btn = QPushButton()
        color_btn.setFixedSize(36, 24)
        row_layout.addWidget(color_btn)

        remove_btn = QPushButton("−")  # minus sign
        remove_btn.setFixedWidth(28)
        row_layout.addWidget(remove_btn)

        row = {'widget': row_widget, 'spin': spin, 'color': color, 'color_btn': color_btn}
        self._set_row_color(row, color)

        color_btn.clicked.connect(lambda checked, r=row: self._pick_color(r))
        remove_btn.clicked.connect(lambda checked, r=row: self._remove_row(r))

        # Insert before the trailing stretch.
        self._rows_layout.insertWidget(self._rows_layout.count() - 1, row_widget)
        self.rows.append(row)

    def _set_row_color(self, row: dict, color: str):
        row['color'] = color
        row['color_btn'].setStyleSheet(f"background-color: {color}; border: 1px solid #333;")

    def _pick_color(self, row: dict):
        initial = QColor(row['color'])
        chosen = QColorDialog.getColor(initial, self, "Choose Contour Color")
        if chosen.isValid():
            self._set_row_color(row, chosen.name().upper())

    def _remove_row(self, row: dict):
        row['widget'].setParent(None)
        row['widget'].deleteLater()
        self.rows.remove(row)

    def _on_add_level(self):
        if self.rows:
            new_level = max(row['spin'].value() for row in self.rows) + 10.0
        else:
            new_level = 70.0
        # Use the currently-selected palette for the new row's default
        # color, not always Traffic Light, so a new level added after
        # applying e.g. Viridis doesn't stick out with a mismatched color.
        # Recomputed across all levels (existing + new) so it matches
        # exactly what "Apply Palette to All" would produce for this same
        # level set - colors_for_levels handles both palette shapes
        # (anchor-list or named matplotlib colormap) uniformly.
        all_levels = [row['spin'].value() for row in self.rows] + [new_level]
        palette_name = self.palette_combo.currentText()
        colors_by_level = dict(ContourColorScale.colors_for_levels(all_levels, palette_name=palette_name))
        default_color = colors_by_level[new_level]
        self._add_row(new_level, default_color)

    def _on_apply_palette(self):
        """Bulk-reassigns every current row's color from the selected palette."""
        if not self.rows:
            return
        levels = [row['spin'].value() for row in self.rows]
        palette_name = self.palette_combo.currentText()
        level_color_pairs = ContourColorScale.colors_for_levels(levels, palette_name=palette_name)
        colors_by_level = dict(level_color_pairs)
        for row in self.rows:
            self._set_row_color(row, colors_by_level[row['spin'].value()])

    # ------------------------------------------------------------------
    # Validation / result
    # ------------------------------------------------------------------

    def _on_ok_clicked(self):
        if not self.rows:
            QMessageBox.warning(self, "No Levels", "Add at least one contour level.")
            return

        levels = [row['spin'].value() for row in self.rows]
        if len(set(levels)) != len(levels):
            QMessageBox.warning(self, "Duplicate Levels", "Contour levels must be unique.")
            return

        self.accept()

    def get_values(self) -> List[Tuple[float, str]]:
        """Returns the (level, color) pairs, sorted ascending by level."""
        pairs = [(row['spin'].value(), row['color']) for row in self.rows]
        return sorted(pairs, key=lambda pair: pair[0])
