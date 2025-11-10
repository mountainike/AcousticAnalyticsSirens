import numpy as np
from scipy.interpolate import griddata
import matplotlib.pyplot as plt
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
    siren: Siren,
    contour_band: str = 'dBA',
    resolution_m: float = 20.0,
    buffer_m: float = 100.0,
    levels: List[float] = list(range(40, 139, 5))
) -> List[Dict[str, Any]]:
    """
    Orchestrates the entire process: extracts data from the Siren object, 
    interpolates acoustic results onto a grid, and generates GeoJSON/Shapefile contours.

    Args:
        siren (Siren): The fully populated Siren object (must have analysis_points and acoustic_results).
        contour_band (str): The acoustic band to contour ('dBA' or 'dBC').
        resolution_m (float): Spacing between grid points for interpolation (e.g., 20.0 m).
        buffer_m (float): Extra padding around the data extent in meters.
        levels (List[float]): The contour levels (e.g., [50, 55, 60 dBA]).

    Returns:
        List[Dict[str, Any]]: List of GeoJSON-compatible feature dictionaries.
    """
    if siren.analysis_points is None or siren.acoustic_results is None:
        raise ValueError("Siren object must have analysis_points and acoustic_results populated before contouring.")
    
    if len(siren.analysis_points) != len(siren.acoustic_results):
        raise ValueError("The number of analysis points and acoustic results must match.")

    # 1. --- Prepare Data Arrays ---
    
    # Siren.analysis_points is (Lat, Lon, Z_AGL). Extraction ensures (Lon, Lat) order for pyproj.
    lon_points = np.array([p[1] for p in siren.analysis_points])  # Extract Longitude
    lat_points = np.array([p[0] for p in siren.analysis_points])  # Extract Latitude
    
    # Determine which acoustic result to contour (dBA=0, dBC=1)
    z_index = 0 if contour_band.upper() == 'DBA' else 1
    z_values = np.array([r[z_index] for r in siren.acoustic_results])
    
    print(f"\nStarting contour generation for Siren: {siren.name} ({contour_band}).")
    
    # 2. --- Interpolate to UTM Grid ---
    
    utm_grid_x, utm_grid_y, interpolated_z, utm_crs = interpolate_to_utm_grid(
        lon_points=lon_points, 
        lat_points=lat_points, 
        z_values=z_values, 
        resolution_m=resolution_m,
        buffer_m=buffer_m
    )
    
    # 3. --- Generate and Write Contours ---
    
    # Use the siren's unique filename generator for consistent file naming
    output_base_name = f"{siren.generate_unique_filename()}_{contour_band.lower()}"
    
    # Ensure CRS is passed as a string representation (e.g., 'EPSG:32617')
    crs_string = utm_crs.to_string() 
    
    features = output_contours_to_gis_v3_10(
        grid_x=utm_grid_x, 
        grid_y=utm_grid_y, 
        grid_z=interpolated_z, 
        levels=levels,
        input_crs=crs_string, 
        output_base_name=output_base_name,
        min_area_sq_meters=0.0
    )
    
    print(f"Contour generation complete for {siren.name}.")
    return features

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
    output_base_name: str = 'contours_utm',  #Maybe change this string to lat/long?
    min_area_sq_meters: float = 0.0
) -> List[Dict[str, Any]]:
    
    features = []
    unique_geometries = set()
    
    # Create transformer from UTM to WGS84
    from pyproj import Transformer
    transformer = Transformer.from_crs(input_crs, "EPSG:4326", always_xy=True)

    # 1. Generate Contours (Headless) - Logic remains the same
    # Matplotlib imports and calls need to be handled here.
    # Note: Using plt.close(fig) to prevent memory leaks in the headless environment.
    fig, ax = plt.subplots()
    CS = ax.contourf(grid_x, grid_y, grid_z, levels=levels, cmap='viridis')
    plt.close(fig)

    # 2. Access and Iterate over Filled Regions (Matplotlib 3.10 Fix)
    if not hasattr(CS, '_paths'):
        print("ERROR: CS object lacks the '_paths' attribute. Cannot extract polygons.")
        return features

    filled_path_collections = CS._paths

    for i, collection in enumerate(filled_path_collections):
        z_value = CS.levels[i]
        
        try:
            paths = collection.get_paths()
        except AttributeError:
            paths = [collection]
        
        for path in paths: 
            list_of_ring_vertices = path.to_polygons() 
            
            # --- Polygon Reconstruction ---
            exterior_coords = None
            interior_coords = []

            for ring_vertices in list_of_ring_vertices:
                current_ring = [tuple(v) for v in ring_vertices]
                
                # Check if the ring is the exterior (usually the first one) or an interior hole
                # Matplotlib's path.to_polygons() does not explicitly label exterior/interior, 
                # so we rely on the order provided: first is exterior, subsequent are holes.
                if exterior_coords is None:
                    exterior_coords = current_ring
                else:
                    interior_coords.append(current_ring)
            
            # 3. Filter and Store Polygons
            if exterior_coords:
                # Create Shapely Polygon in UTM coordinates
                polygon_utm = Polygon(exterior_coords)  # REMOVED interior_coords parameter
                polygon_wkt = polygon_utm.wkt
                
                # Remove duplicate geometries
                if polygon_wkt not in unique_geometries:
                    
                    # Area calculation is simple in UTM (meters)
                    area_m2 = abs(polygon_utm.area)
                    
                    if area_m2 >= min_area_sq_meters:
                        unique_geometries.add(polygon_wkt)
                        
                        polygon_wgs84 = transform(transformer.transform, polygon_utm)

                        features.append({
                            'geometry': polygon_wgs84,
                            'properties': {
                                'Z_LEVEL': float(z_value),
                                'AREA_M2': round(area_m2, 2)
                            }
                        })

    # 4. Define Schema and CRS for File Output
    schema = {
        'geometry': 'Polygon',
        'properties': {'Z_LEVEL': 'float', 'AREA_M2': 'float'}
    }
    
    # 5. Write to GeoJSON (Using input_crs)
    geojson_filename = f"{output_base_name}.geojson"
    with fiona.open(
        geojson_filename, 'w', driver='GeoJSON', crs="EPSG:4326", schema=schema
    ) as c:
        for feat in features:
            # Need to convert shapely geometry to fiona-compatible mapping
            c.write({'geometry': mapping(feat['geometry']), 'properties': feat['properties']})
    print(f"✅ Wrote {len(features)} features to {geojson_filename}")

    return features
