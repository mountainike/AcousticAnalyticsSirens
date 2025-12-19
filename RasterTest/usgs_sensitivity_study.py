"""
USGS Elevation Sensitivity Study (No Authentication Required)
==============================================================

Generates 4 USGS elevation rasters for grid alignment sensitivity analysis:
1. Original alignment - standard bounds
2. Shifted 5m east
3. Shifted 5m north  
4. Shifted 5m east AND 5m north (diagonal)

Study area: Asheville region, NC
Target bounds: 83°W to 82.8°W, 35.5°N to 35.7°N

This version uses ONLY USGS data (no GEE authentication needed).

Author: Bruce Ikelheimer
Date: 2024
"""

from pathlib import Path
import numpy as np

# Import the USGS fetcher
from USGSElevationFetcher import USGSElevationFetcher


def meters_to_degrees_lon(meters, latitude):
    """
    Convert meters to degrees longitude at a given latitude.
    
    Args:
        meters: Distance in meters
        latitude: Latitude in degrees
    
    Returns:
        float: Distance in degrees longitude
    """
    meters_per_deg_lon = 111320 * np.cos(np.radians(latitude))
    return meters / meters_per_deg_lon


def meters_to_degrees_lat(meters):
    """
    Convert meters to degrees latitude.
    
    Args:
        meters: Distance in meters
    
    Returns:
        float: Distance in degrees latitude
    """
    meters_per_deg_lat = 111320
    return meters / meters_per_deg_lat


def main():
    """Run the USGS elevation sensitivity study."""
    
    print("="*70)
    print("USGS ELEVATION GRID ALIGNMENT SENSITIVITY STUDY")
    print("="*70)
    print("\nObjective: Assess impact of grid alignment on elevation data")
    print("Data Source: USGS 3DEP (10m resolution)")
    print("Study Area: Asheville region, NC")
    print("\nGenerating 4 rasters with different alignments:")
    print("  1. Original alignment (baseline)")
    print("  2. Shifted 5m east")
    print("  3. Shifted 5m north")
    print("  4. Shifted 5m east + 5m north (diagonal)")
    print("="*70)
    
    # Define study area (original bounds)
    west_base = -121.0   # Westernmost longitude
    east_base = -120.4   # Easternmost longitude  
    south_base = 35.0    # Southern latitude
    north_base = 35.5    # Northern latitude
    
    # Calculate shifts in degrees
    center_lat = (south_base + north_base) / 2
    shift_5m_lon = meters_to_degrees_lon(5, center_lat)
    shift_5m_lat = meters_to_degrees_lat(5)
    
    print(f"\n5-meter shift calculations:")
    print(f"  Eastward:  {shift_5m_lon:.8f}° longitude")
    print(f"  Northward: {shift_5m_lat:.8f}° latitude")
    
    # Define all four bound configurations
    configurations = [
        {
            'name': 'Original',
            'filename': 'elevation_USGS_original.tif',
            'lower_left': (west_base, south_base),
            'upper_right': (east_base, north_base),
            'description': 'Baseline alignment'
        },
        {
            'name': 'Shifted 5m East',
            'filename': 'elevation_USGS_shift_east5m.tif',
            'lower_left': (west_base + shift_5m_lon, south_base),
            'upper_right': (east_base + shift_5m_lon, north_base),
            'description': 'Shifted 5m eastward (longitude only)'
        },
        {
            'name': 'Shifted 5m North',
            'filename': 'elevation_USGS_shift_north5m.tif',
            'lower_left': (west_base, south_base + shift_5m_lat),
            'upper_right': (east_base, north_base + shift_5m_lat),
            'description': 'Shifted 5m northward (latitude only)'
        },
        {
            'name': 'Shifted 5m Diagonal',
            'filename': 'elevation_USGS_shift_diagonal5m.tif',
            'lower_left': (west_base + shift_5m_lon, south_base + shift_5m_lat),
            'upper_right': (east_base + shift_5m_lon, north_base + shift_5m_lat),
            'description': 'Shifted 5m east and 5m north (diagonal)'
        }
    ]
    
    # Output directory
    output_dir = Path('sensitivity_study_usgs')
    output_dir.mkdir(exist_ok=True)
    print(f"\nOutput directory: {output_dir.absolute()}")
    
    # Initialize USGS fetcher
    print("\nInitializing USGS 3DEP fetcher...")
    usgs_fetcher = USGSElevationFetcher(
        cache_dir=str(output_dir),
        max_workers=5
    )
    
    print("\n" + "="*70)
    print("FETCHING ELEVATION DATA")
    print("="*70)
    
    # Track results
    results = []
    
    # Fetch each configuration
    for i, config in enumerate(configurations, 1):
        print(f"\n[{i}/4] {config['name']}")
        print("-" * 70)
        print(f"Description: {config['description']}")
        
        ll = config['lower_left']
        ur = config['upper_right']
        print(f"Bounds: ({ll[0]:.6f}, {ll[1]:.6f}) to ({ur[0]:.6f}, {ur[1]:.6f})")
        
        try:
            result_path = usgs_fetcher.fetch_elevation(
                config['lower_left'],
                config['upper_right'],
                config['filename']
            )
            
            results.append({
                'name': config['name'],
                'filename': config['filename'],
                'path': result_path,
                'success': True
            })
            
            print(f"✅ SUCCESS: {config['filename']}")
            
        except Exception as e:
            print(f"❌ FAILED: {e}")
            results.append({
                'name': config['name'],
                'filename': config['filename'],
                'path': None,
                'success': False,
                'error': str(e)
            })
    
    # ========================================================================
    # SUMMARY
    # ========================================================================
    
    print("\n" + "="*70)
    print("SENSITIVITY STUDY COMPLETE")
    print("="*70)
    
    print(f"\nResults directory: {output_dir.absolute()}/")
    print("\nGenerated files:")
    
    successful = [r for r in results if r['success']]
    failed = [r for r in results if not r['success']]
    
    for i, result in enumerate(successful, 1):
        filepath = Path(result['path'])
        if filepath.exists():
            size_mb = filepath.stat().st_size / (1024 * 1024)
            print(f"  ✅ {result['filename']} ({size_mb:.1f} MB)")
    
    if failed:
        print("\nFailed:")
        for result in failed:
            print(f"  ❌ {result['filename']}: {result.get('error', 'Unknown error')}")
    
    # Analysis suggestions
    print("\n" + "="*70)
    print("NEXT STEPS FOR ANALYSIS")
    print("="*70)
    print("""
1. Load all rasters in QGIS or ArcGIS
   
2. Visual comparison:
   - Display all 4 rasters with same color ramp
   - Look for pixel alignment differences
   - Check edge effects
   
3. Quantitative analysis:
   - Calculate difference rasters (original - shifted)
   - Compute statistics: mean, std dev, max difference
   - Analyze spatial patterns of differences
   
4. Acoustic modeling impact:
   - Run your acoustic model with each raster
   - Compare resulting sound contours
   - Quantify prediction differences (dB)
   - Assess practical significance for siren placement
   
5. Consider:
   - Does 5m shift matter for your analysis scale?
   - Are differences systematic or random?
   - Impact on line-of-sight calculations?
   - Effect on terrain screening assessment?
""")
    
    print("="*70)
    print(f"\n✅ Study complete! {len(successful)}/{len(results)} rasters generated successfully.")


if __name__ == '__main__':
    main()
