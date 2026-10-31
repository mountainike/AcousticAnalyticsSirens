"""
NLCD Fetcher - Direct API Access
=================================

Fetches 30m National Land Cover Database (NLCD) data directly from MRLC API.
Replaces Google Earth Engine for NLCD data retrieval.

No authentication required.
Works for CONUS, Hawaii, Alaska, and Puerto Rico.

Author: Bruce Ikelheimer
Date: 2024
"""

import os
import time
import requests
import numpy as np
import rasterio
import rasterio.windows
from rasterio.merge import merge
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import truststore
# See CensusFetcherAPI.py's comment on this same call - makes requests'
# TLS verification defer to the OS certificate store instead of certifi's
# bundled list, needed for environments where something else (e.g.
# antivirus HTTPS scanning) is trusted by Windows but not by certifi.
truststore.inject_into_ssl()


class NLCDFetcher:
    """
    Fetches 30m NLCD land cover data from MRLC WCS service.
    
    Features:
    - No authentication required
    - Automatic tiling for large areas
    - Parallel downloads for speed
    - Local caching
    - ~52km x 52km per tile at 30m resolution
    - Multiple NLCD products: Land Cover, Tree Canopy, Tree Height
    """
    
    # NLCD product configurations. 'layers' maps region -> MRLC coverage name;
    # region is picked per-request from the requested bbox (see _get_region).
    # Puerto Rico only has a 2001 land cover snapshot on MRLC (no newer update,
    # and no tree canopy/height layers at all as of this writing).
    PRODUCTS = {
        'landcover': {
            'layers': {
                'CONUS': 'NLCD_2021_Land_Cover_L48',
                'PR': 'NLCD_2001_Land_Cover_PR'
            },
            'description': 'Land Cover Classification',
            'nodata': 0
        },
        'tree_canopy': {
            'layers': {
                # MRLC renamed this coverage at some point after this file
                # was originally written - the old name
                # 'NLCD_2021_Tree_Canopy_L48' no longer exists on their WCS
                # (confirmed via a live GetCapabilities query: MRLC's
                # current CONUS 2021 tree-canopy-cover coverage is named
                # 'nlcd_tcc_conus_2021_v2021-4'). A matching PR layer now
                # exists too ('nlcd_tcc_PRUSVI_2021_v2021-4'), contradicting
                # this module's old assumption that PR has no tree-canopy
                # layer at all - not wired up here since PR foliage stays
                # out of scope (see foliage_attenuation_design_spec.md), but
                # worth knowing this exists if that scope changes later.
                'CONUS': 'nlcd_tcc_conus_2021_v2021-4'
            },
            'description': 'Tree Canopy Cover %',
            'nodata': 255
        }
        # No 'tree_height' entry: a prior mapping to
        # NLCD_2016_Tree_Canopy_Analytical_L48 was removed because that
        # layer is actually the raw/analytical percent tree CANOPY COVER
        # product (same variable as 'tree_canopy' above), not a height
        # product - MRLC has no national tree-height layer. Tree height
        # comes from a separate source (GLAD/Potapov canopy height, not
        # MRLC) - see foliage_attenuation_design_spec.md and
        # StudyArea._init_tree_height_raster().
    }

    # Puerto Rico + surrounding islands (Vieques, Culebra), generous bounding box
    PR_BOUNDS = {'west': -68.0, 'east': -65.0, 'south': 17.0, 'north': 19.0}

    # CONUS landcover is pulled from this instead of MRLC's WCS - a
    # public-domain, no-auth, HTTP-range-capable Cloud-Optimized GeoTIFF
    # mirror of the Annual NLCD CONUS mosaic, maintained by Carl Boettiger's
    # lab (https://source.coop/cboettig/land-cover/nlcd). It's already in
    # EPSG:4326, same as every other raster this app loads, so no
    # reprojection is needed, and being static cloud storage (vs. MRLC's
    # live query-computation WCS) it has no server-side request-size limit
    # and no "503 - maintenance/capacity" outages to retry around. Puerto
    # Rico isn't covered there, so PR landcover still goes through the WCS
    # path below. See TODO.txt's original "switch to a COG" item
    # (2026-09-11) and the outage that prompted actually doing it
    # (2026-10-28) for the full backstory. Defaults to the newest available
    # year (2025) - the same mirror also has 1985, 1990, 1994, 1996, 1998,
    # 2000, 2005, 2010, then annual 2015-2025 (confirmed live, one file per
    # year at this same naming pattern), but there's no way yet to pick a
    # different one - see TODO.txt ("Let the user pick which NLCD year...").
    SOURCE_COOP_LANDCOVER_YEAR = 2025
    SOURCE_COOP_LANDCOVER_URL = (
        f"https://s3-west.nrp-nautilus.io/public-land-cover/nlcd/nlcd-{SOURCE_COOP_LANDCOVER_YEAR}-cog.tif"
    )

    def __init__(self, cache_dir='tiffFiles', max_workers=5):
        """
        Initialize the NLCD fetcher.
        
        Args:
            cache_dir: Directory for caching downloaded tiles
            max_workers: Number of parallel download threads
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)
        
        self.max_workers = max_workers
        
        # MRLC WCS endpoint
        self.base_url = "https://www.mrlc.gov/geoserver/mrlc_display/wcs"
        
        # Service limits
        self.max_pixels_per_tile = 5000  # Conservative limit
        self.tile_size_km = 50  # Conservative estimate (~52km actual at 30m)
        
        # Resolution in meters
        self.resolution_m = 30
        
        # Create a session for connection reuse
        self.session = requests.Session()
        
        # Set timeout for requests
        self.timeout = 180  # 3 minutes
    
    def fetch_nlcd(self, lower_left, upper_right, output_filename, product='landcover'):
        """
        Fetch NLCD data for the given bounding box.
        
        Automatically determines if tiling is needed based on area size.
        
        Args:
            lower_left: (lon, lat) tuple for southwest corner
            upper_right: (lon, lat) tuple for northeast corner  
            output_filename: Filename for output GeoTIFF (just filename, not full path)
            product: NLCD product type ('landcover', 'tree_canopy', 'tree_height')
        
        Returns:
            str: Full path to the cached/downloaded NLCD file
        """
        if product not in self.PRODUCTS:
            raise ValueError(f"Unknown product '{product}'. Choose from: {list(self.PRODUCTS.keys())}")
        
        output_path = self.cache_dir / output_filename
        
        # Check cache first
        if output_path.exists():
            print(f"✅ Using cached NLCD data: {output_filename}")
            return str(output_path)
        
        west, south = lower_left
        east, north = upper_right

        # Calculate area size
        width_km, height_km = self._calculate_dimensions_km(lower_left, upper_right)
        area_km2 = width_km * height_km

        product_info = self.PRODUCTS[product]

        print(f"\n{'='*60}")
        print(f"NLCD {product_info['description']} Data Request")
        print(f"Area: {width_km:.1f} km × {height_km:.1f} km ({area_km2:.0f} km²)")
        print(f"Bounds: ({west:.4f}, {south:.4f}) to ({east:.4f}, {north:.4f})")
        print(f"{'='*60}\n")

        # CONUS landcover: crop it from the locally-cached Source
        # Cooperative COG (see SOURCE_COOP_LANDCOVER_URL) rather than
        # querying MRLC's WCS - no tiling needed either way, a windowed
        # read has no size limit. PR landcover and every other product
        # (tree_canopy) fall through to the WCS path below unchanged.
        if product == 'landcover' and self._get_region(lower_left, upper_right) == 'CONUS':
            try:
                return self._fetch_landcover_from_cog(lower_left, upper_right, str(output_path))
            except Exception as e:
                print(f"   ⚠️  Source Cooperative COG fetch failed ({e}) - falling back to MRLC WCS...")

        # Determine if we need tiling
        if width_km <= self.tile_size_km and height_km <= self.tile_size_km:
            print(f"Single tile sufficient (< {self.tile_size_km}km)")
            return self._fetch_single_tile(lower_left, upper_right, str(output_path), product)
        else:
            print(f"Area requires tiling (> {self.tile_size_km}km)")
            return self._fetch_tiled(lower_left, upper_right, str(output_path), product)
    
    def _get_region(self, lower_left, upper_right):
        """
        Determine which MRLC region a bbox falls in, based on its center point.

        Returns:
            str: 'PR' or 'CONUS'
        """
        center_lon = (lower_left[0] + upper_right[0]) / 2
        center_lat = (lower_left[1] + upper_right[1]) / 2

        b = self.PR_BOUNDS
        if b['west'] <= center_lon <= b['east'] and b['south'] <= center_lat <= b['north']:
            return 'PR'
        return 'CONUS'

    def _ensure_source_coop_landcover_cached(self):
        """
        Downloads the full CONUS NLCD landcover COG from Source Cooperative
        to a shared local cache (~1.4GB, one-time per machine) if it isn't
        there already, then returns its local path. Every AOI request after
        that crops this local file directly with rasterio - no network call
        at all, unlike MRLC's WCS which is queried fresh every time.

        Deliberately NOT read directly over HTTPS via rasterio/GDAL's own
        vsicurl (which would avoid downloading the whole file) - on this
        machine, GDAL's bundled curl only has the schannel SSL backend
        available, which fails to validate this host's certificate chain
        (CERT_TRUST_IS_PARTIAL_CHAIN) even though the exact same host
        validates fine through Python's requests + truststore (used here,
        and everywhere else in this app's fetchers - see the module-level
        truststore.inject_into_ssl() call). Downloading once with requests
        and reading the local file afterward sidesteps that GDAL-specific
        TLS quirk entirely without weakening certificate verification.
        """
        full_path = self.cache_dir / '_nlcd_source_coop' / f'nlcd-{self.SOURCE_COOP_LANDCOVER_YEAR}-landcover-conus.tif'
        full_path.parent.mkdir(exist_ok=True)

        if full_path.exists():
            return full_path

        tmp_path = full_path.with_suffix('.tif.part')
        url = self.SOURCE_COOP_LANDCOVER_URL

        print(f"Fetching the full CONUS NLCD {self.SOURCE_COOP_LANDCOVER_YEAR} landcover COG from Source Cooperative")
        print(f"(one-time download, ~1.5GB - every AOI after this is a fast local crop, no network call)...")

        max_attempts = 3
        retry_delay = 10  # seconds, doubles each retry
        last_error = None

        for attempt in range(1, max_attempts + 1):
            start_time = time.time()
            try:
                with self.session.get(url, stream=True, timeout=self.timeout) as response:
                    if response.status_code != 200:
                        raise Exception(f"HTTP {response.status_code} fetching {url}")

                    total_bytes = int(response.headers.get('Content-Length', 0))
                    downloaded = 0
                    next_report_pct = 10
                    with open(tmp_path, 'wb') as f:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                f.write(chunk)
                                downloaded += len(chunk)
                                if total_bytes and 100 * downloaded / total_bytes >= next_report_pct:
                                    print(f"   ...{100 * downloaded / total_bytes:.0f}% "
                                          f"({downloaded / (1024**2):.0f} / {total_bytes / (1024**2):.0f} MB)")
                                    next_report_pct += 10

                # Verify it's a valid GeoTIFF before treating it as cached
                with rasterio.open(tmp_path):
                    pass

                os.replace(tmp_path, full_path)
                elapsed = time.time() - start_time
                print(f"   ✅ Downloaded in {elapsed:.0f}s - cached at {full_path}\n")
                return full_path

            except Exception as e:
                last_error = e
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                if attempt < max_attempts:
                    print(f"   ⚠️  Download failed ({e}) - retrying in {retry_delay}s...")
                    time.sleep(retry_delay)
                    retry_delay *= 2

        raise Exception(f"Failed to download Source Cooperative NLCD COG after {max_attempts} attempts: {last_error}")

    def _fetch_landcover_from_cog(self, lower_left, upper_right, output_path):
        """
        Crops the locally-cached full CONUS landcover COG (see
        _ensure_source_coop_landcover_cached) to the requested bbox and
        writes it as its own small GeoTIFF at output_path - same return
        contract as _fetch_single_tile.
        """
        full_path = self._ensure_source_coop_landcover_cached()
        west, south = lower_left
        east, north = upper_right

        print(f"Cropping local NLCD landcover COG to the requested area...")

        with rasterio.open(full_path) as src:
            window = rasterio.windows.from_bounds(west, south, east, north, transform=src.transform)
            fill_value = src.nodata if src.nodata is not None else 0
            data = src.read(1, window=window, boundless=True, fill_value=fill_value)
            out_transform = rasterio.windows.transform(window, src.transform)

            out_meta = {
                'driver': 'GTiff',
                'height': data.shape[0],
                'width': data.shape[1],
                'count': 1,
                'dtype': data.dtype,
                'crs': src.crs,
                'transform': out_transform,
                'nodata': src.nodata,
                'compress': 'lzw',
            }

        with rasterio.open(output_path, 'w', **out_meta) as dst:
            dst.write(data, 1)

        print(f"✅ Cropped landcover: {data.shape} ({data.dtype})")
        print(f"   Saved to: {output_path}\n")

        return output_path

    def _fetch_single_tile(self, lower_left, upper_right, output_path, product):
        """
        Fetch a single tile from MRLC WCS service.

        Args:
            lower_left: (lon, lat) tuple
            upper_right: (lon, lat) tuple
            output_path: Full path for output file
            product: NLCD product type

        Returns:
            str: Path to downloaded file
        """
        west, south = lower_left
        east, north = upper_right

        product_info = self.PRODUCTS[product]
        region = self._get_region(lower_left, upper_right)
        if region not in product_info['layers']:
            raise ValueError(
                f"No MRLC '{product}' layer available for region '{region}'. "
                f"Available regions: {list(product_info['layers'].keys())}"
            )
        layer_name = product_info['layers'][region]

        # Calculate required pixel dimensions for ~30m resolution
        avg_lat = (south + north) / 2
        meters_per_deg_lon = 111320 * np.cos(np.radians(avg_lat))
        meters_per_deg_lat = 111320
        
        width_pixels = int((east - west) * meters_per_deg_lon / self.resolution_m)
        height_pixels = int((north - south) * meters_per_deg_lat / self.resolution_m)
        
        # Clamp to service limits
        width_pixels = min(width_pixels, self.max_pixels_per_tile)
        height_pixels = min(height_pixels, self.max_pixels_per_tile)
        
        print(f"Requesting {width_pixels} × {height_pixels} pixels (~30m resolution)")
        
        # Build WCS GetCoverage request parameters
        # Using WCS 1.0.0 for broader compatibility
        params = {
            'SERVICE': 'WCS',
            'VERSION': '1.0.0',
            'REQUEST': 'GetCoverage',
            'COVERAGE': layer_name,
            'CRS': 'EPSG:4326',
            'BBOX': f"{west},{south},{east},{north}",
            'WIDTH': width_pixels,
            'HEIGHT': height_pixels,
            'FORMAT': 'GeoTIFF'
        }
        
        # Download, retrying a few times on transient server-side errors
        # (503/502/504 - MRLC's own 503 page calls these "maintenance
        # downtime or capacity problems", which usually clear within a
        # minute or two) before giving up.
        retryable_statuses = (502, 503, 504)
        max_attempts = 3
        retry_delay = 5  # seconds, doubles each retry

        for attempt in range(1, max_attempts + 1):
            start_time = time.time()

            try:
                print(f"Connecting to MRLC WCS service..."
                      + (f" (attempt {attempt}/{max_attempts})" if attempt > 1 else ""))
                response = self.session.get(
                    self.base_url,
                    params=params,
                    stream=True,
                    timeout=self.timeout
                )

                if response.status_code != 200:
                    if response.status_code in retryable_statuses and attempt < max_attempts:
                        print(f"   ⚠️  MRLC WCS returned {response.status_code} (likely temporary) - "
                              f"retrying in {retry_delay}s...")
                        time.sleep(retry_delay)
                        retry_delay *= 2
                        continue
                    reason = (
                        "the service is temporarily unavailable (maintenance or over capacity)"
                        if response.status_code in retryable_statuses
                        else f"HTTP {response.status_code}"
                    )
                    raise Exception(
                        f"MRLC WCS request failed: {reason}. "
                        f"Try again later, or see https://www.mrlc.gov for service status."
                    )

                # Check if response is actually a GeoTIFF
                content_type = response.headers.get('Content-Type', '')
                if 'xml' in content_type.lower() or 'html' in content_type.lower():
                    # Server returned an error in XML/HTML format
                    error_text = response.text[:1000]
                    raise Exception(f"Server returned error instead of GeoTIFF:\n{error_text}")

                # Write to file
                print(f"Downloading...")
                with open(output_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=65536):  # 64KB chunks
                        if chunk:
                            f.write(chunk)

                elapsed = time.time() - start_time
                file_size_mb = os.path.getsize(output_path) / (1024 * 1024)

                # Verify the file is a valid GeoTIFF
                try:
                    with rasterio.open(output_path) as verify:
                        print(f"✅ Downloaded in {elapsed:.1f}s ({file_size_mb:.1f} MB)")
                        print(f"   Dimensions: {verify.width} × {verify.height} pixels")
                        print(f"   Saved to: {output_path}\n")
                except rasterio.errors.RasterioIOError:
                    # File is not a valid GeoTIFF
                    os.remove(output_path)
                    raise Exception("Server returned invalid GeoTIFF. Try reducing area size.")

                return output_path

            except requests.exceptions.Timeout:
                if attempt < max_attempts:
                    print(f"   ⚠️  MRLC WCS request timed out - retrying in {retry_delay}s...")
                    time.sleep(retry_delay)
                    retry_delay *= 2
                    continue
                raise Exception("MRLC WCS request timed out. Try reducing area size or check internet connection.")
            except requests.exceptions.RequestException as e:
                if attempt < max_attempts:
                    print(f"   ⚠️  Network error ({e}) - retrying in {retry_delay}s...")
                    time.sleep(retry_delay)
                    retry_delay *= 2
                    continue
                raise Exception(f"Network error downloading NLCD data: {e}")
    
    def _fetch_tiled(self, lower_left, upper_right, output_path, product):
        """
        Fetch large area using multiple tiles, then merge.
        
        Args:
            lower_left: (lon, lat) tuple
            upper_right: (lon, lat) tuple
            output_path: Full path for merged output file
            product: NLCD product type
        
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
                    tile['path'],
                    product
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
        
        print(f"✅ Final NLCD data saved: {output_path}\n")
        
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
    
    def clear_cache(self, product=None):
        """
        Clear cached NLCD files.
        
        Args:
            product: If specified, only clear this product type. Otherwise clear all.
        """
        count = 0
        
        if product:
            pattern = f'AOI_NLCD_{product.upper()}*.tif'
        else:
            pattern = 'AOI_NLCD_*.tif'
        
        for file in self.cache_dir.glob(pattern):
            file.unlink()
            count += 1
        
        print(f"Cleared {count} cached NLCD files")
        return count


# NLCD Land Cover Classification Codes
NLCD_CLASSES = {
    0: 'Unclassified',
    11: 'Open Water',
    12: 'Perennial Ice/Snow',
    21: 'Developed, Open Space',
    22: 'Developed, Low Intensity',
    23: 'Developed, Medium Intensity',
    24: 'Developed, High Intensity',
    31: 'Barren Land (Rock/Sand/Clay)',
    41: 'Deciduous Forest',
    42: 'Evergreen Forest',
    43: 'Mixed Forest',
    52: 'Shrub/Scrub',
    71: 'Grassland/Herbaceous',
    81: 'Pasture/Hay',
    82: 'Cultivated Crops',
    90: 'Woody Wetlands',
    95: 'Emergent Herbaceous Wetlands'
}


# Example usage
if __name__ == '__main__':
    """Test the NLCD fetcher."""
    
    print("Testing NLCD Fetcher\n")
    
    fetcher = NLCDFetcher(cache_dir='test_nlcd')
    
    # Test 1: Small area - Land Cover
    print("\n" + "="*60)
    print("TEST 1: Small area land cover (Asheville, NC)")
    print("="*60)
    
    lower_left = (-82.57, 35.58)
    upper_right = (-82.53, 35.62)
    
    try:
        result = fetcher.fetch_nlcd(
            lower_left,
            upper_right,
            'test_asheville_landcover.tif',
            product='landcover'
        )
        print(f"SUCCESS: {result}")
        
        # Print some statistics
        with rasterio.open(result) as src:
            data = src.read(1)
            unique_values = np.unique(data[data != 0])  # Exclude nodata
            print(f"\nFound {len(unique_values)} land cover classes:")
            for val in unique_values:
                count = np.sum(data == val)
                percent = 100 * count / data.size
                class_name = NLCD_CLASSES.get(int(val), 'Unknown')
                print(f"  {int(val):2d}: {class_name:30s} ({percent:5.1f}%)")
                
    except Exception as e:
        print(f"FAILED: {e}")
    
    # Test 2: Tree Canopy
    print("\n" + "="*60)
    print("TEST 2: Tree canopy cover")
    print("="*60)
    
    try:
        result = fetcher.fetch_nlcd(
            lower_left,
            upper_right,
            'test_asheville_canopy.tif',
            product='tree_canopy'
        )
        print(f"SUCCESS: {result}")
        
        # Print statistics
        with rasterio.open(result) as src:
            data = src.read(1)
            valid_data = data[data != 255]  # Exclude nodata
            if len(valid_data) > 0:
                print(f"\nTree Canopy Statistics:")
                print(f"  Mean: {np.mean(valid_data):.1f}%")
                print(f"  Median: {np.median(valid_data):.1f}%")
                print(f"  Max: {np.max(valid_data):.1f}%")
                
    except Exception as e:
        print(f"FAILED: {e}")
    
    # Test 3: Tree Height
    print("\n" + "="*60)
    print("TEST 3: Tree canopy height")
    print("="*60)
    
    try:
        result = fetcher.fetch_nlcd(
            lower_left,
            upper_right,
            'test_asheville_height.tif',
            product='tree_height'
        )
        print(f"SUCCESS: {result}")
        
        # Print statistics
        with rasterio.open(result) as src:
            data = src.read(1)
            valid_data = data[data != 255]  # Exclude nodata
            if len(valid_data) > 0:
                print(f"\nTree Height Statistics:")
                print(f"  Mean: {np.mean(valid_data):.1f} m")
                print(f"  Median: {np.median(valid_data):.1f} m")
                print(f"  Max: {np.max(valid_data):.1f} m")
                
    except Exception as e:
        print(f"FAILED: {e}")
    
    print("\n" + "="*60)
    print("All tests complete!")
    print("="*60)