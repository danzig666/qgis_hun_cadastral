"""Erőforrások.

A plugin az ikont közvetlenül a fájlrendszerről tölti be
(``icons/icon.svg``), ezért a Qt-erőforrásrendszer használata nem
kötelező.  Ez a modul akkor is működik, ha a ``resources.qrc`` fájlt nem
fordították le ``pyrcc5``/``pyrcc6`` eszközzel – így a plugin telepítéséhez
nincs szükség fordítási lépésre, és Qt5/Qt6 alatt egyaránt betölthető.

Ha valaki mégis lefordítja a ``.qrc`` fájlt, a generált modult
``resources_rc.py`` néven helyezze el; ez a modul automatikusan
felhasználja.
"""

from __future__ import annotations

import os

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_PATH = os.path.join(PLUGIN_DIR, "icons", "icon.svg")
RESOURCE_ICON = ":/plugins/hungarian_cadastral_crs_detector/icons/icon.svg"

_qt_resources_available = False
try:  # pragma: no cover - opcionális
    from . import resources_rc  # noqa: F401

    _qt_resources_available = True
except Exception:  # pragma: no cover
    _qt_resources_available = False


def icon_path() -> str:
    """A használható ikonútvonal (Qt-erőforrás vagy fájlrendszer)."""
    if _qt_resources_available:
        return RESOURCE_ICON
    return ICON_PATH


def qt_resources_available() -> bool:
    return _qt_resources_available
