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
    
    # Get active band information from paths
    active_indices = paths.active_band_indices
    active_frequencies = paths.active_frequencies
    
    print(f"    Ground attenuation: processing {len(active_indices)} of {n_frequencies} frequency bands")
    
    # Initialize output array
    Agr = np.zeros((n_receivers, n_frequencies))
    
    # Loop through each receiver (cannot vectorize due to path-dependent logic)
    for i in range(n_receivers):
        # Only calculate active frequency bands for efficiency
        Agr[i, active_indices] = _calculate_ground_atten_single_receiver(
            src_hgt=paths.source.height_m,
            rec_hgt=paths.receivers[i].z_agl,
            frequencies=active_frequencies,  # Only active frequencies
            octave_freqs=octave_freqs,
            dist=paths.distance_samples[i, :],
            flow=paths.impedance_samples[i, :]
        )
        # Inactive bands remain 0.0
    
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
    
    This is the core ISO 9613-2 ground effect calculation, optimized to:
    - Process all frequencies at once (vectorized)
    - Avoid eval() calls (pre-computed formulas)
    - Use pre-sampled terrain data
    
    Args:
        src_hgt: Source height in meters
        rec_hgt: Receiver height in meters AGL
        frequencies: Array of frequencies to calculate
        octave_freqs: Standard octave band frequencies
        dist: Distance samples along path (from PropagationPaths)
        flow: Impedance samples along path (from PropagationPaths)
    
    Returns:
        np.ndarray: Ground attenuation in dB for each frequency
    """
    dp = dist[-1]  # Total horizontal distance
    num_samples = len(dist)
    
    # Determine which octave bands we need
    needed_bands = _determine_needed_bands(frequencies, octave_freqs)
    
    # ===== CALCULATE GROUND FACTORS (Gs, Gr, Gm) =====
    Gs_list = [flow[0]]  # Source side always includes first sample
    Gr_list = [flow[-1]]  # Receiver side always includes last sample
    Gm_list = []
    
    # Partition samples into source/middle/receiver regions
    for j in range(1, num_samples - 1):
        if dist[j] <= src_hgt * 30:
            # Source region: within 30*h_source
            Gs_list.append(flow[j])
        elif dist[j] > dp - rec_hgt * 30:
            # Receiver region: within 30*h_receiver from end
            Gr_list.append(flow[j])
        else:
            # Middle region
            Gm_list.append(flow[j])
    
    # Average ground factors
    Gs = np.mean(Gs_list) if Gs_list else 0.0
    Gr = np.mean(Gr_list) if Gr_list else 0.0
    Gm = np.mean(Gm_list) if Gm_list else 0.0
    
    # ===== CALCULATE MIDDLE FACTOR (q) =====
    if 30 * (rec_hgt + src_hgt) + dp / num_samples <= dp:
        # Source and receiver regions don't overlap
        q = 1 - 30 * (src_hgt + rec_hgt) / dp
    else:
        q = 0.0
    
    # ===== CALCULATE ATTENUATION FOR OCTAVE BANDS =====
    Agr_dict = {}
    
    for band in needed_bands:
        idx = np.where(octave_freqs == band)[0][0]
        
        # Source attenuation component
        As = _calculate_source_term(idx, Gs, src_hgt, dp)
        
        # Receiver attenuation component
        Ar = _calculate_receiver_term(idx, Gr, rec_hgt, dp)
        
        # Middle attenuation component
        Am = _calculate_middle_term(idx, Gm, q, has_middle=(len(Gm_list) != 0))
        
        # Combined ground attenuation
        AgrPrime = As + Ar + Am
        Agr_dict[band] = AgrPrime
    
    # ===== INTERPOLATE FOR REQUESTED FREQUENCIES =====
    result = np.zeros(len(frequencies))
    
    for i, f in enumerate(frequencies):
        if f in octave_freqs:
            # Direct lookup
            result[i] = Agr_dict[f]
        else:
            # Logarithmic interpolation between bracketing bands
            result[i] = _interpolate_frequency(f, octave_freqs, Agr_dict)
    
    return result


def _determine_needed_bands(frequencies: np.ndarray, octave_freqs: np.ndarray) -> List[float]:
    """
    Determine which octave bands need to be calculated.
    
    For exact matches, only that band is needed.
    For interpolation, both bracketing bands are needed.
    """
    needed_bands = set()
    
    for f in frequencies:
        if f in octave_freqs:
            needed_bands.add(f)
        else:
            # Find bracketing bands for interpolation
            for j in range(len(octave_freqs) - 1):
                if octave_freqs[j] < f < octave_freqs[j + 1]:
                    needed_bands.add(octave_freqs[j])
                    needed_bands.add(octave_freqs[j + 1])
                    break
    
    return sorted(list(needed_bands))


def _calculate_source_term(idx: int, Gs: float, h: float, dp: float) -> float:
    """
    Calculate source-side attenuation component.
    
    Pre-computed formulas for each octave band (eliminates eval() calls).
    """
    if idx == 0:  # 63 Hz
        return -1.5
    elif idx == 1:  # 125 Hz
        return -1.5 + Gs * _aPrime(h, dp)
    elif idx == 2:  # 250 Hz
        return -1.5 + Gs * _bPrime(h, dp)
    elif idx == 3:  # 500 Hz
        return -1.5 + Gs * _cPrime(h, dp)
    elif idx == 4:  # 1000 Hz
        return -1.5 + Gs * _dPrime(h, dp)
    else:  # 2000, 4000, 8000 Hz
        return -1.5 * (1 - Gs)


def _calculate_receiver_term(idx: int, Gr: float, h: float, dp: float) -> float:
    """
    Calculate receiver-side attenuation component.
    
    Pre-computed formulas for each octave band (eliminates eval() calls).
    """
    if idx == 0:  # 63 Hz
        return -1.5
    elif idx == 1:  # 125 Hz
        return -1.5 + Gr * _aPrime(h, dp)
    elif idx == 2:  # 250 Hz
        return -1.5 + Gr * _bPrime(h, dp)
    elif idx == 3:  # 500 Hz
        return -1.5 + Gr * _cPrime(h, dp)
    elif idx == 4:  # 1000 Hz
        return -1.5 + Gr * _dPrime(h, dp)
    else:  # 2000, 4000, 8000 Hz
        return -1.5 * (1 - Gr)


def _calculate_middle_term(idx: int, Gm: float, q: float, has_middle: bool) -> float:
    """
    Calculate middle-path attenuation component.
    
    Pre-computed formulas for each octave band (eliminates eval() calls).
    """
    if not has_middle:
        return 0.0
    
    if idx == 0:  # 63 Hz
        return -3 * q
    else:  # All other frequencies
        return -3 * q * (1 - Gm)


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


def _interpolate_frequency(f: float, octave_freqs: np.ndarray, 
                          Agr_dict: dict) -> float:
    """
    Logarithmically interpolate attenuation between octave bands.
    
    Args:
        f: Frequency to interpolate
        octave_freqs: Standard octave band frequencies
        Agr_dict: Calculated attenuations at octave bands
    
    Returns:
        Interpolated attenuation at frequency f
    """
    # Find bracketing frequencies
    for i in range(len(octave_freqs) - 1):
        if octave_freqs[i] < f < octave_freqs[i + 1]:
            f_low = octave_freqs[i]
            f_high = octave_freqs[i + 1]
            
            # Logarithmic interpolation
            log_f = np.log10(f)
            log_f_low = np.log10(f_low)
            log_f_high = np.log10(f_high)
            
            return np.interp(
                log_f,
                [log_f_low, log_f_high],
                [Agr_dict[f_low], Agr_dict[f_high]]
            )
    
    # Frequency outside octave band range - shouldn't happen
    return 0.0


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
    
    # Get active band information from paths
    active_indices = paths.active_band_indices
    active_frequencies = paths.active_frequencies
    
    print(f"    Screening: processing {len(active_indices)} of {n_frequencies} frequency bands")

    # Initialize output array
    Ascreen = np.zeros((n_receivers, n_frequencies))
    
    # Loop through each receiver
    for i in range(n_receivers):
        # Only calculate active frequency bands for efficiency
        Ascreen[i, active_indices] = _calculate_screening_single_receiver(
            src_hgt=paths.source.height_m,
            rec_hgt=paths.receivers[i].z_agl,
            frequencies=active_frequencies,  # Only active frequencies
            x_array=paths.distance_samples[i, :],
            y_array=paths.elevation_samples[i, :]
        )
        # Inactive bands remain 0.0
    
    return Ascreen


def _calculate_screening_single_receiver(src_hgt: float, rec_hgt: float,
                                        frequencies: np.ndarray,
                                        x_array: np.ndarray,
                                        y_array: np.ndarray) -> np.ndarray:
    """
    Calculate screening attenuation for one receiver at all frequencies.
    
    Based on ISO 9613-2 (2024) barrier attenuation calculation.
    
    Args:
        src_hgt: Source height in meters
        rec_hgt: Receiver height in meters AGL
        frequencies: Array of frequencies to calculate
        x_array: Distance samples along path
        y_array: Elevation samples along path
    
    Returns:
        np.ndarray: Screening attenuation in dB for each frequency
    """
    from scipy.spatial import ConvexHull
    from scipy.spatial.distance import euclidean
    
    # Calculate wavelengths
    lambda_vals = 340.0 / frequencies  # Speed of sound ~340 m/s
    
    # Create modified profile with source and receiver heights
    y_array_modified = y_array.copy()
    y_array_modified[0] += src_hgt
    y_array_modified[-1] += rec_hgt
    
    points_array_modified = np.column_stack((x_array, y_array_modified))
    
    # Calculate screening path (single convex hull calculation)
    screening_path_points = _calculate_screening_path(points_array_modified, wavelength=0)
    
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
    from scipy.spatial import ConvexHull
    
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
    from scipy.spatial.distance import euclidean
    
    # If only 2 points (direct path), no screening occurs
    if len(screening_path_points) <= 2:
        return np.zeros(len(lambda_vals))
    
    # Calculate path distances
    d = euclidean(screening_path_points[0], screening_path_points[-1])  # Total direct path
    dss = euclidean(screening_path_points[0], screening_path_points[1])  # Source to first edge
    dsr = euclidean(screening_path_points[-1], screening_path_points[-2])  # Last edge to receiver
    
    # Distance along diffraction edges
    e = 0.0
    for i in range(1, len(screening_path_points) - 2):
        e += euclidean(screening_path_points[i], screening_path_points[i + 1])
    
    # Path length difference (Equation 22)
    z = (dss + dsr + e) - d
    
    # Safety check for numerical precision
    if abs(z) < 1e-6:
        return np.zeros(len(lambda_vals))
    
    C2 = 20  # Ground effects included
    
    Dz = np.zeros(len(lambda_vals))
    
    for i, wavelength in enumerate(lambda_vals):
        # C3 factor (Equation 20)
        if e == 0:  # Single diffraction edge
            C3 = 1
        else:
            C3 = (1 + (5 * wavelength / e)**2) / ((1/3) + (5 * wavelength / e)**2)
        
        # Meteorological correction factor (Equation 21)
        Kmet = np.exp(-(1/2000) * np.sqrt(dss * dsr * d / (2 * z)))
        
        # Diffraction loss (Equation 19)
        Dzlg = 3 + C2 * C3 * z * Kmet / wavelength
        
        # Apply limits
        if e == 0:  # Single diffraction - limit to 20 dB
            Dzlg = min(100, Dzlg)  # 10^2 = 100
        else:  # Multiple diffractions - limit to 25 dB
            Dzlg = min(316.23, Dzlg)  # 10^2.5 ≈ 316.23
        
        # Convert to dB
        if Dzlg <= 0:
            Dz[i] = 0  # No attenuation
        else:
            Dz[i] = 10 * np.log10(Dzlg)
    
    return Dz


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
