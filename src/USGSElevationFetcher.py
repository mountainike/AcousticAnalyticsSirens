"""
USGS Elevation Fetcher - Direct API Access (IMPROVED)
======================================================

Enhanced version with:
- Better error handling and diagnostics
- Automatic tile size adjustment on failures
- Request validation before sending
- Detailed logging of what went wrong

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

import truststore
# See CensusFetcherAPI.py's comment on this same call - makes requests'
# TLS verification defer to the OS certificate store instead of certifi's
# bundled list, needed for environments where something else (e.g.
# antivirus HTTPS scanning) is trusted by Windows but not by certifi.
truststore.inject_into_ssl()


class USGSElevationFetcher:
    """
    Improved USGS 3DEP elevation fetcher with better error handling.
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
        
        # Service limits (conservative to avoid errors)
        self.max_pixels_per_tile = 4096  # 4096x4096 max
        self.max_total_pixels = 4_000_000  # ~4 megapixels max per request (USGS empirical limit)
        self.tile_size_km = 30  # Conservative tile size to stay under limits
        
        # Resolution in meters
        self.resolution_m = 10
        
        # Create a session for connection reuse
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Python-USGSElevationFetcher/1.0'
        })
    
    def fetch_elevation(self, lower_left, upper_right, output_filename):
        """
        Fetch 10m elevation data for the given bounding box.
        
        Automatically determines if tiling is needed based on area size.
        
        Args:
            lower_left: (lon, lat) tuple for southwest corner
            upper_right: (lon, lat) tuple for northeast corner
            output_filename: Filename for output GeoTIFF
        
        Returns:
            str: Full path to the cached/downloaded elevation file
        """
        output_path = self.cache_dir / output_filename
        
        # Validate coordinates
        west, south = lower_left
        east, north = upper_right
        
        if west >= east:
            raise ValueError(
                f"Invalid bounding box: west ({west}) must be < east ({east})\n"
                f"Remember: more negative longitude = further west"
            )
        
        if south >= north:
            raise ValueError(
                f"Invalid bounding box: south ({south}) must be < north ({north})"
            )
        
        # Check cache first
        if output_path.exists():
            print(f"✅ Using cached elevation data: {output_filename}")
            return str(output_path)
        
        # Calculate area size and pixel requirements
        width_km, height_km = self._calculate_dimensions_km(lower_left, upper_right)
        area_km2 = width_km * height_km
        
        avg_lat = (south + north) / 2
        width_pixels, height_pixels = self._calculate_pixel_dimensions(
            lower_left, upper_right
        )
        total_pixels = width_pixels * height_pixels
        
        print(f"\n{'='*60}")
        print(f"USGS 3DEP Elevation Data Request")
        print(f"Area: {width_km:.1f} km × {height_km:.1f} km ({area_km2:.0f} km²)")
        print(f"Bounds: ({west:.4f}, {south:.4f}) to ({east:.4f}, {north:.4f})")
        print(f"Pixels: {width_pixels:,} × {height_pixels:,} = {total_pixels:,} total")
        
        # Determine if we need tiling based on multiple criteria
        needs_tiling = (
            width_km > self.tile_size_km or
            height_km > self.tile_size_km or
            width_pixels > self.max_pixels_per_tile or
            height_pixels > self.max_pixels_per_tile or
            total_pixels > self.max_total_pixels
        )
        
        if needs_tiling:
            print(f"Tiling required:")
            if width_km > self.tile_size_km or height_km > self.tile_size_km:
                print(f"  - Area exceeds {self.tile_size_km}km limit")
            if width_pixels > self.max_pixels_per_tile or height_pixels > self.max_pixels_per_tile:
                print(f"  - Dimensions exceed 4096 pixel limit")
            if total_pixels > self.max_total_pixels:
                print(f"  - Total pixels ({total_pixels:,}) exceeds {self.max_total_pixels:,} limit")
            print(f"{'='*60}\n")
            return self._fetch_tiled(lower_left, upper_right, str(output_path))
        else:
            print(f"Single tile sufficient")
            print(f"{'='*60}\n")
            
            # Try single tile first, but fall back to tiling if it fails
            try:
                return self._fetch_single_tile(lower_left, upper_right, str(output_path))
            except Exception as e:
                error_msg = str(e)
                # If we get a 500 error, retry with tiling
                if '500' in error_msg or 'Error exporting image' in error_msg:
                    print(f"\n⚠️  Single tile request failed with server error")
                    print(f"    Retrying with automatic tiling...\n")
                    return self._fetch_tiled(lower_left, upper_right, str(output_path))
                else:
                    # For other errors, just re-raise
                    raise
    
    def _calculate_pixel_dimensions(self, lower_left, upper_right):
        """
        Calculate required pixel dimensions for ~10m resolution.
        
        Returns:
            tuple: (width_pixels, height_pixels)
        """
        west, south = lower_left
        east, north = upper_right
        
        avg_lat = (south + north) / 2
        meters_per_deg_lon = 111320 * np.cos(np.radians(avg_lat))
        meters_per_deg_lat = 111320
        
        width_pixels = int((east - west) * meters_per_deg_lon / self.resolution_m)
        height_pixels = int((north - south) * meters_per_deg_lat / self.resolution_m)
        
        return width_pixels, height_pixels
    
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
        
        # Calculate required pixel dimensions
        width_pixels, height_pixels = self._calculate_pixel_dimensions(
            lower_left, upper_right
        )
        
        # Clamp to service limits
        width_pixels = min(width_pixels, self.max_pixels_per_tile)
        height_pixels = min(height_pixels, self.max_pixels_per_tile)
        
        # Check if clamping will significantly reduce resolution
        original_width, original_height = self._calculate_pixel_dimensions(
            lower_left, upper_right
        )
        
        if width_pixels < original_width * 0.9 or height_pixels < original_height * 0.9:
            print(f"⚠️  Warning: Request clamped from {original_width}×{original_height} to {width_pixels}×{height_pixels}")
            print(f"   Resolution will be reduced. Consider using tiling.")
        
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
        
        # Log the request URL for debugging
        request_url = self.base_url + '?' + '&'.join(f"{k}={v}" for k, v in params.items())
        print(f"\nDEBUG: Request URL (first 200 chars):")
        print(f"  {request_url[:200]}...")
        
        # Download
        start_time = time.time()

        try:
            # Transient upstream errors (502/503/504) are common on USGS's
            # ImageServer under load and usually clear up within a few
            # seconds - retry those a few times before giving up, rather
            # than failing the whole multi-tile fetch over one blip.
            transient_statuses = (502, 503, 504)
            max_attempts = 3
            for attempt in range(1, max_attempts + 1):
                response = self.session.get(
                    self.base_url,
                    params=params,
                    stream=True,
                    timeout=180  # 3 minute timeout
                )

                if response.status_code == 200:
                    break

                if response.status_code in transient_statuses and attempt < max_attempts:
                    wait_s = 2 * attempt
                    print(f"⚠️  USGS API returned {response.status_code} (attempt {attempt}/{max_attempts}), retrying in {wait_s}s...")
                    time.sleep(wait_s)
                    continue

                error_details = self._parse_error_response(response)
                raise Exception(
                    f"USGS API error: {response.status_code}\n"
                    f"Details: {error_details}\n"
                    f"Request: bbox={west},{south},{east},{north}, size={width_pixels}×{height_pixels}"
                )

            # Check if response is actually a GeoTIFF
            content_type = response.headers.get('content-type', '')
            if 'image' not in content_type and 'tiff' not in content_type and 'octet-stream' not in content_type:
                print(f"⚠️  Warning: Unexpected content-type: {content_type}")
                # Try to read first bytes to see if it's HTML error
                first_bytes = response.raw.read(500)
                if b'<html' in first_bytes or b'Error' in first_bytes:
                    raise Exception(
                        f"USGS API returned error page instead of image\n"
                        f"Content preview: {first_bytes[:200].decode('utf-8', errors='ignore')}"
                    )
                # Reset stream
                response = self.session.get(self.base_url, params=params, stream=True, timeout=180)
            
            # Write to file
            with open(output_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=65536):  # 64KB chunks
                    if chunk:
                        f.write(chunk)
            
            # Verify the file is a valid GeoTIFF
            try:
                with rasterio.open(output_path) as verify:
                    if verify.width == 0 or verify.height == 0:
                        raise Exception("Downloaded file has zero dimensions")
            except Exception as e:
                # Clean up invalid file
                if os.path.exists(output_path):
                    os.remove(output_path)
                raise Exception(f"Downloaded file is not a valid GeoTIFF: {e}")
            
            elapsed = time.time() - start_time
            file_size_mb = os.path.getsize(output_path) / (1024 * 1024)
            
            print(f"✅ Downloaded in {elapsed:.1f}s ({file_size_mb:.1f} MB)")
            print(f"   Saved to: {output_path}\n")
            
            return output_path
            
        except requests.exceptions.Timeout:
            raise Exception(
                f"USGS API request timed out after 180 seconds.\n"
                f"Area: {width_pixels}×{height_pixels} pixels\n"
                f"Try reducing area size or check internet connection."
            )
        except requests.exceptions.RequestException as e:
            raise Exception(f"Network error downloading elevation data: {e}")
    
    def _parse_error_response(self, response):
        """Extract useful error information from USGS error response."""
        try:
            text = response.text[:1000]  # First 1000 chars
            
            # Try to extract error message from HTML
            if '<b>Error: </b>' in text:
                start = text.find('<b>Error: </b>') + len('<b>Error: </b>')
                end = text.find('<', start)
                error_msg = text[start:end].strip()
                return error_msg
            
            # Return raw text if no structured error
            return text[:200]
        except:
            return "Could not parse error response"
    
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
        
        # Calculate tile grid based on BOTH physical size AND pixel limits
        width_km, height_km = self._calculate_dimensions_km(lower_left, upper_right)
        
        # Method 1: Tiles needed based on physical size (km)
        n_tiles_x_km = int(np.ceil(width_km / self.tile_size_km))
        n_tiles_y_km = int(np.ceil(height_km / self.tile_size_km))
        
        # Method 2: Tiles needed based on pixel limits
        total_width_pixels, total_height_pixels = self._calculate_pixel_dimensions(lower_left, upper_right)
        
        # Calculate pixels per tile if we used the km-based tiling
        pixels_per_tile_x = total_width_pixels / n_tiles_x_km
        pixels_per_tile_y = total_height_pixels / n_tiles_y_km
        pixels_per_tile = pixels_per_tile_x * pixels_per_tile_y
        
        # If a single tile would exceed pixel limits, we need more tiles
        # Calculate minimum tiles needed to stay under pixel limit
        if pixels_per_tile > self.max_total_pixels:
            # Need to subdivide further
            pixel_scale_factor = np.sqrt(pixels_per_tile / self.max_total_pixels)
            n_tiles_x_pixels = int(np.ceil(n_tiles_x_km * pixel_scale_factor))
            n_tiles_y_pixels = int(np.ceil(n_tiles_y_km * pixel_scale_factor))
        else:
            n_tiles_x_pixels = n_tiles_x_km
            n_tiles_y_pixels = n_tiles_y_km
        
        # Use the larger of the two requirements
        n_tiles_x = max(n_tiles_x_km, n_tiles_x_pixels)
        n_tiles_y = max(n_tiles_y_km, n_tiles_y_pixels)
        total_tiles = n_tiles_x * n_tiles_y
        
        # Calculate actual pixels per tile for verification
        pixels_per_tile_x = total_width_pixels / n_tiles_x
        pixels_per_tile_y = total_height_pixels / n_tiles_y
        pixels_per_tile = pixels_per_tile_x * pixels_per_tile_y
        
        print(f"Tiling strategy: {n_tiles_x} × {n_tiles_y} = {total_tiles} tiles")
        print(f"  Area: {width_km:.1f} × {height_km:.1f} km")
        print(f"  Total pixels: {total_width_pixels:,} × {total_height_pixels:,}")
        print(f"  Pixels per tile: ~{int(pixels_per_tile_x)} × {int(pixels_per_tile_y)} = {int(pixels_per_tile):,} pixels")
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
            failed = []
            
            for future in as_completed(future_to_tile):
                tile = future_to_tile[future]
                try:
                    tile_path = future.result()
                    tile_paths.append(tile_path)
                    completed += 1
                    print(f"   ✓ Tile {tile['index']} complete ({completed}/{total_tiles})")
                except Exception as e:
                    failed.append((tile['index'], str(e)))
                    print(f"   ✗ Tile {tile['index']} failed: {e}")
            
            if failed:
                error_summary = "\n".join([f"  Tile {idx}: {err[:100]}" for idx, err in failed])
                raise Exception(
                    f"{len(failed)}/{total_tiles} tiles failed to download:\n{error_summary}"
                )
        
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
        """Merge multiple GeoTIFF tiles into a single file."""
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
        """Calculate bounding box dimensions in kilometers."""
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
        for file in self.cache_dir.glob('*.tif'):
            if not file.name.startswith('temp_'):
                file.unlink()
                count += 1
        
        print(f"Cleared {count} cached elevation files")
        return count


# Test with the Illinois coordinates that failed
if __name__ == '__main__':
    """Test with problematic Illinois coordinates."""
    
    print("Testing Improved USGS Elevation Fetcher")
    print("="*60)
    
    fetcher = USGSElevationFetcher(cache_dir='test_illinois')
    
    # Illinois test (the one that failed)
    print("\nTesting Illinois (Chicago area)")
    print("="*60)
    
    lower_left = (-88.2, 41.6)
    upper_right = (-87.9, 41.9)
    
    try:
        result = fetcher.fetch_elevation(
            lower_left,
            upper_right,
            'test_illinois_chicago.tif'
        )
        print(f"\n✅ SUCCESS: {result}")
    except Exception as e:
        print(f"\n❌ FAILED: {e}")
        import traceback
        traceback.print_exc()