"""
ContourColorScale.py

Color interpolation for contour dB levels. Given an arbitrary level, computes
a default color by interpolating between a fixed set of reference anchor
points, so user-chosen levels (including ones between or beyond the old
fixed 10-dB steps) still get a sensible default color in the app's
traffic-light convention.

Author: Bruce (with Claude assistance)
"""

import colorsys
from typing import List, Optional, Tuple

# Reconciled from the previous hardcoded thresholds in map_logic.js/
# contour_controls.js getColorForLevel() (level >= 40/50/.../120 -> fixed
# color, flat below 40 and flat across 100-120). Anchors below reproduce
# that same look at the original threshold values, but as smooth blends
# between bands instead of hard steps - the whole point of interpolating.
# A synthetic 30 dB anchor stands in for the old "anything below 40" blue.
TRAFFIC_LIGHT: List[Tuple[float, str]] = [
    (30.0, '#0000FF'),
    (40.0, '#00CED1'),
    (50.0, '#00FF00'),
    (60.0, '#FFFF00'),
    (70.0, '#FFD700'),
    (80.0, '#FFA500'),
    (90.0, '#FF4500'),
    (100.0, '#FF0000'),
    (120.0, '#8B0000'),
]


def _hex_to_rgb01(hex_color: str) -> Tuple[float, float, float]:
    hex_color = hex_color.lstrip('#')
    r = int(hex_color[0:2], 16) / 255.0
    g = int(hex_color[2:4], 16) / 255.0
    b = int(hex_color[4:6], 16) / 255.0
    return r, g, b


def _rgb01_to_hex(rgb: Tuple[float, float, float]) -> str:
    r, g, b = (max(0.0, min(1.0, c)) for c in rgb)
    return '#{:02X}{:02X}{:02X}'.format(round(r * 255), round(g * 255), round(b * 255))


def interpolate_color(
    level: float,
    anchors: Optional[List[Tuple[float, str]]] = None
) -> str:
    """
    Compute a color for an arbitrary level by interpolating between the two
    bracketing anchor points in HLS space (avoids the muddy blends plain RGB
    interpolation produces going through orange/yellow). Clamped to the
    nearest end color outside the anchor range. Degenerates to a single
    fixed color when only one anchor is given.
    """
    if anchors is None:
        anchors = TRAFFIC_LIGHT

    sorted_anchors = sorted(anchors, key=lambda a: a[0])

    if level <= sorted_anchors[0][0]:
        return sorted_anchors[0][1]
    if level >= sorted_anchors[-1][0]:
        return sorted_anchors[-1][1]

    for (lo_level, lo_color), (hi_level, hi_color) in zip(sorted_anchors, sorted_anchors[1:]):
        if lo_level <= level <= hi_level:
            t = (level - lo_level) / (hi_level - lo_level)

            lo_h, lo_l, lo_s = colorsys.rgb_to_hls(*_hex_to_rgb01(lo_color))
            hi_h, hi_l, hi_s = colorsys.rgb_to_hls(*_hex_to_rgb01(hi_color))

            # Interpolate hue the short way around the color wheel.
            dh = hi_h - lo_h
            if dh > 0.5:
                dh -= 1.0
            elif dh < -0.5:
                dh += 1.0
            h = (lo_h + dh * t) % 1.0
            l = lo_l + (hi_l - lo_l) * t
            s = lo_s + (hi_s - lo_s) * t

            return _rgb01_to_hex(colorsys.hls_to_rgb(h, l, s))

    return sorted_anchors[-1][1]  # unreachable given the clamp checks above


def default_colors_for_levels(
    levels: List[float],
    anchors: Optional[List[Tuple[float, str]]] = None
) -> List[Tuple[float, str]]:
    """Convenience: (level, color) pairs for a list of levels, sorted ascending."""
    return [(lvl, interpolate_color(lvl, anchors)) for lvl in sorted(levels)]
