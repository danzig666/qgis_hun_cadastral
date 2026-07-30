"""Koordinátatranszformációk a jelölt vetületek és az EOV között.

Két háttérrendszert támogat:

*   **QGIS** (elsődleges): ``QgsCoordinateReferenceSystem`` +
    ``QgsCoordinateTransform``, a projekt transzformációs kontextusával.
*   **OSR** (tartalék): ``osgeo.osr``.  Erre akkor van szükség, ha a
    matematikai magot QGIS nélkül futtatjuk (például önálló tesztekben).

A modul belső konvenciója mindig ``x = easting``, ``y = northing``.  A
tengelysorrendet a CRS API kezeli: a QGIS-ben a
``QgsCoordinateTransform`` mindig x/y sorrendben dolgozik, az OSR-nél
pedig kifejezetten beállítjuk a ``OAMS_TRADITIONAL_GIS_ORDER`` értéket.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .models import CrsCandidate, EOV_AUTHID, NULL_MODEL_ID, WGS84_AUTHID

__all__ = [
    "CrsError",
    "CandidateTransform",
    "CrsValidationReport",
    "build_transform",
    "definition_hash",
    "eov_centroid_to_wgs84",
    "backend_name",
]


class CrsError(RuntimeError):
    """A CRS nem hozható létre vagy a transzformáció nem építhető fel."""


def definition_hash(definition: str) -> str:
    """A CRS-definíció rövid hash-e a naplóhoz és a jelentéshez."""
    return hashlib.sha256((definition or "").encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Háttérrendszer felismerése
# ---------------------------------------------------------------------------

def _try_qgis() -> Optional[Any]:
    try:
        from qgis.core import (  # noqa: WPS433
            QgsCoordinateReferenceSystem,
            QgsCoordinateTransform,
            QgsCoordinateTransformContext,
            QgsProject,
        )
    except Exception:
        return None
    return {
        "QgsCoordinateReferenceSystem": QgsCoordinateReferenceSystem,
        "QgsCoordinateTransform": QgsCoordinateTransform,
        "QgsCoordinateTransformContext": QgsCoordinateTransformContext,
        "QgsProject": QgsProject,
    }


def _try_osr() -> Optional[Any]:
    try:
        from osgeo import osr  # noqa: WPS433

        osr.UseExceptions()
        return osr
    except Exception:
        return None


def _try_pyproj() -> Optional[Any]:
    """Tartalék háttér **kizárólag** QGIS és GDAL nélküli futtatáshoz.

    A plugin működéséhez nem szükséges pyproj: QGIS-ben mindig a QGIS vagy a
    GDAL/OSR háttér fut.  Ezt a fallbacket az önálló egységtesztek használják.
    """
    try:
        import pyproj  # noqa: WPS433
    except Exception:
        return None
    return pyproj


_QGIS = _try_qgis()
_OSR = _try_osr()
_PYPROJ = _try_pyproj()


def backend_name() -> str:
    if _QGIS is not None:
        return "qgis"
    if _OSR is not None:
        return "osr"
    if _PYPROJ is not None:
        return "pyproj"
    return "none"


# ---------------------------------------------------------------------------
# Eredménytípusok
# ---------------------------------------------------------------------------

@dataclass
class CrsValidationReport:
    """Egy jelölt CRS és a hozzá tartozó koordinátaművelet ellenőrzése."""

    candidate_id: str
    crs_valid: bool = False
    forward_ok: bool = False
    inverse_ok: bool = False
    roundtrip_error_m: float = float("nan")
    failed_points: int = 0
    area_ok: bool = True
    is_ballpark: bool = False
    missing_grid: bool = False
    operation_description: str = ""
    definition_hash: str = ""
    messages: List[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.crs_valid and self.forward_ok and self.inverse_ok

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "crs_valid": self.crs_valid,
            "forward_ok": self.forward_ok,
            "inverse_ok": self.inverse_ok,
            "roundtrip_error_m": None
            if not math.isfinite(self.roundtrip_error_m)
            else self.roundtrip_error_m,
            "failed_points": self.failed_points,
            "area_ok": self.area_ok,
            "is_ballpark": self.is_ballpark,
            "missing_grid": self.missing_grid,
            "operation_description": self.operation_description,
            "definition_hash": self.definition_hash,
            "messages": list(self.messages),
        }


# ---------------------------------------------------------------------------
# CRS létrehozása
# ---------------------------------------------------------------------------

def _qgis_crs_from_definition(definition: str, definition_type: str) -> Any:
    cls = _QGIS["QgsCoordinateReferenceSystem"]
    definition = (definition or "").strip()
    if not definition:
        raise CrsError("Üres CRS-definíció.")
    crs = cls()
    dt = (definition_type or "").upper()
    if dt.startswith("WKT") or definition.upper().startswith(
        ("PROJCRS", "PROJCS", "GEOGCRS", "GEOGCS", "BOUNDCRS", "COMPOUNDCRS")
    ):
        crs = cls.fromWkt(definition)
    elif dt == "PROJJSON" or definition.startswith("{"):
        crs = cls.fromWkt(definition)
        if not crs.isValid():
            crs = cls()
            crs.createFromUserInput(definition)
    elif dt in ("PROJ", "PROJ4", "PROJSTRING") or definition.startswith("+"):
        crs = cls.fromProj(definition)
    else:
        crs = cls()
        crs.createFromUserInput(definition)
    if not crs.isValid():
        crs2 = cls()
        crs2.createFromUserInput(definition)
        if crs2.isValid():
            return crs2
        raise CrsError("A CRS-definíció érvénytelen.")
    return crs


def _osr_srs_from_definition(definition: str, definition_type: str) -> Any:
    srs = _OSR.SpatialReference()
    definition = (definition or "").strip()
    if not definition:
        raise CrsError("Üres CRS-definíció.")
    try:
        if definition.upper().startswith("EPSG:"):
            srs.ImportFromEPSG(int(definition.split(":")[1]))
        elif definition.startswith("+"):
            srs.ImportFromProj4(definition)
        elif definition.startswith("{"):
            srs.SetFromUserInput(definition)
        else:
            srs.SetFromUserInput(definition)
    except Exception as exc:
        raise CrsError("A CRS-definíció nem értelmezhető: {0}".format(exc)) from exc
    try:
        srs.SetAxisMappingStrategy(_OSR.OAMS_TRADITIONAL_GIS_ORDER)
    except Exception:  # pragma: no cover - régi GDAL
        pass
    return srs


# ---------------------------------------------------------------------------
# Transzformáció
# ---------------------------------------------------------------------------

class CandidateTransform:
    """EOV <-> jelölt CRS oda-vissza transzformáció, vektorizált hívásokkal."""

    def __init__(
        self,
        candidate: CrsCandidate,
        transform_context: Optional[Any] = None,
    ) -> None:
        self.candidate = candidate
        self.is_identity = candidate.is_null_model
        self._backend = backend_name()
        self._fwd: Optional[Any] = None
        self._inv: Optional[Any] = None
        self._target_wkt: str = ""
        self._operation_description: str = ""
        self._context = transform_context
        if not self.is_identity:
            self._build()

    # -- felépítés --------------------------------------------------------
    def _build(self) -> None:
        definition = self.candidate.bound_crs_definition or self.candidate.definition
        if not definition:
            raise CrsError(
                "A(z) „{0}” jelölthöz nem tartozik CRS-definíció.".format(
                    self.candidate.name
                )
            )
        if self._backend == "qgis":
            self._build_qgis(definition)
        elif self._backend == "osr":
            self._build_osr(definition)
        elif self._backend == "pyproj":
            self._build_pyproj(definition)
        else:  # pragma: no cover
            raise CrsError(
                "Nincs elérhető koordinátatranszformációs háttér (QGIS vagy GDAL/OSR)."
            )

    def _build_pyproj(self, definition: str) -> None:
        crs_cls = _PYPROJ.CRS
        try:
            target = crs_cls.from_user_input(definition)
        except Exception as exc:
            raise CrsError("A CRS-definíció nem értelmezhető: {0}".format(exc)) from exc
        eov = crs_cls.from_epsg(23700)
        if self.candidate.to_eov_pipeline:
            try:
                self._inv = _PYPROJ.Transformer.from_pipeline(
                    self.candidate.to_eov_pipeline
                )
                self._fwd = None
                self._operation_description = (
                    "explicit PROJ-pipeline: " + self.candidate.to_eov_pipeline
                )
            except Exception as exc:
                raise CrsError(
                    "A megadott PROJ-pipeline nem alkalmazható: {0}".format(exc)
                ) from exc
        if self._fwd is None and not self.candidate.to_eov_pipeline:
            self._fwd = _PYPROJ.Transformer.from_crs(eov, target, always_xy=True)
            self._inv = _PYPROJ.Transformer.from_crs(target, eov, always_xy=True)
            self._operation_description = str(self._inv.description)
        self._target_wkt = target.to_wkt(version="WKT2_2019")

    def _build_qgis(self, definition: str) -> None:
        crs_cls = _QGIS["QgsCoordinateReferenceSystem"]
        tr_cls = _QGIS["QgsCoordinateTransform"]
        ctx_cls = _QGIS["QgsCoordinateTransformContext"]
        target = _qgis_crs_from_definition(definition, self.candidate.definition_type)
        eov = crs_cls(EOV_AUTHID)
        if not eov.isValid():
            raise CrsError("Az EPSG:23700 rendszer nem érhető el ebben a QGIS-ben.")
        context = self._context
        if context is None:
            try:
                context = _QGIS["QgsProject"].instance().transformContext()
            except Exception:  # pragma: no cover
                context = ctx_cls()
        if self.candidate.to_eov_pipeline:
            try:
                context = ctx_cls(context)
                context.addCoordinateOperation(
                    target, eov, self.candidate.to_eov_pipeline, True
                )
                self._operation_description = (
                    "explicit PROJ-pipeline: " + self.candidate.to_eov_pipeline
                )
            except Exception as exc:
                raise CrsError(
                    "A megadott PROJ-pipeline nem alkalmazható: {0}".format(exc)
                ) from exc
        self._fwd = tr_cls(eov, target, context)
        self._inv = tr_cls(target, eov, context)
        self._target_wkt = target.toWkt(_wkt_variant())
        if not self._operation_description:
            self._operation_description = _describe_qgis_operation(self._inv)

    def _build_osr(self, definition: str) -> None:
        target = _osr_srs_from_definition(definition, self.candidate.definition_type)
        eov = _OSR.SpatialReference()
        eov.ImportFromEPSG(23700)
        try:
            eov.SetAxisMappingStrategy(_OSR.OAMS_TRADITIONAL_GIS_ORDER)
        except Exception:  # pragma: no cover
            pass
        options = None
        if self.candidate.to_eov_pipeline:
            try:
                options = _OSR.CoordinateTransformationOptions()
                if not options.SetOperation(self.candidate.to_eov_pipeline):
                    raise CrsError("A PROJ-pipeline nem fogadható el.")
                self._operation_description = (
                    "explicit PROJ-pipeline: " + self.candidate.to_eov_pipeline
                )
            except CrsError:
                raise
            except Exception:  # pragma: no cover
                options = None
        if options is not None:
            self._fwd = _OSR.CoordinateTransformation(eov, target, options)
            self._inv = _OSR.CoordinateTransformation(target, eov, options)
        else:
            self._fwd = _OSR.CoordinateTransformation(eov, target)
            self._inv = _OSR.CoordinateTransformation(target, eov)
        self._target_wkt = target.ExportToWkt()
        if not self._operation_description:
            self._operation_description = "GDAL/OSR által választott művelet"

    # -- transzformálás ---------------------------------------------------
    @staticmethod
    def _identity(xs: Sequence[float], ys: Sequence[float]):
        x = np.asarray(xs, dtype=float).ravel().copy()
        y = np.asarray(ys, dtype=float).ravel().copy()
        return x, y, np.zeros(x.size, dtype=bool)

    def eov_to_target(
        self, eastings: Sequence[float], northings: Sequence[float]
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.is_identity:
            return self._identity(eastings, northings)
        return self._run(self._fwd, eastings, northings)

    def target_to_eov(
        self, xs: Sequence[float], ys: Sequence[float]
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.is_identity:
            return self._identity(xs, ys)
        return self._run(self._inv, xs, ys)

    def _run(
        self, transform: Any, xs: Sequence[float], ys: Sequence[float]
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        x = np.asarray(xs, dtype=float).ravel()
        y = np.asarray(ys, dtype=float).ravel()
        if x.size == 0:
            return x.copy(), y.copy(), np.zeros(0, dtype=bool)
        if self._backend == "qgis":
            out_x, out_y = _qgis_transform_arrays(transform, x, y)
        elif self._backend == "osr":
            out_x, out_y = _osr_transform_arrays(transform, x, y)
        else:
            out_x, out_y = transform.transform(x, y)
            out_x = np.asarray(out_x, dtype=float)
            out_y = np.asarray(out_y, dtype=float)
        invalid = ~(np.isfinite(out_x) & np.isfinite(out_y))
        invalid |= np.abs(out_x) > 1e12
        invalid |= np.abs(out_y) > 1e12
        return out_x, out_y, invalid

    # -- metaadatok -------------------------------------------------------
    @property
    def target_wkt(self) -> str:
        return self._target_wkt

    @property
    def operation_description(self) -> str:
        return self._operation_description

    # -- ellenőrzés -------------------------------------------------------
    def validate(
        self,
        sample_eastings: Sequence[float],
        sample_northings: Sequence[float],
        area_margin_deg: float = 0.5,
    ) -> CrsValidationReport:
        report = CrsValidationReport(
            candidate_id=self.candidate.candidate_id,
            definition_hash=definition_hash(self.candidate.definition),
            operation_description=self.operation_description,
        )
        report.crs_valid = True
        e = np.asarray(sample_eastings, dtype=float).ravel()
        n = np.asarray(sample_northings, dtype=float).ravel()
        if e.size == 0:
            report.messages.append("Nincs mintapont az ellenőrzéshez.")
            return report
        try:
            tx, ty, bad_fwd = self.eov_to_target(e, n)
            report.forward_ok = bool(np.count_nonzero(~bad_fwd) >= max(1, e.size // 2))
        except Exception as exc:
            report.messages.append("A forward transzformáció hibája: {0}".format(exc))
            return report
        try:
            be, bn, bad_inv = self.target_to_eov(tx, ty)
            report.inverse_ok = bool(np.count_nonzero(~bad_inv) >= max(1, e.size // 2))
        except Exception as exc:
            report.messages.append("Az inverz transzformáció hibája: {0}".format(exc))
            return report
        bad = bad_fwd | bad_inv
        report.failed_points = int(np.count_nonzero(bad))
        good = ~bad
        if np.any(good):
            errors = np.hypot(be[good] - e[good], bn[good] - n[good])
            report.roundtrip_error_m = float(np.max(errors))
            if report.roundtrip_error_m > 0.01:
                report.messages.append(
                    "A round-trip hiba {0:.4f} m, ami szokatlanul nagy; a "
                    "koordinátaművelet nem invertálható pontosan.".format(
                        report.roundtrip_error_m
                    )
                )
        if report.failed_points:
            report.messages.append(
                "{0} pont transzformációja sikertelen vagy nem véges.".format(
                    report.failed_points
                )
            )
        # Területi ellenőrzés
        if self.candidate.area_of_use.is_defined:
            lon, lat = eov_centroid_to_wgs84(e, n)
            if lon is not None and lat is not None:
                report.area_ok = self.candidate.area_of_use.contains(
                    lon, lat, area_margin_deg
                )
                if not report.area_ok:
                    report.messages.append(
                        "A pontfelhő centroidja ({0:.4f}, {1:.4f}) a jelölt "
                        "érvényességi területén kívül esik.".format(lon, lat)
                    )
        report.is_ballpark = _detect_ballpark(self.operation_description)
        if report.is_ballpark:
            report.messages.append(
                "A PROJ csak közelítő („ballpark”) transzformációt talált a "
                "történeti dátum és az EOV között; a geodéziai pontosság nem "
                "garantált."
            )
        report.missing_grid = "grid" in self.operation_description.lower() and (
            "missing" in self.operation_description.lower()
        )
        return report


# ---------------------------------------------------------------------------
# Háttérfüggő segédfüggvények
# ---------------------------------------------------------------------------

def _wkt_variant() -> Any:
    try:
        from qgis.core import Qgis  # noqa: WPS433

        variant = getattr(Qgis, "CrsWktVariant", None)
        if variant is not None and hasattr(variant, "Wkt2_2019"):
            return variant.Wkt2_2019
    except Exception:  # pragma: no cover
        pass
    try:
        from qgis.core import QgsCoordinateReferenceSystem  # noqa: WPS433

        return QgsCoordinateReferenceSystem.WKT2_2019
    except Exception:  # pragma: no cover
        return 0


def _qgis_transform_arrays(
    transform: Any, x: np.ndarray, y: np.ndarray
) -> Tuple[np.ndarray, np.ndarray]:
    xs = [float(v) for v in x]
    ys = [float(v) for v in y]
    zs = [0.0] * len(xs)
    try:
        transform.transformInPlace(xs, ys, zs)
        return np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    except Exception:
        pass
    from qgis.core import QgsPointXY  # noqa: WPS433

    out_x = np.empty(x.size, dtype=float)
    out_y = np.empty(y.size, dtype=float)
    for i in range(x.size):
        try:
            point = transform.transform(QgsPointXY(float(x[i]), float(y[i])))
            out_x[i] = point.x()
            out_y[i] = point.y()
        except Exception:
            out_x[i] = float("nan")
            out_y[i] = float("nan")
    return out_x, out_y


def _osr_transform_arrays(
    transform: Any, x: np.ndarray, y: np.ndarray
) -> Tuple[np.ndarray, np.ndarray]:
    points = [(float(a), float(b)) for a, b in zip(x, y)]
    try:
        transformed = transform.TransformPoints(points)
        arr = np.asarray(transformed, dtype=float)
        return arr[:, 0], arr[:, 1]
    except Exception:
        out_x = np.empty(x.size, dtype=float)
        out_y = np.empty(y.size, dtype=float)
        for i, (a, b) in enumerate(points):
            try:
                px, py, _pz = transform.TransformPoint(a, b)
                out_x[i], out_y[i] = px, py
            except Exception:
                out_x[i] = float("nan")
                out_y[i] = float("nan")
        return out_x, out_y


def _describe_qgis_operation(transform: Any) -> str:
    for attr in ("coordinateOperation", "instantiatedCoordinateOperationDetails"):
        try:
            value = getattr(transform, attr)()
            if isinstance(value, str) and value:
                return value
            name = getattr(value, "name", None)
            if name:
                return str(name)
            proj = getattr(value, "proj", None)
            if proj:
                return str(proj)
        except Exception:
            continue
    return "a QGIS által automatikusan választott koordinátaművelet"


def _detect_ballpark(description: str) -> bool:
    lowered = (description or "").lower()
    return "ballpark" in lowered or "null geographic offset" in lowered


def eov_centroid_to_wgs84(
    eastings: Sequence[float], northings: Sequence[float]
) -> Tuple[Optional[float], Optional[float]]:
    """Az EOV-pontfelhő centroidjának WGS84 hosszúsága és szélessége."""
    e = np.asarray(eastings, dtype=float).ravel()
    n = np.asarray(northings, dtype=float).ravel()
    if e.size == 0:
        return None, None
    cx, cy = float(e.mean()), float(n.mean())
    try:
        if backend_name() == "qgis":
            crs_cls = _QGIS["QgsCoordinateReferenceSystem"]
            tr_cls = _QGIS["QgsCoordinateTransform"]
            ctx_cls = _QGIS["QgsCoordinateTransformContext"]
            try:
                context = _QGIS["QgsProject"].instance().transformContext()
            except Exception:  # pragma: no cover
                context = ctx_cls()
            transform = tr_cls(crs_cls(EOV_AUTHID), crs_cls(WGS84_AUTHID), context)
            xs, ys = _qgis_transform_arrays(transform, np.array([cx]), np.array([cy]))
            return float(xs[0]), float(ys[0])
        if backend_name() == "osr":
            src = _OSR.SpatialReference()
            src.ImportFromEPSG(23700)
            dst = _OSR.SpatialReference()
            dst.ImportFromEPSG(4326)
            for srs in (src, dst):
                try:
                    srs.SetAxisMappingStrategy(_OSR.OAMS_TRADITIONAL_GIS_ORDER)
                except Exception:  # pragma: no cover
                    pass
            transform = _OSR.CoordinateTransformation(src, dst)
            lon, lat, _z = transform.TransformPoint(cx, cy)
            return float(lon), float(lat)
        if backend_name() == "pyproj":
            transform = _PYPROJ.Transformer.from_crs(
                _PYPROJ.CRS.from_epsg(23700), _PYPROJ.CRS.from_epsg(4326),
                always_xy=True,
            )
            lon, lat = transform.transform(cx, cy)
            return float(lon), float(lat)
    except Exception:
        return None, None
    return None, None


def build_transform(
    candidate: CrsCandidate, transform_context: Optional[Any] = None
) -> CandidateTransform:
    """Transzformáció felépítése egy jelölthöz (kivételt dob hiba esetén)."""
    return CandidateTransform(candidate, transform_context)
