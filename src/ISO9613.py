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
from scipy.spatial.distance import euclidean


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
        parameters: Dict with calculation parameters (not currently used for ground)
    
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
            flow=paths.impedance_samples[i, :]
        )
    
    # Ground attenuation cannot be negative
    Agr = np.maximum(0, Agr)
    
    return Agr


def _calculate_ground_atten_single_receiver(src_hgt: float, rec_hgt: float,
                                            frequencies: np.ndarray,
                                            octave_freqs: np.ndarray,
                                            dist: np.ndarray,
                                            flow: np.ndarray) -> np.ndarray:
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

    Agr_octave = As + Ar + Am   # shape (8,)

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
        parameters: Dict with calculation parameters (not currently used for screening)
    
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
    
    # Initialize output array
    Ascreen = np.zeros((n_receivers, n_frequencies))
    
    # Loop through each receiver
    for i in range(n_receivers):
        Ascreen[i, :] = _calculate_screening_single_receiver(
            src_hgt=paths.source.height_m,
            rec_hgt=paths.receivers[i].z_agl,
            source_levels=source_levels,
            x_array=paths.distance_samples[i, :],
            y_array=paths.elevation_samples[i, :]
        )
    
    return Ascreen


def _calculate_screening_single_receiver(src_hgt: float, rec_hgt: float,
                                        source_levels: np.ndarray,
                                        x_array: np.ndarray,
                                        y_array: np.ndarray) -> np.ndarray:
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

    # Kmet — scalar (same geometry for all freqs)
    Kmet = np.exp(-(1.0 / 2000.0) * np.sqrt(dss * dsr * d / (2.0 * z)))

    # Barrier attenuation (Eq. 18)
    Dzlg = 3.0 + C2 * C3 * z * Kmet / lam

    # Apply single / multiple diffraction limits
    if e == 0.0:
        Dzlg = np.minimum(Dzlg, 100.0)       # 10^2, single edge → 20 dB cap
    else:
        Dzlg = np.minimum(Dzlg, 316.23)      # 10^2.5, multiple → 25 dB cap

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
    
    # Calculate barrier attenuation (handles "no barrier" case internally)
    Dz = _calculate_barrier_noLOS(screening_path_points, lambda_vals)
    
    return np.array(Dz)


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


def _calculate_barrier_noLOS(screening_path_points: np.ndarray, 
                             lambda_vals: np.ndarray) -> np.ndarray:
    """
    Calculate barrier attenuation when line of sight is broken.
    
    Implements ISO 9613-2 equations 18-22 for diffraction over barriers.
    If only 2 points (source and receiver), there's no intermediate barrier,
    so returns zero attenuation.
    
    Args:
        screening_path_points: Ordered points along screening path
        lambda_vals: Wavelengths for each frequency
    
    Returns:
        np.ndarray: Attenuation in dB for each frequency
    """
    # Safety check
    if len(screening_path_points) < 2:
        return np.zeros(len(lambda_vals))
    
    # If only 2 points (source and receiver), no intermediate barrier
    if len(screening_path_points) == 2:
        return np.zeros(len(lambda_vals))
    
    # Calculate distances
    d = euclidean(screening_path_points[0], screening_path_points[-1])
    dss = euclidean(screening_path_points[0], screening_path_points[1])
    dsr = euclidean(screening_path_points[-1], screening_path_points[-2])
    
    # Calculate path along barriers
    e = 0.0
    for i in range(1, len(screening_path_points) - 2):
        e += euclidean(screening_path_points[i], screening_path_points[i + 1])
    
    # Path length difference (Equation 22)
    z = (dss + dsr + e) - d
    
    # Safety check
    if abs(z) < 1e-6:
        return np.zeros(len(lambda_vals))
    
    # Calculate attenuation for each frequency
    Dz = []
    C2 = 20  # Including ground effects
    
    for wavelength in lambda_vals:
        # C3 factor (Equation 20)
        if e == 0:  # Single diffracting edge
            C3 = 1
        else:  # Multiple edges
            C3 = (1 + (5 * wavelength / e)**2) / ((1/3) + (5 * wavelength / e)**2)
        
        # Meteorological factor (Equation 21)
        Kmet = np.exp(-(1/2000) * np.sqrt(dss * dsr * d / (2 * z)))
        
        # Barrier attenuation (Equation 18)
        Dzlg = 3 + C2 * C3 * z * Kmet / wavelength
        
        # Apply limits
        if e == 0:  # Single diffraction - limit to 20 dB
            Dzlg = min(100, Dzlg)  # 10^2 = 100
        else:  # Multiple diffraction - limit to 25 dB
            Dzlg = min(316.23, Dzlg)  # 10^2.5 ≈ 316.23
        
        # Convert to dB
        if Dzlg <= 0:
            Dz.append(0)
        else:
            Dz.append(10 * np.log10(Dzlg))
    
    return np.array(Dz)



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
    
    PLACEHOLDER - Reserved for future implementation.
    
    Args:
        paths: PropagationPaths object with pre-computed data
        source_levels: Source spectrum [frequencies, levels]
        parameters: Dict with calculation parameters
    
    Returns:
        np.ndarray: Miscellaneous attenuation in dB, shape (n_receivers, n_frequencies)
    """
    n_receivers = paths.n_paths
    n_frequencies = len(source_levels[0, :])
    
    # Placeholder: no miscellaneous attenuation
    Amisc = np.zeros((n_receivers, n_frequencies))
    
    return Amisc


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