"""
Census Fetcher using Census Bureau API
=======================================

Fetches census block data with population and returns as GeoDataFrame.

Uses Census Bureau API for both population data and geometries:
- Census API: Population counts by block
- TIGERweb REST API: Block geometries (GeoJSON)

Returns exact census block boundaries without rasterization,
providing accurate population density values for FEMA compliance
and other spatial analyses.
"""

import os
import time
import json
import requests
import numpy as np
from pathlib import Path
from shapely.geometry import shape, box
import geopandas as gpd
import pickle

import config
import truststore
# Makes requests' TLS verification defer to the OS certificate store rather
# than Python's bundled certifi list - some environments (e.g. antivirus
# HTTPS-scanning, which re-signs traffic with a root cert Windows trusts but
# certifi doesn't know about) otherwise break every HTTPS request here with
# SSLCertVerificationError. Safe to call more than once if other fetcher
# modules also call it. See foliage_attenuation_design_spec.md.
truststore.inject_into_ssl()


# State FIPS code to name mapping (used as fallback if API doesn't return state name)
STATE_FIPS_TO_NAME = {
    '01': 'Alabama', '02': 'Alaska', '04': 'Arizona', '05': 'Arkansas',
    '06': 'California', '08': 'Colorado', '09': 'Connecticut', '10': 'Delaware',
    '11': 'District of Columbia', '12': 'Florida', '13': 'Georgia', '15': 'Hawaii',
    '16': 'Idaho', '17': 'Illinois', '18': 'Indiana', '19': 'Iowa',
    '20': 'Kansas', '21': 'Kentucky', '22': 'Louisiana', '23': 'Maine',
    '24': 'Maryland', '25': 'Massachusetts', '26': 'Michigan', '27': 'Minnesota',
    '28': 'Mississippi', '29': 'Missouri', '30': 'Montana', '31': 'Nebraska',
    '32': 'Nevada', '33': 'New Hampshire', '34': 'New Jersey', '35': 'New Mexico',
    '36': 'New York', '37': 'North Carolina', '38': 'North Dakota', '39': 'Ohio',
    '40': 'Oklahoma', '41': 'Oregon', '42': 'Pennsylvania', '44': 'Rhode Island',
    '45': 'South Carolina', '46': 'South Dakota', '47': 'Tennessee', '48': 'Texas',
    '49': 'Utah', '50': 'Vermont', '51': 'Virginia', '53': 'Washington',
    '54': 'West Virginia', '55': 'Wisconsin', '56': 'Wyoming',
    '72': 'Puerto Rico', '78': 'Virgin Islands'
}


class CensusFetcherAPI:
    """
    Fetches census block data from Census Bureau API and returns as GeoDataFrame.
    
    Provides exact census block boundaries with population density for spatial analysis.
    Uses R-tree spatial indexing for efficient point-in-polygon queries.
    """
    
    def __init__(self, cache_dir='tiffFiles'):
        """
        Initialize the Census fetcher.
        
        Args:
            cache_dir: Directory for caching downloaded census data (pickle files)
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)
        
        # Census API endpoints
        self.census_api_base = "https://api.census.gov/data"
        
        # Census year
        self.census_year = "2020"
        self.dataset = "dec/pl"
        
        # Create a session for connection reuse
        self.session = requests.Session()
        self.timeout = 120
    
    
    def fetch_census_geodataframe(self, lower_left, upper_right, cache_filename=None):
        """
        Fetch census block population data and return as GeoDataFrame.
        
        This is the preferred method for FEMA compliance calculations as it
        provides exact census block boundaries without rasterization artifacts.
        
        Args:
            lower_left: (lon, lat) tuple for southwest corner
            upper_right: (lon, lat) tuple for northeast corner
            cache_filename: Optional filename for caching (pickle format, e.g., 'census.pkl')
        
        Returns:
            geopandas.GeoDataFrame: Census blocks with columns:
                - geometry: Block boundary polygon (Shapely Polygon)
                - geoid: 15-digit census block ID
                - population: Number of people
                - density: People per square mile
                - area_land_sqm: Land area in square meters
                - area_water_sqm: Water area in square meters
                - state_name: State name (e.g., "North Carolina")
                - county_name: County name (e.g., "Buncombe")
                - state_fips: State FIPS code (2 digits)
                - county_fips: County FIPS code (3 digits)
        """
        # Check cache if filename provided
        if cache_filename:
            cache_path = self.cache_dir / cache_filename
            if cache_path.exists():
                print(f"✅ Using cached census GeoDataFrame: {cache_filename}")
                with open(cache_path, 'rb') as f:
                    return pickle.load(f)
        
        west, south = lower_left
        east, north = upper_right
        
        # Calculate area size
        width_km, height_km = self._calculate_dimensions_km(lower_left, upper_right)
        area_km2 = width_km * height_km
        
        print(f"\n{'='*60}")
        print(f"Census Population Density Request (GeoDataFrame)")
        print(f"Area: {width_km:.1f} km × {height_km:.1f} km ({area_km2:.0f} km²)")
        print(f"Bounds: ({west:.4f}, {south:.4f}) to ({east:.4f}, {north:.4f})")
        print(f"{'='*60}\n")
        
        # Step 1: Determine state/county from center point
        print("Step 1: Determining location...")
        center_lon = (west + east) / 2
        center_lat = (south + north) / 2
        
        state_fips, county_fips, state_name, county_name = self._geocode_point(center_lon, center_lat)
        
        if not state_fips or not county_fips:
            raise Exception(
                "Could not determine state/county from coordinates. "
                "The geocoding API may be unavailable."
            )
        
        print(f"   State: {state_name} ({state_fips})")
        print(f"   County: {county_name} ({county_fips})")
        
        # Step 2: Fetch all blocks for this county with population
        print("\nStep 2: Fetching census blocks and population data...")
        blocks = self._fetch_blocks_with_population(
            state_fips, county_fips, state_name, county_name, lower_left, upper_right
        )
        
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
        
        # Step 4: Convert to GeoDataFrame
        print("\nStep 4: Creating GeoDataFrame with spatial index...")
        gdf = gpd.GeoDataFrame(blocks, crs='EPSG:4326')
        
        # GeoDataFrame automatically builds spatial index on first spatial query
        # Force index creation now for performance
        _ = gdf.sindex
        
        print(f"✅ Census GeoDataFrame created: {len(gdf)} blocks")
        print(f"   Spatial index: R-tree with {len(gdf)} geometries\n")
        
        # Cache if filename provided
        if cache_filename:
            cache_path = self.cache_dir / cache_filename
            with open(cache_path, 'wb') as f:
                pickle.dump(gdf, f)
            print(f"   Cached to: {cache_path}\n")
        
        return gdf
    
    def _geocode_point(self, lon, lat):
        """
        Get state and county FIPS codes and names from coordinates.
        
        Returns:
            tuple: (state_fips, county_fips, state_name, county_name) or (None, None, None, None)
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
                return None, None, None, None
            
            data = response.json()
            
            if 'result' in data and 'geographies' in data['result']:
                geographies = data['result']['geographies']
                
                # Try Census Blocks first
                if 'Census Blocks' in geographies and len(geographies['Census Blocks']) > 0:
                    block = geographies['Census Blocks'][0]
                    state_fips = block.get('STATE')
                    county_fips = block.get('COUNTY')
                    # Try multiple possible field names for state name
                    state_name = block.get('STATE_NAME') or block.get('STATENAME') or block.get('STATE NAME')
                    # Fallback to lookup dictionary if API doesn't provide name
                    if not state_name and state_fips:
                        state_name = STATE_FIPS_TO_NAME.get(state_fips, 'Unknown')
                    county_name = block.get('COUNTY_NAME') or block.get('COUNTYNAME') or block.get('NAME') or 'Unknown'
                    return state_fips, county_fips, state_name, county_name
                
                # Fallback to Counties
                if 'Counties' in geographies and len(geographies['Counties']) > 0:
                    county = geographies['Counties'][0]
                    state_fips = county.get('STATE')
                    county_fips = county.get('COUNTY')
                    # Try multiple possible field names
                    state_name = county.get('STATE_NAME') or county.get('STATENAME') or county.get('STATE NAME')
                    # Fallback to lookup dictionary
                    if not state_name and state_fips:
                        state_name = STATE_FIPS_TO_NAME.get(state_fips, 'Unknown')
                    county_name = county.get('NAME') or county.get('COUNTY_NAME') or county.get('COUNTYNAME') or 'Unknown'
                    return state_fips, county_fips, state_name, county_name
            
            return None, None, None, None
            
        except Exception as e:
            print(f"   Warning: Geocoding failed: {e}")
            return None, None, None, None
    
    def _fetch_blocks_with_population(self, state_fips, county_fips, state_name, county_name, lower_left, upper_right):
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
        if config.CENSUS_API_KEY:
            params['key'] = config.CENSUS_API_KEY

        print(f"   Querying Census API for population data...")

        try:
            response = self.session.get(url, params=params, timeout=self.timeout)

            if response.status_code != 200:
                raise Exception(f"Census API error: {response.status_code}")

            if 'missing_key' in response.url or not response.text.strip().startswith(('[', '{')):
                raise Exception(
                    "Census API requires a free API key (config.CENSUS_API_KEY is not set). "
                    "Sign up at https://api.census.gov/data/key_signup.html and add the key to config.py."
                )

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
                state_fips, county_fips, state_name, county_name, blocks_data, lower_left, upper_right
            )
            
            return blocks_with_geom
            
        except Exception as e:
            raise Exception(f"Error fetching census data: {e}")
    
    def _fetch_block_geometries(self, state_fips, county_fips, state_name, county_name, blocks_data, lower_left, upper_right):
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
            zero_pop_blocks = 0 

            for feature in features:
                props = feature['properties']
                geoid = props.get('GEOID')
                
                if not geoid:
                    continue
                
                # Check if this GEOID is in our population data and if it isn't, assume zero population
                if geoid in pop_lookup:
                    population = pop_lookup[geoid]
                    matched += 1
                else:
                    population = 0  # Assume zero population
                    zero_pop_blocks += 1
                            
                geom = shape(feature['geometry'])
                
                blocks.append({
                    'geoid': geoid,
                    'geometry': geom,
                    'population': population,
                    'area_land_sqm': float(props.get('AREALAND', 0)),
                    'area_water_sqm': float(props.get('AREAWATER', 0)),
                    'density': 0.0,  # Will be calculated
                    'state_name': state_name,
                    'county_name': county_name,
                    'state_fips': state_fips,
                    'county_fips': county_fips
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
    print("Testing GeoDataFrame-based Census Fetcher\n")
    
    fetcher = CensusFetcherAPI(cache_dir='test_census_api')
    
    # Asheville, NC
    lower_left = (-82.57, 35.58)
    upper_right = (-82.53, 35.62)
    
    try:
        gdf = fetcher.fetch_census_geodataframe(
            lower_left,
            upper_right,
            cache_filename='test_asheville.pkl'
        )
        
        print(f"\n✅ SUCCESS: Loaded {len(gdf)} census blocks")
        print(f"\nGeoDataFrame columns: {list(gdf.columns)}")
        print(f"\nFirst few blocks:")
        print(gdf[['geoid', 'population', 'density']].head())
        
        # FEMA Threshold Analysis
        high_density = len(gdf[gdf['density'] >= 2000])
        low_density = len(gdf[(gdf['density'] > 0) & (gdf['density'] < 2000)])
        
        print(f"\nFEMA Threshold Analysis:")
        print(f"  High density blocks (≥2000/sq mi): {high_density}")
        print(f"  Low density blocks (<2000/sq mi):  {low_density}")
        
        # Test point-in-polygon query
        from shapely.geometry import Point
        test_point = Point(-82.55, 35.60)
        
        # Find which block contains this point
        matches = gdf[gdf.contains(test_point)]
        if not matches.empty:
            block = matches.iloc[0]
            print(f"\nTest point query at (-82.55, 35.60):")
            print(f"  Block GEOID: {block['geoid']}")
            print(f"  Population: {block['population']}")
            print(f"  Density: {block['density']:.1f} people/sq mi")
        else:
            print(f"\nTest point at (-82.55, 35.60) not in any census block")
        
    except Exception as e:
        print(f"\n❌ FAILED: {e}")
        import traceback
        traceback.print_exc()