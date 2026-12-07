"""
Edge-count study: how often does ISO9613.py's screening treat a screened
path as SINGLE-edge (one hull vertex between S and R, e == 0) vs DOUBLE-edge
(two or more hull vertices, e > 0), on real terrain - and how much does the
double-edge treatment (C3 > 1, 25 dB cap instead of 20) actually add?

Uses the production code's own functions, not re-implementations:
  - StudyArea.batch_line_samples(..., interpolate=True) for the terrain cuts
  - ISO9613._is_los_broken / _calculate_screening_path for the hull
  - ISO9613._calculate_screening_single_receiver for the actual Dz
The "single-edge counterfactual" re-evaluates the same geometry (same z,
same Kmet) with C3 = 1 and the 20 dB cap, to isolate what the double-edge
classification itself contributes. ISO 9613-2 1996 formulas (app default).

Also reports the hull vertices' bend (turning) angles, to see how many
double-edge cases are really a smooth crest that a bend-angle threshold
would collapse to one effective edge.

Setup mirrors the earlier terrain studies: siren 50 ft (15.24 m) AGL,
receivers 1.5 m AGL on a 100 m grid out to 3000 m.
"""
import sys, os, math
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(ROOT, 'src'))
os.chdir(ROOT)

import numpy as np
import rasterio

from StudyArea_class import StudyArea
import ISO9613

SRC_AGL = 15.24
REC_AGL = 1.5
GRID_M = 100.0
RADIUS_M = 3000.0
OCT = np.array([63, 125, 250, 500, 1000, 2000, 4000, 8000], dtype=float)
BEND_THRESHOLDS_DEG = (1.0, 2.0, 5.0)

DEM_10M_ASHEVILLE = "tiffFiles/AOI_DEM_3DEP10m__-82.7000_35.5000__-82.3000_35.8000.tif"
CASES = [
    # name, lat, lon, dem
    ("ridge (NC) 10m",      35.68296, -82.46377, DEM_10M_ASHEVILLE),
    ("ridge (NC) 1m",       35.68296, -82.46377, "tiffFiles/ridge_AOI_DEM_1m__-82.50801_35.64703__-82.41953_35.71889.tif"),
    ("gentle (NC) 10m",     35.54502, -82.65293, DEM_10M_ASHEVILLE),
    ("gentle (NC) 1m",      35.54502, -82.65293, "tiffFiles/gentle_AOI_DEM_1m__-82.69709_35.50909__-82.60877_35.58095.tif"),
    ("hill country (TX) 10m", 30.05, -99.30, "tiffFiles/AOI_DEM_3DEP10m__-99.5000_29.9000__-99.1000_30.2000.tif"),
    ("mountains (PR) 10m",  18.25, -66.25, "tiffFiles/AOI_DEM_3DEP10m__-66.4000_18.1000__-66.1000_18.4000.tif"),
    ("coastal plain (DE) 10m", 39.35, -75.45, "tiffFiles/AOI_DEM_3DEP10m__-75.6000_39.2000__-75.3000_39.5000.tif"),
]
SAMPLE_COUNTS = (100, 200)


def load_elv(path):
    with rasterio.open(path) as src:
        data = src.read(1).astype(np.float64)
        return {'data': data, 'transform': src.transform, 'crs': src.crs,
                'bounds': src.bounds, 'shape': data.shape, 'nodata': src.nodata,
                'resolution': src.res, 'file_path': path}


def make_study_area(elv):
    # Only batch_line_samples / _bilinear_interpolate_array are used, and they
    # only need self.rasters - skip the real constructor (it fetches data).
    sa = object.__new__(StudyArea)
    sa.rasters = {'ELV': elv}
    return sa


def receiver_grid(lat0, lon0):
    m_lat = 111320.0
    m_lon = 111320.0 * math.cos(math.radians(lat0))
    ks = np.arange(-RADIUS_M, RADIUS_M + 1, GRID_M)
    X, Y = np.meshgrid(ks, ks)
    r = np.hypot(X, Y)
    keep = (r <= RADIUS_M) & (r >= GRID_M)
    return [(lat0 + y / m_lat, lon0 + x / m_lon, REC_AGL) for x, y in zip(X[keep], Y[keep])]


def haversine(lat0, lon0, lats, lons):
    R = 6371000.0
    p1, p2 = np.radians(lat0), np.radians(lats)
    dlat, dlon = np.radians(lats - lat0), np.radians(lons - lon0)
    a = np.sin(dlat / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlon / 2) ** 2
    return R * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a))


def bend_angles_deg(pts):
    """Turning angle at each interior hull vertex (0 = straight through)."""
    out = []
    for k in range(1, len(pts) - 1):
        v1 = pts[k] - pts[k - 1]
        v2 = pts[k + 1] - pts[k]
        a1, a2 = math.atan2(v1[1], v1[0]), math.atan2(v2[1], v2[0])
        out.append(abs(math.degrees(a1 - a2)))
    return np.array(out)


def single_edge_counterfactual(pts_hull, lam):
    """Same geometry as ISO9613's 1996 branch, but C3 = 1 and 20 dB cap."""
    d2 = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1])
    d = d2(pts_hull[0], pts_hull[-1])
    dss = d2(pts_hull[0], pts_hull[1])
    dsr = d2(pts_hull[-1], pts_hull[-2])
    e = sum(d2(pts_hull[k], pts_hull[k + 1]) for k in range(1, len(pts_hull) - 2))
    z = dss + dsr + e - d
    Kmet = math.exp(-(1 / 2000) * math.sqrt(dss * dsr * d / (2 * z)))
    Dzlg = np.minimum(3.0 + 20.0 * z * Kmet / lam, 10 ** 2.0)
    return 10 * np.log10(Dzlg), e, z


def run_case(name, lat0, lon0, elv, n_samples):
    sa = make_study_area(elv)
    recs = receiver_grid(lat0, lon0)
    src = (lat0, lon0, SRC_AGL)
    elev = sa.batch_line_samples(src, recs, n_samples, 'ELV', interpolate=True)
    rl = np.array([r[0] for r in recs]); ro = np.array([r[1] for r in recs])
    dist_h = haversine(lat0, lon0, rl, ro)
    source_levels = np.vstack([OCT, np.zeros_like(OCT)])
    lam = 340.0 / OCT

    n_total = len(recs)
    n_bad = 0
    n_screened = n_single = n_double = 0
    n_vertices = []
    e_vals = []
    extra_500, extra_2k, cap_hits = [], [], 0
    sig_counts = {t: [] for t in BEND_THRESHOLDS_DEG}

    for i in range(n_total):
        y = elev[i]
        if not np.all(np.isfinite(y)) or (elv['nodata'] is not None and np.any(y == elv['nodata'])):
            n_bad += 1
            continue
        x = np.linspace(0, dist_h[i], n_samples)
        y_mod = y.copy(); y_mod[0] += SRC_AGL; y_mod[-1] += REC_AGL
        pts = np.column_stack((x, y_mod))
        if not ISO9613._is_los_broken(pts):
            continue
        hull = ISO9613._calculate_screening_path(pts, wavelength=0.0)
        if len(hull) < 3:
            continue
        n_screened += 1
        nv = len(hull) - 2
        n_vertices.append(nv)
        if nv == 1:
            n_single += 1
            continue
        n_double += 1
        Dz_actual = ISO9613._calculate_screening_single_receiver(
            SRC_AGL, REC_AGL, source_levels, x, y, iso_version='1996')
        Dz_single, e, z = single_edge_counterfactual(hull, lam)
        e_vals.append(e)
        diff = Dz_actual - Dz_single
        extra_500.append(diff[3]); extra_2k.append(diff[5])
        if np.any(Dz_actual > 20.0 + 1e-9):
            cap_hits += 1
        b = bend_angles_deg(hull)
        for t in BEND_THRESHOLDS_DEG:
            sig_counts[t].append(int(np.sum(b >= t)))

    def pct(a, q):
        return float(np.percentile(a, q)) if len(a) else float('nan')

    res = dict(name=name, n_samples=n_samples, n_total=n_total - n_bad, n_bad=n_bad,
               n_screened=n_screened, n_single=n_single, n_double=n_double,
               e_med=pct(e_vals, 50), e_p90=pct(e_vals, 90),
               v_max=max(n_vertices) if n_vertices else 0,
               x500_med=pct(extra_500, 50), x500_p90=pct(extra_500, 90),
               x2k_med=pct(extra_2k, 50), x2k_p90=pct(extra_2k, 90),
               cap_hits=cap_hits)
    for t in BEND_THRESHOLDS_DEG:
        # double-edge paths that would collapse to <= 1 significant edge
        res[f'collapse_{t:g}'] = int(np.sum(np.array(sig_counts[t]) <= 1)) if sig_counts[t] else 0
    return res


def main():
    cache = {}
    rows = []
    for name, lat0, lon0, dem in CASES:
        if not os.path.exists(dem):
            print(f"SKIP {name}: missing {dem}")
            continue
        if dem not in cache:
            print(f"Loading {dem} ...", flush=True)
            cache[dem] = load_elv(dem)
        for n in SAMPLE_COUNTS:
            print(f"  {name}, {n} samples ...", flush=True)
            rows.append(run_case(name, lat0, lon0, cache[dem], n))

    print("\n" + "=" * 118)
    print(f"{'case':24s} {'N':>4s} {'rcvrs':>6s} {'screened':>9s} {'single':>13s} {'double':>13s} "
          f"{'e med/p90 (m)':>15s} {'+dB@500 med/p90':>16s} {'+dB@2k med/p90':>15s} {'>20dB':>6s}")
    print("-" * 118)
    for r in rows:
        s = r['n_screened'] or 1
        print(f"{r['name']:24s} {r['n_samples']:4d} {r['n_total']:6d} "
              f"{r['n_screened']:5d} ({100*r['n_screened']/max(r['n_total'],1):3.0f}%)"
              f" {r['n_single']:5d} ({100*r['n_single']/s:3.0f}%)  {r['n_double']:5d} ({100*r['n_double']/s:3.0f}%)"
              f" {r['e_med']:6.0f} / {r['e_p90']:5.0f}  {r['x500_med']:6.1f} / {r['x500_p90']:5.1f}"
              f"  {r['x2k_med']:6.1f} / {r['x2k_p90']:5.1f} {r['cap_hits']:6d}")
    print("\nDouble-edge paths that would collapse to a single effective edge under a bend-angle rule:")
    print(f"{'case':24s} {'N':>4s} {'double':>7s} " + " ".join(f"{'bend<'+format(t,'g')+'deg':>12s}" for t in BEND_THRESHOLDS_DEG))
    for r in rows:
        dd = r['n_double'] or 1
        print(f"{r['name']:24s} {r['n_samples']:4d} {r['n_double']:7d} " +
              " ".join(f"{r[f'collapse_{t:g}']:5d} ({100*r[f'collapse_{t:g}']/dd:3.0f}%)" for t in BEND_THRESHOLDS_DEG))
    for r in rows:
        if r['n_bad']:
            print(f"note: {r['name']} N={r['n_samples']}: {r['n_bad']} receivers skipped (outside DEM / nodata)")


if __name__ == '__main__':
    main()
