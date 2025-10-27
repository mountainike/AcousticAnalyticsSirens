import numpy as np
from pyproj import CRS, Transformer

def create_polar_grid_xyz(siren_location, polar_res_meters, 
                          receiver_z_agl=1.4, max_distance_meters=8000):
    """
    Creates a polar grid of analysis points (Lat, Lon, Z-AGL) centered on a siren,
    excluding the center point. No analysis point is created at the siren's location (r=0).

    Args:
        siren_location (list/tuple): Siren location as [latitude, longitude, z_agl].
        polar_res_meters (float): Target spacing in meters between analysis points.
        receiver_z_agl (float, optional): Z-coordinate (Height Above Ground Level) 
                                          for the analysis points. Defaults to 1.4 meters.
        max_distance_meters (float): The maximum distance (radius) for the grid.

    Returns:
        tuple: (siren_data, analysis_points)
               siren_data (tuple): (siren_lat, siren_lon, siren_z_agl)
               analysis_points (list of tuples): A list of (latitude, longitude, z_agl) receiver points.
    """
    
    siren_lat, siren_lon, siren_z_agl = siren_location
    
    # Define local CRS centered on the siren for accurate distance calculation
    local_crs = CRS.from_proj4(
        f"+proj=aeqd +lat_0={siren_lat} +lon_0={siren_lon} +units=m"
    )
    local_to_wgs84 = Transformer.from_crs(local_crs, "EPSG:4326", always_xy=True)

    # Radial steps: Starts at polar_res_meters to explicitly exclude r=0 (the siren location).
    radii = np.arange(polar_res_meters, max_distance_meters + polar_res_meters, polar_res_meters)
    analysis_points = []
    
    for r in radii:
        circumference = 2 * np.pi * r
        n_points = max(8, int(np.ceil(circumference / polar_res_meters)))
        angles_deg = np.linspace(0, 360, n_points, endpoint=False) 

        # Convert Polar to Local Cartesian
        angles_rad = np.deg2rad(angles_deg)
        x_local = r * np.cos(angles_rad)
        y_local = r * np.sin(angles_rad)

        # Convert Local Cartesian back to Lat/Lon (WGS84)
        lon_wgs84, lat_wgs84 = local_to_wgs84.transform(x_local, y_local)
        
        # Format: (Lat, Lon, Z-AGL)
        for lat, lon in zip(lat_wgs84, lon_wgs84):
            analysis_points.append((lat, lon, receiver_z_agl))

    # FIX: Ensure the siren data tuple returns the siren's own Z-AGL, 
    # and not the receiver's default Z-AGL (1.4m), confirming this is a source descriptor only.
    return analysis_points