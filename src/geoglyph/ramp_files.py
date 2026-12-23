"""Color ramps as files for other programs: GDAL, GMT, QGIS and ArcGIS Pro."""

from __future__ import annotations

import json
import os
import sqlite3
import xml.etree.ElementTree as ElementTree
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from .color import RGBA, Ramp, to_hex
from .errors import GeoglyphError
from .writers import write_bytes, write_text

#: The kinds of files, and whether one can hold several ramps.
RAMP_FILES = {".txt": False, ".cpt": False, ".qml": False, ".xml": True, ".stylx": True}


def write_ramps(ramps: Mapping[str, Ramp], path: str | os.PathLike) -> None:
    """Writes color ramps in the format that the end of the file name asks for.

    Args:
        ramps: `{name: ramp}`.
        path: A `gdaldem` color file (.txt), a GMT palette (.cpt) or a QGIS layer style (.qml), each for one ramp,
            or a QGIS style library (.xml) or an ArcGIS Pro style (.stylx) for any number of them.

    Raises:
        GeoglyphError: The format cannot hold these ramps.
    """
    file = Path(path)
    kind = file.suffix.lower()
    if kind not in RAMP_FILES:
        raise GeoglyphError(f"{file}: ramps can be written as {', '.join(RAMP_FILES)}.")
    if len(ramps) != 1 and not RAMP_FILES[kind]:
        raise GeoglyphError(f"A {kind} file holds one ramp, not {len(ramps)}. An .xml or .stylx file holds several.")
    if any(ramp.steps for ramp in ramps.values()):
        raise GeoglyphError("Ramps are written with blended colors, so one made of steps cannot be.")
    if kind == ".stylx":
        write_bytes(file, _arcgis_style(ramps))
        return
    if kind == ".xml":
        write_text(file, _qgis_library(ramps))
        return
    ((name, ramp),) = ramps.items()
    if kind == ".qml":
        write_text(file, _qgis_layer(ramp))
    elif kind == ".cpt":
        write_text(file, _gmt(name, ramp))
    else:
        write_text(file, ramp.table() + "\n")


def _stops(ramp: Ramp) -> list[tuple[float, RGBA]]:
    """The colors and where they stand between the ends of the ramp, from exactly 0 to exactly 1."""
    low, high = (0.0, 1.0) if ramp.relative else (ramp.values[0], ramp.values[-1])
    width = high - low or 1.0
    inner = [((value - low) / width, color) for value, color in zip(ramp.values, ramp.colors)]
    return [(0.0, ramp.colors[0]), *(stop for stop in inner if 0 < stop[0] < 1), (1.0, ramp.colors[-1])]


def _ends(name: str, ramp: Ramp) -> str:
    """A name that also says between which values a ramp with fixed values belongs."""
    return name if ramp.relative else f"{name} ({ramp.values[0]:g} to {ramp.values[-1]:g})"


def _gmt(name: str, ramp: Ramp) -> str:
    """A GMT palette. GMT stretches one from 0 to 1 over the data, and one from -1 to 1 around a hinge."""
    stops = [(value, "/".join(map(str, color[:3]))) for value, color in zip(ramp.values, ramp.colors)]
    lines = [f"# {text}" for text in (name, ramp.description, "COLOR_MODEL = RGB") if text]
    if ramp.center is not None and ramp.relative:
        lines.append("# SOFT_HINGE")
        stops = [(2 * value - 1, color) for value, color in stops]
    pieces = [(*start, *stop) for start, stop in zip(stops, stops[1:]) if stop[0] > start[0]]
    lines += [f"{a:.10g}\t{b}\t{c:.10g}\t{d}" for a, b, c, d in pieces]
    return "\n".join([*lines, f"B\t{stops[0][1]}", f"F\t{stops[-1][1]}"]) + "\n"


def _qgis_library(ramps: Mapping[str, Ramp]) -> str:
    """A file for the style manager of QGIS."""
    root = ElementTree.Element("qgis_style", version="2")
    folder = ElementTree.SubElement(root, "colorramps")
    for name, ramp in ramps.items():
        first, *inner, last = [(f"{share:.10g}", ",".join(map(str, color))) for share, color in _stops(ramp)]
        item = ElementTree.SubElement(folder, "colorramp", name=_ends(name, ramp), type="gradient", tags="Geoglyph")
        entries = ElementTree.SubElement(item, "Option", type="Map")
        for key, value in {
            "color1": first[1], "color2": last[1], "discrete": "0", "rampType": "gradient",
            "stops": ":".join(f"{share};{color};rgb;ccw" for share, color in inner),
        }.items():  # fmt: skip
            ElementTree.SubElement(entries, "Option", name=key, type="QString", value=value)
    ElementTree.indent(root)
    return "<!DOCTYPE qgis_style>\n" + ElementTree.tostring(root, encoding="unicode") + "\n"


def _qgis_layer(ramp: Ramp) -> str:
    """A QGIS style for a layer with one band, which keeps the values of the ramp."""
    if ramp.relative:
        raise GeoglyphError("A .qml file needs fixed values, and this ramp is stretched. Write it as .xml.")
    values = [f"{value:.10g}" for value in ramp.values]
    root = ElementTree.Element("qgis", styleCategories="Symbology")
    renderer = ElementTree.SubElement(
        ElementTree.SubElement(root, "pipe"),
        "rasterrenderer",
        type="singlebandpseudocolor",
        band="1",
        opacity="1",
        alphaBand="-1",
        classificationMin=values[0],
        classificationMax=values[-1],
    )
    shader = ElementTree.SubElement(
        ElementTree.SubElement(renderer, "rastershader"),
        "colorrampshader",
        colorRampType="INTERPOLATED",
        classificationMode="1",
        clip="0",
        minimumValue=values[0],
        maximumValue=values[-1],
    )
    for value, color in zip(values, ramp.colors):
        ElementTree.SubElement(shader, "item", value=value, label=value, color=to_hex(color), alpha=str(color[3]))
    ElementTree.indent(root)
    return "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n" + (
        ElementTree.tostring(root, encoding="unicode") + "\n"
    )


#: The kinds of items in an ArcGIS Pro style.
_ARCGIS_CLASSES = (
    "Color", "Color Scheme", "Point Symbol", "Line Symbol", "Polygon Symbol", "Text Symbol", "North Arrow",
    "Scale Bar", "Standard Label Placement", "Maplex Label Placement", "Grid", "Mesh Symbol", "Legend",
    "Table Frame", "Map Surround",
)  # fmt: skip
#: The tables of a style as ArcGIS Pro 2.1 writes them. Later versions read such a style, and offer to upgrade it.
_ARCGIS_TABLES = """
CREATE TABLE ITEMS (ID INTEGER PRIMARY KEY, CLASS INTEGER, CATEGORY TEXT, NAME TEXT, TAGS TEXT, CONTENT TEXT, KEY TEXT UNIQUE);
CREATE INDEX 'ITEMS_ID' ON 'ITEMS' (ID);
CREATE INDEX 'ITEMS_CLASS' ON 'ITEMS' (CLASS);
CREATE INDEX 'ITEMS_KEY' ON 'ITEMS' (KEY);
CREATE TABLE CLASSES (ID INTEGER PRIMARY KEY, NAME TEXT);
CREATE INDEX 'CLASSES_ID' ON 'CLASSES' (ID);
CREATE TABLE meta (key TEXT, value TEXT);
"""  # noqa: E501
_ARCGIS_META = {"version": "1.0", "cim_version": "2.1.0", "build": "10256", "content": "json"}


def _arcgis_style(ramps: Mapping[str, Ramp]) -> bytes:
    """An ArcGIS Pro style: a small SQLite database that holds each ramp as JSON."""
    with closing(sqlite3.connect(":memory:")) as database:
        database.executescript(_ARCGIS_TABLES)
        database.executemany("INSERT INTO meta VALUES (?, ?)", _ARCGIS_META.items())
        database.executemany("INSERT INTO CLASSES VALUES (?, ?)", enumerate(_ARCGIS_CLASSES, 1))
        scheme = _ARCGIS_CLASSES.index("Color Scheme") + 1
        for name, ramp in ramps.items():
            title = _ends(name, ramp)
            row = None, scheme, "Geoglyph", title, "geoglyph", _arcgis_ramp(ramp) + "\0", title
            database.execute("INSERT INTO ITEMS VALUES (?, ?, ?, ?, ?, ?, ?)", row)
        database.commit()
        return database.serialize()


def _arcgis_ramp(ramp: Ramp) -> str:
    """The JSON of a color scheme: a straight blend between each two neighbors, weighted by its width."""
    space = {"type": "CIMICCColorSpace", "url": "Default RGB"}
    parts, weights = [], []

    def written(color: RGBA) -> dict:
        return {"type": "CIMRGBColor", "colorSpace": space, "values": [*color[:3], round(100 * color[3] / 255)]}

    stops = _stops(ramp)
    for (start, low), (stop, high) in zip(stops, stops[1:]):
        if stop > start:  # where the color jumps, one value has two
            ends = {"fromColor": written(low), "toColor": written(high)}
            parts.append({"type": "CIMLinearContinuousColorRamp", "colorSpace": space, **ends})
            weights.append(round(stop - start, 10))
    whole = {"type": "CIMMultipartColorRamp", "colorSpace": space, "colorRamps": parts, "weights": weights}
    return json.dumps(whole, separators=(",", ":"))
