import math

import numpy as np
import pytest
from osgeo import ogr, osr

from geoglyph.env import gdal_env
from geoglyph.errors import GeoglyphError
from geoglyph.grid import Grid, meters_per_radian


def grid(width, height, transform, srs):
    system = osr.SpatialReference()
    system.SetFromUserInput(srs)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return Grid(width, height, transform, system)


def geocell(lat, lon=-123.0, posts=3601):
    """A 1 x 1 degree tile with posts on the whole degrees, so its edges lie half a post outside."""
    step = 1 / (posts - 1)
    return grid(posts, posts, (lon - step / 2, step, 0, lat + 1 + step / 2, 0, -step), "EPSG:4326")


def geodesic(*points):
    """Meters along the shortest line over the ellipsoid through (lon, lat) points, by PROJ."""
    line = ogr.Geometry(ogr.wkbLineString)
    for lon, lat in points:
        line.AddPoint_2D(lon, lat)
    system = osr.SpatialReference()
    system.ImportFromEPSG(4326)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    line.AssignSpatialReference(system)
    return line.GeodesicLength()


@pytest.mark.parametrize("lat", [0, 30, 45, 69, 85, -48])
def test_length_of_a_degree(lat):
    north, east = (math.radians(0.01) * v for v in meters_per_radian(math.radians(lat)))
    assert north == pytest.approx(geodesic((7, lat - 0.005), (7, lat + 0.005)), rel=1e-6)
    assert east == pytest.approx(geodesic((7 - 0.005, lat), (7 + 0.005, lat)), rel=1e-6)


@pytest.mark.parametrize("lat", [0, 48, 69, 84])
def test_preview_is_square_on_the_ground(lat):
    source = geocell(lat)
    preview = source.fitted(800)
    assert max(preview.width, preview.height) == 800
    x, dx, _, y, _, dy = preview.transform
    lon, middle = x + dx * preview.width / 2, y + dy * preview.height / 2
    across = geodesic((lon - dx / 2, middle), (lon + dx / 2, middle))
    down = geodesic((lon, middle - dy / 2), (lon, middle + dy / 2))
    assert across == pytest.approx(down, rel=0.5 / min(preview.width, preview.height) + 1e-4)  # half a pixel
    assert preview.spacing == pytest.approx((across, down), rel=1e-5)
    # Same extent, so nothing is cut off and nothing is empty.
    assert preview.bounds() == pytest.approx(source.bounds(), abs=1e-9)


def test_preview_is_never_finer_than_its_source():
    small = grid(100, 100, (500000, 10, 0, 5000000, 0, -10), "EPSG:32610").fitted(800)
    assert (small.width, small.height) == (100, 100)
    # Square pixels leave out columns where they stand closer than the rows.
    tile = geocell(60).fitted(10000)
    assert tile.height == 3601
    assert tile.width == pytest.approx(
        3601 * geodesic((0, 60.5), (0.01, 60.5)) / geodesic((0, 60.495), (0, 60.505)), abs=1
    )


def test_kml_box_of_a_geographic_grid_is_its_edge():
    box = geocell(48).kml_box()
    half = 1 / 7200
    assert (box.north, box.south) == pytest.approx((49 + half, 48 - half), abs=1e-9)
    assert (box.east, box.west) == pytest.approx((-122 + half, -123 - half), abs=1e-9)
    assert box.rotation == 0
    assert box.miss < 0.01


def test_kml_box_brings_longitudes_past_180_back():
    box = geocell(48, lon=237.0).kml_box()
    assert box.west == pytest.approx(-123, abs=0.001)
    whole_world = grid(360, 180, (-180, 1, 0, 90, 0, -1), "EPSG:4326").kml_box()
    assert (whole_world.west, whole_world.east) == pytest.approx((-180, 180))
    assert (whole_world.south, whole_world.north) == pytest.approx((-90, 90))


def test_kml_box_of_a_utm_tile_turns_to_north():
    tile = grid(1000, 1000, (740000, 10, 0, 4550000, 0, -10), "EPSG:32610")
    box = tile.kml_box()
    assert box.rotation == pytest.approx(-1.92, abs=0.02)
    assert box.miss < 10  # a tenth of a preview pixel or so
    assert box.miss_unrotated > 200  # what a reader sees that ignores the rotation


def test_kml_box_across_the_date_line():
    tile = grid(1000, 1000, (300000, 100, 0, 7300000, 0, -100), "EPSG:32660")
    tile = tile if tile.bounds()[2] > 180 else grid(4000, 1000, (300000, 100, 0, 7300000, 0, -100), "EPSG:32660")
    box = tile.kml_box()
    assert box.east > 180 > box.west
    assert box.east - box.west < 12


@pytest.mark.parametrize(
    "srs, transform, expected",
    [
        ("EPSG:32610", (500000, 30, 0, 5400000, 0, -30), (30 / 0.9996, 30 / 0.9996)),
        ("EPSG:3857", (-13600000, 30, 0, 8399737, 0, -30), (15.05, 15.05)),  # at 60 degrees north
    ],
)
def test_spacing_of_a_projected_grid_is_measured_on_the_ground(srs, transform, expected):
    assert grid(200, 200, transform, srs).spacing == pytest.approx(expected, rel=0.004)


def test_up_points_away_from_north_beside_the_central_meridian():
    east_of_center = grid(100, 100, (740000, 10, 0, 4550000, 0, -10), "EPSG:32610")
    assert east_of_center.frame.up == pytest.approx(1.9, abs=0.1)
    assert geocell(48).frame.up == 0


def test_directions_around_a_pole_come_from_the_top_of_the_picture():
    with gdal_env():
        pole = grid(200, 200, (-1e6, 1e4, 0, 1e6, 0, -1e4), "EPSG:3413")
        east_col, east_row, north_col, north_row = pole.frame.inverse(0, 200)
    assert pole.frame.up == 0
    assert np.all(np.abs(np.asarray(east_col) * 1e4 - 1) < 0.05)
    assert np.all(np.abs(np.asarray(north_row) * -1e4 - 1) < 0.05)
    assert np.all(np.abs(np.asarray(east_row)) < 1e-9) and np.all(np.abs(np.asarray(north_col)) < 1e-9)


def test_no_kml_box_around_a_pole():
    with gdal_env(), pytest.raises(GeoglyphError, match="No KML"):
        grid(200, 200, (-1e6, 1e4, 0, 1e6, 0, -1e4), "EPSG:3413").kml_box()


def test_kml_box_of_a_polar_tile_away_from_the_pole():
    """A 50 km tile on Greenland, 45 degrees off north."""
    with gdal_env():
        box = grid(500, 500, (900000, 100, 0, -1200000, 0, -100), "EPSG:3413").kml_box()
    assert abs(box.rotation) > 20
    assert box.miss < 600 < box.miss_unrotated


def test_corners_outside_the_world_do_no_harm():
    """A whole-world map in an oval projection."""
    with gdal_env():
        world = grid(360, 180, (-18040096, 100222.8, 0, 9020048, 0, -100222.8), "ESRI:54009")
        lon, lat = world.lonlat([0, 180], [0, 90])
        assert np.isnan(lon[0]) and np.isnan(lat[0])
        assert (lon[1], lat[1]) == pytest.approx((0, 0), abs=1e-3)
        assert all(np.isfinite(part).all() for part in world.frame.inverse(0, 180))
        assert world.bounds() == pytest.approx((-180, -90, 180, 90), abs=1.5)
        with pytest.raises(GeoglyphError, match="No KML"):
            world.kml_box()


def test_a_grid_outside_its_coordinate_system_is_refused():
    with gdal_env(), pytest.raises(GeoglyphError, match="outside"):
        grid(10, 10, (9e8, 10, 0, 9e8, 0, -10), "EPSG:32610").fitted(800)
