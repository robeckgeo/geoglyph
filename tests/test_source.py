import numpy as np
import pytest
from osgeo import gdal, osr

from geoglyph.env import gdal_env
from geoglyph.errors import GeoglyphError
from geoglyph.source import Source


@pytest.fixture(autouse=True)
def _exceptions():
    with gdal_env():
        yield


def whole(source):
    raw, valid = source.read(0, source.grid.height)
    return source.physical(raw, valid), valid


@pytest.mark.parametrize("kind", ["uint8", "int8", "uint16", "int16", "uint32", "int32", "float32", "float64"])
def test_number_types(make_raster, kind):
    array = np.arange(12).reshape(3, 4).astype(kind)
    source = Source(make_raster(array))
    values, valid = whole(source)
    assert valid is None
    assert np.array_equal(values, array) and values.dtype == np.float32
    assert source.dtype == np.dtype(kind)


def test_declared_voids_nan_and_huge_values(make_raster):
    array = np.array([[1, -32767, np.nan], [2, 3.4e38, -3.4e38], [np.inf, 4, 5]], np.float32)
    values, valid = whole(Source(make_raster(array, nodata=-32767)))
    assert np.array_equal(valid, [[1, 0, 0], [1, 0, 0], [0, 1, 1]])
    assert np.array_equal(values[~valid], np.zeros(5))


def test_undeclared_voids_are_found_and_reported(make_raster, caplog):
    path = make_raster(np.array([[5, -32767], [-9999, 7]], np.int16))
    _, valid = whole(Source(path))
    assert np.array_equal(valid, [[True, False], [False, True]])
    assert "declares no nodata" in caplog.text
    # A declared value is taken at its word, and so is one given by the caller.
    _, valid = whole(Source(path, nodata=5))
    assert np.array_equal(valid, [[False, True], [True, True]])


def test_nodata_that_the_type_cannot_hold_is_ignored(make_raster):
    path = make_raster(np.array([[0, 255]], np.uint8))
    assert whole(Source(path, nodata=-9999))[1] is None
    assert whole(Source(path, nodata=0.5))[1] is None


def test_mask_band_and_alpha_band(make_raster):
    array = np.array([[1, 2], [3, 4]], np.uint8)
    masked = Source(make_raster(array, "masked.tif", mask=array != 2))
    assert np.array_equal(whole(masked)[1], array != 2)


@pytest.mark.parametrize("kind", ["uint8", "int16", "uint16", "int32", "float32", "float64"])
def test_an_alpha_band_of_any_type_is_the_mask(make_raster, kind):
    array = np.array([[1, 2], [3, 4]], kind)
    source = Source(make_raster(array, alpha=np.where(array == 3, 0, 255).astype(kind)))
    assert np.array_equal(whole(source)[1], array != 3)


def test_scale_offset_and_unit(make_raster):
    source = Source(make_raster(np.array([[100, 200]], np.int16), scale=0.1, offset=-5, unit="ft"))
    assert np.allclose(whole(source)[0], [[5, 15]])
    assert source.meters == pytest.approx(0.3048)
    assert Source(source.path, unit="m").meters == 1
    assert Source(source.path, unit="US survey foot").meters == pytest.approx(1200 / 3937)


def test_vertical_part_of_the_coordinate_system(make_raster):
    path = make_raster(np.ones((3, 3), np.float32), srs="EPSG:4326+3855")
    source = Source(path)
    assert "EGM2008" in source.heights
    assert (source.unit, source.meters) == ("m", 1)
    assert not source.grid.srs.IsCompound()
    feet = Source(make_raster(np.ones((3, 3), np.float32), "feet.tif", srs="EPSG:4269+6360"))
    assert (feet.unit, feet.meters) == ("ftUS", pytest.approx(1200 / 3937))


def test_bands(make_raster):
    path = make_raster(np.stack([np.full((3, 3), i, np.uint8) for i in (1, 2, 3)]))
    with pytest.raises(GeoglyphError, match="3 bands. Choose one"):
        Source(path)
    assert (whole(Source(path, band=2))[0] == 2).all()
    with pytest.raises(GeoglyphError, match="no band 4"):
        Source(path, band=4)


def test_missing_position(tmp_path, make_raster):
    path = tmp_path / "nowhere.tif"
    gdal.GetDriverByName("GTiff").Create(str(path), 4, 4).FlushCache()
    with pytest.raises(GeoglyphError, match="no coordinate system"):
        Source(path)
    with pytest.raises(GeoglyphError, match="not georeferenced"):
        Source(path, srs="EPSG:4326")
    with pytest.raises(GeoglyphError, match="not a coordinate system"):
        Source(path, srs="EPSG:nonsense")
    with pytest.raises(GeoglyphError, match="Cannot open"):
        Source(tmp_path / "missing.tif")
    local = 'LOCAL_CS["site grid",UNIT["metre",1]]'
    with pytest.raises(GeoglyphError, match="local coordinate system"):
        Source(make_raster(np.ones((3, 3), np.uint8), srs=local))


def test_a_given_coordinate_system_wins(make_raster):
    path = make_raster(np.ones((3, 3), np.uint8), srs=None, transform=(500000, 30, 0, 5000000, 0, -30))
    source = Source(path, srs="EPSG:32610")
    assert source.grid.srs.GetAuthorityCode(None) == "32610"


def test_south_up_rasters_are_turned(make_raster):
    array = np.arange(12, dtype=np.uint8).reshape(3, 4)
    source = Source(make_raster(array[::-1], transform=(10, 0.1, 0, 49.7, 0, 0.1)))
    values, valid = whole(source)
    assert valid is None or valid.all()
    assert np.array_equal(values, array)
    assert source.grid.transform == pytest.approx((10, 0.1, 0, 50, 0, -0.1))


def test_rotated_rasters_are_turned_without_new_codes(make_raster):
    codes = np.random.default_rng(1).choice([3, 90, 200], (60, 60)).astype(np.uint8)
    angle = np.radians(30)
    turn = (500000, 10 * np.cos(angle), 10 * np.sin(angle), 5000000, 10 * np.sin(angle), -10 * np.cos(angle))
    source = Source(make_raster(codes, srs="EPSG:32610", transform=turn, colors={3: (255, 0, 0), 90: (0, 255, 0)}))
    values, valid = whole(source)
    assert source.grid.transform[2] == source.grid.transform[4] == 0
    assert set(np.unique(values[valid])) == {3, 90, 200}
    assert 0.3 < valid.mean() < 0.8  # the corners around the turned square are empty
    assert source.color_table({3: 1, 90: 1}) == {3: ("Value 3", (255, 0, 0, 255)), 90: ("Value 90", (0, 255, 0, 255))}


@pytest.mark.parametrize("kind", ["uint8", "int16", "uint16", "int32", "float32", "float64"])
def test_the_corners_of_a_turned_raster_are_empty(make_raster, kind):
    path = make_raster(np.full((40, 40), 100, kind), transform=(10, 0.01, 0.002, 50, 0.002, -0.01))
    values, valid = whole(Source(path))
    assert 0.6 < valid.mean() < 0.8
    assert (values[valid] == 100).all() and (values[~valid] == 0).all()


@pytest.mark.parametrize("declared, given", [(-5555, None), (None, -5555), (-1, -5555)])
def test_voids_do_not_mix_with_data_while_turning(make_raster, declared, given):
    z = np.full((40, 40), 100, np.float32)
    z[10:20, 10:20] = -5555
    path = make_raster(z, transform=(10, 0.01, 0.002, 50, 0.002, -0.01), nodata=declared)
    values, valid = whole(Source(path, nodata=given))
    assert np.allclose(values[valid], 100) and 0.5 < valid.mean() < 0.75


def test_a_turned_raster_keeps_its_unit_and_scale(make_raster):
    turn = (10, 0.01, 0.002, 50, 0.002, -0.01)
    source = Source(make_raster(np.full((40, 40), 1000, np.int16), transform=turn, scale=0.1, offset=5, unit="metre"))
    values, valid = whole(source)
    assert source.unit == "m" and np.allclose(values[valid], 105)


def test_control_points_place_a_raster(tmp_path):
    path = tmp_path / "tied.tif"
    dataset = gdal.GetDriverByName("GTiff").Create(str(path), 50, 40)
    dataset.WriteArray(np.full((40, 50), 7, np.uint8))
    system = osr.SpatialReference()
    system.ImportFromEPSG(4326)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    corners = [(0, 0), (50, 0), (0, 40), (50, 40)]
    dataset.SetGCPs([gdal.GCP(10 + c * 0.01, 50 - r * 0.01, 0, c, r) for c, r in corners], system)
    dataset = None
    source = Source(path)
    assert source.grid.bounds() == pytest.approx((10, 49.6, 10.5, 50), abs=0.02)
    values, valid = whole(source)
    assert (values[valid if valid is not None else ...] == 7).all()


def test_names_are_safe_in_file_names(make_raster):
    path = make_raster(np.ones((3, 3), np.uint8), "My DEM (v2).tif")
    assert Source(path).name == "My DEM (v2)"
    with gdal.config_options({"GDAL_VRT_ENABLE_PYTHON": "NO"}):
        assert Source(f"GTIFF_DIR:1:{path}").name.strip()


def test_colors_from_the_raster_itself(make_raster):
    path = make_raster(np.array([[1, 2], [2, 0]], np.uint8), colors={1: (255, 0, 0), 2: (0, 0, 255)})
    found = Source(path).color_table({1: 1, 2: 2})
    assert found == {1: ("Value 1", (255, 0, 0, 255)), 2: ("Value 2", (0, 0, 255, 255))}

    table = gdal.RasterAttributeTable()
    for name, kind, usage in (
        ("code", gdal.GFT_Integer, gdal.GFU_MinMax), ("label", gdal.GFT_String, gdal.GFU_Name),
        ("r", gdal.GFT_Integer, gdal.GFU_Red), ("g", gdal.GFT_Integer, gdal.GFU_Green),
        ("b", gdal.GFT_Integer, gdal.GFU_Blue),
    ):  # fmt: skip
        table.CreateColumn(name, kind, usage)
    table.SetRowCount(1)
    for column, value in enumerate((1, "Forest", 10, 120, 30)):
        (table.SetValueAsString if isinstance(value, str) else table.SetValueAsInt)(0, column, value)
    dataset = gdal.Open(str(path), gdal.GA_Update)
    dataset.GetRasterBand(1).SetDefaultRAT(table)
    dataset = None
    found = Source(path).color_table({1: 1, 2: 2})
    assert found[1] == ("Forest", (10, 120, 30))  # the attribute table comes first
    assert found[2] == ("Value 2", (0, 0, 255, 255))
