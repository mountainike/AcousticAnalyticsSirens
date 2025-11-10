import numpy as np
import math
import geopy
import scipy
from geopy.distance import geodesic
from scipy.spatial import ConvexHull
from scipy.spatial.distance import euclidean
import matplotlib.pyplot as plt

def calcScreen(src, rec, study_area, plot_barrier=False):

##############################################################################################################
#
#
#   This algorithm will compute the barrier attenuation based on ISO 9613 - Part 2 (2024)
#
#   Input
#   src is the position of the source in [x, y, z]
#   rec is the position of the reciever in [x, y, z]

#   study_area is a rasterio object with the terrain raster
#   src has the coordinates of the source in WGS84
#   rec has the coordinates of the receiver in WGS84
#
#   Output
#   An array with the attenuation in octave bands from 63 hs to 8,000 hz

    #freq = [63.096,125.892,251.189,501.187,1000,1995.262,3981.072,7943.282]  # More precise center frequencies
    freq = [63,125,250,500,1000,2000,4000,8000]
    lambda_vals = [340/f for f in freq]  # Wavelengths in meters (speed of sound ~343 m/s)

    if study_area.IMP.crs.linear_units =='metre':
        dp_flat = euclidean(src[:2],rec[:2]) #The total path distance along the ground
    else:
        dp_flat = geodesic(src[:2],rec[:2]).meters #The total path distance along the ground

    dp = math.sqrt(dp_flat**2 + (src[2] - rec[2])**2) #The total path distance from the source to the receiver
    num_samples = min(100, max(2,math.trunc(dp_flat/study_area.ELV.resolution)))  #We will take one sample per meter of path length
    #num_samples = 3*max(2,math.trunc(dp/study_area.IMP.resolution)) #We will take one sample per meter of path length

    x_array = np.linspace(0, dp_flat, num_samples)  #An array of distances along the path
    y_array = np.array(study_area.lineSamples(src[0:2], rec[0:2], study_area.ELV, num_samples=num_samples))  #An array of elevation values along the path

    #We are creating a version of the profile that has the source and receiver height baked in
    y_array_modified = y_array.copy()
    y_array_modified[0] += src[2]
    y_array_modified[-1] += rec[2]
    
    points_array = np.column_stack((x_array, y_array))
    points_array_modified = np.column_stack((x_array, y_array_modified))

    if LOS_broken(points_array_modified):
        screening_path_points = pathLength(points_array_modified, 0)  #This returns the screening path

        if plot_barrier:
            plot_screen_path(points_array, screening_path_points, src[2], rec[2])
            print("Line of sight is broken")

        Dz = caclBarrier(screening_path_points, lambda_vals)        
    else:
#        print("Line of sight is not broken")
        # No need for any further calculations - Abar = 0
    #        zn = iso_9613_2_max_negative_path_difference(points_array, hs, hr)
        #Build the 2 point screening path
        screening_path_points = []
        screening_path_points.append([0,y_array_modified[0]])
        screening_path_points.append([dp,y_array_modified[-1]])

        #if plot_barrier:
           # plot_profile(points_array_modified)

        Dz = [0]*len(lambda_vals)  #No barrier attenuation

    return Dz    

def caclBarrier(screening_path_points, lambda_vals):

    Dz=[]  #The output array of attenuation

    #This will compute the barrier attenuation, but octave band, usign equations 18 -> 22
    d = euclidean(screening_path_points[0], screening_path_points[-1])  # Total path length
    dss = euclidean(screening_path_points[0], screening_path_points[1])  # Distance to first diffracting edge
    dsr = euclidean(screening_path_points[-1], screening_path_points[-2]) # Distance to last diffracting edge
    e=0  #The length of the ray from the first diffracting edge to the last diffracting edge
    for i in range(1, len(screening_path_points) - 2):
        e += euclidean(screening_path_points[i], screening_path_points[i+1])

    z = (dss + dsr + e) - d  #Equation 22 - path length difference

    C2 = 20  #Based on the standard, we are including ground effects so C2 = 20

    for wavelength in lambda_vals:        
        if e == 0:  # We have a single diffracting edges
            C3 = 1  # Equation 20
        else:
            C3 = (1+(5*wavelength/e)**2) / ((1/3)+(5*wavelength/e)**2)  # Equation 20

        zmin = -2*wavelength/(C2*C3)

        #Calculations based on the 1996 version
        if z>0:
            Kmet = math.exp(-(1/2000) * math.sqrt(dss * dsr * d / (2 * z)))
        else:
            Kmet = 1

        Dzlg = 3 + C2 * C3 * z * Kmet/wavelength

        if e==0:  # We have a single diffraction point. Limit to 20 dB
            Dzlg = min(10**2,Dzlg)  
        else:     # We have more than one diffraction point, limit to 25 dB
            Dzlg = min(10**2.5,Dzlg)

        if Dzlg <=0:
            Dz.append(-999)
        else:
            Dz.append(10*math.log10(Dzlg))    


        # This is from the updated, 2024 version of ISO 9613
        #Kmet = math.exp((-1/2000)*math.sqrt((max(dss,dsr)+e)*min(dss,dsr)*d/(2*(z - zmin))))  # Equation 21
        #Dz.append(10* math.log10(1+(2+((C2*C3*z)/wavelength))*Kmet))

    #Limit the attenuation to 20 dB for single edge diffraction and 25 for all other cases
 #   Dz = np.array(Dz)
 #   if e==0:
        #We have a single diffraction edge
 #       Dz=min(20,Dz)
 #   else:
        #We have multiple diffraction edges
 #       Dz=min(25,Dz)

 #   print(Dz)
    return Dz
    
def pathLength(points_array, wavelength):
    """
    Computes the length of the upper boundary (Upper Convex Hull) 
    between the first and last points, filtering out intermediate points 
    that are not at least 'wavelength' distance above the P1-PN line.
    """
    if points_array.shape[0] < 2:
        return 0.0

    P1 = points_array[0]
    PN = points_array[-1]
    
    # --- 1. FILTER POINTS BY MINIMUM CLEARANCE ---
    
    # Vector P1 -> PN
    vec_P1_PN = PN - P1
    # Length of the P1-PN segment (for normalization)
    len_P1_PN = np.linalg.norm(vec_P1_PN)

    if len_P1_PN == 0:
        return 0.0

    # Perpendicular distance formula (using cross product magnitude)
    def perp_distance(P):
        # Vector P1 -> P
        vec_P1_P = P - P1
        
        # 2D Cross Product (magnitude of the parallelogram's area)
        cross_product_mag = np.abs(vec_P1_PN[0] * vec_P1_P[1] - vec_P1_PN[1] * vec_P1_P[0])
        
        # Distance = Area of parallelogram / Base length
        return cross_product_mag / len_P1_PN

    # Start with the endpoints (they must always be included)
    filtered_points = [P1, PN]
    
    # Filter intermediate points
    for i in range(1, len(points_array) - 1):
        P_i = points_array[i]

        # Check if the point is both ABOVE the line (cross product sign) 
        # AND meets the minimum perpendicular distance threshold.
        
        # We need to ensure the point is above the line connecting P1 and PN
        vec_P1_Pi = P_i - P1
        cross_product = vec_P1_PN[0] * vec_P1_Pi[1] - vec_P1_PN[1] * vec_P1_Pi[0]
        
        if cross_product >= 1e-9: # Point is truly above the P1-PN line
            distance_to_line = perp_distance(P_i)
            filtered_points.append(P_i)
            if distance_to_line >= wavelength:
                filtered_points.append(P_i)

    # Convert list back to NumPy array and ensure points are unique
    filtered_points = np.array(filtered_points)
    
    # If only the endpoints remain, the path is just the straight line distance
    if len(filtered_points) <= 2:
        return len_P1_PN
    
    # --- 2. Compute the Convex Hull of the FILTERED set ---
    # The new hull will only include points that meet the height requirement.
    hull = ConvexHull(filtered_points)

    # --- 3. Extract and Order the Upper Hull Vertices ---
    
    # The rest of the logic remains the same, but operates on the filtered set.
    
    # Find points on the hull that are part of the upper chain (above P1-PN line)
    upper_indices = []
    
    for i in hull.vertices:
        P_i = filtered_points[i]
        vec_P1_Pi = P_i - P1
        cross_product = vec_P1_PN[0] * vec_P1_Pi[1] - vec_P1_PN[1] * vec_P1_Pi[0]
        
        # Only include points above the line
        if cross_product >= -1e-9:
            upper_indices.append(i)

    # Use the filtered_points array with the upper_indices
    upper_hull_points = filtered_points[upper_indices]
    
    # Sort these points by X-coordinate to ensure correct segment order
    upper_hull_points = upper_hull_points[np.argsort(upper_hull_points[:, 0])]
    
    # --- 4. Sum Segment Distances ---
    mid_length = 0.0

    if len(upper_hull_points) >3:

        for i in range(1,len(upper_hull_points) - 2):
            point_a = upper_hull_points[i]
            point_b = upper_hull_points[i + 1]
            mid_length += euclidean(point_a, point_b)

    return upper_hull_points

def LOS_broken(points_array):

    # This will check if the line of sight is broken between the source and the receiver
    # Input: points_array
    #
    # Output: True if the line of sight is broken, false if not

   # 1. Calculate the LOS Line Equation (y = m*x + b)
    S = np.array(points_array[0])
    R = np.array(points_array[-1])

    dx = R[0] - S[0]

    # Slope (m)
    m = (R[1] - S[1]) / dx
    
    # Y-intercept (b)
    b = S[1] - m * S[0]

  # 2. Iterate and Check Vertical Clearance
    for i in range(1, len(points_array) - 1):
        Pi = points_array[i]
        x_i = Pi[0]
        y_i = Pi[1]

        # Calculate the height of the Line-of-Sight (LOS) at x_i
        y_los = m * x_i + b
        
        # If the terrain height (y_i) is greater than the LOS height (y_los), the LOS is broken.
        # We use a small tolerance (1e-9) for floating-point safety.
        if y_i > y_los + 1e-9:
            # Obstacle found!
            return True 
            
    return False

def iso_9613_2_max_negative_path_difference(profile_array, hs, hr):
    """
    Computes the maximum negative path length difference (z) for an unblocked 
    line-of-sight path, as required by ISO 9613-2, Formula (23).

    This determines the largest obstruction beneath the direct path.

    Args:
        profile_array (numpy.ndarray): 2D array of [x, y] coordinates 
                                       representing the terrain profile. x must be horizontal distance.
        hs (float): Source height in meters.
        hr (float): Receiver height in meters.

    Returns:
        float: The maximum (least negative) path length difference, z = max(z_n).
    """
    if profile_array.shape[0] < 2:
        return 0.0

    source_point = [0, profile_array[0, 1] + hs]
    receiver_point = [profile_array[-1, 0], profile_array[-1, 1] + hr]

    P1 = np.array(source_point)
    PN = np.array(receiver_point)
    
    # Total 3D distance between S and R (d)
    # NOTE: ISO 9613-2 usually uses the 3D distance 'd' and horizontal distance 'dp'.
    # Assuming profile_array uses horizontal distance for X-axis and height for Y-axis.
    d = euclidean(P1, PN)
    
    # Horizontal projected distance dp (difference in X-coordinates)
    dp = abs(P1[0] - PN[0])
    
    # --- 1. Define the Line-of-Sight Equation (S-R) ---
    
    # Line equation: y = m*x + b
    # Slope (m): (yN - y1) / (xN - x1)
    if dp == 0:
        # Vertical line, assume flat terrain analysis isn't applicable
        return 0.0
        
    m = (PN[1] - P1[1]) / (PN[0] - P1[0])
    # Y-intercept (b): y1 - m*x1
    b = P1[1] - m * P1[0]

    # --- 2. Calculate the Path Length Difference (z) for every point ---
    
    # Formula (22) for z: z = (d_SS + d_SR + e) - d
    # When checking points beneath the line-of-sight path (unblocked), 
    # the ray path is the straight line S-R. In this case, e = 0.
    # Therefore, the path length difference z is calculated as the negative 
    # vertical clearance multiplied by a correction factor, OR we use the
    # simplified definition based on the difference in path geometry.
    
    # For unblocked paths, we must find the maximum NEGATIVE path length difference z_n
    # relative to each terrain point E_n.
    
    # z_n is generally defined by the geometry (Formula 22) relative to the obstacle,
    # but for unblocked paths, the largest negative difference occurs where the vertical 
    # clearance (the distance from the line-of-sight to the terrain point) is smallest.
    
    # For consistency with the standard, we find the largest *vertical clearance* below
    # the S-R line.

    max_negative_z = 0.0 # Start at 0, z is non-positive here (or 0)
    
    for i in range(1, len(profile_array) - 1):
        Pi = profile_array[i] # Current terrain point [x_i, y_i]
        x_i = Pi[0]
        y_i = Pi[1]
        
        # 3. Calculate the height of the line-of-sight (LOS) at x_i
        y_los = m * x_i + b
        
        # 4. Calculate the vertical clearance (Clearance > 0 means terrain is below LOS)
        clearance = y_los - y_i
        
        if clearance > 0:
            # Point Pi is below the line of sight. It is a potential "negative barrier."
            
            # The path length difference z is NOT equal to the vertical clearance.
            # However, for an unblocked path, the largest negative z occurs at the largest clearance.
            # For approximation and finding the maximum obstruction:
            
            # Simplified approach (Focus on finding the geometric maximum obstruction):
            # Calculate the z_n based on the geometry relative to the current point Pi.
            # z_n = (d_SPi + d_PiR) - d
            
            d_SPi = euclidean(P1, Pi)
            d_PiR = euclidean(Pi, PN)
            
            z_n = (d_SPi + d_PiR) - d
            
            # Since the direct path is shorter than the path over the obstacle, z_n will be positive.
            # However, ISO 9613-2 states z is given a NEGATIVE sign if LOS passes above the edge[cite: 629].
            # This is a critical convention difference:
            
            # ISO Definition: If LOS is unblocked (passes above edge), z is NEGATIVE.
            # Geometric definition: z_n = (Diffracted Path) - (Direct Path). Since Diffracted Path > Direct Path, z_n is POSITIVE.
            
            # We follow the ISO convention for unblocked paths (LOS is S-R):
            # The standard implies finding the maximum of the *negative* values of z_n[cite: 630, 631, 633].
            # Therefore, we take the largest POSITIVE value and treat it as the magnitude of the obstruction.
            
            # Maximize the POSITIVE z_n magnitude (which is defined as a negative value in the standard):
            if z_n > max_negative_z:
                max_negative_z = z_n

    # Apply the negative sign convention for unblocked paths (LOS is S-R)
    # The relevant path length difference is the largest (closest to zero) negative value.
    # The standard uses max(z_n) where z_n is negative, which means max_negative_z must be calculated 
    # and then given a negative sign[cite: 631, 633].
    
    return -max_negative_z

def plot_profile(profile_array):
    """
    Creates a graph showing the terrain profile and the straight line of sight (LOS).
    
    Args:
        profile_array (numpy.ndarray): 2D array of [x, y] coordinates 
                                    representing the terrain profile.
    """
    if profile_array.shape[0] < 2:
        print("Cannot plot: Profile array must contain at least two points.")
        return
        
    P1 = profile_array[0]
    PN = profile_array[-1]
    
    # 1. Define the Line of Sight (LOS)
    x_los = np.array([P1[0], PN[0]])
    y_los = np.array([P1[1], PN[1]])
    
    # 2. Determine the location of the Maximum Obstruction (for highlighting)
    # The magnitude of z (positive value) is the path length difference that causes
    # the maximum deviation from the straight line path.
     
    # In this unblocked scenario, z_mag occurs at the point Pi where the path S-Pi-R 
    # is longest compared to the direct path S-R. We iterate to find that point.
    
    d_SR = euclidean(P1, PN)
    max_dev = 0
    max_dev_point = None
    
    # Find the intermediate point that causes the path length deviation z
    for i in range(1, len(profile_array) - 1):
        Pi = profile_array[i]
        d_SPi = euclidean(P1, Pi)
        d_PiR = euclidean(Pi, PN)
        z_n = (d_SPi + d_PiR) - d_SR
        
        if z_n > max_dev:
            max_dev = z_n
            max_dev_point = Pi

    # 3. Create the Plot
    plt.figure(figsize=(10, 6))
    
    # Plot 1: Terrain Profile (The actual segmented path)
    plt.plot(profile_array[:, 0], profile_array[:, 1], 
            color='black', 
            linewidth=2, 
            label='Terrain Profile (Sound Path)',
            zorder=2)
            
    # Plot 2: Straight Line of Sight (LOS)
    plt.plot(x_los, y_los, 
            color='red', 
            linestyle='--', 
            alpha=0.6, 
            label='Line of Sight (S to R)',
            zorder=1)

    # Plot 3: Highlight the Max Deviation Point
    if max_dev_point is not None:
        # Calculate vertical clearance at the max deviation point for display
        
        # Line equation: y = m*x + b
        m = (PN[1] - P1[1]) / (PN[0] - P1[0])
        b = P1[1] - m * P1[0]
        y_los_at_max = m * max_dev_point[0] + b
        
        plt.scatter(max_dev_point[0], max_dev_point[1], 
                    color='blue', 
                    s=100, 
                    zorder=3,
                    label='Max Obstruction Point')
        
        # Draw a vertical line from LOS down to the terrain
        plt.plot([max_dev_point[0], max_dev_point[0]], 
                [max_dev_point[1], y_los_at_max], 
                color='blue', 
                linestyle=':', 
                linewidth=1,
                zorder=1)
        
        plt.text(max_dev_point[0] + 2, y_los_at_max - (y_los_at_max - max_dev_point[1])/2, 
                'words', 
                color='blue', 
                fontsize=10)


    # 4. Final Formatting
    plt.title(f'ISO 9613-2 Path Profile: Unblocked Propagation (m)', fontsize=14)
    plt.xlabel('Horizontal Distance ($d_p$) (m)', fontsize=12)
    plt.ylabel('Elevation (m)', fontsize=12)
    plt.legend(loc='lower left')
    plt.grid(True, linestyle=':', alpha=0.7)
    plt.gca().set_aspect('equal', adjustable='box') # Optional: Makes vertical scale match horizontal
    plt.show()

def plot_screen_path(points_array, screening_path_points, hs, hr):

    x_array = points_array[:, 0]
    y_array_original = points_array[:, 1]
    y_array_modified = y_array_original.copy()
    y_array_modified[0] += hs
    y_array_modified[-1] += hr

        # --- THE RESULTS ---
    plt.figure(figsize=(14, 7))
    
    # Plot the original ground profile
    plt.plot(x_array, y_array_original, color='saddlebrown', linestyle='-', linewidth=2, label='Original Ground Profile')
    
    # Plot the full set of points including source/receiver heights
    plt.plot(x_array, y_array_modified, color='gray', linestyle=':', marker='.', markersize=4, label='Ground + S/R Heights')

    # Plot the final calculated screening path
    if screening_path_points.any():
        plt.plot(screening_path_points[:, 0], screening_path_points[:, 1], color='red', linestyle='-', marker='o', linewidth=2.5, markersize=6, label=f'Screening Path')

    # Add labels and title
    plt.title('Visualization of Screening Path Calculation', fontsize=16)
    plt.xlabel('Distance from Source (m)', fontsize=12)
    plt.ylabel('Elevation (m)', fontsize=12)
    plt.grid(True, linestyle='--', alpha=0.7)
    plt.legend()
    plt.tight_layout()
    
    # Show the plot
    plt.show()