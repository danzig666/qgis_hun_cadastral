"""QGIS/Qt kompatibilitási réteg.

A plugin QGIS 3.34+ és a készülő QGIS 4.x / Qt6 alatt is működik.  Minden
verziófüggő elem **itt** van, a fő üzleti logikában nincsenek szétszórt
verzióellenőrzések.

Szabályok:

*   csak ``qgis.PyQt`` importok (soha nem közvetlen ``PyQt5`` vagy ``PyQt6``);
*   a Qt5-ben nem hatókörös (unscoped) enumokat a Qt6-ban kötelező hatókörös
    formában érjük el, ezért az itt exportált konstansokat kell használni;
*   nem használunk QGIS 4-ben eltávolított API-kat.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Iterable, Optional, Tuple

from qgis.PyQt import QtCore, QtGui, QtWidgets
from qgis.PyQt.QtCore import Qt

from qgis.core import Qgis, QgsMessageLog

__all__ = [
    "QT_VERSION",
    "QGIS_VERSION_INT",
    "IS_QT6",
    "IS_QGIS4",
    "enum_value",
    "is_checked",
    "int_flags",
    "AlignLeft",
    "AlignRight",
    "AlignHCenter",
    "AlignVCenter",
    "AlignCenter",
    "DisplayRole",
    "EditRole",
    "CheckStateRole",
    "ToolTipRole",
    "UserRole",
    "BackgroundRole",
    "ForegroundRole",
    "TextAlignmentRole",
    "Checked",
    "Unchecked",
    "ItemIsEnabled",
    "ItemIsSelectable",
    "ItemIsEditable",
    "ItemIsUserCheckable",
    "Horizontal",
    "Vertical",
    "LeftButton",
    "RightButton",
    "MiddleButton",
    "CrossCursor",
    "OpenHandCursor",
    "ClosedHandCursor",
    "SmoothTransformation",
    "KeepAspectRatio",
    "ScrollBarAsNeeded",
    "AscendingOrder",
    "DescendingOrder",
    "CaseInsensitive",
    "MatchContains",
    "WA_DeleteOnClose",
    "exec_dialog",
    "message_bar_level",
    "log_message",
    "gdal_modules",
    "has_gdal",
    "qcolor",
    "set_pen_color",
]

# ---------------------------------------------------------------------------
# Verziók
# ---------------------------------------------------------------------------

QT_VERSION: str = QtCore.QT_VERSION_STR
IS_QT6: bool = int(QT_VERSION.split(".")[0]) >= 6
QGIS_VERSION_INT: int = int(Qgis.QGIS_VERSION_INT)
IS_QGIS4: bool = QGIS_VERSION_INT >= 40000
MIN_SUPPORTED_QGIS: int = 33400


def enum_value(owner: Any, scope: str, name: str) -> Any:
    """Hatókörös és nem hatókörös Qt-enum egységes elérése.

    Qt6 alatt ``owner.scope.name``, Qt5 alatt ``owner.name`` is működik; a
    függvény mindkettőt megpróbálja, így a hívó kódban nincs elágazás.
    """
    scoped = getattr(owner, scope, None)
    if scoped is not None:
        value = getattr(scoped, name, None)
        if value is not None:
            return value
    value = getattr(owner, name, None)
    if value is None:
        raise AttributeError(
            "Nem található Qt-enum: {0}.{1}.{2}".format(owner, scope, name)
        )
    return value


# ---------------------------------------------------------------------------
# Gyakran használt Qt-konstansok
# ---------------------------------------------------------------------------

AlignLeft = enum_value(Qt, "AlignmentFlag", "AlignLeft")
AlignRight = enum_value(Qt, "AlignmentFlag", "AlignRight")
AlignHCenter = enum_value(Qt, "AlignmentFlag", "AlignHCenter")
AlignVCenter = enum_value(Qt, "AlignmentFlag", "AlignVCenter")
AlignCenter = enum_value(Qt, "AlignmentFlag", "AlignCenter")

DisplayRole = enum_value(Qt, "ItemDataRole", "DisplayRole")
EditRole = enum_value(Qt, "ItemDataRole", "EditRole")
CheckStateRole = enum_value(Qt, "ItemDataRole", "CheckStateRole")
ToolTipRole = enum_value(Qt, "ItemDataRole", "ToolTipRole")
UserRole = enum_value(Qt, "ItemDataRole", "UserRole")
BackgroundRole = enum_value(Qt, "ItemDataRole", "BackgroundRole")
ForegroundRole = enum_value(Qt, "ItemDataRole", "ForegroundRole")
TextAlignmentRole = enum_value(Qt, "ItemDataRole", "TextAlignmentRole")

Checked = enum_value(Qt, "CheckState", "Checked")
Unchecked = enum_value(Qt, "CheckState", "Unchecked")

ItemIsEnabled = enum_value(Qt, "ItemFlag", "ItemIsEnabled")
ItemIsSelectable = enum_value(Qt, "ItemFlag", "ItemIsSelectable")
ItemIsEditable = enum_value(Qt, "ItemFlag", "ItemIsEditable")
ItemIsUserCheckable = enum_value(Qt, "ItemFlag", "ItemIsUserCheckable")

Horizontal = enum_value(Qt, "Orientation", "Horizontal")
Vertical = enum_value(Qt, "Orientation", "Vertical")

LeftButton = enum_value(Qt, "MouseButton", "LeftButton")
RightButton = enum_value(Qt, "MouseButton", "RightButton")
MiddleButton = enum_value(Qt, "MouseButton", "MiddleButton")

CrossCursor = enum_value(Qt, "CursorShape", "CrossCursor")
OpenHandCursor = enum_value(Qt, "CursorShape", "OpenHandCursor")
ClosedHandCursor = enum_value(Qt, "CursorShape", "ClosedHandCursor")

SmoothTransformation = enum_value(Qt, "TransformationMode", "SmoothTransformation")
KeepAspectRatio = enum_value(Qt, "AspectRatioMode", "KeepAspectRatio")
ScrollBarAsNeeded = enum_value(Qt, "ScrollBarPolicy", "ScrollBarAsNeeded")

AscendingOrder = enum_value(Qt, "SortOrder", "AscendingOrder")
DescendingOrder = enum_value(Qt, "SortOrder", "DescendingOrder")

CaseInsensitive = enum_value(Qt, "CaseSensitivity", "CaseInsensitive")
MatchContains = enum_value(Qt, "MatchFlag", "MatchContains")

WA_DeleteOnClose = enum_value(Qt, "WidgetAttribute", "WA_DeleteOnClose")

DialogAccepted = enum_value(QtWidgets.QDialog, "DialogCode", "Accepted")


def is_checked(value: Any) -> bool:
    """Igaz, ha a ``setData``-nak átadott érték a ``Checked`` állapot.

    PyQt6 alatt a ``CheckState`` nem alakítható ``int``-té, a nézet viszont
    egész számot is átadhat, ezért a numerikus értékeket hasonlítjuk össze.
    """
    return int(getattr(value, "value", value)) == int(
        getattr(Checked, "value", Checked)
    )


def int_flags(*flags: Any) -> int:
    """Qt-jelzők egyesítése egész számmá (pl. a ``drawText`` paraméteréhez)."""
    result = 0
    for flag in flags:
        result |= int(getattr(flag, "value", flag))
    return result


# ---------------------------------------------------------------------------
# Vékony wrapperek
# ---------------------------------------------------------------------------

def exec_dialog(dialog: QtWidgets.QDialog) -> int:
    """``QDialog.exec()`` Qt5/Qt6 kompatibilisen."""
    runner = getattr(dialog, "exec", None)
    if callable(runner):
        return int(runner())
    return int(dialog.exec_())  # pragma: no cover - régi Qt5


def message_bar_level(name: str) -> Any:
    """``Qgis.MessageLevel`` érték név szerint, verziófüggetlenül."""
    scoped = getattr(Qgis, "MessageLevel", None)
    if scoped is not None:
        value = getattr(scoped, name, None)
        if value is not None:
            return value
    return getattr(Qgis, name)


def log_message(message: str, level: str = "Info", tag: str = "HCCD") -> None:
    """Naplózás a QGIS naplópaneljére."""
    QgsMessageLog.logMessage(str(message), tag, message_bar_level(level))


def qcolor(*args: Any) -> QtGui.QColor:
    return QtGui.QColor(*args)


def set_pen_color(painter: QtGui.QPainter, color: QtGui.QColor, width: float = 1.0) -> None:
    pen = QtGui.QPen(color)
    pen.setWidthF(float(width))
    painter.setPen(pen)


# ---------------------------------------------------------------------------
# GDAL
# ---------------------------------------------------------------------------

# A GDAL-elérés a ``core.gdal_utils`` modulban van, hogy Qt/QGIS nélkül is
# használható legyen; itt csak újraexportáljuk a kényelmes eléréshez.
from .core.gdal_utils import (  # noqa: E402
    gdal_modules,
    gdal_version,
    has_gdal,
    proj_version,
)


def qgis_version_string() -> str:
    return str(Qgis.QGIS_VERSION)


def environment_info() -> dict:
    """A jelentésekbe és naplóba kerülő környezeti adatok."""
    return {
        "plugin": "Hungarian Cadastral CRS Detector",
        "qgis": qgis_version_string(),
        "qgis_version_int": str(QGIS_VERSION_INT),
        "qt": QT_VERSION,
        "gdal": gdal_version(),
        "proj": proj_version(),
        "python": sys.version.split()[0],
        "platform": sys.platform,
    }


def check_minimum_version() -> Optional[str]:
    """Figyelmeztető szöveg, ha a QGIS-verzió a támogatott alatt van."""
    if QGIS_VERSION_INT < MIN_SUPPORTED_QGIS:
        return (
            "A plugin QGIS 3.34 vagy újabb verziót igényel. "
            "A jelenlegi verzió: {0}".format(qgis_version_string())
        )
    return None


def plugin_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))
