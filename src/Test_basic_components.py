"""
test_basic_components.py

Simple test of new acoustic system components WITHOUT requiring StudyArea.

Tests:
1. SirenClass with active band detection
2. Weightings module
3. Receiver creation
4. Grid generation

For full integration testing with terrain, see test_full_system.py

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
from SirenClass import Siren
from Receiver import Receiver
from ReceiverGrid import polar_grid
from Weightings import STANDARD_FREQUENCIES, calculate_dBA, calculate_dBC


def print_header(title: str):
    """Print a formatted header."""
    print(f"\n{'='*70}")
    print(f"{title:^70}")
    print(f"{'='*70}\n")


def test_1_siren_loading():
    """Test SirenClass with active band detection."""
    print_header("TEST 1: SIREN LOADING & ACTIVE BANDS")
    
    try:
        siren = Siren(
            name="Test Eclipse-8",
            lat=35.7796,
            lng=-78.6382,
            height_ft=50,
            source_level_file="C:\\Users\\Mount\\OneDrive\\Documents\\2025_webbased_modeling\\GEETest\\Sirens\\FS_Eclipse-8.csv",
            siren_type="Eclipse-8"
        )
        
        print(f"✅ Siren loaded: {siren.name}")
        print(f"   Location: ({siren.lat:.4f}, {siren.lng:.4f})")
        print(f"   Height: {siren.height_ft} ft ({siren.height_m:.1f} m)\n")
        
        # Check source levels
        print("Source Spectrum:")
        freqs = siren.source_levels[0, :]
        levels = siren.source_levels[1, :]
        for i, (f, l) in enumerate(zip(freqs, levels)):
            marker = " ✓" if l > -500 else ""
            print(f"   {f:5.0f} Hz: {l:6.1f} dB{marker}")
        print()
        
        # Check active bands
        print("Active Band Detection:")
        print(f"   Total bands: 22")
        print(f"   Active bands: {siren.n_active_bands}")
        print(f"   Active indices: {list(siren.active_band_indices)}")
        print(f"   Active frequencies: {list(siren.active_frequencies)}")
        print(f"   Is octave band: {siren.is_octave_band}")
        print(f"   Has full spectrum: {siren.has_full_spectrum}\n")
        
        # Check weighted source levels
        print("Weighted Source Levels:")
        print(f"   C-weighted: {siren.source_level_dBC:.1f} dBC")
        print(f"   A-weighted: {siren.source_level_dBA:.1f} dBA\n")
        
        return siren
        
    except FileNotFoundError:
        print("❌ ERROR: FS_Eclipse-8.csv not found")
        print("   Please ensure the file is in the current directory\n")
        return None
    except Exception as e:
        print(f"❌ ERROR: {e}\n")
        return None


def test_2_weightings_module():
    """Test Weightings module functions."""
    print_header("TEST 2: WEIGHTINGS MODULE")
    
    try:
        print("Standard Frequencies:")
        print(f"   {STANDARD_FREQUENCIES}\n")
        
        # Test with full spectrum
        print("Test Spectrum (full third-octave):")
        test_spectrum = np.array([70, 72, 74, 76, 78, 80, 82, 84, 85, 87, 88, 89,
                                 90, 89, 88, 87, 85, 84, 82, 80, 78, 76])
        
        dBA = calculate_dBA(test_spectrum)
        dBC = calculate_dBC(test_spectrum)
        
        print(f"   Levels: {test_spectrum}")
        print(f"   dBA: {dBA:.1f}")
        print(f"   dBC: {dBC:.1f}\n")
        
        # Test with missing bands
        print("Test Spectrum (with -999 values):")
        test_spectrum_missing = np.array([70, -999, 74, 76, -999, 80, 82, 84, 85, 87, 88, 89,
                                         90, 89, 88, 87, 85, 84, 82, 80, 78, -999])
        
        dBA = calculate_dBA(test_spectrum_missing)
        dBC = calculate_dBC(test_spectrum_missing)
        
        print(f"   Bands with -999: indices 1, 4, 21")
        print(f"   dBA: {dBA:.1f}")
        print(f"   dBC: {dBC:.1f}\n")
        
        print("✅ Weightings module working correctly\n")
        return True
        
    except Exception as e:
        print(f"❌ ERROR: {e}\n")
        return False


def test_3_receiver_creation():
    """Test Receiver class."""
    print_header("TEST 3: RECEIVER CREATION")
    
    try:
        # Create a simple receiver
        r1 = Receiver(lat=35.77, lon=-78.63, z_agl=1.4, name="Test Point")
        
        print("Created Receiver:")
        print(f"   Location: ({r1.lat:.4f}, {r1.lon:.4f})")
        print(f"   Height: {r1.z_agl} m AGL")
        print(f"   Name: {r1.name}")
        print(f"   Has results: {r1.has_results()}\n")
        
        # Simulate adding results
        r1.spectrum = np.array([65, -999, 70, 75, -999, 80, 85, 90, 88, 86, 84, 82,
                               80, 78, 76, 74, 72, 70, 68, 66, 64, 62])
        r1.frequencies = STANDARD_FREQUENCIES
        r1.dBC = calculate_dBC(r1.spectrum)
        r1.dBA = calculate_dBA(r1.spectrum)
        
        print("After adding results:")
        print(f"   Has results: {r1.has_results()}")
        print(f"   dBC: {r1.dBC:.1f}")
        print(f"   dBA: {r1.dBA:.1f}\n")
        
        print("✅ Receiver class working correctly\n")
        return True
        
    except Exception as e:
        print(f"❌ ERROR: {e}\n")
        return False


def test_4_grid_generation():
    """Test grid generation."""
    print_header("TEST 4: GRID GENERATION")
    
    try:
        # Generate a small polar grid
        print("Generating polar grid:")
        print("   Center: (35.7796, -78.6382)")
        print("   Spacing: 100m")
        print("   Max radius: 1000m\n")
        
        grid = polar_grid(
            center_lat=35.7796,
            center_lon=-78.6382,
            spacing_m=100,
            max_radius_m=1000,
            z_agl=1.4
        )
        
        print(f"✅ Generated {len(grid)} receivers\n")
        
        # Show first few receivers
        print("First 5 receivers:")
        for i, r in enumerate(grid[:5]):
            print(f"   {i+1}. ({r.lat:.6f}, {r.lon:.6f}) at {r.z_agl}m AGL")
        
        print()
        return grid
        
    except Exception as e:
        print(f"❌ ERROR: {e}\n")
        return None


def run_all_tests():
    """Run all basic tests."""
    print_header("BASIC COMPONENT TESTS")
    print("Testing new acoustic system components")
    print("(Does not require StudyArea or terrain data)")
    
    results = {}
    
    # Test 1: Siren loading
    siren = test_1_siren_loading()
    results['siren'] = siren is not None
    
    # Test 2: Weightings
    results['weightings'] = test_2_weightings_module()
    
    # Test 3: Receivers
    results['receivers'] = test_3_receiver_creation()
    
    # Test 4: Grids
    grid = test_4_grid_generation()
    results['grids'] = grid is not None
    
    # Summary
    print_header("TEST SUMMARY")
    
    total = len(results)
    passed = sum(results.values())
    
    for test, passed_test in results.items():
        status = "✅ PASS" if passed_test else "❌ FAIL"
        print(f"   {test.upper():12s}: {status}")
    
    print(f"\n   Total: {passed}/{total} tests passed\n")
    
    if passed == total:
        print("🎉 All basic tests passed!")
        print("   Ready for full integration testing with StudyArea\n")
    else:
        print("⚠️  Some tests failed. Fix issues before proceeding.\n")
    
    return results


if __name__ == "__main__":
    results = run_all_tests()