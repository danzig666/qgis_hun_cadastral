"""Memóriatakarékos forrásraszter-nézet ablakos GDAL-olvasással.

A nézet **soha nem** tölti be a teljes nagy felbontású rasztert egyetlen
``QImage`` objektumba.  Mindig csak az éppen látható ablakot olvassa be, a
képernyő felbontásának megfelelő pufferméretre kicsinyítve; ehhez a GDAL
maga használja a raszter overviews (piramis) szintjeit, ha vannak.

A kattintás helyét mindig **valódi pixel/sor** koordinátává alakítjuk, nem
képernyőkoordinátaként tároljuk.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from qgis.PyQt import QtCore, QtGui, QtWidgets

from ..compat import (
    AlignCenter,
    ClosedHandCursor,
    CrossCursor,
    LeftButton,
    MiddleButton,
    OpenHandCursor,
    RightButton,
    int_flags,
    log_message,
    qcolor,
)
from ..core.models import GcpPair, RasterInput


class RasterCanvas(QtWidgets.QWidget):
    """Nagyítható, mozgatható raszternézet illesztőpont-jelöléssel."""

    pointPicked = QtCore.pyqtSignal(float, float)
    pointMoved = QtCore.pyqtSignal(str, float, float)
    pointSelected = QtCore.pyqtSignal(str)
    cursorMoved = QtCore.pyqtSignal(float, float)

    HANDLE_RADIUS = 6

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(240, 200)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setAutoFillBackground(True)

        self._raster: Optional[RasterInput] = None
        self._dataset = None
        self._scale = 1.0
        self._offset = QtCore.QPointF(0.0, 0.0)   # képi koordináta a bal felső sarokban
        self._cache_image: Optional[QtGui.QImage] = None
        self._cache_key: Optional[Tuple] = None
        self._gcps: List[GcpPair] = []
        self._picking = False
        self._panning = False
        self._pan_origin = QtCore.QPoint()
        self._drag_gcp: Optional[str] = None
        self._selected: Optional[str] = None
        self._error = ""

    # -- raszterkezelés ---------------------------------------------------
    def set_raster(self, raster: Optional[RasterInput]) -> None:
        self.close_dataset()
        self._raster = raster
        self._cache_image = None
        self._cache_key = None
        self._error = ""
        if raster is not None:
            try:
                from ..core.gdal_utils import gdal_modules

                gdal, _ogr, _osr = gdal_modules()
                self._dataset = gdal.Open(raster.path, gdal.GA_ReadOnly)
                if self._dataset is None:
                    self._error = "A raszter nem nyitható meg: {0}".format(raster.path)
            except Exception as exc:
                self._error = "GDAL-hiba: {0}".format(exc)
                log_message(self._error, "Warning")
        self.zoom_to_full()

    def close_dataset(self) -> None:
        self._dataset = None

    def raster(self) -> Optional[RasterInput]:
        return self._raster

    def set_gcps(self, gcps: Sequence[GcpPair]) -> None:
        self._gcps = [g for g in gcps]
        self.update()

    def set_picking(self, enabled: bool) -> None:
        self._picking = bool(enabled)
        self.setCursor(QtGui.QCursor(CrossCursor if enabled else OpenHandCursor))

    def select_gcp(self, gcp_id: Optional[str]) -> None:
        self._selected = gcp_id
        self.update()

    # -- nézetkezelés -----------------------------------------------------
    def zoom_to_full(self) -> None:
        if self._raster is None:
            self._scale = 1.0
            self._offset = QtCore.QPointF(0.0, 0.0)
            self.update()
            return
        w = max(1, self.width())
        h = max(1, self.height())
        self._scale = min(w / float(self._raster.width), h / float(self._raster.height))
        if self._scale <= 0:
            self._scale = 1.0
        self._offset = QtCore.QPointF(
            (self._raster.width - w / self._scale) / 2.0,
            (self._raster.height - h / self._scale) / 2.0,
        )
        self._cache_key = None
        self.update()

    def zoom_to_gcp(self, gcp: GcpPair, target_scale: float = 2.0) -> None:
        self._scale = max(target_scale, 0.01)
        self._offset = QtCore.QPointF(
            gcp.pixel - self.width() / (2.0 * self._scale),
            gcp.line - self.height() / (2.0 * self._scale),
        )
        self._cache_key = None
        self.update()

    def zoom_by(self, factor: float, anchor: Optional[QtCore.QPoint] = None) -> None:
        if self._raster is None:
            return
        anchor = anchor or QtCore.QPoint(self.width() // 2, self.height() // 2)
        before = self.widget_to_image(anchor)
        self._scale = max(1e-4, min(self._scale * factor, 64.0))
        after = self.widget_to_image(anchor)
        self._offset += QtCore.QPointF(before.x() - after.x(), before.y() - after.y())
        self._cache_key = None
        self.update()

    def widget_to_image(self, point: QtCore.QPoint) -> QtCore.QPointF:
        """Widget-koordináta -> valódi pixel/sor koordináta."""
        return QtCore.QPointF(
            self._offset.x() + point.x() / self._scale,
            self._offset.y() + point.y() / self._scale,
        )

    def image_to_widget(self, x: float, y: float) -> QtCore.QPointF:
        return QtCore.QPointF(
            (x - self._offset.x()) * self._scale,
            (y - self._offset.y()) * self._scale,
        )

    # -- rajzolás ---------------------------------------------------------
    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # noqa: N802
        self._cache_key = None
        super().resizeEvent(event)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), qcolor(248, 249, 250))
        if self._raster is None:
            self._draw_message(painter, "Válasszon rasztert a Raszterek lapon.")
            painter.end()
            return
        if self._error:
            self._draw_message(painter, self._error)
            painter.end()
            return
        image = self._ensure_image()
        if image is not None:
            painter.drawImage(QtCore.QPoint(0, 0), image)
        self._draw_gcps(painter)
        self._draw_scale_hint(painter)
        painter.end()

    def _draw_message(self, painter: QtGui.QPainter, text: str) -> None:
        painter.setPen(qcolor(90, 96, 104))
        painter.drawText(
            self.rect().adjusted(12, 12, -12, -12),
            int_flags(AlignCenter, QtCore.Qt.TextFlag.TextWordWrap),
            text,
        )

    def _ensure_image(self) -> Optional[QtGui.QImage]:
        if self._dataset is None or self._raster is None:
            return None
        key = (
            round(self._offset.x(), 2), round(self._offset.y(), 2),
            round(self._scale, 6), self.width(), self.height(),
        )
        if key == self._cache_key and self._cache_image is not None:
            return self._cache_image
        try:
            self._cache_image = self._read_window()
            self._cache_key = key
        except Exception as exc:  # pragma: no cover - GDAL futásidejű hiba
            self._error = "A raszter olvasása meghiúsult: {0}".format(exc)
            log_message(self._error, "Warning")
            return None
        return self._cache_image

    def _read_window(self) -> Optional[QtGui.QImage]:
        """A látható ablak beolvasása a képernyő felbontására kicsinyítve."""
        dataset = self._dataset
        raster = self._raster
        widget_w, widget_h = max(1, self.width()), max(1, self.height())

        x0 = self._offset.x()
        y0 = self._offset.y()
        x1 = x0 + widget_w / self._scale
        y1 = y0 + widget_h / self._scale

        src_x = int(math.floor(max(0.0, x0)))
        src_y = int(math.floor(max(0.0, y0)))
        src_x2 = int(math.ceil(min(float(raster.width), x1)))
        src_y2 = int(math.ceil(min(float(raster.height), y1)))
        src_w = max(0, src_x2 - src_x)
        src_h = max(0, src_y2 - src_y)
        if src_w <= 0 or src_h <= 0:
            return QtGui.QImage(widget_w, widget_h, QtGui.QImage.Format.Format_RGB32)

        buf_w = max(1, min(widget_w, int(math.ceil(src_w * self._scale))))
        buf_h = max(1, min(widget_h, int(math.ceil(src_h * self._scale))))

        bands = min(dataset.RasterCount, 4)
        arrays = []
        for band_index in range(1, bands + 1):
            band = dataset.GetRasterBand(band_index)
            data = band.ReadAsArray(
                src_x, src_y, src_w, src_h, buf_xsize=buf_w, buf_ysize=buf_h
            )
            if data is None:
                return None
            arrays.append(self._to_byte(data, band))
        rgb = self._compose_rgb(arrays, dataset)

        image = QtGui.QImage(
            rgb.tobytes(), rgb.shape[1], rgb.shape[0],
            rgb.shape[1] * 3, QtGui.QImage.Format.Format_RGB888,
        ).copy()

        canvas = QtGui.QImage(widget_w, widget_h, QtGui.QImage.Format.Format_RGB32)
        canvas.fill(qcolor(248, 249, 250))
        painter = QtGui.QPainter(canvas)
        top_left = self.image_to_widget(float(src_x), float(src_y))
        target = QtCore.QRectF(
            top_left.x(), top_left.y(),
            src_w * self._scale, src_h * self._scale,
        )
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, self._scale < 1.0)
        painter.drawImage(target, image)
        painter.end()
        return canvas

    @staticmethod
    def _to_byte(data: np.ndarray, band) -> np.ndarray:
        array = np.asarray(data)
        if array.dtype == np.uint8:
            return array
        finite = array[np.isfinite(array)] if array.dtype.kind == "f" else array
        if finite.size == 0:
            return np.zeros(array.shape, dtype=np.uint8)
        lo = float(np.percentile(finite, 2.0))
        hi = float(np.percentile(finite, 98.0))
        if hi <= lo:
            hi = lo + 1.0
        scaled = (np.clip(array.astype(float), lo, hi) - lo) / (hi - lo) * 255.0
        return scaled.astype(np.uint8)

    @staticmethod
    def _compose_rgb(arrays: List[np.ndarray], dataset) -> np.ndarray:
        if not arrays:
            return np.zeros((1, 1, 3), dtype=np.uint8)
        if len(arrays) == 1:
            band = dataset.GetRasterBand(1)
            table = band.GetColorTable()
            gray = arrays[0]
            if table is not None:
                lut = np.zeros((256, 3), dtype=np.uint8)
                for i in range(min(256, table.GetCount())):
                    entry = table.GetColorEntry(i)
                    lut[i] = (entry[0], entry[1], entry[2])
                return lut[np.clip(gray, 0, 255)]
            return np.dstack([gray, gray, gray])
        if len(arrays) == 2:
            gray = arrays[0]
            return np.dstack([gray, gray, gray])
        return np.dstack(arrays[:3])

    def _draw_gcps(self, painter: QtGui.QPainter) -> None:
        if not self._gcps or self._raster is None:
            return
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        font = painter.font()
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        painter.setFont(font)
        for gcp in self._gcps:
            if gcp.raster_id != self._raster.raster_id:
                continue
            point = self.image_to_widget(gcp.pixel, gcp.line)
            if not (-40 <= point.x() <= self.width() + 40):
                continue
            if not (-40 <= point.y() <= self.height() + 40):
                continue
            selected = gcp.gcp_id == self._selected
            colour = (
                qcolor(47, 111, 178) if gcp.enabled else qcolor(150, 150, 150)
            )
            if selected:
                colour = qcolor(224, 138, 30)
            pen = QtGui.QPen(colour)
            pen.setWidth(2 if selected else 1)
            painter.setPen(pen)
            radius = self.HANDLE_RADIUS + (2 if selected else 0)
            painter.drawLine(
                QtCore.QPointF(point.x() - radius, point.y()),
                QtCore.QPointF(point.x() + radius, point.y()),
            )
            painter.drawLine(
                QtCore.QPointF(point.x(), point.y() - radius),
                QtCore.QPointF(point.x(), point.y() + radius),
            )
            painter.drawEllipse(point, radius * 0.6, radius * 0.6)
            painter.drawText(
                QtCore.QPointF(point.x() + radius + 2, point.y() - 3), gcp.gcp_id
            )

    def _draw_scale_hint(self, painter: QtGui.QPainter) -> None:
        painter.setPen(qcolor(70, 76, 84))
        painter.drawText(
            8, self.height() - 8,
            "nagyítás: {0:.2f}×   ablak: {1:.0f};{2:.0f} px".format(
                self._scale, self._offset.x(), self._offset.y()
            ),
        )

    # -- egérkezelés ------------------------------------------------------
    def _hit_test(self, position: QtCore.QPoint) -> Optional[GcpPair]:
        if self._raster is None:
            return None
        for gcp in self._gcps:
            if gcp.raster_id != self._raster.raster_id:
                continue
            point = self.image_to_widget(gcp.pixel, gcp.line)
            if (point - QtCore.QPointF(position)).manhattanLength() <= self.HANDLE_RADIUS * 2:
                return gcp
        return None

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        position = event.pos() if hasattr(event, "pos") else event.position().toPoint()
        if event.button() == LeftButton:
            hit = self._hit_test(position)
            if hit is not None and not self._picking:
                self._drag_gcp = hit.gcp_id
                self._selected = hit.gcp_id
                self.pointSelected.emit(hit.gcp_id)
                self.update()
                return
            if self._picking:
                image_point = self.widget_to_image(position)
                if self._raster and (
                    0 <= image_point.x() <= self._raster.width
                    and 0 <= image_point.y() <= self._raster.height
                ):
                    self.pointPicked.emit(image_point.x(), image_point.y())
                return
            self._panning = True
            self._pan_origin = position
            self.setCursor(QtGui.QCursor(ClosedHandCursor))
        elif event.button() == MiddleButton:
            self._panning = True
            self._pan_origin = position
            self.setCursor(QtGui.QCursor(ClosedHandCursor))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        position = event.pos() if hasattr(event, "pos") else event.position().toPoint()
        image_point = self.widget_to_image(position)
        self.cursorMoved.emit(image_point.x(), image_point.y())
        if self._drag_gcp is not None:
            self.pointMoved.emit(self._drag_gcp, image_point.x(), image_point.y())
            self.update()
            return
        if self._panning:
            delta = position - self._pan_origin
            self._offset -= QtCore.QPointF(
                delta.x() / self._scale, delta.y() / self._scale
            )
            self._pan_origin = position
            self._cache_key = None
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        self._drag_gcp = None
        if self._panning:
            self._panning = False
            self.setCursor(
                QtGui.QCursor(CrossCursor if self._picking else OpenHandCursor)
            )
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QtGui.QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            return
        position = (
            event.pos() if hasattr(event, "pos") else event.position().toPoint()
        )
        self.zoom_by(1.25 if delta > 0 else 0.8, position)


class RasterViewWidget(QtWidgets.QWidget):
    """A raszternézet eszköztárral és állapotsorral."""

    pointPicked = QtCore.pyqtSignal(float, float)
    pointMoved = QtCore.pyqtSignal(str, float, float)
    pointSelected = QtCore.pyqtSignal(str)

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        toolbar = QtWidgets.QHBoxLayout()
        self.raster_combo = QtWidgets.QComboBox()
        self.raster_combo.setMinimumWidth(160)
        self.btn_zoom_in = QtWidgets.QToolButton()
        self.btn_zoom_in.setText("+")
        self.btn_zoom_out = QtWidgets.QToolButton()
        self.btn_zoom_out.setText("−")
        self.btn_zoom_full = QtWidgets.QToolButton()
        self.btn_zoom_full.setText("Teljes")
        toolbar.addWidget(QtWidgets.QLabel("Raszter:"))
        toolbar.addWidget(self.raster_combo, 1)
        toolbar.addWidget(self.btn_zoom_in)
        toolbar.addWidget(self.btn_zoom_out)
        toolbar.addWidget(self.btn_zoom_full)
        layout.addLayout(toolbar)

        self.canvas = RasterCanvas(self)
        layout.addWidget(self.canvas, 1)

        self.status = QtWidgets.QLabel("—")
        self.status.setStyleSheet("color:#5b6572;")
        layout.addWidget(self.status)

        self.btn_zoom_in.clicked.connect(lambda: self.canvas.zoom_by(1.25))
        self.btn_zoom_out.clicked.connect(lambda: self.canvas.zoom_by(0.8))
        self.btn_zoom_full.clicked.connect(self.canvas.zoom_to_full)
        self.canvas.pointPicked.connect(self.pointPicked)
        self.canvas.pointMoved.connect(self.pointMoved)
        self.canvas.pointSelected.connect(self.pointSelected)
        self.canvas.cursorMoved.connect(self._on_cursor)

    def _on_cursor(self, x: float, y: float) -> None:
        self.status.setText("pixel: {0:.2f}   sor: {1:.2f}".format(x, y))

    def set_rasters(self, rasters: Sequence[RasterInput]) -> None:
        current = self.raster_combo.currentData()
        self.raster_combo.blockSignals(True)
        self.raster_combo.clear()
        for raster in rasters:
            self.raster_combo.addItem(raster.name, raster.raster_id)
        self.raster_combo.blockSignals(False)
        if current is not None:
            index = self.raster_combo.findData(current)
            if index >= 0:
                self.raster_combo.setCurrentIndex(index)

    def current_raster_id(self) -> Optional[str]:
        data = self.raster_combo.currentData()
        return str(data) if data is not None else None
