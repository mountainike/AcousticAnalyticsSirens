import numpy as np
import rasterio
from typing import Tuple, List, Optional
import warnings
import math

# Define custom types
Point3D = np.ndarray  # Array [x, y, z]

def calculate_3d_distance(p1: Point3D, p2: Point3D) -> float:
    """Calculates the Euclidean (3D) distance between two points."""
    p1, p2 = np.asarray(p1), np.asarray(p2)
    return np.sqrt(np.sum((p1 - p2)**2))

def calculate_lateral_path_parameters(
    src: Point3D,
    rec: Point3D,
    D_opt_L: Point3D,
    D_opt_R: Point3D
) -> Tuple[float, float, float]:
    """
    Calculates the minimum path lengths and the direct distance based on 
    the two optimal diffraction points found.
    
    Returns: (min_path_left, min_path_right, d_total)
    """
    d_total = calculate_3d_distance(src, rec)
    
    # Calculate path length for the left path (S -> D_opt_L -> R)
    min_path_left = calculate_3d_distance(src, D_opt_L) + calculate_3d_distance(D_opt_L, rec)
    
    # Calculate path length for the right path (S -> D_opt_R -> R)
    min_path_right = calculate_3d_distance(src, D_opt_R) + calculate_3d_distance(D_opt_R, rec)
    
    return min_path_left, min_path_right, d_total


def find_optimal_paths_raster_geodesic(
    src: Point3D,
    rec: Point3D,
    ELV: rasterio.io.DatasetReader,
    lateral_search_distance: float = 250.0,
) -> Tuple[float, float, np.ndarray, float, Point3D, Point3D]:
    """
    [PRIMARY ENTRY POINT]
    
    Performs the geodesic search for the minimal lateral path around a general 
    terrain obstacle using dynamically determined sampling resolution.
    
    The algorithm finds the point D on the terrain shoulder (left and right) that minimizes 
    the total 3D travel distance: P_min = Dist(Source, D) + Dist(D, Receiver).
    
    Args:
        src (Point3D): Source coordinates [X, Y, Z].
        rec (Point3D): Receiver coordinates [X, Y, Z].
        ELV (rasterio.io.DatasetReader): The open rasterio dataset (DEM/GeoTIFF).
        lateral_search_distance (float, optional): The maximum horizontal distance
            (perpendicular to the S-R line) to search for the obstacle's shoulder (meters). 
            Defaults to 250.0 m.

    Returns: 
        Tuple[float, float, np.ndarray, float, Point3D, Point3D]:
        1. min_path_left (float): Minimum path length (m) for the Left lateral detour (P_L).
        2. min_path_right (float): Minimum path length (m) for the Right lateral detour (P_R).
        3. all_candidates_array (np.ndarray): All sampled 3D points used in the search (for visualization/debugging).
        4. d_total (float): Direct 3D distance between Source and Receiver (LOS distance).
        5. D_opt_L (Point3D): Coordinates of the Optimal Diffraction Point on the Left side.
        6. D_opt_R (Point3D): Coordinates of the Optimal Diffraction Point on the Right side.
    """
    
    src = np.asarray(src)
    rec = np.asarray(rec)
    d_total = calculate_3d_distance(src, rec)
    
    # --- 1. DYNAMIC SAMPLING CALCULATION (for accuracy/efficiency) ---
    try:
        raster_res = ELV.res[0]
    except Exception:
        warnings.warn("Could not determine raster resolution. Using default sampling (10m).")
        raster_res = 10.0
        
    sampling_distance = 0.5 * raster_res
    s_h, r_h = src[:2], rec[:2]
    total_horizontal_dist = np.linalg.norm(r_h - s_h)

    # Calculate required search density
    longitudinal_slices = max(5, math.ceil(total_horizontal_dist / sampling_distance))
    points_per_slice = max(5, math.ceil(lateral_search_distance / sampling_distance))
    
    
    # --- 2. GEOMETRY SETUP ---
    vec_sr_unit = (r_h - s_h) / total_horizontal_dist
    vec_normal = np.array([-vec_sr_unit[1], vec_sr_unit[0]])

    all_candidates = []
    
    # --- 3. CANDIDATE GENERATION (Both Sides) ---
    for i in range(longitudinal_slices + 1):
        t = i / longitudinal_slices
        longitudinal_position = s_h + t * vec_sr_unit * total_horizontal_dist
        
        # Generate candidates spanning the total search distance (-D to +D)
        lateral_offsets = np.linspace(-lateral_search_distance, lateral_search_distance, 2 * points_per_slice)
        slice_candidates_h = longitudinal_position + np.outer(lateral_offsets, vec_normal)
        all_candidates.extend(slice_candidates_h)

    if not all_candidates:
        return d_total, d_total, np.empty((0, 3)), d_total, src, rec

    D_candidates_h = np.array(all_candidates)
    
    # --- 4. BULK SAMPLING AND 3D ARRAY ---
    try:
        elevations = ELV.sample(D_candidates_h, 1)
        D_candidates_3d = np.hstack((D_candidates_h, np.array(list(elevations)).reshape(-1, 1)))
    except Exception as e:
        warnings.warn(f"Rasterio sampling error: {e}. Returning default distances.")
        return d_total, d_total, np.empty((0, 3)), d_total, src, rec

    # --- 5. MINIMAL PATH SEARCH (Vectorized Geodesic) ---
    
    valid_mask = (D_candidates_3d[:, 2] != ELV.nodata) & np.isfinite(D_candidates_3d[:, 2])
    D_candidates_3d = D_candidates_3d[valid_mask]
    
    if D_candidates_3d.shape[0] == 0:
        return d_total, d_total, D_candidates_3d, d_total, src, rec
    
    src_array = np.tile(src, (D_candidates_3d.shape[0], 1))
    rec_array = np.tile(rec, (D_candidates_3d.shape[0], 1))
    
    # Calculate P_total = Dist(S, D) + Dist(D, R) for every single candidate
    distances_s = np.linalg.norm(D_candidates_3d - src_array, axis=1)
    distances_r = np.linalg.norm(D_candidates_3d - rec_array, axis=1)
    total_path_lengths = distances_s + distances_r
    
    # 6. Separate Left/Right and Find Minimums
    
    # Determine which side of the S-R line each point falls on (using 2D cross product)
    # Vec_SR = r_h - s_h
    # Vec_S_D = D_h - s_h
    vec_sr_h = rec[:2] - src[:2]
    vec_s_d_h = D_candidates_3d[:, :2] - src[:2]
    
    cross_products = vec_sr_h[0] * vec_s_d_h[:, 1] - vec_sr_h[1] * vec_s_d_h[:, 0]
    
    # Left Side: Cross Product > 0 (assuming standard coordinate system)
    left_mask = cross_products > 1e-6
    # Right Side: Cross Product < 0
    right_mask = cross_products < -1e-6
    
    # Process Left Side
    if np.any(left_mask):
        left_paths = total_path_lengths[left_mask]
        left_candidates = D_candidates_3d[left_mask]
        min_idx_L = np.argmin(left_paths)
        min_path_left = left_paths[min_idx_L]
        D_opt_L = left_candidates[min_idx_L]
    else:
        min_path_left = d_total # Fallback to LOS if no candidates found
        D_opt_L = src # Use S as proxy point
        
    # Process Right Side
    if np.any(right_mask):
        right_paths = total_path_lengths[right_mask]
        right_candidates = D_candidates_3d[right_mask]
        min_idx_R = np.argmin(right_paths)
        min_path_right = right_paths[min_idx_R]
        D_opt_R = right_candidates[min_idx_R]
    else:
        min_path_right = d_total # Fallback to LOS if no candidates found
        D_opt_R = src # Use S as proxy point

    return min_path_left, min_path_right, D_candidates_3d, d_total, D_opt_L, D_opt_R


def calculate_z(P_min: float, d_total: float) -> float:
    """Calculates the ISO 9613-2 Path Length Difference (z)."""
    return max(0.0, P_min - d_total)

# --- ACOUSTIC CALCULATION (for completeness) ---

def calculate_A_bar(z: float, f: float) -> float:
    """Calculates the ISO 9613-2 lateral barrier attenuation (A_bar = Dz)."""
    c = 340.0
    _lambda = c / f
    C2 = 20.0 
    
    z_eff = max(0.0, z)
    # C3=1 (single diff), K_met=1 (lateral diff)
    Dz_arg = 3.0 + (C2 / _lambda) * 1.0 * z_eff * 1.0
    
    Dz = 10.0 * np.log10(max(1.0, Dz_arg))
    A_bar = min(20.0, Dz) # Max limit for single diffraction
    return A_bar
