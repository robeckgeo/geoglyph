from dataclasses import replace

import pytest

from geoglyph.color import CLASS_COLORS, Palette, Ramp, parse_color, pick_colors, read_colors, to_hex
from geoglyph.errors import GeoglyphError


@pytest.mark.parametrize(
    "text, color",
    [
        ("#0A141E", (10, 20, 30, 255)), ("#0a141e80", (10, 20, 30, 128)), ("10,20,30", (10, 20, 30, 255)),
        ("0A141E", (10, 20, 30, 255)), ("0a141e80", (10, 20, 30, 128)), ("102030", (16, 32, 48, 255)),
        ("10 20 30 40", (10, 20, 30, 40)), ((10, 20, 30), (10, 20, 30, 255)), ("White", (255, 255, 255, 255)),
    ],
)  # fmt: skip
def test_colors_people_write(text, color):
    assert parse_color(text) == color


@pytest.mark.parametrize("text", ["#12", "300,0,0", "nice", "1,2", "", (1, 2), "#GGGGGG"])
def test_colors_nobody_can_read(text):
    with pytest.raises(GeoglyphError, match="is not a color"):
        parse_color(text)


def test_ramp_blends_and_steps():
    ramp = Ramp.of([(0, "#000000"), (10, "#C80000"), (20, "#C8C800")])
    assert [ramp.color(v)[:2] for v in (-5, 0, 5, 15, 99)] == [(0, 0), (0, 0), (100, 0), (200, 100), (200, 200)]
    steps = Ramp.of([(0, "#000000"), (10, "#C80000"), (20, "#C8C800")], steps=True)
    assert [steps.color(v)[:2] for v in (-5, 9.9, 10, 25)] == [(0, 0), (0, 0), (200, 0), (200, 200)]


def test_a_ramp_without_blending_has_the_color_of_the_nearest_stop():
    ramp = Ramp.of([(0, "#000000"), (10, "#C80000"), (40, "#C8C800")])
    own = ramp.discrete()
    assert [own.color(v) for v in (-99, 4.9, 5, 24.9, 25, 99)] == [ramp.color(v) for v in (0, 0, 10, 10, 40, 40)]
    other = ramp.discrete([0, 20])  # the colors at these values, wherever the stops are
    assert [other.color(v) for v in (9.9, 10, 99)] == [ramp.color(v) for v in (0, 20, 20)]
    assert ramp.discrete([5]).color(1e9) == ramp.color(5)


def test_relative_ramp_lies_over_a_range():
    ramp = Ramp.of([("0%", "#000000"), ("50%", "#808080"), ("100%", "#FFFFFF")])
    assert ramp.relative
    laid = ramp.between(100, 300)
    assert laid.values == (100, 200, 300) and not laid.relative
    assert Ramp.of([(5, "red"), (10, "blue")]).between(0, 1).values == (0, 1)


def test_a_diverging_ramp_keeps_its_middle_at_the_center(tmp_path):
    file = tmp_path / "change.txt"
    file.write_text("# Loss and gain.\n# center: 0\n0% 200 0 0\n50% 250 250 250\n100% 0 0 100\n")
    ramp = read_colors(file)
    assert ramp.center == 0 and ramp.relative
    assert ramp.around_center(-3, 8) == (-8, 8) and ramp.around_center(2, 8) == (-8, 8)
    laid = ramp.between(-5, 10)  # ends that are given stay, and each side is stretched on its own
    assert laid.values == (-5, 0, 10) and [laid.color(v)[0] for v in (-5, 0, 10)] == [200, 250, 0]
    # A range on one side has the colors of that side.
    assert [ramp.between(0, 10).color(v)[:3] for v in (0, 10)] == [(250, 250, 250), (0, 0, 100)]
    assert [ramp.between(-9, -2).color(v)[:3] for v in (-9, -2)] == [(200, 0, 0), (250, 250, 250)]
    fixed = Ramp.of([(-1, "red"), (0, "white"), (3, "blue")])
    assert fixed.between(-10, 10).values == (-10, -5, 10) and fixed.around_center(-1, 3) == (-1, 3)
    file.write_text("# center: 0\n-1 200 0 0\n0 250 250 250\n3 0 0 100\n")
    assert read_colors(file).between(-10, 10).values == (-10, 0, 10)
    file.write_text("# center: 5\n-1 200 0 0\n3 0 0 100\n")
    with pytest.raises(GeoglyphError, match="between its ends"):
        read_colors(file)
    file.write_text("# center: of town\n# center: 1.5e-3\n0% 200 0 0\n100% 0 0 100\n")
    assert read_colors(file).center == 0.0015


@pytest.mark.parametrize("stops", [[], [("x", "red")]])
def test_ramps_that_make_no_sense(stops):
    with pytest.raises(GeoglyphError):
        Ramp.of(stops)


def test_gdaldem_file(tmp_path):
    file = tmp_path / "ramp.txt"
    file.write_text("# heights\nnv 0 0 0 0\n0% 10 20 30\n50%,40,50,60,128\n100% white\n")
    ramp = read_colors(file)
    assert ramp.relative and ramp.values == (0, 0.5, 1)
    assert ramp.colors == ((10, 20, 30, 255), (40, 50, 60, 128), (255, 255, 255, 255))


def test_class_files(tmp_path):
    text = tmp_path / "classes.csv"
    text.write_text("code,name,color\n1,Open water,#0000FF\n2,Ice and snow,250,250,255\n", encoding="utf-8")
    assert [(c.value, c.name, to_hex(c.color)) for c in read_colors(text, classes=True).classes] == [
        (1, "Open water", "#0000FF"),
        (2, "Ice and snow", "#FAFAFF"),
    ]
    clr = tmp_path / "esri.clr"
    clr.write_text("1 0 0 255 Water\n7 200 100 0 Bare rock\n")
    assert [(c.value, c.name) for c in read_colors(clr, classes=True).classes] == [(1, "Water"), (7, "Bare rock")]


QML = """<qgis><pipe><rasterrenderer band="1"><rastershader><colorrampshader colorRampType="{kind}">
<item value="1" label="one" color="#112233" alpha="255"/><item value="5" label="five" color="#445566" alpha="0"/>
</colorrampshader></rastershader></rasterrenderer></pipe></qgis>"""


def test_qgis_styles(tmp_path):
    file = tmp_path / "style.qml"
    file.write_text(QML.format(kind="INTERPOLATED"))
    assert read_colors(file).values == (1, 5)
    file.write_text(QML.format(kind="EXACT"))
    assert [(c.name, c.color[3]) for c in read_colors(file).classes] == [("one", 255), ("five", 0)]
    file.write_text(QML.format(kind="DISCRETE").replace('value="5"', 'value="inf"'))
    steps = read_colors(file)
    # QGIS colors everything up to and including 1 with the first color.
    assert [to_hex(steps.color(v)) for v in (-9, 1, 1.01, 50)] == ["#112233", "#112233", "#445566", "#445566"]
    file.write_text('<qgis><paletteEntry value="3" label="" color="#010203" alpha="255"/></qgis>')
    assert read_colors(file).classes[0].name == "Value 3"
    file.write_text("<qgis><nothing/></qgis>")
    with pytest.raises(GeoglyphError, match="no color ramp"):
        read_colors(file)


def test_gmt_palettes(tmp_path):
    file = tmp_path / "topo.cpt"
    file.write_text(
        "# COLOR_MODEL = RGB\n-10\t0\t0\t255\t50\t255\t255\t255\n50 white 100 255/0/0 U ;hills\n"
        "100 10 120 200\nB 0 0 0\nF 255 255 255\nN 128 128 128\n"
    )
    ramp = read_colors(file)
    # The second value on a line is no opacity, and at 100 the color jumps.
    assert ramp.values == (-10, 50, 100, 100, 120) and not ramp.has_alpha
    assert [to_hex(c) for c in ramp.colors] == ["#0000FF", "#FFFFFF", "#FF0000", "#0A0A0A", "#C8C8C8"]
    assert read_colors(file.rename(tmp_path / "topo.txt")) == ramp  # gdaldem goes by the header too
    for text, message in (
        ("0 red ;one\n", "cannot read the color line"), ("# COLOR_MODEL = +HSV\n0 0-1-1 1 90-1-1\n", "HSV"),
        ("# COLOR_MODEL = RGB\nN 1 2 3\n", "at least one value"),
    ):  # fmt: skip
        file.write_text(text)
        with pytest.raises(GeoglyphError, match=message):
            read_colors(file)


def test_gmt_palettes_that_are_stretched_later(tmp_path):
    """GMT keeps most of its palettes between 0 and 1, or between -1 and 1 around a hinge."""
    file = tmp_path / "a.cpt"
    plain = "0 0/0/0 0.5 100/0/0\n0.5 100/0/0 1 200/0/0\n"
    file.write_text(plain)
    assert read_colors(file).relative and read_colors(file).values == (0, 0.5, 1)
    file.write_text("# RANGE = -7000/0\n" + plain)
    assert not read_colors(file).relative and read_colors(file).values == (-7000, -3500, 0)
    sides = "-1 0/0/100 0 0/0/200\n0 0/90/0 1 200/200/0\n"  # the color jumps at the shore
    file.write_text("# HARD_HINGE\n" + sides)
    ramp = read_colors(file)
    assert ramp.relative and ramp.center == 0 and ramp.values == (0, 0.5, 0.5, 1)
    assert [ramp.between(200, 900).color(v)[:3] for v in (200, 900)] == [(0, 90, 0), (200, 200, 0)]
    assert [ramp.between(-90, -20).color(v)[:3] for v in (-90, -20)] == [(0, 0, 100), (0, 0, 200)]
    file.write_text("# HARD_HINGE\n# RANGE = -8000/4000\n" + sides)
    assert read_colors(file).values == (-8000, 0, 0, 4000) and not read_colors(file).relative


def test_geosoft_tables(tmp_path):
    file = tmp_path / "colors.tbl"
    for header in ("{ red grn blu }", "{RED GREEN BLUE}", " { r g b } "):
        file.write_text(f"{header}\r\n000 010 255\r\n 100 100 100\r\n255 000 007\r\n\r\n\x1a")
        ramp = read_colors(file)
        assert ramp.relative and ramp.values == (0, 0.5, 1)
        assert [c[:3] for c in ramp.colors] == [(0, 10, 255), (100, 100, 100), (255, 0, 7)]
    # Black adds to the other inks: 16 and 239 make a full 255 in Geosoft's own tables.
    file.write_text("{ blk cyn mag yel }\n016 239 239 000\n000 000 000 000\n008 000 255 255\n")
    assert [c[:3] for c in read_colors(file).colors] == [(0, 0, 239), (255, 255, 255), (247, 0, 0)]
    for text in ("", "no table\n", "{ hue sat val }\n1 2 3\n", "{ red grn blu }\n1 2\n", "{ red grn blu }\na b c\n"):
        file.write_text(text)
        with pytest.raises(GeoglyphError, match="not a Geosoft color table"):
            read_colors(file)


@pytest.mark.parametrize(
    "stops", [[("0%", "#0A141E"), ("33.333%", "10,20,30"), ("100%", "white")], [(-5.25, "#0A141E80"), (1200, "red")]]
)
@pytest.mark.parametrize("center", [None, 0, -1.5])
@pytest.mark.parametrize("sea", [None, 0, 2.5])
def test_a_ramp_survives_as_a_color_table(tmp_path, stops, center, sea):
    if sea is not None and stops[0][0] == "0%":
        with pytest.raises(GeoglyphError, match="heights in meters"):
            replace(Ramp.of(stops), sea=sea)
        return
    ramp = replace(Ramp.of(stops), center=center, sea=sea)
    (tmp_path / "ramp.txt").write_text(ramp.table() + "\n")
    assert read_colors(tmp_path / "ramp.txt") == ramp
    with pytest.raises(GeoglyphError, match="made of steps"):
        Ramp.of(stops, steps=True).table()


@pytest.mark.parametrize("text", ["", "# only a comment\n", "1 purple-ish\n", "1x 2 3 4\n"])
def test_unreadable_files(tmp_path, text):
    file = tmp_path / "bad.txt"
    file.write_text(text)
    with pytest.raises(GeoglyphError):
        read_colors(file)


def test_picked_colors_are_stable_and_different():
    assert [to_hex(c) for c in pick_colors([1, 2, 3])] == CLASS_COLORS[:3]
    assert pick_colors([3])[0] == pick_colors([1, 2, 3])[2]  # class 3 looks alike from tile to tile
    many = pick_colors(range(40))
    assert len(set(many)) == 40
    near_blue = parse_color(CLASS_COLORS[0])
    assert pick_colors([1], taken=[near_blue])[0] != near_blue


def test_palette_is_completed_with_the_values_it_misses():
    palette = Palette.of({1: ("Water", "#0000FF")}).completed([1, 4, 2])
    assert [(c.value, c.name) for c in palette.classes] == [(1, "Water"), (2, "Value 2"), (4, "Value 4")]
    with pytest.raises(GeoglyphError, match="twice"):
        Palette.of([(1, "a", "red"), (1, "b", "blue")])
    with pytest.raises(GeoglyphError, match="needs a code"):
        Palette.of([(1, "a")])
