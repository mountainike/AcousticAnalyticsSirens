"""
test_full_system.py

Full integration test of the acoustic calculation system with terrain data.

Tests complete workflow:
1. Create siren at specified location
2. Generate StudyArea with terrain data
3. Run CalculationJob with active band optimization
4. Generate GeoJSON contours for comparison

Test Location: Asheville, NC area
    Lat: 35.604472
    Lon: -82.549416
    Height: 50 ft

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
import time
from pathlib import Path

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
    """
    Calculate bounding box for a given center point and radius.
    
    Args:
        center_lat: Center latitude
        center_lon: Center longitude
        radius_m: Radius in meters
    
    Returns:
        (lower_left, upper_right) tuples as (lon, lat)
    """
    from geopy.distance import geodesic
    from geopy.point import Point
    
    center = Point(center_lat, center_lon)
    
    # Calculate corners (approximate)
    # Add ~10% buffer for edge effects
    buffer_radius = radius_m * 1.1
    
    # North/South: simple latitude offset
    lat_offset = buffer_radius / 111320  # meters per degree latitude
    
    # East/West: account for longitude convergence at this latitude
    lon_offset = buffer_radius / (111320 * np.cos(np.radians(center_lat)))
    
    lower_left = (center_lon - lon_offset, center_lat - lat_offset)
    upper_right = (center_lon + lon_offset, center_lat + lat_offset)
    
    return lower_left, upper_right


def test_full_calculation():
    """Run complete calculation workflow with terrain data."""
    
    print_header("FULL INTEGRATION TEST")
    print("Testing complete acoustic calculation system")
    print("with terrain data and active band optimization\n")
    
    # =========================================================================
    # STEP 1: CREATE SIREN
    # =========================================================================
    print_header("STEP 1: CREATE SIREN")
    
    siren_lat = 35.604472
    siren_lon = -82.549416
    siren_height_ft = 50
    
    print(f"Location: ({siren_lat}, {siren_lon})")
    print(f"Height: {siren_height_ft} ft\n")
    
    try:
        siren = Siren(
            name="Asheville Test Siren",
            lat=siren_lat,
            lng=siren_lon,
            height_ft=siren_height_ft,
            source_level_file="C:\\Users\\Mount\\OneDrive\\Documents\\2025_webbased_modeling\\GEETest\\Sirens\\FS_Eclipse-8.csv",
            siren_type="Eclipse-8"
        )
        
        print(f"✅ Siren created: {siren.name}")
        print(f"   Active bands: {siren.n_active_bands} of 22")
        print(f"   Source level: {siren.source_level_dBC:.1f} dBC\n")
        
    except Exception as e:
        print(f"❌ ERROR creating siren: {e}\n")
        return
    
    # =========================================================================
    # STEP 2: CREATE STUDY AREA
    # =========================================================================
    print_header("STEP 2: CREATE STUDY AREA")
    
    calc_radius_m = 5000  # 5 km calculation radius
    
    print(f"Calculation radius: {calc_radius_m}m\n")
    print("Calculating bounding box...")
    
    lower_left, upper_right = calculate_bounding_box(
        siren_lat, siren_lon, calc_radius_m
    )
    
    print(f"  Lower left: {lower_left}")
    print(f"  Upper right: {upper_right}\n")
    
    print("Fetching terrain data (this may take a minute)...")
    print("  - USGS 3DEP 10m elevation")
    print("  - NLCD 2021 30m land cover")
    print()
    
    try:
        start_time = time.time()
        
        study_area = StudyArea(
            lower_left=lower_left,
            upper_right=upper_right,
            calcFoliage=False,  # Don't need tree data for this test
            calcCensus=False    # Don't need census data
        )
        
        elapsed = time.time() - start_time
        print(f"\n✅ StudyArea created in {elapsed:.1f} seconds\n")
        
    except Exception as e:
        print(f"\n❌ ERROR creating StudyArea: {e}\n")
        print("Possible issues:")
        print("  - No internet connection")
        print("  - USGS or NLCD services unavailable")
        print("  - Missing helper files (NLCD_Surface_Classifications.csv)\n")
        return
    
    # =========================================================================
    # STEP 3: RUN CALCULATION
    # =========================================================================
    print_header("STEP 3: RUN ACOUSTIC CALCULATION")
    
    parameters = {
        'contour_mode': 'individual',
        'acoustic_model': 'ISO9613',
        'grid_spacing_m': 100,
        'calc_distance_m': calc_radius_m,
        'grid_height_m': 1.4,
        'temperature_c': 20,
        'relative_humidity_pct': 50,
        'atm_pressure_kpa': 101.325,
        'meteorological_factor': 3  # C0 correction factor
    }
    
    print("Calculation parameters:")
    for key, value in parameters.items():
        print(f"  {key}: {value}")
    print()
    
    try:
        start_time = time.time()
        
        job = CalculationJob(study_area, [siren], parameters)
        all_receivers = job.execute()
        
        elapsed = time.time() - start_time
        
        print(f"\n✅ Calculation complete in {elapsed:.1f} seconds\n")
        
        # Filter results
        grid_receivers = [r for r in all_receivers if r.name is None]
        validation_receivers = [r for r in all_receivers if 'Validation' in (r.name or '')]
        
        print("Results:")
        print(f"  Grid receivers: {len(grid_receivers):,}")
        print(f"  Validation receivers: {len(validation_receivers)}")
        print()
        
        # Show validation results
        if validation_receivers:
            print("Validation Results (100 feet from siren):")
            for v in validation_receivers:
                print(f"  {v.name}:")
                print(f"    Calculated: {v.dBC:.1f} dBC")
                print(f"    Source level: {siren.source_level_dBC:.1f} dBC")
                print(f"    Difference: {abs(v.dBC - siren.source_level_dBC):.2f} dB")
        print()
        
    except Exception as e:
        print(f"\n❌ ERROR during calculation: {e}\n")
        import traceback
        traceback.print_exc()
        return
    
    # =========================================================================
    # STEP 4: GENERATE CONTOURS
    # =========================================================================
    print_header("STEP 4: GENERATE CONTOURS")
    
    output_dir = Path("test_output")
    output_dir.mkdir(exist_ok=True)
    
    contour_levels = [60, 70, 80, 90]
    output_path = output_dir / f"test_contour_dbc.geojson"
    
    print(f"Contour levels: {contour_levels} dB")
    print(f"Output file: {output_path}\n")
    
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
        
        print(f"✅ Contours generated in {elapsed:.1f} seconds")
        print(f"   File: {contour.file_path}")
        print(f"   Features: {contour.num_features}")
        print(f"   Receivers used: {contour.num_receivers:,}\n")
        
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
        print(f"\n❌ ERROR generating contours: {e}\n")
        import traceback
        traceback.print_exc()
        return
    
    # =========================================================================
    # SUMMARY
    # =========================================================================
    print_header("TEST COMPLETE")
    
    print("✅ All steps completed successfully!\n")
    print("Files created:")
    print(f"  - {output_path}")
    print()
    print("You can now:")
    print("  1. Load the GeoJSON in QGIS or your GUI")
    print("  2. Compare with previous run results")
    print("  3. Verify contour shapes and levels\n")
    
    return True


if __name__ == "__main__":
    success = test_full_calculation()
    
    if success:
        print("="*70)
        print("🎉 INTEGRATION TEST PASSED")
        print("="*70)
        print()
    else:
        print("="*70)
        print("⚠️  TEST FAILED - See errors above")
        print("="*70)
        print()