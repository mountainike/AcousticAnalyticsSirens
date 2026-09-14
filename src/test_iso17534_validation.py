"""
test_iso17534_validation.py

Validates ISO9613.py's ground-attenuation calculation and
UniversalAttenuation.py's divergence/atmospheric-absorption calculations
against ISO/TR 17534-3:2015's own published test cases T01-T04, T06, and
the (non-barrier) sub-terms of T08.

Deliberately out of scope:
  - T05, T07: call for ISO 9613-2:1996 7.3.2's "alternative method" (a
    single-average-G formula with a DOmega directivity term). ISO9613.py
    only implements the primary region-averaged (Gs/Gr/Gm) method, so
    there is no code path in this app to test those two cases against.
  - T08's Total L / Abar: requires barrier diffraction (screening), which
    is not implemented yet. Only T08's ground/atmosphere/divergence terms
    (which reuse the same area geometry as T06) are checked here.

Coordinate system: each test case's own local Cartesian meters (x, y),
exactly as published - NOT a real geographic location. The Affine
transform used below maps raster pixels straight onto that local frame,
with no CRS attached.

Ground-impedance and elevation inputs are built as actual rasterized
grids (rasterio.features.rasterize) from the standard's own published
area/contour corner coordinates, transcribed verbatim from ISO/TR
17534-3's tables - not hand-tuned arrays. They are then sampled with the
REAL production function (StudyArea.batch_line_samples), not a parallel
reimplementation, so this exercises the actual sampling code path the
app uses in production.

Divergence-convention note: the standard's Adiv = 20*log10(d) + 11
(sound POWER level convention). This app's calculate_divergence() instead
assumes the source spectrum is already "level at 100 ft" and uses
Adiv = 20*log10(d/30.48) - mathematically the same physics, offset by a
constant: 20*log10(30.48) + 11 = 40.68 dB. Source levels below are
converted by that constant so the reconstructed totals match the
standard's Lw-based totals.
"""

import os
import sys
from types import SimpleNamespace

import numpy as np
from affine import Affine
from rasterio.features import rasterize
from shapely.geometry import Polygon

sys.path.insert(0, os.path.dirname(__file__))

import ISO9613
import UniversalAttenuation
import AtmoAtten
from StudyArea_class import StudyArea

OCTAVE_FREQS = np.array([63, 125, 250, 500, 1000, 2000, 4000, 8000])

# Octave-band A-weighting (IEC 61672), pulled from Weightings.A_WEIGHTS at
# the indices matching STANDARD_FREQUENCIES = [63,80,100,125,...,8000] -
# octave bands sit at indices 0,3,6,9,12,15,18,21.
A_WEIGHT_OCTAVE = np.array([-26.22, -16.19, -8.67, -3.25, 0.0, 1.2, 0.96, -1.15])

# Adiv_ISO(d) = Adiv_app(d) + LW_TO_100FT_OFFSET  (see module docstring)
LW_TO_100FT_OFFSET = 20 * np.log10(30.48) + 11

TEMPERATURE_C = 20.0
RELATIVE_HUMIDITY_PCT = 70.0
ATM_PRESSURE_KPA = 101.325

TOLERANCE_DB = 0.1  # PDF states +/-0.05 dB; relaxed slightly for the
                     # 100-sample path discretization the real app uses.


# =============================================================================
# Raster construction / sampling helpers
# =============================================================================

def build_raster(polygons_values, bounds, resolution, nodata):
    """
    Rasterize a list of (shapely_polygon, value) pairs into a numpy grid
    covering bounds = (xmin, ymin, xmax, ymax) at `resolution` meters/pixel.
    Returns a dict matching StudyArea's self.rasters[key] structure.
    """
    xmin, ymin, xmax, ymax = bounds
    width = int(np.ceil((xmax - xmin) / resolution))
    height = int(np.ceil((ymax - ymin) / resolution))
    transform = Affine.translation(xmin, ymax) * Affine.scale(resolution, -resolution)

    data = rasterize(
        [(poly, float(val)) for poly, val in polygons_values],
        out_shape=(height, width),
        transform=transform,
        fill=float(nodata),
        dtype=np.float64,
    )
    return {'data': data, 'transform': transform, 'crs': None, 'nodata': nodata}


def sample_along_path(raster, src_xyz, rec_xyz, num_samples=100):
    """
    Samples `raster` from src_xyz to rec_xyz using the REAL production
    function StudyArea.batch_line_samples (not a reimplementation).
    src_xyz / rec_xyz given as (x, y, z) in the test case's local frame;
    z is ignored here (planar sampling only).
    """
    fake_study_area = SimpleNamespace(rasters={'TEST': raster})
    # batch_line_samples takes src/receivers as (lat, lon, z) i.e. (y, x, z)
    src = (src_xyz[1], src_xyz[0], src_xyz[2])
    receivers = np.array([[rec_xyz[1], rec_xyz[0], rec_xyz[2]]])
    samples = StudyArea.batch_line_samples(fake_study_area, src, receivers, num_samples, raster_key='TEST')
    return samples[0, :]


def report_boundary_check(dist, flow, expected_lengths, label):
    """
    Independent geometry check: measures the along-path distance at which
    the sampled ground factor crosses each region boundary, and compares
    that measured crossing distance against the standard's own
    independently-published region lengths (e.g. dp1/dp2/dp3). This is a
    check on the INPUT geometry, separate from whether Agr matches.
    """
    print(f"  [{label}] boundary check (measured vs. published dpN):")
    boundary_idx = np.where(np.diff(flow) != 0)[0]
    measured = [dist[i] for i in boundary_idx]
    cumulative_expected = np.cumsum(expected_lengths)[:-1]
    for m, e in zip(measured, cumulative_expected):
        status = "OK" if abs(m - e) < 5.0 else "MISMATCH"  # 5m ~ sample spacing
        print(f"      measured={m:8.2f} m   published cumulative={e:8.2f} m   [{status}]")


def check(name, actual, expected, tol=TOLERANCE_DB):
    diff = actual - expected
    ok = abs(diff) <= tol
    flag = "PASS" if ok else "FAIL"
    print(f"    {flag}  {name:22s} actual={actual:8.3f}  expected={expected:8.3f}  diff={diff:+.3f}")
    return ok


# =============================================================================
# T01/T02/T03 - Flat ground with homogeneous acoustic properties
# =============================================================================

def run_flat_ground_case(label, G, expected_Agr, expected_Aatm, expected_Adiv,
                          expected_L_total, expected_LA_total):
    print(f"\n=== {label} (flat ground, G={G}) ===")
    S = (10.0, 10.0, 1.0)
    R = (200.0, 50.0, 4.0)

    bounds = (-5.0, -15.0, 215.0, 65.0)
    poly = Polygon([(bounds[0], bounds[1]), (bounds[2], bounds[1]),
                     (bounds[2], bounds[3]), (bounds[0], bounds[3])])
    raster = build_raster([(poly, G)], bounds, resolution=0.5, nodata=G)

    dp = float(np.hypot(R[0] - S[0], R[1] - S[1]))
    dist = np.linspace(0.0, dp, 100)
    flow = sample_along_path(raster, S, R, num_samples=100)

    # Note: the PDF's published Agr values can be negative (ground
    # enhancement), while calculate_ground_attenuation() clamps the
    # public result to >= 0. We call the unclamped per-receiver helper
    # directly so the comparison matches the standard's own values.
    Agr = ISO9613._calculate_ground_atten_single_receiver(
        src_hgt=S[2], rec_hgt=R[2], frequencies=OCTAVE_FREQS,
        octave_freqs=OCTAVE_FREQS, dist=dist, flow=flow)

    d3 = float(np.hypot(dp, R[2] - S[2]))
    fake_paths = SimpleNamespace(distances_3d=np.array([d3]))
    Adiv_app = UniversalAttenuation.calculate_divergence(fake_paths, n_frequencies=8)[0, 0]
    Adiv_iso = Adiv_app + LW_TO_100FT_OFFSET

    Aatm_per_m = np.array(AtmoAtten.Calc_Aatm(ATM_PRESSURE_KPA, TEMPERATURE_C,
                                               RELATIVE_HUMIDITY_PCT, OCTAVE_FREQS))
    Aatm = Aatm_per_m * d3

    Lw = np.full(8, 93.0)
    L = Lw - Adiv_iso - Aatm - Agr
    LA_bands = L + A_WEIGHT_OCTAVE
    LA_total = 10 * np.log10(np.sum(10 ** (LA_bands / 10)))
    L_total = 10 * np.log10(np.sum(10 ** (L / 10)))

    results = []
    for i, f in enumerate(OCTAVE_FREQS):
        results.append(check(f"Agr @ {f}Hz", Agr[i], expected_Agr[i]))
        results.append(check(f"Aatm @ {f}Hz", Aatm[i], expected_Aatm[i]))
    results.append(check("Adiv", Adiv_iso, expected_Adiv))
    results.append(check("L total (unweighted)", L_total, expected_L_total))
    results.append(check("LA total", LA_total, expected_LA_total))

    passed = all(results)
    print(f"  {'ALL PASS' if passed else 'SOME FAILED'}")
    return passed


# =============================================================================
# T04 - Flat ground with spatially varying acoustic properties
# T08 reuses this same geometry (with T06's G ordering) for its
# ground/atmo/divergence sub-terms.
# =============================================================================

def run_varying_ground_case(label, area_G, expected_dp_lengths, expected_Agr,
                             expected_Aatm, expected_Adiv, expected_L_total=None,
                             expected_LA_total=None):
    print(f"\n=== {label} ===")
    S = (10.0, 10.0, 1.0)
    R = (200.0, 50.0, 4.0)

    # Area corner coordinates transcribed verbatim from the standard's own
    # tables (Table 7 for T04 / Table 11 for T06 & T08's ground reuse):
    #   A1: (0,60)-(50,60)-(50,-10)-(0,-10)
    #   A2: (50,60)-(150,60)-(150,-10)-(50,-10)
    #   A3: (150,60)-(210,60)-(210,-10)-(150,-10)
    area_bounds_x = [(0, 50), (50, 150), (150, 210)]
    polygons_values = []
    for (x1, x2), G in zip(area_bounds_x, area_G):
        poly = Polygon([(x1, 60), (x2, 60), (x2, -10), (x1, -10)])
        polygons_values.append((poly, G))

    bounds = (-5.0, -15.0, 215.0, 65.0)
    raster = build_raster(polygons_values, bounds, resolution=0.5, nodata=area_G[0])

    dp = float(np.hypot(R[0] - S[0], R[1] - S[1]))
    dist = np.linspace(0.0, dp, 100)
    flow = sample_along_path(raster, S, R, num_samples=100)

    report_boundary_check(dist, flow, expected_dp_lengths, label)

    Agr = ISO9613._calculate_ground_atten_single_receiver(
        src_hgt=S[2], rec_hgt=R[2], frequencies=OCTAVE_FREQS,
        octave_freqs=OCTAVE_FREQS, dist=dist, flow=flow)

    d3 = float(np.hypot(dp, R[2] - S[2]))
    fake_paths = SimpleNamespace(distances_3d=np.array([d3]))
    Adiv_app = UniversalAttenuation.calculate_divergence(fake_paths, n_frequencies=8)[0, 0]
    Adiv_iso = Adiv_app + LW_TO_100FT_OFFSET

    Aatm_per_m = np.array(AtmoAtten.Calc_Aatm(ATM_PRESSURE_KPA, TEMPERATURE_C,
                                               RELATIVE_HUMIDITY_PCT, OCTAVE_FREQS))
    Aatm = Aatm_per_m * d3

    results = []
    for i, f in enumerate(OCTAVE_FREQS):
        results.append(check(f"Agr @ {f}Hz", Agr[i], expected_Agr[i]))
        results.append(check(f"Aatm @ {f}Hz", Aatm[i], expected_Aatm[i]))
    results.append(check("Adiv", Adiv_iso, expected_Adiv))

    if expected_L_total is not None:
        Lw = np.full(8, 93.0)
        L = Lw - Adiv_iso - Aatm - Agr
        LA_bands = L + A_WEIGHT_OCTAVE
        LA_total = 10 * np.log10(np.sum(10 ** (LA_bands / 10)))
        L_total = 10 * np.log10(np.sum(10 ** (L / 10)))
        results.append(check("L total (unweighted)", L_total, expected_L_total))
        results.append(check("LA total", LA_total, expected_LA_total))
    else:
        print("    (T08: Total L not checked - requires barrier diffraction, not implemented)")

    passed = all(results)
    print(f"  {'ALL PASS' if passed else 'SOME FAILED'}")
    return passed


# =============================================================================
# T06 - Ground with spatially varying heights and acoustic properties
# =============================================================================

def run_varying_terrain_case():
    label = "T06 (varying heights + varying ground)"
    print(f"\n=== {label} ===")
    S_xy = (10.0, 10.0)
    R_xy = (200.0, 50.0)
    S_zrel, R_zrel = 1.0, 4.0

    # Ground factor areas - Table 11 (A1=0.9, A2=0.5, A3=0.2)
    area_G = [0.9, 0.5, 0.2]
    area_bounds_x = [(0, 50), (50, 150), (150, 210)]
    polygons_values = []
    for (x1, x2), G in zip(area_bounds_x, area_G):
        poly = Polygon([(x1, 60), (x2, 60), (x2, -10), (x1, -10)])
        polygons_values.append((poly, G))

    bounds = (-5.0, -15.0, 215.0, 65.0)
    ground_raster = build_raster(polygons_values, bounds, resolution=0.5, nodata=area_G[0])

    # Elevation - Table 12's contour rectangles: two z=0 plateaus, one
    # z=10 plateau layered on top in its footprint.
    elev_polys = [
        (Polygon([(0, 60), (120, 60), (120, -10), (0, -10)]), 0.0),
        (Polygon([(120, 60), (210, 60), (210, -10), (120, -10)]), 0.0),
        (Polygon([(185, 55), (205, 55), (205, -5), (185, -5)]), 10.0),
    ]
    elev_raster = build_raster(elev_polys, bounds, resolution=0.5, nodata=0.0)

    dp = float(np.hypot(R_xy[0] - S_xy[0], R_xy[1] - S_xy[1]))
    dist = np.linspace(0.0, dp, 100)
    flow = sample_along_path(ground_raster, (*S_xy, 0), (*R_xy, 0), num_samples=100)
    ground_elev = sample_along_path(elev_raster, (*S_xy, 0), (*R_xy, 0), num_samples=2)
    S_zabs = ground_elev[0] + S_zrel
    R_zabs = ground_elev[-1] + R_zrel
    print(f"  [T06] elevation check: S_zabs={S_zabs:.2f} (published 1.00), "
          f"R_zabs={R_zabs:.2f} (published 14.00)")

    expected_dp_lengths = [40.88, 102.19, 51.10]
    report_boundary_check(dist, flow, expected_dp_lengths, label)

    Agr = ISO9613._calculate_ground_atten_single_receiver(
        src_hgt=S_zrel, rec_hgt=R_zrel, frequencies=OCTAVE_FREQS,
        octave_freqs=OCTAVE_FREQS, dist=dist, flow=flow)

    d3 = float(np.sqrt(dp**2 + (R_zabs - S_zabs)**2))
    fake_paths = SimpleNamespace(distances_3d=np.array([d3]))
    Adiv_app = UniversalAttenuation.calculate_divergence(fake_paths, n_frequencies=8)[0, 0]
    Adiv_iso = Adiv_app + LW_TO_100FT_OFFSET

    Aatm_per_m = np.array(AtmoAtten.Calc_Aatm(ATM_PRESSURE_KPA, TEMPERATURE_C,
                                               RELATIVE_HUMIDITY_PCT, OCTAVE_FREQS))
    Aatm = Aatm_per_m * d3

    expected_Agr = np.array([-3.68, 0.51, 6.31, 6.43, 0.43, -1.37, -1.37, -1.37])
    expected_Aatm = np.array([0.02, 0.06, 0.21, 0.54, 0.97, 1.75, 4.46, 14.91])
    expected_Adiv = 56.78

    results = []
    for i, f in enumerate(OCTAVE_FREQS):
        results.append(check(f"Agr @ {f}Hz", Agr[i], expected_Agr[i]))
        results.append(check(f"Aatm @ {f}Hz", Aatm[i], expected_Aatm[i]))
    results.append(check("Adiv", Adiv_iso, expected_Adiv))

    Lw = np.full(8, 93.0)
    L = Lw - Adiv_iso - Aatm - Agr
    LA_bands = L + A_WEIGHT_OCTAVE
    LA_total = 10 * np.log10(np.sum(10 ** (LA_bands / 10)))
    results.append(check("LA total", LA_total, 40.59))

    passed = all(results)
    print(f"  {'ALL PASS' if passed else 'SOME FAILED'}")
    return passed


# =============================================================================
# Main
# =============================================================================

if __name__ == "__main__":
    print("ISO/TR 17534-3 validation against ISO9613.py / UniversalAttenuation.py")
    print("=" * 78)
    print("T05, T07 skipped: alternative method (7.3.2) not implemented.")
    print("T08: only ground/atmo/divergence sub-terms checked (no barrier code yet).")

    all_passed = []

    # T01 - Reflecting ground (G=0)
    all_passed.append(run_flat_ground_case(
        "T01", G=0.0,
        expected_Agr=np.array([-3.68, -3.68, -3.68, -3.68, -3.68, -3.68, -3.68, -3.68]),
        expected_Aatm=np.array([0.02, 0.06, 0.21, 0.54, 0.97, 1.75, 4.45, 14.87]),
        expected_Adiv=56.76,
        expected_L_total=47.46, expected_LA_total=44.29))

    # T02 - Mixed ground (G=0.5)
    all_passed.append(run_flat_ground_case(
        "T02", G=0.5,
        expected_Agr=np.array([-3.68, 0.01, 3.01, 2.49, -0.85, -1.84, -1.84, -1.84]),
        expected_Aatm=np.array([0.02, 0.06, 0.21, 0.54, 0.97, 1.75, 4.45, 14.87]),
        expected_Adiv=56.76,
        expected_L_total=44.61, expected_LA_total=41.53))

    # T03 - Porous ground (G=1)
    all_passed.append(run_flat_ground_case(
        "T03", G=1.0,
        expected_Agr=np.array([-3.68, 3.69, 9.69, 8.66, 1.99, 0.00, 0.00, 0.00]),
        expected_Aatm=np.array([0.02, 0.06, 0.21, 0.54, 0.97, 1.75, 4.45, 14.87]),
        expected_Adiv=56.76,
        expected_L_total=42.80, expected_LA_total=39.14))

    # T04 - Flat ground, spatially varying G (Table 7: A1=0.2, A2=0.5, A3=0.9)
    all_passed.append(run_varying_ground_case(
        "T04", area_G=[0.2, 0.5, 0.9],
        expected_dp_lengths=[40.88, 102.19, 51.10],
        expected_Agr=np.array([-3.68, -0.06, 0.79, -0.35, -1.69, -2.09, -2.09, -2.09]),
        expected_Aatm=np.array([0.02, 0.06, 0.21, 0.54, 0.97, 1.75, 4.45, 14.87]),
        expected_Adiv=56.76,
        expected_L_total=45.25, expected_LA_total=42.23))

    # T06 - Varying heights + varying ground (Table 11: A1=0.9, A2=0.5, A3=0.2)
    all_passed.append(run_varying_terrain_case())

    # T08 - Long barrier case: reuses T06's ground ordering but T01's flat
    # coordinates (per its own input data section). Only ground/atmo/
    # divergence sub-terms are checked - Table 21's Agr/Aatm rows are
    # identical to T06's Table 15 (same area geometry), Adiv differs
    # slightly (flat d3=194.19 vs T06's terrain-adjusted d3=194.60).
    all_passed.append(run_varying_ground_case(
        "T08 (ground/atmo/div sub-terms only)", area_G=[0.9, 0.5, 0.2],
        expected_dp_lengths=[40.88, 102.19, 51.10],
        expected_Agr=np.array([-3.68, 0.51, 6.31, 6.43, 0.43, -1.37, -1.37, -1.37]),
        expected_Aatm=np.array([0.02, 0.06, 0.21, 0.54, 0.97, 1.75, 4.45, 14.87]),
        expected_Adiv=56.76))

    print("\n" + "=" * 78)
    print(f"SUMMARY: {sum(all_passed)}/{len(all_passed)} cases fully passed "
          f"(T08 partial-only; T05/T07 not applicable)")
