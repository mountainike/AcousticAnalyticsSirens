"""
Elevation Data Sensitivity Study
=================================

Generates 4 elevation rasters for sensitivity analysis:
1. GEE data - original alignment
2. GEE data - shifted 5m east
3. USGS data - original alignment  
4. USGS data - shifted 5m east

Study area: Asheville region, NC
Target bounds: 83°W to 82.8°W, 35.5°N to 35.7°N

Author: Bruce Ikelheimery
Date: 2024
"""

import sys
from pathlib import Path

# Import the fetchers
from RasterManager import RasterManager
from USGSElevationFetcher import USGSElevationFetcher


def meters_to_degrees(meters, latitude):
    """
    Convert meters to degrees at a given latitude.
    
    Args:
        meters: Distance in meters
        latitude: Latitude in degrees
    
    Returns:
        float: Distance in degrees longitude
    """
    import numpy as np
    meters_per_deg_lon = 111320 * np.cos(np.radians(latitude))
    return meters / meters_per_deg_lon


def main():
    """Run the elevation sensitivity study."""
    
    print("="*70)
    print("ELEVATION DATA SENSITIVITY STUDY")
    print("="*70)
    print("\nObjective: Compare data sources and grid alignment effects")
    print("Study Area: Asheville region, NC")
    print("\nGenerating 4 rasters:")
    print("  1. GEE elevation - original alignment")
    print("  2. GEE elevation - shifted 5m east")
    print("  3. USGS elevation - original alignment")
    print("  4. USGS elevation - shifted 5m east")
    print("="*70)
    
    # Define study area (original bounds)
    west_original = -82.7
    east_original = -82.5
    south = 35.5
    north = 35.7
    
    # Calculate 5m shift in degrees
    center_lat = (south + north) / 2
    shift_5m_deg = meters_to_degrees(5, center_lat)
    
    print(f"\n5-meter eastward shift = {shift_5m_deg:.8f}° longitude")
    
    # Shifted bounds (5m east)
    west_shifted = west_original + shift_5m_deg
    east_shifted = east_original + shift_5m_deg
    
    # Original bounds
    lower_left_original = (west_original, south)
    upper_right_original = (east_original, north)
    
    # Shifted bounds
    lower_left_shifted = (west_shifted, south)
    upper_right_shifted = (east_shifted, north)
    
    print(f"\nOriginal bounds: ({west_original:.6f}, {south:.6f}) to ({east_original:.6f}, {north:.6f})")
    print(f"Shifted bounds:  ({west_shifted:.6f}, {south:.6f}) to ({east_shifted:.6f}, {north:.6f})")
    
    # Output directory
    output_dir = Path('sensitivity_study_results')
    output_dir.mkdir(exist_ok=True)
    print(f"\nOutput directory: {output_dir}")
    
    # ========================================================================
    # USGS DATA (no authentication required - do these first)
    # ========================================================================
    
    print("\n" + "="*70)
    print("PHASE 1: USGS ELEVATION DATA (10m resolution)")
    print("="*70)
    
    usgs_fetcher = USGSElevationFetcher(cache_dir=str(output_dir), max_workers=5)
    
    # USGS - Original alignment
    print("\n[1/4] USGS - Original Alignment")
    print("-" * 70)
    try:
        usgs_original = usgs_fetcher.fetch_elevation(
            lower_left_original,
            upper_right_original,
            'elevation_USGS_original.tif'
        )
        print(f"✅ SUCCESS: {usgs_original}")
    except Exception as e:
        print(f"❌ FAILED: {e}")
        usgs_original = None
    
    # USGS - Shifted 5m east
    print("\n[2/4] USGS - Shifted 5m East")
    print("-" * 70)
    try:
        usgs_shifted = usgs_fetcher.fetch_elevation(
            lower_left_shifted,
            upper_right_shifted,
            'elevation_USGS_shifted5m.tif'
        )
        print(f"✅ SUCCESS: {usgs_shifted}")
    except Exception as e:
        print(f"❌ FAILED: {e}")
        usgs_shifted = None
    
    # ========================================================================
    # GEE DATA (requires authentication)
    # ========================================================================
    
    print("\n" + "="*70)
    print("PHASE 2: GOOGLE EARTH ENGINE DATA (30m resolution)")
    print("="*70)
    print("\nNOTE: This requires GEE authentication and GCS bucket access")
    print("If you haven't set these up, you can skip this phase.\n")
    
    # Ask user if they want to proceed with GEE
    try:
        response = input("Proceed with GEE data? (y/n): ").strip().lower()
        
        if response != 'y':
            print("\nSkipping GEE data collection.")
            print("USGS data generation complete!")
        else:
            # Initialize GEE RasterManager
            # NOTE: You'll need to update these with your actual GCS bucket
            gcs_bucket = 'temp_tiff_storage'  # UPDATE THIS
            
            print(f"\nUsing GCS bucket: {gcs_bucket}")
            print("Initializing Google Earth Engine...")
            
            gee_manager = RasterManager(
                local_path=str(output_dir),
                bucket_name=gcs_bucket,
                resolution_meters=10
            )
            
            # GEE elevation asset
            elevation_asset = 'USGS/3DEP/10m'
            
            # GEE - Original alignment
            print("\n[3/4] GEE - Original Alignment")
            print("-" * 70)
            try:
                gee_original = gee_manager.fetch_raster(
                    elevation_asset,
                    lower_left_original,
                    upper_right_original,
                    'elevation_GEE_original.tif'
                )
                print(f"✅ SUCCESS: {gee_original}")
            except Exception as e:
                print(f"❌ FAILED: {e}")
                gee_original = None
            
            # GEE - Shifted 5m east
            print("\n[4/4] GEE - Shifted 5m East")
            print("-" * 70)
            try:
                gee_shifted = gee_manager.fetch_raster(
                    elevation_asset,
                    lower_left_shifted,
                    upper_right_shifted,
                    'elevation_GEE_shifted5m.tif'
                )
                print(f"✅ SUCCESS: {gee_shifted}")
            except Exception as e:
                print(f"❌ FAILED: {e}")
                gee_shifted = None
    
    except KeyboardInterrupt:
        print("\n\nInterrupted by user. USGS data already generated.")
    
    # ========================================================================
    # SUMMARY
    # ========================================================================
    
    print("\n" + "="*70)
    print("SENSITIVITY STUDY COMPLETE")
    print("="*70)
    
    print(f"\nResults saved to: {output_dir.absolute()}/")
    print("\nGenerated files:")
    
    # List all .tif files in output directory
    tif_files = sorted(output_dir.glob('*.tif'))
    for i, tif_file in enumerate(tif_files, 1):
        size_mb = tif_file.stat().st_size / (1024 * 1024)
        print(f"  {i}. {tif_file.name} ({size_mb:.1f} MB)")
    
    if not tif_files:
        print("  (No files generated)")
    
    print("\n" + "="*70)
    print("Next steps:")
    print("  - Load rasters in GIS software to compare")
    print("  - Analyze differences in elevation values")
    print("  - Assess impact on acoustic modeling results")
    print("="*70)


if __name__ == '__main__':
    main()
