"""
KmlExport.py

Hand-built KML writer for GeoDataFrames, used for the app's KMZ export
option (see ExportContoursDialog.py / app.py's _write_gdf).

This exists because GDAL's plain "KML" driver (the only KML driver compiled
into this environment's GDAL build - LIBKML isn't available) writes
ExtendedData incorrectly for multi-field GeoDataFrames when driven through
geopandas/pyogrio: verified experimentally that gdf.to_file(path,
driver='KML') on a 3-field GeoDataFrame produced a <Schema>/<SchemaData>
block containing only the first field, with the wrong value (a numeric field
written as 0 instead of its real value), and silently dropped the rest.
Writing directly avoids that driver entirely - every attribute column ends
up as its own <Data name="..."><value>...</value></Data> in <ExtendedData>,
which every real KML consumer (Google Earth, Google Earth Pro, QGIS) reads
correctly, even though GDAL's own read-side KML driver doesn't surface
ExtendedData as attribute columns (only affects reading it back in *this*
particular environment, not the file's validity - confirmed valid Polygon/
MultiPolygon geometry round-trips through GDAL's reader fine, only the
custom-field surfacing is a reader-side gap here).

Author: Bruce (with Claude assistance)
"""

import xml.etree.ElementTree as ET


def write_kml(gdf, kml_path: str) -> None:
    """
    Writes a GeoDataFrame (must be EPSG:4326 - KML has no other option) to a
    plain .kml file. Supports Point/Polygon/MultiPolygon geometry. If a
    'COLOR' column (hex string, e.g. '#FFFF00') is present, each placemark
    gets a matching fill/line style; every other non-geometry column is
    written to that placemark's ExtendedData.
    """
    kml = ET.Element('kml', xmlns='http://www.opengis.net/kml/2.2')
    doc = ET.SubElement(kml, 'Document')
    attr_cols = [c for c in gdf.columns if c != 'geometry']

    for idx, row in gdf.iterrows():
        placemark = ET.SubElement(doc, 'Placemark')
        ET.SubElement(placemark, 'name').text = _placemark_name(row, idx)

        if 'COLOR' in row and row['COLOR']:
            _add_style(placemark, row['COLOR'])

        data_cols = [c for c in attr_cols if c != 'COLOR']
        if data_cols:
            ext = ET.SubElement(placemark, 'ExtendedData')
            for col in data_cols:
                data = ET.SubElement(ext, 'Data', name=col)
                ET.SubElement(data, 'value').text = str(row[col])

        placemark.append(_geometry_to_kml(row.geometry))

    tree = ET.ElementTree(kml)
    ET.indent(tree, space='  ')
    tree.write(kml_path, encoding='utf-8', xml_declaration=True)


def _placemark_name(row, idx) -> str:
    if 'LEVEL_DB' in row:
        return f"{row['LEVEL_DB']:g} dB"
    if 'name' in row:
        return str(row['name'])
    return str(idx)


def _add_style(placemark, hex_color: str) -> None:
    style = ET.SubElement(placemark, 'Style')
    poly_style = ET.SubElement(style, 'PolyStyle')
    ET.SubElement(poly_style, 'color').text = _hex_to_kml_color(hex_color, alpha_hex='c8')
    line_style = ET.SubElement(style, 'LineStyle')
    ET.SubElement(line_style, 'color').text = _hex_to_kml_color(hex_color, alpha_hex='ff')
    ET.SubElement(line_style, 'width').text = '2'


def _hex_to_kml_color(hex_color: str, alpha_hex: str = 'ff') -> str:
    """KML colors are aabbggrr, the reverse channel order of '#rrggbb'."""
    h = hex_color.lstrip('#')
    if len(h) != 6:
        return f'{alpha_hex}0000ff'
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f'{alpha_hex}{b}{g}{r}'.lower()


def _coords_str(coords) -> str:
    return ' '.join(f'{x},{y}' for x, y in coords)


def _polygon_to_kml(geom):
    el = ET.Element('Polygon')
    outer = ET.SubElement(el, 'outerBoundaryIs')
    ring = ET.SubElement(outer, 'LinearRing')
    ET.SubElement(ring, 'coordinates').text = _coords_str(geom.exterior.coords)
    for interior in geom.interiors:
        inner = ET.SubElement(el, 'innerBoundaryIs')
        ring = ET.SubElement(inner, 'LinearRing')
        ET.SubElement(ring, 'coordinates').text = _coords_str(interior.coords)
    return el


def _geometry_to_kml(geom):
    if geom.geom_type == 'Polygon':
        return _polygon_to_kml(geom)
    elif geom.geom_type == 'MultiPolygon':
        multi = ET.Element('MultiGeometry')
        for part in geom.geoms:
            multi.append(_polygon_to_kml(part))
        return multi
    elif geom.geom_type == 'Point':
        el = ET.Element('Point')
        ET.SubElement(el, 'coordinates').text = f'{geom.x},{geom.y}'
        return el
    else:
        raise ValueError(f"Unsupported geometry type for KML export: {geom.geom_type}")
