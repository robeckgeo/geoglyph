#!/usr/bin/env python3
"""Write the built-in color ramps for other programs, into the color-ramps folder.

Usage:
    python tools/build_color_ramps.py

The tables in src/geoglyph/ramps are the originals. Run this after changing one. A test fails if it was forgotten.
"""

from pathlib import Path

import geoglyph

FOLDER = Path(__file__).parents[1] / "color-ramps"


def build(folder: Path) -> list[Path]:
    """Writes every file into a folder and returns their paths."""
    ramps = geoglyph.built_in_ramps()
    files = {folder / "qgis" / "geoglyph.xml": ramps, folder / "arcgis-pro" / "geoglyph.stylx": ramps}
    for name, ramp in ramps.items():
        files[folder / "gmt" / f"{name}.cpt"] = {name: ramp}
        if not ramp.relative:
            files[folder / "qgis" / f"{name}.qml"] = {name: ramp}
    for file, chosen in files.items():
        file.parent.mkdir(parents=True, exist_ok=True)
        geoglyph.write_ramps(chosen, file)
    return list(files)


if __name__ == "__main__":
    done = build(FOLDER)
    print("Wrote", *(file.relative_to(FOLDER) for file in done))
    for file in set(FOLDER.glob("*/*")) - set(done):  # of ramps that are gone
        print("Removed", file.relative_to(FOLDER))
        file.unlink()
