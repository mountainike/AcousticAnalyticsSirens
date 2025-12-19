"""
Simple Census API Network Test
===============================

Tests connectivity to all required Census Bureau endpoints.
Run this to diagnose network issues before using CensusFetcher.
"""

import requests
import sys

def test_endpoint(name, url, params=None, test_type='GET'):
    """Test a single endpoint and report results."""
    print(f"\nTesting: {name}")
    print(f"URL: {url}")
    print("-" * 70)
    
    try:
        if test_type == 'HEAD':
            response = requests.head(url, timeout=15, allow_redirects=True)
        else:
            response = requests.get(url, params=params, timeout=15)
        
        print(f"✅ SUCCESS - Status Code: {response.status_code}")
        
        if response.status_code == 200:
            # Show a bit of the response
            if test_type == 'GET' and params:
                try:
                    data = response.json()
                    print(f"   Response type: JSON")
                    print(f"   Response keys: {list(data.keys())[:5]}")
                except:
                    print(f"   Response length: {len(response.text)} bytes")
            return True
        else:
            print(f"   Warning: Non-200 status code")
            return False
            
    except requests.exceptions.Timeout:
        print(f"❌ TIMEOUT - Server did not respond within 15 seconds")
        return False
        
    except requests.exceptions.ConnectionError as e:
        print(f"❌ CONNECTION ERROR")
        print(f"   {str(e)[:200]}")
        return False
        
    except requests.exceptions.ProxyError as e:
        print(f"❌ PROXY ERROR - Network/firewall blocking access")
        print(f"   {str(e)[:200]}")
        return False
        
    except requests.exceptions.SSLError as e:
        print(f"❌ SSL ERROR - Certificate or encryption issue")
        print(f"   {str(e)[:200]}")
        return False
        
    except Exception as e:
        print(f"❌ ERROR - {type(e).__name__}")
        print(f"   {str(e)[:200]}")
        return False


print("="*70)
print("CENSUS BUREAU API NETWORK TEST")
print("="*70)
print("\nThis script tests connectivity to all Census Bureau endpoints")
print("needed by the CensusFetcher module.\n")

results = {}

# Test 1: Census Geocoding API
# Purpose: Convert coordinates to state/county FIPS codes
results['geocoding'] = test_endpoint(
    name="Census Geocoding API",
    url="https://geocoding.geo.census.gov/geocoder/geographies/coordinates",
    params={
        'x': -82.55,  # Longitude (Asheville, NC)
        'y': 35.6,    # Latitude
        'benchmark': 'Public_AR_Current',
        'vintage': 'Current_Current',
        'format': 'json'
    }
)

# Test 2: TIGER/Line Shapefile Server
# Purpose: Download census block boundary shapefiles
results['tiger'] = test_endpoint(
    name="TIGER/Line Shapefile Server",
    url="https://www2.census.gov/geo/tiger/TIGER2020PL/LAYER/TABBLOCK20/tl_2020_37021_tabblock20.zip",
    test_type='HEAD'  # Just check if file exists, don't download
)

# Test 3: Census Data API
# Purpose: Get population counts for census blocks
results['census_api'] = test_endpoint(
    name="Census Data API (Population)",
    url="https://api.census.gov/data/2020/dec/pl",
    params={
        'get': 'P1_001N,GEO_ID',
        'for': 'block:*',
        'in': 'state:37 county:021'  # Buncombe County, NC
    }
)

# Test 4: General Census website (baseline test)
results['census_web'] = test_endpoint(
    name="Census Website (baseline)",
    url="https://www.census.gov",
    test_type='HEAD'
)

# Summary
print("\n" + "="*70)
print("SUMMARY")
print("="*70)

all_passed = all(results.values())
passed_count = sum(results.values())
total_count = len(results)

print(f"\nTests Passed: {passed_count}/{total_count}\n")

for name, passed in results.items():
    status = "✅ PASS" if passed else "❌ FAIL"
    print(f"  {status} - {name}")

print("\n" + "="*70)

if all_passed:
    print("✅ ALL TESTS PASSED")
    print("\nYour network can access all required Census Bureau endpoints.")
    print("The CensusFetcher should work without needing manual FIPS codes.")
else:
    print("❌ SOME TESTS FAILED")
    print("\nNetwork Issues Detected:")
    
    if not results['geocoding']:
        print("\n  • Geocoding API blocked")
        print("    → You'll need to provide manual FIPS codes")
    
    if not results['tiger']:
        print("\n  • TIGER/Line server blocked")
        print("    → Cannot download census block boundaries")
        print("    → This will prevent the CensusFetcher from working")
    
    if not results['census_api']:
        print("\n  • Census Data API blocked")
        print("    → Cannot retrieve population data")
        print("    → This will prevent the CensusFetcher from working")
    
    if not results['census_web']:
        print("\n  • General Census website blocked")
        print("    → May indicate firewall/proxy blocking all census.gov domains")
    
    print("\nPossible Solutions:")
    print("  1. Check firewall/proxy settings")
    print("  2. Try a different network (home, work, mobile hotspot)")
    print("  3. Contact IT/network administrator")
    print("  4. Use VPN if available")

print("="*70)

sys.exit(0 if all_passed else 1)
