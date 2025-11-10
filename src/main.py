import sys
import os
from PyQt6.QtWidgets import QApplication
from app import SirenAnalysisApp # Import the main application window

# Set environment variable for path handling in WebEngineView
# This is often needed to resolve local files correctly in the embedded browser
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = '--disable-web-security'


if __name__ == '__main__':
    # Ensure application handles high DPI scaling well
    # QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    # QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)

    app = QApplication(sys.argv)
    
    # Create the main window instance
    window = SirenAnalysisApp()
    window.show()
    
    # Start the PyQt event loop
    sys.exit(app.exec())