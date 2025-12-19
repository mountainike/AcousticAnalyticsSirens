"""
Test TIGERweb API directly to see what's happening
"""

import requests
import json

# Asheville bounding box
west, south = -82.57, 35.58
east, north = -82.53, 35.62

print("="*70)
print("TIGERWEB API DIAGNOSTIC")
print("="*70)
print(f"Bounding box: ({west}, {south}) to ({east}, {north})")
print()

# Test 1: Basic connectivity
print("Test 1: Can we reach TIGERweb?")
print("-"*70)

base_url = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_Census2020/MapServer"

try:
    response = requests.get(f"{base_url}?f=json", timeout=15)
    print(f"Status: {response.status_code}")
    if response.status_code == 200:
        print("✅ TIGERweb is accessible")
        data = response.json()
        print(f"Service name: {data.get('mapName')}")
    else:
        print(f"❌ TIGERweb returned status {response.status_code}")
        print(response.text[:200])
except Exception as e:
    print(f"❌ Cannot reach TIGERweb: {e}")
    print("\nThis is the root problem - TIGERweb is blocked.")
    exit(1)

# Test 2: Check layer 10 info
print("\n\nTest 2: What is layer 10?")
print("-"*70)

layer_url = f"{base_url}/10?f=json"

try:
    response = requests.get(layer_url, timeout=15)
    if response.status_code == 200:
        data = response.json()
        print(f"Layer name: {data.get('name')}")
        print(f"Description: {data.get('description', 'N/A')[:100]}")
        print(f"Geometry type: {data.get('geometryType')}")
        print(f"Fields: {[f['name'] for f in data.get('fields', [])]}")
        print(f"Max record count: {data.get('maxRecordCount')}")
    else:
        print(f"❌ Failed: {response.status_code}")
except Exception as e:
    print(f"❌ Error: {e}")

# Test 3: Try the actual query
print("\n\nTest 3: Query census blocks for Asheville bounding box")
print("-"*70)

query_url = f"{base_url}/10/query"

params = {
    'geometry': f"{west},{south},{east},{north}",
    'geometryType': 'esriGeometryEnvelope',
    'spatialRel': 'esriSpatialRelIntersects',
    'outFields': 'GEOID,AREALAND,AREAWATER',
    'returnGeometry': 'true',
    'f': 'geojson'
}

print(f"Query URL: {query_url}")
print(f"Parameters:")
for key, val in params.items():
    print(f"  {key}: {val}")

try:
    response = requests.get(query_url, params=params, timeout=30)
    print(f"\nStatus: {response.status_code}")
    
    if response.status_code == 200:
        data = response.json()
        print(f"Response type: {type(data)}")
        print(f"Response keys: {list(data.keys())}")
        
        if 'features' in data:
            features = data['features']
            print(f"✅ Number of features returned: {len(features)}")
            
            if len(features) > 0:
                print(f"\nFirst feature:")
                first = features[0]
                print(f"  Type: {first.get('type')}")
                print(f"  Geometry type: {first.get('geometry', {}).get('type')}")
                print(f"  Properties: {first.get('properties')}")
            else:
                print("\n❌ No features returned!")
                print("\nPossible reasons:")
                print("  1. Bounding box doesn't intersect any census blocks")
                print("  2. Wrong coordinate order (should be west,south,east,north)")
                print("  3. Wrong layer number")
                print("  4. TIGERweb spatial query not working")
        else:
            print(f"❌ No 'features' key in response")
            print(f"Full response: {json.dumps(data, indent=2)[:500]}")
    else:
        print(f"❌ Error status: {response.status_code}")
        print(f"Response: {response.text[:500]}")
        
except Exception as e:
    print(f"❌ Error: {e}")
    import traceback
    traceback.print_exc()

# Test 4: Try without geometry (get all blocks - will be truncated)
print("\n\nTest 4: Query without spatial filter (should return SOME blocks)")
print("-"*70)

params_no_geom = {
    'where': "STATE='37' AND COUNTY='021'",  # Buncombe County
    'outFields': 'GEOID,AREALAND',
    'returnGeometry': 'false',
    'resultRecordCount': 10,  # Just get 10
    'f': 'json'
}

try:
    response = requests.get(query_url, params=params_no_geom, timeout=30)
    print(f"Status: {response.status_code}")
    
    if response.status_code == 200:
        data = response.json()
        
        if 'features' in data:
            print(f"✅ Returned {len(data['features'])} blocks (limit 10)")
            if data['features']:
                print(f"Sample GEOID: {data['features'][0]['attributes'].get('GEOID')}")
        else:
            print(f"Response keys: {list(data.keys())}")
            
except Exception as e:
    print(f"❌ Error: {e}")

print("\n" + "="*70)
print("DIAGNOSTIC COMPLETE")
print("="*70)
