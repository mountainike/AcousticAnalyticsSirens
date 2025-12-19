"""
FEMA Compliance Module
======================

Complete FEMA compliance system for siren analysis:
1. Calculates FEMA compliance based on population density
2. Generates visualization overlay (GeoJSON) with bold red boundary and white stippled fill

FEMA Requirements for sirens around nuclear facilities:
- Areas with <2000 people/sq mi: must have ≥60 dBC
- Areas with ≥2000 people/sq mi: must have ≥70 dBC
"""

import numpy as np
from scipy.interpolate import griddata
from skimage import measure
from shapely.geometry import Polygon, MultiPolygon, mapping
from shapely.ops import unary_union, transform
import pyproj
from pyproj import CRS, Transformer
from typing import List, Dict, Any, Tuple
import fiona
from SirenClass import Siren


# ============================================================================
# PART 1: FEMA COMPLIANCE CALCULATION
# ============================================================================

def calculate_FEMA_compliance(siren, study_area):
    """
    Calculate FEMA compliance for all receiver points in a siren's coverage area.
    
    Compares calculated SPL against FEMA requirements based on population density.
    Stores result in siren.FEMA_compliance as a binary array (1=compliant, 0=non-compliant).
    
    Args:
        siren: Siren object with acoustic_results already calculated
        study_area: StudyArea object with census density data loaded
    
    Returns:
        None (modifies siren object in place by adding FEMA_compliance attribute)
    
    Raises:
        ValueError: If acoustic results not calculated or census data not loaded
    """
    # Validate inputs
    if siren.acoustic_results is None:
        raise ValueError(f"Siren '{siren.name}': Must calculate acoustic results before checking FEMA compliance")
    
    if 'CENSUS' not in study_area.rasters:
        raise ValueError(
            "Census density data not loaded in StudyArea. "
            "Create StudyArea with calcCensus=True to enable FEMA compliance checking."
        )
    
    print(f"\nCalculating FEMA compliance for siren: {siren.name}")
    print("-" * 60)
    
    # Extract receiver locations from analysis_points
    # Format: [(lat, lon), (lat, lon), ...]
    receiver_points = [(lat, lon) for lat, lon, z_agl in siren.analysis_points]
    
    # Sample census density at all receiver points
    print(f"Sampling census density at {len(receiver_points)} receiver points...")
    densities = study_area.batch_sample_points(
        receiver_points, 
        raster_key='CENSUS'
    )
    
    # Extract dBC values from acoustic_results
    # Format: acoustic_results is List[(dBA, dBC)]
    spl_dbc = np.array([dbc for dba, dbc in siren.acoustic_results])
    
    # Determine required SPL for each point based on population density
    required_spl = np.where(densities >= 2000, 70, 60)
    
    # Check compliance: 1 if SPL meets or exceeds requirement, 0 otherwise
    siren.FEMA_compliance = (spl_dbc >= required_spl).astype(np.uint8)
    
    # Calculate and report statistics
    _report_compliance_statistics(siren, densities, spl_dbc, required_spl)
    
    print(f"✅ FEMA compliance calculated for siren: {siren.name}")


def _report_compliance_statistics(siren, densities, spl_dbc, required_spl):
    """
    Helper function to calculate and print compliance statistics.
    
    Args:
        siren: Siren object with FEMA_compliance calculated
        densities: Array of population densities at each receiver point
        spl_dbc: Array of calculated sound levels (dBC)
        required_spl: Array of required sound levels based on density
    """
    total_points = len(siren.FEMA_compliance)
    compliant_points = np.sum(siren.FEMA_compliance)
    compliance_rate = 100 * compliant_points / total_points
    
    print(f"\nCompliance Summary:")
    print(f"  Total receiver points: {total_points:,}")
    print(f"  Compliant points: {compliant_points:,} ({compliance_rate:.1f}%)")
    print(f"  Non-compliant points: {total_points - compliant_points:,} ({100 - compliance_rate:.1f}%)")
    
    # Breakdown by density category
    high_density_mask = densities >= 2000
    low_density_mask = (densities > 0) & (densities < 2000)
    unpopulated_mask = densities == 0
    
    if np.any(high_density_mask):
        high_density_compliant = np.sum(siren.FEMA_compliance[high_density_mask])
        high_density_total = np.sum(high_density_mask)
        high_density_rate = 100 * high_density_compliant / high_density_total
        avg_spl = np.mean(spl_dbc[high_density_mask])
        
        print(f"\n  High Density Areas (≥2000 people/sq mi, requires ≥70 dBC):")
        print(f"    Points: {high_density_total:,}")
        print(f"    Compliant: {high_density_compliant:,} ({high_density_rate:.1f}%)")
        print(f"    Average SPL: {avg_spl:.1f} dBC")
    
    if np.any(low_density_mask):
        low_density_compliant = np.sum(siren.FEMA_compliance[low_density_mask])
        low_density_total = np.sum(low_density_mask)
        low_density_rate = 100 * low_density_compliant / low_density_total
        avg_spl = np.mean(spl_dbc[low_density_mask])
        
        print(f"\n  Low Density Areas (<2000 people/sq mi, requires ≥60 dBC):")
        print(f"    Points: {low_density_total:,}")
        print(f"    Compliant: {low_density_compliant:,} ({low_density_rate:.1f}%)")
        print(f"    Average SPL: {avg_spl:.1f} dBC")
    
    if np.any(unpopulated_mask):
        unpopulated_total = np.sum(unpopulated_mask)
        print(f"\n  Unpopulated Areas (0 people/sq mi):")
        print(f"    Points: {unpopulated_total:,} ({100*unpopulated_total/total_points:.1f}%)")
        print(f"    Note: No FEMA requirement for unpopulated areas")


# ============================================================================
# PART 2: FEMA COMPLIANCE OVERLAY GENERATION
# ============================================================================

def generate_fema_compliance_overlay(
    siren: Siren,
    resolution_m: float = 20.0,
    buffer_m: float = 100.0
) -> List[Dict[str, Any]]:
    """
    Generates a GeoJSON overlay showing FEMA non-compliant areas.
    
    Creates polygons for areas where the siren does not meet FEMA requirements.
    Uses siren.generate_unique_filename() for consistent file naming.
    
    Visual style:
    - Bold red boundary (4px)
    - White stippled fill (30% opacity)
    
    Args:
        siren (Siren): Siren object with FEMA_compliance calculated
        resolution_m (float): Grid resolution for polygon generation
        buffer_m (float): Buffer around data extent
    
    Returns:
        List[Dict[str, Any]]: GeoJSON-compatible feature dictionaries
    """
    # Validate inputs
    if not hasattr(siren, 'FEMA_compliance') or siren.FEMA_compliance is None:
        raise ValueError(
            f"Siren '{siren.name}' does not have FEMA compliance calculated. "
            "Run calculate_FEMA_compliance() first."
        )
    
    if siren.analysis_points is None or len(siren.analysis_points) == 0:
        raise ValueError(f"Siren '{siren.name}' has no analysis points.")
    
    print(f"\nGenerating FEMA compliance overlay for siren: {siren.name}")
    
    # Generate unique filename using siren's method (same as contours)
    output_base_name = f"{siren.generate_unique_filename()}_fema_compliance"
    
    # 1. --- Prepare Data Arrays ---
    
    # Extract coordinates from analysis_points
    lon_points = np.array([p[1] for p in siren.analysis_points])  # Longitude
    lat_points = np.array([p[0] for p in siren.analysis_points])  # Latitude
    
    # Use FEMA_compliance as z-values (0 = non-compliant, 1 = compliant)
    compliance_values = siren.FEMA_compliance.astype(float)
    
    # DIAGNOSTIC: Check the raw compliance data
    print(f"  Raw compliance data check:")
    print(f"    Total points: {len(compliance_values)}")
    print(f"    Data type: {compliance_values.dtype}")
    print(f"    Value range: [{compliance_values.min()}, {compliance_values.max()}]")
    print(f"    Non-compliant (0): {np.sum(compliance_values == 0)} ({100*np.sum(compliance_values == 0)/len(compliance_values):.1f}%)")
    print(f"    Compliant (1): {np.sum(compliance_values == 1)} ({100*np.sum(compliance_values == 1)/len(compliance_values):.1f}%)")
    print(f"    Unique values: {np.unique(compliance_values)}")
    
    # Verify we have both compliant and non-compliant areas
    if np.all(compliance_values == 1):
        print(f"  ⚠️  WARNING: All areas are compliant - no overlay needed")
        return []
    
    if np.all(compliance_values == 0):
        print(f"  ⚠️  WARNING: All areas are non-compliant - this seems wrong")
    
    # 2. --- Interpolate to UTM Grid ---
    
    utm_grid_x, utm_grid_y, compliance_grid, utm_crs = _interpolate_compliance_to_utm_grid(
        lon_points=lon_points,
        lat_points=lat_points,
        compliance_values=compliance_values,
        resolution_m=resolution_m,
        buffer_m=buffer_m
    )
    
    # 3. --- Generate Non-Compliant Polygon ---
    
    non_compliant_features = _extract_non_compliant_polygons(
        grid_x=utm_grid_x,
        grid_y=utm_grid_y,
        compliance_grid=compliance_grid,
        utm_crs=utm_crs
    )
    
    # 4. --- Write to GeoJSON ---
    
    if non_compliant_features:
        _write_fema_overlay_to_file(non_compliant_features, output_base_name)
        print(f"✅ FEMA compliance overlay generated: {len(non_compliant_features)} feature(s)")
    else:
        print(f"✅ All areas are FEMA compliant - no overlay file created")
    
    return non_compliant_features


def _interpolate_compliance_to_utm_grid(
    lon_points: np.ndarray,
    lat_points: np.ndarray,
    compliance_values: np.ndarray,
    resolution_m: float = 20.0,
    buffer_m: float = 100.0
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, CRS]:
    """
    Interpolates compliance values onto a UTM grid.
    
    Similar to interpolate_to_utm_grid in ContourLogic.py but optimized for binary data.
    """
    # Determine UTM zone
    center_lon = np.mean(lon_points)
    center_lat = np.mean(lat_points)
    
    utm_zone = int((center_lon + 180) / 6) + 1
    epsg_code = 32600 + utm_zone
    utm_crs = CRS.from_epsg(epsg_code)
    utm_epsg = utm_crs.to_string()
    
    # Transform to UTM
    transformer = pyproj.Transformer.from_crs("epsg:4326", utm_epsg, always_xy=True).transform
    utm_easting_points, utm_northing_points = transformer(lon_points, lat_points)
    
    print(f"  Transforming {len(lon_points)} compliance points to UTM: {utm_epsg}")
    
    # Define grid bounds
    min_x = np.array(utm_easting_points).min() - buffer_m
    max_x = np.array(utm_easting_points).max() + buffer_m
    min_y = np.array(utm_northing_points).min() - buffer_m
    max_y = np.array(utm_northing_points).max() + buffer_m
    
    # Create grid
    x_range = np.arange(min_x, max_x, resolution_m)
    y_range = np.arange(min_y, max_y, resolution_m)
    utm_grid_x, utm_grid_y = np.meshgrid(x_range, y_range)
    
    # Interpolate compliance values
    input_points = np.vstack((utm_easting_points, utm_northing_points)).T
    target_points_flat = np.vstack([utm_grid_x.ravel(), utm_grid_y.ravel()]).T
    grid_shape = utm_grid_x.shape
    
    # DIAGNOSTIC: Check input data
    print(f"  Input diagnostics:")
    print(f"    Input points shape: {input_points.shape}")
    print(f"    Target points shape: {target_points_flat.shape}")
    print(f"    Compliance values shape: {compliance_values.shape}")
    print(f"    Compliance values range: [{compliance_values.min():.2f}, {compliance_values.max():.2f}]")
    print(f"    Unique compliance values: {np.unique(compliance_values)}")
    print(f"    Non-compliant count: {np.sum(compliance_values == 0)}")
    print(f"    Compliant count: {np.sum(compliance_values == 1)}")
    
    # Use nearest neighbor for binary data to avoid interpolation artifacts
    compliance_flat = griddata(
        input_points,
        compliance_values,
        target_points_flat,
        method='nearest'
    )
    
    # DIAGNOSTIC: Check output
    print(f"  Output diagnostics:")
    print(f"    Interpolated shape: {compliance_flat.shape}")
    print(f"    Interpolated range: [{np.nanmin(compliance_flat):.2f}, {np.nanmax(compliance_flat):.2f}]")
    print(f"    Unique interpolated values: {np.unique(compliance_flat[~np.isnan(compliance_flat)])}")
    print(f"    NaN count: {np.sum(np.isnan(compliance_flat))}")
    print(f"    Zero count: {np.sum(compliance_flat == 0)}")
    print(f"    One count: {np.sum(compliance_flat == 1)}")
    
    compliance_grid = compliance_flat.reshape(grid_shape)
    
    # Mark edges as compliant (1) to avoid edge artifacts
    compliance_grid = np.nan_to_num(compliance_grid, nan=1.0)
    
    print(f"  Interpolated onto grid: {compliance_grid.shape}")
    
    return utm_grid_x, utm_grid_y, compliance_grid, utm_crs


"""
SIMPLE TOPOLOGY-BASED APPROACH
================================

This uses the natural topology from find_contours() to determine
exterior rings vs holes based on containment.

No pre-labeling, no winding order assumptions - just pure containment logic.
"""

def _extract_non_compliant_polygons(
    grid_x: np.ndarray,
    grid_y: np.ndarray,
    compliance_grid: np.ndarray,
    utm_crs: CRS
) -> List[Dict[str, Any]]:
    """
    Extracts non-compliant polygons using natural topology.
    
    Determines exterior vs holes by containment relationships.
    """
    from skimage import measure
    from shapely.geometry import Point
    
    features = []
    
    # Check if there are any non-compliant areas
    non_compliant_count = np.sum(compliance_grid < 0.5)
    
    if non_compliant_count == 0:
        print("  ✅ All areas are FEMA compliant")
        return features
    
    print(f"  Processing {non_compliant_count} non-compliant pixels...")
    
    # Get grid parameters for coordinate conversion
    dx = grid_x[0, 1] - grid_x[0, 0]
    dy = grid_y[1, 0] - grid_y[0, 0]
    origin_x = grid_x[0, 0]
    origin_y = grid_y[0, 0]
    
    # Find ALL contours in the compliance grid (no pre-labeling)
    # This returns boundaries between compliant (>=0.5) and non-compliant (<0.5)
    contours = measure.find_contours(compliance_grid, 0.5)
    
    print(f"  Found {len(contours)} contour(s) total")
    
    if len(contours) == 0:
        return features
    
    # Convert all contours to UTM coordinates and create Shapely polygons
    polygons = []  # List of (polygon, index)
    
    for i, contour in enumerate(contours):
        utm_coords = []
        for row, col in contour:
            x = origin_x + col * dx
            y = origin_y + row * dy
            utm_coords.append((x, y))
        
        if len(utm_coords) >= 3:
            try:
                poly = Polygon(utm_coords)
                if poly.is_valid:
                    polygons.append((poly, i))
                    print(f"    Contour {i}: {len(utm_coords)} points, area = {poly.area:.0f} m²")
            except:
                continue
    
    if not polygons:
        print("  No valid polygons created")
        return features
    
    # Build containment hierarchy
    # For each polygon, find which other polygons it contains
    print(f"  Building containment hierarchy...")
    
    # Structure: {parent_index: [child_indices]}
    containment = {}
    
    for i, (poly_i, idx_i) in enumerate(polygons):
        children = []
        for j, (poly_j, idx_j) in enumerate(polygons):
            if i != j:
                # Check if poly_i contains poly_j
                # Use a point inside poly_j to test containment
                interior_point = poly_j.representative_point()
                if poly_i.contains(interior_point):
                    children.append(j)
        
        if children:
            containment[i] = children
            print(f"    Polygon {idx_i} contains {len(children)} other polygon(s)")
    
    # Determine which polygons are top-level (not contained by anything)
    contained_polygons = set()
    for children in containment.values():
        contained_polygons.update(children)
    
    top_level = [i for i in range(len(polygons)) if i not in contained_polygons]
    
    print(f"  Found {len(top_level)} top-level polygon(s)")
    
    # Build final polygons with holes
    final_polygons = []
    
    for parent_idx in top_level:
        parent_poly, parent_contour_idx = polygons[parent_idx]
        
        # Find direct children (holes in this polygon)
        direct_children = containment.get(parent_idx, [])
        
        # Get the exterior ring
        exterior_coords = list(parent_poly.exterior.coords)
        
        # Get holes (children that are not themselves parents of other children)
        holes = []
        for child_idx in direct_children:
            child_poly, child_contour_idx = polygons[child_idx]
            
            # Check if this child contains other polygons
            # If it does, it's a "lake" (non-compliant area inside compliant area)
            # and should be processed separately as its own top-level polygon
            if child_idx in containment:
                # This child has its own children - process it separately
                continue
            
            # This is a true hole (compliant island in non-compliant area)
            holes.append(list(child_poly.exterior.coords))
        
        # Create polygon with holes
        try:
            if holes:
                final_poly = Polygon(exterior_coords, holes=holes)
                print(f"    Created polygon from contour {parent_contour_idx} with {len(holes)} hole(s), area = {final_poly.area:.0f} m²")
            else:
                final_poly = Polygon(exterior_coords)
                print(f"    Created polygon from contour {parent_contour_idx} with no holes, area = {final_poly.area:.0f} m²")
            
            if final_poly.is_valid and not final_poly.is_empty and final_poly.area > 100:
                final_polygons.append(final_poly)
            
        except Exception as e:
            print(f"    Error creating polygon from contour {parent_contour_idx}: {e}")
            continue
    
    if not final_polygons:
        print("  No valid polygons after processing")
        return features
    
    print(f"  Created {len(final_polygons)} final polygon(s)")
    
    # Merge all polygons
    from shapely.ops import unary_union
    merged_utm = unary_union(final_polygons)
    
    print(f"  After union: {merged_utm.geom_type}, area = {merged_utm.area:.0f} m²")
    
    # Ensure MultiPolygon
    if merged_utm.geom_type == 'Polygon':
        merged_utm = MultiPolygon([merged_utm])
    
    # Transform to WGS84
    transformer = Transformer.from_crs(utm_crs, "EPSG:4326", always_xy=True)
    polygon_wgs84 = transform(transformer.transform, merged_utm)
    
    # Calculate area
    if merged_utm.geom_type == 'Polygon':
        area_m2 = abs(merged_utm.area)
    else:
        area_m2 = sum(abs(poly.area) for poly in merged_utm.geoms)
    
    print(f"  Final non-compliant area: {area_m2:,.0f} m² ({area_m2/1e6:.2f} km²)")
    
    # Create feature
    features.append({
        'geometry': polygon_wgs84,
        'properties': {
            'TYPE': 'FEMA_NON_COMPLIANT',
            'AREA_M2': round(area_m2, 2),
            'DESCRIPTION': 'Areas not meeting FEMA siren coverage requirements',
            'STROKE': '#FF0000',
            'STROKE_WIDTH': 4,
            'FILL': '#FFFFFF',
            'FILL_OPACITY': 0.3,
            'FILL_PATTERN': 'stipple'
        }
    })
    
    print(f"  ✅ Created {len(features)} feature(s) for output")
    
    return features

def _write_fema_overlay_to_file(
    features: List[Dict[str, Any]],
    output_base_name: str
):
    """
    Writes FEMA compliance overlay to GeoJSON file.
    """
    if not features:
        return
    
    schema = {
        'geometry': 'MultiPolygon',
        'properties': {
            'TYPE': 'str',
            'AREA_M2': 'float',
            'DESCRIPTION': 'str',
            'STROKE': 'str',
            'STROKE_WIDTH': 'int',
            'FILL': 'str',
            'FILL_OPACITY': 'float',
            'FILL_PATTERN': 'str'
        }
    }
    
    geojson_filename = f"{output_base_name}.geojson"
    
    with fiona.open(
        geojson_filename, 'w',
        driver='GeoJSON',
        crs="EPSG:4326",
        schema=schema
    ) as f:
        for feat in features:
            f.write({
                'geometry': mapping(feat['geometry']),
                'properties': feat['properties']
            })
    
    print(f"  📄 Wrote FEMA overlay to: {geojson_filename}")


# ============================================================================
# PART 3: CONVENIENCE FUNCTION - ALL-IN-ONE
# ============================================================================

def calculate_and_generate_fema_overlay(
    siren: Siren,
    study_area,
    resolution_m: float = 20.0,
    buffer_m: float = 100.0
) -> List[Dict[str, Any]]:
    """
    All-in-one function: Calculate FEMA compliance and generate overlay.
    
    Args:
        siren: Siren object with acoustic results
        study_area: StudyArea with census data
        resolution_m: Grid resolution for overlay
        buffer_m: Buffer around data extent
    
    Returns:
        List of GeoJSON features for the overlay
    """
    # Step 1: Calculate compliance
    calculate_FEMA_compliance(siren, study_area)
    
    # Step 2: Generate overlay
    overlay_features = generate_fema_compliance_overlay(
        siren=siren,
        resolution_m=resolution_m,
        buffer_m=buffer_m
    )
    
    return overlay_features