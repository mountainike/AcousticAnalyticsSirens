"""
Elevation-SOURCE sensitivity demo for Bruce, real Asheville-area terrain.

Two real sites (a steep ridge and a gentle/flat spot), each run through the
REAL production pipeline (CalculationJob -> StudyArea -> ContourLogic) for
both engines (ISO9613, Nord2000), with default ("recommended") ground
impedance, under 2 elevation-SOURCE conditions - native 1m USGS 3DEP lidar
and native 30m SRTM (SRTM1/GL1) - each used AS-IS with NO reinterpolation/
resampling step (unlike Cases/terrain_resolution_study/, which deliberately
resampled a single source to different cell sizes). This isolates sensitivity
to the elevation DATA SOURCE itself.

Confirmed via the 3DEP ImageServer's mosaic-footprint query (not assumed):
both sites are covered by a genuine Primary/native 1m lidar source
(NC_Phase5_2018_A18, LowPS=1, Category=1), so the native_1m condition is
real added detail, not the service silently upsampling a coarser source.

Both sites fall inside the same 1x1-degree SRTM tile (N35W083), confirmed via
a live HEAD/GET against the AWS Open Data "Terrain Tiles" bucket
(elevation-tiles-prod/skadi) before writing this fetcher.

Contours are written to Cases/elevation_source_study/<site>/<engine>/<cond>/.
"""
import sys, os, math, gzip
sys.path.insert(0, r"C:\Users\Mount\OneDrive\Documents\2025_webbased_modeling\GEETest\src")
os.chdir(r"C:\Users\Mount\OneDrive\Documents\2025_webbased_modeling\GEETest")

import numpy as np
import requests
import truststore
truststore.inject_into_ssl()
import rasterio
from rasterio.io import MemoryFile
from rasterio.merge import merge as rio_merge
from rasterio.transform import array_bounds
from rasterio.coords import BoundingBox
from rasterio.crs import CRS
from affine import Affine

from SirenClass import Siren
from CalculationJob import CalculationJob
import ISO9613
import Nord2000
from USGSElevationFetcher import USGSElevationFetcher

OUT_ROOT = "Cases/elevation_source_study"
HALF_EXTENT_M = 4000.0  # bbox half-extent for the native-source fetches (margin over calc_distance_m=3000)

SITES = {
    "ridge": dict(lat=35.68296, lon=-82.46377, name="Ridge_Craggy"),
    "gentle": dict(lat=35.54502, lon=-82.65293, name="Gentle_Valley"),
}

GRID_PARAMS = dict(grid_spacing_m=100, calc_distance_m=3000)

SRTM_CACHE_DIR = "tiffFiles/srtm_cache"
M_PER_DEG_LAT = 111320.0


def site_bbox(lat, lon, half_extent_m):
    dlat_deg = half_extent_m / M_PER_DEG_LAT
    m_per_deg_lon = M_PER_DEG_LAT * math.cos(math.radians(lat))
    dlon_deg = half_extent_m / m_per_deg_lon
    return (lon - dlon_deg, lat - dlat_deg), (lon + dlon_deg, lat + dlat_deg)


def fetch_native_1m(site_key, site):
    """Native 1m USGS 3DEP lidar, fetched directly (no resampling)."""
    lower_left, upper_right = site_bbox(site['lat'], site['lon'], HALF_EXTENT_M)
    fetcher = USGSElevationFetcher(cache_dir='tiffFiles')
    fetcher.resolution_m = 1  # native 1m request, instead of the default 10m

    fname = (f"{site_key}_AOI_DEM_1m__{lower_left[0]:.5f}_{lower_left[1]:.5f}"
             f"__{upper_right[0]:.5f}_{upper_right[1]:.5f}.tif")
    print(f"\n[{site_key}] Fetching native 1m 3DEP lidar -> {fname}")
    raster_path = fetcher.fetch_elevation(lower_left, upper_right, fname)

    with rasterio.open(raster_path) as src:
        data = src.read(1).astype(np.float32)
        res_m = (src.res[0] * M_PER_DEG_LAT * math.cos(math.radians(site['lat'])), src.res[1] * M_PER_DEG_LAT)
        print(f"[{site_key}] native_1m loaded: shape={data.shape}, res_deg={src.res}, res_m~={res_m}")
        assert res_m[0] < 2.0 and res_m[1] < 2.0, (
            f"Expected ~1m resolution, got ~{res_m} m - 1m coverage may be missing at this site!")
        return {
            'data': data, 'transform': src.transform, 'crs': src.crs,
            'bounds': src.bounds, 'shape': data.shape, 'nodata': src.nodata,
            'resolution': src.res, 'file_path': raster_path,
        }


def _srtm_tile_name(lat_tile, lon_tile):
    ns = 'N' if lat_tile >= 0 else 'S'
    ew = 'E' if lon_tile >= 0 else 'W'
    return f"{ns}{abs(lat_tile):02d}{ew}{abs(lon_tile):03d}"


def _fetch_srtm_tile_dataset(lat_tile, lon_tile):
    """Downloads/caches one SRTM1 (Skadi) .hgt tile and returns an open
    in-memory rasterio dataset for it."""
    name = _srtm_tile_name(lat_tile, lon_tile)
    os.makedirs(SRTM_CACHE_DIR, exist_ok=True)
    gz_path = os.path.join(SRTM_CACHE_DIR, f"{name}.hgt.gz")
    hgt_path = os.path.join(SRTM_CACHE_DIR, f"{name}.hgt")

    if not os.path.exists(hgt_path):
        if not os.path.exists(gz_path):
            dir3 = name[:3]  # e.g. "N35"
            url = f"https://s3.amazonaws.com/elevation-tiles-prod/skadi/{dir3}/{name}.hgt.gz"
            print(f"  Downloading SRTM tile {name} from {url}")
            r = requests.get(url, timeout=60)
            r.raise_for_status()
            with open(gz_path, 'wb') as f:
                f.write(r.content)
        with gzip.open(gz_path, 'rb') as fin, open(hgt_path, 'wb') as fout:
            fout.write(fin.read())

    size_bytes = os.path.getsize(hgt_path)
    side = int(round(math.sqrt(size_bytes / 2)))  # int16 -> 2 bytes/sample
    assert side * side * 2 == size_bytes, f"Unexpected .hgt size for {name}: {size_bytes} bytes"

    data = np.fromfile(hgt_path, dtype='>i2').reshape(side, side).astype(np.float32)
    deg_per_px = 1.0 / (side - 1)
    transform = Affine(deg_per_px, 0.0, lon_tile, 0.0, -deg_per_px, lat_tile + 1)

    memfile = MemoryFile()
    ds = memfile.open(
        driver='GTiff', height=side, width=side, count=1, dtype='float32',
        crs=CRS.from_epsg(4326), transform=transform, nodata=-32768.0,
    )
    ds.write(data, 1)
    return ds, memfile


def fetch_srtm_30m(site_key, site):
    """Native 30m SRTM1/GL1, fetched directly from the public AWS Open Data
    'Terrain Tiles' Skadi bucket (no auth required), no resampling."""
    lower_left, upper_right = site_bbox(site['lat'], site['lon'], HALF_EXTENT_M)
    west, south = lower_left
    east, north = upper_right

    lat_tiles = sorted(set([math.floor(south), math.floor(north)]))
    lon_tiles = sorted(set([math.floor(west), math.floor(east)]))
    print(f"\n[{site_key}] Fetching native 30m SRTM, tiles needed: "
          f"{[_srtm_tile_name(la, lo) for la in lat_tiles for lo in lon_tiles]}")

    datasets, memfiles = [], []
    try:
        for la in lat_tiles:
            for lo in lon_tiles:
                ds, mf = _fetch_srtm_tile_dataset(la, lo)
                datasets.append(ds)
                memfiles.append(mf)

        mosaic, out_transform = rio_merge(datasets, bounds=(west, south, east, north))
        data = mosaic[0]
        height, width = data.shape
        bounds = BoundingBox(*array_bounds(height, width, out_transform))
        print(f"[{site_key}] srtm_30m loaded: shape={data.shape}, "
              f"res=({out_transform.a:.6f}, {-out_transform.e:.6f}) deg")

        return {
            'data': data, 'transform': out_transform, 'crs': CRS.from_epsg(4326),
            'bounds': bounds, 'shape': data.shape, 'nodata': -32768.0,
            'resolution': (out_transform.a, -out_transform.e), 'file_path': None,
        }
    finally:
        for ds in datasets:
            ds.close()
        for mf in memfiles:
            mf.close()


def run_site(site_key, site):
    print(f"\n{'#'*70}\n# SITE: {site_key} ({site['name']}) - {site['lat']}, {site['lon']}\n{'#'*70}")

    siren = Siren(
        name=site['name'], lat=site['lat'], lng=site['lon'], height_ft=50.0,
        source_level_file=r"Sirens\ASC_T-121.csv", siren_type="ASC_T-121",
        siren_id=f"{site_key}_siren",
    )

    base_params = dict(
        contour_mode='individual', acoustic_model='ISO9613',
        grid_spacing_m=GRID_PARAMS['grid_spacing_m'],
        calc_distance_m=GRID_PARAMS['calc_distance_m'],
        grid_height_m=1.5, temperature_c=20.0,
        relative_humidity_pct=50.0, atm_pressure_kpa=101.325,
        contour_levels=[60, 70, 80, 90, 100],
        metric='dBC',
        impedance_preset='recommended',
        output_dir=os.path.join(OUT_ROOT, site_key, 'ISO9613', 'native_1m'),
    )
    job = CalculationJob([siren], base_params)

    conditions = {
        'native_1m': fetch_native_1m(site_key, site),
        'srtm_30m': fetch_srtm_30m(site_key, site),
    }

    for engine_name, engine_module in [('ISO9613', ISO9613), ('Nord2000', Nord2000)]:
        for cond_name, elv in conditions.items():
            out_dir = os.path.join(OUT_ROOT, site_key, engine_name, cond_name)
            print(f"\n--- {site_key} / {engine_name} / {cond_name} -> {out_dir} ---")

            job.study_area.rasters['ELV'] = elv
            job.model_name = engine_name
            job.model = engine_module
            job.parameters['acoustic_model'] = engine_name
            job.parameters['output_dir'] = out_dir
            os.makedirs(out_dir, exist_ok=True)

            job.execute()


if __name__ == "__main__":
    for key, site in SITES.items():
        run_site(key, site)
    print("\n\nALL RUNS COMPLETE")
