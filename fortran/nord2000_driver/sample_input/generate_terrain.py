"""
generate_terrain.py

Standalone generator for the Nord2000 driver's terrain.bin test files. No
dependency on the rest of GEETest's src/ - just struct - so this works as a
self-contained way to build/edit test cases for the Fortran driver without
going through the full Python app.

Edit CASES below and re-run to regenerate all of them. Each receiver is
(index, height_agl_m, bearing_deg, dist[], elev[], imp[]) - dist/elev/imp
must all be the same length (n_samples), matching the matching deck's
n_samples.

Record layout (must match fortran/nord2000_driver/src/main.f90 exactly):
    receiver_index       int32
    receiver_height_agl  float64
    bearing_deg          float64
    dist(n_samples)      float64
    elev(n_samples)      float64
    imp(n_samples)       float64
"""

import struct
import os

CASES = {
    # Case A: known-good reference case (deck.nml). Receiver 1 is short/flat/
    # clear line of sight; receiver 2 has a real 10m terrain rise and shows
    # large, frequency-increasing screening loss as expected.
    'terrain.bin': [
        (1, 1.4, 45.0,
         [0.0, 25.0, 50.0, 75.0, 100.0],
         [10.0, 11.0, 12.0, 11.5, 10.5],
         [200.0, 200.0, 200.0, 200.0, 200.0]),
        (2, 1.4, 200.0,
         [0.0, 50.0, 100.0, 150.0, 200.0],
         [10.0, 15.0, 20.0, 15.0, 10.0],
         [500.0, 500.0, 500.0, 500.0, 500.0]),
    ],
    # Case B: the anomaly under investigation (deck_case_b.nml). Receiver 2
    # has an isolated 20m spike at sample 11 of 20 that, by hand-calculated
    # line-of-sight geometry, should sit above the direct path - but Nord2000
    # returned 0 dB across all bands for it. Worth stepping through.
    'terrain_case_b.bin': [
        (1, 1.4, 0.0,
         [0.0, 5.9, 11.7, 17.6, 23.4, 29.3, 35.1, 41.0, 46.8, 52.7,
          58.5, 64.4, 70.2, 76.1, 81.9, 87.8, 93.6, 99.5, 105.3, 111.2],
         [10.0] * 20,
         [200.0] * 20),
        (2, 1.4, 337.72770260788417,
         [0.0, 12.6, 25.3, 37.9, 50.6, 63.2, 75.9, 88.5, 101.2, 113.8,
          126.5, 139.1, 151.8, 164.4, 177.1, 189.7, 202.4, 215.0, 227.7, 240.3],
         [10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0,
          30.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0],
         [200.0] * 20),
    ],
}


def write_case(filename, receivers):
    out_path = os.path.join(os.path.dirname(__file__), filename)
    with open(out_path, 'wb') as f:
        for idx, height_agl, bearing, dist, elev, imp in receivers:
            n = len(dist)
            assert len(elev) == n and len(imp) == n, "dist/elev/imp must be the same length"
            f.write(struct.pack('<i', idx))
            f.write(struct.pack('<d', height_agl))
            f.write(struct.pack('<d', bearing))
            f.write(struct.pack(f'<{n}d', *dist))
            f.write(struct.pack(f'<{n}d', *elev))
            f.write(struct.pack(f'<{n}d', *imp))
    print(f"Wrote {len(receivers)} receiver records to {out_path}")


if __name__ == '__main__':
    for filename, receivers in CASES.items():
        write_case(filename, receivers)
    print("Reminder: each deck's n_receivers/n_samples must match its terrain file.")
