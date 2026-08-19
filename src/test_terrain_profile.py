"""
test_terrain_profile.py

Detailed terrain profile analysis for Point #1 showing screening calculation.

This script:
1. Samples terrain along the propagation path
2. Shows the complete elevation profile
3. Calculates the screening path (convex hull)
4. Shows barrier heights and diffraction calculations
5. Identifies what's causing the 20 dB screening attenuation

Point #1: (35.605364, -82.562614) - showing 47.24 dBC with high screening

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
import time
import matplotlib.pyplot as plt
from geopy.distance import geodesic
from scipy.spatial import ConvexHull

from SirenClass import Siren
from StudyArea_class import StudyArea
from Receiver import Receiver
from PropagationPaths import PropagationPaths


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


def analyze_terrain_profile():
    """Analyze terrain profile and screening for Point #1."""
    
    print_header("TERRAIN PROFILE ANALYSIS - POINT #1")
    
    # Configuration
    siren_lat = 35.604472
    siren_lon = -82.549416
    siren_height_ft = 50
    
    # Point #1 - the one with high screening
    point1_lat = 35.605364
    point1_lon = -82.562614
    point1_z_agl = 1.4
    
    distance = geodesic((siren_lat, siren_lon), (point1_lat, point1_lon)).meters
    
    print(f"Siren: ({siren_lat}, {siren_lon}) at {siren_height_ft} ft ({siren_height_ft * 0.3048:.1f} m)")
    print(f"Point #1: ({point1_lat}, {point1_lon}) at {point1_z_agl} m AGL")
    print(f"Horizontal distance: {distance:.1f} m\n")
    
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
    
    print(f"✅ Siren created at {siren.height_m:.2f} m AGL\n")
    
    # =========================================================================
    # STEP 2: CREATE STUDY AREA
    # =========================================================================
    print_header("STEP 2: CREATE STUDY AREA")
    
    lower_left, upper_right = calculate_bounding_box(
        siren_lat, siren_lon, 5000
    )
    
    study_area = StudyArea(
        lower_left=lower_left,
        upper_right=upper_right,
        calcFoliage=False,
        calcCensus=False
    )
    print()
    
    # =========================================================================
    # STEP 3: SAMPLE TERRAIN ALONG PATH
    # =========================================================================
    print_header("STEP 3: SAMPLE TERRAIN PROFILE")
    
    # Create receiver
    receiver = Receiver(lat=point1_lat, lon=point1_lon, z_agl=point1_z_agl, name="Point #1")
    
    # Create PropagationPaths with 100 samples
    n_samples = 100
    paths = PropagationPaths(siren, [receiver], study_area, n_samples=n_samples)
    paths.precompute_all()
    
    # Extract terrain data
    distance_samples = paths.distance_samples[0, :]  # Distance from siren (m)
    elevation_samples = paths.elevation_samples[0, :]  # Ground elevation (m MSL)
    
    # Source and receiver elevations
    src_ground_elev = paths.source_ground_elev
    src_msl = paths.source_msl  # Source height MSL
    rec_ground_elev = paths.receiver_ground_elevs[0]
    rec_msl = paths.receiver_msl[0]  # Receiver height MSL
    
    print(f"Terrain Profile:")
    print(f"  Samples: {n_samples}")
    print(f"  Path length: {distance:.1f} m\n")
    
    print(f"Source:")
    print(f"  Ground elevation: {src_ground_elev:.2f} m MSL")
    print(f"  Height AGL: {siren.height_m:.2f} m")
    print(f"  Height MSL: {src_msl:.2f} m\n")
    
    print(f"Receiver:")
    print(f"  Ground elevation: {rec_ground_elev:.2f} m MSL")
    print(f"  Height AGL: {point1_z_agl:.2f} m")
    print(f"  Height MSL: {rec_msl:.2f} m\n")
    
    print(f"Terrain Statistics:")
    print(f"  Min elevation: {elevation_samples.min():.2f} m MSL")
    print(f"  Max elevation: {elevation_samples.max():.2f} m MSL")
    print(f"  Elevation change: {elevation_samples.max() - elevation_samples.min():.2f} m\n")
    
    # =========================================================================
    # STEP 4: CALCULATE SCREENING PATH
    # =========================================================================
    print_header("STEP 4: SCREENING PATH CALCULATION")
    
    # Create modified profile with source and receiver heights
    y_array_modified = elevation_samples.copy()
    y_array_modified[0] = src_msl  # Source at its MSL height
    y_array_modified[-1] = rec_msl  # Receiver at its MSL height
    
    # Create points for convex hull
    points_array = np.column_stack((distance_samples, y_array_modified))
    
    # Calculate convex hull
    try:
        hull = ConvexHull(points_array)
        hull_vertices = hull.vertices
        hull_vertices = np.sort(hull_vertices)
        
        # Get screening path points (upper hull)
        screening_path_indices = []
        for i in range(len(hull_vertices) - 1):
            v1 = hull_vertices[i]
            v2 = hull_vertices[i + 1]
            if v1 == 0 or v2 == len(points_array) - 1 or (v2 == len(points_array) - 1 and v1 < v2):
                screening_path_indices.extend([v1, v2])
        
        screening_path_indices = sorted(set(screening_path_indices))
        
        # Extract screening path
        screening_x = distance_samples[screening_path_indices]
        screening_y = y_array_modified[screening_path_indices]
        
        print(f"Screening Path:")
        print(f"  Number of barrier points: {len(screening_path_indices)}")
        print(f"  Indices: {screening_path_indices}\n")
        
        # Check if there's actual screening (path goes above direct line of sight)
        # Line of sight elevation at each point
        los_elevations = np.linspace(src_msl, rec_msl, n_samples)
        
        # Find maximum exceedance
        exceedance = y_array_modified - los_elevations
        max_exceedance = exceedance.max()
        max_exceedance_idx = exceedance.argmax()
        
        print(f"Line of Sight Analysis:")
        print(f"  Max terrain exceedance: {max_exceedance:.2f} m")
        print(f"  Location: {distance_samples[max_exceedance_idx]:.1f} m from source")
        print(f"  Terrain elevation at max: {y_array_modified[max_exceedance_idx]:.2f} m MSL")
        print(f"  LOS elevation at max: {los_elevations[max_exceedance_idx]:.2f} m MSL\n")
        
        if max_exceedance > 0:
            print(f"  ⚠️  SCREENING DETECTED!")
            print(f"  Terrain blocks line of sight by {max_exceedance:.2f} m\n")
        else:
            print(f"  ✓ No screening - clear line of sight\n")
        
        # Show screening path points in detail
        print(f"Screening Path Points:")
        print(f"  {'Index':<8} {'Distance (m)':<15} {'Elevation (m MSL)':<20} {'Type':<15}")
        print(f"  {'-'*65}")
        
        for i, idx in enumerate(screening_path_indices):
            dist = distance_samples[idx]
            elev = y_array_modified[idx]
            
            if idx == 0:
                point_type = "Source"
            elif idx == n_samples - 1:
                point_type = "Receiver"
            else:
                point_type = "Barrier"
            
            print(f"  {idx:<8} {dist:<15.1f} {elev:<20.2f} {point_type:<15}")
        
        print()
        
    except Exception as e:
        print(f"❌ Error calculating screening path: {e}\n")
        screening_x = None
        screening_y = None
    
    # =========================================================================
    # STEP 5: VISUALIZE TERRAIN PROFILE
    # =========================================================================
    print_header("STEP 5: TERRAIN VISUALIZATION")
    
    print("Creating terrain profile plot...\n")
    
    # Create figure
    fig, ax = plt.subplots(figsize=(14, 8))
    
    # Plot terrain
    ax.fill_between(distance_samples, 0, elevation_samples, 
                     alpha=0.3, color='brown', label='Ground Elevation')
    ax.plot(distance_samples, elevation_samples, 
            color='brown', linewidth=2, label='Terrain Profile')
    
    plt.ylim(600, 700)

    # Plot line of sight
    los_line = np.linspace(src_msl, rec_msl, n_samples)
    ax.plot(distance_samples, los_line, 
            'g--', linewidth=2, label='Line of Sight', alpha=0.7)
    
    # Plot modified profile (with source/receiver heights)
    ax.plot(distance_samples, y_array_modified, 
            'b-', linewidth=1, alpha=0.5, label='Profile with S/R heights')
    
    # Plot screening path
    if screening_x is not None:
        ax.plot(screening_x, screening_y, 
                'r-', linewidth=3, marker='o', markersize=8,
                label='Screening Path (Convex Hull)', zorder=5)
    
    # Mark source and receiver
    ax.plot(0, src_msl, 'go', markersize=12, label='Source', zorder=10)
    ax.plot(distance, rec_msl, 'ro', markersize=12, label='Receiver', zorder=10)
    
    # Labels and formatting
    ax.set_xlabel('Distance from Source (m)', fontsize=12)
    ax.set_ylabel('Elevation (m MSL)', fontsize=12)
    ax.set_title(f'Terrain Profile: Siren to Point #1\n'
                 f'Distance: {distance:.1f} m, Max Screening: {max_exceedance:.2f} m',
                 fontsize=14, fontweight='bold')
    ax.legend(loc='best', fontsize=10)
    ax.grid(True, alpha=0.3)
    
    # Save plot
    output_file = 'terrain_profile_point1.png'
    plt.savefig(output_file, dpi=150, bbox_inches='tight')
    print(f"✅ Plot saved to: {output_file}\n")
    
    plt.close()
    
    # =========================================================================
    # STEP 6: DETAILED ELEVATION TABLE
    # =========================================================================
    print_header("STEP 6: DETAILED ELEVATION TABLE")
    
    print(f"Showing every 10th sample point:\n")
    print(f"{'Sample':<8} {'Dist (m)':<12} {'Ground (m)':<12} {'LOS (m)':<12} {'Exceed (m)':<12}")
    print("-" * 60)
    
    for i in range(0, n_samples, 10):
        dist = distance_samples[i]
        ground = elevation_samples[i]
        los = los_elevations[i]
        exceed = ground - los
        
        marker = " ← BARRIER" if exceed > 1.0 else ""
        print(f"{i:<8} {dist:<12.1f} {ground:<12.2f} {los:<12.2f} {exceed:<12.2f}{marker}")
    
    print()
    
    # =========================================================================
    # SUMMARY
    # =========================================================================
    print_header("SUMMARY")
    
    print(f"Point #1 Analysis:")
    print(f"  Location: ({point1_lat}, {point1_lon})")
    print(f"  Distance: {distance:.1f} m")
    print(f"  Max terrain exceedance: {max_exceedance:.2f} m")
    
    if max_exceedance > 0:
        print(f"  Status: SCREENING PRESENT")
        print(f"  Likely cause of ~20 dB screening attenuation")
    else:
        print(f"  Status: Clear line of sight")
    
    print(f"\nFiles created:")
    print(f"  - {output_file}")
    print()


if __name__ == "__main__":
    analyze_terrain_profile()
    
    print("="*70)
    print("🔍 TERRAIN ANALYSIS COMPLETE")
    print("="*70)
    print("\nCheck terrain_profile_point1.png to visualize the barrier\n")
