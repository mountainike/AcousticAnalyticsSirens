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

from matplotlib.pyplot import grid
import numpy as np
from typing import List, Dict, Optional
from geopy.distance import geodesic
from geopy.point import Point

from Receiver import Receiver
from ReceiverGrid import polar_grid, rectangular_grid
from SirenClass import interpolate_directivity
from PropagationPaths import PropagationPaths
from UniversalAttenuation import calculate_universal_attenuations
import ISO9613
import Nord2000
from StudyArea_class import StudyArea, get_study_area_corners

# =============================================================================
# EXCEPTIONS
# =============================================================================

class CalculationCancelledException(Exception):
    """Exception raised when user cancels the calculation."""
    pass


class _FlatReferenceStudyArea:
    """
    Stand-in for StudyArea, used only for the 100ft validation receiver
    (see CalculationJob._create_validation_receiver /
    _make_flat_reference_study_area). Provides flat terrain (no local
    relief - constant elevation everywhere) and a constant reference
    "soft" ground (G=1.0 / 200 Rayls, the NLCD 71 Grassland/Herbaceous
    pairing from helper_files/NLCD_Impedance_Combined.csv), instead of
    whatever real terrain/ground happens to be near this specific siren -
    an ANSI S12.14-style idealized free-field reference measurement.
    """

    G_VALUE = 1.0
    RAYLS_VALUE = 200.0

    def __init__(self, flat_elevation_m: float):
        self.flat_elevation_m = flat_elevation_m
        # Only used for 'key in study_area.rasters' membership checks.
        self.rasters = {'ELV': {}, 'IMP': {}, 'IMP_NORD2000': {}}

    def get_value_at_point(self, lat, lon, key, interpolate=False):
        return self.flat_elevation_m

    def batch_sample_points(self, coords, key, interpolate=False):
        return np.full(len(coords), self.flat_elevation_m)

    def batch_line_samples(self, src, receiver_tuples, n_samples, key, interpolate=False):
        n = len(receiver_tuples)
        if key == 'ELV':
            return np.full((n, n_samples), self.flat_elevation_m)
        elif key == 'IMP':
            return np.full((n, n_samples), self.G_VALUE)
        elif key == 'IMP_NORD2000':
            return np.full((n, n_samples), self.RAYLS_VALUE)
        raise ValueError(f"Unexpected raster key for validation reference ground: {key}")

    def ensure_nord2000_impedance_raster(self):
        pass  # No real raster to build - batch_line_samples already returns a constant.

# =============================================================================
# FREQUENCY WEIGHTING CONSTANTS
# =============================================================================

# Standard third-octave center frequencies (63 Hz to 8 kHz) - FIXED
STANDARD_FREQUENCIES = np.array([
    63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
    1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000
])

# Pre-computed A-weighting factors (IEC 61672) - matches STANDARD_FREQUENCIES order
A_WEIGHTS = np.array([
    -26.22, -22.4, -19.14, -16.19, -13.24, -10.85, -8.67, -6.64, 
    -4.77, -3.25, -1.91, -0.79, 0, 0.58, 0.99, 1.2, 1.27, 1.2, 
    0.96, 0.55, -0.12, -1.15
])

# Pre-computed C-weighting factors (IEC 61672) - matches STANDARD_FREQUENCIES order
C_WEIGHTS = np.array([
    -0.82, -0.5, -0.3, -0.17, -0.08, -0.03, 0, 0.02, 0.03, 0.03, 
    0.03, 0.02, 0, -0.03, -0.09, -0.17, -0.3, -0.5, -0.83, -1.29, 
    -1.99, -3.05
])


def _aweight(levels: np.ndarray) -> float:
    """
    Calculate A-weighted level from third-octave band levels.
    
    Fully vectorized calculation using pre-computed weighting array.
    Handles -999 dB values (silent bands) naturally.
    
    Args:
        levels: Array of 22 sound pressure levels in dB
    
    Returns:
        Overall A-weighted level in dB
    """
    weighted_levels = levels + A_WEIGHTS
    sum_energy = np.sum(10**(weighted_levels / 10))
    return 10 * np.log10(sum_energy)


def _cweight(levels: np.ndarray) -> float:
    """
    Calculate C-weighted level from third-octave band levels.
    
    Fully vectorized calculation using pre-computed weighting array.
    Handles -999 dB values (silent bands) naturally.
    
    Args:
        levels: Array of 22 sound pressure levels in dB
    
    Returns:
        Overall C-weighted level in dB
    """
    weighted_levels = levels + C_WEIGHTS
    sum_energy = np.sum(10**(weighted_levels / 10))
    return 10 * np.log10(sum_energy)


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
    
    def __init__(self, siren_list: List, parameters: dict):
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
        LL_COORD, UR_COORD = get_study_area_corners(siren_list)
        self.study_area = StudyArea(
            LL_COORD, UR_COORD,
            calcFoliage=parameters.get('foliage_enabled', False),
            impedance_preset=parameters.get('impedance_preset', 'recommended')
        )
        self.siren_list = siren_list
        self.parameters = parameters
        self.combined_contour = None
        self.fema_contour = None
        self.metadata_file = None
        self.receivers = None

        # Validate that all sirens have the same frequency grid
        self._validate_siren_frequencies()
        
        # Store universal frequency grid (all sirens have the same)
        self.frequencies = self.siren_list[0].source_levels[0, :]
        
        # Select acoustic model
        self.model_name = parameters.get('acoustic_model', 'ISO9613')
        if self.model_name == 'ISO9613':
            self.model = ISO9613
        elif self.model_name == 'Nord2000':
            self.model = Nord2000
        else:
            raise ValueError(f"Unknown acoustic model: {self.model_name}")
        
        print(f"\n{'='*70}")
        print(f"CALCULATION JOB INITIALIZED")
        print(f"{'='*70}")
        print(f"  Sirens: {len(self.siren_list)}")
        print(f"  Model: {self.model_name}")
        print(f"  Mode: {parameters.get('contour_mode', 'individual')}")
        print(f"  Frequencies: {self.frequencies} Hz")
        print(f"{'='*70}\n")
    
    # =========================================================================
    # MAIN EXECUTION
    # =========================================================================
    
    def execute(self, user_locations: Optional[List[Dict]] = None,
            cancel_check=None,
            siren_callback=None,
            point_callback=None) -> List[Receiver]:
        """
        Execute complete calculation workflow.

        Automatically performs:
        1. Acoustic calculations
        2. Contour generation
        3. Metadata saving

        Args:
            user_locations: Optional list of user-defined locations:
                [{'lat': 35.77, 'lon': -78.63, 'z_agl': 1.4, 'name': 'Hospital'}, ...]
            cancel_check: Optional function() -> bool — return True to abort.
            siren_callback: Optional function(index: int, total: int, name: str)
                            Called just before each siren's calculation begins.
                            index is 1-based.
            point_callback: Optional function(current: int, total: int)
                            Called periodically during receiver calculation so
                            the GUI can update its progress bar.

        Returns:
            List of all Receiver objects with calculated results

        Raises:
            CalculationCancelledException: If user cancels the calculation
        """
        # Store callbacks as instance variables
        self._cancel_check = cancel_check
        self._siren_callback = siren_callback
        self._point_callback = point_callback

        # One id for this whole run, generated up front so _generate_contours()
        # can stamp it into every contour filename it writes (see that
        # method) and save_metadata() can reuse the same id rather than
        # minting a second one - keeps a run's metadata file and its
        # contour file(s) sharing one filename suffix, and more importantly
        # stops two different runs for the same siren/mode/metric (e.g. the
        # same siren recalculated under different Nord2000 lapse-rate
        # settings) from silently overwriting each other's contour file on
        # disk, which is what used to happen: _generate_contours() named
        # files purely by siren+metric with no run-specific component, so
        # "Store Current Result" afterward was storing a path into a file
        # that a later run could - and did - overwrite out from under it.
        # Reported by Bruce 2026-10-28: three stored Nord2000 lapse-rate
        # layers (positive/negative/zero) all exported identical to
        # whichever run had been calculated last.
        import uuid
        self.calc_id = str(uuid.uuid4())

        mode = self.parameters.get('contour_mode', 'individual')
        
        # Execute calculations based on mode
        if mode == 'individual':
            self.receivers = self._execute_individual(user_locations)
        elif mode in ['combined_max', 'combined_sum']:
            self.receivers = self._execute_combined(user_locations)
        elif mode == 'none':
            self.receivers = self._execute_validation_only(user_locations)
        else:
            raise ValueError(f"Unknown contour mode: {mode}")
        
        # 2. Generate contours (if applicable)
        if mode != 'none':
            print(f"\n{'='*70}")
            print("GENERATING CONTOURS")
            print(f"{'='*70}")
            self._generate_contours()
        
        # 3. Save metadata - into the same folder the contours went into,
        # so the two travel together (see save_metadata).
        print(f"\n{'='*70}")
        print("SAVING METADATA")
        print(f"{'='*70}")
        self.save_metadata(self.parameters.get('output_dir', 'contours'))

        # 4. Save the 100ft validation report - a per-siren spot check
        # against rated source levels, regenerated (overwritten) every run.
        print(f"\n{'='*70}")
        print("SAVING 100FT VALIDATION REPORT")
        print(f"{'='*70}")
        self.save_validation_report()

        # 5. Save analysis point results (if any were supplied via
        # user_locations) - colocated with this run's contours/metadata,
        # not overwritten each run like the validation report above, since
        # these are a real deliverable rather than a quick sanity check.
        print(f"\n{'='*70}")
        print("SAVING ANALYSIS POINT RESULTS")
        print(f"{'='*70}")
        self.save_analysis_point_report(self.parameters.get('output_dir', 'contours'))

        print(f"\n{'='*70}")
        print("CALCULATION COMPLETE")
        print(f"{'='*70}\n")

        return self.receivers

    def save_metadata(self, output_dir='.'):
        """
        Save a human-readable forensic-trail metadata file for this
        calculation run: every input that went into the generated
        contours - siren source spectra (the actual levels, not just a
        filename reference), all calculation parameters, and where the
        terrain/impedance data came from (data source + bounds + the exact
        cached raster files used, not a full per-pixel/per-receiver dump -
        those live in the referenced raster/terrain files themselves).

        Args:
            output_dir: Directory to save metadata file - normally the same
                folder the contours were written to (see execute()), so the
                two travel together.

        Returns:
            Path to saved metadata file
        """
        import json
        import uuid
        from datetime import datetime
        import os
        import platform
        import sys

        # Reuse the id execute() generated up front (shared with the
        # contour filenames _generate_contours() just wrote) rather than
        # minting a fresh, unrelated one here.
        calc_id = getattr(self, 'calc_id', None) or str(uuid.uuid4())
        timestamp = datetime.now().isoformat()

        metadata = {
            'calculation_id': calc_id,
            'timestamp': timestamp,
            'version': '2.0.0',
            'acoustic_model': self.parameters.get('acoustic_model', 'ISO9613'),
            'parameters': self.parameters,
            'sirens': [
                {
                    'id': s.id,
                    'name': s.name,
                    'lat': s.lat,
                    'lon': s.lng,
                    'height_m': s.height_m,
                    'siren_type': getattr(s, 'siren_type', 'Unknown'),
                    'source_levels': {
                        'frequencies_hz': [float(v) for v in s.source_levels[0, :]],
                        'levels_db': [float(v) for v in s.source_levels[1, :]],
                    },
                } for s in self.siren_list
            ],
            'terrain_and_impedance_data': self._describe_data_sources(),
            'system': {
                'platform': platform.platform(),
                'python_version': sys.version,
            }
        }

        # Save to file
        filename = f"calculation_metadata_{calc_id[:8]}.json"
        filepath = os.path.join(output_dir, filename)

        with open(filepath, 'w') as f:
            json.dump(metadata, f, indent=2)

        self.metadata_file = filepath
        print(f"  ✓ Metadata saved to: {filepath}")

        return filepath

    def _describe_data_sources(self):
        """
        Summarizes where the terrain (elevation) and impedance data used in
        this calculation came from: the study area's bounds, the raw
        source (API endpoint + native resolution) it was fetched from, and
        the specific cached raster file(s) actually used - a forensic
        pointer back to the exact data, not a dump of every pixel/sample.
        """
        import os
        from datetime import datetime

        sa = self.study_area

        def describe_raster(raster_key):
            raster = sa.rasters.get(raster_key)
            if raster is None:
                return None
            bounds = raster.get('bounds')
            resolution = raster.get('resolution')
            return {
                'cached_file': raster.get('file_path'),
                'resolution_m': list(resolution) if resolution is not None else None,
                'shape_px': list(raster.get('shape')) if raster.get('shape') is not None else None,
                'crs': str(raster.get('crs')) if raster.get('crs') is not None else None,
                'bounds': {
                    'left': bounds.left, 'bottom': bounds.bottom,
                    'right': bounds.right, 'top': bounds.top,
                } if bounds is not None else None,
            }

        lookup_csv = os.path.join('helper_files', sa._impedance_preset_csv_filename())
        impedance_keys = [k for k in ('IMP', 'IMP_NORD2000') if k in sa.rasters]

        lookup_table = None
        if os.path.exists(lookup_csv):
            import csv
            with open(lookup_csv, encoding='utf-8-sig', newline='') as f:
                lookup_table = list(csv.DictReader(f))

        return {
            'study_area_bounds_lon_lat': {
                'lower_left': list(sa.lower_left),
                'upper_right': list(sa.upper_right),
            },
            'elevation': {
                'provider': 'USGS 3DEP',
                'endpoint': getattr(sa.elevation_fetcher, 'base_url', None),
                'native_resolution_m': getattr(sa.elevation_fetcher, 'resolution_m', None),
                'raster': describe_raster('ELV'),
            },
            'land_cover': {
                'provider': 'USGS NLCD (MRLC)',
                'endpoint': getattr(sa.nlcd_fetcher, 'base_url', None),
                'native_resolution_m': getattr(sa.nlcd_fetcher, 'resolution_m', None),
            },
            'impedance_lookup_table': {
                'preset_name': sa.impedance_preset,
                'file': lookup_csv,
                'last_modified': (
                    datetime.fromtimestamp(os.path.getmtime(lookup_csv)).isoformat()
                    if os.path.exists(lookup_csv) else None
                ),
                # Full NLCD code -> (G, Rayls, Description) table embedded
                # directly (not just a file pointer) - small enough (~30
                # rows) to be a self-contained forensic record even if the
                # preset file is later edited or deleted.
                'table': lookup_table,
            },
            'impedance_rasters': {
                key: describe_raster(key) for key in impedance_keys
            },
        }

    def save_validation_report(self, output_dir='helper_files', filename='Received_Levels_100ft.csv'):
        """
        Write a single CSV showing each siren's received 1/3 octave band
        levels at the 100ft validation receiver (see
        _create_validation_receiver()) - a quick spot check of the
        calculation against each siren's rated source levels. Overwrites
        the same file every run (not one-per-run like save_metadata),
        since this is meant to reflect only the most recent calculation.

        Args:
            output_dir: Directory to save the report to.
            filename: Fixed filename - always the same, so this always
                overwrites rather than accumulating one file per run.

        Returns:
            Path to the saved report, or None if no validation receivers
            were found (e.g. execute() raised before finishing a mode).
        """
        import csv
        import os
        from datetime import datetime

        validation_receivers = [
            r for r in (self.receivers or [])
            if r.id and r.id.startswith('validation_') and r.spectrum is not None
        ]
        if not validation_receivers:
            print("  No validation receivers with results - skipping report")
            return None

        # All receivers share the same frequency grid (validated in __init__).
        frequencies = validation_receivers[0].frequencies
        if frequencies is None:
            frequencies = self.frequencies

        os.makedirs(output_dir, exist_ok=True)
        filepath = os.path.join(output_dir, filename)

        with open(filepath, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([
                f"Generated {datetime.now().isoformat()} | "
                f"Acoustic Model: {self.parameters.get('acoustic_model', 'ISO9613')} | "
                f"Reference distance: 100 ft (30.48 m)"
            ])
            writer.writerow(
                ['Siren Name'] + [f"{f:g} Hz" for f in frequencies] + ['dBA', 'dBC']
            )
            for r in validation_receivers:
                siren_name = r.name[:-len(' Validation')] if r.name and r.name.endswith(' Validation') else r.name
                writer.writerow(
                    [siren_name]
                    + [f"{v:.1f}" for v in r.spectrum]
                    + [f"{r.dBA:.1f}" if r.dBA is not None else '',
                       f"{r.dBC:.1f}" if r.dBC is not None else '']
                )

        print(f"  ✓ Validation report saved to: {filepath}")
        return filepath

    def save_analysis_point_report(self, output_dir='.', filename='Analysis_Point_Results.csv'):
        """
        Write a CSV of every user-defined analysis point's results (dBA/dBC/
        dBZ and the full 1/3 octave band spectrum), alongside its location
        and AGL height - see execute()'s 'user_locations' parameter.

        In individual mode each named point gets one Receiver per siren
        (see _execute_individual()'s per-siren duplication), so this writes
        one row per (point, siren) pair with a Siren column identifying
        which; in combined mode there's a single shared Receiver per point,
        so one row per point.

        Unlike save_validation_report() (a fixed-filename sanity check that
        overwrites every run), this is colocated with that run's own
        contours/metadata under output_dir, since analysis-point results
        are a real deliverable, not a quick spot check.

        Args:
            output_dir: Directory to save the report to (normally the same
                folder this run's contours/metadata went into).
            filename: Fixed filename within output_dir.

        Returns:
            Path to the saved report, or None if no analysis points had
            results (e.g. no user_locations were supplied this run).
        """
        import csv
        import os
        from datetime import datetime

        analysis_receivers = [
            r for r in (self.receivers or [])
            if r.name is not None and not (r.id and r.id.startswith('validation_'))
            and r.spectrum is not None
        ]
        if not analysis_receivers:
            print("  No analysis point receivers with results - skipping report")
            return None

        frequencies = analysis_receivers[0].frequencies
        if frequencies is None:
            frequencies = self.frequencies

        mode = self.parameters.get('contour_mode', 'individual')
        # In individual mode, each point's Receiver.id embeds the siren's id
        # (see _execute_individual()) - resolve that back to a readable name.
        siren_id_to_name = {s.id: s.name for s in self.siren_list}

        def resolve_siren_name(receiver):
            if mode != 'individual' or not receiver.id:
                return ''
            for siren_id, siren_name in siren_id_to_name.items():
                if receiver.id == f"{receiver.name}_{siren_id}":
                    return siren_name
            return ''

        os.makedirs(output_dir, exist_ok=True)
        filepath = os.path.join(output_dir, filename)

        with open(filepath, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([
                f"Generated {datetime.now().isoformat()} | "
                f"Acoustic Model: {self.parameters.get('acoustic_model', 'ISO9613')} | "
                f"Contour Mode: {mode}"
            ])
            header = ['Point Name']
            if mode == 'individual':
                header.append('Siren')
            header += (['Latitude', 'Longitude', 'AGL Height (m)']
                       + [f"{f:g} Hz" for f in frequencies]
                       + ['dBA', 'dBC', 'dBZ'])
            writer.writerow(header)

            for r in analysis_receivers:
                row = [r.name]
                if mode == 'individual':
                    row.append(resolve_siren_name(r))
                row += [f"{r.lat:.6f}", f"{r.lon:.6f}", f"{r.z_agl:.2f}"]
                row += [f"{v:.1f}" for v in r.spectrum]
                row += [
                    f"{r.dBA:.1f}" if r.dBA is not None else '',
                    f"{r.dBC:.1f}" if r.dBC is not None else '',
                    f"{r.dBZ:.1f}" if r.dBZ is not None else '',
                ]
                writer.writerow(row)

        print(f"  ✓ Analysis point results saved to: {filepath}")
        return filepath

    def _generate_contours(self):
        """Generate contour files using ContourLogic module."""
        from ContourLogic import create_contour
        import os
        
        mode = self.parameters.get('contour_mode', 'individual')
        contour_levels = self.parameters.get('contour_levels', [60, 70, 80, 90, 100])
        level_colors = self.parameters.get('level_colors')
        metric = self.parameters.get('metric', 'dBC')
        output_dir = self.parameters.get('output_dir', 'contours')

        # Acres -> m^2 for ContourLogic.filter_small_features. Only the
        # per-siren/combined contours get filtered - the FEMA contour below
        # deliberately does not (compliance needs the raw 60/70 dBC shape).
        smallest_feature_acres = self.parameters.get('smallest_feature_acres', 0.0)
        min_feature_area_m2 = float(smallest_feature_acres) * 4046.86

        os.makedirs(output_dir, exist_ok=True)

        # Stamps every file this run writes with the same id save_metadata()
        # uses (self.calc_id, set in execute()) - see execute()'s comment
        # for why: without a run-unique component, re-running the same
        # siren/mode/metric combo (e.g. a different Nord2000 lapse rate)
        # silently overwrote the previous run's contour file.
        run_suffix = getattr(self, 'calc_id', '')[:8] or 'norunid'

        if mode == 'individual':
            # Use the per-siren receiver mapping
            for siren in self.siren_list:
                # Get receivers for THIS siren from the stored mapping
                if not hasattr(self, 'receivers_by_siren') or siren.id not in self.receivers_by_siren:
                    print(f"  ⚠️  No receivers found for {siren.name}, skipping")
                    continue
                
                # Filter grid receivers only (exclude validation/user)
                siren_receivers = [
                    r for r in self.receivers_by_siren[siren.id]
                    if r.name is None
                ]
                
                if not siren_receivers:
                    print(f"  ⚠️  No grid receivers for {siren.name}, skipping contour")
                    continue
                
                # Generate filename
                safe_name = siren.name.replace(' ', '_').replace('/', '_')
                output_path = os.path.join(output_dir, f"{safe_name}_{metric}_{run_suffix}.geojson")
                
                # Create contour
                contour = create_contour(
                    receivers=siren_receivers,
                    output_path=output_path,
                    contour_levels=contour_levels,
                    metric=metric,
                    siren_id=siren.id,
                    siren_name=siren.name,
                    contour_type='individual',
                    level_colors=level_colors,
                    min_feature_area_m2=min_feature_area_m2
                )
                
                siren.contour_file_path = output_path
                print(f"  ✓ {siren.name}: {contour.num_features} features → {output_path}")
            
            print(f"\n  Generated {len(self.siren_list)} individual contour files")
        
        elif mode in ['combined_max', 'combined_sum']:
            # Combined mode: use ALL grid receivers
            grid_receivers = [r for r in self.receivers if r.name is None]
            
            if not grid_receivers:
                print(f"  ⚠️  No grid receivers, skipping contour generation")
                return
            
            output_path = os.path.join(output_dir, f"combined_{metric}_{run_suffix}.geojson")

            self.combined_contour = create_contour(
                receivers=grid_receivers,
                output_path=output_path,
                contour_levels=contour_levels,
                metric=metric,
                siren_id=None,
                siren_name="Combined",
                contour_type=mode,
                level_colors=level_colors,
                min_feature_area_m2=min_feature_area_m2
            )

            print(f"  ✓ Combined: {self.combined_contour.num_features} features → {output_path}")

            # FEMA compliance requires exactly 60/70 dBC regardless of what the
            # user chose to display, so it always gets its own dedicated
            # contour generated from the same receiver grid - see
            # FEMA_vector_analysis.py's load_acoustic_contour_from_geojson().
            fema_output_path = os.path.join(output_dir, f"combined_fema_{metric}_{run_suffix}.geojson")

            self.fema_contour = create_contour(
                receivers=grid_receivers,
                output_path=fema_output_path,
                contour_levels=[60.0, 70.0],
                metric=metric,
                siren_id=None,
                siren_name="FEMA",
                contour_type=mode
            )

            print(f"  ✓ FEMA (60/70 dBC): {self.fema_contour.num_features} features → {fema_output_path}")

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
        self.receivers_by_siren = {}

        for siren_idx, siren in enumerate(self.siren_list, 1):
            # Notify GUI: new siren starting
            if self._siren_callback:
                self._siren_callback(siren_idx, len(self.siren_list), siren.name)

            # Early cancel check between sirens
            if self._cancel_check and self._cancel_check():
                raise CalculationCancelledException("Calculation cancelled by user")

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
            
            # 4. Calculate grid + user receivers over the real terrain
            print(f"\n  Calculating acoustic levels...")
            non_validation_receivers = grid + user_receivers
            self._calculate(siren, non_validation_receivers)

            # 4b. Calculate the validation receiver separately, over flat
            # reference ground (see _create_validation_receiver) - not the
            # real terrain used above.
            flat_study_area = self._make_flat_reference_study_area(siren)
            self._calculate(siren, [validation], study_area=flat_study_area)

            # 5. Combine all receivers for this siren
            siren_receivers = non_validation_receivers + [validation]

            # 6. Store mapping for contour generation
            self.receivers_by_siren[siren.id] = siren_receivers

            # 7. Collect all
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
        
        grid_lats = np.array([r.lat for r in grid])
        grid_lons = np.array([r.lon for r in grid])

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
            # Notify GUI: new siren starting
            if self._siren_callback:
                self._siren_callback(i, len(self.siren_list), siren.name)

            # Early cancel check between sirens
            if self._cancel_check and self._cancel_check():
                raise CalculationCancelledException("Calculation cancelled by user")

            print(f"\n  [{i}/{len(self.siren_list)}] Calculating {siren.name}...")
            
            # Calculate grid + user receivers (these accumulate)
            max_dist_m = self.parameters.get('calc_distance_m', float('inf'))
            R = 6_371_000  # Earth radius in meters
            dlat = np.radians(grid_lats - siren.lat)
            dlon = np.radians(grid_lons - siren.lng)
            a = (np.sin(dlat/2)**2 +
                np.cos(np.radians(siren.lat)) * np.cos(np.radians(grid_lats)) *
                np.sin(dlon/2)**2)
            distances = 2 * R * np.arcsin(np.sqrt(a))
            mask = distances <= max_dist_m
            in_range = [r for r, keep in zip(grid, mask) if keep]
            skipped = len(grid) - len(in_range)
            print(f"    {siren.name}: {len(in_range):,} receivers in range, {skipped:,} skipped")
            self._calculate(siren, in_range + user_receivers)

            # Calculate validation for THIS siren only (no accumulation),
            # over flat reference ground (see _create_validation_receiver).
            val_receiver = validation_receivers[i - 1]
            flat_study_area = self._make_flat_reference_study_area(siren)
            self._calculate(siren, [val_receiver], study_area=flat_study_area)
        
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
        
        # 1. Create and calculate validation receivers, over flat reference
        # ground (see _create_validation_receiver).
        print(f"\n  Creating validation receivers...")
        for siren in self.siren_list:
            validation = self._create_validation_receiver(siren)
            flat_study_area = self._make_flat_reference_study_area(siren)
            self._calculate(siren, [validation], study_area=flat_study_area)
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
    
    def _calculate(self, siren, receivers: List[Receiver], study_area=None):
        """
        Core calculation routine for one siren and a set of receivers.

        Args:
            siren: Siren object
            receivers: List of Receiver objects to calculate
            study_area: Terrain/impedance source to use - defaults to
                self.study_area (the real terrain). Validation receivers
                pass a _FlatReferenceStudyArea instead (see
                _make_flat_reference_study_area) to get an idealized,
                flat/soft reference measurement instead of whatever real
                terrain happens to be near this siren.
        """
        study_area = study_area if study_area is not None else self.study_area
        total = len(receivers)

        # Check for cancellation before starting expensive work
        if self._cancel_check and self._cancel_check():
            raise CalculationCancelledException("Calculation cancelled by user")

        # 1. Create propagation paths (vectorized)
        paths = PropagationPaths(siren, receivers, study_area, n_samples=100)
        paths.precompute_all(
            include_foliage=self.parameters.get('foliage_enabled', False),
            foliage_threshold_pct=self.parameters.get('foliage_threshold_pct', 70.0)
        )

        # Check again after the longest single blocking call
        if self._cancel_check and self._cancel_check():
            raise CalculationCancelledException("Calculation cancelled by user")

        # 2. Universal attenuations
        universal = calculate_universal_attenuations(
            paths,
            self.frequencies,
            self.parameters
        )
        Adiv = universal['divergence']
        Aatm = universal['atmospheric']

        # 3. Model-specific attenuations
        if self.model_name == 'Nord2000':
            # CallNord returns one combined ground+screening+meteorological
            # term as SPL relative to free field (per compro21.for's own
            # doc comment), not as an attenuation - negative means quieter
            # than free field (real screening loss, e.g. an intervening
            # ridge), positive means louder (constructive interference).
            # There's no separate ground-vs-screening split the way
            # ISO 9613-2 has, so the whole term is treated as Ascreen and
            # SUBTRACTED below to convert it into the same "more positive =
            # more total loss" convention Adiv/Aatm/A_total already use.
            #
            # Nord2000.calculate_excess_attenuation() requires the full
            # 25 Hz-10 kHz grid regardless of which bands this siren
            # actually has (see Nord2000_full_band_grid_fix.md /
            # Nord2000.SOURCE_FREQUENCIES) - the vendor code treats each
            # band's list position as its absolute frequency, so a
            # shorter or differently-starting list silently miscalculates
            # refraction-dependent terms. Levels don't matter to that
            # call (only frequencies get written to the deck), so this
            # placeholder spectrum's level row is never read.
            siren_frequencies = siren.source_levels[0, :]
            full_grid_source_levels = np.vstack([
                Nord2000.SOURCE_FREQUENCIES,
                np.zeros_like(Nord2000.SOURCE_FREQUENCIES),
            ])
            Ascreen_full = self.model.calculate_excess_attenuation(
                paths, full_grid_source_levels, self.parameters
            )  # shape (n_receivers, 27)

            # Map back down to this siren's own bands by frequency (not
            # list position) - every siren's declared bands must be an
            # exact subset of Nord2000.SOURCE_FREQUENCIES.
            band_indices = np.searchsorted(Nord2000.SOURCE_FREQUENCIES, siren_frequencies)
            if not np.allclose(Nord2000.SOURCE_FREQUENCIES[band_indices], siren_frequencies, rtol=1e-6):
                raise ValueError(
                    f"Siren '{siren.name}' uses frequency bands that aren't on "
                    f"Nord2000's 25 Hz-10 kHz 1/3-octave grid: {siren_frequencies}"
                )
            Ascreen = Ascreen_full[:, band_indices]

            Amisc = np.zeros_like(Ascreen)
            A_total = Adiv + Aatm - Ascreen + Amisc
        else:
            Agr = self.model.calculate_ground_attenuation(paths, siren.source_levels, self.parameters)
            Ascreen_raw = self.model.calculate_screening(paths, siren.source_levels, self.parameters)
            Amisc = self.model.calculate_miscellaneous(paths, siren.source_levels, self.parameters)

            # Apply ISO 9613-2 screening combination: Abar = max(0, Dz - Agr)
            # only when Agr > 0 - per ISO/TR 17534-3:2015 5.5, this formula
            # must NOT be applied with Agr < 0 (reflecting ground), since
            # subtracting a negative Agr would inflate Abar and "dupe a
            # barrier attenuation" that isn't real. When Agr <= 0, Abar is
            # just max(0, Dz). Same rule for both 1996 and 2024 (the 2024
            # spec's A_bar combining step is unchanged from 1996).
            Ascreen = np.where(Agr > 0,
                                np.maximum(0, Ascreen_raw - Agr),
                                np.maximum(0, Ascreen_raw))

            # 4. Total attenuation
            A_total = Adiv + Aatm + Agr + Ascreen + Amisc

        # 5. Received levels. Directional sirens (siren.is_directional,
        # with a facing_deg set) get their own source spectrum per
        # receiver, interpolated from the directivity table by each
        # receiver's angle relative to the siren's facing direction
        # (paths.bearing_deg, already computed above, minus facing_deg).
        # Omnidirectional sirens, and directional ones with no facing_deg
        # recorded yet, fall back to broadcasting the single on-axis
        # spectrum to every receiver, same as before.
        if siren.is_directional and siren.facing_deg is not None:
            relative_angles = (paths.bearing_deg - siren.facing_deg) % 360.0
            source_spectrum_per_receiver = interpolate_directivity(
                siren.directivity_table, siren.directivity_angles, relative_angles
            )
            received_levels = source_spectrum_per_receiver - A_total
        else:
            source_spectrum = siren.source_levels[1, :]
            received_levels = source_spectrum[np.newaxis, :] - A_total

        # 6. Pre-calculate meteorological correction (vectorized).
        # This is an ISO 9613-2-specific long-term correction - skip it for
        # Nord2000, which already models meteorology directly (wind, dtdz,
        # turbulence) inside the DLL call. Applying both would double-count it.
        if self.model_name == 'Nord2000':
            Cmet_array = np.zeros(total)
        else:
            C0 = self.parameters.get('meteorological_factor', 0)
            src_hgt = paths.source.height_m
            rec_heights = np.array([r.z_agl for r in receivers])
            threshold_distances = 10 * (src_hgt + rec_heights)
            Cmet_array = np.where(
                paths.horizontal_distances <= threshold_distances,
                0,
                C0 * (1 - threshold_distances / paths.horizontal_distances)
            )

        # 7. Store results in receivers
        # Report progress and check cancellation every 500 receivers.
        # 500 is large enough to keep overhead negligible on big grids,
        # but small enough to give ~sub-second cancel response times.
        PROGRESS_INTERVAL = 500
        for i, receiver in enumerate(receivers):
            if i % PROGRESS_INTERVAL == 0:
                if self._cancel_check and self._cancel_check():
                    raise CalculationCancelledException("Calculation cancelled by user")
                if self._point_callback:
                    self._point_callback(i, total)

            new_spectrum = received_levels[i, :]

            contour_mode = self.parameters.get('contour_mode')

            if contour_mode == 'combined_sum' and receiver.spectrum is not None:
                # Energy sum across sirens - "what would a mic actually measure
                # with every siren sounding at once".
                receiver.spectrum = 10 * np.log10(
                    10**(receiver.spectrum/10) + 10**(new_spectrum/10)
                )
            elif contour_mode == 'combined_max' and receiver.spectrum is not None:
                # Per-band maximum across sirens - "which single siren dominates
                # here", not an energy combination. Previously this branch was
                # unreachable (both combined modes shared the sum formula above,
                # so combined_max silently behaved identically to combined_sum -
                # fixed 2026-09-13, see TODO.txt).
                receiver.spectrum = np.maximum(receiver.spectrum, new_spectrum)
            else:
                receiver.spectrum = new_spectrum.copy()

            receiver.frequencies = self.frequencies

            from Weightings import calculate_dBA, calculate_dBC, calculate_dBZ
            dBC_uncorrected = calculate_dBC(receiver.spectrum)
            dBA_uncorrected = calculate_dBA(receiver.spectrum)
            dBZ_uncorrected = calculate_dBZ(receiver.spectrum)

            receiver.dBC = dBC_uncorrected - Cmet_array[i]
            receiver.dBA = dBA_uncorrected - Cmet_array[i]
            receiver.dBZ = dBZ_uncorrected - Cmet_array[i]

        # Final progress tick so the bar reaches 100% for this siren
        if self._point_callback:
            self._point_callback(total, total)
    
    # =========================================================================
    # HELPER METHODS
    # =========================================================================
    
    def _validate_siren_frequencies(self):
        """
        Ensure all sirens have matching frequency arrays.
        
        All sirens must use the standard third-octave frequency grid.
        If a siren doesn't produce sound at a certain frequency, that band
        should be set to -999 dB in the source data.
        
        Raises:
            ValueError: If frequency arrays don't match standard
        """
        if len(self.siren_list) < 2:
            # Single siren - just validate against standard
            siren_freqs = self.siren_list[0].source_levels[0, :]
            
            if len(siren_freqs) != len(STANDARD_FREQUENCIES):
                raise ValueError(
                    f"Siren frequency array length mismatch:\n"
                    f"  {self.siren_list[0].name}: {len(siren_freqs)} bands\n"
                    f"  Expected: {len(STANDARD_FREQUENCIES)} bands\n"
                    f"All sirens must use standard third-octave frequencies:\n"
                    f"  {STANDARD_FREQUENCIES}"
                )
            
            if not np.allclose(siren_freqs, STANDARD_FREQUENCIES, rtol=1e-5):
                raise ValueError(
                    f"Frequency mismatch:\n"
                    f"  {self.siren_list[0].name}: {siren_freqs} Hz\n"
                    f"  Expected: {STANDARD_FREQUENCIES} Hz\n"
                    f"All sirens must use standard third-octave frequencies."
                )
            
            print(f"✓ Frequency validation passed")
            print(f"  Siren uses standard grid: {STANDARD_FREQUENCIES} Hz")
            return
        
        # Multiple sirens - validate all match
        reference_freqs = self.siren_list[0].source_levels[0, :]
        reference_name = self.siren_list[0].name
        
        # First siren must match standard
        if len(reference_freqs) != len(STANDARD_FREQUENCIES):
            raise ValueError(
                f"Frequency array length mismatch:\n"
                f"  {reference_name}: {len(reference_freqs)} bands\n"
                f"  Expected: {len(STANDARD_FREQUENCIES)} bands\n"
                f"All sirens must use standard third-octave frequencies."
            )
        
        if not np.allclose(reference_freqs, STANDARD_FREQUENCIES, rtol=1e-5):
            raise ValueError(
                f"Frequency mismatch:\n"
                f"  {reference_name}: {reference_freqs} Hz\n"
                f"  Expected: {STANDARD_FREQUENCIES} Hz"
            )
        
        # All other sirens must match first siren
        for siren in self.siren_list[1:]:
            siren_freqs = siren.source_levels[0, :]
            
            if len(reference_freqs) != len(siren_freqs):
                raise ValueError(
                    f"Frequency array length mismatch:\n"
                    f"  {reference_name}: {len(reference_freqs)} bands\n"
                    f"  {siren.name}: {len(siren_freqs)} bands\n"
                    f"All sirens must have the same frequency grid."
                )
            
            if not np.allclose(reference_freqs, siren_freqs, rtol=1e-5):
                raise ValueError(
                    f"Frequency mismatch:\n"
                    f"  {reference_name}: {reference_freqs} Hz\n"
                    f"  {siren.name}: {siren_freqs} Hz\n"
                    f"All sirens must have identical frequency arrays."
                )
        
        print(f"✓ Frequency validation passed")
        print(f"  All {len(self.siren_list)} sirens use standard grid: {reference_freqs} Hz")
    
    def _create_validation_receiver(self, siren) -> Receiver:
        """
        Create a validation receiver at reference distance from siren.

        An ANSI S12.14-style idealized free-field reference point: 100 feet
        (30.48m) due east of the siren, at exactly the same MSL height as
        the siren (not a pedestrian ear-height receiver). Always calculated
        over flat, constant reference ground (see
        _make_flat_reference_study_area / _FlatReferenceStudyArea), not the
        real terrain/impedance near this siren - so z_agl is simply the
        siren's own height (with flat ground under both, that alone makes
        receiver MSL == siren MSL).

        Args:
            siren: Siren object

        Returns:
            Receiver object positioned for validation
        """
        ref_distance_m = 30.48  # 100 feet

        # Calculate position 100 feet due east
        siren_point = Point(siren.lat, siren.lng)
        test_location = geodesic(meters=ref_distance_m).destination(siren_point, 90)

        return Receiver(
            lat=test_location.latitude,
            lon=test_location.longitude,
            z_agl=siren.height_m,
            name=f"{siren.name} Validation",
            id=f"validation_{siren.id}"
        )

    def _make_flat_reference_study_area(self, siren) -> _FlatReferenceStudyArea:
        """
        Build the flat/soft reference ground stand-in for siren's
        validation receiver (see _FlatReferenceStudyArea). Flat elevation
        is pinned to the siren's own real ground elevation (from the real
        study area), so MSL numbers stay physically sensible - only the
        local relief and ground type between siren and the validation
        point are idealized away, not the site's general elevation.
        """
        siren_ground_elev = self.study_area.get_value_at_point(siren.lat, siren.lng, 'ELV', interpolate=True)
        return _FlatReferenceStudyArea(siren_ground_elev)