"""GDAL Python API elérése Qt/QGIS-függőség nélkül.

A raszterkimeneti modulok **ezt** használják, nem a ``compat`` modult, hogy a
GDAL-műveletek QGIS grafikus környezet nélkül (Processing headless futás,
önálló tesztek) is működjenek.

A plugin soha nem futtat külső parancssori programot (``gdalwarp``,
``gdal_translate``, ``projinfo``), és nem feltételezi, hogy azok a ``PATH``
változóban szerepelnek.
"""

from __future__ import annotations

from typing import Any, Tuple

__all__ = ["gdal_modules", "has_gdal", "gdal_version", "proj_version"]


def gdal_modules() -> Tuple[Any, Any, Any]:
    """A ``(gdal, ogr, osr)`` modulhármas, bekapcsolt kivételkezeléssel."""
    from osgeo import gdal, ogr, osr  # noqa: WPS433 (szándékos késleltetett import)

    gdal.UseExceptions()
    ogr.UseExceptions()
    osr.UseExceptions()
    return gdal, ogr, osr


def has_gdal() -> bool:
    try:
        gdal_modules()
    except Exception:
        return False
    return True


def gdal_version() -> str:
    try:
        gdal, _ogr, _osr = gdal_modules()
        return str(gdal.VersionInfo("RELEASE_NAME"))
    except Exception:
        return "ismeretlen"


def proj_version() -> str:
    try:
        from osgeo import osr  # noqa: WPS433

        return "{0}.{1}.{2}".format(
            osr.GetPROJVersionMajor(),
            osr.GetPROJVersionMinor(),
            osr.GetPROJVersionMicro(),
        )
    except Exception:
        return "ismeretlen"
