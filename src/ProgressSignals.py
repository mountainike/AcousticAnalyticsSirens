"""
ProgressSignals.py

Qt signals for thread-safe communication between the calculation worker
and the progress dialog.
"""

from PyQt6.QtCore import QObject, pyqtSignal


class ProgressSignals(QObject):
    """
    Signals emitted by CalculationWorker to update the progress dialog.

    Signals:
        siren_started:      (siren_index: int, total_sirens: int, siren_name: str)
                            Emitted when a new siren begins calculation.

        point_progress:     (current: int, total: int)
                            Emitted periodically during receiver calculation so
                            the dialog can update its progress bar.

        calculation_complete: (success: bool, error_message: str)
                            Emitted when the job finishes (success or failure).
    """

    siren_started         = pyqtSignal(int, int, str)   # index, total, name
    point_progress        = pyqtSignal(int, int)         # current, total
    calculation_complete  = pyqtSignal(bool, str)        # success, message