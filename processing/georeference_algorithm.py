"""``hungariancadastral:georeferenceraster`` – georeferálás a kiválasztott CRS-ben."""

from __future__ import annotations

import os
from typing import Any, Dict

from qgis.core import (
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterDestination,
    QgsProcessingParameterRasterLayer,
    QgsProcessingParameterString,
    QgsProject,
)

from ..compat import environment_info
from ..core.analysis import Analyzer, choose_export_model
from ..core.coordinate_ops import build_transform
from ..core.models import FitModel, WarpMode
from ..core.raster_georeference import (
    RasterOutputError,
    georeference_raster,
    reference_pixel_size,
    suggest_pixel_size,
)
from .base_algorithm import (
    FORMAT_CHOICES,
    HccdAlgorithmBase,
    ProcessingFeedbackAdapter,
    RESAMPLING_CHOICES,
    RESOLUTION_CHOICES,
    WARP_MODE_CHOICES,
)


class GeoreferenceRasterAlgorithm(HccdAlgorithmBase):
    """Egyetlen raszter georeferálása egy megadott történeti CRS-ben."""

    def name(self) -> str:
        return "georeferenceraster"

    def displayName(self) -> str:  # noqa: N802
        return "Raszter georeferálása a kiválasztott CRS-ben"

    def shortHelpString(self) -> str:  # noqa: N802
        return (
            "<p>A megadott illesztőpontok alapján georeferálja a rasztert a "
            "kiválasztott történeti vetületi rendszerben, és északra tájolt "
            "GeoTIFF-et készít.</p>"
            "<p>Az EOV-koordinátájú illesztőpontokat az algoritmus előbb a "
            "kiválasztott jelölt vetületébe transzformálja, és a modellt ott "
            "illeszti – így a kimenet valóban a történeti rendszerben áll.</p>"
        )

    def initAlgorithm(self, config=None) -> None:  # noqa: N802
        self.add_raster_parameters()
        self.add_gcp_parameters()
        self.add_catalog_parameters()
        self.add_analysis_parameters()
        self.add_context_parameters()
        self.addParameter(
            QgsProcessingParameterString(
                "CANDIDATE_ID", "A kiválasztott jelölt azonosítója"
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "WARP_MODE", "Kimeneti transzformációs mód",
                options=WARP_MODE_CHOICES, defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "RESAMPLING", "Újramintavételezés", options=RESAMPLING_CHOICES,
                defaultValue=1,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "RESOLUTION_MODE", "Felbontás", options=RESOLUTION_CHOICES,
                defaultValue=1,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "PIXEL_SIZE", "Kézi pixelméret (m)",
                type=QgsProcessingParameterNumber.Double, defaultValue=0.0,
                minValue=0.0, optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterLayer(
                "REFERENCE_RASTER",
                "Referenciaraszter (csak a „referenciaraszter pixelmérete” "
                "felbontáshoz)",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "FORMAT", "Kimeneti formátum", options=FORMAT_CHOICES, defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "APPROVE_UNVERIFIED",
                "Nem ellenőrzött CRS-definíció használatának jóváhagyása",
                defaultValue=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                "OUTPUT", "Georeferált raszter a történeti CRS-ben"
            )
        )

    def processAlgorithm(  # noqa: N802
        self, parameters: Dict[str, Any], context: Any, feedback: Any
    ) -> Dict[str, Any]:
        adapter = ProcessingFeedbackAdapter(feedback)
        rasters = self.read_rasters(parameters, context)
        if len(rasters) != 1:
            raise QgsProcessingException(
                "Ez az algoritmus egyetlen rasztert dolgoz fel. Több szelvényhez "
                "használja a „Teljes automatikus munkafolyamat” algoritmust."
            )
        gcps = self.read_gcps(parameters, context, rasters, feedback)
        catalog = self.read_catalog(parameters, context)
        candidate_id = self.parameterAsString(parameters, "CANDIDATE_ID", context)
        resolved, resolve_warning = catalog.resolve_id(candidate_id)
        if resolve_warning:
            feedback.pushWarning(resolve_warning)
        candidate = catalog.get(resolved) if resolved else None
        if candidate is None:
            raise QgsProcessingException(
                "Ismeretlen jelöltazonosító: {0}".format(candidate_id)
            )
        if candidate.is_null_model:
            raise QgsProcessingException(
                "A helyi / VTN nullmodell nem valódi vetület, ezért nem "
                "georeferálható belőle történeti CRS-ű kimenet. Használja a "
                "„Teljes automatikus munkafolyamat” algoritmust, amely ilyenkor "
                "közvetlen, GCP-alapú EOV-illesztést végez."
            )
        if not candidate.has_definition:
            raise QgsProcessingException(
                "A jelölthöz nem tartozik CRS-definíció."
            )
        approved = self.parameterAsBoolean(parameters, "APPROVE_UNVERIFIED", context)
        if not candidate.verified and not approved:
            raise QgsProcessingException(
                "A(z) „{0}” jelölt CRS-definíciója nem ellenőrzött. A kimenet "
                "csak az APPROVE_UNVERIFIED paraméter bekapcsolásával "
                "készíthető el.".format(candidate.name)
            )

        settings = self.read_settings(parameters, context)
        settings.bootstrap_enabled = False
        try:
            transform_context = QgsProject.instance().transformContext()
        except Exception:  # pragma: no cover
            transform_context = None
        analyzer = Analyzer(
            rasters=rasters, gcps=gcps, candidates=[candidate], settings=settings,
            transform_context=transform_context, feedback=adapter,
            environment=environment_info(),
            map_context=self.read_map_context(parameters, context),
        )
        result = analyzer.run()
        candidate_result = result.candidate(candidate.candidate_id)
        if candidate_result is None or not candidate_result.transform_available:
            raise QgsProcessingException(
                "A jelölthöz nem építhető fel működő koordinátaművelet."
            )

        warp_mode = [
            WarpMode.PROJECTION_FAITHFUL, WarpMode.POLYNOMIAL2, WarpMode.TPS
        ][self.parameterAsEnum(parameters, "WARP_MODE", context)]
        if warp_mode is WarpMode.PROJECTION_FAITHFUL:
            model, reason = choose_export_model(candidate_result)
        else:
            model, reason = FitModel.AFFINE, WARP_MODE_CHOICES[
                self.parameterAsEnum(parameters, "WARP_MODE", context)
            ]
            feedback.pushWarning(
                "Lokális korrekciós mód: a kimenet már nem tisztán vetülethű."
            )
        feedback.pushInfo("Választott illesztési modell: {0} – {1}".format(
            model.label_hu, reason
        ))

        params = analyzer.final_fit(candidate.candidate_id, model).get(
            rasters[0].raster_id
        )
        if params is None:
            raise QgsProcessingException("Nem sikerült illesztést készíteni.")
        transform = analyzer.candidate_transform(candidate.candidate_id)
        target_x, target_y, _invalid = transform.eov_to_target(
            [g.eov_easting for g in analyzer.active],
            [g.eov_northing for g in analyzer.active],
        )
        resolution_mode = ["keep", "auto_square", "manual", "reference"][
            self.parameterAsEnum(parameters, "RESOLUTION_MODE", context)
        ]
        manual = self.parameterAsDouble(parameters, "PIXEL_SIZE", context)
        try:
            pixel_size = suggest_pixel_size(
                rasters[0], params, resolution_mode, manual or None,
                reference_pixel_size(self.read_reference_raster(parameters, context))
                if resolution_mode == "reference" else None,
            )
        except RasterOutputError as exc:
            raise QgsProcessingException(str(exc)) from exc
        output_path = self.parameterAsOutputLayer(parameters, "OUTPUT", context)
        try:
            georef = georeference_raster(
                raster=rasters[0], params=params,
                target_crs_wkt=transform.target_wkt,
                output_path=output_path,
                warp_mode=warp_mode,
                gcps=analyzer.active,
                target_x=target_x, target_y=target_y,
                resampling=RESAMPLING_CHOICES[
                    self.parameterAsEnum(parameters, "RESAMPLING", context)
                ],
                output_format=FORMAT_CHOICES[
                    self.parameterAsEnum(parameters, "FORMAT", context)
                ],
                pixel_size=pixel_size,
                candidate_name=candidate.name,
                model=model, model_reason=reason,
                rmse=candidate_result.cv_rmse,
                feedback=adapter,
                extra_metadata={"HCCD_VERIFIED_DEFINITION": str(candidate.verified)},
            )
        except RasterOutputError as exc:
            raise QgsProcessingException(str(exc)) from exc
        for warning in georef.warnings:
            feedback.pushWarning(warning)
        return {
            "OUTPUT": georef.output_path,
            "MODEL": model.value,
            "MODEL_REASON": reason,
            "RMSE": float(candidate_result.cv_rmse),
            "PIXEL_SIZE": georef.pixel_size[0],
            "BEST_CANDIDATE_TYPE": candidate.candidate_type.value,
            "BEST_CANDIDATE_CATEGORY": candidate.category.value,
            "BEST_CANDIDATE_VERIFIED": bool(candidate.verified),
            "TRANSFORMABLE_TO_EOV": bool(candidate.can_transform_to_eov),
        }
