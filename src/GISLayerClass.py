"""
GISLayerClass.py
=================

Data model for the GIS Upload tab's unified, persistent layer list -
imported GIS files and stored past-calculation contours, each independently
toggleable on the map. Replaces the narrower AmbientNoiseClass.py: an
ambient noise region turns out to be just a 'flat' layer (a single polygon
with one associated value and one display color), so it's handled by the
same model rather than a separate one.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class GISLayer:
    """A single persistent layer shown on the GIS Upload tab / the map."""
    id: str
    name: str
    layer_type: str          # 'contour' (multi-level LEVEL_DB/COLOR features) or 'flat' (single value + one color)
    source: str              # 'imported' or 'stored'
    visible: bool
    created: datetime
    geojson_path: Optional[str] = None   # 'contour' layers: path to the geojson (own output or an imported file)
    geometry: object = None              # 'flat' layers: shapely Polygon/MultiPolygon, in EPSG:4326
    value: Optional[float] = None        # 'flat' layers: the single associated value (e.g. an ambient dBC level), optional
    metadata: Optional[dict] = None      # 'contour' layers only: the calculation_metadata dict, when known
