"""
Configuration Constants for Acoustic Analysis Application
==========================================================

This module contains all magic numbers, default values, and configuration
constants used throughout the application. Centralizing these values makes
the code more maintainable and easier to modify.
"""

# =============================================================================
# UNIT CONVERSIONS
# =============================================================================
FEET_TO_METERS = 0.3048
METERS_TO_FEET = 3.28084
REF_DIST_FEET = 100  # Reference distance in feet
REF_DIST_METERS = REF_DIST_FEET * FEET_TO_METERS  # ~30.48m


# =============================================================================
# STUDY AREA / CALCULATION BOUNDS
# =============================================================================
STUDY_AREA_PADDING_METERS = 10000  # Buffer around sirens for study area
EPZ_BUFFER_DEGREES = 0.05  # ~5km buffer for census data queries


# =============================================================================
# DEFAULT CALCULATION PARAMETERS
# =============================================================================
DEFAULT_GRID_SPACING_M = 100  # meters
DEFAULT_CALC_DISTANCE_M = 3000  # meters
DEFAULT_GRID_HEIGHT_M = 1.4  # meters (receiver height)
DEFAULT_TEMPERATURE_C = 20  # degrees Celsius
DEFAULT_RELATIVE_HUMIDITY_PCT = 50  # percent
DEFAULT_ATM_PRESSURE_KPA = 101.325  # kilopascals
DEFAULT_METEOROLOGICAL_FACTOR = 3  # ISO 9613-2 C0 factor
DEFAULT_SMALLEST_FEATURE_ACRES = 0.5  # Minimum contour size


# =============================================================================
# PARAMETER RANGES / LIMITS
# =============================================================================
# Grid spacing
MIN_GRID_SPACING_M = 10
MAX_GRID_SPACING_M = 500
GRID_SPACING_STEP = 5

# Calculation distance
MIN_CALC_DISTANCE_M = 500
MAX_CALC_DISTANCE_M = 8000
CALC_DISTANCE_STEP = 100

# Grid height (receiver height)
MIN_GRID_HEIGHT_M = 0.5
MAX_GRID_HEIGHT_M = 50.0
GRID_HEIGHT_STEP = 0.1

# Temperature
MIN_TEMPERATURE_C = -20
MAX_TEMPERATURE_C = 40
TEMPERATURE_STEP = 1

# Relative humidity
MIN_HUMIDITY_PCT = 10
MAX_HUMIDITY_PCT = 100
HUMIDITY_STEP = 1

# Atmospheric pressure
MIN_PRESSURE_KPA = 90.0
MAX_PRESSURE_KPA = 110.0
PRESSURE_STEP = 0.1

# Meteorological factor
MIN_MET_FACTOR = 0
MAX_MET_FACTOR = 5
MET_FACTOR_STEP = 1

# Smallest feature size
MIN_FEATURE_ACRES = 0.1
MAX_FEATURE_ACRES = 10.0
FEATURE_STEP = 0.1


# =============================================================================
# FILE PATHS AND DIRECTORIES
# =============================================================================
CACHE_DIR = "cached_contours"
HELPER_DIR = "helper_files"
TIFF_DIR = "tiffFiles"
SIREN_TYPES_DIR = "siren_types"


# =============================================================================
# FEMA COMPLIANCE PARAMETERS
# =============================================================================
FEMA_LOW_DENSITY_THRESHOLD = 2000  # people per square mile
FEMA_LOW_DENSITY_REQUIREMENT_DBC = 60  # dBC
FEMA_HIGH_DENSITY_REQUIREMENT_DBC = 70  # dBC


# =============================================================================
# MAP CONFIGURATION
# =============================================================================
# Default map center (Asheville, NC)
DEFAULT_MAP_CENTER_LAT = 35.595
DEFAULT_MAP_CENTER_LNG = -82.551
DEFAULT_MAP_ZOOM = 12

# MapTiler API Key - free tier, get your own at https://cloud.maptiler.com/account/keys/
# (should be moved to an environment variable in production). Injected into
# map_logic.js by app.py's _load_html_content_from_file_system(), replacing
# the <<<MAPTILER_KEY_PLACEHOLDER>>> placeholder there.
MAPTILER_API_KEY = "IfI0f9jx0fawXYO7XYPj"

# Census Bureau API key - free, get your own at https://api.census.gov/data/key_signup.html
# Required as of 2026 for api.census.gov/data/* population queries (the Census
# Bureau added a hard key requirement - unkeyed requests now 302-redirect to an
# HTML "missing_key" page instead of returning JSON). Used by CensusFetcherAPI's
# block-population query only; the geocoding.geo.census.gov and
# tigerweb.geo.census.gov endpoints it also calls do not require a key.
CENSUS_API_KEY = "76172e8523a8471af01632086e2ca2aeb9c3010e"


# =============================================================================
# UI STYLING
# =============================================================================
# Window dimensions
DEFAULT_WINDOW_WIDTH = 1200
DEFAULT_WINDOW_HEIGHT = 800

# Dock widget dimensions
DEFAULT_DOCK_WIDTH = 300

# Status bar timeout (milliseconds)
STATUS_MESSAGE_TIMEOUT_MS = 5000


# =============================================================================
# ACOUSTIC ANALYSIS CONSTANTS
# =============================================================================
NUM_SAMPLES_ALONG_PATH = 100  # Number of samples for terrain/impedance


# =============================================================================
# FILE FILTERS
# =============================================================================
CASE_FILE_FILTER = "JSON Files (*.json);;All Files (*)"
CSV_FILE_FILTER = "CSV Files (*.csv);;All Files (*)"
GEOJSON_FILE_FILTER = "GeoJSON Files (*.geojson *.json);;All Files (*)"
SHAPEFILE_FILTER = "Shapefiles (*.shp);;GeoJSON Files (*.geojson *.json);;KML/KMZ Files (*.kml *.kmz);;All Files (*)"


# =============================================================================
# EXPORT DEFAULTS
# =============================================================================
DEFAULT_FEMA_EXPORT_NAME = "FEMA_Compliance_Export"
DEFAULT_CASE_NAME = "Untitled"


# =============================================================================
# CACHE/OPTIMIZATION SETTINGS
# =============================================================================
ENABLE_CONTOUR_CACHING = True  # Use cached contours when available
CACHE_VERSION = "v1"  # Increment when contour format changes
