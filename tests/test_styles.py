from pathlib import Path

import numpy as np
import pytest

from geoglyph import GeoglyphError, Palette, Ramp, Style, built_in_styles, load_pack
from geoglyph.color import _oklab
from geoglyph.styles import built_in_ramps, catalog, from_color_table, load_ramp, matching


def test_built_in_styles_are_complete():
    styles = built_in_styles()
    for name in (
        "shaded-relief", "shaded-relief-dry", "shaded-relief-ocean", "shaded-relief-prism", "hillshade",
        "hillshade-igor", "slope", "shaded-slope", "aspect", "height-above-ground", "continuous", "categorical",
        "copernicus-wbm", "copernicus-edm", "copernicus-flm", "copernicus-hem", "worldcover",
    ):  # fmt: skip
        assert styles[name].title and styles[name].description, name


#: What is left of a color without the red cones, and without the green ones (Machado 2009).
EYES = (
    [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
    [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]],
)


def seen(colors, eye=None):
    """Colors in OKLab as an eye sees them, where a gap of about 2 is just visible."""
    colors = np.asarray(colors, float)[:, :3]
    if eye is not None:
        colors = colors / 255
        light = np.where(colors <= 0.04045, colors / 12.92, ((colors + 0.055) / 1.055) ** 2.4)
        light = np.clip(light @ np.array(eye).T, 0, 1)
        colors = 255 * np.where(light <= 0.0031308, light * 12.92, 1.055 * light ** (1 / 2.4) - 0.055)
    return _oklab(colors)


def smallest_gap(some, others, eye=None):
    return np.linalg.norm(seen(some, eye)[:, None] - seen(others, eye)[None], axis=2).min()


#: Land colors at fixed heights, and the ramps whose colors they are.
DRY = {"timberline-dry": "timberline", "atlas-dry": "atlas", "alpenglow-dry": "alpenglow", "steppe-dry": "steppe"}


@pytest.mark.parametrize("name", DRY)
def test_dry_land_below_sea_level_fades_from_the_land_above_and_is_set_off_from_water(name):
    ramp, surface = load_ramp(name), load_ramp("ocean").color(0)
    colors = [ramp.color(height) for height in range(-430, 101, 5)]
    for eye in None, *EYES:
        steps = np.linalg.norm(np.diff(seen(colors, eye), axis=0), axis=1)
        assert steps.max() < 1.5  # no line to be seen, not at 0 m either
        assert smallest_gap([ramp.color(-86)], [ramp.color(0)], eye) > 4  # the floor of Death Valley
        assert smallest_gap(colors[:86], [surface], eye) > 10


def test_the_same_height_has_the_same_place_in_every_dry_ramp():
    """If this fails, a land ramp was changed, or one of its dry versions."""
    shares = np.linspace(0, 1, 2001)
    heights = [height for height in load_ramp("timberline-dry").values if height >= 0]
    places = []
    for height in heights:
        gaps = []
        for name, land in DRY.items():
            colors = np.stack([load_ramp(land).channel(shares, band) for band in range(3)], axis=1)
            gaps.append(np.abs(colors - load_ramp(name).color(height)[:3]).max(axis=1))
        gap = np.max(gaps, axis=0)
        assert gap.min() < 1, height
        places.append(shares[gap.argmin()])
    assert places[0] == 0 and places[-1] == 1 and (np.diff(places) > 0).all()


@pytest.mark.parametrize("sea", ["ocean", "sea"])
def test_a_wet_ramp_is_a_ramp_of_the_sea_below_the_land(sea):
    """Zero is water, as in most elevation models of a coast. Land starts at the next centimeter."""
    wet, blues, land = (load_ramp(name) for name in (f"timberline-{sea}", sea, "timberline-dry"))
    above = [height for height in land.values if height > 0]
    assert wet.values == (*blues.values, 0.01, *above)
    assert wet.colors == (*blues.colors, land.color(0), *map(land.color, above))
    assert wet.sea == 0 and blues.sea is None
    style = Style.continuous("wet", wet, field="elevation", water="auto", sea=load_ramp("grays").between(-9, 0))
    assert style.holds_sea and (style.sea_colors.values, style.sea_colors.colors) == (blues.values, blues.colors)


def test_the_sea_has_the_blues_of_the_ocean_at_smaller_depths():
    sea, ocean = load_ramp("sea"), load_ramp("ocean")
    assert sea.colors == ocean.colors and (sea.values[0], sea.values[-1]) == (-125, 0)
    assert all(shallow >= deep for shallow, deep in zip(sea.values, ocean.values))


def test_land_ramps_bring_the_colors_of_their_dry_version_for_what_lies_below_zero():
    for dry, land in DRY.items():
        below = load_ramp(land).below
        assert below.values == tuple(height for height in load_ramp(dry).values if height <= 0)
        assert [below.color(height) for height in below.values] == [load_ramp(dry).color(h) for h in below.values]
        assert load_ramp(dry).below is None and load_ramp(land).between(0, 9).below is None
    assert load_ramp("prism").below is None


def test_ndvi_is_blue_below_zero_white_at_zero_and_green_above():
    ndvi, blues, greens = (load_ramp(name) for name in ("ndvi", "blues", "greens"))
    assert (ndvi.values[0], ndvi.values[-1], ndvi.relative) == (-1, 1, False)
    white = (255, 255, 255, 255)
    assert ndvi.color(0) == white and ndvi.between(0, 1).color(0) == ndvi.between(-0.2, 0.9).color(0) == white
    for value in np.linspace(0.125, 1, 8):
        assert ndvi.color(value) == greens.color(value) and ndvi.color(-value) == blues.color(value)


def test_built_in_ramps_say_what_they_are_and_where_they_come_from():
    notice = (Path(__file__).parents[1] / "NOTICE").read_text(encoding="utf-8")
    for name, ramp in built_in_ramps().items():
        assert ramp.description.endswith("."), name
        assert load_ramp(name.upper()) == ramp
        assert ("License" in ramp.description or "CC" in ramp.description) == (f'"{name}"' in notice), name


@pytest.mark.parametrize(
    "name",
    [
        "alpenglow", "alpenglow-dry", "batlow", "blues", "canopy", "greens", "magma", "ndvi", "prism",
        "purple-white-green", "purples", "red-white-blue", "reds", "tol-rainbow", "turbo", "viridis",
        "yellow-orange-red",
    ],
)  # fmt: skip
def test_ramps_that_color_blind_readers_can_follow(name):
    """No two colors a third of the ramp apart look alike without the red or the green cones."""
    ramp = load_ramp(name)
    colors = [ramp.color(at) for at in np.linspace(ramp.values[0], ramp.values[-1], 101)]
    for eye in EYES:
        lab = seen(colors, eye)
        gaps = np.linalg.norm(lab[:, None] - lab[None], axis=2)
        assert gaps[np.triu_indices(101, 34)].min() > 5


@pytest.mark.parametrize("name", ["timberline", "atlas", "alpenglow", "steppe", "prism", *DRY])
def test_ramps_that_are_light_enough_for_shading(name):
    """Shading darkens a color in proportion, so it shows less the darker the color is. White shows all of it."""
    ramp = load_ramp(name)
    at = np.linspace(ramp.values[0], ramp.values[-1], 101)
    colors = np.array([ramp.color(value)[:3] for value in at], float)
    full = np.ptp(seen([[255] * 3, [140] * 3])[:, 0])
    kept = (seen(colors)[:, 0] - seen(colors * 140 / 255)[:, 0]) / full
    assert kept[at >= 0].min() > 0.6 and kept.min() > 0.5  # below sea level the dry ramps get darker


def test_ramps_that_keep_their_middle_at_zero():
    centered = {name for name, ramp in built_in_ramps().items() if ramp.center == 0}
    assert centered == {"red-white-blue", "purple-white-green", "ndvi"}


def test_a_pack_of_your_own(tmp_path):
    (tmp_path / "heat.txt").write_text("0% 0 0 0\n100% 255 0 0\n")
    (tmp_path / "land.csv").write_text("1,Rock,#808080\n2,Grass,#00FF00\n")
    pack = tmp_path / "mine.toml"
    pack.write_text(
        """
[heat]
title = "Heat"
short = "warmth"
ramp = "heat.txt"
unit = "K"
stretch = [2, 98]
match = ["*_LST*"]

[land]
classes = "land.csv"
transparent = [1]

[crops]
extends = "land"
classes = [[5, "Corn", "#FFFF00"]]

[steep]
extends = "slope"
ramp = [[0, "#FFFFFF"], [30, "#FF0000"]]
steps = true

[slope-classes]
extends = "slope"
discrete = true

[steep-magma]
extends = "steep"
ramp = "magma"

[steep-canopy]
extends = "steep-magma"
ramp = "canopy"

[low-canopy]
extends = "height-above-ground"
value_range = [0, 20]
"""
    )
    styles = load_pack(pack)
    assert styles["heat"].stretch == (2, 98) and styles["heat"].colors.relative
    assert (styles["heat"].kind, styles["land"].kind, styles["steep"].kind) == ("Warmth", "Land", "Slope")
    assert styles["steep"].short == ""  # so that files are named after the style itself
    assert styles["land"].transparent == (1,) and isinstance(styles["land"].colors, Palette)
    assert styles["crops"].transparent == (1,) and styles["crops"].colors.classes[0].name == "Corn"
    assert styles["steep"].field == "slope" and styles["steep"].colors.steps and not styles["steep"].discrete
    assert styles["slope-classes"].discrete and not styles["slope-classes"].colors.steps
    # A ramp without values of its own takes over the range of the one it replaces.
    assert styles["steep-magma"].value_range == (0, 30) and styles["steep-canopy"].value_range is None
    assert styles["low-canopy"].value_range == (0, 20)
    assert [s.name for s in matching("/data/T35_LST_day.tif", catalog([pack]))] == ["heat"]


@pytest.mark.parametrize(
    "text, message",
    [
        ("x = 1", "outside a style"),
        ("[a]\nramp = 'nowhere'", "There is no ramp"),
        ("[a]\nramp = 'viridis'\nclasses = []", "both a ramp and classes"),
        ("[a]\nramp = 'viridis'\ncolour = 'red'", "unknown keys: colour"),
        ("[a]\nextends = 'b'", "does not exist"),
        ("[a]\nfield = 'height'\nramp = 'viridis'", "field must be one of"),
        ("[a]\ntitle = 'nothing to draw'", "needs a ramp or classes"),
        ("[a]\nfield = 'none'", "needs a shade"),
        ("[a]\nextends = 'slope'\ntransparent = [0]", "Only values and classes"),
        ("[a]\nextends = 'aspect'\nclasses = [[1, 'x', 'red']]", "aspect takes a ramp, not classes"),
        ("[a]\nclasses = [[1, 'x', 'red']]\ntransparent_up_to = 0", "list the classes"),
        ("[a]\nextends = 'shaded-relief'\nsea = 'grays'", "at heights in meters, not in percent"),
        ("[a]\nramp = 'viridis'\nvalue_range = [5, 5]", "value_range takes a low and a high number"),
        ("[a]\nramp = 'viridis'\nstretch = [2]", "stretch takes a low and a high number"),
        ("[a]\nramp = 'viridis'\nvalue_range = ['0', '9']", "value_range takes a low and a high number"),
        ("[a", "Cannot read"),
    ],
)
def test_mistakes_in_a_pack_are_explained(tmp_path, text, message):
    pack = tmp_path / "bad.toml"
    pack.write_text(text)
    with pytest.raises(GeoglyphError, match=message) as error:
        load_pack(pack)
    assert "bad.toml" in str(error.value)


def test_styles_from_outside_come_before_the_built_in_ones():
    mine = Style.categorical("mine", {0: ("Nothing", "white")}, match=("*_WBM.tif",))
    name = "Copernicus_DSM_COG_10_N48_00_W123_00_WBM.tif"
    assert [s.name for s in matching(name, catalog())] == ["copernicus-wbm"]
    assert [s.name for s in matching(name, catalog([mine]))] == ["mine"]
    replaced = Style.continuous("slope", "viridis")
    assert catalog([replaced])["slope"] is replaced
    assert built_in_styles()["slope"] is not replaced


def test_styles_in_code():
    style = Style.categorical("sources", {2: ("Radar", "#006400"), 3: "#FFD700"}, title="Sources", transparent=[0])
    assert style.is_classes and not style.is_terrain and style.transparent == (0,)
    assert [c.name for c in style.colors.classes] == ["Radar", "Value 3"]
    assert isinstance(Style.continuous("t", [(0, "blue"), (40, "red")]).colors, Ramp)
    with pytest.raises(GeoglyphError, match="lists classes"):
        load_ramp_from_classes()


def load_ramp_from_classes():
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "classes.qml"
        file.write_text('<qgis><paletteEntry value="3" label="" color="#010203" alpha="255"/></qgis>')
        load_ramp(file)


def test_clear_colors_of_a_raster_stay_clear():
    style = from_color_table("own", {0: ("Nothing", (0, 0, 0, 0)), 1: ("Water", (0, 0, 255, 255))})
    assert style.transparent == (0,)
