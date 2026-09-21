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
from ProgressSignals import ProgressSignals
from CalculationJob import CalculationJob, CalculationCancelledException


class CalculationWorker(QThread):
    """Worker thread for running calculations without blocking the GUI."""

    def __init__(self, siren_list, parameters, progress_signals, user_locations=None):
        super().__init__()
        self.siren_list = siren_list
        self.parameters = parameters
        self.progress_signals = progress_signals
        self.user_locations = user_locations
        self._is_cancelled = False

        # Result storage
        self.combined_contour = None
        self.fema_contour = None
        self.study_area = None
        self.metadata_file = None
        self.receivers = None
        self.receivers_by_siren = None

    def run(self):
        """Execute the calculation in a separate thread."""
        try:
            job = CalculationJob(self.siren_list, self.parameters)
            job.execute(
                user_locations=self.user_locations,
                cancel_check=self.is_cancelled,
                siren_callback=self.progress_signals.siren_started.emit,
                point_callback=self.progress_signals.point_progress.emit,
            )

            # Collect results
            self.study_area = job.study_area
            self.combined_contour = job.combined_contour
            self.fema_contour = job.fema_contour
            self.metadata_file = job.metadata_file
            self.receivers = job.receivers
            # Only set by _execute_individual() - empty for combined/none modes.
            self.receivers_by_siren = getattr(job, 'receivers_by_siren', {})

            self.progress_signals.calculation_complete.emit(True, "")

        except CalculationCancelledException:
            self.progress_signals.calculation_complete.emit(
                False, "Calculation cancelled by user"
            )

        except Exception as e:
            import traceback
            traceback.print_exc()
            self.progress_signals.calculation_complete.emit(False, f"Error: {e}")

    def is_cancelled(self):
        """Return True if the user has requested cancellation."""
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

    def __init__(self, siren_list, parameters, parent=None, user_locations=None):
        super().__init__(parent)

        self.siren_list = siren_list
        self.parameters = parameters
        self.calculation_successful = False

        # Result storage
        self.combined_contour = None
        self.fema_contour = None
        self.study_area = None
        self.metadata_file = None
        self.receivers = None
        self.receivers_by_siren = None

        self.setWindowTitle("Calculating Siren Contours")
        self.setModal(True)
        self.setMinimumWidth(420)

        # Prevent closing with X button during calculation
        self.setWindowFlags(
            Qt.WindowType.Dialog |
            Qt.WindowType.CustomizeWindowHint |
            Qt.WindowType.WindowTitleHint
        )

        self._init_ui()

        # Worker and signals
        self.progress_signals = ProgressSignals()
        self.worker = CalculationWorker(siren_list, parameters, self.progress_signals, user_locations)

        # Connect signals → slots
        self.progress_signals.siren_started.connect(self._on_siren_started)
        self.progress_signals.point_progress.connect(self._on_point_progress)
        self.progress_signals.calculation_complete.connect(self._on_calculation_complete)

        # Start calculation automatically
        self.worker.start()

    # -------------------------------------------------------------------------
    # UI
    # -------------------------------------------------------------------------

    def _init_ui(self):
        """Initialize the user interface components."""
        layout = QVBoxLayout()
        layout.setSpacing(15)

        # Siren-level label  ("Calculating siren 2 of 5: North Tower")
        self.siren_label = QLabel("Initializing calculation...")
        font = QFont()
        font.setPointSize(10)
        font.setBold(True)
        self.siren_label.setFont(font)
        self.siren_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.siren_label)

        # Point-level progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p% (%v of %m points)")
        layout.addWidget(self.progress_bar)

        # Optional status line
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setStyleSheet("color: #666;")
        layout.addWidget(self.status_label)

        # Buttons
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setMinimumWidth(100)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        button_layout.addWidget(self.cancel_button)
        button_layout.addStretch()
        layout.addLayout(button_layout)

        self.setLayout(layout)

    # -------------------------------------------------------------------------
    # Slots
    # -------------------------------------------------------------------------

    @pyqtSlot(int, int, str)
    def _on_siren_started(self, index: int, total: int, name: str):
        """Update the siren label when a new siren begins."""
        self.siren_label.setText(f"Calculating siren {index} of {total}: {name}")
        # Reset progress bar for the new siren
        self.progress_bar.setValue(0)
        self.status_label.setText("")

    @pyqtSlot(int, int)
    def _on_point_progress(self, current: int, total: int):
        """Update the progress bar as receivers are processed."""
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)

    @pyqtSlot(bool, str)
    def _on_calculation_complete(self, success: bool, error_message: str):
        """Handle calculation completion or failure."""
        self.calculation_successful = success

        # Wait for thread to finish cleanly
        self.worker.wait()

        # Capture results
        self.combined_contour = self.worker.combined_contour
        self.fema_contour = self.worker.fema_contour
        self.study_area = self.worker.study_area
        self.metadata_file = self.worker.metadata_file
        self.receivers = self.worker.receivers
        self.receivers_by_siren = self.worker.receivers_by_siren

        if success:
            self.siren_label.setText("Calculation complete!")
            self.progress_bar.setValue(self.progress_bar.maximum())
            self.status_label.setText("All sirens processed successfully")

            if self.metadata_file:
                print(f"📊 Metadata saved: {self.metadata_file}")

            QTimer.singleShot(500, self.accept)

        else:
            if "cancelled" in error_message.lower():
                self.siren_label.setText("Calculation cancelled")
                self.status_label.setText("No contours generated")
            else:
                self.siren_label.setText("Calculation failed")
                self.status_label.setText(error_message)

            self.cancel_button.setText("Close")
            self.cancel_button.setEnabled(True)
            self.cancel_button.disconnect()
            self.cancel_button.clicked.connect(self.accept)

    # -------------------------------------------------------------------------
    # Cancel / close
    # -------------------------------------------------------------------------

    def _on_cancel_clicked(self):
        """Handle the cancel button click."""
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("Cancelling...")
        self.status_label.setText("Cancelling calculation, please wait...")
        self.worker.cancel()

    def closeEvent(self, event):
        """Ensure the worker thread is properly terminated on close."""
        if self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait()
        event.accept()

    # -------------------------------------------------------------------------
    # Result
    # -------------------------------------------------------------------------

    def get_result(self):
        """
        Return the calculation result.

        Returns:
            tuple: (success, combined_contour, fema_contour, study_area, metadata_file, receivers, receivers_by_siren)
        """
        return (self.calculation_successful, self.combined_contour, self.fema_contour,
                self.study_area, self.metadata_file, self.receivers, self.receivers_by_siren)


# -----------------------------------------------------------------------------
# Convenience wrapper
# -----------------------------------------------------------------------------

def run_siren_calculation_with_progress(siren_list, parameters, parent_widget=None, user_locations=None):
    """
    Run a calculation with a progress dialog.

    Args:
        siren_list: List of Siren objects to analyze
        parameters: Dictionary of calculation parameters
        parent_widget: Parent Qt widget (optional)
        user_locations: Optional list of user-defined analysis point dicts:
            [{'lat':..., 'lon':..., 'z_agl':..., 'name':...}, ...] - see
            CalculationJob.execute()'s docstring for the exact shape.

    Returns:
        tuple: (success, combined_contour, fema_contour, study_area, metadata_file, receivers, receivers_by_siren)
        receivers_by_siren: dict of siren.id -> that siren's own grid+validation+
            user Receivers, only populated in Individual mode (empty dict
            otherwise) - see CalculationJob._execute_individual().
    """
    dialog = SirenProgressDialog(siren_list, parameters, parent_widget, user_locations)
    dialog.exec()
    return dialog.get_result()