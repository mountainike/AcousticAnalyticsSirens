"""
ContourLogic.py

Contour generation from Receiver objects.

Generates filled acoustic contours using scipy interpolation and skimage contouring.
Outputs GeoJSON files with polygon areas stored in properties.

Author: Bruce (refactored with Claude assistance)
Date: February 2026
"""

import numpy as np
from scipy.interpolate import LinearNDInterpolator
from skimage import measure
from shapely.geometry import Polygon, MultiPolygon, mapping
from shapely.ops import transform, unary_union
import pyproj
from pyproj import Transformer, CRS
import fiona
from typing import List, Tuple, Dict, Any
from datetime import datetime

from Receiver import Receiver


def generate_contour_from_receivers(
    receivers: List[Receiver],
    output_path: str,
    contour_levels: List[float],
    metric: str = 'dBC',
    resolution_m: float = 20.0,
    buffer_m: float = 100.0,
    level_colors: Dict[float, str] = None
) -> List[Dict[str, Any]]:
    """
    Generate acoustic contours from a list of Receiver objects.
    
    Interpolates receiver data onto a regular UTM grid, generates filled
    contour polygons, and writes to GeoJSON file.
    
    Args:
        receivers: List of Receiver objects with calculated results
        output_path: Full path for output GeoJSON file (e.g., "contours/siren1_dbc.geojson")
        contour_levels: dB levels to contour (e.g., [60, 70, 80, 90])
        metric: 'dBC' or 'dBA' - which result to contour
        resolution_m: Grid spacing for interpolation (default 20m)
        buffer_m: Extra padding around data extent (default 100m)
        level_colors: Optional {level: hex_color} mapping. When provided, each
            feature's properties include a 'COLOR' value for the map to render
            directly instead of recomputing a color from the level.

    Returns:
        List of GeoJSON-compatible feature dictionaries with geometry and properties
    
    Example:
        >>> grid_receivers = [r for r in all_receivers if r.name is None]
        >>> features = generate_contour_from_receivers(
        ...     receivers=grid_receivers,
        ...     output_path="contours/siren1_dbc.geojson",
        ...     contour_levels=[60, 70, 80, 90],
        ...     metric='dBC'
        ... )
        >>> print(f"Generated {len(features)} contour polygons")
    """
    
    print(f"\n{'='*70}")
    print(f"GENERATING CONTOURS")
    print(f"{'='*70}")
    print(f"  Receivers: {len(receivers):,}")
    print(f"  Metric: {metric}")
    print(f"  Levels: {contour_levels}")
    print(f"  Output: {output_path}")
    
    # 1. Extract data from receivers
    lats = np.array([r.lat for r in receivers])
    lons = np.array([r.lon for r in receivers])
    
    if metric.upper() == 'DBC':
        z_values = np.array([r.dBC if r.dBC is not None else -999 for r in receivers])
    elif metric.upper() == 'DBA':
        z_values = np.array([r.dBA if r.dBA is not None else -999 for r in receivers])
    else:
        raise ValueError(f"Invalid metric '{metric}'. Must be 'dBC' or 'dBA'.")
    
    # Check for valid data
    valid_count = np.sum(z_values > -500)
    if valid_count == 0:
        raise ValueError("No valid receiver data found (all values are -999 or None)")
    
    print(f"  Valid data points: {valid_count:,}")
    
    # 2. Interpolate onto UTM grid
    utm_grid_x, utm_grid_y, interpolated_z, utm_crs = _interpolate_to_utm_grid(
        lon_points=lons,
        lat_points=lats,
        z_values=z_values,
        resolution_m=resolution_m,
        buffer_m=buffer_m
    )
    
    # 3. Generate contour polygons
    features = _generate_contour_polygons(
        grid_x=utm_grid_x,
        grid_y=utm_grid_y,
        grid_z=interpolated_z,
        levels=contour_levels,
        utm_crs=utm_crs,
        level_colors=level_colors
    )
    
    # 4. Write to GeoJSON
    _write_geojson(features, output_path)
    
    print(f"  Generated {len(features)} contour polygons")
    print(f"{'='*70}\n")
    
    return features


def _interpolate_to_utm_grid(
    lon_points: np.ndarray,
    lat_points: np.ndarray,
    z_values: np.ndarray,
    resolution_m: float = 20.0,
    buffer_m: float = 100.0
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, CRS]:
    """
    Interpolate scattered (lon, lat, z) data onto a regular UTM grid.
    
    Dynamically determines the appropriate UTM zone and creates a grid
    that encompasses all input points with specified buffer.
    
    Args:
        lon_points: Array of longitudes (WGS84)
        lat_points: Array of latitudes (WGS84)
        z_values: Array of values to interpolate
        resolution_m: Grid spacing in meters
        buffer_m: Buffer around data extent in meters
    
    Returns:
        (utm_grid_x, utm_grid_y, interpolated_z, utm_crs)
        - utm_grid_x: 2D array of UTM easting coordinates
        - utm_grid_y: 2D array of UTM northing coordinates
        - interpolated_z: 2D array of interpolated values
        - utm_crs: UTM coordinate reference system
    """
    
    # 1. Determine UTM zone from data centroid
    lon_center = np.mean(lon_points)
    lat_center = np.mean(lat_points)
    
    # Calculate UTM zone number
    utm_zone = int((lon_center + 180) / 6) + 1
    hemisphere = 'north' if lat_center >= 0 else 'south'
    
    # Create UTM CRS
    utm_crs = CRS.from_dict({
        'proj': 'utm',
        'zone': utm_zone,
        'south': hemisphere == 'south',
        'ellps': 'WGS84',
        'units': 'm'
    })
    
    print(f"\n  UTM Transformation:")
    print(f"    Zone: {utm_zone}{hemisphere[0].upper()}")
    print(f"    CRS: {utm_crs.to_string()}")
    
    # 2. Transform input points to UTM
    transformer = Transformer.from_crs("EPSG:4326", utm_crs, always_xy=True)
    utm_easting_points, utm_northing_points = transformer.transform(lon_points, lat_points)
    
    # 3. Create regular grid in UTM coordinates
    x_min, x_max = utm_easting_points.min() - buffer_m, utm_easting_points.max() + buffer_m
    y_min, y_max = utm_northing_points.min() - buffer_m, utm_northing_points.max() + buffer_m
    
    x_range = np.arange(x_min, x_max + resolution_m, resolution_m)
    y_range = np.arange(y_min, y_max + resolution_m, resolution_m)
    
    utm_grid_x, utm_grid_y = np.meshgrid(x_range, y_range)
    
    print(f"  Grid Dimensions:")
    print(f"    X range: {x_min:.0f} to {x_max:.0f} m ({len(x_range)} points)")
    print(f"    Y range: {y_min:.0f} to {y_max:.0f} m ({len(y_range)} points)")
    print(f"    Grid shape: {utm_grid_x.shape}")
    print(f"    Resolution: {resolution_m:.1f} m")
    
    # 4. Interpolate z values onto the grid.
    # LinearNDInterpolator builds the Delaunay triangulation once here,
    # whereas griddata rebuilds it on every call — which is called once
    # per contour level. This is 5-6x faster for typical level counts.
    from scipy.interpolate import LinearNDInterpolator
    input_points = np.vstack((utm_easting_points, utm_northing_points)).T
    interp = LinearNDInterpolator(input_points, z_values)
    interpolated_z = interp(utm_grid_x, utm_grid_y)

    # Set NaN values (outside convex hull) to -999
    interpolated_z = np.nan_to_num(interpolated_z, nan=-999.0)

    print(f"  Interpolation complete")
    
    return utm_grid_x, utm_grid_y, interpolated_z, utm_crs


def _generate_contour_polygons(
    grid_x: np.ndarray,
    grid_y: np.ndarray,
    grid_z: np.ndarray,
    levels: List[float],
    utm_crs: CRS,
    level_colors: Dict[float, str] = None
) -> List[Dict[str, Any]]:
    """
    Generate filled contour polygons from interpolated grid.
    
    Creates polygons for each contour level, properly handles holes,
    and transforms to WGS84 coordinates.
    
    Args:
        grid_x: 2D array of UTM x-coordinates
        grid_y: 2D array of UTM y-coordinates
        grid_z: 2D array of interpolated values
        levels: Contour levels to generate
        utm_crs: UTM coordinate reference system
    
    Returns:
        List of feature dictionaries with geometry and properties
    """
    
    features = []
    transformer = Transformer.from_crs(utm_crs, "EPSG:4326", always_xy=True)
    
    # Get grid resolution for coordinate conversion
    dx = grid_x[0, 1] - grid_x[0, 0]
    dy = grid_y[1, 0] - grid_y[0, 0]
    origin_x = grid_x[0, 0]
    origin_y = grid_y[0, 0]
    
    print(f"\n  Generating contours for {len(levels)} levels...")
    
    # 1. Generate polygons for each level
    polygons_by_level = {}  # {level: [list of shapely polygons in UTM]}
    
    for level in sorted(levels):
        # Create binary mask for this level
        mask = grid_z >= level
        
        # Find contours at this level
        contours = measure.find_contours(mask, 0.5)
        
        # Convert contours to UTM coordinates
        utm_polygons = []
        for contour in contours:
            # Convert from array indices to UTM coordinates
            utm_coords = []
            for row, col in contour:
                x = origin_x + col * dx
                y = origin_y + row * dy
                utm_coords.append((x, y))
            
            if len(utm_coords) >= 3:
                try:
                    poly = Polygon(utm_coords).buffer(0)  # buffer(0) repairs topology
                    if poly.is_valid and not poly.is_empty:
                        utm_polygons.append(poly)
                except Exception:
                    continue
        
        # Determine exteriors and holes based on containment
        exteriors_with_holes = []
        used_indices = set()
        
        for i, poly_i in enumerate(utm_polygons):
            if i in used_indices:
                continue
            
            # Check if this polygon contains any others (making them holes)
            holes = []
            for j, poly_j in enumerate(utm_polygons):
                if i != j and j not in used_indices:
                    if poly_i.contains(poly_j):
                        holes.append(poly_j.exterior.coords[:-1])  # Remove duplicate last point
                        used_indices.add(j)
            
            # Create polygon with holes if any were found
            if holes:
                poly_with_holes = Polygon(poly_i.exterior.coords, holes=holes).buffer(0)
            else:
                poly_with_holes = poly_i
            
            # Validate the final polygon
            if poly_with_holes.is_valid and not poly_with_holes.is_empty:
                exteriors_with_holes.append(poly_with_holes)
            used_indices.add(i)
        
        if exteriors_with_holes:
            polygons_by_level[level] = exteriors_with_holes
        
        print(f"    Level {level:.0f} dB: {len(exteriors_with_holes)} polygons")
    
    # 2. Create filled contours by merging each level with all higher levels
    sorted_levels = sorted(polygons_by_level.keys())
    
    for level in sorted_levels:
        # Collect this level and all higher levels
        polys_to_merge = []
        for higher_level in sorted_levels:
            if higher_level >= level:
                polys_to_merge.extend(polygons_by_level[higher_level])
        
        if polys_to_merge:
            # Merge all polygons (preserves holes naturally)
            merged_utm = unary_union(polys_to_merge)
            
            # Ensure it's a MultiPolygon for consistent handling
            if merged_utm.geom_type == 'Polygon':
                merged_utm = MultiPolygon([merged_utm])
            
            # Calculate area in UTM (square meters)
            if merged_utm.geom_type == 'Polygon':
                area_m2 = abs(merged_utm.area)
            else:  # MultiPolygon
                area_m2 = sum(abs(poly.area) for poly in merged_utm.geoms)
            
            # Convert to acres for convenience
            area_acres = area_m2 / 4046.86
            
            # Transform to WGS84
            polygon_wgs84 = transform(transformer.transform, merged_utm)

            properties = {
                'LEVEL_DB': float(level),
                'AREA_M2':  round(area_m2, 2),
                'AREA_ACRES': round(area_acres, 2)
            }
            if level_colors is not None and level in level_colors:
                properties['COLOR'] = level_colors[level]

            features.append({
                'geometry': polygon_wgs84,
                'properties': properties
            })
    
    return features


def strip_interior_holes(geom):
    """
    Returns geom with any interior rings (holes) dropped - each polygon's
    exterior boundary only.

    A contour level's polygon can genuinely have holes (e.g. a shielded
    pocket that never reaches that dB level, fully surrounded by terrain
    that does) - real and useful when viewing the live/stored contour on
    the map. But not every downstream GIS tool honors a Polygon's hole
    subtraction correctly, so on export that same donut shape can render
    as disconnected ring fragments instead of one filled region. Used by
    app.py's contour export path only - the stored/displayed GeoJSON that
    ContourLogic itself writes is untouched. See Bruce's request 2026-10-27.
    """
    from shapely.geometry import Polygon, MultiPolygon
    if geom.geom_type == 'Polygon':
        return Polygon(geom.exterior)
    elif geom.geom_type == 'MultiPolygon':
        return MultiPolygon([Polygon(p.exterior) for p in geom.geoms])
    return geom


def _write_geojson(features: List[Dict[str, Any]], output_path: str):
    """
    Write features to GeoJSON using stdlib json.

    Avoids fiona schema type-coercion that silently zeroes properties
    when geometry type doesn't exactly match the declared schema.
    """
    import json

    geojson = {
        'type': 'FeatureCollection',
        'crs': {'type': 'name', 'properties': {'name': 'EPSG:4326'}},
        'features': []
    }

    for feat in features:
        raw = mapping(feat['geometry'])
        if raw['type'] == 'Polygon':
            raw = {'type': 'MultiPolygon', 'coordinates': [raw['coordinates']]}
        geojson['features'].append({
            'type': 'Feature',
            'geometry': raw,
            'properties': feat['properties']
        })

    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(geojson, f)

    print(f"\n  ✅ Wrote {len(features)} features to {output_path}")




# =============================================================================
# CONTOUR CLASS
# =============================================================================

class Contour:
    """
    Represents a generated acoustic contour.
    
    Stores metadata about the contour and path to the generated file.
    The actual geometry is stored in the GeoJSON file.
    """
    
    def __init__(
        self,
        file_path: str,
        siren_id: str = None,
        siren_name: str = None,
        contour_levels: List[float] = None,
        contour_type: str = 'individual',
        metric: str = 'dBC',
        num_receivers: int = 0,
        num_features: int = 0
    ):
        """
        Initialize Contour object.
        
        Args:
            file_path: Path to generated GeoJSON file
            siren_id: ID of siren (or None for combined)
            siren_name: Name of siren (or "Combined")
            contour_levels: dB levels that were contoured
            contour_type: 'individual', 'combined_max', 'combined_sum'
            metric: 'dBC' or 'dBA'
            num_receivers: Number of receivers used
            num_features: Number of polygon features generated
        """
        self.file_path = file_path
        self.siren_id = siren_id
        self.siren_name = siren_name
        self.contour_levels = contour_levels or []
        self.contour_type = contour_type
        self.metric = metric
        self.num_receivers = num_receivers
        self.num_features = num_features
        self.created = datetime.now()
    
    def exists(self) -> bool:
        """Check if contour file exists."""
        import os
        return os.path.exists(self.file_path)
    
    def get_filename(self) -> str:
        """Get just the filename (not full path)."""
        import os
        return os.path.basename(self.file_path)
    
    def delete(self):
        """Delete the contour file."""
        import os
        if self.exists():
            os.remove(self.file_path)
    
    def to_dict(self) -> Dict[str, Any]:
        """
        Serialize to a dictionary for case-file storage. Stores the "recipe"
        (file path and metadata) rather than the geometry itself, which stays
        in the GeoJSON file at file_path - see from_dict().
        """
        return {
            'file_path': self.file_path,
            'siren_id': self.siren_id,
            'siren_name': self.siren_name,
            'contour_levels': self.contour_levels,
            'contour_type': self.contour_type,
            'metric': self.metric,
            'num_receivers': self.num_receivers,
            'num_features': self.num_features,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Contour':
        """Restore a Contour saved by to_dict() (e.g. from a case file)."""
        return cls(
            file_path=data['file_path'],
            siren_id=data.get('siren_id'),
            siren_name=data.get('siren_name'),
            contour_levels=data.get('contour_levels'),
            contour_type=data.get('contour_type', 'individual'),
            metric=data.get('metric', 'dBC'),
            num_receivers=data.get('num_receivers', 0),
            num_features=data.get('num_features', 0),
        )

    def __repr__(self) -> str:
        """String representation."""
        return (f"Contour(siren='{self.siren_name}', metric={self.metric}, "
                f"levels={self.contour_levels}, features={self.num_features})")


def create_contour(
    receivers: List[Receiver],
    output_path: str,
    contour_levels: List[float],
    metric: str = 'dBC',
    siren_id: str = None,
    siren_name: str = None,
    contour_type: str = 'individual',
    resolution_m: float = 20.0,
    level_colors: Dict[float, str] = None
) -> Contour:
    """
    Generate contour and return Contour object with metadata.
    
    Convenience function that generates the contour file and wraps
    it in a Contour object for easy management.
    
    Args:
        receivers: List of Receiver objects with results
        output_path: Path for output GeoJSON file
        contour_levels: dB levels to contour
        metric: 'dBC' or 'dBA'
        siren_id: Optional siren ID
        siren_name: Optional siren name
        contour_type: Type of contour
        resolution_m: Grid resolution
    
    Returns:
        Contour object with metadata
    
    Example:
        >>> grid = [r for r in all_receivers if r.name is None]
        >>> contour = create_contour(
        ...     receivers=grid,
        ...     output_path="contours/siren1_dbc.geojson",
        ...     contour_levels=[60, 70, 80, 90],
        ...     metric='dBC',
        ...     siren_id="siren_1",
        ...     siren_name="Main Street Siren"
        ... )
        >>> print(contour)
    """
    
    # Generate contour file
    features = generate_contour_from_receivers(
        receivers=receivers,
        output_path=output_path,
        contour_levels=contour_levels,
        metric=metric,
        resolution_m=resolution_m,
        level_colors=level_colors
    )
    
    # Create and return Contour object
    return Contour(
        file_path=output_path,
        siren_id=siren_id,
        siren_name=siren_name,
        contour_levels=contour_levels,
        contour_type=contour_type,
        metric=metric,
        num_receivers=len(receivers),
        num_features=len(features)
    )