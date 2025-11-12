import os
import time
import csv
import ee
import numpy as np
from google.cloud import storage
from geopy.distance import geodesic # Requires 'geopy' to be installed
# Import rasterio to be used for the ELV property
import rasterio
from scipy.spatial.distance import euclidean
from pyproj import Geod

# --- Global Configuration Constants ---
COORDINATE_PRECISION = 4
FILENAME_SEPARATOR = '__'
FILE_EXTENSION = '.tif'
ELV_BASE_NAME = 'AOI_DEM'
IMP_BASE_NAME = 'AOI_SURF'
DRIVE_FOLDER_NAME = 'GEE_Exports'
DEM_ASSET_ID = 'CGIAR/SRTM90_V4'
OUTPUT_RESOLUTION_METERS = 30 
TCC_BASE_NAME = 'AOI_TCC' # Tree Canopy Cover
CHM_BASE_NAME = 'AOI_CHM' # Canopy Height Model

class StudyArea:
    """
    Manages the geographic boundaries, caching status, and data access 
    for a study area defined by a bounding box.
    """
    
    # New property to hold the Rasterio dataset object
    ELV = None
    IMP = None
    TCC = None
    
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
    
    def __init__(self, lower_left, upper_right, calcFoliage = False):
        """Initializes the StudyArea and attempts to fetch/load the raster."""
        center_lat = (lower_left[1] + upper_right[1]) / 2 # Average latitude for centering
        center_lon = (lower_left[0] + upper_right[0]) / 2 # Average longitude for centering
        center = (center_lat, center_lon)

        #The default path will be changed when we move to a VM.
        self.localPath = self._get_platform_safe_path()
        self.bucket_name = "temp_tiff_storage"

        #Some record keeping for the coordinates and filenames
        self.lower_left = lower_left
        self.upper_right = upper_right

        #ELV files names
        self.unique_elv_filename = self._create_unique_filename(lower_left, upper_right, ELV_BASE_NAME)
        self.local_elv_file_path = os.path.join(self.localPath, self.unique_elv_filename)
        self.is_elv_cached_locally = self._check_local_cache(self.local_elv_file_path)

        # If not cached, fetch the data ELV
        if not self.is_elv_cached_locally:
            self.is_elv_cached_locally = self._fetch_and_cache_elv_raster()

        #IMP files names
        self.unique_imp_filename = self._create_unique_filename(lower_left, upper_right, IMP_BASE_NAME)
        self.local_imp_file_path = os.path.join(self.localPath, self.unique_imp_filename)
        self.is_imp_cached_locally = self._check_local_cache(self.local_imp_file_path)        

         # If not cached, fetch the data IMP
        if not self.is_imp_cached_locally:
            self.is_imp_cached_locally = self._fetch_and_cache_imp_raster()

        if calcFoliage:
            # Filename construction for TCC (Tree Canopy Cover)
            self.unique_tcc_filename = self._create_unique_filename(lower_left, upper_right, TCC_BASE_NAME)
            self.local_tcc_file_path = os.path.join(self.localPath, self.unique_tcc_filename)
            self.is_tcc_cached_locally = self._check_local_cache(self.local_tcc_file_path)
            # Fetch and cache CHM if necessary
            if not self.is_tcc_cached_locally:
                self._fetch_and_cache_tcc_raster()

            # Filename construction for CHM (Canopy Height Model)
            self.unique_chm_filename = self._create_unique_filename(lower_left, upper_right, CHM_BASE_NAME)
            self.local_chm_file_path = os.path.join(self.localPath, self.unique_chm_filename)
            self.is_chm_cached_locally = self._check_local_cache(self.local_chm_file_path)
            # Fetch and cache CHM if necessary
            if not self.is_chm_cached_locally:
                self._fetch_and_cache_chm_raster()

        print(f"\n--- Study Area Initialized ---")
        print(f"  > Filename: {self.unique_elv_filename}")
        print(f"  > Local Cache Status: {'HIT' if self.is_elv_cached_locally else 'MISS'}")
        

        if self.is_elv_cached_locally:
            #Load the rasterio object
            self.ELV = self._load_rasterio_object(self.local_elv_file_path)
            elvCRS = self.ELV.crs

            #Determine the resolution in meters
            x_res_deg, y_res_deg = self.ELV.res
            point_1 = (center_lat + y_res_deg, center_lon)            
            point_2 = (center_lat, center_lon+ x_res_deg)

            if self.ELV.crs.linear_units == 'metre':
                res_1 = euclidean(center, point_1)
                res_2 = euclidean(center, point_2)
            else:
                res_1 = geodesic(center, point_1).meters
                res_2 = geodesic(center, point_2).meters


            self.ELV.resolution = min(res_1, res_2)
            print("✅ Data is now locally available and opened as self.ELV.")
        else:
            print("❌ FATAL: Could not fetch and save data locally. self.ELV is None.")
        # --- NEW LOGIC: ACCESS RASTERIO OBJECT ---

        if self.is_imp_cached_locally:
            self.IMP = self._load_rasterio_object(self.local_imp_file_path)

            x_res_deg, y_res_deg = self.IMP.res
            point_1 = (center_lat + y_res_deg, center_lon)            
            point_2 = (center_lat, center_lon+ x_res_deg)

            if self.IMP.crs.linear_units == 'metre':
                res_1 = euclidean(center, point_1)
                res_2 = euclidean(center, point_2)
            else:
                res_1 = geodesic(center, point_1).meters
                res_2 = geodesic(center, point_2).meters

            self.IMP.resolution = min(res_1, res_2)

            print("✅ Data is now locally available and opened as self.IMP.")
        else:
            print("❌ FATAL: Could not fetch and save data locally. self.IMP is None.")

    def _load_rasterio_object(self,local_file_path):
        """
        Opens the local GeoTIFF file using Rasterio and assigns the dataset 
        object to the self.ELV property.
        """
        try:
            # We open the file outside of a 'with' block so the dataset 

            src = rasterio.open(local_file_path)

            print(f"  > Rasterio Object Assigned (src): {src.name}")
            print(f"  > Raster CRS: {src.crs.to_string()}")

            return src
        except rasterio.RasterioIOError as e:
            print(f"❌ ERROR: Failed to open GeoTIFF with Rasterio: {e}")
            self.ELV = None
            self.is_elv_cached_locally = False # Reflect failure to open
    
    def _check_local_cache(self,filename):
        return os.path.exists(filename)
    
    def _get_gee_bounds(self):
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        return ee.Geometry.Rectangle([min_lon, min_lat, max_lon, max_lat])

    def _format_coord_part(self, point):
        # Implementation from previous step
        def format_single_coord(coord):
            rounded_coord = round(coord, COORDINATE_PRECISION)
            coord_str = f"{rounded_coord:.{COORDINATE_PRECISION}f}"
            coord_str = coord_str.replace('.', 'p').replace('-', 'n')
            return coord_str
        lon_str = format_single_coord(point[0])
        lat_str = format_single_coord(point[1])
        return f"{lon_str}_{lat_str}"

    def _create_unique_filename(self, ll_point, ur_point, base_name):
        """
        Generates a unique, concise filename by concatenating and rounding 
        the coordinates of the source and receiver points.

        Args:
            source_point (list or tuple): [lon, lat] for the source.
            receiver_point (list or tuple): [lon, lat] for the receiver.
            base_name (str): The descriptive base for the filename (e.g., "AOI_DEM").

        Returns:
            str: A unique filename string (e.g., "AOI_DEM_-122.8908_38.0821__-122.6936_38.2432.tif").
        """
        
        # Define a custom formatter for cleaner output strings
        # Converts float to string, rounds, and replaces the decimal point with 'p'
        def format_coord(coord):
            # Round the float to the defined precision
            rounded_coord = round(coord, COORDINATE_PRECISION)
            
            # Convert to string and replace the negative sign and decimal point
            # e.g., -122.8908 becomes n122p8908
            coord_str = f"{rounded_coord:.{COORDINATE_PRECISION}f}"
            
            # Replace decimal point with 'p' (for 'point')
            coord_str = coord_str.replace('.', 'p')
            
            # Handle negative sign: replace '-' with 'n' (for 'negative')
            coord_str = coord_str.replace('-', 'n')
            
            return coord_str

        # Format all four coordinates
        source_str = (
            format_coord(ll_point[0]) + '_' +  # Source Lon
            format_coord(ll_point[1])         # Source Lat
        )
        
        receiver_str = (
            format_coord(ur_point[0]) + '_' +  # Receiver Lon
            format_coord(ur_point[1])          # Receiver Lat
        )

        # Concatenate all parts to form the full unique filename
        unique_name = (
            f"{base_name}{FILENAME_SEPARATOR}"
            f"{source_str}"
            f"{receiver_str}{FILE_EXTENSION}"
            )

        return unique_name
    
    def _fetch_and_cache_elv_raster(self):
        #Start with initialization of GEE
        ee.Authenticate()  # Ensure authentication
        ee.Initialize()

        #Define the GEE bounds for the area of interest
        self.gee_bounds = self._get_gee_bounds()

    # Clip the area of interest from the DEM
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])

        # This simple, flat list format is the most reliable input for the GEE region parameter
        export_region = [min_lon, min_lat, max_lon, max_lat]

     # 1/3 arc second
        DEM = ee.Image('USGS/3DEP/13').select('elevation')  #We may allow users to puck different terrain data later
     #   1 arc second
#        DEM = ee.Image('NASA/NASADEM_HGT/001').select('elevation')  #We may allow users to puck different terrain data later

        clipped_dem = DEM.clip(self.gee_bounds)

    # Start the GEE export task to Google Cloud Storage
    ######################################################################################

        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_dem,
            description=self.unique_elv_filename,
            # --- GCS Parameters ---
            bucket=self.bucket_name,        
            fileNamePrefix=self.unique_elv_filename.replace(FILE_EXTENSION, ""),
            scale=OUTPUT_RESOLUTION_METERS,
            region=export_region,
            crs='EPSG:4326',  # Ensure the CRS is set to WGS84
            fileFormat='GeoTIFF'
        )


        print("\n--- Pre-Export Validation ---")
        try:
            # Get a small sample to verify data exists
            sample_point = ee.Geometry.Point([
                (min_lon + max_lon) / 2,
                (min_lat + max_lat) / 2
            ])
            sample_value = clipped_dem.sample(sample_point, 30).first().get('elevation').getInfo()
            print(f"Sample elevation at center: {sample_value}")
            
            # Check image bounds
            image_bounds = clipped_dem.geometry().bounds().getInfo()
            print(f"Image bounds: {image_bounds}")
            
        except Exception as e:
            print(f"⚠️  Warning during pre-export check: {e}")


        task.start()

        #Now we wait until the file is created
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        final_status = task.status()

        print(f"Final task status: {final_status}")

        if final_status['state'] != 'COMPLETED':
            print(f"❌ ERROR: Task failed with state: {final_status['state']}")
            if 'error_message' in final_status:
                print(f"Error message: {final_status['error_message']}")
            return False
    #######################################################################################

        print("\n--- Starting GCS File Transfer Process ---")
        #now we copy the file locally and delete the file from the GCS bucket
 
        file_transfer = self._find_download_and_delete_file(self.unique_elv_filename)

        return self._check_local_cache(self.local_elv_file_path) 

    def _fetch_and_cache_imp_raster(self):
        #Start with initialization of GEE
        ee.Authenticate()  # Ensure authentication
        ee.Initialize()

        #Define the GEE bounds for the area of interest
        self.gee_bounds = self._get_gee_bounds()

    # Clip the area of interest from the DEM
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])

        # This simple, flat list format is the most reliable input for the GEE region parameter
        export_region = [min_lon, min_lat, max_lon, max_lat]
        # --- 1. DEFINE NLCD TO IMPEDANCE MAPPING ---
        
        # Load the NLCD classification to impedance mapping from CSV file
        # This dictionary maps the NLCD classification code (the input value) 
        # to a new acoustic factor (the output value).
        # Acoustic Factor (0.0 = Fully Absorptive/Soft; 1.0 = Fully Reflective/Hard)
        
        NLCD_IMPEDANCE_MAP = self._load_nlcd_impedance_map()

        # --- 2. Load and Reclassify Land Cover Data ---
        
        # Convert the dictionary into lists required by ee.Image.remap()
        nlcd_codes = list(NLCD_IMPEDANCE_MAP.keys())
        impedance_factors = list(NLCD_IMPEDANCE_MAP.values())

        # Use the NLCD 2016 asset ID, and load it directly as an ee.Image.
        NLCD_ASSET_ID = 'USGS/NLCD/NLCD2016'
        print(f"Attempting to load NLCD asset ID: {NLCD_ASSET_ID}")

        try:
            # 🚨 FIX HERE: Use ee.Image() instead of ee.ImageCollection().
            # This resolves the "found 'Image'" error.
            nlcd_raster = ee.Image(NLCD_ASSET_ID).select('landcover') 
            
            print("✅ NLCD 2016 Landcover image loaded successfully as ee.Image.")
            
        except Exception as e:
            # If this fails now, the issue is internal GEE authentication or service related.
            print(f"❌ FATAL: Image loading failed after structural correction.")
            print(f"Error details: {e}")
            return False

        # --- CRITICAL STEP: REMAP the NLCD codes to acoustic factors (0.0 to 1.0) ---
        acoustic_factor_raster = nlcd_raster.remap(
            nlcd_codes,
            impedance_factors
        ).rename('acoustic_factor')
        print("✅ NLCD reclassification to acoustic factors completed.")

        # --- 2. Clip the raw NLCD raster ---
        # We use 'nlcd_raster' directly, skipping the reclassification steps.
        #clipped_raw_nlcd = nlcd_raster.clip(self.gee_bounds)   This is raw data
        clipped_processed_imp = acoustic_factor_raster.clip(self.gee_bounds) # This is reclassified data

        # 3. Start the GCS Export Task
        surf_base_name = self.unique_imp_filename.replace(FILE_EXTENSION, "")

        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_processed_imp,
            description=surf_base_name,
            # --- GCS Parameters ---
            bucket=self.bucket_name,
            fileNamePrefix=surf_base_name,
            scale=OUTPUT_RESOLUTION_METERS,
            region=export_region,
            crs='EPSG:4326',  # Ensure the CRS is set to WGS84
            fileFormat='GeoTIFF'
        )
        task.start()
        
        # --- 6. Wait for Completion (Mirrors your waiting block) ---
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE Surface Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        print(task.status())
        
        print("\n--- Starting GCS File Transfer Process ---")
        file_transfer = self._find_download_and_delete_file(self.unique_imp_filename)

        return self._check_local_cache(self.local_imp_file_path) 

    def _fetch_and_cache_tcc_raster(self):
        """Fetches the NLCD Tree Canopy Cover (TCC) raster from GEE."""
        ee.Authenticate()
        ee.Initialize()
        
        self.gee_bounds = self._get_gee_bounds()
    
        try:
            # Option 1: Try the NLCD2016 catalog entry
            nlcd_2016 = ee.Image('USGS/NLCD/NLCD2016')
            band_names = nlcd_2016.bandNames().getInfo()
            print(f"Available bands in NLCD2016: {band_names}")
            
            # Select tree canopy band (check what it's actually called)
            if 'percent_tree_cover' in band_names:
                tcc_image = nlcd_2016.select('percent_tree_cover')
            elif 'Tree_Canopy' in band_names:
                tcc_image = nlcd_2016.select('Tree_Canopy')
            else:
                print(f"❌ Tree canopy band not found. Available: {band_names}")
                return False
                
        except Exception as e:
            print(f"❌ Error loading NLCD2016: {e}")
            
            # Option 2: Try the older NLCD catalog
            print("Trying USGS/NLCD catalog instead...")
            try:
                tcc_image = ee.Image('USGS/NLCD').select('percent_tree_cover')
            except Exception as e2:
                print(f"❌ Also failed: {e2}")
                return False
        
        print("✅ NLCD TCC loaded successfully.")
        
        # Clip to bounds
        clipped_tcc = tcc_image.clip(self.gee_bounds)
        
        # Export to GCS
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        export_region = [min_lon, min_lat, max_lon, max_lat]
        
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_tcc,
            description=self.unique_tcc_filename,
            bucket=self.bucket_name,
            fileNamePrefix=self.unique_tcc_filename.replace('.tif', ''),
            scale=30,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF'
        )
        
        task.start()

        # Wait, download, and delete (Use the existing utility from StudyArea_class)
        icount = 1
        while task.active():
            time.sleep(10)
            status = task.status()
            print(f"GEE Tree Canopy Cover Task is {status['state']}... waiting {icount*10} seconds.")
            
            # Check for failure
            if status['state'] == 'FAILED':
                print(f"\n❌ TASK FAILED!")
                if 'error_message' in status:
                    print(f"Error message: {status['error_message']}")
                print(f"Full status: {status}")
                return False
        
        icount += 1

        self._find_download_and_delete_file(self.unique_tcc_filename)

        self.is_tcc_cached_locally = self._check_local_cache(self.local_tcc_file_path)
        return self.is_tcc_cached_locally

    def _fetch_and_cache_chm_raster(self):
        """Fetches a Global or CONUS Canopy Height Model (CHM) raster from GEE."""
        ee.Authenticate()
        ee.Initialize()
        
        self.gee_bounds = self._get_gee_bounds()
        
        # Load Global Canopy Height dataset
        print("Loading Global Canopy Height Model...")
        chm_image = ee.ImageCollection('users/potapovpeter/GEDI_V27').mosaic()
        
        # This dataset has a single band with canopy height in meters
        print("✅ Global CHM loaded successfully.")
        
        # Clip to bounds
        clipped_chm = chm_image.clip(self.gee_bounds)
        
        # Export to GCS
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        export_region = [min_lon, min_lat, max_lon, max_lat]
        
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_chm,
            description=self.unique_chm_filename,
            bucket=self.bucket_name,
            fileNamePrefix=self.unique_chm_filename.replace('.tif', ''),
            scale=30,  # 30m resolution
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF')
        
        task.start()
        
        # Wait, download, and delete
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE Canopy Height Model Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        self._find_download_and_delete_file(self.unique_chm_filename)
        
        self.is_chm_cached_locally = self._check_local_cache(self.local_chm_file_path)
        return self.is_chm_cached_locally

    def _find_download_and_delete_file(self,filename):
        """
        Finds a GEE-exported file by exact name in the GCS bucket (self.bucket_name), 
        downloads it to the local directory (self.localPath), and deletes the GCS object.
    
        Returns:
            bool: True if the file was successfully downloaded and deleted from GCS, False otherwise.
        """
        print("\n--- Starting File Transfer Process ---")

        BLOB_NAME = filename        # The exact filename from the GEE export
        local_full_path = os.path.join(self.localPath, BLOB_NAME)

        try:
        # The storage client automatically handles authentication if running 
        # in a Google Cloud environment (e.g., Colab, GCE) or via service account.
            storage_client = storage.Client()
            bucket = storage_client.bucket(self.bucket_name)
            blob = bucket.blob(BLOB_NAME)
        except Exception as e:
            print(f"❌ Error initializing GCS client or accessing bucket: {e}")
            return False
    
        # CHECK FILE EXISTENCE in GCS
        # NOTE: If the GEE task succeeded, the blob SHOULD exist immediately.
        if not blob.exists():
            print(f"❌ Error: File '{BLOB_NAME}' not found in bucket '{self.bucket_name}'.")
            return False

        print(f"✅ GCS object found: '{BLOB_NAME}' in bucket '{self.bucket_name}'.")

        # 3. DOWNLOAD THE FILE LOCALLY
        local_full_path = os.path.join(self.localPath, BLOB_NAME)
        try:
            # Create local directory if it doesn't exist
            os.makedirs(self.localPath, exist_ok=True)
            
            # Download the file content
            blob.download_to_filename(local_full_path)

            # ----------------------------------------------------
            # 🚨 CRITICAL FIX: Add a small, mandatory pause for OS file indexing.
            # Even if the synchronous download returned, the OS needs a moment.
            # This fixes the race condition that causes the next check to fail.
            time.sleep(0.5) 
            # ----------------------------------------------------

            # Add a verification loop just in case the download call was misleading.
            MAX_WAIT_SECONDS = 10
            wait_start = time.time()
            
            while not os.path.exists(local_full_path):
                if time.time() - wait_start > MAX_WAIT_SECONDS:
                    raise TimeoutError("Local file did not appear after download.")
                time.sleep(1) # Re-check every second
                #print(".",end='')

            print(f"✅ Download successful! File saved to: {local_full_path}")
            
            # VERIFY THE FILE HAS DATA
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

        # 4. DELETE THE GCS OBJECT
        try:
            blob.delete()
            print(f"🗑️ GCS object deleted successfully: gs://{self.bucket_name}/{BLOB_NAME}")
            return True
        except Exception as e:
            print(f"❌ Error deleting GCS object: {e}")
            return False

    def lineSamples(self, start, end, raster, num_samples):
        """
        Samples elevation values along a line between two geographic points.

        Args:
            start (tuple): (lat, lon) for the start point.
            end (tuple): (lat, lon) for the end point.
            num_samples (int): Number of samples to take along the line.

        Returns:
            list: Elevation values at each sampled point.
        """
        SOURCE_POINT = start
        RECEIVER_POINT = end

        if raster is None:
            print("❌ ERROR: Elevation data not loaded. Cannot sample.")
            return []

        src_lat, src_lon = SOURCE_POINT
        rec_lat, rec_lon = RECEIVER_POINT

        # Create num_samples evenly spaced points for Lon and Lat
        longitudes = np.linspace(src_lon, rec_lon, num_samples)
        latitudes = np.linspace(src_lat, rec_lat, num_samples)
        sampling_points = list(zip(longitudes, latitudes))

        sampled_data = raster.sample(sampling_points)
        samples = [arr[0] for arr in sampled_data]        

        return samples
    
    def _get_platform_safe_path(self):
        """Returns a cross-platform path for local file storage."""
        from pathlib import Path
        
        # Use user's documents folder + app folder
        base_path = Path.cwd()  / "tiffFiles"
        
        # Create directory if it doesn't exist
        base_path.mkdir(parents=True, exist_ok=True)
        
        return str(base_path)    
        