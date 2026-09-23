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
    layer_type: str          # 'contour' (multi-level LEVEL_DB/COLOR features, rendered per-level) or 'flat' (every feature rendered in one color)
    source: str              # 'imported' or 'stored'
    visible: bool
    created: datetime
    # Where a 'flat' layer's data actually lives varies: an imported ambient
    # region embeds its geometry directly (geometry set, geojson_path None);
    # a stored FEMA compliant/non-compliant result instead points at the
    # GeoJSON file the calculation already wrote to disk (geojson_path set,
    # geometry None) - same as every 'contour' layer already does, since
    # both are "read this file, don't hold the geometry in memory." Whichever
    # is set is what to_dict()/from_dict() and app.py's export/restore code
    # actually key off, not layer_type - layer_type only decides how it's
    # drawn (single color vs per-level).
    geojson_path: Optional[str] = None   # path to the geojson (own output or an imported file)
    geometry: object = None              # 'flat' layers only: shapely Polygon/MultiPolygon, in EPSG:4326, when not file-backed
    value: Optional[float] = None        # 'flat' layers: the single associated value (e.g. an ambient dBC level), optional
    color: Optional[str] = None          # 'flat' layers: display color (hex); None falls back to app.py's default blue
    metadata: Optional[dict] = None      # the calculation_metadata (or FEMA result summary) dict, when known

    def to_dict(self) -> dict:
        """
        Serializes for a case file. A file-backed layer (geojson_path set -
        every 'contour' layer, and any 'flat' layer backed by a file rather
        than embedded geometry) saves just that path reference, since the
        file itself already persists on disk independent of the case file
        (cached_contours/GIS_out are never cleaned up). A geometry-embedded
        'flat' layer has no separate file to point back to, so its geometry
        is saved inline instead.
        """
        d = {
            'id': self.id,
            'name': self.name,
            'layer_type': self.layer_type,
            'source': self.source,
            'visible': self.visible,
            'created': self.created.isoformat(),
            'value': self.value,
            'color': self.color,
            'metadata': self.metadata,
        }
        if self.geojson_path is not None:
            d['geojson_path'] = self.geojson_path
        if self.geometry is not None:
            from shapely.geometry import mapping
            d['geometry'] = mapping(self.geometry)
        return d

    @classmethod
    def from_dict(cls, data: dict) -> 'GISLayer':
        """Deserializes from a case file - see to_dict() for the shape."""
        geometry = None
        if data.get('geometry') is not None:
            from shapely.geometry import shape
            geometry = shape(data['geometry'])
        return cls(
            id=data['id'],
            name=data['name'],
            layer_type=data['layer_type'],
            source=data.get('source', 'stored'),
            visible=data.get('visible', True),
            created=datetime.fromisoformat(data['created']),
            geojson_path=data.get('geojson_path'),
            geometry=geometry,
            value=data.get('value'),
            color=data.get('color'),
            metadata=data.get('metadata'),
        )
