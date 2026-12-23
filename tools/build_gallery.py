#!/usr/bin/env python3
"""Redraw the pictures in the README from public elevation data of the U.S. Geological Survey and of NOAA.

Two pictures show land cover: ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021)
processed by ESA WorldCover consortium, CC BY 4.0.

Usage:
    python tools/build_gallery.py                  # downloads five tiles and a part of a sixth, about 200 MB
    python tools/build_gallery.py --tiles FOLDER   # uses the tiles in a folder, if they are there
"""

import argparse
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from osgeo import gdal
from PIL import Image

import geoglyph

USGS = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1/TIFF/current/{0}/USGS_1_{0}.tif"
COAST = USGS.format("n49w123")  # Puget Sound and the North Cascades
HILLS = [-122.57, 48.87, -122.12, 48.50]  # the part of it around Bellingham: west, north, east, south
VALLEY = USGS.format("n37w117")  # Death Valley, 86 m below sea level
LAKE = USGS.format("n34w116")  # the Salton Sea, whose surface is level at 72.47 m below sea level
# Hawaii in the ETOPO 2022 model, and San Francisco Bay in the Continuously Updated DEM, both by NOAA
ISLANDS = "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/15s/15s_surface_elev_gtif/ETOPO_2022_v1_15s_N30W165_surface.tif"  # noqa: E501
BAY = "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/dem/NCEI_ninth_Topobathy_2014_8483/CA/ncei19_n38x00_w122x50_2022v1.tif"  # noqa: E501
COVER = (
    "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N48W123_Map.tif"  # noqa: E501
)
TOWN = [-122.53, 48.80, -122.38, 48.70]  # Bellingham itself
MOST_POSTS = 3612  # along an edge. A finer tile is thinned to that.
IMAGES = Path(__file__).parents[1] / "docs" / "images"
STYLES = [
    "shaded-relief", "shaded-relief-fixed", "shaded-relief-prism", "aspect", "hillshade", "hillshade-igor",
    "slope", "shaded-slope",
]  # fmt: skip
DISCRETE = ["shaded-relief=shaded-relief", "slope", "aspect"]  # the first with the full name of its style
RAMPS = ["atlas", "alpenglow", "steppe", "elevation", "turbo", "tol-rainbow", "viridis", "magma"]
DRY_RAMPS = ["atlas-dry", "alpenglow-dry", "steppe-dry"]
SEA_RAMPS = ["timberline-sea", "timberline-ocean"]


def tile(url: str, folder: Path, window: list[float] | None = None) -> Path:
    """The path of a tile, copied from the web if it is not in the folder yet: all of it, or only a window."""
    path = folder / url.rpartition("/")[2]
    if not path.is_file():
        print("Downloading", url)
        source, part = gdal.Open(f"/vsicurl/{url}"), path.with_suffix(".part")
        size = min(source.RasterXSize, MOST_POSTS)
        how = {"projWin": window} if window else {"width": size, "height": size, "resampleAlg": "average"}
        gdal.Translate(str(part), source, format="GTiff", **how)
        part.rename(path)
    return path


def draw_ramps() -> list[Path]:
    """A framed strip of color for every built-in ramp, from its lowest value on the left to its highest."""
    folder, drawn = IMAGES / "ramps", []
    folder.mkdir(parents=True, exist_ok=True)
    for name, ramp in geoglyph.built_in_ramps().items():
        at = np.linspace(ramp.values[0], ramp.values[-1], 320)
        strip = np.stack([ramp.channel(at, band) for band in range(3)], axis=1).round().astype(np.uint8)
        framed = np.pad(np.tile(strip, (18, 1, 1)), ((1, 1), (1, 1), (0, 0)), constant_values=190)
        drawn.append(folder / f"{name}.png")
        Image.fromarray(framed).save(drawn[-1], optimize=True)
    return drawn


def draw(folder: Path) -> list[Path]:
    """The examples, from tiles in a folder or downloaded into it."""
    with tempfile.TemporaryDirectory() as scratch:
        options = {"out_dir": scratch, "sidecar": "none"}
        hills = f"{scratch}/hills.tif"
        gdal.Translate(hills, str(tile(COAST, folder)), projWin=HILLS)
        coast = {"name": "coast", "sea_level": 2, **options}  # the bays stand up to 1.9 m above zero
        done = geoglyph.render_all(hills, STYLES, size=900, **coast)
        geoglyph.render_all(hills, DISCRETE, size=100, legend_image=True, **coast | {"name": "legend"})
        done += geoglyph.render_all(hills, ["shaded-relief"], size=520, ramps=RAMPS, **coast)
        done += geoglyph.render_all(hills, DISCRETE, size=520, discrete=True, **coast | {"name": "discrete"})
        geoglyph.render_all(
            hills, DISCRETE, size=100, discrete=True, legend_image=True, **coast | {"name": "legend_discrete"}
        )

        cover = f"{scratch}/cover.tif"
        gdal.Translate(cover, str(tile(COVER, folder, HILLS)), projWin=TOWN)
        for how in "nearest", "mode":
            town = {"name": f"cover_{how}", "size": 150, "resampling": how, **options}
            done.append(geoglyph.render(cover, "worldcover", **town))

        valley = {"name": "valley", "size": 420, **options}
        path = tile(VALLEY, folder)
        done += geoglyph.render_all(path, ["shaded-relief", "shaded-relief-fixed", "shaded-relief-ocean"], **valley)
        done += geoglyph.render_all(path, ["shaded-relief-fixed"], ramps=DRY_RAMPS, **valley)
        lake, path = {"size": 420, **options}, tile(LAKE, folder)
        done.append(geoglyph.render(path, "shaded-relief-fixed", name="lake", **lake))
        own = {"water_mask": path, "water_range": (-72.5, -72.4)}
        done.append(geoglyph.render(path, "shaded-relief-fixed", name="lake_own-water", **own, **lake))

        islands = f"{scratch}/islands.tif"
        gdal.Translate(islands, str(tile(ISLANDS, folder)), projWin=[-161.5, 23.5, -153.5, 17.5])
        for name, path in {"deep": islands, "bay": tile(BAY, folder)}.items():
            done += geoglyph.render_all(path, ["shaded-relief"], name=name, size=520, **options)
            done += geoglyph.render_all(path, ["shaded-relief"], ramps=SEA_RAMPS, name=name, size=520, **options)
        geoglyph.render(islands, "shaded-relief", name="legend_deep", size=100, legend_image=True, **options)
        with ThreadPoolExecutor() as pool:
            return list(pool.map(save, done)) + [save_legend(file) for file in Path(scratch).glob("*_legend.png")]


def save(drawn: geoglyph.Rendering) -> Path:
    """Puts a picture into the folder of the README, as small as it can be without looking worse there."""
    image, target = Image.open(drawn.image).convert("RGBA").convert("RGB"), IMAGES / f"{drawn.image.stem}.webp"
    if drawn.style.is_classes:  # a detail, enlarged so that its pixels show
        image = image.resize((3 * image.width, 3 * image.height), Image.Resampling.NEAREST)
    if drawn.style.shade:
        image.save(target, quality=82, method=6)
    else:  # the colors of one ramp: 64 of them are enough, and take less space than colors that are a little off
        image.quantize(64, dither=0).convert("RGB").save(target, lossless=True, quality=100, method=6)
    return target


def save_legend(file: Path) -> Path:
    target = IMAGES / f"{file.stem.removesuffix('_legend')}.png"
    Image.open(file).save(target, optimize=True)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tiles", type=Path, help="folder with the tiles, or for them")
    args = parser.parse_args()
    gdal.UseExceptions()
    done = draw_ramps()
    if args.tiles:
        done += draw(args.tiles)
    else:
        with tempfile.TemporaryDirectory() as folder:
            done += draw(Path(folder))
    print("Wrote", ", ".join(sorted(file.name for file in done)))
    for file in set(IMAGES.rglob("*.*")) - set(done):  # of styles and ramps that are gone
        print("Removed", file.name)
        file.unlink()


if __name__ == "__main__":
    main()
