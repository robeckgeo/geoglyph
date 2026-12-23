"""The legend as a PNG, for a map or a report. The only part of the package that needs Pillow."""

from __future__ import annotations

import math
import os
import textwrap
from pathlib import Path

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

from .legend import COMPASS_LETTERS, Legend

INK, FAINT, PAPER = "#222222", "#777777", "#FFFFFF"
MARGIN, ROW, LINE, SWATCH = 12, 20, 14, 30


def draw_legend(legend: Legend, path: Path, scale: int = 2) -> None:
    """Draws a legend on white.

    Args:
        legend: What to draw.
        path: The PNG to write.
        scale: Pixels for each point of the layout. 2 stays sharp in print.
    """
    text, small = (ImageFont.load_default(size * scale) for size in (12, 11))
    s = scale

    def width(string: str, font=text) -> float:
        return font.getlength(string) / s

    labels = [cell.label for cell in legend.bar if cell.label]
    names = [entry.name + ("" if entry.color else " (clear)") for entry in legend.entries]
    percents = [entry.percent for entry in legend.entries]
    notes = textwrap.wrap(legend.note, 30)
    wheel = 170 if legend.compass else 0
    cell = legend.cell_height
    bar = cell * len(legend.bar) + 8 if legend.bar else 0
    row = SWATCH + 8 + max(map(width, names), default=0) + 14 + max(map(width, percents), default=0)
    inner = max(
        width(legend.title),
        max((width(line, small) for line in notes), default=0),
        SWATCH + 8 + max((width(label) for label in labels), default=0),
        row,
        wheel,
    )
    height = MARGIN + (ROW if legend.title else 0) + bar + (6 if bar and names else 0) + ROW * len(names) + wheel
    height += LINE * len(notes) + (ROW - LINE if notes else 0) + MARGIN
    image = Image.new("RGB", (int((inner + 2 * MARGIN) * s), int(height * s)), PAPER)
    draw = ImageDraw.Draw(image)
    y = MARGIN

    if legend.title:
        draw.text((MARGIN * s, y * s), legend.title, fill=INK, font=text)
        y += ROW
    if legend.bar:
        blocks = legend.step == 1
        colors = np.array([ImageColor.getrgb(part.color) for part in legend.bar])
        strip = np.repeat(colors, cell * s, axis=0) if blocks else _blended(colors, cell * s)
        strip = np.repeat(strip[:, None], SWATCH * s, axis=1).astype(np.uint8)
        image.paste(Image.fromarray(strip), (MARGIN * s, (y + 4) * s))
        for i, label in enumerate(part.label for part in legend.bar):
            top = y + 4 + cell * i
            if blocks and i:  # a line between them
                draw.line((MARGIN * s, top * s, (MARGIN + SWATCH) * s, top * s), fill=PAPER, width=s // 2)
            if label:
                middle = (top + cell / 2) * s
                draw.line(((MARGIN + SWATCH) * s, middle, (MARGIN + SWATCH + 4) * s, middle), fill=INK, width=s // 2)
                draw.text(((MARGIN + SWATCH + 8) * s, middle), label, fill=INK, font=text, anchor="lm")
        ends = y + 4, y + 4 + cell * len(legend.bar)
        draw.rectangle((MARGIN * s, ends[0] * s, (MARGIN + SWATCH) * s, ends[1] * s), outline="#999999")
        y += bar + (6 if names else 0)
    for entry, name in zip(legend.entries, names):
        frame = (MARGIN * s, (y + 3) * s, (MARGIN + SWATCH) * s, (y + ROW - 3) * s)
        draw.rectangle(frame, fill=entry.color or PAPER, outline="#999999")
        if not entry.color:
            draw.line((frame[0], frame[3], frame[2], frame[1]), fill="#999999")
        middle = (y + ROW / 2) * s
        draw.text(((MARGIN + SWATCH + 8) * s, middle), name, fill=INK, font=text, anchor="lm")
        draw.text(((MARGIN + row) * s, middle), entry.percent, fill=FAINT, font=text, anchor="rm")
        y += ROW
    if legend.compass:
        _draw_wheel(draw, legend.compass, (MARGIN + inner / 2) * s, (y + wheel / 2) * s, 58 * s, text, small)
        y += wheel
    for i, line in enumerate(notes):
        draw.text((MARGIN * s, (y + LINE * i) * s), line, fill=INK, font=small)

    part = path.with_name(f".{path.name}.part")
    image.save(part, "PNG", optimize=True)
    os.replace(part, path)


def _blended(colors: np.ndarray, each: int) -> np.ndarray:
    """A color for every pixel down a bar whose cells are `each` pixels high. The cells keep theirs in the middle."""
    at = (np.arange(len(colors) * each) + 0.5) / each - 0.5
    return np.stack([np.interp(at, np.arange(len(colors)), part) for part in colors.T], axis=1).round()


def _draw_wheel(draw: ImageDraw.ImageDraw, colors: tuple[str, ...], x: float, y: float, r: float, font, small) -> None:
    """Directions as a wheel, north up, with level ground in the middle."""
    box, each = (x - r, y - r, x + r, y + r), 360 / len(colors)
    apart = PAPER if len(colors) == len(COMPASS_LETTERS) else None  # blended colors touch
    for i, color in enumerate(colors):
        draw.pieslice(box, each * (i - 0.5) - 90, each * (i + 0.5) - 90, fill=color, outline=apart)
    for i, letters in enumerate(COMPASS_LETTERS):
        away = math.radians(45 * i)
        spot = x + 1.22 * r * math.sin(away), y - 1.22 * r * math.cos(away)
        draw.text(spot, letters, fill=INK, font=font, anchor="mm")
    hub = 0.36 * r
    draw.ellipse((x - hub, y - hub, x + hub, y + hub), fill=PAPER, outline="#999999")
    draw.text((x, y), "level", fill=INK, font=small, anchor="mm")
