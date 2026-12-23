# Color ramps for other programs

The built-in color ramps of Geoglyph in the formats of other programs. The originals are the tables in [src/geoglyph/ramps](../src/geoglyph/ramps), and [the README](../README.md#color-ramps) shows what each looks like.

| Program | Files | How to load them |
|---|---|---|
| QGIS | [`qgis/geoglyph.xml`](qgis/geoglyph.xml), all ramps | Settings > Style Manager > Import/Export > Import Item(s). After that they are under All Color Ramps in the menu of every color ramp. Tick Add to favorites while importing, and they are in the menu itself. |
| QGIS | [`qgis/*.qml`](qgis), ramps with fixed values | In the properties of the layer: Style > Load Style. This sets the values along with the colors. |
| ArcGIS Pro | [`arcgis-pro/geoglyph.stylx`](arcgis-pro/geoglyph.stylx), all ramps | Insert tab > Styles group > Add > Add Style. If Pro offers to upgrade the style, you can accept or decline. Without the upgrade it is read-only. |
| GMT | [`gmt/*.cpt`](gmt) | `gmt makecpt -Cprism.cpt -T0/1500 > heights.cpt` |
| GDAL | [the originals](../src/geoglyph/ramps) | `gdaldem color-relief dem.tif prism.txt colored.tif` |

- **Fixed values:** the ramps that end in `-dry`, `-sea` and `-ocean`, and `sea`, `ocean`, `canopy`, `ndvi` and `slope` belong to certain values. In the libraries for QGIS and ArcGIS Pro these are part of the name, as in `timberline-dry (-430 to 2800)`. Enter them as the minimum and the maximum of the layer.
- **Diverging:** `red-white-blue` and `purple-white-green` have white in the middle, and `red-yellow-green` has yellow. To put it at 0, set a minimum and a maximum that are equally far from 0. In GMT, the two with white also take `+h`: `gmt makecpt -Cred-white-blue.cpt+h -T-5/10 > change.cpt`.
- **Your own ramps:** `geoglyph ramps my_colors.txt -o my_colors.stylx` writes them in the same formats. The ending of the file name decides which.

Some of the colors come from others. [NOTICE](../NOTICE) lists them with their licenses.

These files are written by `tools/build_color_ramps.py`.
