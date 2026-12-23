"""Which values a legend names, and how numbers are written for people."""

from __future__ import annotations

import math
from collections.abc import Sequence

#: A ramp with more stops than this is labeled at round numbers instead.
MAX_LABELS = 22
#: Two stops closer than this share of the ramp are one place, where the color jumps.
ONE_PLACE = 1e-5
#: Numbers that are all smaller than this are written with a power of ten where they need it, as in 2.5e-09.
TINY = 0.001


def places(values: Sequence[float]) -> list[float]:
    """The values where the colors of a ramp stand, with those that differ by next to nothing taken as one."""
    near = ONE_PLACE * (values[-1] - values[0])
    return [v for i, v in enumerate(values) if i == 0 or v - values[i - 1] > near]


def one_by_one(values: Sequence[float]) -> list[str]:
    """A label for each color of a ramp. Where the color jumps, the upper of the two says that it starts there."""
    named = places(values)
    texts = []
    for i, value in enumerate(values):
        jumps = i > 0 and value - values[i - 1] <= ONE_PLACE * (values[-1] - values[0])
        texts.append(f"above {texts[-1]}" if jumps else number(value, named))
    return texts


def can_be_labeled(values: Sequence[float]) -> bool:
    """Whether labels at these values are few enough, and exact as they are written."""
    exact = (math.isclose(float(number(v, values).replace(",", "")), v, abs_tol=1e-9) for v in values)
    return len(values) <= MAX_LABELS and all(exact)


def round_numbers(low: float, high: float, count: int = 5) -> list[float]:
    """The two ends and round numbers between them, none too close to an end."""
    rough = (high - low) / count
    step = next(step for step in _round_steps(rough) if step >= rough * 0.999)
    first = math.ceil((low + 0.55 * step) / step)
    inner = []
    while first * step <= high - 0.55 * step:
        inner.append(first * step)
        first += 1
    return [low, *inner, high]


def nearest_round_numbers(low: float, high: float, count: int = 10) -> list[float]:
    """Some `count` round numbers, evenly spaced, from the one nearest to the low end to that nearest to the high."""
    rough = (high - low) / count
    step = min(_round_steps(rough), key=lambda step: abs(math.log(step / rough)))
    digits = 3 - math.floor(math.log10(step))
    return [round(i * step, digits) for i in range(round(low / step), round(high / step) + 1)]


def _round_steps(rough: float) -> list[float]:
    """1, 2, 2.5, 5 and 10 times the power of ten below a number."""
    power = 10.0 ** math.floor(math.log10(rough))
    return [m * power for m in (1, 2, 2.5, 5, 10)]


def round_depths(deepest: float, count: int = 5) -> list[float]:
    """The largest depths of 1, 2, 5, 10 meters and so on that are there, from shallow to deep."""
    steps = [m * 10**power for power in range(5) for m in (1, 2, 5)]
    return [step for step in steps if step <= deepest][-count:]


def span(low: float, high: float) -> str:
    """A range for people, with the same decimals at both ends."""
    width = high - low
    if 0 < max(abs(low), abs(high)) < TINY:
        return f"{low:.4g} to {high:.4g}"
    decimals = 1 if width >= 20 else 2 if width >= 2 else 4
    if low == round(low) and high == round(high):
        decimals = 0
    return f"{low:,.{decimals}f} to {high:,.{decimals}f}"


def number(value: float, among: Sequence[float] | None = None) -> str:
    """A number for people, with as many decimals as its neighbors need."""
    if 0 < max(map(abs, among or [value])) < TINY:
        return f"{value:.3g}"
    if among and len(among) > 1:
        gap = min((b - a for a, b in zip(among, among[1:]) if b > a), default=1.0)
        most = max(0, min(6, 1 - math.floor(math.log10(gap)))) if gap < 10 else 0
        decimals = next((d for d in range(most) if all(abs(v - round(v, d)) < 1e-9 for v in among)), most)
    else:
        decimals = 0 if abs(value - round(value)) < 1e-9 or abs(value) >= 100 else 1 if abs(value) >= 10 else 2
    text = f"{value:,.{decimals}f}"
    return text.lstrip("-") if float(text.replace(",", "")) == 0 else text
