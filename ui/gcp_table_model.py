"""Az illesztőpont-táblázat Qt-modellje."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from qgis.PyQt import QtCore, QtGui

from ..compat import (
    AlignRight,
    AlignVCenter,
    BackgroundRole,
    CheckStateRole,
    Checked,
    DisplayRole,
    EditRole,
    ForegroundRole,
    Horizontal,
    ItemIsEditable,
    ItemIsEnabled,
    ItemIsSelectable,
    ItemIsUserCheckable,
    TextAlignmentRole,
    ToolTipRole,
    Unchecked,
    UserRole,
    is_checked,
    qcolor,
)
from ..core.models import GcpPair, GcpRole, ResidualRecord

COLUMNS = [
    ("enabled", "Engedélyezve"),
    ("raster", "Raszter"),
    ("gcp_id", "Pontazonosító"),
    ("pixel", "Pixel"),
    ("line", "Sor"),
    ("eov_easting", "EOV keleti"),
    ("eov_northing", "EOV északi"),
    ("weight", "Súly"),
    ("role", "Szerep"),
    ("note", "Megjegyzés"),
    ("outlier", "Outlier"),
    ("res_e", "Keleti hiba"),
    ("res_n", "Északi hiba"),
    ("res_len", "Teljes hiba"),
    ("res_std", "Standardizált hiba"),
]

EDITABLE = {"gcp_id", "pixel", "line", "eov_easting", "eov_northing", "weight",
            "role", "note"}


class GcpTableModel(QtCore.QAbstractTableModel):
    """Szerkeszthető táblamodell a GCP-khez, residual-oszlopokkal."""

    gcpsChanged = QtCore.pyqtSignal()

    def __init__(self, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._gcps: List[GcpPair] = []
        self._raster_names: Dict[str, str] = {}
        self._residuals: Dict[str, ResidualRecord] = {}
        self._robust_scale: float = float("nan")

    # -- adatkezelés ------------------------------------------------------
    def set_gcps(self, gcps: Sequence[GcpPair]) -> None:
        self.beginResetModel()
        self._gcps = list(gcps)
        self.endResetModel()
        self.gcpsChanged.emit()

    def gcps(self) -> List[GcpPair]:
        return list(self._gcps)

    def set_raster_names(self, names: Dict[str, str]) -> None:
        self.beginResetModel()
        self._raster_names = dict(names)
        self.endResetModel()

    def set_residuals(
        self, residuals: Sequence[ResidualRecord], robust_scale: float = float("nan")
    ) -> None:
        self.beginResetModel()
        self._residuals = {r.gcp_id: r for r in residuals}
        self._robust_scale = robust_scale
        self.endResetModel()

    def clear_residuals(self) -> None:
        self.set_residuals([], float("nan"))

    def add_gcp(self, gcp: GcpPair) -> None:
        self.beginInsertRows(QtCore.QModelIndex(), len(self._gcps), len(self._gcps))
        self._gcps.append(gcp)
        self.endInsertRows()
        self.gcpsChanged.emit()

    def remove_rows(self, rows: Sequence[int]) -> None:
        for row in sorted(set(rows), reverse=True):
            if 0 <= row < len(self._gcps):
                self.beginRemoveRows(QtCore.QModelIndex(), row, row)
                del self._gcps[row]
                self.endRemoveRows()
        self.gcpsChanged.emit()

    def set_enabled_for_rows(self, rows: Sequence[int], enabled: bool) -> None:
        for row in rows:
            if 0 <= row < len(self._gcps):
                self._gcps[row].enabled = enabled
        if rows:
            top = self.index(min(rows), 0)
            bottom = self.index(max(rows), len(COLUMNS) - 1)
            self.dataChanged.emit(top, bottom)
            self.gcpsChanged.emit()

    def gcp_at(self, row: int) -> Optional[GcpPair]:
        if 0 <= row < len(self._gcps):
            return self._gcps[row]
        return None

    def row_of(self, gcp_id: str) -> int:
        for index, gcp in enumerate(self._gcps):
            if gcp.gcp_id == gcp_id:
                return index
        return -1

    # -- Qt-modell API ----------------------------------------------------
    def rowCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._gcps)

    def columnCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Any, role: int = DisplayRole):  # noqa: N802
        if role != DisplayRole:
            return None
        if orientation == Horizontal:
            return COLUMNS[section][1]
        return str(section + 1)

    def flags(self, index: QtCore.QModelIndex):
        if not index.isValid():
            return ItemIsEnabled
        key = COLUMNS[index.column()][0]
        flags = ItemIsEnabled | ItemIsSelectable
        if key == "enabled":
            flags |= ItemIsUserCheckable
        elif key in EDITABLE:
            flags |= ItemIsEditable
        return flags

    def data(self, index: QtCore.QModelIndex, role: int = DisplayRole):
        if not index.isValid():
            return None
        gcp = self._gcps[index.row()]
        key = COLUMNS[index.column()][0]
        residual = self._residuals.get(gcp.gcp_id)

        if role == CheckStateRole and key == "enabled":
            return Checked if gcp.enabled else Unchecked
        if role == TextAlignmentRole and key in (
            "pixel", "line", "eov_easting", "eov_northing", "weight",
            "res_e", "res_n", "res_len", "res_std",
        ):
            return AlignRight | AlignVCenter
        if role == UserRole:
            return gcp.gcp_id
        if role == BackgroundRole and residual is not None and not residual.is_inlier:
            return QtGui.QBrush(qcolor(253, 232, 232))
        if role == ForegroundRole and not gcp.enabled:
            return QtGui.QBrush(qcolor(140, 140, 140))
        if role == ToolTipRole:
            if residual is not None and residual.note:
                return residual.note
            return gcp.note or None

        if role not in (DisplayRole, EditRole):
            return None

        if key == "enabled":
            return None
        if key == "raster":
            return self._raster_names.get(gcp.raster_id, gcp.raster_id)
        if key == "gcp_id":
            return gcp.gcp_id
        if key == "pixel":
            return "{0:.2f}".format(gcp.pixel) if role == DisplayRole else gcp.pixel
        if key == "line":
            return "{0:.2f}".format(gcp.line) if role == DisplayRole else gcp.line
        if key == "eov_easting":
            return (
                "{0:.3f}".format(gcp.eov_easting)
                if role == DisplayRole else gcp.eov_easting
            )
        if key == "eov_northing":
            return (
                "{0:.3f}".format(gcp.eov_northing)
                if role == DisplayRole else gcp.eov_northing
            )
        if key == "weight":
            return (
                "{0:.3g}".format(gcp.user_weight)
                if role == DisplayRole else gcp.user_weight
            )
        if key == "role":
            return gcp.role.label_hu if role == DisplayRole else gcp.role.value
        if key == "note":
            return gcp.note
        if key == "outlier":
            if residual is None:
                return ""
            return "kiugró" if not residual.is_inlier else ""
        if residual is None:
            return ""
        if key == "res_e":
            return "{0:+.3f}".format(residual.residual_e)
        if key == "res_n":
            return "{0:+.3f}".format(residual.residual_n)
        if key == "res_len":
            return "{0:.3f}".format(residual.residual_length)
        if key == "res_std":
            if not math.isfinite(self._robust_scale) or self._robust_scale <= 0:
                return ""
            return "{0:.2f}".format(residual.residual_length / self._robust_scale)
        return ""

    def setData(self, index: QtCore.QModelIndex, value: Any, role: int = EditRole) -> bool:  # noqa: N802
        if not index.isValid():
            return False
        gcp = self._gcps[index.row()]
        key = COLUMNS[index.column()][0]
        if role == CheckStateRole and key == "enabled":
            gcp.enabled = is_checked(value)
            self.dataChanged.emit(index, index)
            self.gcpsChanged.emit()
            return True
        if role != EditRole:
            return False
        try:
            if key == "gcp_id":
                text = str(value).strip()
                if not text or any(
                    g.gcp_id == text and g is not gcp for g in self._gcps
                ):
                    return False
                gcp.gcp_id = text
            elif key == "pixel":
                gcp.pixel = float(value)
            elif key == "line":
                gcp.line = float(value)
            elif key == "eov_easting":
                gcp.eov_easting = float(value)
            elif key == "eov_northing":
                gcp.eov_northing = float(value)
            elif key == "weight":
                weight = float(value)
                if weight <= 0:
                    return False
                gcp.user_weight = weight
            elif key == "role":
                text = str(value).strip().lower()
                gcp.role = (
                    GcpRole.CHECK
                    if text.startswith(("ellen", "check"))
                    else GcpRole.CONTROL
                )
            elif key == "note":
                gcp.note = str(value)
            else:
                return False
        except (TypeError, ValueError):
            return False
        self.dataChanged.emit(index, index)
        self.gcpsChanged.emit()
        return True

    # -- export -----------------------------------------------------------
    def to_csv_text(self, rows: Optional[Sequence[int]] = None) -> str:
        """A táblázat (vagy a kijelölt sorok) vágólapra másolható szövege."""
        indices = list(rows) if rows is not None else list(range(len(self._gcps)))
        lines = ["\t".join(name for _key, name in COLUMNS)]
        for row in indices:
            cells = []
            for column in range(len(COLUMNS)):
                value = self.data(self.index(row, column), DisplayRole)
                if COLUMNS[column][0] == "enabled":
                    value = "1" if self._gcps[row].enabled else "0"
                cells.append("" if value is None else str(value))
            lines.append("\t".join(cells))
        return "\n".join(lines)


class GcpFilterProxyModel(QtCore.QSortFilterProxyModel):
    """Szűrés raszter, szöveg és outlier-státusz szerint."""

    def __init__(self, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._raster_id: Optional[str] = None
        self._only_outliers = False
        self._only_enabled = False
        self.setFilterCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)

    def set_raster_filter(self, raster_id: Optional[str]) -> None:
        self._raster_id = raster_id
        self.invalidateFilter()

    def set_only_outliers(self, value: bool) -> None:
        self._only_outliers = bool(value)
        self.invalidateFilter()

    def set_only_enabled(self, value: bool) -> None:
        self._only_enabled = bool(value)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QtCore.QModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        if not isinstance(model, GcpTableModel):
            return True
        gcp = model.gcp_at(source_row)
        if gcp is None:
            return False
        if self._raster_id and gcp.raster_id != self._raster_id:
            return False
        if self._only_enabled and not gcp.enabled:
            return False
        if self._only_outliers:
            index = model.index(source_row, [c[0] for c in COLUMNS].index("outlier"))
            if not model.data(index, DisplayRole):
                return False
        pattern = self.filterRegularExpression().pattern() if hasattr(
            self, "filterRegularExpression"
        ) else ""
        if pattern:
            haystack = " ".join(
                str(model.data(model.index(source_row, c), DisplayRole) or "")
                for c in range(model.columnCount())
            )
            if pattern.lower() not in haystack.lower():
                return False
        return True

    def lessThan(self, left: QtCore.QModelIndex, right: QtCore.QModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        a = model.data(left, EditRole)
        b = model.data(right, EditRole)
        try:
            return float(a) < float(b)
        except (TypeError, ValueError):
            return str(a or "") < str(b or "")
