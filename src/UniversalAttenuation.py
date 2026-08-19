"""
UniversalAttenuation.py

Model-independent attenuation calculations that apply to all acoustic propagation models.

These attenuation components depend only on distance and atmospheric conditions,
not on the specific propagation model (ISO9613, Nord2000, etc.).

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np


def calculate_divergence(paths, n_frequencies: int, ref_distance: float = 100/3.2808) -> np.ndarray:
    """
    Calculate spherical spreading (divergence) attenuation.
    
    This is the basic geometric spreading loss as sound propagates away from
    a point source. Same for all frequencies, but returned as 2D array for
    easy addition with other attenuation components.
    
    Formula: Adiv = 20 * log10(distance / ref_distance)
    
    Args:
        paths: PropagationPaths object with pre-computed distances
        n_frequencies: Number of frequency bands (for array shape)
        ref_distance: Reference distance in meters (default 100 feet = 30.48m)
    
    Returns:
        np.ndarray: Divergence attenuation in dB, shape (n_receivers, n_frequencies)
                   Same value repeated across all frequency bands
    
    Example:
        >>> Adiv = calculate_divergence(paths, n_frequencies=8)
        >>> print(f"Divergence range: {Adiv.min():.1f} to {Adiv.max():.1f} dB")
        >>> print(f"Shape: {Adiv.shape}")  # (n_receivers, 8)
    """
    # Calculate divergence for each receiver
    Adiv_1d = 20 * np.log10(paths.distances_3d / ref_distance)
    
    # Expand to 2D: repeat across all frequency bands
    # Shape: (n_receivers,) → (n_receivers, n_frequencies)
    Adiv = np.tile(Adiv_1d[:, np.newaxis], (1, n_frequencies))
    
    return Adiv


def calculate_atmospheric(paths, source_frequencies: np.ndarray,
                         temperature_c: float, 
                         relative_humidity_pct: float,
                         atm_pressure_kpa: float) -> np.ndarray:
    """
    Calculate atmospheric absorption attenuation.
    
    Air absorbs sound energy, with higher frequencies absorbed more than lower.
    The amount depends on temperature, humidity, and pressure.
    
    Uses existing AtmoAtten module to compute absorption coefficients,
    then applies them based on propagation distance.
    
    Args:
        paths: PropagationPaths object with pre-computed distances
        source_frequencies: Array of frequencies in Hz (from source spectrum)
        temperature_c: Air temperature in Celsius
        relative_humidity_pct: Relative humidity as percentage (0-100)
        atm_pressure_kpa: Atmospheric pressure in kPa (typically ~101.325 at sea level)
    
    Returns:
        np.ndarray: Atmospheric attenuation in dB, shape (n_receivers, n_frequencies)
    
    Example:
        >>> Aatm = calculate_atmospheric(paths, frequencies, 20, 50, 101.325)
        >>> print(f"Attenuation at 1000 Hz: {Aatm[:, 4].mean():.1f} dB")
    """
    import AtmoAtten  # Your existing atmospheric attenuation code
    
    # Get attenuation coefficient per meter for each frequency
    # This returns an array: [coeff_63Hz, coeff_125Hz, ..., coeff_8000Hz]
    Aatm_per_meter = np.array(AtmoAtten.Calc_Aatm(
        atm_pressure_kpa,
        temperature_c,
        relative_humidity_pct,
        source_frequencies
    ))
    # Shape: (n_frequencies,)
    
    # Apply to each receiver based on their 3D distance
    # Broadcasting: (n_receivers, 1) * (1, n_frequencies) → (n_receivers, n_frequencies)
    Aatm = paths.distances_3d[:, np.newaxis] * Aatm_per_meter[np.newaxis, :]
    
    return Aatm

def calculate_universal_attenuations(paths, source_frequencies: np.ndarray,
                                    parameters: dict, 
                                    ref_distance: float = 30.48) -> dict:
    """
    Calculate both universal attenuation components at once.
    
    Convenience function that computes divergence and atmospheric attenuation
    in one call. Both returned arrays have shape (n_receivers, n_frequencies).
    
    Args:
        paths: PropagationPaths object with pre-computed distances
        source_frequencies: Array of frequencies in Hz
        parameters: Dictionary containing:
            - 'temperature_c': Temperature in Celsius
            - 'relative_humidity_pct': Relative humidity percentage
            - 'atm_pressure_kpa': Atmospheric pressure in kPa
        ref_distance: Reference distance for divergence (default 100 feet)
    
    Returns:
        dict: Dictionary containing:
            - 'divergence': np.ndarray (n_receivers, n_frequencies)
            - 'atmospheric': np.ndarray (n_receivers, n_frequencies)
    
    Example:
        >>> universal = calculate_universal_attenuations(paths, frequencies, parameters)
        >>> Adiv = universal['divergence']
        >>> Aatm = universal['atmospheric']
        >>> A_total = Adiv + Aatm + Agr + Ascreen  # Simple addition!
    """
    print(f"  Computing universal attenuations...")
    
    n_frequencies = len(source_frequencies)
    
    # Divergence (spherical spreading)
    Adiv = calculate_divergence(paths, n_frequencies, ref_distance)
    print(f"    ✅ Divergence: {Adiv.shape}")
    
    # Atmospheric absorption
    Aatm = calculate_atmospheric(
        paths,
        source_frequencies,
        parameters['temperature_c'],
        parameters['relative_humidity_pct'],
        parameters['atm_pressure_kpa']
    )
    print(f"    ✅ Atmospheric: {Aatm.shape}")
    
    return {
        'divergence': Adiv,
        'atmospheric': Aatm
    }


# ============================================================================
# TESTING CODE
# ============================================================================

if __name__ == "__main__":
    print("UniversalAttenuation module loaded successfully!")
    print("\nThis module provides model-independent attenuation calculations:")
    print("  - calculate_divergence(): Spherical spreading loss")
    print("  - calculate_atmospheric(): Air absorption")
    print("  - calculate_universal_attenuations(): Both at once")
    print("\nThese are used by all acoustic models (ISO9613, Nord2000, etc.)")
