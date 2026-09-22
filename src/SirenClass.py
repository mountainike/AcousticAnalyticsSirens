import uuid
import numpy as np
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
                 siren_id: Optional[str] = None,
                 facing_deg: Optional[float] = None):

        # --- Core Data (Received from the GUI/CSV) ---
        self.id: str = siren_id if siren_id else str(uuid.uuid4())
        self.name: str = name
        self.lat: float = lat
        self.lng: float = lng
        self.height_ft: float = height_ft
        self.height_m: float = height_ft * 0.3048  # Convert to meters
        self.siren_type: str = siren_type

        # Compass bearing (0-360, meteorological convention) that this
        # instance's 0-degree directivity angle actually points to on the
        # map. Only meaningful when this siren's type has a directivity
        # table (self.is_directional, set by _load_source_levels below) -
        # None/unused for omnidirectional types, where every angle is the
        # same anyway.
        self.facing_deg: Optional[float] = facing_deg

        # Configuration for line sampling (set globally from app.py)
        self.NUM_SAMPLES: int = num_samples

        # Core property for analysis: Link to the source sound file/characteristics
        self.source_level_file: str = source_level_file

        # Load source levels from file into dictionary. Also sets
        # self.is_directional / self.directivity_angles / self.directivity_table
        # as a side effect - see the method's docstring.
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
            'facing_deg': self.facing_deg,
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
            siren_id=data.get('id'),
            facing_deg=data.get('facing_deg', data.get('facingDeg'))
        )
        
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
        # Facing direction only matters for directional siren types, but
        # including it unconditionally is simplest and harmless (None for
        # omnidirectional types, same for every siren of that type either way).
        identifier_parts.append(f"facing:{self.facing_deg}")
        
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
            Loads source level data from a CSV file and returns a 2D numpy
            array - the on-axis (0-degree) spectrum, for backward
            compatibility with every existing consumer that expects one
            flat spectrum per siren.

            Two formats are auto-detected from row 2's shape (see
            siren_type_loader.py's module docstring for the full spec):

            - Omnidirectional:
                Row 1: Name:,<siren_name>
                Row 2: Freq,Level
                Row 3+: <frequency>,<level> pairs

            - Directional (a horizontal polar pattern):
                Row 1: Name:,<siren_name>
                Row 2: Freq,<angle_1>,<angle_2>,...  (degrees, 0 = the
                    horn's own boresight/front)
                Row 3+: <frequency>,<level at angle_1>,<level at angle_2>,...
                    (absolute dB at 100 ft, same -999 sentinel as above)
                As a side effect, sets self.is_directional=True and
                self.directivity_angles/self.directivity_table to the full
                table - this file becomes the single source of truth for
                this type's on-axis spectrum too (no separate
                omnidirectional file needed once a type has a directivity
                table); the returned array uses whichever angle is closest
                to 0 degrees as "on-axis".

            Args:
                source_level_file: Path to the CSV file containing source levels.

            Returns:
                2D numpy array of shape [2, nfreq] where:
                    array[0, :] = frequencies (Hz) as floats
                    array[1, :] = on-axis sound levels (dB) as floats

            Raises:
                FileNotFoundError: If the source level file doesn't exist
                ValueError: If the CSV file format is invalid
            """
            import csv

            # Reset directivity state - reloading (e.g. after a type
            # change) must not leave a stale table from a previous type.
            self.is_directional = False
            self.directivity_angles = None
            self.directivity_table = None

            try:
                with open(source_level_file, 'r', newline='') as f:
                    reader = csv.reader(f)
                    rows = list(reader)

                    if len(rows) < 3:
                        raise ValueError(f"Source level file must have at least 3 rows (name, header, data), found {len(rows)}")

                    # Check for new format (Row 1 starts with "Name:")
                    if rows[0][0].strip().startswith('Name:'):
                        # New format
                        siren_name_from_file = rows[0][1].strip() if len(rows[0]) > 1 else "Unknown"

                        # Verify header row
                        header_row = rows[1]
                        if not (header_row and header_row[0].strip().lower() in ('freq', 'frequency')):
                            raise ValueError(f"Invalid header row. Expected to start with 'Freq', found '{header_row[0] if header_row else ''}'")

                        # Trailing empty cells are common in Excel-exported CSVs.
                        header_rest = [c for c in header_row[1:] if c.strip() != '']
                        is_directional = not (len(header_rest) == 1 and header_rest[0].strip().lower() == 'level')

                        if is_directional:
                            angles = np.array([float(c.strip()) for c in header_rest], dtype=float)
                            frequencies = []
                            table_rows = []

                            for row in rows[2:]:
                                if not row or not row[0].strip():
                                    continue
                                try:
                                    freq = float(row[0].strip())
                                except ValueError:
                                    continue
                                values = []
                                for a_idx in range(len(angles)):
                                    cell_idx = 1 + a_idx
                                    cell = row[cell_idx] if len(row) > cell_idx else ''
                                    try:
                                        values.append(float(cell.strip()))
                                    except ValueError:
                                        values.append(-999.0)
                                frequencies.append(freq)
                                table_rows.append(values)

                            if len(frequencies) == 0:
                                raise ValueError("No valid frequency rows found in directional source level file")

                            frequencies = np.array(frequencies, dtype=float)
                            table = np.array(table_rows, dtype=float)  # shape (n_freq, n_angles)

                            self.is_directional = True
                            self.directivity_angles = angles
                            self.directivity_table = table

                            zero_idx = int(np.argmin(np.abs(angles)))
                            levels = table[:, zero_idx]

                            print(f"Loaded directional source levels for '{siren_name_from_file}': "
                                  f"{len(frequencies)} frequency bands x {len(angles)} angles "
                                  f"(on-axis = {angles[zero_idx]:g} deg)")
                        else:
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


def interpolate_directivity(directivity_table: np.ndarray, directivity_angles: np.ndarray,
                             query_angles_deg: np.ndarray) -> np.ndarray:
    """
    Interpolates a siren's directivity table to get a per-receiver source
    spectrum, given each receiver's angle relative to the siren's facing
    direction (0 deg = on-axis/boresight, matching directivity_angles'
    own convention - see siren_type_loader.py's module docstring).

    Linear interpolation between the two angle columns bracketing each
    query angle, wrapping circularly (350 -> 0 is adjacent, not a jump)
    so a query angle can be any real number and doesn't need to fall
    within directivity_angles' own min/max. Handles arbitrarily spaced
    (not necessarily evenly-spaced) angle columns, and degrades to a
    single flat spectrum if directivity_angles has only one entry.

    -999 ("not measured", same sentinel as the flat-spectrum format) is
    never blended arithmetically with a real dB value - averaging e.g.
    121 and -999 would produce a physically meaningless -439. Whenever
    either bracketing angle for a given band is -999, that band snaps
    to whichever bracketing angle is nearer instead of interpolating
    (still not a real measurement, but at least one of the two actual
    data points rather than an invented blend). A sparse table - real
    data at only a few angles, -999 everywhere else - therefore reads
    as a series of sharp-edged steps, not a smooth curve; give it more
    measured angles if a gradual falloff is what the data should show.

    Args:
        directivity_table: shape (n_freq, n_angles) - siren.directivity_table
        directivity_angles: shape (n_angles,), sorted ascending, degrees -
            siren.directivity_angles
        query_angles_deg: shape (n_receivers,) - each receiver's angle
            relative to the siren's facing direction, any real number
            (e.g. paths.bearing_deg - siren.facing_deg)

    Returns:
        np.ndarray: shape (n_receivers, n_freq) - interpolated spectrum per receiver
    """
    span = 360.0
    base = directivity_angles[0]

    # Wrap every query angle into [base, base + 360) so it always falls
    # within the extended angle axis below, regardless of input range.
    wrapped_query = ((query_angles_deg - base) % span) + base

    # Append the first angle/column again at +360 degrees so the table
    # wraps continuously (e.g. interpolating between 350 and 0/360).
    ext_angles = np.concatenate([directivity_angles, [base + span]])
    ext_table = np.concatenate([directivity_table, directivity_table[:, :1]], axis=1)

    idx_hi = np.searchsorted(ext_angles, wrapped_query, side='right')
    idx_hi = np.clip(idx_hi, 1, len(ext_angles) - 1)
    idx_lo = idx_hi - 1

    lo_angle = ext_angles[idx_lo]
    hi_angle = ext_angles[idx_hi]
    span_between = np.where(hi_angle > lo_angle, hi_angle - lo_angle, 1.0)
    weight_hi = np.clip((wrapped_query - lo_angle) / span_between, 0.0, 1.0)

    lo_vals = ext_table[:, idx_lo]  # (n_freq, n_receivers)
    hi_vals = ext_table[:, idx_hi]  # (n_freq, n_receivers)

    SENTINEL = -999.0
    either_sentinel = (lo_vals == SENTINEL) | (hi_vals == SENTINEL)
    nearest = np.where(weight_hi < 0.5, lo_vals, hi_vals)
    smooth = lo_vals * (1.0 - weight_hi) + hi_vals * weight_hi
    interpolated = np.where(either_sentinel, nearest, smooth)  # (n_freq, n_receivers)
    return interpolated.T  # (n_receivers, n_freq)
    