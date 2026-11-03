"""
Simplified StudyArea_class.py using Direct API Data Sources
============================================================

This version uses direct API access for both elevation (USGS 3DEP) and 
land cover (NLCD) data, eliminating Google Earth Engine dependency.
"""

import os
import numpy as np
import math
from geopy.distance import geodesic
import rasterio
from rasterio.transform import rowcol
from scipy.spatial.distance import euclidean

# Import the direct API fetchers
from USGSElevationFetcher import USGSElevationFetcher
from NLCDFetcher import NLCDFetcher
from CensusFetcherAPI import CensusFetcherAPI
from GLADFetcher import GLADFetcher
from shapely.geometry import Point

def get_study_area_corners(siren_list, PADDING_METERS=10000):
    """
    Calculates the minimum bounding box encompassing all sirens, then expands 
    it by a 10km buffer in all directions.

    Args:
        siren_list (List[Siren]): List of Siren objects.
        PADDING_METERS: Buffer distance in meters (default 10000)

    Returns:
        Tuple[Tuple[float, float], Tuple[float, float]]: 
            (Lower-Left [Lon, Lat], Upper-Right [Lon, Lat])
    """

    from geopy.distance import geodesic

    if not siren_list:
        raise ValueError("Siren list cannot be empty when calculating study area.")
    
    # 1. Determine the Min/Max Lat/Lon of all sirens
    min_lat = min(s.lat for s in siren_list)
    max_lat = max(s.lat for s in siren_list)
    min_lon = min(s.lng for s in siren_list)
    max_lon = max(s.lng for s in siren_list)

    # 2. Find the center of the current extent
    center_lon = (min_lon + max_lon) / 2
    center_lat = (min_lat + max_lat) / 2

    # 3. Calculate expanded bounds using tuples (lat, lon)
    north_point = geodesic(meters=PADDING_METERS).destination((max_lat, center_lon), 0)
    south_point = geodesic(meters=PADDING_METERS).destination((min_lat, center_lon), 180)
    east_point = geodesic(meters=PADDING_METERS).destination((center_lat, max_lon), 90)
    west_point = geodesic(meters=PADDING_METERS).destination((center_lat, min_lon), 270)

    # Round to nearest 0.1 deg to reduce terrain data downloads
    south_point.latitude = math.floor(south_point.latitude * 10) / 10
    north_point.latitude = math.ceil(north_point.latitude * 10) / 10
    
    west_point.longitude = math.floor(west_point.longitude * 10) / 10
    east_point.longitude = math.ceil(east_point.longitude * 10) / 10

    # 5. Assemble Final Corners
    lower_left = (west_point.longitude, south_point.latitude)
    upper_right = (east_point.longitude, north_point.latitude)

    print(f"Study Area calculated: LL={lower_left}, UR={upper_right}")
    return lower_left, upper_right

# --- Global Configuration Constants ---
COORDINATE_PRECISION = 4
FILENAME_SEPARATOR = '__'
FILE_EXTENSION = '.tif'
ELV_BASE_NAME = 'AOI_DEM'
IMP_BASE_NAME = 'AOI_SURF'
TCC_BASE_NAME = 'AOI_TCC'
CHM_BASE_NAME = 'AOI_CHM'
CENSUS_BASE_NAME = 'AOI_CENSUS'

class StudyArea:
    """
    Manages the geographic boundaries, caching status, and data access 
    for a study area defined by a bounding box.
    
    Uses direct API access for all data:
    - USGS 3DEP for 10m elevation
    - MRLC NLCD for 30m land cover, impervious, and tree canopy
    - US Census Bureau for population density (10m rasterized)
    """
        
    def __init__(self, lower_left, upper_right, calcFoliage=False, calcCensus=False,
                 impedance_preset='recommended'):
        """
        Initializes the StudyArea and loads all rasters into memory.

        Args:
            lower_left: Tuple (lon, lat) for southwest corner
            upper_right: Tuple (lon, lat) for northeast corner
            calcFoliage: Boolean, whether to load tree canopy data
            calcCensus: Boolean, whether to load census population density data
            impedance_preset: Name of the ground-impedance preset (see
                helper_files/impedance_presets/ and ImpedancePresetDialog) to
                translate NLCD land-cover into G (ISO9613) / flow resistivity
                (Nord2000) values. Defaults to the built-in 'recommended' preset.
        """
        center_lat = (lower_left[1] + upper_right[1]) / 2
        center_lon = (lower_left[0] + upper_right[0]) / 2
        center = (center_lat, center_lon)

        self.localPath = self._get_platform_safe_path()

        # Store coordinates
        self.lower_left = lower_left
        self.upper_right = upper_right
        self.center = center
        self.impedance_preset = impedance_preset

        # Initialize data fetchers
        self.elevation_fetcher = USGSElevationFetcher(cache_dir=self.localPath)
        self.nlcd_fetcher = NLCDFetcher(cache_dir=self.localPath)
        self.census_fetcher = CensusFetcherAPI(cache_dir=self.localPath)
        self.glad_fetcher = GLADFetcher(cache_dir=self.localPath)

        # Dictionary to store raster metadata and arrays
        self.rasters = {}
        
        # Initialize elevation raster (10m USGS 3DEP)
        self._init_elevation_raster()
        
        # Initialize impedance raster (30m NLCD)
        impedance_map = self._load_nlcd_impedance_map(csv_filename=self._impedance_preset_csv_filename())
        self._init_impedance_raster(impedance_map)
        
        # Initialize foliage rasters if requested. CONUS only for now - PR has
        # no MRLC tree-canopy layer and GLADFetcher only covers the NAM
        # continental tile (see GLADFetcher.py); Nord2000 forestry is out of
        # scope entirely (see foliage_attenuation_design_spec.md).
        if calcFoliage:
            self._init_tree_canopy_raster()
            self._init_tree_height_raster()
        
        # Initialize census density GeoDataFrame if requested
        if calcCensus:
            self._init_census_geodataframe()

        print(f"\n--- Study Area Initialized ---")
        print(f"  > Elevation Source: USGS 3DEP 10m (direct API)")
        print(f"  > Land Cover Source: NLCD 2021 30m (direct API)")
        if calcCensus:
            print(f"  > Population Density: US Census 2020 (direct API)")
        print(f"  > Lower Left: {lower_left}")
        print(f"  > Upper Right: {upper_right}")
        print(f"  > Loaded Rasters: {list(self.rasters.keys())}")

        # Calculate resolution
        if 'ELV' in self.rasters:
            self._calculate_resolution(center)

    def _init_elevation_raster(self):
        """
        Initialize elevation raster using USGS 3DEP direct API.
        """
        unique_filename = self._create_unique_filename(
            self.lower_left, 
            self.upper_right, 
            'AOI_DEM_3DEP10m'
        )
        
        print(f"\nELEVATION: Fetching {unique_filename}...")
        
        try:
            # Fetch elevation data from USGS
            raster_path = self.elevation_fetcher.fetch_elevation(
                lower_left=self.lower_left,
                upper_right=self.upper_right,
                output_filename=unique_filename
            )
            
            # Load raster into memory
            print(f"   Loading elevation into memory...")
            with rasterio.open(raster_path) as src:
                data = src.read(1)
                
                self.rasters['ELV'] = {
                    'data': data,
                    'transform': src.transform,
                    'crs': src.crs,
                    'bounds': src.bounds,
                    'shape': data.shape,
                    'nodata': src.nodata,
                    'resolution': src.res,
                    'file_path': raster_path
                }
            
            print(f"   ✅ Elevation loaded: {data.shape} ({data.dtype})")
            
        except Exception as e:
            print(f"   ❌ Failed to load elevation: {e}")
            raise

    def _init_impedance_raster(self, impedance_map, raster_key='IMP', default_value=0.5):
        """
        Initialize a ground impedance raster from NLCD land cover.

        Downloads NLCD land cover data and converts to acoustic impedance values.

        Args:
            impedance_map: Dictionary mapping NLCD codes to impedance factors
            raster_key: Key to store the result under in self.rasters (e.g.
                'IMP' for ISO9613's G factor, 'IMP_NORD2000' for flow
                resistivity) - lets two differently-valued rasters coexist
                from the same underlying NLCD land cover fetch.
            default_value: Fill value for pixels whose NLCD code isn't in
                impedance_map (also used as the raster's nodata marker).
        """
        unique_filename = self._create_unique_filename(
            self.lower_left,
            self.upper_right,
            'AOI_NLCD_LANDCOVER'
        )
        
        print(f"\nIMPEDANCE: Fetching {unique_filename}...")
        
        try:
            # Fetch NLCD land cover data
            nlcd_path = self.nlcd_fetcher.fetch_nlcd(
                lower_left=self.lower_left,
                upper_right=self.upper_right,
                output_filename=unique_filename,
                product='landcover'
            )
            
            # Load NLCD and convert to impedance
            print(f"   Converting land cover to impedance values...")
            with rasterio.open(nlcd_path) as src:
                nlcd_data = src.read(1)

                # Convert NLCD codes to impedance values
                impedance_data = self._nlcd_to_impedance(nlcd_data, impedance_map, default_value)

                self.rasters[raster_key] = {
                    'data': impedance_data,
                    'transform': src.transform,
                    'crs': src.crs,
                    'bounds': src.bounds,
                    'shape': impedance_data.shape,
                    'nodata': default_value,
                    'resolution': src.res,
                    'file_path': nlcd_path
                }

                # Also cache the raw NLCD class codes (not just the
                # impedance-mapped values) under 'NLCD', reusing this same
                # fetch - the foliage forest mask (see
                # foliage_attenuation_design_spec.md) needs the actual class
                # codes (41/42/43/90) rather than the derived G-factor, and
                # this is the same file already opened above, so it costs
                # nothing extra. Only cache once (first call wins) since
                # ensure_nord2000_impedance_raster() re-enters this method
                # with a different raster_key against the same land cover.
                if 'NLCD' not in self.rasters:
                    self.rasters['NLCD'] = {
                        'data': nlcd_data,
                        'transform': src.transform,
                        'crs': src.crs,
                        'bounds': src.bounds,
                        'shape': nlcd_data.shape,
                        # Was hardcoded to 0 (MRLC WCS's sentinel) - now read
                        # from the file itself since NLCDFetcher can also
                        # source landcover from the Source Cooperative COG,
                        # whose nodata sentinel is 250, not 0.
                        'nodata': src.nodata,
                        'resolution': src.res,
                        'file_path': nlcd_path
                    }

            print(f"   ✅ Impedance loaded ({raster_key}): {impedance_data.shape} ({impedance_data.dtype})")

            # Print impedance statistics
            valid_data = impedance_data[impedance_data != default_value]
            if len(valid_data) > 0:
                print(f"   Impedance range: {np.min(valid_data):.2f} - {np.max(valid_data):.2f}")
            
        except Exception as e:
            print(f"   ❌ Failed to load impedance: {e}")
            if 'ELV' in self.rasters:
                print(f"   ⚠️  Falling back to a uniform default ground impedance "
                      f"(value={default_value}) for this run - land-cover-based "
                      f"impedance will be unavailable until the MRLC service "
                      f"responds again.")
                self._fallback_uniform_impedance_raster(raster_key, default_value)
            else:
                # No elevation grid to borrow for the fallback's shape/transform -
                # nothing to build it from, so there's no safe default to fall
                # back to.
                raise

    def _fallback_uniform_impedance_raster(self, raster_key, default_value):
        """
        Fills self.rasters[raster_key] with a uniform default-impedance
        raster on the elevation grid, used when the live NLCD fetch fails
        (e.g. MRLC WCS outage) so the calculation can still proceed instead
        of aborting outright. See _init_impedance_raster's except clause.
        """
        elv = self.rasters['ELV']
        self.rasters[raster_key] = {
            'data': np.full(elv['shape'], default_value, dtype=np.float32),
            'transform': elv['transform'],
            'crs': elv['crs'],
            'bounds': elv['bounds'],
            'shape': elv['shape'],
            'nodata': default_value,
            'resolution': elv['resolution'],
            'file_path': None,
            'is_fallback': True,
        }

    def ensure_nord2000_impedance_raster(self):
        """
        Build the Nord2000-specific impedance raster ('IMP_NORD2000', flow
        resistivity in Rayls) if it doesn't already exist on this instance.

        Not built in __init__ - ISO9613-only runs never need it, so it's
        built lazily on first use by Nord2000.py instead. Reuses the same
        cached NLCD land-cover fetch 'IMP' already triggered (NLCDFetcher
        caches the download to disk), so this only costs a cheap numpy
        remap, not a second network fetch.
        """
        if 'IMP_NORD2000' in self.rasters:
            return
        impedance_map = self._load_nlcd_impedance_map(
            csv_filename=self._impedance_preset_csv_filename(),
            value_column='Flow Resistivity (Rayls, Nord2000)'
        )
        self._init_impedance_raster(impedance_map, raster_key='IMP_NORD2000', default_value=200.0)

    def _impedance_preset_csv_filename(self) -> str:
        """Relative-to-helper_files/ path of the active ground-impedance
        preset CSV (see ImpedancePresetDialog) - passed as _load_nlcd_impedance_map's
        csv_filename, which joins it onto helper_files/ itself."""
        import os
        return os.path.join('impedance_presets', f'{self.impedance_preset}.csv')

    def _init_tree_canopy_raster(self):
        """
        Initialize tree canopy cover raster from NLCD.
        
        Downloads NLCD tree canopy percentage data.
        """
        unique_filename = self._create_unique_filename(
            self.lower_left,
            self.upper_right,
            'AOI_NLCD_CANOPY'
        )
        
        print(f"\nTREE CANOPY: Fetching {unique_filename}...")
        
        try:
            # Fetch NLCD tree canopy data
            canopy_path = self.nlcd_fetcher.fetch_nlcd(
                lower_left=self.lower_left,
                upper_right=self.upper_right,
                output_filename=unique_filename,
                product='tree_canopy'
            )
            
            # Load tree canopy data
            print(f"   Loading tree canopy into memory...")
            with rasterio.open(canopy_path) as src:
                data = src.read(1)
                
                self.rasters['TCC'] = {
                    'data': data,
                    'transform': src.transform,
                    'crs': src.crs,
                    'bounds': src.bounds,
                    'shape': data.shape,
                    'nodata': 255,
                    'resolution': src.res,
                    'file_path': canopy_path
                }
            
            print(f"   ✅ Tree canopy loaded: {data.shape} ({data.dtype})")
            
            # Print canopy statistics
            valid_data = data[data != 255]
            if len(valid_data) > 0:
                print(f"   Canopy cover: mean={np.mean(valid_data):.1f}%, max={np.max(valid_data):.1f}%")
            
        except Exception as e:
            print(f"   ❌ Failed to load tree canopy: {e}")
            raise

    def _init_tree_height_raster(self):
        """
        Initialize tree height raster ('CHM' - canopy height model, metres)
        from GLAD/Potapov 2019 global forest canopy height data (NAM/CONUS
        only - see GLADFetcher.py). Replaces a prior mapping to MRLC's
        NLCD_2016_Tree_Canopy_Analytical_L48 layer, which was actually the
        raw/analytical percent tree CANOPY COVER product (same variable as
        'TCC'), not a height product - MRLC has no real national
        tree-height layer. See foliage_attenuation_design_spec.md §2/§7.
        """
        unique_filename = self._create_unique_filename(
            self.lower_left,
            self.upper_right,
            'AOI_GLAD_CHM'
        )

        print(f"\nTREE HEIGHT: Fetching {unique_filename}...")

        try:
            height_path = self.glad_fetcher.fetch_canopy_height(
                lower_left=self.lower_left,
                upper_right=self.upper_right,
                output_filename=unique_filename
            )

            print(f"   Loading tree height into memory...")
            with rasterio.open(height_path) as src:
                data = src.read(1)

                self.rasters['CHM'] = {
                    'data': data,
                    'transform': src.transform,
                    'crs': src.crs,
                    'bounds': src.bounds,
                    'shape': data.shape,
                    'nodata': 103,  # GLAD: 101=water, 102=snow/ice, 103=nodata
                    'resolution': src.res,
                    'file_path': height_path
                }

            print(f"   ✅ Tree height loaded: {data.shape} ({data.dtype})")

            valid_data = data[data < 100]  # exclude the 101/102/103 sentinels
            if len(valid_data) > 0:
                print(f"   Tree height: mean={np.mean(valid_data):.1f}m, max={np.max(valid_data):.1f}m")

        except Exception as e:
            print(f"   ❌ Failed to load tree height: {e}")
            raise

    def _init_census_geodataframe(self):
        """
        Initialize census population density as GeoDataFrame.
        
        Downloads US Census block data with exact polygon boundaries.
        Density values are in people per square mile.
        """
        unique_filename = self._create_unique_filename(
            self.lower_left,
            self.upper_right,
            'AOI_CENSUS_BLOCKS'
        )
        
        # Add .pkl extension for pickle cache
        cache_filename = unique_filename + '.pkl'
        
        print(f"\nCENSUS DENSITY: Fetching census blocks...")
        
        try:
            # Fetch census block data as GeoDataFrame
            self.census_gdf = self.census_fetcher.fetch_census_geodataframe(
                lower_left=self.lower_left,
                upper_right=self.upper_right,
                cache_filename=cache_filename
            )
            
            print(f"   ✅ Census GeoDataFrame loaded: {len(self.census_gdf)} blocks")
            
            # Print density statistics
            populated_blocks = self.census_gdf[self.census_gdf['density'] > 0]
            
            if len(populated_blocks) > 0:
                print(f"   Population density statistics:")
                print(f"     Mean: {populated_blocks['density'].mean():.1f} people/sq mi")
                print(f"     Median: {populated_blocks['density'].median():.1f} people/sq mi")
                print(f"     Max: {populated_blocks['density'].max():.1f} people/sq mi")
                
                # FEMA threshold analysis
                high_density = len(populated_blocks[populated_blocks['density'] >= 2000])
                low_density = len(populated_blocks[populated_blocks['density'] < 2000])
                total_populated = len(populated_blocks)
                
                if total_populated > 0:
                    print(f"   FEMA threshold analysis (2000 people/sq mi):")
                    print(f"     High density (≥2000): {100*high_density/total_populated:.1f}% of blocks")
                    print(f"     Low density (<2000):  {100*low_density/total_populated:.1f}% of blocks")
            else:
                print(f"   ⚠️  No population found in study area")
            
        except Exception as e:
            print(f"   ❌ Failed to load census data: {e}")
            raise

    def get_census_density_at_point(self, lon, lat):
        """
        Get census population density at a single point using point-in-polygon.
        
        Args:
            lon: Longitude (WGS84)
            lat: Latitude (WGS84)
        
        Returns:
            float: Population density in people/sq mi, or 0.0 if point not in any census block
        """
        if not hasattr(self, 'census_gdf'):
            raise Exception("Census data not loaded. Initialize StudyArea with calcCensus=True")
        
        point = Point(lon, lat)
        
        # Use spatial index for fast lookup
        # This queries the R-tree to find candidate blocks
        possible_matches_index = list(self.census_gdf.sindex.query(point, predicate='intersects'))
        
        if not possible_matches_index:
            return 0.0
        
        # Check actual containment
        possible_matches = self.census_gdf.iloc[possible_matches_index]
        matches = possible_matches[possible_matches.contains(point)]
        
        if matches.empty:
            return 0.0
        
        # Return density from first matching block
        return matches.iloc[0]['density']
    
    def batch_get_census_density(self, lons, lats):
        """
        Get census population density at multiple points efficiently.
        
        Args:
            lons: Array-like of longitudes (WGS84)
            lats: Array-like of latitudes (WGS84)
        
        Returns:
            numpy.ndarray: Population densities in people/sq mi
        """
        if not hasattr(self, 'census_gdf'):
            raise Exception("Census data not loaded. Initialize StudyArea with calcCensus=True")
        
        import geopandas as gpd
        
        # Convert points to GeoDataFrame for efficient spatial join
        points_gdf = gpd.GeoDataFrame(
            {'point_id': range(len(lons))},
            geometry=[Point(lon, lat) for lon, lat in zip(lons, lats)],
            crs='EPSG:4326'
        )
        
        # Spatial join uses the R-tree index automatically
        joined = gpd.sjoin(points_gdf, self.census_gdf, how='left', predicate='within')
        
        # Extract densities, filling NaN with 0 for points outside census blocks
        densities = joined.groupby('point_id')['density'].first().fillna(0.0).values
        
        return densities


    @staticmethod
    def _nlcd_to_impedance(nlcd_array, impedance_map, default_value=0.5):
        """
        Convert NLCD land cover codes to acoustic impedance values.

        Args:
            nlcd_array: numpy array of NLCD land cover codes
            impedance_map: Dictionary mapping NLCD codes to impedance factors
            default_value: Fill value for codes not present in impedance_map

        Returns:
            numpy array of impedance values (float32)
        """
        # Initialize with default impedance
        impedance = np.full(nlcd_array.shape, default_value, dtype=np.float32)
        
        # Map NLCD codes to impedance values
        for nlcd_code, impedance_value in impedance_map.items():
            mask = (nlcd_array == nlcd_code)
            impedance[mask] = impedance_value
        
        return impedance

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

        if not interpolate:
            # Nearest neighbor - rowcol()'s default op is math.floor, which
            # is what this has always used.
            row, col = rowcol(raster['transform'], lon, lat)
            row_int, col_int = int(round(row)), int(round(col))

            if (0 <= row_int < raster['shape'][0] and
                0 <= col_int < raster['shape'][1]):
                return float(raster['data'][row_int, col_int])
            else:
                return raster['nodata'] if raster['nodata'] is not None else np.nan
        else:
            # Bilinear interpolation needs the true fractional pixel
            # position - rowcol()'s default floors it first, which would
            # silently zero out both interpolation weights and degenerate
            # this into nearest-neighbor (found 2026-10-31: that's exactly
            # what this branch had been doing). op=lambda x: x disables the
            # flooring, but rowcol() is corner-based - integer row/col land
            # on pixel corners, not centers, so pixel (0,0)'s center comes
            # back as (0.5, 0.5), not (0,0). The data array's indices are
            # pixel centers, so subtract 0.5 to re-base onto the same grid
            # _bilinear_interpolate()'s floor/weight math assumes (found
            # 2026-11-02: without this, the whole interpolated surface was
            # shifted half a pixel diagonally - confirmed on a synthetic
            # tilted-plane raster, exact recovery only after the -0.5 shift).
            row, col = rowcol(raster['transform'], lon, lat, op=lambda x: x - 0.5)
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
        v00 = data[row_floor, col_floor]
        v01 = data[row_floor, col_ceil]
        v10 = data[row_ceil, col_floor]
        v11 = data[row_ceil, col_ceil]
        
        # Check for nodata in corners
        if nodata is not None:
            if any(v == nodata for v in [v00, v01, v10, v11]):
                return nodata
        
        # Interpolation weights
        row_weight = row - row_floor
        col_weight = col - col_floor
        
        # Bilinear interpolation
        v0 = v00 * (1 - col_weight) + v01 * col_weight
        v1 = v10 * (1 - col_weight) + v11 * col_weight
        value = v0 * (1 - row_weight) + v1 * row_weight
        
        return float(value)

    def _bilinear_interpolate_array(self, data, rows_f, cols_f, nodata):
        """
        Vectorized bilinear interpolation for arrays of fractional row/col
        coordinates - same corner-weighting math as _bilinear_interpolate()
        above, just applied to a whole array of sample points at once
        instead of one point at a time. Returns nodata wherever any of the
        4 surrounding pixels is out of bounds or itself nodata.
        """
        h, w = data.shape
        row0 = np.floor(rows_f).astype(int)
        col0 = np.floor(cols_f).astype(int)
        row1 = row0 + 1
        col1 = col0 + 1

        in_bounds = (row0 >= 0) & (row1 < h) & (col0 >= 0) & (col1 < w)

        out = np.full(rows_f.shape, nodata, dtype=np.float64)
        if not np.any(in_bounds):
            return out

        r0, r1 = row0[in_bounds], row1[in_bounds]
        c0, c1 = col0[in_bounds], col1[in_bounds]
        row_weight = rows_f[in_bounds] - r0
        col_weight = cols_f[in_bounds] - c0

        v00 = data[r0, c0]; v01 = data[r0, c1]
        v10 = data[r1, c0]; v11 = data[r1, c1]

        if nodata is not None and not (isinstance(nodata, float) and np.isnan(nodata)):
            corner_nodata = (v00 == nodata) | (v01 == nodata) | (v10 == nodata) | (v11 == nodata)
        else:
            corner_nodata = np.isnan(v00) | np.isnan(v01) | np.isnan(v10) | np.isnan(v11)

        v0 = v00 * (1 - col_weight) + v01 * col_weight
        v1 = v10 * (1 - col_weight) + v11 * col_weight
        value = v0 * (1 - row_weight) + v1 * row_weight

        out[in_bounds] = np.where(corner_nodata, nodata, value)
        return out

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

        n_points = len(points)
        samples = np.full(n_points, raster['nodata'] if raster['nodata'] is not None else np.nan)

        if not interpolate:
            # Nearest neighbor - default-floored rowcol() is fine here.
            rows, cols = rowcol(raster['transform'], lons, lats)
            rows_int = np.round(rows).astype(int)
            cols_int = np.round(cols).astype(int)

            valid_mask = ((rows_int >= 0) & (rows_int < raster['shape'][0]) &
                          (cols_int >= 0) & (cols_int < raster['shape'][1]))

            valid_rows = rows_int[valid_mask]
            valid_cols = cols_int[valid_mask]

            samples[valid_mask] = raster['data'][valid_rows, valid_cols]
        else:
            # Bilinear needs true fractional, pixel-center-based row/col -
            # see get_value_at_point for why op=lambda x: x - 0.5 is
            # required here (2026-10-31 flooring fix, 2026-11-02 half-pixel
            # center-vs-corner fix).
            rows, cols = rowcol(raster['transform'], lons, lats, op=lambda x: x - 0.5)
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

        samples = np.full(num_samples, raster['nodata'] if raster['nodata'] is not None else np.nan)

        if not interpolate:
            # Nearest neighbor - default-floored rowcol() is fine here.
            rows, cols = rowcol(raster['transform'], lons, lats)
            rows_int = np.round(rows).astype(int)
            cols_int = np.round(cols).astype(int)

            for i in range(num_samples):
                row, col = rows_int[i], cols_int[i]
                if (0 <= row < raster['shape'][0] and
                    0 <= col < raster['shape'][1]):
                    samples[i] = raster['data'][row, col]
        else:
            # Bilinear needs true fractional, pixel-center-based row/col -
            # see get_value_at_point for why op=lambda x: x - 0.5 is
            # required here (2026-10-31 flooring fix, 2026-11-02 half-pixel
            # center-vs-corner fix).
            rows, cols = rowcol(raster['transform'], lons, lats, op=lambda x: x - 0.5)
            for i in range(num_samples):
                samples[i] = self._bilinear_interpolate(raster, rows[i], cols[i])

        return samples

    def line_samples(self, src, rec, num_samples, raster_key='IMP', interpolate=False):
        """
        Sample raster values along a line from source to receiver.
        
        Args:
            src: Source position (lat, lon, z_agl)
            rec: Receiver position (lat, lon, z_agl)
            num_samples: Number of samples along the line
            raster_key: Which raster to sample
            interpolate: Use bilinear interpolation
            
        Returns:
            np.ndarray: Array of sampled values
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")
        
        raster = self.rasters[raster_key]
        data = raster['data']
        transform = raster['transform']
        nodata = raster['nodata'] if raster['nodata'] is not None else np.nan
        
        # Generate points along line
        t = np.linspace(0, 1, num_samples)
        lats = src[0] + t * (rec[0] - src[0])
        lons = src[1] + t * (rec[1] - src[1])

        # Sample
        samples = np.full(num_samples, nodata, dtype=np.float64)

        if not interpolate:
            # Nearest neighbor - default-floored rowcol() is fine here.
            rows, cols = rowcol(transform, lons, lats)
            for i in range(num_samples):
                row = int(round(rows[i]))
                col = int(round(cols[i]))
                if (0 <= row < raster['shape'][0] and
                    0 <= col < raster['shape'][1]):
                    samples[i] = raster['data'][row, col]
        else:
            # Bilinear needs true fractional, pixel-center-based row/col -
            # see get_value_at_point for why op=lambda x: x - 0.5 is
            # required here (2026-10-31 flooring fix, 2026-11-02 half-pixel
            # center-vs-corner fix).
            rows, cols = rowcol(transform, lons, lats, op=lambda x: x - 0.5)
            for i in range(num_samples):
                samples[i] = self._bilinear_interpolate(raster, rows[i], cols[i])

        return samples
    
    def batch_line_samples(self, src, receivers, num_samples, raster_key='IMP', interpolate=False):
        """
        FULLY VECTORIZED: Sample lines from one source to many receivers simultaneously.

        Args:
            src: Source position tuple (lat, lon, z_agl)
            receivers: List/array of receiver positions
            num_samples: Fixed number of samples per line
            raster_key: Which raster to sample
            interpolate: If True, bilinear; if False (default), nearest-
                neighbor. Elevation callers pass True - terrain is a
                genuinely continuous field, and nearest-neighbor makes
                results sensitive to the DEM's arbitrary pixel grid
                alignment, not just real geometry (demonstrated directly:
                Cases/terrain_sampling_study/, a 5m/half-pixel grid shift
                alone moved contour area up to 4.3% near real relief).
                NLCD-derived rasters (IMP, IMP_NORD2000) stay nearest-
                neighbor - land cover is categorical, so blending across a
                class boundary isn't physically meaningful - see Bruce's
                2026-10-30 decision.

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

        if interpolate:
            # Bilinear needs true fractional, pixel-center-based row/col -
            # see get_value_at_point for why op=lambda x: x - 0.5 is
            # required here (2026-10-31 flooring fix, 2026-11-02 half-pixel
            # center-vs-corner fix).
            rows_f, cols_f = rowcol(transform, lons_flat, lats_flat, op=lambda x: x - 0.5)
            samples_flat = self._bilinear_interpolate_array(data, np.asarray(rows_f), np.asarray(cols_f), nodata)
        else:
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

    def batch_radial_samples(self, origin_lats, origin_lons, bearings_deg,
                              distances_m, raster_key, interpolate=False):
        """
        Sample a raster at points projected outward from per-path origins by
        given bearings and a shared set of fixed real-world distances.

        Unlike batch_line_samples() (which interpolates a fixed number of
        points between a source and each receiver, so sample spacing scales
        with total path length), this steps a fixed distance regardless of
        how long the overall path is. Used by the foliage 15-degree-line
        walker (PropagationPaths.precompute_foliage) to step outward from
        the source - or inward from each receiver along its own reverse
        bearing - at fixed 10m increments, bounded to ~200m, independent of
        the source-to-receiver distance. See foliage_attenuation_design_spec.md §5.

        Args:
            origin_lats, origin_lons: scalar or (n_paths,) array - starting
                point(s). Pass scalars for one shared origin (e.g. the
                source); pass per-path arrays for per-path origins (e.g.
                each receiver walking back toward the source).
            bearings_deg: (n_paths,) array - compass bearing, clockwise from
                north, to project distances along.
            distances_m: (n_steps,) array - distances to sample at, shared
                across all paths.
            raster_key: which raster to sample.
            interpolate: bilinear if True, nearest-neighbor if False.

        Returns:
            np.ndarray of shape (n_paths, n_steps)
        """
        if raster_key not in self.rasters:
            raise ValueError(f"Raster '{raster_key}' not loaded")

        bearings_deg = np.asarray(bearings_deg, dtype=np.float64)
        distances_m = np.asarray(distances_m, dtype=np.float64)
        n_paths = len(bearings_deg)
        n_steps = len(distances_m)

        origin_lats = np.atleast_1d(np.asarray(origin_lats, dtype=np.float64))
        origin_lons = np.atleast_1d(np.asarray(origin_lons, dtype=np.float64))
        if len(origin_lats) == 1:
            origin_lats = np.full(n_paths, origin_lats[0])
        if len(origin_lons) == 1:
            origin_lons = np.full(n_paths, origin_lons[0])

        # Vectorized spherical destination-point formula (same R as the
        # Haversine distance/bearing calc in PropagationPaths.precompute_geometry).
        R = 6371000.0
        lat1 = np.radians(origin_lats)[:, np.newaxis]        # (n_paths, 1)
        lon1 = np.radians(origin_lons)[:, np.newaxis]        # (n_paths, 1)
        bearing = np.radians(bearings_deg)[:, np.newaxis]    # (n_paths, 1)
        d_over_r = (distances_m / R)[np.newaxis, :]          # (1, n_steps)

        lat2 = np.arcsin(
            np.sin(lat1) * np.cos(d_over_r) +
            np.cos(lat1) * np.sin(d_over_r) * np.cos(bearing)
        )
        lon2 = lon1 + np.arctan2(
            np.sin(bearing) * np.sin(d_over_r) * np.cos(lat1),
            np.cos(d_over_r) - np.sin(lat1) * np.sin(lat2)
        )

        lats_flat = np.degrees(lat2).ravel()   # (n_paths * n_steps,)
        lons_flat = np.degrees(lon2).ravel()

        raster = self.rasters[raster_key]
        nodata = raster['nodata'] if raster['nodata'] is not None else np.nan

        if not interpolate:
            # Nearest neighbor - default-floored rowcol() is fine here.
            rows, cols = rowcol(raster['transform'], lons_flat, lats_flat)
            rows = np.asarray(rows); cols = np.asarray(cols)
            samples_flat = np.full(rows.shape, nodata, dtype=np.float64)
            rows_int = np.round(rows).astype(int)
            cols_int = np.round(cols).astype(int)
            valid = ((rows_int >= 0) & (rows_int < raster['shape'][0]) &
                      (cols_int >= 0) & (cols_int < raster['shape'][1]))
            samples_flat[valid] = raster['data'][rows_int[valid], cols_int[valid]]
        else:
            # Bilinear needs true fractional, pixel-center-based row/col -
            # see get_value_at_point for why op=lambda x: x - 0.5 is
            # required here. This branch is the one precompute_foliage()
            # actually calls with interpolate=True - found 2026-10-31 that
            # it had been silently degenerating to nearest-neighbor the
            # same way (foliage path-length results from before that fix
            # used nearest-neighbor despite asking for bilinear), and found
            # 2026-11-02 that even after that fix it was still off by a
            # half-pixel center-vs-corner shift until the -0.5 was added.
            rows, cols = rowcol(raster['transform'], lons_flat, lats_flat, op=lambda x: x - 0.5)
            rows = np.asarray(rows); cols = np.asarray(cols)
            samples_flat = self._bilinear_interpolate_array(raster['data'], rows, cols, nodata)

        return samples_flat.reshape(n_paths, n_steps)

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
    def _load_nlcd_impedance_map(
        csv_filename='NLCD_Impedance_Combined.csv',
        code_column='NLCD Classification',
        value_column='G (ISO9613)'
    ):
        """
        Load an NLCD code -> impedance value mapping from a CSV file.

        The combined lookup table carries multiple value columns keyed by
        the same NLCD code (currently 'G (ISO9613)' and
        'Flow Resistivity (Rayls, Nord2000)') - value_column picks which one
        to load, so ISO9613 and Nord2000 can share one file without sharing
        a value convention.
        """
        import csv
        from pathlib import Path

        script_dir = Path.cwd()
        csv_path = os.path.join(script_dir, 'helper_files', csv_filename)
        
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
            nlcd_code_str = row[code_column].strip().replace('\xa0', '').replace('\u00a0', '')
            impedance_str = row[value_column].strip().replace('\xa0', '').replace('\u00a0', '')
            
            nlcd_code = int(nlcd_code_str)
            impedance_factor = float(impedance_str)
            
            impedance_map[nlcd_code] = impedance_factor
        
        print(f"✅ Loaded {len(impedance_map)} NLCD impedance mappings ({value_column})")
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