"""One band of any georeferenced raster, opened read-only.

The source is never written to, and no statistics are computed on it, so GDAL has no reason to leave an
`.aux.xml` beside it.
"""

from __future__ import annotations

import logging
import os
import re

import numpy as np
from osgeo import gdal, osr

from .errors import GeoglyphError
from .grid import Grid

log = logging.getLogger(__name__)

#: Fill values that rasters use without declaring them. Checked only when a file names no nodata value.
UNDECLARED_VOIDS = (-9999.0, -32767.0, -32768.0, -99999.0, -999999.0)
#: Floating-point values beyond this are fill values, whatever the file declares. Rounding in its metadata
#: often keeps them from equaling the declared one.
HUGE = 1e30

#: Units of length: symbol, meters in one, and the other names found in rasters, in lower case.
LENGTHS = (
    ("m", 1.0, ("meter", "meters", "metre", "metres")),
    ("ft", 0.3048, ("foot", "feet", "international foot")),
    ("ftUS", 1200 / 3937, ("ftus", "us-ft", "sft", "us survey foot", "us survey feet", "foot us")),
    ("dm", 0.1, ("decimeter", "decimeters", "decimetre", "decimetres")),
    ("cm", 0.01, ("centimeter", "centimeters", "centimetre", "centimetres")),
    ("km", 1000.0, ("kilometer", "kilometers", "kilometre", "kilometres")),
)


class Source:
    """A raster band on a north-up grid, with its voids, units and scale worked out.

    Attributes:
        name: File name without its extension, safe to use in another file name.
        grid: Size, geotransform and horizontal coordinate system.
        dtype: NumPy type of the stored values.
        unit: Unit of the values, as a symbol where it is a length, or "".
        has_length_unit: Whether that unit is a length.
        meters: Meters in one unit of the values. 1 when the raster does not say.
        nodata: The declared (or given) nodata value, or None.
    """

    def __init__(
        self,
        path: str | os.PathLike,
        *,
        band: int | None = None,
        nodata: float | None = None,
        srs: str | None = None,
        unit: str | None = None,
        smooth: bool | None = None,
    ):
        """Opens the raster.

        Args:
            path: Any path GDAL can open.
            band: Band number, needed when there is more than one.
            nodata: Replaces the nodata value in the file.
            srs: Replaces the coordinate system in the file, for example "EPSG:4326".
            unit: Replaces the unit in the file, for example "ft".
            smooth: Whether values may be averaged if the grid has to be turned north-up. By default
                floating-point values may, and whole numbers (which can be codes) may not.

        Raises:
            GeoglyphError: The file cannot be opened, has several bands, or is not georeferenced.
        """
        self.path = os.fspath(path)
        self.name = safe_name(os.path.splitext(os.path.basename(self.path))[0])
        try:
            dataset = gdal.OpenEx(self.path, gdal.OF_RASTER | gdal.OF_READONLY | gdal.OF_VERBOSE_ERROR)
        except RuntimeError as error:
            raise GeoglyphError(f"Cannot open {self.path}: {error}") from error
        index = band or _only_band(dataset, self.path)
        if not 1 <= index <= dataset.RasterCount:
            raise GeoglyphError(f"{self.path} has {dataset.RasterCount} band(s), so there is no band {index}.")

        system = _spatial_reference(dataset, srs, self.path)
        vertical = _vertical_unit(system)
        #: Name of the vertical coordinate system, such as "EGM2008 height", or "".
        self.heights = system.GetAttrValue("VERT_CS") or "" if system.IsCompound() else ""
        system = _horizontal(system, self.path)
        # What the file says about its values. A turned copy does not repeat all of it.
        self._original, self._stored = dataset, dataset.GetRasterBand(index)
        if gdal.DataTypeIsComplex(self._stored.DataType):
            raise GeoglyphError(f"{self.path} holds complex numbers, which have no single value to draw.")
        if smooth is None:
            smooth = gdal.GetDataTypeName(self._stored.DataType).startswith("Float")
        turned = _north_up(dataset, index, system, smooth, nodata, self.path)
        self.dataset = dataset if turned is None else turned
        self.band = self._stored if turned is None else turned.GetRasterBand(1)

        self.grid = Grid(self.dataset.RasterXSize, self.dataset.RasterYSize, self.dataset.GetGeoTransform(), system)
        self.dtype = self.band.ReadAsArray(0, 0, 1, 1).dtype
        self.is_integer = np.issubdtype(self.dtype, np.integer)
        self.scale, self.offset = self._stored.GetScale() or 1.0, self._stored.GetOffset() or 0.0
        self.unit = (unit if unit is not None else self._stored.GetUnitType() or vertical).strip()
        self.meters, self.has_length_unit = 1.0, False
        for symbol, meters, names in LENGTHS:
            if self.unit == symbol or self.unit.lower().replace("_", " ") in names:
                self.unit, self.meters, self.has_length_unit = symbol, meters, True

        self.nodata = nodata if nodata is not None else self._stored.GetNoDataValue()
        self._mask = _mask(dataset, self._stored)
        self._guess = self.nodata is None and self._mask is None and np.dtype(self.dtype).kind in "if"
        if turned is not None:
            self._mask = _mask(turned, self.band)
        self._warned = False

    def read(self, start: int, stop: int) -> tuple[np.ndarray, np.ndarray | None]:
        """Stored values of the rows from `start` up to `stop`, and where they are usable (None: everywhere).

        Raises:
            GeoglyphError: The file is damaged there.
        """
        window = 0, start, self.grid.width, stop - start
        try:
            raw = self.band.ReadAsArray(*window)
            empty = None if self._mask is None else self._mask.ReadAsArray(*window) == 0
        except RuntimeError as error:
            raise GeoglyphError(f"Cannot read {self.path}: {error}") from error
        bad = ~(np.abs(raw) < HUGE) if raw.dtype.kind == "f" else np.zeros(raw.shape, bool)
        if self.nodata is not None and (stored := _as_stored(self.nodata, raw.dtype)) is not None:
            bad |= raw == stored
        elif self._guess:
            bad |= self._undeclared_voids(raw)
        if empty is not None:
            bad |= empty
        return raw, ~bad if bad.any() else None

    def physical(self, raw: np.ndarray, valid: np.ndarray | None) -> np.ndarray:
        """Stored values as float32 with scale and offset applied, and 0 in the voids."""
        if self.scale == 1 and self.offset == 0:
            values = raw.astype(np.float32)
        else:
            values = (raw * self.scale + self.offset).astype(np.float32)
        if valid is not None:
            values[~valid] = 0
        return values

    def color_table(self, codes: dict[float, int] | None) -> dict[int, tuple[str, tuple[int, ...]]]:
        """Names and colors that the raster itself holds for the given codes, or nothing.

        They come from its attribute table if that has colors, else from its color table.
        """
        if codes is None:
            return {}
        table, names = self._stored.GetRasterColorTable(), self._stored.GetCategoryNames() or []
        found: dict[int, tuple[str, tuple[int, ...]]] = {}
        named, colored = _attribute_table(self._stored)
        for code in sorted(codes):
            color = colored.get(code)
            if color is None and table is not None and 0 <= code < table.GetCount():
                color = tuple(table.GetColorEntry(int(code)))
            if color is not None:
                name = named.get(code) or (names[int(code)] if 0 <= code < len(names) else "")
                found[int(code)] = (name.strip() or f"Value {int(code)}", color)
        return found

    def _undeclared_voids(self, raw: np.ndarray) -> np.ndarray:
        found = np.zeros(raw.shape, bool)
        if not (raw <= max(UNDECLARED_VOIDS)).any():
            return found
        for value in UNDECLARED_VOIDS:
            stored = _as_stored(value, raw.dtype)
            if stored is not None:
                found |= raw == stored
        if found.any() and not self._warned:
            self._warned = True
            log.warning(
                "%s declares no nodata value. Posts at %g are taken as voids; name another with nodata.",
                self.name,
                raw[found][0],
            )
        return found


def safe_name(name: str) -> str:
    """A name without the characters that file systems or links give a meaning of their own."""
    return re.sub(r'[<>:"/\\|?*%#]+', "_", name).strip("_ ")


def _attribute_table(band: gdal.Band) -> tuple[dict[float, str], dict[float, tuple[int, ...]]]:
    """Names and colors by code from a raster attribute table."""
    table = band.GetDefaultRAT()
    if table is None:
        return {}, {}
    columns = {table.GetUsageOfCol(i): i for i in reversed(range(table.GetColumnCount()))}
    code = next((columns[u] for u in (gdal.GFU_MinMax, gdal.GFU_Min) if u in columns), None)
    if code is None:
        return {}, {}
    rows = range(table.GetRowCount())
    codes = [table.GetValueAsDouble(row, code) for row in rows]
    name = columns.get(gdal.GFU_Name)
    names = {} if name is None else {codes[row]: table.GetValueAsString(row, name) for row in rows}
    parts = [columns.get(u) for u in (gdal.GFU_Red, gdal.GFU_Green, gdal.GFU_Blue)]
    if None in parts:
        return names, {}
    scale = 255 if all(table.GetTypeOfCol(p) == gdal.GFT_Real for p in parts) else 1  # some tables count from 0 to 1
    colors = {codes[row]: tuple(round(table.GetValueAsDouble(row, p) * scale) for p in parts) for row in rows}
    return names, colors


def _alpha_bands(dataset: gdal.Dataset) -> list[int]:
    bands = range(1, dataset.RasterCount + 1)
    return [i for i in bands if dataset.GetRasterBand(i).GetColorInterpretation() == gdal.GCI_AlphaBand]


def _mask(dataset: gdal.Dataset, band: gdal.Band) -> gdal.Band | None:
    """The band that is 0 where the raster is empty. GDAL names an alpha band itself only if it holds bytes."""
    if alpha := _alpha_bands(dataset):
        return dataset.GetRasterBand(alpha[-1])
    return band.GetMaskBand() if band.GetMaskFlags() & gdal.GMF_PER_DATASET else None


def _only_band(dataset: gdal.Dataset, path: str) -> int:
    """The one band that holds data. An alpha band beside it is its mask."""
    if dataset.RasterCount == 0:
        parts = [name for name, _ in dataset.GetSubDatasets()]
        hint = " Open one of its parts instead: " + ", ".join(parts[:8]) if parts else ""
        raise GeoglyphError(f"{path} holds no raster band.{hint}")
    data = sorted(set(range(1, dataset.RasterCount + 1)) - set(_alpha_bands(dataset)))
    if len(data) != 1:
        raise GeoglyphError(f"{path} has {len(data)} bands. Choose one with band (--band).")
    return data[0]


def _spatial_reference(dataset: gdal.Dataset, given: str | None, path: str) -> osr.SpatialReference:
    if given:
        system = osr.SpatialReference()
        try:
            system.SetFromUserInput(given)
        except RuntimeError as error:
            raise GeoglyphError(f'"{given}" is not a coordinate system PROJ knows: {error}') from error
    else:
        system = dataset.GetSpatialRef() or dataset.GetGCPSpatialRef()
        if system is None:
            raise GeoglyphError(f"{path} has no coordinate system. Name it with srs (--srs EPSG:4326, for example).")
        system = system.Clone()
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return system


def _vertical_unit(system: osr.SpatialReference) -> str:
    """The unit of the vertical part of a compound coordinate system, as a symbol in LENGTHS."""
    if not system.IsCompound():
        return ""
    factor = system.GetTargetLinearUnits("VERT_CS")
    return next((symbol for symbol, meters, _ in LENGTHS if abs(meters - factor) < 1e-9), "")


def _horizontal(system: osr.SpatialReference, path: str) -> osr.SpatialReference:
    if system.IsCompound():
        system.StripVertical()
    system.DemoteTo2D(None)
    if not (system.IsGeographic() or system.IsProjected()):
        raise GeoglyphError(f"{path} uses a local coordinate system, which has no place on the globe.")
    return system


def _north_up(
    dataset: gdal.Dataset, index: int, system: osr.SpatialReference, smooth: bool, nodata: float | None, path: str
) -> gdal.Dataset | None:
    """A virtual north-up copy, if the grid is turned, mirrored or tied by control points.

    Its first band holds the values, its second is 0 where there are none.
    """
    transform = dataset.GetGeoTransform(can_return_null=True)
    if transform is None and not dataset.GetGCPCount():
        raise GeoglyphError(f"{path} is not georeferenced.")
    if transform is not None and transform[2] == transform[4] == 0 and transform[1] > 0 > transform[5]:
        return None
    log.info("%s is not north-up. It is turned with %s sampling.", path, "bilinear" if smooth else "nearest")
    wkt = system.ExportToWkt()
    return gdal.Warp(
        "",
        dataset,
        format="VRT",
        srcBands=[index],
        dstBands=[1],
        srcSRS=wkt,
        dstSRS=wkt,
        srcNodata=nodata,
        resampleAlg="bilinear" if smooth else "near",
        dstAlpha=True,
        errorThreshold=0,
    )


def _as_stored(value: float, dtype: np.dtype):
    """A number as the raster's type holds it, or None if the type cannot."""
    if not np.isfinite(value):
        return None
    if dtype.kind == "f":
        with np.errstate(over="ignore"):
            return dtype.type(value)
    info = np.iinfo(dtype)
    return dtype.type(int(value)) if value == int(value) and info.min <= value <= info.max else None
