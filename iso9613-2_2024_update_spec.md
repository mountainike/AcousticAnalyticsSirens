# ISO 9613-2:2024 Migration Spec — Ground Attenuation, Barrier Diffraction, and Wind-Rose Meteorological Correction

**Purpose:** Update an existing ISO 9613-2:1996 implementation (Python) to the 2024 second-edition formulas for four specific components. This is a targeted formula replacement, not a full rewrite — everything not listed below (A_div, A_atm, the a′/b′/c′/d′ ground-region regressions, the basic L_fT/L_AT summation logic) is unchanged and should be left alone.

Each section below gives: the old formula (for reference/diffing against current code), the new formula, every symbol with units, edge-case handling, and suggested unit-test cases.

---

## 1. Ground attenuation, A_gr (replaces simple sum + floor with smoothed geometry-aware function)

### Old (1996) behavior
```
A_gr = A_S + A_R + A_m
if A_gr < 0: A_gr = 0
```
`A_S`, `A_R`, `A_m` come from the existing Table 3 regressions (a′(h), b′(h), c′(h), d′(h) — **unchanged, keep as-is**). The problem: this produces a discontinuous derivative right where the sum crosses zero, and doesn't account for source/receiver height vs. distance geometry.

### New (2024) formula
```
A'_gr = A_S + A_R + A_m                    # same inputs as before, unchanged
K_geo = (d_p**2 + (h_S - h_R)**2) / (d_p**2 + (h_S + h_R)**2)
A_gr = -10 * log10(1 + (10**(-A'_gr/10) - 1) * K_geo)
```

**Symbols:**
- `d_p` — source-to-receiver distance projected onto the horizontal ground plane [m] (already computed for the existing ground-region split)
- `h_S` — source height above local ground [m]
- `h_R` — receiver height above local ground [m]
- `A'_gr` — the old-style linear sum (intermediate value, not the final result)

**Edge cases:**
- `K_geo` is bounded in [0, 1]: → 0 as `h_S → h_R` and `d_p → 0` (grazing, same-height case), → 1 as `d_p → ∞`.
- No explicit floor-at-zero clamp is needed with the new formula — it asymptotes smoothly and won't go negative for physically valid inputs. (Verify this holds for your parameter ranges rather than assuming; add an `assert A_gr >= -1e-6` in tests rather than a silent clamp, so any real bug surfaces instead of being masked.)
- Watch for `10**(-A'_gr/10)` overflow when `A'_gr` is very negative (shouldn't happen with G∈[0,1] in practice, but guard with a reasonable clip, e.g. cap `A'_gr` at -60 dB before exponentiating, and log a warning if hit).

### Simplified method (7.3.2) — directivity term also changes
The core formula is unchanged:
```
A_gr = 4.8 - (2*h_m/d) * (17 + 300/d)
A_gr = max(A_gr, 0)
```
But if you use the simplified method, the accompanying directivity correction `D_Ω` changes to:
```
D_omega = 10 * log10(1 + K_geo)
```
(using the same `K_geo` defined above — this is algebraically identical to the 1996 version, just expressed via the shared `K_geo` term now, so this is a refactor-only change if you already compute K_geo for item 1).

### Suggested tests
- `h_S == h_R` and `d_p == 0` → `K_geo == 0` → `A_gr == 0` regardless of `A'_gr`.
- Large `d_p` (e.g. 10000 m) with modest heights → `K_geo → 1` → `A_gr → A'_gr` (recovers old behavior at long range).
- Regression test: for a case with known 1996-era output, confirm the 2024 output converges to the same value as `d_p` grows, and diverges (is less negative-going / smoother) near `A'_gr ≈ 0`.

---

## 2. Barrier attenuation, D_z (fixes low-barrier floor artifact)

### Old (1996) formula
```
D_z = 10 * log10(3 + (C2/lambda) * C3 * z * K_met)
```
Problem: as `z → 0⁻` (line of sight nearly grazing the barrier top), this floors at `10*log10(3) ≈ 4.77 dB` instead of going to 0 — barriers near the threshold of being "ineffective" still show ~5 dB of attenuation, which over-predicts insertion loss for marginal geometries.

### New (2024) formula
```
z_min = -2 * lambda / (C2 * C3)

if z > z_min:
    D_z = 10 * log10(1 + (2 + (C2/lambda) * C3 * z) * K_met)
else:
    D_z = 0
```

**Symbols (unchanged from existing implementation):**
- `C2` — 20 normally; 40 if ground reflections are handled separately via image sources
- `C3` — 1 for single diffraction (one edge); computed via Formula 20 for multiple edges (see below)
- `lambda` — wavelength at the octave-band nominal midband frequency [m], `lambda = 340/f`
- `z` — path length difference (diffracted path − direct path) [m], negative sign when line-of-sight clears the barrier top

**C3 for multiple diffraction (unchanged formula, just confirm it's already implemented):**
```
C3 = (1 + (5*lambda/e)**2) / (1/3 + (5*lambda/e)**2)
```
where `e` is the summed distance between all intermediate diffracting edges (0 for single-edge case).

**Migration checklist:**
1. Add the `z_min` threshold and the piecewise branch — this is the core behavioral change.
2. Confirm the `+1` inside the log (was `+3` unconditionally in 1996; now it's `1 + (...)` and the barrier-ineffective case returns exactly `D_z = 0` rather than `10*log10(3)`).
3. Where your code currently clamps `D_z` to a max of 20 dB (single diffraction) / 25 dB (multiple diffraction) — **that clamp is still required in 2024**, keep it. Only the low end changed.
4. `A_bar` itself is still computed the same way from `D_z`:
   ```
   A_bar = D_z - A_gr   if A_gr > 0   (Formula 16 in 2024, was Formula 12 in 1996)
   A_bar = D_z          if A_gr <= 0  (Formula 17, was Formula 13)
   A_bar = max(A_bar, 0)  # or, per 2024 §7.4.4, fold into the combining formula in item 4 below
   ```
   Note `A_gr` here is the ground attenuation **with the barrier removed** — same convention as before, just now computed via item 1's updated formula.

### Suggested tests
- Case where `z` is just above the old `z=0` grazing point but below the new `z_min` (i.e., barrier is nearly ineffective): confirm `D_z` is now noticeably less than the old `10*log10(3)≈4.77` dB, trending to exactly 0 rather than floored at ~4.8.
- Case with large positive `z` (tall, close barrier): confirm 2024 and 1996 outputs converge (the floor difference only matters near z≈0).
- Regression against any existing test fixtures that assert `D_z` for marginal barrier geometries — these will need updated expected values.

---

## 3. K_met correction factor (generalized to multi-edge paths, aligned to new z_min)

### Old (1996) formula
```
if z > 0:
    K_met = exp(-(1/2000) * sqrt(d_ss * d_sr * d / (2*z)))
else:
    K_met = 1.0
```
Hard switch at `z = 0`; only handles the two-edge (single or double diffraction) case via `d_ss`, `d_sr` directly.

### New (2024) formula
```
K_met = exp(
    -(1/2000) * sqrt(
        max(d_ss, d_sr, ... , plus e_summed) * min(d_ss, d_sr) * d / (2 * (z - z_min))
    )
)
```
More precisely, per the standard (Formula 21):
```
K_met = exp(
    -(1/2000) * sqrt(
        (max(d_SS, d_SR) + e) * min(d_SS, d_SR) * d / (2*(z - z_min))
    )
)
```
This applies **unconditionally** now (no `if z>0 / else 1.0` branch) — it uses the shifted `z - z_min` instead of raw `z`, so it stays well-defined and continuous across the whole domain, matching the new `D_z` piecewise boundary at `z = z_min`.

**Symbols:**
- `d_SS` — ray-path length from the source to the *first* diffraction edge [m] (was `d_ss`, same quantity, now explicitly "first edge" for the multi-edge case)
- `d_SR` — ray-path length from the *last* diffraction edge to the receiver [m] (was `d_sr`)
- `e` — total path length between the first and last diffracting edges when there are more than 2 edges (0 for single/double diffraction — this is the same `e` used in `C3`)
- `d` — straight-line source-to-receiver distance [m]
- `z_min` — from item 2 above; reuse the same computed value

**Lateral diffraction (around vertical edges):** for lateral paths, `K_met = 1` always — this is unchanged from 1996 and still applies in 2024. Only the over-the-top vertical diffraction path uses the formula above.

### Migration checklist
1. Remove the `if z > 0 / else K_met = 1.0` branch for the top-diffraction path; replace with the unconditional formula using `(z - z_min)`.
2. Rename/generalize `d_ss`, `d_sr` if your current code assumes exactly one or two edges — the new formula is edge-count-agnostic as long as `d_SS`/`d_SR` are computed as "distance from source to nearest relevant edge" / "distance from nearest relevant edge to receiver" and `e` sums all intermediate edge-to-edge segments.
3. Keep `K_met = 1` for lateral (vertical-edge) diffraction paths — don't apply this formula there.

### Suggested tests
- At `z = z_min` exactly: confirm no division-by-zero (this is the point where `D_z` becomes 0 in item 2 — `K_met`'s value at this exact boundary is moot since `D_z=0` there regardless, but the code must not crash).
- Single-edge case (`e = 0`): confirm output matches recomputing the 1996 formula for `z > 0` cases far from `z_min` (should be close, not identical, since the argument shifted from `z` to `z-z_min`).
- Multi-edge case (3+ diffracting edges): confirm `max(d_SS,d_SR)+e` and `min(d_SS,d_SR)` are pulling from the correct first/last edges, not summing across all pairs.

---

## 4. Wind-rose-based meteorological correction, C0(φ) (new — Annex C)

This is an **optional enhancement**, not a replacement for the existing single-scalar `C0` input. Currently `C0` is presumably a user-supplied constant (0–5 dB per §8 guidance). Annex C provides a method to *derive* `C0` as a function of propagation direction φ from actual wind-rose data, for use in long-term (`L_AT(LT)`) predictions where the source-receiver bearing varies across a project (e.g. a siren with many receiver points at different bearings).

### Core formula (continuous form, Formula C.1)
```
C0(φ') = 10 * log10( ∫[0 to 2π] p_wd'(φ' + φ) * 10**(D_wd(2π - φ)/10) dφ )
```
where `φ'` is the propagation bearing (source→receiver), and `φ` is the meteorological wind-direction variable being integrated over.

**In practice, use the discrete/summed form (Formula C.6)** — this is what you'd actually implement against hourly wind-station data:
```
C0(phi_m) = -10 * log10( (1/N) * sum_n( 10**(0.1 * D_wd(phi_n - phi_m)) ) )
```

**Symbols:**
- `phi_m` — the propagation bearing of interest (source→receiver direction), radians, meteorological convention (0 = north, positive clockwise)
- `phi_n` — wind direction for data sample `n`, radians, same convention
- `N` — total number of samples in the long-term averaging period (e.g. 8760 for one year of hourly data, or a filtered subset for day/night)
- `D_wd(δ)` — apparent large-distance directivity for a wind blowing at angle δ relative to the propagation direction (δ=0 means wind blows exactly from source toward receiver)

### Apparent wind-related directivity, D_wd (Formula C.2)
```
D_wd(phi) = -Q * (1 - cos(phi - pi - phi_width * sin(phi - pi)))
```
**Preferred/default parameter values per the standard:**
- `Q = 5` dB — half the attenuation for large distances when propagating directly upwind
- `phi_width = π/4` rad — angular half-width of the "attenuation window" around the upwind direction

Note: naming collision risk — the standard uses `φ` for both the wind-rose bin angle and the width parameter `ϕ`; in code, keep these as distinct variables (`phi` for direction, `phi_width` or `Q_angle_width` for the shape parameter) to avoid bugs.

### Implementation approach
```python
import numpy as np

def compute_D_wd(phi, Q=5.0, phi_width=np.pi/4):
    """
    phi: angle (radians) between propagation direction and upwind direction,
         0 <= phi < 2*pi, wind blowing from phi=0.
    Returns D_wd in dB.
    """
    return -Q * (1 - np.cos(phi - np.pi - phi_width * np.sin(phi - np.pi)))

def compute_C0_from_windrose(phi_m, wind_directions_rad, Q=5.0, phi_width=np.pi/4):
    """
    phi_m: propagation bearing of interest (source->receiver), radians.
    wind_directions_rad: array of N historical wind-direction samples, radians
                          (meteorological convention, 0=N, clockwise positive).
                          Pre-filter this array by the relevant reference-time
                          interval (e.g. nighttime hours only) before calling.
    Returns C0 in dB for that specific propagation direction.
    """
    N = len(wind_directions_rad)
    delta = wind_directions_rad - phi_m
    D_wd_vals = compute_D_wd(delta, Q=Q, phi_width=phi_width)
    return -10.0 * np.log10(np.mean(10.0 ** (0.1 * D_wd_vals)))
```

**Data source notes:**
- Wind data is typically hourly average speed + direction at 10 m AGL, in 10° bins (N=36) or similar — public sources (e.g. NOAA/ASOS, or equivalent state climatology) are directly usable; no need to bin into a wind-rose histogram first if you sum over the raw samples directly (Formula C.6 form avoids the pre-binning/pre-processing step Formula C.5 would require).
- **Filter samples to the relevant reference/long-term interval before summing** — e.g. if predicting nighttime L_AT(LT), only include nighttime hourly samples in `wind_directions_rad`, not the full 8760-hour year. This filtering is the caller's responsibility, not something to bake into `compute_C0_from_windrose`.
- The result `C0(phi_m)` depends only on the propagation bearing and the wind climatology — it is the same for every source at a given site (per the standard's note in C.2), so compute once per bearing and cache/reuse across sources/receivers that share that bearing.

### Where this plugs into the existing pipeline
Once computed, `C0(phi_m)` replaces the single scalar `C0` value in the existing meteorological correction (§8, unchanged formulas):
```
C_met = 0                                    if d_p <= 10*(h_S + h_R)
C_met = C0 * (1 - 10*(h_S + h_R)/d_p)        if d_p > 10*(h_S + h_R)
L_AT(LT) = L_AT(DW) - C_met
```
No changes needed to this part — just swap the constant `C0` for `compute_C0_from_windrose(bearing, ...)` where `bearing` is computed from the actual source→receiver geometry for each receiver point.

### Suggested tests
- Uniform (isotropic) wind rose → `C0(phi_m)` should be roughly constant across all `phi_m` (no directional bias).
- Strongly unidirectional wind rose (all samples from one direction) → `C0` should peak sharply near the reciprocal bearing (propagation direction aligned with the dominant wind) and fall off elsewhere.
- Sanity bound: per the standard, "values of C0 in excess of 2 dB are exceptional" for realistic climatology and "limited to the range zero to approximately +5 dB" — flag/log (don't clamp) if computed values fall outside roughly [0, 5] dB, since that likely indicates a data or unit-convention bug (e.g. wind direction in "blowing toward" vs. "blowing from" convention, or degrees vs. radians mismatch).
- Cross-check `compute_D_wd` at `phi=0` (directly upwind) → should return `-2*Q` when `phi_width=0`... actually verify against Table/Figure C.2 in the standard numerically (the worked example in Annex C.2 uses Munich Airport 2020 data and shows peak C0 ≈ 3–4 dB in the dominant wind sector, Figure C.3) — use that as an approximate validation reference if you want an external check beyond unit tests, though matching exactly would require the same underlying dataset.

---

## Cross-cutting notes for implementation

- **Angle convention:** ISO 9613-2 Annex C uses meteorological convention (0°=North, clockwise positive, "wind direction" = direction wind blows *from*). If your existing codebase uses a different convention (e.g. math convention, or GIS bearing-to convention), add explicit conversion at the wind-rose ingestion boundary and unit-test it — this is the single most likely source of silent bugs in item 4.
- **z_min is shared state** between items 2 and 3 — compute it once per octave band per diffraction path and pass it to both `D_z` and `K_met`, don't recompute independently (risk of divergent rounding/precision between the two call sites).
- **Backward compatibility:** if there are existing regression/golden-output test fixtures pinned to 1996-formula results, expect them to fail after items 1–3 land (by design — this is a legitimate change of computed values, not a bug). Regenerate fixtures against the 2024 formulas and, if useful, keep the 1996 code path behind a flag for A/B comparison during validation rather than deleting it outright.
