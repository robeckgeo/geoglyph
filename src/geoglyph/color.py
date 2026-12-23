"""Color ramps for measures, palettes for classes, and the files they come from."""

from __future__ import annotations

import math
import os
import re
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from .errors import GeoglyphError

RGBA = tuple[int, int, int, int]

#: Colors for classes that come without any. Each is the one farthest from all before it, judged by the
#: worse of normal vision and simulated red- and green-blindness.
CLASS_COLORS = (
    "#2277CC #CCDD00 #DD4400 #FFAAFF #881166 #00BB99 #DD9922 #996688 #AA88FF #774411 #5533BB #55EEBB "
    "#338844 #7799CC #EECC88 #005588 #FF7777 #77CCCC #AA44AA #AA2244 #006644 #7777FF #DDBB00 #999955"
).split()
#: Two colors at least this far apart (OKLab distance times 100) are easy to tell apart side by side.
CLEARLY_DIFFERENT = 12.0

NAMED_COLORS = {
    "white": "#FFFFFF", "black": "#000000", "red": "#FF0000", "green": "#00FF00", "blue": "#0000FF",
    "yellow": "#FFFF00", "magenta": "#FF00FF", "cyan": "#00FFFF", "aqua": "#00BFFF", "gray": "#BEBEBE",
    "grey": "#BEBEBE", "orange": "#FFA500", "brown": "#A52A2A", "purple": "#A020F0", "violet": "#EE82EE",
    "indigo": "#4B0082",
}  # fmt: skip


def parse_color(color: str | Sequence[int]) -> RGBA:
    """A color as red, green, blue and alpha, 0 to 255.

    Args:
        color: "#RRGGBB", "#RRGGBBAA" (both also without the #), "r,g,b", "r,g,b,a", three or four numbers, or
            a name gdaldem knows.
    """
    original = color
    if isinstance(color, str):
        color = NAMED_COLORS.get(color.strip().lower(), color.strip())
        if re.fullmatch(r"#?(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", color):
            color = bytes.fromhex(color.lstrip("#"))
        else:
            color = re.split(r"[,\s]+", color)
    try:
        parts = [int(float(part)) for part in color]
    except (TypeError, ValueError):
        parts = []
    if len(parts) not in (3, 4) or not all(0 <= part <= 255 for part in parts):
        raise GeoglyphError(f'"{original}" is not a color. Write it as #RRGGBB or as r,g,b.')
    return (*parts, 255)[:4]


def to_hex(color: Sequence[float]) -> str:
    """A color as "#RRGGBB"."""
    return "#{:02X}{:02X}{:02X}".format(*(int(round(float(part))) for part in color[:3]))


@dataclass(frozen=True)
class Ramp:
    """Colors at rising values, blended in between.

    Attributes:
        values: Where each color stands, rising.
        colors: One color for each value.
        relative: The values are shares (0 to 1) of whatever range is drawn.
        steps: Do not blend. Each color holds from its value up to the next.
        center: The value that gets the middle color of a diverging ramp. None for all others.
        sea: The height up to which its colors are those of the sea. None for a ramp without any.
        below: Colors for dry land below sea level, by height in meters. A relative ramp of land colors can bring them.
        description: What it looks like and who made it.
    """

    values: tuple[float, ...]
    colors: tuple[RGBA, ...]
    relative: bool = False
    steps: bool = False
    center: float | None = None
    sea: float | None = None
    below: Ramp | None = None
    description: str = ""

    def __post_init__(self):
        if not self.values or len(self.values) != len(self.colors):
            raise GeoglyphError("A color ramp needs at least one value, and one color for each.")
        if any(b < a for a, b in zip(self.values, self.values[1:])):
            raise GeoglyphError("The values of a color ramp must rise.")
        if self.center is not None and not self.relative and not self.values[0] <= self.center <= self.values[-1]:
            raise GeoglyphError("The center of a color ramp must lie between its ends.")
        if self.sea is not None and self.relative:
            raise GeoglyphError("A color ramp with a sea needs heights in meters, not percent.")

    @classmethod
    def of(cls, stops: Iterable[tuple[float | str, str | Sequence[int]]], *, steps: bool = False) -> Ramp:
        """A ramp from (value, color) pairs. Values such as "50%" make it relative."""
        pairs = [(str(value).strip(), parse_color(color)) for value, color in stops]
        relative = any(value.endswith("%") for value, _ in pairs)
        try:
            numbers = [(float(value.rstrip("%")) / (100 if relative else 1), color) for value, color in pairs]
        except ValueError as error:
            raise GeoglyphError(f"A color ramp has a value that is not a number: {error}") from error
        numbers.sort(key=lambda pair: pair[0])
        return cls(tuple(v for v, _ in numbers), tuple(c for _, c in numbers), relative, steps)

    def between(self, low: float, high: float) -> Ramp:
        """The ramp laid over a range of values.

        A diverging ramp keeps its middle color at its center, and gives a range on one side of that only the colors
        of that side.
        """
        ends = [0.0, 1.0] if self.relative else [self.values[0], self.values[-1]]
        places = [low, high]
        if self.center is not None:
            if not low < self.center < high:
                return self.part(self._middle, above=low >= self.center).between(low, high)
            ends.insert(1, self._middle)
            places.insert(1, self.center)
        values = tuple(float(np.interp(v, ends, places)) for v in self.values)
        return replace(self, values=values, relative=False, sea=None, below=None)

    @property
    def _middle(self) -> float:
        """Where the center of a diverging ramp stands among its values."""
        return 0.5 if self.relative else self.center

    def part(self, at: float, above: bool) -> Ramp:
        """The part of the ramp from one of its values up, or the one below. The color can jump in between."""
        stops = list(zip(self.values, self.colors))
        here = [color for value, color in stops if value == at] or [self.color(at)]
        if above:
            stops = [(at, here[-1]), *(stop for stop in stops if stop[0] > at)]
        else:
            stops = [*(stop for stop in stops if stop[0] < at), (at, here[0])]
        values, colors = zip(*stops)
        return replace(self, values=values, colors=colors, relative=False, center=None, sea=None, below=None)

    def discrete(self, at: Sequence[float] | None = None) -> Ramp:
        """The ramp without blending. Every value takes the color of the nearest stop, or of the nearest in `at`."""
        values, colors = (self.values, self.colors) if at is None else (tuple(at), tuple(map(self.color, at)))
        limits = ((a + b) / 2 for a, b in zip(values, values[1:]))
        return replace(self, values=(-math.inf, *limits), colors=colors, steps=True, center=None)

    def around_center(self, low: float, high: float) -> tuple[float, float]:
        """A range of values, widened so that it reaches equally far to both sides of the center."""
        if self.center is None:
            return low, high
        reach = max(self.center - low, high - self.center)
        return self.center - reach, self.center + reach

    @property
    def has_alpha(self) -> bool:
        return any(color[3] < 255 for color in self.colors)

    def table(self) -> str:
        """The ramp as a color file, for `gdaldem color-relief`, for a GIS and for :func:`read_colors`."""
        if self.steps:
            raise GeoglyphError("A color file blends its colors, so it cannot hold a ramp made of steps.")
        lines = [f"# {self.description}"] if self.description else []
        lines += [f"# {key}: {at:.10g}" for key, at in (("center", self.center), ("sea", self.sea)) if at is not None]
        for value, color in zip(self.values, self.colors):
            place = f"{100 * value:.6g}%" if self.relative else f"{value:.10g}"
            lines.append(" ".join((place, *map(str, color if self.has_alpha else color[:3]))))
        return "\n".join(lines)

    def channel(self, values: np.ndarray, index: int) -> np.ndarray:
        """One channel (0 red, 1 green, 2 blue, 3 alpha) of the colors at the given values, 0 to 255."""
        levels = np.array([color[index] for color in self.colors], np.float32)
        if self.steps:
            return levels[np.clip(np.searchsorted(self.values, values, side="right") - 1, 0, None)]
        return np.interp(values, self.values, levels).astype(np.float32)

    def color(self, value: float) -> RGBA:
        """The color at one value."""
        return tuple(int(round(float(self.channel(np.array([value]), i)[0]))) for i in range(4))


@dataclass(frozen=True)
class ClassColor:
    """One class: its code in the raster, its name and its color."""

    value: float
    name: str
    color: RGBA


@dataclass(frozen=True)
class Palette:
    """The classes of a raster, in the order a legend lists them."""

    classes: tuple[ClassColor, ...]

    @classmethod
    def of(cls, classes: Mapping | Iterable) -> Palette:
        """A palette from codes, names and colors.

        Args:
            classes: `{code: (name, color)}`, `{code: color}`, or rows of (code, name, color).
        """
        if isinstance(classes, Mapping):
            rows = [(code, *entry) if isinstance(entry, tuple | list) and len(entry) == 2 else (code, "", entry)
                    for code, entry in classes.items()]  # fmt: skip
        else:
            rows = [tuple(row) for row in classes]
        out = []
        for row in rows:
            if len(row) != 3:
                raise GeoglyphError(f"A class needs a code, a name and a color, not {row!r}.")
            out.append(ClassColor(_whole(row[0]), str(row[1]) or f"Value {_whole(row[0])}", parse_color(row[2])))
        codes = [entry.value for entry in out]
        if len(set(codes)) != len(codes):
            raise GeoglyphError("A palette lists the same code twice.")
        return cls(tuple(out))

    def completed(self, values: Iterable[float]) -> Palette:
        """The palette with a color for every value it does not list, chosen to stand apart from its own."""
        listed = {entry.value for entry in self.classes}
        missing = sorted({_whole(v) for v in values} - listed)
        colors = pick_colors(missing, [entry.color for entry in self.classes])
        return Palette(self.classes + tuple(ClassColor(v, f"Value {v}", c) for v, c in zip(missing, colors)))


def pick_colors(values: Sequence[float], taken: Sequence[RGBA] = ()) -> list[RGBA]:
    """Colors for class codes, clearly different from each other and from the colors already in use.

    A code asks for the same place in the list in every raster, so class 3 looks alike from tile to tile.
    """
    options = [parse_color(color) for color in CLASS_COLORS]
    options += [tuple(round(c + (255 - c) * 0.5) for c in o[:3]) + (255,) for o in options]  # pale, if 24 run out
    gaps = np.full(len(options), np.inf)
    if taken:
        gaps = np.linalg.norm(_oklab(options)[:, None] - _oklab(taken)[None], axis=2).min(axis=1)
    free, out = list(range(len(options))), []
    for order, value in enumerate(values):
        wish = (int(value) - 1 if float(value).is_integer() else order) % len(CLASS_COLORS)
        if not free:
            free = list(range(len(options)))
        good = [i for i in free if gaps[i] >= CLEARLY_DIFFERENT]
        near = [i for i in good if i < len(CLASS_COLORS)] or good
        choice = min(near, key=lambda i: (i - wish) % len(CLASS_COLORS)) if near else max(free, key=lambda i: gaps[i])
        free.remove(choice)
        out.append(options[choice])
    return out


def _oklab(colors: Sequence[RGBA]) -> np.ndarray:
    """Colors in OKLab times 100, where equal distances look about equally different."""
    c = np.array([color[:3] for color in colors], float) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    lms = c @ np.array([[0.4122214708, 0.2119034982, 0.0883024619], [0.5363325363, 0.6806995451, 0.2817188376],
                        [0.0514459929, 0.1073969566, 0.6299787005]])  # fmt: skip
    return 100 * np.cbrt(lms) @ np.array([[0.2104542553, 1.9779984951, 0.0259040371],
                                          [0.7936177850, -2.4285922050, 0.7827717662],
                                          [-0.0040720468, 0.4505937099, -0.8086757660]])  # fmt: skip


def _whole(value: float | str) -> float | int:
    """A class code as an int where it is one."""
    number = float(value)
    return int(number) if number.is_integer() else number


# --- Files ---------------------------------------------------------------------------------------------


_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def read_colors(path: str | os.PathLike, *, classes: bool = False, steps: bool = False) -> Ramp | Palette:
    """Reads a color file.

    Args:
        path: A QGIS style (.qml), a GMT palette (.cpt), a Geosoft color table (.tbl), or text with a value and
            a color on each line: a gdaldem color file, an ArcGIS .clr file, or `code,name,#RRGGBB`. The comment
            `# center: 0` names the value that gets the middle color of a diverging ramp, and `# sea: 0` the height
            up to which the colors are those of the sea.
        classes: Read a text file as classes and not as a ramp.
        steps: Read a text file as a ramp whose colors do not blend.
    """
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise GeoglyphError(f"Cannot read the colors in {file}: {error}") from error
    if file.suffix.lower() == ".qml":
        return _from_qml(text, file)
    if file.suffix.lower() == ".tbl":
        return _from_tbl(text, file)
    if file.suffix.lower() == ".cpt" or "COLOR_MODEL" in text:
        return _from_cpt(text, file)
    rows = [row for row in map(_parse_line, text.splitlines()) if row]
    if not rows:
        raise GeoglyphError(f"{file} holds no colors.")
    if classes:
        return Palette.of([(value, name, color) for value, name, color in rows])
    ramp = Ramp.of([(value, color) for value, _, color in rows], steps=steps)
    named = re.findall(rf"^#\s*(center|sea):\s*({_NUMBER})\s*$", text, re.MULTILINE)
    return replace(ramp, **{key: float(value) for key, value in named})


def _parse_line(line: str) -> tuple[str, str, RGBA] | None:
    """Value, name and color of one line, or None for comments, blank lines and the nodata color."""
    line = line.strip()
    if not line or line.startswith(("#", "//", "INTERPOLATION")):
        return None
    parts = [p.strip() for p in line.split(",")] if "," in line else re.split(r"[\s:]+", line)
    value, rest = parts[0], [p for p in parts[1:] if p]
    if value.lower() in ("nv", "default"):
        return None
    if not re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?%?", value):
        if re.search(r"\d", value):
            raise GeoglyphError(f'Cannot read the color line "{line}".')
        return None  # a header
    # A color in numbers comes right after the value or, where commas part the fields, anywhere.
    is_number = [bool(re.fullmatch(r"\d+(\.0*)?", part)) for part in rest]
    starts = range(len(rest) - 2) if "," in line else range(min(1, len(rest)))
    start = next((i for i in starts if is_number[i : i + 3] == [True] * 3), None)
    if start is not None:
        stop = start + (4 if is_number[start : start + 4] == [True] * 4 else 3)
        color, names = parse_color(rest[start:stop]), rest[:start] + rest[stop:]
    else:
        at = next((i for i, p in enumerate(rest) if p.startswith("#")), None)
        if at is None:
            at = next((i for i, p in enumerate(rest) if p.lower() in NAMED_COLORS), None)
        if at is None:
            raise GeoglyphError(f'Cannot find a color in the line "{line}".')
        color, names = parse_color(rest[at]), rest[:at] + rest[at + 1 :]
    return value, " ".join(n for n in names if not n.startswith("#")), color


def _from_qml(text: str, file: Path) -> Ramp | Palette:
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise GeoglyphError(f"{file} is not a QGIS style: {error}") from error

    def color(item: ElementTree.Element) -> RGBA:
        return (*parse_color(item.get("color", ""))[:3], int(item.get("alpha", 255)))

    entries = root.findall(".//paletteEntry")
    if entries:
        return Palette.of([(e.get("value"), e.get("label") or "", color(e)) for e in entries])
    shader = root.find(".//colorrampshader")
    items = shader.findall("item") if shader is not None else []
    if not items:
        raise GeoglyphError(f"{file} has no color ramp and no palette for a single band.")
    kind = (shader.get("colorRampType") or "INTERPOLATED").upper()
    if kind == "EXACT":
        return Palette.of([(i.get("value"), i.get("label") or "", color(i)) for i in items])
    colors = [color(item) for item in items]
    values = [float(item.get("value")) for item in items]
    if kind == "DISCRETE":  # QGIS names the top of each step, a Ramp the bottom
        tops = [float(np.nextafter(np.float32(v), np.float32(np.inf))) for v in values[:-1]]
        return Ramp((-np.inf, *tops), tuple(colors), steps=True)
    return Ramp(tuple(values), tuple(colors))


#: Names of the columns in a Geosoft color table: light (red, green, blue) or ink (cyan, magenta, yellow, black).
_TBL_COLUMNS = {
    "red": "r", "grn": "g", "green": "g", "blu": "b", "blue": "b", "cyn": "c", "cyan": "c", "mag": "m",
    "magenta": "m", "yel": "y", "yellow": "y", "blk": "k", "black": "k",
}  # fmt: skip


def _from_tbl(text: str, file: Path) -> Ramp:
    """A Geosoft color table: the columns named in braces, then a color on each line, lowest value first."""
    head = re.match(r"\s*\{([^}]*)\}", text)
    names = [_TBL_COLUMNS.get(name, name) for name in head[1].lower().split()] if head else []
    rows = [line.split() for line in text.splitlines()[1:] if line.strip("\x1a ")]
    try:
        columns = dict(zip(names, np.array(rows, float).T, strict=True))
        if set(columns) == set("rgb"):
            parts = [columns[light] for light in "rgb"]
        elif set("cmy") <= set(columns) <= set("cmyk"):
            parts = [255 - columns[ink] - columns.get("k", 0) for ink in "cmy"]
        else:
            raise ValueError
    except ValueError:
        raise GeoglyphError(f"{file} is not a Geosoft color table with RGB or CMYK colors.") from None
    colors = np.clip(np.stack(parts, axis=1), 0, 255).round().astype(int).tolist()
    return Ramp(tuple(np.linspace(0, 1, len(colors)).tolist()), tuple((*c, 255) for c in colors), relative=True)


def _from_cpt(text: str, file: Path) -> Ramp:
    """A GMT color palette: on each line, a value and a color for both ends of one piece of the ramp."""
    if re.search(r"COLOR_MODEL\s*=\s*\+?(HSV|CMYK)", text, re.IGNORECASE):
        raise GeoglyphError(f"{file} has HSV or CMYK colors. Geoglyph reads GMT palettes with RGB colors.")
    stops: list[tuple[float, RGBA]] = []
    for line in text.splitlines():
        parts = line.split(";")[0].split()
        if not parts or parts[0][0] in "#BFN":  # comments, and the colors for values outside and for nodata
            continue
        if parts[-1] in ("L", "U", "B"):  # which end of the piece GMT labels
            parts.pop()
        half = len(parts) // 2
        try:
            for value, *color in (parts[:half], parts[half:]):
                if len(color) == 1 and color[0].isdigit():  # a gray
                    color *= 3
                stop = float(value), parse_color(" ".join(color).replace("/", " "))
                if not stops or stop != stops[-1]:
                    stops.append(stop)
        except (ValueError, GeoglyphError):
            raise GeoglyphError(f'{file}: cannot read the color line "{line}".') from None
    values, colors = zip(*stops) if stops else ((), ())
    ramp = Ramp(values, colors)
    # GMT keeps most palettes between 0 and 1, or between -1 and 1 around a hinge. It lays them over the range
    # that the file names, or else over the data.
    hinged = values[0] == -1 and "_HINGE" in text
    if values[-1] != 1 or not (hinged or values[0] == 0):
        return ramp
    span = re.search(rf"^#\s*RANGE\s*=\s*({_NUMBER})/({_NUMBER})", text, re.MULTILINE)
    if span:
        low, high = float(span[1]), float(span[2])
        if hinged:
            return replace(ramp, values=tuple(-v * low if v < 0 else v * high for v in values))
        return ramp.between(low, high)
    if hinged:
        return replace(ramp, values=tuple((v + 1) / 2 for v in values), relative=True, center=0.0)
    return replace(ramp, relative=True)
