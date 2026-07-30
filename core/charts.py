"""Diagramok SVG-ként, külső függőség nélkül.

A HTML-jelentés ezeket az SVG-ket ágyazza be.  A dokkolt panel ugyanezeket az
adatsorokat natív Qt-rajzolással jeleníti meg (``ui/charts_widget.py``), így
sem matplotlib, sem QtCharts nem szükséges.

A színpaletta akadálymentes (kék/narancs/szürke), és világos háttéren is,
sötét sávon is olvasható marad.
"""

from __future__ import annotations

import html
import math
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = [
    "bar_chart_svg",
    "histogram_svg",
    "scatter_svg",
    "grouped_bar_chart_svg",
    "PALETTE",
]

PALETTE = [
    "#2f6fb2",  # kék
    "#e08a1e",  # narancs
    "#5b7f5a",  # zöld
    "#8c5aa8",  # lila
    "#b04b4b",  # vörös
    "#6b7280",  # szürke
]
AXIS = "#4b5563"
GRID = "#d7dbe0"
TEXT = "#1f2933"


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def _nice_ticks(low: float, high: float, count: int = 5) -> List[float]:
    if not math.isfinite(low) or not math.isfinite(high) or high <= low:
        return [low, high] if math.isfinite(low) and math.isfinite(high) else [0.0, 1.0]
    span = high - low
    raw = span / max(1, count)
    magnitude = 10.0 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    for multiplier in (1.0, 2.0, 2.5, 5.0, 10.0):
        step = magnitude * multiplier
        if span / step <= count + 1:
            break
    start = math.floor(low / step) * step
    ticks = []
    value = start
    while value <= high + step * 0.5:
        ticks.append(round(value, 10))
        value += step
    return ticks


def _fmt(value: float) -> str:
    if not math.isfinite(value):
        return "–"
    if abs(value) >= 1000:
        return "{0:.0f}".format(value)
    if abs(value) >= 10:
        return "{0:.1f}".format(value)
    if abs(value) >= 1:
        return "{0:.2f}".format(value)
    return "{0:.3f}".format(value)


def _header(width: int, height: int, title: str) -> List[str]:
    return [
        '<svg xmlns="http://www.w3.org/2000/svg" width="{0}" height="{1}" '
        'viewBox="0 0 {0} {1}" role="img" aria-label="{2}">'.format(
            width, height, _esc(title)
        ),
        '<rect width="{0}" height="{1}" fill="#ffffff"/>'.format(width, height),
        '<text x="12" y="22" font-family="sans-serif" font-size="14" '
        'font-weight="600" fill="{0}">{1}</text>'.format(TEXT, _esc(title)),
    ]


def bar_chart_svg(
    labels: Sequence[str],
    values: Sequence[float],
    title: str = "",
    unit: str = "m",
    width: int = 720,
    highlight_index: Optional[int] = None,
) -> str:
    """Vízszintes oszlopdiagram (jelöltenkénti CV-RMSE, P(best) stb.)."""
    labels = list(labels)
    values = [float(v) if v is not None and math.isfinite(float(v)) else float("nan")
              for v in values]
    n = max(1, len(labels))
    row_height = 26
    top = 44
    height = top + n * row_height + 34
    left = 250
    right = width - 70
    finite = [v for v in values if math.isfinite(v)]
    vmax = max(finite) if finite else 1.0
    vmax = vmax if vmax > 0 else 1.0

    parts = _header(width, height, title)
    for tick in _nice_ticks(0.0, vmax):
        x = left + (right - left) * (tick / vmax)
        parts.append(
            '<line x1="{0:.1f}" y1="{1}" x2="{0:.1f}" y2="{2}" stroke="{3}" '
            'stroke-width="1"/>'.format(x, top - 8, top + n * row_height, GRID)
        )
        parts.append(
            '<text x="{0:.1f}" y="{1}" font-family="sans-serif" font-size="10" '
            'fill="{2}" text-anchor="middle">{3}</text>'.format(
                x, top + n * row_height + 16, AXIS, _fmt(tick)
            )
        )
    for index, (label, value) in enumerate(zip(labels, values)):
        y = top + index * row_height
        colour = PALETTE[0] if index != highlight_index else PALETTE[1]
        parts.append(
            '<text x="{0}" y="{1}" font-family="sans-serif" font-size="11" '
            'fill="{2}" text-anchor="end">{3}</text>'.format(
                left - 8, y + 15, TEXT, _esc(label[:44])
            )
        )
        if math.isfinite(value):
            bar_width = max(1.0, (right - left) * (value / vmax))
            parts.append(
                '<rect x="{0}" y="{1}" width="{2:.1f}" height="{3}" fill="{4}" '
                'rx="2"/>'.format(left, y + 4, bar_width, row_height - 10, colour)
            )
            parts.append(
                '<text x="{0:.1f}" y="{1}" font-family="sans-serif" font-size="10" '
                'fill="{2}">{3} {4}</text>'.format(
                    left + bar_width + 6, y + 15, AXIS, _fmt(value), _esc(unit)
                )
            )
        else:
            parts.append(
                '<text x="{0}" y="{1}" font-family="sans-serif" font-size="10" '
                'fill="{2}">nincs érvényes eredmény</text>'.format(
                    left + 4, y + 15, AXIS
                )
            )
    parts.append(
        '<line x1="{0}" y1="{1}" x2="{0}" y2="{2}" stroke="{3}"/>'.format(
            left, top - 8, top + n * row_height, AXIS
        )
    )
    parts.append("</svg>")
    return "\n".join(parts)


def grouped_bar_chart_svg(
    labels: Sequence[str],
    series: Dict[str, Sequence[float]],
    title: str = "",
    unit: str = "m",
    width: int = 720,
) -> str:
    """Csoportosított oszlopdiagram (Helmert vs. affin összehasonlítás)."""
    labels = list(labels)
    names = list(series.keys())
    n = max(1, len(labels))
    group_height = 20 + 16 * len(names)
    top = 60
    height = top + n * group_height + 34
    left = 250
    right = width - 70
    all_values = [
        float(v) for values in series.values() for v in values
        if v is not None and math.isfinite(float(v))
    ]
    vmax = max(all_values) if all_values else 1.0
    vmax = vmax if vmax > 0 else 1.0

    parts = _header(width, height, title)
    for index, name in enumerate(names):
        parts.append(
            '<rect x="{0}" y="30" width="10" height="10" fill="{1}"/>'.format(
                12 + index * 150, PALETTE[index % len(PALETTE)]
            )
        )
        parts.append(
            '<text x="{0}" y="39" font-family="sans-serif" font-size="11" '
            'fill="{1}">{2}</text>'.format(26 + index * 150, TEXT, _esc(name))
        )
    for tick in _nice_ticks(0.0, vmax):
        x = left + (right - left) * (tick / vmax)
        parts.append(
            '<line x1="{0:.1f}" y1="{1}" x2="{0:.1f}" y2="{2}" stroke="{3}"/>'.format(
                x, top - 6, top + n * group_height, GRID
            )
        )
        parts.append(
            '<text x="{0:.1f}" y="{1}" font-family="sans-serif" font-size="10" '
            'fill="{2}" text-anchor="middle">{3}</text>'.format(
                x, top + n * group_height + 16, AXIS, _fmt(tick)
            )
        )
    for row, label in enumerate(labels):
        base_y = top + row * group_height
        parts.append(
            '<text x="{0}" y="{1}" font-family="sans-serif" font-size="11" '
            'fill="{2}" text-anchor="end">{3}</text>'.format(
                left - 8, base_y + 14, TEXT, _esc(label[:44])
            )
        )
        for s_index, name in enumerate(names):
            values = list(series[name])
            value = float(values[row]) if row < len(values) else float("nan")
            y = base_y + 4 + s_index * 16
            if math.isfinite(value):
                bar_width = max(1.0, (right - left) * (value / vmax))
                parts.append(
                    '<rect x="{0}" y="{1}" width="{2:.1f}" height="12" fill="{3}" '
                    'rx="2"/>'.format(
                        left, y, bar_width, PALETTE[s_index % len(PALETTE)]
                    )
                )
                parts.append(
                    '<text x="{0:.1f}" y="{1}" font-family="sans-serif" '
                    'font-size="9" fill="{2}">{3}</text>'.format(
                        left + bar_width + 5, y + 10, AXIS, _fmt(value)
                    )
                )
    parts.append("</svg>")
    return "\n".join(parts)


def histogram_svg(
    values: Sequence[float],
    title: str = "",
    bins: int = 20,
    unit: str = "m",
    width: int = 720,
    height: int = 260,
) -> str:
    """Residual-hisztogram."""
    data = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    parts = _header(width, height, title)
    left, right, top, bottom = 60, width - 20, 44, height - 34
    if not data:
        parts.append(
            '<text x="{0}" y="{1}" font-family="sans-serif" font-size="12" '
            'fill="{2}">Nincs megjeleníthető adat.</text>'.format(left, top + 20, AXIS)
        )
        parts.append("</svg>")
        return "\n".join(parts)
    lo, hi = min(data), max(data)
    if hi <= lo:
        hi = lo + 1.0
    count = max(1, int(bins))
    step = (hi - lo) / count
    counts = [0] * count
    for value in data:
        index = min(count - 1, int((value - lo) / step))
        counts[index] += 1
    cmax = max(counts) or 1
    bar_width = (right - left) / count
    for index, value in enumerate(counts):
        bar_height = (bottom - top) * (value / cmax)
        parts.append(
            '<rect x="{0:.1f}" y="{1:.1f}" width="{2:.1f}" height="{3:.1f}" '
            'fill="{4}" opacity="0.85"/>'.format(
                left + index * bar_width, bottom - bar_height,
                max(1.0, bar_width - 1.5), bar_height, PALETTE[0],
            )
        )
    for tick in _nice_ticks(lo, hi):
        x = left + (right - left) * ((tick - lo) / (hi - lo))
        parts.append(
            '<text x="{0:.1f}" y="{1}" font-family="sans-serif" font-size="10" '
            'fill="{2}" text-anchor="middle">{3}</text>'.format(
                x, bottom + 16, AXIS, _fmt(tick)
            )
        )
    parts.append(
        '<line x1="{0}" y1="{1}" x2="{2}" y2="{1}" stroke="{3}"/>'.format(
            left, bottom, right, AXIS
        )
    )
    parts.append(
        '<text x="{0}" y="{1}" font-family="sans-serif" font-size="10" '
        'fill="{2}">gyakoriság (max {3})</text>'.format(left, top - 6, AXIS, cmax)
    )
    parts.append(
        '<text x="{0}" y="{1}" font-family="sans-serif" font-size="10" '
        'fill="{2}" text-anchor="end">[{3}]</text>'.format(
            right, bottom + 30, AXIS, _esc(unit)
        )
    )
    parts.append("</svg>")
    return "\n".join(parts)


def scatter_svg(
    xs: Sequence[float],
    ys: Sequence[float],
    title: str = "",
    x_label: str = "",
    y_label: str = "",
    width: int = 720,
    height: int = 280,
) -> str:
    """Pontdiagram (például hiba a centroidtól mért távolság függvényében)."""
    px = [float(v) for v in xs]
    py = [float(v) for v in ys]
    pairs = [
        (a, b) for a, b in zip(px, py) if math.isfinite(a) and math.isfinite(b)
    ]
    parts = _header(width, height, title)
    left, right, top, bottom = 64, width - 20, 44, height - 38
    if not pairs:
        parts.append(
            '<text x="{0}" y="{1}" font-family="sans-serif" font-size="12" '
            'fill="{2}">Nincs megjeleníthető adat.</text>'.format(left, top + 20, AXIS)
        )
        parts.append("</svg>")
        return "\n".join(parts)
    xlo = min(p[0] for p in pairs)
    xhi = max(p[0] for p in pairs)
    ylo = min(p[1] for p in pairs)
    yhi = max(p[1] for p in pairs)
    if xhi <= xlo:
        xhi = xlo + 1.0
    if yhi <= ylo:
        yhi = ylo + 1.0
    for tick in _nice_ticks(xlo, xhi):
        x = left + (right - left) * ((tick - xlo) / (xhi - xlo))
        parts.append(
            '<line x1="{0:.1f}" y1="{1}" x2="{0:.1f}" y2="{2}" stroke="{3}"/>'.format(
                x, top, bottom, GRID
            )
        )
        parts.append(
            '<text x="{0:.1f}" y="{1}" font-family="sans-serif" font-size="10" '
            'fill="{2}" text-anchor="middle">{3}</text>'.format(
                x, bottom + 16, AXIS, _fmt(tick)
            )
        )
    for tick in _nice_ticks(ylo, yhi):
        y = bottom - (bottom - top) * ((tick - ylo) / (yhi - ylo))
        parts.append(
            '<line x1="{0}" y1="{1:.1f}" x2="{2}" y2="{1:.1f}" stroke="{3}"/>'.format(
                left, y, right, GRID
            )
        )
        parts.append(
            '<text x="{0}" y="{1:.1f}" font-family="sans-serif" font-size="10" '
            'fill="{2}" text-anchor="end">{3}</text>'.format(
                left - 6, y + 3, AXIS, _fmt(tick)
            )
        )
    for a, b in pairs:
        x = left + (right - left) * ((a - xlo) / (xhi - xlo))
        y = bottom - (bottom - top) * ((b - ylo) / (yhi - ylo))
        parts.append(
            '<circle cx="{0:.1f}" cy="{1:.1f}" r="3" fill="{2}" '
            'opacity="0.75"/>'.format(x, y, PALETTE[0])
        )
    parts.append(
        '<text x="{0}" y="{1}" font-family="sans-serif" font-size="10" '
        'fill="{2}" text-anchor="middle">{3}</text>'.format(
            (left + right) / 2, height - 8, AXIS, _esc(x_label)
        )
    )
    parts.append(
        '<text x="12" y="{0}" font-family="sans-serif" font-size="10" fill="{1}" '
        'transform="rotate(-90 12 {0})" text-anchor="middle">{2}</text>'.format(
            (top + bottom) / 2, AXIS, _esc(y_label)
        )
    )
    parts.append("</svg>")
    return "\n".join(parts)
