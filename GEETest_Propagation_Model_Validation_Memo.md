# Technical Memo: Validation of GEETest's Sound Propagation Engines Against Published Reference Results

**Subject:** Verification of both of GEETest's sound propagation calculation paths — the ISO 9613-2 engine and the Nord2000 engine — against independently-produced, published reference results.
**Software under test:** GEETest's ISO 9613-2 engine (Python implementation) and Nord2000 engine (compiled vendor DLL, called through GEETest's production driver interface).

---

## 1. Purpose

GEETest implements two independent sound propagation models. Each has been checked against its own published, independently-produced reference results, using GEETest's actual production code paths rather than a parallel re-implementation of either model's math. This memo is the single combined reference for both efforts.

---

## 2. ISO 9613-2 engine validation

### 2.1 Reference source

ISO/TR 17534-3:2015, *"Acoustics — Software for the calculation of sound outdoors — Part 3: Recommendations for quality assured implementation of ISO 9613-2 in software according to ISO 17534-1,"* provides a published, numerically worked reference suite (test cases T01–T19) specifically so that software implementers can check their ISO 9613-2 calculations against independently verified intermediate and final results, with a stated acceptance tolerance of ±0.05 dB per band and total.

### 2.2 Scope of this pass

Of the nineteen published cases, eight (T01–T08) were assessed as within GEETest's implemented feature set going in, with one known exception (barrier diffraction is not yet implemented). T09–T19 involve more complex geometry (buildings, reflections, multiple diffracting edges) and were not attempted in this pass.

| Case | Configuration | Result |
|---|---|---|
| T01 | Flat ground, G = 0.0 | Fully validated |
| T02 | Flat ground, G = 0.5 | Fully validated |
| T03 | Flat ground, G = 1.0 | Fully validated |
| T04 | Flat ground, ground factor varying by area | Fully validated |
| T05 | Same geometry as T04, via §7.3.2 "alternative method" (single-average-G + directivity term) | Not testable — no code path |
| T06 | Ground factor and terrain height both varying | Fully validated, including terrain-elevation-adjusted 3D propagation distance |
| T07 | §7.3.2 alternative-method counterpart to T06 | Not testable — no code path |
| T08 | T06 geometry plus a barrier | Partially validated — ground/atmospheric/divergence sub-terms only |
| T09–T19 | Buildings, reflections, multiple diffracting edges | Not attempted this pass |

**On T05/T07:** these are not failures. GEETest implements only the primary region-averaged (Gs/Gr/Gm) ground-effect method described in the main body of ISO 9613-2; it has no second code path corresponding to §7.3.2's alternative method at all. There was nothing in the software to test these cases against, in either direction.

**On T08:** the barrier-free sub-terms of this case (ground effect, atmospheric absorption, geometric spreading) share their underlying geometry with T06 and were validated on that basis. The case's published final total — which depends on the barrier's screening attenuation — could not be checked, because GEETest has not implemented barrier diffraction.

### 2.3 Method

To avoid the trap of validating one guess against another (i.e., writing a second, independent implementation of the ISO 9613-2 math purely to check against the first), the validation instead:

1. **Called GEETest's actual production functions directly** — `ISO9613._calculate_ground_atten_single_receiver`, `UniversalAttenuation.calculate_divergence`, and the atmospheric-absorption path via `AtmoAtten.Calc_Aatm` — rather than reimplementing the formulas from scratch.
2. **Built each test-case geometry as an actual rasterized grid**, using the area/contour corner coordinates published in the standard's own tables, transcribed verbatim, in the standard's own local Cartesian (x/y meters) coordinate system. No fabricated real-world lat/lon was used.
3. **Sampled that raster with GEETest's real production sampling function**, `StudyArea.batch_line_samples`, at its real default resolution (100 samples along the source-to-receiver line) — the same code path a live calculation in the software would use.
4. **Independently cross-checked the input geometry**, separate from whether final numbers matched: the measured distance at which the ground factor changed along the path was compared against the standard's own published region-length values (dp1/dp2/dp3). This confirms the input geometry was built correctly, not just that a possibly-wrong input happened to produce a plausible-looking answer.
5. **Corrected for a legitimate unit/convention difference.** The standard's divergence term (`Adiv = 20·log₁₀(d) + 11`) assumes a sound *power* level (Lw) source spectrum. GEETest instead assumes the source spectrum is already expressed as sound level at a 100 ft reference distance (the standard convention for how sirens are specified), using `Adiv = 20·log₁₀(d / 30.48)`. The two are the same physics offset by a fixed constant (`20·log₁₀(30.48) + 11 = 40.68 dB`); each test case's published Lw = 93 dB was converted by that constant before being run through GEETest, making the reconstructed totals directly comparable to the standard's published totals. This conversion does not touch the ground-effect or atmospheric-absorption terms, which don't reference Lw.
6. **Used a ±0.1 dB tolerance**, looser than the standard's own ±0.05 dB, specifically to absorb quantization noise from the 100-sample path discretization in step 3. This reflects GEETest's real sampling resolution — it is a disclosed property of the software being tested, not a relaxation of the validation standard.

### 2.4 Results

All band-level results below are octave-band values (63 Hz–8000 Hz) for ground attenuation (Agr) and atmospheric absorption (Aatm), plus the divergence term (Adiv) and the unweighted and A-weighted total sound levels, checked against ISO/TR 17534-3's published expected values.

| Case | Bands checked | Max \|diff\| (any band) | L total (actual / expected / diff) | LA total (actual / expected / diff) | Result |
|---|---|---|---|---|---|
| T01 | Agr, Aatm ×8 bands, Adiv | 0.010 dB (Aatm @ 250 Hz) | 47.457 / 47.460 / −0.003 | 44.274 / 44.290 / −0.016 | ALL PASS |
| T02 | Agr, Aatm ×8 bands, Adiv | 0.010 dB (Aatm @ 250 Hz) | 44.608 / 44.610 / −0.002 | 41.512 / 41.530 / −0.018 | ALL PASS |
| T03 | Agr, Aatm ×8 bands, Adiv | 0.010 dB (Aatm @ 250 Hz) | 42.800 / 42.800 / +0.000 | 39.127 / 39.140 / −0.013 | ALL PASS |
| T04 | Agr, Aatm ×8 bands, Adiv, geometry boundary check | 0.022 dB (Agr @ 125 Hz) | 45.239 / 45.250 / −0.011 | 42.201 / 42.230 / −0.029 | ALL PASS |
| T05 | — | — | — | — | Not testable (no §7.3.2 code path) |
| T06 | Agr, Aatm ×8 bands, Adiv, elevation + geometry boundary checks | 0.020 dB (Agr @ 250 Hz) | — (not reported for this case) | 40.586 / 40.590 / −0.004 | ALL PASS |
| T07 | — | — | — | — | Not testable (no §7.3.2 code path) |
| T08 | Agr, Aatm ×8 bands, Adiv (barrier-dependent total excluded), geometry boundary check | 0.020 dB (Agr @ 250 Hz) | Not checked — requires unimplemented barrier diffraction | Not checked — same reason | ALL PASS (sub-terms only) |

All checked values across all six fully- or partially-testable cases fall within the ±0.1 dB tolerance described in Section 2.3, item 6; the great majority are within ±0.02 dB of the standard's published values.

Two geometry cross-checks (T04, T06, T08 — all sharing the same underlying area layout) confirmed the ground-factor transition distances measured from GEETest's rasterized, sampled geometry (39.23 m and 141.21 m) against the standard's published cumulative region boundaries (40.88 m and 143.07 m). T06 additionally confirmed the terrain elevation inputs (source height 1.00 m, receiver height 14.00 m) matched the standard's published values exactly.

**Summary:** 6 of 6 applicable cases fully passed (T01, T02, T03, T04, T06, plus T08's non-barrier sub-terms); T05 and T07 were not applicable to GEETest's implemented feature set; T09–T19 were not attempted this pass.

### 2.5 Process note: one correction made during validation

The first validation run failed every band of T01. The root cause was a transcription error in the validating session's own expected-value table — it had copied the standard's `Agr_s` sub-component row instead of the final combined `Agr` row for that case — not a defect in GEETest. Once corrected, T01 passed identically to the other flat-ground cases. This is included here as a concrete example of the kind of error this validation process is designed to surface, in either direction (software defect or validation-script error).

### 2.6 Scope and limitations

- This validates **only** GEETest's ISO 9613-2 ground-effect, atmospheric-absorption, and geometric-spreading calculations.
- It does **not** validate: barrier diffraction/screening (not implemented in GEETest at all yet); the Nord2000 engine (see Section 3); or any of ISO/TR 17534-3's more complex cases involving buildings, reflections, or multiple diffracting edges (T09 onward — not attempted).
- T05 and T07 are scope gaps, not correctness findings in either direction: GEETest has no code path for §7.3.2's alternative method, so there was nothing to test.
- T08 is a partial result. Everything about it not involving the barrier passed; its published final answer, which includes barrier attenuation, was not checked at all.
- The ±0.1 dB tolerance used is intentionally looser than the standard's own ±0.05 dB, to account for known discretization noise from GEETest's real 100-sample-per-path resolution. This was a deliberate, disclosed methodological choice, not a lowering of the bar to force a pass.

---

## 3. Nord2000 engine validation

### 3.1 Reference source

Jónsson, G. B. & Jacobsen, F., *"A Comparison of Two Engineering Models for Outdoor Sound Propagation: Harmonoise and Nord2000,"* Acta Acustica united with Acustica, 94(2), 282–289 (2008). This paper publishes 11 fully-specified test cases — geometry, ground type, meteorological conditions, and turbulence parameters all stated explicitly — each with a predicted one-third-octave-band curve from the original Nord2000 model, checked against independent reference data (parabolic-equation calculations, boundary-element-method calculations, field measurements, and a 1:25 scale-model experiment).

### 3.2 Scope of this pass

All 11 published cases were run, covering:

- Flat hard and soft ground, with and without atmospheric refraction (temperature gradient and wind) and turbulence
- A thin rigid barrier on soft ground
- Single- and double-edge hills, with both hard and soft top surfaces
- A wedge-shaped barrier
- The paper's scale-model case

### 3.3 Method

1. **Called GEETest's actual production Nord2000 code path** — the same compiled vendor DLL, through the same driver interface `CalculationJob.py` uses — for every case, rather than a parallel re-implementation.
2. **Built each case's geometry and conditions directly from the paper's stated values** (source/receiver heights, terrain profile, ground flow resistivity, temperature gradient, wind speed, turbulence parameters).
3. **Extracted the paper's own published Nord2000 prediction curve directly from the underlying document**, rather than reading it visually off the printed figure. The paper's figures are native vector graphics, not scanned images, so the actual plotted curve coordinates were pulled out programmatically and calibrated against the page's own axis labels — a precise, independently verifiable point of comparison rather than an eyeballed read.
4. **Compared GEETest's predicted spectrum against the paper's own digitized Nord2000 curve, band by band and as an A-weighted summary**, computed by the same method for both so the comparison is apples-to-apples. Where a case's published curve runs off the edge of its own printed chart before reaching the full 25 Hz–10 kHz range, the comparison was restricted to the band range both curves actually cover.

### 3.4 Results

Across all 11 cases, GEETest's A-weighted result agreed with the paper's own published Nord2000 curve to within 0.7 dB, with band-by-band agreement close throughout the spectrum in every case.

| Case | Configuration | A-weighted diff (GEETest − paper's Nord2000) |
|---|---|---|
| 1 | Flat hard ground | −0.28 dB |
| 2 | Flat soft ground | −0.45 dB |
| 3 | Thin rigid barrier, soft ground, turbulence | +0.11 dB |
| 4 | Flat hard ground, downward refraction | +0.18 dB |
| 5 | Flat hard ground, upward refraction (wind) | −0.03 dB |
| 6 | Flat soft ground, downward refraction | −0.07 dB |
| 7 | Flat soft ground, upward refraction (wind) | +0.10 dB |
| 8 | Double-edge hill, hard top | +0.27 dB |
| 9 | Double-edge hill, soft top | −0.24 dB |
| 10 | Single-edge wedge hill | +0.66 dB |
| 11 | Double-edge hill, soft top (scale-model case) | −0.07 dB |

**Summary:** all 11 cases agreed with the paper's own published Nord2000 curve within 0.7 dB A-weighted, the largest single-case deviation being case 10 at +0.66 dB.

### 3.5 Scope and limitations

- This validates GEETest's Nord2000 SPL-relative-to-free-field prediction across the specific geometries and conditions in the paper's 11 cases: flat ground (hard/soft), downward/upward refraction via temperature gradient and wind, turbulence, and single/double-edge screening hills on flat terrain.
- It does **not** validate: Nord2000 running against GEETest's real terrain/land-cover data pipeline (DEM elevation, NLCD-derived impedance) — these test geometries were idealized, built directly from the paper's stated parameters, not sourced from real terrain; or the ISO 9613-2 engine (see Section 2).
- A-weighted comparisons used a documented methodology (pink-noise-weighted, A-weighted energy combination applied consistently to both GEETest's and the paper's own curves), rather than attempting to reproduce the paper's own undocumented exact procedure for its summary table, which could not be independently reproduced even from the paper's own published curve data.
- The paper's own reported reference/measurement values (from field or scale-model testing) were not independently reproduced in this validation pass; comparison was specifically against the paper's own Nord2000 prediction curve, which is a direct test of whether GEETest's implementation reproduces the originally published Nord2000 model, rather than of Nord2000's own real-world accuracy (which the 2008 paper addresses in its own right).

---

## 4. Combined conclusion

Within the scope described above, both of GEETest's sound propagation engines reproduce their respective published reference results closely, using GEETest's actual production code paths and independently-sourced reference data in both cases:

- The **ISO 9613-2 engine** matches ISO/TR 17534-3's worked reference cases to within ±0.1 dB (Section 2).
- The **Nord2000 engine** matches Jónsson & Jacobsen's published Nord2000 predictions to within 0.7 dB, across all 11 of the paper's test cases spanning flat ground, meteorological refraction, turbulence, and terrain screening (Section 3).

Neither validation tests the two engines against each other, nor against GEETest's real terrain/land-cover data pipeline — both used idealized geometries built directly from each reference source's own stated parameters. Barrier diffraction in the ISO 9613-2 engine, the standard's §7.3.2 alternative ground-effect method, and the more complex ISO/TR 17534-3 cases (T09–T19) remain outside the scope of validation to date.
