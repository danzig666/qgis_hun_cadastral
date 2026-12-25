"""A jelöltkatalógus Qt-modellje, **összecsukható csoportokkal**.

A modell fastruktúrát ad: a gyökér alatt a vetületi csoportok
(``CandidateCategory``) állnak, azok alatt a jelöltek.  A csoportsorok
jelölőnégyzete az egész csoportot ki- és bekapcsolja.

A ``CandidateTableModel`` név visszafelé kompatibilis alias.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from qgis.PyQt import QtCore, QtGui

from ..compat import (
    BackgroundRole,
    CheckStateRole,
    Checked,
    DisplayRole,
    EditRole,
    ForegroundRole,
    Horizontal,
    ItemIsEnabled,
    ItemIsSelectable,
    ItemIsUserCheckable,
    ToolTipRole,
    Unchecked,
    UserRole,
    is_checked,
    qcolor,
)
from ..core.crs_catalog import CrsCatalog
from ..core.models import (
    CandidateCategory,
    CandidateRelevance,
    CrsCandidate,
)

COLUMNS = [
    ("name", "Jelölt"),
    ("short", "Rövidítés"),
    ("type", "Típus"),
    ("verified", "Ellenőrzött"),
    ("definition", "Definíció"),
    ("relevance", "Relevancia"),
    ("period", "Jellemző korszak"),
    ("scales", "Jellemző méretarány"),
    ("area", "Érvényességi terület"),
    ("note", "Megjegyzés"),
]

_PARTIALLY = 1  # Qt.PartiallyChecked numerikus értéke Qt5/Qt6 alatt egyaránt


class _Node:
    """Belső fa-csomópont (csoport vagy jelölt)."""

    __slots__ = ("category", "candidate", "row", "parent")

    def __init__(
        self,
        row: int,
        category: Optional[CandidateCategory] = None,
        candidate: Optional[CrsCandidate] = None,
        parent: Optional["_Node"] = None,
    ) -> None:
        self.row = row
        self.category = category
        self.candidate = candidate
        self.parent = parent

    @property
    def is_group(self) -> bool:
        return self.candidate is None


class CandidateTreeModel(QtCore.QAbstractItemModel):
    """Csoportosított, jelölőnégyzetes jelöltmodell."""

    selectionChanged = QtCore.pyqtSignal()

    def __init__(self, catalog: Optional[CrsCatalog] = None,
                 parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._catalog = catalog or CrsCatalog([])
        self._enabled: Dict[str, bool] = {}
        self._relevances: Dict[str, CandidateRelevance] = {}
        self._area_ok: Dict[str, Optional[bool]] = {}
        self._groups: List[_Node] = []
        self._children: Dict[int, List[_Node]] = {}
        self._rebuild(reset_enabled=True)

    # -- felépítés --------------------------------------------------------
    def _rebuild(self, reset_enabled: bool = False) -> None:
        if reset_enabled:
            self._enabled = {
                c.candidate_id: c.enabled_by_default for c in self._catalog
            }
        else:
            for c in self._catalog:
                self._enabled.setdefault(c.candidate_id, c.enabled_by_default)
        self._groups = []
        self._children = {}
        for index, (category, items) in enumerate(self._catalog.grouped()):
            group = _Node(row=index, category=category)
            self._groups.append(group)
            self._children[id(group)] = [
                _Node(row=i, category=category, candidate=candidate, parent=group)
                for i, candidate in enumerate(items)
            ]

    def set_catalog(self, catalog: CrsCatalog, keep_enabled: bool = False) -> None:
        """Új katalógus; ``keep_enabled`` esetén a kijelölések megmaradnak."""
        self.beginResetModel()
        self._catalog = catalog
        self._relevances = {}
        self._area_ok = {}
        self._rebuild(reset_enabled=not keep_enabled)
        self.endResetModel()
        self.selectionChanged.emit()

    def refresh(self) -> None:
        self.beginResetModel()
        self._rebuild(reset_enabled=False)
        self.endResetModel()

    def catalog(self) -> CrsCatalog:
        return self._catalog

    def set_relevances(self, relevances: Dict[str, CandidateRelevance]) -> None:
        """A relevanciák és a „kikapcsolva indul” indokok beállítása."""
        self.beginResetModel()
        self._relevances = dict(relevances)
        self._rebuild(reset_enabled=False)
        self.endResetModel()

    def relevance(self, candidate_id: str) -> Optional[CandidateRelevance]:
        return self._relevances.get(candidate_id)

    def set_area_flags(self, flags: Dict[str, Optional[bool]]) -> None:
        self.beginResetModel()
        self._area_ok = dict(flags)
        self.endResetModel()

    # -- kiválasztás ------------------------------------------------------
    def enabled_ids(self) -> List[str]:
        return [
            c.candidate_id for c in self._catalog if self._enabled.get(c.candidate_id)
        ]

    def enabled_candidates(self) -> List[CrsCandidate]:
        return [c for c in self._catalog if self._enabled.get(c.candidate_id)]

    def set_enabled_ids(self, ids: Sequence[str]) -> None:
        self.beginResetModel()
        wanted = set(ids)
        self._enabled = {
            c.candidate_id: c.candidate_id in wanted for c in self._catalog
        }
        self.endResetModel()
        self.selectionChanged.emit()

    def candidate_at(self, row: int) -> Optional[CrsCandidate]:
        """Visszafelé kompatibilis, lapos indexelés a katalógus sorrendjében."""
        candidates = self._catalog.candidates
        if 0 <= row < len(candidates):
            return candidates[row]
        return None

    def candidate_for_index(self, index: QtCore.QModelIndex) -> Optional[CrsCandidate]:
        if not index.isValid():
            return None
        node = index.internalPointer()
        return node.candidate if node is not None else None

    def index_for_candidate(self, candidate_id: str) -> QtCore.QModelIndex:
        for group in self._groups:
            for node in self._children[id(group)]:
                if node.candidate is not None and node.candidate.candidate_id == candidate_id:
                    return self.createIndex(node.row, 0, node)
        return QtCore.QModelIndex()

    # -- Qt fa-API --------------------------------------------------------
    def index(self, row: int, column: int,
              parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> QtCore.QModelIndex:
        if not self.hasIndex(row, column, parent):
            return QtCore.QModelIndex()
        if not parent.isValid():
            if 0 <= row < len(self._groups):
                return self.createIndex(row, column, self._groups[row])
            return QtCore.QModelIndex()
        group = parent.internalPointer()
        children = self._children.get(id(group), [])
        if 0 <= row < len(children):
            return self.createIndex(row, column, children[row])
        return QtCore.QModelIndex()

    def parent(self, index: QtCore.QModelIndex) -> QtCore.QModelIndex:  # noqa: A003
        if not index.isValid():
            return QtCore.QModelIndex()
        node = index.internalPointer()
        if node is None or node.parent is None:
            return QtCore.QModelIndex()
        return self.createIndex(node.parent.row, 0, node.parent)

    def rowCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:  # noqa: N802
        if not parent.isValid():
            return len(self._groups)
        if parent.column() > 0:
            return 0
        node = parent.internalPointer()
        if node is None or not node.is_group:
            return 0
        return len(self._children.get(id(node), []))

    def columnCount(self, parent: QtCore.QModelIndex = QtCore.QModelIndex()) -> int:  # noqa: N802
        return len(COLUMNS)

    def headerData(self, section: int, orientation: Any, role: int = DisplayRole):  # noqa: N802
        if role != DisplayRole or orientation != Horizontal:
            return None
        return COLUMNS[section][1]

    def flags(self, index: QtCore.QModelIndex):
        if not index.isValid():
            return ItemIsEnabled
        flags = ItemIsEnabled | ItemIsSelectable
        if index.column() == 0:
            flags |= ItemIsUserCheckable
        return flags

    # -- adatok -----------------------------------------------------------
    def _group_check_state(self, node: _Node):
        children = self._children.get(id(node), [])
        usable = [
            n for n in children
            if n.candidate is not None and n.candidate.has_definition
        ]
        if not usable:
            return Unchecked
        states = [bool(self._enabled.get(n.candidate.candidate_id)) for n in usable]
        if all(states):
            return Checked
        if not any(states):
            return Unchecked
        return _PARTIALLY

    def data(self, index: QtCore.QModelIndex, role: int = DisplayRole):
        if not index.isValid():
            return None
        node = index.internalPointer()
        if node is None:
            return None
        key = COLUMNS[index.column()][0]

        if node.is_group:
            if role == CheckStateRole and index.column() == 0:
                return self._group_check_state(node)
            if role == DisplayRole and index.column() == 0:
                count = len(self._children.get(id(node), []))
                return "{0}  ({1})".format(node.category.label_hu, count)
            if role == BackgroundRole:
                return QtGui.QBrush(qcolor(240, 243, 246))
            if role == QtCore.Qt.ItemDataRole.FontRole and index.column() == 0:
                font = QtGui.QFont()
                font.setBold(True)
                return font
            if role == ToolTipRole and node.category.is_optional_group:
                return (
                    "Ez a csoport kataszteri munkafolyamatnál alapértelmezés "
                    "szerint kikapcsolva indul."
                )
            return None

        candidate = node.candidate
        relevance = self._relevances.get(candidate.candidate_id)

        if role == CheckStateRole and index.column() == 0:
            return Checked if self._enabled.get(candidate.candidate_id) else Unchecked
        if role == UserRole:
            return candidate.candidate_id
        if role == ToolTipRole:
            tips = [candidate.notes or ""]
            if candidate.warnings:
                tips.append("Figyelmeztetések:")
                tips.extend("• " + w for w in candidate.warnings)
            if relevance is not None and relevance.blocking_reason:
                tips.append("Alapból kikapcsolva: " + relevance.blocking_reason)
            if candidate.parameter_provenance:
                tips.append("Paraméterek forrása:")
                tips.extend("• " + p for p in candidate.parameter_provenance)
            return "\n".join(t for t in tips if t)
        if role == BackgroundRole:
            if not candidate.has_definition and not candidate.is_null_model:
                return QtGui.QBrush(qcolor(245, 245, 245))
            if candidate.is_null_model:
                return QtGui.QBrush(qcolor(240, 246, 240))
            if not candidate.verified:
                return QtGui.QBrush(qcolor(253, 245, 232))
        if role == ForegroundRole:
            if self._area_ok.get(candidate.candidate_id) is False:
                return QtGui.QBrush(qcolor(178, 91, 30))
            if relevance is not None and relevance.blocking_reason:
                return QtGui.QBrush(qcolor(120, 126, 134))
        if role != DisplayRole and role != EditRole:
            return None

        if key == "name":
            return candidate.name_hu
        if key == "short":
            return candidate.short_name or "–"
        if key == "type":
            return candidate.candidate_type.label_hu
        if key == "verified":
            return "igen" if candidate.verified else "nem"
        if key == "definition":
            if candidate.is_null_model:
                return "nullmodell (nincs CRS)"
            if not candidate.has_definition:
                return "HIÁNYZIK – add meg"
            return candidate.definition_type
        if key == "relevance":
            if relevance is None:
                return "–"
            return "{0:.0%}".format(relevance.combined)
        if key == "period":
            return candidate.typical_period
        if key == "scales":
            return ", ".join(candidate.typical_scales) or "–"
        if key == "area":
            area = candidate.area_of_use
            if not area.is_defined:
                return "nincs megadva"
            text = "{0:.2f}–{1:.2f}°E, {2:.2f}–{3:.2f}°N".format(
                area.west, area.east, area.south, area.north
            )
            if self._area_ok.get(candidate.candidate_id) is False:
                text += "  (a pontfelhő kívül esik)"
            return text
        if key == "note":
            if relevance is not None and relevance.blocking_reason:
                return relevance.blocking_reason
            return (candidate.warnings[0] if candidate.warnings else "")
        return None

    def setData(self, index: QtCore.QModelIndex, value: Any, role: int = EditRole) -> bool:  # noqa: N802
        if not index.isValid() or role != CheckStateRole or index.column() != 0:
            return False
        node = index.internalPointer()
        if node is None:
            return False
        enabled = is_checked(value)
        if node.is_group:
            for child in self._children.get(id(node), []):
                candidate = child.candidate
                if candidate is None:
                    continue
                if enabled and not candidate.has_definition:
                    continue
                self._enabled[candidate.candidate_id] = enabled
            top = self.index(0, 0, index)
            bottom = self.index(max(0, self.rowCount(index) - 1),
                                self.columnCount() - 1, index)
            if top.isValid() and bottom.isValid():
                self.dataChanged.emit(top, bottom)
            self.dataChanged.emit(index, index)
            self.selectionChanged.emit()
            return True

        candidate = node.candidate
        if enabled and not candidate.has_definition:
            return False
        self._enabled[candidate.candidate_id] = enabled
        self.dataChanged.emit(index, index)
        parent = self.parent(index)
        if parent.isValid():
            self.dataChanged.emit(parent, parent)
        self.selectionChanged.emit()
        return True


# Visszafelé kompatibilis alias a séma 1. verziójú kódhoz.
CandidateTableModel = CandidateTreeModel
