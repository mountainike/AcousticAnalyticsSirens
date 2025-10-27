import math

def AWeight(levels):
#   This will compute an A-weighted level based on the unweighted input levels.

    Afactor = [-26.22, -16.19, -8.67, -3.25, 0.0, 1.20, 0.96, -1.15]  # These are the A-weight factors for octave bands 63 Hz -> 8 kHz
    Asum = 0

    for i in range(len(levels)):
        Asum += 10**((levels[i]+Afactor[i])  /10)

    return 10*math.log10(Asum)
    

def CWeight(levels):
#   This will compute an A-weighted level based on the unweighted input levels.

    Cfactor = [-0.82, -0.17, 0.00, 0.03, 0.00, -0.17, -0.83, -3.05]  # These are the A-weight factors for octave bands 63 Hz -> 8 kHz
    Csum = 0

    for i in range(len(levels)):
        Csum += 10**((levels[i]+Cfactor[i])  /10)

    return 10*math.log10(Csum)    
