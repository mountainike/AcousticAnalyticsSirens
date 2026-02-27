import uuid
import math
import numpy as np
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
    
    NEW IN THIS VERSION:
    - Pre-computed distances (2D and 3D) for all analysis points
    - Batch-computed line samples for ALL rasters (impedance, elevation, canopy, etc.)
    - Optimized for high-performance acoustic calculations
    """
    
    def __init__(self, 
                 name: str, 
                 lat: float, 
                 lng: float, 
                 height_ft: float, 
                 source_level_file: str,
                 siren_type: str,
                 num_samples: int = 100,
                 siren_id: Optional[str] = None):
        
        # --- Core Data (Received from the GUI/CSV) ---
        self.id: str = siren_id if siren_id else str(uuid.uuid4())
        self.name: str = name
        self.lat: float = lat
        self.lng: float = lng
        self.height_ft: float = height_ft
        self.height_m: float = height_ft * 0.3048  # Convert to meters
        self.siren_type: str = siren_type
        
        # Configuration for line sampling (set globally from app.py)
        self.NUM_SAMPLES: int = num_samples
        
        # Core property for analysis: Link to the source sound file/characteristics
        self.source_level_file: str = source_level_file
        
        # Load source levels from file into dictionary
        self.source_levels = self._load_source_levels(source_level_file)

        # Identify active frequency bands (not -999 dB)
        self._identify_active_bands()

        # Calculate frequency-weighted source levels
        self._calculate_weighted_source_levels()

        # --- Analysis Data (Populated after Calculation) ---
        # Stores the list of analysis points (Lat, Lon, Z_AGL) used by the propagation program.
        self.analysis_points: Optional[List[AnalysisPoint]] = None
        
        # Stores the results corresponding to the analysis_points.
        # This will be a list of (dBA, dBC) results.
        self.acoustic_results: Optional[List[AcousticResult]] = None
        
        # Stores the boundary (N, E, S, W) of the analysis grid, if needed.
        self.grid_bounds: Optional[Tuple[float, float, float, float]] = None
        
        # Test point at reference distance (100 feet) for source level validation
        # Format: (latitude, longitude, Z_AGL) - Z_AGL adjusted to maintain same MSL as siren
        self.test_point: Optional[AnalysisPoint] = None
        
        # Acoustic result at test point: (dBA, dBC)
        self.test_result: Optional[AcousticResult] = None
        
        # --- Pre-computed Data for Performance (Populated by precompute methods) ---
        # Pre-computed distances for fast divergence attenuation calculations
        self.horizontal_distances: Optional[np.ndarray] = None  # Total 2D ground distances in meters
        self.distances_3d: Optional[np.ndarray] = None          # Total 3D distances in meters
        
        # Pre-computed divergence attenuation (dB) for each receiver
        self.Adiv: Optional[np.ndarray] = None  # Shape: (n_receivers,) - divergence attenuation in dB
        
        # Pre-computed line samples for ground attenuation calculations
        # Each is a 2D array of shape (n_receivers, NUM_SAMPLES)
        self.impedance_line_samples: Optional[np.ndarray] = None     # Acoustic impedance values
        self.elevation_line_samples: Optional[np.ndarray] = None     # Elevation values along path
        self.canopy_cover_line_samples: Optional[np.ndarray] = None  # Tree canopy cover (future)
        self.canopy_height_line_samples: Optional[np.ndarray] = None # Tree height (future)
        self.distance_samples: Optional[np.ndarray] = None           # Distance along path (0 to horizontal_distance)
        
        # Pre-computed point elevations for divergence calculations
        self.receiver_ground_elevations: Optional[np.ndarray] = None  # Ground elevation at each receiver
        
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
            num_samples=data.get('num_samples', 100),  # Default to 100 if not provided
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
                
                # Analysis point tuple: (latitude, longitude, Z_AGL)
                analysis_point: AnalysisPoint = (dest_point.latitude, 
                                                 dest_point.longitude, 
                                                 receiver_z_agl)
                
                self.analysis_points.append(analysis_point)

        print(f"Siren {self.name}: Created {len(self.analysis_points)} analysis points up to {max_distance_meters}m.")

    def precompute_distances(self, study_area, ref_dist: float = 100/3.2808):
        """
        Pre-compute horizontal and 3D distances from siren to all analysis points,
        and calculate divergence attenuation.
        
        This dramatically speeds up divergence attenuation calculations by eliminating
        repeated geodesic distance calculations and elevation lookups.
        
        Args:
            study_area: StudyArea object with loaded elevation raster
            ref_dist: Reference distance for divergence calculation in meters 
                     (default: 100 feet = 30.48m)
            
        Populates:
            self.horizontal_distances: np.ndarray of 2D ground distances (meters)
            self.distances_3d: np.ndarray of 3D distances including elevation (meters)
            self.Adiv: np.ndarray of divergence attenuation (dB)
            self.receiver_ground_elevations: np.ndarray of ground elevations at receivers
        """
        if self.analysis_points is None:
            raise ValueError("Must call create_polar_grid() before precompute_distances()")
        
        n_receivers = len(self.analysis_points)
        
        # Initialize arrays
        self.horizontal_distances = np.zeros(n_receivers)
        self.distances_3d = np.zeros(n_receivers)
        
        # Get source elevation from raster
        src_ground_elv = study_area.get_value_at_point(self.lat, self.lng, 'ELV')
        src_z_msl = src_ground_elv + self.height_m  # Source height above mean sea level
        
        # Batch sample receiver ground elevations (vectorized)
        receiver_coords = [(pt[0], pt[1]) for pt in self.analysis_points]
        self.receiver_ground_elevations = study_area.batch_sample_points(receiver_coords, 'ELV')
        
        # Calculate all distances at once
        siren_point = Point(self.lat, self.lng)
        
        # ===== VECTORIZED DISTANCE CALCULATION =====
        # Extract receiver coordinates as numpy arrays
        rec_lats = np.array([pt[0] for pt in self.analysis_points])
        rec_lons = np.array([pt[1] for pt in self.analysis_points])
        rec_heights_agl = np.array([pt[2] for pt in self.analysis_points])
        
        # Haversine formula for great circle distance (vectorized)
        # This is much faster than calling geodesic() in a loop
        R = 6371000  # Earth radius in meters
        
        lat1_rad = np.radians(self.lat)
        lat2_rad = np.radians(rec_lats)
        dlat = np.radians(rec_lats - self.lat)
        dlon = np.radians(rec_lons - self.lng)
        
        a = np.sin(dlat/2)**2 + np.cos(lat1_rad) * np.cos(lat2_rad) * np.sin(dlon/2)**2
        c = 2 * np.arctan2(np.sqrt(a), np.sqrt(1-a))
        self.horizontal_distances = R * c
        
        # Calculate 3D distances (vectorized)
        rec_z_msl = self.receiver_ground_elevations + rec_heights_agl
        vertical_distances = np.abs(src_z_msl - rec_z_msl)
        self.distances_3d = np.sqrt(self.horizontal_distances**2 + vertical_distances**2)
                
        
        print(f"Siren {self.name}: Pre-computed distances for {n_receivers} receivers.")
        print(f"  Distance range: {self.horizontal_distances.min():.1f}m - {self.horizontal_distances.max():.1f}m")
 #       print(f"  Divergence attenuation range: {self.Adiv.min():.1f} dB - {self.Adiv.max():.1f} dB")

    def precompute_line_samples(self, study_area, include_foliage: bool = False):
        """
        Pre-compute line samples for ALL rasters needed for acoustic calculations.
        
        This uses full vectorization to process all receiver lines simultaneously,
        providing massive speedup for ground attenuation calculations.
        
        Args:
            study_area: StudyArea object with loaded rasters
            include_foliage: If True, also pre-compute canopy cover and height samples
            
        Populates:
            self.impedance_line_samples: (n_receivers, NUM_SAMPLES) array
            self.elevation_line_samples: (n_receivers, NUM_SAMPLES) array
            self.distance_samples: (n_receivers, NUM_SAMPLES) array - distance along path
            self.canopy_cover_line_samples: (n_receivers, NUM_SAMPLES) array (if include_foliage)
            self.canopy_height_line_samples: (n_receivers, NUM_SAMPLES) array (if include_foliage)
        """
        if self.analysis_points is None:
            raise ValueError("Must call create_polar_grid() before precompute_line_samples()")
        
        if self.horizontal_distances is None:
            raise ValueError("Must call precompute_distances() before precompute_line_samples()")
        
        n_receivers = len(self.analysis_points)
        src = (self.lat, self.lng, self.height_m)
        
        print(f"Siren {self.name}: Pre-computing line samples...")
        print(f"  Processing {n_receivers} lines with {self.NUM_SAMPLES} samples each...")
        
        # Pre-compute impedance line samples (always needed for ground attenuation)
        if 'IMP' in study_area.rasters:
            self.impedance_line_samples = study_area.batch_line_samples(
                src, self.analysis_points, self.NUM_SAMPLES, 'IMP'
            )
            print(f"  ✅ Impedance samples: {self.impedance_line_samples.shape}")
        else:
            print(f"  ⚠️  Impedance raster not available")
        
        # Pre-compute elevation line samples (may be needed for terrain screening)
        if 'ELV' in study_area.rasters:
            self.elevation_line_samples = study_area.batch_line_samples(
                src, self.analysis_points, self.NUM_SAMPLES, 'ELV'
            )
            print(f"  ✅ Elevation samples: {self.elevation_line_samples.shape}")
        else:
            print(f"  ⚠️  Elevation raster not available")
        
        # Pre-compute distance samples (distance along path from source)
        # For each receiver, create array from 0 to horizontal_distance[receiver]
        self.distance_samples = np.zeros((n_receivers, self.NUM_SAMPLES))
        for i in range(n_receivers):
            self.distance_samples[i, :] = np.linspace(0, self.horizontal_distances[i], self.NUM_SAMPLES)
        print(f"  ✅ Distance samples: {self.distance_samples.shape}")
        
        # Pre-compute foliage samples if requested
        if include_foliage:
            if 'TCC' in study_area.rasters:
                self.canopy_cover_line_samples = study_area.batch_line_samples(
                    src, self.analysis_points, self.NUM_SAMPLES, 'TCC'
                )
                print(f"  ✅ Canopy cover samples: {self.canopy_cover_line_samples.shape}")
            else:
                print(f"  ⚠️  Tree canopy cover raster not available")
            
            if 'CHM' in study_area.rasters:
                self.canopy_height_line_samples = study_area.batch_line_samples(
                    src, self.analysis_points, self.NUM_SAMPLES, 'CHM'
                )
                print(f"  ✅ Canopy height samples: {self.canopy_height_line_samples.shape}")
            else:
                print(f"  ⚠️  Canopy height raster not available")
        
        print(f"  Total memory for line samples: ~{self._estimate_line_sample_memory():.1f} MB")

    def _estimate_line_sample_memory(self) -> float:
        """Estimate memory usage of pre-computed line samples in MB."""
        memory_bytes = 0
        
        if self.impedance_line_samples is not None:
            memory_bytes += self.impedance_line_samples.nbytes
        if self.elevation_line_samples is not None:
            memory_bytes += self.elevation_line_samples.nbytes
        if self.distance_samples is not None:
            memory_bytes += self.distance_samples.nbytes
        if self.canopy_cover_line_samples is not None:
            memory_bytes += self.canopy_cover_line_samples.nbytes
        if self.canopy_height_line_samples is not None:
            memory_bytes += self.canopy_height_line_samples.nbytes
        
        return memory_bytes / (1024 * 1024)  # Convert to MB

    def get_line_samples(self, receiver_index: int, raster_type: str = 'IMP') -> np.ndarray:
        """
        Get pre-computed line samples for a specific receiver.
        
        Args:
            receiver_index: Index of the receiver in self.analysis_points
            raster_type: Which raster samples to return ('IMP', 'ELV', 'TCC', 'CHM')
            
        Returns:
            np.ndarray: Line samples of length FIXED_NUM_SAMPLES
            
        Example:
            >>> impedance_along_path = siren.get_line_samples(0, 'IMP')
            >>> elevation_along_path = siren.get_line_samples(0, 'ELV')
        """
        raster_map = {
            'IMP': self.impedance_line_samples,
            'ELV': self.elevation_line_samples,
            'TCC': self.canopy_cover_line_samples,
            'CHM': self.canopy_height_line_samples
        }
        
        samples = raster_map.get(raster_type)
        
        if samples is None:
            raise ValueError(f"Line samples for '{raster_type}' have not been pre-computed. "
                           f"Call precompute_line_samples() first.")
        
        if receiver_index < 0 or receiver_index >= len(self.analysis_points):
            raise IndexError(f"Receiver index {receiver_index} out of range "
                           f"(0 to {len(self.analysis_points)-1})")
        
        return samples[receiver_index]

    def generate_unique_filename(self, 
                                parameters: Optional[Dict[str, Any]] = None,
                                grid_spacing_m: float = None,
                                grid_height_m: float = None,
                                calc_distance_m: float = None,
                                temperature_c: float = None,
                                relative_humidity_pct: float = None,
                                atm_pressure_kpa: float = None,
                                meteorological_factor: float = None,
                                smallest_feature_acres: float = None) -> str:
        """
        Generates a unique filename hash based on ALL parameters that affect contour calculation.
        This ensures that cached contours are only reused when ALL parameters match exactly.
        
        Can be called with either:
        1. A parameters dict: generate_unique_filename(parameters={'grid_spacing_m': 100, ...})
        2. Individual parameters: generate_unique_filename(grid_spacing_m=100, ...)
        
        Parameters included in hash:
        - Siren identity: name, lat, lng, height_ft, siren_type
        - Calculation parameters: grid_spacing_m, grid_height_m, calc_distance_m,
          temperature_c, relative_humidity_pct, atm_pressure_kpa,
          meteorological_factor, smallest_feature_acres
        
        If the siren has a fixed_filename attribute set (used for combined contours),
        that filename is returned instead.
        
        Returns:
            str: Path to contour file in format 'GIS_out/siren_contour_<hash>'
        """
        # Check if this siren has a fixed filename (e.g., for combined contours)
        if hasattr(self, 'fixed_filename') and self.fixed_filename:
            return self.fixed_filename
        
        # If parameters dict provided, extract values from it
        if parameters is not None:
            grid_spacing_m = parameters.get('grid_spacing_m', grid_spacing_m)
            grid_height_m = parameters.get('grid_height_m', grid_height_m)
            calc_distance_m = parameters.get('calc_distance_m', calc_distance_m)
            temperature_c = parameters.get('temperature_c', temperature_c)
            relative_humidity_pct = parameters.get('relative_humidity_pct', relative_humidity_pct)
            atm_pressure_kpa = parameters.get('atm_pressure_kpa', atm_pressure_kpa)
            meteorological_factor = parameters.get('meteorological_factor', meteorological_factor)
            smallest_feature_acres = parameters.get('smallest_feature_acres', smallest_feature_acres)
        
        # Build identifier string with all parameters that affect the calculation
        # Format numbers consistently to avoid floating point precision issues
        identifier_parts = [
            f"name:{self.name}",
            f"lat:{self.lat:.6f}",
            f"lng:{self.lng:.6f}",
            f"height:{self.height_ft:.1f}",
            f"type:{self.siren_type}",
        ]
        
        # Add calculation parameters if provided
        if grid_spacing_m is not None:
            identifier_parts.append(f"grid_spacing:{grid_spacing_m:.1f}")
        if grid_height_m is not None:
            identifier_parts.append(f"grid_height:{grid_height_m:.2f}")
        if calc_distance_m is not None:
            identifier_parts.append(f"calc_distance:{calc_distance_m:.1f}")
        if temperature_c is not None:
            identifier_parts.append(f"temp:{temperature_c:.1f}")
        if relative_humidity_pct is not None:
            identifier_parts.append(f"humidity:{relative_humidity_pct:.1f}")
        if atm_pressure_kpa is not None:
            identifier_parts.append(f"pressure:{atm_pressure_kpa:.3f}")
        if meteorological_factor is not None:
            identifier_parts.append(f"C0:{meteorological_factor:.1f}")
        if smallest_feature_acres is not None:
            identifier_parts.append(f"feature:{smallest_feature_acres:.1f}")
        
        # Join all parts with underscores
        identifier_string = "_".join(identifier_parts)
        
        # Use SHA256 to create a deterministic hash
        hash_object = hashlib.sha256(identifier_string.encode())
        
        # Create the filename prefix
        filename_prefix = f"siren_contour_{hash_object.hexdigest()[:16]}"
        
        # Join the subdirectory with the filename using os.path.join
        # This correctly handles path separators for all operating systems
        return os.path.join('cached_contours', filename_prefix)
    
    def _load_source_levels(self, source_level_file: str) -> np.ndarray:
            """
            Loads source level data from a CSV file and returns a 2D numpy array.
            
            New format (as of 2026):
                Row 1: Name:,<siren_name>
                Row 2: Freq,Level (header)
                Row 3+: <frequency>,<level> pairs
            
            Args:
                source_level_file: Path to the CSV file containing source levels.
            
            Returns:
                2D numpy array of shape [2, nfreq] where:
                    array[0, :] = frequencies (Hz) as floats
                    array[1, :] = sound levels (dB) as floats
            
            Raises:
                FileNotFoundError: If the source level file doesn't exist
                ValueError: If the CSV file format is invalid
            """
            import csv
            
            try:
                with open(source_level_file, 'r') as f:
                    reader = csv.reader(f)
                    rows = list(reader)
                    
                    if len(rows) < 3:
                        raise ValueError(f"Source level file must have at least 3 rows (name, header, data), found {len(rows)}")
                    
                    # Check for new format (Row 1 starts with "Name:")
                    if rows[0][0].strip().startswith('Name:'):
                        # New format
                        siren_name_from_file = rows[0][1].strip() if len(rows[0]) > 1 else "Unknown"
                        
                        # Verify header row
                        if not (rows[1][0].strip().lower() in ['freq', 'frequency'] and 
                                rows[1][1].strip().lower() == 'level'):
                            raise ValueError(f"Invalid header row. Expected 'Freq,Level', found '{rows[1][0]},{rows[1][1]}'")
                        
                        # Parse data rows (skip first 2 rows)
                        frequencies = []
                        levels = []
                        
                        for row in rows[2:]:
                            if len(row) >= 2 and row[0].strip():  # Skip empty rows
                                try:
                                    freq = float(row[0].strip())
                                    level = float(row[1].strip())
                                    frequencies.append(freq)
                                    levels.append(level)
                                except ValueError:
                                    # Skip rows that can't be parsed
                                    continue
                        
                        if len(frequencies) == 0:
                            raise ValueError("No valid frequency/level data found in file")
                        
                        frequencies = np.array(frequencies, dtype=float)
                        levels = np.array(levels, dtype=float)
                        
                        print(f"Loaded source levels for '{siren_name_from_file}': {len(frequencies)} frequency bands")
                    
                    else:
                        # Old format (2 rows: frequencies, levels)
                        if len(rows) != 2:
                            raise ValueError(f"Old format source level file must have exactly 2 rows, found {len(rows)}")
                        
                        frequencies = np.array([float(val) for val in rows[0]], dtype=float)
                        levels = np.array([float(val) for val in rows[1]], dtype=float)
                        
                        print(f"Loaded source levels (old format): {len(frequencies)} frequency bands")
                    
                    if len(frequencies) != len(levels):
                        raise ValueError(f"Mismatch between frequencies ({len(frequencies)}) and levels ({len(levels)})")
                    
                    # Create [2, nfreq] array
                    source_level_array = np.vstack([frequencies, levels])
                    
                    return source_level_array
                    
            except FileNotFoundError:
                raise FileNotFoundError(f"Source level file not found: {source_level_file}")
            except ValueError as e:
                raise ValueError(f"Error parsing source level file: {e}")
        
    def _identify_active_bands(self):
            """
            Identify which frequency bands have actual data (not -999 dB).
            
            Sets the following attributes:
                active_bands_mask: Boolean array indicating which bands are active
                active_band_indices: Array of indices for active bands
                n_active_bands: Count of active bands
                active_frequencies: Array of active frequency values
                active_source_levels: Array of source levels for active bands only
            
            This enables optimization by skipping calculations for inactive bands.
            """
            if self.source_levels is None:
                # No source levels loaded yet
                self.active_bands_mask = None
                self.active_band_indices = np.array([], dtype=int)
                self.n_active_bands = 0
                self.active_frequencies = np.array([], dtype=float)
                self.active_source_levels = np.array([], dtype=float)
                return
            
            # Extract source spectrum (dB levels)
            source_spectrum = self.source_levels[1, :]
            
            # Identify active bands (level > -500 dB)
            # We use -500 as threshold to catch -999 and similar markers
            self.active_bands_mask = source_spectrum > -500
            self.active_band_indices = np.where(self.active_bands_mask)[0]
            self.n_active_bands = len(self.active_band_indices)
            
            # Extract active frequencies and levels
            all_frequencies = self.source_levels[0, :]
            self.active_frequencies = all_frequencies[self.active_bands_mask]
            self.active_source_levels = source_spectrum[self.active_bands_mask]
            
            print(f"Siren '{self.name}': {self.n_active_bands} active frequency bands of {len(source_spectrum)}")
        
    @property
    def has_full_spectrum(self) -> bool:
        """True if using all frequency bands (no -999 values)."""
        return self.n_active_bands == len(self.source_levels[1, :])
    
    @property  
    def is_octave_band(self) -> bool:
        """True if using typical 8 octave bands."""
        return self.n_active_bands == 8      
      
    def _calculate_weighted_source_levels(self):
            """
            Calculate A-weighted and C-weighted source levels for the siren.
            
            Uses the full spectrum (all 22 bands) and applies standard weighting curves.
            Stores results as dBA and dBC attributes.
            
            These values represent the siren's published source level at reference distance
            and are used for validation calculations.
            """
            from Weightings import calculate_dBA, calculate_dBC, validate_frequencies
            
            if self.source_levels is None:
                self.source_level_dBA = None
                self.source_level_dBC = None
                return
            
            # Verify frequencies match standard
            source_frequencies = self.source_levels[0, :]
            if not validate_frequencies(source_frequencies):
                print(f"WARNING: Siren '{self.name}' frequencies do not match standard grid")
                self.source_level_dBA = None
                self.source_level_dBC = None
                return
            
            # Get source spectrum
            source_spectrum = self.source_levels[1, :]
            
            # Calculate weighted levels using Weightings module
            self.source_level_dBC = calculate_dBC(source_spectrum)
            self.source_level_dBA = calculate_dBA(source_spectrum)
            
            print(f"Siren '{self.name}' source levels: {self.source_level_dBC:.1f} dBC, {self.source_level_dBA:.1f} dBA")
        
    def get_source_level_dBC(self) -> float:
        """
        Get the C-weighted source level for this siren.
        
        Returns:
            C-weighted source level in dB
        
        Raises:
            ValueError: If source levels haven't been calculated
        """
        if self.source_level_dBC is None:
            raise ValueError(f"Source level dBC not calculated for siren '{self.name}'")
        return self.source_level_dBC
    
    def get_source_level_dBA(self) -> float:
        """
        Get the A-weighted source level for this siren.
        
        Returns:
            A-weighted source level in dB
        
        Raises:
            ValueError: If source levels haven't been calculated
        """
        if self.source_level_dBA is None:
            raise ValueError(f"Source level dBA not calculated for siren '{self.name}'")
        return self.source_level_dBA    
    