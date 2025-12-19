"""
USGS Elevation Fetcher - Direct API Access
===========================================

Fetches 10m elevation data directly from USGS 3DEP service via REST API.
Replaces Google Earth Engine for elevation data retrieval.

No authentication required.
Works for CONUS, Hawaii, and US territories.

Author: Bruce Ikelheimer
Date: 2024
"""

import os
import time
import requests
import numpy as np
import rasterio
from rasterio.merge import merge
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed


class USGSElevationFetcher:
    """
    Fetches 10m elevation data from USGS 3DEP ImageServer.
    
    Features:
    - No authentication required
    - Automatic tiling for large areas
    - Parallel downloads for speed
    - Local caching
    - ~41km x 41km per tile at 10m resolution
    """
    
    def __init__(self, cache_dir='tiffFiles', max_workers=5):
        """
        Initialize the USGS elevation fetcher.
        
        Args:
            cache_dir: Directory for caching downloaded tiles
            max_workers: Number of parallel download threads
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)
        
        self.max_workers = max_workers
        
        # USGS 3DEP ImageServer endpoint
        self.base_url = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
        
        # Service limits
        self.max_pixels_per_tile = 4096  # 4096x4096 max from USGS
        self.tile_size_km = 40  # Conservative estimate (~41km actual)
        
        # Resolution in meters
        self.resolution_m = 10
        
        # Create a session for connection reuse
        self.session = requests.Session()
    
    def fetch_elevation(self, lower_left, upper_right, output_filename):
        """
        Fetch 10m elevation data for the given bounding box.
        
        Automatically determines if tiling is needed based on area size.
        
        Args:
            lower_left: (lon, lat) tuple for southwest corner
            upper_right: (lon, lat) tuple for northeast corner
            output_filename: Filename for output GeoTIFF (just filename, not full path)
        
        Returns:
            str: Full path to the cached/downloaded elevation file
        """
        output_path = self.cache_dir / output_filename
        
        # Check cache first
        if output_path.exists():
            print(f"✅ Using cached elevation data: {output_filename}")
            return str(output_path)
        
        west, south = lower_left
        east, north = upper_right
        
        # Calculate area size
        width_km, height_km = self._calculate_dimensions_km(lower_left, upper_right)
        area_km2 = width_km * height_km
        
        print(f"\n{'='*60}")
        print(f"USGS 3DEP Elevation Data Request")
        print(f"Area: {width_km:.1f} km × {height_km:.1f} km ({area_km2:.0f} km²)")
        print(f"Bounds: ({west:.4f}, {south:.4f}) to ({east:.4f}, {north:.4f})")
        
        # Determine if we need tiling
        if width_km <= self.tile_size_km and height_km <= self.tile_size_km:
            print(f"Single tile sufficient (< {self.tile_size_km}km)")
            print(f"{'='*60}\n")
            return self._fetch_single_tile(lower_left, upper_right, str(output_path))
        else:
            print(f"Area requires tiling (> {self.tile_size_km}km)")
            print(f"{'='*60}\n")
            return self._fetch_tiled(lower_left, upper_right, str(output_path))
    
    def _fetch_single_tile(self, lower_left, upper_right, output_path):
        """
        Fetch a single tile from USGS 3DEP.
        
        Args:
            lower_left: (lon, lat) tuple
            upper_right: (lon, lat) tuple
            output_path: Full path for output file
        
        Returns:
            str: Path to downloaded file
        """
        west, south = lower_left
        east, north = upper_right
        
        # Calculate required pixel dimensions for ~10m resolution
        avg_lat = (south + north) / 2
        meters_per_deg_lon = 111320 * np.cos(np.radians(avg_lat))
        meters_per_deg_lat = 111320
        
        width_pixels = int((east - west) * meters_per_deg_lon / self.resolution_m)
        height_pixels = int((north - south) * meters_per_deg_lat / self.resolution_m)
        
        # Clamp to service limits
        width_pixels = min(width_pixels, self.max_pixels_per_tile)
        height_pixels = min(height_pixels, self.max_pixels_per_tile)
        
        print(f"Requesting {width_pixels} × {height_pixels} pixels (~10m resolution)")
        
        # Build request parameters
        params = {
            'bbox': f"{west},{south},{east},{north}",
            'bboxSR': 4326,  # WGS84
            'imageSR': 4326,
            'size': f"{width_pixels},{height_pixels}",
            'format': 'tiff',
            'pixelType': 'F32',  # 32-bit float
            'noDataInterpretation': 'esriNoDataMatchAny',
            'interpolation': 'RSP_BilinearInterpolation',
            'f': 'image'
        }
        
        # Download
        start_time = time.time()
        
        try:
            response = self.session.get(
                self.base_url, 
                params=params, 
                stream=True,
                timeout=180  # 3 minute timeout
            )
            
            if response.status_code != 200:
                error_msg = f"USGS API error: {response.status_code}"
                try:
                    error_msg += f"\n{response.text[:500]}"
                except:
                    pass
                raise Exception(error_msg)
            
            # Write to file
            with open(output_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=65536):  # 64KB chunks
                    if chunk:
                        f.write(chunk)
            
            elapsed = time.time() - start_time
            file_size_mb = os.path.getsize(output_path) / (1024 * 1024)
            
            print(f"✅ Downloaded in {elapsed:.1f}s ({file_size_mb:.1f} MB)")
            print(f"   Saved to: {output_path}\n")
            
            return output_path
            
        except requests.exceptions.Timeout:
            raise Exception("USGS API request timed out. Try reducing area size or check internet connection.")
        except requests.exceptions.RequestException as e:
            raise Exception(f"Network error downloading elevation data: {e}")
    
    def _fetch_tiled(self, lower_left, upper_right, output_path):
        """
        Fetch large area using multiple tiles, then merge.
        
        Args:
            lower_left: (lon, lat) tuple
            upper_right: (lon, lat) tuple
            output_path: Full path for merged output file
        
        Returns:
            str: Path to merged file
        """
        west, south = lower_left
        east, north = upper_right
        
        # Calculate tile grid
        width_km, height_km = self._calculate_dimensions_km(lower_left, upper_right)
        
        # Determine number of tiles needed
        n_tiles_x = int(np.ceil(width_km / self.tile_size_km))
        n_tiles_y = int(np.ceil(height_km / self.tile_size_km))
        total_tiles = n_tiles_x * n_tiles_y
        
        print(f"Tiling strategy: {n_tiles_x} × {n_tiles_y} = {total_tiles} tiles")
        print(f"Downloading tiles in parallel (max {self.max_workers} workers)...\n")
        
        # Calculate tile size in degrees
        tile_width_deg = (east - west) / n_tiles_x
        tile_height_deg = (north - south) / n_tiles_y
        
        # Create tiles directory
        base_name = Path(output_path).stem
        tiles_dir = self.cache_dir / f'temp_tiles_{base_name}'
        tiles_dir.mkdir(exist_ok=True)
        
        # Generate tile definitions
        tiles_to_fetch = []
        for i in range(n_tiles_x):
            for j in range(n_tiles_y):
                tile_west = west + i * tile_width_deg
                tile_east = min(tile_west + tile_width_deg, east)
                tile_south = south + j * tile_height_deg
                tile_north = min(tile_south + tile_height_deg, north)
                
                tile_filename = f"{base_name}_tile_{i:03d}_{j:03d}.tif"
                tile_path = tiles_dir / tile_filename
                
                tiles_to_fetch.append({
                    'index': (i, j),
                    'bounds': ((tile_west, tile_south), (tile_east, tile_north)),
                    'path': str(tile_path)
                })
        
        # Download tiles in parallel
        tile_paths = []
        start_time = time.time()
        
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            # Submit all download tasks
            future_to_tile = {
                executor.submit(
                    self._fetch_single_tile,
                    tile['bounds'][0],
                    tile['bounds'][1],
                    tile['path']
                ): tile
                for tile in tiles_to_fetch
            }
            
            # Process completed downloads
            completed = 0
            for future in as_completed(future_to_tile):
                tile = future_to_tile[future]
                try:
                    tile_path = future.result()
                    tile_paths.append(tile_path)
                    completed += 1
                    print(f"   ✓ Tile {tile['index']} complete ({completed}/{total_tiles})")
                except Exception as e:
                    print(f"   ✗ Tile {tile['index']} failed: {e}")
                    raise
        
        elapsed = time.time() - start_time
        print(f"\n✅ All {total_tiles} tiles downloaded in {elapsed:.1f}s")
        
        # Merge tiles
        print(f"\nMerging {len(tile_paths)} tiles...")
        self._merge_tiles(tile_paths, output_path)
        
        # Clean up temporary tiles
        print("Cleaning up temporary tiles...")
        for tile_path in tile_paths:
            try:
                Path(tile_path).unlink()
            except:
                pass
        
        try:
            tiles_dir.rmdir()
        except:
            pass
        
        print(f"✅ Final elevation data saved: {output_path}\n")
        
        return output_path
    
    def _merge_tiles(self, tile_paths, output_path):
        """
        Merge multiple GeoTIFF tiles into a single file.
        
        Args:
            tile_paths: List of paths to tile files
            output_path: Output path for merged file
        """
        if not tile_paths:
            raise ValueError("No tiles to merge!")
        
        # Open all tiles
        src_files = [rasterio.open(path) for path in tile_paths]
        
        try:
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
            
            # Verify
            with rasterio.open(output_path) as verify:
                size_mb = os.path.getsize(output_path) / (1024 * 1024)
                print(f"   Merged dimensions: {verify.width} × {verify.height} pixels")
                print(f"   File size: {size_mb:.1f} MB")
        
        finally:
            # Close all source files
            for src in src_files:
                src.close()
    
    def _calculate_dimensions_km(self, lower_left, upper_right):
        """
        Calculate bounding box dimensions in kilometers.
        
        Args:
            lower_left: (lon, lat) tuple
            upper_right: (lon, lat) tuple
        
        Returns:
            tuple: (width_km, height_km)
        """
        west, south = lower_left
        east, north = upper_right
        
        # Average latitude for longitude calculation
        avg_lat = (south + north) / 2
        
        # Calculate width (longitude varies by latitude)
        meters_per_deg_lon = 111320 * np.cos(np.radians(avg_lat))
        width_km = abs(east - west) * meters_per_deg_lon / 1000
        
        # Calculate height (latitude is constant)
        height_km = abs(north - south) * 111.32
        
        return width_km, height_km
    
    def clear_cache(self):
        """Clear all cached elevation files."""
        count = 0
        for file in self.cache_dir.glob('AOI_DEM_*.tif'):
            file.unlink()
            count += 1
        
        print(f"Cleared {count} cached elevation files")
        return count


# Example usage
if __name__ == '__main__':
    """Test the USGS elevation fetcher."""
    
    print("Testing USGS Elevation Fetcher\n")
    
    fetcher = USGSElevationFetcher(cache_dir='test_tiffs')
    
    # Test 1: Small area (single tile)
    print("\n" + "="*60)
    print("TEST 1: Small area (Asheville, NC)")
    print("="*60)
    
    lower_left = (-82.57, 35.58)
    upper_right = (-82.53, 35.62)
    
    try:
        result = fetcher.fetch_elevation(
            lower_left,
            upper_right,
            'test_asheville_small.tif'
        )
        print(f"SUCCESS: {result}")
    except Exception as e:
        print(f"FAILED: {e}")
    
    # Test 2: Medium area (multiple tiles)
    print("\n" + "="*60)
    print("TEST 2: Medium area (Asheville region)")
    print("="*60)
    
    lower_left = (-82.70, 35.50)
    upper_right = (-82.40, 35.70)
    
    try:
        result = fetcher.fetch_elevation(
            lower_left,
            upper_right,
            'test_asheville_medium.tif'
        )
        print(f"SUCCESS: {result}")
    except Exception as e:
        print(f"FAILED: {e}")
    
    print("\n" + "="*60)
    print("All tests complete!")
    print("="*60)
