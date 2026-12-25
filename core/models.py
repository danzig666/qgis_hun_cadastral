"""Tipizált adatmodellek a Hungarian Cadastral CRS Detector pluginhoz.

Ez a modul szándékosan **nem** importál sem QGIS-, sem GDAL-, sem Qt-modult,
így a matematikai mag QGIS nélkül is tesztelhető.

Koordináta-konvenciók
---------------------
*   Raszterkoordináta: ``(pixel, line)`` == ``(oszlop, sor)``.  A GDAL
    GCP-konvenciót követjük: a raszter bal felső **sarka** a ``(0.0, 0.0)``
    pont, a bal felső **pixel középpontja** a ``(0.5, 0.5)`` pont.  A sor
    index lefelé növekszik.
*   Terepi koordináta: mindig ``(x, y) == (easting, northing)``.  A magyar
    földmérési gyakorlatban használt ``Y, X`` elnevezést a plugin belső
    modelljében sehol nem használjuk.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Állandók
# ---------------------------------------------------------------------------

EOV_AUTHID = "EPSG:23700"
"""A cél- és referenciarendszer: HD72 / EOV."""

WGS84_AUTHID = "EPSG:4326"

NULL_MODEL_ID = "vtn_local"
"""Az **elsődleges** statisztikai nullmodell (``VTN – vetület nélküli vagy
helyi rendszer``) azonosítója.  Ez nem valódi CRS, és soha nem újravetíthető
geodéziai koordinátaművelettel."""

AFFINE_NULL_MODEL_ID = "local_affine_null_model"
"""A másodlagos, **diagnosztikai** nullmodell (helyi affin rendszer).  Több
szabadságfoka van, ezért elfedheti a valódi vetületi eltéréseket; a
bizonyosság megítélésénél nem ez az összehasonlítási alap."""

PLUGIN_VERSION = "1.1.3"

CATALOG_SCHEMA_VERSION = 2
"""A jelöltkatalógus sémaverziója.  Az 1-es verziójú katalógusok
automatikusan migrálódnak."""

PROJECT_SCHEMA_VERSION = 2
"""A plugin projektfájljának sémaverziója."""


class FitModel(str, Enum):
    """Az illesztési modellek."""

    SIMILARITY = "similarity"
    AFFINE = "affine"
    POLYNOMIAL2 = "polynomial2"
    TPS = "tps"

    @property
    def label_hu(self) -> str:
        return {
            FitModel.SIMILARITY: "Helmert (hasonlósági)",
            FitModel.AFFINE: "Elsőfokú affin",
            FitModel.POLYNOMIAL2: "Másodfokú polinom",
            FitModel.TPS: "Thin Plate Spline",
        }[self]

    @property
    def min_points(self) -> int:
        return {
            FitModel.SIMILARITY: 2,
            FitModel.AFFINE: 3,
            FitModel.POLYNOMIAL2: 6,
            FitModel.TPS: 3,
        }[self]


class RobustLoss(str, Enum):
    HUBER = "huber"
    TUKEY = "tukey"
    NONE = "none"


class GcpRole(str, Enum):
    CONTROL = "control"
    CHECK = "check"

    @property
    def label_hu(self) -> str:
        return {
            GcpRole.CONTROL: "kontrollpont",
            GcpRole.CHECK: "ellenőrzőpont",
        }[self]


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    UNCERTAIN = "uncertain"
    FAILED = "failed"

    @property
    def label_hu(self) -> str:
        return {
            Confidence.HIGH: "nagy valószínűséggel",
            Confidence.MEDIUM: "valószínű",
            Confidence.UNCERTAIN: "nem dönthető el egyértelműen",
            Confidence.FAILED: "egyik vizsgált jelölt sem megfelelő",
        }[self]

    @property
    def rank(self) -> int:
        return {
            Confidence.HIGH: 3,
            Confidence.MEDIUM: 2,
            Confidence.UNCERTAIN: 1,
            Confidence.FAILED: 0,
        }[self]


class WarpMode(str, Enum):
    """A 16.3. pont szerinti kimeneti transzformációs módok."""

    PROJECTION_FAITHFUL = "projection_faithful"   # A
    POLYNOMIAL2 = "polynomial2"                   # B
    TPS = "tps"                                   # C

    @property
    def label_hu(self) -> str:
        return {
            WarpMode.PROJECTION_FAITHFUL: "A – Vetülethű alapmód",
            WarpMode.POLYNOMIAL2: "B – Enyhe papírtorzulás-korrekció (másodfokú)",
            WarpMode.TPS: "C – Gumilemez / TPS-korrekció",
        }[self]


class CandidateType(str, Enum):
    """A jelölt jellege.

    A ``LOCAL_NULL_MODEL`` **nem** valódi CRS: nincs definíciója, és nem
    hajtható végre belőle geodéziai koordinátaművelet.
    """

    PROJECTED_CRS = "projected_crs"
    LOCAL_NULL_MODEL = "local_null_model"
    TOPOGRAPHIC_CRS = "topographic_crs"
    MODERN_CRS = "modern_crs"
    USER_DEFINED = "user_defined"

    @property
    def label_hu(self) -> str:
        return {
            CandidateType.PROJECTED_CRS: "vetületi rendszer",
            CandidateType.LOCAL_NULL_MODEL: "helyi nullmodell",
            CandidateType.TOPOGRAPHIC_CRS: "topográfiai rendszer",
            CandidateType.MODERN_CRS: "modern rendszer",
            CandidateType.USER_DEFINED: "felhasználói CRS",
        }[self]

    @property
    def is_real_crs(self) -> bool:
        return self is not CandidateType.LOCAL_NULL_MODEL


class CandidateCategory(str, Enum):
    """A jelölt funkcionális csoportja (a felületen ez adja a csoportosítást)."""

    HUNGARIAN_CADASTRAL = "hungarian_cadastral"
    BUDAPEST_LOCAL = "budapest_local"
    TOPOGRAPHIC_MILITARY = "topographic_military"
    MODERN_UTM = "modern_utm"
    LOCAL_UNKNOWN = "local_unknown"
    USER_DEFINED = "user_defined"

    @property
    def label_hu(self) -> str:
        return {
            CandidateCategory.HUNGARIAN_CADASTRAL:
                "Magyar kataszteri és ingatlan-nyilvántartási rendszerek",
            CandidateCategory.BUDAPEST_LOCAL: "Budapesti speciális rendszer",
            CandidateCategory.LOCAL_UNKNOWN: "Helyi és vetület nélküli modellek",
            CandidateCategory.TOPOGRAPHIC_MILITARY:
                "Topográfiai és katonai rendszerek",
            CandidateCategory.MODERN_UTM: "Modern UTM-rendszerek",
            CandidateCategory.USER_DEFINED: "Felhasználói CRS-ek",
        }[self]

    @property
    def order(self) -> int:
        """A felületi csoportok megjelenítési sorrendje."""
        return {
            CandidateCategory.HUNGARIAN_CADASTRAL: 0,
            CandidateCategory.BUDAPEST_LOCAL: 1,
            CandidateCategory.LOCAL_UNKNOWN: 2,
            CandidateCategory.TOPOGRAPHIC_MILITARY: 3,
            CandidateCategory.MODERN_UTM: 4,
            CandidateCategory.USER_DEFINED: 5,
        }[self]

    @property
    def is_optional_group(self) -> bool:
        """Kataszteri munkafolyamatnál alapból kikapcsolt csoport-e."""
        return self in (
            CandidateCategory.TOPOGRAPHIC_MILITARY,
            CandidateCategory.MODERN_UTM,
        )


class MapType(str, Enum):
    """A vizsgált térkép típusa (opcionális felhasználói metaadat)."""

    UNKNOWN = "unknown"
    CADASTRAL = "cadastral"
    TOPOGRAPHIC = "topographic"
    MILITARY = "military"
    URBAN_SURVEY = "urban_survey"
    OTHER = "other"

    @property
    def label_hu(self) -> str:
        return {
            MapType.UNKNOWN: "Automatikus / ismeretlen",
            MapType.CADASTRAL: "Kataszteri vagy ingatlan-nyilvántartási",
            MapType.TOPOGRAPHIC: "Topográfiai",
            MapType.MILITARY: "Katonai",
            MapType.URBAN_SURVEY: "Városi felmérési",
            MapType.OTHER: "Egyéb",
        }[self]


class ExportMode(str, Enum):
    """A 10. pont szerinti kimeneti stratégia."""

    HISTORICAL_TWO_STEP = "historical_two_step"
    DIRECT_EOV = "direct_eov"
    LOCAL_GCP_TO_EOV = "local_gcp_to_eov"
    BLOCKED = "blocked"

    @property
    def label_hu(self) -> str:
        return {
            ExportMode.HISTORICAL_TWO_STEP:
                "kétlépcsős: georeferálás a történeti CRS-ben, majd EOV-transzformáció",
            ExportMode.DIRECT_EOV: "közvetlen EOV-georeferálás (a forrás maga EOV)",
            ExportMode.LOCAL_GCP_TO_EOV:
                "helyi GCP-alapú EOV-illesztés (az eredeti vetület nem azonosítható)",
            ExportMode.BLOCKED: "export nem engedélyezett",
        }[self]


NOMINAL_SCALES = (
    "1:500", "1:1000", "1:1440", "1:2000", "1:2500", "1:2880",
    "1:4000", "1:5000", "1:10000", "1:25000", "egyéb", "ismeretlen",
)
"""A felületen felkínált névleges méretarányok."""


class RasterWeighting(str, Enum):
    BY_POINT_COUNT = "by_point_count"
    EQUAL_PER_RASTER = "equal_per_raster"
    BY_AREA = "by_area"


class CvStrategy(str, Enum):
    AUTO = "auto"
    LEAVE_ONE_OUT = "loo"
    SPATIAL_BLOCK = "spatial_block"
    LEAVE_ONE_RASTER_OUT = "loro"


# ---------------------------------------------------------------------------
# Bemeneti modellek
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RasterInput:
    """Egy szkennelt bemeneti raszter leírása."""

    raster_id: str
    path: str
    width: int
    height: int
    display_name: str = ""
    approximate_crs: Optional[str] = None
    approximate_geotransform: Optional[Tuple[float, ...]] = None
    band_count: int = 0
    nodata_values: Tuple[Optional[float], ...] = ()
    has_alpha: bool = False
    dpi: Optional[float] = None

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError(
                "A raszter mérete pozitív kell legyen: {0}".format(self.raster_id)
            )

    @property
    def name(self) -> str:
        return self.display_name or self.raster_id

    @property
    def pixel_area(self) -> float:
        return float(self.width) * float(self.height)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        if self.approximate_geotransform is not None:
            d["approximate_geotransform"] = list(self.approximate_geotransform)
        d["nodata_values"] = list(self.nodata_values)
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "RasterInput":
        gt = d.get("approximate_geotransform")
        return RasterInput(
            raster_id=str(d["raster_id"]),
            path=str(d["path"]),
            width=int(d["width"]),
            height=int(d["height"]),
            display_name=str(d.get("display_name", "")),
            approximate_crs=d.get("approximate_crs"),
            approximate_geotransform=tuple(float(v) for v in gt) if gt else None,
            band_count=int(d.get("band_count", 0)),
            nodata_values=tuple(d.get("nodata_values", ()) or ()),
            has_alpha=bool(d.get("has_alpha", False)),
            dpi=d.get("dpi"),
        )


@dataclass
class GcpPair:
    """Egy illesztőpont-pár: raszter pixel/sor és EOV keleti/északi."""

    gcp_id: str
    raster_id: str
    pixel: float
    line: float
    eov_easting: float
    eov_northing: float
    enabled: bool = True
    role: GcpRole = GcpRole.CONTROL
    user_weight: float = 1.0
    name: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.role, str):
            self.role = GcpRole(self.role)
        if self.user_weight <= 0.0:
            raise ValueError(
                "A pontsúly szigorúan pozitív kell legyen ({0})".format(self.gcp_id)
            )
        for value, label in (
            (self.pixel, "pixel"),
            (self.line, "line"),
            (self.eov_easting, "eov_easting"),
            (self.eov_northing, "eov_northing"),
        ):
            if not math.isfinite(float(value)):
                raise ValueError(
                    "Nem véges {0} érték a(z) {1} pontnál".format(label, self.gcp_id)
                )

    @property
    def is_control(self) -> bool:
        return self.role is GcpRole.CONTROL

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["role"] = self.role.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "GcpPair":
        return GcpPair(
            gcp_id=str(d.get("gcp_id") or new_id("gcp")),
            raster_id=str(d["raster_id"]),
            pixel=float(d["pixel"]),
            line=float(d["line"]),
            eov_easting=float(d["eov_easting"]),
            eov_northing=float(d["eov_northing"]),
            enabled=bool(d.get("enabled", True)),
            role=GcpRole(d.get("role", "control")),
            user_weight=float(d.get("user_weight", 1.0)),
            name=str(d.get("name", "")),
            note=str(d.get("note", "")),
        )


@dataclass(frozen=True)
class AreaOfUse:
    """A jelölt vetület érvényességi területe WGS84 fokban."""

    west: Optional[float] = None
    south: Optional[float] = None
    east: Optional[float] = None
    north: Optional[float] = None

    @property
    def is_defined(self) -> bool:
        return None not in (self.west, self.south, self.east, self.north)

    def contains(self, lon: float, lat: float, margin_deg: float = 0.0) -> bool:
        if not self.is_defined:
            return True
        return (
            (self.west - margin_deg) <= lon <= (self.east + margin_deg)
            and (self.south - margin_deg) <= lat <= (self.north + margin_deg)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": "bbox",
            "west": self.west,
            "south": self.south,
            "east": self.east,
            "north": self.north,
        }

    @staticmethod
    def from_dict(d: Optional[Dict[str, Any]]) -> "AreaOfUse":
        if not d:
            return AreaOfUse()
        return AreaOfUse(
            west=_opt_float(d.get("west")),
            south=_opt_float(d.get("south")),
            east=_opt_float(d.get("east")),
            north=_opt_float(d.get("north")),
        )


@dataclass(frozen=True)
class HistoricalPeriod:
    """A jelölt alkalmazási időszaka.

    A ``continued_use_to`` azt fejezi ki, hogy a rendszerben készült
    térképeket **meddig vezették tovább**.  Ez tipikusan jóval későbbi, mint
    az eredeti felmérés vége: egy 1980-as kiadású 1:2880-as szelvény alapja
    lehet 19. századi felmérés.
    """

    original_survey_from: Optional[int] = None
    original_survey_to: Optional[int] = None
    continued_use_to: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: Optional[Dict[str, Any]]) -> "HistoricalPeriod":
        if not d:
            return HistoricalPeriod()
        return HistoricalPeriod(
            original_survey_from=_opt_int(d.get("original_survey_from")),
            original_survey_to=_opt_int(d.get("original_survey_to")),
            continued_use_to=_opt_int(d.get("continued_use_to")),
        )

    @property
    def is_defined(self) -> bool:
        return any(
            v is not None
            for v in (
                self.original_survey_from,
                self.original_survey_to,
                self.continued_use_to,
            )
        )


@dataclass(frozen=True)
class GeographicPriority:
    """Földrajzi prioritási metaadat egy jelölthöz.

    A ``preferred_area`` **nem** kizárási feltétel: ha a pontfelhő ide esik,
    a jelölt előrébb kerül a felületi sorrendben és az „ajánlott jelöltek”
    listában.  Az ``exclusive`` érték csak azt jelenti, hogy a jelölt a
    területen kívül alapértelmezés szerint kikapcsolva indul – manuálisan
    ilyenkor is bekapcsolható.
    """

    preferred_area: AreaOfUse = field(default_factory=AreaOfUse)
    exclusive: bool = False
    weight: float = 1.0
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "preferred_area": self.preferred_area.to_dict(),
            "exclusive": self.exclusive,
            "weight": self.weight,
            "description": self.description,
        }

    @staticmethod
    def from_dict(d: Optional[Dict[str, Any]]) -> Optional["GeographicPriority"]:
        if not d:
            return None
        return GeographicPriority(
            preferred_area=AreaOfUse.from_dict(d.get("preferred_area")),
            exclusive=bool(d.get("exclusive", False)),
            weight=float(d.get("weight", 1.0)),
            description=str(d.get("description", "")),
        )


@dataclass
class MapContext:
    """A vizsgált térképről ismert, opcionális metaadatok.

    Minden mező elhagyható.  A plugin ezeket **kizárólag** a jelöltek
    felületi sorrendjéhez és az „ajánlott jelöltek” meghatározásához
    használja; a statisztikai rangsort soha nem írják felül.
    """

    map_type: MapType = MapType.UNKNOWN
    nominal_scale: str = "ismeretlen"
    original_survey_year: Optional[int] = None
    publication_year: Optional[int] = None
    last_update_year: Optional[int] = None
    is_budapest: Optional[bool] = None

    @property
    def scale_denominator(self) -> Optional[int]:
        """A méretarány nevezője, ha értelmezhető (``1:2880`` -> ``2880``)."""
        text = str(self.nominal_scale or "").strip().lower()
        if ":" not in text:
            return None
        try:
            return int(text.split(":", 1)[1].replace(" ", "").replace(".", ""))
        except (TypeError, ValueError):
            return None

    @property
    def earliest_known_year(self) -> Optional[int]:
        """A legkorábbi ismert évszám – ez utalhat az eredeti felmérésre."""
        years = [
            y for y in (
                self.original_survey_year,
                self.publication_year,
                self.last_update_year,
            )
            if y
        ]
        return min(years) if years else None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["map_type"] = self.map_type.value
        return d

    @staticmethod
    def from_dict(d: Optional[Dict[str, Any]]) -> "MapContext":
        if not d:
            return MapContext()
        return MapContext(
            map_type=MapType(d.get("map_type", "unknown")),
            nominal_scale=str(d.get("nominal_scale", "ismeretlen")),
            original_survey_year=_opt_int(d.get("original_survey_year")),
            publication_year=_opt_int(d.get("publication_year")),
            last_update_year=_opt_int(d.get("last_update_year")),
            is_budapest=d.get("is_budapest"),
        )


@dataclass
class CandidateRelevance:
    """Egy jelölt előzetes relevanciája a térkép ismert metaadatai alapján.

    Minden komponens 0..1 közötti.  A ``blocking_reason`` csak azt jelzi,
    hogy a jelölt **alapértelmezés szerint** kikapcsolva indul; a felhasználó
    minden esetben bekapcsolhatja.
    """

    map_type: float = 0.5
    scale: float = 0.5
    period: float = 0.5
    geographic: float = 0.5
    category_fit: float = 1.0
    base_priority: int = 50
    recommended: bool = False
    blocking_reason: str = ""
    notes: List[str] = field(default_factory=list)

    @property
    def combined(self) -> float:
        """A négy komponens átlaga (0..1)."""
        return float(
            (self.map_type + self.scale + self.period + self.geographic) / 4.0
        )

    @property
    def effective_priority(self) -> float:
        """A felületi sorrendhez használt eredő prioritás (nagyobb = előrébb).

        A képlet::

            effective = base_priority * (0.1 + 1.8 * combined) * category_fit

        A ``category_fit`` a térképtípus és a jelölt csoportja közötti
        illeszkedés szorzója (1,25 = jó illeszkedés, 1,0 = semleges,
        0,5 = erős eltérés).  Így a relevancia érdemben átrendezheti a
        sorrendet – például topográfiai térképnél a Gauss–Krüger-jelöltek a
        kataszteri rendszerek elé kerülnek –, de a **statisztikai** rangsort
        ez soha nem befolyásolja.
        """
        return (
            float(self.base_priority)
            * (0.1 + 1.8 * self.combined)
            * float(self.category_fit)
        )

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["combined"] = self.combined
        d["effective_priority"] = self.effective_priority
        return d


@dataclass(frozen=True)
class CrsCandidate:
    """Egy jelölt vetületi rendszer vagy helyi nullmodell.

    A séma 2. verziójában bevezetett mezők (``short_name``, ``category``,
    ``candidate_type``, ``priority``, ``transformable_to_eov``,
    ``historical_period``, ``typical_map_types``, ``typical_scales``,
    ``geographic_priority``, ``source_references``, ``warnings``)
    mindegyike opcionális, így az 1. verziójú katalógusok változatlanul
    betölthetők.
    """

    candidate_id: str
    name_hu: str
    name_en: str = ""
    short_name: str = ""
    category: CandidateCategory = CandidateCategory.USER_DEFINED
    candidate_type: CandidateType = CandidateType.PROJECTED_CRS
    priority: int = 50
    definition: str = ""
    definition_type: str = "WKT2_2019"
    bound_crs_definition: Optional[str] = None
    to_eov_pipeline: Optional[str] = None
    verified: bool = False
    transformable_to_eov: bool = True
    enabled_by_default: bool = True
    area_of_use: AreaOfUse = field(default_factory=AreaOfUse)
    geographic_priority: Optional[GeographicPriority] = None
    historical_period: HistoricalPeriod = field(default_factory=HistoricalPeriod)
    typical_map_types: Tuple[str, ...] = ()
    typical_scales: Tuple[str, ...] = ()
    typical_period: str = ""
    aliases: Tuple[str, ...] = ()
    source_reference: str = ""
    source_references: Tuple[str, ...] = ()
    parameter_provenance: Tuple[str, ...] = ()
    warnings: Tuple[str, ...] = ()
    notes: str = ""
    is_null_model: bool = False
    null_model_fit: str = "affine"
    reconstruction_hint: Optional[Dict[str, Any]] = None

    @property
    def name(self) -> str:
        return self.name_hu or self.name_en or self.candidate_id

    @property
    def label(self) -> str:
        """Rövidítéssel kiegészített megjelenítési név."""
        if self.short_name:
            return "{0} – {1}".format(self.short_name, self.name)
        return self.name

    @property
    def has_definition(self) -> bool:
        return bool(self.definition and self.definition.strip()) or self.is_null_model

    @property
    def to_eov_operation(self) -> Optional[str]:
        """A séma 2. verziójának elnevezése a ``to_eov_pipeline`` mezőre."""
        return self.to_eov_pipeline

    @property
    def can_transform_to_eov(self) -> bool:
        """Végezhető-e belőle geodéziai CRS -> EOV koordinátaművelet."""
        if self.is_null_model or self.candidate_type is CandidateType.LOCAL_NULL_MODEL:
            return False
        return bool(self.transformable_to_eov and self.has_definition)

    @property
    def null_model_primary_fit(self) -> "FitModel":
        return (
            FitModel.SIMILARITY
            if str(self.null_model_fit).lower() == "similarity"
            else FitModel.AFFINE
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.candidate_id,
            "name_hu": self.name_hu,
            "name_en": self.name_en,
            "short_name": self.short_name,
            "category": self.category.value,
            "candidate_type": self.candidate_type.value,
            "enabled_by_default": self.enabled_by_default,
            "priority": self.priority,
            "definition_type": self.definition_type,
            "definition": self.definition,
            "bound_crs_definition": self.bound_crs_definition,
            "to_eov_operation": self.to_eov_pipeline,
            "verified": self.verified,
            "transformable_to_eov": self.transformable_to_eov,
            "area_of_use": self.area_of_use.to_dict(),
            "geographic_priority": (
                self.geographic_priority.to_dict() if self.geographic_priority else None
            ),
            "historical_period": self.historical_period.to_dict(),
            "typical_map_types": list(self.typical_map_types),
            "typical_scales": list(self.typical_scales),
            "typical_period": self.typical_period,
            "aliases": list(self.aliases),
            "source_references": list(self.source_references or ()),
            "parameter_provenance": list(self.parameter_provenance),
            "warnings": list(self.warnings),
            "notes": self.notes,
            "is_null_model": self.is_null_model,
            "null_model_fit": self.null_model_fit,
            "reconstruction_hint": self.reconstruction_hint,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "CrsCandidate":
        """Séma 1. és 2. verziójú bejegyzés beolvasása."""
        is_null = bool(d.get("is_null_model", False))
        raw_type = d.get("candidate_type")
        if raw_type:
            candidate_type = CandidateType(raw_type)
        elif is_null:
            candidate_type = CandidateType.LOCAL_NULL_MODEL
        else:
            candidate_type = CandidateType.PROJECTED_CRS
        raw_category = d.get("category")
        if raw_category:
            category = CandidateCategory(raw_category)
        elif candidate_type is CandidateType.LOCAL_NULL_MODEL:
            category = CandidateCategory.LOCAL_UNKNOWN
        else:
            category = CandidateCategory.HUNGARIAN_CADASTRAL

        # A séma 1. verziójában a mező neve ``to_eov_pipeline`` volt.
        operation = d.get("to_eov_operation", d.get("to_eov_pipeline"))

        sources = d.get("source_references")
        single_source = str(d.get("source_reference", "") or "")
        if not sources and single_source:
            sources = [single_source]

        transformable = d.get("transformable_to_eov")
        if transformable is None:
            transformable = candidate_type is not CandidateType.LOCAL_NULL_MODEL

        return CrsCandidate(
            candidate_id=str(d["id"]),
            name_hu=str(d.get("name_hu", d.get("id"))),
            name_en=str(d.get("name_en", "")),
            short_name=str(d.get("short_name", "")),
            category=category,
            candidate_type=candidate_type,
            priority=int(d.get("priority", 50)),
            definition=str(d.get("definition") or ""),
            definition_type=str(d.get("definition_type", "WKT2_2019")),
            bound_crs_definition=d.get("bound_crs_definition"),
            to_eov_pipeline=operation,
            verified=bool(d.get("verified", False)),
            transformable_to_eov=bool(transformable),
            enabled_by_default=bool(d.get("enabled_by_default", True)),
            area_of_use=AreaOfUse.from_dict(d.get("area_of_use")),
            geographic_priority=GeographicPriority.from_dict(
                d.get("geographic_priority")
            ),
            historical_period=HistoricalPeriod.from_dict(d.get("historical_period")),
            typical_map_types=tuple(d.get("typical_map_types", ()) or ()),
            typical_scales=tuple(d.get("typical_scales", ()) or ()),
            typical_period=str(d.get("typical_period", "")),
            aliases=tuple(d.get("aliases", ()) or ()),
            source_reference=single_source or (sources[0] if sources else ""),
            source_references=tuple(sources or ()),
            parameter_provenance=tuple(d.get("parameter_provenance", ()) or ()),
            warnings=tuple(d.get("warnings", ()) or ()),
            notes=str(d.get("notes", "")),
            is_null_model=is_null or candidate_type is CandidateType.LOCAL_NULL_MODEL,
            null_model_fit=str(d.get("null_model_fit", "affine")),
            reconstruction_hint=d.get("reconstruction_hint"),
        )


# ---------------------------------------------------------------------------
# Illesztési eredmények
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TransformParams:
    """Egy raszterhez illesztett 2D lineáris transzformáció.

    A transzformáció alakja::

        x = a0 + a1 * pixel + a2 * line
        y = b0 + b1 * pixel + b2 * line
    """

    a0: float
    a1: float
    a2: float
    b0: float
    b1: float
    b2: float
    model: FitModel = FitModel.AFFINE

    def as_matrix(self) -> List[List[float]]:
        return [[self.a1, self.a2], [self.b1, self.b2]]

    def as_geotransform(self) -> Tuple[float, float, float, float, float, float]:
        """GDAL geotranszformáció ``(originX, pxW, rowRot, originY, colRot, pxH)``.

        A GDAL geotranszformáció a pixel **sarok** koordinátákra vonatkozik,
        pontosan úgy, ahogyan ez a lineáris modell is (lásd a modul
        dokumentációját), ezért közvetlenül átvehető.
        """
        return (self.a0, self.a1, self.a2, self.b0, self.b1, self.b2)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["model"] = self.model.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "TransformParams":
        return TransformParams(
            a0=float(d["a0"]), a1=float(d["a1"]), a2=float(d["a2"]),
            b0=float(d["b0"]), b1=float(d["b1"]), b2=float(d["b2"]),
            model=FitModel(d.get("model", "affine")),
        )


@dataclass(frozen=True)
class LinearDecomposition:
    """Az affin mátrix lineáris részének felbontása (SVD / polárfelbontás)."""

    rotation_deg: float
    scale_major: float
    scale_minor: float
    shear: float
    determinant: float
    is_mirrored: bool
    anisotropy: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FitDiagnostics:
    """Egy modellillesztés részletes hibastatisztikái (EOV méterben)."""

    n_points: int = 0
    rmse: float = float("nan")
    weighted_rmse: float = float("nan")
    median_error: float = float("nan")
    mad: float = float("nan")
    p68: float = float("nan")
    p90: float = float("nan")
    p95: float = float("nan")
    max_error: float = float("nan")
    bias_east: float = float("nan")
    bias_north: float = float("nan")
    mean_vector_length: float = float("nan")
    inlier_ratio: float = float("nan")
    outlier_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ModelResult:
    """Egy (jelölt, illesztési modell) párhoz tartozó teljes eredmény."""

    model: FitModel
    params_per_raster: Dict[str, TransformParams] = field(default_factory=dict)
    decomposition_per_raster: Dict[str, LinearDecomposition] = field(default_factory=dict)
    train: FitDiagnostics = field(default_factory=FitDiagnostics)
    validation: FitDiagnostics = field(default_factory=FitDiagnostics)
    rmse_per_raster: Dict[str, float] = field(default_factory=dict)
    rmse_per_fold: Dict[str, float] = field(default_factory=dict)
    residuals: List["ResidualRecord"] = field(default_factory=list)
    robust_weights: Dict[str, float] = field(default_factory=dict)
    is_inlier: Dict[str, bool] = field(default_factory=dict)
    exclusion_reason: Dict[str, str] = field(default_factory=dict)
    estimated_scale_m_per_pixel: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    failed: bool = False
    failure_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model": self.model.value,
            "params_per_raster": {
                k: v.to_dict() for k, v in self.params_per_raster.items()
            },
            "decomposition_per_raster": {
                k: v.to_dict() for k, v in self.decomposition_per_raster.items()
            },
            "train": self.train.to_dict(),
            "validation": self.validation.to_dict(),
            "rmse_per_raster": dict(self.rmse_per_raster),
            "rmse_per_fold": dict(self.rmse_per_fold),
            "robust_weights": dict(self.robust_weights),
            "is_inlier": dict(self.is_inlier),
            "exclusion_reason": dict(self.exclusion_reason),
            "estimated_scale_m_per_pixel": dict(self.estimated_scale_m_per_pixel),
            "warnings": list(self.warnings),
            "failed": self.failed,
            "failure_reason": self.failure_reason,
            "residuals": [r.to_dict() for r in self.residuals],
        }


@dataclass(frozen=True)
class ResidualRecord:
    """Egyetlen pont maradékhibája egy adott jelölt/modell mellett."""

    raster_id: str
    gcp_id: str
    candidate_id: str
    model: str
    observed_e: float
    observed_n: float
    predicted_e: float
    predicted_n: float
    residual_e: float
    residual_n: float
    residual_length: float
    weight: float
    robust_weight: float
    is_inlier: bool
    fold_id: int
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SpatialTrendDiagnostics:
    """A residualok térbeli szerkezetének mutatói."""

    corr_re_east: float = float("nan")
    corr_re_north: float = float("nan")
    corr_rn_east: float = float("nan")
    corr_rn_north: float = float("nan")
    corr_len_dist_centroid: float = float("nan")
    linear_trend_r2: float = float("nan")
    quadratic_surface_r2: float = float("nan")
    per_raster_trend_direction_deg: Dict[str, float] = field(default_factory=dict)
    largest_coherent_patch_ratio: float = float("nan")
    trend_score: float = float("nan")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CandidateResult:
    """Egy jelölt vetület teljes kiértékelése."""

    candidate_id: str
    candidate_name: str = ""
    short_name: str = ""
    category: CandidateCategory = CandidateCategory.USER_DEFINED
    candidate_type: CandidateType = CandidateType.PROJECTED_CRS
    enabled_by_default: bool = True
    verified: bool = False
    area_ok: bool = True
    is_null_model: bool = False
    model_results: Dict[str, ModelResult] = field(default_factory=dict)
    primary_model: FitModel = FitModel.SIMILARITY
    cv_rmse: float = float("inf")
    cv_rmse_affine: float = float("inf")
    train_rmse: float = float("inf")
    median_error: float = float("inf")
    p95_error: float = float("inf")
    max_error: float = float("inf")
    inlier_ratio: float = 0.0
    trend: SpatialTrendDiagnostics = field(default_factory=SpatialTrendDiagnostics)
    trend_score: float = float("inf")
    affine_anisotropy: float = float("nan")
    affine_shear: float = float("nan")
    helmert_affine_gap: float = float("nan")
    roundtrip_error_m: float = float("nan")
    failed_transform_count: int = 0
    bootstrap_win_probability: float = 0.0
    rank_stability: float = 0.0
    equivalence_group: int = 0
    equivalent_with: List[str] = field(default_factory=list)
    composite_score: float = float("inf")
    confidence: Confidence = Confidence.UNCERTAIN
    transform_available: bool = False
    transformable_to_eov: bool = True
    relevance: CandidateRelevance = field(default_factory=CandidateRelevance)
    improvement_over_local: float = float("nan")
    improvement_over_local_affine: float = float("nan")
    auto_export_allowed: bool = False
    recommended_export_mode: ExportMode = ExportMode.BLOCKED
    warnings: List[str] = field(default_factory=list)
    rank: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "candidate_name": self.candidate_name,
            "verified": self.verified,
            "area_ok": self.area_ok,
            "is_null_model": self.is_null_model,
            "primary_model": self.primary_model.value,
            "cv_rmse": _jsonable(self.cv_rmse),
            "cv_rmse_affine": _jsonable(self.cv_rmse_affine),
            "train_rmse": _jsonable(self.train_rmse),
            "median_error": _jsonable(self.median_error),
            "p95_error": _jsonable(self.p95_error),
            "max_error": _jsonable(self.max_error),
            "inlier_ratio": _jsonable(self.inlier_ratio),
            "trend": self.trend.to_dict(),
            "trend_score": _jsonable(self.trend_score),
            "affine_anisotropy": _jsonable(self.affine_anisotropy),
            "affine_shear": _jsonable(self.affine_shear),
            "helmert_affine_gap": _jsonable(self.helmert_affine_gap),
            "roundtrip_error_m": _jsonable(self.roundtrip_error_m),
            "failed_transform_count": self.failed_transform_count,
            "bootstrap_win_probability": _jsonable(self.bootstrap_win_probability),
            "rank_stability": _jsonable(self.rank_stability),
            "equivalence_group": self.equivalence_group,
            "equivalent_with": list(self.equivalent_with),
            "composite_score": _jsonable(self.composite_score),
            "confidence": self.confidence.value,
            "transform_available": self.transform_available,
            "transformable_to_eov": self.transformable_to_eov,
            "short_name": self.short_name,
            "category": self.category.value,
            "candidate_type": self.candidate_type.value,
            "enabled_by_default": self.enabled_by_default,
            "relevance": self.relevance.to_dict(),
            "improvement_over_local": _jsonable(self.improvement_over_local),
            "improvement_over_local_affine": _jsonable(
                self.improvement_over_local_affine
            ),
            "auto_export_allowed": self.auto_export_allowed,
            "recommended_export_mode": self.recommended_export_mode.value,
            "warnings": list(self.warnings),
            "rank": self.rank,
            "model_results": {k: v.to_dict() for k, v in self.model_results.items()},
        }


@dataclass
class CoverageDiagnostics:
    """A GCP-k térbeli eloszlásának diagnosztikája."""

    total_points: int = 0
    enabled_points: int = 0
    control_points: int = 0
    check_points: int = 0
    points_per_raster: Dict[str, int] = field(default_factory=dict)
    hull_area_m2: float = 0.0
    hull_area_ratio_per_raster: Dict[str, float] = field(default_factory=dict)
    min_nn_distance_m: float = float("nan")
    median_nn_distance_m: float = float("nan")
    condition_number: float = float("nan")
    collinearity: float = float("nan")
    clustering_index: float = float("nan")
    largest_gap_m: float = float("nan")
    edge_coverage_ratio_per_raster: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    severe: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BootstrapResult:
    iterations: int = 0
    win_probability: Dict[str, float] = field(default_factory=dict)
    rank_stability: Dict[str, float] = field(default_factory=dict)
    best_second_gap_median: float = float("nan")
    best_second_gap_ci: Tuple[float, float] = (float("nan"), float("nan"))
    unstable: bool = False
    seed: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["best_second_gap_ci"] = list(self.best_second_gap_ci)
        return d


@dataclass
class AnalysisSettings:
    """Az elemzés összes felhasználói paramétere."""

    models: Tuple[FitModel, ...] = (FitModel.SIMILARITY, FitModel.AFFINE)
    primary_model: FitModel = FitModel.SIMILARITY
    allow_mirroring: bool = False
    diagnose_mirroring: bool = True

    robust_loss: RobustLoss = RobustLoss.HUBER
    huber_k: float = 1.345
    tukey_c: float = 4.685
    irls_iterations: int = 25
    irls_tolerance: float = 1e-6

    ransac_enabled: bool = True
    ransac_iterations: int = 500
    ransac_threshold_m: float = 5.0
    ransac_min_inlier_ratio: float = 0.5
    random_seed: int = 20240101

    cv_strategy: CvStrategy = CvStrategy.AUTO
    cv_folds: int = 5
    cv_loo_max_points: int = 40
    leave_one_raster_out: bool = False

    bootstrap_enabled: bool = True
    bootstrap_iterations: int = 500
    bootstrap_quick_iterations: int = 100
    quick_mode: bool = False

    raster_weighting: RasterWeighting = RasterWeighting.BY_POINT_COUNT
    use_user_weights: bool = True

    area_filter_enabled: bool = True
    area_filter_margin_deg: float = 0.5
    run_out_of_area_candidates: bool = True

    geographic_prefilter: bool = True
    enable_cadastral_systems: bool = True
    enable_topographic_systems: bool = False
    enable_modern_utm: bool = False
    enable_local_null_models: bool = True
    allow_unverified_crs: bool = True

    high_conf_win_prob: float = 0.90
    high_conf_relative_gain: float = 0.15
    high_conf_min_gap_m: float = 1.0
    medium_conf_win_prob: float = 0.70
    medium_conf_relative_gain: float = 0.05

    composite_weights: Dict[str, float] = field(
        default_factory=lambda: {
            "cv_rmse": 0.50,
            "p95": 0.15,
            "trend": 0.15,
            "anisotropy": 0.10,
            "inlier": 0.10,
        }
    )

    auto_export_on_high_confidence: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["models"] = [m.value for m in self.models]
        d["primary_model"] = self.primary_model.value
        d["robust_loss"] = self.robust_loss.value
        d["cv_strategy"] = self.cv_strategy.value
        d["raster_weighting"] = self.raster_weighting.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "AnalysisSettings":
        base = AnalysisSettings()
        if not d:
            return base
        kwargs: Dict[str, Any] = {}
        for key, value in d.items():
            if key == "models":
                kwargs["models"] = tuple(FitModel(v) for v in value)
            elif key == "primary_model":
                kwargs["primary_model"] = FitModel(value)
            elif key == "robust_loss":
                kwargs["robust_loss"] = RobustLoss(value)
            elif key == "cv_strategy":
                kwargs["cv_strategy"] = CvStrategy(value)
            elif key == "raster_weighting":
                kwargs["raster_weighting"] = RasterWeighting(value)
            elif hasattr(base, key):
                kwargs[key] = value
        return AnalysisSettings(**kwargs)


@dataclass
class AnalysisResult:
    """A teljes elemzés eredménye."""

    project_name: str = ""
    created_at: str = ""
    settings: AnalysisSettings = field(default_factory=AnalysisSettings)
    map_context: MapContext = field(default_factory=MapContext)
    spatial_context: Dict[str, Any] = field(default_factory=dict)
    rasters: List[RasterInput] = field(default_factory=list)
    gcps: List[GcpPair] = field(default_factory=list)
    coverage: CoverageDiagnostics = field(default_factory=CoverageDiagnostics)
    candidates: List[CandidateResult] = field(default_factory=list)
    bootstrap: BootstrapResult = field(default_factory=BootstrapResult)
    selected_candidate_id: Optional[str] = None
    manual_override: bool = False
    confidence: Confidence = Confidence.UNCERTAIN
    warnings: List[str] = field(default_factory=list)
    environment: Dict[str, str] = field(default_factory=dict)
    log_lines: List[str] = field(default_factory=list)

    @property
    def ranked(self) -> List[CandidateResult]:
        return sorted(self.candidates, key=lambda c: c.rank)

    @property
    def best(self) -> Optional[CandidateResult]:
        ranked = [c for c in self.ranked if not c.is_null_model]
        return ranked[0] if ranked else None

    def candidate(self, candidate_id: str) -> Optional[CandidateResult]:
        for c in self.candidates:
            if c.candidate_id == candidate_id:
                return c
        return None

    @property
    def local_null_model(self) -> Optional[CandidateResult]:
        """Az elsődleges (helyi similarity) nullmodell eredménye."""
        exact = self.candidate(NULL_MODEL_ID)
        if exact is not None:
            return exact
        for c in self.candidates:
            if c.is_null_model:
                return c
        return None

    @property
    def local_affine_null_model(self) -> Optional[CandidateResult]:
        return self.candidate(AFFINE_NULL_MODEL_ID)

    @property
    def winner(self) -> Optional[CandidateResult]:
        """A rangsor első helyezettje, a nullmodelleket is beleértve."""
        ranked = self.ranked
        return ranked[0] if ranked else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": "hccd-analysis/1",
            "plugin_version": PLUGIN_VERSION,
            "project_name": self.project_name,
            "created_at": self.created_at,
            "settings": self.settings.to_dict(),
            "map_context": self.map_context.to_dict(),
            "spatial_context": dict(self.spatial_context),
            "rasters": [r.to_dict() for r in self.rasters],
            "gcps": [g.to_dict() for g in self.gcps],
            "coverage": self.coverage.to_dict(),
            "candidates": [c.to_dict() for c in self.ranked],
            "bootstrap": self.bootstrap.to_dict(),
            "selected_candidate_id": self.selected_candidate_id,
            "manual_override": self.manual_override,
            "confidence": self.confidence.value,
            "warnings": list(self.warnings),
            "environment": dict(self.environment),
            "log_lines": list(self.log_lines),
        }


@dataclass
class ExportSettings:
    """A raszterexport paraméterei."""

    output_dir: str = ""
    warp_mode: WarpMode = WarpMode.PROJECTION_FAITHFUL
    resampling: str = "bilinear"
    resolution_mode: str = "auto_square"   # keep | auto_square | manual | reference
    manual_pixel_size: Optional[float] = None
    reference_raster: Optional[str] = None
    output_format: str = "GTiff"           # GTiff | COG | GPKG | VRT
    compression: str = "DEFLATE"
    build_overviews: bool = True
    write_source_crs_output: bool = True
    write_eov_output: bool = True
    build_mosaic: bool = False
    mosaic_name: str = "mozaik_EOV.tif"
    clip_extent: Optional[Tuple[float, float, float, float]] = None
    raster_priority: Tuple[str, ...] = ()
    approved_unverified: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["warp_mode"] = self.warp_mode.value
        if self.clip_extent:
            d["clip_extent"] = list(self.clip_extent)
        d["raster_priority"] = list(self.raster_priority)
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "ExportSettings":
        base = ExportSettings()
        if not d:
            return base
        kwargs: Dict[str, Any] = {}
        for key, value in d.items():
            if key == "warp_mode":
                kwargs["warp_mode"] = WarpMode(value)
            elif key == "clip_extent" and value:
                kwargs["clip_extent"] = tuple(float(v) for v in value)
            elif key == "raster_priority" and value:
                kwargs["raster_priority"] = tuple(str(v) for v in value)
            elif hasattr(base, key):
                kwargs[key] = value
        return ExportSettings(**kwargs)


# ---------------------------------------------------------------------------
# Segédfüggvények
# ---------------------------------------------------------------------------

def new_id(prefix: str) -> str:
    """Rövid, olvasható egyedi azonosító."""
    return "{0}_{1}".format(prefix, uuid.uuid4().hex[:8])


def _opt_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    return float(value)


def _opt_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _jsonable(value: Any) -> Any:
    """A ``inf`` / ``nan`` értékeket JSON-ban ``None``-ra cseréljük."""
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
    return value


def sequential_gcp_id(existing: Sequence[str], prefix: str = "P") -> str:
    """Következő szabad ``P1``, ``P2`` ... azonosító."""
    used = set(existing)
    index = 1
    while True:
        candidate = "{0}{1}".format(prefix, index)
        if candidate not in used:
            return candidate
        index += 1
