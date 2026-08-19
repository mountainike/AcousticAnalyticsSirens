"""
ReceiverGrid.py

Grid generation functions for acoustic analysis receivers.

Creates collections of Receiver objects in various patterns:
- Polar grids (concentric rings around a center point)
- Rectangular grids (uniform coverage of an area)
- Custom collections (arbitrary receiver locations)

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
from typing import List, Tuple
from pyproj import CRS, Transformer
from geopy.distance import geodesic
from geopy.point import Point

from Receiver import Receiver

_STANDARD_FREQUENCIES = np.array([
    63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
    1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000
])

_SILENT_SPECTRUM = np.full(22, -999.0)

# =============================================================================
# GRID GENERATION FUNCTIONS
# =============================================================================

def polar_grid(center_lat: float, 
               center_lon: float,
               spacing_m: float, 
               max_radius_m: float, 
               z_agl: float = 1.4) -> List[Receiver]:
    """
    Create a polar grid of receivers centered on a point.
    
    The grid consists of concentric rings, with the number of points
    per ring calculated to maintain approximately uniform spacing.
    The center point (r=0) is excluded.
    
    Args:
        center_lat: Latitude of grid center
        center_lon: Longitude of grid center
        spacing_m: Target spacing between points in meters
        max_radius_m: Maximum radius of grid in meters
        z_agl: Height above ground level for all receivers (default 1.4m)
    
    Returns:
        List of Receiver objects in polar pattern
    
    Example:
        >>> # Create 5km polar grid centered on siren
        >>> receivers = polar_grid(
        ...     center_lat=35.7796,
        ...     center_lon=-78.6382,
        ...     spacing_m=100,
        ...     max_radius_m=5000
        ... )
        >>> print(f"Created {len(receivers)} receivers")
    """
    point_tuples = _generate_polar_points(
        center_lat, center_lon, spacing_m, max_radius_m, z_agl
    )
    
    # Convert to Receiver objects
    receivers = [
    Receiver(lat, lon, z,
             spectrum=_SILENT_SPECTRUM.copy(),
             frequencies=_STANDARD_FREQUENCIES.copy())
             for lat, lon, z in point_tuples
            ]
    
    print(f"Created polar grid: {len(receivers):,} receivers")
    
    return receivers


def rectangular_grid(lower_left: Tuple[float, float],
                    upper_right: Tuple[float, float],
                    spacing_m: float,
                    z_agl: float = 1.4) -> List[Receiver]:
    """
    Create a rectangular grid covering a bounding box.
    
    Grid starts at lower-left corner and extends north and east with
    uniform spacing. Points do not extend beyond the upper-right boundary.
    
    Args:
        lower_left: (longitude, latitude) of SW corner
        upper_right: (longitude, latitude) of NE corner
        spacing_m: Grid spacing in meters
        z_agl: Height above ground level for all receivers (default 1.4m)
    
    Returns:
        List of Receiver objects in rectangular pattern
    
    Example:
        >>> # Create 100m grid over study area
        >>> receivers = rectangular_grid(
        ...     lower_left=(-78.65, 35.77),
        ...     upper_right=(-78.60, 35.80),
        ...     spacing_m=100
        ... )
    """
    point_tuples = _generate_rectangular_points(
        lower_left, upper_right, spacing_m, z_agl
    )
    
    # Convert to Receiver objects
    receivers = [
    Receiver(lat, lon, z,
             spectrum=_SILENT_SPECTRUM.copy(),
             frequencies=_STANDARD_FREQUENCIES.copy())
             for lat, lon, z in point_tuples
           ]
    
    return receivers


def from_coordinates(coordinates: List[Tuple[float, float, float]]) -> List[Receiver]:
    """
    Create receivers from a list of coordinate tuples.
    
    Useful for:
    - Single receiver points
    - Custom receiver collections
    - Converting existing coordinate lists
    
    Args:
        coordinates: List of (lat, lon, z_agl) tuples
    
    Returns:
        List of Receiver objects
    
    Example:
        >>> coords = [(35.77, -78.63, 1.4), (35.78, -78.64, 1.4)]
        >>> receivers = from_coordinates(coords)
    """
    if not coordinates:
        raise ValueError("Must provide at least one coordinate")
    
    receivers = [Receiver(lat, lon, z) for lat, lon, z in coordinates]
    
    return receivers


# =============================================================================
# GRID GENERATION INTERNALS (Private Functions)
# =============================================================================

def _generate_polar_points(center_lat: float,
                           center_lon: float,
                           spacing_m: float,
                           max_radius_m: float,
                           z_agl: float) -> List[Tuple[float, float, float]]:
    """
    Generate polar grid coordinate tuples using azimuthal equidistant projection.
    
    This method uses pyproj for accurate distance calculations that work
    correctly at any latitude.
    
    Args:
        center_lat: Grid center latitude
        center_lon: Grid center longitude
        spacing_m: Target spacing in meters
        max_radius_m: Maximum radius in meters
        z_agl: Height above ground
    
    Returns:
        List of (lat, lon, z_agl) tuples
    """
    # Define local CRS centered on the grid center
    local_crs = CRS.from_proj4(
        f"+proj=aeqd +lat_0={center_lat} +lon_0={center_lon} +units=m"
    )
    local_to_wgs84 = Transformer.from_crs(local_crs, "EPSG:4326", always_xy=True)
    
    # Generate radii (exclude r=0, the center point)
    radii = np.arange(spacing_m, max_radius_m + spacing_m, spacing_m)
    analysis_points = []
    
    for r in radii:
        # Calculate number of points needed to maintain spacing
        circumference = 2 * np.pi * r
        n_points = max(8, int(np.ceil(circumference / spacing_m)))
        
        # Generate angles (exclude endpoint to avoid duplicate at 0°/360°)
        angles_deg = np.linspace(0, 360, n_points, endpoint=False)
        angles_rad = np.deg2rad(angles_deg)
        
        # Calculate local coordinates
        x_local = r * np.cos(angles_rad)
        y_local = r * np.sin(angles_rad)
        
        # Transform to lat/lon
        lons, lats = local_to_wgs84.transform(x_local, y_local)
        
        # Add points to list
        for lat, lon in zip(lats, lons):
            analysis_points.append((lat, lon, z_agl))
    
    return analysis_points


def _generate_rectangular_points(lower_left: Tuple[float, float],
                                 upper_right: Tuple[float, float],
                                 spacing_m: float,
                                 z_agl: float) -> List[Tuple[float, float, float]]:
    """
    Generate rectangular grid coordinate tuples using geodesic distance calculations.
    
    Grid starts at lower-left corner and marches north and east using
    precise geodesic distance calculations.
    
    Args:
        lower_left: (lon, lat) of SW corner
        upper_right: (lon, lat) of NE corner
        spacing_m: Grid spacing in meters
        z_agl: Height above ground
    
    Returns:
        List of (lat, lon, z_agl) tuples
    """
    min_lon, min_lat = lower_left
    max_lon, max_lat = upper_right
    
    # Validate bounds
    if min_lon >= max_lon:
        raise ValueError(f"Invalid longitude bounds: min ({min_lon}) >= max ({max_lon})")
    if min_lat >= max_lat:
        raise ValueError(f"Invalid latitude bounds: min ({min_lat}) >= max ({max_lat})")
    if spacing_m <= 0:
        raise ValueError(f"Grid spacing must be positive, got {spacing_m}m")
    
    # Calculate study area dimensions
    width_m = geodesic((min_lat, min_lon), (min_lat, max_lon)).meters
    height_m = geodesic((min_lat, min_lon), (max_lat, min_lon)).meters
    
    print(f"\n{'='*60}")
    print(f"Creating Rectangular Grid")
    print(f"{'='*60}")
    print(f"  Bounds:")
    print(f"    SW: ({min_lat:.6f}°, {min_lon:.6f}°)")
    print(f"    NE: ({max_lat:.6f}°, {max_lon:.6f}°)")
    print(f"    Dimensions: {width_m:.0f}m (E-W) × {height_m:.0f}m (N-S)")
    print(f"  Parameters:")
    print(f"    Spacing: {spacing_m}m")
    print(f"    Height AGL: {z_agl}m")
    
    analysis_points = []
    current_lat = min_lat
    row_count = 0
    points_in_last_row = 0
    
    # March northward row by row
    while current_lat <= max_lat:
        current_lon = min_lon
        col_count = 0
        
        # March eastward along this row
        while current_lon <= max_lon:
            analysis_points.append((current_lat, current_lon, z_agl))
            col_count += 1
            
            # Move east by spacing_m
            point = Point(current_lat, current_lon)
            next_point = geodesic(meters=spacing_m).destination(point, bearing=90)
            current_lon = next_point.longitude
        
        points_in_last_row = col_count
        row_count += 1
        
        # Move north by spacing_m
        point = Point(current_lat, min_lon)
        next_point = geodesic(meters=spacing_m).destination(point, bearing=0)
        current_lat = next_point.latitude
    
    # Calculate actual coverage
    actual_width_m = (points_in_last_row - 1) * spacing_m if points_in_last_row > 1 else 0
    actual_height_m = (row_count - 1) * spacing_m if row_count > 1 else 0
    coverage_width_pct = (actual_width_m / width_m * 100) if width_m > 0 else 0
    coverage_height_pct = (actual_height_m / height_m * 100) if height_m > 0 else 0
    
    print(f"  Grid Created:")
    print(f"    Rows: {row_count}")
    print(f"    Columns: {points_in_last_row}")
    print(f"    Total Points: {len(analysis_points):,}")
    print(f"    Actual Coverage: {actual_width_m:.0f}m × {actual_height_m:.0f}m")
    print(f"    Coverage: {coverage_width_pct:.1f}% (E-W), {coverage_height_pct:.1f}% (N-S)")
    print(f"{'='*60}\n")
    
    return analysis_points


# =============================================================================
# VALIDATION FUNCTIONS
# =============================================================================

def validate_grid_parameters(lower_left: Tuple[float, float],
                            upper_right: Tuple[float, float],
                            spacing_m: float,
                            max_points: int = 1_000_000) -> Tuple[bool, str]:
    """
    Validate that grid parameters are reasonable before creating a grid.
    
    Args:
        lower_left: (lon, lat) of SW corner
        upper_right: (lon, lat) of NE corner
        spacing_m: Grid spacing in meters
        max_points: Maximum allowed number of points (safety limit)
    
    Returns:
        (is_valid, error_message)
        - is_valid: True if parameters are valid
        - error_message: Empty string if valid, otherwise error description
    
    Example:
        >>> valid, msg = validate_grid_parameters((-78.65, 35.77), (-78.60, 35.80), 100)
        >>> if not valid:
        ...     print(f"Error: {msg}")
    """
    min_lon, min_lat = lower_left
    max_lon, max_lat = upper_right
    
    # Check bounds
    if min_lon >= max_lon:
        return False, f"Invalid longitude bounds: min ({min_lon}) >= max ({max_lon})"
    
    if min_lat >= max_lat:
        return False, f"Invalid latitude bounds: min ({min_lat}) >= max ({max_lat})"
    
    # Check spacing
    if spacing_m <= 0:
        return False, f"Grid spacing must be positive, got {spacing_m}m"
    
    # Estimate grid size
    width_m = geodesic((min_lat, min_lon), (min_lat, max_lon)).meters
    height_m = geodesic((min_lat, min_lon), (max_lat, min_lon)).meters
    
    estimated_cols = int(width_m / spacing_m) + 1
    estimated_rows = int(height_m / spacing_m) + 1
    estimated_points = estimated_cols * estimated_rows
    
    if estimated_points > max_points:
        return False, (
            f"Grid would create ~{estimated_points:,} points (>{max_points:,}). "
            f"Consider increasing grid spacing or reducing study area."
        )
    
    return True, ""


# =============================================================================
# TESTING CODE
# =============================================================================

if __name__ == "__main__":
    print("Testing ReceiverGrid functions...\n")
    
    # Test 1: Single point
    print("TEST 1: Single point from coordinates")
    receivers = from_coordinates([(35.7796, -78.6382, 1.4)])
    print(f"  Created {len(receivers)} receiver")
    print(f"  First receiver: {receivers[0]}\n")
    
    # Test 2: Multiple arbitrary points
    print("TEST 2: Multiple points from coordinates")
    coords = [(35.77, -78.63, 1.4), (35.78, -78.64, 1.4), (35.79, -78.65, 1.4)]
    receivers = from_coordinates(coords)
    print(f"  Created {len(receivers)} receivers\n")
    
    # Test 3: Polar grid
    print("TEST 3: Polar grid")
    receivers = polar_grid(
        center_lat=35.7796,
        center_lon=-78.6382,
        spacing_m=200,
        max_radius_m=1000
    )
    print(f"  Created {len(receivers)} receivers in polar pattern\n")
    
    # Test 4: Rectangular grid
    print("TEST 4: Rectangular grid")
    receivers = rectangular_grid(
        lower_left=(-78.65, 35.77),
        upper_right=(-78.63, 35.79),
        spacing_m=200
    )
    
    # Test 5: Grid validation
    print("TEST 5: Grid validation")
    valid, msg = validate_grid_parameters((-78.65, 35.77), (-78.60, 35.80), 100)
    print(f"  Valid: {valid}, Message: '{msg}'")
    
    valid, msg = validate_grid_parameters((-78.60, 35.77), (-78.65, 35.80), 100)
    print(f"  Valid: {valid}, Message: '{msg}'")
    
    print("\n✅ All tests completed!")
