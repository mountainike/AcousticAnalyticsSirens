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

# Conversion factor (Feet to Meters)
FEET_TO_METERS = 0.3048

def CalcSirens(siren_list: List[Siren], parameters: dict):
    """
    Orchestrates the analysis process for a list of Siren objects.
    This function will be run in a separate QThread.

    Args:
        siren_list (List[Siren]): The list of Siren objects to analyze.
        parameters (dict): Calculation parameters from the GUI (spacing, distance, etc.).

    Returns:
        bool: True if calculation was successful.
    """
    print(f"CALCULATION ENGINE STARTED: Analyzing {len(siren_list)} sirens.")

#  First, get the bounds of the study area
    LL_COORD, UR_COORD = get_study_area_corners(siren_list)

#  Create the study area
    study_area = StudyArea(LL_COORD, UR_COORD)
    
    # 1. Extract parameters from GUI inputs (converted to meters)
    polar_res_meters = parameters['grid_spacing_ft'] * FEET_TO_METERS
    max_distance_meters = parameters['calc_distance_mi'] * 1609.34 # Convert miles to meters (1 mi = 1609.34m)
    
    temp_c = parameters['temperature_c']
    relhum = parameters['relative_humidity_pct']
    atm_press = parameters['atm_pressure_kpa']
    C0 = parameters['meteorlogical_factor']

    #polar_res_meters = grid_res * FEET_TO_METERS
    #max_distance_meters = calc_dist * 1609.34 # Convert miles to meters (1 mi = 1609.34m)


    # 2. Iterate through each siren and generate the grid
    for siren in siren_list:
        # Clear previous acoustic results to prepare for new data (as requested)
        siren.acoustic_results = None 
        siren.analysis_points = None
        
        siren_levels = load_siren_data(siren.source_level_file)

        src = [siren.lat, siren.lng, siren.height_ft * FEET_TO_METERS]

        # A. Create the polar grid (populates siren.analysis_points)
        siren.create_polar_grid(
            polar_res_meters=polar_res_meters,
            max_distance_meters=max_distance_meters
        )
        
        # B. Placeholder for elevation and propagation calculations
        if siren.analysis_points:
            print(f"  > Analyzing Siren {siren.name} with {len(siren.analysis_points)} points.")
            
            # Simulate the propagation results (dBA, dBC)
            siren.acoustic_results = []
            Aatm_per_meter = np.array(AtmoAtten.Calc_Aatm(atm_press ,temp_c, relhum))

            for rec in siren.analysis_points: #Loop through the analysis points

                Adiv_1, distance_3d_m, dp = DivAtten.DivAtten(src, rec, study_area) #We return the attenuation, the 3D distance, and the horizontal distance, dp
                Adiv = [Adiv_1]*8

                # Compute the ground attenuation (always >=0)
                Agr = np.array(GroundAtten.calcGndAtten(src,rec,study_area))

                #Compute the insertion loss
                Dz = np.array(ScreeningAtten.calcScreen(src, rec, study_area))   #This computes the insertion loss
                #Now compute the barrier attenuation
                Abar = Dz - Agr  #This is the final calculation of Abar...
                Abar = np.maximum(0, Abar)  #Now force the barrier attenuation to be >= 0

                Amisc = np.array([0]*8)
                Aatm = np.array(Aatm_per_meter)*distance_3d_m

                A = Adiv + Aatm + Agr + Abar + Amisc
                received_level =  siren_levels - np.array(A)

                # Now we calculate Cmet
                if dp<=(10*(src[2]+rec[2])):
                    Cmet = 0
                else:
                    Cmet = C0*(1-10*(src[2]+rec[2])/dp)

                dBA = AWeight(received_level) - Cmet
                dBC = CWeight(received_level) - Cmet
                siren.acoustic_results.append((dBA, dBC))            

            print(f"  > Results stored: {len(siren.acoustic_results)} results.")
            contourOut(siren)
        else:
            print(f"  > WARNING: Siren {siren.name} created 0 analysis points.")
            
    print("CALCULATION ENGINE FINISHED")
    return True

def get_study_area_corners(siren_list: List[Siren]): # -> Tuple[Tuple[float, float], Tuple[float, float]]:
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
    # We move PADDING_METERS from the current boundaries along the central longitude
    north_point = geodesic(meters=PADDING_METERS).destination(Point(max_lat, center_lon), 0)    # 0 degrees (North)
    south_point = geodesic(meters=PADDING_METERS).destination(Point(min_lat, center_lon), 180)  # 180 degrees (South)

    # 4. Calculate expanded East and West bounds
    # We move PADDING_METERS from the current boundaries along the central latitude
    east_point = geodesic(meters=PADDING_METERS).destination(Point(center_lat, max_lon), 90)    # 90 degrees (East)
    west_point = geodesic(meters=PADDING_METERS).destination(Point(center_lat, min_lon), 270)   # 270 degrees (West)

    #  We are going to round these off to the nearest 0.01 deg to hopefully reduce the need to repeatedly download the terrain data
    south_point.latitude = math.floor(south_point.latitude*10)/10
    north_point.latitude = math.ceil(north_point.latitude*10)/10
    
    west_point.longitude = math.floor(west_point.longitude*10)/10
    east_point.longitude = math.ceil(east_point.longitude*10)/10

    # 5. Assemble Final Corners
    
    # Lower-Left corner (SW) is (West Lon, South Lat)
    lower_left = (west_point.longitude, south_point.latitude)
    
    # Upper-Right corner (NE) is (North Lat, East Lon)
    upper_right = (east_point.longitude,north_point.latitude)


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
    