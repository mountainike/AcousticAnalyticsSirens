"""
FEMA Vector Analysis Module
============================

Vector-based FEMA compliance calculation using polygon intersections.

This approach:
1. Uses exact census block boundaries (no interpolation)
2. Intersects with acoustic contours (precise geometric alignment)
3. Clips to EPZ boundary
4. Calculates population coverage statistics

Requirements:
- Census blocks with population and density
- Combined acoustic contours (60 dBC and 70 dBC from all sirens)
- EPZ boundary polygon
"""

import numpy as np
import pandas as pd
import geopandas as gpd
import csv
from shapely.geometry import Polygon, MultiPolygon, shape, mapping
from shapely.ops import unary_union  # Kept for backward compatibility
try:
    from shapely import union_all
except ImportError:
    # Fallback for older shapely versions
    from shapely.ops import unary_union as union_all
from typing import Union, Dict, List, Tuple
import fiona
from dataclasses import dataclass


# ============================================================================
# HARDCODED EPZ FOR TESTING
# ============================================================================
# TODO: Replace with actual EPZ file loading when GUI is implemented

# Example EPZ: Circular boundary around a test location
# Center point: (lon, lat) - adjust for your test site
EPZ_CENTER_LON = -82.5180595  # Example: Asheville, NC
EPZ_CENTER_LAT = 35.61057

EPZ_RADIUS_DEGREES = 0.04  # Approximately 11 km

def get_test_epz() -> Polygon:
    """
    Returns a hardcoded test EPZ boundary for development.
    
    In production, this will be replaced with loading from file.
    """
    from shapely.geometry import Point
    center = Point(EPZ_CENTER_LON, EPZ_CENTER_LAT)
    epz_boundary = center.buffer(EPZ_RADIUS_DEGREES)
    
    print(f"\n⚠️  Using hardcoded test EPZ:")
    print(f"   Center: ({EPZ_CENTER_LON}, {EPZ_CENTER_LAT})")
    print(f"   Radius: ~{EPZ_RADIUS_DEGREES * 111:.1f} km")
    print(f"   Area: {epz_boundary.area * (111 * 111):.1f} km²")
    
    return epz_boundary


# ============================================================================
# DATA STRUCTURES
# ============================================================================

@dataclass
class FEMAComplianceResult:
    """Results from FEMA compliance analysis."""
    
    # Geometry outputs (WGS84)
    compliant_geometry: Union[Polygon, MultiPolygon]
    noncompliant_geometry: Union[Polygon, MultiPolygon]
    
    # Overall statistics
    total_epz_population: float
    compliant_population: float
    noncompliant_population: float
    compliance_rate: float  # Fraction 0.0 to 1.0
    
    # Breakdown by density category
    low_density_stats: Dict[str, float]  # <2000 people/sq mi
    high_density_stats: Dict[str, float]  # >=2000 people/sq mi
    
    # Detailed per-block results for debugging/validation
    block_details: List[Dict]
    
    def print_summary(self):
        """Print a formatted summary of compliance results."""
        print("\n" + "="*70)
        print("FEMA COMPLIANCE ANALYSIS RESULTS")
        print("="*70)
        
        print(f"\nTotal EPZ Population (populated blocks only): {self.total_epz_population:,.0f}")
        print(f"Compliant Population: {self.compliant_population:,.0f} ({self.compliance_rate*100:.1f}%)")
        print(f"Non-Compliant Population: {self.noncompliant_population:,.0f} ({(1-self.compliance_rate)*100:.1f}%)")
        print(f"\nNote: Zero population blocks are included in compliant geometry but")
        print(f"      excluded from population statistics (no coverage required)")
        
        print("\n--- Low Density Areas (<2000 people/sq mi, requires ≥60 dBC) ---")
        ld = self.low_density_stats
        print(f"  Total Population: {ld['total_pop']:,.0f}")
        print(f"  Compliant: {ld['compliant_pop']:,.0f} ({ld['compliance_rate']*100:.1f}%)")
        print(f"  Census Blocks: {ld['num_blocks']}")
        
        print("\n--- High Density Areas (≥2000 people/sq mi, requires ≥70 dBC) ---")
        hd = self.high_density_stats
        print(f"  Total Population: {hd['total_pop']:,.0f}")
        print(f"  Compliant: {hd['compliant_pop']:,.0f} ({hd['compliance_rate']*100:.1f}%)")
        print(f"  Census Blocks: {hd['num_blocks']}")
        
        print("="*70 + "\n")


# ============================================================================
# MAIN ANALYSIS FUNCTION
# ============================================================================

def calculate_fema_compliance_vector(
    census_gdf: gpd.GeoDataFrame,
    acoustic_contour_60dbc: Union[Polygon, MultiPolygon],
    acoustic_contour_70dbc: Union[Polygon, MultiPolygon],
    epz_boundary: Union[Polygon, MultiPolygon],
    density_threshold: float = 2000.0
) -> FEMAComplianceResult:
    """
    Calculate FEMA compliance using vector polygon intersections.
    
    This is the core analysis function that:
    1. Clips census blocks to EPZ boundary
    2. Filters out zero population blocks (included in compliant geometry)
    3. Determines required SPL based on population density
    4. Intersects with appropriate acoustic contours
    5. Calculates population coverage statistics
    
    Zero population blocks are automatically included in compliant geometry since
    they require no coverage (no people to alert).
    
    Args:
        census_gdf: GeoDataFrame with census blocks containing:
                   - geometry: Block polygon
                   - population: Number of people
                   - density: People per square mile
                   - area_land_sqm: Land area in square meters
        acoustic_contour_60dbc: Polygon(s) showing areas with ≥60 dBC coverage
        acoustic_contour_70dbc: Polygon(s) showing areas with ≥70 dBC coverage
        epz_boundary: Emergency Planning Zone boundary polygon
        density_threshold: Population density threshold (default 2000 people/sq mi)
    
    Returns:
        FEMAComplianceResult with geometries, statistics, and detailed breakdowns
    """
    
    print("\n" + "="*70)
    print("FEMA COMPLIANCE VECTOR ANALYSIS")
    print("="*70)
    
    # Step 1: Clip census blocks to EPZ
    print("\nStep 1: Clipping census blocks to EPZ boundary...")
    epz_census_blocks = _clip_census_to_epz(census_gdf, epz_boundary)
    
    if len(epz_census_blocks) == 0:
        raise ValueError("No census blocks found within EPZ boundary")
    
    print(f"  ✅ {len(epz_census_blocks)} census blocks within EPZ")
    print(f"  Total EPZ population: {epz_census_blocks['population'].sum():,.0f}")
    
    # Step 2: Filter out zero population blocks (they don't require coverage)
    print("\nStep 2: Filtering zero population blocks...")
    zero_pop_blocks = epz_census_blocks[epz_census_blocks['population'] == 0]
    populated_blocks = epz_census_blocks[epz_census_blocks['population'] > 0]
    
    print(f"  Zero population blocks (excluded from analysis): {len(zero_pop_blocks)} blocks")
    print(f"  Populated blocks (requiring coverage): {len(populated_blocks)} blocks, "
          f"{populated_blocks['population'].sum():,.0f} people")
    
    if len(populated_blocks) == 0:
        raise ValueError("No populated census blocks found within EPZ boundary")
    
    # Step 3: Categorize populated blocks by density threshold
    print("\nStep 3: Categorizing populated blocks by density threshold...")
    low_density_blocks = populated_blocks[populated_blocks['density'] < density_threshold]
    high_density_blocks = populated_blocks[populated_blocks['density'] >= density_threshold]
    
    print(f"  Low density (<{density_threshold:.0f}): {len(low_density_blocks)} blocks, "
          f"{low_density_blocks['population'].sum():,.0f} people")
    print(f"  High density (≥{density_threshold:.0f}): {len(high_density_blocks)} blocks, "
          f"{high_density_blocks['population'].sum():,.0f} people")
    
    # Step 4: Calculate compliance for each category
    print("\nStep 4: Calculating compliance by density category...")
    
    # Low density: requires 60 dBC
    print("  Processing low density blocks (≥60 dBC requirement)...")
    low_density_results = _calculate_block_compliance(
        low_density_blocks,
        acoustic_contour_60dbc,
        requirement_dbc=60
    )
    
    # High density: requires 70 dBC
    print("  Processing high density blocks (≥70 dBC requirement)...")
    high_density_results = _calculate_block_compliance(
        high_density_blocks,
        acoustic_contour_70dbc,
        requirement_dbc=70
    )
    
    # Step 5: Combine results
    print("\nStep 5: Combining results...")
    all_block_details = low_density_results + high_density_results
    
    # Aggregate statistics
    total_epz_pop = sum(block['total_population'] for block in all_block_details)
    compliant_pop = sum(block['compliant_population'] for block in all_block_details)
    noncompliant_pop = sum(block['noncompliant_population'] for block in all_block_details)
    
    compliance_rate = compliant_pop / total_epz_pop if total_epz_pop > 0 else 0.0
    
    # Low density stats
    low_density_stats = {
        'num_blocks': len(low_density_results),
        'total_pop': sum(b['total_population'] for b in low_density_results),
        'compliant_pop': sum(b['compliant_population'] for b in low_density_results),
        'noncompliant_pop': sum(b['noncompliant_population'] for b in low_density_results),
        'compliance_rate': 0.0
    }
    if low_density_stats['total_pop'] > 0:
        low_density_stats['compliance_rate'] = (
            low_density_stats['compliant_pop'] / low_density_stats['total_pop']
        )
    
    # High density stats
    high_density_stats = {
        'num_blocks': len(high_density_results),
        'total_pop': sum(b['total_population'] for b in high_density_results),
        'compliant_pop': sum(b['compliant_population'] for b in high_density_results),
        'noncompliant_pop': sum(b['noncompliant_population'] for b in high_density_results),
        'compliance_rate': 0.0
    }
    if high_density_stats['total_pop'] > 0:
        high_density_stats['compliance_rate'] = (
            high_density_stats['compliant_pop'] / high_density_stats['total_pop']
        )
    
    # Step 5: Create combined geometries
    print("\nStep 5: Creating combined compliance geometries...")
    
    # Compliant areas include all blocks that meet requirements
    compliant_polygons = [
        block['compliant_geometry'] 
        for block in all_block_details 
        if block['compliant_geometry'] is not None and not block['compliant_geometry'].is_empty
    ]
    
    # Add zero population blocks to compliant geometry (no coverage required)
    if len(zero_pop_blocks) > 0:
        print(f"  Adding {len(zero_pop_blocks)} zero-population blocks to compliant areas...")
        for idx, row in zero_pop_blocks.iterrows():
            if row.geometry is not None and not row.geometry.is_empty:
                compliant_polygons.append(row.geometry)
    
    noncompliant_polygons = [
        block['noncompliant_geometry'] 
        for block in all_block_details 
        if block['noncompliant_geometry'] is not None and not block['noncompliant_geometry'].is_empty
    ]
    
    if compliant_polygons:
        compliant_geometry = union_all(compliant_polygons)
    else:
        compliant_geometry = Polygon()  # Empty polygon
    
    if noncompliant_polygons:
        noncompliant_geometry = union_all(noncompliant_polygons)
    else:
        noncompliant_geometry = Polygon()  # Empty polygon
    
    print(f"  ✅ Compliant geometry: {compliant_geometry.geom_type}")
    print(f"  ✅ Non-compliant geometry: {noncompliant_geometry.geom_type}")
    
    # Create result object
    result = FEMAComplianceResult(
        compliant_geometry=compliant_geometry,
        noncompliant_geometry=noncompliant_geometry,
        total_epz_population=total_epz_pop,
        compliant_population=compliant_pop,
        noncompliant_population=noncompliant_pop,
        compliance_rate=compliance_rate,
        low_density_stats=low_density_stats,
        high_density_stats=high_density_stats,
        block_details=all_block_details
    )
    
    return result

def run_fema_compliance_from_gui(
    census_gdf: gpd.GeoDataFrame,
    combined_contour_file: str,
    epz_boundary_file: str = None,
    epz_boundary_gdf: gpd.GeoDataFrame = None,
    output_directory: str = None
) -> FEMAComplianceResult:
    """
    High-level wrapper for running FEMA compliance from GUI.
    
    This function orchestrates the entire workflow:
    - Loads acoustic contours (60 & 70 dBC)
    - Loads or uses provided EPZ boundary
    - Runs compliance analysis
    - Exports results to GeoJSON files
    
    Args:
        census_gdf: Census block GeoDataFrame from StudyArea
        combined_contour_file: Path to combined acoustic contour GeoJSON
        epz_boundary_file: Path to EPZ boundary file (optional if epz_boundary_gdf provided)
        epz_boundary_gdf: Pre-loaded EPZ boundary GeoDataFrame (optional if epz_boundary_file provided)
        output_directory: Optional directory for output files (defaults to same as input)
    
    Returns:
        FEMAComplianceResult object with geometries and statistics
        
    Raises:
        ValueError: If required contour levels not found or neither EPZ source provided
        FileNotFoundError: If input files don't exist
    """
    import os
    
    if epz_boundary_file is None and epz_boundary_gdf is None:
        raise ValueError("Must provide either epz_boundary_file or epz_boundary_gdf")
    
    print("\n" + "="*70)
    print("FEMA COMPLIANCE WORKFLOW")
    print("="*70)
    
    # Step 1: Load acoustic contours
    print("\nLoading acoustic contours...")
    contour_60dbc = load_acoustic_contour_from_geojson(combined_contour_file, level=60.0)
    contour_70dbc = load_acoustic_contour_from_geojson(combined_contour_file, level=70.0)
    
    # Step 2: Load or use provided EPZ boundary
    print("\nLoading EPZ boundary...")
    if epz_boundary_gdf is not None:
        print("  Using pre-loaded EPZ boundary (avoiding redundant file I/O)")
        epz_boundary = epz_boundary_gdf.union_all()
    else:
        epz_boundary = load_epz_from_file(epz_boundary_file)
    
    # Step 3: Run analysis
    print("\nRunning FEMA compliance analysis...")
    result = calculate_fema_compliance_vector(
        census_gdf=census_gdf,
        acoustic_contour_60dbc=contour_60dbc,
        acoustic_contour_70dbc=contour_70dbc,
        epz_boundary=epz_boundary
    )
    
    # Step 4: Print summary
    result.print_summary()
    
    # Step 5: Export results
    print("\nExporting results to GeoJSON...")
    
    # Determine output directory
    if output_directory is None:
        output_directory = os.path.dirname(combined_contour_file)
    
    # Generate output filenames
    base_name = os.path.splitext(os.path.basename(combined_contour_file))[0]
    compliant_file = os.path.join(output_directory, f"{base_name}_fema_compliant.geojson")
    noncompliant_file = os.path.join(output_directory, f"{base_name}_fema_noncompliant.geojson")
    
    export_compliance_to_geojson(
        result,
        compliant_filename=compliant_file,
        noncompliant_filename=noncompliant_file
    )
    
    # Export compliance metrics by county to CSV
    csv_file = os.path.join(output_directory, f"{base_name}_fema_compliance_metrics.csv")
    export_compliance_metrics_csv(result, csv_file)
    
    # Export per-block details to CSV
    block_csv_file = os.path.join(output_directory, f"{base_name}_fema_block_details.csv")
    export_block_details_to_csv(result, block_csv_file)
    
    # Attach file paths to result for GUI access
    result.compliant_file_path = compliant_file
    result.noncompliant_file_path = noncompliant_file
    result.metrics_csv_path = csv_file
    
    # Step 6: Export categorized census blocks for validation
    print("\nExporting categorized census blocks for validation...")
    try:
        census_files = export_census_blocks_by_density(
            census_gdf=census_gdf,
            epz_boundary=epz_boundary,
            output_directory=output_directory
        )
        print(f"  ✅ Census block files exported for validation")
    except Exception as e:
        print(f"  ⚠️  Could not export census blocks: {e}")
    
    print("\n✅ FEMA compliance workflow complete!")
    
    return result

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

def _clip_census_to_epz(
    census_gdf: gpd.GeoDataFrame,
    epz_boundary: Union[Polygon, MultiPolygon]
) -> gpd.GeoDataFrame:
    """
    Clip census blocks to EPZ boundary and calculate clipped populations.
    
    Args:
        census_gdf: Full census block GeoDataFrame
        epz_boundary: EPZ boundary polygon
    
    Returns:
        GeoDataFrame with clipped census blocks and adjusted populations
    """
    # Use spatial index for efficient intersection detection
    potential_matches_idx = census_gdf.sindex.intersection(epz_boundary.bounds)
    potential_matches = census_gdf.iloc[list(potential_matches_idx)]
    
    # Perform actual intersection
    clipped_blocks = []
    
    for idx, block in potential_matches.iterrows():
        try:
            # Intersect block with EPZ
            intersection = block.geometry.intersection(epz_boundary)
            
            if intersection.is_empty:
                continue
            
            # Calculate area ratio for population scaling
            original_area = block['area_land_sqm']
            
            # Calculate intersection area in same units (WGS84 degrees squared)
            # For accurate area, we'd need to project, but for ratio it's okay
            original_area_deg2 = block.geometry.area
            clipped_area_deg2 = intersection.area
            
            if original_area_deg2 == 0:
                area_ratio = 0
            else:
                area_ratio = clipped_area_deg2 / original_area_deg2
            
            # Scale population by area ratio
            clipped_population = block['population'] * area_ratio
            clipped_area_sqm = original_area * area_ratio
            
            # Create new block entry
            clipped_blocks.append({
                'geometry': intersection,
                'geoid': block['geoid'],
                'population': clipped_population,
                'density': block['density'],  # Density remains the same (intensity property)
                'area_land_sqm': clipped_area_sqm,
                'original_population': block['population'],
                'area_ratio': area_ratio,
                'state_name': block.get('state_name', 'Unknown'),
                'county_name': block.get('county_name', 'Unknown'),
                'state_fips': block.get('state_fips', 'Unknown'),
                'county_fips': block.get('county_fips', 'Unknown')
            })
        except Exception as e:
            print(f"  Warning: Error processing block {block.get('geoid', 'unknown')}: {e}")
            continue
    
    # Convert to GeoDataFrame
    if not clipped_blocks:
        # No blocks intersect EPZ - return empty GeoDataFrame with proper structure
        clipped_gdf = gpd.GeoDataFrame(
            columns=['geometry', 'geoid', 'population', 'density', 'area_land_sqm', 
                     'original_population', 'area_ratio', 'state_name', 'county_name',
                     'state_fips', 'county_fips'],
            crs=census_gdf.crs
        )
        clipped_gdf = clipped_gdf.set_geometry('geometry')
    else:
        # Normal case - blocks found
        # Create DataFrame first, then convert to GeoDataFrame
        import pandas as pd
        df = pd.DataFrame(clipped_blocks)
        clipped_gdf = gpd.GeoDataFrame(df, geometry='geometry', crs=census_gdf.crs)
    
    return clipped_gdf


def _calculate_block_compliance(
    blocks_gdf: gpd.GeoDataFrame,
    acoustic_contour: Union[Polygon, MultiPolygon],
    requirement_dbc: int
) -> List[Dict]:
    """
    Calculate compliance for a set of census blocks against an acoustic contour.
    
    Args:
        blocks_gdf: Census blocks to analyze
        acoustic_contour: Acoustic coverage polygon (areas meeting requirement)
        requirement_dbc: Required dBC level (60 or 70)
    
    Returns:
        List of dictionaries with per-block compliance details
    """
    results = []
    
    for idx, block in blocks_gdf.iterrows():
        block_geom = block.geometry
        block_pop = block['population']
        block_area = block.geometry.area  # In WGS84 degrees squared
        
        # Calculate compliant area (intersection with acoustic contour)
        compliant_geom = block_geom.intersection(acoustic_contour)
        
        # Calculate non-compliant area (block minus acoustic coverage)
        noncompliant_geom = block_geom.difference(acoustic_contour)
        
        # Calculate area ratios
        if block_area > 0:
            compliant_area_ratio = compliant_geom.area / block_area
            noncompliant_area_ratio = noncompliant_geom.area / block_area
        else:
            compliant_area_ratio = 0
            noncompliant_area_ratio = 0
        
        # Calculate populations (assuming uniform distribution within block)
        compliant_pop = block_pop * compliant_area_ratio
        noncompliant_pop = block_pop * noncompliant_area_ratio
        
        # Store results
        results.append({
            'geoid': block['geoid'],
            'density': block['density'],
            'density_category': 'low_density' if block['density'] < 2000 else 'high_density',
            'requirement_dbc': requirement_dbc,
            'total_population': block_pop,
            'compliant_population': compliant_pop,
            'noncompliant_population': noncompliant_pop,
            'compliant_geometry': compliant_geom if not compliant_geom.is_empty else None,
            'noncompliant_geometry': noncompliant_geom if not noncompliant_geom.is_empty else None,
            'compliance_rate': compliant_pop / block_pop if block_pop > 0 else 0,
            'state_name': block.get('state_name', 'Unknown'),
            'county_name': block.get('county_name', 'Unknown'),
            'state_fips': block.get('state_fips', 'Unknown'),
            'county_fips': block.get('county_fips', 'Unknown')
        })
    
    return results


def export_census_blocks_by_density(
    census_gdf: gpd.GeoDataFrame,
    epz_boundary: Union[Polygon, MultiPolygon],
    output_directory: str = None,
    density_threshold: float = 2000.0
):
    """
    Export census blocks categorized by population density for visualization.
    
    Creates three separate GeoJSON files:
    1. High density blocks (>=2000 people/sq mi)
    2. Low density blocks (<2000 people/sq mi, excluding zero population)
    3. Zero population blocks
    
    Args:
        census_gdf: Census block GeoDataFrame with population and density
        epz_boundary: EPZ boundary polygon to clip census blocks
        output_directory: Directory for output files (defaults to current directory)
        density_threshold: Population density threshold (default 2000 people/sq mi)
    
    Returns:
        Dictionary with paths to the three output files
    """
    import os
    
    if output_directory is None:
        output_directory = os.getcwd()
    
    print("\n" + "="*70)
    print("EXPORTING CENSUS BLOCKS BY DENSITY")
    print("="*70)
    
    # Step 1: Clip census blocks to EPZ
    print("\nStep 1: Clipping census blocks to EPZ boundary...")
    epz_census_blocks = _clip_census_to_epz(census_gdf, epz_boundary)
    
    if len(epz_census_blocks) == 0:
        raise ValueError("No census blocks found within EPZ boundary")
    
    print(f"  ✅ {len(epz_census_blocks)} census blocks within EPZ")
    
    # Step 2: Categorize blocks
    print("\nStep 2: Categorizing census blocks...")
    
    # Zero population blocks
    zero_pop_blocks = epz_census_blocks[epz_census_blocks['population'] == 0].copy()
    
    # Non-zero population blocks
    non_zero_blocks = epz_census_blocks[epz_census_blocks['population'] > 0].copy()
    
    # Split non-zero into high and low density
    high_density_blocks = non_zero_blocks[non_zero_blocks['density'] >= density_threshold].copy()
    low_density_blocks = non_zero_blocks[non_zero_blocks['density'] < density_threshold].copy()
    
    print(f"  High density (≥{density_threshold:.0f} ppl/sq mi): {len(high_density_blocks)} blocks, "
          f"{high_density_blocks['population'].sum():,.0f} people")
    print(f"  Low density (<{density_threshold:.0f} ppl/sq mi): {len(low_density_blocks)} blocks, "
          f"{low_density_blocks['population'].sum():,.0f} people")
    print(f"  Zero population: {len(zero_pop_blocks)} blocks")
    
    # Step 3: Add category labels and styling info
    print("\nStep 3: Adding category labels...")
    
    high_density_blocks['category'] = 'HIGH_DENSITY'
    high_density_blocks['category_desc'] = f'≥{density_threshold:.0f} people/sq mi (requires 70 dBC)'
    high_density_blocks['fill_color'] = '#FF0000'  # Red
    high_density_blocks['stroke_color'] = '#990000'
    
    low_density_blocks['category'] = 'LOW_DENSITY'
    low_density_blocks['category_desc'] = f'<{density_threshold:.0f} people/sq mi (requires 60 dBC)'
    low_density_blocks['fill_color'] = '#FFFF00'  # Yellow
    low_density_blocks['stroke_color'] = '#999900'
    
    zero_pop_blocks['category'] = 'ZERO_POPULATION'
    zero_pop_blocks['category_desc'] = 'No population (no coverage required)'
    zero_pop_blocks['fill_color'] = '#CCCCCC'  # Gray
    zero_pop_blocks['stroke_color'] = '#666666'
    
    # Step 4: Export to GeoJSON files
    print("\nStep 4: Exporting to GeoJSON files...")
    
    output_files = {}
    
    # Export high density
    if len(high_density_blocks) > 0:
        high_density_file = os.path.join(output_directory, 'census_blocks_high_density.geojson')
        high_density_blocks.to_file(high_density_file, driver='GeoJSON')
        output_files['high_density'] = high_density_file
        print(f"  ✅ High density: {high_density_file}")
    else:
        print(f"  ⚠️  No high density blocks to export")
    
    # Export low density
    if len(low_density_blocks) > 0:
        low_density_file = os.path.join(output_directory, 'census_blocks_low_density.geojson')
        low_density_blocks.to_file(low_density_file, driver='GeoJSON')
        output_files['low_density'] = low_density_file
        print(f"  ✅ Low density: {low_density_file}")
    else:
        print(f"  ⚠️  No low density blocks to export")
    
    # Export zero population
    if len(zero_pop_blocks) > 0:
        zero_pop_file = os.path.join(output_directory, 'census_blocks_zero_population.geojson')
        zero_pop_blocks.to_file(zero_pop_file, driver='GeoJSON')
        output_files['zero_population'] = zero_pop_file
        print(f"  ✅ Zero population: {zero_pop_file}")
    else:
        print(f"  ⚠️  No zero population blocks to export")
    
    # Also create a combined file with all blocks
    combined_blocks = gpd.GeoDataFrame(
        pd.concat([high_density_blocks, low_density_blocks, zero_pop_blocks], ignore_index=True),
        crs=epz_census_blocks.crs
    )
    combined_file = os.path.join(output_directory, 'census_blocks_all_categories.geojson')
    combined_blocks.to_file(combined_file, driver='GeoJSON')
    output_files['combined'] = combined_file
    print(f"  ✅ Combined (all categories): {combined_file}")
    
    print("\n" + "="*70)
    print(f"✅ Exported {len(output_files)} census block files")
    print("="*70 + "\n")
    
    return output_files


def export_compliance_metrics_csv(
    result: FEMAComplianceResult,
    output_filename: str
):
    """
    Export FEMA compliance metrics by county to CSV.
    
    Creates a CSV with compliance statistics broken down by county,
    plus a total row for the entire EPZ.
    
    Args:
        result: FEMAComplianceResult object with block_details
        output_filename: Path to output CSV file
    """
    import csv
    from collections import defaultdict
    
    print(f"\nExporting compliance metrics by county to CSV...")
    
    # Extract county FIPS from GEOID (first 5 characters: SS CCC where SS=state, CCC=county)
    # GEOID format: SSCCCTTTTTTGGGG (state, county, tract, block group, block)
    
    county_stats = defaultdict(lambda: {
        'total_population': 0.0,
        'compliant_population': 0.0,
        'noncompliant_population': 0.0,
        'num_blocks': 0,
        'low_density_blocks': 0,
        'high_density_blocks': 0
    })
    
    # Aggregate by county
    for block in result.block_details:
        geoid = block['geoid']
        county_fips = geoid[:5]  # Extract state + county FIPS
        
        stats = county_stats[county_fips]
        stats['total_population'] += block['total_population']
        stats['compliant_population'] += block['compliant_population']
        stats['noncompliant_population'] += block['noncompliant_population']
        stats['num_blocks'] += 1
        
        # Store state and county names (same for all blocks in same county)
        if 'state_name' not in stats or stats['state_name'] == '':
            stats['state_name'] = block.get('state_name', 'Unknown')
            stats['county_name'] = block.get('county_name', 'Unknown')
        
        # Track density categories
        if block['requirement_dbc'] == 60:
            stats['low_density_blocks'] += 1
        elif block['requirement_dbc'] == 70:
            stats['high_density_blocks'] += 1
    
    # Calculate compliance rates
    for county_fips, stats in county_stats.items():
        if stats['total_population'] > 0:
            stats['compliance_rate'] = stats['compliant_population'] / stats['total_population']
        else:
            stats['compliance_rate'] = 0.0
    
    # Write CSV
    with open(output_filename, 'w', newline='') as csvfile:
        fieldnames = [
            'state',
            'county',
            'num_blocks',
            'low_density_blocks',
            'high_density_blocks',
            'total_population',
            'compliant_population',
            'noncompliant_population',
            'compliance_rate',
            'compliance_percent'
        ]
        
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        writer.writeheader()
        
        # Write county rows (sorted by state and county name)
        for county_fips in sorted(county_stats.keys()):
            stats = county_stats[county_fips]
            writer.writerow({
                'state': stats.get('state_name', 'Unknown'),
                'county': stats.get('county_name', 'Unknown'),
                'num_blocks': stats['num_blocks'],
                'low_density_blocks': stats['low_density_blocks'],
                'high_density_blocks': stats['high_density_blocks'],
                'total_population': f"{stats['total_population']:.2f}",
                'compliant_population': f"{stats['compliant_population']:.2f}",
                'noncompliant_population': f"{stats['noncompliant_population']:.2f}",
                'compliance_rate': f"{stats['compliance_rate']:.6f}",
                'compliance_percent': f"{stats['compliance_rate']*100:.2f}%"
            })
        
        # Write total EPZ row
        writer.writerow({
            'state': 'TOTAL',
            'county': 'EPZ',
            'num_blocks': sum(s['num_blocks'] for s in county_stats.values()),
            'low_density_blocks': sum(s['low_density_blocks'] for s in county_stats.values()),
            'high_density_blocks': sum(s['high_density_blocks'] for s in county_stats.values()),
            'total_population': f"{result.total_epz_population:.2f}",
            'compliant_population': f"{result.compliant_population:.2f}",
            'noncompliant_population': f"{result.noncompliant_population:.2f}",
            'compliance_rate': f"{result.compliance_rate:.6f}",
            'compliance_percent': f"{result.compliance_rate*100:.2f}%"
        })
    
    print(f"  ✅ Wrote compliance metrics to: {output_filename}")
    
    # Print summary to console
    print(f"\n  Summary by County:")
    print(f"  {'County FIPS':<15} {'Blocks':<10} {'Population':<15} {'Compliant':<15} {'Rate':<10}")
    print(f"  {'-'*70}")
    
    for county_fips in sorted(county_stats.keys()):
        stats = county_stats[county_fips]
        print(f"  {county_fips:<15} {stats['num_blocks']:<10} "
              f"{stats['total_population']:>14,.0f} {stats['compliant_population']:>14,.0f} "
              f"{stats['compliance_rate']*100:>8.1f}%")
    
    print(f"  {'-'*70}")
    print(f"  {'TOTAL EPZ':<15} {sum(s['num_blocks'] for s in county_stats.values()):<10} "
          f"{result.total_epz_population:>14,.0f} {result.compliant_population:>14,.0f} "
          f"{result.compliance_rate*100:>8.1f}%")


# ============================================================================
# FILE I/O FUNCTIONS
# ============================================================================

def export_compliance_to_geojson(
    result: FEMAComplianceResult,
    compliant_filename: str = "fema_compliant.geojson",
    noncompliant_filename: str = "fema_noncompliant.geojson"
):
    """
    Export compliance geometries to GeoJSON files.
    
    Args:
        result: FEMAComplianceResult object
        compliant_filename: Output filename for compliant areas
        noncompliant_filename: Output filename for non-compliant areas
    """
    
    # Schema for output files
    schema = {
        'geometry': 'MultiPolygon',
        'properties': {
            'TYPE': 'str',
            'POPULATION': 'float',
            'COMPLIANCE_RATE': 'float',
            'DESCRIPTION': 'str'
        }
    }
    
    # Write compliant areas
    if not result.compliant_geometry.is_empty:
        # Ensure MultiPolygon
        if result.compliant_geometry.geom_type == 'Polygon':
            geom = MultiPolygon([result.compliant_geometry])
        else:
            geom = result.compliant_geometry
        
        with fiona.open(
            compliant_filename, 'w',
            driver='GeoJSON',
            crs='EPSG:4326',
            schema=schema
        ) as f:
            f.write({
                'geometry': mapping(geom),
                'properties': {
                    'TYPE': 'COMPLIANT',
                    'POPULATION': round(result.compliant_population, 1),
                    'COMPLIANCE_RATE': round(result.compliance_rate, 3),
                    'DESCRIPTION': 'Areas meeting FEMA siren coverage requirements'
                }
            })
        
        print(f"✅ Wrote compliant areas to: {compliant_filename}")
    else:
        print(f"⚠️  No compliant areas to write")
    
    # Write non-compliant areas
    if not result.noncompliant_geometry.is_empty:
        # Ensure MultiPolygon
        if result.noncompliant_geometry.geom_type == 'Polygon':
            geom = MultiPolygon([result.noncompliant_geometry])
        else:
            geom = result.noncompliant_geometry
        
        with fiona.open(
            noncompliant_filename, 'w',
            driver='GeoJSON',
            crs='EPSG:4326',
            schema=schema
        ) as f:
            f.write({
                'geometry': mapping(geom),
                'properties': {
                    'TYPE': 'NON_COMPLIANT',
                    'POPULATION': round(result.noncompliant_population, 1),
                    'COMPLIANCE_RATE': round(1.0 - result.compliance_rate, 3),
                    'DESCRIPTION': 'Areas NOT meeting FEMA siren coverage requirements'
                }
            })
        
        print(f"✅ Wrote non-compliant areas to: {noncompliant_filename}")
    else:
        print(f"⚠️  No non-compliant areas to write")


def export_block_details_to_csv(
    result: FEMAComplianceResult,
    csv_filename: str = "fema_block_details.csv"
):
    """
    Export per-block compliance details to CSV file.
    
    Args:
        result: FEMAComplianceResult object containing block_details
        csv_filename: Output CSV filename
    """
    
    if not result.block_details:
        print("⚠️  No block details to export")
        return
    
    # Open CSV file for writing
    with open(csv_filename, 'w', newline='', encoding='utf-8') as csvfile:
        fieldnames = [
            'State',
            'County', 
            'Block_ID',
            'Block_Density',
            'Block_Population',
            'Compliant_Population',
            'Noncompliant_Population',
            'Compliance_Percent'
        ]
        
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        writer.writeheader()
        
        # Write each block
        for block in result.block_details:
            # Get state and county names from the block data
            state_name = block.get('state_name', 'Unknown')
            county_name = block.get('county_name', 'Unknown')
            geoid = str(block.get('geoid', ''))
            
            # Determine density category
            density_category = 'low' if block['density_category'] == 'low_density' else 'high'
            
            # Calculate compliant and noncompliant populations
            total_pop = block['total_population']
            compliant_pop = block['compliant_population']
            noncompliant_pop = block['noncompliant_population']
            compliance_pct = block['compliance_rate'] * 100.0
            
            # Write row
            writer.writerow({
                'State': state_name,
                'County': county_name,
                'Block_ID': geoid,
                'Block_Density': density_category,
                'Block_Population': int(total_pop),
                'Compliant_Population': int(compliant_pop),
                'Noncompliant_Population': int(noncompliant_pop),
                'Compliance_Percent': f"{compliance_pct:.1f}"
            })
    
    print(f"✅ Wrote {len(result.block_details)} block details to: {csv_filename}")


def load_acoustic_contour_from_geojson(
    geojson_file: str,
    level: float
) -> Union[Polygon, MultiPolygon]:
    """
    Load a specific acoustic contour level from a GeoJSON file.
    
    Args:
        geojson_file: Path to GeoJSON file containing acoustic contours
        level: The Z_LEVEL value to extract (e.g., 60.0 for 60 dBC)
    
    Returns:
        Polygon or MultiPolygon representing the contour
    """
    gdf = gpd.read_file(geojson_file)
    
    # Filter to the requested level
    level_features = gdf[gdf['Z_LEVEL'] == level]
    
    if len(level_features) == 0:
        raise ValueError(f"No features found with Z_LEVEL={level} in {geojson_file}")
    
    # Union all polygons at this level
    contour_geom = level_features.union_all()
    
    print(f"✅ Loaded {level} dBC contour from {geojson_file}: {contour_geom.geom_type}")
    
    return contour_geom


def load_epz_from_file(epz_file: str) -> Union[Polygon, MultiPolygon]:
    """
    Load EPZ boundary from GeoJSON or Shapefile.
    
    Args:
        epz_file: Path to EPZ boundary file
    
    Returns:
        Polygon or MultiPolygon representing the EPZ
    """
    gdf = gpd.read_file(epz_file)
    
    # Union all features (in case EPZ is stored as multiple polygons)
    epz_geom = gdf.union_all()
    
    print(f"✅ Loaded EPZ boundary from {epz_file}: {epz_geom.geom_type}")
    
    return epz_geom


# ============================================================================
# TESTING / EXAMPLE USAGE
# ============================================================================

if __name__ == "__main__":
    """
    Example usage - demonstrates how to call the analysis function.
    
    In practice, this would be called from your main application after
    generating combined acoustic contours.
    """
    
    print("\n" + "="*70)
    print("FEMA VECTOR ANALYSIS - EXAMPLE USAGE")
    print("="*70)
    print("\nThis is a template showing how to use the module.")
    print("Actual usage requires:")
    print("  1. StudyArea with census data loaded")
    print("  2. Combined acoustic contour GeoJSON files")
    print("  3. EPZ boundary file (or hardcoded test EPZ)")
    print("\nExample code:")
    print("-" * 70)
    
    example_code = """
# 1. Load census data from StudyArea
from StudyArea_class import StudyArea
study_area = StudyArea(lower_left, upper_right, calcCensus=True)
census_gdf = study_area.census_gdf

# 2. Load combined acoustic contours
contour_60dbc = load_acoustic_contour_from_geojson(
    'combined_acoustic_contours_dbc.geojson', 
    level=60.0
)
contour_70dbc = load_acoustic_contour_from_geojson(
    'combined_acoustic_contours_dbc.geojson', 
    level=70.0
)

# 3. Load or create EPZ boundary
epz_boundary = get_test_epz()  # Or: load_epz_from_file('epz.geojson')

# 4. Run analysis
result = calculate_fema_compliance_vector(
    census_gdf=census_gdf,
    acoustic_contour_60dbc=contour_60dbc,
    acoustic_contour_70dbc=contour_70dbc,
    epz_boundary=epz_boundary
)

# 5. View results
result.print_summary()

# 6. Export to files
export_compliance_to_geojson(
    result,
    compliant_filename='fema_compliant.geojson',
    noncompliant_filename='fema_noncompliant.geojson'
)

# 7. Export block-level details to CSV
export_block_details_to_csv(
    result,
    csv_filename='fema_block_details.csv'
)
"""
    
    print(example_code)
    print("-" * 70)
    print("\n✅ Module ready for integration")