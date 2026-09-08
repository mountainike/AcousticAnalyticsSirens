"""
PropagationPaths.py

Pre-computed geometric and terrain data for acoustic propagation from one source
to multiple receivers. This is the vectorization engine that enables fast calculations.

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
from typing import List, Optional
from geopy.distance import geodesic
from geopy.point import Point


class PropagationPaths:
    """
    Pre-computed propagation data for one source to many receivers.
    
    This class handles all the expensive vectorized operations:
    - Distance calculations (2D and 3D)
    - Terrain elevation sampling along paths
    - Ground impedance sampling along paths
    
    Once computed, this data is ready for acoustic model calculations
    (ISO9613, Nord2000, etc.) without repeated terrain lookups.
    
    Attributes:
        source: Siren object (the acoustic source)
        receivers: List of ReceiverPoint objects
        study_area: StudyArea with raster data
        n_samples: Number of samples along each propagation path
        n_paths: Number of source-receiver pairs
        
        # Pre-computed geometry (filled by precompute_geometry)
        horizontal_distances: np.ndarray (n_receivers,) - 2D ground distance in meters
        distances_3d: np.ndarray (n_receivers,) - 3D distance including elevation
        vertical_differences: np.ndarray (n_receivers,) - source MSL - receiver MSL
        bearing_deg: np.ndarray (n_receivers,) - compass bearing, source -> receiver
        source_ground_elev: float - source ground elevation in meters
        source_msl: float - source height above mean sea level
        receiver_ground_elevs: np.ndarray (n_receivers,) - receiver ground elevations
        receiver_msl: np.ndarray (n_receivers,) - receiver heights above MSL
        
        # Pre-computed line samples (filled by precompute_line_samples)
        distance_samples: np.ndarray (n_receivers, n_samples) - distance from source along each path
        impedance_samples: np.ndarray (n_receivers, n_samples) - ground impedance values
        elevation_samples: np.ndarray (n_receivers, n_samples) - terrain elevation values
    """
    
    def __init__(self, source, receivers: List, study_area, n_samples: int = 100):
        """
        Initialize PropagationPaths for one source to many receivers.
        
        Args:
            source: Siren object (one acoustic source)
            receivers: List of ReceiverPoint objects (1 to 100,000+ receivers)
            study_area: StudyArea instance with terrain/impedance rasters
            n_samples: Number of samples along each propagation path (default 100)
        """
        self.source = source
        self.receivers = receivers
        self.study_area = study_area
        self.n_samples = n_samples
        self.n_paths = len(receivers)
        
        # Get active frequency band information from source
        # This enables optimization by skipping calculations for inactive bands
        self.active_band_indices = source.active_band_indices
        self.active_frequencies = source.active_frequencies
        self.n_active_bands = source.n_active_bands

        # Geometric data (populated by precompute_geometry)
        self.horizontal_distances = None  # (n_receivers,)
        self.distances_3d = None          # (n_receivers,)
        self.vertical_differences = None  # (n_receivers,)
        self.bearing_deg = None           # (n_receivers,) - compass bearing, source -> receiver
        
        # Source elevation data
        self.source_ground_elev = None    # float
        self.source_msl = None            # float
        
        # Receiver elevation data
        self.receiver_ground_elevs = None # (n_receivers,)
        self.receiver_msl = None          # (n_receivers,)
        
        # Line sample data (populated by precompute_line_samples)
        self.distance_samples = None      # (n_receivers, n_samples)
        self.impedance_samples = None     # (n_receivers, n_samples)
        self.elevation_samples = None     # (n_receivers, n_samples)
    
    # =========================================================================
    # PUBLIC METHODS
    # =========================================================================
    
    def precompute_all(self, include_foliage: bool = False):
        """
        Convenience method to run all pre-computations at once.
        
        Args:
            include_foliage: Whether to sample tree canopy data (not implemented yet)
        
        Usage:
            paths = PropagationPaths(siren, receivers, study_area)
            paths.precompute_all()
            # Now paths.horizontal_distances, paths.impedance_samples, etc. are ready
        """
        print(f"\nPre-computing propagation paths:")
        print(f"  Source: {self.source.name}")
        print(f"  Receivers: {self.n_paths:,} points")
        print(f"  Samples per path: {self.n_samples}")
        print(f"  Active frequency bands: {self.n_active_bands} of 22")
        
        self.precompute_geometry()
        self.precompute_line_samples()
        
        print(f"✅ Propagation paths ready\n")
    
    def precompute_geometry(self):
        """
        Pre-compute all geometric quantities using vectorization.
        
        Calculates:
        - Source ground elevation and MSL height
        - Receiver ground elevations and MSL heights
        - Horizontal distances (great circle - Haversine formula)
        - Compass bearing from source to each receiver
        - Vertical differences (source MSL - receiver MSL)
        - 3D distances (includes elevation differences)
        
        All calculations are vectorized for speed.
        """
        print(f"  Computing geometry...")
        
        # ===== SOURCE ELEVATION =====
        # Get ground elevation at source location (single point lookup)
        self.source_ground_elev = self.study_area.get_value_at_point(
            self.source.lat, self.source.lng, 'ELV'
        )
        
        # Calculate source height above mean sea level
        self.source_msl = self.source_ground_elev + self.source.height_m
        
        # ===== RECEIVER ELEVATIONS =====
        # Get ground elevations for ALL receivers at once (vectorized)
        receiver_coords = [(r.lat, r.lon) for r in self.receivers]
        self.receiver_ground_elevs = self.study_area.batch_sample_points(
            receiver_coords, 'ELV'
        )
        
        # Calculate receiver heights above mean sea level (vectorized)
        receiver_heights_agl = np.array([r.z_agl for r in self.receivers])
        self.receiver_msl = self.receiver_ground_elevs + receiver_heights_agl
        
        # ===== HORIZONTAL DISTANCES (2D) =====
        # Vectorized Haversine formula for great circle distance
        # Much faster than calling geodesic() in a loop
        
        rec_lats = np.array([r.lat for r in self.receivers])
        rec_lons = np.array([r.lon for r in self.receivers])
        
        R = 6371000  # Earth radius in meters
        
        # Convert to radians
        lat1_rad = np.radians(self.source.lat)
        lat2_rad = np.radians(rec_lats)
        dlat = np.radians(rec_lats - self.source.lat)
        dlon = np.radians(rec_lons - self.source.lng)
        
        # Haversine formula
        a = np.sin(dlat/2)**2 + np.cos(lat1_rad) * np.cos(lat2_rad) * np.sin(dlon/2)**2
        c = 2 * np.arctan2(np.sqrt(a), np.sqrt(1-a))
        self.horizontal_distances = R * c

        # ===== BEARING =====
        # Initial compass bearing from source to each receiver (0-360, clockwise
        # from north). Reuses lat1_rad/lat2_rad/dlon from the Haversine calc above.
        bearing_y = np.sin(dlon) * np.cos(lat2_rad)
        bearing_x = np.cos(lat1_rad) * np.sin(lat2_rad) - np.sin(lat1_rad) * np.cos(lat2_rad) * np.cos(dlon)
        self.bearing_deg = (np.degrees(np.arctan2(bearing_y, bearing_x)) + 360) % 360

        # ===== 3D DISTANCES =====
        # Calculate vertical differences and 3D distances (vectorized)
        self.vertical_differences = self.source_msl - self.receiver_msl
        self.distances_3d = np.sqrt(
            self.horizontal_distances**2 + self.vertical_differences**2
        )
        
        print(f"    Distance range: {self.horizontal_distances.min():.1f}m - "
              f"{self.horizontal_distances.max():.1f}m")
    
    def precompute_line_samples(self):
        """
        Pre-compute line samples for all paths using full vectorization.
        
        Uses StudyArea.batch_line_samples() to process all receiver lines
        simultaneously. This is where the major performance gains happen.
        
        Samples:
        - Impedance along each path (for ground attenuation)
        - Elevation along each path (for terrain screening)
        - Distance markers along each path (0 to horizontal_distance)
        """
        print(f"  Sampling terrain along paths...")
        
        # Prepare source position tuple
        src = (self.source.lat, self.source.lng, self.source.height_m)
        
        # Convert ReceiverPoints to tuples for StudyArea
        # StudyArea expects: [(lat, lon, z_agl), ...]
        receiver_tuples = [(r.lat, r.lon, r.z_agl) for r in self.receivers]
        
        # ===== DISTANCE SAMPLES =====
        # Create distance markers from 0 to horizontal_distance for each path
        self.distance_samples = np.zeros((self.n_paths, self.n_samples))
        for i in range(self.n_paths):
            self.distance_samples[i, :] = np.linspace(
                0, self.horizontal_distances[i], self.n_samples
            )
        print(f"    ✅ Distance samples: {self.distance_samples.shape}")
        
        # ===== IMPEDANCE SAMPLES (Vectorized!) =====
        # Sample ground impedance along ALL paths at once
        if 'IMP' in self.study_area.rasters:
            self.impedance_samples = self.study_area.batch_line_samples(
                src, receiver_tuples, self.n_samples, 'IMP'
            )
            print(f"    ✅ Impedance samples: {self.impedance_samples.shape}")
        else:
            print(f"    ⚠️  Impedance raster not available")
            # Create default impedance (hard ground = 0)
            self.impedance_samples = np.zeros((self.n_paths, self.n_samples))
        
        # ===== ELEVATION SAMPLES (Vectorized!) =====
        # Sample terrain elevation along ALL paths at once
        if 'ELV' in self.study_area.rasters:
            self.elevation_samples = self.study_area.batch_line_samples(
                src, receiver_tuples, self.n_samples, 'ELV'
            )
            print(f"    ✅ Elevation samples: {self.elevation_samples.shape}")
            
            # Extract receiver ground elevations from last sample point
            # (This provides a cross-check against batch_sample_points)
            sampled_receiver_elevs = self.elevation_samples[:, -1]
            elevation_diff = np.abs(sampled_receiver_elevs - self.receiver_ground_elevs)
            max_diff = np.max(elevation_diff)
            if max_diff > 1.0:  # More than 1 meter difference
                print(f"    ⚠️  Warning: Receiver elevation mismatch (max diff: {max_diff:.1f}m)")
        else:
            print(f"    ⚠️  Elevation raster not available")
            self.elevation_samples = None
    
    # =========================================================================
    # UTILITY METHODS
    # =========================================================================
    
    def get_path_data(self, receiver_index: int) -> dict:
        """
        Get all pre-computed data for a specific receiver (for debugging).
        
        Args:
            receiver_index: Index of receiver in self.receivers list
        
        Returns:
            Dictionary with all path data for this receiver
        
        Example:
            >>> path_data = paths.get_path_data(0)
            >>> print(f"Distance: {path_data['horizontal_distance']:.1f}m")
            >>> print(f"Impedance profile: {path_data['impedance_samples']}")
        """
        if receiver_index < 0 or receiver_index >= self.n_paths:
            raise IndexError(f"Receiver index {receiver_index} out of range "
                           f"(0 to {self.n_paths-1})")
        
        return {
            'receiver': self.receivers[receiver_index],
            'horizontal_distance': self.horizontal_distances[receiver_index],
            'distance_3d': self.distances_3d[receiver_index],
            'vertical_difference': self.vertical_differences[receiver_index],
            'bearing_deg': self.bearing_deg[receiver_index],
            'receiver_ground_elev': self.receiver_ground_elevs[receiver_index],
            'receiver_msl': self.receiver_msl[receiver_index],
            'distance_samples': self.distance_samples[receiver_index],
            'impedance_samples': self.impedance_samples[receiver_index] if self.impedance_samples is not None else None,
            'elevation_samples': self.elevation_samples[receiver_index] if self.elevation_samples is not None else None,
        }
    
    def estimate_memory_mb(self) -> float:
        """
        Estimate total memory usage in megabytes.
        
        Useful for understanding memory requirements for large grids.
        
        Returns:
            float: Estimated memory usage in MB
        """
        memory_bytes = 0
        
        # 1D arrays
        if self.horizontal_distances is not None:
            memory_bytes += self.horizontal_distances.nbytes
        if self.distances_3d is not None:
            memory_bytes += self.distances_3d.nbytes
        if self.vertical_differences is not None:
            memory_bytes += self.vertical_differences.nbytes
        if self.bearing_deg is not None:
            memory_bytes += self.bearing_deg.nbytes
        if self.receiver_ground_elevs is not None:
            memory_bytes += self.receiver_ground_elevs.nbytes
        if self.receiver_msl is not None:
            memory_bytes += self.receiver_msl.nbytes
        
        # 2D arrays (the big ones)
        if self.distance_samples is not None:
            memory_bytes += self.distance_samples.nbytes
        if self.impedance_samples is not None:
            memory_bytes += self.impedance_samples.nbytes
        if self.elevation_samples is not None:
            memory_bytes += self.elevation_samples.nbytes
        
        return memory_bytes / (1024 * 1024)
    
    def __repr__(self) -> str:
        """String representation for debugging."""
        return (f"PropagationPaths(source='{self.source.name}', "
                f"n_paths={self.n_paths}, n_samples={self.n_samples}, "
                f"memory={self.estimate_memory_mb():.1f}MB)")


# ============================================================================
# TESTING CODE
# ============================================================================

if __name__ == "__main__":
    print("PropagationPaths class loaded successfully!")
    print("\nThis module is designed to be imported by CalculationJob.")
    print("It requires SirenClass, ReceiverPoint, and StudyArea to function.")
    print("\nExample usage:")
    print("  from PropagationPaths import PropagationPaths")
    print("  paths = PropagationPaths(siren, receivers, study_area)")
    print("  paths.precompute_all()")
    print("  print(paths.horizontal_distances)")
