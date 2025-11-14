"""
Smart CSV Importer for Siren Analysis Application
Allows flexible CSV import with column mapping dialog
"""

import pandas as pd
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QTableWidget, QTableWidgetItem, QMessageBox,
    QGroupBox, QFormLayout
)
from PyQt6.QtCore import Qt


class ColumnMappingDialog(QDialog):
    """
    Dialog for mapping CSV columns to siren data fields.
    Allows users to identify which columns contain lat, lng, name, height, and type.
    """
    
    def __init__(self, csv_columns, sample_data, available_siren_types, parent=None):
        """
        Args:
            csv_columns: List of column names from the CSV file
            sample_data: First few rows of data for preview (DataFrame)
            available_siren_types: List of available siren types
            parent: Parent widget
        """
        super().__init__(parent)
        self.csv_columns = csv_columns
        self.sample_data = sample_data
        self.available_siren_types = available_siren_types
        self.default_siren_type = available_siren_types[0] if available_siren_types else "Type A"
        
        self.mapping = {}  # Will store the final mapping
        
        self.setWindowTitle("Map CSV Columns to Siren Data")
        self.setMinimumWidth(700)
        self.setMinimumHeight(500)
        
        self.setup_ui()
        self.auto_detect_columns()
    
    def setup_ui(self):
        """Creates the dialog UI."""
        layout = QVBoxLayout(self)
        
        # Instructions
        instructions = QLabel(
            "Map the columns from your CSV file to the siren data fields.\n"
            "At minimum, Latitude and Longitude are required.\n"
            "Missing fields will use default values."
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        
        # Column mapping section
        mapping_group = QGroupBox("Column Mapping")
        mapping_layout = QFormLayout(mapping_group)
        
        # Create dropdowns for each field
        self.lat_combo = QComboBox()
        self.lng_combo = QComboBox()
        self.name_combo = QComboBox()
        self.height_combo = QComboBox()
        self.type_combo = QComboBox()
        
        # Add "None" option and all CSV columns to each dropdown
        for combo in [self.lat_combo, self.lng_combo, self.name_combo, 
                      self.height_combo, self.type_combo]:
            combo.addItem("-- None --")
            combo.addItems(self.csv_columns)
        
        # Add to layout with labels
        mapping_layout.addRow("Latitude (required) *:", self.lat_combo)
        mapping_layout.addRow("Longitude (required) *:", self.lng_combo)
        mapping_layout.addRow("Siren Name (optional):", self.name_combo)
        mapping_layout.addRow("Height in feet (optional):", self.height_combo)
        mapping_layout.addRow("Siren Type (optional):", self.type_combo)
        
        layout.addWidget(mapping_group)
        
        # Default values section
        defaults_group = QGroupBox("Default Values (for missing data)")
        defaults_layout = QFormLayout(defaults_group)
        
        self.default_height_label = QLabel("50 ft")
        self.default_type_label = QLabel(self.default_siren_type)
        self.default_name_label = QLabel("'Source 1', 'Source 2', etc.")
        
        defaults_layout.addRow("Default Height:", self.default_height_label)
        defaults_layout.addRow("Default Type:", self.default_type_label)
        defaults_layout.addRow("Default Names:", self.default_name_label)
        
        layout.addWidget(defaults_group)
        
        # Data preview section
        preview_group = QGroupBox("Data Preview (first 5 rows)")
        preview_layout = QVBoxLayout(preview_group)
        
        self.preview_table = QTableWidget()
        self.preview_table.setMaximumHeight(150)
        self.populate_preview_table()
        
        preview_layout.addWidget(self.preview_table)
        layout.addWidget(preview_group)
        
        # Buttons
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        button_layout.addWidget(self.cancel_btn)
        
        self.import_btn = QPushButton("Import Sirens")
        self.import_btn.clicked.connect(self.validate_and_accept)
        self.import_btn.setDefault(True)
        button_layout.addWidget(self.import_btn)
        
        layout.addLayout(button_layout)
    
    def populate_preview_table(self):
        """Populates the preview table with sample data."""
        if self.sample_data.empty:
            return
        
        # Show first 5 rows
        preview_df = self.sample_data.head(5)
        
        self.preview_table.setRowCount(len(preview_df))
        self.preview_table.setColumnCount(len(preview_df.columns))
        self.preview_table.setHorizontalHeaderLabels(preview_df.columns.tolist())
        
        for row_idx, (_, row) in enumerate(preview_df.iterrows()):
            for col_idx, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)  # Read-only
                self.preview_table.setItem(row_idx, col_idx, item)
        
        self.preview_table.resizeColumnsToContents()
    
    def auto_detect_columns(self):
        """
        Attempts to automatically detect which columns correspond to which fields
        based on common column name patterns.
        """
        # Convert column names to lowercase for case-insensitive matching
        columns_lower = [col.lower() for col in self.csv_columns]
        
        # Latitude detection
        lat_keywords = ['lat', 'latitude', 'y']
        for idx, col in enumerate(columns_lower):
            if any(keyword in col for keyword in lat_keywords):
                self.lat_combo.setCurrentIndex(idx + 1)  # +1 because of "None" option
                break
        
        # Longitude detection
        lng_keywords = ['lon', 'long', 'longitude', 'x']
        for idx, col in enumerate(columns_lower):
            if any(keyword in col for keyword in lng_keywords):
                self.lng_combo.setCurrentIndex(idx + 1)
                break
        
        # Name detection
        name_keywords = ['name', 'siren', 'id', 'label', 'site']
        for idx, col in enumerate(columns_lower):
            if any(keyword in col for keyword in name_keywords):
                self.name_combo.setCurrentIndex(idx + 1)
                break
        
        # Height detection
        height_keywords = ['height', 'elevation', 'alt', 'z']
        for idx, col in enumerate(columns_lower):
            if any(keyword in col for keyword in height_keywords):
                self.height_combo.setCurrentIndex(idx + 1)
                break
        
        # Type detection
        type_keywords = ['type', 'model', 'kind', 'class']
        for idx, col in enumerate(columns_lower):
            if any(keyword in col for keyword in type_keywords):
                self.type_combo.setCurrentIndex(idx + 1)
                break
    
    def get_selected_column(self, combo):
        """Returns the selected column name or None."""
        text = combo.currentText()
        return None if text == "-- None --" else text
    
    def validate_and_accept(self):
        """Validates the mapping and accepts if valid."""
        # Get selected columns
        lat_col = self.get_selected_column(self.lat_combo)
        lng_col = self.get_selected_column(self.lng_combo)
        
        # Validate required fields
        if not lat_col:
            QMessageBox.warning(
                self,
                "Missing Required Field",
                "Latitude column is required. Please select a column for Latitude."
            )
            return
        
        if not lng_col:
            QMessageBox.warning(
                self,
                "Missing Required Field",
                "Longitude column is required. Please select a column for Longitude."
            )
            return
        
        # Check for duplicate mappings
        selected = [c for c in [lat_col, lng_col, 
                                self.get_selected_column(self.name_combo),
                                self.get_selected_column(self.height_combo),
                                self.get_selected_column(self.type_combo)] if c]
        
        if len(selected) != len(set(selected)):
            QMessageBox.warning(
                self,
                "Duplicate Mapping",
                "You've mapped multiple fields to the same column. Each column can only be used once."
            )
            return
        
        # Store the mapping
        self.mapping = {
            'lat': lat_col,
            'lng': lng_col,
            'name': self.get_selected_column(self.name_combo),
            'height': self.get_selected_column(self.height_combo),
            'sirenType': self.get_selected_column(self.type_combo)
        }
        
        self.accept()
    
    def get_mapping(self):
        """Returns the column mapping dictionary."""
        return self.mapping


class SmartCSVImporter:
    """
    Smart CSV importer that handles flexible CSV formats with column mapping.
    """
    
    def __init__(self, parent_window):
        """
        Args:
            parent_window: The main application window (for accessing siren types)
        """
        self.parent = parent_window
        self.available_siren_types = parent_window.SIREN_TYPES
        self.default_siren_type = self.available_siren_types[0] if self.available_siren_types else "Type A"
    
    def check_for_missing_data(self, df, mapping):
        """
        Checks if any required fields are missing and returns info about defaults used.
        
        Returns:
            dict with 'has_missing', 'missing_names', 'missing_heights', 'missing_types'
        """
        missing_info = {
            'has_missing': False,
            'missing_names': False,
            'missing_heights': False,
            'missing_types': False
        }
        
        # Check for missing names
        if not mapping['name']:
            missing_info['has_missing'] = True
            missing_info['missing_names'] = True
        else:
            # Check if any cells in the name column are empty
            if df[mapping['name']].isna().any() or (df[mapping['name']] == '').any():
                missing_info['has_missing'] = True
                missing_info['missing_names'] = True
        
        # Check for missing heights
        if not mapping['height']:
            missing_info['has_missing'] = True
            missing_info['missing_heights'] = True
        else:
            # Check if any cells in the height column are empty
            if df[mapping['height']].isna().any():
                missing_info['has_missing'] = True
                missing_info['missing_heights'] = True
        
        # Check for missing types
        if not mapping['sirenType']:
            missing_info['has_missing'] = True
            missing_info['missing_types'] = True
        else:
            # Check if any cells in the type column are empty
            if df[mapping['sirenType']].isna().any() or (df[mapping['sirenType']] == '').any():
                missing_info['has_missing'] = True
                missing_info['missing_types'] = True
        
        return missing_info
    
    def show_missing_data_warning(self, missing_info):
        """Shows a warning dialog about missing data and defaults used."""
        message_parts = ["Some data is missing from your CSV file.\n\nDefault values will be used:"]
        
        if missing_info['missing_names']:
            message_parts.append("• Names: 'Source 1', 'Source 2', etc.")
        
        if missing_info['missing_heights']:
            message_parts.append("• Heights: 50 ft")
        
        if missing_info['missing_types']:
            message_parts.append(f"• Siren Types: {self.default_siren_type}")
        
        message_parts.append("\nPlease verify the imported sirens after import.")
        
        msg = QMessageBox(self.parent)
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setWindowTitle("Missing Data - Defaults Used")
        msg.setText("\n".join(message_parts))
        msg.setStandardButtons(QMessageBox.StandardButton.Ok)
        msg.exec()
    
    def import_csv_with_mapping(self, file_path):
        """
        Main import function that handles the entire smart import process.
        
        Args:
            file_path: Path to the CSV file
            
        Returns:
            List of siren dictionaries ready for import, or None if cancelled/failed
        """
        try:
            # Read the CSV file
            df = pd.read_csv(file_path)
            
            if df.empty:
                QMessageBox.warning(
                    self.parent,
                    "Empty File",
                    "The CSV file is empty or contains no data."
                )
                return None
            
            # Show the column mapping dialog
            dialog = ColumnMappingDialog(
                csv_columns=df.columns.tolist(),
                sample_data=df,
                available_siren_types=self.available_siren_types,
                parent=self.parent
            )
            
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None  # User cancelled
            
            # Get the mapping
            mapping = dialog.get_mapping()
            
            # Check for missing data
            missing_info = self.check_for_missing_data(df, mapping)
            
            # Show warning if there's missing data
            if missing_info['has_missing']:
                self.show_missing_data_warning(missing_info)
            
            # Process the data according to the mapping
            sirens_list = self.process_data(df, mapping)
            
            return sirens_list
            
        except Exception as e:
            QMessageBox.critical(
                self.parent,
                "Import Error",
                f"Failed to import CSV file:\n{str(e)}"
            )
            return None
    
    def process_data(self, df, mapping):
        """
        Processes the DataFrame according to the column mapping.
        
        Args:
            df: The pandas DataFrame
            mapping: Dictionary mapping field names to column names
            
        Returns:
            List of dictionaries with siren data
        """
        sirens_list = []
        
        for idx, row in df.iterrows():
            siren_dict = {}
            
            # Latitude (required)
            try:
                siren_dict['lat'] = float(row[mapping['lat']])
            except (ValueError, KeyError):
                continue  # Skip rows with invalid latitude
            
            # Longitude (required)
            try:
                siren_dict['lng'] = float(row[mapping['lng']])
            except (ValueError, KeyError):
                continue  # Skip rows with invalid longitude
            
            # Name (optional, default to Source N)
            if mapping['name']:
                siren_dict['name'] = str(row[mapping['name']])
            else:
                siren_dict['name'] = f"Source {idx + 1}"
            
            # Height (optional, default to 50 ft)
            if mapping['height']:
                try:
                    siren_dict['height'] = float(row[mapping['height']])
                except (ValueError, KeyError):
                    siren_dict['height'] = 50.0
            else:
                siren_dict['height'] = 50.0
            
            # Siren Type (optional, default to first available type)
            if mapping['sirenType']:
                siren_type = str(row[mapping['sirenType']])
                # Validate that it's an available type
                if siren_type in self.available_siren_types:
                    siren_dict['sirenType'] = siren_type
                else:
                    siren_dict['sirenType'] = self.default_siren_type
            else:
                siren_dict['sirenType'] = self.default_siren_type
            
            sirens_list.append(siren_dict)
        
        return sirens_list