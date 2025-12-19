"""
Alternative Census Fetcher using Census Cartographic Boundary API
==================================================================

This version avoids downloading large TIGER/Line shapefiles by using
the Census Bureau's Cartographic Boundary Files API which provides
simplified geometries suitable for mapping.

Advantages:
- Smaller file sizes (cartographic boundaries vs detailed TIGER/Line)
- Faster downloads
- Direct GeoJSON support (no shapefile parsing needed)

Trade-off:
- Slightly less detailed boundaries (but sufficient for 10m rasterization)
"""

import os
import time
import json
import requests
import numpy as np
import rasterio
from rasterio.transform import from_bounds
from rasterio.features import rasterize
from pathlib import Path
from shapely.geometry import shape, box


class CensusFetcherAPI:
    """
    Alternative fetcher using Census API for geometries instead of TIGER/Line shapefiles.
    """
    
    def __init__(self, cache_dir='tiffFiles', resolution_m=10):
        """
        Initialize the Census fetcher.
        
        Args:
            cache_dir: Directory for caching downloaded/rasterized data
            resolution_m: Target raster resolution in meters (default 10m)
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)
        
        self.resolution_m = resolution_m
        
        # Census API endpoints
        self.census_api_base = "https://api.census.gov/data"
        
        # Census year
        self.census_year = "2020"
        self.dataset = "dec/pl"
        
        # Create a session for connection reuse
        self.session = requests.Session()
        self.timeout = 120
    
    def fetch_population_density(self, lower_left, upper_right, output_filename):
        """
        Fetch census block population data and create density raster.
        
        Uses Census API for both geometries and population data.
        
        Args:
            lower_left: (lon, lat) tuple for southwest corner
            upper_right: (lon, lat) tuple for northeast corner
            output_filename: Filename for output GeoTIFF
        
        Returns:
            str: Full path to the cached/generated density raster
        """
        output_path = self.cache_dir / output_filename
        
        # Check cache first
        if output_path.exists():
            print(f"✅ Using cached census density data: {output_filename}")
            return str(output_path)
        
        west, south = lower_left
        east, north = upper_right
        
        # Calculate area size
        width_km, height_km = self._calculate_dimensions_km(lower_left, upper_right)
        area_km2 = width_km * height_km
        
        print(f"\n{'='*60}")
        print(f"Census Population Density Request (API Method)")
        print(f"Area: {width_km:.1f} km × {height_km:.1f} km ({area_km2:.0f} km²)")
        print(f"Bounds: ({west:.4f}, {south:.4f}) to ({east:.4f}, {north:.4f})")
        print(f"{'='*60}\n")
        
        # Step 1: Determine state/county from center point
        print("Step 1: Determining location...")
        center_lon = (west + east) / 2
        center_lat = (south + north) / 2
        
        state_fips, county_fips = self._geocode_point(center_lon, center_lat)
        
        if not state_fips or not county_fips:
            raise Exception(
                "Could not determine state/county from coordinates. "
                "The geocoding API may be unavailable."
            )
        
        print(f"   State: {state_fips}, County: {county_fips}")
        
        # Step 2: Fetch all blocks for this county with population
        print("\nStep 2: Fetching census blocks and population data...")
        blocks = self._fetch_blocks_with_population(state_fips, county_fips, lower_left, upper_right)
        
        if not blocks:
            raise Exception("No census blocks found in study area")
        
        print(f"   ✅ Retrieved {len(blocks)} census blocks")
        
        # Step 3: Calculate population density
        print("\nStep 3: Calculating population densities...")
        self._calculate_densities(blocks)
        
        densities = [b['density'] for b in blocks if b['density'] > 0]
        if densities:
            print(f"   Mean: {np.mean(densities):.1f} people/sq mi")
            print(f"   Max: {np.max(densities):.1f} people/sq mi")
            print(f"   Blocks with population: {len(densities)}/{len(blocks)}")
        
        # Step 4: Rasterize to 10m grid
        print(f"\nStep 4: Rasterizing to {self.resolution_m}m grid...")
        self._rasterize_density(blocks, lower_left, upper_right, str(output_path))
        
        print(f"✅ Census density raster saved: {output_path}\n")
        
        return str(output_path)
    
    def _geocode_point(self, lon, lat):
        """
        Get state and county FIPS codes from coordinates.
        
        Returns:
            tuple: (state_fips, county_fips) or (None, None)
        """
        url = "https://geocoding.geo.census.gov/geocoder/geographies/coordinates"
        
        params = {
            'x': lon,
            'y': lat,
            'benchmark': 'Public_AR_Current',
            'vintage': 'Current_Current',
            'format': 'json'
        }
        
        try:
            response = self.session.get(url, params=params, timeout=30)
            
            if response.status_code != 200:
                return None, None
            
            data = response.json()
            
            if 'result' in data and 'geographies' in data['result']:
                geographies = data['result']['geographies']
                
                # Try Census Blocks first
                if 'Census Blocks' in geographies and len(geographies['Census Blocks']) > 0:
                    block = geographies['Census Blocks'][0]
                    return block.get('STATE'), block.get('COUNTY')
                
                # Fallback to Counties
                if 'Counties' in geographies and len(geographies['Counties']) > 0:
                    county = geographies['Counties'][0]
                    return county.get('STATE'), county.get('COUNTY')
            
            return None, None
            
        except Exception as e:
            print(f"   Warning: Geocoding failed: {e}")
            return None, None
    
    def _fetch_blocks_with_population(self, state_fips, county_fips, lower_left, upper_right):
        """
        Fetch census blocks with population for a county, filtered to bounding box.
        
        Uses Census API which returns GEOIDs. We then need to get geometries
        from the Cartographic Boundary Files API.
        
        Returns:
            list: List of dicts with 'geometry', 'population', and area info
        """
        # First, get all block GEOIDs and populations for the county
        url = f"{self.census_api_base}/{self.census_year}/{self.dataset}"
        
        params = {
            'get': 'P1_001N,GEO_ID',  # Population and geographic ID
            'for': 'block:*',
            'in': f'state:{state_fips} county:{county_fips}'
        }
        
        print(f"   Querying Census API for population data...")
        
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            
            if response.status_code != 200:
                raise Exception(f"Census API error: {response.status_code}")
            
            data = response.json()
            
            if len(data) < 2:
                return []
            
            headers = data[0]
            rows = data[1:]
            
            print(f"   Retrieved {len(rows)} census blocks from API")
            
            # Parse the data - build GEOID from components
            blocks_data = []
            
            # Check if we have component columns
            has_components = all(col in headers for col in ['state', 'county', 'tract', 'block'])
            
            if has_components:
                # Build GEOID from state+county+tract+block
                state_idx = headers.index('state')
                county_idx = headers.index('county')
                tract_idx = headers.index('tract')
                block_idx = headers.index('block')
                pop_idx = headers.index('P1_001N')
                
                for row in rows:
                    # GEOID format: SSCCCTTTTTTBBBB (15 digits)
                    # SS = state (2), CCC = county (3), TTTTTT = tract (6), BBBB = block (4)
                    geoid = f"{row[state_idx]}{row[county_idx]}{row[tract_idx]}{row[block_idx]}"
                    population = int(row[pop_idx])
                    
                    blocks_data.append({
                        'geoid': geoid,
                        'population': population
                    })
                
                print(f"   Built GEOIDs from components: state+county+tract+block")
            else:
                # Fallback: parse GEO_ID field
                geo_id_idx = headers.index('GEO_ID')
                pop_idx = headers.index('P1_001N')
                
                for row in rows:
                    geo_id = row[geo_id_idx]
                    
                    # Handle different GEO_ID formats
                    if geo_id.startswith('1000000US'):
                        geoid = geo_id[9:]  # Strip '1000000US' prefix
                    elif geo_id.startswith('1400000US'):
                        geoid = geo_id[9:]  # Strip '1400000US' prefix
                    elif len(geo_id) == 15:
                        geoid = geo_id
                    else:
                        continue
                    
                    population = int(row[pop_idx])
                    
                    blocks_data.append({
                        'geoid': geoid,
                        'population': population
                    })
            
            print(f"   Parsed {len(blocks_data)} blocks with data")
            if blocks_data:
                print(f"   Sample GEOIDs: {[b['geoid'] for b in blocks_data[:3]]}")
            
            # Now fetch geometries from TIGERweb REST API
            # This is faster than downloading shapefiles
            print(f"   Fetching block geometries from TIGERweb API...")
            blocks_with_geom = self._fetch_block_geometries(
                state_fips, county_fips, blocks_data, lower_left, upper_right
            )
            
            return blocks_with_geom
            
        except Exception as e:
            raise Exception(f"Error fetching census data: {e}")
    
    def _fetch_block_geometries(self, state_fips, county_fips, blocks_data, lower_left, upper_right):
        """
        Fetch geometries for census blocks using TIGERweb REST API.
        
        This uses a spatial query which is much faster than downloading shapefiles.
        """
        west, south = lower_left
        east, north = upper_right
        
        # TIGERweb REST API endpoint for 2020 census blocks
        url = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_Census2020/MapServer/10/query"
        
        params = {
            'geometry': f"{west},{south},{east},{north}",
            'geometryType': 'esriGeometryEnvelope',
            'inSR': '4326',  # CRITICAL: Must specify input spatial reference (WGS84)
            'spatialRel': 'esriSpatialRelIntersects',
            'outFields': 'GEOID,AREALAND,AREAWATER',
            'returnGeometry': 'true',
            'f': 'geojson'
        }
        
        print(f"   TIGERweb query parameters:")
        print(f"     Bounding box: ({west}, {south}) to ({east}, {north})")
        print(f"     Total blocks with population data: {len(blocks_data)}")
        
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            
            if response.status_code != 200:
                raise Exception(f"TIGERweb API error: {response.status_code}")
            
            geojson = response.json()
            
            if 'features' not in geojson:
                print(f"   ⚠️  No 'features' in TIGERweb response")
                print(f"   Response keys: {list(geojson.keys())}")
                return []
            
            features = geojson['features']
            print(f"   Retrieved {len(features)} block geometries from TIGERweb")
            
            if len(features) == 0:
                print(f"   ⚠️  TIGERweb returned 0 geometries for this bounding box")
                print(f"   This might indicate the area is outside census coverage")
                return []
            
            # Show sample GEOIDs from TIGERweb
            sample_geoids = [f['properties'].get('GEOID') for f in features[:5]]
            print(f"   Sample GEOIDs from TIGERweb: {sample_geoids}")
            
            # Create lookup dict for population
            pop_lookup = {b['geoid']: b['population'] for b in blocks_data}
            
            # Show sample GEOIDs from population data
            sample_pop_geoids = list(pop_lookup.keys())[:5]
            print(f"   Sample GEOIDs from population data: {sample_pop_geoids}")
            
            # Combine geometries with population
            blocks = []
            matched = 0
            unmatched_geoids = []
            
            for feature in features:
                props = feature['properties']
                geoid = props.get('GEOID')
                
                if not geoid:
                    continue
                
                if geoid not in pop_lookup:
                    unmatched_geoids.append(geoid)
                    continue
                
                matched += 1
                geom = shape(feature['geometry'])
                
                blocks.append({
                    'geoid': geoid,
                    'geometry': geom,
                    'population': pop_lookup[geoid],
                    'area_land_sqm': float(props.get('AREALAND', 0)),
                    'area_water_sqm': float(props.get('AREAWATER', 0)),
                    'density': 0.0  # Will be calculated
                })
            
            print(f"   Matched {matched} blocks with population data")
            
            if unmatched_geoids:
                print(f"   ⚠️  {len(unmatched_geoids)} geometries had no population match")
                print(f"   Sample unmatched GEOIDs: {unmatched_geoids[:5]}")
            
            if matched == 0:
                print(f"   ❌ No blocks matched between geometry and population data!")
                print(f"   This suggests GEOID format mismatch between sources")
            
            return blocks
            
        except Exception as e:
            raise Exception(f"Error fetching geometries: {e}")
    
    def _calculate_densities(self, blocks):
        """Calculate population density for each block (people per sq mile)."""
        for block in blocks:
            area_sqm = block.get('area_land_sqm', 0)
            
            if area_sqm == 0:
                block['density'] = 0.0
                continue
            
            area_sqmi = area_sqm / 2589988.11  # sq meters to sq miles
            population = block.get('population', 0)
            
            block['density'] = population / area_sqmi if area_sqmi > 0 else 0.0
    
    def _rasterize_density(self, blocks, lower_left, upper_right, output_path):
        """Rasterize census blocks with density values to a GeoTIFF."""
        west, south = lower_left
        east, north = upper_right
        
        # Calculate raster dimensions
        avg_lat = (south + north) / 2
        meters_per_deg_lon = 111320 * np.cos(np.radians(avg_lat))
        meters_per_deg_lat = 111320
        
        width_pixels = int((east - west) * meters_per_deg_lon / self.resolution_m)
        height_pixels = int((north - south) * meters_per_deg_lat / self.resolution_m)
        
        print(f"   Raster dimensions: {width_pixels} × {height_pixels} pixels")
        
        # Create transform
        transform = from_bounds(west, south, east, north, width_pixels, height_pixels)
        
        # Prepare shapes for rasterization
        shapes = [
            (block['geometry'], block['density'])
            for block in blocks
            if block['density'] > 0
        ]
        
        if not shapes:
            print("   Warning: No blocks with population")
            density_array = np.zeros((height_pixels, width_pixels), dtype=np.float32)
        else:
            print(f"   Rasterizing {len(shapes)} populated blocks...")
            density_array = rasterize(
                shapes,
                out_shape=(height_pixels, width_pixels),
                transform=transform,
                fill=0,
                dtype=np.float32,
                all_touched=False
            )
        
        # Write to GeoTIFF
        profile = {
            'driver': 'GTiff',
            'dtype': np.float32,
            'width': width_pixels,
            'height': height_pixels,
            'count': 1,
            'crs': 'EPSG:4326',
            'transform': transform,
            'compress': 'lzw',
            'nodata': -9999.0
        }
        
        with rasterio.open(output_path, 'w', **profile) as dst:
            dst.write(density_array, 1)
            
            # Add metadata
            dst.update_tags(
                DATA_SOURCE='US Census Bureau',
                CENSUS_YEAR=self.census_year,
                METHOD='Census API + TIGERweb geometries',
                RESOLUTION_METERS=str(self.resolution_m),
                UNITS='people per square mile',
                CREATION_DATE=time.strftime('%Y-%m-%d %H:%M:%S')
            )
        
        # Report statistics
        with rasterio.open(output_path) as verify:
            data = verify.read(1)
            populated = data[data > 0]
            
            file_size_mb = os.path.getsize(output_path) / (1024 * 1024)
            
            print(f"   ✅ Rasterization complete")
            print(f"   File size: {file_size_mb:.1f} MB")
            
            if len(populated) > 0:
                print(f"   Density range: {np.min(populated):.1f} to {np.max(populated):.1f} people/sq mi")
    
    def _calculate_dimensions_km(self, lower_left, upper_right):
        """Calculate bounding box dimensions in kilometers."""
        west, south = lower_left
        east, north = upper_right
        
        avg_lat = (south + north) / 2
        meters_per_deg_lon = 111320 * np.cos(np.radians(avg_lat))
        width_km = abs(east - west) * meters_per_deg_lon / 1000
        height_km = abs(north - south) * 111.32
        
        return width_km, height_km


# Example usage
if __name__ == '__main__':
    print("Testing API-based Census Fetcher\n")
    
    fetcher = CensusFetcherAPI(cache_dir='test_census_api')
    
    # Asheville, NC
    lower_left = (-82.57, 35.58)
    upper_right = (-82.53, 35.62)
    
    try:
        result = fetcher.fetch_population_density(
            lower_left,
            upper_right,
            'test_asheville_api.tif'
        )
        
        print(f"\n✅ SUCCESS: {result}")
        
        # Analyze
        with rasterio.open(result) as src:
            data = src.read(1)
            
            high_density = np.sum(data >= 2000)
            low_density = np.sum((data > 0) & (data < 2000))
            
            print(f"\nFEMA Threshold Analysis:")
            print(f"  High density (≥2000/sq mi): {100*high_density/data.size:.1f}%")
            print(f"  Low density (<2000/sq mi):  {100*low_density/data.size:.1f}%")
        
    except Exception as e:
        print(f"\n❌ FAILED: {e}")
        import traceback
        traceback.print_exc()