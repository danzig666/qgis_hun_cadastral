"""QGIS térképi eszközök a referencia-pontok kijelöléséhez.

A QGIS fő vásznán kijelölt pontot **mindig** EPSG:23700 rendszerbe alakítjuk,
függetlenül a projekt CRS-étől.
"""

from __future__ import annotations

from typing import Optional

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
)
from qgis.gui import QgsMapTool, QgsMapToolEmitPoint, QgsVertexMarker
from qgis.PyQt import QtCore, QtGui

from ..compat import CrossCursor, LeftButton, RightButton, log_message, qcolor
from ..core.models import EOV_AUTHID


class EovPointTool(QgsMapToolEmitPoint):
    """Kattintással EOV-koordinátát ad vissza a QGIS fő vásznáról."""

    eovPointPicked = QtCore.pyqtSignal(float, float)
    canceled = QtCore.pyqtSignal()

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._canvas = canvas
        self.setCursor(QtGui.QCursor(CrossCursor))
        self._marker: Optional[QgsVertexMarker] = None

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == RightButton:
            self.canceled.emit()
            return
        point = self.toMapCoordinates(event.pos())
        eov = self.to_eov(point)
        if eov is None:
            return
        self.show_marker(point)
        self.eovPointPicked.emit(eov.x(), eov.y())

    def to_eov(self, point: QgsPointXY) -> Optional[QgsPointXY]:
        project = QgsProject.instance()
        source = self._canvas.mapSettings().destinationCrs()
        target = QgsCoordinateReferenceSystem(EOV_AUTHID)
        if not target.isValid():
            log_message("Az EPSG:23700 nem érhető el ebben a QGIS-ben.", "Critical")
            return None
        if source == target:
            return point
        try:
            transform = QgsCoordinateTransform(source, target, project.transformContext())
            return transform.transform(point)
        except Exception as exc:
            log_message(
                "A referencia-pont EOV-ba alakítása meghiúsult: {0}".format(exc),
                "Warning",
            )
            return None

    def show_marker(self, point: QgsPointXY) -> None:
        self.clear_marker()
        marker = QgsVertexMarker(self._canvas)
        marker.setCenter(point)
        marker.setColor(qcolor(224, 138, 30))
        marker.setIconSize(13)
        marker.setIconType(QgsVertexMarker.ICON_CROSS)
        marker.setPenWidth(2)
        self._marker = marker

    def clear_marker(self) -> None:
        if self._marker is not None:
            try:
                self._canvas.scene().removeItem(self._marker)
            except Exception:  # pragma: no cover
                pass
            self._marker = None

    def deactivate(self) -> None:
        self.clear_marker()
        super().deactivate()


class GcpMarkerManager:
    """A már rögzített pontok megjelenítése a QGIS fő vásznán."""

    def __init__(self, canvas) -> None:
        self._canvas = canvas
        self._markers = []

    def refresh(self, gcps, selected_id: Optional[str] = None) -> None:
        self.clear()
        project = QgsProject.instance()
        source = QgsCoordinateReferenceSystem(EOV_AUTHID)
        target = self._canvas.mapSettings().destinationCrs()
        transform = None
        if source.isValid() and target.isValid() and source != target:
            try:
                transform = QgsCoordinateTransform(
                    source, target, project.transformContext()
                )
            except Exception:  # pragma: no cover
                transform = None
        for gcp in gcps:
            point = QgsPointXY(gcp.eov_easting, gcp.eov_northing)
            if transform is not None:
                try:
                    point = transform.transform(point)
                except Exception:
                    continue
            marker = QgsVertexMarker(self._canvas)
            marker.setCenter(point)
            if gcp.gcp_id == selected_id:
                marker.setColor(qcolor(224, 138, 30))
                marker.setIconSize(14)
                marker.setPenWidth(3)
            else:
                marker.setColor(
                    qcolor(47, 111, 178) if gcp.enabled else qcolor(150, 150, 150)
                )
                marker.setIconSize(10)
                marker.setPenWidth(2)
            marker.setIconType(QgsVertexMarker.ICON_BOX)
            marker.setToolTip(gcp.gcp_id)
            self._markers.append(marker)

    def clear(self) -> None:
        for marker in self._markers:
            try:
                self._canvas.scene().removeItem(marker)
            except Exception:  # pragma: no cover
                pass
        self._markers = []
