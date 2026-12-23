"""Georeferenced previews and basemaps from any raster.

    import geoglyph

    geoglyph.render("dem.tif")                                  # an 800-pixel PNG with a KML
    geoglyph.render_all("dem.tif", ["hillshade", "slope"])      # several styles in one go
    geoglyph.render("dem.tif", "shaded-relief", basemap=True)   # full resolution

Importing the package changes no GDAL setting of the program that imports it.
"""

from .collection import Collection, render_collection
from .color import ClassColor, Palette, Ramp, read_colors
from .errors import GeoglyphError
from .ramp_files import write_ramps
from .render import Rendering, render, render_all
from .styles import Style, built_in_ramps, built_in_styles, load_pack, load_ramp
from .version import __version__

__all__ = [
    "ClassColor",
    "Collection",
    "GeoglyphError",
    "Palette",
    "Ramp",
    "Rendering",
    "Style",
    "__version__",
    "built_in_ramps",
    "built_in_styles",
    "load_pack",
    "load_ramp",
    "read_colors",
    "render",
    "render_all",
    "render_collection",
    "write_ramps",
]
