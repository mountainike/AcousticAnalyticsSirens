# Foliage Attenuation (ISO 9613-2 Annex A.2) — Design Decisions

**Purpose:** Record the data sources, algorithm, and rationale agreed on for implementing foliage/forest
attenuation (`A_fol`, part of `A_misc`). A.2.2 (simplified method) is now implemented and verified end-to-end
with real data (see §7); A.2.3 (detailed forestal-parameter method) is not yet built. Written so the decisions
and the reasoning behind them survive independent of chat history.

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
| Land cover | NLCD 2021 (`NLCD_2021_Land_Cover_L48`), via existing `NLCDFetcher` | 30 m | Already fetched/cached for impedance; reused here. Also now cached separately as raw class codes under `self.rasters['NLCD']`. |
| % tree canopy cover | NLCD 2021 Tree Canopy (`nlcd_tcc_conus_2021_v2021-4`), via existing `NLCDFetcher` | 30 m | Aligned to landcover — same WCS bbox/resolution request, confirmed same grid/transform/shape. Layer name corrected during implementation — MRLC had renamed the coverage from the originally-assumed `NLCD_2021_Tree_Canopy_L48`, confirmed via a live WCS GetCapabilities query. |
| Tree canopy height | **GLAD/Potapov global forest canopy height, 2019** (glad.umd.edu/dataset/gedi), via new `GLADFetcher` | ~30 m (0.00025°) | Windowed remote read against the public continental mosaic (NAM/CONUS tile only) - no local download of the full continental file. Verified live against known-type locations (open water, pavement, urban core, dense forest) - see §7. |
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
provides. The implemented shortcut uses **Table A.6**, which gives three preset parameter sets (Light / Normal /
Dense forest) so a stand can be *qualitatively* classified rather than measured — decided and implemented, see
below.

**Classification crosswalk (decided):** each receiver's `d_f` is built from a specific set of qualifying
(in-canopy) steps on the source side and the receiver side (§5). `PropagationPaths.precompute_foliage()` also
computes the mean TCC% over *only those qualifying steps* (explicitly excluding non-qualifying/open-ground
steps, so the average isn't diluted toward zero by ground that was never actually forest) for each side, then
combines the two sides into one path-level average, weighted by each side's qualifying step count (a side with
15 qualifying steps outweighs a side with 2, rather than a naive 50/50 average of two averages). That combined
average TCC% is compared against two user-facing thresholds (`foliage_normal_threshold_pct` /
`foliage_dense_threshold_pct`, defaults 80/90) to pick Light, Normal, or Dense.

Two things about this worth keeping in mind (raised and accepted explicitly, not overlooked):
- **TCC is a proxy, not what Table A.6 actually classifies on.** The three classes are really defined by stem
  diameter/basal area/volume/structuring, not canopy-cover percentage — a stand can hit high cover with thin,
  young, closely-packed trees or lower cover with a few massive old-growth trees. TCC is the best available
  proxy from the data sources this project has, not an exact match.
- **Averaging can dilute a small, very dense pocket** right next to the source/receiver (where it matters most,
  being closest to the highest sound levels) if the rest of the qualifying stretch is only modestly dense. This
  is a real, accepted behavior of the averaging approach, not a bug.
- The threshold defaults (80/90) are arbitrary starting points, not derived from the standard (which defines no
  %-cover cutoffs for its classes at all) — meaningful only *above* `foliage_threshold_pct` (the "is this forest
  at all" presence threshold, default 70), since a qualifying-step average can never fall below that. Intended
  to be user-adjustable in the GUI, same as `foliage_threshold_pct` already is.

**A.2.3 is an optional add-on, not additive with A.2.2.** Both methods calculate the same physical effect
(foliage attenuation) by different means — running both and summing them would double-count it. Selected via
`parameters['foliage_method']` (`'simplified'` default = A.2.2, `'detailed'` = A.2.3), mutually exclusive in
`ISO9613.calculate_miscellaneous()`.

A quick magnitude check (run before implementing, using Table A.4/A.6's real published numbers) showed the
three classes span roughly a 4-5x range in `A_fol` at any given distance (e.g. 200m/1000Hz: Light≈2.6dB,
Normal≈7.1dB, Dense≈11.8dB) — and that A.2.2's existing Table A.1 result lines up closely with A.2.3's *Dense*
class specifically (both ≈12dB at 200m/1000Hz), which makes sense since A.2.2 only applies once foliage is
"dense enough to completely block the view" in the first place. Also notable: Light forest gives essentially
zero attenuation at 63/125 Hz at any distance tested, since Table A.4's baseline term (`G0`) is negative enough
at those bands that Light's small parameter values never overcome it before the Formula A.3 floor-at-zero clamp
kicks in.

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

**Built (GLAD fetcher pass):**
- `GLADFetcher.py` added - windowed remote read against GLAD/Potapov's public NAM (North America) continental
  mosaic via `rasterio`'s `/vsicurl/`, no local download of the full continental file (confirmed live: a
  ~10km×10km window reads in a few seconds). Only NAM is wired up (region selection via bounds verified by
  actually opening the real remote file, not guessed) - matches this project's actual CONUS-only scope.
  `StudyArea._init_tree_height_raster()` now uses it and populates `self.rasters['CHM']` for real.
- **`truststore` added as a dependency**, invoked in `USGSElevationFetcher.py`/`NLCDFetcher.py`/
  `CensusFetcherAPI.py` at import time. Root-caused, not guessed: on the deployment machine tested, every
  `requests`-based HTTPS fetch in this project (not just GLAD) was failing certificate verification, because
  local antivirus HTTPS-scanning software (confirmed: Avast Web/Mail Shield) injects its own root certificate
  into Windows' trust store, which Python's `requests` (via its own bundled certifi list, not the OS store)
  doesn't recognize. `truststore.inject_into_ssl()` makes Python defer to the OS trust store instead, which
  fixes this with no verification actually disabled anywhere. Confirmed fixed: USGS elevation, NLCD, and
  google.com all now pass full certificate verification that previously failed identically.
- `GLADFetcher`'s `/vsicurl/` read is a separate network stack (GDAL's own, not Python's `requests`/`ssl`) that
  `truststore` doesn't reach, and it does not validate correctly through the same injected root for reasons not
  fully root-caused beyond that. Certificate verification is disabled for GDAL's reads specifically to
  `glad.geog.umd.edu`, scoped inside a `rasterio.Env` context manager (`GLADFetcher._glad_env()`) - not applied
  globally, and no other fetcher is affected. Accepted given what's actually at risk: an anonymous, unauthenticated,
  read-only public-data download with no credentials or sensitive data involved.
- Also fixed in passing: MRLC renamed the CONUS tree-canopy-cover WCS coverage at some point after
  `NLCDFetcher.PRODUCTS` was written - `NLCD_2021_Tree_Canopy_L48` no longer exists on their server. Corrected
  to the current name (`nlcd_tcc_conus_2021_v2021-4`), confirmed via a live WCS `GetCapabilities` query rather
  than guessed.
- **Verified live, end-to-end, with real data** (not just the earlier synthetic-raster test): GLAD height values
  sanity-checked against known-type real-world locations (open ocean, an airport runway, downtown Asheville,
  Great Smoky Mountains NP interior) - all physically plausible (pavement/urban ≈0m, GSMNP interior ≈33m,
  consistent with GLAD's own documented ~30m height-saturation limitation for tall/old-growth forest). Then a
  full real `StudyArea` → `PropagationPaths` → `ISO9613.calculate_miscellaneous()` run at the project's own
  diagnostic test siren location completed with zero errors; it returned `d_f = 0` everywhere, which was
  confirmed correct (not a bug) by checking the real NLCD data directly - that specific small test area is
  overwhelmingly developed/urban land (1 forest-classified pixel out of 2,652 in the loaded raster).

**Built (A.2.3 pass):**
- `PropagationPaths._walk_foliage()` now also returns, per side (source/receiver), the mean TCC% over qualifying
  steps only and the qualifying step count; `precompute_foliage()` combines the two sides into
  `self.foliage_avg_tcc_pct`, weighted by each side's qualifying step count (not a plain average of the two
  sides' averages).
- `ISO9613.py` adds Table A.4's weighting factors, Table A.6's three preset `D/G/V/S/Z` sets, Formula A.3
  (`_forest_class_k_lin`, computed once at import time, floor-clamped at 0 per the standard), and
  `_calculate_foliage_attenuation_detailed()` (classifies each receiver Light/Normal/Dense from
  `foliage_avg_tcc_pct` against the two threshold parameters, then `A_fol = K_lin × d_f / 1000`).
- `calculate_miscellaneous()` branches on `parameters['foliage_method']` (`'simplified'` default vs
  `'detailed'`) - mutually exclusive with A.2.2, not additive (both represent the same physical effect; summing
  them would double-count it).
- Verified: `_FOREST_K_LIN`'s computed values cross-checked byte-for-byte against a standalone script run
  directly against the standard's published Table A.4/A.6 numbers before implementation; the classification
  boundary logic and the full `calculate_miscellaneous()` branch (simplified vs. detailed producing genuinely
  different, non-additive results) verified against synthetic data; the qualifying-steps-only averaging verified
  against a uniform-TCC synthetic case (should average to exactly itself) and a zero-qualifying-steps case
  (should yield 0, not NaN or a crash) - both passed.

**Built (GUI wiring pass):**
- Added a "Foliage Calculation Method" combo (Simplified/Detailed) and two new sliders
  (`foliage_normal_threshold_pct` / `foliage_dense_threshold_pct`, defaults 80/90, styled like the existing
  presence-threshold slider) to the Calculation tab, right after the existing foliage checkbox/threshold slider.
  Gating (`_update_foliage_method_widgets_state()`, called from `_on_model_changed`/`_on_foliage_toggled`/the
  method combo's own `currentIndexChanged`): the method combo is enabled only when foliage is checked AND
  ISO9613:2024 is selected (A.2.3 is a 2024-only addition per §1) - switching away from 2024 while "Detailed"
  was selected resets it back to "Simplified" rather than leaving a stale, inapplicable selection in place. The
  two threshold sliders are enabled only on top of that when "Detailed" is actually the selected method.
- All three new values flow through the same `parameters` dict path as the existing foliage settings: read in
  `_launch_calculation()`, written by Save Case, restored by Open Case (manual `itemData()` iteration for the
  method combo, matching the model combo's existing pattern - `QComboBox.findData()` is unreliable in this
  PyQt6 build), and reset by `_reset_parameters_to_defaults()`.
- Verified via isolated Qt tests (`SirenAnalysisApp.__new__` + `QMainWindow.__init__` bypass): every gating
  transition (1996→2024, foliage on/off, method switch, switching to Nord2000 and back) and a full save/load
  round-trip with non-default threshold values. Re-ran `test_iso17534_validation.py` (still 6/6) as a
  regression check since `ISO9613.py` itself wasn't touched in this pass.

**Still open:**
- The GDAL/`vsicurl`-side TLS root cause (why it doesn't validate through the injected antivirus root the way
  `truststore`-patched Python now does) isn't fully understood, just worked around - worth another look if this
  ever needs to run somewhere the scoped bypass isn't acceptable.
