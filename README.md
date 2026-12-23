# Geoglyph

Georeferenced previews and basemaps from any raster.

Geoglyph turns an elevation model, a mask or any other single-band raster into a picture that knows where it belongs. By default that is an 800-pixel PNG with a KML beside it. The KML puts the picture in its place on the globe, and its balloon carries the legend, the facts about the raster and, if you give one, a classification banner. The same styles at full resolution make basemaps, as cloud-optimized GeoTIFFs.

| | |
|:-:|:-:|
| <img src="docs/images/coast_shaded-relief.webp" alt="Shaded relief" width="450"> | <img src="docs/images/coast_shaded-relief-fixed.webp" alt="Fixed colors" width="450"> |
| `shaded-relief` | `shaded-relief-fixed` |
| <img src="docs/images/coast_shaded-relief-prism.webp" alt="Rainbow colors" width="450"> | <img src="docs/images/coast_aspect.webp" alt="Aspect" width="450"> |
| `shaded-relief-prism` | `aspect` |
| <img src="docs/images/coast_hillshade.webp" alt="Hillshade" width="450"> | <img src="docs/images/coast_hillshade-igor.webp" alt="Soft hillshade" width="450"> |
| `hillshade` | `hillshade-igor` |
| <img src="docs/images/coast_slope.webp" alt="Slope" width="450"> | <img src="docs/images/coast_shaded-slope.webp" alt="Slope with shading" width="450"> |
| `slope` | `shaded-slope` |

*Bellingham Bay in Washington, and the foothills of the North Cascades. Elevation: U.S. Geological Survey, 3D Elevation Program (public domain).*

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
| `shaded-relief` | Land colors stretched over the heights in the raster, with reddish clay in dry basins below sea level. The default for elevation models. |
| `shaded-relief-fixed` | The same color for the same height in every raster, up to 2,800 m, so tiles can be compared. Dry land below sea level fades from green to the reddish clay of a playa. |
| `shaded-relief-dry`, `shaded-relief-ocean` | Fixed colors, with everything at or below sea level drawn as land, or as sea. |
| `shaded-relief-prism` | Rainbow colors that bring out small differences. |
| `hillshade`, `hillshade-igor` | Shading alone: standard, or a soft one that leaves level ground white. |
| `slope`, `shaded-slope` | Steepness, 0 to 40 degrees. |
| `aspect` | The direction each slope faces, around a color wheel. Nearly level ground is white. |
| `height-above-ground` | Greens for trees and buildings, clear where there are none. |
| `continuous`, `categorical` | Any measure, and any classes. |
| `copernicus-wbm`, `-edm`, `-flm`, `-hem` | The masks and the error layer of the Copernicus DEM, in their official colors. |
| `worldcover` | ESA WorldCover land cover. |

If you name no style, Geoglyph picks one from the file name, the colors stored in the raster, or its values, and logs which one and why.

### Blended or discrete colors

|  |  |  |
|:-:|:-:|:-:|
| <img src="docs/images/discrete_shaded-relief.webp" alt="Shaded relief in discrete colors" width="250"> | <img src="docs/images/discrete_slope.webp" alt="Slope in discrete colors" width="250"> | <img src="docs/images/discrete_aspect.webp" alt="Aspect in discrete colors" width="250"> |
| <img src="docs/images/legend_discrete_shaded-relief.png" alt="Its legend for shaded relief" width="171"> | <img src="docs/images/legend_discrete_slope.png" alt="Its legend for slope" width="171"> | <img src="docs/images/legend_discrete_aspect.png" alt="Its legend for aspect" width="194"> |

Colors blend from one number in the legend to the next. With `--discrete` they do not: every value takes the color of the nearest number. In aspect, every slope takes the color of the nearest of eight directions, and nearly level ground is white. That goes for every ramp, and the legend follows.

```bash
geoglyph render dem.tif --style shaded-relief slope aspect --discrete
```

### Resampling

A preview has fewer pixels than its raster has posts. `--resampling` chooses how the posts are combined:

| `--resampling` | |
|---|---|
| `bilinear` (default) | Every post counts, the closest ones most. Smooth, and right for almost everything. |
| `average` | The plain mean of the posts in a pixel. |
| `cubic`, `lanczos` | Crisper, with faint halos along sharp edges. |
| `nearest` | One post for each pixel. It shows values as they are in the raster, but terrain looks grainy. |
| `mode` | For classes: the one that most posts in a pixel have. Everything else is `bilinear` then. |

Masks and other classes are never averaged, because the mean of two codes is the code of something else. They take the nearest post. That keeps a little of everything, and looks speckled where classes change from post to post. `mode` clears the speckle and shows what covers most of the ground. But rivers and roads narrower than about half a pixel vanish.

| `--resampling nearest`, the default for classes | `--resampling mode` |
|:-:|:-:|
| <img src="docs/images/cover_nearest.webp" alt="Land cover by the nearest post" width="447"> | <img src="docs/images/cover_mode.webp" alt="Land cover by the most frequent class" width="447"> |

*Bellingham in pixels of 74 m, enlarged three times. Land cover: © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), resampled.*

At full resolution there is nothing to resample. There the option goes for the overviews of the GeoTIFF.

### Water

|  |  |  |  |
|:-:|:-:|:-:|:-:|
| <img src="docs/images/valley_shaded-relief.webp" alt="Death Valley as dry land" width="215"> | <img src="docs/images/valley_shaded-relief-ocean.webp" alt="Death Valley as sea" width="215"> | <img src="docs/images/lake.webp" alt="Salton Sea without a water mask" width="215"> | <img src="docs/images/lake_own-water.webp" alt="Salton Sea with a water mask" width="215"> |
| with the ocean mask | by height alone | no water mask | with a water mask |

Death Valley lies 86 m below sea level, and it is not a lake. `shaded-relief-ocean` goes by height alone and floods it. The other styles that show the sea ask a light mask of the world's oceans, which comes with the package. Where a raster touches an ocean, heights at or below 0 m in the mask are drawn as sea. Everywhere else they are dry land. That goes for polders, for the Dead Sea and for the Caspian Sea too, whose surface is not at sea level. The green of low land fades below 0 m into the reddish clay of a playa, the bed of a dry lake.

- **Sea level:** `--sea-level 2` takes everything up to 2 m in the mask as sea. Use it to include tidal flats, or if the heights do not count from the sea. The bays in the pictures at the top need it, because that elevation model puts their surface up to 1.9 m above zero.
- **Ocean mask:** `--ocean-mask none` turns it off. `--ocean-mask FILE` replaces it with polygons or a raster of your own.
- **Water of your own:** `--water-mask FILE` draws lakes and rivers at any height. The file holds polygons, or it is a raster in which everything but 0 is water. `--water-values` and `--water-range` say which values are water, and `--water-layer` which layer. This water is drawn without shading, so noise on a lake does not show.
- **Color:** `--water-color` replaces the light blue of all water. Depths darken from it.
- **Depth:** where the raster holds the depths of the sea, its floor is shaded like the land. In shaded relief, light blue darkens to violet with the depth.
- **No depth:** where the raster has only the surface of the sea, that is one flat color. So noise and the edges of survey tiles do not show in it. The legend says how much of the raster it covers. A sea less than 10 m deep counts as a surface too, but not for `timberline-sea`, which has colors from 2 m down.
- **Slope and aspect** show the sea in that one color, too. `--ocean-mask none` brings out the slopes on the seabed.

```bash
geoglyph render dem.tif --sea-level 2
geoglyph render dem.tif --water-mask lakes.gpkg --water-color 3377BB
geoglyph render dem.tif --water-mask water_bodies.tif --water-values 2 3
geoglyph render dem.tif --water-mask dem.tif --water-range -72.5 -72.4   # a level surface in the model itself
```

The last line made the picture with the water mask: the surface of the Salton Sea is level at 72.47 m below sea level.

#### Depths of the sea

| `shaded-relief` | `--ramp timberline-sea` | `--ramp timberline-ocean` |
|:-:|:-:|:-:|
| <img src="docs/images/deep.webp" alt="Hawaii and the ocean around it" width="250"> | <img src="docs/images/deep_shaded-relief-timberline-sea.webp" alt="Hawaii and the ocean around it in timberline-sea" width="250"> | <img src="docs/images/deep_shaded-relief-timberline-ocean.webp" alt="Hawaii and the ocean around it in timberline-ocean" width="250"> |
| <img src="docs/images/bay.webp" alt="San Francisco Bay" width="250"> | <img src="docs/images/bay_shaded-relief-timberline-sea.webp" alt="San Francisco Bay in timberline-sea" width="250"> | <img src="docs/images/bay_shaded-relief-timberline-ocean.webp" alt="San Francisco Bay in timberline-ocean" width="250"> |

*Hawaii, down to 5,960 m, and San Francisco Bay, down to 115 m. Elevation: NOAA National Centers for Environmental Information, ETOPO 2022 and Continuously Updated DEM (public domain).*

`shaded-relief` lays its colors over the depths in each raster, so an ocean and a shallow bay both show their relief. In the legend the color bar goes on below 0 m, down to the deepest point. Where dry land lies below 0 m too, the sea gets a bar of its own. For tiles that have to match, take colors at fixed depths:

- **Land tiles with coastal bathymetry:** `timberline-sea`. Its blues darken over the first 125 m, where the channels and banks of a coast lie. An open ocean is all dark in it.
- **Global datasets:** `timberline-ocean`. Its blues reach down to 11,000 m, so shelves and trenches both show. A shallow bay is all light in it. `shaded-relief-fixed` uses the same depths.

`sea` and `ocean` are the same blues without the land, for rasters that hold nothing but depths.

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
| [`timberline-dry`](src/geoglyph/ramps/timberline-dry.txt) | ![timberline-dry](docs/images/ramps/timberline-dry.png) | The same at fixed heights, -430 to 2,800 m, with a reddish playa below sea level. |
| [`timberline-sea`](src/geoglyph/ramps/timberline-sea.txt) | ![timberline-sea](docs/images/ramps/timberline-sea.png) | The same heights over the depths of `sea`, -125 to 2,800 m. For land tiles with coastal bathymetry. |
| [`timberline-ocean`](src/geoglyph/ramps/timberline-ocean.txt) | ![timberline-ocean](docs/images/ramps/timberline-ocean.png) | The same heights over the depths of `ocean`, -11,000 to 2,800 m. For global datasets. |
| [`atlas`](src/geoglyph/ramps/atlas.txt) | ![atlas](docs/images/ramps/atlas.png) | Paler, as a quiet base under other layers. |
| [`atlas-dry`](src/geoglyph/ramps/atlas-dry.txt) | ![atlas-dry](docs/images/ramps/atlas-dry.png) | The same at fixed heights, with a reddish playa below sea level. |
| [`alpenglow`](src/geoglyph/ramps/alpenglow.txt) | ![alpenglow](docs/images/ramps/alpenglow.png) | Lighter with every meter. |
| [`alpenglow-dry`](src/geoglyph/ramps/alpenglow-dry.txt) | ![alpenglow-dry](docs/images/ramps/alpenglow-dry.png) | The same at fixed heights, with a reddish playa below sea level. |
| [`steppe`](src/geoglyph/ramps/steppe.txt) | ![steppe](docs/images/ramps/steppe.png) | For dry country: the lowlands are sand. |
| [`steppe-dry`](src/geoglyph/ramps/steppe-dry.txt) | ![steppe-dry](docs/images/ramps/steppe-dry.png) | The same at fixed heights, with a reddish playa below sea level. |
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
| [`grays`](src/geoglyph/ramps/grays.txt) | ![grays](docs/images/ramps/grays.png) | Black to white, for radar, lidar intensity and gray images. |
| **Light to dark** | | |
| [`greens`](src/geoglyph/ramps/greens.txt) | ![greens](docs/images/ramps/greens.png) | By Cynthia Brewer. |
| [`blues`](src/geoglyph/ramps/blues.txt) | ![blues](docs/images/ramps/blues.png) | By Cynthia Brewer. |
| [`purples`](src/geoglyph/ramps/purples.txt) | ![purples](docs/images/ramps/purples.png) | By Cynthia Brewer. |
| [`reds`](src/geoglyph/ramps/reds.txt) | ![reds](docs/images/ramps/reds.png) | By Cynthia Brewer. |
| [`yellow-orange-red`](src/geoglyph/ramps/yellow-orange-red.txt) | ![yellow-orange-red](docs/images/ramps/yellow-orange-red.png) | By Cynthia Brewer. |
| [`canopy`](src/geoglyph/ramps/canopy.txt) | ![canopy](docs/images/ramps/canopy.png) | Height above ground, 0 to 60 m. By Cynthia Brewer. |
| **Diverging** | | |
| [`red-white-blue`](src/geoglyph/ramps/red-white-blue.txt) | ![red-white-blue](docs/images/ramps/red-white-blue.png) | White at 0, for loss and gain or too low and too high. By Cynthia Brewer. |
| [`purple-white-green`](src/geoglyph/ramps/purple-white-green.txt) | ![purple-white-green](docs/images/ramps/purple-white-green.png) | The same in other colors. By Cynthia Brewer. |
| [`red-yellow-green`](src/geoglyph/ramps/red-yellow-green.txt) | ![red-yellow-green](docs/images/ramps/red-yellow-green.png) | From poor to good, over the whole range of the values. By Cynthia Brewer. |
| [`ndvi`](src/geoglyph/ramps/ndvi.txt) | ![ndvi](docs/images/ramps/ndvi.png) | The vegetation index NDVI, -1 to 1, with white at 0. After Cynthia Brewer. |
| **Special** | | |
| [`slope`](src/geoglyph/ramps/slope.txt) | ![slope](docs/images/ramps/slope.png) | Slope, 0 to 40 degrees. By Cynthia Brewer. |
| [`sea`](src/geoglyph/ramps/sea.txt) | ![sea](docs/images/ramps/sea.png) | Depth of coastal water, 125 to 0 m. For land tiles with bays and channels. |
| [`ocean`](src/geoglyph/ramps/ocean.txt) | ![ocean](docs/images/ramps/ocean.png) | The same blues, 11,000 to 0 m. For global datasets. The default for the sea. |
| [`compass`](src/geoglyph/ramps/compass.txt) | ![compass](docs/images/ramps/compass.png) | Closes in a circle, for directions and phases. The default for aspect. After Brewer and Marlow (1993). |

Each name links to its color table: a value and its red, green and blue on every line.

|  |  |  |  |
|:-:|:-:|:-:|:-:|
| <img src="docs/images/coast_shaded-relief-atlas.webp" alt="atlas" width="215"> | <img src="docs/images/coast_shaded-relief-alpenglow.webp" alt="alpenglow" width="215"> | <img src="docs/images/coast_shaded-relief-steppe.webp" alt="steppe" width="215"> | <img src="docs/images/coast_shaded-relief-elevation.webp" alt="elevation" width="215"> |
| `atlas` | `alpenglow` | `steppe` | `elevation` |
| <img src="docs/images/coast_shaded-relief-turbo.webp" alt="turbo" width="215"> | <img src="docs/images/coast_shaded-relief-tol-rainbow.webp" alt="tol-rainbow" width="215"> | <img src="docs/images/coast_shaded-relief-viridis.webp" alt="viridis" width="215"> | <img src="docs/images/coast_shaded-relief-magma.webp" alt="magma" width="215"> |
| `turbo` | `tol-rainbow` | `viridis` | `magma` |
| <img src="docs/images/valley_shaded-relief-fixed.webp" alt="timberline-dry" width="215"> | <img src="docs/images/valley_shaded-relief-fixed-atlas-dry.webp" alt="atlas-dry" width="215"> | <img src="docs/images/valley_shaded-relief-fixed-alpenglow-dry.webp" alt="alpenglow-dry" width="215"> | <img src="docs/images/valley_shaded-relief-fixed-steppe-dry.webp" alt="steppe-dry" width="215"> |
| `timberline-dry` | `atlas-dry` | `alpenglow-dry` | `steppe-dry` |

The last row shows Death Valley, whose floor lies up to 86 m below sea level.

- **For shaded relief, light ramps work best.** Shading hardly shows on dark colors, such as the low ends of `turbo`, `viridis`, `magma` and `batlow`. Those are at their best without shading.
- **For readers who cannot tell red from green,** take `alpenglow`, `alpenglow-dry`, `prism` or any ramp in the groups dark to light, light to dark and diverging, except `red-yellow-green`. `turbo` and `tol-rainbow` work too. In the other land ramps some greens and browns look alike to them.
- **The ramps that end in `-dry`, `-sea` and `-ocean`** keep the same color for the same height in every raster. Those with a sea color land and water in one ramp, which is what other programs need. They go by height alone, so dry land below sea level comes out blue.
- **The diverging ramps with white in the middle** reach equally far to both sides of 0, so equal losses and gains look equally strong. `--range -5 10` stretches each side on its own. `red-yellow-green` runs from the lowest value to the highest, which suits scores and percentages. `--range -5 5` puts its yellow at 0.

### Ramps in other programs

The folder [color-ramps](color-ramps/README.md) holds every ramp for QGIS, ArcGIS Pro and GMT. `geoglyph ramps` writes the same formats, also for ramps of your own:

```bash
geoglyph ramps -o ramps.xml                               # all of them, for the style manager of QGIS
geoglyph ramps timberline my_colors.txt -o ramps.stylx    # some of them, for ArcGIS Pro
```

### Colors of your own

- **From the raster:** a color table or attribute table in the file is used as it is.
- **From a file:** `--ramp` for measures and `--palette` for classes. Both read `gdaldem` color files, QGIS styles (`.qml`), ArcGIS `.clr` files, GMT palettes (`.cpt`), Geosoft tables (`.tbl`), and text with `code,name,#RRGGBB` on each line. Classes without a color get one that stands apart from the others. In a color file, the line `# center: 0` keeps the middle color of a ramp at 0, and `# sea: 0` says that the colors up to 0 m are those of the sea.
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
short = "gentle"             # in names: dem_gentle.png, and the layer "Gentle: dem"
ramp = [[0, "#FFFFFF"], [5, "#FDAE61"], [10, "#D7191C"]]
discrete = true              # does not blend them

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

**Names** tell what a picture shows and not how it was drawn: `dem_relief.png`, `dem_slope.png`. So a new picture takes the place of the last one, also with other colors or options. A warning names what stays beside it from before, such as a legend. Only variants that are drawn together keep the full names of their styles and ramps, such as `dem_shaded-relief.png` and `dem_shaded-relief-prism.png`. A mask or other raster drawn in one style of its own keeps its plain name. Layers in a KML begin with what they show, as in `Relief: dem`, so a narrow list of layers still tells them apart.

Both names take words of your own:

```bash
geoglyph render dem.tif --name coast                        # coast.png, layer "Relief: coast"
geoglyph render dem.tif --style shaded-relief=SR slope=SL   # dem_SR.png, layer "SR: dem", and dem_SL.png
```

Styles in `--terrain` and `--rule` take such a word too, and a style pack can set one with `short`.

`--sidecar` changes the sidecar: `kml`, `kmz` (one file with the picture inside), `aux` (`.aux.xml`), `world`, or `none`. `--legend` adds the legend as a PNG:

<img src="docs/images/legend_shaded-relief.png" alt="Legend for shaded relief" width="134"> <img src="docs/images/legend_slope.png" alt="Legend for slope" width="122"> <img src="docs/images/legend_aspect.png" alt="Legend for aspect" width="194"> <img src="docs/images/legend_deep.png" alt="Legend for shaded relief with depths" width="134">

- **GDAL reads the KML** of a single picture as a georeferenced raster.
- **Projected rasters:** a KML can only place a box and turn it. Geoglyph finds the box and the rotation that fit best, and warns if the picture ends up more than 1.5 pixels off. GDAL ignores the rotation, so an `.aux.xml` with the exact position comes along where that matters.
- **Around a pole, and for most world maps,** no KML fits. The picture then gets an `.aux.xml` instead.
- **Colors in a basemap:** blended colors and shading are stored as JPEG inside the GeoTIFF. That saves about four fifths of the space and changes colors less than the eye can see. Directions, classes, and discrete colors without shading are stored exactly.
- **The balloon fits ArcGIS Earth,** which shows it in a window of 300 x 420 pixels, whatever the KML says. Long lists of classes, of discrete colors or of your own lines scroll there, but only down. *Settings > General > Auto-fit popup to content* lets the window grow with them. In ArcGIS Pro, right-click the layer in the *Contents* pane and choose *Show Pop-up*.
- **Classification:** `--classification` puts a banner at the top and the bottom of the balloon. Without it there is none. Geoglyph never assumes a marking.

## How it is computed

- **Nothing is reprojected.** Pictures keep the extent of their source, with no blank corners. Slopes are measured on the source grid with the true distance between posts on the ellipsoid.
- **It matches `gdaldem` on projected rasters:** hillshade within 1 gray level, slope within 0.01 degrees, and aspect within 0.15 degrees wherever the ground is steeper than 0.1 degrees. On latitude/longitude rasters `gdaldem` (3.13) works out aspect as if columns were as far apart as rows. At 60 degrees north a slope that faces northeast then comes out as 27 degrees instead of 45. Geoglyph gives 45.
- **Pixels are square on the ground,** so a one-degree tile gets narrower toward the poles.
- **Shading and slope** are worked out at full resolution and then averaged. Averaging the heights first would flatten the slopes.
- **Shading is exaggerated by scale,** with Esri's adjusted z-factor: 1 + 0.024 x (pixel size in meters)^0.664. Heights count 1.2 times at pixels of 30 m, and 1.6 times when a one-degree tile is drawn at 800 pixels. Without that, small pictures of large areas look flat. `--z-factor` sets a number of your own.
- **At small scales,** where that factor is above 2 and pixels are larger than 275 m, shading is worked out from averaged heights, as a GIS does on the screen. Exaggerated that much, the slopes between single posts would turn mountains dark gray.
- **Aspect** is worked out from averaged heights, because the direction of single posts is mostly noise at preview size. Directions themselves are never averaged. The mean of 350 and 10 degrees would be south. `derive_at = "source"` in a style works them out at full resolution and shows the nearest one.
- **Nearly level ground** has no direction that means anything, so aspect fades to white there. The color is at its full strength from 3 degrees up and gets paler below. Slopes count as steep as the shading shows them, so the white follows the scale.
- **Classes** are never averaged. Every pixel shows the class at its center, or with `mode` the most frequent one, in its exact color.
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
