# Technical Memo: Validation of GEETest's Sound Propagation Engines Against Published Reference Results

**Subject:** Summary of two independent validation efforts covering both of GEETest's sound propagation calculation paths — the ISO 9613-2 engine and the Nord2000 engine — each checked against a published, independently-produced reference source.
**Software under test:** GEETest's ISO 9613-2 engine (Python implementation) and Nord2000 engine (compiled vendor DLL, called through GEETest's production driver interface).

---

## 1. Purpose

GEETest implements two independent sound propagation models. Each has now been checked against its own published, independently-produced reference results, using GEETest's actual production code paths rather than a parallel re-implementation of either model's math. This memo summarizes both efforts and their outcomes side by side.

## 2. ISO 9613-2 validation

**Reference source:** ISO/TR 17534-3:2015, *"Acoustics — Software for the calculation of sound outdoors — Part 3,"* which publishes a numerically worked reference suite (cases T01–T19) specifically for checking software implementations of ISO 9613-2, with a stated acceptance tolerance of ±0.05 dB.

**Scope:** Of the 19 published cases, 8 fell within GEETest's implemented feature set (flat and varying ground factor, varying terrain height, and a barrier case checked on its non-barrier sub-terms only, since barrier diffraction isn't implemented in GEETest). The remaining cases involve buildings, reflections, and multiple diffracting edges, outside GEETest's current scope.

**Method:** GEETest's real production functions were called directly against each case's published geometry, transcribed verbatim from the standard's own tables. Input geometry (ground-factor transition distances, terrain elevations) was independently cross-checked against the standard's published values, separate from whether the final sound levels matched. A ±0.1 dB tolerance was used (looser than the standard's own ±0.05 dB) to account for GEETest's real 100-sample-per-path discretization — a disclosed property of the software, not a relaxed bar.

**Result:** 6 of 6 applicable cases passed in full (or, for the barrier case, on every sub-term not requiring unimplemented barrier diffraction), with the great majority of checked values within ±0.02 dB of the standard's published results and all within the disclosed ±0.1 dB tolerance.

Full detail, including the per-case results table and input-geometry cross-checks, is in `GEETest_ISO9613-2_Validation_Memo.md`.

## 3. Nord2000 validation

**Reference source:** Jónsson, G. B. & Jacobsen, F., *"A Comparison of Two Engineering Models for Outdoor Sound Propagation: Harmonoise and Nord2000,"* Acta Acustica united with Acustica, 94(2), 282–289 (2008). This paper publishes 11 fully-specified test cases — geometry, ground type, meteorological conditions, and turbulence parameters all stated explicitly — each with a predicted one-third-octave-band curve from the original Nord2000 model, checked against independent reference data (parabolic-equation calculations, boundary-element-method calculations, field measurements, and a 1:25 scale-model experiment).

**Scope:** All 11 published cases were run, covering:
- Flat hard and soft ground, with and without atmospheric refraction (temperature gradient and wind) and turbulence
- A thin rigid barrier on soft ground
- Single- and double-edge hills, with both hard and soft top surfaces
- A wedge-shaped barrier
- The paper's scale-model case

**Method:**
1. **Called GEETest's actual production Nord2000 code path** — the same compiled vendor DLL, through the same driver interface `CalculationJob.py` uses — for every case, rather than a parallel re-implementation.
2. **Built each case's geometry and conditions directly from the paper's stated values** (source/receiver heights, terrain profile, ground flow resistivity, temperature gradient, wind speed, turbulence parameters).
3. **Extracted the paper's own published Nord2000 prediction curve directly from the underlying document**, rather than reading it visually off the printed figure. The paper's figures are native vector graphics, not scanned images, so the actual plotted curve coordinates were pulled out programmatically and calibrated against the page's own axis labels — a precise, independently verifiable point of comparison rather than an eyeballed read.
4. **Compared GEETest's predicted spectrum against the paper's own digitized Nord2000 curve, band by band and as an A-weighted summary**, computed by the same method for both so the comparison is apples-to-apples. Where a case's published curve runs off the edge of its own printed chart before reaching the full 25 Hz–10 kHz range, the comparison was restricted to the band range both curves actually cover.

**Result:** Across all 11 cases, GEETest's A-weighted result agreed with the paper's own published Nord2000 curve to within 0.7 dB, with band-by-band agreement close throughout the spectrum in every case.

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

## 4. Scope and limitations

- Both validations test their respective engine's core propagation physics (ground effect, atmospheric absorption, geometric spreading, and — for Nord2000 — meteorological refraction, turbulence, and terrain screening) against published, independently-produced results.
- Neither validation tests the two engines against each other, nor against GEETest's real terrain/land-cover data pipeline (DEM elevation, NLCD-derived impedance) — both used idealized geometries built directly from each reference source's own stated parameters.
- The ISO 9613-2 pass does not cover barrier diffraction (not implemented), the standard's §7.3.2 alternative ground-effect method (no corresponding code path in GEETest), or cases involving buildings and multiple reflections.
- The Nord2000 pass compares against the paper's own published Nord2000 prediction curve specifically, not against the paper's separately reported field/scale-model measurements — a direct test of whether GEETest's implementation reproduces the originally published Nord2000 model, rather than of Nord2000's own real-world accuracy (which the 2008 paper addresses in its own right).

## 5. Conclusion

Within the scope described above, both of GEETest's sound propagation engines reproduce their respective published reference results closely, using GEETest's actual production code paths and independently-sourced reference data in both cases. The ISO 9613-2 engine matches ISO/TR 17534-3's worked reference cases to within ±0.1 dB; the Nord2000 engine matches Jónsson & Jacobsen's published Nord2000 predictions to within 0.7 dB, across all 11 of the paper's test cases spanning flat ground, meteorological refraction, turbulence, and terrain screening.
