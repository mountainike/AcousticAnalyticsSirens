"""
RectangularGrid.py

Module for creating rectangular analysis grids for combined contour calculations.
When combined contour modes are selected, all sirens share a single rectangular grid
rather than each having their own polar grid.

Author: Bruce
Date: January 2026
"""

from geopy.distance import geodesic
from geopy.point import Point
from typing import List, Tuple


def create_rectangular_grid(
    lower_left: Tuple[float, float],
    upper_right: Tuple[float, float],
    grid_spacing_m: float,
    grid_height_m: float
) -> List[Tuple[float, float, float]]:
    """
    Creates a rectangular grid of analysis points for combined contour calculations.
    
    The grid starts at the lower-left (SW) corner of the study area and extends
    north and east using uniform spacing in meters. Grid points do NOT extend
    beyond the study area bounds, which means some portion of the northern and
    eastern edges may not be included in the final grid.
    
    Args:
        lower_left (tuple): (longitude, latitude) of the SW corner of study area
        upper_right (tuple): (longitude, latitude) of the NE corner of study area
        grid_spacing_m (float): Spacing between grid points in meters
        grid_height_m (float): Height above ground level for all analysis points (typically 1.4m)
    
    Returns:
        list: List of (latitude, longitude, z_agl) tuples representing each grid point.
              Format matches SirenClass.analysis_points for compatibility.
    
    Example:
        >>> lower_left = (-82.5, 35.5)  # (lon, lat)
        >>> upper_right = (-82.4, 35.6)
        >>> points = create_rectangular_grid(lower_left, upper_right, 100.0, 1.4)
        >>> print(f"Generated {len(points)} grid points")
    """
    min_lon, min_lat = lower_left
    max_lon, max_lat = upper_right
    
    # Calculate study area dimensions for logging
    width_m = geodesic((min_lat, min_lon), (min_lat, max_lon)).meters
    height_m = geodesic((min_lat, min_lon), (max_lat, min_lon)).meters
    
    print(f"\n{'='*60}")
    print(f"Creating Rectangular Grid for Combined Contours")
    print(f"{'='*60}")
    print(f"  Study Area Bounds:")
    print(f"    SW Corner: ({min_lat:.6f}°, {min_lon:.6f}°)")
    print(f"    NE Corner: ({max_lat:.6f}°, {max_lon:.6f}°)")
    print(f"    Dimensions: {width_m:.0f}m (E-W) × {height_m:.0f}m (N-S)")
    print(f"  Grid Parameters:")
    print(f"    Spacing: {grid_spacing_m}m")
    print(f"    Analysis Height: {grid_height_m}m AGL")
    
    analysis_points = []
    
    # Start at the lower-left corner
    current_lat = min_lat
    row_count = 0
    points_in_last_row = 0
    
    # Move northward (latitude increases) row by row
    while current_lat <= max_lat:
        current_lon = min_lon
        col_count = 0
        
        # Move eastward (longitude increases) along this row
        while current_lon <= max_lon:
            # Add this grid point in the format SirenClass expects
            # (latitude, longitude, height_AGL)
            analysis_points.append((current_lat, current_lon, grid_height_m))
            col_count += 1
            
            # Calculate next longitude (move east by grid_spacing_m)
            point = Point(current_lat, current_lon)
            next_point = geodesic(meters=grid_spacing_m).destination(point, bearing=90)  # 90° = East
            current_lon = next_point.longitude
        
        points_in_last_row = col_count
        row_count += 1
        
        # Calculate next latitude (move north by grid_spacing_m)
        # Use min_lon to maintain column alignment across rows
        point = Point(current_lat, min_lon)
        next_point = geodesic(meters=grid_spacing_m).destination(point, bearing=0)  # 0° = North
        current_lat = next_point.latitude
    
    # Calculate approximate coverage
    actual_width_m = (points_in_last_row - 1) * grid_spacing_m
    actual_height_m = (row_count - 1) * grid_spacing_m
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


def validate_grid_parameters(
    lower_left: Tuple[float, float],
    upper_right: Tuple[float, float],
    grid_spacing_m: float
) -> Tuple[bool, str]:
    """
    Validates that grid parameters are reasonable before creating the grid.
    
    Args:
        lower_left: (lon, lat) of SW corner
        upper_right: (lon, lat) of NE corner
        grid_spacing_m: Grid spacing in meters
    
    Returns:
        tuple: (is_valid, error_message)
               is_valid is True if parameters are valid, False otherwise
               error_message is empty string if valid, otherwise contains description
    """
    min_lon, min_lat = lower_left
    max_lon, max_lat = upper_right
    
    # Check bounds are valid
    if min_lon >= max_lon:
        return False, f"Invalid longitude bounds: min ({min_lon}) >= max ({max_lon})"
    
    if min_lat >= max_lat:
        return False, f"Invalid latitude bounds: min ({min_lat}) >= max ({max_lat})"
    
    # Check grid spacing is positive
    if grid_spacing_m <= 0:
        return False, f"Grid spacing must be positive, got {grid_spacing_m}m"
    
    # Check if grid would be too large
    width_m = geodesic((min_lat, min_lon), (min_lat, max_lon)).meters
    height_m = geodesic((min_lat, min_lon), (max_lat, min_lon)).meters
    
    estimated_cols = int(width_m / grid_spacing_m) + 1
    estimated_rows = int(height_m / grid_spacing_m) + 1
    estimated_points = estimated_cols * estimated_rows
    
    MAX_POINTS = 1_000_000  # Safety limit
    if estimated_points > MAX_POINTS:
        return False, (
            f"Grid would create ~{estimated_points:,} points (>{MAX_POINTS:,}). "
            f"Consider increasing grid spacing or reducing study area."
        )
    
    return True, ""


if __name__ == "__main__":
    # Example usage for testing
    print("RectangularGrid.py - Testing rectangular grid generation\n")
    
    # Example: Small area in Asheville, NC
    lower_left = (-82.56, 35.58)  # (lon, lat) - SW corner
    upper_right = (-82.54, 35.60)  # (lon, lat) - NE corner
    grid_spacing = 100.0  # meters
    analysis_height = 1.4  # meters AGL
    
    # Validate first
    is_valid, error_msg = validate_grid_parameters(lower_left, upper_right, grid_spacing)
    if not is_valid:
        print(f"ERROR: {error_msg}")
    else:
        # Create the grid
        points = create_rectangular_grid(lower_left, upper_right, grid_spacing, analysis_height)
        
        # Show first few points
        print("First 5 grid points:")
        for i, (lat, lon, z) in enumerate(points[:5]):
            print(f"  {i+1}. ({lat:.6f}°, {lon:.6f}°, {z}m AGL)")
        
        print(f"\n... {len(points)-10} more points ...\n")
        
        # Show last few points
        print("Last 5 grid points:")
        for i, (lat, lon, z) in enumerate(points[-5:], start=len(points)-4):
            print(f"  {i}. ({lat:.6f}°, {lon:.6f}°, {z}m AGL)")
