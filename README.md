# Geoglyph

Georeferenced previews and basemaps from any raster.

Geoglyph turns an elevation model, a mask or any other single-band raster into a picture that knows where it belongs. By default that is an 800-pixel PNG with a KML beside it. The KML puts the picture in its place on the globe, and its balloon carries the legend, the facts about the raster and, if you give one, a classification banner. The same styles at full resolution make basemaps, as cloud-optimized GeoTIFFs.

| | | | |
|:-:|:-:|:-:|:-:|
| <img src="docs/images/coast_shaded-relief.webp" alt="Shaded relief" width="215"> | <img src="docs/images/coast_shaded-relief-fixed.webp" alt="Fixed colors" width="215"> | <img src="docs/images/coast_shaded-relief-prism.webp" alt="Rainbow colors" width="215"> | <img src="docs/images/coast_hillshade.webp" alt="Hillshade" width="215"> |
| `shaded-relief` | `shaded-relief-fixed` | `shaded-relief-prism` | `hillshade` |
| <img src="docs/images/coast_hillshade-igor.webp" alt="Soft hillshade" width="215"> | <img src="docs/images/coast_slope.webp" alt="Slope" width="215"> | <img src="docs/images/coast_shaded-slope.webp" alt="Slope with shading" width="215"> | <img src="docs/images/coast_aspect.webp" alt="Aspect" width="215"> |
| `hillshade-igor` | `slope` | `shaded-slope` | `aspect` |

*Puget Sound and the North Cascades. Elevation: U.S. Geological Survey, 3D Elevation Program (public domain).*

## Install

```bash
git clone https://github.com/robeckgeo/geoglyph
cd geoglyph
conda env create -f environment.yml
conda activate geoglyph
pip install --no-deps .
```

Geoglyph needs Python 3.12 or later and GDAL 3.10 or later. GDAL comes from conda-forge (or OSGeo4W), not from pip. Nothing is downloaded at run time, so it also works without a network.

## Use it

```bash
geoglyph render dem.tif                                  # one preview, in the style that suits the raster
geoglyph render dem.tif --style hillshade slope aspect   # several styles
geoglyph render dem.tif --style hillshade --basemap      # full resolution, as a GeoTIFF
geoglyph render mask.tif --palette classes.csv --transparent 0
geoglyph collection survey/ --out previews/              # a whole folder, and one KML that opens all of it
geoglyph styles                                          # the styles to choose from
geoglyph ramps                                           # the color ramps to choose from
```

`geoglyph render --help` lists the other options. The same from Python:

```python
import geoglyph

geoglyph.render("dem.tif", "shaded-relief", out_dir="previews")

sources = geoglyph.Style.categorical("sources", {1: ("Lidar", "#006400"), 2: ("Radar", "#FFD700")}, transparent=[0])
geoglyph.render_collection(
    "survey",
    styles={"*_SRC.tif": sources, "*_DTM.tif": ["shaded-relief", "slope"], "*_tmp.tif": None},
    info={"Program": "Coastal survey", "classification": "UNCLASSIFIED"},
)
```

Importing the package changes no GDAL settings in your program, and the source rasters are only ever read.

## Styles

| Style | Shows |
|---|---|
| `shaded-relief` | Land colors stretched over the heights in the raster. The default for elevation models. |
| `shaded-relief-fixed` | The same color for the same height in every raster, up to 2,800 m, so tiles can be compared. Dry land below sea level has the colors of a desert. |
| `shaded-relief-dry`, `shaded-relief-bathy` | Fixed colors, with everything at or below sea level drawn as land, or as sea. |
| `shaded-relief-prism` | Rainbow colors that bring out small differences. |
| `hillshade`, `hillshade-igor` | Shading alone: standard, or a soft one that leaves level ground white. |
| `slope`, `shaded-slope` | Steepness, 0 to 40 degrees. |
| `aspect` | The direction each slope faces, in eight classes. |
| `height-above-ground` | Greens for trees and buildings, clear where there are none. |
| `continuous`, `categorical` | Any measure, and any classes. |
| `copernicus-wbm`, `-edm`, `-flm`, `-hem` | The masks and the error layer of the Copernicus DEM, in their official colors. |
| `worldcover` | ESA WorldCover land cover. |

If you name no style, Geoglyph picks one from the file name, the colors stored in the raster, or its values, and logs which one and why.

### Water

|  |  |  |  |
|:-:|:-:|:-:|:-:|
| <img src="docs/images/valley_shaded-relief-fixed.webp" alt="Death Valley as dry land" width="215"> | <img src="docs/images/valley_shaded-relief-bathy.webp" alt="Death Valley as sea" width="215"> | <img src="docs/images/lake.webp" alt="Salton Sea without a water mask" width="215"> | <img src="docs/images/lake_own-water.webp" alt="Salton Sea with a water mask" width="215"> |
| with the ocean mask | by height alone | no water mask | with a water mask |

Death Valley lies 86 m below sea level, and it is not a lake. `shaded-relief-bathy` goes by height alone and floods it. The other styles that show the sea ask a light mask of the world's oceans, which comes with the package. Where a raster touches an ocean, heights at or below 0 m in the mask are drawn as sea. Everywhere else they are dry land, which the fixed colors draw as desert sand that darkens to clay with depth. That goes for polders, for the Dead Sea and for the Caspian Sea too, whose surface is not at sea level.

- **Sea level:** `--sea-level 2` takes everything up to 2 m in the mask as sea. Use it to include tidal flats, or if the heights do not count from the sea. The bays in the pictures at the top need it, because that elevation model puts their surface up to 1.9 m above zero.
- **Ocean mask:** `--ocean-mask none` turns it off. `--ocean-mask FILE` replaces it with polygons or a raster of your own.
- **Water of your own:** `--water-mask FILE` draws lakes and rivers at any height. The file holds polygons, or it is a raster in which everything but 0 is water. `--water-values` and `--water-range` say which values are water, and `--water-layer` which layer. This water is drawn without shading, so noise on a lake does not show.
- **Color:** `--water-color` replaces the light blue of all water. Depths darken from it.
- **Depth:** where the raster holds the depths of the sea, light blue darkens to violet with them. The stretched styles lay these colors over the depths in the raster, so a shallow bay shows its channels too. The fixed styles keep them at fixed depths, down to 11,000 m.

```bash
geoglyph render dem.tif --sea-level 2
geoglyph render dem.tif --water-mask lakes.gpkg --water-color 3377BB
geoglyph render dem.tif --water-mask water_bodies.tif --water-values 2 3
geoglyph render dem.tif --water-mask dem.tif --water-range -72.5 -72.4   # a level surface in the model itself
```

The last line made the picture with the water mask: the surface of the Salton Sea is level at 72.47 m below sea level.

|  |  |
|:-:|:-:|
| <img src="docs/images/deep.webp" alt="Hawaii and the ocean around it" height="280"> | <img src="docs/images/bay.webp" alt="San Francisco Bay" height="280"> |
| Hawaii, down to 5,960 m | San Francisco Bay, down to 115 m |

*Elevation: NOAA National Centers for Environmental Information, ETOPO 2022 and Continuously Updated DEM (public domain).*

### Color ramps

`--ramp` puts other colors in place of a style's own and keeps its range, unless the ramp names values itself. `--range` sets another. Masks and classes in a collection keep their colors. Several ramps give several pictures, with the ramp in the file name:

```bash
geoglyph render dem.tif --ramp atlas turbo my_colors.txt
geoglyph render canopy.tif --ramp viridis --range 0 40
geoglyph ramps                       # lists the ramps below
geoglyph ramps prism -o prism.txt    # writes the color table of one
```

| Ramp | Low to high | |
|---|---|---|
| **Land** | | |
| [`timberline`](src/geoglyph/ramps/timberline.txt) | ![timberline](docs/images/ramps/timberline.png) | Forest green, straw, ocher, brown, rock and ice. The default for shaded relief. |
| [`timberline-2800`](src/geoglyph/ramps/timberline-2800.txt) | ![timberline-2800](docs/images/ramps/timberline-2800.png) | The same at fixed heights, -430 to 2,800 m. |
| [`atlas`](src/geoglyph/ramps/atlas.txt) | ![atlas](docs/images/ramps/atlas.png) | Paler, as a quiet base under other layers. |
| [`alpenglow`](src/geoglyph/ramps/alpenglow.txt) | ![alpenglow](docs/images/ramps/alpenglow.png) | Lighter with every meter. |
| [`steppe`](src/geoglyph/ramps/steppe.txt) | ![steppe](docs/images/ramps/steppe.png) | For dry country: the lowlands are sand. |
| [`elevation`](src/geoglyph/ramps/elevation.txt) | ![elevation](docs/images/ramps/elevation.png) | Strong colors, with dark greens. |
| **Rainbows** | | |
| [`prism`](src/geoglyph/ramps/prism.txt) | ![prism](docs/images/ramps/prism.png) | Light enough for shading. The default for measures, and for `shaded-relief-prism`. |
| [`turbo`](src/geoglyph/ramps/turbo.txt) | ![turbo](docs/images/ramps/turbo.png) | Strong contrast, with dark ends. By Anton Mikhailov. |
| [`tol-rainbow`](src/geoglyph/ramps/tol-rainbow.txt) | ![tol-rainbow](docs/images/ramps/tol-rainbow.png) | Muted. By Paul Tol. |
| [`blue-to-red`](src/geoglyph/ramps/blue-to-red.txt) | ![blue-to-red](docs/images/ramps/blue-to-red.png) | Blue over green to red. |
| **Dark to light** | | |
| [`viridis`](src/geoglyph/ramps/viridis.txt) | ![viridis](docs/images/ramps/viridis.png) | By Nathaniel Smith, Stefan van der Walt and Eric Firing. |
| [`magma`](src/geoglyph/ramps/magma.txt) | ![magma](docs/images/ramps/magma.png) | By Nathaniel Smith and Stefan van der Walt. |
| [`batlow`](src/geoglyph/ramps/batlow.txt) | ![batlow](docs/images/ramps/batlow.png) | By Fabio Crameri. |
| **One color** | | |
| [`greens`](src/geoglyph/ramps/greens.txt) | ![greens](docs/images/ramps/greens.png) | By Cynthia Brewer. |
| [`blues`](src/geoglyph/ramps/blues.txt) | ![blues](docs/images/ramps/blues.png) | By Cynthia Brewer. |
| [`reds`](src/geoglyph/ramps/reds.txt) | ![reds](docs/images/ramps/reds.png) | By Cynthia Brewer. |
| [`canopy`](src/geoglyph/ramps/canopy.txt) | ![canopy](docs/images/ramps/canopy.png) | Height above ground, 0 to 60 m. By Cynthia Brewer. |
| [`grays`](src/geoglyph/ramps/grays.txt) | ![grays](docs/images/ramps/grays.png) | Black to white, for radar, lidar intensity and gray images. |
| **Two sides** | | |
| [`red-white-blue`](src/geoglyph/ramps/red-white-blue.txt) | ![red-white-blue](docs/images/ramps/red-white-blue.png) | White at 0, for loss and gain or too low and too high. By Cynthia Brewer. |
| [`purple-white-green`](src/geoglyph/ramps/purple-white-green.txt) | ![purple-white-green](docs/images/ramps/purple-white-green.png) | The same in other colors. By Cynthia Brewer. |
| **Special** | | |
| [`slope`](src/geoglyph/ramps/slope.txt) | ![slope](docs/images/ramps/slope.png) | Slope, 0 to 40 degrees. By Cynthia Brewer. |
| [`ocean`](src/geoglyph/ramps/ocean.txt) | ![ocean](docs/images/ramps/ocean.png) | Depth of the sea, 11,000 to 0 m. The default for the sea. |
| [`sea`](src/geoglyph/ramps/sea.txt) | ![sea](docs/images/ramps/sea.png) | Depth of shallow water, 50 to 0 m. Dark. |
| [`compass`](src/geoglyph/ramps/compass.txt) | ![compass](docs/images/ramps/compass.png) | Closes in a circle, for directions and phases. After Brewer and Marlow (1993). |

Each name links to its color table: a value and its red, green and blue on every line.

|  |  |  |  |
|:-:|:-:|:-:|:-:|
| <img src="docs/images/coast_shaded-relief-atlas.webp" alt="atlas" width="215"> | <img src="docs/images/coast_shaded-relief-alpenglow.webp" alt="alpenglow" width="215"> | <img src="docs/images/coast_shaded-relief-steppe.webp" alt="steppe" width="215"> | <img src="docs/images/coast_shaded-relief-elevation.webp" alt="elevation" width="215"> |
| `atlas` | `alpenglow` | `steppe` | `elevation` |
| <img src="docs/images/coast_shaded-relief-turbo.webp" alt="turbo" width="215"> | <img src="docs/images/coast_shaded-relief-tol-rainbow.webp" alt="tol-rainbow" width="215"> | <img src="docs/images/coast_shaded-relief-viridis.webp" alt="viridis" width="215"> | <img src="docs/images/coast_shaded-relief-magma.webp" alt="magma" width="215"> |
| `turbo` | `tol-rainbow` | `viridis` | `magma` |

- **For shaded relief, light ramps work best.** Shading hardly shows on dark colors, such as the low ends of `turbo`, `viridis`, `magma` and `batlow`. Those are at their best without shading.
- **For readers who cannot tell red from green,** take `alpenglow`, `prism` or any ramp in the groups dark to light, one color and two sides. `turbo` and `tol-rainbow` work too. In the other land ramps some greens and browns look alike to them.
- **A ramp with two sides** reaches equally far to both sides of 0, so equal losses and gains look equally strong. `--range -5 10` stretches each side on its own.

### Ramps in other programs

The folder [color-ramps](color-ramps/README.md) holds every ramp for QGIS, ArcGIS Pro and GMT. `geoglyph ramps` writes the same formats, also for ramps of your own:

```bash
geoglyph ramps -o ramps.xml                               # all of them, for the style manager of QGIS
geoglyph ramps timberline my_colors.txt -o ramps.stylx    # some of them, for ArcGIS Pro
```

### Colors of your own

- **From the raster:** a color table or attribute table in the file is used as it is.
- **From a file:** `--ramp` for measures and `--palette` for classes. Both read `gdaldem` color files, QGIS styles (`.qml`), ArcGIS `.clr` files, GMT palettes (`.cpt`), Geosoft tables (`.tbl`), and text with `code,name,#RRGGBB` on each line. Classes without a color get one that stands apart from the others. The line `# center: 0` in a color file keeps the middle color of a ramp at 0.
- **From a pack:** a TOML file with styles, given with `--pack`:

```toml
[temperature]
title = "Surface temperature"
ramp = [[0, "#2166AC"], [20, "#F7F7F7"], [40, "#B2182B"]]
unit = "C"
match = ["*_LST.tif"]        # chooses this style by file name

[sources]
title = "Data sources"
classes = [[0, "None", "#FFFFFF"], [1, "Lidar", "#006400"], [2, "Radar", "#FFD700"]]
transparent = [0]

[gentle-slopes]
extends = "slope"            # starts from another style
ramp = [[0, "#FFFFFF"], [5, "#FDAE61"], [10, "#D7191C"]]

[forest]
extends = "height-above-ground"
ramp = "viridis"
value_range = [0, 40]
```

The built-in styles are [written the same way](src/geoglyph/packs/terrain.toml).

## What it writes

| `--format` | Clear areas | Sidecar | Good for |
|---|---|---|---|
| `png` (default) | yes | KML | everything |
| `jpg` | no, they turn white | KML | smaller files |
| `webp` | yes | KML | the smallest files. Google does not list it among the formats for overlays, so try it in your viewer first. |
| `tif` | yes | none needed | exact work in a GIS |
| `cog` (default for `--basemap`) | yes | none needed | basemaps |

Pictures are named after the raster, the style and the ramp if you name one: `dem_slope.png`, `dem_shaded-relief-turbo.png`. A mask or other raster drawn in one style of its own keeps its plain name.

`--sidecar` changes the sidecar: `kml`, `kmz` (one file with the picture inside), `aux` (`.aux.xml`), `world`, or `none`. `--legend` adds the legend as a PNG:

![Legend for shaded relief](docs/images/legend_shaded-relief.png) ![Legend for slope](docs/images/legend_slope.png) ![Legend for aspect](docs/images/legend_aspect.png)

- **GDAL reads the KML** of a single picture as a georeferenced raster.
- **Projected rasters:** a KML can only place a box and turn it. Geoglyph finds the box and the rotation that fit best, and warns if the picture ends up more than 1.5 pixels off. GDAL ignores the rotation, so an `.aux.xml` with the exact position comes along where that matters.
- **Around a pole, and for most world maps,** no KML fits. The picture then gets an `.aux.xml` instead.
- **Classification:** `--classification` puts a banner at the top and the bottom of the balloon. Without it there is none. Geoglyph never assumes a marking.

## How it is computed

- **Nothing is reprojected.** Pictures keep the extent of their source, with no blank corners. Slopes are measured on the source grid with the true distance between posts on the ellipsoid.
- **It matches `gdaldem` on projected rasters:** hillshade within 1 gray level, slope within 0.01 degrees, and aspect within 0.15 degrees wherever the ground is steeper than 0.1 degrees. On latitude/longitude rasters `gdaldem` (3.13) works out aspect as if columns were as far apart as rows. At 60 degrees north a slope that faces northeast then comes out as 27 degrees instead of 45. Geoglyph gives 45.
- **Pixels are square on the ground,** so a one-degree tile gets narrower toward the poles.
- **Shading and slope** are worked out at full resolution and then averaged. Averaging the heights first would flatten the slopes.
- **Aspect** is worked out from averaged heights, because the direction of single posts is mostly noise at preview size. `derive_at = "source"` in a style changes that.
- **Classes** are never averaged. Every pixel shows the class at its center in its exact color.
- **Voids** are clear and do not bleed into the data beside them. A pixel is drawn if at least half of its posts have data.
- **Large rasters** are read in strips by several threads. A tile of 9,001 x 9,001 posts takes a few seconds.

## Limits

- One band at a time. Name it with `--band` if there are several.
- The picture keeps the coordinate system of the raster.
- The built-in ocean mask is good to about 1 km. The elevation model draws the shoreline, the mask only says which low ground is sea. Narrow tidal channels can come out as land, and a raised sea level also floods low ground within about 1 km of the shore.

## Development

```bash
pip install --no-deps -e .
pytest -n auto
ruff check . && ruff format --check .
python tools/build_gallery.py       # redraws the pictures above
python tools/build_color_ramps.py   # writes the ramps for other programs again
python tools/build_ocean_mask.py    # rebuilds the ocean mask from Natural Earth
```

## License and credits

[MIT](LICENSE). The parts that come from others are listed in [NOTICE](NOTICE).

- Ocean mask: made with [Natural Earth](https://www.naturalearthdata.com), public domain.
- Color ramps: [ColorBrewer](https://colorbrewer2.org) by Cynthia Brewer, [Turbo](https://research.google/blog/turbo-an-improved-rainbow-colormap-for-visualization/) by Anton Mikhailov, [viridis and magma](https://github.com/BIDS/colormap) by Nathaniel Smith, Stefan van der Walt and Eric Firing, the [smooth rainbow](https://sronpersonalpages.nl/~pault/) by Paul Tol, and [batlow](https://www.fabiocrameri.ch/colourmaps/) by Fabio Crameri.
- Aspect colors: Cynthia Brewer and Ken Marlow, [Color representation of aspect and slope simultaneously](https://cartogis.org/docs/proceedings/archive/auto-carto-11/pdf/color-representation-of-aspect-and-slope-simultaneously.pdf), Auto-Carto 11, 1993.
- Soft hillshade: Igor Brejc's method for [Maperitive](http://maperitive.net), as in `gdaldem hillshade -igor`.
- Classes and colors of the Copernicus DEM: its product handbook and the quicklooks delivered with it. ESA WorldCover: the product files.
