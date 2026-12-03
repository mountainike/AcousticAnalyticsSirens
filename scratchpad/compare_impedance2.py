import json, glob

def load(pattern):
    out = {}
    for f in sorted(glob.glob(pattern)):
        d = json.load(open(f))
        parts = f.replace(chr(92), '/').split('/')
        site, engine, cond = parts[2], parts[3], parts[4]
        by_level = {}
        for feat in d['features']:
            lvl = feat['properties']['LEVEL_DB']
            by_level.setdefault(lvl, {'n': 0, 'acres': 0.0})
            by_level[lvl]['n'] += 1
            by_level[lvl]['acres'] += feat['properties'].get('AREA_ACRES', 0.0)
        out[(site, engine, cond)] = by_level
    return out

imp = load('Cases/ground_impedance_study/*/*/*/*.geojson')

print(f"{'site':8s} {'engine':9s} {'level':6s} {'hard_ac':>9s} {'soft_ac':>9s} {'hard>soft':>10s}")
for site in ['ridge', 'gentle']:
    for engine in ['ISO9613', 'Nord2000']:
        hard = imp.get((site, engine, 'all_hard'), {})
        soft = imp.get((site, engine, 'all_soft'), {})
        for lvl in sorted(set(hard) | set(soft)):
            h = hard.get(lvl, {'acres': 0.0})['acres']
            s = soft.get(lvl, {'acres': 0.0})['acres']
            print(f"{site:8s} {engine:9s} {lvl:6.0f} {h:9.1f} {s:9.1f} {str(h > s):>10s}")
