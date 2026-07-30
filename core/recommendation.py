"""Földrajzi előszűrés és térképmetaadat-alapú jelöltajánlás.

Ez a modul **csak prioritást és ajánlást** számol.  A statisztikai rangsort
soha nem módosítja: a végső sorrendet változatlanul a GCP-alapú
keresztvalidációs hiba adja (lásd ``core/scoring.py``).

Amit a modul figyelembe vesz:

*   a GCP-k EOV-beli centroidja és befoglaló téglalapja, WGS84-be alakítva;
*   hogy a terület Budapestre esik-e (a BÖV jelölthöz);
*   melyik UTM- és Gauss–Krüger-zónába esik a terület;
*   a felhasználó által megadott térképtípus, névleges méretarány és évszámok.

Fontos elvek:

*   a **kiadási év nem zárja ki** a történeti vetületeket, mert a régi
    szelvényeket évtizedeken át továbbvezették;
*   a hengervetületi zónahatárok csak **előzetes prioritást** adnak, a többi
    hengervetületet nem zárják ki;
*   minden „kikapcsolva indul” állapot manuálisan felülbírálható.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .coordinate_ops import eov_centroid_to_wgs84
from .models import (
    AreaOfUse,
    CandidateCategory,
    CandidateRelevance,
    CandidateType,
    CrsCandidate,
    GcpPair,
    MapContext,
    MapType,
)

__all__ = [
    "SpatialContext",
    "build_spatial_context",
    "evaluate_relevance",
    "evaluate_catalog",
    "recommend_candidate_ids",
    "priority_order",
    "context_warnings",
    "BUDAPEST_AREA",
    "UTM_ZONE_BOUNDARY_LON",
]

BUDAPEST_AREA = AreaOfUse(west=18.78, south=47.31, east=19.32, north=47.67)
"""Gellérthegy 20 km-es környezete – a BME hivatalos BÖV→EOV szolgáltatásának
dokumentált érvényességi tartománya, egyben jó közelítése Budapest
közigazgatási területének."""

UTM_ZONE_BOUNDARY_LON = 18.0
"""Az UTM 33N/34N és a Gauss–Krüger 3./4. zóna határa."""

CADASTRAL_SCALES = {500, 720, 1000, 1440, 2000, 2500, 2880, 4000}
TOPOGRAPHIC_SCALES = {10000, 25000, 50000, 100000, 200000}

_CURRENT_YEAR_FALLBACK = 2100
"""Nyitott (ma is használt) rendszereknél a ``continued_use_to`` helyettesítője."""


# ---------------------------------------------------------------------------
# Térbeli környezet
# ---------------------------------------------------------------------------

@dataclass
class SpatialContext:
    """A vizsgált terület térbeli jellemzői WGS84-ben."""

    centroid_lon: Optional[float] = None
    centroid_lat: Optional[float] = None
    bbox: AreaOfUse = field(default_factory=AreaOfUse)
    eov_bbox: Tuple[float, float, float, float] = (
        float("nan"), float("nan"), float("nan"), float("nan"),
    )
    point_count: int = 0
    span_km: float = float("nan")
    in_budapest: bool = False
    utm_zone: Optional[int] = None
    crosses_zone_boundary: bool = False
    available: bool = False
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "centroid_lon": self.centroid_lon,
            "centroid_lat": self.centroid_lat,
            "bbox": self.bbox.to_dict(),
            "eov_bbox": [
                None if not math.isfinite(v) else v for v in self.eov_bbox
            ],
            "point_count": self.point_count,
            "span_km": None if not math.isfinite(self.span_km) else self.span_km,
            "in_budapest": self.in_budapest,
            "utm_zone": self.utm_zone,
            "crosses_zone_boundary": self.crosses_zone_boundary,
            "available": self.available,
            "notes": list(self.notes),
        }


def build_spatial_context(gcps: Sequence[GcpPair]) -> SpatialContext:
    """A GCP-k EOV-koordinátáiból térbeli környezet meghatározása."""
    context = SpatialContext()
    active = [g for g in gcps if g.enabled]
    if not active:
        context.notes.append("Nincs aktív illesztőpont a földrajzi előszűréshez.")
        return context

    e = np.array([g.eov_easting for g in active], dtype=float)
    n = np.array([g.eov_northing for g in active], dtype=float)
    context.point_count = int(e.size)
    context.eov_bbox = (
        float(e.min()), float(n.min()), float(e.max()), float(n.max())
    )
    context.span_km = float(
        math.hypot(e.max() - e.min(), n.max() - n.min()) / 1000.0
    )

    lon, lat = eov_centroid_to_wgs84(e, n)
    if lon is None or lat is None:
        context.notes.append(
            "Az EOV → WGS84 átszámítás nem érhető el, ezért a földrajzi "
            "előszűrés kimarad."
        )
        return context
    context.centroid_lon = float(lon)
    context.centroid_lat = float(lat)

    # A befoglaló téglalap sarkait is átszámítjuk, hogy a zónahatárt
    # átlépő területeket felismerjük.
    corners_e = np.array(
        [e.min(), e.max(), e.min(), e.max()], dtype=float
    )
    corners_n = np.array(
        [n.min(), n.min(), n.max(), n.max()], dtype=float
    )
    lons: List[float] = []
    lats: List[float] = []
    for i in range(4):
        c_lon, c_lat = eov_centroid_to_wgs84(corners_e[i:i + 1], corners_n[i:i + 1])
        if c_lon is not None and c_lat is not None:
            lons.append(float(c_lon))
            lats.append(float(c_lat))
    if lons and lats:
        context.bbox = AreaOfUse(
            west=min(lons), south=min(lats), east=max(lons), north=max(lats)
        )
    else:  # pragma: no cover - csak akkor, ha a sarkok átszámítása hibázik
        context.bbox = AreaOfUse(west=lon, south=lat, east=lon, north=lat)

    context.available = True
    context.in_budapest = BUDAPEST_AREA.contains(
        context.centroid_lon, context.centroid_lat
    )
    context.utm_zone = 33 if context.centroid_lon < UTM_ZONE_BOUNDARY_LON else 34
    if context.bbox.is_defined:
        context.crosses_zone_boundary = bool(
            context.bbox.west < UTM_ZONE_BOUNDARY_LON < context.bbox.east
        )
    if context.in_budapest:
        context.notes.append(
            "A pontfelhő Budapest területére (Gellérthegy 20 km-es "
            "környezetébe) esik – a BÖV jelölt relevánssá válik."
        )
    if context.crosses_zone_boundary:
        context.notes.append(
            "A terület átlépi a 18°E zónahatárt, ezért mindkét UTM- és "
            "Gauss–Krüger-zóna releváns lehet."
        )
    return context


# ---------------------------------------------------------------------------
# Relevancia-komponensek
# ---------------------------------------------------------------------------

def _area_overlap_ratio(area: AreaOfUse, bbox: AreaOfUse) -> float:
    """A vizsgált terület hányad része esik a jelölt előnyben részesített
    területére (0..1)."""
    if not area.is_defined or not bbox.is_defined:
        return 1.0
    width = max(0.0, min(area.east, bbox.east) - max(area.west, bbox.west))
    height = max(0.0, min(area.north, bbox.north) - max(area.south, bbox.south))
    own_width = max(bbox.east - bbox.west, 1e-9)
    own_height = max(bbox.north - bbox.south, 1e-9)
    return float((width * height) / (own_width * own_height))


def _geographic_relevance(
    candidate: CrsCandidate, context: SpatialContext
) -> Tuple[float, str, List[str]]:
    """Földrajzi relevancia, és ha van, a kikapcsolás indoka."""
    notes: List[str] = []
    if not context.available:
        return 0.5, "", notes

    lon, lat = context.centroid_lon, context.centroid_lat
    if candidate.area_of_use.is_defined and lon is not None and lat is not None:
        if not candidate.area_of_use.contains(lon, lat, margin_deg=0.5):
            notes.append(
                "A pontfelhő a jelölt érvényességi területén kívül esik."
            )

    priority = candidate.geographic_priority
    if priority is None or not priority.preferred_area.is_defined:
        return 0.6, "", notes

    inside = (
        priority.preferred_area.contains(lon, lat)
        if lon is not None and lat is not None
        else False
    )
    overlap = _area_overlap_ratio(priority.preferred_area, context.bbox)
    score = 1.0 if inside else max(0.15, min(0.9, overlap))
    blocking = ""
    if priority.exclusive and not inside and overlap < 0.05:
        blocking = (
            "A vizsgált terület teljes egészében a jelölt jellemző területén "
            "kívül esik ({0}), ezért alapértelmezés szerint kikapcsolva indul. "
            "Manuálisan bekapcsolható."
        ).format(priority.description or "nincs leírás")
    if inside and priority.weight > 1.0:
        score = min(1.0, score * priority.weight)
    return float(score), blocking, notes


_CADASTRAL_CATEGORIES = (
    CandidateCategory.HUNGARIAN_CADASTRAL,
    CandidateCategory.BUDAPEST_LOCAL,
)
_TOPOGRAPHIC_CATEGORIES = (
    CandidateCategory.TOPOGRAPHIC_MILITARY,
    CandidateCategory.MODERN_UTM,
)


def _category_fit(candidate: CrsCandidate, map_context: MapContext) -> float:
    """A térképtípus és a jelölt csoportja közötti illeszkedés szorzója.

    Ez akadályozza meg, hogy egy magas alapprioritású kataszteri rendszer
    (például az STG) indokolatlanul a topográfiai jelöltek elé kerüljön egy
    topográfiai térkép vizsgálatakor – és fordítva.
    """
    map_type = map_context.map_type
    if map_type is MapType.UNKNOWN or map_type is MapType.OTHER:
        return 1.0
    if candidate.category is CandidateCategory.LOCAL_UNKNOWN:
        return 1.0
    if map_type in (MapType.CADASTRAL, MapType.URBAN_SURVEY):
        if candidate.category in _CADASTRAL_CATEGORIES:
            return 1.25
        if candidate.category in _TOPOGRAPHIC_CATEGORIES:
            return 0.5
        return 1.0
    if map_type in (MapType.TOPOGRAPHIC, MapType.MILITARY):
        if candidate.category in _TOPOGRAPHIC_CATEGORIES:
            return 1.25
        if candidate.category in _CADASTRAL_CATEGORIES:
            return 0.5
        return 1.0
    return 1.0


def _map_type_relevance(
    candidate: CrsCandidate, map_context: MapContext
) -> Tuple[float, List[str]]:
    notes: List[str] = []
    if map_context.map_type is MapType.UNKNOWN:
        return 0.6, notes
    if not candidate.typical_map_types:
        return 0.5, notes
    if map_context.map_type.value in candidate.typical_map_types:
        return 1.0, notes
    if candidate.candidate_type is CandidateType.LOCAL_NULL_MODEL:
        return 0.8, notes
    notes.append(
        "A jelölt jellemző térképtípusai: {0}.".format(
            ", ".join(candidate.typical_map_types)
        )
    )
    return 0.25, notes


def _scale_relevance(
    candidate: CrsCandidate, map_context: MapContext
) -> Tuple[float, List[str]]:
    notes: List[str] = []
    denominator = map_context.scale_denominator
    if denominator is None:
        return 0.6, notes
    if candidate.candidate_type is CandidateType.LOCAL_NULL_MODEL:
        return 0.8, notes
    own = set()
    for text in candidate.typical_scales:
        if ":" in str(text):
            try:
                own.add(int(str(text).split(":", 1)[1].replace(" ", "")))
            except (TypeError, ValueError):
                continue
    if not own:
        return 0.5, notes
    if denominator in own:
        return 1.0, notes
    ratios = [
        max(denominator, value) / max(1.0, min(denominator, value)) for value in own
    ]
    best = min(ratios)
    if best <= 2.0:
        return 0.75, notes
    if best <= 5.0:
        return 0.45, notes
    notes.append(
        "A jelölt jellemző méretarányai: {0}.".format(
            ", ".join(candidate.typical_scales)
        )
    )
    return 0.2, notes


def _period_relevance(
    candidate: CrsCandidate, map_context: MapContext
) -> Tuple[float, List[str]]:
    """Történeti relevancia.

    **Soha nem kizáró.** A legrosszabb visszaadott érték is pozitív, mert egy
    későbbi kiadási év nem bizonyítja, hogy a térkép alapfelmérése is későbbi.
    """
    notes: List[str] = []
    period = candidate.historical_period
    if not period.is_defined:
        return 0.6, notes

    survey_year = map_context.original_survey_year
    latest_year = map_context.publication_year or map_context.last_update_year

    start = period.original_survey_from
    end = period.continued_use_to or period.original_survey_to or _CURRENT_YEAR_FALLBACK
    if period.continued_use_to is None and period.original_survey_to is None:
        end = _CURRENT_YEAR_FALLBACK

    if survey_year is not None and start is not None:
        if start - 5 <= survey_year <= (period.original_survey_to or end) + 5:
            return 1.0, notes
        notes.append(
            "A megadott felmérési év ({0}) kívül esik a jelölt eredeti "
            "felmérési időszakán.".format(survey_year)
        )
        return 0.3, notes

    if latest_year is not None:
        if start is not None and latest_year < start - 5:
            notes.append(
                "A térkép ismert évszáma ({0}) korábbi, mint a rendszer "
                "bevezetése.".format(latest_year)
            )
            return 0.2, notes
        if latest_year <= end:
            return 1.0, notes
        notes.append(
            "A térkép kiadási éve ({0}) későbbi, mint a rendszer dokumentált "
            "továbbvezetési időszaka ({1}). Ez ÖNMAGÁBAN nem zárja ki a "
            "jelöltet: a régi szelvényeket évtizedeken át továbbvezették, és a "
            "kiadási év nem feltétlenül a felmérés éve.".format(latest_year, end)
        )
        return 0.55, notes
    return 0.6, notes


def evaluate_relevance(
    candidate: CrsCandidate,
    context: Optional[SpatialContext] = None,
    map_context: Optional[MapContext] = None,
    geographic_prefilter: bool = True,
) -> CandidateRelevance:
    """Egy jelölt előzetes relevanciájának kiszámítása."""
    context = context or SpatialContext()
    map_context = map_context or MapContext()

    map_type_score, map_notes = _map_type_relevance(candidate, map_context)
    scale_score, scale_notes = _scale_relevance(candidate, map_context)
    period_score, period_notes = _period_relevance(candidate, map_context)
    if geographic_prefilter:
        geo_score, blocking, geo_notes = _geographic_relevance(candidate, context)
    else:
        geo_score, blocking, geo_notes = 0.6, "", []

    relevance = CandidateRelevance(
        map_type=map_type_score,
        scale=scale_score,
        period=period_score,
        geographic=geo_score,
        category_fit=_category_fit(candidate, map_context),
        base_priority=candidate.priority,
        blocking_reason=blocking,
        notes=list(map_notes) + list(scale_notes) + list(period_notes) + list(geo_notes),
    )
    return relevance


# ---------------------------------------------------------------------------
# Katalógus szintű kiértékelés és ajánlás
# ---------------------------------------------------------------------------

def _group_allowed(
    candidate: CrsCandidate,
    map_context: MapContext,
    enable_cadastral: bool,
    enable_topographic: bool,
    enable_modern_utm: bool,
    enable_local_null: bool,
) -> Tuple[bool, str]:
    category = candidate.category
    if category in (
        CandidateCategory.HUNGARIAN_CADASTRAL, CandidateCategory.BUDAPEST_LOCAL
    ):
        if not enable_cadastral:
            return False, "A kataszteri csoport ki van kapcsolva."
        return True, ""
    if category is CandidateCategory.LOCAL_UNKNOWN:
        if not enable_local_null:
            return False, "A helyi nullmodellek csoportja ki van kapcsolva."
        return True, ""
    if category is CandidateCategory.TOPOGRAPHIC_MILITARY:
        if enable_topographic:
            return True, ""
        if map_context.map_type in (MapType.TOPOGRAPHIC, MapType.MILITARY):
            return True, ""
        return False, (
            "Topográfiai és katonai rendszer: kataszteri munkafolyamatnál nem "
            "elsődleges jelölt, ezért alapértelmezés szerint kikapcsolva indul."
        )
    if category is CandidateCategory.MODERN_UTM:
        if enable_modern_utm:
            return True, ""
        if map_context.map_type in (MapType.TOPOGRAPHIC, MapType.MILITARY):
            return True, ""
        return False, (
            "Modern UTM-rendszer: kataszteri térképeknél nem elsődleges "
            "jelölt, ezért alapértelmezés szerint kikapcsolva indul."
        )
    return True, ""


def evaluate_catalog(
    candidates: Sequence[CrsCandidate],
    context: Optional[SpatialContext] = None,
    map_context: Optional[MapContext] = None,
    geographic_prefilter: bool = True,
    enable_cadastral: bool = True,
    enable_topographic: bool = False,
    enable_modern_utm: bool = False,
    enable_local_null: bool = True,
) -> Dict[str, CandidateRelevance]:
    """Minden jelölt relevanciájának kiszámítása, csoportkapcsolókkal együtt."""
    map_context = map_context or MapContext()
    out: Dict[str, CandidateRelevance] = {}
    for candidate in candidates:
        relevance = evaluate_relevance(
            candidate, context, map_context, geographic_prefilter
        )
        allowed, reason = _group_allowed(
            candidate, map_context, enable_cadastral, enable_topographic,
            enable_modern_utm, enable_local_null,
        )
        if not allowed and not relevance.blocking_reason:
            relevance.blocking_reason = reason
        elif not allowed:
            relevance.blocking_reason = reason + " " + relevance.blocking_reason
        if not candidate.has_definition and not candidate.is_null_model:
            reason_missing = (
                "A jelölthöz nem tartozik CRS-definíció, ezért nem "
                "értékelhető ki. Illessze be a hiteles definíciót."
            )
            relevance.blocking_reason = (
                (relevance.blocking_reason + " ") if relevance.blocking_reason else ""
            ) + reason_missing
        relevance.recommended = not relevance.blocking_reason
        out[candidate.candidate_id] = relevance
    return out


def recommend_candidate_ids(
    candidates: Sequence[CrsCandidate],
    context: Optional[SpatialContext] = None,
    map_context: Optional[MapContext] = None,
    geographic_prefilter: bool = True,
    enable_cadastral: bool = True,
    enable_topographic: bool = False,
    enable_modern_utm: bool = False,
    enable_local_null: bool = True,
) -> Tuple[List[str], Dict[str, CandidateRelevance]]:
    """Az „Ajánlott jelöltek kiválasztása” gomb logikája.

    Visszatérés: ``(ajánlott azonosítók prioritási sorrendben, relevanciák)``.

    Kataszteri, 1:2880 méretarányú térképnél az eredő sorrend jellemzően:
    STG → földrajzilag releváns HÉR/HKR/HDR → a másik két hengervetület →
    VTN/helyi modell → BÖV (ha Budapest) → EOV → opcionális topográfiai és
    UTM-rendszerek.
    """
    relevances = evaluate_catalog(
        candidates, context, map_context, geographic_prefilter,
        enable_cadastral, enable_topographic, enable_modern_utm, enable_local_null,
    )
    recommended = [c for c in candidates if relevances[c.candidate_id].recommended]
    recommended.sort(
        key=lambda c: (
            -relevances[c.candidate_id].effective_priority,
            c.name_hu,
        )
    )
    return [c.candidate_id for c in recommended], relevances


def priority_order(
    candidates: Sequence[CrsCandidate],
    relevances: Dict[str, CandidateRelevance],
) -> List[str]:
    """A jelöltek **felületi** sorrendje eredő prioritás szerint.

    A definíció nélküli jelöltek is szerepelnek – azok a listában elöl
    maradhatnak, de a felület egyértelműen jelzi, hogy nem értékelhetők ki.
    Ez a sorrend soha nem befolyásolja a statisztikai rangsort.
    """
    ordered = sorted(
        candidates,
        key=lambda c: (
            -relevances[c.candidate_id].effective_priority
            if c.candidate_id in relevances
            else -float(c.priority),
            c.name_hu,
        ),
    )
    return [c.candidate_id for c in ordered]


def context_warnings(
    context: SpatialContext, map_context: MapContext
) -> List[str]:
    """A felületen megjelenítendő magyarázó figyelmeztetések."""
    warnings: List[str] = []
    if map_context.scale_denominator == 2880:
        warnings.append(
            "Az 1:2880 méretarány történeti kataszteri eredetre utalhat, de "
            "önmagában nem bizonyítja a vetületet."
        )
    if map_context.publication_year and not map_context.original_survey_year:
        warnings.append(
            "A térkép kiadási éve nem feltétlenül az eredeti felmérés éve; a "
            "plugin ezért nem zár ki történeti vetületet a kiadási év alapján."
        )
    if map_context.map_type is MapType.CADASTRAL:
        warnings.append(
            "A Gauss–Krüger és UTM-rendszerek kataszteri térképeknél nem "
            "elsődleges jelöltek."
        )
    if context.available and context.in_budapest:
        warnings.append(
            "A terület Budapestre esik: a BÖV (Budapesti Önálló Vetületi "
            "rendszer) külön jelölt, nem azonos az STG-vel."
        )
    if context.available and math.isfinite(context.span_km) and context.span_km < 8.0:
        warnings.append(
            "A vizsgált terület átmérője mindössze {0:.1f} km. Ekkora "
            "kiterjedésen a konform vetületek jellemzően nem különíthetők el "
            "egymástól; számítson „nem dönthető el egyértelműen” "
            "eredményre.".format(context.span_km)
        )
    warnings.append(
        "A helyi/VTN modell nem valódi CRS, ezért abból nem végezhető "
        "szabályos történeti CRS → EOV transzformáció."
    )
    return warnings
