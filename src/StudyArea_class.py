"""
Simplified StudyArea_class.py using RasterManager

This version delegates all raster fetching/tiling logic to RasterManager,
keeping StudyArea focused on spatial operations and data access.
"""

import os
import numpy as np
from geopy.distance import geodesic
import rasterio
from rasterio.transform import rowcol
from scipy.spatial.distance import euclidean

# Import the new RasterManager
from RasterManager import RasterManager, preprocess_nlcd_impedance, preprocess_nlcd_band

# --- Global Configuration Constants ---
COORDINATE_PRECISION = 4
FILENAME_SEPARATOR = '__'
FILE_EXTENSION = '.tif'
ELV_BASE_NAME = 'AOI_DEM'
IMP_BASE_NAME = 'AOI_SURF'
TCC_BASE_NAME = 'AOI_TCC'
CHM_BASE_NAME = 'AOI_CHM'

# DEM Configuration
DEM_ASSET_ID = 'CGIAR/SRTM90_V4'
OUTPUT_RESOLUTION_METERS = 90  # Match native resolution

class StudyArea:
    """
    Manages the geographic boundaries, caching status, and data access 
    for a study area defined by a bounding box.
    
    Uses RasterManager for all GEE fetching and tiling operations.
    """
    
    def __init__(self, lower_left, upper_right, calcFoliage=False):
        """Initializes the StudyArea and loads all rasters into memory."""
        center_lat = (lower_left[1] + upper_right[1]) / 2
        center_lon = (lower_left[0] + upper_right[0]) / 2
        center = (center_lat, center_lon)

        self.localPath = self._get_platform_safe_path()
        self.bucket_name = "temp_tiff_storage"

        # Store coordinates
        self.lower_left = lower_left
        self.upper_right = upper_right
        self.center = center

        # Initialize RasterManager
        self.raster_manager = RasterManager(
            local_path=self.localPath,
            bucket_name=self.bucket_name,
            resolution_meters=OUTPUT_RESOLUTION_METERS
        )

        # Dictionary to store raster metadata and arrays
        self.rasters = {}
        
        # Initialize elevation raster
        self._init_raster('ELV', DEM_ASSET_ID, ELV_BASE_NAME)
        
        # Initialize impedance raster (requires preprocessing)
        impedance_map = self._load_nlcd_impedance_map()
        self._init_raster('IMP', 'NLCD_IMPEDANCE', IMP_BASE_NAME,
                         preprocessing=preprocess_nlcd_impedance(impedance_map))
        
        # Initialize foliage rasters if requested
        if calcFoliage:
            self._init_raster('TCC', 'NLCD_TCC', TCC_BASE_NAME,
                            preprocessing=preprocess_nlcd_band('percent_tree_cover'))
            self._init_raster('CHM', 'users/potapovpeter/GEDI_V27', CHM_BASE_NAME)

        print(f"\n--- Study Area Initialized ---")
        print(f"  > Lower Left: {lower_left}")
        print(f"  > Upper Right: {upper_right}")
        print(f"  > Loaded Rasters: {list(self.rasters.keys())}")
        
        # Calculate resolution (keep for compatibility)
        if 'ELV' in self.rasters:
            self._calculate_resolution(center)

    def _init_raster(self, raster_key, asset_id, base_name, preprocessing=None):
        """
        Initialize a single raster using RasterManager.
        
        Args:
            raster_key: Key for self.rasters dict (e.g., 'ELV', 'IMP')
            asset_id: GEE asset ID
            base_name: Base filename for caching
            preprocessing: Optional preprocessing function for RasterManager
        """
        # Create unique filename
        unique_filename = self._create_unique_filename(
            self.lower_left, self.upper_right, base_name
        )
        
        print(f"\n{raster_key}: Fetching {unique_filename}...")
        
        # Use RasterManager to fetch (with automatic tiling if needed)
        try:
            raster_path = self.raster_manager.fetch_raster(
                asset_id=asset_id,
                lower_left=self.lower_left,
                upper_right=self.upper_right,
                output_filename=unique_filename,
                preprocessing_func=preprocessing
            )
            
            # Load raster into memory
            print(f"   Loading {raster_key} into memory...")
            with rasterio.open(raster_path) as src:
                data = src.read(1)
                
                self.rasters[raster_key] = {
                    'data': data,
                    'transform': src.transform,
                    'crs': src.crs,
                    'bounds': src.bounds,
                    'shape': data.shape,
                    'nodata': src.nodata,
                    'resolution': src.res,
                    'file_path': raster_path
                }
            
            print(f"   ✅ {raster_key} loaded: {data.shape} ({data.dtype})")
            
        except Exception as e:
            print(f"   ❌ Failed to load {raster_key}: {e}")

    # ============================================================================
    # SAMPLING METHODS (with interpolation support)
    # ============================================================================
    
    def get_value_at_point(self, lat, lon, raster_key='ELV', interpolate=False):
        """
        Get raster value at a specific geographic point using in-memory array.
        
        Args:
            lat: Latitude
            lon: Longitude
            raster_key: Which raster to sample ('ELV', 'IMP', 'TCC', 'CHM')
            interpolate: If True, use bilinear interpolation; if False, use nearest neighbor
            
        Returns:
            float: Raster value at the point, or nodata value if out of bounds
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
            
        raster = self.rasters[raster_key]
        
        # Convert geographic coordinates to pixel coordinates (returns floats)
        row, col = rowcol(raster['transform'], lon, lat)
        
        if not interpolate:
            # Nearest neighbor
            row_int, col_int = int(round(row)), int(round(col))
            
            if (0 <= row_int < raster['shape'][0] and 
                0 <= col_int < raster['shape'][1]):
                return float(raster['data'][row_int, col_int])
            else:
                return raster['nodata'] if raster['nodata'] is not None else np.nan
        else:
            # Bilinear interpolation
            return self._bilinear_interpolate(raster, row, col)
    
    def _bilinear_interpolate(self, raster, row, col):
        """
        Perform bilinear interpolation on raster data.
        
        Args:
            raster: Raster dictionary
            row: Float row coordinate
            col: Float column coordinate
            
        Returns:
            float: Interpolated value
        """
        data = raster['data']
        nodata = raster['nodata'] if raster['nodata'] is not None else np.nan
        
        # Get four surrounding pixels
        row_floor = int(np.floor(row))
        row_ceil = int(np.ceil(row))
        col_floor = int(np.floor(col))
        col_ceil = int(np.ceil(col))
        
        # Check bounds
        if (row_floor < 0 or row_ceil >= raster['shape'][0] or
            col_floor < 0 or col_ceil >= raster['shape'][1]):
            return nodata
        
        # Get corner values
        q11 = data[row_floor, col_floor]
        q12 = data[row_floor, col_ceil]
        q21 = data[row_ceil, col_floor]
        q22 = data[row_ceil, col_ceil]
        
        # Handle nodata
        if np.isnan(q11) or np.isnan(q12) or np.isnan(q21) or np.isnan(q22):
            return nodata
        
        # If on grid point
        if row_floor == row_ceil and col_floor == col_ceil:
            return float(q11)
        
        # Interpolation weights
        dr = row - row_floor
        dc = col - col_floor
        
        # Bilinear interpolation
        if row_floor == row_ceil:
            value = q11 * (1 - dc) + q12 * dc
        elif col_floor == col_ceil:
            value = q11 * (1 - dr) + q21 * dr
        else:
            value = (q11 * (1 - dr) * (1 - dc) +
                    q12 * (1 - dr) * dc +
                    q21 * dr * (1 - dc) +
                    q22 * dr * dc)
        
        return float(value)
    
    def batch_sample_points(self, points, raster_key='ELV', interpolate=False):
        """
        Sample multiple points at once from a raster (vectorized operation).
        
        Args:
            points: List or array of (lat, lon) tuples
            raster_key: Which raster to sample
            interpolate: If True, use bilinear interpolation
            
        Returns:
            np.ndarray: Array of sampled values
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
            
        raster = self.rasters[raster_key]
        
        points_array = np.array(points)
        lats = points_array[:, 0]
        lons = points_array[:, 1]
        
        rows, cols = rowcol(raster['transform'], lons, lats)
        
        n_points = len(points)
        samples = np.full(n_points, raster['nodata'] if raster['nodata'] is not None else np.nan)
        
        if not interpolate:
            # Nearest neighbor
            rows_int = np.round(rows).astype(int)
            cols_int = np.round(cols).astype(int)
            
            valid_mask = ((rows_int >= 0) & (rows_int < raster['shape'][0]) & 
                          (cols_int >= 0) & (cols_int < raster['shape'][1]))
            
            valid_rows = rows_int[valid_mask]
            valid_cols = cols_int[valid_mask]
            
            samples[valid_mask] = raster['data'][valid_rows, valid_cols]
        else:
            # Bilinear interpolation
            for i in range(n_points):
                samples[i] = self._bilinear_interpolate(raster, rows[i], cols[i])
        
        return samples
    
    def get_values_along_line(self, start_lat, start_lon, end_lat, end_lon, 
                              num_samples, raster_key='ELV', interpolate=False):
        """
        Sample raster values along a line between two points.
        
        Args:
            start_lat, start_lon: Starting point
            end_lat, end_lon: Ending point
            num_samples: Number of samples to take
            raster_key: Which raster to sample
            interpolate: If True, use bilinear interpolation
            
        Returns:
            np.ndarray: Array of sampled values
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
            
        raster = self.rasters[raster_key]
        
        lons = np.linspace(start_lon, end_lon, num_samples)
        lats = np.linspace(start_lat, end_lat, num_samples)
        
        rows, cols = rowcol(raster['transform'], lons, lats)
        
        samples = np.full(num_samples, raster['nodata'] if raster['nodata'] is not None else np.nan)
        
        if not interpolate:
            # Nearest neighbor
            rows_int = np.round(rows).astype(int)
            cols_int = np.round(cols).astype(int)
            
            for i in range(num_samples):
                row, col = rows_int[i], cols_int[i]
                if (0 <= row < raster['shape'][0] and 
                    0 <= col < raster['shape'][1]):
                    samples[i] = raster['data'][row, col]
        else:
            # Bilinear interpolation
            for i in range(num_samples):
                samples[i] = self._bilinear_interpolate(raster, rows[i], cols[i])
                
        return samples
    
    def batch_line_samples(self, src, receivers, num_samples, raster_key='IMP'):
        """
        FULLY VECTORIZED: Sample lines from one source to many receivers simultaneously.
        
        Args:
            src: Source position tuple (lat, lon, z_agl)
            receivers: List/array of receiver positions
            num_samples: Fixed number of samples per line
            raster_key: Which raster to sample
            
        Returns:
            np.ndarray: Array of shape (n_receivers, num_samples)
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
        
        raster = self.rasters[raster_key]
        data = raster['data']
        transform = raster['transform']
        nodata = raster['nodata'] if raster['nodata'] is not None else np.nan
        
        receivers = np.array(receivers)
        n_receivers = len(receivers)
        
        # Create interpolation parameter
        t = np.linspace(0, 1, num_samples)
        
        # Broadcast to create ALL interpolated points
        lons = src[1] + (receivers[:, 1:2] - src[1]) * t[np.newaxis, :]
        lats = src[0] + (receivers[:, 0:1] - src[0]) * t[np.newaxis, :]
        
        # Flatten for coordinate conversion
        lons_flat = lons.ravel()
        lats_flat = lats.ravel()
        
        # Convert ALL coordinates at once
        rows, cols = rowcol(transform, lons_flat, lats_flat)
        
        # Vectorized bounds checking
        valid_mask = ((rows >= 0) & (rows < data.shape[0]) & 
                      (cols >= 0) & (cols < data.shape[1]))
        
        # Initialize with nodata
        samples_flat = np.full(len(rows), nodata, dtype=np.float64)
        
        # Sample all valid points
        valid_rows = rows[valid_mask].astype(int)
        valid_cols = cols[valid_mask].astype(int)
        samples_flat[valid_mask] = data[valid_rows, valid_cols]
        
        # Reshape to (n_receivers, num_samples)
        return samples_flat.reshape(n_receivers, num_samples)
    
    # ============================================================================
    # LEGACY COMPATIBILITY PROPERTIES
    # ============================================================================
    
    @property
    def ELV(self):
        """Legacy property for backward compatibility."""
        class RasterioCompat:
            def __init__(self, raster_dict):
                self._raster = raster_dict
                self.crs = raster_dict['crs']
                self.bounds = raster_dict['bounds']
                self.transform = raster_dict['transform']
                self.res = raster_dict['resolution']
                    
            def sample(self, points):
                for lon, lat in points:
                    row, col = rowcol(self._raster['transform'], lon, lat)
                    if (0 <= row < self._raster['shape'][0] and 
                        0 <= col < self._raster['shape'][1]):
                        yield np.array([self._raster['data'][int(row), int(col)]])
                    else:
                        nodata = self._raster['nodata'] if self._raster['nodata'] is not None else np.nan
                        yield np.array([nodata])
        
        if 'ELV' in self.rasters:
            compat = RasterioCompat(self.rasters['ELV'])
            if hasattr(self, 'resolution'):
                compat.resolution = self.resolution
            return compat
        return None

    @property
    def IMP(self):
        """Legacy property for backward compatibility."""
        class RasterioCompat:
            def __init__(self, raster_dict):
                self._raster = raster_dict
                self.crs = raster_dict['crs']
                self.bounds = raster_dict['bounds']
                self.transform = raster_dict['transform']
                self.res = raster_dict['resolution']
                    
            def sample(self, points):
                for lon, lat in points:
                    row, col = rowcol(self._raster['transform'], lon, lat)
                    if (0 <= row < self._raster['shape'][0] and 
                        0 <= col < self._raster['shape'][1]):
                        yield np.array([self._raster['data'][int(row), int(col)]])
                    else:
                        nodata = self._raster['nodata'] if self._raster['nodata'] is not None else np.nan
                        yield np.array([nodata])
        
        if 'IMP' in self.rasters:
            return RasterioCompat(self.rasters['IMP'])
        return None
    
    # ============================================================================
    # HELPER METHODS
    # ============================================================================
    
    def _calculate_resolution(self, center):
        """Calculate raster resolution in meters."""
        raster = self.rasters.get('ELV')
        if not raster:
            return
            
        center_lat, center_lon = center
        x_res_deg, y_res_deg = raster['resolution']
        
        point_1 = (center_lat + y_res_deg, center_lon)
        point_2 = (center_lat, center_lon + x_res_deg)
        
        if raster['crs'].linear_units == 'metre':
            res_1 = euclidean(center, point_1)
            res_2 = euclidean(center, point_2)
        else:
            res_1 = geodesic(center, point_1).meters
            res_2 = geodesic(center, point_2).meters
        
        self.resolution = min(res_1, res_2)
        print(f"✅ Resolution: {self.resolution:.2f} meters")
    
    @staticmethod
    def _load_nlcd_impedance_map():
        """Load NLCD impedance mapping from CSV file."""
        import csv
        from pathlib import Path
        
        script_dir = Path.cwd()
        csv_path = os.path.join(script_dir, 'helper_files', 'NLCD_Surface_Classifications.csv')
        
        impedance_map = {}
        
        encodings_to_try = ['utf-8-sig', 'utf-8', 'latin-1', 'cp1252', 'iso-8859-1']
        
        csv_data = None
        for encoding in encodings_to_try:
            try:
                with open(csv_path, 'r', encoding=encoding) as csvfile:
                    csv_data = csvfile.read()
                    break
            except (UnicodeDecodeError, UnicodeError):
                continue
        
        if csv_data is None:
            raise ValueError(f"Could not decode CSV file")
        
        from io import StringIO
        reader = csv.DictReader(StringIO(csv_data))
        reader.fieldnames = [field.strip() if field else field for field in reader.fieldnames]
        
        for row in reader:
            nlcd_code_str = row['NLCD Classification'].strip().replace('\xa0', '').replace('\u00a0', '')
            impedance_str = row['ISO 9613 designation'].strip().replace('\xa0', '').replace('\u00a0', '')
            
            nlcd_code = int(nlcd_code_str)
            impedance_factor = float(impedance_str)
            
            impedance_map[nlcd_code] = impedance_factor
        
        print(f"✅ Loaded {len(impedance_map)} NLCD impedance mappings")
        return impedance_map
    
    def _create_unique_filename(self, lower_left, upper_right, base_name):
        """Create unique filename based on bounding box."""
        ll_str = f"{lower_left[0]:.{COORDINATE_PRECISION}f}_{lower_left[1]:.{COORDINATE_PRECISION}f}"
        ur_str = f"{upper_right[0]:.{COORDINATE_PRECISION}f}_{upper_right[1]:.{COORDINATE_PRECISION}f}"
        return f"{base_name}{FILENAME_SEPARATOR}{ll_str}{FILENAME_SEPARATOR}{ur_str}{FILE_EXTENSION}"
    
    def _get_platform_safe_path(self):
        """Return cross-platform path for local file storage."""
        from pathlib import Path
        base_path = Path.cwd() / "tiffFiles"
        base_path.mkdir(parents=True, exist_ok=True)
        return str(base_path)
