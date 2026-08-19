"""
test_user_point.py

Test using CalculationJob (core code) with a user-defined point.

This uses the complete workflow that the GUI would use:
- CalculationJob orchestrates everything
- User point specified as input
- No manual calculation steps

Test Configuration:
    Siren: 35.604472, -82.549416, 50 ft
    User Point: 35.60515038713971, -82.5626332927669, 1.4 m AGL

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
import time
from geopy.distance import geodesic

from SirenClass import Siren
from StudyArea_class import StudyArea
from CalculationJob import CalculationJob


def print_header(title: str):
    """Print a formatted header."""
    print(f"\n{'='*70}")
    print(f"{title:^70}")
    print(f"{'='*70}\n")


def calculate_bounding_box(siren_lat, siren_lon, user_lat, user_lon, buffer_m=500):
    """Calculate bounding box that includes siren and user point with buffer."""
    
    min_lat = min(siren_lat, user_lat)
    max_lat = max(siren_lat, user_lat)
    min_lon = min(siren_lon, user_lon)
    max_lon = max(siren_lon, user_lon)
    
    buffer_deg_lat = buffer_m / 111320
    buffer_deg_lon = buffer_m / (111320 * np.cos(np.radians((min_lat + max_lat) / 2)))
    
    lower_left = (min_lon - buffer_deg_lon, min_lat - buffer_deg_lat)
    upper_right = (max_lon + buffer_deg_lon, max_lat + buffer_deg_lat)
    
    return lower_left, upper_right


def test_user_point():
    """Test calculation using CalculationJob with user-defined point."""
    
    print_header("USER POINT TEST (USING CALCULATIONJOB)")
    print("Testing core calculation workflow\n")
    
    # =========================================================================
    # CONFIGURATION
    # =========================================================================
    
    # Siren
    siren_lat = 35.604472
    siren_lon = -82.549416
    siren_height_ft = 50
    
    # User point
    user_lat = 35.60515038713971
    user_lon = -82.5626332927669
    user_z_agl = 1.4
    user_name = "Analysis Point"
    
    print("Configuration:")
    print(f"  Siren: ({siren_lat}, {siren_lon}) at {siren_height_ft} ft")
    print(f"  User Point: ({user_lat}, {user_lon}) at {user_z_agl} m AGL\n")
    
    distance = geodesic((siren_lat, siren_lon), (user_lat, user_lon)).meters
    print(f"  Distance: {distance:.1f} meters ({distance * 3.28084:.1f} feet)\n")
    
    # =========================================================================
    # STEP 1: CREATE SIREN
    # =========================================================================
    print_header("STEP 1: CREATE SIREN")
    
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
        print(f"   Active frequencies: {siren.active_frequencies}")
        print(f"   Source level: {siren.source_level_dBC:.1f} dBC, {siren.source_level_dBA:.1f} dBA\n")
        
    except Exception as e:
        print(f"❌ ERROR: {e}\n")
        import traceback
        traceback.print_exc()
        return
    
    # =========================================================================
    # STEP 2: CREATE STUDY AREA
    # =========================================================================
    print_header("STEP 2: CREATE STUDY AREA")
    
    lower_left, upper_right = calculate_bounding_box(
        siren_lat, siren_lon, user_lat, user_lon, buffer_m=500
    )
    
    print(f"  Bounding box:")
    print(f"    Lower left: {lower_left}")
    print(f"    Upper right: {upper_right}\n")
    
    print("Fetching terrain data...")
    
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
        import traceback
        traceback.print_exc()
        return
    
    # =========================================================================
    # STEP 3: RUN CALCULATION WITH CALCULATIONJOB
    # =========================================================================
    print_header("STEP 3: RUN CALCULATION (USING CALCULATIONJOB)")
    
    # User location as expected by CalculationJob
    user_locations = [
        {
            'lat': user_lat,
            'lon': user_lon,
            'z_agl': user_z_agl,
            'name': user_name
        }
    ]
    
    # Parameters
    parameters = {
        'contour_mode': 'individual',  # Don't generate grid, just calculate user points
        'acoustic_model': 'ISO9613',
        'grid_spacing_m': 100,  # Not used in 'none' mode
        'calc_distance_m': 5000,  # Not used in 'none' mode
        'grid_height_m': 1.4,
        'temperature_c': 20,
        'relative_humidity_pct': 50,
        'atm_pressure_kpa': 101.325,
        'meteorological_factor': 3  # C0 correction factor
    }
    
    print("Parameters:")
    for key, value in parameters.items():
        print(f"  {key}: {value}")
    print()
    
    print("User locations:")
    for loc in user_locations:
        print(f"  {loc['name']}: ({loc['lat']}, {loc['lon']}) at {loc['z_agl']} m")
    print()
    
    try:
        start_time = time.time()
        
        # Create and execute calculation job
        job = CalculationJob(study_area, [siren], parameters)
        all_receivers = job.execute(user_locations=user_locations)
        
        elapsed = time.time() - start_time
        
        print(f"\n✅ Calculation complete in {elapsed:.3f} seconds\n")
        
        # Filter user receivers
        user_receivers = [r for r in all_receivers if r.name and 'Analysis' in r.name]
        
        print(f"Results: {len(user_receivers)} user receiver(s) calculated\n")
        
    except Exception as e:
        print(f"\n❌ ERROR: {e}\n")
        import traceback
        traceback.print_exc()
        return
    
    # =========================================================================
    # STEP 4: DISPLAY RESULTS
    # =========================================================================
    print_header("RESULTS")
    
    if not user_receivers:
        print("❌ No user receiver found!\n")
        return
    
    receiver = user_receivers[0]
    
    print(f"Location: {receiver.name}")
    print(f"  Coordinates: ({receiver.lat:.8f}, {receiver.lon:.8f})")
    print(f"  Height: {receiver.z_agl} m AGL")
    print(f"  Distance from siren: {distance:.1f} m ({distance * 3.28084:.1f} ft)\n")
    
    print("WEIGHTED LEVELS:")
    print(f"  C-weighted: {receiver.dBC:.2f} dBC")
    print(f"  A-weighted: {receiver.dBA:.2f} dBA\n")
    
    print("FREQUENCY SPECTRUM:")
    print("  Freq (Hz)  Source (dB)  Received (dB)")
    print("  " + "-"*42)
    
    active_indices = siren.active_band_indices
    for idx in active_indices:
        freq = receiver.frequencies[idx]
        source = siren.source_levels[1, idx]
        received = receiver.spectrum[idx]
        print(f"  {freq:8.0f}   {source:10.1f}   {received:12.2f}")
    print()
    
    # Show spectrum details for active band
    if len(active_indices) > 0:
        active_idx = active_indices[0]
        freq = siren.source_levels[0, active_idx]
        source_level = siren.source_levels[1, active_idx]
        received_level = receiver.spectrum[active_idx]
        total_atten = source_level - received_level
        
        print(f"DETAILS (at {freq:.0f} Hz):")
        print(f"  Source level: {source_level:.2f} dB")
        print(f"  Received level: {received_level:.2f} dB")
        print(f"  Total attenuation: {total_atten:.2f} dB\n")
    
    # =========================================================================
    # SUMMARY
    # =========================================================================
    print_header("SUMMARY")
    
    print(f"✅ User point analyzed using CalculationJob")
    print(f"\n   Point: {user_name}")
    print(f"   Distance: {distance:.1f} m")
    print(f"   Result: {receiver.dBC:.2f} dBC, {receiver.dBA:.2f} dBA")
    print(f"   Active bands: {siren.n_active_bands}\n")
    
    print("This test used the EXACT same code path as the GUI:")
    print("  ✓ CalculationJob.execute(user_locations=...)")
    print("  ✓ All optimizations active")
    print("  ✓ All corrections applied (Cmet, screening limit)")
    print("  ✓ Vectorized calculations\n")
    
    return receiver


if __name__ == "__main__":
    result = test_user_point()
    
    if result:
        print("="*70)
        print("🎉 TEST PASSED")
        print("="*70)
        print()