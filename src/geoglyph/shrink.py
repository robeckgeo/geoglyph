"""Reduces a large raster to preview size strip by strip, with the same result as all at once."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .errors import GeoglyphError


def _bilinear(away: np.ndarray, ratio: float) -> np.ndarray:
    return np.clip(1 - away / ratio, 0, None)


def _cubic(away: np.ndarray, ratio: float) -> np.ndarray:
    x = away / ratio
    return np.where(x < 1, (1.5 * x - 2.5) * x**2 + 1, np.where(x < 2, ((2.5 - 0.5 * x) * x - 4) * x + 2, 0))


def _lanczos(away: np.ndarray, ratio: float) -> np.ndarray:
    x = away / ratio
    return np.where(x < 3, np.sinc(x) * np.sinc(x / 3), 0)


def _average(away: np.ndarray, ratio: float) -> np.ndarray:
    return np.clip((ratio + 1) / 2 - away, 0, 1)


#: Filters by name: how many pixels each reaches to both sides, and the weight of a post at a distance from the
#: center of the pixel. Distances are in posts, `ratio` is the size of a pixel in posts. They are GDAL's filters.
FILTERS: dict[str, tuple[int, Callable[[np.ndarray, float], np.ndarray]]] = {
    "bilinear": (1, _bilinear),
    "cubic": (2, _cubic),
    "lanczos": (3, _lanczos),
    "average": (1, _average),
}
#: Ways to turn many posts into one pixel. "nearest" takes the one post at its center. "mode" is for classes, which take
#: the most frequent one in the pixel. Everything else is "bilinear" then.
RESAMPLING = ("bilinear", "nearest", "cubic", "lanczos", "average", "mode")


@dataclass(frozen=True)
class Block:
    """A run of output rows and the source rows it needs, with the extra ones around them."""

    out_start: int
    out_stop: int
    start: int
    stop: int


class Shrinker:
    """Maps strips of source posts onto an output grid of the same extent.

    With equal sizes nothing is resampled. Otherwise :meth:`mean` weights the posts around each pixel with one of
    the filters, :meth:`nearest` picks the post at each pixel's center, and :meth:`most` the most frequent number in the
    pixel. The default filter is a triangle that reaches to the neighboring pixels, so every post counts. GDAL itself is
    not used, because it copies rows instead of filtering them wherever a strip rounds to the size of its output.

    Attributes:
        identity: The output has the size of the source.
        by_majority: Classes are asked for by :meth:`most` and not by :meth:`nearest`.
    """

    def __init__(self, shape: tuple[int, int], out_shape: tuple[int, int], resampling: str = "bilinear"):
        if resampling not in RESAMPLING:
            raise GeoglyphError(f'There is no resampling "{resampling}". There are: {", ".join(RESAMPLING)}.')
        self.height, self.width = shape
        self.out_height, self.out_width = out_shape
        self.identity = tuple(shape) == tuple(out_shape)
        self.by_majority = resampling == "mode" and not self.identity
        resampling = "bilinear" if resampling == "mode" else resampling
        self.per_row = self.height / self.out_height
        self.reach, _ = FILTERS.get(resampling, (0, None))
        self._row_filter = _weights(self.height, self.out_height, resampling) if self.reach else None
        self._col_filter = _weights(self.width, self.out_width, resampling) if self.reach else None
        self._rows = ((np.arange(self.out_height) + 0.5) * self.per_row).astype(np.intp)
        self._cols = ((np.arange(self.out_width) + 0.5) * self.width / self.out_width).astype(np.intp)

    def blocks(self, posts: int = 2_000_000) -> list[Block]:
        """Splits the output into runs of rows whose source strips hold about `posts` posts each.

        Strips overlap by the reach of the filter. They grow with it, so that most rows are read only once.
        """
        margin = 2 if self.identity else math.ceil(self.reach * self.per_row) + 2
        step = max(1, int(max(16, min(1024, posts // self.width), 4 * margin) / self.per_row))
        out = []
        for first in range(0, self.out_height, step):
            last = min(self.out_height, first + step)
            out.append(
                Block(
                    first,
                    last,
                    max(0, math.floor(first * self.per_row) - margin),
                    min(self.height, math.ceil(last * self.per_row) + margin),
                )
            )
        return out

    def mean(self, strip: np.ndarray, block: Block) -> np.ndarray:
        """The weighted mean around each output pixel, as float32.

        "cubic" and "lanczos" also have weights below 0, so a share can come out a little below 0 or above 1.
        """
        if self.identity or not self.reach:
            return np.asarray(self.nearest(strip, block), dtype=np.float32)
        at, weights = (part[block.out_start : block.out_stop] for part in self._row_filter)
        strip = np.asarray(strip, dtype=np.float32)
        rows = np.matmul(weights[:, None, :], strip[np.clip(at - block.start, 0, len(strip) - 1)])[:, 0]
        at, weights = self._col_filter
        return np.einsum("jk,ijk->ij", weights, rows[:, at])

    def nearest(self, strip: np.ndarray, block: Block) -> np.ndarray:
        """The post at the center of each output pixel."""
        if self.identity:
            return strip[block.out_start - block.start : block.out_stop - block.start]
        return strip[self._rows[block.out_start : block.out_stop] - block.start][:, self._cols]

    def most(self, numbers: np.ndarray, block: Block, valid: np.ndarray | None = None) -> np.ndarray:
        """The most frequent number in each output pixel, for a strip of numbers from 0 to 255.

        A post counts for the pixel that its center lies in, if it is in `valid`. Of several numbers that are equally
        frequent, the one at the center of the pixel is taken, or else the lowest.
        """
        out = self.nearest(numbers, block).copy()
        here = np.flatnonzero(np.bincount(numbers.ravel()))
        place = np.zeros(256, np.intp)
        place[here] = np.arange(here.size)
        cols = (2 * np.arange(self.width) + 1) * self.out_width // (2 * self.width)
        rows = (2 * np.arange(block.start, block.stop) + 1) * self.out_height // (2 * self.height)
        limits = np.searchsorted(rows, np.arange(block.out_start, block.out_stop + 1))
        for row, first, last in zip(out, limits, limits[1:]):
            at = cols * here.size + place[numbers[first:last]]
            at = at.ravel() if valid is None else at[valid[first:last]]
            count = 2 * np.bincount(at, minlength=self.out_width * here.size).reshape(self.out_width, here.size)
            count[np.arange(self.out_width), place[row]] += 1
            row[:] = here[count.argmax(axis=1)]
        return out


def _weights(count: int, out_count: int, resampling: str) -> tuple[np.ndarray, np.ndarray]:
    """For each output position, the source positions under its filter and their weights."""
    reach, weigh = FILTERS[resampling]
    ratio = count / out_count
    center = (np.arange(out_count) + 0.5) * ratio
    at = np.ceil(center - reach * ratio - 0.5).astype(np.intp)[:, None] + np.arange(math.ceil(2 * reach * ratio) + 1)
    weights = weigh(np.abs(at + 0.5 - center[:, None]), ratio)
    weights[(at < 0) | (at >= count)] = 0
    weights /= weights.sum(axis=1, keepdims=True)
    return np.clip(at, 0, count - 1), weights.astype(np.float32)
