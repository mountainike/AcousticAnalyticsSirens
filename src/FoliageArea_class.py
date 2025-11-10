import os
import time
import ee
import numpy as np
import rasterio
from google.cloud import storage
# Assuming necessary constants and utility functions from StudyArea_class are available:
# COORDINATE_PRECISION, FILENAME_SEPARATOR, FILE_EXTENSION, OUTPUT_RESOLUTION_METERS
# _check_local_cache, _create_unique_filename, _get_gee_bounds, _find_download_and_delete_file

# --- New Configuration Constants ---
TCC_BASE_NAME = 'AOI_TCC' # Tree Canopy Cover
CHM_BASE_NAME = 'AOI_CHM' # Canopy Height Model
OUTPUT_RESOLUTION_METERS = 30
FILE_EXTENSION = '.tif'
COORDINATE_PRECISION = 4
FILENAME_SEPARATOR = '__'

class FoliageArea:
    """
    Manages the acquisition of GEE-based forest parameters (TCC and CHM)
    needed to calculate ISO 9613-2 foliage attenuation (A_fol) over CONUS.
    """
    
    TCC = None  # Rasterio object for Tree Canopy Cover (Proxy for G)
    CHM = None  # Rasterio object for Canopy Height Model (Proxy for Volume/H)
    
    def __init__(self, lower_left, upper_right, local_path, bucket_name):
        """Initializes and fetches/loads the required rasters."""
        
        self.localPath = local_path
        self.bucket_name = bucket_name
        self.lower_left = lower_left
        self.upper_right = upper_right

        # Filename construction for TCC (Tree Canopy Cover)
        self.unique_tcc_filename = self._create_unique_filename(lower_left, upper_right, TCC_BASE_NAME)
        self.local_tcc_file_path = os.path.join(self.localPath, self.unique_tcc_filename)
        self.is_tcc_cached_locally = self._check_local_cache(self.local_tcc_file_path)

        # Filename construction for CHM (Canopy Height Model)
        self.unique_chm_filename = self._create_unique_filename(lower_left, upper_right, CHM_BASE_NAME)
        self.local_chm_file_path = os.path.join(self.localPath, self.unique_chm_filename)
        self.is_chm_cached_locally = self._check_local_cache(self.local_chm_file_path)

        print("\n--- Foliage Area Initialized ---")
        
        # Fetch and cache TCC if necessary
        
        # Fetch and cache CHM if necessary
        if not self.is_chm_cached_locally:
            self._fetch_and_cache_chm_raster()

        # Load Rasterio objects
        if self.is_tcc_cached_locally:
            self.TCC = self._load_rasterio_object(self.local_tcc_file_path)
            print("✅ Tree Canopy Cover (TCC) data loaded as self.TCC.")
        
        if self.is_chm_cached_locally:
            self.CHM = self._load_rasterio_object(self.local_chm_file_path)
            print("✅ Canopy Height Model (CHM) data loaded as self.CHM.")


    def _load_rasterio_object(self, local_file_path):
        """Opens the local GeoTIFF file using Rasterio."""
        try:
            src = rasterio.open(local_file_path)
            # Placeholder for metadata logging
            return src
        except rasterio.RasterioIOError as e:
            print(f"❌ ERROR: Failed to open GeoTIFF with Rasterio: {e}")
            return None

    def _fetch_and_cache_tcc_raster(self):
        """Fetches the NLCD Tree Canopy Cover (TCC) raster from GEE."""
        ee.Authenticate()
        ee.Initialize()
        
        # Use the NLCD Tree Canopy Cover product (Proxy for Basal Area G)
        TCC_ASSET_ID = 'USGS/NLCD/NLCD2019/TCC' # TCC is a reliable CONUS product
        
        gee_bounds = self._get_gee_bounds()
        export_region = gee_bounds.bounds().getInfo()['coordinates'][0]

        # Select the tree canopy cover percentage band
        tcc_raster = ee.Image(TCC_ASSET_ID).select('percent')
        clipped_tcc = tcc_raster.clip(gee_bounds)

        # Start GCS export task
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_tcc,
            description=self.unique_tcc_filename,
            bucket=self.bucket_name,
            fileNamePrefix=self.unique_tcc_filename.replace(FILE_EXTENSION, ""),
            scale=OUTPUT_RESOLUTION_METERS,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF'
        )

        print(f"\n--- Starting TCC Export Task ---")
        task.start()
        
        # Wait, download, and delete (Use the existing utility from StudyArea_class)
        self._wait_for_task(task, "TCC")
        self._find_download_and_delete_file(self.unique_tcc_filename)

        self.is_tcc_cached_locally = self._check_local_cache(self.local_tcc_file_path)
        return self.is_tcc_cached_locally

    def _fetch_and_cache_chm_raster(self):
        """Fetches a Global or CONUS Canopy Height Model (CHM) raster from GEE."""
        ee.Authenticate()
        ee.Initialize()
        
        # Use a reliable CONUS Canopy Height Model (Proxy for Standing Stock V)
        # GEE often hosts the UMD GLAD/GEDI derived global products.
        # Example GEDI product for AGB/Height (requires finding the most suitable GEDI asset)
        # Using a generalized asset placeholder here, actual asset ID depends on GEE's catalog version.
        
        # 🚨 NOTE: NASADEM is 30m, which is consistent. We aim for a consistent resolution.
        # We will use the Rifat Hasan GEDI L4B AGB product as an example for CONUS biomass proxy.
        CHM_ASSET_ID = 'users/rifathasan/GEDI_L4B_AGB_Density_v2_CONUS_30m'
        
        gee_bounds = self._get_gee_bounds()
        export_region = gee_bounds.bounds().getInfo()['coordinates'][0]

        # Load and clip the raster (assuming a 'b1' band for height/biomass)
        chm_raster = ee.Image(CHM_ASSET_ID).select('b1')
        clipped_chm = chm_raster.clip(gee_bounds)

        # Start GCS export task
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped_chm,
            description=self.unique_chm_filename,
            bucket=self.bucket_name,
            fileNamePrefix=self.unique_chm_filename.replace(FILE_EXTENSION, ""),
            scale=OUTPUT_RESOLUTION_METERS,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF'
        )
        
        print(f"\n--- Starting CHM Export Task ---")
        task.start()
        
        # Wait, download, and delete
        self._wait_for_task(task, "CHM")
        self._find_download_and_delete_file(self.unique_chm_filename)
        
        self.is_chm_cached_locally = self._check_local_cache(self.local_chm_file_path)
        return self.is_chm_cached_locally

    def _wait_for_task(self, task, name):
        """Utility to wait for GEE export task completion."""
        icount = 1
        while task.active():
            time.sleep(10)
            print(f"GEE {name} Task is {task.status()['state']}... waiting {icount*10} seconds.")
            icount += 1

        final_status = task.status()
        if final_status['state'] != 'COMPLETED':
            print(f"❌ ERROR: {name} Task failed with state: {final_status['state']}")
            # Raise an error or handle failure appropriately


    # --- Placeholder Methods (Must be integrated from StudyArea_class) ---

    def _create_unique_filename(self, ll_point, ur_point, base_name):
        # Implementation assumed from StudyArea_class
        # ... (Your existing implementation of _create_unique_filename) ...
        def format_coord(coord):
            rounded_coord = round(coord, COORDINATE_PRECISION)
            coord_str = f"{rounded_coord:.{COORDINATE_PRECISION}f}"
            coord_str = coord_str.replace('.', 'p').replace('-', 'n')
            return coord_str

        source_str = (format_coord(ll_point[0]) + '_' + format_coord(ll_point[1]))
        receiver_str = (format_coord(ur_point[0]) + '_' + format_coord(ur_point[1]))

        unique_name = (
            f"{base_name}{FILENAME_SEPARATOR}"
            f"{source_str}"
            f"{receiver_str}{FILE_EXTENSION}"
            )
        return unique_name

    def _check_local_cache(self, filename):
        # Implementation assumed from StudyArea_class
        return os.path.exists(filename)

    def _get_gee_bounds(self):
        # Implementation assumed from StudyArea_class
        min_lon = min(self.lower_left[0], self.upper_right[0])
        min_lat = min(self.lower_left[1], self.upper_right[1])
        max_lon = max(self.lower_left[0], self.upper_right[0])
        max_lat = max(self.lower_left[1], self.upper_right[1])
        return ee.Geometry.Rectangle([min_lon, min_lat, max_lon, max_lat])

    def _find_download_and_delete_file(self, filename):
        # Implementation assumed from StudyArea_class, critical for downloading/cleanup
        # NOTE: This method requires the google.cloud.storage Client setup
        # ... (Your existing implementation of _find_download_and_delete_file) ...
        
        # Placeholder return to allow class structure testing
        return True