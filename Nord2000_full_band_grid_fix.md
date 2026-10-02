# Nord2000: always pass the full 25 Hz – 10 kHz band grid

**For:** Claude Code (and Bruce) working in the siren-analysis repo.
**From:** the 2026 PySim repo, where this was found, fixed and tested (2026-09-30).
**Goal:** apply the same correction here, so this repo's Nord2000 results don't depend on which frequency bands a siren happens to have.

## The problem in one paragraph

The vendor Nord2000 code (the Fortran behind `CallNord` / `Nord2000-DLL.dll`, driven through `nord2000_driver.exe` and a namelist deck) assumes the frequency list it receives is the **contiguous 1/3-octave series starting at 25 Hz**. It uses each band's *position in the list* as its band number. Give it any other list (the 22 bands from 63 Hz to 8 kHz, or only the bands a siren has data in) and it calculates some bands as if they were different frequencies. The same 500 Hz band then gives a different answer depending on what else is in the list. The error is largest with refraction (wind or a temperature gradient), up to about **0.8 dB at a screened receiver**. Without refraction it's small (about 0.07 dB), but not zero.

## Where it comes from in the vendor code

Paths are relative to the vendor `Nord_Code` folder (`fortran/nord2000_driver/vendor/reference_source/Nord_Code/` in the PySim repo). The vendor source is reference-only and is **not** modified; see "Decision" below.

1. **`calcac0_ground.for`, line ~95 (the main cause).** When it shapes the frequency-dependent equivalent sound-speed profile for the ground effect, it computes each band's 1/3-octave band number from its list position:
   ```fortran
   do ii=1,nfreq
     call truncate(r(ii),(dfloat(ii)+13.0d0-fllog)/(fhlog-fllog),
  +                0.0d0,1.0d0,1)
   enddo
   ```
   `dfloat(ii)+13` is about `10*log10(f)` only if position 1 is 25 Hz (10·log10(25) ≈ 14), position 2 is 31.5 Hz, and so on. With a list starting at 63 Hz, every band is treated as four 1/3-octave bands lower than it really is. With a gap in the list, every band after the gap is off by the size of the gap. This only matters when there's refraction, which is when the profile shaping is used.

2. **`calcfth.for`.** It finds the transition frequencies `fl`/`fh` by interpolating a phase curve over *the listed frequencies*, and extrapolates beyond the lowest one. A different list gives slightly different `fl`/`fh`, about 0.07 dB. With a single band it reads `thf(nfreq-1)`, which is out of bounds.

3. **`compro21.for`, lines ~750–761.** For bands between 1900 and 2100 Hz it freezes `rflat` above 2 kHz by copying the *previous list entry* (`rflat(ii)=rflat(ii-1)`). That's only correct when the previous entry is the adjacent 1/3-octave band, and it only happens at all if a band near 2 kHz is in the list.

Apart from that the code is deterministic: the same list always gives the same answer.

**Evidence from PySim (a screened receiver, with refraction):** 500 Hz gave **74.853 dB** whenever it sat at position 14 of a list starting at 25 Hz (even with another band missing elsewhere), and between **74.054 and 74.357 dB** at other positions.

## The fix (what PySim does)

**Nord2000 is always called with the full 27-band grid.** Only the bands the source actually has are reported and summed.

```python
SOURCE_FREQUENCIES = np.array([
    25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
    1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000,
], dtype=float)
```

1. **A guard in the Nord2000 wrapper**, i.e. the function that writes the deck and runs the driver (PySim: `Nord2000.calculate_excess_attenuation`). It refuses anything but the full grid, so no caller can reintroduce the bug:
   ```python
   if not (len(frequencies) == len(SOURCE_FREQUENCIES) and np.allclose(frequencies, SOURCE_FREQUENCIES)):
       raise ValueError("Nord2000 must be given the full 1/3-octave grid (25 Hz - 10 kHz, "
                        f"{len(SOURCE_FREQUENCIES)} bands), got {len(frequencies)} bands "
                        f"starting at {frequencies[0]:g} Hz.")
   ```
2. **Calculate on the full grid, then pick the source's bands out by frequency.** In PySim's propagation kernel (`PropagationKernel.compute_levels`):
   ```python
   active = np.asarray(source.active_band_indices)          # indices into the 27-band grid
   calc = np.arange(len(all_frequencies)) if model_name == 'Nord2000' else active
   active_in_calc = np.searchsorted(calc, active)            # where the source's bands sit in `calc`
   source_levels = source.source_levels[:, calc]              # frequencies + levels for the bands calculated
   ...                                                        # all attenuation terms on `calc` bands
   active_spectrum = (received_levels - Cmet[:, np.newaxis])[:, active_in_calc]
   dBA, dBC, dBZ = overall_levels(active_spectrum, all_frequencies[active])   # totals over the source's bands only
   ```
   - Nord2000's excess attenuation depends on the frequencies, not the source levels; the levels aren't written to the deck. So the bands the source doesn't have just give attenuation values that are never used. **Check this in this repo's wrapper** before relying on it.
   - **Never let the extra bands contribute to totals.** Select by frequency (index mapping), not by position.
   - ISO 9613-2 is unaffected. It can keep calculating only the source's own bands.
3. **The driver must accept 27 bands.** PySim's driver has `MAX_BANDS = 30` in both `fortran/nord2000_driver/src/main.f90` and `Nord2000.py`. The deck writes `nfreq = 27` and pads the `freq` array with `0.0` up to `MAX_BANDS`. If this repo's driver or deck is sized for 22 bands or fewer, it needs enlarging, and the driver rebuilding, before this works.

A list that starts at 25 Hz and is contiguous up to the highest band needed would also be correct. The full grid is simpler and is what PySim uses and tests.

## What to look for in this repo

This repo is the older siren-only code. Expect some or all of these, but confirm them rather than assume:

- **A 22-band grid from 63 Hz to 8 kHz** (often a `STANDARD_FREQUENCIES`-style array, siren CSVs with 22 rows, and A/C weighting tables for those 22 bands). That's exactly the bad case: position 1 is 63 Hz, which the vendor code treats as 25 Hz.
- **Where Nord2000 is called:** a `Nord2000.py` (or similar) that writes a namelist deck with `nfreq`/`freq`, called from the calculation job (`CalculationJob._calculate` or the contour pipeline). Find every caller and what frequency list each passes.
- **Siren sources with only a few bands with real data** (tonal sirens). Any code that trims to those bands before calling Nord2000 is a bug.
- **Weightings** (`Weightings.py`): if the totals use 22-band table weights, keep them for the reported bands. Only the Nord2000 call needs widening; the totals still sum the siren's bands.

## Suggested steps

1. Find every Nord2000 call site and the frequency list each passes. Write that down before changing anything.
2. Add the 27-band grid constant and the guard in the Nord2000 wrapper. Running the existing calculations should now fail loudly at every bad call site, which shows where to fix.
3. At each call site, call Nord2000 with the full grid (pad the source spectrum: values for missing bands are ignored) and map the result back to the siren's bands by frequency.
4. Check the driver/deck band limit and rebuild the driver if needed.
5. Verify (below), then recalculate any Nord2000 results that matter. Results from before the fix are affected wherever refraction was on.

## Verification

- **Guard test:** the wrapper raises on a 22-band list, on a subset, and on a list that doesn't start at 25 Hz.
- **Band-independence test:** for a receiver behind a ridge with wind or a temperature gradient on, the result for one band (e.g. 500 Hz) must be identical whatever bands the siren has, e.g. a 2-band tonal siren against a full-spectrum source.
- **Before/after comparison:** with refraction on, expect changes up to ~0.8 dB at screened receivers. With refraction off, expect changes of about 0.1 dB or less (from the `calcfth`/`compro21` effects). Changes far outside that point to a mapping mistake (wrong band picked).
- **ISO 9613-2 results must be unchanged** (this fix only touches the Nord2000 path).

## Decision and background

- **The vendor code is not being modified** (Bruce, 2026-09-30). A vendor-side fix is possible but would need a rebuilt DLL and re-validation:
  - `calcac0_ground` – use `10*log10(f(ii))` instead of `dfloat(ii)+13`;
  - `calcfth` – evaluate on a fixed internal grid, and guard `nfreq=1`;
  - `compro21` – key the >2 kHz freeze on frequency rather than list position.

  The workaround above avoids needing any of that.
- **Any other program** that calls `CallNord` with a source's own band list (NMSim-style) has the same issue unless that list is the contiguous series from 25 Hz.
- In PySim, the fix came with a unified 27-band grid for all sources. Before that, PySim passed the 22-band grid from 63 Hz, so its Nord2000 results with refraction were affected in exactly the way described above.
