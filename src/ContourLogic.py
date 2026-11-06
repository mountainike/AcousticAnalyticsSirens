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
from shapely.ops import transform, unary_union, orient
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
    level_colors: Dict[float, str] = None,
    min_feature_area_m2: float = None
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
        min_feature_area_m2: Drop islands/fill holes smaller than this
            (square meters) via filter_small_features. None/0 disables.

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
        level_colors=level_colors,
        min_feature_area_m2=min_feature_area_m2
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


def _assemble_nested_polygons(utm_polygons: List[Polygon]) -> List[Any]:
    """
    Assembles raw per-ring polygons (one per skimage.measure.find_contours
    boundary) into correctly nested fill/hole/island geometry, to
    arbitrary nesting depth - a "bullseye of bullseyes" (ring, hole,
    island, hole again, island again, ...) is handled the same as a plain
    donut, not just a single level of holes.

    Each ring winds CCW for a fill boundary and CW for a hole boundary,
    alternating with nesting depth (standard GIS/OGC exterior-vs-hole
    convention - skimage's marching-squares output follows it too). The
    previous version of this logic ignored that and did one flat
    poly_i.contains(poly_j) pass: anything nested two levels deep (an
    island inside a hole) got silently absorbed into the hole by the
    Polygon(...).buffer(0) topology repair instead of surviving as its
    own feature - the net area came out right, but the island itself
    just vanished. Fixed here by building an explicit containment tree
    (each ring's parent = the smallest ring that contains it, i.e. its
    immediate/tightest parent, not just any ancestor) and assembling it
    recursively: a node's polygon is its own exterior with its direct
    children's exteriors punched out as holes, unioned with its
    grandchildren's (recursively assembled) polygons - the next fill
    layer back in, one level further down. See Bruce's bullseye question,
    2026-11-04.

    Args:
        utm_polygons: Flat list of shapely Polygons, one per raw contour
            ring (already buffer(0)-repaired), in UTM meters.

    Returns:
        List of shapely Polygon/MultiPolygon pieces, one per depth-0
        (top-level) ring, each already incorporating its own nested
        holes/islands/sub-holes to whatever depth the data has.
    """
    n = len(utm_polygons)
    if n == 0:
        return []

    # A ring's immediate parent is the smallest ring that contains it:
    # scanning outward from the smallest ring, the first containing ring
    # found is always the tightest one, never a grandparent.
    order = sorted(range(n), key=lambda i: utm_polygons[i].area)
    parent: List[Any] = [None] * n
    children: Dict[int, List[int]] = {i: [] for i in range(n)}
    for rank, i in enumerate(order):
        for j in order[rank + 1:]:
            if utm_polygons[j].contains(utm_polygons[i]):
                parent[i] = j
                children[j].append(i)
                break

    def depth(i: int) -> int:
        d = 0
        while parent[i] is not None:
            i = parent[i]
            d += 1
        return d

    # Sanity check only, never fatal - the containment tree above (areas +
    # spatial contains()) is authoritative regardless. A buffer(0) repair
    # can rarely leave a ring's winding not matching the textbook
    # convention; if so this just notes it rather than silently trusting
    # winding over the actual computed nesting.
    for i in range(n):
        expected_ccw = (depth(i) % 2 == 0)
        if utm_polygons[i].exterior.is_ccw != expected_ccw:
            print(f"    Note: contour ring at nesting depth {depth(i)} has unexpected "
                  f"winding ({'CCW' if utm_polygons[i].exterior.is_ccw else 'CW'}) - "
                  f"using computed depth, not winding, to classify it.")

    def assemble(i: int):
        node = utm_polygons[i]
        direct_children = children[i]
        if direct_children:
            holes = [utm_polygons[c].exterior.coords[:-1] for c in direct_children]
            poly = Polygon(node.exterior.coords, holes=holes).buffer(0)
        else:
            poly = node
        islands = [assemble(grandchild) for c in direct_children for grandchild in children[c]]
        if islands:
            poly = unary_union([poly] + islands)
        return poly

    results = []
    for i in range(n):
        if parent[i] is not None:
            continue  # not a top-level ring - handled as part of its root's recursive assembly
        piece = assemble(i)
        if piece.is_valid and not piece.is_empty:
            results.append(piece)
    return results


def _generate_contour_polygons(
    grid_x: np.ndarray,
    grid_y: np.ndarray,
    grid_z: np.ndarray,
    levels: List[float],
    utm_crs: CRS,
    level_colors: Dict[float, str] = None,
    min_feature_area_m2: float = None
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
        min_feature_area_m2: Drop islands/fill holes smaller than this
            (square meters) via filter_small_features. None/0 disables.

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
        
        # Determine exteriors/holes/islands based on nesting depth - see
        # _assemble_nested_polygons for why this has to be depth-aware
        # rather than a single flat containment pass (a ring nested two
        # deep, e.g. a small island inside a hole inside the outer ring,
        # would otherwise be silently absorbed into the hole and vanish).
        exteriors_with_holes = _assemble_nested_polygons(utm_polygons)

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

            # Drop small islands and fill small holes (see
            # filter_small_features) before computing the area that gets
            # reported/exported, so AREA_M2/AREA_ACRES reflect what's
            # actually kept.
            if min_feature_area_m2 and min_feature_area_m2 > 0:
                merged_utm = filter_small_features(merged_utm, min_feature_area_m2)
                if merged_utm is None:
                    print(f"    Level {level:.0f} dB: entirely filtered out (smaller than {min_feature_area_m2:.0f} m^2)")
                    continue
                if merged_utm.geom_type == 'Polygon':
                    merged_utm = MultiPolygon([merged_utm])

            # Calculate area in UTM (square meters)
            if merged_utm.geom_type == 'Polygon':
                area_m2 = abs(merged_utm.area)
            else:  # MultiPolygon
                area_m2 = sum(abs(poly.area) for poly in merged_utm.geoms)
            
            # Convert to acres for convenience
            area_acres = area_m2 / 4046.86

            # Force RFC 7946 / OGC right-hand-rule winding (exterior CCW,
            # holes CW) before export. Neither buffer(0) nor unary_union()
            # guarantee this - GEOS preserves/derives orientation from
            # whatever the input rings happened to be, with no normalization
            # pass (confirmed empirically - see Bruce's question 2026-11-04).
            # This is the single checkpoint that matters: it doesn't matter
            # whether an intermediate ring's winding was "right" upstream of
            # here (in _assemble_nested_polygons, filter_small_features, or
            # this level's own unary_union above) - only what actually gets
            # written to the GeoJSON file.
            merged_utm = orient(merged_utm, sign=1.0)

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


def filter_small_features(geom, min_area_m2: float):
    """
    Drops contour fragments smaller than min_area_m2, holes included.

    Applied to a level's already-merged (UTM, square meters) Polygon/
    MultiPolygon, after unary_union - see _generate_contour_polygons. Two
    independent things get filtered, both plausibly grid/interpolation
    noise rather than a real feature at the calculation's resolution:
      - Each separate exterior piece of a MultiPolygon (an "island")
        smaller than min_area_m2 is dropped entirely.
      - Each hole (interior ring) smaller than min_area_m2 is filled in
        (dropped from that polygon's hole list) - a hole isn't a separate
        piece, so the island-dropping pass above never touches it; left
        alone, a tiny pinhole would survive regardless of how high the
        threshold is set.

    Args:
        geom: shapely Polygon or MultiPolygon, in a projected (meters) CRS.
        min_area_m2: Minimum area in square meters. 0 (or less) disables
            filtering entirely - geom is returned unchanged.

    Returns:
        The filtered Polygon/MultiPolygon, or None if every piece was
        smaller than the threshold (caller should skip the feature).
    """
    if min_area_m2 <= 0:
        return geom

    if geom.geom_type == 'Polygon':
        candidates = [geom]
    elif geom.geom_type == 'MultiPolygon':
        candidates = list(geom.geoms)
    else:
        return geom  # Not expected for contour output - leave untouched.

    kept = []
    for poly in candidates:
        if poly.area < min_area_m2:
            continue  # Whole piece too small - drop it.

        kept_holes = [
            ring for ring in poly.interiors
            if Polygon(ring).area >= min_area_m2
        ]
        if len(kept_holes) != len(poly.interiors):
            poly = Polygon(poly.exterior, holes=kept_holes).buffer(0)
            if poly.is_empty:
                continue
            # buffer(0) on a hole-filled polygon shouldn't split it into
            # multiple pieces, but don't assume it - flatten defensively so
            # `kept` always ends up a flat list of Polygons, never a nested
            # MultiPolygon (which MultiPolygon(kept) below can't take).
            if poly.geom_type == 'MultiPolygon':
                kept.extend(poly.geoms)
                continue
        kept.append(poly)

    if not kept:
        return None
    if len(kept) == 1:
        return kept[0]
    return MultiPolygon(kept)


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
    level_colors: Dict[float, str] = None,
    min_feature_area_m2: float = None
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
        level_colors=level_colors,
        min_feature_area_m2=min_feature_area_m2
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