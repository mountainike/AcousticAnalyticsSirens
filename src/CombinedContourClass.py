"""
CombinedContourClass.py

Defines the CombinedContour class for managing combined acoustic contours
from multiple sirens. This class stores combined analysis results and manages
file persistence with unique hashing based on source sirens and parameters.

Author: Bruce (with Claude assistance)
Date: 2026-01-16
"""

import hashlib
import json
from typing import List, Tuple, Dict, Any, Optional


class CombinedContour:
    """
    Represents a combined acoustic contour from multiple sirens.
    
    This class manages combined acoustic analysis results from multiple siren
    sources, providing unique identification, file naming, and serialization
    for persistent storage.
    
    Attributes:
        id (str): Unique identifier based on source sirens and combination mode
        name (str): User-friendly name (auto-generated or user-defined)
        source_siren_ids (List[str]): Sorted list of siren IDs that were combined
        mode (str): Combination method ('combined_max' or 'combined_sum')
        analysis_points (List[Tuple]): Shared grid points from source sirens
        acoustic_results (List[Tuple]): Combined (dBA, dBC) values for each point
        parameters (Dict): Calculation parameters used for generation
        contour_file_path (str): Path to generated GeoJSON contour file
    """
    
    def __init__(self, 
                 source_siren_ids: List[str], 
                 mode: str, 
                 name: Optional[str] = None):
        """
        Initialize a CombinedContour object.
        
        Args:
            source_siren_ids: List of siren IDs that will be combined
            mode: Combination method - 'combined_max' or 'combined_sum'
            name: Optional user-defined name. If None, generates default name.
        
        Raises:
            ValueError: If mode is not 'combined_max' or 'combined_sum'
            ValueError: If source_siren_ids is empty
        """
        # Validate inputs
        if not source_siren_ids:
            raise ValueError("source_siren_ids cannot be empty")
        
        if mode not in ['combined_max', 'combined_sum']:
            raise ValueError(
                f"Invalid mode '{mode}'. Must be 'combined_max' or 'combined_sum'"
            )
        
        # Core identity
        self.source_siren_ids = sorted(source_siren_ids)  # Sort for consistency
        self.mode = mode
        self.id = self._generate_id()
        self.name = name if name else self._generate_default_name()
        
        # Calculation data (populated during calculation)
        self.analysis_points = None
        self.acoustic_results = None  # List of (dBA, dBC) tuples
        self.parameters = None  # Dict of calculation parameters
        
        # File management
        self.contour_file_path = None
    
    def _generate_id(self) -> str:
        """
        Generate a unique ID from source sirens and combination mode.
        
        This creates a stable identifier that will be the same for the same
        set of source sirens and mode, regardless of calculation order.
        
        Returns:
            8-character hexadecimal hash string
        """
        id_input = {
            'source_sirens': self.source_siren_ids,  # Already sorted
            'mode': self.mode
        }
        id_str = json.dumps(id_input, sort_keys=True)
        hash_value = hashlib.md5(id_str.encode()).hexdigest()
        return hash_value[:8]
    
    def _generate_default_name(self) -> str:
        """
        Generate a default descriptive name for the combined contour.
        
        Returns:
            String in format: "Combined_Max_3_sirens" or "Combined_Sum_5_sirens"
        """
        mode_label = "Max" if self.mode == "combined_max" else "Sum"
        num_sirens = len(self.source_siren_ids)
        return f"Combined_{mode_label}_{num_sirens}_sirens"
    
    def generate_unique_filename(self, parameters: Dict[str, Any]) -> str:
        """
        Generate unique filename based on source sirens, mode, and all parameters.
        
        This creates a hash of all inputs that affect the acoustic calculation,
        ensuring that any change in inputs produces a different filename. The
        hash includes:
        - Source siren IDs (sorted)
        - Combination mode
        - All calculation parameters
        
        Args:
            parameters: Dictionary containing all calculation parameters including:
                - grid_spacing_m
                - grid_height_m
                - calc_distance_m
                - temperature_c
                - relative_humidity_pct
                - atm_pressure_kpa
                - meteorological_factor
                - smallest_feature_acres
        
        Returns:
            Filename prefix (without extension) in format:
            "cached_contours\\Combined_<hash>"
            
        Example:
            >>> combined.generate_unique_filename(params)
            "cached_contours\\Combined_a3f7b2c1"
        """
        # Build comprehensive hash input dictionary
        hash_input = {
            'source_sirens': self.source_siren_ids,  # Already sorted
            'mode': self.mode,
            'grid_spacing_m': parameters.get('grid_spacing_m'),
            'grid_height_m': parameters.get('grid_height_m'),
            'calc_distance_m': parameters.get('calc_distance_m'),
            'temperature_c': parameters.get('temperature_c'),
            'relative_humidity_pct': parameters.get('relative_humidity_pct'),
            'atm_pressure_kpa': parameters.get('atm_pressure_kpa'),
            'meteorological_factor': parameters.get('meteorological_factor'),
            'smallest_feature_acres': parameters.get('smallest_feature_acres')
        }
        
        # Create consistent hash string
        hash_str = json.dumps(hash_input, sort_keys=True)
        hash_value = hashlib.md5(hash_str.encode()).hexdigest()
        
        # Use first 8 characters of hash for reasonable filename length
        return f"cached_contours\\Combined_{hash_value[:8]}"
    
    def to_dict(self) -> Dict[str, Any]:
        """
        Serialize the CombinedContour to a dictionary for JSON storage.
        
        This method creates a complete representation of the combined contour
        that can be saved to a case file. It stores the "recipe" for regenerating
        the contour rather than the full acoustic data.
        
        Returns:
            Dictionary containing all serializable attributes
        """
        return {
            'id': self.id,
            'name': self.name,
            'source_siren_ids': self.source_siren_ids,
            'mode': self.mode,
            'contour_file_path': self.contour_file_path,
            'parameters': self.parameters
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'CombinedContour':
        """
        Deserialize a CombinedContour from a dictionary (loaded from JSON).
        
        This creates a CombinedContour object from saved case data. Note that
        acoustic calculation results (analysis_points, acoustic_results) are
        not stored in the case file and must be regenerated.
        
        Args:
            data: Dictionary containing serialized combined contour data
        
        Returns:
            New CombinedContour object with restored attributes
        
        Example:
            >>> data = {'id': 'a3f7b2c1', 'source_siren_ids': [...], ...}
            >>> combined = CombinedContour.from_dict(data)
        """
        # Create new instance with core attributes
        combined = cls(
            source_siren_ids=data['source_siren_ids'],
            mode=data['mode'],
            name=data.get('name')  # May be None, will auto-generate if so
        )
        
        # Restore additional attributes
        combined.id = data['id']
        combined.contour_file_path = data.get('contour_file_path')
        combined.parameters = data.get('parameters')
        
        return combined
    
    def __repr__(self) -> str:
        """String representation for debugging."""
        return (
            f"CombinedContour(id='{self.id}', name='{self.name}', "
            f"mode='{self.mode}', sources={len(self.source_siren_ids)})"
        )
    
    def __str__(self) -> str:
        """Human-readable string representation."""
        mode_desc = "Maximum" if self.mode == "combined_max" else "Energy Sum"
        return f"{self.name} ({mode_desc} of {len(self.source_siren_ids)} sirens)"


# Example usage and testing
if __name__ == "__main__":
    print("Testing CombinedContour class...")
    
    # Test basic creation
    test_siren_ids = ["siren_001", "siren_002", "siren_003"]
    combined = CombinedContour(test_siren_ids, "combined_max")
    
    print(f"\nCreated: {combined}")
    print(f"ID: {combined.id}")
    print(f"Name: {combined.name}")
    
    # Test filename generation
    test_params = {
        'grid_spacing_m': 100,
        'grid_height_m': 1.4,
        'calc_distance_m': 5000,
        'temperature_c': 20,
        'relative_humidity_pct': 50,
        'atm_pressure_kpa': 101.325,
        'meteorological_factor': 3,
        'smallest_feature_acres': 7
    }
    
    filename = combined.generate_unique_filename(test_params)
    print(f"\nGenerated filename: {filename}")
    
    # Test serialization
    combined.parameters = test_params
    combined.contour_file_path = f"{filename}_dbc.geojson"
    
    serialized = combined.to_dict()
    print(f"\nSerialized to dict: {json.dumps(serialized, indent=2)}")
    
    # Test deserialization
    restored = CombinedContour.from_dict(serialized)
    print(f"\nRestored: {restored}")
    print(f"Restored file path: {restored.contour_file_path}")
    
    # Test that identical inputs produce identical hashes
    combined2 = CombinedContour(["siren_003", "siren_001", "siren_002"], "combined_max")
    filename2 = combined2.generate_unique_filename(test_params)
    
    print(f"\nConsistency test:")
    print(f"  Original filename: {filename}")
    print(f"  Reordered filename: {filename2}")
    print(f"  Match: {filename == filename2}")
    
    print("\n✅ All tests completed!")
