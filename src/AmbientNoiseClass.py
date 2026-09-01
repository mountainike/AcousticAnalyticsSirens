"""
AmbientNoiseClass.py
=====================

Data model for user-imported ambient noise regions: named polygons with an
associated ambient noise level (dBC), used to later check whether a siren's
contour clears the local ambient level by a chosen margin.
"""

from dataclasses import dataclass


@dataclass
class AmbientRegion:
    """A single imported ambient noise region."""
    id: str
    name: str
    ambient_db: float
    source_file: str
    geometry: object  # shapely Polygon/MultiPolygon, in EPSG:4326
    visible: bool = True
