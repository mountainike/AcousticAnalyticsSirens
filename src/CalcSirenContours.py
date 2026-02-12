import math
import numpy as np
import DivAtten
import GroundAtten
import ScreeningAtten
import AtmoAtten
import csv
import RectangularGrid
import CombinedContourClass
from typing import List
from SirenClass import Siren, AnalysisPoint, AcousticResult
from geopy.distance import geodesic
from geopy.point import Point
from StudyArea_class import StudyArea
from weightings import (AWeight, CWeight)
from ContourLogic import generate_siren_contours as contourOut
from PyQt6.QtCore import QObject, pyqtSignal

# Conversion factor (Feet to Meters)
FEET_TO_METERS = 0.3048
ref_dist = 100/3.2808  #Refernce distance is 100 feet

class CalculationCancelledException(Exception):
    """Exception raised when user cancels the calculation."""
    pass


def create_test_point(siren: Siren, study_area, ref_dist_meters: float) -> AnalysisPoint:
    """
    Creates a test point at the reference distance (100 feet) from the siren,
    placed at the same MSL (Mean Sea Level) height as the siren.
    
    The test point is placed due east of the siren for simplicity, but the direction
    doesn't matter since we're only validating source levels.
    
    Args:
        siren: The Siren object
        study_area: StudyArea object with elevation data
        ref_dist_meters: Reference distance in meters (typically 100 feet = 30.48m)
    
    Returns:
        AnalysisPoint: (lat, lon, Z_AGL) where Z_AGL is adjusted to maintain
                       the same MSL height as the siren
    """
    # Create point at reference distance due east (90 degrees bearing)
    siren_point = Point(siren.lat, siren.lng)
    test_location = geodesic(meters=ref_dist_meters).destination(siren_point, 90)
    
    # Get ground elevation at test point
    test_ground_elev_m = study_area.get_value_at_point(test_location.latitude, test_location.longitude, 'ELV')
    
    # Get ground elevation at siren location
    siren_ground_elev_m = study_area.get_value_at_point(siren.lat, siren.lng, 'ELV')
    
    # Calculate siren's MSL height
    siren_msl = siren_ground_elev_m + siren.height_m
    
    # Calculate required Z_AGL at test point to match siren's MSL
    test_z_agl = siren_msl - test_ground_elev_m
    
    print(f"  Test point created at {ref_dist_meters:.1f}m:")
    print(f"    Siren MSL: {siren_msl:.1f}m (ground: {siren_ground_elev_m:.1f}m + height: {siren.height_m:.1f}m)")
    print(f"    Test point MSL: {siren_msl:.1f}m (ground: {test_ground_elev_m:.1f}m + AGL: {test_z_agl:.1f}m)")
    
    return (test_location.latitude, test_location.longitude, test_z_agl)


def calculate_single_point(
    siren: Siren,
    receiver_point: AnalysisPoint,
    study_area,
    Aatm_per_meter: np.ndarray,
    src_hgt: float,
    C0: float,
    ref_dist: float = 100/3.2808
) -> AcousticResult:
    """
    Calculates acoustic levels (dBA, dBC) for a single receiver point WITHOUT pre-computed data.
    
    This function is designed for standalone points like the test point, where we don't have
    pre-computed arrays. For grid calculations, the inline loop is more efficient.
    
    Args:
        siren: The Siren object with source levels
        receiver_point: (lat, lon, Z_AGL) of the receiver
        study_area: StudyArea object for terrain/impedance data
        Aatm_per_meter: Atmospheric attenuation per meter for each frequency band
        src_hgt: Source height in meters
        C0: Meteorological factor
        ref_dist: Reference distance for divergence calculation (default 100 feet in meters)
    
    Returns:
        AcousticResult: Tuple of (dBA, dBC)
    """
    rec_lat, rec_lon, rec_hgt = receiver_point
    
    # Calculate 2D horizontal distance
    siren_point = Point(siren.lat, siren.lng)
    receiver_geopy = Point(rec_lat, rec_lon)
    dp = geodesic(siren_point, receiver_geopy).meters
    
    # Calculate 3D distance
    rec_ground_elev = study_area.get_value_at_point(rec_lat, rec_lon, 'ELV')
    siren_ground_elev = study_area.get_value_at_point(siren.lat, siren.lng, 'ELV')
    
    src_msl = siren_ground_elev + src_hgt
    rec_msl = rec_ground_elev + rec_hgt
    
    vertical_diff = src_msl - rec_msl
    distance_3d = np.sqrt(dp**2 + vertical_diff**2)
    
    # Divergence attenuation
    Adiv = 20 * np.log10(distance_3d / ref_dist)
    
    # Get line samples for this point
    num_samples = siren.NUM_SAMPLES
    distance_samples = np.linspace(0, dp, num_samples)
    
    # Sample impedance along the path using get_values_along_line
    impedance_samples = study_area.get_values_along_line(
        siren.lat, siren.lng,
        rec_lat, rec_lon,
        num_samples,
        raster_key='IMP'
    )
    
    # Sample elevation along the path
    elevation_samples = study_area.get_values_along_line(
        siren.lat, siren.lng,
        rec_lat, rec_lon,
        num_samples,
        raster_key='ELV'
    )
    
    # Ground attenuation
    Agr = np.array(GroundAtten.calcGndAtten(
        src_hgt, rec_hgt, siren.source_levels[0, :], 
        distance_samples, impedance_samples
    ))
    
    Agr = np.maximum(0, Agr)

    # Screening attenuation (terrain barriers)
    Dz = np.array(ScreeningAtten.calcScreen(
        src_hgt, rec_hgt,
        distance_samples, elevation_samples,
        siren.source_levels[0, :]
    ))
    
    # Barrier attenuation
    Abar = np.maximum(0, Dz - Agr)
    
    # Miscellaneous attenuation (currently unused)
    Amisc = np.array([0] * len(siren.source_levels[0, :]))
    
    # Atmospheric attenuation
    Aatm = np.array(Aatm_per_meter) * distance_3d
    
    # Total attenuation
    A = Adiv + Aatm + Agr + Abar + Amisc
    
    # Received level at each frequency
    received_level = siren.source_levels[1, :] - np.array(A)
    
    # Meteorological correction
    if dp <= (10 * (src_hgt + rec_hgt)):
        Cmet = 0
    else:
        Cmet = C0 * (1 - 10 * (src_hgt + rec_hgt) / dp)
    
    # Apply frequency weightings
    dBA = AWeight(received_level, siren.source_levels[0, :]) - Cmet
    dBC = CWeight(received_level, siren.source_levels[0, :]) - Cmet
    
    return (dBA, dBC)


def calculate_grid_point(
    siren: Siren,
    point_idx: int,
    Adiv: np.ndarray,
    Aatm_per_meter: np.ndarray,
    src_hgt: float,
    C0: float
) -> AcousticResult:
    """
    Calculates acoustic levels (dBA, dBC) for a grid point using pre-computed arrays.
    
    This is an optimized version that works with pre-computed distance arrays,
    line samples, etc. from the siren object.
    
    Args:
        siren: The Siren object with pre-computed data
        point_idx: Index into the analysis_points array
        Adiv: Pre-computed divergence attenuation array for all points
        Aatm_per_meter: Atmospheric attenuation per meter for each frequency band
        src_hgt: Source height in meters
        C0: Meteorological factor
    
    Returns:
        AcousticResult: Tuple of (dBA, dBC)
    """

    rec = siren.analysis_points[point_idx]
    rec_hgt = rec[2]
    dp = siren.horizontal_distances[point_idx]
    
    # Ground attenuation
    Agr = np.array(GroundAtten.calcGndAtten(
        src_hgt, rec_hgt, siren.source_levels[0, :], 
        siren.distance_samples[point_idx, :], 
        siren.impedance_line_samples[point_idx, :]
    ))
    
    Agr =  np.maximum(0, Agr)

    # Screening attenuation
    Dz = np.array(ScreeningAtten.calcScreen(
        src_hgt, rec_hgt,
        siren.distance_samples[point_idx, :],
        siren.elevation_line_samples[point_idx, :],
        siren.source_levels[0, :]
    ))
    
    # Barrier attenuation
    Abar = np.maximum(0, Dz - Agr)
    
    # Miscellaneous attenuation
    Amisc = np.array([0] * len(siren.source_levels[0, :]))
    
    # Atmospheric attenuation
    Aatm = np.array(Aatm_per_meter) * siren.distances_3d[point_idx]
    
    # Total attenuation
    A = Adiv[point_idx] + Aatm + Agr + Abar + Amisc
    
    # Received level at each frequency
    received_level = siren.source_levels[1, :] - np.array(A)
    
    # Meteorological correction
    if dp <= (10 * (src_hgt + rec_hgt)):
        Cmet = 0
    else:
        Cmet = C0 * (1 - 10 * (src_hgt + rec_hgt) / dp)
    
    # Apply frequency weightings
    dBA = AWeight(received_level, siren.source_levels[0, :]) - Cmet
    dBC = CWeight(received_level, siren.source_levels[0, :]) - Cmet
    
    return (dBA, dBC)


class ProgressSignals(QObject):
    """Signals for thread-safe progress updates."""
    # Signal: (current_siren, total_sirens, current_point, total_points)
    progress_update = pyqtSignal(int, int, int, int)
    # Signal: (message_text)
    status_update = pyqtSignal(str)
    # Signal: (success_flag, error_message)
    calculation_complete = pyqtSignal(bool, str)


def combine_siren_results(siren_list: List[Siren], mode: str, parameters: dict):
    """
    Combines acoustic results from multiple sirens sharing the same grid.
    
    Args:
        siren_list: List of Siren objects with completed calculations
        mode: 'combined_max' or 'combined_sum'
        parameters: Dictionary of calculation parameters (for storage in CombinedContour)
    
    Returns:
        A CombinedContour object with combined acoustic results
    """
    if not siren_list:
        raise ValueError("Siren list cannot be empty")
    
    # Verify all sirens have the same number of analysis points
    num_points = len(siren_list[0].analysis_points)
    for siren in siren_list:
        if len(siren.analysis_points) != num_points:
            raise ValueError("All sirens must have the same number of analysis points for combined mode")
    
    print(f"\n{'='*60}")
    print(f"Combining results from {len(siren_list)} sirens using '{mode}' method")
    print(f"  Total analysis points: {num_points:,}")
    
    # Create CombinedContour object
    from CombinedContourClass import CombinedContour
    
    source_siren_ids = [siren.id for siren in siren_list]
    combined_contour = CombinedContour(source_siren_ids, mode)
    
    # Store parameters for later filename generation
    combined_contour.parameters = parameters
    
    # Copy the analysis points from the first siren (they're all the same)
    combined_contour.analysis_points = siren_list[0].analysis_points
    
    # Initialize combined results list
    combined_contour.acoustic_results = []
    
    # Combine results point by point
    for point_idx in range(num_points):
        # Extract dBC values from all sirens at this point
        dbc_values = [siren.acoustic_results[point_idx][1] for siren in siren_list]
        dba_values = [siren.acoustic_results[point_idx][0] for siren in siren_list]
        
        if mode == 'combined_max':
            # Maximum value at each point
            combined_dbc = max(dbc_values)
            combined_dba = max(dba_values)
        
        elif mode == 'combined_sum':
            # Energy summation: 10*log10(sum(10^(dB/10)))
            combined_dbc = 10 * np.log10(sum(10**(dbc/10) for dbc in dbc_values))
            combined_dba = 10 * np.log10(sum(10**(dba/10) for dba in dba_values))
        
        else:
            raise ValueError(f"Unknown combination mode: {mode}")
        
        combined_contour.acoustic_results.append((combined_dba, combined_dbc))
    
    # Calculate statistics
    all_dbc = [result[1] for result in combined_contour.acoustic_results]
    min_dbc = min(all_dbc)
    max_dbc = max(all_dbc)
    avg_dbc = np.mean(all_dbc)
    
    print(f"  Combined dBC range: {min_dbc:.1f} to {max_dbc:.1f} (avg: {avg_dbc:.1f})")
    print(f"  CombinedContour created: {combined_contour.name} (ID: {combined_contour.id})")
    print(f"{'='*60}\n")
    
    return combined_contour


def CalcSirens(siren_list: List[Siren], parameters: dict, 
               progress_signals: ProgressSignals = None, 
               cancel_flag: callable = None,
               generate_fema_overlay=False):
    """
    Orchestrates the analysis process for a list of Siren objects.
    This function will be run in a separate QThread.

    Args:
        siren_list (List[Siren]): The list of Siren objects to analyze.
        parameters (dict): Calculation parameters from the GUI (spacing, distance, etc.).
        progress_signals (ProgressSignals): Optional signals for progress updates.
        cancel_flag (callable): Optional function that returns True if user cancelled.

    Returns:
        bool: True if calculation was successful.
        
    Raises:
        CalculationCancelledException: If user cancels the operation.
    """
    print(f"CALCULATION ENGINE STARTED: Analyzing {len(siren_list)} sirens.")

    try:
        # First, get the bounds of the study area
        if progress_signals:
            progress_signals.status_update.emit("Calculating study area boundaries...")
        
        LL_COORD, UR_COORD = get_study_area_corners(siren_list)

        # Create the study area
        if progress_signals:
            progress_signals.status_update.emit("Creating study area...")
        

        study_area = StudyArea(
            LL_COORD, 
            UR_COORD, 
            calcFoliage=False,
            calcCensus=False
            )
        
        # 1. Extract parameters from GUI inputs (converted to meters)
        polar_res_meters = parameters['grid_spacing_m'] 
        max_distance_meters = parameters['calc_distance_m'] 
        grid_height_meters = parameters['grid_height_m']    
        temp_c = parameters['temperature_c']
        relhum = parameters['relative_humidity_pct']
        atm_press = parameters['atm_pressure_kpa']
        C0 = parameters['meteorological_factor']
        contour_mode = parameters.get('contour_mode', 'individual')  # Default to 'individual' if not specified

        # Create shared rectangular grid if in combined mode
        shared_grid = None
        if contour_mode in ['combined_max', 'combined_sum']:
            if progress_signals:
                progress_signals.status_update.emit("Creating shared rectangular grid...")
            
            from RectangularGrid import create_rectangular_grid
            calc_LL, calc_UR = get_calculation_bounds(siren_list, max_distance_meters)

            shared_grid = create_rectangular_grid(
                lower_left=calc_LL,
                upper_right=calc_UR,
                grid_spacing_m=polar_res_meters,
                grid_height_m=grid_height_meters
            )
            print(f"Shared rectangular grid created: {len(shared_grid)} points")

        siren_counter = 0
        combined_contour = None
        total_sirens = len(siren_list)
        
        # 2. Iterate through each siren and generate the grid
        for siren in siren_list:
            # Check for cancellation before starting each siren
            if cancel_flag and cancel_flag():
                print("CALCULATION CANCELLED BY USER")
                raise CalculationCancelledException("User cancelled the calculation")

            # Update the counter for the dialog
            siren_counter += 1
            
            print(f"Computing siren {siren_counter} out of {total_sirens}.")

            # Clear previous acoustic results to prepare for new data
            siren.acoustic_results = None 
            siren.analysis_points = None
            siren.test_point = None
            siren.test_result = None

            src = [siren.lat, siren.lng, siren.height_ft * FEET_TO_METERS]
            src_hgt = siren.height_ft * FEET_TO_METERS
            
            # Create or assign analysis grid based on contour mode
            if progress_signals:
                progress_signals.status_update.emit(
                    f"Creating analysis grid for {siren.name}..."
                )
            
            if contour_mode == 'individual':
                # Individual mode: each siren creates its own polar grid
                siren.create_polar_grid(polar_res_meters, grid_height_meters, max_distance_meters)
            else:
                # Combined mode: use the shared rectangular grid
                siren.analysis_points = shared_grid

            # Pre-compute distances
            siren.precompute_distances(study_area)
            
            # Pre-compute line samples (uses siren.NUM_SAMPLES automatically)
            siren.precompute_line_samples(study_area, include_foliage=True)

            # Vectorized calculation of divergence attenuation for all receivers
            Adiv = 20 * np.log10(siren.distances_3d / ref_dist)

            # Compute the atmospheric absorption per meter for this siren
            Aatm_per_meter = np.array(AtmoAtten.Calc_Aatm(
                atm_press, temp_c, relhum, siren.source_levels[0, :]
            ))       

            # ===== TEST POINT CALCULATION (for source level validation) =====
            if progress_signals:
                progress_signals.status_update.emit(
                    f"Calculating test point for {siren.name}..."
                )
            
            # Create test point at 100 feet, maintaining same MSL height as siren
            siren.test_point = create_test_point(siren, study_area, ref_dist)
            
            # Calculate acoustic levels at test point
            siren.test_result = calculate_single_point(
                siren=siren,
                receiver_point=siren.test_point,
                study_area=study_area,
                Aatm_per_meter=Aatm_per_meter,
                src_hgt=src_hgt,
                C0=C0,
                ref_dist=ref_dist
            )
            
            print(f"  Test point result: {siren.test_result[0]:.1f} dBA, {siren.test_result[1]:.1f} dBC")
            # ===== END TEST POINT CALCULATION =====

            # Perform elevation and propagation calculations
            if siren.analysis_points:
                total_points = len(siren.analysis_points)
                print(f"  > Analyzing Siren {siren.name} with {total_points} points.")
                
                # Initialize acoustic results
                siren.acoustic_results = []

                for point_idx, rec in enumerate(siren.analysis_points):
                    # Check for cancellation periodically (every 10 points for efficiency)
                    if point_idx % 10 == 0:
                        if cancel_flag and cancel_flag():
                            print("CALCULATION CANCELLED BY USER")
                            raise CalculationCancelledException("User cancelled the calculation")
                        
                        # Update progress
                        if progress_signals:
                            progress_signals.progress_update.emit(
                                siren_counter, total_sirens, point_idx, total_points
                            )


                    # Calculate acoustic levels for this grid point
                    if siren.distances_3d[point_idx] > max_distance_meters:
                        # Beyond max distance - store None or zero levels
                        siren.acoustic_results.append((-99.9, -99.9))
                        continue
                    else:
                        result = calculate_grid_point(
                            siren=siren,
                            point_idx=point_idx,
                            Adiv=Adiv,
                            Aatm_per_meter=Aatm_per_meter,
                            src_hgt=src_hgt,
                            C0=C0
                        )
                        siren.acoustic_results.append(result)

                # Final progress update for this siren (100% complete)
                if progress_signals:
                    progress_signals.progress_update.emit(
                        siren_counter, total_sirens, total_points, total_points
                    )
                
                print(f"  > Results stored: {len(siren.acoustic_results)} results.")

                # Generate contours (only in individual mode - combined mode handled after loop)
                if contour_mode == 'individual':
                    if progress_signals:
                        progress_signals.status_update.emit(
                            f"Generating contours for {siren.name}..."
                        )

                    acoustic_features = contourOut(siren, contour_band='dBC', parameters=parameters)
                    
                    # Store the generated contour file path in the siren object
                    contour_filename = siren.generate_unique_filename(
                        grid_spacing_m=parameters['grid_spacing_m'],
                        grid_height_m=parameters['grid_height_m'],
                        calc_distance_m=parameters['calc_distance_m'],
                        temperature_c=parameters['temperature_c'],
                        relative_humidity_pct=parameters['relative_humidity_pct'],
                        atm_pressure_kpa=parameters['atm_pressure_kpa'],
                        meteorological_factor=parameters['meteorological_factor'],
                        smallest_feature_acres=parameters['smallest_feature_acres']
                    )
                    siren.contour_file_path = f"{contour_filename}_dbc.geojson"
                    print(f"  > Stored contour path: {siren.contour_file_path}")
            else:
                print(f"  > WARNING: Siren {siren.name} created 0 analysis points.")
        
        # Generate combined contours if in combined mode
        if contour_mode in ['combined_max', 'combined_sum']:
            if progress_signals:
                progress_signals.status_update.emit(
                    f"Generating combined contours ({contour_mode})..."
                )
                        
            print(f"\n=== Generating Combined Contours ===")
            
            combined_contour = combine_siren_results(siren_list, contour_mode, parameters)
            acoustic_features = contourOut(combined_contour, contour_band='dBC', parameters=parameters)
            contour_filename = combined_contour.generate_unique_filename(parameters)
            combined_contour.contour_file_path = f"{contour_filename}_dbc.geojson"
            
            # Store the combined contour path
            print(f"  > Combined contour path: {combined_contour.contour_file_path}")
            
            print(f"  > Combined contour generated successfully")
            print(f"====================================\n")
        
        print("CALCULATION ENGINE FINISHED")
        
        if progress_signals:
            progress_signals.calculation_complete.emit(True, "")
        
            # At the end, return BOTH combined_contour AND study_area
        if contour_mode in ['combined_max', 'combined_sum']:
            return combined_contour, study_area  # ← Changed
        else:
            return None, study_area  # ← Changed 
    
    except CalculationCancelledException as e:
        # Clean exit - clear all partial results
        for siren in siren_list:
            siren.acoustic_results = None
            siren.analysis_points = None
            siren.test_point = None
            siren.test_result = None
        
        if progress_signals:
            progress_signals.calculation_complete.emit(False, "Calculation cancelled by user")
        
        return None, None
    
    except Exception as e:
        # Handle unexpected errors
        error_msg = f"Error during calculation: {str(e)}"
        print(error_msg)
        
        if progress_signals:
            progress_signals.calculation_complete.emit(False, error_msg)
        
        return (None, None)

def get_study_area_corners(siren_list: List[Siren]):
    """
    Calculates the minimum bounding box encompassing all sirens, then expands 
    it by a 4000-meter buffer in all directions.

    Args:
        siren_list (List[Siren]): List of Siren objects.

    Returns:
        Tuple[Tuple[float, float], Tuple[float, float]]: 
            (Lower-Left [Lat, Lon], Upper-Right [Lat, Lon])
    """
    if not siren_list:
        raise ValueError("Siren list cannot be empty when calculating study area.")

    PADDING_METERS = 10000
    
    # 1. Determine the Min/Max Lat/Lon of all sirens
    min_lat = min(s.lat for s in siren_list)
    max_lat = max(s.lat for s in siren_list)
    min_lon = min(s.lng for s in siren_list)
    max_lon = max(s.lng for s in siren_list)

    # 2. Find the center of the current extent (used as a reference for geodesic calculations)
    center_lon = (min_lon + max_lon) / 2
    center_lat = (min_lat + max_lat) / 2

    # 3. Calculate expanded North and South bounds (using geopy)
    north_point = geodesic(meters=PADDING_METERS).destination(Point(max_lat, center_lon), 0)
    south_point = geodesic(meters=PADDING_METERS).destination(Point(min_lat, center_lon), 180)

    # 4. Calculate expanded East and West bounds
    east_point = geodesic(meters=PADDING_METERS).destination(Point(center_lat, max_lon), 90)
    west_point = geodesic(meters=PADDING_METERS).destination(Point(center_lat, min_lon), 270)

    # Round to nearest 0.1 deg to reduce terrain data downloads
    south_point.latitude = math.floor(south_point.latitude * 10) / 10
    north_point.latitude = math.ceil(north_point.latitude * 10) / 10
    
    west_point.longitude = math.floor(west_point.longitude * 10) / 10
    east_point.longitude = math.ceil(east_point.longitude * 10) / 10

    # 5. Assemble Final Corners
    lower_left = (west_point.longitude, south_point.latitude)
    upper_right = (east_point.longitude, north_point.latitude)

    print(f"Study Area calculated: LL={lower_left}, UR={upper_right}")
    return lower_left, upper_right

def get_calculation_bounds(siren_list: List[Siren], max_distance_m: float):
    """
    Calculates the bounding box for acoustic calculations based on siren locations
    and the user-specified calculation distance.
    
    This creates a tighter bound than the study area, respecting the "Calculation Distance"
    parameter from the GUI.

    Args:
        siren_list (List[Siren]): List of Siren objects.
        max_distance_m (float): Maximum calculation distance in meters (from GUI).

    Returns:
        Tuple[Tuple[float, float], Tuple[float, float]]: 
            (Lower-Left [Lon, Lat], Upper-Right [Lon, Lat])
    """
    if not siren_list:
        raise ValueError("Siren list cannot be empty when calculating bounds.")
    
    # Start with the envelope of all siren locations
    min_lat = min(s.lat for s in siren_list)
    max_lat = max(s.lat for s in siren_list)
    min_lon = min(s.lng for s in siren_list)
    max_lon = max(s.lng for s in siren_list)
    
    # Expand from each corner to ensure full coverage
    north_point = geodesic(meters=max_distance_m).destination(Point(max_lat, max_lon), 0)
    south_point = geodesic(meters=max_distance_m).destination(Point(min_lat, min_lon), 180)
    east_point = geodesic(meters=max_distance_m).destination(Point(max_lat, max_lon), 90)
    west_point = geodesic(meters=max_distance_m).destination(Point(min_lat, min_lon), 270)
    
    lower_left = (west_point.longitude, south_point.latitude)
    upper_right = (east_point.longitude, north_point.latitude)
    
    print(f"Calculation bounds (max distance={max_distance_m}m): LL={lower_left}, UR={upper_right}")
    return lower_left, upper_right

def load_siren_data(siren_file):
    try:
        with open(siren_file) as file:
            csv_reader = csv.reader(file, quoting=csv.QUOTE_NONNUMERIC)
            skip_header = next(csv_reader)
            siren_levels = next(csv_reader)
        
        return siren_levels
    
    except FileNotFoundError:
        print(f"Error: The file '{siren_file}' was not found.")

    except StopIteration:
        print("Error: The CSV file has fewer than two lines.")