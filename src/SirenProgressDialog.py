"""
Progress Dialog for Siren Acoustic Calculations

This module provides a thread-safe progress dialog that displays:
- Current siren being calculated (X of Y)
- Progress bar for analysis points within the current siren
- Cancel button for clean termination
"""

from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QLabel, 
                             QProgressBar, QPushButton, QHBoxLayout)
from PyQt6.QtCore import Qt, QThread, pyqtSlot, QTimer
from PyQt6.QtGui import QFont
from CalcSirenContours import CalcSirens, ProgressSignals


class CalculationWorker(QThread):
    """Worker thread for running calculations without blocking the GUI."""
    
    def __init__(self, siren_list, parameters, progress_signals):
        super().__init__()
        self.siren_list = siren_list
        self.parameters = parameters
        self.progress_signals = progress_signals
        self._is_cancelled = False
        self.combined_contour = None  # Store combined contour if generated
        self.study_area = None

    def run(self):
        """Execute the calculation in a separate thread."""
        self.combined_contour, self.study_area = CalcSirens(
            self.siren_list, 
            self.parameters, 
            self.progress_signals,
            cancel_flag=self.is_cancelled,
            generate_fema_overlay=False
        )
    
    def is_cancelled(self):
        """Check if the user has requested cancellation."""
        return self._is_cancelled
    
    def cancel(self):
        """Request cancellation of the calculation."""
        self._is_cancelled = True


class SirenProgressDialog(QDialog):
    """
    Progress dialog for siren acoustic calculations.
    
    Features:
    - Two-level progress tracking (siren level and point level)
    - Cancel button with clean exit
    - Thread-safe updates using Qt signals
    """
    
    def __init__(self, siren_list, parameters, parent=None):
        super().__init__(parent)
        
        self.siren_list = siren_list
        self.parameters = parameters
        self.calculation_successful = False
        self.combined_contour = None  # Store combined contour from worker
        self.study_area = None

        # Set up the dialog
        self.setWindowTitle("Calculating Siren Contours")
        self.setModal(True)
        self.setMinimumWidth(400)
        
        # Prevent closing with X button during calculation
        self.setWindowFlags(
            Qt.WindowType.Dialog | 
            Qt.WindowType.CustomizeWindowHint | 
            Qt.WindowType.WindowTitleHint
        )
        
        # Initialize UI
        self._init_ui()
        
        # Set up worker thread and signals
        self.progress_signals = ProgressSignals()
        self.worker = CalculationWorker(siren_list, parameters, self.progress_signals)
        
        # Connect signals
        self.progress_signals.progress_update.connect(self._update_progress)
        self.progress_signals.status_update.connect(self._update_status)
        self.progress_signals.calculation_complete.connect(self._on_calculation_complete)
        
        # Start calculation automatically
        self.worker.start()
    
    def _init_ui(self):
        """Initialize the user interface components."""
        layout = QVBoxLayout()
        layout.setSpacing(15)
        
        # Title label (Calculating siren X of Y)
        self.siren_label = QLabel("Initializing calculation...")
        font = QFont()
        font.setPointSize(10)
        font.setBold(True)
        self.siren_label.setFont(font)
        self.siren_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.siren_label)
        
        # Progress bar for analysis points
        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p% (%v of %m points)")
        layout.addWidget(self.progress_bar)
        
        # Status label (optional detailed status)
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setStyleSheet("color: #666;")
        layout.addWidget(self.status_label)
        
        # Button layout
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        
        # Cancel button
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setMinimumWidth(100)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        button_layout.addWidget(self.cancel_button)
        
        button_layout.addStretch()
        layout.addLayout(button_layout)
        
        self.setLayout(layout)
    
    @pyqtSlot(int, int, int, int)
    def _update_progress(self, current_siren, total_sirens, current_point, total_points):
        """
        Update the progress display.
        
        Args:
            current_siren: Current siren number (1-indexed)
            total_sirens: Total number of sirens
            current_point: Current analysis point (0-indexed)
            total_points: Total analysis points for current siren
        """
        # Update siren label
        self.siren_label.setText(f"Calculating siren {current_siren} of {total_sirens}")
        
        # Update progress bar
        if total_points > 0:
            self.progress_bar.setMaximum(total_points)
            self.progress_bar.setValue(current_point)
        else:
            self.progress_bar.setMaximum(100)
            self.progress_bar.setValue(0)
    
    @pyqtSlot(str)
    def _update_status(self, message):
        """
        Update the status label with detailed information.
        
        Args:
            message: Status message to display
        """
        self.status_label.setText(message)
    
    @pyqtSlot(bool, str)
    def _on_calculation_complete(self, success, error_message):
        """
        Handle calculation completion or failure.
        
        Args:
            success: True if calculation completed successfully
            error_message: Error message if success is False
        """
        self.calculation_successful = success
        
        # Wait for thread to finish
        self.worker.wait()
        
        # Capture combined contour and study area from worker (will be None for individual mode)
        self.combined_contour = self.worker.combined_contour
        self.study_area = self.worker.study_area

        if success:
            # Calculation completed successfully - auto-close the dialog
            self.siren_label.setText("Calculation complete!")
            self.progress_bar.setValue(self.progress_bar.maximum())
            self.status_label.setText("All sirens processed successfully")
            # Close automatically after a brief moment so user can see completion
            QTimer.singleShot(500, self.accept)  # Close after 0.5 seconds
        else:
            # Calculation was cancelled or failed - let user close manually
            if "cancelled" in error_message.lower():
                self.siren_label.setText("Calculation cancelled")
                self.status_label.setText("No contours generated")
            else:
                self.siren_label.setText("Calculation failed")
                self.status_label.setText(error_message)
            
            # Change cancel button to close and re-enable it
            self.cancel_button.setText("Close")
            self.cancel_button.setEnabled(True)
            self.cancel_button.disconnect()
            self.cancel_button.clicked.connect(self.accept)
    
    def _on_cancel_clicked(self):
        """Handle the cancel button click."""
        # Disable button to prevent multiple clicks
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("Cancelling...")
        
        # Update status
        self.status_label.setText("Cancelling calculation, please wait...")
        
        # Request cancellation
        self.worker.cancel()
    
    def closeEvent(self, event):
        """
        Handle dialog close event.
        Ensures the worker thread is properly terminated.
        """
        if self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait()
        event.accept()
    
    def get_result(self):
        """
        Get the result of the calculation.
        
        Returns:
            tuple: (success: bool, combined_contour: CombinedContour or None)
                - success: True if calculation completed successfully
                - combined_contour: CombinedContour object if combined mode, None for individual mode
        """
        return self.calculation_successful, self.combined_contour, self.study_area


# Example usage function
def run_siren_calculation_with_progress(siren_list, parameters, parent_widget=None):
    """
    Convenience function to run calculation with progress dialog.
    
    Args:
        siren_list: List of Siren objects to analyze
        parameters: Dictionary of calculation parameters
        parent_widget: Parent Qt widget (optional)
    
    Returns:
        tuple: (success: bool, combined_contour: CombinedContour or None, study_area)
    
    Example:
        ```python
        parameters = {
            'grid_spacing_m': 10,
            'calc_distance_m': 2000,
            'grid_height_m': 1.5,
            'temperature_c': 20,
            'relative_humidity_pct': 50,
            'atm_pressure_kpa': 101.325,
            'meteorlogical_factor': 0
        }
        
        success = run_siren_calculation_with_progress(my_siren_list, parameters, self)
        
        if success:
            # Update map with contours
            update_map_display()
        else:
            # Calculation was cancelled or failed
            clear_map_display()
        ```
    """
    dialog = SirenProgressDialog(siren_list, parameters, parent_widget)
    dialog.exec()  # Blocks until dialog is closed
    return dialog.get_result()