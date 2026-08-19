"""
test_analyze_specific_receivers.py

Detailed analysis of specific receivers showing all calculation components.

Analyzes the 10 receivers nearest to hole location with full breakdown:
- Attenuation components (divergence, atmospheric, ground, screening, misc)
- Meteorological correction
- Frequency spectrum
- Final weighted levels

This helps identify why point #1 shows 47.24 dBC while point #2 shows 66.94 dBC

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


def calculate_bounding_box(center_lat: float, center_lon: float, 
                           radius_m: float) -> tuple:
    """Calculate bounding box for a given center point and radius."""
    buffer_radius = radius_m * 1.1
    lat_offset = buffer_radius / 111320
    lon_offset = buffer_radius / (111320 * np.cos(np.radians(center_lat)))
    
    lower_left = (center_lon - lon_offset, center_lat - lat_offset)
    upper_right = (center_lon + lon_offset, center_lat + lat_offset)
    
    return lower_left, upper_right


def analyze_receivers():
    """Analyze specific receivers in detail."""
    
    print_header("DETAILED RECEIVER ANALYSIS")
    print("Analyzing 10 receivers near hole location\n")
    
    # Configuration
    siren_lat = 35.604472
    siren_lon = -82.549416
    siren_height_ft = 50
    calc_radius_m = 5000
    
    # The 10 target receivers from diagnostic output
    target_receivers = [
        (35.605364, -82.562614, "Point 1 (47.24 dBC)"),
        (35.604471, -82.562659, "Point 2 (66.94 dBC)"),
        (35.605368, -82.563721, "Point 3 (65.74 dBC)"),
        (35.605360, -82.561507, "Point 4 (63.41 dBC)"),
        (35.606251, -82.562479, "Point 5 (62.16 dBC)"),
        (35.604471, -82.561556, "Point 6 (68.19 dBC)"),
        (35.604471, -82.563763, "Point 7 (60.97 dBC)"),
        (35.606260, -82.563595, "Point 8 (65.74 dBC)"),
        (35.606242, -82.561361, "Point 9 (63.41 dBC)"),
        (35.603578, -82.562614, "Point 10 (66.94 dBC)")
    ]
    
    print(f"Siren: ({siren_lat}, {siren_lon}) at {siren_height_ft} ft\n")
    print(f"Analyzing {len(target_receivers)} target receivers\n")
    
    # =========================================================================
    # STEP 1: CREATE SIREN
    # =========================================================================
    print_header("STEP 1: CREATE SIREN")
    
    siren = Siren(
        name="Test Siren",
        lat=siren_lat,
        lng=siren_lon,
        height_ft=siren_height_ft,
        source_level_file="C:\\Users\\Mount\\OneDrive\\Documents\\2025_webbased_modeling\\GEETest\\Sirens\\FS_Eclipse-8.csv",
        siren_type="Eclipse-8"
    )
    
    print(f"✅ Siren created")
    print(f"   Source level: {siren.source_level_dBC:.1f} dBC\n")
    
    # =========================================================================
    # STEP 2: CREATE STUDY AREA
    # =========================================================================
    print_header("STEP 2: CREATE STUDY AREA")
    
    lower_left, upper_right = calculate_bounding_box(
        siren_lat, siren_lon, calc_radius_m
    )
    
    study_area = StudyArea(
        lower_left=lower_left,
        upper_right=upper_right,
        calcFoliage=False,
        calcCensus=False
    )
    print()
    
    # =========================================================================
    # STEP 3: RUN CALCULATION WITH USER POINTS
    # =========================================================================
    print_header("STEP 3: CALCULATE TARGET RECEIVERS")
    
    # Create user locations from target list
    user_locations = [
        {
            'lat': lat,
            'lon': lon,
            'z_agl': 1.4,
            'name': name
        }
        for lat, lon, name in target_receivers
    ]
    
    parameters = {
        'contour_mode': 'none',  # Only calculate user points
        'acoustic_model': 'ISO9613',
        'grid_spacing_m': 100,
        'calc_distance_m': calc_radius_m,
        'grid_height_m': 1.4,
        'temperature_c': 20,  # Updated to 20°C
        'relative_humidity_pct': 50,  # Updated to 50%
        'atm_pressure_kpa': 101.325,
        'meteorological_factor': 3
    }
    
    print(f"Calculating {len(user_locations)} receivers...\n")
    
    job = CalculationJob(study_area, [siren], parameters)
    all_receivers = job.execute(user_locations=user_locations)
    
    # Filter to get user receivers
    user_receivers = [r for r in all_receivers if r.name and 'Point' in r.name]
    
    print(f"✅ {len(user_receivers)} receivers calculated\n")
    
    # =========================================================================
    # STEP 4: DETAILED ANALYSIS OF EACH RECEIVER
    # =========================================================================
    print_header("DETAILED RECEIVER ANALYSIS")
    
    # We need to recalculate to get component breakdown
    # Let's use the manual calculation approach
    
    from Receiver import Receiver
    from PropagationPaths import PropagationPaths
    from UniversalAttenuation import calculate_universal_attenuations
    import ISO9613
    from Weightings import calculate_dBA, calculate_dBC
    
    # Create receiver objects
    receivers = []
    for lat, lon, name in target_receivers:
        r = Receiver(lat=lat, lon=lon, z_agl=1.4, name=name)
        receivers.append(r)
    
    print(f"Recalculating with component breakdown...\n")
    
    # Pre-compute paths
    paths = PropagationPaths(siren, receivers, study_area, n_samples=100)
    paths.precompute_all()
    
    # Calculate attenuations
    universal = calculate_universal_attenuations(paths, siren.source_levels[0, :], parameters)
    Adiv = universal['divergence']
    Aatm = universal['atmospheric']
    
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
    rec_heights = np.array([r.z_agl for r in receivers])
    threshold_distances = 10 * (src_hgt + rec_heights)
    Cmet_array = np.where(
        paths.horizontal_distances <= threshold_distances,
        0,
        C0 * (1 - threshold_distances / paths.horizontal_distances)
    )
    
    # Get active band index
    active_idx = siren.active_band_indices[0]
    freq = siren.source_levels[0, active_idx]
    
    # =========================================================================
    # DISPLAY RESULTS FOR EACH RECEIVER
    # =========================================================================
    
    for i, receiver in enumerate(receivers):
        print(f"\n{'='*70}")
        print(f"RECEIVER #{i+1}: {receiver.name}")
        print(f"{'='*70}")
        
        distance = geodesic((siren_lat, siren_lon), (receiver.lat, receiver.lon)).meters
        
        print(f"\nLocation: ({receiver.lat:.6f}, {receiver.lon:.6f})")
        print(f"Distance from siren: {distance:.1f} m ({distance * 3.28084:.1f} ft)")
        print(f"Height AGL: {receiver.z_agl} m")
        
        # Attenuation components
        print(f"\nAttenuation Components (at {freq:.0f} Hz):")
        print(f"  Divergence:           {Adiv[i, active_idx]:7.3f} dB")
        print(f"  Atmospheric:          {Aatm[i, active_idx]:7.3f} dB")
        print(f"  Ground:               {Agr[i, active_idx]:7.3f} dB")
        print(f"  Screening (raw):      {Ascreen_raw[i, active_idx]:7.3f} dB")
        print(f"  Screening (limited):  {Ascreen[i, active_idx]:7.3f} dB")
        
        # Check if screening limit was applied
        limit_applied = Ascreen_raw[i, active_idx] != Ascreen[i, active_idx]
        if limit_applied:
            print(f"    └─ Limit APPLIED (Ascreen > Agr)")
        else:
            print(f"    └─ Limit not applied")
        
        print(f"  Miscellaneous:        {Amisc[i, active_idx]:7.3f} dB")
        print(f"  ──────────────────────────────")
        print(f"  TOTAL Attenuation:    {A_total[i, active_idx]:7.3f} dB")
        
        # Received level
        source_level = source_spectrum[active_idx]
        received_level = received_levels[i, active_idx]
        
        print(f"\nReceived Level (at {freq:.0f} Hz):")
        print(f"  Source:     {source_level:7.3f} dB")
        print(f"  - Atten:    {A_total[i, active_idx]:7.3f} dB")
        print(f"  = Received: {received_level:7.3f} dB")
        
        # Frequency weighting
        spectrum = received_levels[i, :]
        dBC_uncorrected = calculate_dBC(spectrum)
        dBA_uncorrected = calculate_dBA(spectrum)
        
        print(f"\nFrequency Weighting:")
        print(f"  C-weighted (uncorrected): {dBC_uncorrected:7.3f} dB")
        print(f"  A-weighted (uncorrected): {dBA_uncorrected:7.3f} dB")
        
        # Meteorological correction
        dp = paths.horizontal_distances[i]
        threshold = threshold_distances[i]
        Cmet = Cmet_array[i]
        
        print(f"\nMeteorological Correction:")
        print(f"  C0 factor:    {C0}")
        print(f"  Distance:     {dp:.2f} m")
        print(f"  Threshold:    {threshold:.2f} m (10*(hs+hr))")
        print(f"  Cmet:         {Cmet:7.3f} dB")
        
        if Cmet == 0:
            print(f"    └─ Distance <= threshold, no correction")
        else:
            print(f"    └─ Distance > threshold, correction applied")
        
        # Final levels
        dBC_final = dBC_uncorrected - Cmet
        dBA_final = dBA_uncorrected - Cmet
        
        print(f"\nFINAL WEIGHTED LEVELS:")
        print(f"  dBC: {dBC_uncorrected:7.3f} - {Cmet:7.3f} = {dBC_final:7.3f} dB")
        print(f"  dBA: {dBA_uncorrected:7.3f} - {Cmet:7.3f} = {dBA_final:7.3f} dB")
        
        # Terrain info
        print(f"\nTerrain Details:")
        print(f"  Source MSL:    {paths.source_msl:.2f} m")
        print(f"  Receiver MSL:  {paths.receiver_msl[i]:.2f} m")
        print(f"  Vertical diff: {paths.vertical_differences[i]:+.2f} m")
        print(f"  3D distance:   {paths.distances_3d[i]:.2f} m")
    
    # =========================================================================
    # SUMMARY COMPARISON
    # =========================================================================
    print_header("SUMMARY COMPARISON")
    
    print(f"{'#':<4} {'Distance (m)':<15} {'dBC':<10} {'Screening Lim':<15} {'Cmet':<10}")
    print("-" * 70)
    
    for i in range(len(receivers)):
        distance = paths.horizontal_distances[i]
        dBC_final = calculate_dBC(received_levels[i, :]) - Cmet_array[i]
        limit_applied = "YES" if Ascreen_raw[i, active_idx] != Ascreen[i, active_idx] else "no"
        
        print(f"{i+1:<4} {distance:<15.1f} {dBC_final:<10.2f} {limit_applied:<15} {Cmet_array[i]:<10.3f}")
    
    print("\nKey Findings:")
    print(f"  - Point #1 should show detailed attenuation breakdown above")
    print(f"  - Compare Point #1 vs Point #2 to see differences")
    print(f"  - Check if screening limit is being applied differently")
    print()


if __name__ == "__main__":
    analyze_receivers()
    
    print("="*70)
    print("🔍 ANALYSIS COMPLETE")
    print("="*70)
    print()
