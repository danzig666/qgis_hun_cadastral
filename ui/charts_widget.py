"""Natív Qt-rajzolású diagramok a panelen (nem blokkoló, extra függőség nélkül).

Ugyanazokat az adatsorokat jelenítik meg, amelyeket a HTML-jelentés SVG-ként
tartalmaz (``core/charts.py``).
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

from qgis.PyQt import QtCore, QtGui, QtWidgets

from ..compat import AlignRight, AlignVCenter, int_flags, qcolor

PALETTE = [
    (47, 111, 178),
    (224, 138, 30),
    (91, 127, 90),
    (140, 90, 168),
    (176, 75, 75),
    (107, 114, 128),
]


def _colour(index: int) -> QtGui.QColor:
    r, g, b = PALETTE[index % len(PALETTE)]
    return qcolor(r, g, b)


class BarChartWidget(QtWidgets.QWidget):
    """Vízszintes oszlopdiagram."""

    def __init__(self, title: str = "", unit: str = "m",
                 parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self._title = title
        self._unit = unit
        self._labels: List[str] = []
        self._values: List[float] = []
        self._highlight = 0
        self.setMinimumHeight(140)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.MinimumExpanding
        )

    def set_data(self, labels: Sequence[str], values: Sequence[float],
                 highlight: int = 0) -> None:
        self._labels = [str(v) for v in labels]
        self._values = [float(v) if v is not None else float("nan") for v in values]
        self._highlight = highlight
        self.setMinimumHeight(46 + 24 * max(1, len(self._labels)))
        self.updateGeometry()
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), qcolor(255, 255, 255))
        painter.setPen(qcolor(31, 41, 51))
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(8, 16, self._title)
        font.setBold(False)
        painter.setFont(font)
        if not self._labels:
            painter.setPen(qcolor(120, 126, 134))
            painter.drawText(8, 40, "Nincs megjeleníthető adat.")
            painter.end()
            return
        finite = [v for v in self._values if math.isfinite(v)]
        vmax = max(finite) if finite else 1.0
        vmax = vmax if vmax > 0 else 1.0
        left = min(200, int(self.width() * 0.42))
        right = self.width() - 70
        top = 26
        row = 24
        for index, (label, value) in enumerate(zip(self._labels, self._values)):
            y = top + index * row
            painter.setPen(qcolor(31, 41, 51))
            painter.drawText(
                QtCore.QRect(4, y, left - 10, row),
                int_flags(AlignRight, AlignVCenter),
                label[:42],
            )
            if not math.isfinite(value):
                painter.setPen(qcolor(150, 150, 150))
                painter.drawText(left + 4, y + 16, "nincs eredmény")
                continue
            width = max(1.0, (right - left) * (value / vmax))
            colour = _colour(1 if index == self._highlight else 0)
            painter.fillRect(
                QtCore.QRectF(left, y + 4, width, row - 9), QtGui.QBrush(colour)
            )
            painter.setPen(qcolor(75, 85, 99))
            painter.drawText(
                int(left + width + 5), y + 16,
                "{0:.3f} {1}".format(value, self._unit).strip(),
            )
        painter.end()


class HistogramWidget(QtWidgets.QWidget):
    """Egyszerű hisztogram."""

    def __init__(self, title: str = "", parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self._title = title
        self._values: List[float] = []
        self._bins = 20
        self.setMinimumHeight(170)

    def set_data(self, values: Sequence[float], bins: int = 20) -> None:
        self._values = [float(v) for v in values if v is not None and math.isfinite(float(v))]
        self._bins = max(4, int(bins))
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), qcolor(255, 255, 255))
        painter.setPen(qcolor(31, 41, 51))
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(8, 16, self._title)
        font.setBold(False)
        painter.setFont(font)
        if not self._values:
            painter.setPen(qcolor(120, 126, 134))
            painter.drawText(8, 40, "Nincs megjeleníthető adat.")
            painter.end()
            return
        lo, hi = min(self._values), max(self._values)
        if hi <= lo:
            hi = lo + 1.0
        counts = [0] * self._bins
        step = (hi - lo) / self._bins
        for value in self._values:
            counts[min(self._bins - 1, int((value - lo) / step))] += 1
        cmax = max(counts) or 1
        left, right = 44, self.width() - 12
        top, bottom = 28, self.height() - 24
        width = (right - left) / self._bins
        for index, count in enumerate(counts):
            height = (bottom - top) * (count / cmax)
            painter.fillRect(
                QtCore.QRectF(left + index * width, bottom - height,
                              max(1.0, width - 1.5), height),
                QtGui.QBrush(_colour(0)),
            )
        painter.setPen(qcolor(75, 85, 99))
        painter.drawLine(left, bottom, right, bottom)
        painter.drawText(left, bottom + 16, "{0:.2f}".format(lo))
        painter.drawText(right - 46, bottom + 16, "{0:.2f}".format(hi))
        painter.drawText(6, top + 6, "n={0}".format(cmax))
        painter.end()


class ScatterWidget(QtWidgets.QWidget):
    """Pontdiagram (hiba a centroidtól mért távolság függvényében)."""

    def __init__(self, title: str = "", x_label: str = "", y_label: str = "",
                 parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self._title = title
        self._x_label = x_label
        self._y_label = y_label
        self._points: List[Tuple[float, float]] = []
        self.setMinimumHeight(180)

    def set_data(self, xs: Sequence[float], ys: Sequence[float]) -> None:
        self._points = [
            (float(a), float(b))
            for a, b in zip(xs, ys)
            if math.isfinite(float(a)) and math.isfinite(float(b))
        ]
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), qcolor(255, 255, 255))
        painter.setPen(qcolor(31, 41, 51))
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(8, 16, self._title)
        font.setBold(False)
        painter.setFont(font)
        if not self._points:
            painter.setPen(qcolor(120, 126, 134))
            painter.drawText(8, 40, "Nincs megjeleníthető adat.")
            painter.end()
            return
        xs = [p[0] for p in self._points]
        ys = [p[1] for p in self._points]
        xlo, xhi = min(xs), max(xs)
        ylo, yhi = min(ys), max(ys)
        if xhi <= xlo:
            xhi = xlo + 1.0
        if yhi <= ylo:
            yhi = ylo + 1.0
        left, right = 52, self.width() - 12
        top, bottom = 28, self.height() - 26
        painter.setPen(qcolor(215, 219, 224))
        painter.drawRect(QtCore.QRectF(left, top, right - left, bottom - top))
        painter.setPen(QtGui.QPen(_colour(0)))
        painter.setBrush(QtGui.QBrush(_colour(0)))
        for x, y in self._points:
            px = left + (right - left) * ((x - xlo) / (xhi - xlo))
            py = bottom - (bottom - top) * ((y - ylo) / (yhi - ylo))
            painter.drawEllipse(QtCore.QPointF(px, py), 2.5, 2.5)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.setPen(qcolor(75, 85, 99))
        painter.drawText(left, bottom + 16, self._x_label)
        painter.drawText(4, top - 6, self._y_label)
        painter.end()


class ChartsPanel(QtWidgets.QScrollArea):
    """Az összes diagram egy görgethető panelen."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(10)

        self.cv_chart = BarChartWidget("Keresztvalidációs EOV-RMSE jelöltenként", "m")
        self.boot_chart = BarChartWidget("Bootstrap győzelmi arány – P(best)", "")
        self.compare_chart = BarChartWidget("Affin CV-RMSE jelöltenként", "m")
        self.fold_chart = BarChartWidget("Foldonkénti ellenőrzési RMSE", "m")
        self.histogram = HistogramWidget("Residual-hosszak eloszlása")
        self.scatter = ScatterWidget(
            "Hiba a centroidtól mért távolság függvényében",
            "távolság (m)", "residual (m)",
        )
        for widget in (
            self.cv_chart, self.boot_chart, self.compare_chart,
            self.fold_chart, self.histogram, self.scatter,
        ):
            frame = QtWidgets.QFrame()
            frame.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
            inner = QtWidgets.QVBoxLayout(frame)
            inner.setContentsMargins(2, 2, 2, 2)
            inner.addWidget(widget)
            layout.addWidget(frame)
        layout.addStretch(1)
        self.setWidget(container)

    def update_from_result(self, result) -> None:
        """A diagramok frissítése egy ``AnalysisResult`` alapján."""
        ranked = result.ranked
        labels = [c.candidate_name for c in ranked]
        self.cv_chart.set_data(labels, [c.cv_rmse for c in ranked], highlight=0)
        self.boot_chart.set_data(
            labels, [c.bootstrap_win_probability for c in ranked], highlight=0
        )
        self.compare_chart.set_data(
            labels, [c.cv_rmse_affine for c in ranked], highlight=0
        )
        best = result.candidate(result.selected_candidate_id or "") or result.best
        if best is None:
            return
        mr = best.model_results.get(best.primary_model.value)
        if mr is None:
            return
        if mr.rmse_per_fold:
            keys = sorted(mr.rmse_per_fold.keys(), key=lambda k: int(k))
            self.fold_chart.set_data(
                ["fold {0}".format(int(k) + 1) for k in keys],
                [mr.rmse_per_fold[k] for k in keys],
                highlight=-1,
            )
        if mr.residuals:
            lengths = [r.residual_length for r in mr.residuals]
            self.histogram.set_data(lengths)
            cx = sum(r.observed_e for r in mr.residuals) / len(mr.residuals)
            cy = sum(r.observed_n for r in mr.residuals) / len(mr.residuals)
            self.scatter.set_data(
                [math.hypot(r.observed_e - cx, r.observed_n - cy) for r in mr.residuals],
                lengths,
            )
