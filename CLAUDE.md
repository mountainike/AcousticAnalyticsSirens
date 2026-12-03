# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A PyQt6 desktop application (GEETest / "Acoustic Siren Analysis System") that models outdoor siren
noise propagation over real terrain and generates sound-level contours and FEMA compliance maps.
Terrain, land-cover, and population data are fetched from USGS 3DEP, NLCD, and the Census Bureau
(not Google Earth Engine directly, despite the project folder name and `README.md`'s description).

## Commands

Environment setup (conda):
```
conda env create -f environment.yml   # creates the "GEETest" env, Python 3.12, installs requirements.txt via pip
conda activate GEETest
```

Run the app:
```
python src\main.py
```
or double-click `Run_GEETest.bat` from the repo root, which also creates the conda env on first run.

Build the Nord2000 Fortran driver (only needed if `fortran/nord2000_driver/*.f90`/`CallNord.for` change —
the compiled `bin\nord2000_driver.exe` is otherwise checked in/cached):
```
fortran\nord2000_driver\build.bat
```
Requires Visual Studio 2022 (for `vcvarsall.bat`) and Intel oneAPI's `ifx` compiler at the paths hardcoded
in `build.bat`. Also wired as the default VS Code build task ("Build Nord2000 driver").

Tests: there is no pytest/unittest suite and no linter config in this repo. `src/test_*.py` are standalone
manual diagnostic scripts (no assertions framework) — run one directly, e.g. `python src/test_terrain_profile.py`.
Treat them as scratch/debugging tools, not a regression suite.

## Architecture

`src/ARCHITECTURE.md` is a detailed deep-dive into the receiver/calculation pipeline (vectorization
strategy, data flow, performance benchmarks, usage examples) and is worth reading in full before touching
`CalculationJob.py`, `ReceiverGrid.py`, or `UniversalAttenuation.py`. It predates this repo's Nord2000
implementation, the FEMA compliance module, and the MapLibre GL map frontend (it still lists Nord2000 as a
"future enhancement"), so treat it as authoritative for the ISO9613/receiver pipeline design philosophy but
not for current file contents. The summary below reflects the current state:

**GUI / frontend.** `src/main.py` launches `app.py`'s `SirenAnalysisApp` (a single ~170KB PyQt6 file — the
whole GUI/orchestration layer). It embeds a `QWebEngineView` showing `map_view.html` + `map_logic.js`
(MapLibre GL JS map), bridged to Python via `bridge.py`'s `WebChannelBridge` over `QWebChannel`: Python calls
JS functions through `self._call_js_method(...)`, JS calls back into Python through `@pyqtSlot` methods.
`contour_controls.js` is a second, separate JS file also loaded by the map view.

**Raster/data layer.** `StudyArea_class.py` wraps each raster dataset (elevation `ELV`, ground impedance
`IMP`/`IMP_NORD2000`, land cover `NLCD`, canopy `TCC`/`CHM`) as a dict of `data`/`transform`/`crs`/`bounds`/
`shape`/`nodata`/`resolution`/`file_path`, with bilinear/nearest-neighbor point sampling and vectorized batch
sampling along lines. `USGSElevationFetcher.py`, `NLCDFetcher.py`, `CensusFetcherAPI.py`, and `GLADFetcher.py`
populate these from live web services into local GeoTIFFs/caches.

**Propagation.** `PropagationPaths.py`'s `precompute_line_samples()` computes, for every receiver at once,
per-path distance/elevation/impedance sample arrays — the single shared data source both propagation models
consume. `ISO9613.py` and `Nord2000.py` (which calls out to the compiled `fortran/nord2000_driver/` Fortran
driver via `CallNord.for`) are two independent, user-selectable models. Within `ISO9613.py`,
`calculate_ground_attenuation()` (Agr, ground effect) and `calculate_screening()` (Abar, barrier diffraction)
are fully separate computations that are always both run and summed — ground effect has no barrier/line-of-
sight awareness at all. Building/industrial-site attenuation (ISO9613-2 Annex A.3/A.4) is a known,
flagged-but-unimplemented gap — see the comment in `calculate_miscellaneous()`.

**Orchestration and output.** `CalculationJob.py` runs a case end-to-end (`execute()`) and drives contour
generation. `ContourLogic.py` interpolates receiver-grid dB values onto a raster, extracts rings via
`skimage` marching squares, assembles them into a containment tree (`_assemble_nested_polygons()`), applies
`filter_small_features()` (area-based despeckle filter), re-winds with `shapely.ops.orient()` for RFC7946
compliance, and exports GeoJSON. `FEMA_vector_analysis.py` classifies census blocks against the 60/70 dBC
contour pair using the population-density thresholds in `config.py` (`FEMA_LOW_DENSITY_THRESHOLD`, etc.).

**Config.** `config.py` centralizes magic numbers, defaults, and parameter ranges used across the UI and
calculations, and also holds the MapTiler and Census Bureau API keys as plain constants (not env vars) —
both are already present in this repo as-is.

## Project-specific conventions and known issues

- **Never run `git add`/`git commit` autonomously in this repo** — the project owner commits their own work;
  stage/verify but leave the actual commit to them unless explicitly told otherwise for a given task.
- **Terrain/model sensitivity studies** follow a repeated pattern: `Cases/<study_name>/<site>/<engine>/
  <condition>/` each holding a `calculation_metadata_*.json` plus rendered contour images, combined into one
  PowerPoint deck per study (built with the pptx skill) so conditions can be flipped through side by side.
  The "Standard Setting" small-feature contour filter default is `area_acres = (2 * grid_spacing_m)**2 /
  4046.86`, rounded to the nearest integer acre.
- **MapLibre layer lifecycle**: `map_logic.js` has previously added sources/layers (`map.addSource`/
  `addLayer`) with no matching removal on scenario reset (New Case/Open Case). This exact bug class caused a
  stale FEMA overlay to persist across cases, fixed via `clearFEMAOverlay()`/`toggleFEMAOverlay()` in
  `map_logic.js` and `_clear_fema_overlay()` in `app.py`, both wired into `_new_case()`/`_open_case()`. Any
  new map overlay layer should register itself for cleanup the same way.
- `CombinedContourClass.py` appears to be dead code (not referenced by the current combined-mode pipeline) —
  confirm against git history/TODO.txt before deleting.
- `TODO.txt` is a long-running, dated engineering changelog (changes made, bugs found, rationale), not a
  simple forward-looking task list — check it for why something is the way it is before assuming it's an
  oversight.
- Several root-level `*_spec.md`/`*_memo.md` files (`iso9613-2_2024_update_spec.md`,
  `foliage_attenuation_design_spec.md`, `Nord2000_full_band_grid_fix.md`,
  `GEETest_ISO9613-2_Validation_Memo.md`, `PySim_handoff_bilinear_terrain.md`) document specific past
  model-accuracy investigations in detail and are worth searching before re-deriving the same analysis.
