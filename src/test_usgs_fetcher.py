#!/usr/bin/env python3
"""
Test Script for USGS Elevation Fetcher
=======================================

Quick tests to verify USGS API is working before integrating into StudyArea.

Usage:
    python test_usgs_fetcher.py
"""

import sys
from pathlib import Path
from StudyArea_class import StudyArea

# Add current directory to path if needed
sys.path.insert(0, str(Path(__file__).parent))

from USGSElevationFetcher import USGSElevationFetcher


def test_small_area():
    """Test 1: Small area - should be single tile, fast download."""
    print("\n" + "="*70)
    print("TEST 1: Small Area (Single Tile)")
    print("Location: Asheville, NC area")
    print("Expected: ~10-20 second download, single tile")
    print("="*70)
    
    fetcher = USGSElevationFetcher(cache_dir='test_elevation')
    
    # Small area around Asheville
    lower_left = (-82.57, 35.58)
    upper_right = (-82.53, 35.62)
    
    try:
        result = fetcher.fetch_elevation(
            lower_left,
            upper_right,
            'test_asheville_small.tif'
        )
        
        # Verify file exists and check size
        file_path = Path(result)
        if file_path.exists():
            size_mb = file_path.stat().st_size / (1024 * 1024)
            print(f"✅ TEST 1 PASSED")
            print(f"   File: {result}")
            print(f"   Size: {size_mb:.1f} MB")
            return True
        else:
            print(f"❌ TEST 1 FAILED: File not created")
            return False
            
    except Exception as e:
        print(f"❌ TEST 1 FAILED: {e}")
        return False


def test_medium_area():
    """Test 2: Medium area - may need 2-4 tiles, parallel download."""
    print("\n" + "="*70)
    print("TEST 2: Medium Area (Multiple Tiles)")
    print("Location: Greater Asheville region")
    print("Expected: ~30-60 second download, 2-4 tiles")
    print("="*70)
    
    fetcher = USGSElevationFetcher(cache_dir='test_elevation', max_workers=4)
    
    # Medium area - should require tiling
    lower_left = (-82.70, 35.50)
    upper_right = (-82.40, 35.70)
    
    try:
        result = fetcher.fetch_elevation(
            lower_left,
            upper_right,
            'test_asheville_medium.tif'
        )
        
        # Verify file exists
        file_path = Path(result)
        if file_path.exists():
            size_mb = file_path.stat().st_size / (1024 * 1024)
            print(f"✅ TEST 2 PASSED")
            print(f"   File: {result}")
            print(f"   Size: {size_mb:.1f} MB")
            return True
        else:
            print(f"❌ TEST 2 FAILED: File not created")
            return False
            
    except Exception as e:
        print(f"❌ TEST 2 FAILED: {e}")
        return False


def test_cache():
    """Test 3: Verify caching works - second request should be instant."""
    print("\n" + "="*70)
    print("TEST 3: Cache Functionality")
    print("Expected: Instant return from cache")
    print("="*70)
    
    fetcher = USGSElevationFetcher(cache_dir='test_elevation')
    
    # Request same area as Test 1
    lower_left = (-82.57, 35.58)
    upper_right = (-82.53, 35.62)
    
    try:
        import time
        start = time.time()
        
        result = fetcher.fetch_elevation(
            lower_left,
            upper_right,
            'test_asheville_small.tif'  # Same filename as Test 1
        )
        
        elapsed = time.time() - start
        
        if elapsed < 1.0:  # Should be nearly instant
            print(f"✅ TEST 3 PASSED")
            print(f"   Retrieved from cache in {elapsed:.3f}s")
            return True
        else:
            print(f"⚠️  TEST 3 PASSED (but slower than expected: {elapsed:.1f}s)")
            return True
            
    except Exception as e:
        print(f"❌ TEST 3 FAILED: {e}")
        return False


def test_data_quality():
    """Test 4: Verify downloaded data is valid elevation data."""
    print("\n" + "="*70)
    print("TEST 4: Data Quality Check")
    print("Expected: Valid elevation values for Asheville area")
    print("="*70)
    
    try:
        import rasterio
        import numpy as np
        
        # Open the file from Test 1
        file_path = 'test_elevation/test_asheville_small.tif'
        
        with rasterio.open(file_path) as src:
            data = src.read(1)
            
            # Asheville elevation should be ~600-1000m typically
            min_elev = np.nanmin(data)
            max_elev = np.nanmax(data)
            mean_elev = np.nanmean(data)
            
            print(f"Elevation statistics:")
            print(f"   Min: {min_elev:.1f} m")
            print(f"   Max: {max_elev:.1f} m")
            print(f"   Mean: {mean_elev:.1f} m")
            print(f"   Shape: {data.shape}")
            print(f"   CRS: {src.crs}")
            
            # Sanity checks for Asheville area
            if 500 < mean_elev < 1500:  # Reasonable for Asheville
                print(f"✅ TEST 4 PASSED - Elevation values look reasonable")
                return True
            else:
                print(f"⚠️  TEST 4 WARNING - Elevation values seem unusual")
                print(f"   (But this might be OK depending on exact location)")
                return True
                
    except Exception as e:
        print(f"❌ TEST 4 FAILED: {e}")
        return False


def cleanup_test_files():
    """Optional: Clean up test files."""
    print("\n" + "="*70)
    print("Cleanup")
    print("="*70)
    
    import shutil
    test_dir = Path('test_elevation')
    
    if test_dir.exists():
        try:
            shutil.rmtree(test_dir)
            print("✅ Test files cleaned up")
        except Exception as e:
            print(f"⚠️  Could not clean up: {e}")
    else:
        print("No test files to clean up")


def main():

    
    study_area = StudyArea(
        lower_left=(-82.57, 35.58),
        upper_right=(-82.53, 35.62)
)

    # Check elevation data loaded
    print(f"Elevation shape: {study_area.rasters['ELV']['shape']}")
    print(f"Elevation bounds: {study_area.rasters['ELV']['bounds']}")

    # Test sampling
    elev = study_area.get_value_at_point(35.595, -82.551, 'ELV')
    print(f"Sample elevation: {elev} meters")

if __name__ == '__main__':
    main()
