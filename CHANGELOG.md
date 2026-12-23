# Changelog

This project follows [semantic versioning](https://semver.org/).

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
