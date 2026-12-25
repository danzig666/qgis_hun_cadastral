"""Az Eredmények lap: rangsortábla, diagramok, residual-rétegek."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from qgis.PyQt import QtCore, QtGui, QtWidgets

from ..compat import (
    AlignRight,
    AlignVCenter,
    BackgroundRole,
    DisplayRole,
    ForegroundRole,
    Horizontal,
    ItemIsEnabled,
    ItemIsSelectable,
    TextAlignmentRole,
    ToolTipRole,
    UserRole,
    qcolor,
)
from ..core.models import (
    AnalysisResult,
    CandidateResult,
    Confidence,
    ExportMode,
    FitModel,
)
from .charts_widget import ChartsPanel

RANK_COLUMNS = [
    ("rank", "#"),
    ("name", "Jelölt neve"),
    ("short", "Rövidítés"),
    ("group", "Vetületi csoport"),
    ("type", "Jelölttípus"),
    ("default", "Alapértelmezett"),
    ("rel_map", "Térképtípus-rel."),
    ("rel_scale", "Méretarány-rel."),
    ("rel_period", "Korszak-rel."),
    ("rel_geo", "Földrajzi rel."),
    ("verified", "Ellenőrzött"),
    ("area", "Területileg megfelelő"),
    ("cv", "Helmert CV-RMSE (m)"),
    ("cv_affine", "Affin CV-RMSE (m)"),
    ("median", "Medián (m)"),
    ("p95", "P95 (m)"),
    ("max", "Max (m)"),
    ("inlier", "Inlier-arány"),
    ("trend", "Residual-trend"),
    ("aniso", "Affin anizotrópia"),
    ("pbest", "Bootstrap P(best)"),
    ("improvement", "Javulás a helyi modellhez képest"),
    ("transform", "EOV-transzformáció"),
    ("autoexport", "Automatikus export"),
    ("confidence", "Bizonyosság"),
    ("exportmode", "Javasolt exportmód"),
    ("note", "Figyelmeztetés"),
]


def _fmt(value: Any, digits: int = 3) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "–"
    if not math.isfinite(number):
        return "–"
    return "{0:.{1}f}".format(number, digits)


class RankingTableModel(QtCore.QAbstractTableModel):
    """A jelöltrangsor táblamodellje."""

    def __init__(self, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._rows: List[CandidateResult] = []
        self._confidence = Confidence.UNCERTAIN

    def set_result(self, result: Optional[AnalysisResult]) -> None:
        self.beginResetModel()
        self._rows = list(result.ranked) if result else []
        self._confidence = result.confidence if result else Confidence.UNCERTAIN
        self.endResetModel()

    def candidate_at(self, row: int) -> Optional[CandidateResult]:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def rowCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(RANK_COLUMNS)

    def headerData(self, section: int, orientation: Any, role: int = DisplayRole):  # noqa: N802
        if role != DisplayRole:
            return None
        return RANK_COLUMNS[section][1] if orientation == Horizontal else str(section + 1)

    def flags(self, index: QtCore.QModelIndex):
        return ItemIsEnabled | ItemIsSelectable

    def data(self, index: QtCore.QModelIndex, role: int = DisplayRole):
        if not index.isValid():
            return None
        c = self._rows[index.row()]
        key = RANK_COLUMNS[index.column()][0]
        if role == UserRole:
            return c.candidate_id
        if role == TextAlignmentRole and key not in (
            "name", "short", "group", "type", "default", "confidence",
            "exportmode", "note",
        ):
            return AlignRight | AlignVCenter
        if role == BackgroundRole:
            if index.row() == 0 and not c.is_null_model:
                return QtGui.QBrush(qcolor(234, 242, 251))
            if c.is_null_model:
                return QtGui.QBrush(qcolor(246, 246, 246))
        if role == ForegroundRole and not c.verified:
            return QtGui.QBrush(qcolor(178, 91, 30))
        if role == ToolTipRole:
            return "\n".join(c.warnings) or None
        if role != DisplayRole:
            return None

        return {
            "rank": str(c.rank),
            "name": c.candidate_name,
            "short": c.short_name or "–",
            "group": c.category.label_hu,
            "type": c.candidate_type.label_hu,
            "default": "alapértelmezett" if c.enabled_by_default else "opcionális",
            "rel_map": _fmt(c.relevance.map_type, 2),
            "rel_scale": _fmt(c.relevance.scale, 2),
            "rel_period": _fmt(c.relevance.period, 2),
            "rel_geo": _fmt(c.relevance.geographic, 2),
            "verified": "igen" if c.verified else "nem",
            "area": "igen" if c.area_ok else "nem",
            "cv": _fmt(c.cv_rmse),
            "cv_affine": _fmt(c.cv_rmse_affine),
            "median": _fmt(c.median_error),
            "p95": _fmt(c.p95_error),
            "max": _fmt(c.max_error),
            "inlier": _fmt(c.inlier_ratio, 2),
            "trend": _fmt(c.trend_score),
            "aniso": _fmt(c.affine_anisotropy, 6),
            "pbest": _fmt(c.bootstrap_win_probability, 2),
            "improvement": (
                "{0:+.1%}".format(c.improvement_over_local)
                if math.isfinite(c.improvement_over_local) else "–"
            ),
            "transform": (
                "elérhető"
                if (c.transformable_to_eov and c.transform_available) else "nincs"
            ),
            "autoexport": "igen" if c.auto_export_allowed else "nem",
            "confidence": (
                self._confidence.label_hu if c.rank == 1 else "–"
            ),
            "exportmode": c.recommended_export_mode.label_hu,
            "note": "; ".join(c.warnings[:2]),
        }.get(key, "")


class ResultsWidget(QtWidgets.QWidget):
    """Rangsortábla, összefoglaló és diagramok."""

    candidateSelected = QtCore.pyqtSignal(str)
    createResidualLayersRequested = QtCore.pyqtSignal()
    exportReportsRequested = QtCore.pyqtSignal()

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        self.summary = QtWidgets.QLabel("Még nem futott elemzés.")
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(QtCore.Qt.TextFormat.RichText)
        layout.addWidget(self.summary)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.table = QtWidgets.QTableView()
        self.model = RankingTableModel(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSortingEnabled(False)
        splitter.addWidget(self.table)

        self.charts = ChartsPanel()
        splitter.addWidget(self.charts)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        buttons = QtWidgets.QHBoxLayout()
        self.btn_select = QtWidgets.QPushButton("Kiválasztott jelölt átvétele")
        self.btn_residual = QtWidgets.QPushButton("Residual-rétegek a projektbe")
        self.btn_reports = QtWidgets.QPushButton("Jelentések mentése…")
        buttons.addWidget(self.btn_select)
        buttons.addWidget(self.btn_residual)
        buttons.addWidget(self.btn_reports)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.btn_select.clicked.connect(self._emit_selected)
        self.btn_residual.clicked.connect(self.createResidualLayersRequested)
        self.btn_reports.clicked.connect(self.exportReportsRequested)
        self.table.doubleClicked.connect(lambda _index: self._emit_selected())

    def _emit_selected(self) -> None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return
        candidate = self.model.candidate_at(indexes[0].row())
        if candidate is not None:
            self.candidateSelected.emit(candidate.candidate_id)

    def set_result(self, result: Optional[AnalysisResult]) -> None:
        self.model.set_result(result)
        self.table.resizeColumnsToContents()
        if result is None:
            self.summary.setText("Még nem futott elemzés.")
            return
        self.charts.update_from_result(result)
        best = result.best
        colour = {
            Confidence.HIGH: "#3d7a4a",
            Confidence.MEDIUM: "#b25b1e",
            Confidence.UNCERTAIN: "#5b6572",
            Confidence.FAILED: "#a83232",
        }[result.confidence]
        parts = [
            "<b>Bizonyosság:</b> <span style='color:{0}'>{1}</span>".format(
                colour, result.confidence.label_hu
            )
        ]
        winner = result.winner
        if winner is not None and winner.is_null_model:
            parts.append(
                "<span style='color:#b25b1e'><b>Országos vetületi rendszer nem "
                "azonosítható megbízhatóan.</b> A rangsort a helyi / vetület "
                "nélküli modell vezeti, ezért a kimenet csak közvetlen, "
                "GCP-alapú EOV-illesztéssel készíthető.</span>"
            )
        if best is not None:
            improvement = (
                " – a helyi nullmodellhez képest {0:+.1%}".format(
                    best.improvement_over_local
                )
                if math.isfinite(best.improvement_over_local) else ""
            )
            parts.append(
                "<b>Legvalószínűbb vetület:</b> {0}{1} (CV-RMSE {2} m, "
                "P(best) {3}){4}".format(
                    best.candidate_name,
                    " [{0}]".format(best.short_name) if best.short_name else "",
                    _fmt(best.cv_rmse),
                    _fmt(best.bootstrap_win_probability, 2),
                    improvement,
                )
            )
            parts.append(
                "<b>Javasolt kimeneti mód:</b> {0}".format(
                    best.recommended_export_mode.label_hu
                )
            )
            if not best.verified:
                parts.append(
                    "<span style='color:#b25b1e'><b>Figyelem:</b> a legjobb jelölt "
                    "CRS-definíciója nem ellenőrzött, ezért automatikus export "
                    "nem engedélyezett.</span>"
                )
        if result.warnings:
            parts.append(
                "<b>Figyelmeztetések:</b><br>• " + "<br>• ".join(
                    QtGui.QTextDocumentFragment.fromPlainText(w).toPlainText()
                    for w in result.warnings[:6]
                )
            )
        self.summary.setText("<br>".join(parts))

    def selected_candidate_id(self) -> Optional[str]:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return None
        candidate = self.model.candidate_at(indexes[0].row())
        return candidate.candidate_id if candidate else None
