"""
RasterManager.py

Centralized module for fetching, tiling, and managing raster data from Google Earth Engine.
Handles automatic tiling for large areas and merging into single GeoTIFFs.
"""

import os
import time
import ee
import numpy as np
import rasterio
from rasterio.merge import merge
from google.cloud import storage


class RasterManager:
    """
    Manages raster data fetching from Google Earth Engine with automatic tiling
    for large areas and caching support.
    """
    
    def __init__(self, local_path, bucket_name, resolution_meters=30):
        """
        Initialize RasterManager.
        
        Args:
            local_path: Local directory for caching rasters
            bucket_name: GCS bucket name for GEE exports
            resolution_meters: Output resolution in meters
        """
        self.local_path = local_path
        self.bucket_name = bucket_name
        self.resolution_meters = resolution_meters
        
        # Ensure local path exists
        os.makedirs(local_path, exist_ok=True)
        
        # Initialize GEE (lazy - only when needed)
        self._ee_initialized = False
    
    def _ensure_ee_initialized(self):
        """Initialize Google Earth Engine if not already done."""
        if not self._ee_initialized:
            ee.Authenticate()
            ee.Initialize()
            self._ee_initialized = True
    
    def fetch_raster(self, asset_id, lower_left, upper_right, output_filename,
                     tile_threshold_km2=500, tile_size_deg=0.1, 
                     preprocessing_func=None):
        """
        Fetch raster from GEE with automatic tiling for large areas.
        
        Args:
            asset_id: GEE asset ID (string) or ee.Image object
            lower_left: (lon, lat) tuple for lower-left corner
            upper_right: (lon, lat) tuple for upper-right corner
            output_filename: Filename for cached output
            tile_threshold_km2: Area threshold for using tiles (default: 500 km²)
            tile_size_deg: Tile size in degrees (default: 0.1° ≈ 11km)
            preprocessing_func: Optional function to preprocess the image before export
                               Function signature: func(ee.Image, bounds) -> ee.Image
        
        Returns:
            str: Path to the cached/downloaded raster file
        """
        output_path = os.path.join(self.local_path, output_filename)
        
        # Check if already cached
        if os.path.exists(output_path):
            print(f"✅ Using cached raster: {output_filename}")
            return output_path
        
        # Initialize GEE
        self._ensure_ee_initialized()
        
        # Calculate area
        area_km2 = self._calculate_area_km2(lower_left, upper_right)
        
        # Decide on tiling strategy
        if area_km2 > tile_threshold_km2:
            print(f"📦 Large area ({area_km2:.0f} km²) - using tiled export")
            return self._fetch_tiled(
                asset_id, lower_left, upper_right, output_path,
                tile_size_deg, preprocessing_func
            )
        else:
            print(f"📦 Small area ({area_km2:.0f} km²) - single export")
            return self._fetch_single(
                asset_id, lower_left, upper_right, output_path,
                preprocessing_func
            )
    
    def _fetch_single(self, asset_id, lower_left, upper_right, output_path,
                     preprocessing_func=None):
        """
        Fetch raster as single export.
        
        Args:
            asset_id: GEE asset ID or ee.Image
            lower_left: (lon, lat) tuple
            upper_right: (lon, lat) tuple
            output_path: Path for output file
            preprocessing_func: Optional preprocessing function
        
        Returns:
            str: Path to downloaded file
        """
        # Get image
        if isinstance(asset_id, str):
            image = ee.Image(asset_id)
        else:
            image = asset_id  # Already an ee.Image
        
        # Create bounds
        bounds = ee.Geometry.Rectangle([
            lower_left[0], lower_left[1],
            upper_right[0], upper_right[1]
        ])
        
        # Apply preprocessing if provided
        if preprocessing_func:
            image = preprocessing_func(image, bounds)
        
        # Clip to bounds
        clipped = image.clip(bounds)
        
        # Export
        filename = os.path.basename(output_path)
        export_region = [lower_left[0], lower_left[1], 
                        upper_right[0], upper_right[1]]
        
        task = ee.batch.Export.image.toCloudStorage(
            image=clipped,
            description=filename.replace('.tif', ''),
            bucket=self.bucket_name,
            fileNamePrefix=filename.replace('.tif', ''),
            scale=self.resolution_meters,
            region=export_region,
            crs='EPSG:4326',
            fileFormat='GeoTIFF'
        )
        
        task.start()
        
        print(f"   ⏳ Exporting {filename}...")
        start_time = time.time()
        
        while task.active():
            elapsed = int(time.time() - start_time)
            state = task.status().get('state', 'UNKNOWN')
            print(f"   [{elapsed}s] Status: {state}")
            time.sleep(10)
        
        total_time = int(time.time() - start_time)
        print(f"   ✅ Export completed in {total_time}s")
        
        # Download from GCS
        self._download_from_gcs(filename, output_path)
        
        return output_path
    
    def _fetch_tiled(self, asset_id, lower_left, upper_right, output_path,
                    tile_size_deg, preprocessing_func=None):
        """
        Fetch raster using tiling, then merge.
        
        Args:
            asset_id: GEE asset ID or ee.Image
            lower_left: (lon, lat) tuple
            upper_right: (lon, lat) tuple
            output_path: Path for merged output
            tile_size_deg: Tile size in degrees
            preprocessing_func: Optional preprocessing function
        
        Returns:
            str: Path to merged file
        """
        min_lon, min_lat = lower_left
        max_lon, max_lat = upper_right
        
        # Calculate tile grid
        n_tiles_x = int(np.ceil((max_lon - min_lon) / tile_size_deg))
        n_tiles_y = int(np.ceil((max_lat - min_lat) / tile_size_deg))
        total_tiles = n_tiles_x * n_tiles_y
        
        print(f"   Tiling into {n_tiles_x}×{n_tiles_y} = {total_tiles} tiles")
        print(f"   Tile size: ~{tile_size_deg*111:.1f} km")
        
        # Create temporary tiles directory
        base_name = os.path.splitext(os.path.basename(output_path))[0]
        tiles_dir = os.path.join(self.local_path, f'tiles_{base_name}')
        os.makedirs(tiles_dir, exist_ok=True)
        
        # Get image
        if isinstance(asset_id, str):
            image = ee.Image(asset_id)
        else:
            image = asset_id
        
        tile_paths = []
        tasks_to_run = []
        
        # Create export tasks for each tile
        for i in range(n_tiles_x):
            for j in range(n_tiles_y):
                # Calculate tile bounds
                tile_min_lon = min_lon + i * tile_size_deg
                tile_max_lon = min(tile_min_lon + tile_size_deg, max_lon)
                tile_min_lat = min_lat + j * tile_size_deg
                tile_max_lat = min(tile_min_lat + tile_size_deg, max_lat)
                
                # Tile filename
                tile_filename = f"{base_name}_tile_{i:03d}_{j:03d}.tif"
                tile_path = os.path.join(tiles_dir, tile_filename)
                
                # Check if tile already exists
                if os.path.exists(tile_path):
                    print(f"   ✅ Tile [{i},{j}] already cached")
                    tile_paths.append(tile_path)
                    continue
                
                # Create tile bounds
                tile_bounds = ee.Geometry.Rectangle([
                    tile_min_lon, tile_min_lat, tile_max_lon, tile_max_lat
                ])
                
                # Get tile image
                tile_image = image
                
                # Apply preprocessing if provided
                if preprocessing_func:
                    tile_image = preprocessing_func(tile_image, tile_bounds)
                
                # Clip to tile
                clipped = tile_image.clip(tile_bounds)
                
                # Create export task
                task = ee.batch.Export.image.toCloudStorage(
                    image=clipped,
                    description=tile_filename.replace('.tif', ''),
                    bucket=self.bucket_name,
                    fileNamePrefix=tile_filename.replace('.tif', ''),
                    scale=self.resolution_meters,
                    region=[tile_min_lon, tile_min_lat, tile_max_lon, tile_max_lat],
                    crs='EPSG:4326',
                    fileFormat='GeoTIFF'
                )
                
                task.start()
                tasks_to_run.append({
                    'task': task,
                    'filename': tile_filename,
                    'path': tile_path,
                    'index': (i, j)
                })
                print(f"   ⏳ Tile [{i},{j}] export started")
        
        # Wait for all tasks
        if tasks_to_run:
            print(f"\n⏳ Waiting for {len(tasks_to_run)} tile exports...")
            start_time = time.time()
            
            while any(t['task'].active() for t in tasks_to_run):
                completed = sum(1 for t in tasks_to_run if not t['task'].active())
                elapsed = int(time.time() - start_time)
                remaining = len(tasks_to_run) - completed
                
                if elapsed % 30 == 0 or completed == len(tasks_to_run) - 1:  # Print every 30s or near end
                    print(f"   [{elapsed}s] Progress: {completed}/{len(tasks_to_run)} tiles, {remaining} remaining")
                
                time.sleep(15)
            
            total_time = int(time.time() - start_time)
            print(f"   ✅ All tiles exported in {total_time}s")
            
            # Download all tiles
            print(f"\n📥 Downloading {len(tasks_to_run)} tiles...")
            for tile_info in tasks_to_run:
                self._download_from_gcs(tile_info['filename'], tile_info['path'])
                tile_paths.append(tile_info['path'])
                print(f"   ✅ Tile {tile_info['index']} downloaded")
        
        # Merge tiles
        print(f"\n🔗 Merging {len(tile_paths)} tiles...")
        self._merge_tiles(tile_paths, output_path)
        
        # Optional: Clean up tiles (comment out to keep tiles cached)
        print(f"\n🧹 Cleaning up temporary tiles...")
        for tile_path in tile_paths:
            try:
                os.remove(tile_path)
            except:
                pass
        try:
            os.rmdir(tiles_dir)
        except:
            pass
        
        print(f"✅ Merged raster saved: {os.path.basename(output_path)}")
        return output_path
    
    def _merge_tiles(self, tile_paths, output_path):
        """
        Merge multiple GeoTIFF tiles into single file.
        
        Args:
            tile_paths: List of paths to tiles
            output_path: Output path for merged file
        """
        if not tile_paths:
            raise ValueError("No tiles to merge!")
        
        # Open all tiles
        src_files = [rasterio.open(path) for path in tile_paths]
        
        # Merge
        mosaic, out_transform = merge(src_files)
        
        # Get metadata from first tile
        out_meta = src_files[0].meta.copy()
        out_meta.update({
            "driver": "GTiff",
            "height": mosaic.shape[1],
            "width": mosaic.shape[2],
            "transform": out_transform,
            "compress": "lzw"
        })
        
        # Write merged file
        with rasterio.open(output_path, "w", **out_meta) as dest:
            dest.write(mosaic)
        
        # Close sources
        for src in src_files:
            src.close()
        
        # Verify
        with rasterio.open(output_path) as verify:
            print(f"   ✅ Merged: {verify.width}×{verify.height} pixels, "
                  f"{os.path.getsize(output_path)/1024/1024:.1f} MB")
    
    def _download_from_gcs(self, filename, local_path):
        """
        Download file from Google Cloud Storage.
        
        Args:
            filename: Filename in GCS bucket
            local_path: Local path to save file
        """
        try:
            storage_client = storage.Client()
            bucket = storage_client.bucket(self.bucket_name)
            blob = bucket.blob(filename)
            
            if not blob.exists():
                raise FileNotFoundError(f"File '{filename}' not found in GCS")
            
            # Download
            blob.download_to_filename(local_path)
            
            # Wait for file to be available
            time.sleep(0.5)
            max_wait = 10
            wait_start = time.time()
            
            while not os.path.exists(local_path):
                if time.time() - wait_start > max_wait:
                    raise TimeoutError(f"File did not appear after download")
                time.sleep(1)
            
            # Delete from GCS
            blob.delete()
            
        except Exception as e:
            print(f"❌ Error downloading {filename}: {e}")
            raise
    
    def _calculate_area_km2(self, lower_left, upper_right):
        """Calculate bounding box area in km²."""
        avg_lat = (lower_left[1] + upper_right[1]) / 2
        width_km = abs(upper_right[0] - lower_left[0]) * 111 * np.cos(np.radians(avg_lat))
        height_km = abs(upper_right[1] - lower_left[1]) * 111
        return width_km * height_km


# Preprocessing functions for different raster types

def preprocess_nlcd_impedance(nlcd_impedance_map):
    """
    Create a preprocessing function for NLCD impedance.
    
    Args:
        nlcd_impedance_map: Dictionary mapping NLCD codes to impedance values
    
    Returns:
        Function that preprocesses NLCD to impedance
    """
    def preprocess(image, bounds):
        """Preprocess NLCD to impedance values."""
        nlcd = ee.ImageCollection('USGS/NLCD_RELEASES/2021_REL/NLCD') \
            .filter(ee.Filter.eq('system:index', '2021')) \
            .first() \
            .select('landcover')
        
        from_values = list(nlcd_impedance_map.keys())
        to_values = list(nlcd_impedance_map.values())
        
        impedance = nlcd.remap(
            from_values,
            to_values,
            defaultValue=0.5
        ).rename('impedance')
        
        return impedance
    
    return preprocess


def preprocess_nlcd_band(band_name):
    """
    Create a preprocessing function for NLCD bands.
    
    Args:
        band_name: Name of band to extract (e.g., 'percent_tree_cover')
    
    Returns:
        Function that extracts the specified band
    """
    def preprocess(image, bounds):
        """Extract specified NLCD band."""
        nlcd = ee.ImageCollection('USGS/NLCD_RELEASES/2021_REL/NLCD') \
            .filter(ee.Filter.eq('system:index', '2021')) \
            .first() \
            .select(band_name)
        return nlcd
    
    return preprocess
