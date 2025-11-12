import math
from math import exp
import numpy as np
from geopy.distance import geodesic
import scipy
from scipy.spatial.distance import euclidean

#These functions computed the ground attenuation based on ISO 9612 Part 2 (2024)

def calcGndAtten(src, rec, study_area):
#   src is the position of the source in [x, y, z]
#   rec is the position of the reciever in [x, y, z]
#   imp_raster is a rasterio object of the acoustic impedance factor (0.0 to 1.0) where 0.0 is soft ground and 1.0 is hard ground
#   imp_raster is a rasterio object of the acoustic impedance factor (0.0 to 1.0) where 0.0 is soft ground and 1.0 is hard ground
#   The function returns a list of ground attenuation values for each of the standard octave band frequencies

    freq = [63,125,250,500,1000,2000,4000,8000]    # We use nominal frequencies for these calculations

    Gs=0.0  #Gs is the ground factor at the source
    Gr=0.0  #Gr is the ground factor at the receiver
    Gm=0.0  #Gm is the ground factor at the midpoint
    
    if study_area.IMP.crs.linear_units =='metre':
        dp = euclidean(src[:2],rec[:2]) #The total path distance along the ground
    else:
        dp = geodesic(src[:2],rec[:2]).meters #The total path distance along the ground

    # When computing the number of samples, we want to make sure that there are roughtly at least
    # two samples on both the source and the receiver side. Since the receiver side (hr) will be set at
    # 1.4 m for this analysis, 30*1.4 = 42 m. We will set the sample resolition to be no less than 20 m.
    num_samples = max(2,math.trunc((dp/20)*2))  #We will samples along the path length, no more than 100

    dist = np.linspace(0, dp, num_samples)  #An array of distances along the path
    flow = study_area.lineSamples(src[0:2], rec[0:2], study_area.IMP, num_samples=num_samples)  #An array of acoustic impedance values along the path

    Gs_list = []
    Gr_list = []
    Gm_list = []
    
    Gs_list.append(flow[0])  # The source side is always there
    Gr_list.append(flow[-1]) # The receiver side is always there

    for i in range(len(dist[1:-2])):
        if dist[i] <= src[2]*30:  #We are on the source side of the path
            Gs_list.append(flow[i])

        elif dist[i] > src[2]*30 and dist[i] < dp-rec[2]*30:  #We are in the middle of the path
            Gm_list.append(flow[i])
            
        else:  #We are on the receiver side of the path
            Gr_list.append(flow[i])

    #Proof against failing the np.mean calculation
    if Gs_list:   
        Gs = np.mean(Gs_list)
    if Gr_list:   
        Gr = np.mean(Gr_list)
    if Gm_list:   
        Gm = np.mean(Gm_list)

#Calculate the middle factor q
    q=0.0   #q is a factor for the middle of the path, default to 0
    if 30*(rec[2]+src[2])+dp/num_samples <= dp:  #The source and receiver radii of influence don't overlap
        q=1-30*(src[2]+rec[2])/dp
#Calculate the relative hard/soft of the source side, the mideldle, and the receiver side    

#These are string arrays of the formulas to be used in the main ground attenuation calculation
    As=["-1.5","-1.5+Gs*aPrime(src[2],dp)","-1.5+Gs*bPrime(src[2],dp)","-1.5+Gs*cPrime(src[2],dp)","-1.5+Gs*dPrime(src[2],dp)","-1.5*(1-Gs)","-1.5*(1-Gs)","-1.5*(1-Gs)"]
    Ar=["-1.5","-1.5+Gr*aPrime(rec[2],dp)","-1.5+Gr*bPrime(rec[2],dp)","-1.5+Gr*cPrime(rec[2],dp)","-1.5+Gr*dPrime(rec[2],dp)","-1.5*(1-Gr)","-1.5*(1-Gr)","-1.5*(1-Gr)"]
    if len(Gm_list)!=0:
        Am=["-3*q","-3*q*(1-Gm)","-3*q*(1-Gm)","-3*q*(1-Gm)","-3*q*(1-Gm)","-3*q*(1-Gm)","-3*q*(1-Gm)","-3*q*(1-Gm)"]
    else:
        Am = ["0"]*8

    Kgeo = (dp*dp+(rec[2]-src[2])*(rec[2]-src[2]))/(dp*dp+(rec[2]+src[2])*(rec[2]+src[2]))

    Agr = []

    for i in range(len(As)):
        AttenSrc=eval(As[i])
        AttenRec=eval(Ar[i])
        AttenMid=eval(Am[i])
        AgrPrime = AttenSrc + AttenRec + AttenMid

        Agr_final = (-10*math.log10(1+(10**(-AgrPrime/10)-1)*Kgeo))

        Agr.append(max(0,Agr_final))

#    print (Agr)
    return Agr

#The following functions calculate the a', b', c', and d' parameters
#as a function of height (h, in meters) and distance between the source and receiver (dp, in meters)
#These parameters are then used in the main ground attenuation calculation
def aPrime(h, dp):
   return (1.5 + 3.0*exp(-0.12*(h - 5)**2.0)*(1-exp(-dp/50)) + 5.7 * exp(-.09 * (h**2))*(1-exp(-0.0000028*dp**2.0)))
def bPrime(h, dp):
   return(1.5+8.6*exp(-0.09*h**2.0)*(1-exp(-dp/50)))
def cPrime(h, dp):
    return(1.5+14*exp(-0.46*h**2)*(1-exp(-dp/50)))
def dPrime(h, dp):
    return(1.5+5.0*exp(-0.9*h**2.0)*(1-exp(-dp/50)))