import StudyArea_class as StudyArea
import matplotlib.pyplot as plt
import numpy as np
from geopy import distance
from geopy.distance import geodesic
import GroundAtten
import Screening
import polarGrid
import math
import time
from contours import interpolate_to_utm_grid as grid_out
from contours import output_contours_to_gis_v3_10 as contour_out
#from other.plotGrid import plot_polar_grid
from AtmoAtten import Calc_Aatm
from weightings import AWeight, CWeight

# Define a bounding box (Lon, Lat)
LL_COORD = [-122.890822,  38.082114] 
UR_COORD = [-122.693604, 38.243166]

# These points provide an over-valley case
#SOURCE_POINT = [-122.760989, 38.155149]       # [Longitude, Latitude]
#RECEIVER_POINT = [-122.760552, 38.146753]     # [Longitude, Latitude]

# These points provide an over-mountain case
SOURCE_POINT = [-122.807169, 38.184793]
#RECEIVER_POINT = [-122.784572, 38.160914]

# These are test points
#SOURCE_POINT = [-89.999893, 30.000088]
#RECEIVER_POINT = [-89.997808, 30.000456]

#Local coords for testing
#SOURCE_POINT = [10,10]
#RECEIVER_POINT = [50, 200]

src = [SOURCE_POINT[1], SOURCE_POINT[0],15]  # (Latitude, Longitude)
#rec = [RECEIVER_POINT[1], RECEIVER_POINT[0],4]  # (Latitude, Longitude)

tc = 20        #Temp in C
relhum = 70   # Relative humidity in %
pa = 101.325  # Pressure in kPa

Aatm_1m = Calc_Aatm(pa,tc,relhum)   #Atmospheric attenuation per meter

polar_pts = polarGrid.create_polar_grid_xyz(src, 1000)

src_str = [-99,-99,-99,115,-99,-99,-99,-99] # A source with 129 dB at 500 Hz at 100 feet

levels = []*8

polar_lat = []
polar_lon = []
A_out = []
C_out = []  

study_area = StudyArea.StudyArea(LL_COORD, UR_COORD)
print(f"Elevation Raster Path: {study_area.ELV}")
print(f"Raster CRS: {study_area.ELV.crs}")

polar_results=[]
start_time = time.perf_counter()
for i in range(len(polar_pts)):
    rec = polar_pts[i]

    # First, calculate the 3D propagation distance between the source and the receiver.
    dist_flat = geodesic(src[0:2],rec[0:2]).meters #The total path distance on the ground
    dist = math.sqrt(dist_flat**2 + (src[2] - rec[2])**2)

    # Calculate spherical spreading
    Adiv = np.array([20*math.log10(dist/(100/3.2808))]*8)

    # Calculate atmospheric attenuation
    Aatm = np.array(Aatm_1m) * dist

    # Calculate ground attenuation
    Agr=np.array(GroundAtten.calcAtten(src, rec, study_area))
#    Agr - np.array(Agr)

    # Calculate barrier attenuation
    Dz = Screening.calcScreen(src, rec, study_area)
    Abar = np.array(Dz) - (np.maximum(0.0, Agr))
    Abar = np.maximum(0.0, Abar) # Use np.maximum for element-wise comparison

    Atten = Adiv+Agr+Abar+Aatm

    levels = np.array(src_str) - Atten

    A_out.append(AWeight(levels))
    C_out.append(CWeight(levels))
    polar_lat.append(rec[0])
    polar_lon.append(rec[1])

    #polar_results.append([lat_out, lon_out, A_out, C_out])

grid_x, grid_y, grid_z, grid_CRS = grid_out(polar_lon, polar_lat, C_out)
contour_levels = [40,50,60,70,80,90,100,110,120]
contour_out(grid_x, grid_y, grid_z,contour_levels, grid_CRS)

end_time = time.perf_counter()
print(end_time-start_time)

print("\n✅ Elevation profile plotted successfully.")


