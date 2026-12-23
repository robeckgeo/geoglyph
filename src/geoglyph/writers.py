"""Writes finished pictures: PNG, JPEG, WEBP, GeoTIFF and cloud-optimized GeoTIFF.

A file appears under its final name only when it is complete.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from osgeo import gdal

from .color import RGBA
from .errors import GeoglyphError
from .grid import Grid


@dataclass(frozen=True)
class Format:
    """What a file format can hold.

    Attributes:
        driver: GDAL's name for it.
        suffix: File name extension.
        alpha: Pixels can be transparent.
        table: Pixels can be numbers in a color table, which keeps class colors exact and files small.
        placed: The file itself says where it lies.
        world: Extension of its world file.
        limit: Largest width and height.
    """

    driver: str
    suffix: str
    alpha: bool = True
    table: bool = False
    placed: bool = False
    world: str = ""
    limit: int = 0


FORMATS = {
    "png": Format("PNG", ".png", table=True, world=".pgw"),
    "jpg": Format("JPEG", ".jpg", alpha=False, world=".jgw", limit=65500),
    "webp": Format("WEBP", ".webp", world=".wld", limit=16383),
    "tif": Format("GTiff", ".tif", table=True, placed=True),
    "cog": Format("COG", ".tif", table=True, placed=True),
}


class Canvas:
    """A picture in the making: in memory, or in a temporary file for a full-resolution one.

    Args:
        grid: The grid of the picture.
        fmt: The format it is meant for.
        table: The color table of a picture made of numbers, or None.
        clear: The number that is transparent in such a picture.
        alpha: Whether parts of the picture can be transparent.
        folder: Where to keep a temporary file. None keeps the picture in memory.
        overviews: How those of a cloud-optimized GeoTIFF are made. Numbers of a table need "nearest" or "mode".
        lossless: Keep every color as it is where the format can. Otherwise files are smaller and change it a little.
    """

    def __init__(
        self,
        grid: Grid,
        fmt: Format,
        table: list[RGBA] | None,
        clear: int,
        alpha: bool,
        folder: Path | None = None,
        overviews: str = "nearest",
        lossless: bool = True,
    ):
        if fmt.limit and max(grid.width, grid.height) > fmt.limit:
            raise GeoglyphError(f"{fmt.driver} files end at {fmt.limit} pixels. Use png, tif or cog.")
        self.grid, self.fmt, self.alpha = grid, fmt, alpha
        self.overviews, self.lossless = overviews, lossless
        self.colors = None if table is None else np.array(table, np.uint8)
        self.numbered = table is not None and fmt.table
        bands = 1 if self.numbered else 4 if alpha and fmt.alpha else 3
        self._path = None
        if folder is None:
            self.dataset = gdal.GetDriverByName("MEM").Create("", grid.width, grid.height, bands, gdal.GDT_Byte)
        else:
            handle, self._path = tempfile.mkstemp(prefix=".geoglyph-", suffix=".tif", dir=folder)
            os.close(handle)
            # Uncompressed is fastest and sparse costs nothing for clear areas.
            self.dataset = gdal.GetDriverByName("GTiff").Create(
                self._path, grid.width, grid.height, bands, gdal.GDT_Byte,
                ["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "BIGTIFF=IF_SAFER", "SPARSE_OK=TRUE",
                 f"INTERLEAVE={'PIXEL' if bands > 1 else 'BAND'}"],
            )  # fmt: skip
        if self.numbered:
            colors = gdal.ColorTable()
            # A GeoTIFF table has no transparency. There, all clear classes share the nodata number.
            for number, color in enumerate(table):
                colors.SetColorEntry(number, tuple(color))
            band = self.dataset.GetRasterBand(1)
            band.SetColorTable(colors)
            band.SetColorInterpretation(gdal.GCI_PaletteIndex)
            self._merge = [n for n, color in enumerate(table) if color[3] == 0] if fmt.placed else []
            self._clear = clear
            if fmt.placed and alpha:
                band.SetNoDataValue(clear)
        else:
            for i, part in enumerate((gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand, gdal.GCI_AlphaBand)):
                if i < bands:
                    self.dataset.GetRasterBand(i + 1).SetColorInterpretation(part)

    def fit(self, picture: np.ndarray) -> np.ndarray:
        """Painted rows in the bands of this canvas. Runs in worker threads."""
        if self.numbered:
            if self._merge:
                hidden = np.zeros(256, bool)
                hidden[self._merge] = True
                picture = np.where(hidden[picture], np.uint8(self._clear), picture)
            return picture[None]
        if self.colors is not None:
            picture = np.moveaxis(self.colors[picture], -1, 0)
        if not self.alpha:
            return picture[:3]
        if self.fmt.alpha:
            return picture
        share = picture[3].astype(np.float32) / 255
        return (picture[:3] * share + 255 * (1 - share) + 0.5).astype(np.uint8)

    def put(self, start: int, picture: np.ndarray) -> None:
        """Places rows that went through :meth:`fit`."""
        self.dataset.WriteArray(picture, 0, start)

    def save(self, path: Path, *, texts: Mapping[str, str], place: bool = False) -> None:
        """Writes the picture.

        Args:
            path: Final file name.
            texts: Title, description and further metadata.
            place: Also write an `.aux.xml` with the position, for a format that cannot hold it.
        """
        fmt = self.fmt
        driver = gdal.GetDriverByName(fmt.driver)
        if driver is None:
            raise GeoglyphError(f"This GDAL cannot write {fmt.driver} files.")
        part = path.with_name(f".{path.stem}.part{path.suffix}")
        try:
            if fmt.placed or place:
                self.dataset.SetSpatialRef(self.grid.srs)
                self.dataset.SetGeoTransform(self.grid.transform)
            if fmt.placed:
                names = {"title": "TIFFTAG_DOCUMENTNAME", "description": "TIFFTAG_IMAGEDESCRIPTION",
                         "software": "TIFFTAG_SOFTWARE"}  # fmt: skip
                self.dataset.SetMetadata({names.get(key, key): value for key, value in texts.items()})
            self.dataset.FlushCache()
            with gdal.config_options({"GDAL_PAM_ENABLED": "YES" if place else "NO"}, thread_local=True):
                copy = driver.CreateCopy(str(part), self.dataset, strict=0, options=self._options(texts))
                copy = None  # noqa: F841 - closes the file
            move_into_place(part, path)
            aux, aux_part = Path(f"{path}.aux.xml"), Path(f"{part}.aux.xml")
            if place:
                move_into_place(aux_part, aux)
            else:
                aux.unlink(missing_ok=True)  # one left from an earlier run would no longer fit
        except RuntimeError as error:
            raise GeoglyphError(f"Cannot write {path}: {str(error).strip()}") from error
        finally:
            for left in (part, Path(f"{part}.aux.xml")):
                with contextlib.suppress(OSError):  # an error above matters more than one here
                    left.unlink(missing_ok=True)

    def _options(self, texts: Mapping[str, str]) -> list[str]:
        name = self.fmt.driver
        comment = " | ".join(texts[key] for key in ("title", "classification") if texts.get(key))
        if name == "PNG":
            return ["ZLEVEL=6"] + ([f"DESCRIPTION={comment}"] if comment else [])
        if name == "JPEG":
            return ["QUALITY=90"] + ([f"COMMENT={comment}"] if comment else [])
        if name == "WEBP":
            return ["LOSSLESS=YES"] if self.lossless else ["QUALITY=90"]
        options = ["BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"]
        if name == "COG":
            # JPEG keeps a yes-or-no mask. That is all a full-resolution picture has: a post shows or it does not.
            lossy = not self.lossless and (self._path is not None or not self.alpha)
            options += [f"OVERVIEW_RESAMPLING={self.overviews.upper()}"]
            return options + (["COMPRESS=JPEG", "QUALITY=90"] if lossy else ["COMPRESS=DEFLATE"])
        options += ["TILED=YES", "COMPRESS=DEFLATE"]
        return options + ([] if self.numbered else ["PREDICTOR=2"])

    def close(self) -> None:
        """Lets go of the picture and removes the temporary file."""
        self.dataset = None
        if self._path is not None:
            Path(self._path).unlink(missing_ok=True)
            self._path = None


def move_into_place(part: Path, path: Path) -> None:
    """Gives a finished file its name, in the place of an older file if there is one.

    Windows does not allow that while another program has the older one open.
    """
    try:
        os.replace(part, path)
    except OSError as error:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        hint = " Another program may have it open." if os.path.exists(path) else ""
        raise GeoglyphError(f"Cannot write {path}: {error.strerror}.{hint}") from error


def write_text(path: Path, text: str) -> None:
    """Writes a text file in one step."""
    write_bytes(path, text.encode("utf-8"))


def write_bytes(path: Path, data: bytes) -> None:
    """Writes a file in one step."""
    part = path.with_name(f".{path.name}.part")
    part.write_bytes(data)
    move_into_place(part, path)


def world_file(grid: Grid) -> str:
    """The six lines that place a picture for programs that read world files."""
    x0, dx, _, y0, _, dy = grid.transform
    return "".join(f"{value:.12f}\n" for value in (dx, 0, 0, dy, x0 + dx / 2, y0 + dy / 2))
