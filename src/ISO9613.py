"""
ISO9613.py

ISO 9613-2 (2024) acoustic propagation model.

This module calculates acoustic attenuation using the ISO 9613-2 standard.
It uses pre-computed propagation paths for efficiency.

Components calculated:
- Ground attenuation (terrain/impedance effects)
- Screening/diffraction attenuation (barriers)
- Miscellaneous attenuation (foliage, buildings, etc.)

Note: Divergence and atmospheric attenuation are calculated in UniversalAttenuation.py
      since they're model-independent.

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
from typing import List
from scipy.spatial import ConvexHull


# =============================================================================
# GROUND ATTENUATION (ISO 9613-2)
# =============================================================================

def calculate_ground_attenuation(paths, source_levels: np.ndarray,
                                 parameters: dict) -> np.ndarray:
    """
    Calculate ground attenuation for all receivers using ISO 9613-2.

    Uses pre-computed propagation paths to avoid repeated terrain sampling.
    Loops through receivers but vectorizes frequency calculations.

    Args:
        paths: PropagationPaths object with pre-computed data
        source_levels: Source spectrum [frequencies, levels] - shape (2, n_frequencies)
        parameters: Dict with calculation parameters. 'iso9613_version'
            ('1996' or '2024', default '1996') selects which edition's
            ground-effect formula to use - see iso9613-2_2024_update_spec.md.

    Returns:
        np.ndarray: Ground attenuation in dB, shape (n_receivers, n_frequencies)

    Note:
        This calculation cannot be fully vectorized due to path-dependent logic
        for determining source/middle/receiver regions. However, it's still fast
        because terrain/impedance data is pre-sampled.
    """
    n_receivers = paths.n_paths
    frequencies = source_levels[0, :]
    n_frequencies = len(frequencies)
    iso_version = parameters.get('iso9613_version', '1996')

    # Standard octave band frequencies
    octave_freqs = np.array([63, 125, 250, 500, 1000, 2000, 4000, 8000])

    # Initialize output array
    Agr = np.zeros((n_receivers, n_frequencies))

    # Loop through each receiver (cannot vectorize due to path-dependent logic)
    for i in range(n_receivers):
        Agr[i, :] = _calculate_ground_atten_single_receiver(
            src_hgt=paths.source.height_m,
            rec_hgt=paths.receivers[i].z_agl,
            frequencies=frequencies,
            octave_freqs=octave_freqs,
            dist=paths.distance_samples[i, :],
            flow=paths.impedance_samples[i, :],
            iso_version=iso_version
        )

    # 2024's smoothed formula (see below) is already bounded and shouldn't
    # need this, but the 1996 formula's raw sum can go negative - clamp
    # both the same way calculate_ground_attenuation always has.
    Agr = np.maximum(0, Agr)

    return Agr


def _calculate_ground_atten_single_receiver(src_hgt: float, rec_hgt: float,
                                            frequencies: np.ndarray,
                                            octave_freqs: np.ndarray,
                                            dist: np.ndarray,
                                            flow: np.ndarray,
                                            iso_version: str = '1996') -> np.ndarray:
    """
    Calculate ground attenuation for one receiver at all frequencies.

    Fully vectorized over all 8 octave bands at once, then interpolates
    to the requested 1/3-octave grid in a single np.interp call.

    Args:
        src_hgt: Source height in meters
        rec_hgt: Receiver height in meters AGL
        frequencies: Array of 1/3-octave frequencies to return
        octave_freqs: Standard 8 octave band frequencies (63–8000 Hz)
        dist: Distance samples along path (from PropagationPaths)
        flow: Impedance samples along path (from PropagationPaths)
        iso_version: '1996' (classic discontinuous-at-zero sum) or '2024'
            (smoothed K_geo-weighted formula) - see
            iso9613-2_2024_update_spec.md section 1. Both start from the
            same A'_gr = As+Ar+Am sum; 2024 reshapes it afterward.

    Returns:
        np.ndarray: Ground attenuation in dB for each requested frequency
    """
    dp = dist[-1]          # Total horizontal path length
    num_samples = len(dist)

    # ── Partition samples into source / middle / receiver regions ──────────
    # Vectorized mask operations replace the Python for-loop over samples.
    inner = slice(1, num_samples - 1)
    d_inner   = dist[inner]
    fl_inner  = flow[inner]

    src_mask = d_inner <= src_hgt * 30
    rec_mask = d_inner >  dp - rec_hgt * 30

    Gs = np.mean(np.concatenate(([flow[0]],  fl_inner[src_mask])))
    Gr = np.mean(np.concatenate(([flow[-1]], fl_inner[rec_mask])))

    mid_mask   = ~src_mask & ~rec_mask
    has_middle = bool(np.any(mid_mask))
    Gm         = float(np.mean(fl_inner[mid_mask])) if has_middle else 0.0

    # ── Middle factor q ────────────────────────────────────────────────────
    if 30 * (rec_hgt + src_hgt) + dp / num_samples <= dp:
        q = 1.0 - 30.0 * (src_hgt + rec_hgt) / dp
    else:
        q = 0.0

    # ── Attenuation at all 8 octave bands simultaneously ──────────────────
    # Pre-compute the four height-dependent terms once each.
    a_s = _aPrime(src_hgt, dp)
    b_s = _bPrime(src_hgt, dp)
    c_s = _cPrime(src_hgt, dp)
    d_s = _dPrime(src_hgt, dp)

    a_r = _aPrime(rec_hgt, dp)
    b_r = _bPrime(rec_hgt, dp)
    c_r = _cPrime(rec_hgt, dp)
    d_r = _dPrime(rec_hgt, dp)

    # Source terms  (idx 0-7 matching octave_freqs 63–8000 Hz)
    As = np.array([
        -1.5,
        -1.5 + Gs * a_s,
        -1.5 + Gs * b_s,
        -1.5 + Gs * c_s,
        -1.5 + Gs * d_s,
        -1.5 * (1 - Gs),
        -1.5 * (1 - Gs),
        -1.5 * (1 - Gs),
    ])

    # Receiver terms
    Ar = np.array([
        -1.5,
        -1.5 + Gr * a_r,
        -1.5 + Gr * b_r,
        -1.5 + Gr * c_r,
        -1.5 + Gr * d_r,
        -1.5 * (1 - Gr),
        -1.5 * (1 - Gr),
        -1.5 * (1 - Gr),
    ])

    # Middle terms
    if has_middle:
        Am = np.array([
            -3.0 * q,
            -3.0 * q * (1 - Gm),
            -3.0 * q * (1 - Gm),
            -3.0 * q * (1 - Gm),
            -3.0 * q * (1 - Gm),
            -3.0 * q * (1 - Gm),
            -3.0 * q * (1 - Gm),
            -3.0 * q * (1 - Gm),
        ])
    else:
        Am = np.zeros(8)

    Agr_prime_octave = As + Ar + Am   # shape (8,) - A'_gr in 2024's notation

    if iso_version == '2024':
        # ISO 9613-2:2024 section 1: replaces the raw linear sum with a
        # smoothed, geometry-aware reshaping that removes the 1996 formula's
        # discontinuous derivative where A'_gr crosses zero.
        K_geo = (dp**2 + (src_hgt - rec_hgt)**2) / (dp**2 + (src_hgt + rec_hgt)**2)
        A_prime_clipped = np.maximum(Agr_prime_octave, -60.0)  # guard against overflow below
        Agr_octave = -10.0 * np.log10(1.0 + (10.0 ** (-A_prime_clipped / 10.0) - 1.0) * K_geo)
    else:
        Agr_octave = Agr_prime_octave

    # ── Interpolate to 1/3-octave grid in one call ─────────────────────────
    # np.interp requires monotonically increasing xp; log-space gives that.
    result = np.interp(
        np.log10(frequencies),
        np.log10(octave_freqs),
        Agr_octave
    )

    return result




# _determine_needed_bands, _calculate_source/receiver/middle_term, and
# _interpolate_frequency have been removed.  The rewritten
# _calculate_ground_atten_single_receiver computes all 8 octave bands at
# once and uses np.interp for log-space interpolation in one call.


def _aPrime(h: float, dp: float) -> float:
    """Calculate a' parameter for ISO 9613-2 ground effect."""
    return (1.5 + 3.0 * np.exp(-0.12 * (h - 5)**2) * (1 - np.exp(-dp / 50)) +
            5.7 * np.exp(-0.09 * h**2) * (1 - np.exp(-0.0000028 * dp**2)))


def _bPrime(h: float, dp: float) -> float:
    """Calculate b' parameter for ISO 9613-2 ground effect."""
    return 1.5 + 8.6 * np.exp(-0.09 * h**2) * (1 - np.exp(-dp / 50))


def _cPrime(h: float, dp: float) -> float:
    """Calculate c' parameter for ISO 9613-2 ground effect."""
    return 1.5 + 14 * np.exp(-0.46 * h**2) * (1 - np.exp(-dp / 50))


def _dPrime(h: float, dp: float) -> float:
    """Calculate d' parameter for ISO 9613-2 ground effect."""
    return 1.5 + 5.0 * np.exp(-0.9 * h**2) * (1 - np.exp(-dp / 50))






# =============================================================================
# SCREENING/DIFFRACTION ATTENUATION (ISO 9613-2)
# =============================================================================

def calculate_screening(paths, source_levels: np.ndarray, 
                       parameters: dict) -> np.ndarray:
    """
    Calculate screening/diffraction attenuation for all receivers using ISO 9613-2.
    
    Uses pre-computed propagation paths to avoid repeated terrain sampling.
    Loops through receivers (convex hull is geometry-dependent).
    
    Args:
        paths: PropagationPaths object with pre-computed elevation data
        source_levels: Source spectrum [frequencies, levels] - shape (2, n_frequencies)
        parameters: Dict with calculation parameters. 'iso9613_version'
            ('1996' or '2024', default '1996') selects which edition's
            D_z/K_met formulas to use - see iso9613-2_2024_update_spec.md.

    Returns:
        np.ndarray: Screening attenuation in dB, shape (n_receivers, n_frequencies)

    Note:
        This calculation cannot be fully vectorized due to path-dependent
        convex hull calculations. However, it's fast because elevation data
        is pre-sampled and frequency calculations are vectorized.
    """
    n_receivers = paths.n_paths
    frequencies = source_levels[0, :]
    n_frequencies = len(frequencies)
    iso_version = parameters.get('iso9613_version', '1996')

    # Initialize output array
    Ascreen = np.zeros((n_receivers, n_frequencies))

    # Loop through each receiver
    for i in range(n_receivers):
        Ascreen[i, :] = _calculate_screening_single_receiver(
            src_hgt=paths.source.height_m,
            rec_hgt=paths.receivers[i].z_agl,
            source_levels=source_levels,
            x_array=paths.distance_samples[i, :],
            y_array=paths.elevation_samples[i, :],
            iso_version=iso_version
        )

    return Ascreen


def _calculate_screening_single_receiver(src_hgt: float, rec_hgt: float,
                                        source_levels: np.ndarray,
                                        x_array: np.ndarray,
                                        y_array: np.ndarray,
                                        iso_version: str = '1996') -> np.ndarray:
    """
    Calculate screening attenuation for one receiver at all frequencies.

    Key optimisation: geometry (ConvexHull, path distances d/dss/dsr/e) is
    computed ONCE, then C3 and Kmet are evaluated as vectorized array ops
    across all active frequencies.  The per-frequency Python loop is gone.

    Args:
        src_hgt:      Source height AGL in metres
        rec_hgt:      Receiver height AGL in metres
        source_levels: shape (2, n_freq) — row 0 = frequencies, row 1 = levels
        x_array:      Distance samples along path
        y_array:      Elevation samples along path (MSL)
        iso_version:  '1996' (Dz = 10*lg(3 + ...), floors at 10*lg(3) as
            z->0) or '2024' (Dz = 10*lg(1 + ...) with a z_min threshold
            below which Dz is exactly 0, and K_met generalized to use
            (z - z_min) instead of raw z) - see
            iso9613-2_2024_update_spec.md sections 2-3.

    Returns:
        np.ndarray: Screening attenuation in dB, shape (n_frequencies,)
    """
    frequencies = source_levels[0, :]
    levels      = source_levels[1, :]
    active_mask = levels > -900

    # Modify profile to include source / receiver heights
    y_mod = y_array.copy()
    y_mod[0]  += src_hgt
    y_mod[-1] += rec_hgt
    pts = np.column_stack((x_array, y_mod))

    # Fast LOS check — if clear, skip all geometry work
    if not _is_los_broken(pts):
        return np.zeros(len(frequencies))

    # ── Compute screening path ONCE (geometry is wavelength-independent) ──
    # Use wavelength=0 so no points are filtered by the clearance threshold;
    # the upper convex hull of the terrain profile is the same for all freqs.
    screening_pts = _calculate_screening_path(pts, wavelength=0.0)

    if len(screening_pts) < 3:
        # No intermediate barrier vertex found despite broken LOS —
        # return zero (conservative / safe fallback).
        return np.zeros(len(frequencies))

    # ── Path distances — computed once ────────────────────────────────────
    def _dist2(a, b):
        return np.sqrt((a[0] - b[0])**2 + (a[1] - b[1])**2)

    d   = _dist2(screening_pts[0],  screening_pts[-1])
    dss = _dist2(screening_pts[0],  screening_pts[1])
    dsr = _dist2(screening_pts[-1], screening_pts[-2])

    e = 0.0
    for k in range(1, len(screening_pts) - 2):
        e += _dist2(screening_pts[k], screening_pts[k + 1])

    z = (dss + dsr + e) - d

    if abs(z) < 1e-6:
        return np.zeros(len(frequencies))

    # ── Vectorized attenuation over all active frequencies ─────────────────
    C2  = 20.0
    lam = 340.0 / frequencies          # shape (n_freq,)

    # C3 — vectorized
    if e == 0.0:
        C3 = np.ones(len(frequencies))
    else:
        ratio = 5.0 * lam / e
        C3 = (1.0 + ratio**2) / (1.0/3.0 + ratio**2)

    cap_db = 20.0 if e == 0.0 else 25.0  # single vs multiple diffraction limit

    if iso_version == '2024':
        # z_min (frequency-dependent via lambda) - below this, the barrier
        # is effectively ineffective and Dz is exactly 0, not floored at
        # 10*lg(3) the way the 1996 formula does.
        z_min = -2.0 * lam / (C2 * C3)                    # shape (n_freq,)
        active = z > z_min

        # K_met generalized: uses (z - z_min) instead of raw z, and is
        # edge-count-agnostic via max/min(dss, dsr) + e. Only evaluated
        # where active (z > z_min) - elsewhere Dz is forced to 0 below
        # regardless of K_met's value, so a 1.0 placeholder is harmless.
        denom = np.where(active, 2.0 * (z - z_min), 1.0)
        Kmet_2024 = np.where(
            active,
            np.exp(-(1.0 / 2000.0) * np.sqrt(
                np.maximum((max(dss, dsr) + e) * min(dss, dsr) * d / denom, 0.0))),
            1.0
        )

        arg = 1.0 + (2.0 + (C2 / lam) * C3 * z) * Kmet_2024
        Dz = 10.0 * np.log10(np.maximum(arg, 1e-30))
        Dz = np.minimum(Dz, cap_db)
        Dz = np.where(active, Dz, 0.0)
    else:
        # Kmet — scalar (same geometry for all freqs; 1996 has no
        # wavelength dependence in K_met)
        Kmet = np.exp(-(1.0 / 2000.0) * np.sqrt(dss * dsr * d / (2.0 * z)))

        # Barrier attenuation (Eq. 18)
        Dzlg = 3.0 + C2 * C3 * z * Kmet / lam
        Dzlg = np.minimum(Dzlg, 10.0 ** (cap_db / 10.0))
        Dz = np.where(Dzlg > 0, 10.0 * np.log10(np.maximum(Dzlg, 1e-30)), 0.0)

    # Zero out inactive frequency bands
    Dz[~active_mask] = 0.0

    return Dz


def _is_los_broken(points_array: np.ndarray) -> bool:
    """
    Check if the line of sight is broken between source and receiver.
    
    Returns True if any terrain point is above the direct S->R line.
    This is a preliminary check - we don't apply wavelength filtering here,
    just check if there's ANY obstruction at all.
    
    Args:
        points_array: Array of [x, y] coordinates with source/receiver heights already applied
    
    Returns:
        bool: True if LOS is broken, False if clear
    """
    if len(points_array) < 3:
        return False  # Need at least one intermediate point
    
    S = points_array[0]
    R = points_array[-1]
    
    # Calculate LOS line equation: y = m*x + b
    dx = R[0] - S[0]
    
    if abs(dx) < 1e-9:
        # Vertical line - shouldn't happen in practice
        return False
    
    m = (R[1] - S[1]) / dx
    b = S[1] - m * S[0]
    
    # Check each intermediate point
    for i in range(1, len(points_array) - 1):
        Pi = points_array[i]
        x_i = Pi[0]
        y_i = Pi[1]
        
        # Calculate LOS height at this x position
        y_los = m * x_i + b
        
        # If terrain is above LOS (with small tolerance), the line is broken
        if y_i > y_los + 1e-9:
            return True

    return False


def _calculate_screening_path(points_array: np.ndarray, wavelength: float) -> np.ndarray:
    """
    Calculate the screening path using upper convex hull.
    
    Args:
        points_array: Array of [x, y] coordinates
        wavelength: Minimum clearance threshold (typically 0)
    
    Returns:
        np.ndarray: Ordered points along screening path
    """
    if len(points_array) < 2:
        return points_array
    
    P1 = points_array[0]
    PN = points_array[-1]
    
    # Filter points by minimum clearance
    vec_P1_PN = PN - P1
    len_P1_PN = np.linalg.norm(vec_P1_PN)
    
    if len_P1_PN == 0:
        return np.array([P1, PN])
    
    # Start with endpoints
    filtered_points = [P1, PN]
    
    # Filter intermediate points
    for i in range(1, len(points_array) - 1):
        P_i = points_array[i]
        vec_P1_Pi = P_i - P1
        
        # Check if point is above the line
        cross_product = vec_P1_PN[0] * vec_P1_Pi[1] - vec_P1_PN[1] * vec_P1_Pi[0]
        
        if cross_product >= 1e-9:
            # Calculate perpendicular distance
            cross_mag = np.abs(cross_product)
            distance_to_line = cross_mag / len_P1_PN
            
            if distance_to_line >= wavelength:
                filtered_points.append(P_i)
    
    filtered_points = np.array(filtered_points)
    
    if len(filtered_points) <= 2:
        return np.array([P1, PN])
    
    # Compute convex hull
    try:
        hull = ConvexHull(filtered_points)
    except Exception:
        return np.array([P1, PN])
    
    # Extract upper hull vertices
    upper_indices = []
    
    for i in hull.vertices:
        P_i = filtered_points[i]
        vec_P1_Pi = P_i - P1
        cross_product = vec_P1_PN[0] * vec_P1_Pi[1] - vec_P1_PN[1] * vec_P1_Pi[0]
        
        if cross_product >= -1e-9:  # On or above the line
            upper_indices.append(i)
    
    if not upper_indices:
        return np.array([P1, PN])
    
    # Sort by x-coordinate
    upper_points = filtered_points[upper_indices]
    sorted_indices = np.argsort(upper_points[:, 0])
    ordered_path = upper_points[sorted_indices]
    
    return ordered_path


# _calculate_barrier_attenuation_single_frequency removed.
# Barrier attenuation is now computed for all frequencies simultaneously
# inside _calculate_screening_single_receiver.


# =============================================================================
# MISCELLANEOUS ATTENUATION (ISO 9613-2)
# =============================================================================

def calculate_miscellaneous(paths, source_levels: np.ndarray,
                           parameters: dict) -> np.ndarray:
    """
    Calculate miscellaneous attenuation (foliage, buildings, etc.).

    Implements both ISO 9613-2 foliage methods, using the foliage path
    length d_f = d1+d2 that PropagationPaths.precompute_foliage() computes
    via the 15-degree-line construction - see
    foliage_attenuation_design_spec.md:
    - A.2.2 (simplified, Table A.1 lookup) - the default.
    - A.2.3 (detailed, Table A.6 Light/Normal/Dense forest-density presets)
      - an optional add-on, selected via 'foliage_method' = 'detailed'.
      Not a stack-on-top-of-A.2.2 addition (that would double-count the
      same physical effect) - it's an alternative calculation for the same
      term, mutually exclusive with A.2.2.

    Buildings/industrial-site attenuation (Annex A.3/A.4) remain
    unimplemented placeholders (always zero).

    Args:
        paths: PropagationPaths object with pre-computed data. Needs
            paths.foliage_path_length_m (i.e. precompute_all() was called
            with include_foliage=True) for foliage attenuation to be
            non-zero; falls back to zero with a note if it wasn't computed.
            A.2.3 additionally needs paths.foliage_avg_tcc_pct (populated
            by the same precompute_foliage() call).
        source_levels: Source spectrum [frequencies, levels]
        parameters: Dict with calculation parameters.
            'foliage_enabled' (bool, default False) gates whether foliage
                attenuation is applied at all.
            'foliage_method' ('simplified' or 'detailed', default
                'simplified') picks A.2.2 vs A.2.3. Intended to only be
                offered as 'detailed' under the 2024 edition in the GUI
                (A.2.3 is a 2024-only addition to the standard) - not
                enforced here since edition selection is separate GUI work.
            'foliage_normal_threshold_pct' / 'foliage_dense_threshold_pct'
                (default 80.0 / 90.0) - average-TCC%-over-qualifying-steps
                cutoffs picking Light vs Normal vs Dense (Table A.6), only
                used when foliage_method='detailed'. Arbitrary starting
                defaults, not derived from the standard (which doesn't
                define %-canopy-cover cutoffs for its classes at all) -
                meaningful only above 'foliage_threshold_pct' (the "is this
                forest at all" presence threshold), since a path's average
                can never be below that. Intended to be user-adjustable in
                the GUI, same as foliage_threshold_pct already is.

    Returns:
        np.ndarray: Miscellaneous attenuation in dB, shape (n_receivers, n_frequencies)
    """
    n_receivers = paths.n_paths
    frequencies = source_levels[0, :]
    n_frequencies = len(frequencies)

    Amisc = np.zeros((n_receivers, n_frequencies))

    if not parameters.get('foliage_enabled', False):
        return Amisc

    d_f = getattr(paths, 'foliage_path_length_m', None)
    if d_f is None:
        print("  NOTE: Foliage model is enabled in the GUI, but "
              "PropagationPaths.precompute_all() wasn't called with "
              "include_foliage=True - calculate_miscellaneous() is "
              "returning zero foliage attenuation.")
        return Amisc

    foliage_method = parameters.get('foliage_method', 'simplified')

    if foliage_method == 'detailed':
        avg_tcc_pct = getattr(paths, 'foliage_avg_tcc_pct', None)
        if avg_tcc_pct is None:
            print("  NOTE: foliage_method='detailed' but "
                  "paths.foliage_avg_tcc_pct wasn't computed - falling "
                  "back to zero foliage attenuation.")
            return Amisc
        Amisc += _calculate_foliage_attenuation_detailed(
            d_f, avg_tcc_pct, frequencies,
            normal_threshold_pct=parameters.get('foliage_normal_threshold_pct', 80.0),
            dense_threshold_pct=parameters.get('foliage_dense_threshold_pct', 90.0)
        )
    else:
        Amisc += _calculate_foliage_attenuation(d_f, frequencies)

    return Amisc


# Table A.1 (ISO 9613-2:2024 Annex A.2.2 - unchanged from the 1996 edition):
# attenuation of an octave band of noise due to propagation a distance d_f
# through dense foliage.
_FOLIAGE_OCTAVE_FREQS = np.array([63, 125, 250, 500, 1000, 2000, 4000, 8000])
_FOLIAGE_TABLE_A1_DB_10_20M = np.array([0, 0, 1, 1, 1, 1, 2, 3], dtype=np.float64)
_FOLIAGE_TABLE_A1_DB_PER_M_20_200M = np.array(
    [0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.09, 0.12]
)


def _calculate_foliage_attenuation(d_f: np.ndarray, frequencies: np.ndarray) -> np.ndarray:
    """
    Table A.1 lookup: 0 dB below 10m, fixed per-band dB values for
    10m <= d_f < 20m, per-band dB/m rates for 20m <= d_f <= 200m (capped at
    the 200m rate beyond that - "for path lengths greater than 200m... the
    attenuation for 200m should be used"). Vectorized over receivers, then
    interpolated from the 8 octave bands onto the requested frequency grid
    the same way calculate_ground_attenuation does.

    Args:
        d_f: (n_receivers,) foliage path length in metres
        frequencies: (n_frequencies,) requested output frequencies

    Returns:
        np.ndarray (n_receivers, n_frequencies)
    """
    n_receivers = len(d_f)
    d_f_capped = np.minimum(d_f, 200.0)

    Afol_octave = np.zeros((n_receivers, 8))

    in_short_band = (d_f_capped >= 10.0) & (d_f_capped < 20.0)
    Afol_octave[in_short_band, :] = _FOLIAGE_TABLE_A1_DB_10_20M

    in_long_band = d_f_capped >= 20.0
    Afol_octave[in_long_band, :] = (
        d_f_capped[in_long_band, np.newaxis] * _FOLIAGE_TABLE_A1_DB_PER_M_20_200M[np.newaxis, :]
    )
    # d_f < 10m stays zero, per Table A.1's own stated range.

    Afol = np.empty((n_receivers, len(frequencies)))
    log_freqs = np.log10(frequencies)
    log_octave_freqs = np.log10(_FOLIAGE_OCTAVE_FREQS)
    for i in range(n_receivers):
        Afol[i, :] = np.interp(log_freqs, log_octave_freqs, Afol_octave[i, :])

    return Afol


# ── A.2.3 (2024 only): detailed method using Table A.6's forest-density
# presets and Formula A.3's regression - see foliage_attenuation_design_spec.md §6/§7.

# Table A.4 - weighting factors for forest stands, dB/km per octave band.
_FOREST_G0 = np.array([-9.32, -17.70, -17.16, -8.34, -3.31, 3.27, 8.05, 12.84])
_FOREST_GD = np.array([0.08, 0.15, -0.02, -0.12, -0.19, -0.32, -0.38, -0.44])
_FOREST_GG = np.array([0.23, 0.61, 0.85, 0.80, 0.74, 0.70, 0.64, 0.58])
_FOREST_GV = np.array([0.03, 0.05, 0.08, 0.07, 0.07, 0.07, 0.07, 0.08])
_FOREST_GS = np.array([-0.87, -1.63, -0.63, 1.35, 2.99, 4.62, 4.65, 4.68])
_FOREST_GZ = np.array([-2.97, -5.42, -5.38, -2.53, -0.52, 2.74, 7.47, 12.21])

# Table A.6 - Classes of forest densities: D (stem diameter, cm), G (basal
# area, m2/1e4m2), V (standing stock, m3/1e4m2), S (horizontal structuring
# class), Z (low-height foliage class). Index order (0/1/2) matches the
# density_class indices used in _calculate_foliage_attenuation_detailed.
_FOREST_CLASS_PARAMS = (
    dict(D=10, G=15, V=100, S=0, Z=0),   # 0 = Light forest
    dict(D=25, G=32, V=250, S=1, Z=1),   # 1 = Normal forest
    dict(D=40, G=50, V=400, S=2, Z=2),   # 2 = Dense forest
)


def _forest_class_k_lin() -> np.ndarray:
    """
    Formula A.3 for each of Table A.6's three preset classes: K_lin (dB/km)
    per octave band, clamped >= 0 ("Values less than 0 resulting from the
    regression calculation... are set to 0" per the standard's own Note 2).
    Computed once at import time - the three classes' parameters are fixed.

    Returns:
        np.ndarray (3, 8) - rows are [Light, Normal, Dense], columns are
        the 8 octave bands (63-8000 Hz).
    """
    k_lin = np.zeros((3, 8))
    for i, p in enumerate(_FOREST_CLASS_PARAMS):
        k = (_FOREST_G0 + _FOREST_GD * p['D'] + _FOREST_GG * p['G']
             + _FOREST_GV * p['V'] + _FOREST_GS * p['S'] + _FOREST_GZ * p['Z'])
        k_lin[i, :] = np.maximum(k, 0.0)
    return k_lin


_FOREST_K_LIN = _forest_class_k_lin()


def _calculate_foliage_attenuation_detailed(d_f: np.ndarray, avg_tcc_pct: np.ndarray,
                                            frequencies: np.ndarray,
                                            normal_threshold_pct: float,
                                            dense_threshold_pct: float) -> np.ndarray:
    """
    ISO 9613-2:2024 Annex A.2.3 (detailed method), using Table A.6's three
    preset forest-density classes rather than real measured stand-inventory
    data (which NLCD/TCC/GLAD can't provide - see design doc §6). Each
    receiver is classified Light/Normal/Dense from the average TCC% over
    its own qualifying (in-canopy) steps - PropagationPaths.precompute_foliage()
    computes this alongside d_f itself. A_fol = K_lin(class) x d_f/1000,
    the same distance-scaling pattern A.2.2 uses (Formula A.3 gives a
    dB/km rate, not an absolute dB value).

    Args:
        d_f: (n_receivers,) foliage path length in metres
        avg_tcc_pct: (n_receivers,) mean TCC% over qualifying steps only
        frequencies: (n_frequencies,) requested output frequencies
        normal_threshold_pct: avg_tcc_pct at/above this -> Normal (else Light)
        dense_threshold_pct: avg_tcc_pct at/above this -> Dense (overrides Normal)

    Returns:
        np.ndarray (n_receivers, n_frequencies)
    """
    n_receivers = len(d_f)

    density_class = np.zeros(n_receivers, dtype=int)  # default: Light
    density_class[avg_tcc_pct >= normal_threshold_pct] = 1  # Normal
    density_class[avg_tcc_pct >= dense_threshold_pct] = 2   # Dense

    k_lin_per_receiver = _FOREST_K_LIN[density_class, :]  # (n_receivers, 8)
    Afol_octave = k_lin_per_receiver * (d_f[:, np.newaxis] / 1000.0)

    Afol = np.empty((n_receivers, len(frequencies)))
    log_freqs = np.log10(frequencies)
    log_octave_freqs = np.log10(_FOLIAGE_OCTAVE_FREQS)
    for i in range(n_receivers):
        Afol[i, :] = np.interp(log_freqs, log_octave_freqs, Afol_octave[i, :])

    return Afol


# =============================================================================
# TESTING CODE
# =============================================================================

if __name__ == "__main__":
    print("ISO9613 module loaded successfully!")
    print("\nThis module provides ISO 9613-2 acoustic propagation calculations:")
    print("  - calculate_ground_attenuation(): Ground effect")
    print("  - calculate_screening(): Diffraction over barriers")
    print("  - calculate_miscellaneous(): Foliage, buildings, etc.")
    print("\nUse with PropagationPaths and UniversalAttenuation for complete model.")