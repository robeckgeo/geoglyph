"""The legend as a PNG, for a map or a report. The only part of the package that needs Pillow."""

from __future__ import annotations

import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .color import parse_color
from .legend import COMPASS, COMPASS_LETTERS, Legend

INK, FAINT, PAPER = "#222222", "#777777", "#FFFFFF"
MARGIN, ROW, SWATCH = 12, 20, 30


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
    wheel = 170 if legend.compass else 0
    bar = (len(legend.bar) - 1) * 6 + 14 if legend.bar else 0
    inner = max(
        width(legend.title),
        width(legend.note, small),
        SWATCH + 8 + max((width(label) for label in labels), default=0),
        SWATCH + 8 + max(map(width, names), default=0) + 14 + max(map(width, percents), default=0),
        wheel,
    )
    height = MARGIN + (ROW if legend.title else 0) + bar + (6 if bar and names else 0) + ROW * len(names) + wheel
    height += (ROW if legend.note else 0) + MARGIN
    image = Image.new("RGB", (int((inner + 2 * MARGIN) * s), int(height * s)), PAPER)
    draw = ImageDraw.Draw(image)
    right, y = MARGIN + inner, MARGIN

    if legend.title:
        draw.text((MARGIN * s, y * s), legend.title, fill=INK, font=text)
        y += ROW
    if legend.bar:
        for i, cell in enumerate(legend.bar):
            top = y + 7 + 6 * i - 3
            draw.rectangle((MARGIN * s, top * s, (MARGIN + SWATCH) * s, (top + 6) * s - 1), fill=cell.color)
            if cell.label:
                middle = (top + 3) * s
                draw.line(((MARGIN + SWATCH) * s, middle, (MARGIN + SWATCH + 4) * s, middle), fill=INK, width=s // 2)
                draw.text(((MARGIN + SWATCH + 8) * s, middle), cell.label, fill=INK, font=text, anchor="lm")
        ends = y + 4, y + 4 + 6 * len(legend.bar)
        draw.rectangle((MARGIN * s, ends[0] * s, (MARGIN + SWATCH) * s, ends[1] * s), outline="#999999")
        y += bar + (6 if names else 0)
    for entry, name in zip(legend.entries, names):
        frame = (MARGIN * s, (y + 3) * s, (MARGIN + SWATCH) * s, (y + ROW - 3) * s)
        draw.rectangle(frame, fill=entry.color or PAPER, outline="#999999")
        if not entry.color:
            draw.line((frame[0], frame[3], frame[2], frame[1]), fill="#999999")
        middle = (y + ROW / 2) * s
        draw.text(((MARGIN + SWATCH + 8) * s, middle), name, fill=INK, font=text, anchor="lm")
        draw.text((right * s, middle), entry.percent, fill=FAINT, font=text, anchor="rm")
        y += ROW
    if legend.compass:
        _draw_wheel(draw, legend.compass, (MARGIN + inner / 2) * s, (y + wheel / 2) * s, 58 * s, text, small)
        y += wheel
    if legend.note:
        draw.text((MARGIN * s, y * s), legend.note, fill=INK, font=small)

    part = path.with_name(f".{path.name}.part")
    image.save(part, "PNG", optimize=True)
    os.replace(part, path)


def _draw_wheel(draw: ImageDraw.ImageDraw, colors: tuple[str, ...], x: float, y: float, r: float, font, small) -> None:
    """Directions as a wheel, north up, with level ground in the middle."""
    box = (x - r, y - r, x + r, y + r)
    for direction, color, letters in zip(COMPASS, colors, COMPASS_LETTERS):
        if direction is None:
            continue
        draw.pieslice(box, direction - 90 - 22.5, direction - 90 + 22.5, fill=color or PAPER, outline=PAPER)
        away = math.radians(direction)
        spot = x + 1.22 * r * math.sin(away), y - 1.22 * r * math.cos(away)
        draw.text(spot, letters, fill=INK, font=font, anchor="mm")
    hub = 0.36 * r
    level = colors[4] or PAPER
    draw.ellipse((x - hub, y - hub, x + hub, y + hub), fill=level, outline="#999999")
    red, green, blue, _ = parse_color(level)
    draw.text((x, y), "level", fill=INK if red + green + blue > 380 else PAPER, font=small, anchor="mm")
