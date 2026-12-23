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
