import numpy as np
import pytest
from osgeo import gdal, gdal_array

from geoglyph.errors import GeoglyphError
from geoglyph.shrink import RESAMPLING, Shrinker

SMOOTH = [name for name in RESAMPLING if name not in ("nearest", "mode")]
GDAL_NAMES = {name: getattr(gdal, f"GRIORA_{name.title()}") for name in SMOOTH} | {"mode": gdal.GRIORA_Bilinear}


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


@pytest.mark.parametrize("shape, out", [((300, 210), (60, 42)), ((900, 63), (300, 9)), ((331, 97), (47, 29))])
def test_mode_takes_the_most_frequent_number_in_a_pixel(shape, out):
    """Of two that are equally frequent, it takes the one at the center."""
    known = np.array([2, 7, 9, 200], np.uint8)
    codes = np.random.default_rng(3).choice(known, shape, p=[0.4, 0.3, 0.2, 0.1])
    shrinker = Shrinker(shape, out, "mode")
    assert shrinker.by_majority and not Shrinker(shape, shape, "mode").by_majority
    made, center = (in_strips(shrinker, codes, how, shape[1] * 64) for how in ("most", "nearest"))
    row, col = (np.floor((np.arange(n) + 0.5) * m / n).astype(int) for n, m in zip(shape, out))
    counts = np.zeros((4, *out), int)
    for i, code in enumerate(known):
        np.add.at(counts[i], (row[:, None], col[None, :]), codes == code)
    most = counts.max(axis=0)
    if shape[0] % out[0] == 0:  # otherwise GDAL also counts the posts that a pixel only touches
        clear = (counts == most).sum(axis=0) == 1
        whole = gdal_array.OpenArray(codes)
        options = {"buf_xsize": out[1], "buf_ysize": out[0], "resample_alg": gdal.GRIORA_Mode}
        expected = whole.GetRasterBand(1).ReadAsArray(**options)
        assert 0.5 < clear.mean() < 1 and np.array_equal(made[clear], expected[clear])

    def frequency(numbers):
        return np.take_along_axis(counts, np.searchsorted(known, numbers)[None], 0)[0]

    assert (frequency(made) == most).all()
    tied = frequency(center) == most
    assert np.array_equal(made[tied], center[tied]) and not np.array_equal(made, center)


def test_mode_counts_only_posts_with_data():
    codes = np.array([[1, 1, 1, 1, 2, 2], [1, 1, 1, 3, 3, 2]], np.uint8).repeat(4, axis=0).repeat(4, axis=1)
    valid = np.ones(codes.shape, bool)
    valid[:, :11] = False  # all but a narrow strip of the 1 in the left half
    shrinker = Shrinker(codes.shape, (1, 2), "mode")
    (block,) = shrinker.blocks(10**6)
    assert shrinker.most(codes, block).tolist() == [[1, 2]]
    codes[:, 11] = 5
    assert shrinker.most(codes, block).tolist() == [[1, 2]] and shrinker.most(codes, block, valid).tolist() == [[5, 2]]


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
