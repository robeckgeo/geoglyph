# Changelog

This project follows [semantic versioning](https://semver.org/).

## 0.1.1 (2026-12-23)

New options:

- `--discrete` turns off the blending of colors, for every ramp. Each value takes the color of the nearest number in the legend, and the legend shows the colors as blocks. It takes the place of `--steps`, which only worked together with `--ramp`.
- `--resampling` says how posts become pixels: `bilinear` as before, `nearest`, `cubic`, `lanczos` or `average`. It goes for the overviews of basemaps too, which were made with `average` before.
- `--resampling mode` shows classes by the most frequent one in each pixel, where the default takes the one at its center.

New looks:

- Aspect blends around its color wheel, and so does the wheel in the legend. `--discrete` gives the eight directions of 0.1.0. A style of your own that lists classes for aspect needs a ramp now.
- Aspect fades to white where the ground is nearly level, at every scale. Plains no longer look like rough country.
- Slope and aspect show the sea and water of your own, as the other styles do.
- The floor of the sea is shaded like the land. In `hillshade` only its dark sides showed before, like loose marks on the water.
- A sea without depths is one flat color. The noise of its surface showed before.
- The legend shows the depths of the sea as a color bar, which goes on below that of the land. Where dry land lies below 0 m too, it is a second bar. The entry for the sea with its share is only there where the sea is drawn in one color.
- Shading follows the size of the pixels in the picture, not in the raster, as Esri's adjusted z-factor is meant to. Previews of large areas have more contrast. Where pixels are larger than 275 m, shading is worked out from averaged heights, so mountains do not turn dark. Basemaps stay as they were.
- Dry land below sea level fades from the green at 0 m into the reddish clay of a playa, the bed of a dry lake. There is no line at 0 m any more. The stretched land colors have it too, where more than a hundredth of the land lies deeper than 10 m below the sea.
- The bar in a legend image blends as smoothly as the picture.
- The style `shaded-relief-bathy` is now called `shaded-relief-ocean`, to match the ramp `timberline-ocean`.

Ramps:

- `timberline-2800` is now called `timberline-dry`. New beside it are `atlas-dry`, `alpenglow-dry` and `steppe-dry`, with the same heights and the same playa.
- `timberline-ocean` and `timberline-sea` hold the colors of the land and of the sea in one ramp: the first for global datasets, the second for land tiles with coastal bathymetry.
- `sea` has the blues of `ocean` now, for depths down to 125 m.
- New: `ndvi`, `red-yellow-green`, `purples` and `yellow-orange-red`.
- In a color file of your own, `# sea: 0` says that the colors up to 0 m are those of the sea.
- The README calls the ramps with two sides "Diverging", and those of one color, now joined by `yellow-orange-red`, "Light to dark".

Fixed:

- Discrete colors without shading keep their exact values in basemaps and in WEBP. JPEG blurred them.
- The lowest number of the land in a legend no longer says "and below" because of the depths of the sea.
- Legends label a ramp at round numbers where the values of its colors would come out rounded, and write no more decimals than they need. Tiny values appear as 2.5e-09 and no longer as 0.000000.
- A PROJ database of another program, as in a conda environment that is not activated, is reported in one line for basemaps too.
- The ramps for QGIS and ArcGIS Pro keep more digits, so that a sharp change of color stays where it belongs.

## 0.1.0 (2026-12-22)

First version.

- Previews (800 pixels by default) and full-resolution basemaps from any single-band georeferenced raster.
- Styles for elevation models: shaded relief, hillshade, slope and aspect, in several variants.
- Styles for heights above ground, for measures and for classes, and for the public layers of the Copernicus DEM and ESA WorldCover.
- Twenty-four color ramps to choose from by name, each with its color table: for land, rainbows, dark to light, one color, two sides around 0, the depth of the sea, and directions.
- The ramps in the formats of QGIS, ArcGIS Pro and GMT, and a command that writes them.
- Styles of your own from a raster's color table, color files (`gdaldem`, GMT, Geosoft, ArcGIS), QGIS styles, TOML files or Python.
- PNG, JPEG, WEBP, GeoTIFF and cloud-optimized GeoTIFF, with a KML, KMZ, `.aux.xml` or world file.
- KML balloons with legend, facts and an optional classification banner.
- One KML for a whole folder of rasters.
- A built-in mask of the world's oceans, so that dry land below sea level is not drawn as sea, and a sea level to choose.
- A sea colored by its depth where a raster holds depths, in shallow bays as well as in deep oceans.
- Water of your own from polygons or a raster, drawn flat and in a color of your choice.
