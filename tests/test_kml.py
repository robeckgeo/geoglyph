import re
import xml.etree.ElementTree as ElementTree
from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path

import pytest

from geoglyph.grid import KmlBox
from geoglyph.kml import Folder, Layer, balloon, marking_for, overlay_kml, tree_kml
from geoglyph.legend import Cell, Entry, Legend

KML = "{http://www.opengis.net/kml/2.2}"
LEGEND = Legend(
    title="Heights (m)", bar=(Cell("#FFFFFF", "10"), Cell("#888888"), Cell("#000000", "0")), step=2,
    entries=(Entry("#0000FF", "Sea", 0.25), Entry("", "Nothing", 0.75)), note="A note.",
)  # fmt: skip


def layer(raster="a", **more):
    options = {"image": Path("out/a.png"), "box": KmlBox(49, 48, -122, -123), "balloon": "<b>hi</b>", "distance": 1e5}
    return Layer("Relief", raster, **options | more)


class Balanced(HTMLParser):
    """Checks that every tag that opens also closes, in order. Its text is what a reader sees."""

    def __init__(self, text):
        super().__init__()
        self.open, self.text = [], []
        self.feed(text)
        assert not self.open

    def handle_starttag(self, tag, attrs):
        if tag != "wbr":
            self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open.pop() == tag

    def handle_data(self, data):
        if self.open[-1:] != ["style"]:
            self.text.append(data.strip())


def test_a_balloon_says_what_it_is_given():
    facts = [("Source", ["10 x 5 pixels", "Data type: Byte"]), ("Picture", ["2 x 1 pixels"]), ("Place", ["Here", "x"])]
    for legend in LEGEND, replace(LEGEND, bar=()):
        html = balloon("tile", "Relief", "About it.", legend, facts, {"By": "me"})
        text = " ".join(Balanced(html).text)
        for words in ("tile", "Relief", "About it.", "Heights (m)", "Sea", "25 %", "Nothing", "(clear)", "A note.",
                      "By:", "me", "Source", "10 x 5 pixels", "Data type: Byte", "Picture", "2 x 1 pixels", "Place",
                      "Here"):  # fmt: skip
            assert text.count(words) == 1, words
        assert text.index("Sea") < text.index("By:") < text.index("Source") < text.index("Picture")


class Cells(Balanced):
    """The rows of all tables, inner ones first. A cell is its color (None without one) and its text."""

    def __init__(self, text):
        self.rows, self._open_rows = [], []
        super().__init__(text)

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == "tr":
            self._open_rows.append([])
        elif tag == "td":
            self._open_rows[-1].append([dict(attrs).get("bgcolor"), ""])

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "tr":
            self.rows.append(self._open_rows.pop())

    def handle_data(self, data):
        super().handle_data(data)
        if self._open_rows and self._open_rows[-1]:
            self._open_rows[-1][-1][1] += data.strip()


def test_details_stand_beside_a_color_bar_and_below_classes():
    def rows(legend):
        html = balloon("tile", "Relief", "", legend, [("Source", ["Byte"]), ("Picture", ["5"])], {"By": "me"})
        return [[text for _, text in row] for row in Cells(html).rows]

    assert ["Heights (m)", "By:meSourceBytePicture5"] in rows(replace(LEGEND, bar=LEGEND.bar[:1], step=1, entries=()))
    assert rows(replace(LEGEND, bar=()))[-1] == ["SourceByte", "Picture5"]


def test_a_program_that_only_takes_away_the_tags_of_the_style_sheet_does_not_show_it():
    html = balloon("tile", "Relief", "About it.", LEGEND, [("Source", ["Byte"])], {"classification": "SECRET"})
    bare = re.sub("</?style>", "", html)
    assert bare != html and " ".join(Balanced(bare).text).split() == " ".join(Balanced(html).text).split()


def test_a_heading_is_not_said_twice():
    for title, times in ("Land cover", 1), ("Classes", 2):
        legend = Legend(title=title, entries=(Entry("#0000FF", "Sea"),))
        text = Balanced(balloon("tile", "Land cover", "", legend, [])).text
        assert text.count("Land cover") == 1 and text.count("Classes") == times - 1


def test_a_long_name_can_go_on_after_an_underscore():
    html = balloon("N48_W123 & <b>_DEM", "Relief", "", Legend(), [])
    assert ">N48_<wbr>W123 &amp; &lt;b&gt;_<wbr>DEM<" in html


def test_the_style_sheet_has_the_classes_that_are_used_and_no_others():
    used, defined = set(), set()
    ring = ("#336699",) * 120
    for legend in LEGEND, replace(LEGEND, step=1), Legend(compass=ring), Legend(compass=ring[:8]), Legend():
        html = balloon("a", "b", "c", replace(legend, sea=legend.bar), [("d", ["e"])] * 3, {"classification": "SECRET"})
        (sheet,) = re.findall("<style>(.*?)</style>", html, re.S)
        defined |= set(re.findall(r"\.(gg[a-z-]*)", sheet))
        used |= {name for names in re.findall('class="(.*?)"', html) for name in names.split()}
        assert html.count(" style=") == 3  # the frame and the two banners
    assert used == defined


def color_bars(html):
    """The rows of all color bars: height in pixels, label, and rows that the label takes."""
    found = []
    for height, rest in re.findall(r'<tr><td bgcolor="#\w+"(?: width="30")? height="(\d+)"></td>(.*)</tr>', html):
        label = re.fullmatch(r'<td rowspan="(\d+)">(.*?)</td>', rest)
        found.append((int(height), label[2] if label else None, int(label[1]) if label else 0))
    return found


@pytest.mark.parametrize("above, below, step", [(3, 0, 10), (8, 0, 4), (16, 3, 2), (17, 10, 2), (0, 11, 3), (40, 1, 2)])
def test_a_blended_bar_keeps_its_height_and_shows_the_labels_that_fit(above, below, step):
    texts = [str(i) for i in range(above, -below - 1, -1)]
    cells = [Cell("#123456", texts[i // step] if i % step == 0 else "") for i in range((len(texts) - 1) * step + 1)]
    for bar, sea in (cells, ()), (cells[: 2 * step + 1], cells[2 * step :]):  # also as two bars
        rows = color_bars(balloon("tile", "Relief", "", Legend(bar=tuple(bar), step=step, sea=tuple(sea)), []))
        assert len(rows) == len(bar) + len(sea) and abs(sum(height for height, *_ in rows) - 150) <= 1
        assert sum(taken for *_, taken in rows) == len(rows)
    rows = color_bars(balloon("tile", "Relief", "", Legend(bar=tuple(cells), step=step), []))
    shown = [(sum(height for height, *_ in rows[:i]), label) for i, (_, label, _) in enumerate(rows) if label]
    labels = [label for _, label in shown]
    assert labels[0] == texts[0] and labels[-1] == texts[-1] and "0" in labels
    gaps = [b - a for (a, x), (b, y) in zip(shown, shown[1:]) if "0" not in (x, y)]
    assert min(gaps, default=12) >= 12
    if 150 / len(cells) * step >= 12:
        assert labels == texts


@pytest.mark.parametrize("count, high", [(5, 16), (10, 15), (13, 12), (30, 12)])
def test_a_block_of_color_always_has_its_label(count, high):
    legend = Legend(bar=tuple(Cell("#123456", f"{i} m") for i in range(count)))
    rows = color_bars(balloon("tile", "Relief", "", legend, []))
    assert [label for _, label, _ in rows] == [f"{i} m" for i in range(count)]
    assert {height for height, *_ in rows} == {high}


def test_a_balloon_has_eight_directions_in_a_table():
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    ring = [f"#{i}{i}{i}{i}{i}{i}" for i in range(8)]
    rows = Cells(balloon("tile", "Aspect", "", Legend(title="Slope faces", compass=tuple(ring)), [])).rows
    of = dict(zip(names, ring)) | {"level": "#FFFFFF"}
    table = ("NW", "N", "NE"), ("W", "level", "E"), ("SW", "S", "SE")
    assert rows[:3] == [[[of[name], name] for name in row] for row in table]


def test_a_balloon_has_blended_directions_in_a_wheel():
    ring = [f"#{i:02X}8040" for i in range(120)]  # clockwise from north
    balloons = Cells(balloon("tile", "Aspect", "", Legend(title="Slope faces", compass=tuple(ring)), []))
    text = [part for part in balloons.text if part]
    assert [part for part in text if len(part) == 1] == ["N", "W", "E", "S"]
    assert "Nearly level ground fades to white." in text
    wheel = [[color for color, _ in row] for row in balloons.rows if len(row) > 3]
    size = len(wheel)
    assert size == 21 and {len(row) for row in wheel} == {size}
    middle, last = size // 2, size - 1
    assert [wheel[r][c] for r, c in ((0, middle), (middle, last), (last, middle), (middle, 0))] == ring[::30]
    assert [wheel[r][c] for r, c in ((3, 17), (17, 17), (17, 3), (3, 3))] == ring[15::30]
    assert wheel[middle][middle] == "#FFFFFF" and wheel[0][0] is wheel[last][last] is None
    reds = [int(wheel[row][middle][1:3], 16) for row in range(middle + 1)]  # from full color at the rim to white
    assert reds[:3] == [0] * 3 and all(a <= b for a, b in zip(reds, reds[1:])) and 0 < reds[5] < 255


def test_a_balloon_has_the_sea_in_a_bar_of_its_own():
    land = tuple(Cell(f"#00{i:02X}00", "9" if i == 0 else "") for i in range(4))
    sea = tuple(Cell(f"#0000{i:02X}", "0" if i == 0 else "-8" if i == 3 else "") for i in range(4))
    legend = Legend(title="Elevation (m)", bar=land, step=3, sea=sea)
    balloons = Cells(balloon("tile", "Relief", "", legend, []))
    assert [row[0][0] for row in balloons.rows if row and row[0][0]] == [cell.color for cell in land + sea]
    text = [part for part in balloons.text if part]
    assert text.index("9") < text.index("Sea (m)") < text.index("0") < text.index("-8")
    assert "Sea (m)" not in balloon("tile", "Relief", "", LEGEND, [])


def test_text_with_html_in_it_stays_text():
    html = balloon("<i>x</i> & y", "t", "a < b", LEGEND, [], {"<script>": "alert('1')", "end": "]]>"})
    assert "<script>" not in html and "<i>" not in html
    assert "&lt;script&gt;" in html and "a &lt; b" in html
    text = overlay_kml(layer("R&D <1>", balloon=html), Path("out"))
    root = ElementTree.fromstring(text)
    overlay = root.find(f".//{KML}GroundOverlay")
    assert overlay.find(f"{KML}name").text == "Relief: R&D <1>"
    assert overlay.find(f"{KML}description").text == html


@pytest.mark.parametrize(
    "text, color",
    [
        ("UNCLASSIFIED", "#007A33"), ("unclassified//for public release", "#007A33"), ("CUI//SP-GEO", "#502B85"),
        ("CONFIDENTIAL", "#0033A0"), ("SECRET//NOFORN", "#C8102E"), ("TOP SECRET", "#FF8C00"),
        ("TOP SECRET//SCI", "#FCE83A"), ("Company use only", "#444444"),
    ],
)  # fmt: skip
def test_banner_colors(text, color):
    assert marking_for(text).color == color


def test_no_marking_unless_the_caller_gives_one():
    assert marking_for(None) is None and marking_for("  ") is None
    plain = balloon("a", "b", "", LEGEND, [], {"Program": "x"})
    assert "CLASSIFIED" not in plain.upper()
    marked = balloon("a", "b", "", LEGEND, [], {"classification": "SECRET", "Program": "x"})
    assert len(re.findall(">SECRET<", marked)) == 2 and "classification" not in marked.lower()


def test_one_overlay_in_its_place():
    box = KmlBox(49, 48, -122, -123, rotation=-1.5)
    root = ElementTree.fromstring(overlay_kml(layer(box=box, image=Path("out/sub/my picture.png")), Path("out")))
    (overlay,) = root  # in no folder and no document, where its name would be hidden at first
    assert overlay.tag == f"{KML}GroundOverlay" and overlay.find(f"{KML}name").text == "Relief: a"
    assert overlay.find(f"{KML}Style/{KML}BalloonStyle/{KML}text").text == "$[description]"
    assert overlay.find(f"{KML}Icon/{KML}href").text == "sub/my picture.png"
    values = {part.tag.removeprefix(KML): float(part.text) for part in overlay.find(f"{KML}LatLonBox")}
    assert values == {"north": 49, "south": 48, "east": -122, "west": -123, "rotation": -1.5}


def test_a_tree_shows_one_picture_of_a_place_at_a_time():
    tree = Folder("all", folders=[Folder("n48", [layer("a"), layer("b")], one_at_a_time=True)], layers=[layer("c")])
    root = ElementTree.fromstring(tree_kml(tree, Path("out")))
    seen = {o.find(f"{KML}name").text: o.find(f"{KML}visibility").text for o in root.iter(f"{KML}GroundOverlay")}
    assert seen == {"Relief: a": "1", "Relief: b": "0", "Relief: c": "1"}
    (document,), (folder,) = root, root.iter(f"{KML}Folder")
    assert document.find(f"{KML}name").text == "all" and folder.find(f"{KML}name").text == "n48"
    assert document.find(f"{KML}styleUrl") is None and folder.find(f"{KML}styleUrl").text == "#one-at-a-time"
    styles = {f"#{style.get('id')}" for style in document.iter(f"{KML}Style")}
    assert {link.text for link in root.iter(f"{KML}styleUrl")} == styles


def test_the_document_of_pictures_of_one_place_shows_one_at_a_time():
    root = ElementTree.fromstring(tree_kml(Folder("all", [layer("a"), layer("b")], one_at_a_time=True), Path("out")))
    (document,) = root
    assert document.find(f"{KML}styleUrl").text == "#one-at-a-time" and not [*root.iter(f"{KML}Folder")]
    assert [e.text for e in root.iter(f"{KML}visibility")] == ["1", "0"]
