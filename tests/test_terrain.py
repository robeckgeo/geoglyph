import numpy as np
import pytest
from osgeo import gdal, gdal_array, osr

from geoglyph.grid import Grid, meters_per_radian
from geoglyph.pipeline import facing, ground_gradient
from geoglyph.terrain import aspect_degrees, gradients, hillshade, igor_shade, slope_degrees


def geographic(width, height, west, north, pixel):
    system = osr.SpatialReference()
    system.ImportFromEPSG(4326)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return Grid(width, height, (west, pixel, 0, north, 0, -pixel), system)


@pytest.mark.parametrize("lat", [0, 48, 69, -48])
@pytest.mark.parametrize("steep, toward", [(3, 0), (20, 45), (35, 160), (10, 270), (50, 337)])
def test_planes_on_geographic_grids(lat, steep, toward):
    """A plane that falls toward a known direction at a known angle, on 1 arc-second posts."""
    grid = geographic(31, 31, 10, lat, 1 / 3600)
    rows, cols = np.mgrid[0:31, 0:31]
    per_lat, per_lon = meters_per_radian(np.radians(lat - (rows + 0.5) / 3600))
    east = np.radians(cols / 3600) * per_lon
    north = -np.radians(rows / 3600) * per_lat
    fall = np.tan(np.radians(steep))
    angle = np.radians(toward)
    z = 1000 - fall * (east * np.sin(angle) + north * np.cos(angle))
    east, north = ground_gradient(z.astype(np.float32), None, grid, 0, 31)
    assert np.abs(slope_degrees(east, north) - steep).max() < 0.05
    turned = (aspect_degrees(east, north) - toward + 180) % 360 - 180
    assert np.abs(turned).max() < 0.05


@pytest.fixture(scope="module")
def projected():
    """Real-looking terrain on a grid of 30 m, what gdaldem makes of it, and the gradient found here."""
    rng = np.random.default_rng(7)
    rows, cols = np.mgrid[0:300, 0:260].astype(float)
    z = 800 + sum(
        a * np.sin((cols * np.cos(t) + rows * np.sin(t)) / w + p)
        for a, w, t, p in zip(rng.uniform(5, 160, 14), rng.uniform(3, 40, 14), *rng.uniform(0, 6.28, (2, 14)))
    )
    z = z.astype(np.float32)
    dataset = gdal_array.OpenArray(z)
    dataset.SetGeoTransform((500000, 30, 0, 5400000, 0, -30))
    system = osr.SpatialReference()
    system.ImportFromEPSG(32610)
    dataset.SetSpatialRef(system)

    def dem(kind, **options):
        out = gdal.DEMProcessing("", dataset, kind, format="MEM", **options)
        return out.ReadAsArray().astype(np.float32)[1:-1, 1:-1]

    d_col, d_row = gradients(z)
    return dem, d_col[1:-1, 1:-1] / 30, -d_row[1:-1, 1:-1] / 30


def test_slope_matches_gdaldem(projected):
    dem, east, north = projected
    assert np.abs(slope_degrees(east, north) - dem("slope")).max() < 0.01


def test_aspect_matches_gdaldem(projected):
    dem, east, north = projected
    steep = slope_degrees(east, north) > 0.1
    turned = (aspect_degrees(east, north) - dem("aspect") + 180) % 360 - 180
    assert np.abs(turned[steep]).max() < 0.15


@pytest.mark.parametrize("light", [{}, {"azimuth": 90, "altitude": 30}, {"zFactor": 2.5}])
def test_hillshade_matches_gdaldem(projected, light):
    dem, east, north = projected
    names = {"zFactor": "z_factor"}
    ours = hillshade(east, north, **{names.get(k, k): v for k, v in light.items()})
    assert np.abs(ours - dem("hillshade", **light)).max() <= 1


def test_igor_matches_gdaldem(projected):
    dem, east, north = projected
    assert np.abs(igor_shade(east, north) - dem("hillshade", igor=True)).max() <= 1


def test_edges_carry_the_slope_on():
    z = np.add.outer(np.arange(6) * 2.0, np.arange(8) * 3.0).astype(np.float32)
    d_col, d_row = gradients(z)
    assert np.allclose(d_col, 3) and np.allclose(d_row, 2)


@pytest.mark.parametrize("shape", [(1, 1), (1, 9), (9, 1), (2, 2)])
def test_tiny_rasters_have_a_gradient(shape):
    d_col, d_row = gradients(np.ones(shape, np.float32))
    assert d_col.shape == d_row.shape == shape
    assert not d_col.any() and not d_row.any()


def test_a_void_does_not_reach_into_good_data():
    z = np.add.outer(np.arange(20) * 2.0, np.arange(20) * 3.0).astype(np.float32)
    valid = np.ones(z.shape, bool)
    valid[8:11, 8:11] = False
    spoiled = np.where(valid, z, -32767).astype(np.float32)
    d_col, d_row = gradients(spoiled, valid)
    away = valid.copy()
    away[7:12, 7:12] = False
    assert np.allclose(d_col[away], 3) and np.allclose(d_row[away], 2)
    # Beside the void a post stands in for its missing neighbors, so its slope comes out flatter, never steeper.
    beside = valid & ~away
    steepness = np.hypot(d_col, d_row)[beside]
    assert steepness.max() <= np.hypot(3, 2) + 1e-4
    assert steepness.min() > 0.4 * np.hypot(3, 2)


def test_strips_give_the_same_gradient_as_the_whole(hills):
    z = hills(90, 40)
    valid = np.random.default_rng(3).random(z.shape) > 0.02
    whole = gradients(z, valid)
    part = gradients(z[29:61], valid[29:61])
    for a, b in zip(whole, part):
        assert np.array_equal(a[30:60][valid[30:60]], b[1:-1][valid[30:60]])


def test_level_ground_faces_no_direction():
    flat = np.zeros((3, 3), np.float32)
    assert (facing(flat, flat) == -1).all()
    assert (facing(flat + 1e-5, flat) == -1).all()  # what rounding leaves on a lake
    assert facing(flat - 0.1, flat)[0, 0] == pytest.approx(90)  # falls toward the east
