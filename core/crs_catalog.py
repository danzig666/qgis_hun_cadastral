"""A jelölt vetületek szerkeszthető katalógusa.

A katalógus JSON-fájl (``data/crs_candidates.json``), sémája a
``data/crs_candidates.schema.json``.  A felhasználó saját katalógust
importálhat és exportálhat, jelölteket adhat hozzá és tilthat le.

A modul tartalmazza a **Gauss-gömb alapú rekonstrukció** segédeszközt is.
Ez nem hiteles paraméterforrás: dokumentált konstrukcióból számol ki egy
becsült ellipszoidi vetületi kezdőszélességet, és az eredmény mindig
``verified = False`` marad.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import (
    AFFINE_NULL_MODEL_ID,
    AreaOfUse,
    CATALOG_SCHEMA_VERSION,
    CandidateCategory,
    CandidateType,
    CrsCandidate,
    NULL_MODEL_ID,
)

__all__ = [
    "CatalogError",
    "CrsCatalog",
    "LEGACY_ID_MAP",
    "migrate_candidate_id",
    "default_catalog_path",
    "validate_catalog_dict",
    "GaussSphere",
    "reconstruct_somerc_lat0",
    "dms_to_degrees",
    "degrees_to_dms",
]

_ALLOWED_DEFINITION_TYPES = {
    "WKT2_2019", "WKT1", "PROJJSON", "PROJ", "EPSG", "NONE",
}

_ALLOWED_CATEGORIES = {c.value for c in CandidateCategory}
_ALLOWED_TYPES = {c.value for c in CandidateType}

LEGACY_ID_MAP: Dict[str, str] = {
    # séma 1. verzió -> 2. verzió
    "budapest_stereo_500k": "stg_budapest",
    "budapest_stereo_origin": "stg_budapest_origin",
    "eov_control": "eov",
    "her_1908": "her",
    "hkr_1908": "hkr",
    "hdr_1908": "hdr",
}
"""A régi jelöltazonosítók leképezése az újakra.

A ``local_affine_null_model`` azonosító szándékosan **változatlan**: a séma
2. verziójában is létezik, csak diagnosztikai szerepre került, és mellé
került az elsődleges ``vtn_local`` nullmodell.
"""

_AMBIGUOUS_ID_HINTS = ("budapest", "bp", "bov", "böv")


def migrate_candidate_id(candidate_id: str) -> Tuple[str, Optional[str]]:
    """Régi jelöltazonosító átalakítása.

    Visszatérés: ``(új_azonosító, figyelmeztetés_vagy_None)``.  Ha az
    azonosító ismeretlen, de „budapest” jellegű, **nem** döntünk automatikusan
    STG vagy BÖV mellett, hanem figyelmeztetést adunk vissza.
    """
    if candidate_id in LEGACY_ID_MAP:
        return LEGACY_ID_MAP[candidate_id], None
    lowered = str(candidate_id).lower()
    known = set(LEGACY_ID_MAP.values()) | set(LEGACY_ID_MAP)
    if candidate_id not in known and any(h in lowered for h in _AMBIGUOUS_ID_HINTS):
        return candidate_id, (
            "A(z) „{0}” jelöltazonosító Budapesthez köthető, de nem "
            "állapítható meg egyértelműen, hogy a budapesti sztereografikus "
            "(STG) vagy a Budapesti Önálló Vetületi rendszerre (BÖV) "
            "hivatkozik. A plugin nem döntött helyette – válassza ki kézzel."
        ).format(candidate_id)
    return candidate_id, None


class CatalogError(RuntimeError):
    """A katalógus nem tölthető be vagy érvénytelen."""


def default_catalog_path() -> str:
    """A pluginnal szállított alapkatalógus elérési útja."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "data", "crs_candidates.json")


def schema_path() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "data", "crs_candidates.schema.json")


# ---------------------------------------------------------------------------
# Séma-ellenőrzés (külső jsonschema csomag nélkül)
# ---------------------------------------------------------------------------

def validate_catalog_dict(data: Dict[str, Any]) -> List[str]:
    """A katalógus szerkezeti ellenőrzése; a hibák listáját adja vissza."""
    problems: List[str] = []
    if not isinstance(data, dict):
        return ["A katalógus gyökéreleme nem objektum."]
    candidates = data.get("candidates")
    if not isinstance(candidates, list):
        return ["Hiányzik vagy nem lista a 'candidates' mező."]
    seen_ids = set()
    for index, item in enumerate(candidates):
        prefix = "candidates[{0}]".format(index)
        if not isinstance(item, dict):
            problems.append("{0}: nem objektum.".format(prefix))
            continue
        cid = item.get("id")
        if not isinstance(cid, str) or not cid.strip():
            problems.append("{0}: hiányzó vagy üres 'id'.".format(prefix))
        elif cid in seen_ids:
            problems.append("{0}: ismétlődő azonosító: {1}".format(prefix, cid))
        else:
            seen_ids.add(cid)
        if not isinstance(item.get("name_hu"), str) or not item.get("name_hu"):
            problems.append("{0}: hiányzó 'name_hu'.".format(prefix))
        dtype = item.get("definition_type", "WKT2_2019")
        if dtype not in _ALLOWED_DEFINITION_TYPES:
            problems.append(
                "{0}: ismeretlen 'definition_type': {1}".format(prefix, dtype)
            )
        if not isinstance(item.get("definition", ""), str):
            problems.append("{0}: a 'definition' nem szöveg.".format(prefix))
        if "verified" in item and not isinstance(item["verified"], bool):
            problems.append("{0}: a 'verified' nem logikai érték.".format(prefix))
        area = item.get("area_of_use")
        if area is not None:
            if not isinstance(area, dict):
                problems.append("{0}: az 'area_of_use' nem objektum.".format(prefix))
            else:
                for key in ("west", "south", "east", "north"):
                    value = area.get(key)
                    if value is not None and not isinstance(value, (int, float)):
                        problems.append(
                            "{0}: az area_of_use.{1} nem szám.".format(prefix, key)
                        )
        category = item.get("category")
        if category is not None and category not in _ALLOWED_CATEGORIES:
            problems.append(
                "{0}: ismeretlen 'category': {1}".format(prefix, category)
            )
        candidate_type = item.get("candidate_type")
        if candidate_type is not None and candidate_type not in _ALLOWED_TYPES:
            problems.append(
                "{0}: ismeretlen 'candidate_type': {1}".format(prefix, candidate_type)
            )
        priority = item.get("priority")
        if priority is not None and not isinstance(priority, int):
            problems.append("{0}: a 'priority' nem egész szám.".format(prefix))
        fit = item.get("null_model_fit")
        if fit is not None and fit not in ("similarity", "affine"):
            problems.append(
                "{0}: a 'null_model_fit' csak 'similarity' vagy 'affine' lehet.".format(
                    prefix
                )
            )
        is_null = bool(item.get("is_null_model")) or candidate_type == "local_null_model"
        if is_null and item.get("definition"):
            problems.append(
                "{0}: a nullmodellhez nem tartozhat CRS-definíció.".format(prefix)
            )
        if is_null and item.get("transformable_to_eov"):
            problems.append(
                "{0}: a nullmodell nem lehet 'transformable_to_eov: true'.".format(
                    prefix
                )
            )
    return problems


# ---------------------------------------------------------------------------
# Katalógus
# ---------------------------------------------------------------------------

class CrsCatalog:
    """Jelöltkatalógus betöltése, módosítása és mentése."""

    def __init__(self, candidates: Optional[Sequence[CrsCandidate]] = None,
                 source_path: str = "") -> None:
        self._candidates: List[CrsCandidate] = list(candidates or [])
        self.source_path = source_path

    # -- betöltés ---------------------------------------------------------
    @classmethod
    def load(cls, path: Optional[str] = None) -> "CrsCatalog":
        path = path or default_catalog_path()
        if not os.path.isfile(path):
            raise CatalogError("A katalógusfájl nem található: {0}".format(path))
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise CatalogError(
                "A katalógus nem olvasható ({0}): {1}".format(path, exc)
            ) from exc
        problems = validate_catalog_dict(data)
        if problems:
            raise CatalogError(
                "A katalógus érvénytelen:\n- " + "\n- ".join(problems)
            )
        candidates = [CrsCandidate.from_dict(item) for item in data["candidates"]]
        return cls(candidates, source_path=path)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CrsCatalog":
        problems = validate_catalog_dict(data)
        if problems:
            raise CatalogError("A katalógus érvénytelen:\n- " + "\n- ".join(problems))
        return cls([CrsCandidate.from_dict(i) for i in data["candidates"]])

    # -- mentés -----------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": "hccd-crs-catalog/{0}".format(CATALOG_SCHEMA_VERSION),
            "schema_version": CATALOG_SCHEMA_VERSION,
            "candidates": [c.to_dict() for c in self._candidates],
        }

    def save(self, path: Optional[str] = None) -> str:
        target = path or self.source_path
        if not target:
            raise CatalogError("Nincs megadva mentési útvonal.")
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
        self.source_path = target
        return target

    # -- lekérdezés -------------------------------------------------------
    def __len__(self) -> int:
        return len(self._candidates)

    def __iter__(self):
        return iter(self._candidates)

    @property
    def candidates(self) -> List[CrsCandidate]:
        return list(self._candidates)

    def get(self, candidate_id: str) -> Optional[CrsCandidate]:
        for c in self._candidates:
            if c.candidate_id == candidate_id:
                return c
        return None

    def enabled_ids(self) -> List[str]:
        return [c.candidate_id for c in self._candidates if c.enabled_by_default]

    def null_model(self) -> Optional[CrsCandidate]:
        """Az elsődleges (VTN, helyi similarity) nullmodell."""
        exact = self.get(NULL_MODEL_ID)
        if exact is not None:
            return exact
        for c in self._candidates:
            if c.is_null_model and c.null_model_fit == "similarity":
                return c
        for c in self._candidates:
            if c.is_null_model:
                return c
        return None

    def affine_null_model(self) -> Optional[CrsCandidate]:
        """A diagnosztikai helyi affin nullmodell."""
        exact = self.get(AFFINE_NULL_MODEL_ID)
        if exact is not None:
            return exact
        for c in self._candidates:
            if c.is_null_model and c.null_model_fit == "affine":
                return c
        return None

    def null_models(self) -> List[CrsCandidate]:
        return [c for c in self._candidates if c.is_null_model]

    # -- csoportok --------------------------------------------------------
    def by_category(self, category: CandidateCategory) -> List[CrsCandidate]:
        return [c for c in self._candidates if c.category is category]

    def categories(self) -> List[CandidateCategory]:
        """A katalógusban ténylegesen előforduló csoportok, sorrendben."""
        present = {c.category for c in self._candidates}
        return sorted(present, key=lambda c: c.order)

    def grouped(self) -> List[Tuple[CandidateCategory, List[CrsCandidate]]]:
        """Csoportosított jelöltlista, csoporton belül prioritás szerint."""
        return [
            (
                category,
                sorted(
                    self.by_category(category),
                    key=lambda c: (-c.priority, c.name_hu),
                ),
            )
            for category in self.categories()
        ]

    def find(self, text: str) -> Optional[CrsCandidate]:
        """Keresés azonosító, rövidítés vagy alias szerint (kis/nagybetű nélkül)."""
        needle = str(text or "").strip().lower()
        if not needle:
            return None
        for c in self._candidates:
            if c.candidate_id.lower() == needle:
                return c
        for c in self._candidates:
            if c.short_name and c.short_name.lower() == needle:
                return c
        for c in self._candidates:
            if any(str(a).lower() == needle for a in c.aliases):
                return c
        return None

    def resolve_id(self, candidate_id: str) -> Tuple[Optional[str], Optional[str]]:
        """Régi vagy új azonosító feloldása a katalógus ellen.

        Visszatérés: ``(megtalált_azonosító_vagy_None, figyelmeztetés_vagy_None)``.
        """
        if self.get(candidate_id) is not None:
            return candidate_id, None
        migrated, warning = migrate_candidate_id(candidate_id)
        if self.get(migrated) is not None:
            return migrated, warning
        found = self.find(candidate_id)
        if found is not None:
            return found.candidate_id, warning
        return None, warning or (
            "A(z) „{0}” jelölt nem található a katalógusban.".format(candidate_id)
        )

    def with_definitions(self) -> List[CrsCandidate]:
        """Csak azok a jelöltek, amelyekhez tartozik használható definíció."""
        return [c for c in self._candidates if c.has_definition]

    # -- módosítás --------------------------------------------------------
    def add(self, candidate: CrsCandidate, replace: bool = False) -> None:
        existing = self.get(candidate.candidate_id)
        if existing is not None:
            if not replace:
                raise CatalogError(
                    "Már létezik ilyen azonosítójú jelölt: {0}".format(
                        candidate.candidate_id
                    )
                )
            self._candidates = [
                candidate if c.candidate_id == candidate.candidate_id else c
                for c in self._candidates
            ]
            return
        self._candidates.append(candidate)

    def remove(self, candidate_id: str) -> bool:
        before = len(self._candidates)
        self._candidates = [
            c for c in self._candidates if c.candidate_id != candidate_id
        ]
        return len(self._candidates) != before

    def set_enabled(self, candidate_id: str, enabled: bool) -> None:
        for index, c in enumerate(self._candidates):
            if c.candidate_id == candidate_id:
                self._candidates[index] = _replace_enabled(c, enabled)
                return

    def merge(self, other: "CrsCatalog", overwrite: bool = False) -> int:
        """Másik katalógus beolvasztása; a beolvasztott elemek számát adja."""
        count = 0
        for candidate in other:
            if self.get(candidate.candidate_id) is not None and not overwrite:
                continue
            self.add(candidate, replace=True)
            count += 1
        return count


def _replace_enabled(candidate: CrsCandidate, enabled: bool) -> CrsCandidate:
    data = candidate.to_dict()
    data["enabled_by_default"] = enabled
    return CrsCandidate.from_dict(data)


# ---------------------------------------------------------------------------
# Gauss-gömb alapú rekonstrukció
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GaussSphere:
    """Szögtartó (Gauss-) gömb egy forgási ellipszoidhoz.

    A konstrukció:  az ``a``, ``1/f`` ellipszoidhoz a ``phi_n`` normálparaméter
    (normálparallelkör) mellett

        n = sqrt(1 + e^2 * cos^4(phi_n) / (1 - e^2))
        R = a * sqrt(1 - e^2) / (1 - e^2 * sin^2(phi_n))

    A gömbi szélesség:

        tan(45° + Phi/2) = K * [ tan(45° + phi/2) *
                                 ((1 - e sin phi)/(1 + e sin phi))^(e/2) ]^n
    """

    a: float
    inv_f: float
    phi_n_deg: float
    k_constant: float = 0.0

    @property
    def e2(self) -> float:
        f = 1.0 / self.inv_f
        return 2.0 * f - f * f

    @property
    def e(self) -> float:
        return math.sqrt(self.e2)

    @property
    def n(self) -> float:
        pn = math.radians(self.phi_n_deg)
        return math.sqrt(1.0 + self.e2 * math.cos(pn) ** 4 / (1.0 - self.e2))

    @property
    def radius(self) -> float:
        pn = math.radians(self.phi_n_deg)
        return self.a * math.sqrt(1.0 - self.e2) / (1.0 - self.e2 * math.sin(pn) ** 2)

    def _raw(self, phi_rad: float) -> float:
        s = math.sin(phi_rad)
        base = math.tan(math.pi / 4.0 + phi_rad / 2.0) * (
            ((1.0 - self.e * s) / (1.0 + self.e * s)) ** (self.e / 2.0)
        )
        return base ** self.n

    def _k(self) -> float:
        if self.k_constant:
            return self.k_constant
        pn = math.radians(self.phi_n_deg)
        return math.tan(math.pi / 4.0 + pn / 2.0) / self._raw(pn)

    def to_sphere(self, phi_deg: float) -> float:
        phi = math.radians(phi_deg)
        return math.degrees(2.0 * (math.atan(self._k() * self._raw(phi)) - math.pi / 4.0))

    def to_ellipsoid(self, sphere_lat_deg: float) -> float:
        target = math.radians(sphere_lat_deg)
        lo, hi = math.radians(-89.5), math.radians(89.5)
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            value = 2.0 * (math.atan(self._k() * self._raw(mid)) - math.pi / 4.0)
            if value < target:
                lo = mid
            else:
                hi = mid
        return math.degrees(0.5 * (lo + hi))

    @staticmethod
    def solve_normal_parallel(a: float, inv_f: float, radius: float) -> float:
        """A gömbsugárból visszaszámolt normálparallelkör (fok)."""
        f = 1.0 / inv_f
        e2 = 2.0 * f - f * f
        lo, hi = 0.0, math.radians(89.9)
        for _ in range(200):
            mid = 0.5 * (lo + hi)
            r = a * math.sqrt(1.0 - e2) / (1.0 - e2 * math.sin(mid) ** 2)
            if r < radius:
                lo = mid
            else:
                hi = mid
        return math.degrees(0.5 * (lo + hi))


BESSEL_1841 = (6377397.155, 299.1528128)
GRS67 = (6378160.0, 298.247167427)


def reconstruct_somerc_lat0(
    spherical_latitude_deg: float,
    gauss_sphere_radius_m: float,
    ellipsoid: Tuple[float, float] = BESSEL_1841,
) -> Dict[str, float]:
    """Ellipszoidi ``lat_0`` becslés egy gömbi vetületi kezdőszélességből.

    **Ez rekonstrukció, nem hiteles paraméter.**  A számítás a dokumentált
    Gauss-gömb konstrukciót használja: a gömbsugárból visszaszámolja a
    normálparallelkört, majd a szögtartó szélességleképezés inverzével
    megadja az ellipszoidi szélességet.

    A módszer az EOV példáján ellenőrizhető (lásd
    ``tests/test_crs_roundtrip.py``): a GRS67 ellipszoid, R = 6 379 743,001 m
    gömbsugár esetén a normálparallelkör 47°10'00" adódik, ami megegyezik a
    hivatalos magyar definícióval.
    """
    a, inv_f = ellipsoid
    phi_n = GaussSphere.solve_normal_parallel(a, inv_f, gauss_sphere_radius_m)
    sphere = GaussSphere(a=a, inv_f=inv_f, phi_n_deg=phi_n)
    lat0 = sphere.to_ellipsoid(spherical_latitude_deg)
    return {
        "normal_parallel_deg": phi_n,
        "reconstructed_lat0_deg": lat0,
        "sphere_radius_m": sphere.radius,
        "n": sphere.n,
        "difference_arcsec": (lat0 - spherical_latitude_deg) * 3600.0,
    }


def dms_to_degrees(text: str) -> float:
    """``47°29'09,6380"`` alakú szöveg tizedes fokká alakítása."""
    cleaned = (
        str(text)
        .replace(",", ".")
        .replace("°", " ")
        .replace("'", " ")
        .replace("′", " ")
        .replace('"', " ")
        .replace("″", " ")
        .strip()
    )
    parts = [p for p in cleaned.split() if p]
    if not parts:
        raise ValueError("Üres szögérték.")
    sign = -1.0 if parts[0].startswith("-") else 1.0
    values = [abs(float(p)) for p in parts]
    total = values[0]
    if len(values) > 1:
        total += values[1] / 60.0
    if len(values) > 2:
        total += values[2] / 3600.0
    return sign * total


def degrees_to_dms(value: float, decimals: int = 4) -> str:
    """Tizedes fok szöveges fok-perc-másodperc alakja."""
    sign = "-" if value < 0 else ""
    v = abs(float(value))
    degrees = int(v)
    minutes = int((v - degrees) * 60.0)
    seconds = (v - degrees - minutes / 60.0) * 3600.0
    return "{0}{1}°{2:02d}'{3:0{4}.{5}f}\"".format(
        sign, degrees, minutes, seconds, decimals + 3, decimals
    )


def build_reconstructed_candidate(
    base: CrsCandidate,
    spherical_latitude_deg: float,
) -> CrsCandidate:
    """Rekonstruált PROJ-definíció előállítása egy hiányos jelölthöz.

    A visszaadott jelölt mindig ``verified = False``, és a ``notes`` mezőben
    egyértelműen szerepel, hogy rekonstrukcióról van szó.
    """
    hint = base.reconstruction_hint or {}
    radius = float(hint.get("gauss_sphere_radius_m", 0.0))
    if radius <= 0:
        raise CatalogError(
            "A(z) {0} jelölthöz nincs dokumentált Gauss-gömb sugár, ezért "
            "rekonstrukció sem készíthető.".format(base.candidate_id)
        )
    ellipsoid = BESSEL_1841 if str(hint.get("ellipsoid", "bessel")).lower().startswith(
        "bessel"
    ) else GRS67
    result = reconstruct_somerc_lat0(spherical_latitude_deg, radius, ellipsoid)
    lon0 = float(hint.get("longitude_of_origin_greenwich_deg", 0.0))
    k0 = float(hint.get("scale_factor", 1.0))
    x0 = float(hint.get("false_easting", 0.0))
    y0 = float(hint.get("false_northing", 0.0))
    ellps = "bessel" if ellipsoid is BESSEL_1841 else "GRS67"
    proj = (
        "+proj=somerc +lat_0={lat0:.10f} +lon_0={lon0:.10f} +k_0={k0} "
        "+x_0={x0} +y_0={y0} +ellps={ellps} +units=m +no_defs".format(
            lat0=result["reconstructed_lat0_deg"], lon0=lon0, k0=k0,
            x0=x0, y0=y0, ellps=ellps,
        )
    )
    data = base.to_dict()
    data["id"] = base.candidate_id + "_rekonstrualt"
    data["name_hu"] = base.name_hu + " – REKONSTRUÁLT (nem ellenőrzött)"
    data["definition_type"] = "PROJ"
    data["definition"] = proj
    data["verified"] = False
    data["enabled_by_default"] = False
    data["notes"] = (
        "REKONSTRUKCIÓ. A lat_0 értéket a dokumentált Gauss-gömb konstrukcióból "
        "számoltuk ({0:.6f}°, a gömbi {1:.6f}°-hoz képest {2:+.1f} szögmásodperc). "
        "A lon_0, k_0, x_0, y_0 és a dátumátszámítás NEM ellenőrzött. Geodéziai "
        "célra nem használható; a kimenetet csak kifejezett jóváhagyással készíti "
        "el a plugin.".format(
            result["reconstructed_lat0_deg"],
            spherical_latitude_deg,
            result["difference_arcsec"],
        )
        + "\n\n"
        + str(base.notes or "")
    )
    data["parameter_provenance"] = list(base.parameter_provenance) + [
        "REKONSTRUÁLT ellipszoidi lat_0 = {0} (normálparallelkör: {1}).".format(
            degrees_to_dms(result["reconstructed_lat0_deg"]),
            degrees_to_dms(result["normal_parallel_deg"]),
        )
    ]
    return CrsCandidate.from_dict(data)
