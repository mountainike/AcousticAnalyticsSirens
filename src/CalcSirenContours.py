import math
import numpy as np
import DivAtten
import GroundAtten
import ScreeningAtten
import AtmoAtten
import csv
from typing import List
from SirenClass import Siren, AnalysisPoint, AcousticResult
from geopy.distance import geodesic
from geopy.point import Point
from StudyArea_class import StudyArea
from weightings import (AWeight, CWeight)
from ContourLogic import generate_siren_contours as contourOut
from PyQt6.QtCore import QObject, pyqtSignal
from FEMA_compliance import calculate_FEMA_compliance, generate_fema_compliance_overlay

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


def CalcSirens(siren_list: List[Siren], parameters: dict, 
               progress_signals: ProgressSignals = None, 
               cancel_flag: callable = None,
               generate_fema_overlay: bool = False):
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
            calcCensus=True
            )
        
        # 1. Extract parameters from GUI inputs (converted to meters)
        polar_res_meters = parameters['grid_spacing_m'] 
        max_distance_meters = parameters['calc_distance_m'] 
        grid_height_meters = parameters['grid_height_m']    
        temp_c = parameters['temperature_c']
        relhum = parameters['relative_humidity_pct']
        atm_press = parameters['atm_pressure_kpa']
        C0 = parameters['meteorlogical_factor']

        siren_counter = 0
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
            # A. Create the polar grid (populates siren.analysis_points)
            if progress_signals:
                progress_signals.status_update.emit(
                    f"Creating analysis grid for {siren.name}..."
                )
            
            # Create the grid of analysis points for this siren
            siren.create_polar_grid(polar_res_meters, grid_height_meters, max_distance_meters)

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
                
                # Generate contours for this siren
                if progress_signals:
                    progress_signals.status_update.emit(
                        f"Generating contours for {siren.name}..."
                    )
                
                # Calculate FEMA compliance (always do this if census data available)
                try:
                    if 'CENSUS' in study_area.rasters:
                        if progress_signals:
                            progress_signals.status_update.emit(
                                f"Calculating FEMA compliance for {siren.name}..."
                            )
                        calculate_FEMA_compliance(siren, study_area)
                    else:
                        print(f"  > Skipping FEMA compliance - no census data loaded")
                except Exception as e:
                    print(f"  > Warning: FEMA compliance calculation failed: {e}")

                # Generate contours for this siren
                if progress_signals:
                    progress_signals.status_update.emit(
                        f"Generating contours for {siren.name}..."
                    )

                contourOut(siren)

                # Generate FEMA overlay if requested
                if generate_fema_overlay:
                    try:
                        if hasattr(siren, 'FEMA_compliance') and siren.FEMA_compliance is not None:
                            if progress_signals:
                                progress_signals.status_update.emit(
                                    f"Generating FEMA overlay for {siren.name}..."
                                )
                            generate_fema_compliance_overlay(siren)
                            print(f"  > FEMA overlay generated")
                        else:
                            print(f"  > Skipping FEMA overlay - compliance not calculated")
                    except Exception as e:
                        print(f"  > Warning: FEMA overlay generation failed: {e}")
            else:
                print(f"  > WARNING: Siren {siren.name} created 0 analysis points.")
        
        print("CALCULATION ENGINE FINISHED")
        
        if progress_signals:
            progress_signals.calculation_complete.emit(True, "")
        
        return True
    
    except CalculationCancelledException as e:
        # Clean exit - clear all partial results
        for siren in siren_list:
            siren.acoustic_results = None
            siren.analysis_points = None
            siren.test_point = None
            siren.test_result = None
        
        if progress_signals:
            progress_signals.calculation_complete.emit(False, "Calculation cancelled by user")
        
        return False
    
    except Exception as e:
        # Handle unexpected errors
        error_msg = f"Error during calculation: {str(e)}"
        print(error_msg)
        
        if progress_signals:
            progress_signals.calculation_complete.emit(False, error_msg)
        
        return False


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

    PADDING_METERS = 5000
    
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