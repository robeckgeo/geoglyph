"""The `geoglyph` command."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from osgeo import gdal

from .collection import render_collection
from .color import read_colors
from .errors import GeoglyphError
from .ramp_files import write_ramps
from .render import SIDECARS, render_all
from .shrink import RESAMPLING
from .styles import Style, built_in_ramps, catalog, load_ramps
from .version import __version__
from .writers import FORMATS


def main(argv: Sequence[str] | None = None) -> int:
    """Runs the command. Returns 0 if everything was drawn, 1 if something was not, 2 for a wrong call."""
    parser = _parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING if getattr(args, "quiet", False) else logging.INFO, format="%(message)s")
    gdal.UseExceptions()
    try:
        return args.run(args)
    except (GeoglyphError, OSError) as error:
        print(f"geoglyph: {error}", file=sys.stderr)
        return 1


def _render(args: argparse.Namespace) -> int:
    options = _options(args)
    if args.name and len(args.raster) > 1:
        raise GeoglyphError("One --name does not fit several rasters.")
    failed = 0
    for raster in args.raster:
        try:
            _report(render_all(raster, _styles(args), out_dir=args.out or ".", name=args.name, **options))
        except (GeoglyphError, OSError) as error:
            print(f"geoglyph: {error}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


def _collection(args: argparse.Namespace) -> int:
    chosen = {}
    for rule in args.rule or []:
        pattern, _, names = rule.partition("=")
        chosen[pattern] = _listed([names]) or None
    result = render_collection(
        args.folder, styles=chosen, out_dir=args.out, name=args.name, recursive=not args.flat, **_options(args)
    )
    _report(result.renderings)
    if result.kml:
        print(result.kml)
    return 1 if result.failures else 0


def _list_styles(args: argparse.Namespace) -> int:
    known = catalog(args.pack or [])
    if args.style:
        if args.style not in known:
            raise GeoglyphError(f'There is no style "{args.style}".')
        _describe(known[args.style])
        return 0
    width = max(map(len, known))
    for style in known.values():
        print(f"{style.name:{width}}  {style.description or style.label}")
    return 0


def _list_ramps(args: argparse.Namespace) -> int:
    known = load_ramps(_listed(args.ramp)) if args.ramp else built_in_ramps()
    if args.out:
        write_ramps(known, args.out)
        return 0
    if args.ramp:
        for ramp in known.values():
            print(ramp.table())
        return 0
    spans = {name: "stretched" if r.relative else f"{r.values[0]:g} to {r.values[-1]:g}" for name, r in known.items()}
    name_width, span_width = max(map(len, known)), max(map(len, spans.values()))
    for name, ramp in known.items():
        print(f"{name:{name_width}}  {spans[name]:{span_width}}  {ramp.description}")
    return 0


def _describe(style: Style) -> None:
    print(f"{style.name}: {style.label}\n{style.description}")
    if style.match:
        print("Chosen for files named", ", ".join(style.match))
    if style.is_classes:
        for entry in style.colors.classes:
            print(f"  {entry.value:>6}  {_hex(entry.color)}  {entry.name}")
    elif style.colors is not None:
        ramp = style.colors.between(*style.value_range) if style.value_range else style.colors
        for value, color in zip(ramp.values, ramp.colors):
            print(f"  {value:>8.2%}  {_hex(color)}" if ramp.relative else f"  {value:>8g}  {_hex(color)}")


def _hex(color: Sequence[int]) -> str:
    return "#" + "".join(f"{part:02X}" for part in color[:3])


def _report(renderings) -> None:
    for drawn in renderings:
        print(drawn.image)
        for sidecar in drawn.sidecars:
            print(sidecar)


def _styles(args: argparse.Namespace) -> list[str | Style] | None:
    """The styles named on the command line, or one made from a palette file."""
    if args.palette:
        if args.style:
            raise GeoglyphError("Give either --style or --palette.")
        palette = read_colors(args.palette, classes=True)
        name = Path(args.palette).stem
        return [Style(name, title=name.replace("_", " ").replace("-", " ").strip().capitalize(), colors=palette)]
    return _listed(args.style)


def _listed(names: Sequence[str] | None) -> list[str] | None:
    """Names given with spaces or commas between them."""
    return None if names is None else [name for part in names for name in part.split(",") if name]


def _options(args: argparse.Namespace) -> dict:
    """Keyword arguments for render_all from the options both commands share."""
    changes: dict[str, object] = {}
    if args.transparent:
        changes["transparent"] = tuple(args.transparent)
    if args.transparent_up_to is not None:
        changes["transparent_up_to"] = args.transparent_up_to
    info = {}
    for item in args.info or []:
        key, equals, value = item.partition("=")
        if not equals or not key.strip():
            raise GeoglyphError(f'Write --info as KEY=VALUE, not "{item}".')
        info[key.strip()] = value.strip()
    if args.classification:
        info["classification"] = args.classification
    return {
        "size": args.size,
        "basemap": args.basemap,
        "resampling": args.resampling,
        "image_format": args.format,
        "sidecar": args.sidecar,
        "legend_image": args.legend,
        "info": info,
        "packs": args.pack or [],
        "terrain": _listed(args.terrain),
        "ramps": load_ramps(_listed(args.ramp) or []),
        "discrete": args.discrete,
        "style_changes": changes,
        "band": args.band,
        "nodata": args.nodata,
        "srs": args.srs,
        "unit": args.unit,
        "value_range": tuple(args.range) if args.range else None,
        "sea_level": args.sea_level,
        "ocean_mask": args.ocean_mask,
        "water_mask": args.water_mask,
        "water_values": args.water_values or (),
        "water_range": tuple(args.water_range) if args.water_range else None,
        "water_layer": args.water_layer,
        "water_color": args.water_color,
        "azimuth": args.azimuth,
        "altitude": args.altitude,
        "z_factor": args.z_factor,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="geoglyph",
        description="Georeferenced previews and basemaps from any raster.",
        epilog="geoglyph COMMAND --help lists the options of a command.",
    )
    parser.add_argument("--version", action="version", version=f"geoglyph {__version__}")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    shared = argparse.ArgumentParser(add_help=False)
    out = shared.add_argument_group("output")
    out.add_argument("-o", "--out", metavar="FOLDER", help="folder for the results")
    out.add_argument("--name", help="file name to use in place of the raster's (a collection: of the folder's)")
    out.add_argument("--size", type=int, default=800, help="pixels on the long edge of a preview (default: 800)")
    out.add_argument("--basemap", action="store_true", help="draw at full resolution, as a cloud-optimized GeoTIFF")
    out.add_argument("--resampling", choices=RESAMPLING, default="bilinear",
                     help="how posts become the pixels of a preview (default: bilinear). Classes take the nearest "
                     "post, or with mode the class that fills most of a pixel")  # fmt: skip
    out.add_argument("--format", choices=FORMATS, help="picture format (default: png, for a basemap cog)")
    out.add_argument("--sidecar", choices=SIDECARS, help="what tells a program where the picture lies (default: kml)")
    out.add_argument("--legend", action="store_true", help="also write the legend as a PNG")
    out.add_argument("--classification", metavar="TEXT", help="marking for a banner in the balloon (default: none)")
    out.add_argument("--info", metavar="KEY=VALUE", action="append", help="a line for the balloon, can be repeated")
    out.add_argument("-q", "--quiet", action="store_true", help="log warnings only")

    look = shared.add_argument_group("look")
    look.add_argument("--terrain", metavar="STYLE", nargs="+", default=["shaded-relief"],
                      help="styles for rasters of heights, when none are named (default: shaded-relief)")  # fmt: skip
    look.add_argument("--pack", metavar="FILE", action="append", help="TOML file with more styles, can be repeated")
    look.add_argument("--ramp", metavar="NAME|FILE", nargs="+",
                      help="colors in place of the style's, a picture for each: built-in ramps or files. "
                      "One that names no values takes over the range of the style")  # fmt: skip
    look.add_argument("--discrete", action="store_true",
                      help="do not blend the colors of a ramp: every value takes the color of the nearest number in "
                      "the legend, and every slope that of the nearest of eight directions")  # fmt: skip
    look.add_argument("--range", type=float, nargs=2, metavar=("LOW", "HIGH"), help="values at the ends of the ramp")
    look.add_argument("--transparent", type=float, nargs="+", metavar="VALUE", help="values to leave clear")
    look.add_argument("--transparent-up-to", type=float, metavar="VALUE", help="leave this and everything below clear")
    look.add_argument("--azimuth", type=float, default=315, help="where the light comes from (default: 315)")
    look.add_argument("--altitude", type=float, default=45, help="height of the light in degrees (default: 45)")
    look.add_argument("--z-factor", type=float,
                      help="exaggeration of heights in the shading (default: Esri's adjustment for the size of "
                      "the pixels)")  # fmt: skip

    water = shared.add_argument_group("water")
    water.add_argument("--sea-level", type=float, default=0, metavar="METERS",
                       help="highest height that can be sea, such as 2 for tidal flats (default: 0)")  # fmt: skip
    water.add_argument("--ocean-mask", default="auto", metavar="auto|none|FILE",
                       help="where heights up to the sea level are sea: in the built-in mask of the world's oceans "
                       "(default), nowhere, or in polygons or a raster of your own")  # fmt: skip
    water.add_argument("--water-mask", metavar="FILE",
                       help="your own water, drawn flat and at any height: polygons or a raster")  # fmt: skip
    water.add_argument("--water-values", type=float, nargs="+", metavar="VALUE",
                       help="values that mean water in a raster mask (default: all but 0)")  # fmt: skip
    water.add_argument("--water-range", type=float, nargs=2, metavar=("LOW", "HIGH"),
                       help="range of values that mean water in a raster mask")  # fmt: skip
    water.add_argument("--water-layer", metavar="NAME", help="layer of polygons to use, if the mask has several")
    water.add_argument("--water-color", metavar="HEX", help="color of all water, such as 3377BB (default: AADAFF)")

    source = shared.add_argument_group("source")
    source.add_argument("--band", type=int, help="band to draw, if there is more than one")
    source.add_argument("--nodata", type=float, help="nodata value in place of the file's")
    source.add_argument("--srs", help="coordinate system in place of the file's, for example EPSG:4326")
    source.add_argument("--unit", help="unit of the heights in place of the file's, for example ft")

    render = commands.add_parser(
        "render",
        parents=[shared],
        help="draw one or more rasters",
        usage="geoglyph render RASTER [RASTER ...] [options]",
    )
    render.add_argument("raster", nargs="+", help="raster to draw")
    render.add_argument("-s", "--style", nargs="+", metavar="NAME[=WORD]",
                        help="styles (default: what suits the raster). A word of your own for what one shows, such "
                        "as an acronym, goes into the names of the file and of the layer in the KML")  # fmt: skip
    render.add_argument("--palette", metavar="FILE", help="draw classes with the names and colors in this file")
    render.set_defaults(run=_render)

    collection = commands.add_parser(
        "collection",
        parents=[shared],
        help="draw every raster in a folder, with one KML for all",
        usage="geoglyph collection FOLDER [options]",
    )
    collection.add_argument("folder", help="folder with rasters")
    collection.add_argument("--rule", metavar="PATTERN=STYLE[,STYLE]", action="append",
                            help='styles for files by name, such as "*_DTM.tif=hillshade,slope". '
                            "Nothing after = leaves the files out")  # fmt: skip
    collection.add_argument("--flat", action="store_true", help="do not look into subfolders")
    collection.set_defaults(run=_collection)

    styles = commands.add_parser("styles", help="list the styles, or describe one")
    styles.add_argument("style", nargs="?", help="style to describe")
    styles.add_argument("--pack", metavar="FILE", action="append", help="TOML file with more styles")
    styles.set_defaults(run=_list_styles)

    ramps = commands.add_parser("ramps", help="list the color ramps, print them, or write them for other programs")
    ramps.add_argument("ramp", nargs="*", metavar="NAME|FILE",
                       help="ramps to print as color tables or to write (default: all built-in ones)")  # fmt: skip
    ramps.add_argument("-o", "--out", metavar="FILE",
                       help="file to write. Its ending says for which program: .txt (GDAL), .cpt (GMT), .qml (a QGIS "
                       "layer), .xml (the QGIS style manager) or .stylx (ArcGIS Pro)")  # fmt: skip
    ramps.set_defaults(run=_list_ramps)
    return parser


if __name__ == "__main__":
    sys.exit(main())
