import json, glob

for f in sorted(glob.glob('Cases/ground_impedance_study/*/*/*/*.geojson')):
    d = json.load(open(f))
    by_level = {}
    for feat in d['features']:
        lvl = feat['properties']['LEVEL_DB']
        by_level.setdefault(lvl, []).append(feat['properties'].get('AREA_ACRES'))
    parts = f.replace(chr(92), '/').split('/')
    site, engine, cond = parts[1], parts[2], parts[3]
    for lvl in sorted(by_level):
        areas = by_level[lvl]
        print(f'{site:7s} {engine:8s} {cond:9s} {lvl:5.0f}dB  n={len(areas):3d}  total_acres={sum(areas):10.1f}')
