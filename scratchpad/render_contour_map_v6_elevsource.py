"""
Render every case in the elevation_source_study as a square, identically-
framed, identically-sized PNG with no baked-in title (title goes into the
PowerPoint deck as a separate text block). Every image for a given site is
centered on that site's siren location and uses the same real-world half-
extent (3500m) as every prior study this session - directly comparable
across them.
"""
import os
import sys
import math
import io
import json

import requests
import truststore
truststore.inject_into_ssl()
import numpy as np
import geopandas as gpd
import matplotlib.pyplot as plt
from PIL import Image

TILE_SIZE = 256
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"

M_PER_DEG_LAT = 111320.0
HALF_EXTENT_M = 3500.0
PIXELS = 1200
DPI = 150

SITES = {
    "ridge": dict(lat=35.68296, lon=-82.46377, name="Ridge_Craggy", label="Ridge site"),
    "gentle": dict(lat=35.54502, lon=-82.65293, name="Gentle_Valley", label="Gentle site"),
}
ENGINE_LABELS = {"ISO9613": "ISO 9613-2", "Nord2000": "Nord2000"}
CONDITION_LABELS = {
    "native_1m": "native 1m 3DEP lidar (no reinterpolation)",
    "srtm_30m": "native 30m SRTM (no reinterpolation)",
}
CONDITIONS = ["native_1m", "srtm_30m"]
ENGINES = ["ISO9613", "Nord2000"]
LEVEL_COLORS = {60.0: "#7C3AED", 70.0: "#3388FF"}

OUT_ROOT = r"C:\Users\Mount\OneDrive\Documents\2025_webbased_modeling\GEETest\Cases\elevation_source_study"
IMG_OUT_DIR = r"C:\Users\Mount\AppData\Local\Temp\claude\c--Users-Mount-OneDrive-Documents-2025-webbased-modeling-GEETest\bdb8381f-3053-4736-ab84-85fbca27cf41\scratchpad\contour_maps_elevsource"
os.makedirs(IMG_OUT_DIR, exist_ok=True)


def deg2num(lat_deg, lon_deg, zoom):
    lat_rad = math.radians(lat_deg)
    n = 2.0 ** zoom
    xtile = (lon_deg + 180.0) / 360.0 * n
    ytile = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    return xtile, ytile


def num2deg(xtile, ytile, zoom):
    n = 2.0 ** zoom
    lon_deg = xtile / n * 360.0 - 180.0
    lat_rad = math.atan(math.sinh(math.pi * (1 - 2 * ytile / n)))
    lat_deg = math.degrees(lat_rad)
    return lat_deg, lon_deg


_basemap_cache = {}


def fetch_basemap(minlon, minlat, maxlon, maxlat, zoom):
    key = (round(minlon, 6), round(minlat, 6), round(maxlon, 6), round(maxlat, 6), zoom)
    if key in _basemap_cache:
        return _basemap_cache[key]

    x0f, y0f = deg2num(maxlat, minlon, zoom)
    x1f, y1f = deg2num(minlat, maxlon, zoom)
    x0, x1 = int(math.floor(x0f)), int(math.floor(x1f))
    y0, y1 = int(math.floor(y0f)), int(math.floor(y1f))

    cols = x1 - x0 + 1
    rows = y1 - y0 + 1
    mosaic = Image.new("RGB", (cols * TILE_SIZE, rows * TILE_SIZE))

    headers = {"User-Agent": "GEETest-presentation-map/1.0"}
    for ty in range(y0, y1 + 1):
        for tx in range(x0, x1 + 1):
            url = TILE_URL.format(z=zoom, x=tx, y=ty)
            r = requests.get(url, headers=headers, timeout=20)
            r.raise_for_status()
            tile_img = Image.open(io.BytesIO(r.content)).convert("RGB")
            mosaic.paste(tile_img, ((tx - x0) * TILE_SIZE, (ty - y0) * TILE_SIZE))

    lat_top, lon_left = num2deg(x0, y0, zoom)
    lat_bottom, lon_right = num2deg(x1 + 1, y1 + 1, zoom)
    extent = (lon_left, lon_right, lat_bottom, lat_top)
    result = (np.asarray(mosaic), extent)
    _basemap_cache[key] = result
    return result


def render(geojson_path, level, color, center_lat, center_lon, out_path, zoom=14):
    gdf = gpd.read_file(geojson_path)
    level_gdf = gdf[gdf["LEVEL_DB"] == level]
    if level_gdf.empty:
        raise ValueError(f"No features at LEVEL_DB == {level} in {geojson_path}")

    m_per_deg_lon = M_PER_DEG_LAT * math.cos(math.radians(center_lat))
    dlat_deg = HALF_EXTENT_M / M_PER_DEG_LAT
    dlon_deg = HALF_EXTENT_M / m_per_deg_lon

    minlon, maxlon = center_lon - dlon_deg, center_lon + dlon_deg
    minlat, maxlat = center_lat - dlat_deg, center_lat + dlat_deg

    basemap, extent = fetch_basemap(minlon, minlat, maxlon, maxlat, zoom)

    fig = plt.figure(figsize=(PIXELS / DPI, PIXELS / DPI), dpi=DPI)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.imshow(basemap, extent=extent, origin="upper")
    ax.set_aspect("auto")

    level_gdf.plot(ax=ax, facecolor=color, edgecolor="none", alpha=0.2, zorder=2)
    level_gdf.boundary.plot(ax=ax, color=color, linewidth=3, alpha=0.8, zorder=3)

    ax.set_xlim(minlon, maxlon)
    ax.set_ylim(minlat, maxlat)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)

    handle = plt.Rectangle((0, 0), 1, 1, facecolor=color, edgecolor=color, alpha=0.6)
    ax.legend([handle], [f"{int(level)} dB"], loc="lower right", framealpha=0.9, fontsize=12)

    fig.savefig(out_path, dpi=DPI)
    plt.close(fig)


def main():
    manifest = []
    for site_key, site in SITES.items():
        for engine in ENGINES:
            for cond in CONDITIONS:
                geojson_path = os.path.join(OUT_ROOT, site_key, engine, cond, f"{site['name']}_dBC.geojson")
                for level in (60.0, 70.0):
                    fname = f"{site_key}_{engine}_{cond}_{int(level)}dB.png"
                    out_path = os.path.join(IMG_OUT_DIR, fname)
                    render(
                        geojson_path=geojson_path, level=level, color=LEVEL_COLORS[level],
                        center_lat=site["lat"], center_lon=site["lon"],
                        out_path=out_path,
                    )
                    title = f"{site['label']} \u2014 {ENGINE_LABELS[engine]} \u2014 {CONDITION_LABELS[cond]} \u2014 {int(level)} dB"
                    manifest.append(dict(
                        site=site_key, engine=engine, condition=cond, level=int(level),
                        image_path=out_path, title=title,
                    ))
                    print("Rendered:", fname)

    manifest_path = os.path.join(IMG_OUT_DIR, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print("Manifest:", manifest_path, " total images:", len(manifest))


if __name__ == "__main__":
    main()
