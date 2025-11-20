import os
import time
import csv
import ee
import numpy as np
from google.cloud import storage
from geopy.distance import geodesic
import rasterio
from rasterio.transform import rowcol
from scipy.spatial.distance import euclidean
from pyproj import Geod

# --- Global Configuration Constants ---
COORDINATE_PRECISION = 4
FILENAME_SEPARATOR = '__'
FILE_EXTENSION = '.tif'
ELV_BASE_NAME = 'AOI_DEM'
IMP_BASE_NAME = 'AOI_SURF'
DRIVE_FOLDER_NAME = 'GEE_Exports'
DEM_ASSET_ID_90m = 'MERIT/DEM/v1_0_3'  # 90 m resolution
DEM_ASSET_ID_10m = 'USGS/3DEP/10m' # 10 m resolution
DEM_ASSET_ID_30m = 'NASA/NASADEM_HGT/001' # 30 m resolution

OUTPUT_RESOLUTION_METERS = 10
TCC_BASE_NAME = 'AOI_TCC'
CHM_BASE_NAME = 'AOI_CHM'

class StudyArea:
    """
    Manages the geographic boundaries, caching status, and data access 
    for a study area defined by a bounding box.
    
    NEW IN THIS VERSION:
    - Rasters are loaded into memory as numpy arrays during initialization
    - Fast lookup methods eliminate repeated disk I/O
    - Flexible architecture for adding new raster types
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

        # Dictionary to store raster metadata and arrays
        self.rasters = {}
        
        # Initialize elevation raster
        self._init_raster('ELV', ELV_BASE_NAME, self._fetch_and_cache_elv_raster)
        
        # Initialize impedance raster
        self._init_raster('IMP', IMP_BASE_NAME, self._fetch_and_cache_imp_raster)
        
        # Initialize foliage rasters if requested
        if calcFoliage:
            self._init_raster('TCC', TCC_BASE_NAME, self._fetch_and_cache_tcc_raster)
            self._init_raster('CHM', CHM_BASE_NAME, self._fetch_and_cache_chm_raster)

        print(f"\n--- Study Area Initialized ---")
        print(f"  > Lower Left: {lower_left}")
        print(f"  > Upper Right: {upper_right}")
        print(f"  > Loaded Rasters: {list(self.rasters.keys())}")
        
        # Calculate resolution (keep this for compatibility)
        if 'ELV' in self.rasters:
            self._calculate_resolution(center)

    def _init_raster(self, raster_key, base_name, fetch_function):
        """
        Initialize a single raster: check cache, fetch if needed, load into memory.
        
        Args:
            raster_key: Key to store in self.rasters dict (e.g., 'ELV', 'IMP')
            base_name: Base filename for this raster type
            fetch_function: Function to call if raster needs to be fetched
        """
        # Create unique filename and paths
        unique_filename = self._create_unique_filename(
            self.lower_left, self.upper_right, base_name
        )
        local_file_path = os.path.join(self.localPath, unique_filename)
        is_cached = self._check_local_cache(local_file_path)
        
        # Fetch if not cached
        if not is_cached:
            print(f"Fetching {raster_key} raster...")
            is_cached = fetch_function()
            
        if not is_cached:
            print(f"❌ FATAL: Could not fetch {raster_key} raster.")
            return
            
        # Load raster into memory
        print(f"Loading {raster_key} into memory...")
        with rasterio.open(local_file_path) as src:
            # Store the data array
            data = src.read(1)
            
            # Store metadata
            self.rasters[raster_key] = {
                'data': data,
                'transform': src.transform,
                'crs': src.crs,
                'bounds': src.bounds,
                'shape': data.shape,
                'nodata': src.nodata,
                'resolution': src.res,
                'file_path': local_file_path
            }
            
        print(f"✅ {raster_key} loaded: {data.shape} ({data.dtype})")

    def get_value_at_point(self, lat, lon, raster_key='ELV'):
        """
        Get raster value at a specific geographic point using in-memory array.
        
        Args:
            lat: Latitude
            lon: Longitude
            raster_key: Which raster to sample ('ELV', 'IMP', 'TCC', 'CHM')
            
        Returns:
            float: Raster value at the point, or nodata value if out of bounds
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
            
        raster = self.rasters[raster_key]
        
        # Convert geographic coordinates to pixel coordinates
        row, col = rowcol(raster['transform'], lon, lat)
        
        # Check bounds
        if (0 <= row < raster['shape'][0] and 
            0 <= col < raster['shape'][1]):
            return float(raster['data'][row, col])
        else:
            return raster['nodata'] if raster['nodata'] is not None else np.nan

    def get_values_along_line(self, start_lat, start_lon, end_lat, end_lon, 
                              num_samples, raster_key='ELV'):
        """
        Sample raster values along a line between two points using in-memory array.
        
        Args:
            start_lat, start_lon: Starting point
            end_lat, end_lon: Ending point
            num_samples: Number of samples to take
            raster_key: Which raster to sample ('ELV', 'IMP', 'TCC', 'CHM')
            
        Returns:
            np.ndarray: Array of sampled values
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
            
        raster = self.rasters[raster_key]
        
        # Create evenly spaced points along the line
        lons = np.linspace(start_lon, end_lon, num_samples)
        lats = np.linspace(start_lat, end_lat, num_samples)
        
        # Convert all points to pixel coordinates at once
        rows, cols = rowcol(raster['transform'], lons, lats)
        
        # Sample the array
        samples = np.full(num_samples, raster['nodata'] if raster['nodata'] is not None else np.nan)
        
        for i in range(num_samples):
            row, col = int(rows[i]), int(cols[i])
            if (0 <= row < raster['shape'][0] and 
                0 <= col < raster['shape'][1]):
                samples[i] = raster['data'][row, col]
                
        return samples

    def batch_sample_points(self, points, raster_key='ELV'):
        """
        Sample multiple points at once from a raster (vectorized operation).
        
        Args:
            points: List or array of (lat, lon) tuples
            raster_key: Which raster to sample
            
        Returns:
            np.ndarray: Array of sampled values
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
            
        raster = self.rasters[raster_key]
        
        # Convert to arrays
        points_array = np.array(points)
        lats = points_array[:, 0]
        lons = points_array[:, 1]
        
        # Convert all points to pixel coordinates at once (vectorized)
        rows, cols = rowcol(raster['transform'], lons, lats)
        
        # Sample the array
        n_points = len(points)
        samples = np.full(n_points, raster['nodata'] if raster['nodata'] is not None else np.nan)
        
        # Vectorized bounds checking and sampling
        valid_mask = ((rows >= 0) & (rows < raster['shape'][0]) & 
                      (cols >= 0) & (cols < raster['shape'][1]))
        
        valid_rows = rows[valid_mask].astype(int)
        valid_cols = cols[valid_mask].astype(int)
        
        samples[valid_mask] = raster['data'][valid_rows, valid_cols]
        
        return samples

    def batch_line_samples(self, src, receivers, num_samples, raster_key='IMP'):
        """
        FULLY VECTORIZED: Sample lines from one source to many receivers simultaneously.
        
        This method processes ALL lines at once using numpy broadcasting, providing
        massive speedup compared to processing each line individually.
        
        Args:
            src: Source position tuple (lat, lon, z_agl)
            receivers: List/array of receiver positions [(lat, lon, z_agl), ...]
            num_samples: Fixed number of samples per line (e.g., 100)
            raster_key: Which raster to sample (default 'IMP' for impedance)
            
        Returns:
            np.ndarray: Array of shape (n_receivers, num_samples) with sampled values
            
        Example:
            >>> # Sample impedance along 10,000 lines with 100 points each
            >>> src = (35.2271, -80.8431, 50.0)
            >>> receivers = [(35.23, -80.85, 1.4), (35.24, -80.86, 1.4), ...]
            >>> samples = study_area.batch_line_samples(src, receivers, 100, 'IMP')
            >>> samples.shape  # (10000, 100)
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
        
        raster = self.rasters[raster_key]
        data = raster['data']
        transform = raster['transform']
        nodata = raster['nodata'] if raster['nodata'] is not None else np.nan
        
        # Convert receivers to array: shape (n_receivers, 3)
        receivers = np.array(receivers)
        n_receivers = len(receivers)
        
        # Create interpolation parameter: shape (num_samples,)
        t = np.linspace(0, 1, num_samples)
        
        # Broadcast to create ALL interpolated points at once
        # Result shape: (n_receivers, num_samples)
        # For each receiver, interpolate from src to that receiver
        lons = src[1] + (receivers[:, 1:2] - src[1]) * t[np.newaxis, :]
        lats = src[0] + (receivers[:, 0:1] - src[0]) * t[np.newaxis, :]
        
        # Flatten for coordinate conversion: (n_receivers * num_samples,)
        lons_flat = lons.ravel()
        lats_flat = lats.ravel()
        
        # Convert ALL geographic coordinates to pixel coordinates at once
        rows, cols = rowcol(transform, lons_flat, lats_flat)
        
        # Vectorized bounds checking
        valid_mask = ((rows >= 0) & (rows < data.shape[0]) & 
                      (cols >= 0) & (cols < data.shape[1]))
        
        # Initialize output with nodata
        samples_flat = np.full(len(rows), nodata, dtype=np.float64)
        
        # Sample all valid points at once
        valid_rows = rows[valid_mask].astype(int)
        valid_cols = cols[valid_mask].astype(int)
        samples_flat[valid_mask] = data[valid_rows, valid_cols]
        
        # Reshape back to (n_receivers, num_samples)
        samples = samples_flat.reshape(n_receivers, num_samples)
        
        return samples

    def _calculate_resolution(self, center):
        """Calculate raster resolution in meters (for backward compatibility)."""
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

    # ============================================================================
    # LEGACY COMPATIBILITY METHODS
    # ============================================================================
    
    @property
    def ELV(self):
        """Legacy property for backward compatibility."""
        class RasterioCompat:
            """Mimics rasterio object interface for legacy code."""
            def __init__(self, raster_dict):
                self._raster = raster_dict
                self.crs = raster_dict['crs']
                self.bounds = raster_dict['bounds']
                self.transform = raster_dict['transform']
                self.res = raster_dict['resolution']
                if hasattr(self, 'resolution'):
                    pass  # Already set by _calculate_resolution
                    
            def sample(self, points):
                """Legacy sample method - returns generator like rasterio."""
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
            # Copy resolution if it was calculated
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
                """Legacy sample method."""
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

    @property
    def TCC(self):
        """Legacy property for backward compatibility."""
        class RasterioCompat:
            def __init__(self, raster_dict):
                self._raster = raster_dict
                self.crs = raster_dict['crs']
                    
            def sample(self, points):
                """Legacy sample method."""
                for lon, lat in points:
                    row, col = rowcol(self._raster['transform'], lon, lat)
                    if (0 <= row < self._raster['shape'][0] and 
                        0 <= col < self._raster['shape'][1]):
                        yield np.array([self._raster['data'][int(row), int(col)]])
                    else:
                        nodata = self._raster['nodata'] if self._raster['nodata'] is not None else np.nan
                        yield np.array([nodata])
        
        if 'TCC' in self.rasters:
            return RasterioCompat(self.rasters['TCC'])
        return None

    def lineSamples(self, start, end, raster, num_samples):
        """
        Legacy method for backward compatibility.
        Now uses in-memory arrays instead of disk I/O.
        """
        # Determine which raster is being requested
        raster_key = None
        if raster is self.ELV:
            raster_key = 'ELV'
        elif raster is self.IMP:
            raster_key = 'IMP'
        elif raster is self.TCC:
            raster_key = 'TCC'
        else:
            print("❌ ERROR: Unknown raster type")
            return []
            
        # Use new fast method
        samples = self.get_values_along_line(
            start[0], start[1], end[0], end[1], 
            num_samples, raster_key
        )
        
        return samples.tolist()

    # ============================================================================
    # ALL ORIGINAL METHODS BELOW (unchanged)
    # ============================================================================
    
    @staticmethod
    def _load_nlcd_impedance_map():
        """
        Loads the NLCD impedance mapping from a CSV file in the helper_files subdirectory.
        
        Returns:
            dict: Dictionary mapping NLCD codes (int) to impedance factors (float)
        """

        import csv
        import os
        from pathlib import Path

        # Get the directory where this script is located

        script_dir = Path.cwd() 
        
        # Build path to the CSV file in helper_files subdirectory (OS-independent)
        csv_path = os.path.join(script_dir, 'helper_files', 'NLCD_Surface_Classifications.csv')
        
        impedance_map = {}
        
        # Try different encodings (common for CSV files from different sources)
        encodings_to_try = ['utf-8-sig', 'utf-8', 'latin-1', 'cp1252', 'iso-8859-1']
        
        csv_data = None
        used_encoding = None
        
        for encoding in encodings_to_try:
            try:
                with open(csv_path, 'r', encoding=encoding) as csvfile:
                    csv_data = csvfile.read()
                    used_encoding = encoding
                    break
            except (UnicodeDecodeError, UnicodeError):
                continue
        
        if csv_data is None:
            raise ValueError(f"Could not decode CSV file with any common encoding. Tried: {encodings_to_try}")
        
        print(f"📄 CSV file encoding: {used_encoding}")
        
        try:
            # Parse the CSV data
            from io import StringIO
            reader = csv.DictReader(StringIO(csv_data))
            
          # Strip whitespace from column headers to handle files with leading/trailing spaces
            reader.fieldnames = [field.strip() if field else field for field in reader.fieldnames]

            for row in reader:
                # Extract NLCD code and impedance factor
                # Strip whitespace and non-breaking spaces
                nlcd_code_str = row['NLCD Classification'].strip().replace('\xa0', '').replace('\u00a0', '')
                impedance_str = row['ISO 9613 designation'].strip().replace('\xa0', '').replace('\u00a0', '')
                
                # Convert to appropriate types
                nlcd_code = int(nlcd_code_str)
                impedance_factor = float(impedance_str)
                
                impedance_map[nlcd_code] = impedance_factor
            
            print(f"✅ Loaded NLCD impedance map from: {csv_path}")
            print(f"   Total classifications loaded: {len(impedance_map)}")
            
        except FileNotFoundError:
            print(f"❌ ERROR: NLCD classification file not found at: {csv_path}")
            print(f"   Please ensure 'NLCD_Surface_Classifications.csv' exists in the 'helper_files' subdirectory.")
            raise
        except KeyError as e:
            print(f"❌ ERROR: Expected column not found in CSV: {e}")
            print(f"   Make sure CSV has columns: 'NLCD Classification' and 'ISO 9613 designation'")
            raise
        except Exception as e:
            print(f"❌ ERROR: Failed to load NLCD impedance map: {e}")
            raise
        
        return impedance_map

    def _create_unique_filename(self, lower_left, upper_right, base_name):
        """Creates a unique filename based on bounding box coordinates."""
        ll_str = f"{lower_left[0]:.{COORDINATE_PRECISION}f}_{lower_left[1]:.{COORDINATE_PRECISION}f}"
        ur_str = f"{upper_right[0]:.{COORDINATE_PRECISION}f}_{upper_right[1]:.{COORDINATE_PRECISION}f}"
        return f"{base_name}{FILENAME_SEPARATOR}{ll_str}{FILENAME_SEPARATOR}{ur_str}{FILE_EXTENSION}"

    def _check_local_cache(self, local_file_path):
        """Checks if the file exists locally."""
        exists = os.path.exists(local_file_path)
        if exists:
            print(f"✅ Cache HIT: {os.path.basename(local_file_path)}")
        else:
            print(f"⏳ Cache MISS: {os.path.basename(local_file_path)}")
        return exists

    def _get_gee_bounds(self):
        """Creates a GEE geometry from the bounding box."""
        return ee.Geometry.Rectangle([
            self.lower_left[0], self.lower_left[1],
            self.upper_right[0], self.upper_right[1]
        ])

    def _fetch_and_cache_elv_raster(self):
        """Fetches elevation raster from GEE."""
        ee.Authenticate()
        ee.Initialize()
        
        self.gee_bounds = self._get_gee_bounds()

     # 10m resolution
        dem = ee.Image('USGS/3DEP/10m').select('elevation')  #We may allow users to puck different terrain data later
#        dem = ee.imagecollection('USGS/3DEP/10m_collection').select('elevation')
        
     #  30m resolution
     #   dem = ee.Image('NASA/NASADEM_HGT/001').select('elevation')  #We may allow users to puck different terrain data later

        #90m resolution
#        dem = ee.Image(DEM_ASSET_ID_90m)
        clipped_dem = dem.clip(self.gee_bounds)
        
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        export_region = [min_lon, min_lat, max_lon, max_lat]
        
        unique_filename = self._create_unique_filename(
            self.lower_left, self.upper_right, ELV_BASE_NAME
        )
        
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_dem,
            description=unique_filename,
            bucket=self.bucket_name,
            fileNamePrefix=unique_filename.replace('.tif', ''),
            scale=OUTPUT_RESOLUTION_METERS,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF')
        
        task.start()
        
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE DEM Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        self._find_download_and_delete_file(unique_filename)
        
        local_file_path = os.path.join(self.localPath, unique_filename)
        return self._check_local_cache(local_file_path)

    def _fetch_and_cache_imp_raster(self):
        """Fetches and processes impedance raster from NLCD data."""
        ee.Authenticate()
        ee.Initialize()
        
        self.gee_bounds = self._get_gee_bounds()
        
        # Load impedance mapping
        impedance_map = self._load_nlcd_impedance_map()
        
        # Load NLCD data
        nlcd = ee.ImageCollection('USGS/NLCD_RELEASES/2021_REL/NLCD') \
            .filter(ee.Filter.eq('system:index', '2021')) \
            .first() \
            .select('landcover')
        
        clipped_nlcd = nlcd.clip(self.gee_bounds)
        
        # Create impedance image through remapping
        from_values = list(impedance_map.keys())
        to_values = list(impedance_map.values())
        
        impedance_image = clipped_nlcd.remap(
            from_values,
            to_values,
            defaultValue=0.5
        ).rename('impedance')
        
        # Export
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        export_region = [min_lon, min_lat, max_lon, max_lat]
        
        unique_filename = self._create_unique_filename(
            self.lower_left, self.upper_right, IMP_BASE_NAME
        )
        
        task = ee.batch.Export.image.toCloudStorage(
            image=impedance_image,
            description=unique_filename,
            bucket=self.bucket_name,
            fileNamePrefix=unique_filename.replace('.tif', ''),
            scale=OUTPUT_RESOLUTION_METERS,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF')
        
        task.start()
        
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE Impedance Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        self._find_download_and_delete_file(unique_filename)
        
        local_file_path = os.path.join(self.localPath, unique_filename)
        return self._check_local_cache(local_file_path)

    def _fetch_and_cache_tcc_raster(self):
        """Fetches Tree Canopy Cover raster from GEE."""
        ee.Authenticate()
        ee.Initialize()
        
        self.gee_bounds = self._get_gee_bounds()
        
        print("Loading NLCD Tree Canopy Cover...")
        tcc = ee.ImageCollection('USGS/NLCD_RELEASES/2021_REL/NLCD') \
            .filter(ee.Filter.eq('system:index', '2021')) \
            .first() \
            .select('percent_tree_cover')
        
        clipped_tcc = tcc.clip(self.gee_bounds)
        
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        export_region = [min_lon, min_lat, max_lon, max_lat]
        
        unique_filename = self._create_unique_filename(
            self.lower_left, self.upper_right, TCC_BASE_NAME
        )
        
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_tcc,
            description=unique_filename,
            bucket=self.bucket_name,
            fileNamePrefix=unique_filename.replace('.tif', ''),
            scale=30,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF')
        
        task.start()
        
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE Tree Canopy Cover Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        self._find_download_and_delete_file(unique_filename)
        
        local_file_path = os.path.join(self.localPath, unique_filename)
        return self._check_local_cache(local_file_path)

    def _fetch_and_cache_chm_raster(self):
        """Fetches a Global or CONUS Canopy Height Model (CHM) raster from GEE."""
        ee.Authenticate()
        ee.Initialize()
        
        self.gee_bounds = self._get_gee_bounds()
        
        print("Loading Global Canopy Height Model...")
        chm_image = ee.ImageCollection('users/potapovpeter/GEDI_V27').mosaic()
        
        clipped_chm = chm_image.clip(self.gee_bounds)
        
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        export_region = [min_lon, min_lat, max_lon, max_lat]
        
        unique_filename = self._create_unique_filename(
            self.lower_left, self.upper_right, CHM_BASE_NAME
        )
        
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_chm,
            description=unique_filename,
            bucket=self.bucket_name,
            fileNamePrefix=unique_filename.replace('.tif', ''),
            scale=30,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF')
        
        task.start()
        
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE Canopy Height Model Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        self._find_download_and_delete_file(unique_filename)
        
        local_file_path = os.path.join(self.localPath, unique_filename)
        return self._check_local_cache(local_file_path)

    def _find_download_and_delete_file(self, filename):
        """
        Finds a GEE-exported file by exact name in the GCS bucket, 
        downloads it locally, and deletes the GCS object.
        """
        print("\n--- Starting File Transfer Process ---")

        BLOB_NAME = filename
        local_full_path = os.path.join(self.localPath, BLOB_NAME)

        try:
            storage_client = storage.Client()
            bucket = storage_client.bucket(self.bucket_name)
            blob = bucket.blob(BLOB_NAME)
        except Exception as e:
            print(f"❌ Error initializing GCS client or accessing bucket: {e}")
            return False
    
        if not blob.exists():
            print(f"❌ Error: File '{BLOB_NAME}' not found in bucket '{self.bucket_name}'.")
            return False

        print(f"✅ GCS object found: '{BLOB_NAME}' in bucket '{self.bucket_name}'.")

        local_full_path = os.path.join(self.localPath, BLOB_NAME)
        try:
            os.makedirs(self.localPath, exist_ok=True)
            blob.download_to_filename(local_full_path)
            time.sleep(0.5)

            MAX_WAIT_SECONDS = 10
            wait_start = time.time()
            
            while not os.path.exists(local_full_path):
                if time.time() - wait_start > MAX_WAIT_SECONDS:
                    raise TimeoutError("Local file did not appear after download.")
                time.sleep(1)

            print(f"✅ Download successful! File saved to: {local_full_path}")
            
            try:
                with rasterio.open(local_full_path) as verify:
                    data = verify.read(1)
                    print(f"📊 File verification:")
                    print(f"   Shape: {data.shape}")
                    print(f"   Dtype: {data.dtype}")
                    print(f"   Min/Max: {data.min()}/{data.max()}")
                    print(f"   Non-zero count: {np.count_nonzero(data)}")
                    print(f"   NaN count: {np.isnan(data).sum()}")
                    
                    if data.max() == 0 and data.min() == 0:
                        print(f"⚠️  WARNING: Downloaded file contains all zeros!")
                    elif np.all(np.isnan(data)):
                        print(f"⚠️  WARNING: Downloaded file contains all NaN!")
            except Exception as e:
                print(f"❌ Error verifying downloaded file: {e}")

        except Exception as e:
            print(f"❌ Error during download to '{local_full_path}': {e}")
            return False

        try:
            blob.delete()
            print(f"🗑️ GCS object deleted successfully: gs://{self.bucket_name}/{BLOB_NAME}")
            return True
        except Exception as e:
            print(f"❌ Error deleting GCS object: {e}")
            return False

    def _get_platform_safe_path(self):
        """Returns a cross-platform path for local file storage."""
        from pathlib import Path
        
        base_path = Path.cwd() / "tiffFiles"
        base_path.mkdir(parents=True, exist_ok=True)
        
        return str(base_path)