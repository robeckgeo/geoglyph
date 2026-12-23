import numpy as np
import pytest
from osgeo import gdal, gdal_array

from geoglyph.errors import GeoglyphError
from geoglyph.shrink import RESAMPLING, Shrinker

GDAL_NAMES = {name: getattr(gdal, f"GRIORA_{name.title()}") for name in RESAMPLING if name != "nearest"}


def in_strips(shrinker, array, how, posts):
    blocks = shrinker.blocks(posts)
    assert [b.out_start for b in blocks[1:]] == [b.out_stop for b in blocks[:-1]]
    assert blocks[0].out_start == 0 and blocks[-1].out_stop == shrinker.out_height
    return np.vstack([getattr(shrinker, how)(array[b.start : b.stop], b) for b in blocks])


@pytest.mark.parametrize("resampling", GDAL_NAMES)
@pytest.mark.parametrize(
    "shape, out", [((3600, 50), (800, 11)), ((9001, 30), (800, 3)), ((700, 90), (699, 90)), ((97, 61), (13, 7))]
)
def test_strips_add_up_to_the_whole_as_gdal_shrinks_it(shape, out, resampling):
    """Also where a strip ends on half a source row, which GDAL once refused to read."""
    rng = np.random.default_rng(5)
    array = rng.normal(500, 90, shape).astype(np.float32)
    whole = gdal_array.OpenArray(array)
    options = {"buf_xsize": out[1], "buf_ysize": out[0], "resample_alg": GDAL_NAMES[resampling]}
    expected = whole.GetRasterBand(1).ReadAsArray(**options)
    shrinker = Shrinker(shape, out, resampling)
    for posts in (shape[1] * 40, shape[1] * 333):
        assert np.abs(in_strips(shrinker, array, "mean", posts) - expected).max() < 1e-3


def test_nearest_takes_the_post_at_the_center():
    array = np.arange(100 * 60).reshape(100, 60)
    shrinker = Shrinker((100, 60), (10, 6))
    assert np.array_equal(in_strips(shrinker, array, "nearest", 60 * 16), array[5::10, 5::10])
    shrinker = Shrinker((100, 60), (10, 6), "nearest")  # where nothing is averaged, a mean is that post too
    assert np.array_equal(in_strips(shrinker, array, "mean", 60 * 16), array[5::10, 5::10])
    with pytest.raises(GeoglyphError, match='no resampling "nice". There are: bilinear, nearest'):
        Shrinker((100, 60), (10, 6), "nice")


def test_equal_sizes_pass_through_untouched():
    array = np.random.default_rng(1).normal(size=(300, 20)).astype(np.float32)
    shrinker = Shrinker(array.shape, array.shape)
    assert shrinker.identity
    assert np.array_equal(in_strips(shrinker, array, "mean", 20 * 64), array)
    assert np.array_equal(in_strips(shrinker, array, "nearest", 20 * 64), array)


def test_shares_stay_shares():
    posts = np.random.default_rng(2).random((500, 400)) > 0.4
    share = in_strips(Shrinker(posts.shape, (50, 40)), posts, "mean", 400 * 64)
    assert 0 <= share.min() and share.max() <= 1 + 1e-6
    assert share.mean() == pytest.approx(posts.mean(), abs=0.01)
