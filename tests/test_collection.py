import xml.etree.ElementTree as ElementTree
import zipfile

import numpy as np
import pytest

from geoglyph import GeoglyphError, Style, render_collection

KML = "{http://www.opengis.net/kml/2.2}"


@pytest.fixture
def bundle(make_raster, hills, tmp_path):
    """A finished tile with masks in a folder of their own, a second tile, and a file that is broken."""
    codes = np.random.default_rng(1).integers(0, 4, (120, 100)).astype(np.uint8)
    make_raster(hills(), "bundle/N48W123/N48W123_DTM.tif", west=-123, north=49)
    make_raster(codes, "bundle/N48W123/AUX/N48W123_WBM.tif", west=-123, north=49)
    make_raster(codes, "bundle/N48W123/AUX/N48W123_SRC.tif", west=-123, north=49)
    make_raster(hills(), "bundle/N48W122/N48W122_DTM.tif", west=-122, north=49)
    (tmp_path / "bundle" / "broken.tif").write_text("not a raster")
    (tmp_path / "bundle" / "notes.txt").write_text("not a raster either")
    return tmp_path / "bundle"


def test_a_whole_folder(bundle, caplog):
    sources = Style.categorical("sources", {2: ("Radar", "#006400")}, transparent=[0])
    rules = {"*_SRC.tif": sources, "*_DTM.tif": ["shaded-relief", "slope"]}
    result = render_collection(bundle, styles=rules, size=30)
    names = sorted(str(d.image.relative_to(bundle / "PREVIEW").as_posix()) for d in result.renderings)
    assert names == [
        "N48W122/N48W122_DTM_relief.png", "N48W122/N48W122_DTM_slope.png", "N48W123/AUX/N48W123_SRC.png",
        "N48W123/AUX/N48W123_WBM.png", "N48W123/N48W123_DTM_relief.png", "N48W123/N48W123_DTM_slope.png",
    ]  # fmt: skip
    assert [file.name for file in result.failures] == ["broken.tif"]
    assert "broken.tif" in caplog.text

    root = ElementTree.parse(result.kml).getroot()
    assert result.kml == bundle / "PREVIEW" / "bundle.kml"
    links = [e.text for e in root.iter(f"{KML}href")]
    assert sorted(links) == names and all((result.kml.parent / link).is_file() for link in links)
    names = [e.find(f"{KML}name").text for tag in ("Document", "Folder") for e in root.iter(KML + tag)]
    assert names == ["bundle", "N48W122", "N48W123", "AUX"]
    layers = [e.find(f"{KML}name").text for e in root.iter(f"{KML}GroundOverlay")]
    assert layers[:2] == ["Relief: N48W122_DTM", "Slope: N48W122_DTM"] and "Sources: N48W123_SRC" in layers

    again = render_collection(bundle, styles=rules, size=30)
    assert len(again.renderings) == len(result.renderings)  # the results of the first run are not drawn


def test_files_can_be_left_out(bundle, tmp_path):
    result = render_collection(bundle, styles={"*_DTM*": None, "broken*": None}, size=20, out_dir=tmp_path / "out")
    assert [d.image.name for d in result.renderings] == ["N48W123_SRC.png", "N48W123_WBM.png"]
    assert not result.failures
    flat = render_collection(bundle / "N48W123", recursive=False, size=20, out_dir=tmp_path / "flat")
    assert [d.image.name for d in flat.renderings] == ["N48W123_DTM_relief.png"]


def test_a_word_for_heights_leaves_masks_alone(bundle, tmp_path):
    result = render_collection(
        bundle / "N48W123", terrain=["shaded-relief=SR", "slope"], size=20, out_dir=tmp_path / "out"
    )
    names = {d.image.name: d.layer.name for d in result.renderings}
    assert names == {
        "N48W123_DTM_SR.png": "SR: N48W123_DTM", "N48W123_DTM_slope.png": "Slope: N48W123_DTM",
        "N48W123_SRC.png": "Classes: N48W123_SRC", "N48W123_WBM.png": "Classes: N48W123_WBM",
    }  # fmt: skip


def test_rasters_of_one_place_share_a_folder_named_after_them(make_raster, hills, tmp_path):
    for place, west in ("N48W123", -123), ("N48W122", -122):
        make_raster(hills(), f"in/{place}_DTM.tif", west=west, north=49)
        make_raster(hills(), f"in/{place}_DSM.tif", west=west, north=49)
    root = ElementTree.parse(render_collection(tmp_path / "in", terrain=["slope"], size=20).kml).getroot()
    assert [e.find(f"{KML}name").text for e in root.iter(f"{KML}Folder")] == ["N48W122_D", "N48W123_D"]


def test_rasters_that_differ_in_their_extension_only(make_raster, hills, tmp_path):
    make_raster(hills(), "in/dem.tif")
    make_raster(hills(seed=2), "in/dem.img")  # GDAL looks at what is inside
    make_raster(hills(), "in/other.tif")
    result = render_collection(tmp_path / "in", terrain=["hillshade", "slope"], size=20)
    names = [d.image.name for d in result.renderings]
    assert names == [
        "dem_img_hillshade.png", "dem_img_slope.png", "dem_tif_hillshade.png", "dem_tif_slope.png",
        "other_hillshade.png", "other_slope.png",
    ]  # fmt: skip


def test_a_raster_named_like_the_picture_of_another(make_raster, hills, tmp_path):
    make_raster(hills(), "in/DEM.tif")
    make_raster(hills(), "in/dem_SLOPE.tif")  # Windows takes small and large letters for the same
    result = render_collection(tmp_path / "in", styles={"dem_*": "continuous", "*": ["slope", "aspect"]}, size=20)
    names = {d.image.name: d.layer.name for d in result.renderings}
    assert names == {
        "DEM_slope.png": "Slope: DEM",
        "DEM_aspect.png": "Aspect: DEM",
        "dem_SLOPE_tif.png": "Values: dem_SLOPE_tif",
    }


def test_a_name_that_is_no_file_name(make_raster, hills, tmp_path):
    make_raster(hills(), "in/dem.tif")
    result = render_collection(tmp_path / "in", name="Coast 1/2", size=20)
    assert result.kml.name == "Coast 1_2.kml" and "<name>Coast 1/2</name>" in result.kml.read_text()


def test_everything_in_one_kmz(bundle, tmp_path):
    result = render_collection(bundle, styles={"broken*": None}, size=20, out_dir=tmp_path / "out", sidecar="kmz")
    assert result.kml.name == "bundle.kmz"
    with zipfile.ZipFile(result.kml) as archive:
        inside = set(archive.namelist())
        root = ElementTree.fromstring(archive.read("doc.kml"))
    assert {e.text for e in root.iter(f"{KML}href")} == inside - {"doc.kml"}


def test_geotiffs_come_without_a_kml(bundle, tmp_path):
    result = render_collection(bundle, styles={"broken*": None}, basemap=True, out_dir=tmp_path / "out")
    assert result.kml is None and len(result.renderings) == 4


def test_folders_with_nothing_to_draw(tmp_path):
    with pytest.raises(GeoglyphError, match="no rasters"):
        render_collection(tmp_path)
    with pytest.raises(GeoglyphError, match="not a folder"):
        render_collection(tmp_path / "missing")
