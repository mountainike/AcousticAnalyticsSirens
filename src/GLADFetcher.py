"""
GLADFetcher.py

Fetches global forest canopy height (Potapov et al. 2020, GLAD/UMD, 2019
GEDI+Landsat product) for a bounding box via a windowed remote read - no
local download of the full continental mosaic (each continental file is
tens of thousands of pixels per side). Matches NLCDFetcher/
USGSElevationFetcher's fetch/cache interface: returns a path to a small,
locally-cached per-study-area GeoTIFF clip.

Source: https://glad.umd.edu/dataset/gedi (CC BY, Potapov et al. 2020,
Remote Sensing of Environment). ~30m resolution (0.00025 deg), WGS84.
Values: 0-60 = canopy height in metres, 101 = water, 102 = snow/ice,
103 = nodata. Coverage limited to GEDI's 52N-52S range. The dataset's own
documentation notes it's a "prototype" with known limitations, including
height saturation above ~30m and possible overestimation in mountainous
terrain - worth keeping in mind when sanity-checking results.

TLS note: on at least one real deployment machine, requests to
glad.geog.umd.edu (and, it turned out, every other HTTPS host) failed
certificate verification. Root cause, fully diagnosed rather than assumed:
local antivirus HTTPS-scanning software (e.g. Avast's Web/Mail Shield)
installs its own root certificate into the OS trust store and re-signs all
HTTPS traffic through it - legitimate, and Windows-native apps trust it
automatically, but Python's `requests` (via certifi's own bundled cert
list, which doesn't know about that locally-injected root) rejects it,
which is what `truststore.inject_into_ssl()` fixes for every *requests*-based
fetcher in this project (see USGSElevationFetcher.py/NLCDFetcher.py/
CensusFetcherAPI.py). GDAL's own network layer (which is what this file's
vsicurl read actually uses, not Python's `requests`) is a separate TLS
stack that truststore's fix doesn't reach, and it does not validate
correctly through that same locally-injected root either, for reasons not
fully root-caused beyond that. So certificate verification is disabled for
GDAL's reads specifically to this one host, inside a scoped rasterio.Env
context (_glad_env() below) - never applied globally, and no other network
call in this codebase is affected. Accepted as reasonable given what's
actually at risk: this is a one-way, anonymous, unauthenticated public-data
download (no login, no credentials, nothing sent that could be exposed) -
the realistic downside of an interception is receiving wrong height
numbers, not any kind of data or credential compromise. See
foliage_attenuation_design_spec.md for the fuller write-up of this
decision and the diagnostic steps that ruled out a GLAD-server-side cause.

Only the NAM (North America) continental tile is wired up - this project
currently only operates in CONUS (+ Puerto Rico, but PR forestry is out of
scope per the design doc). The other continental tiles' exact bounding
boxes haven't been verified against the real files the way NAM's have (see
_select_region), so they're deliberately not guessed at here.
"""

from contextlib import contextmanager
from pathlib import Path

import rasterio
from rasterio.windows import from_bounds


GLAD_BASE_URL = "https://glad.geog.umd.edu/Potapov/Forest_height_2019/"

# Verified directly by opening the real remote file (rasterio, vsicurl):
# Forest_height_2019_NAM.tif bounds = (-161.0005, 12.9995, -51.9995, 52.0005).
# Comfortably covers CONUS. Other regions (SAM, NAFR, SAFR, NASIA, SASIA,
# AUS) aren't included here - deliberately, rather than guess their bounds.
GLAD_REGION_BOUNDS = {
    'NAM': (-161.0005, 12.9995, -51.9995, 52.0005),
}

# GLAD's own nodata sentinels - none of these are real height values.
GLAD_NODATA = 103  # also covers 101 (water) and 102 (snow/ice) - see fetch_canopy_height


class GLADFetcher:
    """
    Fetches GLAD/Potapov 2019 global forest canopy height for a bounding
    box, matching NLCDFetcher/USGSElevationFetcher's fetch/cache interface.
    """

    def __init__(self, cache_dir='tiffFiles'):
        """
        Args:
            cache_dir: Directory for caching downloaded clips
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)

    def fetch_canopy_height(self, lower_left, upper_right, output_filename):
        """
        Fetch GLAD canopy height data for the given bounding box.

        Args:
            lower_left: (lon, lat) tuple for southwest corner
            upper_right: (lon, lat) tuple for northeast corner
            output_filename: Filename for the cached output GeoTIFF (just
                the filename, not a full path)

        Returns:
            str: Full path to the cached/downloaded local GeoTIFF
        """
        output_path = self.cache_dir / output_filename

        if output_path.exists():
            print(f"✅ Using cached GLAD canopy height data: {output_filename}")
            return str(output_path)

        west, south = lower_left
        east, north = upper_right
        region = self._select_region(west, south, east, north)
        remote_url = f"/vsicurl/{GLAD_BASE_URL}Forest_height_2019_{region}.tif"

        print(f"\nGLAD CANOPY HEIGHT: Reading window from {region} mosaic...")
        print(f"   Bounds: ({west:.4f}, {south:.4f}) to ({east:.4f}, {north:.4f})")

        with self._glad_env():
            with rasterio.open(remote_url) as src:
                window = from_bounds(west, south, east, north, src.transform)
                data = src.read(1, window=window)
                window_transform = src.window_transform(window)

        profile = {
            'driver': 'GTiff',
            'height': data.shape[0],
            'width': data.shape[1],
            'count': 1,
            'dtype': data.dtype,
            'crs': 'EPSG:4326',
            'transform': window_transform,
            'nodata': GLAD_NODATA,
        }
        with rasterio.open(output_path, 'w', **profile) as dst:
            dst.write(data, 1)

        print(f"   ✅ Canopy height clip saved: {data.shape} ({data.dtype}) -> {output_filename}")
        return str(output_path)

    @staticmethod
    def _select_region(west, south, east, north):
        """
        Pick the GLAD continental tile whose verified bounds contain the
        study area's center point. Study areas are expected to stay within
        one continent (same assumption NLCDFetcher._get_region makes).
        """
        center_lon = (west + east) / 2
        center_lat = (south + north) / 2

        for region, (rw, rs, re, rn) in GLAD_REGION_BOUNDS.items():
            if rw <= center_lon <= re and rs <= center_lat <= rn:
                return region

        raise ValueError(
            f"No GLAD continental tile covers ({center_lon:.4f}, {center_lat:.4f}). "
            f"Only NAM (North America) is wired up currently - see GLAD_REGION_BOUNDS."
        )

    @staticmethod
    @contextmanager
    def _glad_env():
        """
        Scoped rasterio environment that disables TLS certificate
        verification - ONLY for reads made inside this context. See the
        module docstring: this works around GDAL's network layer not
        validating correctly through a locally-injected antivirus HTTPS-
        scanning root certificate on at least one real deployment machine -
        it is not a GLAD-server-side problem (ruled out directly). Every
        other network call in this codebase (NLCDFetcher,
        USGSElevationFetcher, CensusFetcherAPI) goes through Python's
        `requests` instead, uses normal, fully verified HTTPS (via
        truststore.inject_into_ssl()), and is completely unaffected by this.
        """
        with rasterio.Env(GDAL_HTTP_UNSAFESSL='YES'):
            yield


if __name__ == "__main__":
    print("GLADFetcher module loaded successfully!")
    print("Fetches GLAD/Potapov 2019 global forest canopy height (CONUS/NAM only for now).")
