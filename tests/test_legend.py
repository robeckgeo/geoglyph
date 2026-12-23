import math

import numpy as np
import pytest

from conftest import read
from geoglyph import render
from geoglyph.color import parse_color
from geoglyph.labels import can_be_labeled, nearest_round_numbers, number, one_by_one, round_numbers, span
from geoglyph.legend import Cell, Entry, Legend
from geoglyph.legend_image import draw_legend


@pytest.mark.parametrize(
    "low, high, inner",
    [(0, 1384, [500, 1000]), (-4.5, 1956, [500, 1000, 1500]), (0, 1, [0.2, 0.4, 0.6, 0.8]), (212, 219, [214, 216])],
)
def test_round_numbers_between_the_ends(low, high, inner):
    marks = round_numbers(low, high)
    assert marks == pytest.approx([low, *inner, high])


@pytest.mark.parametrize(
    "low, high, first, second, last",
    [
        (0.3, 1215, 0, 100, 1200), (212, 219, 212, 212.5, 219), (-84.6, 0, -80, -70, 0), (0, 1, 0, 0.1, 1),
        (-8, 8, -8, -6, 8), (-0.0004, 0.0007, -0.0004, -0.0003, 0.0007), (1e6, 1e6 + 3, 1e6, 1e6 + 0.25, 1e6 + 3),
    ],
)  # fmt: skip
def test_round_numbers_for_classes(low, high, first, second, last):
    marks = nearest_round_numbers(low, high)
    assert [marks[0], marks[1], marks[-1]] == pytest.approx([first, second, last]) and 7 <= len(marks) <= 16
    assert can_be_labeled(marks)  # what the legend names is exactly the value whose color it shows


def test_labels_where_a_ramp_jumps():
    """Next to nothing apart, as the sea at 0 m and the land at 0.01 m, or two colors at one value."""
    assert one_by_one([-100, 0, 0.01, 2800]) == ["-100", "0", "above 0", "2,800"]
    assert one_by_one([0, 5, 5, 10]) == ["0", "5", "above 5", "10"]


@pytest.mark.parametrize(
    "value, among, text",
    [
        (1384.2, None, "1,384"), (0.25, None, "0.25"), (12.34, None, "12.3"), (-3, None, "-3"),
        (0.5, [0, 0.5, 1], "0.5"), (0.5, [0, 0.25, 0.5], "0.50"), (0.5, [0.12345, 0.5, 1], "0.50"),
        (500, [0, 500, 1000], "500"), (0.3, [0.3, 500], "0"), (-0.0, None, "0"), (-0.001, None, "0.00"),
    ],
)  # fmt: skip
def test_numbers_for_people(value, among, text):
    assert number(value, among) == text


def test_tiny_numbers_for_people():
    marks = nearest_round_numbers(0, 5e-9)
    assert [number(v, marks) for v in marks[:4]] == ["0", "5e-10", "1e-09", "1.5e-09"]
    assert len(marks) == 11 and can_be_labeled(marks)
    assert nearest_round_numbers(0, 3e-12)[:3] == [0, 2.5e-13, 5e-13]
    assert span(1.25e-7, 0.0004) == "1.25e-07 to 0.0004"
    assert number(-2.5e-9) == "-2.5e-09"
    assert number(0.0004, [0.0004, 0.01]) == "0.0004"  # beside larger ones they are written out


def test_ranges_for_people():
    assert span(-4.5, 1955.62) == "-4.5 to 1,955.6"
    assert span(0, 7.8712) == "0.00 to 7.87"
    assert span(0, 1) == "0 to 1"
    assert span(0.12, 0.98) == "0.1200 to 0.9800"


@pytest.mark.parametrize(
    "share, text",
    [(None, ""), (0.61, "61 %"), (0.0999, "10 %"), (0.0052, "0.5 %"), (0.0003, "0.03 %"), (1e-7, "< 0.01 %")],
)
def test_shares_for_people(share, text):
    assert Entry("#000000", "a", share).percent == text


@pytest.mark.parametrize("discrete", [False, True])
def test_the_image_of_a_wheel_has_north_at_the_top(make_raster, hills, tmp_path, discrete):
    """Blended colors fade toward its middle, as they do in the picture toward level ground."""
    drawn = render(make_raster(hills()), "aspect", out_dir=tmp_path, legend_image=True, discrete=discrete)
    pixels = read(drawn.sidecars[-1]).astype(int)
    rows, cols = np.nonzero(np.ptp(pixels, axis=0) > 60)  # letters and frames are gray
    size = np.ptp(rows)
    assert size > 200 and abs(size - np.ptp(cols)) <= 2
    ring = drawn.legend.compass
    for i in range(8):
        color = np.array(parse_color(ring[i * len(ring) // 8])[:3])
        for away, strength in (0.35 * size, 1), (0.25 * size, 1 if discrete else 0.5):
            row = round((rows.min() + rows.max()) / 2 - away * math.cos(math.radians(45 * i)))
            col = round((cols.min() + cols.max()) / 2 + away * math.sin(math.radians(45 * i)))
            assert np.abs(pixels[:, row, col] - (255 - (255 - color) * strength)).max() <= 8, i
    grown = 1 if discrete else 0  # white lines between eight colors, and none between blended ones
    circle = [round(0.35 * size * f(a)) for a in np.linspace(0, 2 * math.pi, 2000) for f in (math.cos, math.sin)]
    center = (rows.min() + rows.max()) // 2, (cols.min() + cols.max()) // 2
    around = pixels[:, center[0] - np.array(circle[::2]), center[1] + np.array(circle[1::2])]
    assert (around.min(axis=0) > 235).any() == bool(grown)


def _bar_of(drawn) -> tuple[np.ndarray, np.ndarray]:
    """The colors down the middle of the bar in a legend image, and those of the cells in the legend."""
    column = read(drawn.sidecars[-1])[:3, :, 40].T.astype(int)
    framed = np.nonzero((column == 0x99).all(axis=1))[0]  # the gray lines above and below
    cells = np.array([parse_color(cell.color)[:3] for cell in drawn.legend.bar])
    return column[framed[0] : framed[-1] + 1], cells


def test_the_image_of_a_ramp_shows_blocks_or_blends(make_raster, tmp_path):
    z = np.linspace(0, 45, 400, dtype=np.float32).reshape(20, 20)
    options = {"out_dir": tmp_path, "legend_image": True, "ramps": ["slope"], "sidecar": "none"}
    for discrete in (True, False):
        bar, cells = _bar_of(render(make_raster(z), "continuous", discrete=discrete, **options))
        each = (len(bar) - 1) // len(cells)
        assert np.abs(bar[each // 2 : -1 : each] - cells).max() <= (0 if discrete else 5)  # the middle of each cell
        steps = np.abs(np.diff(bar[2:-2], axis=0)).max(axis=1)
        if discrete:  # nothing changes inside a block
            assert len(cells) == 5 and np.count_nonzero(steps) <= 2 * 4
        else:  # and nothing jumps in a bar that blends
            assert len(cells) == 33 and steps.max() <= 5


def test_a_long_note_does_not_widen_the_image_of_a_legend(make_raster, tmp_path):
    options = {"out_dir": tmp_path, "legend_image": True, "ramps": ["slope"], "sidecar": "none"}
    z = np.linspace(0, 45, 400, dtype=np.float32).reshape(20, 20)
    drawn = render(make_raster(z), "continuous", discrete=True, **options)
    pixels = read(drawn.sidecars[-1])[:3].min(axis=0)
    assert len(drawn.legend.note) > 40 and pixels.shape[1] < 400
    written = np.nonzero((pixels < 128).any(axis=0))[0]
    assert written.min() >= 20 and written.max() < pixels.shape[1] - 20  # and no word is cut off


def test_the_image_of_a_legend_has_the_sea_below_the_land(tmp_path):
    """In a bar of its own with a heading, and the one color of a mask below that."""
    land, sea = (tuple(Cell(color, text) for text in "ab" for _ in "12345") for color in ("#FF0000", "#0000FF"))
    legends = {
        "land": Legend("Elevation (m)", land, 5), "both": Legend("Elevation (m)", land, 5, sea),
        "all": Legend("Elevation (m)", land, 5, sea, (Entry("#00FF00", "Water", 0.2),)), "sea": Legend(sea=sea, step=5),
    }  # fmt: skip
    rows, heights = {}, {}
    for name, legend in legends.items():
        draw_legend(legend, tmp_path / f"{name}.png")
        column = read(tmp_path / f"{name}.png")[:3, :, 2 * 27].T.astype(int)  # through the middle of the swatches
        heights[name] = len(column)
        rows[name] = {
            part: np.flatnonzero((column == color).all(axis=1))
            for part, color in (("land", (255, 0, 0)), ("sea", (0, 0, 255)), ("mask", (0, 255, 0)))
        }
    assert rows["land"]["land"].size and not rows["land"]["sea"].size and not rows["sea"]["land"].size
    for name in "both", "all":
        assert rows[name]["sea"].size == rows[name]["land"].size == rows["sea"]["sea"].size
        assert rows[name]["sea"].min() - rows[name]["land"].max() > 2 * 20  # room for the heading
    assert rows["all"]["mask"].min() > rows["all"]["sea"].max() and rows["all"]["mask"].max() < heights["all"] - 20
    assert heights["land"] < heights["both"] < heights["all"]
