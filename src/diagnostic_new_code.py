"""
diagnostic_new_code.py

Diagnostic script for NEW code showing detailed calculation breakdown
for every 50th receiver point.

Output:
- Receiver coordinates (lat/lon)
- Ground elevation
- Attenuation components at 1000 Hz:
  * Adiv (divergence)
  * Aatm (atmospheric)
  * Agnd (ground)
  * Abar (barrier/screening)
- Final dBC level

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
import time
from pathlib import Path

from SirenClass import Siren
from StudyArea_class import StudyArea
from CalculationJob import CalculationJob
from ReceiverGrid import polar_grid


def print_header(title: str):
    """Print a formatted header."""
    print(f"\n{'='*80}")
    print(f"{title:^80}")
    print(f"{'='*80}\n")


def calculate_bounding_box(center_lat: float, center_lon: float, 
                           radius_m: float) -> tuple:
    """Calculate bounding box for a given center point and radius."""
    buffer_radius = radius_m * 1.1
    lat_offset = buffer_radius / 111320
    lon_offset = buffer_radius / (111320 * np.cos(np.radians(center_lat)))
    
    lower_left = (center_lon - lon_offset, center_lat - lat_offset)
    upper_right = (center_lon + lon_offset, center_lat + lat_offset)
    
    return lower_left, upper_right


def diagnostic_new_code():
    """Run diagnostic with new code showing every 50th receiver."""
    
    print_header("DIAGNOSTIC: NEW CODE")
    
    # Configuration
    siren_lat = 35.604472
    siren_lon = -82.549416
    siren_height_ft = 50
    calc_radius_m = 5000
    grid_spacing_m = 100
    
    print(f"Configuration:")
    print(f"  Siren: ({siren_lat}, {siren_lon}) at {siren_height_ft} ft")
    print(f"  Grid spacing: {grid_spacing_m} m")
    print(f"  Calc radius: {calc_radius_m} m\n")
    
    # =========================================================================
    # STEP 1: CREATE SIREN
    # =========================================================================
    print_header("STEP 1: CREATE SIREN")
    
    siren = Siren(
        name="Diagnostic Siren",
        lat=siren_lat,
        lng=siren_lon,
        height_ft=siren_height_ft,
        source_level_file="C:\\Users\\Mount\\OneDrive\\Documents\\2025_webbased_modeling\\GEETest\\Sirens\\FS_Eclipse-8.csv",
        siren_type="Eclipse-8"
    )
    
    print(f"✅ Siren created")
    print(f"   Height: {siren.height_m:.2f} m AGL")
    print(f"   Source level: {siren.source_level_dBC:.1f} dBC\n")
    
    # =========================================================================
    # STEP 2: CREATE STUDY AREA
    # =========================================================================
    print_header("STEP 2: CREATE STUDY AREA")
    
    lower_left, upper_right = calculate_bounding_box(
        siren_lat, siren_lon, calc_radius_m
    )
        
    lower_left=(-82.7, 35.5)
    upper_right=(-82.4, 35.7)
    study_area = StudyArea(
        lower_left=lower_left,
        upper_right=upper_right,
        calcFoliage=False,
        calcCensus=False
    )
    print()
    
    # =========================================================================
    # STEP 3: CREATE POLAR GRID
    # =========================================================================
    print_header("STEP 3: CREATE POLAR GRID (NEW CODE)")
    
    print("Calling polar_grid()...")
    grid_receivers = polar_grid(
        center_lat=siren_lat,
        center_lon=siren_lon,
        spacing_m=grid_spacing_m,
        max_radius_m=calc_radius_m,
        z_agl=1.4
    )
    
    print(f"\n✅ Grid created: {len(grid_receivers)} receivers\n")
    
    # Show first few points
    print("First 5 grid points:")
    for i in range(min(5, len(grid_receivers))):
        r = grid_receivers[i]
        print(f"  {i}: ({r.lat:.8f}, {r.lon:.8f})")
    print()
    
    # =========================================================================
    # STEP 4: RUN CALCULATION
    # =========================================================================
    print_header("STEP 4: RUN CALCULATION")
    
    parameters = {
        'contour_mode': 'individual',
        'acoustic_model': 'ISO9613',
        'grid_spacing_m': grid_spacing_m,
        'calc_distance_m': calc_radius_m,
        'grid_height_m': 1.4,
        'temperature_c': 20,
        'relative_humidity_pct': 50,
        'atm_pressure_kpa': 101.325,
        'meteorological_factor': 3
    }
    
    print("Running CalculationJob...")
    start_time = time.time()
    
    job = CalculationJob(study_area, [siren], parameters)
    
    # We need to manually run the calculation to get component breakdowns
    # Instead, let's use the direct approach
    from Receiver import Receiver
    from PropagationPaths import PropagationPaths
    from UniversalAttenuation import calculate_universal_attenuations
    import ISO9613
    from Weightings import calculate_dBA, calculate_dBC
    
    print("Pre-computing propagation paths...")
    paths = PropagationPaths(siren, grid_receivers, study_area, n_samples=100)
    paths.precompute_all()
    
    print("Calculating attenuations...")
    
    # Universal attenuations
    universal = calculate_universal_attenuations(paths, siren.source_levels[0, :], parameters)
    Adiv = universal['divergence']
    Aatm = universal['atmospheric']
    
    # Model-specific attenuations
    Agr = ISO9613.calculate_ground_attenuation(paths, siren.source_levels, parameters)
    Ascreen_raw = ISO9613.calculate_screening(paths, siren.source_levels, parameters)
    Amisc = ISO9613.calculate_miscellaneous(paths, siren.source_levels, parameters)
    
    # Apply screening limit
    Ascreen = np.maximum(0, Ascreen_raw - Agr)
    
    # Total attenuation
    A_total = Adiv + Aatm + Agr + Ascreen + Amisc
    
    # Received levels
    source_spectrum = siren.source_levels[1, :]
    received_levels = source_spectrum[np.newaxis, :] - A_total
    
    # Meteorological correction
    C0 = parameters['meteorological_factor']
    src_hgt = paths.source.height_m
    rec_heights = np.array([r.z_agl for r in grid_receivers])
    threshold_distances = 10 * (src_hgt + rec_heights)
    Cmet_array = np.where(
        paths.horizontal_distances <= threshold_distances,
        0,
        C0 * (1 - threshold_distances / paths.horizontal_distances)
    )
    
    # Calculate weighted levels
    for i, receiver in enumerate(grid_receivers):
        spectrum = received_levels[i, :]
        receiver.spectrum = spectrum
        receiver.frequencies = siren.source_levels[0, :]
        
        dBC_uncorrected = calculate_dBC(spectrum)
        dBA_uncorrected = calculate_dBA(spectrum)
        
        receiver.dBC = dBC_uncorrected - Cmet_array[i]
        receiver.dBA = dBA_uncorrected - Cmet_array[i]
    
    elapsed = time.time() - start_time
    print(f"✅ Calculation complete in {elapsed:.1f} seconds\n")
    
    # =========================================================================
    # STEP 5: DETAILED OUTPUT FOR EVERY 50TH RECEIVER
    # =========================================================================
    print_header("DETAILED RECEIVER BREAKDOWN (EVERY 50TH POINT)")
    
    # Find 1000 Hz index
    freq_1000_idx = np.where(siren.source_levels[0, :] == 1000)[0]
    if len(freq_1000_idx) == 0:
        print("ERROR: No 1000 Hz frequency found!")
        return
    
    idx_1000 = freq_1000_idx[0]
    
    # Header
    print(f"{'Idx':<6} {'Lat':<12} {'Lon':<12} {'Ground':<10} {'Adiv':<8} {'Aatm':<8} {'Agnd':<8} {'Abar':<8} {'dBC':<8}")
    print(f"{'':6} {'':12} {'':12} {'(m MSL)':<10} {'(dB)':<8} {'(dB)':<8} {'(dB)':<8} {'(dB)':<8} {'(dB)':<8}")
    print("-" * 100)
    
    # Output every 50th receiver
    output_interval = 50
    
    for i in range(0, len(grid_receivers), output_interval):
        receiver = grid_receivers[i]
        
        # Get ground elevation
        ground_elev = paths.receiver_ground_elevs[i]
        
        # Get attenuation components at 1000 Hz
        adiv = Adiv[i, idx_1000]
        aatm = Aatm[i, idx_1000]
        agnd = Agr[i, idx_1000]
        abar = Ascreen[i, idx_1000]
        dbc = receiver.dBC
        
        print(f"{i:<6} {receiver.lat:<12.8f} {receiver.lon:<12.8f} {ground_elev:<10.2f} "
              f"{adiv:<8.2f} {aatm:<8.3f} {agnd:<8.2f} {abar:<8.2f} {dbc:<8.2f}")
    
    print()
    
    # =========================================================================
    # SUMMARY
    # =========================================================================
    print_header("SUMMARY")
    
    print(f"Total receivers: {len(grid_receivers)}")
    print(f"Displayed: Every {output_interval}th receiver")
    print(f"Total displayed: {len(range(0, len(grid_receivers), output_interval))}")
    print()
    
    print("Column Legend:")
    print("  Idx    = Receiver index in grid")
    print("  Lat    = Latitude (WGS84)")
    print("  Lon    = Longitude (WGS84)")
    print("  Ground = Ground elevation in meters MSL")
    print("  Adiv   = Divergence attenuation at 1000 Hz (dB)")
    print("  Aatm   = Atmospheric attenuation at 1000 Hz (dB)")
    print("  Agnd   = Ground attenuation at 1000 Hz (dB)")
    print("  Abar   = Barrier/screening attenuation at 1000 Hz (dB)")
    print("  dBC    = Final C-weighted level (dB)")
    print()
    
    # Save to file
    output_file = Path("diagnostic_new_code.txt")
    with open(output_file, 'w') as f:
        f.write(f"DIAGNOSTIC OUTPUT - NEW CODE\n")
        f.write(f"{'='*100}\n")
        f.write(f"Total receivers: {len(grid_receivers)}\n")
        f.write(f"Grid spacing: {grid_spacing_m} m\n")
        f.write(f"Max radius: {calc_radius_m} m\n")
        f.write(f"\n")
        f.write(f"{'Idx':<6} {'Lat':<12} {'Lon':<12} {'Ground':<10} {'Adiv':<8} {'Aatm':<8} {'Agnd':<8} {'Abar':<8} {'dBC':<8}\n")
        f.write(f"{'':6} {'':12} {'':12} {'(m MSL)':<10} {'(dB)':<8} {'(dB)':<8} {'(dB)':<8} {'(dB)':<8} {'(dB)':<8}\n")
        f.write("-" * 100 + "\n")
        
        for i in range(0, len(grid_receivers), output_interval):
            receiver = grid_receivers[i]
            ground_elev = paths.receiver_ground_elevs[i]
            
            adiv = Adiv[i, idx_1000]
            aatm = Aatm[i, idx_1000]
            agnd = Agr[i, idx_1000]
            abar = Ascreen[i, idx_1000]
            dbc = receiver.dBC
            
            f.write(f"{i:<6} {receiver.lat:<12.8f} {receiver.lon:<12.8f} {ground_elev:<10.2f} "
                   f"{adiv:<8.2f} {aatm:<8.3f} {agnd:<8.2f} {abar:<8.2f} {dbc:<8.2f}\n")
    
    print(f"✅ Results saved to: {output_file}\n")


if __name__ == "__main__":
    diagnostic_new_code()
    
    print("="*80)
    print("DIAGNOSTIC COMPLETE")
    print("="*80)
    print()
