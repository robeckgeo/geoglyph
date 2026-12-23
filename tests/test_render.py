import hashlib
import logging
import math
import os
import re
from pathlib import Path

import numpy as np
import pytest
from osgeo import gdal, ogr, osr

import geoglyph
from conftest import colors_in, read
from geoglyph import GeoglyphError, Style, built_in_styles, load_ramp, render, render_all
from geoglyph.color import parse_color
from geoglyph.legend import Entry
from geoglyph.shrink import RESAMPLING, Shrinker

TERRAIN = [name for name, style in built_in_styles().items() if style.is_terrain]


def opaque(path):
    pixels = read(path)
    return np.full(pixels.shape[1:], True) if len(pixels) == 3 else pixels[3] == 255


def place(dataset):
    return dataset.GetGeoTransform(), dataset.GetSpatialRef().GetAuthorityCode(None)


# --- What is drawn --------------------------------------------------------------------------------------


@pytest.mark.parametrize("style", TERRAIN)
def test_every_terrain_style_draws(make_raster, hills, tmp_path, style):
    drawn = render(make_raster(hills(400, 300)), style, out_dir=tmp_path / "out", size=100, legend_image=True)
    (word,) = [word for word in ("relief", "hillshade", "slope", "aspect") if word in style]
    assert drawn.image.name == f"raster_{word}.png"
    assert [s.name for s in drawn.sidecars] == [f"raster_{word}.kml", f"raster_{word}_legend.png"]
    pixels = read(drawn.image)
    assert pixels.shape[1:] == (100, 50)  # posts at 48 degrees north stand two thirds as far apart east to west
    assert opaque(drawn.image).all()
    assert pixels.std() > 5  # something is there to see


@pytest.mark.parametrize("size, resampling", [(17, "lanczos"), (40, "bilinear"), (64, "cubic"), (1000, "average")])
def test_classes_keep_their_exact_colors_at_any_size(make_raster, tmp_path, size, resampling):
    codes = np.random.default_rng(4).choice([0, 1, 7, 200], (90, 90)).astype(np.uint8)
    style = Style.categorical("land", {1: ("Water", "#0000D2"), 7: ("Rock", "#8C4614")}, transparent=[0])
    path = make_raster(codes, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    drawn = render(path, style, out_dir=tmp_path / "out", size=size, resampling=resampling, discrete=size == 40)
    other = drawn.legend.entries[-1]
    assert (other.name, drawn.legend.entries[0].name) == ("Value 200", "Water")
    allowed = {parse_color(c)[:3] for c in ("#0000D2", "#8C4614", other.color)}
    assert colors_in(drawn.image) == allowed
    alpha = read(drawn.image)[3]
    assert set(np.unique(alpha)) == {0, 255}
    if size == 1000:
        assert np.array_equal(alpha == 0, codes == 0)


@pytest.mark.parametrize("basemap", [False, True])
def test_mode_shows_the_class_that_fills_most_of_a_pixel(make_raster, tmp_path, basemap):
    """Where the nearest post shows every river that runs through the centers, and nothing of one beside them."""
    codes = np.full((400, 400), 5, np.uint8)
    codes[:, 2::5] = 9  # thin rivers through the centers of the pixels of 5 by 5 posts
    codes[200:, 201:300] = 7
    codes[:50] = 0  # voids
    path = make_raster(codes, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10), nodata=0)
    style = Style.categorical("codes", {5: "green", 7: "red", 9: "blue"})
    options = {"out_dir": tmp_path / "out", "size": 80, "basemap": basemap}
    of = {how: render(path, style, resampling=how, name=how, **options) for how in ("bilinear", "nearest", "mode")}
    green, red, blue = (0, 255, 0), (255, 0, 0), (0, 0, 255)
    if basemap:  # at full resolution there is nothing to choose
        assert np.array_equal(read(of["mode"].image), read(of["nearest"].image))
        return
    nearest, most = read(of["nearest"].image), read(of["mode"].image)
    assert np.array_equal(nearest, read(of["bilinear"].image))
    assert (nearest[:3, 10:40].T == blue).all() and (most[:3, 10:40].T == green).all()
    assert (most[:3, 40:, 41:59].T == red).all() and not most[3, :10].any() and (most[3, 10:] == 255).all()
    assert of["mode"].legend == of["nearest"].legend  # which counts the posts of the source


@pytest.mark.parametrize("derive_at", ["preview", "source"])
@pytest.mark.parametrize("size", [23, 90, 1000])
def test_aspect_has_the_colors_of_its_wheel(make_raster, hills, tmp_path, size, derive_at):
    options = {"size": size, "style_changes": {"derive_at": derive_at}}
    path = make_raster(hills(200, 200))
    blended = render(path, "aspect", out_dir=tmp_path / "blended", **options)
    eight = render(path, "aspect", out_dir=tmp_path / "eight", discrete=True, **options)
    assert len(colors_in(blended.image)) > 4 * size**0.5
    wheel = eight.legend.compass
    assert colors_in(eight.image) <= {parse_color(color)[:3] for color in (*wheel, "white")}
    assert [parse_color(color) for color in wheel] == [load_ramp("compass").color(i / 8) for i in range(8)]
    assert len(blended.legend.compass) == 120 and blended.legend.compass[::15] == wheel


@pytest.mark.parametrize("discrete", [False, True])
def test_directions_are_never_averaged(make_raster, tmp_path, discrete):
    """Ground that faces by turns 11 degrees west and east of north faces north. The mean of 349 and 11 is south."""
    rows, cols = np.mgrid[:240, :240]
    z = (50 * rows + 10 * np.abs(cols % 8 - 4)).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    options = {"size": 60, "discrete": discrete, "style_changes": {"derive_at": "source"}}
    pixels = read(render(path, "aspect", out_dir=tmp_path, **options).image)[:3].reshape(3, -1).T.astype(int)
    faces = [0] if discrete else np.arange(-12, 13) % 360
    wheel = np.array([load_ramp("compass").between(0, 360).color(face)[:3] for face in faces])
    assert np.abs(pixels[:, None] - wheel).max(axis=2).min(axis=1).max() <= 4


@pytest.mark.parametrize("discrete", [False, True])
@pytest.mark.parametrize("z_factor", [1, 2])
@pytest.mark.parametrize("size", [600, 120])
def test_directions_fade_to_white_on_nearly_level_ground(make_raster, tmp_path, size, z_factor, discrete):
    """All of the color at 3 degrees, as steep as the shading shows them, and a share of it below."""
    slopes = np.linspace(0, 5, 12)
    y = np.arange(100)[:, None] * 10.0
    z = np.hstack([np.repeat(y * math.tan(math.radians(slope)), 50, axis=1) for slope in slopes]).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    options = {"out_dir": tmp_path, "size": size, "z_factor": z_factor, "discrete": discrete}
    each = size // 12
    row = read(render(path, "aspect", **options).image)[:3, size // 12, each // 2 :: each].T.astype(float)
    share = np.clip(slopes * z_factor / 3, 0, 1)
    share = np.round(share) if discrete else share
    north = np.array(load_ramp("compass").color(0)[:3])
    assert np.abs(row - (255 + (north - 255) * share[:, None])).max() <= 2


@pytest.mark.parametrize("discrete", [False, True])
def test_aspect_points_down_the_slope(make_raster, tmp_path, discrete):
    """A pyramid: each side has the color of the way it faces, also after shrinking. Its top is level, so white."""
    y, x = np.mgrid[-100:101, -100:101] + 0.0
    z = (500 - np.maximum(np.maximum(np.abs(x), np.abs(y)), 20)).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    drawn = render(path, "aspect", out_dir=tmp_path / "out", size=51, discrete=discrete)
    pixels, wheel = read(drawn.image)[:3].astype(int), drawn.legend.compass
    for quarter, (row, col) in enumerate([(8, 25), (25, 42), (42, 25), (25, 8)]):  # north, east, south, west
        color = parse_color(wheel[quarter * len(wheel) // 4])[:3]
        assert np.abs(pixels[:, row, col] - color).max() <= 1, quarter
    assert (pixels[:, 24:27, 24:27] == 255).all()


def test_the_side_toward_the_light_is_bright(make_raster, tmp_path):
    y, x = np.mgrid[-100:101, -100:101] + 0.0
    z = (900 - 4 * np.hypot(x, y)).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    gray = read(render(path, "hillshade", out_dir=tmp_path / "out", size=50).image)[0].astype(int)
    assert gray[12, 12] > gray[37, 37] + 100  # upper left against lower right
    turned = render(path, "hillshade", out_dir=tmp_path / "out2", size=50, azimuth=135)
    assert read(turned.image)[0].astype(int)[37, 37] > read(turned.image)[0].astype(int)[12, 12] + 100


@pytest.mark.parametrize("size, pixel", [(400, 30), (100, 120), (40, 300)])
@pytest.mark.parametrize("z_factor", [None, 1, 5])
def test_shading_is_exaggerated_by_the_size_of_the_pixels_in_the_picture(make_raster, tmp_path, size, pixel, z_factor):
    """Esri's adjusted z-factor, with its pixel size power of 0.664 and its pixel size factor of 0.024."""
    rise = 0.2  # toward the east, away from the light
    z = np.tile(np.arange(400) * 30 * rise, (400, 1)).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 30, 0, 5000000, 0, -30))
    options = {"out_dir": tmp_path, "z_factor": z_factor}
    for basemap in (False, True):
        steep = rise * (z_factor or 1 + (30 if basemap else pixel) ** 0.664 * 0.024)
        gray = read(render(path, "hillshade", size=size, basemap=basemap, **options).image)[0].astype(float)
        lit = math.sqrt(0.5) * (1 + steep * math.sqrt(0.5)) / math.sqrt(1 + steep**2)
        off = np.abs(gray - (1 + 254 * lit))
        assert off[:, 2:-2].max() <= 1 and off.max() <= 3  # beside the edge, shrunk heights lean on one side


@pytest.mark.parametrize("z_factor", [1.9, 2.1])
def test_strong_shading_is_worked_out_from_shrunk_heights(make_raster, tmp_path, z_factor):
    """Exaggerated more than twice, the slopes between single posts would turn rough ground dark gray."""
    z = np.random.default_rng(7).normal(500, 12, (480, 480)).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 30, 0, 5000000, 0, -30))
    options = {"out_dir": tmp_path, "size": 60, "z_factor": z_factor}
    gray, level = read(render(path, "hillshade", **options).image)[0].mean(), 1 + 254 * math.sin(math.radians(45))
    assert abs(gray - level) < 2 if z_factor > 2 else gray < level - 8
    # The colors of the slope keep to the slopes between single posts.
    slope, shaded = (read(render(path, style, **options).image)[:3].astype(int) for style in ("slope", "shaded-slope"))
    assert slope.min(axis=0).mean() < 160  # far from the white of level ground
    assert (np.abs(slope - shaded).mean() < 4) == (z_factor > 2)


# --- Shrinking ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("resampling", RESAMPLING)
def test_a_preview_is_shrunk_as_asked(make_raster, hills, tmp_path, resampling):
    z = hills(200, 200) + np.random.default_rng(6).normal(0, 20, (200, 200)).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    gray = Style.continuous("gray", [(0, "#000000"), (600, "#FFFFFF")])
    drawn = render(path, gray, out_dir=tmp_path / "out", size=50, resampling=resampling)
    names = {"nearest": "NearestNeighbour", "mode": "Bilinear"}  # heights have no mode
    method = getattr(gdal, "GRIORA_" + names.get(resampling, resampling.title()))
    expected = gdal.Open(str(path)).ReadAsArray(buf_xsize=50, buf_ysize=50, resample_alg=method)
    assert np.abs(read(drawn.image)[0] - np.clip(expected / 600 * 255, 0, 255)).max() <= 1


@pytest.mark.parametrize("resampling", RESAMPLING)
def test_the_overviews_of_a_basemap_are_made_as_asked(make_raster, hills, tmp_path, resampling):
    """But colors that each mean something are never mixed, be they classes or a ramp without blending."""
    place = {"srs": "EPSG:32610", "transform": (500000, 10, 0, 5000000, 0, -10)}
    heights = make_raster(hills(700, 700), "dem.tif", **place)
    codes = make_raster(np.random.default_rng(8).integers(0, 9, (700, 700), np.uint8), "codes.tif", **place)
    options = {"out_dir": tmp_path / "out", "basemap": True, "resampling": resampling}
    smooth, classes = ("bilinear", "mode") if resampling == "mode" else (resampling, "nearest")
    for path, style, discrete, how in (
        (heights, "aspect", False, smooth), (heights, "aspect", True, "nearest"), (codes, None, False, classes)
    ):  # fmt: skip
        picture = gdal.Open(str(render(path, style, discrete=discrete, name="map", **options).image))
        copy = gdal.GetDriverByName("GTiff").CreateCopy(str(tmp_path / "copy.tif"), picture)
        copy.BuildOverviews(how.upper(), [2])
        made, expected = (d.GetRasterBand(1).GetOverview(0).ReadAsArray().astype(int) for d in (picture, copy))
        slack = 0 if how in ("nearest", "mode") else 1
        assert made.shape == expected.shape == (350, 350) and np.abs(made - expected).max() <= slack
        picture = copy = None  # closed, because Windows does not replace a file that is open


@pytest.mark.parametrize("image_format", ["png", "webp", "tif", "cog"])
@pytest.mark.parametrize("basemap", [False, True])
def test_directions_and_colors_apart_are_kept_as_they_are(make_raster, hills, tmp_path, image_format, basemap):
    """JPEG inside a GeoTIFF and WEBP blur hues. That shows where colors change from post to post."""
    path = make_raster(hills(300, 300))
    options = {"size": 150, "basemap": basemap}
    for style, discrete in ("aspect", False), ("aspect", True), ("slope", True):
        images = [
            read(render(path, style, out_dir=tmp_path / kind, image_format=kind, discrete=discrete, **options).image)
            for kind in ("png", image_format)
        ]
        assert np.array_equal(*images)


# --- Colors apart ---------------------------------------------------------------------------------------


def labels(cells):
    """The labels of a color bar from the bottom up."""
    return [cell.label for cell in reversed(cells) if cell.label]


def named(legend, wet):
    """The numbers in a legend with the colors beside them, for the land and for the sea, which can share one bar."""
    land, sea = {}, {}
    for cells, goes_deeper in (legend.bar, wet and not legend.sea), (legend.sea, True):
        for cell in cells:
            if cell.label:
                number = cell.label.removeprefix("above ").removesuffix(" and up").removesuffix(" and below")
                number, low = float(number.replace(",", "")), goes_deeper and not cell.label.startswith("above")
                (sea if low and number <= 0 else land)[number] = cell.color
    return [(np.array(list(part)), np.array([parse_color(c)[:3] for c in part.values()])) for part in (land, sea)]


def shows_sea(legend):
    """Whether a legend has the sea in it, as one color or by depth."""
    return any(entry.name == "Sea" for entry in legend.entries) or bool(legend.sea) or "0" in labels(legend.bar)[1:]


@pytest.mark.parametrize("discrete", [True, False])
@pytest.mark.parametrize(
    "style, low, high, more",
    [
        ("shaded-relief", 37, 1215, {}), ("shaded-relief", 0.3, 0.9, {}), ("shaded-relief-fixed", -80, 3000, {}),
        ("shaded-relief", -80, 1500, {}), ("shaded-relief", -400, 900, {"ramps": ["steppe"]}),  # with a basin
        ("shaded-relief", -60, 900, {"spot": "ocean"}), ("shaded-relief-fixed", -9000, 900, {"spot": "ocean"}),
        ("shaded-relief-ocean", -2000, 900, {}), ("shaded-relief", 0, 900, {"value_range": (100, 517)}),
        ("continuous", 0.02, 0.07, {}), ("continuous", -3.3, 8, {"ramps": ["red-white-blue"]}),
        ("continuous", -1, 1, {"ramps": ["ndvi"]}), ("continuous", -5, 50, {"ramps": ["slope"]}),
    ],
)  # fmt: skip
def test_the_legend_shows_the_colors_that_values_have_in_the_picture(
    make_raster, tmp_path, style, low, high, more, discrete
):
    """With blended colors at the numbers it names, and without blending for each value at the nearest number."""
    more = dict(more)
    ocean = more.pop("spot", None)
    spot = OCEAN if ocean else DESERT
    z = np.linspace(low, high, 40_000, dtype=np.float32).reshape(200, 200)
    options = {"out_dir": tmp_path / "out", "discrete": discrete, "style_changes": {"shade": ""}} | LOSSLESS | more
    drawn = render(make_raster(z, **spot), style, **options)
    pixels = read(drawn.image)[:3].astype(int)
    land, sea = named(drawn.legend, wet=ocean or style == "shaded-relief-ocean")
    wet = z <= 0 if len(sea[0]) else z < -math.inf
    assert len(land[0]) >= (5 if discrete else 3) and (len(sea[0]) >= 3) == wet.any()
    assert not drawn.legend.entries  # which are for a sea in one color
    for (numbers, colors), posts in (land, ~wet), (sea, wet):
        if not posts.any():
            continue
        away = np.abs(z[posts][:, None] - numbers)
        first, second = np.sort(away, axis=1)[:, :2].T
        # A blended color is right at its number, one that is not blended up to halfway to the next.
        sure = second - first > 1e-3 * (high - low) if discrete else first <= 0.51 * (high - low) / 40_000
        assert sure.sum() >= (0.9 * posts.sum() if discrete else 2)
        gaps = np.abs(pixels[:, posts].T - colors[away.argmin(axis=1)]).max(axis=1)
        assert gaps[sure].max() <= (0 if discrete else 2)
    if discrete:
        assert len(colors_in(drawn.image)) <= len(land[0]) + len(sea[0])
        assert drawn.legend.note == "Each value takes the color of the nearest number."
    else:
        assert len(colors_in(drawn.image)) > 100 and not drawn.legend.note


@pytest.mark.parametrize("style", ["slope", "shaded-slope", "aspect", "height-above-ground", "shaded-relief-prism"])
def test_every_ramp_can_be_drawn_without_blending(make_raster, hills, tmp_path, style):
    options = {"out_dir": tmp_path, "size": 60, "style_changes": {"shade": ""}, "discrete": True}
    path = make_raster(hills(200, 200) / (9 if style == "height-above-ground" else 1))
    drawn = render(path, style, **options)
    known = *(cell.color for cell in drawn.legend.bar), *drawn.legend.compass, "white"
    assert 4 <= len(colors_in(drawn.image)) and colors_in(drawn.image) <= {parse_color(c)[:3] for c in known}


def test_a_ramp_of_steps_keeps_them(make_raster, tmp_path):
    """Its numbers are the lower ends, and not the middles. To take its blending away would change nothing."""
    z = np.linspace(0, 45, 400, dtype=np.float32).reshape(20, 20)
    style = Style("steps", colors=load_ramp([(0, "white"), (10, "green"), (30, "red")], steps=True))
    path = make_raster(z, **OCEAN)
    for discrete in (False, True):
        drawn = render(path, style, out_dir=tmp_path / "out", discrete=discrete, **LOSSLESS)
        expected = np.where(z < 10, 255, np.where(z < 30, 0, 255))
        assert np.array_equal(read(drawn.image)[0], expected)
        assert [cell.label for cell in drawn.legend.bar] == ["30", "10", "0"]
        assert drawn.legend.note == "Each color holds from its number up to the next."


# --- Voids, clear values and ranges ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "void, nodata, resampling",
    [(-32767, -32767, "bilinear"), (np.nan, None, "cubic"), (-9999, None, "lanczos"), (-9999, None, "nearest")],
)
def test_voids_are_clear_and_leave_no_fringe(make_raster, tmp_path, void, nodata, resampling):
    y, x = np.mgrid[0:200, 0:200]
    hole = np.hypot(x - 100, y - 90) < 45
    z = np.where(hole, void, 250).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10), nodata=nodata)
    level = Style.continuous("level", [(0, "#000000"), (500, "#C8C8C8")])
    for style, gray in ((level, 100), ("hillshade", 181), ("hillshade-igor", 255)):
        drawn = render(path, style, out_dir=tmp_path / "out", size=60, resampling=resampling)
        assert colors_in(drawn.image) == {(gray,) * 3}  # one color right up to the edge of the void
        alpha = read(drawn.image)[3]
        assert set(np.unique(alpha)) == {0, 255}
        assert np.mean(alpha == 0) == pytest.approx(hole.mean(), abs=0.01)


def test_a_raster_without_data_is_refused(make_raster, tmp_path):
    with pytest.raises(GeoglyphError, match="holds no data"):
        render(make_raster(np.full((5, 5), -1, np.int16), nodata=-1), "hillshade", out_dir=tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_height_above_ground_is_clear_on_the_ground(make_raster, tmp_path):
    z = np.zeros((100, 100), np.float32)
    z[:, 50:] = 20
    z[:50] -= 0.5
    z[:50, 50:] = 0
    path = make_raster(z, "trees_HAG.tif", srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    drawn = render(path, out_dir=tmp_path / "out", size=50)
    assert drawn.style.name == "height-above-ground"
    alpha = read(drawn.image)[3]
    assert not alpha[:24].any() and not alpha[:, :24].any() and (alpha[26:, 26:] == 255).all()


def test_listed_values_can_be_left_clear(make_raster, tmp_path):
    z = np.arange(100, dtype=np.uint8).reshape(10, 10)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    drawn = render(path, "continuous", out_dir=tmp_path / "out", style_changes={"transparent": (5, 77)})
    assert np.array_equal(np.flatnonzero(read(drawn.image)[3].ravel() == 0), [5, 77])


def test_a_range_sets_the_ends_of_the_ramp(make_raster, tmp_path):
    z = np.array([[0, 50, 100, 150]], np.float32).repeat(4, axis=0)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    gray = Style.continuous("gray", [("0%", "#000000"), ("100%", "#FFFFFF")])
    drawn = render(path, gray, out_dir=tmp_path / "out", value_range=(50, 100))
    assert read(drawn.image)[0][0].tolist() == [0, 0, 255, 255]
    assert (drawn.legend.bar[0].label, drawn.legend.bar[-1].label) == ("100 and up", "50 and below")
    with pytest.raises(GeoglyphError, match="from low to high"):
        render(path, gray, out_dir=tmp_path / "out", value_range=(5, 5))


@pytest.mark.parametrize(
    "style, ramp, ends",
    [
        ("slope", "magma", ("40 and up", "0")),
        ("shaded-slope", "viridis", ("40 and up", "0")),
        ("aspect", "prism", ("360", "0")),
        ("shaded-relief-fixed", "atlas", ("2,800", "-430")),
        ("height-above-ground", "viridis", ("60 and up", "0")),
        ("slope", "canopy", ("60 and up", "0")),  # has values of its own
    ],
)
def test_a_ramp_takes_over_the_range_of_the_colors_it_replaces(make_raster, hills, tmp_path, style, ramp, ends):
    path = make_raster(hills(200, 200) / 6)  # up to 83 m
    drawn = render(path, style, out_dir=tmp_path / "out", size=100, ramps=[ramp], sidecar="none")
    assert (drawn.legend.bar[0].label, drawn.legend.bar[-1].label) == ends
    assert len(colors_in(drawn.image)) > 20  # and not one color for everything


THIRTY = {"thirty": [(10 * i, (8 * i, 0, 0)) for i in range(30)]}


@pytest.mark.parametrize(
    "ramps, labels, discrete",
    [
        (["slope"], "0 10 20 30 40", "0 10 20 30 40"),  # the values where its colors stand
        (["ndvi"], "-1.0 -0.5 0.0 0.5 1.0", "-1.0 -0.8 -0.6 -0.4 -0.2 0.0 0.2 0.4 0.6 0.8 1.0"),  # at eighths
        (["timberline-sea"], None, None),  # where its colors stand, and one for the shore
        (THIRTY, "0 100 200 290", "0 25 50 75 100 125 150 175 200 225 250 275 300"),  # there are too many of them
    ],
)
def test_labels_are_exact_and_not_too_many(make_raster, tmp_path, ramps, labels, discrete):
    path = make_raster(np.linspace(0, 1, 400).reshape(20, 20).astype(np.float32))
    options = {"ramps": ramps, "out_dir": tmp_path / "out", "sidecar": "none"}
    if labels is None:
        labels = " ".join(f"{height:,g}" for height in load_ramp("timberline-sea").values if height != 0.01)
        discrete = labels.replace(" 0 ", " 0 | ").replace("|", "above_0")
    for apart, expected in (False, labels), (True, discrete):
        bar = render(path, "continuous", discrete=apart, **options).legend.bar
        assert " ".join(cell.label.replace(" ", "_") for cell in reversed(bar) if cell.label) == expected


@pytest.mark.parametrize("discrete, count", [(False, 120), (True, 8)])
def test_directions_have_a_wheel_only_in_a_ramp_that_goes_around(make_raster, hills, tmp_path, discrete, count):
    path = make_raster(hills(100, 100))
    options = {"out_dir": tmp_path, "size": 100, "sidecar": "none", "discrete": discrete}
    closed = {"mine": [(0, "white"), (180, "black"), (360, "white")]}
    legend = render(path, "aspect", ramps=closed, **options).legend
    assert len(legend.compass) == count and not legend.bar and legend.compass[count // 2] == "#000000"
    half = render(path, "aspect", value_range=(0, 180), **options).legend
    assert not half.compass and [cell.label for cell in half.bar if cell.label][::-1] == [
        "0", "45", "90", "135", "180 and up",
    ]  # fmt: skip
    rainbow = render(path, "aspect", ramps=["prism"], **options).legend
    assert not rainbow.compass and [cell.label for cell in rainbow.bar if cell.label][::-1][:3] == ["0", "45", "90"]
    said = "Nearly level ground is white." if discrete else "Nearly level ground fades to white."
    assert half.note.endswith(said) and half.note.startswith("Each value takes") == discrete


def test_a_ramp_leaves_classes_and_shading_alone_that_nobody_asked_for(make_raster, hills, tmp_path):
    options = {"out_dir": tmp_path / "out", "size": 50, "sidecar": "none", "ramps": ["atlas"]}
    codes = make_raster((hills(60, 60) // 200).astype(np.uint8), name="codes.tif")
    heights = make_raster(hills(60, 60), name="dem.tif")
    terrain = ["shaded-relief", "aspect", "hillshade"]
    assert [d.style.name for d in render_all(codes, **options)] == ["categorical"]
    drawn = [d.style.name for d in render_all(heights, terrain=terrain, **options)]
    assert drawn == ["shaded-relief-atlas", "aspect", "hillshade"]
    assert render(codes, "categorical", **options).legend.bar and render(heights, "aspect", **options).legend.bar
    with pytest.raises(GeoglyphError, match="shading alone"):
        render(heights, "hillshade", **options)


def test_a_stretched_style_stays_stretched_in_another_ramp(make_raster, hills, tmp_path):
    path = make_raster(hills(200, 200))
    options = {"out_dir": tmp_path / "out", "size": 100, "sidecar": "none"}
    ends = [render(path, "shaded-relief", ramps=r, **options).legend.bar[::99] for r in (["timberline"], ["atlas"])]
    assert ends[0][0].label == ends[1][0].label
    wide = render(path, "slope", ramps=["magma"], value_range=(0, 5), **options).legend.bar
    assert (wide[0].label, wide[-1].label) == ("5 and up", "0")


def test_heights_in_feet_are_colored_in_meters(make_raster, hills, tmp_path):
    z = hills()
    meters = render(make_raster(z, "a.tif"), "shaded-relief-fixed", out_dir=tmp_path / "out", size=50)
    feet = make_raster((z / 0.3048).astype(np.float32), "b.tif", unit="ft")
    feet = render(feet, "shaded-relief-fixed", out_dir=tmp_path / "out", size=50)
    assert np.abs(read(meters.image).astype(int) - read(feet.image)).max() <= 1
    assert meters.legend.title == feet.legend.title == "Elevation (m)"


# --- The sea --------------------------------------------------------------------------------------------


def blue_of(pixels):
    """Where a picture is blue and not a land color."""
    red, green, b = pixels[:3].astype(float)
    return (b > 1.1 * green) & (b > 1.3 * red)


def blue(image):
    return blue_of(read(image))


def lake(path, west, south, east, north):
    """A rectangle of water in a GeoPackage."""
    dataset = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    system = osr.SpatialReference()
    system.ImportFromEPSG(4326)
    layer = dataset.CreateLayer("lake", system, ogr.wkbPolygon)
    feature = ogr.Feature(layer.GetLayerDefn())
    corners = (west, south), (east, south), (east, north), (west, north), (west, south)
    feature.SetGeometry(ogr.CreateGeometryFromWkt(f"POLYGON (({','.join(f'{x} {y}' for x, y in corners)}))"))
    layer.CreateFeature(feature)
    return path


LOSSLESS = {"basemap": True, "image_format": "tif"}  # every post in its exact color
WATER = parse_color("#AADAFF")[:3]
OCEAN = {"west": -40, "north": 30, "pixel": 0.002}  # the open Atlantic
COAST = {"west": -124.6, "north": 47.5, "pixel": 0.005}  # the open Pacific to the west, Washington to the east
DESERT = {"west": -117.0, "north": 36.4, "pixel": 0.002}  # Death Valley, 85 m below sea level


@pytest.fixture
def slanted():
    """Ground that falls from 40 m in the east to 40 m below zero in the west."""
    return np.tile(np.linspace(-40, 40, 100), (100, 1)).astype(np.float32)


def test_sea_is_blue_and_dry_land_below_zero_is_not(make_raster, slanted, tmp_path):
    for style in ("shaded-relief", "shaded-relief-fixed", "hillshade"):
        coast = render(make_raster(slanted, "coast.tif", **COAST), style, out_dir=tmp_path / "out", size=100)
        desert = render(make_raster(slanted, "desert.tif", **DESERT), style, out_dir=tmp_path / "out", size=100)
        assert blue(coast.image)[50, :8].all() and not blue(coast.image)[:, -20:].any()
        assert not blue(desert.image).any()
        assert shows_sea(coast.legend) and not desert.legend.entries and not desert.legend.sea


@pytest.mark.parametrize("low, high, basin", [(-80, 1500, 1), (-400, 900, 1), (-9, 900, 0), (-400, 300, 0)])
@pytest.mark.parametrize("ramp", ["timberline", "atlas", "alpenglow", "steppe", "prism"])
def test_stretched_colors_start_at_sea_level_where_a_basin_lies_below(make_raster, tmp_path, ramp, low, high, basin):
    """A polder is no basin, and neither is a raster that lies mostly below sea level."""
    z = np.linspace(low, high, 40_000, dtype=np.float32).reshape(200, 200)
    options = {"out_dir": tmp_path, "ramps": [ramp], "style_changes": {"shade": ""}} | LOSSLESS
    pixels = read(render(make_raster(z, **DESERT), "shaded-relief", **options).image)[:3].astype(float)
    low, high = np.percentile(z, [0.1, 99.9])
    if basin and ramp != "prism":  # which has no colors for a basin
        dry, land = load_ramp(f"{ramp}-dry"), load_ramp(ramp).between(0, high)
        expected = [np.where(z < 0, dry.channel(z, band), land.channel(z, band)) for band in range(3)]
        expected = np.where(z < low, [[[part]] for part in dry.color(low)[:3]], expected)
    else:
        expected = [load_ramp(ramp).between(low, high).channel(z, band) for band in range(3)]
    assert np.abs(pixels - np.stack(expected)).max() <= 1


def test_a_few_low_posts_are_no_basin(make_raster, tmp_path):
    z = np.linspace(100, 1500, 40_000, dtype=np.float32).reshape(200, 200)
    bars = []
    for posts in 300, 500:  # of 40,000
        z.flat[:posts] = -50
        drawn = render(make_raster(z, **DESERT), "shaded-relief", out_dir=tmp_path, size=100)
        bars.append([cell.label for cell in drawn.legend.bar if cell.label][::-1])
    assert "0" not in bars[0] and bars[1][:4] == ["-50", "-25", "0", "500"]


@pytest.mark.parametrize("style", ["shaded-relief", "shaded-relief-fixed", "shaded-relief-ocean"])
@pytest.mark.parametrize("ramp", ["timberline-sea", "timberline-ocean"])
def test_a_ramp_can_have_the_colors_of_the_sea_in_it(make_raster, slanted, tmp_path, style, ramp):
    z = 3 * np.round(slanted)  # with posts at 0 m
    path = make_raster(z, "coast.tif", **OCEAN)
    options = {"out_dir": tmp_path, "ramps": [ramp], "style_changes": {"shade": ""}} | LOSSLESS
    drawn = render(path, style, **options)
    expected = np.stack([load_ramp(ramp).channel(z, band) for band in range(3)])
    assert np.abs(read(drawn.image)[:3] - expected).max() <= 1
    assert not drawn.legend.entries and not drawn.legend.sea  # the numbers beside the ramp name the depths
    assert parse_color(drawn.legend.bar[-1].color) == load_ramp(ramp).colors[0]
    # Without blending, low land keeps the color of land. The nearest number to it is the 0 of the sea.
    drawn = render(path, style, discrete=True, **options)
    pixels, first = read(drawn.image)[:3], load_ramp(ramp).color(0.01)[:3]
    assert (pixels[:, (z > 0) & (z < 50)].T == first).all()
    assert (pixels[:, z == 0].T == load_ramp(ramp).color(0)[:3]).all()
    # Another color for the water changes the blues of the ramp, and with them those beside its numbers.
    drawn = render(path, style, water_color="3377BB", **options)
    assert np.abs(read(drawn.image)[:3, z == 0].T.astype(int) - (0x33, 0x77, 0xBB)).max() <= 3
    assert next(cell for cell in drawn.legend.bar if cell.label == "0").color == "#3377BB"


@pytest.mark.parametrize("style", ["hillshade", "hillshade-igor", "shaded-relief-prism", "shaded-relief-fixed"])
@pytest.mark.parametrize("size", [300, 60])
def test_the_seabed_is_shaded_like_the_land(make_raster, hills, tmp_path, style, size):
    """Slopes toward the light get lighter and the others darker, both as much as land of the same shape."""
    z = 8 * hills(300, 300)
    options = {"out_dir": tmp_path, "size": size}
    land = make_raster(z, "land.tif", **OCEAN)
    gray = Style("gray", field="none", shade=built_in_styles()[style].shade)
    shade = read(render(land, gray, **options).image)[0] / 255
    level = (1 + 254 * math.sin(math.radians(45))) / 255 if style == "hillshade" else 1.0
    depth = 8000 - z
    sea = read(render(make_raster(-depth, "sea.tif", **OCEAN), style, **options).image)[:3].astype(float)
    if style == "shaded-relief-fixed":
        flat = read(render(tmp_path / "sea.tif", style, style_changes={"shade": ""}, **options).image)[:3]
    else:
        flat = np.array(WATER)[:, None, None]
    expected = np.where(shade <= level, flat * shade / level, 255 - (255 - flat) * (1 - shade) / max(1 - level, 1e-9))
    assert np.abs(sea - expected).max() <= 3
    assert sea.sum(axis=0).min() < 0.8 * sum(WATER)
    assert (sea[0] > WATER[0] + 20).any() == (style == "hillshade")


@pytest.mark.parametrize("style", [name for name in TERRAIN if built_in_styles()[name].water != "none"])
@pytest.mark.parametrize("discrete", [False, True])
def test_the_surface_of_the_sea_is_one_flat_color(make_raster, hills, tmp_path, style, discrete):
    """However bumpy it is, as where the tiles of a lidar survey meet. The legend says how much of it there is."""
    z = hills(120, 100)
    z[:, :45] = np.random.default_rng(4).normal(0, 0.8, (120, 45)).clip(-3, 2)
    z[40:80, 10:30] -= 1.5
    path = make_raster(z, **OCEAN)
    drawn = render(path, style, out_dir=tmp_path, sea_level=2, discrete=discrete, **LOSSLESS)
    assert np.array_equal((read(drawn.image)[:3] == np.array(WATER)[:, None, None]).all(axis=0), z <= 2)
    assert [(entry.name, entry.color, entry.share) for entry in drawn.legend.entries] == [
        ("Sea", "#AADAFF", pytest.approx(0.45))
    ]
    assert not drawn.legend.sea


@pytest.mark.parametrize("style", ["aspect", "slope"])
def test_no_colors_are_mixed_on_the_shore_without_blending(make_raster, hills, tmp_path, style):
    z = hills(300, 300)
    y, x = np.mgrid[:300, :300]
    z[np.hypot(x - 150, y - 150) < 80] = 0
    drawn = render(make_raster(z, **OCEAN), style, out_dir=tmp_path, size=70, discrete=True)
    known = *(cell.color for cell in drawn.legend.bar), *drawn.legend.compass, "white", WATER
    assert colors_in(drawn.image) <= {parse_color(color)[:3] for color in known} and WATER in colors_in(drawn.image)


def test_low_land_keeps_its_color_in_any_ramp_with_a_sea(make_raster, slanted, tmp_path):
    """Also in a ramp whose own numbers are no labels. The round number nearest to low land is the 0 of the sea."""
    stops = [(-7.3 * i, f"20 40 {250 - 10 * i}") for i in range(12, -1, -1)]
    stops += [(0.01 + 7.3 * i, f"200 {90 + 4 * i} 40") for i in range(20)]
    colors = tmp_path / "coast.txt"
    colors.write_text("# sea: 0\n" + "\n".join(f"{value:.2f} {color}" for value, color in stops), encoding="utf-8")
    z = 3 * np.round(slanted)  # with posts at 0 m
    path = make_raster(z, "coast.tif", **OCEAN)
    options = {"out_dir": tmp_path, "ramps": [colors], "style_changes": {"shade": ""}} | LOSSLESS
    pixels = read(render(path, "shaded-relief-fixed", discrete=True, **options).image)[:3]
    assert (pixels[:, z == 3].T == (200, 90, 40)).all()
    assert (pixels[:, z == 0].T == (20, 40, 250)).all()


def test_the_ocean_mask_can_be_turned_off_or_replaced(make_raster, slanted, tmp_path):
    coast = make_raster(slanted, "coast.tif", **COAST)
    options = {"out_dir": tmp_path / "out", "size": 100}
    assert not blue(render(coast, "shaded-relief-fixed", ocean_mask="none", **options).image).any()
    own = lake(tmp_path / "own.gpkg", -116.95, 36.3, -116.9, 36.35)
    desert = make_raster(slanted, "desert.tif", **DESERT)
    drawn = render(desert, "shaded-relief-fixed", ocean_mask=own, **options)
    sea = blue(drawn.image)
    assert sea[30:45, 23:39].mean() > 0.9 and not sea[60:].any() and not sea[:, 60:].any()
    assert drawn.legend.sea[0].label == "0"  # with depths, because this sea reaches 20 m down
    high = make_raster(slanted + 500, "high.tif", **DESERT)  # above the sea level, so it is no sea
    assert not blue(render(high, "shaded-relief-fixed", ocean_mask=own, **options).image).any()
    with pytest.raises(GeoglyphError, match="water mask"):
        render(coast, "hillshade", ocean_mask="nowhere.gpkg", **options)


@pytest.mark.parametrize("level", [-20, 0, 1.5, 30])
def test_the_sea_level_is_the_highest_height_that_can_be_sea(make_raster, slanted, tmp_path, level):
    options = {"out_dir": tmp_path, "sea_level": level, "style_changes": {"shade": ""}} | LOSSLESS
    sea = slanted <= level
    pixels = read(render(make_raster(slanted, "ocean.tif", **OCEAN), "shaded-relief-fixed", **options).image)
    ramp = built_in_styles()["shaded-relief-fixed"].sea
    # Depths count from 0 m, or from a sea level below that.
    expected = np.stack([ramp.channel(slanted - min(level, 0), band) for band in range(3)])
    assert np.abs(pixels[:3].astype(float) - expected)[:, sea].max() <= 1
    assert not blue_of(pixels)[~sea].any()
    # Dry land stays dry however high the level, unless a style takes all low ground for sea.
    desert = make_raster(slanted, "desert.tif", **DESERT)
    assert not blue(render(desert, "shaded-relief-fixed", **options).image).any()
    assert np.array_equal(blue(render(desert, "shaded-relief-ocean", **options).image), sea)


@pytest.fixture
def noisy_lake(make_raster, hills, tmp_path):
    """Hills between 500 and 900 m around a lake at 200 m that a lidar saw as rough, and the mask of the lake."""
    z = hills(120, 100, base=700)
    inside = np.zeros(z.shape, bool)
    inside[30:80, 20:60] = True
    z[inside] = 200 + np.random.default_rng(8).normal(0, 1, inside.sum())
    z[:10] = np.nan
    projection = {"srs": "EPSG:32610", "transform": (500000, 10, 0, 5000000, 0, -10)}
    codes = np.where(inside, 3, 1).astype(np.uint8)
    codes[:20] = 3  # the mask knows of water where the heights are missing
    inside[10:20] = True
    return make_raster(z, "lidar.tif", **projection), make_raster(codes, "mask.tif", **projection), inside


@pytest.mark.parametrize("style", ["shaded-relief", "shaded-relief-dry", "hillshade", "shaded-slope"])
def test_water_of_your_own_is_flat_and_in_your_color(noisy_lake, tmp_path, caplog, style):
    path, mask, inside = noisy_lake
    options = {"out_dir": tmp_path / "out", "water_mask": mask, "water_values": [3]} | LOSSLESS
    if style == "shaded-relief-dry":  # shows no water, not even that
        assert not (read(render(path, style, **options).image)[:3].T == WATER).all(axis=-1).any()
        assert "no style drawn here shows water" in caplog.text
        return
    for color, expected in (None, WATER), ("3377BB", (0x33, 0x77, 0xBB)), ((1, 2, 3), (1, 2, 3)):
        drawn = render(path, style, water_color=color, **options)
        pixels = read(drawn.image)
        assert np.array_equal((pixels[:3] == np.array(expected)[:, None, None]).all(axis=0) & (pixels[3] > 0), inside)
        assert not pixels[3, :10].any() and (pixels[3, 10:] == 255).all()  # no data stays clear, in water too
        (entry,) = drawn.legend.entries
        assert (entry.name, parse_color(entry.color)[:3]) == ("Water", expected)
        assert entry.share == pytest.approx(inside.sum() / (110 * 100))
    if style == "shaded-relief":  # the colors are stretched over the land alone
        assert float(drawn.legend.bar[-1].label.removesuffix(" and below")) > 450


def test_the_sea_and_water_of_your_own_share_a_color_and_an_entry(make_raster, slanted, tmp_path):
    path = make_raster(slanted, "ocean.tif", **OCEAN)
    ponds = lake(tmp_path / "ponds.gpkg", -39.85, 29.8, -39.8, 30)  # rows 0 to 99, columns 75 to 99
    options = {"out_dir": tmp_path / "out", "style_changes": {"shade": ""}, "water_color": "3377BB"} | LOSSLESS
    drawn = render(path, "shaded-relief-prism", water_mask=ponds, **options)
    expected = slanted <= 0
    expected[:, 75:] = True
    pixels = read(drawn.image)[:3]
    assert np.array_equal((pixels == np.array([0x33, 0x77, 0xBB])[:, None, None]).all(axis=0), expected)
    (entry,) = drawn.legend.entries
    assert (entry.name, entry.color, entry.share) == ("Water", "#3377BB", pytest.approx(expected.mean()))
    sea = render(path, "shaded-relief-prism", **options).legend.entries
    assert [(entry.name, entry.color) for entry in sea] == [("Sea", "#3377BB")]


def test_a_mask_without_water_here_is_mentioned(make_raster, hills, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    far = lake(tmp_path / "far.gpkg", 0, 0, 1, 1)
    drawn = render(make_raster(hills()), "shaded-relief", out_dir=tmp_path / "out", water_mask=far)
    assert "far.gpkg shows no water here" in caplog.text and not drawn.legend.entries


def test_the_wet_style_goes_on_down_to_its_depths(make_raster, tmp_path):
    z = np.tile(np.linspace(-3000, 40, 60), (60, 1)).astype(np.float32)
    path = make_raster(z, **DESERT)
    legend = render(path, "shaded-relief-ocean", out_dir=tmp_path).legend
    assert labels(legend.bar)[:6] == ["-3,000", "-2,500", "-1,000", "-200", "0", "100"] and not legend.sea
    legend = render(path, "shaded-relief-ocean", out_dir=tmp_path, sea_level=-2900).legend
    assert labels(legend.sea or legend.bar)[:2] == ["-3,000", "-2,900"]  # no more than that
    legend = render(path, "shaded-relief-ocean", out_dir=tmp_path, discrete=True).legend
    assert labels(legend.bar)[:6] == ["-2,500", "-1,000", "-200", "0", "above 0", "100"]


@pytest.mark.parametrize("style", ["shaded-relief-fixed", "shaded-relief-ocean"])
def test_a_sea_too_shallow_for_a_second_color_is_in_the_legend_too(make_raster, slanted, tmp_path, style):
    """Of discrete colors at fixed depths, a sea of 40 m gets that of the surface alone."""
    legend = render(make_raster(slanted, **OCEAN), style, out_dir=tmp_path, discrete=True).legend
    assert legend.entries == (Entry("#AADAFF", "Sea", 0.5),) and not legend.sea


@pytest.mark.parametrize("discrete", [False, True])
def test_land_and_sea_share_a_bar_unless_dry_land_lies_lower(make_raster, tmp_path, discrete):
    """Half a hundredth of the land in a basin shows in the picture. A handful of low posts at the shore does not."""
    z = np.tile(np.linspace(-3000, 1500, 300), (300, 1)).astype(np.float32)
    options = {"out_dir": tmp_path, "size": 60, "discrete": discrete}
    mask = lake(tmp_path / "west.gpkg", -125, 45, -123.6, 48)  # the western 200 of the 300 columns
    for posts, low, apart in (0, 0, False), (20, -300, False), (150, -300, True), (150, -40, True):  # of 30,000 on land
        z[0, 200:] = 750
        z[:2, 200:].flat[:posts] = low
        legend = render(make_raster(z, **COAST), "shaded-relief", ocean_mask=mask, **options).legend
        assert not legend.entries and bool(legend.sea) == apart
        sea = labels(legend.sea if apart else legend.bar)
        assert sea[:3] == (["-2,000 and below", "-1,000", "-500"] if discrete else ["-3,000", "-2,000", "-1,000"])
        if apart:
            assert labels(legend.bar)[0] == ({-300: "-400", -40: "0"}[low] if discrete else str(low))


@pytest.mark.parametrize(
    "deepest, low, listed",
    [
        (8, -11000, []),  # an uneven surface without depths, so it keeps one color
        (20, -100, [1, 2, 5, 10, 20]),  # counts as 50 m deep
        (90, -178.2, [2, 5, 10, 20, 50, 90]),  # down to the lowest post
        (1000, -1980, [50, 100, 200, 500, 1000]),
        (9000, -11000, [200, 1000, 2500, 4000, 6000, 9000]),  # an ocean keeps the depths of the ramp
    ],
)
def test_the_sea_is_drawn_together_over_the_depths_where_the_land_is_too(make_raster, tmp_path, deepest, low, listed):
    z = np.tile(np.linspace(-deepest, 0, 1001), (20, 1)).astype(np.float32)
    path = make_raster(z, srs="EPSG:3857", transform=(-4460000, 30, 0, 3500000, 0, -30))
    options = {"out_dir": tmp_path, "style_changes": {"shade": ""}} | LOSSLESS
    all_low_ground = options | {"style_changes": {"shade": "", "water": "all"}, "ocean_mask": "none"}
    for style, more, ends in (
        ("shaded-relief", options, low), ("shaded-relief", all_low_ground, low),
        ("shaded-relief-fixed", options, -11000),
    ):  # fmt: skip
        drawn = render(path, style, **more)
        expected = np.stack([load_ramp("ocean").between(ends, 0).channel(z, band) for band in range(3)])
        assert np.abs(read(drawn.image)[:3] - (expected if listed else np.array(WATER)[:, None, None])).max() <= 1
        if style == "shaded-relief":
            named = [f"-{d:,}" for d in reversed(listed)] + ["0"] if listed else []
            assert labels(drawn.legend.sea or drawn.legend.bar) == named
            assert [entry.name for entry in drawn.legend.entries] == ([] if listed else ["Sea"])


def test_the_sea_darkens_from_a_color_of_your_own_as_it_did_before(make_raster, slanted, tmp_path):
    path = make_raster(slanted * 100, "ocean.tif", **OCEAN)
    options = {"out_dir": tmp_path, "style_changes": {"shade": ""}, "water_color": "3377BB"} | LOSSLESS
    pixels = read(render(path, "shaded-relief-fixed", **options).image)[:3].astype(int)
    sea = pixels[:, 0, slanted[0] <= 0]  # from 4,000 m deep to the surface
    assert (np.diff(sea, axis=1) >= 0).all() and sea[:, 0].sum() < 0.75 * sea[:, -1].sum()
    assert np.abs(sea[:, -1] - [0x33, 0x77, 0xBB]).max() <= 3


def test_the_land_of_the_wet_style_starts_at_the_sea(make_raster, slanted, tmp_path):
    options = {"out_dir": tmp_path / "out", "size": 50, "sidecar": "none"}
    path = make_raster(slanted * 5)
    wet, dry = (render(path, f"shaded-relief-{style}", **options).legend for style in ("ocean", "dry"))
    assert labels(wet.bar)[:3] == ["-200", "0", "100"] and not wet.sea
    assert labels(dry.bar)[:7] == ["-430", "-200", "-100", "-50", "-20", "0", "100"] and not dry.sea
    higher = render(path, "shaded-relief-ocean", sea_level=50, **options).legend
    assert labels(higher.bar)[0] == "50" and labels(higher.sea) == ["-200", "0"]


def test_dry_and_wet_styles_do_not_ask_the_mask(make_raster, slanted, tmp_path):
    coast = make_raster(slanted, "coast.tif", **COAST)
    desert = make_raster(slanted, "desert.tif", **DESERT)
    assert not blue(render(coast, "shaded-relief-dry", out_dir=tmp_path / "out", size=100).image).any()
    wet = blue(render(desert, "shaded-relief-ocean", out_dir=tmp_path / "out", size=100).image)
    middle = wet.shape[1] // 2
    assert wet[:, : middle - 2].all() and not wet[:, middle + 2 :].any()


@pytest.mark.parametrize(
    "name, spot, resampling",
    [("shaded-relief-ocean", DESERT, "bilinear"), ("shaded-relief-fixed", COAST, "average")]
    + [("shaded-relief-fixed", COAST, "cubic"), ("shaded-relief-fixed", COAST, "lanczos")],
)
def test_a_pixel_on_the_shore_mixes_only_the_land_and_the_sea_in_it(make_raster, tmp_path, name, spot, resampling):
    """The mean height of a cliff and the deep sea below it is the height of neither. It must not show."""
    z = np.full((120, 120), 40, np.float32)
    z[:, :50] = -300
    z[40:60, 46:52] = z[80:100, 53:60] = np.nan
    options = {"out_dir": tmp_path / "out", "size": 40, "style_changes": {"shade": ""}, "resampling": resampling}
    pixels = read(render(make_raster(z, "cliff.tif", **spot), name, **options).image)
    seen = pixels[:3, pixels[3] > 0].T.astype(float)
    sea, land = pixels[:3, 5, 5].astype(float), pixels[:3, 5, -5].astype(float)
    share = (seen - land) @ (sea - land) / ((sea - land) @ (sea - land))
    assert ((share > 0.1) & (share < 0.9)).sum() >= 20  # pixels on the shore
    assert np.abs(seen - land - share[:, None] * (sea - land)).max() < 1.5


# --- Choosing a style -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, style",
    [
        ("area_DTM.tif", "shaded-relief"), ("canopy_chm.tif", "height-above-ground"), ("tile_ndvi.tif", "continuous"),
        ("something.tif", "shaded-relief"), ("ESA_WorldCover_10m_2021_v200_N48W123_Map.tif", "worldcover"),
        ("Copernicus_DSM_COG_10_N48_00_W123_00_HEM.tif", "copernicus-hem"),
    ],
)  # fmt: skip
def test_names_and_values_choose_a_style(make_raster, hills, tmp_path, caplog, name, style):
    caplog.set_level(logging.INFO)
    drawn = render(make_raster(hills(), name), out_dir=tmp_path / "out", size=30)
    assert drawn.style.name == style
    if name == "area_DTM.tif":
        assert 'drawn as "shaded-relief" because its name says "dtm"' in caplog.text


def test_values_that_are_no_heights(make_raster, tmp_path):
    rng = np.random.default_rng(3)
    shares = render(make_raster(rng.random((40, 40)).astype(np.float32), "x.tif"), out_dir=tmp_path / "out")
    assert shares.style.name == "continuous"
    bright = render(make_raster(rng.integers(0, 2000, (40, 40)).astype(np.uint16), "w.tif"), out_dir=tmp_path / "out")
    assert bright.style.name == "continuous"
    codes = render(make_raster(rng.integers(0, 9, (40, 40)).astype(np.int16), "y.tif"), out_dir=tmp_path / "out")
    assert codes.style.name == "categorical" and len(codes.legend.entries) == 9
    path = make_raster(rng.integers(1, 3, (40, 40)).astype(np.uint8), "z.tif", colors={1: (9, 8, 7), 2: (200, 0, 0)})
    own = render(path, out_dir=tmp_path / "out")
    assert colors_in(own.image) == {(9, 8, 7), (200, 0, 0)}


def test_terrain_styles_for_whatever_holds_heights(make_raster, hills, tmp_path):
    options = {"out_dir": tmp_path / "out", "terrain": ["hillshade", "slope"], "size": 20}
    assert [d.style.name for d in render_all(make_raster(hills()), **options)] == ["hillshade", "slope"]
    codes = make_raster(np.eye(30, dtype=np.uint8), "codes.tif")
    assert [d.style.name for d in render_all(codes, **options)] == ["categorical"]


def test_a_raster_with_all_256_colors(make_raster, tmp_path):
    codes = np.arange(256, dtype=np.uint8).reshape(16, 16).repeat(3, axis=0).repeat(3, axis=1)
    colors = {i: (i, 255 - i, i // 2) for i in range(256)}
    options = {"srs": "EPSG:32610", "transform": (500000, 10, 0, 5000000, 0, -10)}
    path = make_raster(codes, colors=colors, **options)
    for image_format in ("png", "tif", "jpg"):
        drawn = render(path, out_dir=tmp_path / "out", image_format=image_format)
        if image_format != "jpg":
            assert np.array_equal(read(drawn.image)[0], codes)
    assert len(drawn.legend.entries) == 40 and "216 smaller classes" in drawn.legend.note
    masked = make_raster(codes, "masked.tif", colors=colors, mask=codes != 7, **options)
    assert read(render(masked, out_dir=tmp_path / "out").image)[3][codes == 7].max() == 0
    masked = make_raster(codes, "holes.tif", colors=colors, mask=np.arange(48 * 48).reshape(48, 48) > 0, **options)
    with pytest.raises(GeoglyphError, match="none is left for its voids"):
        render(masked, out_dir=tmp_path / "out")


# --- Strips, sizes and formats --------------------------------------------------------------------------


@pytest.mark.parametrize("resampling", ["basemap", *RESAMPLING])
def test_strips_leave_no_trace(make_raster, hills, tmp_path, monkeypatch, resampling):
    z = hills(500, 150)
    z[200:215, 30:60] = -9999
    path = make_raster(z, "a.tif", nodata=-9999)
    styles = ["shaded-relief", "hillshade", "slope", "aspect"]
    options = {"size": 130, "image_format": "tif", "discrete": resampling == "average"}
    options |= {"basemap": True} if resampling == "basemap" else {"resampling": resampling}
    whole = render_all(path, styles, out_dir=tmp_path / "whole", **options)
    blocks = Shrinker.blocks
    monkeypatch.setattr(Shrinker, "blocks", lambda self, posts=0: blocks(self, 150 * 37))
    for one, other in zip(whole, render_all(path, styles, out_dir=tmp_path / "strips", **options)):
        assert np.abs(read(one.image).astype(int) - read(other.image)).max() <= 1, one.style.name


def test_a_basemap_has_the_grid_of_its_source(make_raster, hills, tmp_path):
    path = make_raster(hills(700, 900), srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    for drawn in render_all(path, ["shaded-relief", "aspect"], out_dir=tmp_path / "out", basemap=True):
        dataset, source = gdal.Open(str(drawn.image)), gdal.Open(str(path))
        assert (dataset.RasterXSize, dataset.RasterYSize) == (900, 700)
        assert place(dataset) == place(source)
        assert dataset.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE") == "COG"
        assert dataset.GetRasterBand(1).GetOverviewCount() > 0
        assert drawn.sidecars == ()
    assert not [f for f in (tmp_path / "out").iterdir() if f.name.startswith(".")]  # no temporary files left


@pytest.mark.parametrize("name", ["with spaces", "50% #1", "R&D (v2)", "Gr" + chr(0xFC) + "n", "a'b+c,d"])
def test_names_that_links_could_break(make_raster, hills, tmp_path, name):
    path = make_raster(hills(30, 30), f"{name}.tif")
    for sidecar in ("kml", "kmz"):
        drawn = render(path, "hillshade", out_dir=tmp_path / "out", sidecar=sidecar)
        assert drawn.image.exists()
        assert gdal.Open(str(drawn.sidecars[0])).RasterCount == 3


@pytest.mark.parametrize("image_format, suffix", [("png", ".png"), ("jpg", ".jpg"), ("webp", ".webp")])
@pytest.mark.parametrize("sidecar", ["kml", "kmz", "aux", "world"])
def test_gdal_finds_the_picture_in_its_place(make_raster, hills, tmp_path, image_format, suffix, sidecar):
    if (image_format, sidecar) == ("webp", "world") and int(gdal.VersionInfo()) < 3120000:
        pytest.skip("this GDAL ignores a world file beside a WEBP")
    path = make_raster(hills(200, 300), "my hills & dales.tif")
    drawn = render(path, "hillshade", out_dir=tmp_path / "out", size=120, image_format=image_format, sidecar=sidecar)
    assert drawn.image.suffix == suffix
    opened = gdal.Open(str(drawn.sidecars[0] if sidecar in ("kml", "kmz") else drawn.image))
    x0, dx, _, y0, _, dy = opened.GetGeoTransform()
    sx, sdx, _, sy, _, sdy = gdal.Open(str(path)).GetGeoTransform()
    assert (opened.RasterXSize, opened.RasterYSize) == (drawn.grid.width, drawn.grid.height)
    assert (x0, y0) == pytest.approx((sx, sy), abs=1e-7)
    assert (dx * opened.RasterXSize, dy * opened.RasterYSize) == pytest.approx((300 * sdx, 200 * sdy), abs=1e-7)


def test_a_projected_picture_is_exact_for_gdal_and_turned_for_a_globe(make_raster, hills, tmp_path):
    path = make_raster(hills(300, 300), srs="EPSG:32610", transform=(740000, 30, 0, 4550000, 0, -30))
    drawn = render(path, "hillshade", out_dir=tmp_path / "out", size=100)
    assert [s.suffix for s in drawn.sidecars] == [".kml", ".xml"]
    assert "<rotation>-1.9" in drawn.sidecars[0].read_text()
    transform, code = place(gdal.Open(str(drawn.image)))
    assert transform == pytest.approx((740000, 90, 0, 4550000, 0, -90)) and code == "32610"


def test_the_balloon_names_the_facts(make_raster, tmp_path):
    z = np.arange(1200, dtype=np.int16).reshape(30, 40)
    z[:3] = -999
    path = make_raster(z, nodata=-999, unit="ft", srs="EPSG:4326+3855")
    html = render(path, "shaded-relief", out_dir=tmp_path, size=20).layer.balloon
    for line in ("40 x 30 pixels", "of 20.6 x 30.9 m", "Values: 120 to 1,199 ft", "No data: 10 %", "Data type: Int16",
                 "18 x 20 pixels", "of 45.7 x 46.3 m", "WGS 84 (EPSG:4326)", "EGM2008 height"):  # fmt: skip
        assert f"<div>{line}</div>" in html, line
    html = render(make_raster(z.astype(np.uint8), "codes.tif"), "categorical", out_dir=tmp_path).layer.balloon
    assert "<div>Data type: Byte</div>" in html and "Values" not in html and "WGS 84 (EPSG:4326)</div>" in html


def test_no_kml_around_a_pole(make_raster, hills, tmp_path, caplog):
    path = make_raster(hills(200, 200), srs="EPSG:3413", transform=(-1e6, 1e4, 0, 1e6, 0, -1e4))
    drawn = render(path, "hillshade", out_dir=tmp_path / "out", size=100)
    assert "No KML can hold" in caplog.text and drawn.layer is None
    assert [s.name for s in drawn.sidecars] == ["raster_hillshade.png.aux.xml"]
    with pytest.raises(GeoglyphError, match="No KML can hold"):
        render(path, "hillshade", out_dir=tmp_path / "out", sidecar="kml")
    assert render(path, "hillshade", out_dir=tmp_path / "out", basemap=True).image.suffix == ".tif"


def test_clear_parts_turn_white_in_a_jpeg(make_raster, tmp_path):
    codes = np.zeros((40, 40), np.uint8)
    codes[:, 20:] = 1
    style = Style.categorical("half", {0: ("Nothing", "#000000"), 1: ("Red", "#C80000")}, transparent=[0])
    path = make_raster(codes, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    pixels = read(render(path, style, out_dir=tmp_path / "out", image_format="jpg").image)
    assert pixels.shape[0] == 3 and (pixels[:, :, :8] > 245).all()


@pytest.mark.parametrize("image_format", ["tif", "cog"])
def test_classes_in_a_geotiff(make_raster, tmp_path, image_format):
    codes = np.random.default_rng(2).choice([0, 3, 9], (700, 700)).astype(np.uint8)
    style = Style.categorical("c", {0: ("No", "#123456"), 3: ("A", "#AA0000"), 9: ("B", "#00AA00")}, transparent=[0])
    path = make_raster(codes, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    dataset = gdal.Open(
        str(render(path, style, out_dir=tmp_path / "out", basemap=True, image_format=image_format).image)
    )
    band = dataset.GetRasterBand(1)
    picture = band.ReadAsArray()
    assert dataset.RasterCount == 1 and np.array_equal(picture == band.GetNoDataValue(), codes == 0)
    assert band.GetRasterColorTable().GetColorEntry(int(picture[codes == 3][0]))[:3] == (170, 0, 0)


# --- Manners --------------------------------------------------------------------------------------------


def test_the_source_folder_is_left_alone(make_raster, hills, tmp_path):
    path = make_raster(hills(), "in/dem.tif")

    def state():
        return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in path.parent.iterdir()}

    before = state()
    render_all(path, ["shaded-relief", "aspect"], out_dir=tmp_path / "out")
    render_all(path, ["shaded-relief", "aspect"], out_dir=tmp_path / "out", basemap=True)
    assert state() == before


def test_gdal_is_left_as_it_was(make_raster, hills, tmp_path):
    path = make_raster(hills())
    modules = gdal, ogr, osr
    try:
        for on in (True, False):
            for module in modules:
                (module.UseExceptions if on else module.DontUseExceptions)()
            render(path, "hillshade", out_dir=tmp_path / "out", size=20)
            with pytest.raises(GeoglyphError):
                render(tmp_path / "missing.tif", out_dir=tmp_path / "out")
            assert [bool(module.GetUseExceptions()) for module in modules] == [on] * 3
            assert gdal.GetConfigOption("GDAL_NUM_THREADS") is None
            assert gdal.GetConfigOption("GDAL_PAM_ENABLED") is None
    finally:
        for module in modules:
            module.UseExceptions()


@pytest.mark.parametrize(
    "styles, options, names",
    [
        (["slope"], {}, {"dem_slope": "Slope: dem"}),
        (["slope", "aspect"], {}, {"dem_slope": "Slope: dem", "dem_aspect": "Aspect: dem"}),
        (["slope"], {"name": "N48"}, {"N48": "Slope: N48"}),
        (["slope", "aspect"], {"name": "N48"}, {"N48_slope": "Slope: N48", "N48_aspect": "Aspect: N48"}),
        # The raster's own values, by themselves and beside other pictures of them.
        (["continuous"], {"ramps": ["turbo"]}, {"dem": "Values: dem"}),
        (["continuous", "slope"], {}, {"dem": "Values: dem", "dem_slope": "Slope: dem"}),
        (["continuous", "height-above-ground"], {}, {"dem_continuous": "Values: dem", "dem_height": "Height: dem"}),
        # Variants of a style, by themselves and side by side.
        (["shaded-relief"], {}, {"dem_relief": "Relief: dem"}),
        (["shaded-relief-prism"], {"discrete": True}, {"dem_relief": "Relief: dem"}),
        (["shaded-slope"], {"ramps": ["turbo"]}, {"dem_slope": "Slope: dem"}),
        (["shaded-relief", "shaded-relief-prism", "slope"], {},
         {"dem_shaded-relief": "Shaded-relief: dem", "dem_shaded-relief-prism": "Shaded-relief-prism: dem",
          "dem_slope": "Slope: dem"}),
        (["shaded-relief", Style.continuous("relief", "turbo", field="slope", title="Mine")], {},
         {"dem_shaded-relief": "Shaded-relief: dem", "dem_relief": "Relief: dem"}),
        (["continuous"], {"ramps": ["turbo", "magma"]},
         {"dem_continuous-turbo": "Continuous-turbo: dem", "dem_continuous-magma": "Continuous-magma: dem"}),
        # Words of the caller. A name can have them at its end already.
        (["shaded-relief=SR"], {}, {"dem_SR": "SR: dem"}),
        (["shaded-relief=SR"], {"name": "N48"}, {"N48_SR": "SR: N48"}),
        (["shaded-relief=SR", "slope"], {"name": "N48_SR"}, {"N48_SR": "SR: N48", "N48_SR_slope": "Slope: N48_SR"}),
        (["shaded-relief=SR"], {"ramps": ["turbo", "magma"]},
         {"dem_SR-turbo": "SR-turbo: dem", "dem_SR-magma": "SR-magma: dem"}),
        (["continuous=HT", "slope=a/b c"], {}, {"dem_HT": "HT: dem", "dem_a_b-c": "A/b c: dem"}),
        (["continuous", "slope=SL"], {}, {"dem": "Values: dem", "dem_SL": "SL: dem"}),
    ],
)  # fmt: skip
def test_names_of_files_and_layers(make_raster, hills, tmp_path, styles, options, names):
    done = render_all(make_raster(hills(), "dem.tif"), styles, out_dir=tmp_path / "out", size=20, **options)
    assert {d.image.stem: d.layer.name for d in done} == names
    assert {d.sidecars[0].stem: re.search("<name>(.*)</name>", d.sidecars[0].read_text())[1] for d in done} == names


def test_no_file_is_written_twice_and_the_source_never(make_raster, hills, tmp_path):
    path = make_raster(hills(), "dem.tif")
    with pytest.raises(GeoglyphError, match="same file"):
        render_all(path, ["slope", "slope"], out_dir=tmp_path / "out")
    with pytest.raises(GeoglyphError, match="is the source itself"):
        render(path, "continuous", out_dir=path.parent, basemap=True)
    other = render(make_raster(hills(), "dem_slope.tif"), "slope", out_dir=tmp_path / "out", size=20)
    assert other.image.stem == "dem_slope_slope"  # "dem_slope" is what the slope of dem.tif is called


@pytest.mark.parametrize("held", ["dem_slope.png", "dem_slope.kml", "dem_slope.kmz", "dem_slope_legend.png"])
def test_a_file_that_another_program_has_open_is_named(make_raster, hills, tmp_path, monkeypatch, held):
    path, out = make_raster(hills(), "dem.tif"), tmp_path / "out"
    options = {"out_dir": out, "size": 20, "legend_image": True, "sidecar": "kmz" if "kmz" in held else "kml"}
    render(path, "slope", **options)
    before, move = (out / held).read_bytes(), os.replace

    def locked(part, target):
        if Path(target).name == held:
            raise PermissionError(13, "Access is denied")
        move(part, target)

    with open(out / held, "rb"):  # which is enough on Windows
        if os.name != "nt":
            monkeypatch.setattr(os, "replace", locked)
        with pytest.raises(GeoglyphError, match=f"{held}: Access is denied. Another program may have it open"):
            render(path, "slope", **options | {"style_changes": {"title": "Steepness"}})
    assert (out / held).read_bytes() == before and not [f for f in out.iterdir() if f.name.startswith(".")]


def test_files_of_an_earlier_picture_are_mentioned(make_raster, hills, tmp_path, caplog):
    path, out = make_raster(hills(), "dem.tif"), tmp_path / "out"
    for style in "shaded-relief-prism", "shaded-relief":
        render(path, style, out_dir=out, size=40, legend_image=True)
    assert "earlier picture" not in caplog.text  # all of them were made again
    render(path, "shaded-relief-prism", out_dir=out, size=20, sidecar="world")
    assert "beside dem_relief.png and may not fit it: dem_relief.kml, dem_relief_legend.png" in caplog.text
    assert (out / "dem_relief.kml").exists()  # it may be somebody's own
    caplog.clear()
    for _ in range(2):
        render(path, "shaded-relief", out_dir=out, basemap=True)
    assert [record.message.split(": ")[1] for record in caplog.records] == ["dem_relief_legend.png"]


@pytest.mark.parametrize(
    "options, message",
    [
        ({"style": "nice"}, 'no style "nice"'), ({"image_format": "gif"}, 'no format "gif"'),
        ({"style": "nice=SR"}, 'no style "nice"'), ({"style": "slope=?"}, "needs a word"),
        ({"sidecar": "txt"}, 'no sidecar "txt"'), ({"image_format": "tif", "sidecar": "kml"}, "its own position"),
        ({"resampling": "nice"}, 'no resampling "nice"'),
        ({"size": 0}, "at least 1 pixel"), ({"name": "?"}, "need a name"), ({"water_color": "nice"}, "not a color"),
        ({"water_values": [1]}, "need a water mask"), ({"water_range": (0, 1)}, "need a water mask"),
        ({"water_layer": "lakes"}, "need a water mask"),
    ],
)  # fmt: skip
def test_wrong_options_are_explained(make_raster, hills, tmp_path, options, message):
    with pytest.raises(GeoglyphError, match=message):
        render(make_raster(hills()), **{"style": "hillshade", "out_dir": tmp_path / "out"} | options)


def test_a_tile_of_open_sea_has_no_land_in_its_legend(make_raster, tmp_path):
    path = make_raster(np.zeros((40, 40), np.float32), west=-40, north=30)
    for style in ("shaded-relief", "shaded-relief-ocean"):
        legend = render(path, style, out_dir=tmp_path).legend
        assert not legend.sea and bool(legend.bar) == (style == "shaded-relief-ocean")  # a fixed ramp stays as it is
        assert [(entry.name, entry.share) for entry in legend.entries] == [("Sea", 1.0)]


def test_water_that_no_style_shows_is_reported(make_raster, hills, tmp_path, caplog):
    path = make_raster(hills())
    render(path, "shaded-relief-dry", out_dir=tmp_path, water_mask="lakes.gpkg")
    assert "no style drawn here shows water" in caplog.text
    # A raster of classes shows none either, and its classes are counted with those under water.
    caplog.clear()
    codes = np.ones((40, 40), np.int16)
    codes[:, :10] = 2
    path = make_raster(codes, "codes.tif", west=0.1, north=0.9)
    drawn = render(path, out_dir=tmp_path, water_mask=lake(tmp_path / "lake.gpkg", 0, 0, 1, 1))
    assert "no style drawn here shows water" in caplog.text
    assert [entry.share for entry in drawn.legend.entries] == [0.75, 0.25]


def test_damaged_and_unwritable_files_are_explained(make_raster, tmp_path):
    path = make_raster(np.random.default_rng(1).normal(100, 9, (300, 300)).astype(np.float32), "dem.tif")
    path.write_bytes(path.read_bytes()[:200_000])
    with pytest.raises(GeoglyphError, match="Cannot read"):
        render(path, "slope", out_dir=tmp_path / "out")
    path = make_raster(np.ones((9, 9), np.uint8), "ok.tif")
    for _ in "without the folder", "with it":
        with pytest.raises(GeoglyphError, match="Cannot write"):
            render(path, "continuous", out_dir=tmp_path / "out", name="n" * 300)
        assert not list((tmp_path / "out").iterdir())


def test_the_smallest_raster(make_raster, tmp_path):
    path = make_raster(np.array([[7]], np.float32))
    for drawn in render_all(path, ["shaded-relief", "slope", "aspect", "hillshade"], out_dir=tmp_path / "out"):
        assert read(drawn.image).shape[1:] == (1, 1)


def test_a_few_words_in_the_picture_file(make_raster, hills, tmp_path):
    path = make_raster(hills(), "dem.tif")
    info = {"Classification": "UNCLASSIFIED", "Program": "Test"}
    png = render(path, "hillshade", out_dir=tmp_path / "out", info=info)
    assert "UNCLASSIFIED" in str(gdal.Open(str(png.image)).GetMetadata())
    tif = gdal.Open(str(render(path, "hillshade", out_dir=tmp_path / "out", info=info, basemap=True).image))
    texts = tif.GetMetadata()
    assert texts["classification"] == "UNCLASSIFIED" and texts["Program"] == "Test"
    assert texts["TIFFTAG_SOFTWARE"] == f"Geoglyph {geoglyph.__version__}"
