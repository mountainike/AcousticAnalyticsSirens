import json, glob

def load(pattern):
    out = {}
    for f in sorted(glob.glob(pattern)):
        d = json.load(open(f))
        parts = f.replace(chr(92), '/').split('/')
        # Cases/<study>/<site>/<engine>/<cond>/<file>.geojson
        site, engine, cond = parts[2], parts[3], parts[4]
        by_level = {}
        for feat in d['features']:
            lvl = feat['properties']['LEVEL_DB']
            by_level.setdefault(lvl, {'n': 0, 'acres': 0.0})
            by_level[lvl]['n'] += 1
            by_level[lvl]['acres'] += feat['properties'].get('AREA_ACRES', 0.0)
        out[(site, engine, cond)] = by_level
    return out

baseline = load('Cases/terrain_sampling_study/*/*/native/*.geojson')
elevsrc = load('Cases/elevation_source_study/*/*/*/*.geojson')

print(f"{'site':8s} {'engine':9s} {'level':6s} {'base_ac':>9s} {'1m_ac':>9s} {'1m_d%':>7s} {'srtm_ac':>9s} {'srtm_d%':>8s} {'base_n':>7s} {'1m_n':>5s} {'srtm_n':>7s}")
for site in ['ridge', 'gentle']:
    for engine in ['ISO9613', 'Nord2000']:
        base = baseline.get((site, engine, 'native'), {})
        one_m = elevsrc.get((site, engine, 'native_1m'), {})
        srtm = elevsrc.get((site, engine, 'srtm_30m'), {})
        levels = sorted(set(base) | set(one_m) | set(srtm))
        for lvl in levels:
            b = base.get(lvl, {'n': 0, 'acres': 0.0})
            m = one_m.get(lvl, {'n': 0, 'acres': 0.0})
            s = srtm.get(lvl, {'n': 0, 'acres': 0.0})
            d1 = (m['acres'] - b['acres']) / b['acres'] * 100 if b['acres'] else float('nan')
            ds = (s['acres'] - b['acres']) / b['acres'] * 100 if b['acres'] else float('nan')
            print(f"{site:8s} {engine:9s} {lvl:6.0f} {b['acres']:9.1f} {m['acres']:9.1f} {d1:7.1f} {s['acres']:9.1f} {ds:8.1f} {b['n']:7d} {m['n']:5d} {s['n']:7d}")
