"""Balloons fit the pop-up window of ArcGIS Earth.

It is 300 x 420 pixels, and no KML can change that. Headless Chrome shows the balloons in frames of the size that this
window leaves for a page, and measures them.
"""

import html
import json
import re
import shutil
import subprocess

import numpy as np
import pytest

from geoglyph import built_in_styles, render_all
from geoglyph.kml import balloon
from geoglyph.legend import Cell, Entry, Legend

BROWSER = next(filter(None, map(shutil.which, ("google-chrome", "chromium", "chromium-browser", "chrome"))), None)
WIDTH, HEIGHT = 280, 363
NAME = "Copernicus_DSM_COG_10_N48_00_W123_00_DEM"
OWN = {"classification": "UNCLASSIFIED//FOR PUBLIC RELEASE", "Program": "3DEP", "Edition": "2", "Date": "2026-12-23"}
ARIAL = 427.8  # width of "Geoglyph" in Arial at 100 pixels
SCRIPT = """<span style="font:100px Arial">Geoglyph</span><script>onload = () => {
  const text = document.querySelector("span").getBoundingClientRect().width;
  const sizes = [...document.querySelectorAll("iframe")].map(({contentDocument: {documentElement: page, body}}) =>
    [page.scrollWidth - page.clientWidth, body.lastElementChild.getBoundingClientRect().bottom + 8]);
  document.body.textContent = "@@" + JSON.stringify([text, sizes]) + "@@";
}</script>"""

pytestmark = pytest.mark.skipif(BROWSER is None, reason="Chrome is not on the path")


def measure(balloons, folder, width=WIDTH):
    """By how much each balloon is wider than the window, and the height it needs, in pixels."""
    frame = f'<iframe style="border:0;width:{width}px;height:{HEIGHT}px" srcdoc="%s"></iframe>'
    page = folder / "page.html"
    page.write_text("<!DOCTYPE html>" + "".join(frame % html.escape(b) for b in balloons) + SCRIPT, encoding="utf-8")
    options = ["--headless", "--no-sandbox", "--disable-gpu", f"--user-data-dir={folder / 'chrome'}", "--dump-dom"]
    done = subprocess.run([BROWSER, *options, page.as_uri()], capture_output=True, encoding="utf-8", timeout=60)
    found = re.search("@@(.*)@@", done.stdout)
    assert found, done.stderr
    text, sizes = json.loads(found[1])
    if abs(text - ARIAL) > 2:
        pytest.skip("no font here is as wide as Arial")
    return sizes


def test_every_style_fits(make_raster, hills, tmp_path):
    coast = {"west": -124.6, "north": 47.5, "pixel": 0.005}
    heights = make_raster(np.linspace(-9000, 1956, 100)[None] + hills(100, 100, 0, 9), f"{NAME}.tif", **coast)
    beach = make_raster(np.maximum(hills(100, 100, 300, 900), 0), f"beach/{NAME}.tif", **coast)
    basin = make_raster(hills(100, 100, 200, 285), f"basin/{NAME}.tif", west=-117.0, north=36.4)
    drawn = []
    for info in {}, OWN:
        for discrete in False, True:
            for style in built_in_styles().values():
                if style.is_classes:
                    codes = [known.value for known in style.colors.classes] or range(24)
                    codes = np.resize(codes, (20, 60)).astype(np.uint8)
                    sources = [make_raster(codes, f"{style.name}/{NAME}.tif", **coast)]
                else:
                    sources = [heights, beach, basin] if style.is_terrain else [beach]
                for source in sources:
                    options = {"size": 50, "discrete": discrete, "info": info, "out_dir": tmp_path / "out"}
                    (one,) = render_all(source, [style], **options)
                    drawn.append((f"{style.name}, {source.parent.name}, {discrete=}, {bool(info)=}", one))
    sizes = measure([one.layer.balloon for _, one in drawn], tmp_path)
    for (what, one), (too_wide, height) in zip(drawn, sizes, strict=True):
        assert too_wide <= 0, what
        blocks = len(one.legend.bar + one.legend.sea) if one.legend.step == 1 else 0
        most_classes, most_blocks = (7, 13) if OWN["Date"] in one.layer.balloon else (14, 16)
        if len(one.legend.entries) <= most_classes and blocks <= most_blocks:  # longer lists may scroll down
            assert height <= HEIGHT, what


@pytest.mark.parametrize("width", [WIDTH, 220])
def test_nothing_makes_a_balloon_wider(width, tmp_path):
    link = "https://example.com/?key=" + "0123456789abcdef" * 8  # nowhere to break
    bar = tuple(Cell("#123456", "1,234,567 and up" if i == 0 else "") for i in range(31))
    legends = (
        Legend("Elevation (m)", bar=bar, step=30, entries=(Entry("#0000FF", "Water", 0.001),), note="Some words. " * 9),
        Legend(entries=tuple(Entry("#123456", f"Class {i} with quite a long name", 1 / 60) for i in range(60))),
        Legend("Slope faces", compass=("#123456",) * 120),
        Legend("Slope faces", compass=("#123456",) * 8),
        Legend(),
    )
    facts = [("Source", ["432,000 x 216,000 pixels", "of 1,234 x 1,234 m"]), ("Picture", ["8,000 x 4,000 pixels"])]
    facts += [("Coordinates", ["NAD83(2011) / Conus Albers + NAVD88 height - Geoid18 (ftUS) (EPSG:6350+6360)", link])]
    balloons = [
        balloon(name, "A title", "About it.", legend, facts, {"Source": link, "classification": "SECRET//NOFORN"})
        for legend in legends
        for name in (NAME, "x" * 90, "a_b_" * 20)
    ]
    assert max(too_wide for too_wide, _ in measure(balloons, tmp_path, width)) <= 0
