"""What a legend says, apart from how it is drawn. The balloon and the legend image share it."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from .color import to_hex
from .labels import number, one_by_one
from .paint import ClassPainter, Painter, TerrainPainter, ValuePainter
from .source import Source

#: Color cells in a smooth ramp, top to bottom. Enough to look smooth at a few pixels each.
BAR_CELLS = 30
#: Colors around the wheel of blended directions.
WHEEL_COLORS = 120
#: A legend lists the largest classes up to this many.
MAX_ENTRIES = 40
LEVEL_IS_WHITE = "Level ground is white."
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
        entries: Classes, or colors beside the ramp such as the sea.
        compass: Colors around a circle, clockwise from north, for directions: eight, or many where they blend.
        note: A sentence under the legend.
    """

    title: str = ""
    bar: tuple[Cell, ...] = ()
    step: int = 1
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
    style, survey = painter.style, painter.survey
    sea = _water(painter) if painter.has_sea or painter.has_own_water else ()
    if style.field == "none" or (style.field == "elevation" and style.colors.relative and not survey.sample.size):
        return Legend(entries=sea)  # shading alone, or nothing but water
    if style.field == "aspect":
        ramp = painter.ramp
        if [*painter.marks[:1], *painter.marks[-1:]] == [0, 360] and ramp.colors[0] == ramp.colors[-1]:  # goes around
            count = len(COMPASS_LETTERS) if ramp.steps else WHEEL_COLORS
            ring = (to_hex(ramp.color(360 * i / count)) for i in range(count))
            return Legend(title="Slope faces", compass=tuple(ring), entries=sea)
        legend = _with_bar(painter, _titled("Slope faces", "degrees from north"), 0.0, 360.0, sea)
        return replace(legend, note=f"{legend.note} {LEVEL_IS_WHITE}".strip())
    if style.field == "slope":
        return _with_bar(painter, _titled("Slope", "degrees"), 0.0, 90.0, sea)
    low, high = survey.low * source.meters, survey.high * source.meters
    if painter.sea_rule == "all" and not style.holds_sea:  # all that the ramp shows lies higher
        low = max(low, painter.sea_level)
    return _with_bar(painter, _titled("Elevation", "m"), low, high, sea)


def _water(painter: TerrainPainter) -> tuple[Entry, ...]:
    """Water as one color, and the sea by depth where the raster holds real depths and not just an uneven surface."""
    survey = painter.survey
    # A sea that goes by height alone was not counted by the survey.
    share = None if painter.sea_rule == "all" else survey.water / (survey.posts - survey.voids)
    surface = Entry(to_hex(painter.water_color), "Water" if painter.has_own_water else "Sea", share)
    deeper = (Entry(to_hex(painter.sea_ramp.color(-depth)), f"Sea, {number(depth)} m deep") for depth in painter.depths)
    return (surface, *deeper)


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


def _with_bar(painter: Painter, title: str, low: float, high: float, entries: tuple[Entry, ...] = ()) -> Legend:
    """A ramp from its highest value down to its lowest, where the values in the raster go from `low` to `high`."""
    ramp, marks = painter.ramp, painter.marks
    if ramp.steps:
        return _with_blocks(ramp, marks, title, low, high, entries)
    texts = [number(v, marks) for v in marks]
    slack = 0.005 * (marks[-1] - marks[0])
    _say_what_lies_beyond(texts, low < marks[0] - slack, high > marks[-1] + slack)
    step = max(2, round(BAR_CELLS / max(1, len(marks) - 1)))
    at = np.interp(np.arange((len(marks) - 1) * step + 1), np.arange(len(marks)) * step, marks)
    cells = [Cell(to_hex(ramp.color(v)), texts[i // step] if i % step == 0 else "") for i, v in enumerate(at)]
    return Legend(title, tuple(reversed(cells)), step, entries)


def _with_blocks(ramp, marks, title: str, low: float, high: float, entries: tuple[Entry, ...]) -> Legend:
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
    return Legend(title, tuple(reversed(cells)), 1, entries, note=note)


def _say_what_lies_beyond(texts: list[str], below: bool, above: bool) -> None:
    """Values beyond the ends of a ramp are drawn in its last color. The labels there say so."""
    if above:
        texts[-1] += " and up"
    if below:
        texts[0] += " and below"


def _titled(name: str, unit: str) -> str:
    return f"{name} ({unit})" if unit else name
