import numpy as np
import pytest
from osgeo import gdal, ogr, osr

from geoglyph.env import gdal_env
from geoglyph.errors import GeoglyphError
from geoglyph.grid import Grid
from geoglyph.water import WaterMask, find_sea


@pytest.fixture(autouse=True)
def _exceptions():
    with gdal_env():
        yield


def around(lon, lat, size=0.2, posts=20, srs="EPSG:4326"):
    system = osr.SpatialReference()
    system.SetFromUserInput(srs)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return Grid(posts, posts, (lon - size / 2, size / posts, 0, lat + size / 2, 0, -size / posts), system)


OCEANS = {
    "Atlantic": (-40, 30), "Pacific": (-140, 0), "Indian": (80, -20), "Arctic": (0, 85), "Southern": (0, -65),
    "Mediterranean": (18, 35), "Baltic": (20, 58), "Black Sea": (34, 43), "Red Sea": (38, 20),
    "Persian Gulf": (51.5, 27), "Hudson Bay": (-85, 60), "Gulf of Mexico": (-90, 25), "Bering Sea": (179.5, 56),
}  # fmt: skip
DRY = {
    "Caspian Sea": (51, 42), "Dead Sea": (35.5, 31.5), "Lake Superior": (-87.5, 47.7), "Lake Michigan": (-87, 43.5),
    "Aral Sea": (59, 45), "Lake Victoria": (33, -1), "Kansas": (-98, 38), "Death Valley": (-116.9, 36.2),
    "Tibet": (88, 33), "Lake Baikal": (108, 53.5),
}  # fmt: skip


@pytest.mark.parametrize("place", OCEANS)
def test_the_mask_holds_the_oceans(place):
    mask = WaterMask(around(*OCEANS[place]))
    assert mask.touches and mask.read(0, 20).all()


@pytest.mark.parametrize("place", DRY)
def test_the_mask_leaves_out_lakes_and_inland_seas(place):
    """The Caspian Sea too, whose shore lies 28 m below sea level."""
    assert not WaterMask(around(*DRY[place])).touches


def test_the_mask_leaves_nothing_in_memory():
    before = gdal.ReadDir("/vsimem/")
    WaterMask(around(-40, 30))
    assert gdal.ReadDir("/vsimem/") == before


def test_strips_of_the_mask_add_up():
    mask = WaterMask(around(-122.6, 48.4, 1.0, 200))
    whole = mask.read(0, 200)
    assert 0.2 < whole.mean() < 0.8
    assert np.array_equal(np.vstack([mask.read(0, 70), mask.read(70, 130), mask.read(130, 200)]), whole)


def test_the_mask_follows_a_projected_grid():
    system = osr.SpatialReference()
    system.ImportFromEPSG(32610)
    geographic, projected = around(-122.75, 48.3, 0.3, 60), Grid(100, 100, (510000, 300, 0, 5365000, 0, -300), system)
    lon, lat = projected.lonlat(*np.meshgrid(np.arange(100) + 0.5, np.arange(100) + 0.5))
    mask = WaterMask(projected).read(0, 100)
    x0, dx, _, y0, _, dy = geographic.transform
    cols, rows = ((lon - x0) / dx).astype(int), ((lat - y0) / dy).astype(int)
    inside = (cols >= 0) & (cols < 60) & (rows >= 0) & (rows < 60)
    same = WaterMask(geographic).read(0, 60)[rows[inside], cols[inside]] == mask[inside]
    assert inside.sum() > 2000 and same.mean() > 0.97


@pytest.mark.parametrize("lon", [180, -180, 179.95, 540 - 360])
def test_the_mask_works_across_the_date_line(lon):
    assert WaterMask(around(lon, 0)).read(0, 20).all()


def test_the_mask_works_where_longitudes_count_from_0_to_360():
    assert np.array_equal(
        WaterMask(around(237.4, 48.4, 1.0, 50)).read(0, 50), WaterMask(around(-122.6, 48.4, 1.0, 50)).read(0, 50)
    )


def test_a_whole_world_in_an_oval_has_its_polar_seas():
    system = osr.SpatialReference()
    system.SetFromUserInput("ESRI:54009")
    world = Grid(180, 90, (-18040096, 200445.5, 0, 9020048, 0, -200445.5), system)
    mask = WaterMask(world).read(0, 90)
    assert mask[2, 90]  # near the North Pole
    assert not mask[88, 90]  # near the South Pole
    assert 0.5 < mask.mean() < 0.62  # 71 % of the globe, which fills 79 % of the frame


def polygons(path, *boxes, epsg=4326, layer="water", kind=ogr.wkbPolygon):
    """Boxes in a layer of a GeoPackage, which can have others already."""
    dataset = ogr.Open(str(path), 1) if path.exists() else ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    system = osr.SpatialReference()
    system.ImportFromEPSG(epsg)
    layer = dataset.CreateLayer(layer, system, kind)
    for west, south, east, north in boxes:
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkt(
            f"POLYGON (({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"))  # fmt: skip
        layer.CreateFeature(feature)
    return path


def test_a_mask_of_your_own(tmp_path):
    grid = around(10, 50, 0.2, 20)
    mask = WaterMask(grid, polygons(tmp_path / "own.gpkg", (9.9, 49.9, 10, 50.1)))
    assert not mask.built_in
    assert np.array_equal(mask.read(0, 20), np.tile(np.arange(20) < 10, (20, 1)))
    assert not WaterMask(grid, polygons(tmp_path / "far.gpkg", (0, 0, 1, 1))).touches


@pytest.mark.parametrize("lon, share", [(-122.9, 1.0), (-122.6, 0.5), (-122.3, 0.0), (5, 0.0)])
def test_a_mask_of_your_own_in_another_projection(tmp_path, lon, share):
    """Everything west of longitude -122.6 is water, in a file that holds UTM coordinates."""
    system = around(0, 0, srs="EPSG:32610").srs
    dataset = ogr.GetDriverByName("GPKG").CreateDataSource(str(tmp_path / "utm.gpkg"))
    layer = dataset.CreateLayer("lake", system, ogr.wkbPolygon)
    shape = ogr.CreateGeometryFromWkt("POLYGON ((-123.5 47, -122.6 47, -122.6 50, -123.5 50, -123.5 47))")
    shape.AssignSpatialReference(around(0, 0).srs)
    shape.Segmentize(0.01)
    shape.TransformTo(system)
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(shape)
    layer.CreateFeature(feature)
    dataset = layer = feature = None
    mask = WaterMask(around(lon, 48.4), tmp_path / "utm.gpkg")
    assert mask.touches == (share > 0)
    assert mask.read(0, 20).mean() == pytest.approx(share, abs=0.01)


def test_a_mask_with_several_layers(tmp_path):
    grid, path = around(10, 50, 0.2, 20), tmp_path / "hydro.gpkg"
    polygons(path, layer="rivers", kind=ogr.wkbLineString)
    polygons(path, (9.9, 49.9, 10, 50.1), layer="lakes")
    assert WaterMask(grid, path).read(0, 20).mean() == 0.5  # lines are no areas, so the lakes are meant
    polygons(path, (9.9, 49.9, 10.1, 50.1), layer="swamps", kind=ogr.wkbMultiPolygon)
    with pytest.raises(GeoglyphError, match='several layers of polygons.*"lakes", "swamps"'):
        WaterMask(grid, path)
    assert WaterMask(grid, path, layer="lakes").read(0, 20).mean() == 0.5
    assert WaterMask(grid, path, layer="swamps").read(0, 20).all()
    for name in ("rivers", "ponds"):
        with pytest.raises(GeoglyphError, match=f'no layer of polygons named "{name}"'):
            WaterMask(grid, path, layer=name)
    with pytest.raises(GeoglyphError, match="are for a raster"):
        WaterMask(grid, path, layer="lakes", values=[1])
    only_lines = tmp_path / "lines.gpkg"
    polygons(only_lines, layer="rivers", kind=ogr.wkbLineString)
    with pytest.raises(GeoglyphError, match="holds no polygons"):
        WaterMask(grid, only_lines)


def raster(path, array, scale=None, offset=None, nodata=None):
    """A raster over the grid `around(10, 50)`."""
    kind = {"u": gdal.GDT_Byte, "i": gdal.GDT_Int16, "f": gdal.GDT_Float32}[array.dtype.kind]
    dataset = gdal.GetDriverByName("GTiff").Create(str(path), array.shape[1], array.shape[0], 1, kind)
    system = osr.SpatialReference()
    system.ImportFromEPSG(4326)
    dataset.SetSpatialRef(system)
    dataset.SetGeoTransform((9.9, 0.2 / array.shape[1], 0, 50.1, 0, -0.2 / array.shape[0]))
    band = dataset.GetRasterBand(1)
    if scale is not None:
        band.SetScale(scale)
        band.SetOffset(offset)
    if nodata is not None:
        band.SetNoDataValue(nodata)
    band.WriteArray(array)
    return path


@pytest.mark.parametrize(
    "options, codes",
    [
        ({}, {1, 2, 3, 80}), ({"values": [2]}, {2}), ({"values": [1, 80.0]}, {1, 80}), ({"values": [0]}, {0}),
        ({"value_range": (2, 3)}, {2, 3}), ({"value_range": (2.5, 2.9)}, set()),
        ({"values": [0], "value_range": (3, 200)}, {0, 3, 80}),
    ],
)  # fmt: skip
def test_the_values_of_a_raster_that_mean_water(tmp_path, options, codes):
    array = np.random.default_rng(5).choice([0, 1, 2, 3, 80], (20, 20)).astype(np.uint8)
    mask = WaterMask(around(10, 50, 0.2, 20), raster(tmp_path / "codes.tif", array), **options)
    assert np.array_equal(mask.read(0, 20), np.isin(array, list(codes)))


def test_heights_that_mean_water(tmp_path):
    """The elevation model can be its own mask, down to a level that a 32-bit number only comes close to."""
    grid = around(10, 50, 0.2, 20)
    z = np.random.default_rng(6).choice([-72.47, -72.4, 3.1, np.nan, 0], (20, 20)).astype(np.float32)
    path = raster(tmp_path / "dem.tif", z)
    level = WaterMask(grid, path, values=[-72.47]).read(0, 20)
    assert level.any() and np.array_equal(level, z == np.float32(-72.47))
    assert np.array_equal(WaterMask(grid, path, value_range=(-72.47, 3.1)).read(0, 20), z == z)
    assert np.array_equal(WaterMask(grid, path).read(0, 20), (z == z) & (z != 0))
    raw = np.arange(400, dtype=np.int16).reshape(20, 20)
    scaled = raster(tmp_path / "scaled.tif", raw, scale=0.1, offset=-10, nodata=250)
    found = WaterMask(grid, scaled, values=[-10, 15], value_range=(20.1, 20.3)).read(0, 20)
    assert np.flatnonzero(found.ravel()).tolist() == [0, 301, 302, 303]  # and 250, which would be 15, has no data
    with pytest.raises(GeoglyphError, match="from low to high"):
        WaterMask(grid, path, value_range=(3, 2))


def test_a_raster_as_mask(tmp_path):
    codes = np.zeros((40, 40), np.uint8)
    codes[:20] = 2
    path = raster(tmp_path / "water.tif", codes)
    mask = WaterMask(around(10, 50, 0.2, 20), path)
    assert np.array_equal(mask.read(0, 20), np.tile((np.arange(20) < 10)[:, None], (1, 20)))
    # Beyond the edge of the raster there is no water.
    assert not WaterMask(around(11, 50), path).read(0, 20).any()


def test_a_mask_that_cannot_be_used(tmp_path):
    with pytest.raises(GeoglyphError, match="Cannot open the water mask"):
        WaterMask(around(10, 50), tmp_path / "missing.gpkg")
    nowhere = tmp_path / "nowhere.tif"
    gdal.GetDriverByName("GTiff").Create(str(nowhere), 5, 5)
    with gdal.quiet_errors(), pytest.raises(GeoglyphError, match="Cannot lay the water mask"):
        WaterMask(around(10, 50), nowhere)


def test_sea_and_dry_land_below_zero():
    z = np.array([[-3, -3, 0, 2], [-3, 0.5, 0, 2]], np.float32)
    inside = np.array([[1, 0, 1, 1], [1, 1, 0, 1]], bool)
    sea = find_sea(z, None, inside, sea_level=0, flattened=False, whole=False)
    assert np.array_equal(sea, [[1, 0, 1, 0], [1, 0, 0, 0]])
    for level, expected in (1, [[1, 0, 1, 0], [1, 1, 0, 0]]), (2, [[1, 0, 1, 1], [1, 1, 0, 1]]), (-3.5, [[0] * 4] * 2):
        assert np.array_equal(find_sea(z, None, inside, level, flattened=False, whole=False), expected)
    valid = np.ones(z.shape, bool)
    valid[0, 0] = False
    assert not find_sea(z, valid, inside, sea_level=0, flattened=False, whole=False)[0, 0]


def test_level_water_at_zero_outside_the_mask():
    z = np.full((8, 8), 4.0, np.float32)
    z[2:5, 1:7] = 0  # an inlet too narrow for the mask
    z[7, 7] = 0  # a hillside that happens to pass through 0
    nothing = np.zeros(z.shape, bool)
    for level in (0, 2):
        sea = find_sea(z, None, nothing, sea_level=level, flattened=True, whole=False)
        assert sea[2:5, 1:7].all() and sea.sum() == 18
    assert not find_sea(z, None, nothing, sea_level=0, flattened=False, whole=False).any()
    assert not find_sea(z, None, nothing, sea_level=-1, flattened=True, whole=False).any()  # then 0 m is dry
    # In whole meters, a lone line of zeros is a contour, not water.
    z[:] = 4
    z[3] = 0
    assert find_sea(z, None, nothing, sea_level=0, flattened=True, whole=False).any()
    assert not find_sea(z, None, nothing, sea_level=0, flattened=True, whole=True).any()
