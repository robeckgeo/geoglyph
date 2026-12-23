"""Works through a raster in strips: one thread reads, the others compute, results come back in order.

A strip knows how to derive slope, shading and sea from its heights, and does each once however many
styles ask. Memory use depends on the width of the raster, not on its size.
"""

from __future__ import annotations

import math
import os
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np

from .env import gdal_env
from .grid import Grid
from .shrink import Block, Shrinker
from .source import Source
from .terrain import aspect_degrees, gradients, hillshade, igor_shade, slope_degrees
from .water import WaterMask, find_sea

THREADS = min(4, os.cpu_count() or 1)
#: Posts in memory at a time, over all strips being worked on. At about 30 bytes each this is some 1.5 GB.
POSTS_AT_ONCE = 50_000_000
#: Ground that rises less than this (0.01 degrees) faces no direction. Rounded heights would make one up.
LEVEL = math.tan(math.radians(0.01))
#: More different values than this and a raster does not hold classes.
MAX_CODES = 256


@dataclass(frozen=True)
class Light:
    """Where the light comes from, in degrees, and how much heights are exaggerated for shading."""

    azimuth: float = 315.0
    altitude: float = 45.0
    z_factor: float = 1.0

    def shade(self, name: str, east: np.ndarray, north: np.ndarray) -> np.ndarray:
        """One of the shadings a style can name, 0 to 255."""
        if name == "hillshade":
            return hillshade(east, north, self.azimuth, self.altitude, self.z_factor)
        soft = igor_shade(east, north, self.azimuth, self.z_factor)
        return soft if name == "igor" else soft * soft / 255

    def level_ground(self, name: str) -> float:
        """The same shading on level ground."""
        return 1 + 254 * math.sin(math.radians(self.altitude)) if name == "hillshade" else 255.0


@dataclass(frozen=True)
class Waters:
    """Where to look for water.

    Attributes:
        ocean: Where posts at or below sea level are sea. None if the raster touches no ocean.
        sea_level: The highest height that can be sea, in meters.
        own: Water from a mask of the user, at any height, or None.
    """

    ocean: WaterMask | None = None
    sea_level: float = 0.0
    own: WaterMask | None = None


def ground_gradient(z: np.ndarray, valid: np.ndarray | None, grid: Grid, start: int, stop: int):
    """Rise in meters per meter toward the east and the north, for rows `start` up to `stop` of a grid."""
    d_col, d_row = gradients(z, valid)
    east_col, east_row, north_col, north_row = grid.frame.inverse(start, stop)
    if isinstance(east_row, float) and east_row == north_col == 0:
        return d_col * east_col, d_row * north_row
    return d_col * east_col + d_row * east_row, d_col * north_col + d_row * north_row


def facing(east: np.ndarray, north: np.ndarray) -> np.ndarray:
    """Aspect in degrees, and -1 on level ground."""
    return np.where(np.hypot(east, north) < LEVEL, np.float32(-1), aspect_degrees(east, north))


@dataclass
class Strip:
    """The source rows behind one block of output rows, with everything that can be derived from them."""

    source: Source
    shrinker: Shrinker
    block: Block
    raw: np.ndarray
    valid: np.ndarray | None
    light: Light
    sea_level: float = 0.0
    in_ocean: np.ndarray | None = None
    flattened_is_sea: bool = False
    own_water: np.ndarray | None = None
    _means: dict[str, np.ndarray] = field(default_factory=dict)
    _sea: dict[str, np.ndarray | None] = field(default_factory=dict)
    _sea_shares: dict[str, np.ndarray | None] = field(default_factory=dict)

    @cached_property
    def values(self) -> np.ndarray:
        """Values in the raster's own unit, with 0 in the voids."""
        return self.source.physical(self.raw, self.valid)

    @cached_property
    def elevation(self) -> np.ndarray:
        """Heights in meters, with 0 in the voids."""
        return self.values if self.source.meters == 1 else self.values * np.float32(self.source.meters)

    @cached_property
    def _gradient(self) -> tuple[np.ndarray, np.ndarray]:
        return ground_gradient(self.elevation, self.valid, self.source.grid, self.block.start, self.block.stop)

    @cached_property
    def slope(self) -> np.ndarray:
        return slope_degrees(*self._gradient)

    @cached_property
    def aspect(self) -> np.ndarray:
        return facing(*self._gradient)

    def sea(self, rule: str) -> np.ndarray | None:
        """The sea posts under a rule of :class:`Waters`, or None if there can be none."""
        if rule not in self._sea:
            self._sea[rule] = self._find_sea(rule)
        return self._sea[rule]

    def _find_sea(self, rule: str) -> np.ndarray | None:
        if rule == "all":
            low = self.elevation <= self.sea_level
            return low if self.valid is None else low & self.valid
        if rule == "none" or self.in_ocean is None:
            return None
        return find_sea(
            self.elevation, self.valid, self.in_ocean, self.sea_level, self.flattened_is_sea, self.source.is_integer
        )

    @cached_property
    def valid_share(self) -> np.ndarray | None:
        """How much of each output pixel has data, or None if all of all of them has."""
        return None if self.valid is None else self.shrinker.mean(self.valid, self.block)

    def mean(self, name: str) -> np.ndarray:
        """The mean over each output pixel of "values", "elevation", "slope" or a shading, voids left out."""
        if name not in self._means:
            if name in ("values", "elevation", "slope"):
                data = getattr(self, name)
            else:
                data = self.light.shade(name, *self._gradient)
            self._means[name] = self.mean_where(data, self.valid, self.valid_share)
        return self._means[name]

    def mean_where(self, data: np.ndarray, use: np.ndarray | None, share: np.ndarray | None) -> np.ndarray:
        """The mean over each output pixel of the posts in `use`, whose share of the pixel is `share`."""
        if use is None:
            return self.shrinker.mean(data, self.block)
        return self.shrinker.mean(np.where(use, data, 0), self.block) / np.maximum(share, 1e-6)

    def share(self, posts: np.ndarray | None) -> np.ndarray | None:
        """The share of each output pixel's data that is in `posts`, or None if there are none."""
        if posts is None or not posts.any():
            return None
        share = self.shrinker.mean(posts, self.block)
        return share if self.valid_share is None else share / np.maximum(self.valid_share, 1e-6)

    def sea_share(self, rule: str) -> np.ndarray | None:
        """The share of each output pixel's data that is sea, or None if there is none."""
        if rule not in self._sea_shares:
            self._sea_shares[rule] = self.share(self.sea(rule))
        return self._sea_shares[rule]

    def heights_apart(self, rule: str) -> tuple[np.ndarray, np.ndarray | None]:
        """The mean heights of the land and of the sea in each output pixel. None for a sea that is not there.

        On a steep shore the two lie far apart, and the mean of all posts is the height of neither.
        """
        whole, share, name = self.mean("elevation"), self.sea_share(rule), f"sea: {rule}"
        if share is None:
            return whole, None
        if name not in self._means:
            depths = np.where(self.sea(rule), self.elevation, 0)
            self._means[name] = self.mean_where(depths, self.valid, self.valid_share)
        sunk = self._means[name]  # the mean height of the sea times its share
        return (whole - sunk) / np.maximum(1 - share, 1e-6), sunk / np.maximum(share, 1e-6)

    def nearest(self, posts: np.ndarray) -> np.ndarray:
        return self.shrinker.nearest(posts, self.block)


def strips(source: Source, shrinker: Shrinker, light: Light, waters: Waters) -> Iterator[Strip]:
    """Reads the raster strip by strip."""
    for block in shrinker.blocks():
        raw, valid = source.read(block.start, block.stop)
        strip = Strip(source, shrinker, block, raw, valid, light, waters.sea_level)
        if waters.ocean is not None:
            strip.in_ocean = waters.ocean.read(block.start, block.stop)
            strip.flattened_is_sea = waters.ocean.built_in
        if waters.own is not None:
            own = waters.own.read(block.start, block.stop)
            strip.own_water = own if valid is None else own & valid
        yield strip


def over_strips(work: Callable, source: Source, shrinker: Shrinker, light: Light, waters: Waters) -> Iterator:
    """Runs `work` on every strip of a raster, several at a time, and yields the results from top to bottom."""
    largest = max(block.stop - block.start for block in shrinker.blocks()) * shrinker.width
    threads = max(1, min(THREADS, POSTS_AT_ONCE // largest - 1))
    return in_order(work, strips(source, shrinker, light, waters), threads)


def in_order(work: Callable, items: Iterable, threads: int = THREADS) -> Iterator:
    """Runs `work` on each item in a pool of threads and yields the results in the order of the items.

    Only one item more than there are threads is held, so a large raster does not pile up in memory.
    """

    def run(item):
        with gdal_env():
            return work(item)

    with ThreadPoolExecutor(threads) as pool:
        waiting: deque = deque()
        for item in items:
            waiting.append(pool.submit(run, item))
            del item
            if len(waiting) > threads:
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()


@dataclass
class Survey:
    """What a first look over every post finds, before anything is colored.

    Attributes:
        posts: Number of posts.
        voids: Number of posts without data.
        low, high: Smallest and largest value, in the raster's own unit.
        land_low: Smallest value that is no water, in the same unit. Infinite if there is only water.
        sample: Values of up to about a million evenly spaced posts, without voids and water.
        sea: Number of sea posts.
        sea_low: Lowest sea post in meters.
        sea_sample: Heights in meters of the sea among those evenly spaced posts.
        own_water: Number of posts that are water in the user's own mask.
        water: Number of posts that are either.
        codes: Posts for each different value, or None if there are too many for classes.
    """

    posts: int
    voids: int = 0
    low: float = math.inf
    high: float = -math.inf
    land_low: float = math.inf
    sample: np.ndarray = field(default_factory=lambda: np.empty(0, np.float32))
    sea: int = 0
    sea_low: float = 0.0
    sea_sample: np.ndarray = field(default_factory=lambda: np.empty(0, np.float32))
    own_water: int = 0
    water: int = 0
    codes: dict[float, int] | None = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return self.voids == self.posts


def look_over(source: Source, waters: Waters) -> Survey:
    """Reads every post once and gathers the numbers that colors and legends need."""
    grid = source.grid
    shape = grid.height, grid.width
    out = Survey(grid.height * grid.width)
    thin = max(1, math.ceil(math.sqrt(out.posts / 1e6)))
    samples, sea_samples = [], [out.sea_sample]

    def work(strip: Strip) -> tuple:
        block = strip.block
        inner = slice(block.out_start - block.start, block.out_stop - block.start)
        values = strip.values[inner]
        valid = None if strip.valid is None else strip.valid[inner]
        used = values if valid is None else values[valid]
        found = {"voids": values.size - used.size}
        if used.size:
            found["low"], found["high"] = float(used.min()), float(used.max())
        water = np.zeros(values.shape, bool)
        thinned = slice(-block.out_start % thin, None, thin), slice(None, None, thin)
        if strip.own_water is not None:
            water |= strip.own_water[inner]
            found["own_water"] = int(water.sum())
        sea = strip.sea("auto") if waters.ocean is not None else None
        if sea is not None and (sea := sea[inner]).any():
            heights = strip.elevation[inner]
            found["sea"], found["sea_low"] = int(sea.sum()), float(heights[sea].min())
            found["sea_sample"] = heights[thinned][sea[thinned]]
            water |= sea
        found["water"] = int(water.sum())
        keep = ~water if valid is None else valid & ~water
        found["land_low"] = float(np.min(values, where=keep, initial=np.inf))
        found["sample"] = values[thinned][keep[thinned]]
        if out.codes is not None:
            found["codes"] = _count_codes(strip.raw[inner], valid)
        return found

    for found in over_strips(work, source, Shrinker(shape, shape), Light(), waters):
        out.voids += found["voids"]
        out.low, out.high = min(out.low, found.get("low", math.inf)), max(out.high, found.get("high", -math.inf))
        out.land_low = min(out.land_low, found["land_low"])
        out.sea += found.get("sea", 0)
        out.own_water += found.get("own_water", 0)
        out.water += found["water"]
        out.sea_low = min(out.sea_low, found.get("sea_low", 0.0))
        samples.append(found["sample"])
        sea_samples.append(found.get("sea_sample", out.sea_sample))
        if out.codes is not None:
            counts = found.get("codes")
            if counts is not None:
                for code, count in counts.items():
                    out.codes[code] = out.codes.get(code, 0) + count
            if counts is None or len(out.codes) > MAX_CODES:
                out.codes = None
    out.sample, out.sea_sample = np.concatenate(samples), np.concatenate(sea_samples)
    return out


def _count_codes(raw: np.ndarray, valid: np.ndarray | None) -> dict[float, int] | None:
    """How often each value occurs, or None if there are more than MAX_CODES different ones."""
    data = raw.ravel() if valid is None else raw[valid]
    if data.dtype.kind in "iu" and data.dtype.itemsize <= 2:
        lowest = int(np.iinfo(data.dtype).min)
        counts = np.bincount(data.astype(np.int32) - lowest) if data.size else np.zeros(1, int)
        used = np.nonzero(counts)[0]
        return {int(i) + lowest: int(counts[i]) for i in used} if used.size <= MAX_CODES else None
    if np.unique(data[::997]).size > MAX_CODES:  # settles it for heights without sorting them all
        return None
    values, counts = np.unique(data, return_counts=True)
    if values.size > MAX_CODES:
        return None
    return {(int(v) if float(v).is_integer() else float(v)): int(n) for v, n in zip(values, counts)}
