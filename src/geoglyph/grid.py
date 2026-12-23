"""Where each post lies on the ground: its spacing, its directions, and the box a KML needs.

Nothing is reprojected. A gradient is measured on the source grid in height change per column and per
row, and :class:`GroundFrame` turns that into height change per meter east and north at every post. A
geocell at 60 degrees north and a tile in a UTM zone go through the same code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from osgeo import gdal, osr

from .errors import GeoglyphError

WGS84_A = 6378137.0
WGS84_F = 1 / 298.257223563
#: Points per axis at which a projected grid's scale and direction are measured, then interpolated.
LATTICE = 17
#: A KML box that leaves the picture farther off than this share of its longer side is of no use.
MAX_KML_MISS = 0.05
#: Beyond this spread of "up" directions (a raster around a pole) one north for the picture means nothing.
MAX_NORTH_SPREAD = 45.0


def wgs84() -> osr.SpatialReference:
    """WGS 84 with longitude first.

    Raises:
        GeoglyphError: PROJ cannot read its database, which happens in a conda environment that is not activated.
    """
    srs = osr.SpatialReference()
    try:
        srs.ImportFromEPSG(4326)
    except RuntimeError as error:
        raise GeoglyphError(
            f"PROJ cannot read its database. Activate the conda environment, or set PROJ_DATA. ({error})"
        ) from error
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def meters_per_radian(lat, a: float = WGS84_A, f: float = WGS84_F):
    """Ground meters per radian of latitude and of longitude, at latitudes in radians on an ellipsoid."""
    e2 = f * (2 - f)
    w2 = 1 - e2 * np.sin(lat) ** 2
    return a * (1 - e2) / w2**1.5, a / np.sqrt(w2) * np.cos(lat)


@dataclass(frozen=True)
class KmlBox:
    """The box of a KML ground overlay, and how far it leaves the picture from its true place.

    Attributes:
        north, south, east, west: Outer edges in WGS 84 degrees. East may pass 180 where the picture does.
        rotation: Degrees counterclockwise, as KML defines it.
        miss: Largest distance in meters between the picture in this box and the truth.
        miss_unrotated: The same for a reader that ignores the rotation, as GDAL does.
    """

    north: float
    south: float
    east: float
    west: float
    rotation: float = 0.0
    miss: float = 0.0
    miss_unrotated: float = 0.0


@dataclass(frozen=True)
class Grid:
    """A north-up raster grid: size, GDAL geotransform and horizontal coordinate system."""

    width: int
    height: int
    transform: tuple[float, float, float, float, float, float]
    srs: osr.SpatialReference

    def resized(self, width: int, height: int) -> Grid:
        """The same extent with another number of columns and rows."""
        x0, dx, _, y0, _, dy = self.transform
        return Grid(width, height, (x0, dx * self.width / width, 0.0, y0, 0.0, dy * self.height / height), self.srs)

    def rows(self, start: int, stop: int) -> Grid:
        """The part of the grid from one row up to another."""
        x0, dx, _, y0, _, dy = self.transform
        return Grid(self.width, stop - start, (x0, dx, 0.0, y0 + start * dy, 0.0, dy), self.srs)

    @cached_property
    def is_geographic(self) -> bool:
        # A rotated-pole grid calls itself geographic, but its degrees are not on the ground's meridians.
        return bool(self.srs.IsGeographic()) and not self.srs.IsDerivedGeographic()

    @cached_property
    def _to_wgs84(self) -> osr.CoordinateTransformation | None:
        target = wgs84()
        if self.is_geographic and self.srs.IsSameGeogCS(target) and self._degree == 1.0:
            return None
        return osr.CoordinateTransformation(self.srs, target)

    @cached_property
    def _degree(self) -> float:
        """Degrees per angular unit of a geographic grid (not always 1: some use grads)."""
        degrees = math.degrees(self.srs.GetAngularUnits())
        return 1.0 if abs(degrees - 1) < 1e-9 else degrees

    def lonlat(self, cols, rows) -> tuple[np.ndarray, np.ndarray]:
        """WGS 84 longitude and latitude at pixel coordinates, where (0, 0) is the picture's outer corner."""
        x0, dx, _, y0, _, dy = self.transform
        x = x0 + np.asarray(cols, dtype=float) * dx
        y = y0 + np.asarray(rows, dtype=float) * dy
        x, y = np.broadcast_arrays(x, y)
        if self._to_wgs84 is None:
            return x.copy(), y.copy()
        points = np.column_stack([x.ravel(), y.ravel()]).tolist()
        # The corners of a world map can lie outside the world. That makes them NaN here, not an error.
        with osr.ExceptionMgr(useExceptions=False), gdal.quiet_errors():
            points = np.array(self._to_wgs84.TransformPoints(points))
        points[~np.isfinite(points).all(axis=1)] = np.nan
        return points[:, 0].reshape(x.shape), points[:, 1].reshape(x.shape)

    def _unwrapped(self, lon: np.ndarray, reference: float) -> np.ndarray:
        """Longitudes without a jump at 180 degrees. A geographic grid has none to begin with."""
        return lon if self.is_geographic else reference + _wrap(lon - reference)

    @cached_property
    def frame(self) -> GroundFrame:
        """How rows and columns of this grid lie on the ground."""
        return GroundFrame(self)

    @property
    def spacing(self) -> tuple[float, float]:
        """Ground distance in meters between neighboring columns and between neighboring rows, mid-grid."""
        return self.frame.spacing

    def fitted(self, size: int) -> Grid:
        """The grid of a preview: square on the ground, `size` pixels on the long edge, never finer than the source."""
        dx, dy = self.spacing
        pixel = max(dx, dy, max(dx * self.width, dy * self.height) / size)
        return self.resized(
            min(self.width, max(1, round(dx * self.width / pixel))),
            min(self.height, max(1, round(dy * self.height / pixel))),
        )

    def kml_box(self) -> KmlBox:
        """The box, and the rotation, that put the picture in its place on a globe.

        Raises:
            GeoglyphError: No box does, because the picture lies around a pole or shows most of the world.
        """
        reason = "No KML can hold this picture, because its grid turns too far from north. Reproject it to EPSG:4326."
        w, h = self.width, self.height
        lon, lat = self.lonlat([w / 2, 0, w, w / 2, w / 2], [h / 2, h / 2, h / 2, 0, h])
        if not np.isfinite([lon, lat]).all():
            raise GeoglyphError(reason)
        lon = self._unwrapped(lon, lon[0])
        lon -= 360 * round(lon[0] / 360)  # some grids count from 0 to 360
        center_lat = (lat[3] + lat[4]) / 2
        per_lat, per_lon = (math.radians(1) * v for v in meters_per_radian(math.radians(_inside(center_lat))))
        across = np.array([(lon[2] - lon[1]) * per_lon, (lat[2] - lat[1]) * per_lat])
        down = np.array([(lon[4] - lon[3]) * per_lon, (lat[4] - lat[3]) * per_lat])
        size = np.hypot(*across), np.hypot(*down)
        rotation = math.degrees(math.atan2(across[1], across[0]))
        if abs(math.radians(rotation)) * max(size) < 1e-3:  # a millimeter: the grid is north-up
            rotation = 0.0
        center = np.array([(lon[1] + lon[2]) / 2, center_lat])

        u, v = np.meshgrid(np.linspace(0, 1, 9), np.linspace(0, 1, 9))
        true_lon, true_lat = self.lonlat(u * w, v * h)
        true_lon = self._unwrapped(true_lon, true_lon[4, 4]) - true_lon[4, 4] + lon[0]
        true = np.stack([(true_lon - center[0]) * per_lon, (true_lat - center[1]) * per_lat])
        flat = np.stack([(u - 0.5) * size[0], (0.5 - v) * size[1]])
        cos, sin = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
        turned = np.stack([flat[0] * cos - flat[1] * sin, flat[0] * sin + flat[1] * cos])
        miss, miss_unrotated = (float(np.nanmax(np.hypot(*(p - true)))) for p in (turned, flat))
        if not miss <= MAX_KML_MISS * max(size):
            raise GeoglyphError(reason)

        half_lon, half_lat = size[0] / per_lon / 2, size[1] / per_lat / 2
        return KmlBox(
            north=min(90.0, center[1] + half_lat),
            south=max(-90.0, center[1] - half_lat),
            east=center[0] + half_lon,
            west=center[0] - half_lon,
            rotation=rotation,
            miss=miss,
            miss_unrotated=miss_unrotated,
        )

    def bounds(self) -> tuple[float, float, float, float]:
        """West, south, east and north in WGS 84 degrees. East may pass 180 where the grid does."""
        t = np.linspace(0, 1, 33)
        lon, lat = self.lonlat(*np.meshgrid(t * self.width, t * self.height))
        seen = np.isfinite(lon)
        if not seen.any():
            raise GeoglyphError("The raster lies outside the area where its coordinate system is defined.")
        if not seen.all():  # it reaches past the edge of the world, so assume it shows the whole of it
            return -180.0, -90.0, 180.0, 90.0
        lon = self._unwrapped(lon, lon[16, 16])
        west, east = float(lon.min()), float(lon.max())
        south, north = float(lat.min()), float(lat.max())
        if east - west > 180 and not self.is_geographic:  # around a pole, or most of the world
            west, east = -180.0, 180.0
            north, south = (90.0, south) if north + south > 0 else (north, -90.0)
        return west, south, east, north


class GroundFrame:
    """Turns height change per column and per row into height change per meter east and north.

    A step of one column moves (east, north) meters over the ground, and so does a step of one row. The
    inverse of that 2 x 2 matrix is what a gradient needs. On a geographic grid it depends on the
    latitude alone and is computed for each row. On a projected grid it changes slowly, so it is
    measured on a lattice and interpolated.
    """

    def __init__(self, grid: Grid):
        self.grid = grid
        #: Azimuth of the picture's "up" at its center, in degrees clockwise from true north.
        self.up = 0.0
        if grid.is_geographic:
            per_row, per_col = self._geographic(np.array([(grid.height - 1) / 2]))
            self.spacing = float(per_col[0]), float(per_row[0])
        else:
            self._measure()

    def inverse(self, start: int, stop: int):
        """The factors for the rows from `start` up to `stop`.

        Returns:
            Four values or arrays that broadcast over (rows, columns): east per column, east per row, north
            per column and north per row. `east = d_col * f[0] + d_row * f[1]`, and likewise for north.
        """
        if self.grid.is_geographic:
            per_row, per_col = self._geographic(np.arange(start, stop))
            return (1 / per_col[:, None]).astype(np.float32), 0.0, 0.0, (-1 / per_row[:, None]).astype(np.float32)
        if self._constant is not None:
            return self._constant
        rows = _hat_weights(self._rows, np.arange(start, stop))
        cols = _hat_weights(self._cols, np.arange(self.grid.width))
        return tuple((rows @ part @ cols.T).astype(np.float32) for part in self._parts)

    def _geographic(self, rows) -> tuple[np.ndarray, np.ndarray]:
        """Meters per row and per column at the centers of the given rows."""
        _, dx, _, y0, _, dy = self.grid.transform
        srs, unit = self.grid.srs, math.radians(self.grid._degree)
        flattening = srs.GetInvFlattening()
        lat = np.radians(_inside(np.degrees((y0 + (rows + 0.5) * dy) * unit)))
        per_lat, per_lon = meters_per_radian(lat, srs.GetSemiMajor(), 1 / flattening if flattening else 0.0)
        return per_lat * abs(dy) * unit, per_lon * dx * unit

    def _measure(self) -> None:
        """Measures a projected grid's ground vectors on a lattice of posts."""
        grid = self.grid
        self._cols = np.unique(np.linspace(0, grid.width - 1, LATTICE))
        self._rows = np.unique(np.linspace(0, grid.height - 1, LATTICE))
        c, r = np.meshgrid(self._cols + 0.5, self._rows + 0.5)
        half = max(0.5, max(grid.width, grid.height) / 2000)  # long enough to measure, short enough to be straight
        col = self._ground_step((c - half, r), (c + half, r)) / (2 * half)
        row = self._ground_step((c, r - half), (c, r + half)) / (2 * half)
        good = np.isfinite(col).all(0) & np.isfinite(row).all(0)
        if not good.any():
            raise GeoglyphError("The raster lies outside the area where its coordinate system is defined.")
        middle = np.argmin(np.where(good, (c - grid.width / 2) ** 2 + (r - grid.height / 2) ** 2, np.inf))
        for part in (*col, *row):  # corners of a world map can lie outside the world
            part[~good] = part.flat[middle]

        up = np.degrees(np.arctan2(-row[0], -row[1]))
        self.up = float(up.flat[middle])
        if np.abs(_wrap(up - self.up)).max() > MAX_NORTH_SPREAD:
            # Around a pole, north points every way. Measure directions from the top of the picture instead.
            turn = np.radians(up)
            cos, sin = np.cos(turn), np.sin(turn)
            col = np.stack([col[0] * cos - col[1] * sin, col[1] * cos + col[0] * sin])
            row = np.stack([row[0] * cos - row[1] * sin, row[1] * cos + row[0] * sin])
            self.up = 0.0

        self.spacing = float(np.hypot(*col).flat[middle]), float(np.hypot(*row).flat[middle])
        det = col[0] * row[1] - col[1] * row[0]
        self._parts = np.stack([row[1] / det, -col[1] / det, -row[0] / det, col[0] / det])
        center = self._parts.reshape(4, -1)[:, middle]
        even = np.abs(self._parts - center[:, None, None]).max() < 1e-4 * np.abs(center).max()
        self._constant = tuple(float(v) for v in center) if even else None

    def _ground_step(self, start, stop) -> np.ndarray:
        """Meters east and north from one set of pixel coordinates to another.

        Measured through space, which also works across a pole, where longitudes jump.
        """
        step = _geocentric(*self.grid.lonlat(*stop)) - _geocentric(*self.grid.lonlat(*start))
        lon, lat = np.radians(self.grid.lonlat(*((a + b) / 2 for a, b in zip(start, stop))))
        east = np.stack([-np.sin(lon), np.cos(lon), 0 * lon])
        north = np.stack([-np.sin(lat) * np.cos(lon), -np.sin(lat) * np.sin(lon), np.cos(lat)])
        return np.stack([(step * east).sum(axis=0), (step * north).sum(axis=0)])


def _geocentric(lon, lat) -> np.ndarray:
    """X, Y and Z in meters of points on the WGS 84 ellipsoid."""
    lon, lat = np.radians(lon), np.radians(lat)
    e2 = WGS84_F * (2 - WGS84_F)
    n = WGS84_A / np.sqrt(1 - e2 * np.sin(lat) ** 2)
    return np.stack([n * np.cos(lat) * np.cos(lon), n * np.cos(lat) * np.sin(lon), n * (1 - e2) * np.sin(lat)])


def _wrap(degrees):
    """Longitude differences brought into -180 to 180."""
    return (np.asarray(degrees) + 180) % 360 - 180


def _inside(lat):
    """Latitudes kept just off the poles, where a degree of longitude has no length."""
    return np.clip(lat, -89.9999, 89.9999)


def _hat_weights(nodes: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Weights that interpolate linearly between the values at `nodes`, one row for each position."""
    return np.stack([np.interp(at, nodes, unit) for unit in np.eye(len(nodes))], axis=1)
