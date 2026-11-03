# PySim change: fix bilinear interpolation and switch elevation sampling to it

**For:** Claude Code (and Bruce) working on PySim (`2026 PySim`).
**From:** GEETest, 2026-11-02.
**Change:** `raster_rowcol()` and the five raster-sampling methods in `StudyArea_class.py`
silently floor the pixel coordinates before the bilinear branch ever sees them, so every
"bilinear" sample in PySim today actually returns a single corner's raw value - not even
nearest-neighbor. Fix that, then switch elevation sampling (and only elevation) to real
bilinear interpolation.

---

## 1. Why

GEETest's `StudyArea_class.py` had the identical bug, found while investigating a terrain
grid-alignment sensitivity study for a presentation. `rasterio.transform.rowcol()` defaults
to `op=math.floor`. Every sampling method called it once, *before* branching on
`interpolate`, so the bilinear branch received already-integer row/col - `row_weight` and
`col_weight` were always exactly 0, and `_bilinear_interpolate` degenerated to whichever
corner the floor landed on, regardless of the flag.

Verified empirically in GEETest: `get_value_at_point(..., interpolate=True)` and
`interpolate=False` returned the *identical* value at a test point before the fix, and
differed after it, with the two independent sampling paths (point lookup vs. line lookup)
agreeing with each other once fixed.

PySim's `StudyArea_class.py` has the same `raster_rowcol()` wrapper, the same
pre-branch call order in all five sampling methods, and the same scalar `_bilinear_interpolate`
- confirmed by reading the file directly, not by assumption. One difference: PySim's
`batch_line_samples` doesn't even have an `interpolate` parameter yet (always
nearest-neighbor), so that needs adding, not just fixing.

Once the floor bug is fixed, GEETest's real-terrain study showed bilinear elevation
sampling meaningfully reduces grid-alignment sensitivity on sloped/ridge terrain (contour
area spread from a 5m grid shift dropped from ~4.3% to ~0.7% at one ridge site), while
making no real difference on flat ground (where there's little elevation signal to smooth
in the first place). That's the basis for switching PySim's elevation sampling the same way.

## 2. Scope: elevation only

Bilinear goes on **ELV only**. Leave IMP, IMP_NORD2000, NLCD, TCC, and CHM on
nearest-neighbor:
- IMP/IMP_NORD2000 are impedance/flow-resistivity fields sampled along propagation paths;
  Bruce's standing decision (carried over from GEETest) is to leave those nearest-neighbor.
- NLCD is categorical land-cover class codes - blending class IDs isn't physically
  meaningful regardless of terrain.
- TCC/CHM (tree canopy cover / canopy height) - not touched by this change; leave as-is
  unless asked separately.

## 3. Fix `raster_rowcol` to pass through fractional coordinates

`src/StudyArea_class.py:42-52`:

```python
def raster_rowcol(raster, lons, lats, op=None):
    """Row and column of the pixels containing lat/lon points (scalars or
    arrays) in one of StudyArea's rasters. A raster that isn't in lat/lon
    carries a 'to_native' transformer, and the points are projected into
    its CRS first - exactly, with pyproj - so its data never needs
    resampling. Projections of the same points are reused across rasters
    (the land cover layers all share one CRS).

    op: passed through to rasterio's rowcol(). Leave None for the default
    floor (nearest-neighbor callers), pass op=lambda x: x to get true
    fractional row/col for bilinear interpolation."""
    to_native = raster.get('to_native')
    if to_native is not None:
        lons, lats = _project_points(to_native, lons, lats)
    kwargs = {} if op is None else {'op': op}
    return rowcol(raster['transform'], lons, lats, **kwargs)
```

## 4. Split the `rowcol` call in every sampling method

Each of these currently calls `raster_rowcol(...)` once, before the `if not interpolate:`
check. Move the call inside each branch so the interpolate branch asks for fractional
coordinates. Pattern (shown for `get_value_at_point`, `StudyArea_class.py:455`):

```python
def get_value_at_point(self, lat, lon, raster_key='ELV', interpolate=False):
    raster = self.rasters[raster_key]
    if not interpolate:
        row, col = raster_rowcol(raster, lon, lat)
        row_int, col_int = int(round(row)), int(round(col))
        if (0 <= row_int < raster['shape'][0] and 0 <= col_int < raster['shape'][1]):
            return float(raster['data'][row_int, col_int])
        return raster['nodata'] if raster['nodata'] is not None else np.nan
    else:
        row, col = raster_rowcol(raster, lon, lat, op=lambda x: x)
        return self._bilinear_interpolate(raster, row, col)
```

Apply the same split to:
- `batch_sample_points` (`:537`)
- `get_values_along_line` (`:582`)
- `line_samples` (`:626`)
- `batch_radial_samples` (`:727`) - this one is already called with `interpolate=True` in
  production (`PropagationPaths.py:394-395`, the foliage radial walk against 'ELV'), so it's
  been silently returning floor-corner values there since that feature was built. Fixing the
  split fixes that call site too, automatically.

## 5. Vectorize bilinear for the batch methods

`batch_sample_points`, `get_values_along_line`, and `batch_radial_samples` currently loop
in Python calling the scalar `_bilinear_interpolate` once per point. That's fine today
because it's degenerate (always returns instantly), but once genuinely interpolating it's
worth vectorizing - especially `batch_radial_samples`, which drives the foliage walk over
many paths x many steps. Add this next to the existing scalar `_bilinear_interpolate`:

```python
def _bilinear_interpolate_array(self, data, rows_f, cols_f, nodata):
    h, w = data.shape
    row0 = np.floor(rows_f).astype(int)
    col0 = np.floor(cols_f).astype(int)
    row1 = row0 + 1
    col1 = col0 + 1
    in_bounds = (row0 >= 0) & (row1 < h) & (col0 >= 0) & (col1 < w)
    out = np.full(rows_f.shape, nodata, dtype=np.float64)
    if not np.any(in_bounds):
        return out
    r0, r1 = row0[in_bounds], row1[in_bounds]
    c0, c1 = col0[in_bounds], col1[in_bounds]
    row_weight = rows_f[in_bounds] - r0
    col_weight = cols_f[in_bounds] - c0
    v00 = data[r0, c0]; v01 = data[r0, c1]
    v10 = data[r1, c0]; v11 = data[r1, c1]
    if nodata is not None and not (isinstance(nodata, float) and np.isnan(nodata)):
        corner_nodata = (v00 == nodata) | (v01 == nodata) | (v10 == nodata) | (v11 == nodata)
    else:
        corner_nodata = np.isnan(v00) | np.isnan(v01) | np.isnan(v10) | np.isnan(v11)
    v0 = v00 * (1 - col_weight) + v01 * col_weight
    v1 = v10 * (1 - col_weight) + v11 * col_weight
    value = v0 * (1 - row_weight) + v1 * row_weight
    out[in_bounds] = np.where(corner_nodata, nodata, value)
    return out
```

Replace the per-point loops in those three methods' `interpolate=True` branches with one
call to this instead.

## 6. Add `interpolate` to `batch_line_samples`

`StudyArea_class.py:674` has no `interpolate` parameter today - it's always the plain
integer-indexing nearest-neighbor path. Add the parameter and an interpolate branch
following the same pattern as `batch_sample_points`, using fractional `raster_rowcol`
coordinates and `_bilinear_interpolate_array`. This is the method
`PropagationPaths.precompute_line_samples()` uses for elevation
(`PropagationPaths.py:255-257`), so it needs the flag to exist before that call site can
use it.

## 7. Flip elevation call sites to `interpolate=True` - and only these

- `PropagationPaths.py:156-158` - `self.source_ground_elev = self.study_area.get_value_at_point(self.source.lat, self.source.lng, 'ELV', interpolate=True)`
- `PropagationPaths.py:166-168` - `self.receiver_ground_elevs = self.study_area.batch_sample_points(receiver_coords, 'ELV', interpolate=True)`
- `PropagationPaths.py:255-257` - `self.elevation_samples = self.study_area.batch_line_samples(src, receiver_tuples, self.n_samples, 'ELV', interpolate=True)` (needs step 6 first)
- `TrajectoryCalculationJob.py:229` - `ground_elev_m = _worker_study_area.get_value_at_point(point['lat'], point['lng'], 'ELV', interpolate=True)`

Leave as nearest-neighbor (do not touch):
- `PropagationPaths.py:243-245` (IMP)
- `PropagationPaths.py:385-391` (NLCD/TCC/CHM radial samples)
- `Nord2000.py:129` (IMP_NORD2000)
- `TrajectoryCalculationJob.py:118` (`_has_terrain`'s nodata/coverage check - it only tests
  whether real data exists near the point, not an elevation value to use downstream, so
  nearest-neighbor is fine and simpler there)

`PropagationPaths.py:394-395` (`batch_radial_samples(..., 'ELV', interpolate=True)`, the
foliage walk) is already passing `interpolate=True` - no change needed there, it just starts
working correctly once steps 3-5 are done.

## 8. Verify before running anything full-scale

1. Pick one real point with known elevation. Call `get_value_at_point(lat, lon, 'ELV', interpolate=True)` and `interpolate=False`. Before the fix these will be identical; after, they should differ (unless the point happens to land exactly on a pixel center).
2. Cross-check `batch_sample_points` and `batch_line_samples` (last sample point) against `get_value_at_point` at the same coordinate with `interpolate=True` - they should agree with each other, the way GEETest's did.
3. Search for any lightweight stand-in/mock `StudyArea` used elsewhere in PySim (e.g. for an idealized/reference calculation, analogous to GEETest's `_FlatReferenceStudyArea`). GEETest's had stub sampling methods without the `interpolate` kwarg, which threw `TypeError: ... got an unexpected keyword argument 'interpolate'` the first time a real call site started passing it. If PySim has an equivalent, add `interpolate=False` (accepted, ignored) to its stub method signatures before running anything that exercises it.
4. Run one real trajectory/timestep through the full pipeline as a smoke test before any larger batch run.

## 9. Background, if needed

GEETest's fix and the real-terrain sensitivity study that motivated it live in
`src/StudyArea_class.py`, `src/PropagationPaths.py`, and `src/CalculationJob.py` in this
repo (GEETest), and in `Cases/terrain_sampling_study/` for the study's output. Not
committed as a standalone doc - this handoff is the write-up.
