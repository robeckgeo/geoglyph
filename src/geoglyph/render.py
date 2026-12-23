"""Draws one raster in one or more styles."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from osgeo import gdal

from . import kml
from .color import Ramp, parse_color
from .env import gdal_env
from .errors import GeoglyphError
from .grid import Grid, KmlBox
from .labels import span
from .legend import Legend, legend_for
from .paint import WATER_COLOR, Painter, Parts, painter_for
from .pipeline import Light, Strip, Survey, Waters, look_over, over_strips
from .shrink import Shrinker
from .source import Source, safe_name
from .styles import Style, catalog, from_color_table, in_ramps, load_ramps, matching
from .terrain import esri_z_factor
from .version import __version__
from .water import WaterMask
from .writers import FORMATS, Canvas, world_file, write_text

log = logging.getLogger(__name__)

SIDECARS = ("kml", "kmz", "aux", "world", "none")
#: Words in a file name that say what a raster without colors holds. The first row that fits decides.
HINTS = (
    ("height-above-ground", {"hag", "ndsm", "chm", "canopy", "nhm"}),
    ("continuous", {"hem", "error", "rmse", "stddev", "ndvi", "cover", "percent", "count", "slope", "aspect", "diff"}),
    ("shaded-relief", {"dem", "dtm", "dsm", "dted", "elev", "elevation", "srtm", "bathy", "bathymetry", "topo"}),
)
#: Formats that hold nothing but heights.
HEIGHT_DRIVERS = {"DTED", "SRTMHGT", "USGSDEM", "BAG", "CTG"}
#: No ground lies outside this, in meters.
EARTH = -12000.0, 9000.0
#: Whole numbers with at most this many different values are taken for classes.
FEW_CODES = 32


@dataclass(frozen=True)
class Rendering:
    """A finished picture.

    Attributes:
        style: The style it was drawn in.
        image: The picture file.
        sidecars: The files that go with it.
        grid: Its grid. A preview has the extent of the source and fewer, square pixels.
        legend: What its colors mean.
        layer: Its name, place and balloon, or None if it has no KML.
    """

    style: Style
    image: Path
    sidecars: tuple[Path, ...]
    grid: Grid
    legend: Legend
    layer: kml.Layer | None


def render(path: str | os.PathLike, style: str | Style | None = None, **options) -> Rendering:
    """Draws a raster in one style. Takes the options of :func:`render_all`."""
    return render_all(path, None if style is None else [style], **options)[0]


def render_all(
    path: str | os.PathLike,
    styles: Iterable[str | Style] | None = None,
    *,
    out_dir: str | os.PathLike = ".",
    name: str | None = None,
    size: int = 800,
    basemap: bool = False,
    resampling: str = "bilinear",
    image_format: str | None = None,
    sidecar: str | None = None,
    legend_image: bool = False,
    info: Mapping[str, object] | None = None,
    packs: Iterable = (),
    terrain: Iterable[str | Style] = ("shaded-relief",),
    ramps: Iterable[str | os.PathLike] | Mapping[str, object] = (),
    discrete: bool = False,
    style_changes: Mapping[str, object] | None = None,
    band: int | None = None,
    nodata: float | None = None,
    srs: str | None = None,
    unit: str | None = None,
    value_range: tuple[float, float] | None = None,
    sea_level: float = 0.0,
    ocean_mask: str | os.PathLike = "auto",
    water_mask: str | os.PathLike | None = None,
    water_values: Iterable[float] = (),
    water_range: tuple[float, float] | None = None,
    water_layer: str | None = None,
    water_color: str | Sequence[int] | None = None,
    azimuth: float = 315.0,
    altitude: float = 45.0,
    z_factor: float | None = None,
) -> list[Rendering]:
    """Draws a raster in several styles, reading it only as often as one style would.

    Args:
        path: The raster. Any single-band raster GDAL can open, if it is georeferenced.
        styles: Names or :class:`Style` objects. None picks one that suits the raster and logs why. A word of your own
            for what it shows, such as an acronym, goes after a "=": "shaded-relief=SR". The name of the file ends with
            it, and that of the layer in the KML begins with it.
        out_dir: Folder for the results. Made if it does not exist.
        name: Name of the file, in place of the raster's. A single picture gets nothing added to it, but for a word of
            your own.
        size: Pixels on the long edge of a preview. A preview is never finer than its source.
        basemap: Draw at full resolution on the source's own grid.
        resampling: How posts become the pixels of a preview, and pixels the overviews of a "cog": "bilinear",
            "nearest", "cubic", "lanczos" or "average". It goes for whatever can be averaged. Aspect is worked out
            from heights that are shrunk this way, because directions cannot be averaged. Classes and masks show the
            post at the center of the pixel, or with "mode" the class that fills most of it. The rest is "bilinear"
            then.
        image_format: "png" (default), "jpg", "webp", "tif" or "cog" (default for a basemap).
        sidecar: "kml" (default for png, jpg and webp), "kmz", "aux" (.aux.xml), "world" or "none". Where no
            KML can hold the picture, around a pole for example, the default is "aux".
        legend_image: Also write the legend as a PNG.
        info: Lines for the balloon, such as `{"Program": "3DEP"}`. "classification" becomes a banner.
            Without it the balloon carries no marking.
        packs: Style files, or dictionaries of styles, to choose from besides the built-in ones.
        terrain: The styles for a raster that turns out to hold heights, when `styles` is None.
        ramps: Colors in place of the styles' own: names of built-in ramps, color files, or `{name: ramp}`.
            Every style is drawn once in each. A ramp that names no values takes over the range of the colors it
            replaces. Without `styles`, classes and directions keep their colors.
        discrete: Do not blend the colors of the ramps. Every value takes the color of the nearest number in the
            legend, and every slope that of the nearest of the eight directions.
        style_changes: Attributes to change in whatever style is used, such as `{"transparent": (0,)}`.
        band: Band to draw, if there is more than one.
        nodata: Replaces the raster's nodata value.
        srs: Replaces the raster's coordinate system.
        unit: Replaces the raster's unit, for example "ft".
        value_range: Lowest and highest value of the ramp.
        sea_level: The highest height that can be sea, in meters. Raise it for tidal flats, or change it where
            the heights do not count from the sea. Depths count from 0 m, or from a sea level below that.
        ocean_mask: Where heights up to the sea level are sea. "auto" is the built-in mask of the world's oceans,
            "none" draws them all as dry land, anything else is a vector or raster file.
        water_mask: A vector or raster file with water of your own. It is drawn at any height and without
            shading, so noise on the water does not show. Posts without data stay clear.
        water_values: The values that mean water in a raster mask. Without values and a range, all but 0 do.
        water_range: The lowest and the highest of a range of values that mean water in a raster mask.
        water_layer: The layer of polygons to use, if the mask has several.
        water_color: Color of the water, the sea included. None keeps the light blue of the styles.
        azimuth: Where the light comes from, in degrees clockwise from the top of the picture.
        altitude: How high the light stands, in degrees.
        z_factor: Exaggeration of heights in the shading. None takes Esri's adjustment for the size of the picture's
            pixels, so that a small picture of a large area does not look flat. Above 2, a preview is shaded from
            heights that are shrunk first.

    Returns:
        One result for each style, in order.

    Raises:
        GeoglyphError: The raster, a style or an option cannot be used.
    """
    folder = Path(out_dir)
    fmt = _format(image_format, basemap)
    asked, sidecar = sidecar, _sidecar(sidecar, fmt)
    if size < 1:
        raise GeoglyphError("The size must be at least 1 pixel.")
    own = {"values": tuple(water_values), "value_range": water_range, "layer": water_layer}
    if water_mask is None and any(own.values()):
        raise GeoglyphError(
            "Values, a range or a layer of water need a water mask. To go by the heights themselves, "
            "give the raster as its own water mask."
        )
    surface = None if water_color is None else parse_color(water_color)
    with gdal_env(GDAL_NUM_THREADS="ALL_CPUS"):
        known = catalog(packs)
        asked_for = list(styles or ())
        chosen = [_style(s, known) for s in asked_for] if styles is not None else matching(os.fspath(path), known)
        smooth = not chosen[0].is_classes if chosen else None
        source = Source(path, band=band, nodata=nodata, srs=srs, unit=unit, smooth=smooth)
        waters = _waters(source, chosen, sea_level, ocean_mask, water_mask, own)
        survey = look_over(source, waters)
        if survey.is_empty:
            raise GeoglyphError(f"{source.path} holds no data.")
        if not chosen:
            style, reason = choose(source, survey, known)
            asked_for = list(terrain) if style.is_terrain else [style]
            chosen = [_style(s, known) for s in asked_for]
            log.info('%s: drawn as "%s" because %s.', source.name, '", "'.join(s.name for s in chosen), reason)
            if survey.water and not any(s.water != "none" for s in chosen):  # no heights, so nothing is under water
                waters = _waters(source, chosen, sea_level, ocean_mask, water_mask, own)
                survey = look_over(source, waters)
        if waters.own is not None and not survey.own_water:
            log.info("%s: %s shows no water here.", source.name, water_mask)
        if style_changes:
            chosen = [replace(style, **style_changes) for style in chosen]
        if ramps:
            chosen = in_ramps(chosen, load_ramps(ramps), only_measures=styles is None)
        if discrete:
            chosen = [replace(style, discrete=True) for style in chosen]
        if surface is not None:
            chosen = [_with_water(style, surface) for style in chosen]
        if any(style.is_terrain for style in chosen) and survey.low * source.meters < EARTH[0]:
            log.warning(
                "%s: the lowest height is %g m. If that marks voids, name it with nodata.",
                source.name,
                survey.low * source.meters,
            )

        words = {style.partition("=")[2] for style in asked_for if isinstance(style, str)} - {""}
        targets = _names(source, chosen, name, words, folder, fmt)
        grid = source.grid if basemap else source.grid.fitted(size)
        shrinker = Shrinker((source.grid.height, source.grid.width), (grid.height, grid.width), resampling)
        box = None
        if sidecar in ("kml", "kmz"):
            try:
                box = grid.kml_box()
            except GeoglyphError as error:
                if asked:
                    raise
                log.warning("%s: %s An .aux.xml takes its place.", source.name, error)
                sidecar = "aux"
        dx, dy = grid.spacing
        light = Light(
            # The light comes from the top left of the picture, which a KML turns to true north.
            azimuth + (source.grid.frame.up if box is None else 0.0),
            altitude,
            esri_z_factor((dx * dy) ** 0.5) if z_factor is None else z_factor,
        )
        painters = [painter_for(style, source, survey, light, value_range, sea_level) for style in chosen]
        folder.mkdir(parents=True, exist_ok=True)
        canvases = []
        for painter in painters:
            canvas = Canvas(
                grid, fmt, painter.table, painter.clear, painter.may_be_clear,
                folder=folder if basemap else None,
                overviews=_overviews(painter, resampling),
                lossless=painter.lossless,
            )  # fmt: skip
            canvases.append(canvas)
        try:
            _draw(source, grid, shrinker, light, waters, painters, canvases)
            return [
                _finish(source, survey, painter, canvas, *target, sidecar, box, info, legend_image)
                for painter, canvas, target in zip(painters, canvases, targets)
            ]
        finally:
            for canvas in canvases:
                canvas.close()


def _overviews(painter: Painter, resampling: str) -> str:
    """How the overviews of a picture are made, so that they show what a preview of that size would."""
    if painter.colors_apart:
        return "mode" if resampling == "mode" and painter.table is not None else "nearest"
    return "bilinear" if resampling == "mode" else resampling


def choose(source: Source, survey: Survey, known: Mapping[str, Style]) -> tuple[Style, str]:
    """Picks a style for a raster that comes without one, and says why."""
    own = source.color_table(survey.codes)
    if own:
        return from_color_table("classes", own), "it brings its own colors"
    driver = source.dataset.GetDriver().ShortName
    if driver in HEIGHT_DRIVERS or source.heights:
        return known["shaded-relief"], "it holds heights"
    words = set(re.split(r"[^a-z]+", source.name.lower()))
    for style, hints in HINTS:
        if words & hints:
            return known[style], f'its name says "{min(words & hints)}"'
    if source.is_integer and survey.codes is not None and len(survey.codes) <= FEW_CODES:
        return known["categorical"], f"it holds only {len(survey.codes)} different whole numbers"
    low, high = survey.low * source.meters, survey.high * source.meters
    # Unsigned numbers are counts and brightnesses. A producer of heights leaves room for a minus sign.
    if source.dtype.kind != "u" and EARTH[0] <= low and high <= EARTH[1] and high - low > 1:
        if not source.unit or source.has_length_unit:
            return known["shaded-relief"], "its values could be heights"
    return known["continuous"], "its values are neither classes nor heights"


def _draw(
    source: Source,
    grid: Grid,
    shrinker: Shrinker,
    light: Light,
    waters: Waters,
    painters: list[Painter],
    canvases: list[Canvas],
) -> None:
    """Measures and paints. At full resolution strip by strip, a preview in one piece at the end."""

    def paint(painter: Painter, canvas: Canvas, parts: Parts, start: int, stop: int) -> np.ndarray:
        return canvas.fit(painter.paint(parts, grid.rows(start, stop)))

    def work(strip: Strip) -> tuple[int, list]:
        block = strip.block
        parts = [painter.measure(strip) for painter in painters]
        if shrinker.identity:
            rows = block.out_start, block.out_stop
            parts = [paint(p, c, part, *rows) for p, c, part in zip(painters, canvases, parts)]
        return block.out_start, parts

    done = []
    for start, parts in over_strips(work, source, shrinker, light, waters):
        if shrinker.identity:
            for canvas, picture in zip(canvases, parts):
                canvas.put(start, picture)
        else:
            done.append(parts)
    for i, (painter, canvas) in enumerate(zip(painters, canvases)):
        if done:
            canvas.put(0, paint(painter, canvas, _stacked([parts[i] for parts in done]), 0, grid.height))


def _stacked(pieces: list[Parts]) -> Parts:
    """The parts of all strips one below the other. A strip without a field stands for its usual value."""
    out: Parts = {}
    for key in pieces[0]:
        rows = [piece[key] for piece in pieces]
        if any(row is not None for row in rows):
            usual = 1.0 if key in ("valid", "shown") else 0.0
            shapes = [next(p.shape for p in piece.values() if p is not None) for piece in pieces]
            rows = [np.full(s, usual, np.float32) if r is None else r for r, s in zip(rows, shapes)]
            out[key] = np.concatenate(rows)
        else:
            out[key] = None
    return out


def _finish(
    source: Source,
    survey: Survey,
    painter: Painter,
    canvas: Canvas,
    target: Path,
    kind: str,
    raster: str,
    sidecar: str,
    box: KmlBox | None,
    info: Mapping[str, object] | None,
    legend_image: bool,
) -> Rendering:
    """Writes the picture and its sidecars."""
    style, grid = painter.style, canvas.grid
    legend = legend_for(painter, source)
    dx, dy = grid.spacing
    title = f"{source.name}: {style.label}" if style.is_terrain else target.stem
    texts = {"title": title, "description": style.description, "software": f"Geoglyph {__version__}"}
    for key, value in (info or {}).items():
        texts["classification" if str(key).lower() == "classification" else str(key)] = str(value)

    # GDAL reads a KML without its rotation. Where that would show, an .aux.xml tells it the exact place.
    placed = sidecar == "aux" or (box is not None and box.miss_unrotated > 0.5 * max(dx, dy))
    replaces = os.path.exists(target)
    canvas.save(target, texts=texts, place=placed)
    sidecars = [Path(f"{target}.aux.xml")] if placed else []
    layer = None
    if box is not None:
        facts = _facts(source, survey, painter, grid)
        layer = kml.Layer(
            kind=kind,
            raster=raster,
            image=target,
            box=box,
            balloon=kml.balloon(source.name, style.label, style.description, legend, facts, info),
            distance=1.2 * max(dx * grid.width, dy * grid.height),
        )
        if box.miss > 1.5 * max(dx, dy):
            log.warning(
                "%s: a KML can place this picture only to within %.0f m, because its grid does not follow "
                "north. Use tif for exact work.",
                target.name,
                box.miss,
            )
        text = kml.overlay_kml(layer, target.parent)
        beside = target.with_suffix(f".{sidecar}")
        if sidecar == "kml":
            write_text(beside, text)
        else:
            kml.write_kmz(beside, text, [target], target.parent)
        sidecars.insert(0, beside)
    elif sidecar == "world":
        beside = target.with_suffix(canvas.fmt.world)
        write_text(beside, world_file(grid))
        sidecars.append(beside)
    others = [] if canvas.fmt.placed else [target.with_suffix(".kml"), target.with_suffix(canvas.fmt.world)]
    beside = target.with_name(f"{target.stem}_legend.png")
    if legend_image:
        from .legend_image import draw_legend  # needs Pillow, which nothing else does

        draw_legend(legend, beside)
        sidecars.append(beside)
    # Not removed, because somebody may have made or changed them.
    left = [file.name for file in (*others, beside) if replaces and file not in sidecars and file.exists()]
    if left:
        log.warning("Files of an earlier picture lie beside %s and may not fit it: %s", target.name, ", ".join(left))
    return Rendering(style, target, tuple(sidecars), grid, legend, layer)


def _facts(source: Source, survey: Survey, painter: Painter, grid: Grid) -> list[tuple[str, list[str]]]:
    """The details in a balloon: headings with lines, for the source, the picture and where they lie."""

    def size(of: Grid) -> list[str]:
        pixel = " x ".join(f"{v:,.0f}" if v >= 99.5 else f"{v:.3g}" for v in of.spacing)
        return [f"{of.width:,} x {of.height:,} pixels", f"of {pixel} m"]

    raster = size(source.grid)
    if painter.table is None or painter.style.is_terrain:
        unit = f" {source.unit}" if source.unit else ""
        raster.append(f"Values: {span(survey.low, survey.high)}{unit}")
    if survey.voids:
        raster.append(f"No data: {100 * survey.voids / survey.posts:.3g} %")
    raster.append(f"Data type: {gdal.GetDataTypeName(source.band.DataType)}")
    code = source.grid.srs.GetAuthorityCode(None)
    system = source.grid.srs.GetName() + (f" ({source.grid.srs.GetAuthorityName(None)}:{code})" if code else "")
    facts = [("Source", raster), ("Picture", size(grid)), ("Coordinates", [system])]
    return [*facts, ("Heights", [source.heights])] if source.heights else facts


def _waters(
    source: Source,
    chosen: list[Style],
    sea_level: float,
    ocean_mask: str | os.PathLike,
    water_mask: str | os.PathLike | None,
    own: Mapping[str, object],
) -> Waters:
    """Loads the masks that the styles need. `own` says what is water in the user's mask."""
    if chosen and not any(style.water != "none" for style in chosen):
        if water_mask is not None:
            log.warning("%s: no style drawn here shows water, so %s is not used.", source.name, water_mask)
        return Waters()
    ocean = None
    if str(ocean_mask) != "none" and (not chosen or any(style.water == "auto" for style in chosen)):
        # Without a style yet, only whole bytes are certain not to be heights.
        if chosen or source.dtype != np.uint8:
            ocean = WaterMask(source.grid, None if str(ocean_mask) == "auto" else ocean_mask)
    mine = None if water_mask is None else WaterMask(source.grid, water_mask, **own)
    return Waters(ocean if ocean is not None and ocean.touches else None, sea_level, mine)


def _with_water(style: Style, color: tuple) -> Style:
    """The style with another color for its water. A sea that is drawn by depth darkens from there as before."""
    if style.water == "none":
        return style
    sea = style.sea_colors or Ramp((0.0,), (WATER_COLOR,))
    tint = [new / max(old, 1) for new, old in zip(color, sea.colors[-1])]
    deep = [tuple(min(255, round(part * change)) for part, change in zip(stop, tint)) for stop in sea.colors[:-1]]
    sea = replace(sea, colors=(*deep, color))
    if not style.holds_sea:
        return replace(style, sea=sea)
    ramp = style.colors
    land = [(value, stop) for value, stop in zip(ramp.values, ramp.colors) if value > ramp.sea]
    values, colors = zip(*zip(sea.values, sea.colors), *land)
    return replace(style, colors=replace(ramp, values=values, colors=colors))


def _style(style: str | Style, known: Mapping[str, Style]) -> Style:
    """A style by its name, which may have a word for the names of files and layers after a "="."""
    if isinstance(style, Style):
        return style
    name, equals, word = style.partition("=")
    if name not in known:
        raise GeoglyphError(f'There is no style "{name}". There are: {", ".join(known)}.')
    if equals and not safe_name(word):
        raise GeoglyphError(f'"{style}" needs a word after the "=".')
    return replace(known[name], name=word, short=word) if word else known[name]


def _format(name: str | None, basemap: bool):
    name = (name or ("cog" if basemap else "png")).lower().lstrip(".")
    name = {"jpeg": "jpg", "tiff": "tif", "geotiff": "tif", "gtiff": "tif"}.get(name, name)
    if name not in FORMATS:
        raise GeoglyphError(f'There is no format "{name}". There are: {", ".join(FORMATS)}.')
    return FORMATS[name]


def _sidecar(name: str | None, fmt) -> str:
    if name is None:
        return "none" if fmt.placed else "kml"
    if name not in SIDECARS:
        raise GeoglyphError(f'There is no sidecar "{name}". There are: {", ".join(SIDECARS)}.')
    if fmt.placed and name != "none":
        raise GeoglyphError(
            "A GeoTIFF carries its own position, and no globe shows one from a KML. Leave the sidecar out."
        )
    return name


def _names(
    source: Source, chosen: list[Style], name: str | None, words: set[str], folder: Path, fmt
) -> list[tuple[Path, str, str]]:
    """For each style the file, what kind of picture it is, and the raster it shows. The last two name the layer.

    Variants of a style end alike, so that a new picture takes the place of the last. Drawn side by side, they get the
    full names of their styles. Nothing is added to a `name` for one picture, nor to the name of a raster if only one
    picture shows its own values. The `words` of the caller are always added.
    """
    base = source.name if name is None else safe_name(name)
    if not base:
        raise GeoglyphError("The pictures need a name.")
    plain = sum(not style.is_terrain for style in chosen) == 1
    named = name is not None and len(chosen) == 1
    shorts, kinds = [style.short or style.name for style in chosen], [style.kind for style in chosen]
    out = []
    for style, short in zip(chosen, shorts):
        if shorts.count(short) > 1 or kinds.count(style.kind) > 1:
            style = replace(style, short=style.name)
        ending, raster, own = safe_name(style.short or style.name).replace(" ", "-"), base, short in words
        if own or name is not None:  # the name may have the word at its end already
            raster = base.removesuffix(f"_{ending}") or base
        bare = not own and (named or (plain and not style.is_terrain))
        file = folder / f"{base if bare else f'{raster}_{ending}'}{fmt.suffix}"
        if os.path.exists(file) and os.path.exists(source.path) and os.path.samefile(file, source.path):
            raise GeoglyphError(f"{file} is the source itself. Choose another folder or name.")
        out.append((file, style.kind, raster))
    if len({file for file, *_ in out}) < len(out):
        raise GeoglyphError("Two of the styles have the same name, so they would write the same file.")
    return out
