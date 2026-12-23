"""What a legend says, apart from how it is drawn. The balloon and the legend image share it."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .color import to_hex
from .paint import SHALLOW, ClassPainter, Painter, TerrainPainter, ValuePainter
from .source import Source

#: Color cells in a ramp, top to bottom. Enough to look smooth at a few pixels each.
BAR_CELLS = 30
#: A legend lists the largest classes up to this many.
MAX_ENTRIES = 40
COMPASS = (315, 0, 45, 270, None, 90, 225, 180, 135)
COMPASS_LETTERS = ("NW", "N", "NE", "W", "", "E", "SW", "S", "SE")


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
        step: Cells from one label to the next.
        entries: Classes, or colors beside the ramp such as the sea.
        compass: Nine colors around a level center, in reading order from northwest, or empty.
        note: A sentence under the legend.
    """

    title: str = ""
    bar: tuple[Cell, ...] = ()
    step: int = 1
    entries: tuple[Entry, ...] = ()
    compass: tuple[str, ...] = ()
    note: str = ""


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
    sea = _water(painter, source) if painter.has_sea or painter.has_own_water else ()
    if style.field == "elevation":
        if style.colors.relative and not survey.sample.size:
            return Legend(entries=sea)  # nothing but water
        low, high = survey.low * source.meters, survey.high * source.meters
        if painter.sea_rule == "all":  # all land lies higher
            low = max(low, painter.sea_level)
        out = _with_bar(painter, _titled("Elevation", "m"), low, high)
        return Legend(out.title, out.bar, out.step, sea)
    if style.field == "slope":
        out = _with_bar(painter, _titled("Slope", "degrees"), 0.0, 90.0)
        return Legend(out.title, out.bar, out.step, sea)
    if style.field == "aspect" and painter.table is not None:
        colors = {c.value: _shown_color(c.color, c.value in style.transparent) for c in painter.palette.classes}
        ring = [colors.get(direction, "") if direction is not None else colors.get(-1, "") for direction in COMPASS]
        if all(direction in colors for direction in COMPASS if direction is not None):
            return Legend(title="Slope faces", compass=tuple(ring))
        return Legend(
            title="Slope faces", entries=tuple(Entry(colors[c.value], c.name) for c in painter.palette.classes)
        )
    if style.field == "aspect":
        ramp = painter.ramp
        if ramp.colors[0] == ramp.colors[-1] and (ramp.values[0], ramp.values[-1]) == (0, 360):  # goes around
            ring = tuple("#FFFFFF" if direction is None else to_hex(ramp.color(direction)) for direction in COMPASS)
            return Legend(title="Slope faces", compass=ring, note="The colors blend from one direction to the next.")
        return _with_bar(painter, _titled("Slope faces", "degrees from north"), 0.0, 360.0)
    return Legend(entries=sea)


def _water(painter: TerrainPainter, source: Source) -> tuple[Entry, ...]:
    """Water as one color, and the sea by depth where the raster holds real depths and not just an uneven surface."""
    survey, ramp = painter.survey, painter.sea_ramp
    share, lowest = survey.water / (survey.posts - survey.voids), survey.sea_low
    if painter.sea_rule == "all":  # goes by height alone, so the survey did not count it
        share, lowest = None, survey.low * source.meters
    surface = Entry(to_hex(painter.water_color), "Water" if painter.has_own_water else "Sea", share)
    lowest -= painter.sea_surface
    if not painter.has_sea or len(ramp.values) < 2 or lowest > SHALLOW:
        return (surface,)
    if ramp is painter.style.sea:
        depths = [-v for v in reversed(ramp.values) if lowest <= v < 0] or [-lowest]
    else:  # laid over the depths in this raster, so its own are not round any more
        depths = round_depths(-lowest)
    return (surface, *(Entry(to_hex(ramp.color(-depth)), f"Sea, {number(depth)} m deep") for depth in depths))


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
    """A ramp as cells from high to low, with labels at its own stops or at round numbers."""
    ramp = painter.ramp
    bottom, top = ramp.values[0], ramp.values[-1]
    if ramp.steps:
        cells = [Cell(to_hex(c), number(v) if math.isfinite(v) else "lower") for v, c in zip(ramp.values, ramp.colors)]
        return Legend(title, tuple(reversed(cells)))
    marks = sorted(set(ramp.values))  # a value stands twice where the color jumps
    if not painter.own_stops or len(marks) > 20:
        marks = round_numbers(bottom, top)
    texts = [number(v, marks) for v in marks]
    # Values beyond the ends of the ramp are drawn in its last color, and the label says so.
    if high > top + 0.005 * (top - bottom):
        texts[-1] += " and up"
    if low < bottom - 0.005 * (top - bottom):
        texts[0] += " and below"
    step = max(1, round(BAR_CELLS / max(1, len(marks) - 1)))
    at = np.interp(np.arange((len(marks) - 1) * step + 1), np.arange(len(marks)) * step, marks)
    cells = [Cell(to_hex(ramp.color(v)), texts[i // step] if i % step == 0 else "") for i, v in enumerate(at)]
    return Legend(title, tuple(reversed(cells)), step)


def _titled(name: str, unit: str) -> str:
    return f"{name} ({unit})" if unit else name


def round_numbers(low: float, high: float, count: int = 5) -> list[float]:
    """The two ends and round numbers between them, none too close to an end."""
    rough = (high - low) / count
    power = 10.0 ** math.floor(math.log10(rough))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= rough * 0.999)
    first = math.ceil((low + 0.55 * step) / step)
    inner = []
    while first * step <= high - 0.55 * step:
        inner.append(first * step)
        first += 1
    return [low, *inner, high]


def round_depths(deepest: float, count: int = 5) -> list[float]:
    """The largest depths of 1, 2, 5, 10 meters and so on that are there, from shallow to deep."""
    steps = [m * 10**power for power in range(5) for m in (1, 2, 5)]
    return [step for step in steps if step <= deepest][-count:]


def span(low: float, high: float) -> str:
    """A range for people, with the same decimals at both ends."""
    width = high - low
    decimals = 1 if width >= 20 else 2 if width >= 2 else 4
    if low == round(low) and high == round(high):
        decimals = 0
    return f"{low:,.{decimals}f} to {high:,.{decimals}f}"


def number(value: float, among: list[float] | None = None) -> str:
    """A number for people, with as many decimals as its neighbors need."""
    if among and len(among) > 1:
        gap = min((b - a for a, b in zip(among, among[1:]) if b > a), default=1.0)
        decimals = max(0, min(6, 1 - math.floor(math.log10(gap)))) if gap < 10 else 0
        if all(abs(v - round(v)) < 1e-9 for v in among):
            decimals = 0
    else:
        decimals = 0 if abs(value - round(value)) < 1e-9 or abs(value) >= 100 else 1 if abs(value) >= 10 else 2
    text = f"{value:,.{decimals}f}"
    return text.lstrip("-") if float(text.replace(",", "")) == 0 else text
