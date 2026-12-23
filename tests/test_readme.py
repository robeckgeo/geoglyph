"""The README is checked too: its commands, its code, its styles and its pictures."""

import ast
import re
import shlex
from pathlib import Path

import pytest

from geoglyph import built_in_ramps, built_in_styles, load_pack
from geoglyph.cli import _parser

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def blocks(language):
    return re.findall(rf"```{language}\n(.*?)```", README, re.S)


def commands():
    lines = [line for block in blocks("bash") for line in block.splitlines()]
    return [shlex.split(line, comments=True) for line in lines if line.startswith("geoglyph ")]


@pytest.mark.parametrize("words", commands(), ids=" ".join)
def test_commands_are_valid(words):
    args = _parser().parse_args(words[1:])
    assert {name.partition("=")[0] for name in getattr(args, "style", None) or []} <= set(built_in_styles())


def test_the_pack_can_be_loaded(tmp_path):
    (toml,) = blocks("toml")
    (tmp_path / "readme.toml").write_text(toml, encoding="utf-8")
    assert len(load_pack(tmp_path / "readme.toml")) == 4


def test_the_python_code_names_real_things():
    import geoglyph

    (code,) = blocks("python")
    used = {n.attr for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Attribute)}
    assert used == {"render", "Style", "categorical", "render_collection"}
    assert all(hasattr(geoglyph, name) or hasattr(geoglyph.Style, name) for name in used)


def test_every_style_is_listed():
    table = README.split("## Styles")[1].split("###")[0]
    listed = set(re.findall(r"`([a-z-]+)`", table))
    listed |= {f"copernicus{name}" for name in listed if name.startswith("-")}
    assert set(built_in_styles()) <= listed


def test_every_ramp_is_listed_with_its_picture_and_its_table():
    table = README.split("### Color ramps")[1].split("\n#")[0]
    for name in built_in_ramps():
        assert f"[`{name}`](src/geoglyph/ramps/{name}.txt) | ![{name}](docs/images/ramps/{name}.png) |" in table, name


@pytest.mark.parametrize("folder", ["", "color-ramps"])
def test_pictures_and_files_exist(folder):
    text = (ROOT / folder / "README.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\((?!http)([^)#]+)(?:#[^)]*)?\)", text) + re.findall(r'src="([^"]+)"', text)
    assert len(links) > 5
    assert not [link for link in links if not (ROOT / folder / link).exists()]


def test_text_is_plain():
    """Code stays ASCII, and nothing has an em dash. Licenses keep the names of their authors as they are."""
    kinds = {".py", ".toml", ".txt", ".j2", ".yml", ".md"}
    files = [f for f in ROOT.rglob("*") if f.suffix in kinds and not {".git", "build"} & set(f.parts)]
    assert len(files) > 40
    for file in files:
        text = file.read_text(encoding="utf-8")
        assert chr(0x2014) not in text, file
        assert file.suffix == ".md" or "LICENSES" in file.parts or text.isascii(), file
