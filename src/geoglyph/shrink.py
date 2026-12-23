"""Reduces a large raster to preview size strip by strip, with the same result as all at once."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Block:
    """A run of output rows and the source rows it needs, with the extra ones around them."""

    out_start: int
    out_stop: int
    start: int
    stop: int


class Shrinker:
    """Maps strips of source posts onto an output grid of the same extent.

    With equal sizes nothing is resampled. Otherwise :meth:`mean` weights the posts around each pixel with
    a triangle that reaches to the neighboring pixels, so every post counts, and :meth:`nearest` picks the
    post at each pixel's center. The triangle is GDAL's bilinear filter. GDAL itself is not used, because it
    copies rows instead of filtering them wherever a strip rounds to the size of its output.
    """

    def __init__(self, shape: tuple[int, int], out_shape: tuple[int, int]):
        self.height, self.width = shape
        self.out_height, self.out_width = out_shape
        self.identity = tuple(shape) == tuple(out_shape)
        self.per_row = self.height / self.out_height
        self._row_filter = _triangle(self.height, self.out_height)
        self._col_filter = _triangle(self.width, self.out_width)
        self._rows = ((np.arange(self.out_height) + 0.5) * self.per_row).astype(np.intp)
        self._cols = ((np.arange(self.out_width) + 0.5) * self.width / self.out_width).astype(np.intp)

    def blocks(self, posts: int = 2_000_000) -> list[Block]:
        """Splits the output into runs of rows whose source strips hold about `posts` posts each.

        Strips overlap by the reach of the filter. They grow with it, so that most rows are read only once.
        """
        margin = 2 if self.identity else math.ceil(self.per_row) + 2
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
        """The weighted mean around each output pixel, as float32."""
        if self.identity:
            return np.asarray(strip[block.out_start - block.start : block.out_stop - block.start], dtype=np.float32)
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


def _triangle(count: int, out_count: int) -> tuple[np.ndarray, np.ndarray]:
    """For each output position, the source positions under its triangle and their weights."""
    ratio = count / out_count
    center = (np.arange(out_count) + 0.5) * ratio
    at = np.ceil(center - ratio - 0.5).astype(np.intp)[:, None] + np.arange(math.ceil(2 * ratio) + 1)
    weights = np.clip(1 - np.abs(at + 0.5 - center[:, None]) / ratio, 0, None)
    weights[(at < 0) | (at >= count)] = 0
    weights /= weights.sum(axis=1, keepdims=True)
    return np.clip(at, 0, count - 1), weights.astype(np.float32)
