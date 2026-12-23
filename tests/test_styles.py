from pathlib import Path

import numpy as np
import pytest

from geoglyph import GeoglyphError, Palette, Ramp, Style, built_in_styles, load_pack
from geoglyph.color import _oklab
from geoglyph.styles import built_in_ramps, catalog, from_color_table, load_ramp, matching


def test_built_in_styles_are_complete():
    styles = built_in_styles()
    for name in (
        "shaded-relief", "shaded-relief-dry", "shaded-relief-bathy", "shaded-relief-prism", "hillshade",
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


def test_dry_land_below_sea_level_is_set_off_from_the_land_above_and_from_water():
    land, sea = load_ramp("timberline-2800"), load_ramp("ocean")
    below = [land.color(height) for height in range(-450, -1)]
    lowland = np.array([land.color(height)[:3] for height in range(-1, 201, 10)])
    lowland = np.concatenate([shade * lowland for shade in np.linspace(0.45, 1, 12)])
    assert smallest_gap(below, lowland) > 5.5
    water = [sea.color(depth) for depth in range(-11000, 1, 50)]
    for eye in None, *EYES:
        assert smallest_gap([land.color(-2)], [land.color(-1)], eye) > 12  # the line at sea level
        assert smallest_gap(below, water, eye) > 9


def test_built_in_ramps_say_what_they_are_and_where_they_come_from():
    notice = (Path(__file__).parents[1] / "NOTICE").read_text(encoding="utf-8")
    for name, ramp in built_in_ramps().items():
        assert ramp.description.endswith("."), name
        assert load_ramp(name.upper()) == ramp
        assert ("License" in ramp.description or "CC" in ramp.description) == (f'"{name}"' in notice), name


@pytest.mark.parametrize(
    "name",
    [
        "alpenglow", "batlow", "blues", "canopy", "greens", "magma", "prism", "purple-white-green", "red-white-blue",
        "reds", "tol-rainbow", "turbo", "viridis",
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


@pytest.mark.parametrize("name", ["timberline", "timberline-2800", "atlas", "alpenglow", "steppe", "prism"])
def test_ramps_that_are_light_enough_for_shading(name):
    """Shading darkens a color in proportion, so it shows less the darker the color is. White shows all of it."""
    ramp = load_ramp(name)
    colors = np.array([ramp.color(at)[:3] for at in np.linspace(ramp.values[0], ramp.values[-1], 101)], float)
    full = np.ptp(seen([[255] * 3, [140] * 3])[:, 0])
    assert ((seen(colors)[:, 0] - seen(colors * 140 / 255)[:, 0]) / full).min() > 0.6


def test_ramps_with_two_sides_are_the_ones_that_say_so():
    sided = {name for name, ramp in built_in_ramps().items() if ramp.center is not None}
    assert sided == {"red-white-blue", "purple-white-green"}


def test_a_pack_of_your_own(tmp_path):
    (tmp_path / "heat.txt").write_text("0% 0 0 0\n100% 255 0 0\n")
    (tmp_path / "land.csv").write_text("1,Rock,#808080\n2,Grass,#00FF00\n")
    pack = tmp_path / "mine.toml"
    pack.write_text(
        """
[heat]
title = "Heat"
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
    assert styles["land"].transparent == (1,) and isinstance(styles["land"].colors, Palette)
    assert styles["crops"].transparent == (1,) and styles["crops"].colors.classes[0].name == "Corn"
    assert styles["steep"].field == "slope" and styles["steep"].colors.steps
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
