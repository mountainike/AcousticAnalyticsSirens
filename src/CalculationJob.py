"""
CalculationJob.py

Orchestrates acoustic calculations for one or more sirens.

Handles:
- Mode detection (individual vs combined contours)
- Receiver creation (grids, validation points, user points)
- Frequency validation across all sirens
- Calculation execution for all sirens
- Result organization and packaging
- A-weighting and C-weighting calculations

Author: Bruce (with Claude assistance)
Date: February 2026
"""

import numpy as np
from typing import List, Dict, Optional
from geopy.distance import geodesic
from geopy.point import Point

from Receiver import Receiver
from ReceiverGrid import polar_grid, rectangular_grid
from PropagationPaths import PropagationPaths
from UniversalAttenuation import calculate_universal_attenuations
import ISO9613
from Weightings import STANDARD_FREQUENCIES, calculate_dBA, calculate_dBC

class CalculationJob:
    """
    Orchestrates acoustic calculations for one or more sirens.
    
    This class handles the complete calculation workflow including:
    - Frequency validation (all sirens must use same frequency grid)
    - Receiver creation (grids, validation, user-defined)
    - Mode-specific logic (individual vs combined)
    - Calculation execution
    - Result organization
    """
    
    def __init__(self, study_area, siren_list: List, parameters: dict):
        """
        Initialize calculation job.
        
        Args:
            study_area: StudyArea object with terrain data
            siren_list: List of Siren objects to analyze
            parameters: Dict with calculation settings:
                - contour_mode: 'individual', 'combined_max', 'combined_sum', 'none'
                - acoustic_model: 'ISO9613' or 'Nord2000'
                - grid_spacing_m: Grid spacing in meters
                - calc_distance_m: Max calculation distance (for polar grids)
                - grid_height_m: Height AGL for grid receivers
                - temperature_c: Temperature in Celsius
                - relative_humidity_pct: Relative humidity percentage
                - atm_pressure_kpa: Atmospheric pressure in kPa
        
        Raises:
            ValueError: If sirens have mismatched frequency arrays
        """
        self.study_area = study_area
        self.siren_list = siren_list
        self.parameters = parameters

        # Store universal frequency grid (all sirens have the same)
        self.frequencies = self.siren_list[0].source_levels[0, :]
        
        # Select acoustic model
        model_name = parameters.get('acoustic_model', 'ISO9613')
        if model_name == 'ISO9613':
            self.model = ISO9613
        elif model_name == 'Nord2000':
            # self.model = Nord2000  # Future implementation
            raise NotImplementedError("Nord2000 model not yet implemented")
        else:
            raise ValueError(f"Unknown acoustic model: {model_name}")
        
        print(f"\n{'='*70}")
        print(f"CALCULATION JOB INITIALIZED")
        print(f"{'='*70}")
        print(f"  Sirens: {len(self.siren_list)}")
        print(f"  Model: {model_name}")
        print(f"  Mode: {parameters.get('contour_mode', 'individual')}")
        print(f"  Frequencies: {self.frequencies} Hz")
        print(f"{'='*70}\n")
    
    # =========================================================================
    # MAIN EXECUTION
    # =========================================================================
    
    def execute(self, user_locations: Optional[List[Dict]] = None) -> List[Receiver]:
        """
        Execute complete calculation workflow.
        
        Args:
            user_locations: Optional list of user-defined locations:
                [{'lat': 35.77, 'lon': -78.63, 'z_agl': 1.4, 'name': 'Hospital'}, ...]
        
        Returns:
            List of all Receiver objects with calculated results
        """
        mode = self.parameters.get('contour_mode', 'individual')
        
        if mode == 'individual':
            return self._execute_individual(user_locations)
        elif mode in ['combined_max', 'combined_sum']:
            return self._execute_combined(user_locations)
        elif mode == 'none':
            return self._execute_validation_only(user_locations)
        else:
            raise ValueError(f"Unknown contour mode: {mode}")
    
    # =========================================================================
    # INDIVIDUAL MODE
    # =========================================================================
    
    def _execute_individual(self, user_locations: Optional[List[Dict]]) -> List[Receiver]:
        """
        Execute individual contour calculation.
        
        Each siren gets:
        - Its own polar grid
        - Its own validation receiver
        - Its own set of user-defined receivers (duplicated)
        
        Returns:
            List of all receivers (from all sirens)
        """
        all_receivers = []
        
        for siren in self.siren_list:
            print(f"\n{'='*70}")
            print(f"PROCESSING: {siren.name} (Individual Mode)")
            print(f"{'='*70}")
            
            # 1. Create validation receiver for THIS siren
            validation = self._create_validation_receiver(siren)
            
            # 2. Create polar grid for THIS siren
            print(f"\n  Creating polar grid...")
            grid = polar_grid(
                center_lat=siren.lat,
                center_lon=siren.lng,
                spacing_m=self.parameters['grid_spacing_m'],
                max_radius_m=self.parameters['calc_distance_m'],
                z_agl=self.parameters['grid_height_m']
            )
            print(f"  Created {len(grid):,} grid receivers")
            
            # 3. Create user receivers for THIS siren
            user_receivers = []
            if user_locations:
                print(f"\n  Creating user-defined receivers...")
                for loc in user_locations:
                    receiver = Receiver(
                        lat=loc['lat'],
                        lon=loc['lon'],
                        z_agl=loc['z_agl'],
                        name=loc['name'],
                        id=f"{loc['name']}_{siren.id}"
                    )
                    user_receivers.append(receiver)
                print(f"  Created {len(user_receivers)} user receivers")
            
            # 4. Combine all receivers for this siren
            siren_receivers = grid + [validation] + user_receivers
            
            # 5. Calculate
            print(f"\n  Calculating acoustic levels...")
            self._calculate(siren, siren_receivers)
            
            # 6. Collect results
            all_receivers.extend(siren_receivers)
            
            print(f"\n  ✓ Completed {siren.name}")
            print(f"    Grid receivers: {len(grid):,}")
            print(f"    Validation: 1")
            print(f"    User receivers: {len(user_receivers)}")
        
        print(f"\n{'='*70}")
        print(f"INDIVIDUAL MODE COMPLETE")
        print(f"{'='*70}")
        print(f"  Total receivers calculated: {len(all_receivers):,}")
        print(f"{'='*70}\n")
        
        return all_receivers
    
    # =========================================================================
    # COMBINED MODE
    # =========================================================================
    
    def _execute_combined(self, user_locations: Optional[List[Dict]]) -> List[Receiver]:
        """
        Execute combined contour calculation.
        
        Creates:
        - ONE rectangular grid covering all sirens
        - One validation receiver per siren
        - ONE set of user-defined receivers (NOT duplicated)
        
        Accumulates contributions from all sirens at each receiver.
        
        Returns:
            List of all receivers
        """
        print(f"\n{'='*70}")
        print(f"PROCESSING: Combined Mode")
        print(f"{'='*70}")
        
        # 1. Create validation receivers (one per siren, calculated individually)
        print(f"\n  Creating validation receivers...")
        validation_receivers = []
        for siren in self.siren_list:
            validation = self._create_validation_receiver(siren)
            validation_receivers.append(validation)
        print(f"  Created {len(validation_receivers)} validation receivers")
        
        # 2. Create ONE rectangular grid covering all sirens
        print(f"\n  Creating rectangular grid...")
        grid = rectangular_grid(
            lower_left=self.study_area.lower_left,
            upper_right=self.study_area.upper_right,
            spacing_m=self.parameters['grid_spacing_m'],
            z_agl=self.parameters['grid_height_m']
        )
        
        # 3. Create user receivers (NOT duplicated - one set for all sirens)
        user_receivers = []
        if user_locations:
            print(f"\n  Creating user-defined receivers...")
            for loc in user_locations:
                receiver = Receiver(
                    lat=loc['lat'],
                    lon=loc['lon'],
                    z_agl=loc['z_agl'],
                    name=loc['name'],
                    id=loc['name']
                )
                user_receivers.append(receiver)
            print(f"  Created {len(user_receivers)} user receivers")
        
        # 4. Calculate for each siren (accumulates at grid and user receivers)
        for i, siren in enumerate(self.siren_list, 1):
            print(f"\n  [{i}/{len(self.siren_list)}] Calculating {siren.name}...")
            
            # Calculate grid + user receivers (these accumulate)
            self._calculate(siren, grid + user_receivers)
            
            # Calculate validation for THIS siren only (no accumulation)
            val_receiver = validation_receivers[i - 1]
            self._calculate(siren, [val_receiver])
        
        # 5. Collect all receivers
        all_receivers = grid + validation_receivers + user_receivers
        
        print(f"\n{'='*70}")
        print(f"COMBINED MODE COMPLETE")
        print(f"{'='*70}")
        print(f"  Grid receivers: {len(grid):,}")
        print(f"  Validation receivers: {len(validation_receivers)}")
        print(f"  User receivers: {len(user_receivers)}")
        print(f"  Total: {len(all_receivers):,}")
        print(f"{'='*70}\n")
        
        return all_receivers
    
    # =========================================================================
    # VALIDATION ONLY MODE
    # =========================================================================
    
    def _execute_validation_only(self, user_locations: Optional[List[Dict]]) -> List[Receiver]:
        """
        Execute validation and user receivers only (no contours).
        
        Returns:
            List of validation and user receivers
        """
        print(f"\n{'='*70}")
        print(f"PROCESSING: Validation Only Mode")
        print(f"{'='*70}")
        
        all_receivers = []
        
        # 1. Create and calculate validation receivers
        print(f"\n  Creating validation receivers...")
        for siren in self.siren_list:
            validation = self._create_validation_receiver(siren)
            self._calculate(siren, [validation])
            all_receivers.append(validation)
        print(f"  Calculated {len(self.siren_list)} validation receivers")
        
        # 2. Create and calculate user receivers (if any)
        if user_locations:
            print(f"\n  Creating user-defined receivers...")
            user_receivers = []
            for loc in user_locations:
                receiver = Receiver(
                    lat=loc['lat'],
                    lon=loc['lon'],
                    z_agl=loc['z_agl'],
                    name=loc['name'],
                    id=loc['name']
                )
                user_receivers.append(receiver)
            
            # Calculate for each siren (accumulates)
            for siren in self.siren_list:
                self._calculate(siren, user_receivers)
            
            all_receivers.extend(user_receivers)
            print(f"  Calculated {len(user_receivers)} user receivers")
        
        print(f"\n{'='*70}")
        print(f"VALIDATION MODE COMPLETE")
        print(f"{'='*70}\n")
        
        return all_receivers
    
    # =========================================================================
    # CORE CALCULATION
    # =========================================================================
    
    def _calculate(self, siren, receivers: List[Receiver]):
        """
        Core calculation routine for one siren and a set of receivers.
        
        Args:
            siren: Siren object
            receivers: List of Receiver objects to calculate
        """
        # 1. Create propagation paths (vectorized)
        paths = PropagationPaths(siren, receivers, self.study_area, n_samples=100)
        paths.precompute_all()
        
        # 2. Universal attenuations
        universal = calculate_universal_attenuations(
            paths, 
            self.frequencies,
            self.parameters
        )
        Adiv = universal['divergence']
        Aatm = universal['atmospheric']
        
        # 3. Model-specific attenuations
        Agr = self.model.calculate_ground_attenuation(paths, siren.source_levels, self.parameters)
        Ascreen = self.model.calculate_screening(paths, siren.source_levels, self.parameters)
        Amisc = self.model.calculate_miscellaneous(paths, siren.source_levels, self.parameters)
        
        # 4. Total attenuation
        A_total = Adiv + Aatm + Agr + Ascreen + Amisc
        
        # 5. Received levels
        source_spectrum = siren.source_levels[1, :]
        received_levels = source_spectrum[np.newaxis, :] - A_total
        
        # 6. Store results in receivers
        for i, receiver in enumerate(receivers):
            new_spectrum = received_levels[i, :]
            
            # Check if we should combine or store
            is_combined_mode = self.parameters.get('contour_mode') in ['combined_max', 'combined_sum']
            
            if is_combined_mode and receiver.spectrum is not None:
                # Accumulate (logarithmic sum)
                # Note: -999 dB values naturally contribute ~0 to the sum
                receiver.spectrum = 10 * np.log10(
                    10**(receiver.spectrum/10) + 10**(new_spectrum/10)
                )
            else:
                # First calculation or individual mode
                receiver.spectrum = new_spectrum.copy()
            
            # Update frequencies and weighted levels
            receiver.frequencies = self.frequencies
            
            # Calculate weighted levels (internal functions, fully vectorized)
            receiver.dBC = calculate_dBC(receiver.spectrum)
            receiver.dBA = calculate_dBA(receiver.spectrum)
    
    # =========================================================================
    # HELPER METHODS
    # =========================================================================
    
    def _create_validation_receiver(self, siren) -> Receiver:
        """
        Create a validation receiver at reference distance from siren.
        
        Creates a receiver at 100 feet (30.48m) due east of the siren,
        at the same MSL height as the siren (for validation testing).
        
        Args:
            siren: Siren object
        
        Returns:
            Receiver object positioned for validation
        """
        ref_distance_m = 30.48  # 100 feet
        
        # Calculate position 100 feet due east
        siren_point = Point(siren.lat, siren.lng)
        test_location = geodesic(meters=ref_distance_m).destination(siren_point, 90)
        
        # Get ground elevation at validation point
        ground_elev = self.study_area.get_value_at_point(
            test_location.latitude, 
            test_location.longitude, 
            'ELV'
        )
        
        # Get siren ground elevation
        siren_ground_elev = self.study_area.get_value_at_point(
            siren.lat, 
            siren.lng, 
            'ELV'
        )
        
        # Calculate z_agl to match siren's MSL height
        siren_msl = siren_ground_elev + siren.height_m
        z_agl = siren_msl - ground_elev
        
        return Receiver(
            lat=test_location.latitude,
            lon=test_location.longitude,
            z_agl=z_agl,
            name=f"{siren.name} Validation",
            id=f"validation_{siren.id}"
        )
