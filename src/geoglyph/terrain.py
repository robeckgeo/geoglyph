"""Slope, aspect and shading from heights, checked against gdaldem on projected grids.

Heights go in with the posts around them, so a strip of a large raster gives the same numbers as the
whole raster does.
"""

from __future__ import annotations

import math

import numpy as np

#: Horn's weights for the change across columns and across rows, in reading order around a post.
HORN_COL = np.array([-1, 0, 1, -2, 0, 2, -1, 0, 1], np.float32) / 8
HORN_ROW = np.array([-1, -2, -1, 0, 0, 0, 1, 2, 1], np.float32) / 8


def gradients(z: np.ndarray, valid: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Height change per column and per row at every post, with Horn's 3 x 3 weights.

    Beyond the edges of the array the surface goes on in a straight line, so edge posts get a value. A post
    next to a void uses its own height in place of the missing one, so voids do not eat into good data.

    Args:
        z: Heights, float32. Values at invalid posts do not matter, but must be finite.
        valid: True where a height is usable, or None if all are.
    """
    p = np.pad(z, 1, mode="edge")
    if z.shape[1] > 1:
        p[1:-1, 0], p[1:-1, -1] = 2 * z[:, 0] - z[:, 1], 2 * z[:, -1] - z[:, -2]
    if z.shape[0] > 1:
        p[0], p[-1] = 2 * p[1] - p[2], 2 * p[-2] - p[-3]
    # Differences first, then weights: neighbors subtract exactly in float32, large sums would not.
    d = p[:, 2:] - p[:, :-2]
    d_col = (d[:-2] + 2 * d[1:-1] + d[2:]) / 8
    d = p[2:] - p[:-2]
    d_row = (d[:, :-2] + 2 * d[:, 1:-1] + d[:, 2:]) / 8
    if valid is not None and not valid.all():
        _mend_beside_voids(p, valid, d_col, d_row)
    return d_col, d_row


def _mend_beside_voids(p: np.ndarray, valid: np.ndarray, d_col: np.ndarray, d_row: np.ndarray) -> None:
    """Recomputes, in place, the posts that have a void among their eight neighbors."""
    ok = np.pad(valid, 1, mode="edge")
    if valid.shape[1] > 1:  # an extrapolated post stands on two real ones
        ok[1:-1, 0] &= valid[:, 1]
        ok[1:-1, -1] &= valid[:, -2]
    if valid.shape[0] > 1:
        ok[0] &= ok[2]
        ok[-1] &= ok[-3]
    void = ~ok
    near = void[:, :-2] | void[:, 1:-1] | void[:, 2:]
    near = near[:-2] | near[1:-1] | near[2:]
    r, c = np.nonzero(near & valid)
    if not r.size:
        return
    dr, dc = np.repeat([0, 1, 2], 3), np.tile([0, 1, 2], 3)
    rows, cols = r[:, None] + dr, c[:, None] + dc
    window = np.where(ok[rows, cols], p[rows, cols], p[r + 1, c + 1][:, None])
    window = window - window[:, 4:5]
    d_col[r, c], d_row[r, c] = window @ HORN_COL, window @ HORN_ROW


def slope_degrees(east: np.ndarray, north: np.ndarray) -> np.ndarray:
    """Steepness in degrees from the gradient in meters per meter."""
    return np.degrees(np.arctan(np.hypot(east, north)))


def aspect_degrees(east: np.ndarray, north: np.ndarray) -> np.ndarray:
    """The direction a slope faces, in degrees clockwise from north, 0 up to 360."""
    return (np.degrees(np.arctan2(-east, -north)) + 360) % 360


def hillshade(east, north, azimuth: float = 315.0, altitude: float = 45.0, z_factor: float = 1.0) -> np.ndarray:
    """Gray levels from 1 (dark) to 255 (facing the light), as `gdaldem hillshade` defines them."""
    az, alt = math.radians(azimuth), math.radians(altitude)
    lit = math.sin(alt) - math.cos(alt) * z_factor * (east * math.sin(az) + north * math.cos(az))
    lit = lit / np.sqrt(1 + z_factor**2 * (east**2 + north**2))
    return 1 + 254 * np.clip(lit, 0, 1)


def igor_shade(east, north, azimuth: float = 315.0, z_factor: float = 1.0) -> np.ndarray:
    """Igor's hillshade, 0 to 255: level ground stays white, so colors under it keep their own shade.

    The same as `gdaldem hillshade -igor`. A slope darkens with its steepness and with how far it turns
    away from the light.
    """
    steep = np.arctan(z_factor * np.hypot(east, north)) / (math.pi / 2)
    turned = np.arctan2(-east, -north) - math.radians(azimuth)
    away = np.abs((turned + math.pi) % (2 * math.pi) - math.pi) / math.pi
    return 255 * (1 - steep * away)


def esri_z_factor(pixel: float) -> float:
    """Vertical exaggeration that keeps small scales from looking flat, from the size of the picture's pixels in meters.

    Esri's adjusted z-factor, with the power and the factor that ArcGIS Pro suggests.
    """
    return 1 + pixel**0.664 * 0.024
