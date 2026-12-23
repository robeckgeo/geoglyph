import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from osgeo import gdal

import geoglyph
from conftest import colors_in, read
from geoglyph.cli import main


def test_render(make_raster, hills, tmp_path, capsys):
    path = make_raster(hills())
    out = tmp_path / "out"
    # Commas or spaces between the styles, and options before or after the raster.
    assert main(["render", "--style", "hillshade,aspect", "--size", "40", "-o", str(out), "--legend", str(path)]) == 0
    printed = capsys.readouterr().out.split()
    assert len(printed) == 6 and all((out / name).samefile(name) for name in printed)
    assert read(out / "raster_hillshade.png").shape[1] == 40


def test_a_file_in_place_of_the_folder_is_an_error_not_a_crash(make_raster, hills, tmp_path, capsys):
    path = make_raster(hills())
    (tmp_path / "taken").write_text("a file")
    assert main(["render", str(path), "-s", "slope", "-o", str(tmp_path / "taken")]) == 1
    assert "geoglyph:" in capsys.readouterr().err
    assert main(["collection", str(tmp_path), "--rule", "*=slope", "-o", str(tmp_path / "taken")]) == 1


@pytest.mark.parametrize("options", [["-s", "hillshade"], ["-s", "aspect", "--basemap"]])
def test_the_projection_database_of_another_program_is_an_error_not_a_crash(make_raster, hills, tmp_path, options):
    """As in a conda environment that is not activated."""
    with sqlite3.connect(tmp_path / "proj.db") as database:
        database.execute("CREATE TABLE metadata(key TEXT, value TEXT)")
        layout = [("DATABASE.LAYOUT.VERSION.MAJOR", "1"), ("DATABASE.LAYOUT.VERSION.MINOR", "0")]
        database.executemany("INSERT INTO metadata VALUES (?, ?)", layout)
    database.close()
    run = [sys.executable, "-m", "geoglyph", "render", str(make_raster(hills())), *options, "-o", str(tmp_path / "out")]
    env = os.environ | {"PROJ_DATA": str(tmp_path), "PROJ_LIB": str(tmp_path)}
    env["PYTHONPATH"] = str(Path(geoglyph.__file__).parents[1])
    done = subprocess.run(run, env=env, capture_output=True, text=True)
    assert done.returncode == 1 and "Traceback" not in done.stderr
    assert re.search(r"^geoglyph: .*PROJ", done.stderr, re.MULTILINE)
    assert not any(file.is_file() for file in tmp_path.glob("out/*"))


def test_options_reach_the_picture(make_raster, tmp_path):
    codes = np.array([[1, 2], [3, 1]], np.uint8).repeat(20, axis=0).repeat(20, axis=1)
    path = str(make_raster(codes, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10)))
    colors = tmp_path / "land.csv"
    colors.write_text("1,Water,#0000FF\n2,Rock,#808080\n3,Grass,#00AA00\n")
    out = ["-q", "-o", str(tmp_path / "out")]
    call = ["render", path, "--palette", str(colors), "--transparent", "2", "--info", "Program=A & B",
            "--classification", "UNCLASSIFIED", "--name", "land", *out]  # fmt: skip
    assert main(call) == 0
    assert colors_in(tmp_path / "out" / "land.png") == {(0, 0, 255), (0, 170, 0)}
    text = (tmp_path / "out" / "land.kml").read_text()
    assert "A &amp; B" in text and "UNCLASSIFIED" in text and "Rock (clear)" in text

    ramp = tmp_path / "ramp.txt"
    ramp.write_text("0% 0 0 0\n100% 200 0 0\n")
    call = ["render", path, "--style", "continuous", "--ramp", str(ramp), "--range", "1", "3", "--name", "red", *out]
    assert main(call) == 0
    assert colors_in(tmp_path / "out" / "red.png") == {(0, 0, 0), (100, 0, 0), (200, 0, 0)}
    call = ["render", path, "--style", "hillshade", "--basemap", "--name", "map", "--ocean-mask", "none", *out]
    assert main(call) == 0
    assert gdal.Open(str(tmp_path / "out" / "map.tif")).RasterXSize == 40


def test_blending_and_resampling_can_be_chosen(make_raster, hills, tmp_path, capsys):
    path = str(make_raster(hills(200, 200)))
    call = ["render", path, "-q", "--style", "aspect,slope", "--size", "50", "-o", str(tmp_path)]
    pictures = {}
    for options in ([], ["--discrete"], ["--resampling", "nearest"], ["--resampling", "cubic", "--discrete"]):
        assert main([*call, *options]) == 0
        pictures[" ".join(options)] = [read(tmp_path / f"raster_{style}.png") for style in ("aspect", "slope")]
        slope, aspect = ((tmp_path / f"raster_{style}.kml").read_text() for style in ("slope", "aspect"))
        discrete = "--discrete" in options
        assert ("nearest number" in slope) == discrete and ("fades to white" in aspect) != discrete
        assert (len(colors_in(tmp_path / "raster_aspect.png")) <= 9) == discrete
    first, *others = pictures.values()
    assert all(not np.array_equal(a, b) for other in others for a, b in zip(first, other))
    with pytest.raises(SystemExit):
        main([*call, "--resampling", "nice"])
    said = capsys.readouterr().err
    assert all(name in said for name in ("bilinear", "nearest", "cubic", "lanczos", "average", "mode"))


def test_one_picture_for_each_ramp(make_raster, hills, tmp_path, capsys):
    path = str(make_raster(hills()))
    mine = tmp_path / "mine.txt"
    mine.write_text("0% 250 0 0\n100% 0 0 250\n")
    call = ["render", path, "-q", "--style", "shaded-relief", "-o", str(tmp_path / "out"), "--ramp"]
    assert main([*call, "Tol-Rainbow,turbo", str(mine)]) == 0
    names = ["raster_shaded-relief-Tol-Rainbow", "raster_shaded-relief-turbo", "raster_shaded-relief-mine"]
    pictures = [read(tmp_path / "out" / f"{name}.png") for name in names]
    assert not (pictures[0] == pictures[1]).all()
    assert (pictures[2][1] == 0).all()  # red and blue only
    text = (tmp_path / "out" / f"{names[0]}.kml").read_text()
    assert "Shaded relief, Tol-Rainbow" in text and "by Paul Tol (BSD 3-Clause License)" in text
    (tmp_path / "other").mkdir()
    twin = mine.rename(tmp_path / "other" / "turbo.txt")
    assert main([*call, "turbo", str(twin)]) == 1
    assert "same name" in capsys.readouterr().err
    drawn = geoglyph.render_all(path, ["slope"], out_dir=tmp_path / "out", ramps={"heat": [(0, "white"), (30, "red")]})
    assert drawn[0].image.name == "raster_slope.png" and drawn[0].legend.bar[-1].color == "#FFFFFF"


def test_words_of_your_own_go_into_the_names(make_raster, hills, tmp_path):
    call = ["render", str(make_raster(hills(), "N48W123_DTM.tif")), "-q", "-o", str(tmp_path), "--size", "20"]
    assert main([*call, "--name", "N48W123", "-s", "shaded-relief=SR", "slope=Steepness of the ground"]) == 0
    for file, layer in ("SR", "SR"), ("Steepness-of-the-ground", "Steepness of the ground"):
        assert f"<name>{layer}: N48W123</name>" in (tmp_path / f"N48W123_{file}.kml").read_text()
    assert main([*call, "--terrain", "hillshade=HS"]) == 0 and (tmp_path / "N48W123_DTM_HS.png").is_file()


def test_collection(make_raster, hills, tmp_path, capsys):
    make_raster(hills(), "in/a_DTM.tif")
    make_raster(np.eye(9, dtype=np.uint8), "in/b_mask.tif")
    make_raster(np.eye(9, dtype=np.uint8), "in/c_skip.tif")
    call = ["collection", str(tmp_path / "in"), "--rule", "*_DTM.tif=slope=SL,aspect", "--rule", "*_skip.tif=", "-q"]
    assert main(call) == 0
    assert (tmp_path / "in" / "PREVIEW" / "in.kml").is_file()
    pictures = sorted(p.name for p in (tmp_path / "in" / "PREVIEW").glob("*.png"))
    assert pictures == ["a_DTM_SL.png", "a_DTM_aspect.png", "b_mask.png"]
    assert capsys.readouterr().out.strip().endswith("in.kml")


def test_ramps(tmp_path, capsys):
    assert main(["ramps"]) == 0
    listed = capsys.readouterr().out
    assert "prism " in listed and "-430 to 2800" in listed
    assert main(["ramps", "red-white-blue"]) == 0
    printed = capsys.readouterr().out
    assert main(["ramps", "red-white-blue", "-o", str(tmp_path / "copy.txt")]) == 0
    assert (tmp_path / "copy.txt").read_text() == printed
    copy, ramp = geoglyph.load_ramp(tmp_path / "copy.txt"), geoglyph.load_ramp("red-white-blue")
    assert (copy.values, copy.colors, copy.relative, copy.center) == (ramp.values, ramp.colors, True, 0)
    assert main(["ramps", "nothing"]) == 1
    # Several at once: printed one after the other, or in one file for a GIS.
    assert main(["ramps", "prism,magma", str(tmp_path / "copy.txt"), "-o", str(tmp_path / "some.xml")]) == 0
    assert re.findall('colorramp name="([^"]+)"', (tmp_path / "some.xml").read_text()) == ["prism", "magma", "copy"]
    capsys.readouterr()
    assert main(["ramps", "prism", "magma", "-o", str(tmp_path / "some.cpt")]) == 1
    assert "holds one ramp" in capsys.readouterr().err


def test_water_options_reach_the_picture(make_raster, tmp_path):
    z = np.tile(np.linspace(100, 104, 40, dtype=np.float32), (40, 1))
    path = str(make_raster(z, "flat.tif", srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10)))
    call = ["render", path, "-q", "-s", "hillshade", "-o", str(tmp_path), "--water-mask", path]
    assert main([*call, "--water-range", "100", "102", "--water-values", "104", "--water-color", "102030"]) == 0
    water = (read(tmp_path / "flat_hillshade.png")[:3] == np.array([16, 32, 48])[:, None, None]).all(axis=0)
    assert water.all(axis=0).tolist() == [value <= 102 or value == 104 for value in z[0].tolist()]
    assert main([*call, "--water-color", "reddish"]) == 1
    assert main([*call, "--water-layer", "lakes"]) == 1
    bay = str(make_raster(np.full((40, 40), 1.5, np.float32), "bay.tif", west=-40, north=30))
    call = ["render", bay, "-q", "-s", "shaded-relief-fixed", "-o", str(tmp_path), "--sidecar", "none"]
    assert main(call) == 0 and colors_in(tmp_path / "bay_relief.png") != {(170, 218, 255)}
    assert main([*call, "--sea-level", "2"]) == 0
    assert colors_in(tmp_path / "bay_relief.png") == {(170, 218, 255)}
    assert main([*call, "--sea-level", "2", "--ocean-mask", "none"]) == 0
    assert colors_in(tmp_path / "bay_relief.png") != {(170, 218, 255)}


def test_styles(tmp_path, capsys):
    pack = tmp_path / "mine.toml"
    pack.write_text('[heat]\ntitle = "Heat"\nramp = "viridis"\n')
    assert main(["styles", "--pack", str(pack)]) == 0
    listed = capsys.readouterr().out
    assert "heat" in listed and "shaded-relief-ocean" in listed
    assert main(["styles", "copernicus-wbm"]) == 0
    assert "#0000D2  Ocean" in capsys.readouterr().out
    assert main(["styles", "nothing"]) == 1


@pytest.mark.parametrize(
    "extra, message",
    [
        (["--style", "nothing"], "no style"), (["--info", "novalue"], "KEY=VALUE"),
        (["--style", "slope", "--palette", "x.csv"], "either --style or --palette"), (["--ramp", "x.txt"], "no ramp"),
    ],
)  # fmt: skip
def test_mistakes_end_with_a_message_and_not_a_traceback(make_raster, hills, tmp_path, capsys, extra, message):
    assert main(["render", str(make_raster(hills())), "-o", str(tmp_path / "out"), *extra]) == 1
    assert message in capsys.readouterr().err


def test_one_bad_raster_does_not_stop_the_others(make_raster, hills, tmp_path, capsys):
    good, bad = make_raster(hills()), tmp_path / "missing.tif"
    assert main(["render", str(bad), str(good), "-s", "slope", "-o", str(tmp_path / "out")]) == 1
    assert (tmp_path / "out" / "raster_slope.png").is_file() and "missing.tif" in capsys.readouterr().err
    assert main(["render", str(bad), str(good), "--name", "x"]) == 1


def test_the_module_runs_as_a_command():
    found = {**os.environ, "PYTHONPATH": str(Path(geoglyph.__file__).parents[1])}
    call = [sys.executable, "-m", "geoglyph", "--version"]
    done = subprocess.run(call, capture_output=True, text=True, check=True, env=found)
    assert done.stdout.strip() == f"geoglyph {geoglyph.__version__}"
