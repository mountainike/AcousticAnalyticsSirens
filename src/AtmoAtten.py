import math
from math import log10, sqrt, exp
def SphSpr(r0,rs):
    
    return 20*math.log10(rs/r0)

def humid(relhum,p,t):

#***************************************************************************
#                                                                          *
#  Function HUMID(RELHUM,P,T) calculates molar concentration of water      *
#  vapor using the formulas found in ISO 9613-1 (1993).        *
#                                                                          *
#***************************************************************************
#                                                                          *
#                          VARIABLE DICTIONARY                             *
#                                                                          *
#  ARGUMENTS     i/o             DESCRIPTION OF VARIABLE                   *
#                                                                          *
#   RELHUM        i    relative humidity in percent                        *
#   p             i    atmospheric pressure, Pa                            *
#   t             i    atmospheric temperature, K                          *
#   HUMID         o    molar concentration of water vapor in percent or    *
#                      fraction, corresponding to the units of RELHUM      *
#                                                                          *
#  LOCAL VARIABLES               DESCRIPTION OF VARIABLE                   *
#                                                                          *
#   ps0                reference atmospheric pressure 101.325 kPa (1atm)   *
#   t01                reference ambient atmospheric temperature 273.16 K  *
#                                                                          *
#***************************************************************************
#                                                                          *
# Triple point temperature (deg K) and reference pressure (Pa)
    t01=273.16
    ps0=101.325

# Equation B.3 from ISO 9613-1

    arg = -6.8346*(t01/t)**1.261 + 4.6151
      
    PsatRat = 10**arg

    Psat = PsatRat*ps0

    h = relhum*PsatRat/((p/ps0))

# The concentration
    return h

def Calc_Aatm(pa, tc, relhum, src_freqs):

############################################################################
#                                                                          #
#  Function Aatm(F,P,T,CON,A) calculates absorption of sound by the        #
#  atmosphere using the formulas found in ANSI s1.26-1978 (ASA 23-1978)    #
#                                                                          #
############################################################################
#                                                                          #
#                          VARIABLE DICTIONARY                             #
#                                                                          #
#  ARGUMENTS     i/o             DESCRIPTION OF VARIABLE                   #
#                                                                          #
#   pa           i     atmospheric pressure, Pa                            #
#   tc           i     atmospheric temperature, C                          #
#   relhum       i     relative humidity in percent                        #
#   h            i     molar concentration of water vapor in percent, or,  #
#                      for a given temperature, 100 times the ratio of     #
#                      the number of moles of water present in an          #
#                      atmospheric sample to the total number of moles in  #
#                      that sample, %                                      #
#   alpha        o     absorption coefficient, Np m^-1 (nepers per meter)  #
#   A(4)         o     classical, oxygen relaxation, and nitrogen relax-   #
#                      ation, respectively, components of ALPHA, and ALPHA #
#                      itself, all normalized by frequency squared.        #
#                                                                          #
############################################################################
    
    alpha=[] # Initialize the output

  # For these calculations we are supposed to use the exact centerband frequencies
    real_freq = {63:63.1,80:79.4,100:100,125:125.9,160:158.5,200:199.5,
                 250:251.2,315:316.2,400:398.1,500:501.2,630:631,800:794.3,
                 1000:1000,1250:1258.9,1600:1584.9,2000:1995.3,2500:2511.9,
                 3150:3162.3,4000:3981.1,5000:5011.9,6300:6309.6,8000:7943.3}


    pr=101.325              # Reference pressure
    t0=293.15               # This is the reference pressure for the calculations, NOT 0 C in kelvin
    t = tc + 273.16         # Temp in K
    h = humid(relhum,pa,t)  # Molar concentration of water in the same units as relhum (% in this case)

    fro = (pa/pr)*(24 + 4.04 * 10000 * h *(0.02 + h)/(0.391 + h))

    frn = (pa/pr)*((t/t0)**-0.5)*(9 + 280. * h *math.exp(-4.170*(((t/t0)**(-1/3)) - 1.)))

    for freq in src_freqs:
        f = real_freq[int(freq)]

        ff=f*f

        a1= 1.84*10**-11*(pa/pr)**(-1.)*math.sqrt(t/t0)
        a2= (t/t0)**(-2.5)*(0.01275*math.exp(-2239.1/t)/(fro + ff/fro))
        a3= (t/t0)**(-2.5)*(0.1068*math.exp(-3352./t)/(frn + ff/frn))
        a4=a1+ a2 + a3

        alpha.append(a4*ff*8.686 )

    return alpha