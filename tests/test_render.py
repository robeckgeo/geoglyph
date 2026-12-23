import hashlib
import logging

import numpy as np
import pytest
from osgeo import gdal, ogr, osr

import geoglyph
from conftest import colors_in, read
from geoglyph import GeoglyphError, Style, built_in_styles, load_ramp, render, render_all
from geoglyph.color import parse_color
from geoglyph.shrink import Shrinker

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
    assert drawn.image.name == f"raster_{style}.png"
    assert [s.name for s in drawn.sidecars] == [f"raster_{style}.kml", f"raster_{style}_legend.png"]
    pixels = read(drawn.image)
    assert pixels.shape[1:] == (100, 50)  # posts at 48 degrees north stand two thirds as far apart east to west
    assert opaque(drawn.image).all()
    assert pixels.std() > 5  # something is there to see


@pytest.mark.parametrize("size", [17, 40, 64, 1000])
def test_classes_keep_their_exact_colors_at_any_size(make_raster, tmp_path, size):
    codes = np.random.default_rng(4).choice([0, 1, 7, 200], (90, 90)).astype(np.uint8)
    style = Style.categorical("land", {1: ("Water", "#0000D2"), 7: ("Rock", "#8C4614")}, transparent=[0])
    path = make_raster(codes, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    drawn = render(path, style, out_dir=tmp_path / "out", size=size)
    other = drawn.legend.entries[-1]
    assert (other.name, drawn.legend.entries[0].name) == ("Value 200", "Water")
    allowed = {parse_color(c)[:3] for c in ("#0000D2", "#8C4614", other.color)}
    assert colors_in(drawn.image) == allowed
    alpha = read(drawn.image)[3]
    assert set(np.unique(alpha)) == {0, 255}
    if size == 1000:
        assert np.array_equal(alpha == 0, codes == 0)


@pytest.mark.parametrize("derive_at", ["preview", "source"])
@pytest.mark.parametrize("size", [23, 90, 1000])
def test_aspect_uses_only_the_colors_of_its_wheel(make_raster, hills, tmp_path, size, derive_at):
    style = built_in_styles()["aspect"]
    changes = {"derive_at": derive_at}
    path = make_raster(hills(200, 200))
    drawn = render(path, "aspect", out_dir=tmp_path / "out", size=size, style_changes=changes)
    assert colors_in(drawn.image) <= {c.color[:3] for c in style.colors.classes}
    assert len(drawn.legend.compass) == 9


def test_aspect_points_down_the_slope(make_raster, tmp_path):
    """A pyramid: each side has the color of the way it faces, also after shrinking."""
    y, x = np.mgrid[-100:101, -100:101] + 0.0
    z = (500 - np.maximum(np.abs(x), np.abs(y))).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    pixels = read(render(path, "aspect", out_dir=tmp_path / "out", size=51).image)[:3]
    colors = {c.name: c.color[:3] for c in built_in_styles()["aspect"].colors.classes}
    for name, (row, col) in {"North": (8, 25), "South": (42, 25), "West": (25, 8), "East": (25, 42)}.items():
        assert tuple(pixels[:, row, col]) == colors[name], name


def test_the_side_toward_the_light_is_bright(make_raster, tmp_path):
    y, x = np.mgrid[-100:101, -100:101] + 0.0
    z = (900 - 4 * np.hypot(x, y)).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10))
    gray = read(render(path, "hillshade", out_dir=tmp_path / "out", size=50).image)[0].astype(int)
    assert gray[12, 12] > gray[37, 37] + 100  # upper left against lower right
    turned = render(path, "hillshade", out_dir=tmp_path / "out2", size=50, azimuth=135)
    assert read(turned.image)[0].astype(int)[37, 37] > read(turned.image)[0].astype(int)[12, 12] + 100


# --- Voids, clear values and ranges ---------------------------------------------------------------------


@pytest.mark.parametrize("void, nodata", [(-32767, -32767), (np.nan, None), (-9999, None)])
def test_voids_are_clear_and_leave_no_fringe(make_raster, tmp_path, void, nodata):
    y, x = np.mgrid[0:200, 0:200]
    hole = np.hypot(x - 100, y - 90) < 45
    z = np.where(hole, void, 250).astype(np.float32)
    path = make_raster(z, srs="EPSG:32610", transform=(500000, 10, 0, 5000000, 0, -10), nodata=nodata)
    level = Style.continuous("level", [(0, "#000000"), (500, "#C8C8C8")])
    for style, gray in ((level, 100), ("hillshade", 181), ("hillshade-igor", 255)):
        drawn = render(path, style, out_dir=tmp_path / "out", size=60)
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


def test_directions_in_a_ramp_that_closes_keep_their_wheel(make_raster, hills, tmp_path):
    path = make_raster(hills(100, 100))
    options = {"out_dir": tmp_path, "size": 100, "sidecar": "none"}
    wheel = render(path, "aspect", **options).legend.compass
    blended = render(path, "aspect", ramps=["compass"], **options)
    assert blended.legend.compass == wheel and not blended.legend.bar and blended.legend.note
    assert len(colors_in(blended.image)) > 100
    part = render(path, "aspect", ramps=["compass"], value_range=(0, 180), **options).legend
    assert part.bar and not part.compass  # half of it goes nowhere around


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
        assert any(entry.name == "Sea" for entry in coast.legend.entries)
        assert not any(entry.name == "Sea" for entry in desert.legend.entries)


def test_the_ocean_mask_can_be_turned_off_or_replaced(make_raster, slanted, tmp_path):
    coast = make_raster(slanted, "coast.tif", **COAST)
    options = {"out_dir": tmp_path / "out", "size": 100}
    assert not blue(render(coast, "shaded-relief-fixed", ocean_mask="none", **options).image).any()
    own = lake(tmp_path / "own.gpkg", -116.95, 36.3, -116.9, 36.35)
    desert = make_raster(slanted, "desert.tif", **DESERT)
    drawn = render(desert, "shaded-relief-fixed", ocean_mask=own, **options)
    sea = blue(drawn.image)
    assert sea[30:45, 23:39].mean() > 0.9 and not sea[60:].any() and not sea[:, 60:].any()
    assert drawn.legend.entries[0].name == "Sea"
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
    assert np.array_equal(blue(render(desert, "shaded-relief-bathy", **options).image), sea)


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


def test_the_wet_style_lists_its_depths(make_raster, tmp_path):
    z = np.tile(np.linspace(-3000, 40, 60), (60, 1)).astype(np.float32)
    path = make_raster(z, **DESERT)
    names = [entry.name for entry in render(path, "shaded-relief-bathy", out_dir=tmp_path).legend.entries]
    assert names == ["Sea", "Sea, 200 m deep", "Sea, 1,000 m deep", "Sea, 2,500 m deep"]
    lower = render(path, "shaded-relief-bathy", out_dir=tmp_path, sea_level=-2900).legend.entries
    assert [entry.name for entry in lower] == ["Sea", "Sea, 100 m deep"]  # no more than that


@pytest.mark.parametrize(
    "deepest, low, listed",
    [
        (8, -11000, []),  # an uneven surface without depths, so it keeps one color
        (20, -100, [1, 2, 5, 10, 20]),  # counts as 50 m deep
        (90, -178.2, [2, 5, 10, 20, 50]),
        (1000, -1980, [50, 100, 200, 500, 1000]),
        (9000, -11000, [200, 1000, 2500, 4000, 6000]),  # an ocean keeps the depths of the ramp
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
        assert np.abs(read(drawn.image)[:3] - expected).max() <= 1
        if ends == low:
            assert [entry.name for entry in drawn.legend.entries] == ["Sea", *(f"Sea, {d:,} m deep" for d in listed)]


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
    labels = {}
    for style in ("shaded-relief-bathy", "shaded-relief-dry"):
        bar = render(path, style, **options).legend.bar
        labels[style] = [cell.label for cell in reversed(bar) if cell.label]
    assert labels["shaded-relief-bathy"][:2] == ["0", "100"]
    assert labels["shaded-relief-dry"][:2] == ["-430", "-100"]
    higher = render(path, "shaded-relief-bathy", sea_level=50, **options).legend.bar
    assert higher[-1].label == "50"


def test_dry_and_wet_styles_do_not_ask_the_mask(make_raster, slanted, tmp_path):
    coast = make_raster(slanted, "coast.tif", **COAST)
    desert = make_raster(slanted, "desert.tif", **DESERT)
    assert not blue(render(coast, "shaded-relief-dry", out_dir=tmp_path / "out", size=100).image).any()
    wet = blue(render(desert, "shaded-relief-bathy", out_dir=tmp_path / "out", size=100).image)
    middle = wet.shape[1] // 2
    assert wet[:, : middle - 2].all() and not wet[:, middle + 2 :].any()


@pytest.mark.parametrize("name, spot", [("shaded-relief-bathy", DESERT), ("shaded-relief-fixed", COAST)])
def test_a_pixel_on_the_shore_mixes_only_the_land_and_the_sea_in_it(make_raster, tmp_path, name, spot):
    """The mean height of a cliff and the deep sea below it is the height of neither. It must not show."""
    z = np.full((120, 120), 40, np.float32)
    z[:, :50] = -300
    z[40:60, 46:52] = z[80:100, 53:60] = np.nan
    options = {"out_dir": tmp_path / "out", "size": 40, "style_changes": {"shade": ""}}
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


@pytest.mark.parametrize("basemap", [False, True])
def test_strips_leave_no_trace(make_raster, hills, tmp_path, monkeypatch, basemap):
    z = hills(500, 150)
    z[200:215, 30:60] = -9999
    path = make_raster(z, "a.tif", nodata=-9999)
    styles = ["shaded-relief", "hillshade", "slope", "aspect"]
    options = {"size": 130, "basemap": basemap, "image_format": "tif"}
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
    "styles, name, files",
    [
        (["slope"], None, ["dem_slope"]), (["slope"], "N48W123", ["N48W123"]),
        (["slope", "aspect"], "N48W123", ["N48W123_slope", "N48W123_aspect"]),
        (["continuous"], None, ["dem"]), (["continuous", "slope"], None, ["dem", "dem_slope"]),
        (["continuous", "height-above-ground"], None, ["dem_continuous", "dem_height-above-ground"]),
    ],
)  # fmt: skip
def test_file_names(make_raster, hills, tmp_path, styles, name, files):
    done = render_all(make_raster(hills(), "dem.tif"), styles, out_dir=tmp_path / "out", name=name, size=20)
    assert [d.image.stem for d in done] == files


def test_no_file_is_written_twice_and_the_source_never(make_raster, hills, tmp_path):
    path = make_raster(hills(), "dem.tif")
    with pytest.raises(GeoglyphError, match="same file"):
        render_all(path, ["slope", "slope"], out_dir=tmp_path / "out")
    with pytest.raises(GeoglyphError, match="is the source itself"):
        render(path, "continuous", out_dir=path.parent, basemap=True)


@pytest.mark.parametrize(
    "options, message",
    [
        ({"style": "nice"}, 'no style "nice"'), ({"image_format": "gif"}, 'no format "gif"'),
        ({"sidecar": "txt"}, 'no sidecar "txt"'), ({"image_format": "tif", "sidecar": "kml"}, "its own position"),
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
    drawn = render(path, "shaded-relief", out_dir=tmp_path)
    assert not drawn.legend.bar
    assert [(entry.name, entry.share) for entry in drawn.legend.entries] == [("Sea", 1.0)]


def test_water_that_no_style_shows_is_reported(make_raster, hills, tmp_path, caplog):
    path = make_raster(hills())
    render(path, "slope", out_dir=tmp_path, water_mask="lakes.gpkg")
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
    with pytest.raises(GeoglyphError, match="Cannot write"):
        render(make_raster(np.ones((9, 9), np.uint8), "ok.tif"), "continuous", out_dir=tmp_path / "out", name="n" * 300)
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
