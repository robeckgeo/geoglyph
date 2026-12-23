"""Turns fields into colors. One painter draws one style on any number of output rows.

`measure` runs on strips of the source and brings what the style needs to the output grid. `paint`
colors it. A preview is painted in one piece, a basemap strip by strip, with the same code.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np

from .color import RGBA, ClassColor, Palette, Ramp, parse_color
from .errors import GeoglyphError
from .grid import Grid
from .labels import can_be_labeled, nearest_round_numbers, places, round_depths, round_numbers
from .pipeline import Light, Strip, Survey, facing, ground_gradient
from .source import Source
from .styles import Style
from .terrain import slope_degrees

#: Water in a terrain style that has no color of its own for it.
WATER_COLOR = parse_color("#AADAFF")
OTHER = ClassColor(math.nan, "Other values", parse_color("#808080"))
#: Degrees between which a ramp is laid that names no values, for what is worked out from the heights.
DEGREES = {"slope": (0.0, 40.0), "aspect": (0.0, 360.0)}
#: Heights that count more often than this in the shading are shrunk first and shaded then, as a GIS does on the screen.
#: The slopes between single posts, exaggerated that much, would all be black or white and turn mountains dark gray.
STRONG = 2.0
#: Directions fade to white where the ground is flatter than this many degrees, as steep as the shading shows it.
PALE = 3.0
#: A sea whose posts lie above this many meters has a surface only, and no depths to show.
SHALLOW = -10.0
#: Dry land is a basin, with colors of its own, where it lies below this many meters. A polder does not.
BASIN = -10.0
#: Where the colors of the sea are laid over the depths in a raster, it counts as at least this many meters deep.
LEAST_DEPTH = 50.0

Parts = dict[str, np.ndarray | None]


def painter_for(
    style: Style,
    source: Source,
    survey: Survey,
    light: Light,
    value_range: tuple[float, float] | None = None,
    sea_level: float = 0.0,
) -> Painter:
    """The painter for a style, with its ramp laid over this raster's values."""
    if style.is_terrain:
        return TerrainPainter(style, source, survey, light, value_range, sea_level)
    if style.is_classes:
        return ClassPainter(style, source, survey)
    return ValuePainter(style, source, survey, value_range)


class Painter:
    """Common ground of the painters.

    Attributes:
        style: The style it draws.
        table: For pictures made of numbered colors: the color behind each number. Otherwise None.
        clear: The number that is transparent in such a picture.
        ramp: The ramp in use, in the units of the values. None if the style has none.
        ramp_low: Where the ramp starts, before a discrete style takes the colors at round numbers from it.
        marks: The values that the legend names. In a discrete style each of them has one color of the ramp.
        depths: The depths of the sea that it names, in meters from shallow to deep. Only terrain has some.
        own_stops: The ramp stands at the values that it names itself.
        stretched: The ramp is laid over the values in this raster.
        may_be_clear: Whether any part of the picture can be transparent.
    """

    def __init__(self, style: Style, survey: Survey):
        self.style = style
        self.survey = survey
        self.table: list[RGBA] | None = None
        self.clear = 255
        self.ramp: Ramp | None = None
        self.ramp_low = 0.0
        self.marks: list[float] = []
        self.own_stops = self.stretched = False
        self.depths: list[float] = []
        self.palette: Palette | None = None
        self.may_be_clear = survey.voids > 0

    @property
    def colors_apart(self) -> bool:
        """Whether the picture is made of a few colors that each mean something, so that none may be mixed."""
        return self.table is not None or (self.ramp is not None and self.ramp.steps and not self.style.shade)

    @property
    def lossless(self) -> bool:
        """Whether a file must keep every color as it is.

        JPEG and WEBP keep brightness well but blur hues, and between two directions the hue is all there is.
        """
        return self.colors_apart or self.style.field == "aspect"

    def measure(self, strip: Strip) -> Parts:
        """Brings the fields of the style to the output grid, for one strip."""
        raise NotImplementedError

    def paint(self, parts: Parts, grid: Grid) -> np.ndarray:
        """Colors for output rows.

        Args:
            parts: What :meth:`measure` returned.
            grid: The grid of these rows.

        Returns:
            Numbers of the table as (rows, columns), or red, green, blue and alpha as (4, rows, columns).
        """
        raise NotImplementedError

    def _lay_ramp(self, sample: np.ndarray, value_range: tuple[float, float] | None) -> None:
        ramp = self.style.colors
        ends = value_range or self.style.value_range or (DEGREES.get(self.style.field) if ramp.relative else None)
        if ends is not None:
            low, high = ends
            if not high > low:
                raise GeoglyphError(f"A range must go from low to high, not from {low:g} to {high:g}.")
            self.ramp = ramp.between(low, high)
        elif ramp.relative:
            low, high = map(float, np.percentile(sample, self.style.stretch) if sample.size else (0, 1))
            self.ramp, self.stretched = ramp.between(*ramp.around_center(low, high if high > low else low + 1)), True
        else:
            self.ramp, self.own_stops = ramp, True
        self.may_be_clear |= self.ramp.has_alpha

    def _pick_marks(self, turn: float | None = None) -> None:
        """Picks the values that the legend names: the ramp's own if they make good labels, or else round ones.

        A discrete style keeps nothing of the ramp but the colors at these values, so picture and legend agree.

        Args:
            turn: A height at which the ramp changes from one set of colors to another.
        """
        ramp, discrete = self.ramp, self.style.discrete
        self.ramp_low = ramp.values[0]
        if ramp.steps:  # its colors are apart already
            return
        low, high, own = ramp.values[0], ramp.values[-1], places(ramp.values)
        # A ramp with a sea in it keeps its own stops when it is discrete, or low land would get the color of water.
        if low == high or (self.own_stops and (can_be_labeled(own) or (discrete and ramp.sea is not None))):
            self.marks = list(ramp.values) if discrete else own
            self.ramp = ramp.discrete() if discrete else ramp
            return
        choose = nearest_round_numbers if discrete else round_numbers
        if self.style.field == "aspect" and low % 45 == high % 45 == 0:
            self.marks = [float(v) for v in range(int(low), int(high) + 1, 45)]
        elif turn is None:
            self.marks = choose(low, high)
        else:
            self.marks = [*choose(low, turn, 2)[:-1], *choose(turn, high)]
        if discrete:
            self.ramp = ramp.discrete(self.marks)

    def _number_colors(self, palette: Palette, whole_codes: bool) -> dict[float, int]:
        """Gives each class a number in the picture, its own code where that fits into a byte."""
        codes = [c.value for c in palette.classes]
        if len(codes) > 256:
            raise GeoglyphError(f'Style "{self.style.name}" has more than 256 classes.')
        plain = whole_codes and all(isinstance(code, int) and 0 <= code <= 255 for code in codes)
        numbers = {code: code if plain else i for i, code in enumerate(codes)}
        free = sorted(set(range(256)) - set(numbers.values()))
        hidden = [numbers[c.value] for c in palette.classes if c.value in self.style.transparent]
        if self.survey.voids and not (free or hidden):
            raise GeoglyphError("The raster uses all 256 colors a picture can have, so none is left for its voids.")
        self.clear = (free or hidden or [255])[-1]
        self.palette = palette
        self.table = [(255, 255, 255, 0)] * 256
        for entry in palette.classes:
            hidden = entry.value in self.style.transparent
            self.table[numbers[entry.value]] = (*entry.color[:3], 0 if hidden else entry.color[3])
        self.may_be_clear |= any(self.table[n][3] < 255 for n in numbers.values())
        return numbers


class ClassPainter(Painter):
    """Codes, each in its own color. A pixel shows one of them, and never a mean."""

    def __init__(self, style: Style, source: Source, survey: Survey):
        super().__init__(style, survey)
        palette = style.colors
        if survey.codes is None and not palette.classes:
            raise GeoglyphError(
                f"{source.name} holds too many different values for classes. "
                "Draw it as continuous, or give a palette of the codes that matter."
            )
        self.other: int | None = None
        if survey.codes is None:
            palette = Palette((*palette.classes, OTHER))
        else:
            palette = palette.completed(survey.codes)
        numbers = self._number_colors(palette, whole_codes=survey.codes is not None)
        self.counts = survey.codes
        listed = {code: n for code, n in numbers.items() if not math.isnan(code)}
        other = next((n for code, n in numbers.items() if math.isnan(code)), self.clear)
        if np.dtype(source.dtype).kind in "iu" and np.dtype(source.dtype).itemsize <= 2:
            info = np.iinfo(source.dtype)
            self._lowest = int(info.min)
            self._lookup = np.full(int(info.max) - self._lowest + 1, other, np.uint8)
            for code, number in listed.items():
                if isinstance(code, int) and info.min <= code <= info.max:
                    self._lookup[code - self._lowest] = number
        else:
            self._lookup = None
            order = sorted(listed)
            self._codes = np.array(order, np.float64)
            self._numbers = np.array([listed[c] for c in order] + [other], np.uint8)
            self._unlisted = len(order)

    def measure(self, strip: Strip) -> Parts:
        if strip.shrinker.by_majority:
            number = strip.shrinker.most(self._numbered(strip.raw), strip.block, strip.valid)
            seen = None if strip.valid is None else strip.valid_share >= 0.5
        else:
            number = self._numbered(strip.nearest(strip.raw))
            seen = None if strip.valid is None else strip.nearest(strip.valid)
        if seen is not None:
            number[~seen] = self.clear
        return {"number": number}

    def _numbered(self, raw: np.ndarray) -> np.ndarray:
        """The number of each code's color."""
        if self._lookup is not None:
            return self._lookup[raw.astype(np.intp) - self._lowest]
        at = np.minimum(np.searchsorted(self._codes, raw), self._unlisted - 1)
        return self._numbers[np.where(self._codes[at] == raw, at, self._unlisted)]

    def paint(self, parts: Parts, grid: Grid) -> np.ndarray:
        return parts["number"]


class ValuePainter(Painter):
    """A measure on a ramp. A pixel shows the mean of the posts that are not clear, as solid as they are many."""

    def __init__(self, style: Style, source: Source, survey: Survey, value_range: tuple[float, float] | None):
        super().__init__(style, survey)
        sample = survey.sample
        self._up_to, self._exact = style.transparent_up_to, style.transparent
        self.hides = self._up_to is not None or bool(self._exact)
        if self.hides:
            sample = sample[self._shown(sample)]
        self._lay_ramp(sample, value_range)
        self._pick_marks()
        self.may_be_clear |= self.hides

    def _shown(self, values: np.ndarray) -> np.ndarray:
        shown = np.ones(values.shape, bool) if self._up_to is None else values > self._up_to
        for value in self._exact:
            shown &= values != np.float32(value)
        return shown

    def measure(self, strip: Strip) -> Parts:
        if not self.hides:
            return {"value": strip.mean("values"), "valid": strip.valid_share, "shown": None}
        shown = self._shown(strip.values)
        if strip.valid is not None:
            shown &= strip.valid
        share = strip.shrinker.mean(shown, strip.block)
        value = strip.mean_where(strip.values, shown, share)
        if strip.valid_share is not None:
            share = share / np.maximum(strip.valid_share, 1e-6)
        return {"value": value, "valid": strip.valid_share, "shown": share}

    def paint(self, parts: Parts, grid: Grid) -> np.ndarray:
        value = parts["value"]
        out = np.empty((4, *value.shape), np.uint8)
        for c in range(3):
            out[c] = _to_byte(self.ramp.channel(value, c))
        out[3] = _alpha(value.shape, parts["valid"], parts["shown"], self.ramp.channel(value, 3))
        return out


class TerrainPainter(Painter):
    """Heights, slopes and directions, with shading over them and water beside them."""

    def __init__(
        self,
        style: Style,
        source: Source,
        survey: Survey,
        light: Light,
        value_range: tuple[float, float] | None,
        sea_level: float,
    ):
        super().__init__(style, survey)
        self.light = light
        self.sea_rule = style.water
        self.has_sea = style.water == "all" or (style.water == "auto" and survey.sea > 0)
        self.has_own_water = style.water != "none" and survey.own_water > 0
        self.sea_ramp = style.sea_colors or Ramp((0.0,), (WATER_COLOR,))
        self.sea_level = sea_level
        self.sea_surface = min(0.0, sea_level)  # depths count from here
        self._late = {style.field} & {"slope", "aspect"} if style.derive_at == "preview" else set()
        if style.shade and (style.derive_at == "preview" or light.z_factor > STRONG):
            self._late.add("shade")
        heights, all_low = survey.sample * np.float32(source.meters), style.water == "all"
        seabed = np.concatenate([survey.sea_sample, heights[heights <= sea_level] if all_low else heights[:0]])
        deep = float(np.percentile(seabed, 1)) - self.sea_surface if self.has_sea and seabed.size else 0.0
        fitted = False
        if style.colors is not None:
            self._lay_ramp(heights[heights > sea_level] if all_low else heights, value_range)
            if all_low and not style.holds_sea and self.ramp.values[0] < sea_level < self.ramp.values[-1]:
                self.ramp = self.ramp.part(sea_level, above=True)  # there is no land below
            basin = self.stretched and not all_low and self._set_off_basin(heights)
            fitted = self.stretched and self._fit_sea(deep)
            self._pick_marks(0.0 if basin else None)
        first = self.sea_ramp.values[-2] if len(self.sea_ramp.values) > 1 else -math.inf
        #: Whether the raster holds the depths of the sea, so that the seabed is drawn. Otherwise it has only a surface,
        #: and that is a mask: one flat color without shading.
        self.has_depths = self.has_sea and deep <= max(SHALLOW, first)
        self.by_depth = self.has_depths and math.isfinite(first)
        #: The lowest post of the sea, in meters from its surface.
        self.sea_floor = (survey.low * source.meters if all_low else survey.sea_low) - self.sea_surface
        self.depths = self._pick_depths(fitted) if self.by_depth else []
        if style.holds_sea and self.own_stops:
            self.depths = []  # the numbers of the ramp itself name them
        else:  # a discrete style can be left with the color of the surface alone
            self.by_depth = bool(self.depths)
        #: The share of the posts that is sea, of those outside the user's own water. Estimated from the survey's sample
        #: where it goes by height alone.
        self.sea_share = seabed.size / max(1, heights.size + survey.sea_sample.size)

    def _set_off_basin(self, heights: np.ndarray) -> bool:
        """Starts the colors of the land at 0 m, over those that the ramp has for dry land below, if there is some.

        That takes more than a hundredth of the land in a basin, and a raster that reaches higher above sea level than
        below it. Otherwise most of the relief lies in the basin, and the colors of the land show more of it.
        """
        low, high, below = self.ramp.values[0], self.ramp.values[-1], self.style.colors.below
        if below is None or not heights.size or np.percentile(heights, 1) >= BASIN or high <= -low:
            return False
        dry, land = below.part(low, above=True), self.style.colors.between(0, high)
        self.ramp = replace(land, values=dry.values[:-1] + land.values, colors=dry.colors[:-1] + land.colors)
        return True

    def _fit_sea(self, deep: float) -> bool:
        """Lays the colors of the sea over the depths in this raster, if those are smaller than the ramp's own.

        The deepest hundredth, which starts at `deep`, gets the lower half of the ramp. So an ocean keeps the depths
        that the ramp names, and a shallow sea shows its channels too.
        """
        ramp, low = self.sea_ramp, 2 * min(deep, -LEAST_DEPTH)
        if deep > SHALLOW or low <= ramp.values[0]:
            return False
        self.sea_ramp = ramp.between(low, ramp.values[-1])
        return True

    def _pick_depths(self, fitted: bool) -> list[float]:
        """Picks the depths that the legend names. A discrete style keeps only their colors and that of the surface."""
        ramp, floor = self.sea_ramp, self.sea_floor
        stops = list(ramp.values)
        if fitted:  # its own depths are not round any more
            stops = [-depth for depth in reversed(round_depths(-floor))] + stops[-1:]
        if self.style.discrete and not ramp.steps:
            self.sea_ramp = ramp.discrete(stops)
        if self.sea_ramp.steps:  # those whose share of the depths the raster reaches
            named = [stop for stop, end in zip(stops, [*self.sea_ramp.values[1:], 0.0]) if floor <= end]
        else:  # down to the lowest post, in whole meters, without a stop that is nearly as deep
            end = max(floor, ramp.values[0])
            end = float(round(end)) if end <= SHALLOW else end
            named = [end, *(stop for stop in stops if stop > 0.9 * end)]
        return [-stop for stop in reversed(named) if stop < 0]

    @property
    def water_color(self) -> RGBA:
        """The color of the surface of the water."""
        return self.sea_ramp.colors[-1]

    def measure(self, strip: Strip) -> Parts:
        style, parts = self.style, {"valid": strip.valid_share}
        late = set() if strip.shrinker.identity else self._late  # at full resolution there is nothing to wait for
        by_height = style.field == "elevation" or self.by_depth
        if late or by_height:
            parts["elevation"] = strip.mean("elevation")
        if style.field == "slope" and "slope" not in late:
            parts["slope"] = strip.mean("slope")
        if style.field == "aspect" and "aspect" not in late:
            parts["aspect"], parts["slope"] = strip.nearest(strip.aspect), strip.nearest(strip.slope)
        if style.shade and "shade" not in late:
            parts["shade"] = strip.mean(style.shade)
        if self.has_sea:
            parts["sea"] = self._as_share(strip.sea_share(self.sea_rule))
            if by_height and not strip.shrinker.identity:  # at full resolution no pixel holds both
                parts["land"], parts["depth"] = strip.heights_apart(self.sea_rule)
        if self.has_own_water:
            parts["own"] = self._as_share(strip.share(strip.own_water))
        return parts

    def paint(self, parts: Parts, grid: Grid) -> np.ndarray:
        style, valid = self.style, parts["valid"]
        if self._late - parts.keys():
            parts = self._derived(parts["elevation"], valid, grid) | parts
        shape = next(p.shape for p in parts.values() if p is not None)

        out = np.empty((4, *shape), np.uint8)
        shade = parts["shade"] / 255 if style.shade else None
        level = self.light.level_ground(style.shade) / 255 if style.shade else 1.0
        sea, own = parts.get("sea"), parts.get("own")
        depth = parts.get("depth", parts.get("elevation")) if self.by_depth else None
        measured = parts.get("land" if style.field == "elevation" and "land" in parts else style.field)
        strength = self._strength(parts) if style.field == "aspect" else None
        for c in range(3):
            color = np.full(shape, 255, np.float32) if self.ramp is None else self.ramp.channel(measured, c)
            if strength is not None:
                color = 255 + (color - 255) * strength
            if shade is not None:
                color = color * shade
            surface = float(self.water_color[c])
            if sea is not None:
                blue = surface if depth is None else self.sea_ramp.channel(depth - self.sea_surface, c)
                if shade is not None and self.has_depths:  # the seabed. A mere surface stays flat, and hides its noise.
                    blue = _shaded(blue, shade, level)
                color = _over(color, blue, sea)
            if own is not None:
                color = _over(color, surface, own)
            out[c] = _to_byte(color)
        out[3] = _alpha(shape, valid, None, None if self.ramp is None else self.ramp.channel(measured, 3))
        return out

    def _as_share(self, share: np.ndarray | None) -> np.ndarray | None:
        """A share between 0 and 1, which the filters can miss a little. Where colors are kept apart, all or nothing."""
        if share is None:
            return None
        return (share >= 0.5).astype(np.float32) if self.colors_apart else np.clip(share, 0, 1)

    def _strength(self, parts: Parts) -> np.ndarray:
        """How strong the color of a direction is: from none on level ground to all of it at PALE degrees.

        Slopes count as steep as the shading shows them, because they get gentler with every step to a smaller scale.
        """
        strength = np.clip(parts["slope"] * self.light.z_factor / PALE, 0, 1)
        if self.colors_apart:  # a direction, or level
            strength = np.round(strength)
        return np.where(parts["aspect"] < 0, 0, strength)

    def _derived(self, elevation: np.ndarray, valid: np.ndarray | None, grid: Grid) -> Parts:
        """Slope, direction and shading from heights that are already at the size of the output."""
        seen = None if valid is None else valid >= 0.5
        east, north = ground_gradient(elevation, seen, grid, 0, grid.height)
        parts = {"slope": slope_degrees(east, north), "aspect": facing(east, north)}
        if self.style.shade:
            parts["shade"] = self.light.shade(self.style.shade, east, north)
        return parts


def _over(below: np.ndarray, color, share: np.ndarray) -> np.ndarray:
    """A color laid over another where `share` says so."""
    return below * (1 - share) + color * share


def _shaded(color, shade: np.ndarray, level: float) -> np.ndarray:
    """A color that stays as it is on level ground, darkens in the shade, and gets lighter where more light falls."""
    dark = color * np.minimum(1, shade / level)
    return dark if level == 1 else dark + (255 - color) * np.maximum(0, (shade - level) / (1 - level))


def _to_byte(values: np.ndarray) -> np.ndarray:
    return np.clip(values + 0.5, 0, 255).astype(np.uint8)


def _alpha(shape, valid: np.ndarray | None, shown: np.ndarray | None, ramp: np.ndarray | None) -> np.ndarray:
    """Opacity. A pixel with less than half its posts is clear, so neighboring tiles meet without a seam."""
    alpha = np.full(shape, 255, np.float32) if ramp is None else ramp
    if shown is not None:
        alpha = alpha * np.clip(shown, 0, 1)
    if valid is not None:
        alpha = np.where(valid >= 0.5, alpha, 0)
    return _to_byte(alpha)
