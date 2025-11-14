import math

def AWeight(levels, src_freqs):
#   This will compute an A-weighted level based on the unweighted input levels.

    Afactor={63:-26.22,80:-22.4,100:-19.14,125:-16.19,160:-13.24,200:-10.85,
             250:-8.67,315:-6.64,400:-4.77,500:-3.25,630:-1.91,800:-0.79,1000:0,
             1250:0.58,1600:0.99,2000:1.2,2500:1.27,3150:1.2,4000:0.96,5000:0.55,
             6300:-0.12,8000:-1.15}
    Asum = 0

    idx=0
    for freq in src_freqs:
        Asum += 10**((levels[idx]+Afactor[freq])  /10)
        idx+=1
    return 10*math.log10(Asum)
    

def CWeight(levels, src_freqs):
#   This will compute an A-weighted level based on the unweighted input levels.

    Cfactor={63:-0.82,80:-0.5,100:-0.3,125:-0.17,160:-0.08,200:-0.03,250:0,
             315:0.02,400:0.03,500:0.03,630:0.03,800:0.02,1000:0,1250:-0.03,
             1600:-0.09,2000:-0.17,2500:-0.3,3150:-0.5,4000:-0.83,5000:-1.29,
             6300:-1.99,8000:-3.05}


# These are the C-weight factors for 1/3 octave bands 63 Hz -> 8 kHz
    Csum = 0
    idx=0
    for freq in src_freqs:
        Csum += 10**((levels[idx]+Cfactor[freq])/10)
        idx+=1
    return 10*math.log10(Csum)    
