import uuid
import math
import numpy as np # Adding numpy for potential future math ops
from geopy.distance import geodesic
from geopy.point import Point
from typing import List, Tuple, Optional, Dict, Any
import hashlib
import os

# Define type hints for clarity:
# (latitude, longitude, Z_AGL in meters)
AnalysisPoint = Tuple[float, float, float] 
# (dBA, dBC)
AcousticResult = Tuple[float, float] 

class Siren:
    """
    Represents a single siren unit and holds all data necessary for acoustic 
    analysis, including its location, source level characteristics, and 
    the resulting analysis grid and acoustic results.
    """
    
    def __init__(self, 
                 name: str, 
                 lat: float, 
                 lng: float, 
                 height_ft: float, 
                 source_level_file: str,
                 siren_type: str,
                 siren_id: Optional[str] = None):
        
        # --- Core Data (Received from the GUI/CSV) ---
        self.id: str = siren_id if siren_id else str(uuid.uuid4())
        self.name: str = name
        self.lat: float = lat
        self.lng: float = lng
        self.height_ft: float = height_ft
        self.siren_type: str = siren_type
        
        # Core property for analysis: Link to the source sound file/characteristics
        self.source_level_file: str = source_level_file
        
        # Load source levels from file into dictionary
        self.source_levels = self._load_source_levels(source_level_file)

        # --- Analysis Data (Populated after Calculation) ---
        # Stores the list of analysis points (Lat, Lon, Z_AGL) used by the propagation program.
        self.analysis_points: Optional[List[AnalysisPoint]] = None
        
        # Stores the results corresponding to the analysis_points.
        # This will be a list of (dBA, dBC) results.
        self.acoustic_results: Optional[List[AcousticResult]] = None
        
        # Stores the boundary (N, E, S, W) of the analysis grid, if needed.
        self.grid_bounds: Optional[Tuple[float, float, float, float]] = None
        
    def __repr__(self) -> str:
        """A friendly representation for debugging."""
        return f"Siren(ID={self.id[:4]}, Name='{self.name}', Loc={self.lat:.4f}, {self.lng:.4f})"

    def to_dict(self) -> Dict[str, Any]:
        """Converts siren core properties to a dictionary suitable for JSON/PyQt communication."""
        return {
            'id': self.id,
            'name': self.name,
            'lat': self.lat,
            'lng': self.lng,
            'height_ft': self.height_ft,
            'siren_type': self.siren_type,
            'source_level_file': self.source_level_file,
        }
        
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Siren':
        """Creates a Siren instance from a dictionary (e.g., received from JavaScript)."""
        return cls(
            name=data.get('name', 'Unnamed Siren'),
            lat=data.get('lat', 0.0),
            lng=data.get('lng', 0.0),
            height_ft=data.get('height', 50.0), # Note: JS sends 'height'
            siren_type=data.get('sirenType', 'Type A'),
            source_level_file=data.get('source_level_file', 'default.csv'),
            siren_id=data.get('id')
        )
        
    def create_polar_grid(self, 
                          polar_res_meters: float, 
                          receiver_z_agl: float = 1.4, 
                          max_distance_meters: float = 4000):
        
        """
        Creates a polar grid of analysis points (Lat, Lon, Z-AGL) centered on the siren.
        
        Args:
            polar_res_meters: Target spacing in meters between analysis points (e.g., 100m).
            receiver_z_agl: Z-coordinate (Height Above Ground Level) for analysis points. Defaults to 1.4m.
            max_distance_meters: The maximum distance (radius) for the grid. Defaults to 4000m.
        """
        
        if polar_res_meters <= 0:
            raise ValueError("Polar resolution must be greater than zero.")

        self.analysis_points = []
        
        # Determine the number of rings (r=1 up to num_rings)
        # We start at r=1 to exclude the center point (the siren location itself)
        num_rings = int(max_distance_meters / polar_res_meters)
        
        siren_point = Point(self.lat, self.lng)
        
        # Iterate through concentric rings
        for r_index in range(1, num_rings + 1):
            current_radius_m = r_index * polar_res_meters
            
            # The circumference of the current ring in meters
            circumference = 2 * math.pi * current_radius_m
            
            # Number of points needed to maintain the target spacing (polar_res_meters)
            num_points_in_ring = max(1, int(circumference / polar_res_meters))
            
            # Calculate angular separation
            angle_step = 360 / num_points_in_ring
            
            # Generate points for the current ring
            for i in range(num_points_in_ring):
                bearing = i * angle_step
                
                # Use geopy to calculate the destination point (accurate over long distances)
                dest_point = geodesic(meters=current_radius_m).destination(siren_point, bearing)
                
                # Compute the ground elevation for the destination point

                # Analysis point tuple: (latitude, longitude, Z_AGL)
                analysis_point: AnalysisPoint = (dest_point.latitude, 
                                                 dest_point.longitude, 
                                                 receiver_z_agl)
                
                self.analysis_points.append(analysis_point)

        print(f"Siren {self.name}: Created {len(self.analysis_points)} analysis points up to {max_distance_meters}m.")

    def generate_unique_filename(self) -> str:
            """
            Generates a unique filename hash based on siren identity (Name, Lat, Lon)
            and prepends the required 'GIS_out/' subdirectory.
            """
            # Create a string combining the critical, identifying properties
            identifier_string = f"{self.name}_{self.lat:.6f}_{self.lng:.6f}"
            
            # Use SHA256 to create a deterministic hash
            hash_object = hashlib.sha256(identifier_string.encode())
            
            # Create the filename prefix
            filename_prefix = f"siren_contour_{hash_object.hexdigest()[:16]}"
            
            # Join the subdirectory with the filename using os.path.join
            # This correctly handles path separators for all operating systems
            return os.path.join('GIS_out', filename_prefix)
    
    def _load_source_levels(self, source_level_file: str) -> np.ndarray:
        """
        Loads source level data from a CSV file and returns a 2D numpy array.
        
        Args:
            source_level_file: Path to the CSV file containing source levels.
                            First row: frequencies, Second row: sound levels
        
        Returns:
            2D numpy array of shape [2, nfreq] where:
                array[0, :] = frequencies (Hz) as integers
                array[1, :] = sound levels (dB) as floats
        
        Raises:
            FileNotFoundError: If the source level file doesn't exist
            ValueError: If the CSV file doesn't have exactly 2 rows
        """
        import csv
        
        try:
            with open(source_level_file, 'r') as f:
                reader = csv.reader(f)
                rows = list(reader)
                
                if len(rows) != 2:
                    raise ValueError(f"Source level file must have exactly 2 rows (frequencies and levels), found {len(rows)}")
                
                frequencies = np.array([float(val) for val in rows[0]], dtype=float)
                levels = np.array([float(val) for val in rows[1]], dtype=float)
                
                if len(frequencies) != len(levels):
                    raise ValueError(f"Mismatch between frequencies ({len(frequencies)}) and levels ({len(levels)})")
                
                # Create [2, nfreq] array - will be object dtype due to mixed types
                # Or keep separate if you need strict typing
                source_level_array = np.vstack([frequencies, levels])
                
                return source_level_array
                
        except FileNotFoundError:
            raise FileNotFoundError(f"Source level file not found: {source_level_file}")
        except ValueError as e:
            raise ValueError(f"Error parsing source level file: {e}")