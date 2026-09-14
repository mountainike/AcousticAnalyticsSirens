"""
Weightings.py

Frequency weighting functions and constants for acoustic analysis.

Contains standard A-weighting and C-weighting factors per IEC 61672 for
third-octave bands from 63 Hz to 8 kHz.

All acoustic calculations must use the STANDARD_FREQUENCIES array to ensure
compatibility with weighting functions.

Author: Bruce
Date: February 2026
"""

import numpy as np


# =============================================================================
# STANDARD FREQUENCY GRID
# =============================================================================

# Standard third-octave center frequencies (63 Hz to 8 kHz) - FIXED
# All siren source files must use these exact 22 frequencies in this order
STANDARD_FREQUENCIES = np.array([
    63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
    1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000
], dtype=float)


# =============================================================================
# WEIGHTING FACTORS (IEC 61672)
# =============================================================================

# A-weighting factors for standard third-octave bands
# Matches STANDARD_FREQUENCIES order
A_WEIGHTS = np.array([
    -26.22, -22.4, -19.14, -16.19, -13.24, -10.85, -8.67, -6.64, 
    -4.77, -3.25, -1.91, -0.79, 0, 0.58, 0.99, 1.2, 1.27, 1.2, 
    0.96, 0.55, -0.12, -1.15
], dtype=float)

# C-weighting factors for standard third-octave bands
# Matches STANDARD_FREQUENCIES order
C_WEIGHTS = np.array([
    -0.82, -0.5, -0.3, -0.17, -0.08, -0.03, 0, 0.02, 0.03, 0.03, 
    0.03, 0.02, 0, -0.03, -0.09, -0.17, -0.3, -0.5, -0.83, -1.29, 
    -1.99, -3.05
], dtype=float)


# =============================================================================
# WEIGHTING FUNCTIONS
# =============================================================================

def calculate_dBA(spectrum: np.ndarray) -> float:
    """
    Calculate A-weighted level from third-octave band spectrum.
    
    Fully vectorized calculation using pre-computed weighting array.
    Handles -999 dB values (silent bands) naturally - they contribute ~0.
    
    Args:
        spectrum: Array of 22 sound pressure levels in dB
                 Must correspond to STANDARD_FREQUENCIES
    
    Returns:
        Overall A-weighted level in dB
    
    Example:
        >>> spectrum = np.array([70, 72, 74, ..., 76])  # 22 values
        >>> dBA = calculate_dBA(spectrum)
        >>> print(f"A-weighted: {dBA:.1f} dBA")
    """
    spectrum = np.asarray(spectrum)
    
    if len(spectrum) != len(STANDARD_FREQUENCIES):
        raise ValueError(
            f"Spectrum must have {len(STANDARD_FREQUENCIES)} bands, got {len(spectrum)}"
        )
    
    # Apply A-weighting (vectorized)
    weighted_levels = spectrum + A_WEIGHTS
    
    # Logarithmic sum (vectorized)
    # Note: -999 dB values contribute ~0 naturally
    sum_energy = np.sum(10**(weighted_levels / 10))
    
    return 10 * np.log10(sum_energy)


def calculate_dBC(spectrum: np.ndarray) -> float:
    """
    Calculate C-weighted level from third-octave band spectrum.
    
    Fully vectorized calculation using pre-computed weighting array.
    Handles -999 dB values (silent bands) naturally - they contribute ~0.
    
    Args:
        spectrum: Array of 22 sound pressure levels in dB
                 Must correspond to STANDARD_FREQUENCIES
    
    Returns:
        Overall C-weighted level in dB
    
    Example:
        >>> spectrum = np.array([70, 72, 74, ..., 76])  # 22 values
        >>> dBC = calculate_dBC(spectrum)
        >>> print(f"C-weighted: {dBC:.1f} dBC")
    """
    spectrum = np.asarray(spectrum)
    
    if len(spectrum) != len(STANDARD_FREQUENCIES):
        raise ValueError(
            f"Spectrum must have {len(STANDARD_FREQUENCIES)} bands, got {len(spectrum)}"
        )
    
    # Apply C-weighting (vectorized)
    weighted_levels = spectrum + C_WEIGHTS
    
    # Logarithmic sum (vectorized)
    # Note: -999 dB values contribute ~0 naturally
    sum_energy = np.sum(10**(weighted_levels / 10))

    return 10 * np.log10(sum_energy)


def calculate_dBZ(spectrum: np.ndarray) -> float:
    """
    Calculate Z-weighted (unweighted, flat) level from third-octave band spectrum.

    Z-weighting applies no frequency correction at all - just the plain
    logarithmic energy sum of the raw band levels. Structured identically to
    calculate_dBA/calculate_dBC, just without adding a weighting array first.

    Args:
        spectrum: Array of 22 sound pressure levels in dB
                 Must correspond to STANDARD_FREQUENCIES

    Returns:
        Overall Z-weighted (unweighted) level in dB

    Example:
        >>> spectrum = np.array([70, 72, 74, ..., 76])  # 22 values
        >>> dBZ = calculate_dBZ(spectrum)
        >>> print(f"Z-weighted: {dBZ:.1f} dBZ")
    """
    spectrum = np.asarray(spectrum)

    if len(spectrum) != len(STANDARD_FREQUENCIES):
        raise ValueError(
            f"Spectrum must have {len(STANDARD_FREQUENCIES)} bands, got {len(spectrum)}"
        )

    # Logarithmic sum, no weighting applied (vectorized)
    # Note: -999 dB values contribute ~0 naturally
    sum_energy = np.sum(10**(spectrum / 10))

    return 10 * np.log10(sum_energy)


# =============================================================================
# VALIDATION
# =============================================================================

def validate_frequencies(frequencies: np.ndarray) -> bool:
    """
    Check if a frequency array matches the standard grid.
    
    Args:
        frequencies: Array of frequencies to validate
    
    Returns:
        True if frequencies match STANDARD_FREQUENCIES
    
    Example:
        >>> freqs = siren.source_levels[0, :]
        >>> if not validate_frequencies(freqs):
        ...     print("ERROR: Non-standard frequencies!")
    """
    if len(frequencies) != len(STANDARD_FREQUENCIES):
        return False
    
    return np.allclose(frequencies, STANDARD_FREQUENCIES, rtol=1e-5)


# =============================================================================
# TESTING CODE
# =============================================================================

if __name__ == "__main__":
    print("Testing Weightings module...\n")
    
    print(f"Standard frequencies ({len(STANDARD_FREQUENCIES)} bands):")
    print(f"  {STANDARD_FREQUENCIES}\n")
    
    # Test 1: Full spectrum
    print("TEST 1: Full third-octave spectrum")
    spectrum = np.array([70, 72, 74, 76, 78, 80, 82, 84, 85, 87, 88, 89,
                        90, 89, 88, 87, 85, 84, 82, 80, 78, 76])
    
    dBA = calculate_dBA(spectrum)
    dBC = calculate_dBC(spectrum)
    
    print(f"  Spectrum: {spectrum}")
    print(f"  dBA: {dBA:.1f}")
    print(f"  dBC: {dBC:.1f}\n")
    
    # Test 2: With -999 values
    print("TEST 2: Spectrum with missing bands (-999 dB)")
    spectrum_missing = np.array([70, -999, 74, 76, -999, 80, 82, 84, 85, 87, 88, 89,
                                90, 89, 88, 87, 85, 84, 82, 80, 78, -999])
    
    dBA = calculate_dBA(spectrum_missing)
    dBC = calculate_dBC(spectrum_missing)
    
    print(f"  Missing bands at indices: 1, 4, 21")
    print(f"  dBA: {dBA:.1f}")
    print(f"  dBC: {dBC:.1f}\n")
    
    # Test 3: Validate frequencies
    print("TEST 3: Frequency validation")
    valid_freqs = STANDARD_FREQUENCIES.copy()
    invalid_freqs = np.array([63, 125, 250, 500, 1000, 2000, 4000, 8000])  # Octave only
    
    print(f"  Valid frequencies: {validate_frequencies(valid_freqs)}")
    print(f"  Invalid frequencies (octave only): {validate_frequencies(invalid_freqs)}\n")
    
    print("✅ All tests completed!")