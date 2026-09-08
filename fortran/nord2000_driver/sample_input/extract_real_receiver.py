"""
extract_real_receiver.py

Pulls a single receiver's record out of a real terrain.bin produced by
Nord2000.py during an actual GUI calculation, and writes it out as a
standalone one-receiver terrain file for debugging. Point SOURCE_TERRAIN /
SOURCE_RECEIVER_INDEX at whatever real case you're chasing.

This is how terrain_case_c.bin (the nfreq-threshold debugging fixture) was
built - from the real siren run that first surfaced the CallNord nfreq bug
(receiver 1 of cached_contours/0323a66c-...-nord2000_terrain.bin).
"""

import struct
import os

SOURCE_TERRAIN = os.path.join(
    os.path.dirname(__file__), '..', '..', '..',
    'cached_contours', '0323a66c-de61-4fa7-bd24-31a0b2146c54_nord2000_terrain.bin'
)
SOURCE_N_SAMPLES = 100
SOURCE_RECEIVER_INDEX = 0  # 0-based - the first record in the file

OUT_PATH = os.path.join(os.path.dirname(__file__), 'terrain_case_c.bin')


def read_record(data, i, n_samples):
    record_size = 4 + 8 + 8 + 8 * n_samples * 3
    off = i * record_size
    idx, h, bearing = struct.unpack_from('<idd', data, off)
    off2 = off + 20
    dist = struct.unpack_from(f'<{n_samples}d', data, off2)
    elev = struct.unpack_from(f'<{n_samples}d', data, off2 + 8 * n_samples)
    imp = struct.unpack_from(f'<{n_samples}d', data, off2 + 16 * n_samples)
    return idx, h, bearing, dist, elev, imp


if __name__ == '__main__':
    with open(SOURCE_TERRAIN, 'rb') as f:
        data = f.read()

    idx, h, bearing, dist, elev, imp = read_record(data, SOURCE_RECEIVER_INDEX, SOURCE_N_SAMPLES)

    with open(OUT_PATH, 'wb') as f:
        f.write(struct.pack('<i', 1))
        f.write(struct.pack('<d', h))
        f.write(struct.pack('<d', bearing))
        f.write(struct.pack(f'<{SOURCE_N_SAMPLES}d', *dist))
        f.write(struct.pack(f'<{SOURCE_N_SAMPLES}d', *elev))
        f.write(struct.pack(f'<{SOURCE_N_SAMPLES}d', *imp))

    print(f"Extracted receiver {idx} (height_agl={h}, bearing={bearing}) -> {OUT_PATH}")
