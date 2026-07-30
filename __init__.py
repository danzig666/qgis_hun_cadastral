"""Hungarian Cadastral CRS Detector – Kataszteri vetületfelismerő.

QGIS plugin régi, szkennelt magyar kataszteri térképek eredeti vetületi
rendszerének felismerésére és georeferálására.
"""

from __future__ import annotations

__version__ = "1.0.0"
__author__ = "Hungarian Cadastral CRS Detector fejlesztői"
__license__ = "GPL-3.0-or-later"


def classFactory(iface):  # noqa: N802 (QGIS API)
    """A QGIS ezt hívja a plugin betöltésekor."""
    from .plugin import HungarianCadastralCrsDetector

    return HungarianCadastralCrsDetector(iface)
