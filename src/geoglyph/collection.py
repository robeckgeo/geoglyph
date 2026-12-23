"""Draws every raster in a folder, and one KML that opens them all."""

from __future__ import annotations

import fnmatch
import logging
import os
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import kml
from .errors import GeoglyphError
from .render import Rendering, render_all
from .source import safe_name
from .styles import Style
from .writers import write_text

log = logging.getLogger(__name__)

#: Extensions of files that are tried. Pictures such as PNG are left out: they are more often results than data.
RASTERS = frozenset(
    ".tif .tiff .vrt .img .dt0 .dt1 .dt2 .hgt .dem .bil .bip .bsq .flt .asc .grd .jp2 .nc .ntf .bag".split()
)

StyleChoice = str | Style | Iterable[str | Style] | None


@dataclass
class Collection:
    """The results for a folder.

    Attributes:
        renderings: The finished pictures, in the order of their files.
        kml: The KML (or KMZ) that opens all of them, or None if the pictures have no KML.
        failures: What went wrong, by file.
    """

    renderings: list[Rendering] = field(default_factory=list)
    kml: Path | None = None
    failures: dict[Path, str] = field(default_factory=dict)


def render_collection(
    folder: str | os.PathLike,
    *,
    styles: Mapping[str, StyleChoice] | None = None,
    out_dir: str | os.PathLike | None = None,
    name: str | None = None,
    recursive: bool = True,
    **options,
) -> Collection:
    """Draws the rasters in a folder and gathers them in one KML.

    A raster that fails is logged and listed in the result. The others are drawn all the same.

    Args:
        folder: Where the rasters are.
        styles: Styles by file name pattern, such as `{"*_SRC.tif": my_style, "*_DTM.tif": ["hillshade",
            "slope"], "*_tmp.tif": None}`. The first pattern that fits counts, and None leaves the file
            out. Files that fit no pattern get the style that suits them.
        out_dir: Folder for the results. Default: "PREVIEW" inside `folder`. Subfolders are kept.
        name: Name of the KML. Default: the name of `folder`.
        recursive: Look into subfolders too.
        **options: Options of :func:`geoglyph.render_all`, applied to every raster.
    """
    root = Path(folder)
    if not root.is_dir():
        raise GeoglyphError(f"{root} is not a folder.")
    out = root / "PREVIEW" if out_dir is None else Path(out_dir)
    name = name or root.resolve().name
    result = Collection()
    places: dict[Path, list[Rendering]] = {}
    files = list(_rasters(root, out, recursive))
    alike = Counter((file.parent, file.stem.lower()) for file in files)
    taken: set[tuple[Path, str]] = set()
    for file in files:
        choice = _choice(file, styles or {})
        if choice == ():
            continue
        target = out / file.parent.relative_to(root)
        # Rasters that differ only in their extension would write over each other's pictures. So would one that is named
        # like a picture of another, such as dem_slope.tif beside dem.tif.
        alone = alike[file.parent, file.stem.lower()] == 1 and (target, file.stem.lower()) not in taken
        title = None if alone else f"{file.stem}_{file.suffix[1:]}"
        try:
            drawn = render_all(file, choice, out_dir=target, name=title, **options)
        except (GeoglyphError, RuntimeError, OSError) as error:
            log.error("%s: %s", file.name, error)
            result.failures[file] = str(error)
            continue
        result.renderings += drawn
        taken |= {(target, one.image.stem.lower()) for one in drawn}
        places.setdefault(file.parent.relative_to(root), []).extend(drawn)
    if not result.renderings and not result.failures:
        raise GeoglyphError(f"{root} holds no rasters to draw.")

    kinds = {sidecar.suffix for drawn in result.renderings for sidecar in drawn.sidecars} & {".kml", ".kmz"}
    if kinds:
        suffix = kinds.pop()
        text = kml.tree_kml(_tree(name, places), out)
        file_name = safe_name(name) or "collection"
        result.kml = out / f"{file_name}{suffix}"
        if any(result.kml in drawn.sidecars for drawn in result.renderings):
            result.kml = out / f"{file_name}_all{suffix}"  # a raster is named like the folder
        if suffix == ".kml":
            write_text(result.kml, text)
        else:
            kml.write_kmz(result.kml, text, [drawn.image for drawn in result.renderings if drawn.layer], out)
    return result


def _rasters(root: Path, out: Path, recursive: bool) -> Iterator[Path]:
    """The raster files in a folder, sorted, without earlier results."""
    results = out.resolve()
    for file in sorted(root.rglob("*") if recursive else root.glob("*")):
        inside = results != root.resolve() and results in file.resolve().parents
        if file.suffix.lower() in RASTERS and file.is_file() and not file.name.startswith(".") and not inside:
            yield file


def _choice(file: Path, styles: Mapping[str, StyleChoice]) -> list[str | Style] | None | tuple[()]:
    """The styles for a file: a list, None for whatever suits it, or () to leave it out."""
    for pattern, choice in styles.items():
        if fnmatch.fnmatchcase(file.name.lower(), pattern.lower()):
            if choice is None:
                return ()
            return [choice] if isinstance(choice, str | Style) else list(choice)
    return None


def _tree(name: str, places: Mapping[Path, list[Rendering]]) -> kml.Folder:
    """Folders as on disk. Pictures of the same ground share a folder in which one shows at a time."""
    top = kml.Folder(name)
    for place, drawn in places.items():
        node = top
        for part in place.parts:
            child = next((f for f in node.folders if f.name == part), None)
            if child is None:
                child = kml.Folder(part)
                node.folders.append(child)
            node = child
        grounds: dict[tuple, list[kml.Layer]] = {}
        for layer in (each.layer for each in drawn if each.layer is not None):
            box = layer.box
            ground = tuple(round(v, 2) for v in (box.north, box.south, box.east, box.west))
            grounds.setdefault(ground, []).append(layer)
        if len(grounds) == 1:
            node.layers = next(iter(grounds.values()))
            node.one_at_a_time = len(node.layers) > 1
            continue
        for layers in grounds.values():
            if len(layers) == 1:
                node.layers += layers
            else:
                title = os.path.commonprefix([layer.raster for layer in layers]).rstrip(" _-.") or layers[0].raster
                node.folders.append(kml.Folder(title, layers, one_at_a_time=True))
    return top
