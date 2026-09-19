# Foliage Attenuation (ISO 9613-2 Annex A.2) — Design Decisions

**Purpose:** Record the data sources, algorithm, and rationale agreed on for implementing foliage/forest
attenuation (`A_fol`, part of `A_misc`). This is a design record for work not yet started — no code exists
yet. Written so the decisions and the reasoning behind them survive independent of chat history.

**Scope:** ISO 9613-2 foliage attenuation only (A.2.2 simplified method, and A.2.3 detailed forestal-parameter
method for the 2024 edition). Nord2000's forest-scattering machinery is explicitly *not* part of this work —
see "Rejected approaches" below.

---

## 1. Editions and modes

The user selects which ISO 9613-2 edition to run (1996 vs 2024) elsewhere in the GUI (separate branch, not
part of this doc). Foliage mode follows from that choice, since A.2.3 is a 2024-only addition (A.2.1: "a more
detailed method... has been added" relative to the 1996 edition):

- **1996 edition selected** → only A.2.2 (simplified, Table A.1 lookup) is available. GUI greys out the 2024
  detailed option (GUI work tracked separately).
- **2024 edition selected** → user can choose A.2.2 (simplified) or A.2.3 (detailed, forestal parameters via
  Table A.6 presets — see §5).

Both editions use the same underlying geometry (§4) to determine the foliage path length `d_f = d1 + d2`; they
differ only in how `d_f` is converted to dB (§5).

---

## 2. Data sources

| Data | Source | Resolution | Notes |
|---|---|---|---|
| Land cover | NLCD 2021 (`NLCD_2021_Land_Cover_L48`), via existing `NLCDFetcher` | 30 m | Already fetched/cached for impedance; reused here. |
| % tree canopy cover | NLCD 2021 Tree Canopy (`NLCD_2021_Tree_Canopy_L48`), via existing `NLCDFetcher` | 30 m | Aligned to landcover — same WCS bbox/resolution request, confirmed same grid/transform/shape. |
| Tree canopy height | **GLAD/Potapov global forest canopy height, 2019** (glad.umd.edu/dataset/gedi) | ~30 m (0.00025°) | New data source, not yet wired in — see §3. |
| Terrain elevation | USGS 3DEP, via existing `USGSElevationFetcher` | 10 m | Already loaded as `self.rasters['ELV']`. |

### Rejected/replaced options

- **MRLC's existing `tree_height` product mapping** (`NLCDFetcher.PRODUCTS['tree_height']` →
  `NLCD_2016_Tree_Canopy_Analytical_L48`, wired into the dormant `StudyArea._init_tree_height_raster()`) is
  **mislabeled**. Per MRLC's own documentation, that layer is the *Analytical* (raw model-output) version of
  the percent-canopy-**cover** product — the same variable as `TCC`, not a height layer. There is no national
  tree-height product on MRLC/NLCD. This mapping should be corrected/removed when this work is implemented,
  not reused as-is.
- **Meta/WRI High-Resolution Canopy Height Map** (1 m, global, COG on AWS) — considered and rejected. 1 m is
  more precision than the acoustic modeling itself supports; GLAD's 30 m is a better match to the rest of the
  pipeline's resolution and avoids adding a second cloud-fetch pattern for no benefit.
- **Nord2000's built-in forest scattering** (`tree_density`/`tree_radius`/`tree_height` params, feeding
  `CallNord.for` lines 144-155) — **will not be used.** It assumes that any forest between source and receiver
  is solid/uniform forest along the whole path, which is not an appropriate assumption for partially-wooded
  paths. Since the upcoming Puerto Rico project requires Nord2000 to work correctly, and PR forestry data is a
  separate open gap besides (no PR tree-canopy/height layers on MRLC), forestry is **out of scope for Nord2000
  and for PR** for now. Nord2000's `tree_*` params stay at their existing 0.0 defaults.

---

## 3. Grid alignment

NLCD landcover and TCC share an identical grid (same `NLCDFetcher` WCS request pattern — same bounding box,
same `WIDTH`/`HEIGHT` from the same ~30 m resolution formula, same `CRS: EPSG:4326` — confirmed by reading
`NLCDFetcher.fetch_nlcd()`). GLAD tree height will **not** share that grid — different provider, different
native pixel size/origin.

**This does not require resampling/reprojection.** Every raster lookup in `StudyArea_class.py`
(`get_value_at_point`, `batch_sample_points`, `batch_line_samples`) already queries each raster independently
via `rowcol(raster['transform'], lon, lat)` — i.e. by real-world coordinate, converted into that specific
raster's own pixel space each time. Nothing assumes shared array indices across rasters. The foliage walker
(§4) follows the same pattern: independent per-raster lookups by lon/lat at each sample point.

**Requirement this puts on the GLAD fetcher:** it must produce a raster with `crs = EPSG:4326` and a correct
affine transform, since `rowcol()` is called with raw lon/lat values. If GLAD tiles were ever reprojected to a
projected CRS (e.g. UTM) for storage, the existing point-lookup pattern would silently sample the wrong pixels.

**GLAD nodata caveat:** GLAD's encoding is 0–60 = height in metres, 101 = water, 102 = snow/ice, **103 =
nodata**. This must be filtered out before any arithmetic — see §4, forest mask construction.

---

## 4. Forest mask and interpolation modes

**Binary forest mask:**
```
mask = (NLCD_class ∈ {41, 42, 43, (90 if TCC ≥ threshold)}) AND (TCC ≥ dense_threshold)
```
`dense_threshold` reuses the **existing "how dense counts as forest" slider** already in the codebase — no new
threshold control needed. This directly implements A.2.2's qualifying condition: foliage only attenuates if
"sufficiently dense to completely block the view... impossible to see a short distance through the foliage."
NLCD class 90 (Woody Wetlands) is ambiguous on its own (can be forested or just shrubby) and is gated by the
same TCC threshold rather than included unconditionally.

NLCD class 52 (Shrub/Scrub) is **not** run through this forest classification at all — ISO 9613-2 Annex A.2.3
(p.30) gives a documented preset for shrubs directly (`D=7cm, G=10 m², V=50 m³, S=0, Z=2`), so shrub pixels use
that fixed preset rather than needing a density judgment call.

**Effective canopy height at a point:**
```
effective_height = mask × tree_height   (with GLAD's nodata value 103 filtered to 0 before the multiply)
```
Computed via two independent per-raster point lookups multiplied together at query time (§3) — not a
precomputed fused raster. No resampling required.

**Interpolation mode per raster** (`get_value_at_point(..., interpolate=...)`):
- **NLCD class, forest mask:** nearest-neighbor. Interpolating a class code is meaningless.
- **Tree canopy height (GLAD):** nearest-neighbor. Canopy is not a smoothly continuous surface at this scale —
  bilinear-blending between a 25 m stand and an adjacent open-ground pixel would synthesize a "12 m half-tree"
  that doesn't exist. Snap to the real measured pixel instead of inventing an intermediate value.
- **Terrain elevation (DEM):** bilinear. Terrain is a physically continuous surface, and the underlying 3DEP
  data (10 m) is already finer than NLCD's 30 m grid, so interpolation here is a legitimate model of reality,
  not fabricated precision.

---

## 5. Geometry: determining `d1`, `d2`

Per Annex A.2.2/A.2.3 (Figures A.1/A.2), the foliage path length is the sum of two independently-determined
segments: `d1` (near the source) and `d2` (near the receiver), each found by walking outward along a line at
15° to the ground and finding how far it stays below the canopy top before emerging above it.

**Step size: 10 m**, chosen as a clean fraction of the ~30 m native data resolution (comfortably resolves any
real transition without oversampling into fabricated precision) and small enough that the resulting boundary
uncertainty (worst case, one step) stays well inside ISO 9613-2's own claimed accuracy (Table A.1's rate for
the 20–200 m range tops out at 0.12 dB/m, i.e. ≤~1.2 dB worst-case boundary error — inside the standard's own
±1 to ±3 dB accuracy claims in Table 4). A two-pass coarse-then-refine approach was considered and rejected as
unnecessary complexity for a precision gain smaller than the standard's own error bars.

**Per step `i` (i = 1..N, at 10 m, 20 m, ... up to 200 m from the source):**
```
line_elev(i)       = source_ground_elev + h_S + (i × 10) × tan(15°)
canopy_top_elev(i) = terrain_elev(i) + effective_height(i)      # §4

if canopy_top_elev(i) > line_elev(i):
    qualifying step → contributes 10 m to d1
```
Mirrored from the receiver end (using `h_R`, walking back toward the source) to accumulate `d2`. The line
starts at the source's/receiver's actual ground elevation *plus* its AGL height — an elevated source gets a
head start over nearby low canopy, which is physically correct.

`N` (max steps) is capped at `min(20, floor(horizontal_distance_to_other_endpoint / 10))` so that on short
paths (< ~400 m total) the two 200 m search windows never overlap or walk one endpoint's line past the other
endpoint.

**Gap handling — decided:** qualifying steps are summed regardless of gaps between them (no stopping at the
first non-qualifying step). A source in a clearing with a treeline 80 m out, followed by open ground, followed
by more forest, gets credit for all qualifying steps in the window. This is broader than the literal
single-contiguous-stand drawing in Figures A.1/A.2, but matches the underlying acoustic intent (total
depth/mass of vegetation intercepted matters, not strict contiguity) — an explicit, deliberate choice, not an
oversight.

Direction (source → receiver bearing) reuses `PropagationPaths`'s existing `bearing_deg`, already computed per
path for Nord2000's meteorological term — no new geometry needed.

`d_f = d1 + d2` is the final foliage path length, fed into §6.

---

## 6. From `d_f` to dB

**A.2.2 (simplified, both editions):** direct lookup against Table A.1 — dB values for 10–20 m of foliage path
by octave band, dB/m rates for 20–200 m, capped at the 200 m value beyond that.

**A.2.3 (detailed, 2024 only):** needs five forestal parameters (stem diameter `D`, basal area `G`, standing
stock `V`, horizontal-structuring class `S`, low-height-foliage class `Z` — Table A.2) fed into the regression
`K_lin = G0 + GD·D + GG·G + GV·V + GS·S + GZ·Z` (Formula A.3, weighting factors in Table A.4), then
`A_fol = K_lin × d_f / 1000`.

**None of D/G/V/S/Z are directly measurable from NLCD + TCC + GLAD** — they're stand-inventory metrics (real
basal area, stem diameter, timber volume), not something a landcover/canopy-cover/height raster triplet
provides. The available shortcut is **Table A.6**, which gives three preset parameter sets (Light / Normal /
Dense forest) so a stand can be *qualitatively* classified rather than measured. This still requires a
documented crosswalk from remote-sensing data (most plausibly TCC %, secondarily GLAD height) to one of the
three buckets — **not yet designed.** See open items below.

---

## 7. Implementation status

**Built (this pass):**
- `NLCDFetcher.PRODUCTS['tree_height']` (the mislabeled MRLC mapping, §2) removed outright rather than left
  wired to wrong data - `fetch_nlcd(product='tree_height')` now raises `ValueError` instead of silently
  returning cover-% values.
- `StudyArea._init_impedance_raster()` now also caches the raw NLCD class codes under `self.rasters['NLCD']`
  (reuses the already-fetched land cover file, no extra network call).
- `StudyArea.__init__` re-enabled `_init_tree_canopy_raster()` under `calcFoliage` (loads `self.rasters['TCC']`).
- `StudyArea._init_tree_height_raster()` raises `NotImplementedError` with a pointer to this doc, rather than
  fetching the wrong MRLC layer - callers must check `'CHM' in study_area.rasters` and degrade gracefully,
  which they do (see below).
- `StudyArea.batch_radial_samples()` added - vectorized destination-point (spherical) geometry + per-raster
  point sampling, used by the walker. Nearest-neighbor for NLCD/TCC/CHM, bilinear for ELV, per §4.
- `PropagationPaths.precompute_foliage()` / `_walk_foliage()` implement the full §5 geometry: 10m steps, 20
  max steps per endpoint, `min(20, floor(horizontal_distance/10))` capping, forest mask (NLCD ∈
  {41,42,43,90} AND TCC ≥ threshold), GLAD nodata-sentinel filtering (≥100 → 0), sum-regardless-of-gaps
  accumulation, and the `min(d1+d2, horizontal_distance)` overlap clamp. Gracefully returns
  `foliage_path_length_m = 0` for every receiver (with a printed note) if `NLCD`/`TCC`/`CHM`/`ELV` aren't all
  present - which is the current state until the GLAD fetcher exists, since `CHM` is never populated.
- `PropagationPaths.precompute_all(include_foliage=..., foliage_threshold_pct=...)` wires the walker in.
- `ISO9613.calculate_miscellaneous()` implements A.2.2's Table A.1 lookup (`_calculate_foliage_attenuation`)
  against `paths.foliage_path_length_m`, gated by `parameters['foliage_enabled']`.
- `CalculationJob.__init__`/`_calculate()` now pass `foliage_enabled`/`foliage_threshold_pct` through to
  `StudyArea(calcFoliage=...)` and `PropagationPaths.precompute_all(...)`.
- Verified with a synthetic-raster smoke test (hand-calculated expected `d1`/`d2` against known canopy
  height/source height/path length combinations, the TCC threshold gate, the missing-data graceful
  degradation path, and the Table A.1 lookup) - not committed as a repo test, one-off verification only.

**Still open:**
- **GLAD fetcher does not exist yet.** Until it's built and `_init_tree_height_raster()` populates
  `self.rasters['CHM']`, foliage attenuation is fully wired end-to-end but always computes zero in practice
  (the graceful-degradation path is always the one taken). This is the one remaining piece standing between
  "mechanism is correct" and "produces real numbers."
- **Table A.6 density-class cutoffs** (Light/Normal/Dense forest, for A.2.3) — deferred on purpose, next up.
  Needs a GUI-exposed threshold control distinct from the existing "is this forest at all" slider (§4) - a
  3-way split rather than binary. % canopy cover (and possibly height) thresholds for the 3 buckets undecided.
- A.2.3 itself (the forestal-parameter detailed method, Table A.2-A.6, `K_lin` regression) is not implemented -
  `calculate_miscellaneous()` currently only ever does A.2.2, regardless of ISO edition selected.
- GUI wiring for the 1996-vs-2024 foliage-mode selection (§1) is tracked in the separate GUI branch.
