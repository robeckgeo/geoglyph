import re
import xml.etree.ElementTree as ElementTree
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


def layer(name="a", **more):
    options = {"image": Path("out/a.png"), "box": KmlBox(49, 48, -122, -123), "balloon": "<b>hi</b>", "distance": 1e5}
    return Layer(name, **options | more)


class Balanced(HTMLParser):
    """Checks that every tag that opens also closes, in order."""

    def __init__(self, text):
        super().__init__()
        self.open, self.text = [], []
        self.feed(text)
        assert not self.open

    def handle_starttag(self, tag, attrs):
        self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open.pop() == tag

    def handle_data(self, data):
        self.text.append(data.strip())


def test_a_balloon_says_what_it_is_given():
    html = balloon("tile", "Relief", "About it.", LEGEND, [("Rows", "10", "5"), ("Type", "Byte", None)], {"By": "me"})
    text = " ".join(Balanced(html).text)
    for words in ("tile", "Relief", "About it.", "Heights (m)", "10", "Sea", "25 %", "Nothing", "(clear)", "A note.",
                  "By:", "me", "Rows", "Byte"):  # fmt: skip
        assert words in text
    assert text.index("10") < text.index("Sea")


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
    assert overlay.find(f"{KML}name").text == "R&D <1>"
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
    (overlay,) = root.iter(f"{KML}GroundOverlay")
    assert overlay.find(f"{KML}Icon/{KML}href").text == "sub/my picture.png"
    values = {part.tag.removeprefix(KML): float(part.text) for part in overlay.find(f"{KML}LatLonBox")}
    assert values == {"north": 49, "south": 48, "east": -122, "west": -123, "rotation": -1.5}


def test_a_tree_shows_one_picture_of_a_place_at_a_time():
    tree = Folder("all", folders=[Folder("n48", [layer("a"), layer("b")], one_at_a_time=True)], layers=[layer("c")])
    root = ElementTree.fromstring(tree_kml("all", tree, Path("out")))
    seen = {o.find(f"{KML}name").text: o.find(f"{KML}visibility").text for o in root.iter(f"{KML}GroundOverlay")}
    assert seen == {"a": "1", "b": "0", "c": "1"}
    links = [f.find(f"{KML}styleUrl") is not None for f in root.iter(f"{KML}Folder")]
    assert links == [False, True]
