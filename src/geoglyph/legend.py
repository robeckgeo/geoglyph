"""What a legend says, apart from how it is drawn. The balloon and the legend image share it."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from .color import Ramp, to_hex
from .labels import number, one_by_one
from .paint import ClassPainter, Painter, TerrainPainter, ValuePainter
from .source import Source

#: Color cells in a smooth ramp, top to bottom. Enough to look smooth at a few pixels each.
BAR_CELLS = 30
#: Colors around the wheel of blended directions.
WHEEL_COLORS = 120
#: A legend lists the largest classes up to this many.
MAX_ENTRIES = 40
LEVEL_IS_WHITE = "Nearly level ground is white."
FADES_TO_WHITE = "Nearly level ground fades to white."
#: The heading over the colors of the sea, where they have a bar of their own.
SEA_TITLE = "Sea (m)"
COMPASS_LETTERS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


@dataclass(frozen=True)
class Cell:
    """One cell of a color bar, with the label that starts at it or ""."""

    color: str
    label: str = ""


@dataclass(frozen=True)
class Entry:
    """One class: its color ("" for clear), its name, and its share of the data (None if not counted)."""

    color: str
    name: str
    share: float | None = None

    @property
    def percent(self) -> str:
        """The share for people: whole percents, finer below ten, and never 0 for a class that is there."""
        if self.share is None:
            return ""
        value = 100 * self.share
        if value < 0.01:
            return "< 0.01 %"
        return f"{value:.0f} %" if value >= 9.95 else f"{value:.1f} %" if value >= 0.095 else f"{value:.2f} %"


@dataclass(frozen=True)
class Legend:
    """The legend of one picture.

    Attributes:
        title: What the colors stand for, with the unit.
        bar: A color ramp, highest value first. Every `step`-th cell has a label.
        step: Cells from one label to the next. With 1, every cell is a block with a color of its own.
        sea: The colors of the sea from its surface down, as a second bar. Empty where they go on below the first.
        entries: Classes, or a color beside the ramp such as that of a sea drawn as a mask.
        compass: Colors around a circle, clockwise from north, for directions: eight, or many where they blend.
        note: A sentence under the legend.
    """

    title: str = ""
    bar: tuple[Cell, ...] = ()
    step: int = 1
    sea: tuple[Cell, ...] = ()
    entries: tuple[Entry, ...] = ()
    compass: tuple[str, ...] = ()
    note: str = ""

    @property
    def cell_height(self) -> int:
        """Height of a cell of the bar, in points."""
        return 15 if self.step == 1 else max(6, round(12 / self.step))


def legend_for(painter: Painter, source: Source) -> Legend:
    """The legend that goes with what a painter draws."""
    if isinstance(painter, ClassPainter):
        return _with_classes(painter)
    if isinstance(painter, ValuePainter):
        title = _titled(painter.style.label, source.unit or painter.style.unit)
        return _with_bar(painter, title, painter.survey.low, painter.survey.high)
    assert isinstance(painter, TerrainPainter)
    return _terrain(painter, source)


def _terrain(painter: TerrainPainter, source: Source) -> Legend:
    """What the colors of the land mean, then those of the sea."""
    style, survey, ramp = painter.style, painter.survey, painter.ramp
    low, high = survey.low if style.water == "none" else survey.land_low, survey.high
    low, high = low * source.meters, high * source.meters
    if painter.sea_rule == "all" and not style.holds_sea:  # all that the ramp shows lies higher
        low = max(low, painter.sea_level) if high > painter.sea_level else math.inf
    if style.field == "none" or (style.field == "elevation" and style.colors.relative and not low <= high):
        legend = Legend()  # shading alone, or nothing but water
    elif style.field == "slope":
        legend = _with_bar(painter, _titled("Slope", "degrees"), 0.0, 90.0)
    elif style.field == "elevation":
        legend = _with_bar(painter, _titled("Elevation", "m"), low, high)
    elif [*painter.marks[:1], *painter.marks[-1:]] == [0, 360] and ramp.colors[0] == ramp.colors[-1]:  # goes around
        count = len(COMPASS_LETTERS) if ramp.steps else WHEEL_COLORS
        legend = Legend("Slope faces", compass=tuple(to_hex(ramp.color(360 * i / count)) for i in range(count)))
    else:
        legend = _with_bar(painter, _titled("Slope faces", "degrees from north"), 0.0, 360.0)
        legend = replace(legend, note=f"{legend.note} {LEVEL_IS_WHITE if ramp.steps else FADES_TO_WHITE}".strip())
    return replace(_with_depths(legend, painter), entries=_masked(painter))


def _masked(painter: TerrainPainter) -> tuple[Entry, ...]:
    """The one color of all water that is drawn as a mask, and how much there is. A sea drawn by depth is none."""
    survey, sea = painter.survey, painter.has_sea and not painter.by_depth
    if not (sea or painter.has_own_water):
        return ()
    posts = survey.posts - survey.voids
    share = survey.own_water / posts if painter.has_own_water else 0.0
    if sea:
        share = survey.water / posts if painter.sea_rule == "auto" else share + (1 - share) * painter.sea_share
    return (Entry(to_hex(painter.water_color), "Water" if painter.has_own_water else "Sea", share),)


def _with_depths(legend: Legend, painter: TerrainPainter) -> Legend:
    """Adds the colors of the sea by depth.

    They go on below those of the land if these start at the level of the sea. Where dry land lies lower, one bar would
    say two things about the same height, so the sea gets a bar of its own.
    """
    if not painter.depths:
        return legend
    ramp, top, marks = painter.sea_ramp, painter.sea_surface, painter.marks
    depths = [-depth for depth in reversed(painter.depths)] + [0.0]
    texts = [number(top + depth, [top + depth for depth in depths]) for depth in depths]
    blocks = legend.step == 1 if legend.bar else ramp.steps
    reach = depths[0] + (depths[0] - depths[1]) / 2 if blocks else 1.005 * depths[0]
    _say_what_lies_beyond(texts, painter.sea_floor < reach, False)
    goes_on = False
    if painter.style.field == "elevation" and marks:
        near = 0.01 * (marks[-1] - marks[0])
        goes_on = max(abs(marks[0] - top), abs(painter.ramp_low - top)) <= near
    if blocks:
        sea = tuple(Cell(to_hex(ramp.color(depth)), text) for depth, text in zip(depths, texts))[::-1]
        if goes_on:  # two colors meet at this height
            land = replace(legend.bar[-1], label=f"above {texts[-1]}")
            return replace(legend, bar=(*legend.bar[:-1], land, *sea))
        return replace(legend, sea=sea)
    step = legend.step if legend.bar else max(2, round(BAR_CELLS / len(painter.depths)))
    sea = _blended(depths, texts, step, ramp)
    return replace(legend, bar=legend.bar[:-1] + sea) if goes_on else replace(legend, step=step, sea=sea)


def _with_classes(painter: ClassPainter) -> Legend:
    """The classes that occur, with their shares. All of them if they were not counted."""
    counts, hidden = painter.counts, painter.style.transparent
    total = sum(counts.values()) if counts else 0
    entries = [
        Entry(_shown_color(c.color, c.value in hidden), c.name, counts[c.value] / total if counts else None)
        for c in painter.palette.classes
        if not counts or c.value in counts
    ]
    note = ""
    if len(entries) > MAX_ENTRIES:
        smallest = sorted(entries, key=lambda entry: entry.share or 0)[:-MAX_ENTRIES]
        note = f"{len(smallest)} smaller classes are not listed."
        entries = [entry for entry in entries if entry not in smallest]
    return Legend(title=painter.style.label, entries=tuple(entries), note=note)


def _shown_color(color, hidden: bool) -> str:
    return "" if hidden or color[3] == 0 else to_hex(color)


def _with_bar(painter: Painter, title: str, low: float, high: float) -> Legend:
    """A ramp from its highest value down to its lowest, where the values in the raster go from `low` to `high`."""
    ramp, marks = painter.ramp, painter.marks
    if ramp.steps:
        return _with_blocks(ramp, marks, title, low, high)
    texts = [number(v, marks) for v in marks]
    slack = 0.005 * (marks[-1] - marks[0])
    _say_what_lies_beyond(texts, low < marks[0] - slack, high > marks[-1] + slack)
    step = max(2, round(BAR_CELLS / max(1, len(marks) - 1 + len(painter.depths))))
    return Legend(title, _blended(marks, texts, step, ramp), step)


def _blended(marks: list[float], texts: list[str], step: int, ramp: Ramp) -> tuple[Cell, ...]:
    """The cells of a ramp with a label at each mark and `step` cells from one to the next, highest value first."""
    at = np.interp(np.arange((len(marks) - 1) * step + 1), np.arange(len(marks)) * step, marks)
    cells = [Cell(to_hex(ramp.color(v)), texts[i // step] if i % step == 0 else "") for i, v in enumerate(at)]
    return tuple(reversed(cells))


def _with_blocks(ramp: Ramp, marks: list[float], title: str, low: float, high: float) -> Legend:
    """A ramp without blending: one block for each of its colors."""
    if marks:  # each stands for the values around it
        texts, limits = one_by_one(marks), ramp.values
        if len(marks) > 1:  # as far beyond the outer ones as the share of these reaches inward
            _say_what_lies_beyond(texts, low < 2 * marks[0] - limits[1], high > 2 * marks[-1] - limits[-1])
        note = "Each value takes the color of the nearest number."
    else:  # the ramp names the lower end of each step
        texts = [number(v) if math.isfinite(v) else "lower" for v in ramp.values]
        note = "Each color holds from its number up to the next."
    cells = [Cell(to_hex(color), text) for color, text in zip(ramp.colors, texts)]
    return Legend(title, tuple(reversed(cells)), note=note)


def _say_what_lies_beyond(texts: list[str], below: bool, above: bool) -> None:
    """Values beyond the ends of a ramp are drawn in its last color. The labels there say so."""
    if above:
        texts[-1] += " and up"
    if below:
        texts[0] += " and below"


def color_strength(away: np.ndarray | float) -> np.ndarray | float:
    """How strong a color is on a wheel of blended directions, by its share of the way from the middle to the rim."""
    return np.clip((away - 0.3) / 0.4, 0, 1)


def _titled(name: str, unit: str) -> str:
    return f"{name} ({unit})" if unit else name
