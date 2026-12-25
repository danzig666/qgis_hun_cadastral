"""``hungariancadastral:detectandwarp`` – teljes automatikus munkafolyamat."""

from __future__ import annotations

import os
from typing import Any, Dict

from qgis.core import (
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFolderDestination,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterLayer,
    QgsProject,
)

from ..compat import environment_info
from ..core.analysis import AnalysisCanceled, Analyzer
from ..core.export_pipeline import ExportOutcome, decide_export_mode, run_export
from ..core.models import Confidence, ExportMode, ExportSettings, WarpMode
from ..core.raster_georeference import RasterOutputError
from ..core.report import write_reports
from .base_algorithm import (
    FORMAT_CHOICES,
    HccdAlgorithmBase,
    ProcessingFeedbackAdapter,
    RESAMPLING_CHOICES,
    RESOLUTION_CHOICES,
    WARP_MODE_CHOICES,
)


class DetectAndWarpAlgorithm(HccdAlgorithmBase):
    """Elemzés, bizonyosság-ellenőrzés, georeferálás és EOV-kimenet egy lépésben."""

    def name(self) -> str:
        return "detectandwarp"

    def displayName(self) -> str:  # noqa: N802
        return "Teljes automatikus munkafolyamat"

    def shortHelpString(self) -> str:  # noqa: N802
        return (
            "<p>1. elemzi a jelölteket; 2. ellenőrzi a bizonyosságot; "
            "3. megfelelő eredménynél georeferál; 4. EOV-kimenetet készít; "
            "5. bizonytalan eredménynél <b>kontrollált hibával leáll</b>, és "
            "elkészíti a jelentést.</p>"
            "<p>A „Bizonytalan eredmény felülbírálása” kapcsolóval kikényszeríthető "
            "az export, de ez a jelentésben kézi felülbírálásként jelenik meg.</p>"
        )

    def initAlgorithm(self, config=None) -> None:  # noqa: N802
        self.add_raster_parameters()
        self.add_gcp_parameters()
        self.add_catalog_parameters()
        self.add_analysis_parameters()
        self.add_context_parameters()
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
                "BUILD_MOSAIC", "Közös EOV-mozaik készítése", defaultValue=False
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
            QgsProcessingParameterBoolean(
                "ALLOW_UNCERTAIN",
                "Bizonytalan eredmény felülbírálása (kézi döntés)",
                defaultValue=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterFolderDestination(
                "OUTPUT_FOLDER", "Kimeneti mappa"
            )
        )

    def processAlgorithm(  # noqa: N802
        self, parameters: Dict[str, Any], context: Any, feedback: Any
    ) -> Dict[str, Any]:
        adapter = ProcessingFeedbackAdapter(feedback)
        rasters = self.read_rasters(parameters, context)
        gcps = self.read_gcps(parameters, context, rasters, feedback)
        catalog = self.read_catalog(parameters, context)
        settings = self.read_settings(parameters, context)
        map_context = self.read_map_context(parameters, context)
        flags = self.read_group_flags(parameters, context)
        output_folder = self.parameterAsString(parameters, "OUTPUT_FOLDER", context)
        os.makedirs(output_folder, exist_ok=True)
        candidates = self.resolve_candidates(
            parameters, context, catalog, gcps, map_context, flags, feedback
        )
        if not candidates:
            raise QgsProcessingException("Nincs kiértékelhető jelölt.")

        try:
            transform_context = QgsProject.instance().transformContext()
        except Exception:  # pragma: no cover
            transform_context = None

        analyzer = Analyzer(
            rasters=rasters, gcps=gcps, candidates=candidates, settings=settings,
            transform_context=transform_context, feedback=adapter,
            project_name=os.path.basename(output_folder.rstrip(os.sep)) or "detectandwarp",
            environment=environment_info(), map_context=map_context,
        )
        try:
            result = analyzer.run()
        except AnalysisCanceled as exc:
            raise QgsProcessingException(str(exc)) from exc

        for warning in result.warnings:
            feedback.pushWarning(warning)
        for c in result.ranked:
            feedback.pushInfo(
                "{0}. {1} – CV-RMSE {2:.3f} m, P(best) {3:.0%}".format(
                    c.rank, c.candidate_name, c.cv_rmse, c.bootstrap_win_probability
                )
            )
        feedback.pushInfo("Bizonyosság: {0}".format(result.confidence.label_hu))

        allow_uncertain = self.parameterAsBoolean(parameters, "ALLOW_UNCERTAIN", context)
        winner = result.winner
        best = result.best
        local = result.local_null_model
        if winner is None:
            write_reports(result, candidates, output_folder, base_name="detectandwarp")
            raise QgsProcessingException(
                "Egyetlen jelölt sem értékelhető ki; a jelentés elkészült."
            )

        # Ha a helyi/VTN nullmodell nyert, NEM készül történeti CRS-ű kimenet:
        # a plugin közvetlen, GCP-alapú EOV-illesztést végez.
        if winner.is_null_model:
            feedback.pushWarning(
                "Országos vetületi rendszer nem azonosítható megbízhatóan. "
                "A kimenet közvetlen, GCP-alapú EOV-illesztéssel készül."
            )
            candidate = catalog.get(winner.candidate_id)
            export_settings = self._export_settings(
                parameters, context, output_folder
            )
            try:
                outcome = run_export(
                    analyzer, result, candidate, export_settings,
                    feedback=adapter, manual_override=True,
                )
            except RasterOutputError as exc:
                write_reports(
                    result, candidates, output_folder, base_name="detectandwarp"
                )
                raise QgsProcessingException(str(exc)) from exc
            bundle = write_reports(
                result, candidates, output_folder, base_name="detectandwarp",
                outputs=outcome.as_report_rows(),
            )
            return {
                "OUTPUT_FOLDER": output_folder,
                "SELECTED_CANDIDATE": winner.candidate_id,
                "CONFIDENCE": result.confidence.value,
                "MANUAL_OVERRIDE": False,
                "SOURCE_CRS_OUTPUTS": "",
                "EOV_OUTPUTS": ";".join(o.output_path for o in outcome.eov_outputs),
                "MOSAIC": outcome.mosaic.output_path if outcome.mosaic else "",
                "HTML_REPORT": bundle.html_path,
                "JSON_REPORT": bundle.json_path,
                "BEST_CANDIDATE_TYPE": winner.candidate_type.value,
                "BEST_CANDIDATE_CATEGORY": winner.category.value,
                "BEST_CANDIDATE_VERIFIED": False,
                "TRANSFORMABLE_TO_EOV": False,
                "LOCAL_NULL_MODEL_RESULT": float(local.cv_rmse) if local else float("nan"),
                "IMPROVEMENT_OVER_LOCAL": float(best.improvement_over_local)
                if best else float("nan"),
                "RECOMMENDED_EXPORT_MODE": ExportMode.LOCAL_GCP_TO_EOV.value,
            }

        if best is None:
            write_reports(result, candidates, output_folder, base_name="detectandwarp")
            raise QgsProcessingException(
                "Egyetlen valódi vetületi jelölt sem értékelhető ki."
            )
        if result.confidence in (Confidence.UNCERTAIN, Confidence.FAILED) and not allow_uncertain:
            bundle = write_reports(
                result, candidates, output_folder, base_name="detectandwarp"
            )
            raise QgsProcessingException(
                "Az eredmény bizonytalan ({0}), ezért automatikus transzformáció "
                "nem indul. A jelentés elkészült: {1}\n"
                "Az ALLOW_UNCERTAIN paraméterrel a döntés kézzel felülbírálható.".format(
                    result.confidence.label_hu, bundle.html_path
                )
            )

        candidate = catalog.get(result.selected_candidate_id or best.candidate_id)
        if candidate is None:
            raise QgsProcessingException("A kiválasztott jelölt nem található.")

        export_mode, mode_reason = decide_export_mode(candidate, best)
        feedback.pushInfo("Kimeneti stratégia: {0}".format(mode_reason))
        if not candidate.verified and not self.parameterAsBoolean(
            parameters, "APPROVE_UNVERIFIED", context
        ):
            bundle = write_reports(
                result, candidates, output_folder, base_name="detectandwarp"
            )
            raise QgsProcessingException(
                "A nyertes jelölt („{0}”) CRS-definíciója nem ellenőrzött, ezért "
                "automatikus export nem indul. A jelentés elkészült: {1}\n"
                "Az APPROVE_UNVERIFIED paraméterrel a döntés kézzel "
                "felülbírálható.".format(candidate.name, bundle.html_path)
            )
        export_settings = self._export_settings(parameters, context, output_folder)
        result.manual_override = allow_uncertain and result.confidence in (
            Confidence.UNCERTAIN, Confidence.FAILED
        )
        result.selected_candidate_id = candidate.candidate_id
        try:
            outcome: ExportOutcome = run_export(
                analyzer, result, candidate, export_settings,
                feedback=adapter, manual_override=result.manual_override,
            )
        except RasterOutputError as exc:
            write_reports(result, candidates, output_folder, base_name="detectandwarp")
            raise QgsProcessingException(str(exc)) from exc

        for warning in outcome.warnings:
            feedback.pushWarning(warning)
        for raster_id, stats in outcome.verification.items():
            feedback.pushInfo(
                "Visszamérés – {0}: RMSE {1:.3f} m, max {2:.3f} m ({3} pont)".format(
                    raster_id, stats.get("rmse", float("nan")),
                    stats.get("max", float("nan")), stats.get("count", 0),
                )
            )
        transform = analyzer.candidate_transform(candidate.candidate_id)
        operations = (
            {candidate.candidate_id: transform.operation_description}
            if transform else None
        )
        bundle = write_reports(
            result, candidates, output_folder, base_name="detectandwarp",
            outputs=outcome.as_report_rows(), operations=operations,
        )
        return {
            "OUTPUT_FOLDER": output_folder,
            "SELECTED_CANDIDATE": candidate.candidate_id,
            "CONFIDENCE": result.confidence.value,
            "MANUAL_OVERRIDE": result.manual_override,
            "SOURCE_CRS_OUTPUTS": ";".join(
                o.output_path for o in outcome.source_crs_outputs
            ),
            "EOV_OUTPUTS": ";".join(o.output_path for o in outcome.eov_outputs),
            "MOSAIC": outcome.mosaic.output_path if outcome.mosaic else "",
            "HTML_REPORT": bundle.html_path,
            "JSON_REPORT": bundle.json_path,
            "BEST_CANDIDATE_TYPE": best.candidate_type.value,
            "BEST_CANDIDATE_CATEGORY": best.category.value,
            "BEST_CANDIDATE_VERIFIED": bool(best.verified),
            "TRANSFORMABLE_TO_EOV": bool(
                best.transformable_to_eov and best.transform_available
            ),
            "LOCAL_NULL_MODEL_RESULT": float(local.cv_rmse) if local else float("nan"),
            "IMPROVEMENT_OVER_LOCAL": float(best.improvement_over_local),
            "RECOMMENDED_EXPORT_MODE": outcome.export_mode.value,
        }

    def _export_settings(
        self, parameters: Dict[str, Any], context: Any, output_folder: str
    ) -> ExportSettings:
        """Az exportbeállítások összeállítása a paraméterekből."""
        warp_mode = [
            WarpMode.PROJECTION_FAITHFUL, WarpMode.POLYNOMIAL2, WarpMode.TPS
        ][self.parameterAsEnum(parameters, "WARP_MODE", context)]
        resolution_mode = ["keep", "auto_square", "manual", "reference"][
            self.parameterAsEnum(parameters, "RESOLUTION_MODE", context)
        ]
        return ExportSettings(
            output_dir=output_folder,
            warp_mode=warp_mode,
            resampling=RESAMPLING_CHOICES[
                self.parameterAsEnum(parameters, "RESAMPLING", context)
            ],
            resolution_mode=resolution_mode,
            manual_pixel_size=self.parameterAsDouble(
                parameters, "PIXEL_SIZE", context
            ) or None,
            reference_raster=self.read_reference_raster(parameters, context),
            output_format=FORMAT_CHOICES[
                self.parameterAsEnum(parameters, "FORMAT", context)
            ],
            build_mosaic=self.parameterAsBoolean(parameters, "BUILD_MOSAIC", context),
            approved_unverified=self.parameterAsBoolean(
                parameters, "APPROVE_UNVERIFIED", context
            ),
        )
