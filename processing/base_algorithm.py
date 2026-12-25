"""Közös alaposztály és segédfüggvények a Processing algoritmusokhoz.

Az algoritmusok **ugyanazt** a matematikai magot használják, mint a
grafikus felület; itt csak a paraméterek beolvasása és a kimenetek
összerakása történik.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterNumber,
    QgsProcessingParameterString,
)
from qgis.PyQt.QtGui import QIcon

from ..core.analysis import AnalysisFeedback
from ..core.crs_catalog import CatalogError, CrsCatalog, default_catalog_path
from ..core.models import (
    AnalysisSettings,
    CandidateCategory,
    CvStrategy,
    FitModel,
    GcpPair,
    MapContext,
    MapType,
    NOMINAL_SCALES,
    RasterInput,
    RasterWeighting,
    RobustLoss,
    new_id,
)
from ..core.recommendation import (
    build_spatial_context,
    recommend_candidate_ids,
)
from ..core.project_io import ProjectIOError, import_gcps

MODEL_CHOICES = ["Helmert (hasonlósági)", "Elsőfokú affin", "Mindkettő"]
CV_CHOICES = [
    "automatikus",
    "leave-one-out",
    "térbeli blokkos",
    "raszterenkénti kihagyás",
]
WEIGHTING_CHOICES = [
    "pontszám szerinti",
    "raszterenként azonos",
    "területi kiterjedés szerinti",
]
LOSS_CHOICES = ["Huber", "Tukey", "nincs (csak legkisebb négyzetek)"]
RESAMPLING_CHOICES = ["near", "bilinear", "cubic", "cubicspline", "lanczos"]
WARP_MODE_CHOICES = [
    "A – vetülethű (Helmert/affin)",
    "B – másodfokú polinomos korrekció",
    "C – TPS (gumilemez)",
]
FORMAT_CHOICES = ["GTiff", "COG", "GPKG", "VRT"]
RESOLUTION_CHOICES = [
    "eredeti becsült talajfelbontás",
    "automatikus négyzetes pixel",
    "kézi pixelméret",
    "referenciaraszter pixelmérete",
]

MAP_TYPE_CHOICES = [t.label_hu for t in MapType]
MAP_TYPE_VALUES = list(MapType)
SCALE_CHOICES = list(NOMINAL_SCALES)

CANDIDATE_GROUP_CHOICES = [c.label_hu for c in CandidateCategory]
CANDIDATE_GROUP_VALUES = list(CandidateCategory)

UNKNOWN_YEAR = 0
"""A ``0`` évszám jelentése: „nem ismert”. Így a Processing számmezői
opcionálisként is működnek, és a régi modellek is futnak."""


class ProcessingFeedbackAdapter(AnalysisFeedback):
    """A Processing ``QgsProcessingFeedback`` illesztése az elemzési maghoz."""

    def __init__(self, feedback: Any) -> None:
        self._feedback = feedback

    def set_progress(self, percent: float) -> None:
        try:
            self._feedback.setProgress(float(percent))
        except Exception:  # pragma: no cover
            pass

    def push_info(self, message: str) -> None:
        try:
            self._feedback.pushInfo(str(message))
        except Exception:  # pragma: no cover
            pass

    def push_warning(self, message: str) -> None:
        try:
            self._feedback.pushWarning(str(message))
        except Exception:  # pragma: no cover
            self.push_info(message)

    def is_canceled(self) -> bool:
        try:
            return bool(self._feedback.isCanceled())
        except Exception:  # pragma: no cover
            return False


class HccdAlgorithmBase(QgsProcessingAlgorithm):
    """Közös viselkedés minden algoritmushoz."""

    def group(self) -> str:
        return "Kataszteri vetületfelismerő"

    def groupId(self) -> str:  # noqa: N802
        return "hccd"

    def icon(self) -> QIcon:
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "icons", "icon.svg",
        )
        return QIcon(path) if os.path.isfile(path) else QIcon()

    def createInstance(self):  # noqa: N802
        return type(self)()

    # -- közös paraméterek ------------------------------------------------
    def add_raster_parameters(self) -> None:
        self.addParameter(
            QgsProcessingParameterString(
                "RASTERS",
                "Raszterek elérési útjai (pontosvesszővel elválasztva)",
                multiLine=True,
            )
        )

    def add_gcp_parameters(self) -> None:
        self.addParameter(
            QgsProcessingParameterFile(
                "GCP_TABLE",
                "Illesztőpont-tábla (CSV, TSV, .points, GeoPackage vagy JSON)",
                behavior=QgsProcessingParameterFile.File,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                "GCP_REFERENCE_CRS",
                "Az illesztőpontok referencia-CRS-e (kötelezően EPSG:23700)",
                defaultValue="EPSG:23700",
            )
        )

    def add_catalog_parameters(self) -> None:
        self.addParameter(
            QgsProcessingParameterFile(
                "CATALOG",
                "Jelöltkatalógus (JSON); üresen a beépített katalógus",
                behavior=QgsProcessingParameterFile.File,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                "CANDIDATES",
                "Engedélyezett jelöltek azonosítói (vesszővel); üresen az "
                "alapértelmezés szerint engedélyezettek",
                defaultValue="",
                optional=True,
            )
        )

    def add_analysis_parameters(self) -> None:
        self.addParameter(
            QgsProcessingParameterEnum(
                "MODELS", "Illesztési modellek", options=MODEL_CHOICES,
                defaultValue=2,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "LOSS", "Robusztus súlyfüggvény", options=LOSS_CHOICES,
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "RANSAC_ITERATIONS", "RANSAC iterációszám",
                type=QgsProcessingParameterNumber.Integer, defaultValue=500,
                minValue=0, maxValue=100000,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "RANSAC_THRESHOLD", "RANSAC küszöb (EOV méter)",
                type=QgsProcessingParameterNumber.Double, defaultValue=5.0,
                minValue=0.001,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "RANSAC_MIN_INLIER", "Minimális inlier-arány",
                type=QgsProcessingParameterNumber.Double, defaultValue=0.5,
                minValue=0.0, maxValue=1.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "SEED", "Véletlenmag (reprodukálhatóság)",
                type=QgsProcessingParameterNumber.Integer, defaultValue=20240101,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "CV", "Keresztvalidáció", options=CV_CHOICES, defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "CV_FOLDS", "Térbeli foldok száma",
                type=QgsProcessingParameterNumber.Integer, defaultValue=5,
                minValue=2, maxValue=50,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "BOOTSTRAP", "Bootstrap-ismétlések száma (0 = kikapcsolva)",
                type=QgsProcessingParameterNumber.Integer, defaultValue=500,
                minValue=0, maxValue=100000,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "WEIGHTING", "Raszterek súlyozása", options=WEIGHTING_CHOICES,
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "ALLOW_MIRRORING",
                "Tükrözés engedélyezése (diagnosztikai; alapból kikapcsolva)",
                defaultValue=False,
            )
        )

    def add_context_parameters(self) -> None:
        """A térkép opcionális metaadatai és a jelöltcsoport-kapcsolók.

        Mindegyik paraméter opcionális és dokumentált alapértékkel
        rendelkezik, ezért a séma 1. verziójában készült modellek és
        batch-folyamatok változatlanul futnak.
        """
        self.addParameter(
            QgsProcessingParameterEnum(
                "MAP_TYPE", "Térkép típusa", options=MAP_TYPE_CHOICES,
                defaultValue=0, optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                "NOMINAL_SCALE",
                "Névleges méretarány (például 1:2880); üresen ismeretlen",
                defaultValue="", optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "ORIGINAL_SURVEY_YEAR",
                "Eredeti felmérés éve (0 = nem ismert)",
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=UNKNOWN_YEAR, minValue=0, maxValue=2200, optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "MAP_PUBLICATION_YEAR",
                "Kiadás vagy másolás éve (0 = nem ismert)",
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=UNKNOWN_YEAR, minValue=0, maxValue=2200, optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "LAST_UPDATE_YEAR",
                "Utolsó változásvezetés éve (0 = nem ismert)",
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=UNKNOWN_YEAR, minValue=0, maxValue=2200, optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "CANDIDATE_GROUPS",
                "Vizsgálandó jelöltcsoportok (üresen: a csoportkapcsolók döntenek)",
                options=CANDIDATE_GROUP_CHOICES, allowMultiple=True,
                defaultValue=[], optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "ENABLE_CADASTRAL_SYSTEMS",
                "Magyar kataszteri rendszerek engedélyezése", defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "ENABLE_TOPOGRAPHIC_SYSTEMS",
                "Topográfiai és katonai rendszerek engedélyezése",
                defaultValue=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "ENABLE_MODERN_UTM",
                "Modern UTM-rendszerek engedélyezése", defaultValue=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "ENABLE_LOCAL_NULL_MODELS",
                "Helyi / vetület nélküli nullmodellek engedélyezése",
                defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "GEOGRAPHIC_PREFILTER",
                "Földrajzi előszűrés (Budapest, UTM- és GK-zóna)",
                defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "ALLOW_UNVERIFIED_CRS",
                "Nem ellenőrzött CRS-definíciók vizsgálata engedélyezett",
                defaultValue=True,
            )
        )

    # -- paraméterek feldolgozása -----------------------------------------
    def read_rasters(self, parameters: Dict[str, Any], context: Any) -> List[RasterInput]:
        raw = self.parameterAsString(parameters, "RASTERS", context) or ""
        paths = [p.strip() for p in raw.replace("\n", ";").split(";") if p.strip()]
        if not paths:
            raise QgsProcessingException("Legalább egy rasztert meg kell adni.")
        rasters: List[RasterInput] = []
        for index, path in enumerate(paths):
            rasters.append(self.describe_raster(path, "raster{0}".format(index + 1)))
        return rasters

    @staticmethod
    def describe_raster(path: str, raster_id: str) -> RasterInput:
        """A raszter metaadatainak beolvasása a GDAL API-val."""
        if not os.path.isfile(path):
            raise QgsProcessingException("A raszter nem található: {0}".format(path))
        from ..core.gdal_utils import gdal_modules

        gdal, _ogr, _osr = gdal_modules()
        dataset = gdal.Open(path, gdal.GA_ReadOnly)
        if dataset is None:
            raise QgsProcessingException(
                "A raszter nem nyitható meg: {0}".format(path)
            )
        nodata = []
        has_alpha = False
        for band_index in range(1, dataset.RasterCount + 1):
            band = dataset.GetRasterBand(band_index)
            nodata.append(band.GetNoDataValue())
            if band.GetColorInterpretation() == gdal.GCI_AlphaBand:
                has_alpha = True
        gt = dataset.GetGeoTransform(can_return_null=True)
        projection = dataset.GetProjection()
        info = RasterInput(
            raster_id=raster_id,
            path=path,
            width=int(dataset.RasterXSize),
            height=int(dataset.RasterYSize),
            display_name=os.path.splitext(os.path.basename(path))[0],
            approximate_crs=projection or None,
            approximate_geotransform=tuple(gt) if gt else None,
            band_count=int(dataset.RasterCount),
            nodata_values=tuple(nodata),
            has_alpha=has_alpha,
        )
        dataset = None
        return info

    def read_gcps(
        self, parameters: Dict[str, Any], context: Any,
        rasters: Sequence[RasterInput], feedback: Any,
    ) -> List[GcpPair]:
        path = self.parameterAsFile(parameters, "GCP_TABLE", context)
        reference = (
            self.parameterAsString(parameters, "GCP_REFERENCE_CRS", context) or ""
        ).strip().upper()
        if reference and reference not in ("EPSG:23700", "23700"):
            raise QgsProcessingException(
                "Az illesztőpontok referencia-CRS-ének EPSG:23700-nak kell lennie; "
                "kapott: {0}. Előbb transzformálja a pontokat EOV-ba.".format(reference)
            )
        try:
            gcps, problems = import_gcps(path, rasters[0].raster_id if rasters else "raster1")
        except ProjectIOError as exc:
            raise QgsProcessingException(str(exc)) from exc
        for problem in problems:
            feedback.pushWarning("GCP-import: {0}".format(problem))
        if not gcps:
            raise QgsProcessingException(
                "Az illesztőpont-táblából egyetlen érvényes pont sem olvasható be."
            )
        known = {r.raster_id for r in rasters}
        known |= {r.display_name for r in rasters}
        by_name = {r.display_name: r.raster_id for r in rasters}
        by_file = {os.path.basename(r.path): r.raster_id for r in rasters}
        for gcp in gcps:
            if gcp.raster_id in {r.raster_id for r in rasters}:
                continue
            if gcp.raster_id in by_name:
                gcp.raster_id = by_name[gcp.raster_id]
            elif os.path.basename(gcp.raster_id) in by_file:
                gcp.raster_id = by_file[os.path.basename(gcp.raster_id)]
            elif len(rasters) == 1:
                gcp.raster_id = rasters[0].raster_id
            else:
                raise QgsProcessingException(
                    "A(z) {0} pont ismeretlen raszterre hivatkozik: {1}".format(
                        gcp.gcp_id, gcp.raster_id
                    )
                )
        return gcps

    def read_catalog(self, parameters: Dict[str, Any], context: Any) -> CrsCatalog:
        path = self.parameterAsFile(parameters, "CATALOG", context)
        try:
            return CrsCatalog.load(path or default_catalog_path())
        except CatalogError as exc:
            raise QgsProcessingException(str(exc)) from exc

    def read_candidate_ids(
        self, parameters: Dict[str, Any], context: Any, catalog: CrsCatalog
    ) -> List[str]:
        raw = self.parameterAsString(parameters, "CANDIDATES", context) or ""
        ids = [v.strip() for v in raw.replace(";", ",").split(",") if v.strip()]
        if not ids:
            ids = catalog.enabled_ids()
        unknown = [i for i in ids if catalog.get(i) is None]
        if unknown:
            raise QgsProcessingException(
                "Ismeretlen jelöltazonosító(k): {0}".format(", ".join(unknown))
            )
        return ids

    def _optional_bool(
        self, parameters: Dict[str, Any], context: Any, name: str, default: bool
    ) -> bool:
        """Hiányzó paraméternél a dokumentált alapérték (régi modellek futása)."""
        if name not in parameters:
            return default
        try:
            return bool(self.parameterAsBoolean(parameters, name, context))
        except Exception:  # pragma: no cover - régi modellfájl
            return default

    def _optional_int(
        self, parameters: Dict[str, Any], context: Any, name: str, default: int = 0
    ) -> int:
        if name not in parameters:
            return default
        try:
            return int(self.parameterAsInt(parameters, name, context))
        except Exception:  # pragma: no cover
            return default

    def read_map_context(
        self, parameters: Dict[str, Any], context: Any
    ) -> MapContext:
        """A térkép opcionális metaadatai."""
        map_type = MapType.UNKNOWN
        if "MAP_TYPE" in parameters:
            try:
                map_type = MAP_TYPE_VALUES[
                    self.parameterAsEnum(parameters, "MAP_TYPE", context)
                ]
            except Exception:  # pragma: no cover
                map_type = MapType.UNKNOWN
        scale = ""
        if "NOMINAL_SCALE" in parameters:
            scale = (
                self.parameterAsString(parameters, "NOMINAL_SCALE", context) or ""
            ).strip()

        def year(name: str) -> Optional[int]:
            value = self._optional_int(parameters, context, name, UNKNOWN_YEAR)
            return None if value <= 0 else value

        return MapContext(
            map_type=map_type,
            nominal_scale=scale or "ismeretlen",
            original_survey_year=year("ORIGINAL_SURVEY_YEAR"),
            publication_year=year("MAP_PUBLICATION_YEAR"),
            last_update_year=year("LAST_UPDATE_YEAR"),
        )

    def read_group_flags(
        self, parameters: Dict[str, Any], context: Any
    ) -> Dict[str, bool]:
        """A csoportkapcsolók; a ``CANDIDATE_GROUPS`` felülírja őket."""
        flags = {
            "cadastral": self._optional_bool(
                parameters, context, "ENABLE_CADASTRAL_SYSTEMS", True
            ),
            "topographic": self._optional_bool(
                parameters, context, "ENABLE_TOPOGRAPHIC_SYSTEMS", False
            ),
            "modern_utm": self._optional_bool(
                parameters, context, "ENABLE_MODERN_UTM", False
            ),
            "local_null": self._optional_bool(
                parameters, context, "ENABLE_LOCAL_NULL_MODELS", True
            ),
            "geographic_prefilter": self._optional_bool(
                parameters, context, "GEOGRAPHIC_PREFILTER", True
            ),
            "allow_unverified": self._optional_bool(
                parameters, context, "ALLOW_UNVERIFIED_CRS", True
            ),
        }
        if "CANDIDATE_GROUPS" in parameters:
            try:
                selected = self.parameterAsEnums(parameters, "CANDIDATE_GROUPS", context)
            except Exception:  # pragma: no cover
                selected = []
            if selected:
                chosen = {CANDIDATE_GROUP_VALUES[i] for i in selected}
                flags["cadastral"] = bool(
                    {
                        CandidateCategory.HUNGARIAN_CADASTRAL,
                        CandidateCategory.BUDAPEST_LOCAL,
                    }
                    & chosen
                )
                flags["topographic"] = CandidateCategory.TOPOGRAPHIC_MILITARY in chosen
                flags["modern_utm"] = CandidateCategory.MODERN_UTM in chosen
                flags["local_null"] = CandidateCategory.LOCAL_UNKNOWN in chosen
        return flags

    def resolve_candidates(
        self,
        parameters: Dict[str, Any],
        context: Any,
        catalog: CrsCatalog,
        gcps: Sequence[GcpPair],
        map_context: MapContext,
        flags: Dict[str, bool],
        feedback: Any,
    ) -> List[Any]:
        """A ténylegesen kiértékelendő jelöltek meghatározása.

        Ha a ``CANDIDATES`` paraméter üres, a plugin az ajánlórendszert
        használja (földrajzi helyzet, térképtípus, méretarány, évszámok).
        """
        raw = self.parameterAsString(parameters, "CANDIDATES", context) or ""
        explicit = [v.strip() for v in raw.replace(";", ",").split(",") if v.strip()]
        if explicit:
            resolved = []
            for item in explicit:
                found, warning = catalog.resolve_id(item)
                if warning:
                    feedback.pushWarning(warning)
                if found is None:
                    raise QgsProcessingException(
                        "Ismeretlen jelöltazonosító: {0}".format(item)
                    )
                resolved.append(catalog.get(found))
            return resolved

        spatial = build_spatial_context(gcps)
        ids, _relevances = recommend_candidate_ids(
            catalog.candidates, spatial, map_context,
            geographic_prefilter=flags["geographic_prefilter"],
            enable_cadastral=flags["cadastral"],
            enable_topographic=flags["topographic"],
            enable_modern_utm=flags["modern_utm"],
            enable_local_null=flags["local_null"],
        )
        candidates = [catalog.get(i) for i in ids]
        if not flags["allow_unverified"]:
            skipped = [c.name for c in candidates if c is not None and not c.verified]
            candidates = [c for c in candidates if c is not None and c.verified]
            for name in skipped:
                feedback.pushInfo(
                    "Kihagyva (nem ellenőrzött definíció): {0}".format(name)
                )
        candidates = [c for c in candidates if c is not None]
        feedback.pushInfo(
            "Ajánlott jelöltek: {0}".format(
                ", ".join(c.short_name or c.candidate_id for c in candidates)
            )
        )
        return candidates

    def read_reference_raster(
        self, parameters: Dict[str, Any], context: Any
    ) -> Optional[str]:
        layer = self.parameterAsRasterLayer(parameters, "REFERENCE_RASTER", context)
        return layer.source() if layer is not None else None

    def read_settings(self, parameters: Dict[str, Any], context: Any) -> AnalysisSettings:
        model_index = self.parameterAsEnum(parameters, "MODELS", context)
        if model_index == 0:
            models = (FitModel.SIMILARITY,)
            primary = FitModel.SIMILARITY
        elif model_index == 1:
            models = (FitModel.AFFINE,)
            primary = FitModel.AFFINE
        else:
            models = (FitModel.SIMILARITY, FitModel.AFFINE)
            primary = FitModel.SIMILARITY
        loss = [RobustLoss.HUBER, RobustLoss.TUKEY, RobustLoss.NONE][
            self.parameterAsEnum(parameters, "LOSS", context)
        ]
        cv = [
            CvStrategy.AUTO, CvStrategy.LEAVE_ONE_OUT,
            CvStrategy.SPATIAL_BLOCK, CvStrategy.LEAVE_ONE_RASTER_OUT,
        ][self.parameterAsEnum(parameters, "CV", context)]
        weighting = [
            RasterWeighting.BY_POINT_COUNT,
            RasterWeighting.EQUAL_PER_RASTER,
            RasterWeighting.BY_AREA,
        ][self.parameterAsEnum(parameters, "WEIGHTING", context)]
        bootstrap = self.parameterAsInt(parameters, "BOOTSTRAP", context)
        ransac_iterations = self.parameterAsInt(parameters, "RANSAC_ITERATIONS", context)
        return AnalysisSettings(
            models=models,
            primary_model=primary,
            allow_mirroring=self.parameterAsBoolean(parameters, "ALLOW_MIRRORING", context),
            robust_loss=loss,
            ransac_enabled=ransac_iterations > 0,
            ransac_iterations=max(1, ransac_iterations),
            ransac_threshold_m=self.parameterAsDouble(parameters, "RANSAC_THRESHOLD", context),
            ransac_min_inlier_ratio=self.parameterAsDouble(
                parameters, "RANSAC_MIN_INLIER", context
            ),
            random_seed=self.parameterAsInt(parameters, "SEED", context),
            cv_strategy=cv,
            cv_folds=self.parameterAsInt(parameters, "CV_FOLDS", context),
            leave_one_raster_out=cv is CvStrategy.LEAVE_ONE_RASTER_OUT,
            bootstrap_enabled=bootstrap > 0,
            bootstrap_iterations=max(1, bootstrap),
            raster_weighting=weighting,
            geographic_prefilter=self._optional_bool(
                parameters, context, "GEOGRAPHIC_PREFILTER", True
            ),
            enable_cadastral_systems=self._optional_bool(
                parameters, context, "ENABLE_CADASTRAL_SYSTEMS", True
            ),
            enable_topographic_systems=self._optional_bool(
                parameters, context, "ENABLE_TOPOGRAPHIC_SYSTEMS", False
            ),
            enable_modern_utm=self._optional_bool(
                parameters, context, "ENABLE_MODERN_UTM", False
            ),
            enable_local_null_models=self._optional_bool(
                parameters, context, "ENABLE_LOCAL_NULL_MODELS", True
            ),
            allow_unverified_crs=self._optional_bool(
                parameters, context, "ALLOW_UNVERIFIED_CRS", True
            ),
        )
