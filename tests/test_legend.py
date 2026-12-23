import pytest

from geoglyph.legend import Entry, number, round_numbers, span


@pytest.mark.parametrize(
    "low, high, inner",
    [(0, 1384, [500, 1000]), (-4.5, 1956, [500, 1000, 1500]), (0, 1, [0.2, 0.4, 0.6, 0.8]), (212, 219, [214, 216])],
)
def test_round_numbers_between_the_ends(low, high, inner):
    marks = round_numbers(low, high)
    assert marks == pytest.approx([low, *inner, high])


@pytest.mark.parametrize(
    "value, among, text",
    [
        (1384.2, None, "1,384"), (0.25, None, "0.25"), (12.34, None, "12.3"), (-3, None, "-3"),
        (0.5, [0, 0.5, 1], "0.50"), (500, [0, 500, 1000], "500"), (-0.0, None, "0"), (-0.001, None, "0.00"),
    ],
)  # fmt: skip
def test_numbers_for_people(value, among, text):
    assert number(value, among) == text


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
