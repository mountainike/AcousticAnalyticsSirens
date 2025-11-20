import StudyArea_class_orignal as StudyArea
import math
from geopy.distance import geodesic
from geopy.point import Point

def DivAtten(src, rec, study_area, ref_dist = 100/3.2808):   #The standard reference distance for sirens of 100 feet

    
    # We are using differnt functions for calculations, we we need to create 
    # function specific data types

    geo_src_pt = Point(src[0], src[1])
    geo_rec_pt = Point(rec[0], rec[1])
    
    # The geodesic distance in meters (using WGS-84 ellipsoid and geopy)
    horizontal_distance_m = geodesic(geo_src_pt, geo_rec_pt).meters

    # Now we need to collect vertical distance using Rasterio Sample
    rast_src_pt = [(src[1], src[0])]
    rast_rec_pt = [(rec[1], rec[0])]

    # Get the MSL height for the source and the receiver
    src_grnd_sample = study_area.ELV.sample(rast_src_pt) 
    src_z_msl = next(src_grnd_sample)[0] + src[2]

    rec_grnd_sample = study_area.ELV.sample(rast_rec_pt) 
    rec_z_msl = next(rec_grnd_sample)[0] + rec[2]

    # Compute the vertical distance
    vertical_distance_m = abs(src_z_msl - rec_z_msl)

    # Compute the total distance
    distance_3d_m = math.sqrt(horizontal_distance_m**2 + vertical_distance_m**2)

    #Compute the spherical spreading attenuation
    Adiv = 20*math.log10(distance_3d_m/ref_dist)

    return Adiv, distance_3d_m, horizontal_distance_m

