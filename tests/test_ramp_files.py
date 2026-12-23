"""Ramps written for other programs hold the same colors at the same values."""

import json
import runpy
import sqlite3
import xml.etree.ElementTree as ElementTree
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from geoglyph import GeoglyphError, Ramp, built_in_ramps, read_colors, write_ramps

ROOT = Path(__file__).parents[1]
RAMPS = built_in_ramps()
FIXED = [name for name, ramp in RAMPS.items() if not ramp.relative]


def along(ramp):
    """The colors of a ramp at 101 even steps from its low to its high end."""
    low, high = (0, 1) if ramp.relative else (ramp.values[0], ramp.values[-1])
    at = np.linspace(low, high, 101)
    return np.stack([ramp.channel(at, band) for band in range(4)], axis=1)


@pytest.mark.parametrize("kind", [".txt", ".cpt", ".qml"])
@pytest.mark.parametrize("name", RAMPS)
def test_files_with_one_ramp_come_back_as_they_were(tmp_path, name, kind):
    ramp, file = RAMPS[name], tmp_path / f"{name}{kind}"
    if kind == ".qml" and ramp.relative:
        with pytest.raises(GeoglyphError, match="needs fixed values"):
            write_ramps({name: ramp}, file)
        return
    write_ramps({name: ramp}, file)
    copy = read_colors(file)
    assert copy.values == pytest.approx(ramp.values)
    assert (copy.colors, copy.relative) == (ramp.colors, ramp.relative)
    # With fixed values, a file for GMT or QGIS has no place for the center.
    assert copy.center == (ramp.center if ramp.relative or kind == ".txt" else None)
    assert copy.sea == (ramp.sea if kind == ".txt" else None)


def from_qgis(file):
    """The ramps in a QGIS style library, by name."""
    out = {}
    for item in ElementTree.parse(file).getroot().iter("colorramp"):
        assert item.get("type") == "gradient"
        options = {option.get("name"): option.get("value") for option in item.find("Option")}
        inner = [stop.split(";")[:2] for stop in options["stops"].split(":") if stop]
        stops = [("0", options["color1"]), *inner, ("1", options["color2"])]
        values = tuple(float(value) for value, _ in stops)
        colors = tuple(tuple(map(int, color.split(","))) for _, color in stops)
        out[item.get("name")] = Ramp(values, colors, relative=True)
    return out


def from_arcgis(file):
    """The ramps in an ArcGIS Pro style, by name."""
    out = {}
    with closing(sqlite3.connect(file)) as database:
        kinds = dict(database.execute("SELECT NAME, ID FROM CLASSES"))
        rows = database.execute("SELECT CLASS, NAME, KEY, CONTENT FROM ITEMS").fetchall()
    for kind, name, key, content in rows:
        assert (kind, key, content[-1]) == (kinds["Color Scheme"], name, chr(0))
        ramp = json.loads(content[:-1])
        assert ramp["type"] == "CIMMultipartColorRamp" and sum(ramp["weights"]) == pytest.approx(1, abs=1e-4)
        ends = np.cumsum([0, *ramp["weights"]])
        values, colors = [], []
        for start, stop, part in zip(ends[:-1], ends[1:], ramp["colorRamps"], strict=True):
            for value, color in (start, part["fromColor"]), (stop, part["toColor"]):
                *rgb, opacity = color["values"]
                values.append(value)
                colors.append((*rgb, round(opacity * 2.55)))
        out[name] = Ramp(tuple(values), tuple(colors), relative=True)
    return out


@pytest.mark.parametrize("read, kind", [(from_qgis, ".xml"), (from_arcgis, ".stylx")])
def test_libraries_hold_every_ramp(tmp_path, read, kind):
    mine = {
        "clear below": Ramp.of([("20%", "#10203000"), ("55.5%", "#FF0000"), ("55.5%", "#0000FF"), ("90%", "white")])
    }
    write_ramps(RAMPS | mine, tmp_path / f"all{kind}")
    copies = read(tmp_path / f"all{kind}")
    names = {name: name for name in RAMPS | mine}
    names |= {name: f"{name} ({RAMPS[name].values[0]:g} to {RAMPS[name].values[-1]:g})" for name in FIXED}
    assert list(copies) == list(names.values())
    for name, ramp in (RAMPS | mine).items():
        assert np.abs(along(copies[names[name]]) - along(ramp)).max() < 0.1, name
    # The shore is a centimeter wide, among 13,800 m.
    water, land = (copies[names["timberline-ocean"]].color((11000 + height) / 13800) for height in (0, 0.02))
    assert (water, land) == (RAMPS["ocean"].color(0), RAMPS["timberline-dry"].color(0))


def test_large_values_keep_their_digits(tmp_path):
    ramp = Ramp.of([(-1234567.25, "red"), (0.000125, "white"), (7654321.5, "blue")])
    for kind in (".txt", ".cpt", ".qml"):
        write_ramps({"wide": ramp}, tmp_path / f"wide{kind}")
        assert read_colors(tmp_path / f"wide{kind}").values == ramp.values


def test_ramps_that_a_file_cannot_hold(tmp_path):
    with pytest.raises(GeoglyphError, match=r"\.txt, \.cpt, \.qml, \.xml, \.stylx"):
        write_ramps({"prism": RAMPS["prism"]}, tmp_path / "ramp.json")
    for kind in (".txt", ".cpt", ".qml"):
        with pytest.raises(GeoglyphError, match="holds one ramp, not 2"):
            write_ramps({name: RAMPS[name] for name in FIXED[:2]}, tmp_path / f"two{kind}")
    with pytest.raises(GeoglyphError, match="made of steps"):
        write_ramps({"steps": replace(RAMPS["prism"], steps=True)}, tmp_path / "steps.xml")
    for kind in (".txt", ".stylx"):
        with pytest.raises(OSError):
            write_ramps({"prism": RAMPS["prism"]}, tmp_path / "missing" / f"ramp{kind}")
    assert not list(tmp_path.iterdir())


def test_the_files_in_the_repository_are_up_to_date(tmp_path):
    """If this fails, a ramp was changed: run tools/build_color_ramps.py."""
    build = runpy.run_path(str(ROOT / "tools" / "build_color_ramps.py"))["build"]
    fresh = {file.relative_to(tmp_path): file for file in build(tmp_path)}
    kept = {file.relative_to(ROOT / "color-ramps"): file for file in (ROOT / "color-ramps").glob("*/*")}
    assert set(fresh) == set(kept)
    for place, file in fresh.items():
        if place.suffix == ".stylx":  # the bytes of a database differ between versions of SQLite
            assert from_arcgis(file) == from_arcgis(kept[place])
        else:
            assert file.read_bytes() == kept[place].read_bytes(), place
