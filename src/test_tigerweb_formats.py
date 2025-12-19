"""
Test different TIGERweb query parameters to get census blocks
"""

import requests
import json

# Asheville bounding box
west, south = -82.57, 35.58
east, north = -82.53, 35.62

base_url = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_Census2020/MapServer"
query_url = f"{base_url}/10/query"  # Layer 10 = Census Blocks

print("="*70)
print("TESTING DIFFERENT TIGERWEB QUERY FORMATS")
print("="*70)
print(f"Bounding box: ({west}, {south}) to ({east}, {north})")
print()

# Test 1: Basic query with GeoJSON
print("Test 1: Basic GeoJSON query")
print("-"*70)

params1 = {
    'geometry': f"{west},{south},{east},{north}",
    'geometryType': 'esriGeometryEnvelope',
    'spatialRel': 'esriSpatialRelIntersects',
    'outFields': '*',
    'returnGeometry': 'true',
    'f': 'geojson'
}

response = requests.get(query_url, params=params1, timeout=30)
print(f"Status: {response.status_code}")
data = response.json()
if 'features' in data:
    print(f"Features: {len(data['features'])}")
else:
    print(f"Keys: {list(data.keys())}")

# Test 2: Add inSR parameter
print("\n\nTest 2: With inSR=4326 (WGS84)")
print("-"*70)

params2 = {
    'geometry': f"{west},{south},{east},{north}",
    'geometryType': 'esriGeometryEnvelope',
    'inSR': '4326',
    'spatialRel': 'esriSpatialRelIntersects',
    'outFields': '*',
    'returnGeometry': 'true',
    'f': 'geojson'
}

response = requests.get(query_url, params=params2, timeout=30)
print(f"Status: {response.status_code}")
data = response.json()
if 'features' in data:
    print(f"Features: {len(data['features'])}")
    if data['features']:
        print(f"✅ SUCCESS! First GEOID: {data['features'][0]['properties'].get('GEOID')}")
else:
    print(f"Keys: {list(data.keys())}")

# Test 3: Use JSON instead of GeoJSON
print("\n\nTest 3: Regular JSON format")
print("-"*70)

params3 = {
    'geometry': f"{west},{south},{east},{north}",
    'geometryType': 'esriGeometryEnvelope',
    'inSR': '4326',
    'spatialRel': 'esriSpatialRelIntersects',
    'outFields': 'GEOID,AREALAND,AREAWATER',
    'returnGeometry': 'true',
    'f': 'json'
}

response = requests.get(query_url, params=params3, timeout=30)
print(f"Status: {response.status_code}")
data = response.json()
print(f"Keys: {list(data.keys())}")

if 'features' in data:
    print(f"Features: {len(data['features'])}")
    if data['features']:
        print(f"✅ SUCCESS! First feature: {data['features'][0].get('attributes')}")
elif 'error' in data:
    print(f"Error: {data['error']}")

# Test 4: Try a point query instead of envelope
print("\n\nTest 4: Point query at center of bounding box")
print("-"*70)

center_lon = (west + east) / 2
center_lat = (south + north) / 2

params4 = {
    'geometry': f"{center_lon},{center_lat}",
    'geometryType': 'esriGeometryPoint',
    'inSR': '4326',
    'spatialRel': 'esriSpatialRelIntersects',
    'outFields': 'GEOID,AREALAND',
    'returnGeometry': 'false',
    'f': 'json'
}

response = requests.get(query_url, params=params4, timeout=30)
print(f"Status: {response.status_code}")
data = response.json()

if 'features' in data:
    print(f"Features: {len(data['features'])}")
    if data['features']:
        print(f"✅ Block at center point: {data['features'][0].get('attributes')}")
else:
    print(f"Keys: {list(data.keys())}")

print("\n" + "="*70)
