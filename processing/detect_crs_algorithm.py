"""``hungariancadastral:detectcrs`` – vetületjelöltek elemzése."""

from __future__ import annotations

import os
from typing import Any, Dict

from qgis.core import (
    QgsProcessingException,
    QgsProcessingParameterFolderDestination,
    QgsProject,
)

from ..compat import environment_info
from ..core.analysis import AnalysisCanceled, Analyzer
from ..core.report import write_reports
from .base_algorithm import HccdAlgorithmBase, ProcessingFeedbackAdapter


class DetectCrsAlgorithm(HccdAlgorithmBase):
    """A jelölt történeti vetületek statisztikai rangsorolása."""

    def name(self) -> str:
        return "detectcrs"

    def displayName(self) -> str:  # noqa: N802
        return "Vetületjelöltek elemzése"

    def shortHelpString(self) -> str:  # noqa: N802
        return (
            "<p>Régi, szkennelt magyar kataszteri térképek valószínű eredeti "
            "vetületi rendszerének meghatározása EOV-koordinátájú "
            "illesztőpontok alapján.</p>"
            "<p>Az algoritmus minden engedélyezett jelöltre visszatranszformálja "
            "az EOV-pontokat, raszterenként robusztus Helmert- és affin "
            "transzformációt illeszt, majd EOV-méterben mért, térbeli "
            "keresztvalidációs hiba alapján rangsorol. A bizonyosságot "
            "bootstrap-eljárás becsli.</p>"
            "<p><b>Az eredmény nem történeti bizonyíték.</b> Kis területnél a "
            "jelöltek statisztikailag nem különíthetők el; ilyenkor az "
            "algoritmus „bizonytalan” eredményt ad.</p>"
        )

    def initAlgorithm(self, config=None) -> None:  # noqa: N802
        self.add_raster_parameters()
        self.add_gcp_parameters()
        self.add_catalog_parameters()
        self.add_analysis_parameters()
        self.add_context_parameters()
        self.addParameter(
            QgsProcessingParameterFolderDestination(
                "OUTPUT_FOLDER", "Kimeneti mappa a jelentéseknek"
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
        except Exception:  # pragma: no cover - headless
            transform_context = None

        analyzer = Analyzer(
            rasters=rasters, gcps=gcps, candidates=candidates, settings=settings,
            transform_context=transform_context, feedback=adapter,
            project_name=os.path.basename(output_folder.rstrip(os.sep)) or "detectcrs",
            environment=environment_info(), map_context=map_context,
        )
        try:
            result = analyzer.run()
        except AnalysisCanceled as exc:
            raise QgsProcessingException(str(exc)) from exc

        bundle = write_reports(result, candidates, output_folder, base_name="detectcrs")
        for warning in result.warnings:
            feedback.pushWarning(warning)
        best = result.best
        feedback.pushInfo("")
        feedback.pushInfo("=== Rangsor ===")
        for c in result.ranked:
            feedback.pushInfo(
                "{0}. {1} – CV-RMSE {2:.3f} m, P(best) {3:.0%}{4}".format(
                    c.rank, c.candidate_name, c.cv_rmse,
                    c.bootstrap_win_probability,
                    "" if c.verified else "  [nem ellenőrzött definíció]",
                )
            )
        feedback.pushInfo("Bizonyosság: {0}".format(result.confidence.label_hu))

        winner = result.winner
        local = result.local_null_model
        return {
            "OUTPUT_FOLDER": output_folder,
            "RANKING_CSV": bundle.ranking_csv_path,
            "JSON_REPORT": bundle.json_path,
            "HTML_REPORT": bundle.html_path,
            "RESIDUAL_LAYER": bundle.residual_layer_path,
            "SELECTED_CANDIDATE": result.selected_candidate_id or "",
            "BEST_CANDIDATE": best.candidate_id if best else "",
            "CONFIDENCE": result.confidence.value,
            "CV_RMSE": float(best.cv_rmse) if best else float("nan"),
            "BEST_CANDIDATE_TYPE": winner.candidate_type.value if winner else "",
            "BEST_CANDIDATE_CATEGORY": winner.category.value if winner else "",
            "BEST_CANDIDATE_VERIFIED": bool(winner.verified) if winner else False,
            "TRANSFORMABLE_TO_EOV": bool(
                winner.transformable_to_eov and winner.transform_available
            ) if winner else False,
            "LOCAL_NULL_MODEL_RESULT": float(local.cv_rmse) if local else float("nan"),
            "IMPROVEMENT_OVER_LOCAL": float(best.improvement_over_local)
            if best else float("nan"),
            "RECOMMENDED_EXPORT_MODE": winner.recommended_export_mode.value
            if winner else "blocked",
        }
