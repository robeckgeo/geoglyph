"""Small rasters to test with, written the way real ones are."""

from pathlib import Path

import numpy as np
import pytest
from osgeo import gdal, gdal_array, osr

gdal.UseExceptions()

ARC_SECOND = 1 / 3600


@pytest.fixture
def make_raster(tmp_path):
    """A function that writes an array as a GeoTIFF and returns its path."""

    def make(
        array,
        name="raster.tif",
        *,
        west=-122.6,
        north=48.4,
        pixel=ARC_SECOND,
        srs="EPSG:4326",
        transform=None,
        nodata=None,
        colors=None,
        scale=None,
        offset=None,
        unit=None,
        alpha=None,
        mask=None,
    ) -> Path:
        array = np.asarray(array)
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        bands = [array] if array.ndim == 2 else list(array)
        if alpha is not None:
            bands.append(alpha)
        kind = gdal_array.NumericTypeCodeToGDALTypeCode(array.dtype)
        options = ["ALPHA=YES"] if alpha is not None else []
        dataset = gdal.GetDriverByName("GTiff").Create(
            str(path), array.shape[-1], array.shape[-2], len(bands), kind, options
        )
        if transform is None:
            transform = (west, pixel, 0, north, 0, -pixel)
        dataset.SetGeoTransform(transform)
        if srs:
            system = osr.SpatialReference()
            system.SetFromUserInput(srs)
            dataset.SetSpatialRef(system)
        for i, data in enumerate(bands, 1):
            band = dataset.GetRasterBand(i)
            if nodata is not None:
                band.SetNoDataValue(nodata)
            if scale is not None:
                band.SetScale(scale)
            if offset is not None:
                band.SetOffset(offset)
            if unit is not None:
                band.SetUnitType(unit)
            if colors is not None:
                table = gdal.ColorTable()
                for code, color in colors.items():
                    table.SetColorEntry(code, color)
                band.SetColorTable(table)
            band.WriteArray(data)
        if mask is not None:
            with gdal.config_options({"GDAL_TIFF_INTERNAL_MASK": "YES"}):
                dataset.CreateMaskBand(gdal.GMF_PER_DATASET)
                dataset.GetRasterBand(1).GetMaskBand().WriteArray(np.where(mask, 255, 0).astype(np.uint8))
        dataset = None
        return path

    return make


@pytest.fixture
def hills():
    """A function that makes smooth, rough-enough terrain: heights in meters, float32."""

    def make(rows=120, cols=100, base=300.0, relief=200.0, seed=1):
        rng = np.random.default_rng(seed)
        y, x = np.mgrid[0:rows, 0:cols].astype(float)
        z = np.zeros((rows, cols))
        for _ in range(12):
            length = rng.uniform(8, 60)
            angle, phase = rng.uniform(0, 2 * np.pi, 2)
            z += length * np.sin(2 * np.pi * (x * np.cos(angle) + y * np.sin(angle)) / length + phase)
        return (base + relief * z / np.abs(z).max()).astype(np.float32)

    return make


def read(path) -> np.ndarray:
    """All bands of a raster as (bands, rows, columns), color tables looked up."""
    dataset = gdal.Open(str(path))
    array = dataset.ReadAsArray()
    if array.ndim == 2:
        table = dataset.GetRasterBand(1).GetRasterColorTable()
        if table is None:
            return array[None]
        colors = np.array([table.GetColorEntry(i) for i in range(table.GetCount())] + [(0, 0, 0, 0)] * 256, np.uint8)
        return np.moveaxis(colors[array], -1, 0)
    return array


def colors_in(path) -> set[tuple[int, ...]]:
    """The different colors of the pixels that are not clear, without alpha."""
    pixels = read(path).reshape(-1, read(path)[0].size)
    if len(pixels) == 4:
        pixels = pixels[:, pixels[3] > 0]
    return {tuple(int(v) for v in color) for color in np.unique(pixels[:3].T, axis=0)}
