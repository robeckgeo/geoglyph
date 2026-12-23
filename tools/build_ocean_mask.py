#!/usr/bin/env python3
"""Build the ocean mask that ships with Geoglyph (src/geoglyph/data/world_oceans.gpkg).

The mask tells sea from dry land for posts at or below 0 m. It only has to be right to about a
kilometer, because the elevation model itself draws the shoreline, so the coastline is simplified
until the file is small enough to travel inside the package.

Source: Natural Earth 1:10m "Ocean" (public domain, https://www.naturalearthdata.com). Its one
feature has two parts: the world ocean and the Caspian Sea. The Caspian is dropped, because its
surface lies near -28 m and is not sea level.

Usage:
    python tools/build_ocean_mask.py                          # downloads the source
    python tools/build_ocean_mask.py --source ne_10m_ocean.zip
"""

import argparse
import hashlib
import os
import sys
import tempfile
import urllib.request

from osgeo import gdal, ogr, osr

SOURCE_URL = "https://naciscdn.org/naturalearth/10m/physical/ne_10m_ocean.zip"
# The release the shipped file was built from. A newer release is fine, but should be a decision.
SOURCE_SHA256 = "db626fcd5d50b096b156c78a2cc95011b39f32a61b4e47d147e3f7a77b8b2719"
SOURCE_LAYER = "ne_10m_ocean"

LAYER = "oceans"
TOLERANCE_DEG = 0.01  # about 1.1 km north to south
MIN_ISLAND_DEG2 = 0.0004  # islands under about 5 km2 are left out: their posts stand above 0 m anyway
CELL_DEG = 10  # the ocean is cut into cells so that a tile reads only its own part
CASPIAN = (50.5, 42.0)  # a point in the middle Caspian Sea

DEFAULT_OUT = os.path.join(os.path.dirname(__file__), "..", "src", "geoglyph", "data", "world_oceans.gpkg")


def point(x, y):
    geom = ogr.Geometry(ogr.wkbPoint)
    geom.AddPoint_2D(x, y)
    return geom


def box(west, south, east, north):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((west, south), (east, south), (east, north), (west, north), (west, south)):
        ring.AddPoint_2D(x, y)
    geom = ogr.Geometry(ogr.wkbPolygon)
    geom.AddGeometry(ring)
    return geom


def polygons(geom):
    """The polygons of any polygonal geometry, as clones."""
    kind = ogr.GT_Flatten(geom.GetGeometryType())
    if kind == ogr.wkbPolygon:
        return [geom.Clone()]
    if kind in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
        return [p for i in range(geom.GetGeometryCount()) for p in polygons(geom.GetGeometryRef(i))]
    return []


def vertex_count(geom):
    n = geom.GetGeometryCount()
    return geom.GetPointCount() if n == 0 else sum(vertex_count(geom.GetGeometryRef(i)) for i in range(n))


def drop_small_islands(poly, min_area):
    out = ogr.Geometry(ogr.wkbPolygon)
    out.AddGeometry(poly.GetGeometryRef(0))
    for i in range(1, poly.GetGeometryCount()):
        ring = poly.GetGeometryRef(i)
        if ring.GetArea() >= min_area:
            out.AddGeometry(ring)
    return out


def fetch(source, allow_other):
    """The source zip's local path, its checksum verified."""
    if source is None:
        source = os.path.join(tempfile.mkdtemp(prefix="ocean_mask_"), "ne_10m_ocean.zip")
        print(f"downloading {SOURCE_URL}")
        urllib.request.urlretrieve(SOURCE_URL, source)  # noqa: S310 -- a fixed https address
    with open(source, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    if digest != SOURCE_SHA256 and not allow_other:
        sys.exit(
            f"{source} is not the recorded Natural Earth release (sha256 {digest}); --allow-other-release takes it"
        )
    return source


def source_version(zip_path):
    fh = gdal.VSIFOpenL(f"/vsizip/{zip_path}/{SOURCE_LAYER}.VERSION.txt", "rb")
    if fh is None:
        return "unknown"
    text = bytes(gdal.VSIFReadL(1, 100, fh)).decode("ascii", "replace").strip()
    gdal.VSIFCloseL(fh)
    return text


def build(source, out_path, tolerance, min_island):
    ds = ogr.Open(f"/vsizip/{source}/{SOURCE_LAYER}.shp")
    ocean = []
    dropped = 0
    for feature in ds.GetLayer(0):
        for poly in polygons(feature.GetGeometryRef()):
            if poly.Contains(point(*CASPIAN)):
                dropped += 1
                continue
            ocean.append(poly)
    if dropped != 1:
        sys.exit(f"expected exactly one Caspian Sea polygon, found {dropped}")

    simple = []
    for poly in ocean:
        # Islands go before the simplification (fewer rings to keep apart) and again after it.
        part = drop_small_islands(poly, min_island).SimplifyPreserveTopology(tolerance)
        simple += [drop_small_islands(p, min_island) for p in polygons(part.MakeValid())]

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    if os.path.exists(out_path):
        os.remove(out_path)
    out = gdal.GetDriverByName("GPKG").Create(out_path, 0, 0, 0, gdal.GDT_Unknown)
    layer = out.CreateLayer(
        LAYER,
        srs,
        ogr.wkbMultiPolygon,
        options=[
            "DESCRIPTION=World oceans at sea level, without the Caspian Sea. Simplified from Natural Earth 1:10m "
            "(public domain) for telling sea from land below 0 m; not a shoreline to map from.",
        ],
    )
    version = source_version(source)
    layer.SetMetadata(
        {
            "SOURCE": f"Natural Earth 1:10m Ocean, version {version} (public domain)",
            "SOURCE_URL": SOURCE_URL,
            "TOLERANCE_DEGREES": str(tolerance),
            "SMALLEST_ISLAND_SQUARE_DEGREES": str(min_island),
        }
    )
    out.StartTransaction()
    vertices = 0
    for west in range(-180, 180, CELL_DEG):
        for south in range(-90, 90, CELL_DEG):
            cell = box(west, south, west + CELL_DEG, south + CELL_DEG)
            multi = ogr.Geometry(ogr.wkbMultiPolygon)
            for poly in simple:
                if poly.Intersects(cell):
                    for piece in polygons(poly.Intersection(cell)):
                        multi.AddGeometry(piece)
            if multi.GetGeometryCount() == 0:
                continue
            # A ten-thousandth of a degree is about 11 m: far finer than the mask, and it compresses well.
            multi = multi.SetPrecision(1e-4)
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.ForceToMultiPolygon(multi))
            layer.CreateFeature(feature)
            vertices += vertex_count(multi)
    out.CommitTransaction()
    count = layer.GetFeatureCount()
    out.ExecuteSQL("VACUUM")
    layer = out = None
    print(
        f"{out_path}: {os.path.getsize(out_path) / 1e6:.2f} MB, {count} cells, {vertices} vertices "
        f"(Natural Earth {version}, tolerance {tolerance} deg)"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build Geoglyph's ocean mask from Natural Earth")
    parser.add_argument("--source", help="ne_10m_ocean.zip on disk (default: download it)")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output GeoPackage")
    parser.add_argument("--tolerance", type=float, default=TOLERANCE_DEG, help="Simplification in degrees")
    parser.add_argument("--min-island", type=float, default=MIN_ISLAND_DEG2, help="Smallest island in square degrees")
    parser.add_argument("--allow-other-release", action="store_true", help="Accept a source with another checksum")
    args = parser.parse_args(argv)
    gdal.UseExceptions()
    build(fetch(args.source, args.allow_other_release), args.out, args.tolerance, args.min_island)
    return 0


if __name__ == "__main__":
    sys.exit(main())
