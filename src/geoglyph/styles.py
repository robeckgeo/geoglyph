"""What a picture shows: the field that is colored, its colors, the shading over it, and what is clear.

A style is data. New products are new entries in a TOML file, or new :class:`Style` objects, and not new
code. The built-in styles are in the `packs` folder beside this module and are written the same way.
"""

from __future__ import annotations

import fnmatch
import math
import os
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields, replace
from pathlib import Path

from .color import Palette, Ramp, parse_color, read_colors
from .errors import GeoglyphError

#: What a style can color. "none" leaves the shading to stand alone.
FIELDS = ("value", "elevation", "slope", "aspect", "none")
#: What can shade it. "igor-squared" is the soft shading that keeps level ground at its own color.
SHADES = ("", "hillshade", "igor", "igor-squared")
#: "auto" asks the ocean mask, "all" takes everything at or below sea level as sea, "none" shows no water.
WATER = ("none", "auto", "all")

_PACKS = Path(__file__).parent / "packs"
_RAMPS = Path(__file__).parent / "ramps"


@dataclass(frozen=True)
class Style:
    """How to draw a raster.

    Attributes:
        name: Name on the command line.
        title: Name for people, shown in the balloon and in the legend.
        description: One or two sentences for the balloon.
        field: What the colors stand for, one of FIELDS.
        colors: A ramp for a measure, or a palette for classes. A palette without classes is filled from
            the raster itself.
        discrete: Do not blend the colors of the ramp. Every value takes the color of the nearest number in the
            legend.
        shade: What shades the colors, one of SHADES.
        water: How the sea is found, one of WATER. For elevation models only.
        sea: Colors of the sea by height in meters. Where the land colors are stretched over a raster, these are
            drawn together over its depths.
        value_range: The lowest and the highest value of the ramp. None keeps the values that the ramp itself
            names, and goes by `stretch` if it names none.
        stretch: The percentiles of the values between which such a ramp is laid.
        transparent: Values that are left clear.
        transparent_up_to: Everything at or below this value is left clear.
        derive_at: "source" works slope, aspect and shading out at full resolution and shrinks the result.
            "preview" shrinks the heights first, which keeps a map of directions free of speckle. Shading that counts
            heights more than twice is always worked out that way.
        unit: Unit of the values, for the legend of a raster that names none.
        match: File name patterns that choose this style on their own, such as "*_WBM.tif".
        short: What kind of picture it is, in a word or two such as "relief". The names of layers begin with it, and
            those of files end with it. Without it, layers have the title there and files the name of the style.
    """

    name: str
    title: str = ""
    description: str = ""
    field: str = "value"
    colors: Ramp | Palette | None = None
    discrete: bool = False
    shade: str = ""
    water: str = "none"
    sea: Ramp | None = None
    value_range: tuple[float, float] | None = None
    stretch: tuple[float, float] = (0.0, 100.0)
    transparent: tuple[float, ...] = ()
    transparent_up_to: float | None = None
    derive_at: str = "source"
    unit: str = ""
    match: tuple[str, ...] = ()
    short: str = ""

    def __post_init__(self):
        for attribute, allowed in (
            ("field", FIELDS), ("shade", SHADES), ("water", WATER), ("derive_at", ("source", "preview")),
        ):  # fmt: skip
            if getattr(self, attribute) not in allowed:
                options = ", ".join(f'"{a}"' for a in allowed)
                raise GeoglyphError(f'Style "{self.name}": {attribute} must be one of {options}.')
        for attribute in ("value_range", "stretch"):
            ends = getattr(self, attribute) or (0, 1)
            if len(ends) != 2 or not all(isinstance(end, int | float) for end in ends) or not ends[0] < ends[1]:
                raise GeoglyphError(f'Style "{self.name}": {attribute} takes a low and a high number.')
        if self.field in ("value", "elevation", "slope", "aspect") and self.colors is None:
            raise GeoglyphError(f'Style "{self.name}" needs a ramp or classes.')
        if self.field == "none" and (self.colors is not None or not self.shade):
            raise GeoglyphError(f'Style "{self.name}" is shading alone. It takes no colors, and needs a shade.')
        if (self.transparent or self.transparent_up_to is not None) and self.is_terrain:
            raise GeoglyphError(f'Style "{self.name}" is made from heights. Only values and classes can be left clear.')
        if self.transparent_up_to is not None and self.is_classes:
            raise GeoglyphError(f'Style "{self.name}": list the classes to leave clear in transparent.')
        if self.sea is not None and self.sea.relative:
            raise GeoglyphError(f'Style "{self.name}": sea takes colors at heights in meters, not in percent.')
        if self.is_terrain and self.is_classes:
            raise GeoglyphError(f'Style "{self.name}": {self.field} takes a ramp, not classes.')

    @classmethod
    def categorical(cls, name: str, classes: Mapping | Iterable = (), **more) -> Style:
        """A style for a raster of codes.

        Args:
            name: Short name.
            classes: `{code: (name, color)}`, `{code: color}` or rows of (code, name, color). Codes in the
                raster that are not listed get colors of their own.
            **more: Other attributes of a style, such as `title` or `transparent`.
        """
        return cls(name, colors=Palette.of(classes), **_tuples(more))

    @classmethod
    def continuous(cls, name: str, ramp: str | Iterable | Ramp, **more) -> Style:
        """A style for a raster of measures.

        Args:
            name: Short name.
            ramp: A built-in ramp by name, a color file, or (value, color) pairs.
            **more: Other attributes of a style, such as `title` or `transparent_up_to`.
        """
        return cls(name, colors=load_ramp(ramp), **_tuples(more))

    @property
    def is_terrain(self) -> bool:
        """Whether the style needs heights, and not just any values."""
        return self.field != "value"

    @property
    def is_classes(self) -> bool:
        return isinstance(self.colors, Palette)

    @property
    def label(self) -> str:
        return self.title or self.name

    @property
    def kind(self) -> str:
        """What kind of picture it is, as a layer in a KML says it."""
        words = self.short or self.label
        return words[:1].upper() + words[1:]

    @property
    def holds_sea(self) -> bool:
        """Whether the ramp has the colors of the sea in it, below those of the land."""
        return isinstance(self.colors, Ramp) and self.colors.sea is not None

    @property
    def sea_colors(self) -> Ramp | None:
        """The colors of the sea: the ramp's own if it has some, or else those in `sea`."""
        return self.colors.part(self.colors.sea, above=False) if self.holds_sea else self.sea


def load_ramp(ramp: str | os.PathLike | Iterable | Ramp, folder: Path | None = None, steps: bool = False) -> Ramp:
    """A ramp by its built-in name, from a color file, or from (value, color) pairs."""
    if isinstance(ramp, Ramp):
        return ramp
    if not isinstance(ramp, str | os.PathLike):
        return Ramp.of([tuple(stop) for stop in ramp], steps=steps)
    built_in = _RAMPS / f"{ramp}.txt".lower()
    file = built_in if built_in.is_file() else (folder or Path()) / ramp
    if not file.is_file():
        names = ", ".join(sorted(f.stem for f in _RAMPS.glob("*.txt")))
        raise GeoglyphError(f'There is no ramp "{ramp}". Give a file, or one of: {names}.')
    colors = read_colors(file, steps=steps)
    if not isinstance(colors, Ramp):
        raise GeoglyphError(f"{file} lists classes, not a ramp.")
    if file == built_in:  # its first line says what it looks like and who made it
        colors = replace(colors, description=file.read_text(encoding="utf-8").partition("\n")[0].lstrip("# "))
        dry = file.with_stem(f"{file.stem}-dry")
        if dry.is_file():  # the same colors at fixed heights, which go on below sea level
            colors = replace(colors, below=read_colors(dry).part(0, above=False))
    return colors


def built_in_ramps() -> dict[str, Ramp]:
    """The color ramps that come with the package, by name."""
    return {name: load_ramp(name) for name in sorted(file.stem for file in _RAMPS.glob("*.txt"))}


def load_ramps(ramps: Iterable[str | os.PathLike] | Mapping[str, object]) -> dict[str, Ramp]:
    """Several ramps by name. One that comes without a name takes that of its file."""
    pairs = list(ramps.items()) if isinstance(ramps, Mapping) else [(Path(ramp).stem, ramp) for ramp in ramps]
    out = {name: load_ramp(ramp) for name, ramp in pairs}
    if len(out) < len(pairs):
        raise GeoglyphError("Two of the ramps have the same name, so they would write the same file.")
    return out


def in_ramps(styles: Iterable[Style], ramps: Mapping[str, Ramp], only_measures: bool = False) -> list[Style]:
    """Every style in every one of the ramps, in place of its own colors. Its name and title say in which.

    With `only_measures`, styles that show classes, directions or shading alone stay as they are.
    """
    out = []
    for style in styles:
        if only_measures and (style.field == "aspect" or not isinstance(style.colors, Ramp)):
            out.append(style)
            continue
        for name, ramp in ramps.items():
            words = {"title": f"{style.label}, {name}", "description": ramp.description} if style.is_terrain else {}
            ends = _range_for(style, ramp)
            out.append(replace(style, name=f"{style.name}-{name}", colors=ramp, value_range=ends, **words))
    return out


def _range_for(style: Style, colors: Ramp | Palette) -> tuple[float, float] | None:
    """The range that new colors take over from those of a style, unless they name values themselves."""
    if not isinstance(colors, Ramp) or not colors.relative:
        return None
    if style.value_range is None and isinstance(style.colors, Ramp) and not style.colors.relative:
        values = [value for value in style.colors.values if math.isfinite(value)]
        return (values[0], values[-1]) if values and values[0] < values[-1] else None
    return style.value_range


def load_pack(path: str | os.PathLike) -> dict[str, Style]:
    """Reads the styles in a TOML file.

    Each table is one style, with the attributes of :class:`Style` as keys. In place of `colors` it has
    `ramp` (a built-in name, a file beside the TOML, or a list of [value, color]) or `classes` (a list of
    [code, name, color], or a file). With `steps = true`, each color of the ramp holds from its value up to the
    next. `extends` starts from another style, in the same file or built in. A ramp that names no values takes
    over the range of the one it replaces.
    """
    file = Path(path)
    try:
        tables = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise GeoglyphError(f"Cannot read the styles in {file}: {error}") from error
    out: dict[str, Style] = {}
    for name, table in tables.items():
        if not isinstance(table, dict):
            raise GeoglyphError(f'{file}: "{name}" stands outside a style. Each style is a [table].')
        try:
            out[name] = _style(name, dict(table), file.parent, out)
        except GeoglyphError as error:
            raise GeoglyphError(f"{file}: [{name}] {error}") from error
    return out


def _style(name: str, table: dict, folder: Path, known: Mapping[str, Style]) -> Style:
    base = table.pop("extends", None)
    steps = table.pop("steps", False)
    if "ramp" in table and "classes" in table:
        raise GeoglyphError("has both a ramp and classes. Keep one.")
    if "ramp" in table:
        table["colors"] = load_ramp(table.pop("ramp"), folder, steps)
    elif "classes" in table:
        classes = table.pop("classes")
        table["colors"] = (
            read_colors(folder / classes, classes=True) if isinstance(classes, str) else Palette.of(classes)
        )
    if "sea" in table:
        table["sea"] = load_ramp(table["sea"], folder)
    unknown = set(table) - {f.name for f in fields(Style)}
    if unknown:
        raise GeoglyphError(f"has unknown keys: {', '.join(sorted(unknown))}.")
    table = _tuples(table)
    if base is None:
        return Style(name, **table)
    start = known.get(base) or (_built_in if folder == _PACKS else built_in_styles()).get(base)
    if start is None:
        raise GeoglyphError(f'extends "{base}", which does not exist.')
    changes = {"match": (), "short": "", **table, "name": name}
    if "colors" in table and table.get("field", start.field) == start.field:
        changes.setdefault("value_range", _range_for(start, table["colors"]))
    return replace(start, **changes)


def _tuples(table: Mapping) -> dict:
    return {key: tuple(value) if isinstance(value, list) else value for key, value in table.items()}


_built_in: dict[str, Style] = {}


def built_in_styles() -> dict[str, Style]:
    """The styles that ship with the package, by name."""
    if not _built_in:
        for file in ("terrain", "general", "copernicus", "worldcover"):
            _built_in.update(load_pack(_PACKS / f"{file}.toml"))
    return dict(_built_in)


def catalog(packs: Iterable[str | os.PathLike | Mapping[str, Style] | Style] = ()) -> dict[str, Style]:
    """The built-in styles together with those of the given packs, which win where names are equal.

    Args:
        packs: TOML files, dictionaries of styles, or single styles.
    """
    found: dict[str, Style] = {}
    for pack in packs:
        if isinstance(pack, Style):
            found[pack.name] = pack
        else:
            found.update(pack if isinstance(pack, Mapping) else load_pack(pack))
    # Styles from outside come first, so that their file name patterns are asked first.
    return found | {name: style for name, style in built_in_styles().items() if name not in found}


def matching(filename: str, styles: Mapping[str, Style]) -> list[Style]:
    """The styles whose file name patterns fit, from the first pack that has any."""
    name = os.path.basename(filename).lower()
    fits = [s for s in styles.values() if any(fnmatch.fnmatchcase(name, p.lower()) for p in s.match)]
    built_in = built_in_styles()
    outside = [s for s in fits if built_in.get(s.name) is not s]
    return outside or fits


def from_color_table(name: str, entries: Mapping[int, tuple[str, tuple]], title: str = "") -> Style:
    """A style from the colors stored in a raster: `{code: (name, color)}`."""
    clear = tuple(code for code, (_, color) in entries.items() if parse_color(color)[3] == 0)
    return Style.categorical(name, entries, title=title or "Classes", transparent=clear)
