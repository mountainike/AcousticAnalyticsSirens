"""
Nord2000.py

Nord2000 sound propagation model. Delegates to a standalone Fortran driver
(fortran/nord2000_driver/) which links the vendor Nord2000 DLL - the physics
itself is not reproduced in Python, only marshalled to/from the driver.

Unlike ISO9613.py, Nord2000 does not separate ground and screening effects:
the vendor DLL's CallNord returns one combined spectral term (ground +
screening + meteorological refraction) per receiver, expressed as SPL
relative to free field (per compro21.for's own doc comment) rather than as
an attenuation - negative means quieter than free field (real screening
loss), positive means louder (constructive interference). CalculationJob.py
treats this module's output as Ascreen and SUBTRACTS it from A_total to
convert it into the same "more positive = more loss" convention Adiv/Aatm
use. It also does not include atmospheric absorption - UniversalAttenuation.py's
Aatm term still applies on top of this module's output. See
CalculationJob.py's _calculate(), which branches on acoustic_model for this
reason rather than calling this module through the same three-function
interface as ISO9613.py.

Author: Bruce (with Claude assistance)
"""

import os
import struct
import subprocess

import numpy as np

# src/Nord2000.py -> ../fortran/nord2000_driver -> ../../bin/nord2000_driver.exe
_DRIVER_EXE = os.path.normpath(os.path.join(
    os.path.dirname(__file__), '..', 'bin', 'nord2000_driver.exe'
))

MAX_BANDS = 30  # must match MAX_BANDS in fortran/nord2000_driver/src/main.f90

# Fallback defaults for headless/non-GUI callers (z0/cv2/ct2 also have GUI
# fields on the Nord2000 tab - see app.py's _model_widgets['Nord2000']).
# z0/cv2/ct2 are the vendor's "typical daytime turbulence" example values
# from CallNord.for's comments; sdtdz/su match the vendor's "normally = 0".
# wind_speed_ms=0 is a neutral-atmosphere placeholder, not a vendor
# recommendation - it just means u_wind is always 0 regardless of bearing.
DEFAULT_PARAMETERS = {
    'nord2000_z0': 0.1,
    'nord2000_dtdz': 0.0,
    'nord2000_cv2': 0.12,
    'nord2000_ct2': 0.008,
    'nord2000_sdtdz': 0.0,
    'nord2000_su': 0.0,
    'nord2000_tree_density': 0.0,
    'nord2000_tree_radius': 0.0,
    'nord2000_tree_height': 0.0,
    'wind_speed_ms': 0.0,
    'wind_from_deg': 0.0,
}


def calculate_excess_attenuation(paths, source_levels: np.ndarray, parameters: dict) -> np.ndarray:
    """
    Calculate Nord2000's combined ground+screening+meteorological-refraction
    term for all receivers, running the Fortran driver once for this siren's
    whole receiver batch. Returned as SPL relative to free field (negative =
    real screening loss, positive = enhancement) - CalculationJob.py
    subtracts this from A_total, it does not add it. See module docstring.

    Args:
        paths: PropagationPaths object with precompute_all() already run,
               including bearing_deg (see PropagationPaths.py).
        source_levels: Source spectrum [frequencies, levels] - shape (2, n_frequencies)
        parameters: Dict with calculation parameters. Reads temperature_c (as
            Nord2000's ground temperature t0) plus the nord2000_*/wind_*
            keys in DEFAULT_PARAMETERS above, falling back to those defaults
            when not present.

    Returns:
        np.ndarray: SPL relative to free field, in dB, shape
            (n_receivers, n_frequencies). Negative = real screening loss,
            positive = enhancement - not yet sign-flipped into an
            attenuation; see module docstring.
    """
    if paths.bearing_deg is None:
        raise ValueError(
            "PropagationPaths.bearing_deg is required for Nord2000 - "
            "call paths.precompute_geometry() (or precompute_all()) first."
        )

    frequencies = source_levels[0, :]
    n_frequencies = len(frequencies)
    if n_frequencies > MAX_BANDS:
        raise ValueError(
            f"Nord2000 driver supports at most {MAX_BANDS} frequency bands, got {n_frequencies}."
        )

    n_receivers = paths.n_paths
    n_samples = paths.n_samples

    work_dir = parameters.get('output_dir', 'cached_contours')
    os.makedirs(work_dir, exist_ok=True)

    tag = getattr(paths.source, 'id', None) or 'nord2000'
    deck_file = os.path.join(work_dir, f"{tag}_nord2000_deck.nml")
    terrain_file = os.path.join(work_dir, f"{tag}_nord2000_terrain.bin")
    results_file = os.path.join(work_dir, f"{tag}_nord2000_results.bin")

    # Nord2000 needs real flow resistivity (Rayls), not ISO9613's G factor -
    # paths.impedance_samples is G, sampled from StudyArea's 'IMP' raster, so
    # it's deliberately not used here. Built lazily (only on first Nord2000
    # use) and cached on the StudyArea instance for the rest of this run.
    paths.study_area.ensure_nord2000_impedance_raster()
    src = (paths.source.lat, paths.source.lng, paths.source.height_m)
    receiver_tuples = [(r.lat, r.lon, r.z_agl) for r in paths.receivers]
    flow_resistivity_samples = paths.study_area.batch_line_samples(
        src, receiver_tuples, n_samples, 'IMP_NORD2000'
    )

    _write_terrain_file(terrain_file, paths, flow_resistivity_samples)
    _write_namelist(
        deck_file, terrain_file, results_file,
        n_receivers, n_samples, frequencies, paths.source.height_m, parameters
    )

    _run_driver(deck_file)

    Aexcess = _read_results_file(results_file, n_receivers, n_frequencies)

    # Negative values here are kept, not clamped to 0 - they're real
    # screening loss once CalculationJob.py subtracts this term from
    # A_total (see module docstring), not noise to discard.

    return Aexcess


def _write_terrain_file(terrain_file: str, paths, flow_resistivity_samples: np.ndarray) -> None:
    """
    Write the per-receiver terrain/impedance stream binary the driver reads.
    Record layout (must match fortran/nord2000_driver/src/main.f90 exactly):
        receiver_index       int32
        receiver_height_agl  float64
        bearing_deg          float64
        dist(n_samples)      float64
        elev(n_samples)      float64
        imp(n_samples)       float64

    imp comes from flow_resistivity_samples (StudyArea's 'IMP_NORD2000'
    raster, Rayls), not paths.impedance_samples (which is ISO9613's G
    factor, sampled from a different raster - see calculate_excess_attenuation).
    """
    n_receivers = paths.n_paths
    with open(terrain_file, 'wb') as f:
        for i in range(n_receivers):
            f.write(struct.pack('<i', i + 1))
            f.write(struct.pack('<d', paths.receivers[i].z_agl))
            f.write(struct.pack('<d', paths.bearing_deg[i]))
            f.write(paths.distance_samples[i, :].astype('<f8').tobytes())
            f.write(paths.elevation_samples[i, :].astype('<f8').tobytes())
            f.write(flow_resistivity_samples[i, :].astype('<f8').tobytes())


def _write_namelist(
    deck_file: str, terrain_file: str, results_file: str,
    n_receivers: int, n_samples: int, frequencies: np.ndarray,
    src_height_agl: float, parameters: dict
) -> None:
    """Write the Fortran namelist input deck the driver reads."""
    freq_padded = list(frequencies) + [0.0] * (MAX_BANDS - len(frequencies))
    freq_str = ', '.join(f'{v}d0' for v in freq_padded)

    t0 = parameters.get('temperature_c', 20.0)
    p = {key: parameters.get(key, default) for key, default in DEFAULT_PARAMETERS.items()}

    nml = f"""&NORD2000_RUN
  n_receivers = {n_receivers}
  n_samples = {n_samples}
  nfreq = {len(frequencies)}
  freq = {freq_str}
  src_height_agl = {src_height_agl}d0
  t0 = {t0}d0
  z0 = {p['nord2000_z0']}d0
  dtdz = {p['nord2000_dtdz']}d0
  cv2 = {p['nord2000_cv2']}d0
  ct2 = {p['nord2000_ct2']}d0
  sdtdz = {p['nord2000_sdtdz']}d0
  su = {p['nord2000_su']}d0
  tree_density = {p['nord2000_tree_density']}d0
  tree_radius = {p['nord2000_tree_radius']}d0
  tree_height = {p['nord2000_tree_height']}d0
  wind_speed_ms = {p['wind_speed_ms']}d0
  wind_from_deg = {p['wind_from_deg']}d0
  terrain_file = '{terrain_file}'
  results_file = '{results_file}'
/
"""
    with open(deck_file, 'w') as f:
        f.write(nml)


def _run_driver(deck_file: str) -> None:
    if not os.path.exists(_DRIVER_EXE):
        raise FileNotFoundError(
            f"Nord2000 driver not found at {_DRIVER_EXE}. "
            f"Build it via fortran/nord2000_driver/build.bat."
        )
    result = subprocess.run([_DRIVER_EXE, deck_file], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"Nord2000 driver failed (exit code {result.returncode}).\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )


def _read_results_file(results_file: str, n_receivers: int, n_frequencies: int) -> np.ndarray:
    """
    Read the per-receiver results stream binary the driver writes:
        receiver_index      int32
        attenuation(nfreq)  float32
    """
    record_dtype = np.dtype([
        ('index', '<i4'),
        ('attenuation', '<f4', (n_frequencies,))
    ])
    records = np.fromfile(results_file, dtype=record_dtype)

    if len(records) != n_receivers:
        raise RuntimeError(
            f"Nord2000 driver wrote {len(records)} result records, expected {n_receivers} "
            f"- it may have crashed partway through."
        )

    Aexcess = np.zeros((n_receivers, n_frequencies))
    Aexcess[records['index'] - 1, :] = records['attenuation']

    return Aexcess
