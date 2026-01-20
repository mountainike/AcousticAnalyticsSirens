import numpy as np
from scipy.interpolate import griddata
from skimage import measure
from shapely.geometry import mapping, LineString, Polygon
from shapely.ops import transform
import geopandas as gpd
from typing import List, Tuple
import pyproj
from pyproj import CRS
import fiona
from typing import List, Dict, Any, Tuple
from SirenClass import Siren 
from shapely.ops import transform

def generate_siren_contours(
    acoustic_source,
    contour_band: str = 'dBC',
    parameters: Dict[str, Any] = None,
    resolution_m: float = 20.0,
    buffer_m: float = 100.0,
    levels: List[float] = None,
    fema_threshold: float = 0.5
) -> List[Dict[str, Any]]:
    """
    Orchestrates the entire process: extracts data from a Siren or CombinedContour object, 
    interpolates acoustic results OR FEMA compliance onto a grid, and generates 
    GeoJSON/Shapefile contours.
    
    For FEMA mode: Generates BOTH compliant and non-compliant contours.

    Args:
        siren (Siren): The fully populated Siren object (must have analysis_points 
                       and acoustic_results OR FEMA_compliance).
        contour_band (str): The data type to contour:
                           - 'dBA' or 'dBC' for acoustic contours
                           - 'fema' for FEMA compliance contours
        resolution_m (float): Spacing between grid points for interpolation (e.g., 20.0 m).
        buffer_m (float): Extra padding around the data extent in meters.
        levels (List[float]): The contour levels. For acoustics, defaults to range(40, 139, 5).
                             For FEMA, defaults to [fema_threshold].
        fema_threshold (float): Threshold value for FEMA contours (default 0.5).
                               Higher values = more conservative (tighter around known values).

    Returns:
        List[Dict[str, Any]]: List of GeoJSON-compatible feature dictionaries.
                             For FEMA mode, includes both compliant and non-compliant features.
    """
    
    # Extract parameters from dict
    if parameters is None:
        parameters = {}
    
    grid_spacing_m = parameters.get('grid_spacing_m')
    grid_height_m = parameters.get('grid_height_m')
    calc_distance_m = parameters.get('calc_distance_m')
    temperature_c = parameters.get('temperature_c')
    relative_humidity_pct = parameters.get('relative_humidity_pct')
    atm_pressure_kpa = parameters.get('atm_pressure_kpa')
    meteorological_factor = parameters.get('meteorological_factor')
    smallest_feature_acres = parameters.get('smallest_feature_acres')
    
    # 1. --- Determine what data to extract ---
    if contour_band.lower() == 'fema':
        # FEMA compliance mode
        if not hasattr(acoustic_source, 'FEMA_compliance') or acoustic_source.FEMA_compliance is None:
            raise ValueError(
                f"Siren '{acoustic_source.name}' does not have FEMA compliance calculated. "
                "Run calculate_FEMA_compliance() first."
            )
        
        z_values = acoustic_source.FEMA_compliance.astype(float)
        
        # Default levels for FEMA: single threshold
        if levels is None:
            levels = [fema_threshold]
        
        print(f"\nGenerating FEMA compliance contours for Siren: {acoustic_source.name}")
        print(f"  Threshold: {fema_threshold}")
        print(f"  Will generate both compliant and non-compliant contours")
        
    else:
        # Acoustic mode (existing logic)
        if acoustic_source.analysis_points is None or acoustic_source.acoustic_results is None:
            raise ValueError(
                "Siren object must have analysis_points and acoustic_results "
                "populated before contouring."
            )
        
        if len(acoustic_source.analysis_points) != len(acoustic_source.acoustic_results):
            raise ValueError("The number of analysis points and acoustic results must match.")
        
        # Determine which acoustic result to contour (dBA=0, dBC=1)
        z_index = 0 if contour_band.upper() == 'DBA' else 1
        z_values = np.array([r[z_index] for r in acoustic_source.acoustic_results])
        
        # Default levels for acoustics
        if levels is None:
            levels = list(range(40, 139, 5))
        
        print(f"\nStarting contour generation for Siren: {acoustic_source.name} ({contour_band}).")
    
    # 2. --- Prepare Data Arrays ---
    
    # Siren.analysis_points is (Lat, Lon, Z_AGL). Extraction ensures (Lon, Lat) order for pyproj.
    lon_points = np.array([p[1] for p in acoustic_source.analysis_points])  # Extract Longitude
    lat_points = np.array([p[0] for p in acoustic_source.analysis_points])  # Extract Latitude
    
    # 3. --- Interpolate to UTM Grid ---
    
    utm_grid_x, utm_grid_y, interpolated_z, utm_crs = interpolate_to_utm_grid(
        lon_points=lon_points, 
        lat_points=lat_points, 
        z_values=z_values, 
        resolution_m=resolution_m,
        buffer_m=buffer_m
    )
    
    # Ensure CRS is passed as a string representation (e.g., 'EPSG:32617')
    crs_string = utm_crs.to_string()
    
    all_features = []
    
    # 4. --- Generate and Write Contours ---
    
    if contour_band.lower() == 'fema':
        # Generate NON-COMPLIANT contours (areas where compliance = 0)
        # Invert values but preserve -999 edge markers to avoid false positives
        inverted_grid = np.where(
            interpolated_z == -999.0,  # Where we have no data
            -999.0,                     # Keep as -999 (will be excluded from contours)
            1.0 - interpolated_z        # Otherwise invert: 0->1, 1->0
        )
        
        output_base_name = f"{acoustic_source.generate_unique_filename(parameters)}_fema_noncompliant"
        
        features_noncompliant = output_contours_to_gis_v3_10(
            grid_x=utm_grid_x, 
            grid_y=utm_grid_y, 
            grid_z=inverted_grid,  # Inverted with edge preservation
            levels=levels,
            input_crs=crs_string, 
            output_base_name=output_base_name,
            min_area_sq_meters=0.0
        )
        
        # Tag features as non-compliant
        for feat in features_noncompliant:
            feat['properties']['FEMA_TYPE'] = 'NON_COMPLIANT'
        
        all_features.extend(features_noncompliant)
        
        # Generate COMPLIANT contours (areas where compliance = 1)
        output_base_name = f"{acoustic_source.generate_unique_filename(parameters)}_fema_compliant"
        
        features_compliant = output_contours_to_gis_v3_10(
            grid_x=utm_grid_x, 
            grid_y=utm_grid_y, 
            grid_z=interpolated_z,  # Not inverted: 1=compliant, 0=non-compliant
            levels=levels,
            input_crs=crs_string, 
            output_base_name=output_base_name,
            min_area_sq_meters=0.0
        )
        
        # Tag features as compliant
        for feat in features_compliant:
            feat['properties']['FEMA_TYPE'] = 'COMPLIANT'
        
        all_features.extend(features_compliant)
        
        print(f"Generated {len(features_noncompliant)} non-compliant + "
              f"{len(features_compliant)} compliant features")
        
    else:
        # Acoustic mode - single contour generation
        output_base_name = f"{acoustic_source.generate_unique_filename(parameters)}_{contour_band.lower()}"
        
        all_features = output_contours_to_gis_v3_10(
            grid_x=utm_grid_x, 
            grid_y=utm_grid_y, 
            grid_z=interpolated_z, 
            levels=levels,
            input_crs=crs_string, 
            output_base_name=output_base_name,
            min_area_sq_meters=0.0
        )
    
    print(f"Contour generation complete for {acoustic_source.name}.")
    return all_features

def interpolate_to_utm_grid(
    lon_points: np.ndarray, 
    lat_points: np.ndarray, 
    z_values: np.ndarray, 
    resolution_m: float = 100.0,
    buffer_m: float = 50.0 # New input: added buffer around the data extent
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, CRS]:
    """
    Interpolates scattered (lon, lat, z) data onto a regular UTM grid that 
    dynamically encompasses all input points.

    Args:
        lon_points (np.ndarray): 1D array of input Longitudes (WGS84).
        lat_points (np.ndarray): 1D array of input Latitudes (WGS84).
        z_values (np.ndarray): 1D array of Z values corresponding to (lon, lat).
        resolution_m (float): Spacing between grid points in meters (e.g., 100.0 m).
        buffer_m (float): Extra padding (in meters) to add around the data extent.

    Returns:
        Tuple[np.ndarray, np.ndarray, np.ndarray, CRS]: 2D UTM Easting grid (X), 
        2D UTM Northing grid (Y), 2D interpolated Z grid, and the resulting CRS object.
    """
    
    # 1. --- Transform Input Points to UTM ---
    
    # Determine the UTM Zone based on the mean of the input points
    center_lon = np.mean(lon_points)
    center_lat = np.mean(lat_points)

    # Create the correct UTM CRS    
    utm_zone = int((center_lon + 180) / 6) + 1
    epsg_code = 32600 + utm_zone
    utm_crs = CRS.from_epsg(epsg_code)
    
    utm_epsg = utm_crs.to_string()
    
    transformer = pyproj.Transformer.from_crs("epsg:4326", utm_epsg, always_xy=True).transform
    
    # Perform the transformation on the scattered input points
    utm_easting_points, utm_northing_points = transformer(lon_points, lat_points)
    
    print(f"Transforming {len(lon_points)} points to UTM using: {utm_epsg}")
    
    # 2. --- Define the Regular UTM Grid Dynamically ---
    
    # a. Calculate bounds and apply buffer
    min_x = np.array(utm_easting_points).min() - buffer_m
    max_x = np.array(utm_easting_points).max() + buffer_m
    min_y = np.array(utm_northing_points).min() - buffer_m
    max_y = np.array(utm_northing_points).max() + buffer_m
    
    # b. Create the 1D ranges for the grid axes
    # The stop value is max_x (or max_y) + resolution_m to ensure the max coordinate is covered
    x_range = np.arange(min_x, max_x, resolution_m)
    y_range = np.arange(min_y, max_y, resolution_m)
    
    # c. Create the 2D meshgrid for interpolation targets
    utm_grid_x, utm_grid_y = np.meshgrid(x_range, y_range)
    
    # 3. --- Interpolate Z Values onto the UTM Grid ---
    
    # Input points for interpolation: [(x1, y1), (x2, y2), ...]
    input_points = np.vstack((utm_easting_points, utm_northing_points)).T

    target_points_flat = np.vstack([utm_grid_x.ravel(), utm_grid_y.ravel()]).T

    grid_shape = utm_grid_x.shape

    # Use SciPy's griddata for interpolation
    interpolated_z_flat = griddata(
        input_points, 
        z_values, 
        target_points_flat, 
        method='linear'
    )
    
    interpolated_z = interpolated_z_flat.reshape(grid_shape)

    # Add -999 to all of the edge values that come back NaN
    interpolated_z = np.nan_to_num(
        interpolated_z, 
        nan=-999.0, 
        posinf=None, 
        neginf=None
)
    print(f"Interpolated onto a grid with resolution {resolution_m:.1f}m and shape: {interpolated_z.shape}")
    
    return utm_grid_x, utm_grid_y, interpolated_z, utm_crs

# --- 1. Helper Function: Geodesic Area Calculation (Accurate for Lat/Lon) ---

def _calculate_area_m2(polygon_wgs84: Polygon) -> float:
    """
    Calculates the area of a shapely Polygon in square meters (m^2) 
    using a local Albers Equal Area projection.
    """
    if polygon_wgs84.is_empty:
        return 0.0
    try:
        centroid = polygon_wgs84.centroid
    except Exception:
        return 0.0

    lon_c, lat_c = centroid.x, centroid.y

    # Define a local Albers Equal Area projection
    albers_aea = pyproj.Proj(
        proj='aea', lat_1=lat_c - 1, lat_2=lat_c + 1, lat_0=lat_c, 
        lon_0=lon_c, x_0=0, y_0=0, ellps='WGS84', units='m'
    )
    transformer = pyproj.Transformer.from_proj(
        pyproj.Proj('epsg:4326'), albers_aea, always_xy=True
    ).transform
    
    try:
        polygon_albers = transform(transformer, polygon_wgs84)
    except Exception:
        return 0.0

    return polygon_albers.area

# --- 2. Main Extraction and File Output Function (UTM-Compliant) ---

def output_contours_to_gis_v3_10(
    grid_x: np.ndarray, 
    grid_y: np.ndarray, 
    grid_z: np.ndarray, 
    levels: List[float],
    input_crs: str, 
    output_base_name: str = 'contours_utm',
    min_area_sq_meters: float = 0.0
) -> List[Dict[str, Any]]:
    
    from skimage import measure
    from pyproj import Transformer
    from shapely.ops import unary_union
    from shapely.geometry import Polygon, MultiPolygon
    
    features = []
    transformer = Transformer.from_crs(input_crs, "EPSG:4326", always_xy=True)
    
    # Get grid resolution for coordinate conversion
    dx = grid_x[0, 1] - grid_x[0, 0]
    dy = grid_y[1, 0] - grid_y[0, 0]
    origin_x = grid_x[0, 0]
    origin_y = grid_y[0, 0]
    
    # 1. Generate polygons for each level
    polygons_by_level = {}  # {level: [list of shapely polygons in UTM]}
    
    for level in sorted(levels):
        # Create binary mask for this level
        mask = grid_z >= level
        
        # Find contours at this level
        contours = measure.find_contours(mask, 0.5)
        
        # Convert contours to UTM coordinates and separate exteriors from holes
        utm_polygons = []
        for contour in contours:
            # Convert from array indices to UTM coordinates
            utm_coords = []
            for row, col in contour:
                x = origin_x + col * dx
                y = origin_y + row * dy
                utm_coords.append((x, y))
            
            if len(utm_coords) >= 3:
                try:
                    poly = Polygon(utm_coords).buffer(0)  # buffer(0) auto-repairs topology issues
                    if poly.is_valid and not poly.is_empty:
                        utm_polygons.append(poly)
                except Exception:
                    continue
        
        # Now determine which polygons are holes based on containment
        # Exteriors are polygons not contained by any other polygon at this level
        # Holes are polygons contained by exactly one other polygon
        exteriors_with_holes = []
        used_indices = set()
        
        for i, poly_i in enumerate(utm_polygons):
            if i in used_indices:
                continue
                
            # Check if this polygon contains any others (making it an exterior)
            holes = []
            for j, poly_j in enumerate(utm_polygons):
                if i != j and j not in used_indices:
                    # If poly_i contains poly_j, then poly_j is a hole
                    if poly_i.contains(poly_j):
                        holes.append(poly_j.exterior.coords[:-1])  # Remove duplicate last point
                        used_indices.add(j)
            
            # Create polygon with holes if any were found
            if holes:
                poly_with_holes = Polygon(poly_i.exterior.coords, holes=holes).buffer(0)
            else:
                poly_with_holes = poly_i
            
            # Validate the final polygon
            if poly_with_holes.is_valid and not poly_with_holes.is_empty:
                exteriors_with_holes.append(poly_with_holes)
            used_indices.add(i)
        
        if exteriors_with_holes:
            polygons_by_level[level] = exteriors_with_holes
    
    # 2. Create filled contours by merging each level with all higher levels
    sorted_levels = sorted(polygons_by_level.keys())
    
    for level in sorted_levels:
        # Collect this level and all higher levels
        polys_to_merge = []
        for higher_level in sorted_levels:
            if higher_level >= level:
                polys_to_merge.extend(polygons_by_level[higher_level])
        
        if polys_to_merge:
            # Merge all polygons (this naturally preserves holes)
            merged_utm = unary_union(polys_to_merge)
            
            # Ensure it's a MultiPolygon for consistent handling
            if merged_utm.geom_type == 'Polygon':
                merged_utm = MultiPolygon([merged_utm])
            
            # Convert to WGS84
            polygon_wgs84 = transform(transformer.transform, merged_utm)
            
            # Calculate total area
            if merged_utm.geom_type == 'Polygon':
                area_m2 = abs(merged_utm.area)
            else:  # MultiPolygon
                area_m2 = sum(abs(poly.area) for poly in merged_utm.geoms)
            
            if area_m2 >= min_area_sq_meters:
                features.append({
                    'geometry': polygon_wgs84,
                    'properties': {
                        'Z_LEVEL': float(level),
                        'AREA_M2': round(area_m2, 2)
                    }
                })
    
    # 3. Write to GeoJSON
    schema = {
        'geometry': 'MultiPolygon',
        'properties': {'Z_LEVEL': 'float', 'AREA_M2': 'float'}
    }
    
    geojson_filename = f"{output_base_name}.geojson"
    with fiona.open(
        geojson_filename, 'w', driver='GeoJSON', crs="EPSG:4326", schema=schema
    ) as c:
        for feat in features:
            c.write({'geometry': mapping(feat['geometry']), 'properties': feat['properties']})
    print(f"✅ Wrote {len(features)} features to {geojson_filename}")

    return features