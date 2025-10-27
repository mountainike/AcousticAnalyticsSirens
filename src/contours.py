import numpy as np
from scipy.interpolate import griddata
import matplotlib.pyplot as plt
from fiona.crs import from_epsg # This import is not used in the provided code.
from shapely.geometry import mapping, LineString, Polygon
from shapely.ops import transform
import json
import geopandas as gpd
from typing import List, Tuple
import pyproj
from pyproj import CRS
import matplotlib.path as mpath
import matplotlib


def interpolate_to_utm_grid(
    lon_points: np.ndarray, 
    lat_points: np.ndarray, 
    z_values: np.ndarray, 
    resolution_m: float = 100.0,
    buffer_m: float = 50.0 # New input: added buffer around the data extent
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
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
        Tuple[np.ndarray, np.ndarray, np.ndarray]: 2D UTM Easting grid (X), 
        2D UTM Northing grid (Y), and 2D interpolated Z grid.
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
    
    # Target grid points for interpolation
    target_points = (utm_grid_x, utm_grid_y)
    
    # Use SciPy's griddata for interpolation
    interpolated_z = griddata(
        input_points, 
        z_values, 
        target_points, 
        method='linear'
    )
    
    print(f"Interpolated onto a grid with resolution {resolution_m:.1f}m and shape: {interpolated_z.shape}")
    
    return utm_grid_x, utm_grid_y, interpolated_z, utm_crs

import numpy as np
import pyproj
import matplotlib.pyplot as plt
import matplotlib.path as mpath
from shapely.geometry import Polygon
from shapely.ops import transform
import fiona
from typing import List, Dict, Any, Tuple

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
    input_crs: str, # NEW: The CRS string (e.g., 'EPSG:32610')
    output_base_name: str = 'contours_utm',
    min_area_sq_meters: float = 0.0
) -> List[Dict[str, Any]]:
    
    features = []
    unique_geometries = set()
    
    # 1. Generate Contours (Headless) - Logic remains the same
    # ... (Matplotlib contour generation) ...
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
                
                if not exterior_coords:
                    exterior_coords = current_ring
                else:
                    interior_coords.append(current_ring)
            
            # 3. Filter and Store Polygons
            if exterior_coords:
                polygon_utm = Polygon(exterior_coords, interior_coords)
                polygon_wkt = polygon_utm.wkt
                
                if polygon_wkt not in unique_geometries:
                    
                    # Call updated area function, passing the CRS
                    area_m2 = abs(polygon_utm.area)
                    
                    if area_m2 >= min_area_sq_meters:
                        unique_geometries.add(polygon_wkt)
                        
                        features.append({
                            'geometry': polygon_utm,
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
        geojson_filename, 'w', driver='GeoJSON', crs=input_crs, schema=schema
    ) as c:
        for feat in features:
            c.write({'geometry': feat['geometry'], 'properties': feat['properties']})
    print(f"✅ Wrote {len(features)} features to {geojson_filename}")

    # 6. Write to Shapefile (Using input_crs)
    shapefile_filename = f"{output_base_name}.shp"
    with fiona.open(
        shapefile_filename, 'w', driver='ESRI Shapefile', crs=input_crs, schema=schema
    ) as c:
        for feat in features:
            c.write({'geometry': feat['geometry'], 'properties': feat['properties']})
    print(f"✅ Wrote {len(features)} features to {shapefile_filename}")

    return features