"""
test_contour_diagnostics.py

Diagnostic test to investigate contour holes.

This test:
1. Generates a full grid calculation
2. Analyzes receiver density and values
3. Checks specific area where hole appears
4. Generates contours with diagnostics

Test Location: Asheville, NC area
    Siren: 35.604472, -82.549416, 50 ft
    Hole location: ~35.605, -82.563

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
import time
from pathlib import Path
from geopy.distance import geodesic

from SirenClass import Siren
from StudyArea_class import StudyArea
from CalculationJob import CalculationJob
from ContourLogic import create_contour


def print_header(title: str):
    """Print a formatted header."""
    print(f"\n{'='*70}")
    print(f"{title:^70}")
    print(f"{'='*70}\n")


def calculate_bounding_box(center_lat: float, center_lon: float, 
                           radius_m: float) -> tuple:
    """Calculate bounding box for a given center point and radius."""
    from geopy.distance import geodesic
    from geopy.point import Point
    
    center = Point(center_lat, center_lon)
    
    # Add ~10% buffer for edge effects
    buffer_radius = radius_m * 1.1
    
    # North/South: simple latitude offset
    lat_offset = buffer_radius / 111320  # meters per degree latitude
    
    # East/West: account for longitude convergence
    lon_offset = buffer_radius / (111320 * np.cos(np.radians(center_lat)))
    
    lower_left = (center_lon - lon_offset, center_lat - lat_offset)
    upper_right = (center_lon + lon_offset, center_lat + lat_offset)
    
    return lower_left, upper_right


def test_with_diagnostics():
    """Run full calculation with detailed diagnostics."""
    
    print_header("CONTOUR DIAGNOSTIC TEST")
    print("Investigating contour holes\n")
    
    # =========================================================================
    # CONFIGURATION
    # =========================================================================
    
    siren_lat = 35.604472
    siren_lon = -82.549416
    siren_height_ft = 50
    calc_radius_m = 5000
    
    # Location where hole appears
    hole_lat = 35.60515038713971
    hole_lon = -82.5626332927669
    
    print("Configuration:")
    print(f"  Siren: ({siren_lat}, {siren_lon}) at {siren_height_ft} ft")
    print(f"  Calc radius: {calc_radius_m} m")
    print(f"  Hole location: ({hole_lat}, {hole_lon})\n")
    
    # =========================================================================
    # STEP 1: CREATE SIREN
    # =========================================================================
    print_header("STEP 1: CREATE SIREN")
    
    try:
        siren = Siren(
            name="Test Siren",
            lat=siren_lat,
            lng=siren_lon,
            height_ft=siren_height_ft,
            source_level_file="C:\\Users\\Mount\\OneDrive\\Documents\\2025_webbased_modeling\\GEETest\\Sirens\\FS_Eclipse-8.csv",
            siren_type="Eclipse-8"
        )
        
        print(f"✅ Siren created")
        print(f"   Active bands: {siren.n_active_bands} of 22")
        print(f"   Source level: {siren.source_level_dBC:.1f} dBC\n")
        
    except Exception as e:
        print(f"❌ ERROR: {e}\n")
        return
    
    # =========================================================================
    # STEP 2: CREATE STUDY AREA
    # =========================================================================
    print_header("STEP 2: CREATE STUDY AREA")
    
    lower_left, upper_right = calculate_bounding_box(
        siren_lat, siren_lon, calc_radius_m
    )
    lower_left=(-82.7, 35.5)
    upper_right=(-82.4, 35.7)
    
    print(f"Bounding box:")
    print(f"  Lower left: {lower_left}")
    print(f"  Upper right: {upper_right}\n")
    
    try:
        start_time = time.time()
        
        study_area = StudyArea(
            lower_left=lower_left,
            upper_right=upper_right,
            calcFoliage=False,
            calcCensus=False
        )
        
        elapsed = time.time() - start_time
        print(f"\n✅ StudyArea created in {elapsed:.1f} seconds\n")
        
    except Exception as e:
        print(f"\n❌ ERROR: {e}\n")
        return
    
    # =========================================================================
    # STEP 3: RUN CALCULATION
    # =========================================================================
    print_header("STEP 3: RUN CALCULATION")
    
    parameters = {
        'contour_mode': 'individual',
        'acoustic_model': 'ISO9613',
        'grid_spacing_m': 100,  # ← Check this value
        'calc_distance_m': calc_radius_m,
        'grid_height_m': 1.4,
        'temperature_c': 20,
        'relative_humidity_pct': 50,
        'atm_pressure_kpa': 101.325,
        'meteorological_factor': 3
    }
    
    print("Parameters:")
    for key, value in parameters.items():
        print(f"  {key}: {value}")
    print()
    
    try:
        start_time = time.time()
        
        job = CalculationJob(study_area, [siren], parameters)
        all_receivers = job.execute()
        
        elapsed = time.time() - start_time
        print(f"\n✅ Calculation complete in {elapsed:.1f} seconds\n")
        
        # Filter grid receivers
        grid_receivers = [r for r in all_receivers if r.name is None]
        
        print(f"Grid receivers: {len(grid_receivers):,}\n")
        
    except Exception as e:
        print(f"\n❌ ERROR: {e}\n")
        import traceback
        traceback.print_exc()
        return
    
    # =========================================================================
    # STEP 4: ANALYZE RECEIVER DATA
    # =========================================================================
    print_header("STEP 4: RECEIVER DATA ANALYSIS")
    
    # Overall statistics
    dbc_values = [r.dBC for r in grid_receivers]
    
    print("Overall Statistics:")
    print(f"  Total receivers: {len(grid_receivers):,}")
    print(f"  Min dBC: {min(dbc_values):.2f}")
    print(f"  Max dBC: {max(dbc_values):.2f}")
    print(f"  Mean dBC: {np.mean(dbc_values):.2f}")
    print(f"  Median dBC: {np.median(dbc_values):.2f}\n")
    
    # Distribution
    print("Distribution:")
    for level in [60, 70, 80, 90, 100]:
        count = sum(1 for v in dbc_values if v >= level)
        pct = 100 * count / len(dbc_values)
        print(f"  >= {level} dB: {count:,} receivers ({pct:.1f}%)")
    print()
    
    # Analyze near hole location
    print(f"Receivers Near Hole Location:")
    print(f"  Target: ({hole_lat:.6f}, {hole_lon:.6f})")
    
    # Find nearby receivers (within ~200m)
    nearby_receivers = []
    for r in grid_receivers:
        dist = geodesic((hole_lat, hole_lon), (r.lat, r.lon)).meters
        if dist < 200:
            nearby_receivers.append((r, dist))
    
    # Sort by distance
    nearby_receivers.sort(key=lambda x: x[1])
    
    print(f"  Found {len(nearby_receivers)} receivers within 200m\n")
    
    if len(nearby_receivers) == 0:
        print("  ⚠️  WARNING: No receivers near hole location!")
        print("  This could explain the hole - no data to interpolate from\n")
    else:
        print("  Closest receivers:")
        for i, (r, dist) in enumerate(nearby_receivers[:10]):
            print(f"    {i+1}. ({r.lat:.6f}, {r.lon:.6f}): {r.dBC:.2f} dBC, {dist:.1f}m away")
        print()
        
        # Check if closest receiver has good value
        closest_r, closest_dist = nearby_receivers[0]
        if closest_r.dBC >= 60:
            print(f"  ✓ Closest receiver ({closest_dist:.1f}m) has {closest_r.dBC:.2f} dBC")
            print(f"    Should be above 60 dB threshold\n")
        else:
            print(f"  ⚠️  Closest receiver ({closest_dist:.1f}m) has {closest_r.dBC:.2f} dBC")
            print(f"    Below 60 dB threshold - expected hole\n")
    
    # Check grid spacing
    print("Grid Spacing Analysis:")
    
    # Sample a few receivers to estimate spacing
    sample_receivers = grid_receivers[:min(100, len(grid_receivers))]
    min_spacing = float('inf')
    
    for i, r1 in enumerate(sample_receivers):
        for r2 in sample_receivers[i+1:i+6]:  # Check 5 neighbors
            dist = geodesic((r1.lat, r1.lon), (r2.lat, r2.lon)).meters
            if dist > 0:
                min_spacing = min(min_spacing, dist)
    
    print(f"  Estimated minimum receiver spacing: {min_spacing:.1f} m")
    print(f"  Parameter grid_spacing_m: {parameters['grid_spacing_m']} m")
    
    if min_spacing > 150:
        print(f"  ⚠️  Large spacing could cause interpolation gaps\n")
    else:
        print(f"  ✓ Spacing seems reasonable\n")
    
    # =========================================================================
    # STEP 5: GENERATE CONTOURS
    # =========================================================================
    print_header("STEP 5: GENERATE CONTOURS")
    
    output_dir = Path("test_output")
    output_dir.mkdir(exist_ok=True)
    
    contour_levels = [60, 70, 80, 90]
    output_path = output_dir / "diagnostic_contour_dbc.geojson"
    
    print(f"Contour levels: {contour_levels} dB")
    print(f"Output: {output_path}")
    print(f"Interpolation resolution: 20m (default)\n")
    
    try:
        start_time = time.time()
        
        contour = create_contour(
            receivers=grid_receivers,
            output_path=str(output_path),
            contour_levels=contour_levels,
            metric='dBC',
            siren_id=siren.id,
            siren_name=siren.name,
            contour_type='individual'
        )
        
        elapsed = time.time() - start_time
        
        print(f"\n✅ Contours generated in {elapsed:.1f} seconds")
        print(f"   File: {contour.file_path}")
        print(f"   Features: {contour.num_features}\n")
        
        # Show contour areas
        import fiona
        print("Contour Areas:")
        with fiona.open(str(output_path)) as src:
            for feature in src:
                level = feature['properties']['LEVEL_DB']
                area_acres = feature['properties']['AREA_ACRES']
                print(f"  {level:.0f} dB: {area_acres:.1f} acres")
        print()
        
    except Exception as e:
        print(f"\n❌ ERROR: {e}\n")
        import traceback
        traceback.print_exc()
        return
    
    # =========================================================================
    # STEP 6: RECOMMENDATIONS
    # =========================================================================
    print_header("DIAGNOSTIC SUMMARY & RECOMMENDATIONS")
    
    print("Analysis Complete!\n")
    
    print("Findings:")
    print(f"  - Grid receivers: {len(grid_receivers):,}")
    print(f"  - Grid spacing: ~{min_spacing:.0f} m")
    print(f"  - Receivers near hole: {len(nearby_receivers)}")
    
    if len(nearby_receivers) > 0:
        closest_value = nearby_receivers[0][0].dBC
        print(f"  - Value at hole: ~{closest_value:.1f} dBC")
    
    print("\nRecommendations:")
    
    if len(nearby_receivers) == 0:
        print("  ⚠️  No receivers near hole location!")
        print("     → Increase grid density (reduce grid_spacing_m)")
    elif min_spacing > 150:
        print("  ⚠️  Large grid spacing detected")
        print("     → Reduce grid_spacing_m for denser coverage")
    else:
        print("  ℹ️  Grid density seems adequate")
        print("     → Issue likely caused by linear interpolation gaps")
        print("     → Implement dual-pass interpolation (linear + nearest)")
        print("        to fill gaps between receivers")
    
    print()
    
    return grid_receivers, nearby_receivers


if __name__ == "__main__":
    result = test_with_diagnostics()
    
    if result:
        print("="*70)
        print("🔍 DIAGNOSTIC TEST COMPLETE")
        print("="*70)
        print("\nCheck the output above to understand why holes appear.")
        print("Look at 'Receivers Near Hole Location' section.\n")
