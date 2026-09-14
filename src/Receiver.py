"""
Receiver.py

Unified receiver class for acoustic analysis.

A Receiver represents any location where acoustic levels are calculated:
- Grid points (for contours)
- Validation points (100-foot tests)
- User-defined points (named locations)

The calculation engine treats all receivers identically.

Author: Bruce (with Claude assistance)
Date: February 2026
"""

from dataclasses import dataclass
from typing import Optional
import numpy as np


@dataclass
class Receiver:
    """
    A receiver location for acoustic analysis.
    
    Contains location, optional metadata, and calculated results.
    All receivers are treated identically by the calculation engine.
    """
    # Location (required)
    lat: float                              # Latitude (WGS84)
    lon: float                              # Longitude (WGS84)
    z_agl: float                            # Height above ground (meters)
    
    # Metadata (optional)
    name: Optional[str] = None              # Display name (e.g., "Hospital")
    id: Optional[str] = None                # Unique identifier
    
    # Results (None until calculated)
    dBA: Optional[float] = None             # A-weighted level
    dBC: Optional[float] = None             # C-weighted level
    dBZ: Optional[float] = None             # Z-weighted (unweighted/flat) level
    spectrum: Optional[np.ndarray] = None   # Octave band levels
    frequencies: Optional[np.ndarray] = None  # [63, 125, 250, 500, 1000, 2000, 4000, 8000]
    
    # =========================================================================
    # RESULT ACCESS
    # =========================================================================
    
    def has_results(self) -> bool:
        """Check if acoustic results have been calculated."""
        return self.dBA is not None
    
    def clear_results(self):
        """Clear calculated results (useful for recalculation)."""
        self.dBA = None
        self.dBC = None
        self.dBZ = None
        self.spectrum = None
        self.frequencies = None
    
    # =========================================================================
    # SERIALIZATION
    # =========================================================================
    
    def to_dict(self) -> dict:
        """Serialize for saving to case file."""
        return {
            'lat': self.lat,
            'lon': self.lon,
            'z_agl': self.z_agl,
            'name': self.name,
            'id': self.id,
            'dBA': float(self.dBA) if self.dBA is not None else None,
            'dBC': float(self.dBC) if self.dBC is not None else None,
            'dBZ': float(self.dBZ) if self.dBZ is not None else None,
            'spectrum': self.spectrum.tolist() if self.spectrum is not None else None,
            'frequencies': self.frequencies.tolist() if self.frequencies is not None else None
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> 'Receiver':
        """Deserialize from saved case file."""
        return cls(
            lat=data['lat'],
            lon=data['lon'],
            z_agl=data['z_agl'],
            name=data.get('name'),
            id=data.get('id'),
            dBA=data.get('dBA'),
            dBC=data.get('dBC'),
            dBZ=data.get('dBZ'),
            spectrum=np.array(data['spectrum']) if data.get('spectrum') else None,
            frequencies=np.array(data['frequencies']) if data.get('frequencies') else None
        )
    
    # =========================================================================
    # UTILITY
    # =========================================================================
    
    def __repr__(self) -> str:
        """String representation for debugging."""
        name_str = f"'{self.name}'" if self.name else "unnamed"
        if self.has_results():
            result_str = f"{self.dBC:.1f} dBC"
        else:
            result_str = "no results"
        return f"Receiver({name_str} at ({self.lat:.4f}, {self.lon:.4f}), {result_str})"


# =============================================================================
# TESTING CODE
# =============================================================================

if __name__ == "__main__":
    print("Testing Receiver class...\n")
    
    # Test 1: Create simple receiver
    print("TEST 1: Simple receiver")
    r1 = Receiver(35.7796, -78.6382, 1.4)
    print(f"  {r1}\n")
    
    # Test 2: Named receiver
    print("TEST 2: Named receiver")
    r2 = Receiver(35.7796, -78.6382, 1.4, name="Hospital", id="user_hosp")
    print(f"  {r2}\n")
    
    # Test 3: Add results
    print("TEST 3: Add results")
    r2.dBA = 82.5
    r2.dBC = 88.3
    r2.spectrum = np.array([70, 75, 80, 85, 87, 85, 82, 78])
    r2.frequencies = np.array([63, 125, 250, 500, 1000, 2000, 4000, 8000])
    print(f"  {r2}")
    print(f"  Has results: {r2.has_results()}")
    print(f"  dBC level: {r2.dBC:.1f}\n")
    
    # Test 4: Serialization
    print("TEST 4: Serialization")
    data = r2.to_dict()
    r3 = Receiver.from_dict(data)
    print(f"  Original: {r2}")
    print(f"  Restored: {r3}\n")
    
    print("✅ All tests completed!")
