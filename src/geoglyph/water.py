"""Which posts are water: the sea, so that dry land below sea level is not painted blue, and a mask of your own.

A height at or below sea level can be sea, a polder or the Dead Sea shore. The world ocean mask that ships
with the package decides. It is made from public 1:10 million coastlines and simplified to about 1 km,
so a post counts as inside when it lies in the mask or within that distance of it. Inlets too narrow
for the mask are found by their surface: water that a producer has flattened to exactly 0 m.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from importlib import resources

import numpy as np
from osgeo import gdal, ogr, osr

from .errors import GeoglyphError
from .grid import Grid, wgs84

log = logging.getLogger(__name__)

#: How far the built-in mask can be off, in degrees: the tolerance it was simplified with.
REACH = 0.01


class WaterMask:
    """Water polygons, or a raster in which some values mean water, read on the grid of a source.

    Attributes:
        built_in: Whether this is the world ocean mask of the package.
        touches: Whether any water lies within the grid.
    """

    def __init__(
        self,
        grid: Grid,
        path: str | os.PathLike | None = None,
        *,
        values: Iterable[float] = (),
        value_range: tuple[float, float] | None = None,
        layer: str | None = None,
    ):
        """Loads the part of the mask that covers a grid.

        Args:
            grid: The grid to read the mask on.
            path: A vector or raster file. None means the built-in world ocean mask.
            values: Values that mean water in a raster.
            value_range: The lowest and the highest of a range of values that mean water in a raster. Without
                values and a range, everything but 0 is water.
            layer: The layer of polygons to use, for a file with several.
        """
        self.grid = grid
        self.built_in = path is None
        self._raster = self._polygons = None
        self._shifts = [0.0]
        self._values, self._range = tuple(values), value_range
        if value_range is not None and value_range[0] > value_range[1]:
            raise GeoglyphError(
                "A range of water values must go from low to high, not from {:g} to {:g}.".format(*value_range)
            )
        if path is None:
            # Opened from memory: a GeoPackage must be locked to be read, which some network drives refuse.
            file = f"/vsimem/geoglyph-{id(self)}.gpkg"
            gdal.FileFromMemBuffer(file, (resources.files(__package__) / "data" / "world_oceans.gpkg").read_bytes())
            try:
                oceans = gdal.OpenEx(file, gdal.OF_VECTOR)
                self._load_polygons(oceans.GetLayer(0), REACH)
                del oceans
            finally:
                gdal.Unlink(file)
        else:
            self._open(os.fspath(path), layer)

    def _open(self, path: str, layer: str | None) -> None:
        try:
            dataset = gdal.OpenEx(path, gdal.OF_VECTOR | gdal.OF_RASTER | gdal.OF_VERBOSE_ERROR)
        except RuntimeError as error:
            raise GeoglyphError(f"Cannot open the water mask {path}: {error}") from error
        if dataset.RasterCount and layer is None:
            band = dataset.GetRasterBand(1)
            self._scale, self._offset = band.GetScale() or 1.0, band.GetOffset() or 0.0
            x0, dx, _, y0, _, dy = self.grid.transform
            try:
                self._raster = gdal.Warp(
                    "",
                    dataset,
                    format="VRT",
                    srcBands=[1],
                    dstBands=[1],
                    dstSRS=self.grid.srs.ExportToWkt(),
                    outputBounds=(x0, y0 + self.grid.height * dy, x0 + self.grid.width * dx, y0),
                    width=self.grid.width,
                    height=self.grid.height,
                    resampleAlg="near",
                    dstAlpha=True,
                )
            except RuntimeError as error:
                raise GeoglyphError(f"Cannot lay the water mask {path} over the raster: {error}") from error
            self.touches = True
        elif self._values or self._range is not None:
            raise GeoglyphError(f"{path}: values that mean water are for a raster, not for a layer of polygons.")
        else:
            self._load_polygons(_polygon_layer(dataset, path, layer), 0.0)

    def _load_polygons(self, layer: ogr.Layer, reach: float) -> None:
        """Copies the polygons around the grid into memory, in the grid's coordinate system."""
        system = (layer.GetSpatialRef() or wgs84()).Clone()
        system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        window = _window_in(self.grid, system, margin=2 * reach)
        layer.SetSpatialFilterRect(*window)
        box = _rectangle(*window)
        to_grid = None if system.IsSame(self.grid.srs) else osr.CoordinateTransformation(system, self.grid.srs)

        name = "MEM" if int(gdal.VersionInfo()) >= 3110000 else "Memory"
        self._polygons = ogr.GetDriverByName(name).CreateDataSource("water")
        target = self._polygons.CreateLayer("water", self.grid.srs, ogr.wkbUnknown)
        for feature in layer:
            shape = feature.GetGeometryRef()
            if shape is None:
                continue
            shape = (shape if shape.IsValid() else shape.MakeValid()).Intersection(box)
            if shape is None or shape.IsEmpty():
                continue
            if reach:
                shape = shape.Buffer(reach)
            if to_grid is not None and (shape := _transformed(shape, to_grid, system, window)) is None:
                continue
            piece = ogr.Feature(target.GetLayerDefn())
            piece.SetGeometry(shape)
            target.CreateFeature(piece)
        self.touches = target.GetFeatureCount() > 0
        if self.grid.is_geographic:  # a grid may count its longitudes past 180
            x0, dx = self.grid.transform[:2]
            turn = 360 / self.grid._degree
            ends = x0, x0 + self.grid.width * dx
            self._shifts = [s for s in (0.0, -turn, turn) if ends[0] + s < turn / 2 and ends[1] + s > -turn / 2]

    def read(self, start: int, stop: int) -> np.ndarray:
        """True at the water posts of the rows from `start` up to `stop`."""
        part = self.grid.rows(start, stop)
        if self._raster is not None:
            size = 0, start, part.width, part.height
            covered = self._raster.GetRasterBand(2).ReadAsArray(*size) != 0
            return covered & self._means_water(self._raster.GetRasterBand(1).ReadAsArray(*size))
        found = np.zeros((part.height, part.width), bool)
        for shift in self._shifts:
            canvas = gdal.GetDriverByName("MEM").Create("", part.width, part.height, 1, gdal.GDT_Byte)
            x0, *rest = part.transform
            canvas.SetGeoTransform((x0 + shift, *rest))
            canvas.SetSpatialRef(part.srs)
            gdal.RasterizeLayer(canvas, [1], self._polygons.GetLayer(0), burn_values=[1])
            found |= canvas.ReadAsArray() != 0
        return found

    def _means_water(self, values: np.ndarray) -> np.ndarray:
        """True at the values of a raster that mean water."""
        if not self._values and self._range is None:
            return (values != 0) & (values == values)  # NaN is not equal to itself
        if (self._scale, self._offset) != (1, 0):
            values = (values * self._scale + self._offset).astype(np.float32)
        # In the precision of the raster: 0.1 in a Float32 raster is not quite the 0.1 of the command line.
        exact = values.dtype if values.dtype.kind == "f" else np.float64
        water = np.isin(values, np.array(self._values, exact))
        if self._range is not None:
            low, high = np.array(self._range, exact)
            water |= (values >= low) & (values <= high)
        return water


def _polygon_layer(dataset: gdal.Dataset, path: str, name: str | None) -> ogr.Layer:
    """The layer of polygons in a file: the only one, or the one with this name."""
    layers = [dataset.GetLayer(i) for i in range(dataset.GetLayerCount())]
    areas = (ogr.wkbPolygon, ogr.wkbMultiPolygon, ogr.wkbCurvePolygon, ogr.wkbMultiSurface, ogr.wkbUnknown,
             ogr.wkbGeometryCollection)  # fmt: skip
    found = {layer.GetName(): layer for layer in layers if ogr.GT_Flatten(layer.GetGeomType()) in areas}
    if name is not None and name in found:
        return found[name]
    if name is None and len(found) == 1:
        return next(iter(found.values()))
    if not found:
        raise GeoglyphError(f"The water mask {path} holds no polygons.")
    names = ", ".join(f'"{each}"' for each in found)
    if name is not None:
        raise GeoglyphError(f'The water mask {path} has no layer of polygons named "{name}". It has: {names}.')
    raise GeoglyphError(f"The water mask {path} has several layers of polygons. Name one as the water layer: {names}.")


def find_sea(
    z: np.ndarray, valid: np.ndarray | None, inside: np.ndarray, sea_level: float, flattened: bool, whole: bool
) -> np.ndarray:
    """The sea posts among heights in meters.

    Args:
        z: Heights in meters.
        valid: True where a height is usable, or None if all are.
        inside: True where the mask says ocean.
        sea_level: The highest height that can be sea.
        flattened: Also take level water at exactly 0 m outside the mask, if that is not above the sea level.
        whole: Heights are whole meters, where neighbors at 0 m can be dry land. Asks for more of them.
    """
    sea = (z <= sea_level) & inside
    if flattened and sea_level >= 0:
        sea |= _level_at_zero(z, whole)
    return sea if valid is None else sea & valid


def _level_at_zero(z: np.ndarray, whole: bool) -> np.ndarray:
    """Posts at exactly 0 m that are part of a level surface, not a hillside passing through 0."""
    zero = z == 0
    if not zero.any():
        return zero
    p = np.pad(zero, 1).astype(np.uint8)
    rows = p[:, :-2] + p[:, 1:-1] + p[:, 2:]
    count = rows[:-2] + rows[1:-1] + rows[2:]  # the post itself and its eight neighbors
    if not whole:
        return zero & (count >= 3)
    p = np.pad(count == 9, 1)
    rows = p[:, :-2] | p[:, 1:-1] | p[:, 2:]
    return zero & (rows[:-2] | rows[1:-1] | rows[2:])


def _window_in(grid: Grid, system: osr.SpatialReference, margin: float) -> tuple[float, float, float, float]:
    """The extent of a grid in another coordinate system: smallest x, smallest y, largest x, largest y."""
    if system.IsGeographic():
        west, south, east, north = grid.bounds()
        if west < -180 or east > 180:
            west, east = -180.0, 180.0
        margin += 0.1
        return west - margin, south - margin, east + margin, north + margin
    x0, dx, _, y0, _, dy = grid.transform
    to_system = osr.CoordinateTransformation(grid.srs, system)
    left, bottom, right, top = to_system.TransformBounds(x0, y0 + grid.height * dy, x0 + grid.width * dx, y0, 21)
    pad = 0.01 * max(right - left, top - bottom)
    return left - pad, bottom - pad, right + pad, top + pad


def _transformed(shape: ogr.Geometry, to_grid, system: osr.SpatialReference, window) -> ogr.Geometry | None:
    """A shape in another coordinate system, or None if no part of it exists there."""
    if system.IsGeographic():  # widened, it can reach past a pole or the date line
        shape = shape.Intersection(_rectangle(-180, -90, 180, 90))
    left, bottom, right, top = window
    shape.Segmentize(max(right - left, top - bottom) / 100)  # long edges are not straight in the new system
    with gdal.config_options({"OGR_ENABLE_PARTIAL_REPROJECTION": "YES"}, thread_local=True), gdal.quiet_errors():
        try:
            shape.Transform(to_grid)
        except RuntimeError:
            return None
    return shape


def _rectangle(left: float, bottom: float, right: float, top: float) -> ogr.Geometry:
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((left, bottom), (right, bottom), (right, top), (left, top), (left, bottom)):
        ring.AddPoint_2D(x, y)
    box = ogr.Geometry(ogr.wkbPolygon)
    box.AddGeometry(ring)
    return box
