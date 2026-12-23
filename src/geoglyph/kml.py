"""The KML beside a picture: where it goes on the globe, and a balloon with its legend and details."""

from __future__ import annotations

import math
import os
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from urllib.parse import quote

import jinja2

from .color import parse_color, to_hex
from .grid import KmlBox
from .legend import COMPASS_LETTERS, FADES_TO_WHITE, SEA_TITLE, Cell, Legend, color_strength
from .writers import move_into_place

#: Cells across the wheel of blended directions in a balloon, and the size of each in pixels.
WHEEL_CELLS, WHEEL_CELL = 21, 4
#: The height that the color bars of a balloon share, and the least that a label needs, in pixels.
BARS_HEIGHT, LABEL_HEIGHT = 150, 12

#: Banner colors of U.S. classification markings, by the words a marking starts with.
BANNERS = (
    ("TOP SECRET//SCI", "#FCE83A"),
    ("TOP SECRET", "#FF8C00"),
    ("SECRET", "#C8102E"),
    ("CONFIDENTIAL", "#0033A0"),
    ("CUI", "#502B85"),
    ("CONTROLLED UNCLASSIFIED", "#502B85"),
    ("UNCLASSIFIED", "#007A33"),
)


@dataclass(frozen=True)
class Marking:
    """A classification marking and the color of its banner."""

    text: str
    color: str
    ink: str


@dataclass(frozen=True)
class Layer:
    """A picture as a KML shows it.

    Attributes:
        kind: What kind of picture it is, such as "Relief".
        raster: The name of the raster it shows.
        image: The picture file.
        box: Its place on the globe.
        balloon: HTML of its balloon.
        distance: How far away the viewer stands, in meters.
    """

    kind: str
    raster: str
    image: Path
    box: KmlBox
    balloon: str
    distance: float

    @property
    def name(self) -> str:
        """Its name in the list of layers. The kind stands first, so that a narrow list shows it too."""
        return f"{self.kind}: {self.raster}"

    @property
    def longitude(self) -> float:
        return (self.box.east + self.box.west) / 2

    @property
    def latitude(self) -> float:
        return (self.box.north + self.box.south) / 2


@dataclass
class Folder:
    """A folder of layers and further folders.

    Attributes:
        name: Its name.
        layers: Pictures directly in it.
        folders: Folders in it.
        one_at_a_time: Its layers cover the same ground, so only one shows at a time.
    """

    name: str
    layers: list[Layer] = field(default_factory=list)
    folders: list[Folder] = field(default_factory=list)
    one_at_a_time: bool = False


@cache
def _templates() -> jinja2.Environment:
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(Path(__file__).parent / "templates"),
        autoescape=True,
        trim_blocks=True,
        lstrip_blocks=True,
        undefined=jinja2.StrictUndefined,
    )


def marking_for(text: str | None) -> Marking | None:
    """The banner for a marking. None, and never "UNCLASSIFIED", if the caller gives none."""
    if not text or not text.strip():
        return None
    text = " ".join(text.split())
    color = next((c for words, c in BANNERS if text.upper().startswith(words)), "#444444")
    return Marking(text, color, _ink(color))


def balloon(
    name: str,
    title: str,
    description: str,
    legend: Legend,
    facts: Sequence[tuple[str, Sequence[str]]],
    info: Mapping[str, object] | None = None,
) -> str:
    """The HTML of a balloon.

    Args:
        name: The raster.
        title: What the picture shows.
        description: A sentence or two about it.
        legend: Its legend.
        facts: The details, as headings with lines.
        info: Lines to show above the details. "classification" becomes a banner instead.
    """
    rows = {str(key): str(value) for key, value in (info or {}).items() if str(value).strip()}
    marking = next((value for key, value in rows.items() if key.lower() == "classification"), None)
    notes = legend.note, FADES_TO_WHITE if len(legend.compass) > len(COMPASS_LETTERS) else ""
    return _filled(
        "balloon.html.j2",
        name=name,
        title=title,
        description=description,
        legend=legend,
        bar=_bar(legend, legend.bar),
        sea=_bar(legend, legend.sea),
        facts=facts,
        info=[(key, value) for key, value in rows.items() if key.lower() != "classification"],
        marking=marking_for(marking),
        compass=_compass(legend.compass),
        wheel_cell=WHEEL_CELL,
        notes=[note for note in notes if note],
        sea_title=SEA_TITLE,
        ink=_ink,
    )


def _bar(legend: Legend, cells: Sequence[Cell]) -> list[tuple[str, int, str, int]]:
    """One of the color bars as rows of a table: color, height, label, and how many rows the label takes.

    A block of its own color is always high enough for its label. Where colors blend and there is no room for all
    labels, every second or third is shown, counted from the level of the sea, and in any case the outer two.
    """
    if not cells:
        return []
    step, high = legend.step, BARS_HEIGHT / (len(legend.bar) + len(legend.sea))
    if step == 1:
        high = max(LABEL_HEIGHT, min(16, high))
    count, every = (len(cells) - 1) // step + 1, math.ceil(LABEL_HEIGHT / (high * step))
    zero = next((i for i in range(count) if cells[i * step].label == "0"), 0)
    inner = {i for i in range(every, count - every) if (i - zero) % every == 0}
    at = sorted(i * step for i in inner | {0, zero, count - 1})
    rows = {a: b - a for a, b in zip(at, [*at[1:], len(cells)])}
    edges = [round(high * i) for i in range(len(cells) + 1)]
    return [
        (cell.color, bottom - top, cell.label, rows.get(i, 0))
        for i, (cell, top, bottom) in enumerate(zip(cells, edges, edges[1:]))
    ]


def _compass(colors: Sequence[str]) -> list[list[tuple[str, str]]]:
    """Directions as rows of table cells with a color and letters, north up. Blended ones make a wheel of small cells.

    Every globe draws colored table cells. Few of them draw a picture that comes inside the text.
    """
    if len(colors) == len(COMPASS_LETTERS):
        named = dict(zip(COMPASS_LETTERS, colors)) | {"level": "#FFFFFF"}
        rows = ("NW", "N", "NE"), ("W", "level", "E"), ("SW", "S", "SE")
        return [[(named[letters], letters) for letters in row] for row in rows]
    if not colors:
        return []
    middle, rows = (WHEEL_CELLS - 1) / 2, []
    for row in range(WHEEL_CELLS):
        rows.append([])
        for col in range(WHEEL_CELLS):
            east, north = col - middle, middle - row
            share = math.atan2(east, north) / (2 * math.pi)
            away = math.hypot(east, north) / (WHEEL_CELLS / 2)
            color, strength = parse_color(colors[round(share * len(colors)) % len(colors)]), color_strength(away)
            mixed = (round(255 + (part - 255) * strength) for part in color[:3])
            rows[-1].append(("" if away > 1 else to_hex((*mixed, 255)), ""))
    return rows


def overlay_kml(layer: Layer, folder: Path) -> str:
    """The KML of one picture. Its file is meant to lie in `folder`."""
    return _filled("overlay.kml.j2", layer=_view(layer, folder), tree=None)


def tree_kml(tree: Folder, folder: Path) -> str:
    """One KML with every picture of a collection, in folders."""

    def views(node: Folder) -> dict:
        return {
            "name": node.name,
            "layers": [_view(layer, folder) for layer in node.layers],
            "folders": [views(child) for child in node.folders],
            "one_at_a_time": node.one_at_a_time,
        }

    return _filled("overlay.kml.j2", layer=None, tree=views(tree))


def write_kmz(path: Path, kml: str, images: Sequence[Path], folder: Path) -> None:
    """Packs a KML and its pictures into one file."""
    part = path.with_name(f".{path.name}.part")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("doc.kml", kml)
            for image in images:
                archive.write(image, Path(os.path.relpath(image, folder)).as_posix(), zipfile.ZIP_STORED)
        move_into_place(part, path)
    finally:
        part.unlink(missing_ok=True)


def _filled(template: str, **values) -> str:
    """A template with its values, without the blank lines that its tags leave behind."""
    text = _templates().get_template(template).render(**values)
    return "\n".join(line for line in text.splitlines() if line.strip()) + "\n"


def _view(layer: Layer, folder: Path) -> dict:
    href = Path(os.path.relpath(layer.image, folder)).as_posix()
    for sign in "%#?":  # they mean something in a link. The rest stays plain: GDAL would look for a "%20" on disk
        href = href.replace(sign, quote(sign))
    keys = ("name", "box", "balloon", "distance", "longitude", "latitude")
    return {key: getattr(layer, key) for key in keys} | {"href": href}


def _ink(color: str) -> str:
    """Black or white, whichever reads better on a color."""
    if not color:
        return "#222222"
    r, g, b, _ = parse_color(color)
    return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 140 else "#FFFFFF"
