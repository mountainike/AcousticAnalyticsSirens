import math
import numpy as np
import DivAtten
import GroundAtten
import ScreeningAtten
import AtmoAtten
import csv
from typing import List
from SirenClass import Siren # Assumed model class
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
               cancel_flag: callable = None):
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
        
        study_area = StudyArea(LL_COORD, UR_COORD)
        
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

                    # Receiver height
                    rec_hgt = rec[2]

                    # Horizontal distance
                    dp = siren.horizontal_distances[point_idx]
                    # Compute the ground attenuation (always >=0)
                    Agr = np.array(GroundAtten.calcGndAtten(
                        src_hgt, rec_hgt , siren.source_levels[0, :], siren.distance_samples[point_idx,:], siren.impedance_line_samples[point_idx,:]
                    ))

                    # Compute the insertion loss
                    Dz = np.array(ScreeningAtten.calcScreen(
                        src_hgt,
                        rec_hgt,
                        siren.distances_3d[point_idx],
                        siren.distance_samples[point_idx,:],
                        siren.elevation_line_samples[point_idx,:],
                        siren.source_levels[0, :]
                    ))
                    
                    # Now compute the barrier attenuation
                    Abar = np.maximum(0, Dz - np.maximum(0, Agr))

                    Amisc = np.array([0] * len(siren.source_levels[0, :]))
                    Aatm = np.array(Aatm_per_meter) * siren.distances_3d[point_idx]

                    A = Adiv[point_idx] + Aatm + Agr + Abar + Amisc
                    received_level = siren.source_levels[1, :] - np.array(A)

                    # Calculate Cmet
                    if dp <= (10 * (src_hgt + rec_hgt)):
                        Cmet = 0
                    else:
                        Cmet = C0 * (1 - 10 * (src_hgt + rec_hgt) / dp)

                    dBA = AWeight(received_level, siren.source_levels[0, :]) - Cmet
                    dBC = CWeight(received_level, siren.source_levels[0, :]) - Cmet
                    siren.acoustic_results.append((dBA, dBC))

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
                
                contourOut(siren)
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

    PADDING_METERS = 4000
    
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
