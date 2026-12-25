"""A teljes exportfolyamat: georeferálás a történeti CRS-ben, majd EOV-warp.

A GUI és a Processing algoritmusok egyaránt ezt hívják, így az exportlogika
egyetlen helyen van.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .analysis import Analyzer, choose_export_model
from .coordinate_ops import CandidateTransform
from .models import (
    AnalysisResult,
    CandidateResult,
    Confidence,
    CrsCandidate,
    EOV_AUTHID,
    ExportMode,
    ExportSettings,
    FitModel,
    GcpPair,
    RasterInput,
    TransformParams,
    WarpMode,
)
from .raster_georeference import (
    GeoreferenceResult,
    RasterOutputError,
    estimate_output_size,
    gdal_driver_name,
    georeference_raster,
    output_extension,
    reference_pixel_size as read_reference_pixel_size,
    suggest_pixel_size,
    warped_gcp_positions,
)
from .raster_warp import WarpResult, build_mosaic, verify_gcp_accuracy, warp_to_eov

__all__ = [
    "ExportOutcome",
    "run_export",
    "safe_filename",
    "check_confidence_gate",
    "decide_export_mode",
]


def safe_filename(text: str, fallback: str = "raszter") -> str:
    """Fájlnévbiztos, ékezetmentesített azonosító."""
    table = str.maketrans(
        "áàâäãéèêëíìîïóòôöõőúùûüűñçÁÀÂÄÃÉÈÊËÍÌÎÏÓÒÔÖÕŐÚÙÛÜŰÑÇ",
        "aaaaaeeeeiiiioooooouuuuuncAAAAAEEEEIIIIOOOOOOUUUUUNC",
    )
    cleaned = str(text or "").translate(table)
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", cleaned).strip("._-")
    return cleaned or fallback


@dataclass
class ExportOutcome:
    """Az export teljes eredménye."""

    source_crs_outputs: List[GeoreferenceResult] = field(default_factory=list)
    eov_outputs: List[WarpResult] = field(default_factory=list)
    mosaic: Optional[WarpResult] = None
    verification: Dict[str, Dict[str, float]] = field(default_factory=dict)
    model: FitModel = FitModel.SIMILARITY
    model_reason: str = ""
    export_mode: ExportMode = ExportMode.HISTORICAL_TWO_STEP
    output_note: str = ""
    warnings: List[str] = field(default_factory=list)

    def as_report_rows(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for item in self.source_crs_outputs:
            rows.append(
                {
                    "role": "georeferált – történeti CRS",
                    "path": item.output_path,
                    "crs": "kiválasztott történeti CRS",
                    "width": item.width,
                    "height": item.height,
                    "pixel_size": item.pixel_size[0],
                    "warp_mode": item.warp_mode.label_hu,
                }
            )
        role = {
            ExportMode.LOCAL_GCP_TO_EOV:
                "EOV kimenet – helyi GCP-alapú illesztés (nem vetületi átszámítás)",
            ExportMode.DIRECT_EOV: "EOV kimenet – közvetlen georeferálás",
        }.get(self.export_mode, "EOV kimenet – történeti CRS-ből átvetítve")
        for item in self.eov_outputs:
            rows.append(
                {
                    "role": role,
                    "path": item.output_path,
                    "crs": EOV_AUTHID,
                    "width": item.width,
                    "height": item.height,
                    "pixel_size": item.pixel_size[0],
                    "warp_mode": self.export_mode.label_hu,
                }
            )
        if self.mosaic is not None:
            rows.append(
                {
                    "role": "EOV mozaik",
                    "path": self.mosaic.output_path,
                    "crs": EOV_AUTHID,
                    "width": self.mosaic.width,
                    "height": self.mosaic.height,
                    "pixel_size": self.mosaic.pixel_size[0],
                    "warp_mode": "mozaik",
                }
            )
        return rows

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_crs_outputs": [o.to_dict() for o in self.source_crs_outputs],
            "eov_outputs": [o.to_dict() for o in self.eov_outputs],
            "mosaic": self.mosaic.to_dict() if self.mosaic else None,
            "verification": self.verification,
            "model": self.model.value,
            "model_reason": self.model_reason,
            "export_mode": self.export_mode.value,
            "output_note": self.output_note,
            "warnings": list(self.warnings),
        }


def decide_export_mode(
    candidate: CrsCandidate,
    candidate_result: Optional[CandidateResult] = None,
) -> Tuple[ExportMode, str]:
    """A jelölthöz tartozó kimeneti stratégia és annak indoklása.

    *   valódi, ellenőrzött vagy jóváhagyott történeti CRS → **kétlépcsős**
        export (történeti CRS-ű GeoTIFF, majd EOV-transzformáció);
    *   ha maga az EOV nyer → **közvetlen** EOV-georeferálás, felesleges
        EOV → EOV újravetítés nélkül;
    *   ha a VTN vagy a helyi affin nullmodell nyer → **közvetlen,
        GCP-alapú EOV-illesztés**, hamis történeti CRS-ű kimenet nélkül;
    *   ha nincs működő koordinátaművelet → **tiltott**.
    """
    if candidate.is_null_model:
        return ExportMode.LOCAL_GCP_TO_EOV, (
            "A nyertes modell helyi vagy vetület nélküli rendszer, ezért nem "
            "készül történeti CRS-ű kimenet; a raszter közvetlen, GCP-alapú "
            "illesztéssel kerül EOV-ba."
        )
    if not candidate.has_definition:
        return ExportMode.BLOCKED, (
            "A jelölthöz nem tartozik CRS-definíció."
        )
    if candidate_result is not None and not candidate_result.transform_available:
        return ExportMode.BLOCKED, (
            "Nincs működő koordinátaművelet a jelölt CRS és az EPSG:23700 között."
        )
    if _is_eov_candidate(candidate):
        return ExportMode.DIRECT_EOV, (
            "A felismert forrásvetület maga az EOV, ezért a plugin közvetlenül "
            "EOV-ban georeferál, és nem végez felesleges EOV → EOV "
            "újravetítést."
        )
    return ExportMode.HISTORICAL_TWO_STEP, (
        "Kétlépcsős export: georeferálás a kiválasztott történeti CRS-ben, "
        "majd hiteles koordinátaművelettel EOV-ba vetítés."
    )


def _is_eov_candidate(candidate: CrsCandidate) -> bool:
    if candidate.candidate_id == "eov":
        return True
    if "23700" in str(candidate.definition or ""):
        return True
    return any("23700" in str(a) for a in candidate.aliases)


def check_confidence_gate(
    result: AnalysisResult,
    candidate: CrsCandidate,
    candidate_result: Optional[CandidateResult],
    settings: ExportSettings,
    manual_override: bool,
) -> List[str]:
    """Az export előfeltételei; üres lista = mehet."""
    problems: List[str] = []
    if candidate_result is None:
        problems.append("A kiválasztott jelöltnek nincs elemzési eredménye.")
        return problems
    if not candidate.has_definition:
        problems.append(
            "A kiválasztott jelölthöz nem tartozik CRS-definíció."
        )
    if candidate.is_null_model:
        # A helyi/VTN modellből NEM készül történeti CRS -> EOV átszámítás,
        # de közvetlen, GCP-alapú EOV-illesztés igen.  Ezt nem hibaként,
        # hanem eltérő exportmódként kezeljük.
        if settings.warp_mode is not WarpMode.PROJECTION_FAITHFUL:
            problems.append(
                "Helyi/VTN modellnél csak a vetülethű (A) alapmód "
                "használható; a lokális korrekciós módok félrevezetők lennének."
            )
        return problems
    if not candidate_result.transform_available:
        problems.append(
            "Nincs működő koordinátaművelet a történeti CRS és az EPSG:23700 között."
        )
    if not candidate.verified and not settings.approved_unverified:
        problems.append(
            "A jelölt CRS-definíciója nem ellenőrzött; kifejezett felhasználói "
            "jóváhagyás szükséges (Exportálás lap: „Nem ellenőrzött definíció "
            "használatának jóváhagyása”)."
        )
    if result.confidence is Confidence.UNCERTAIN and not manual_override:
        problems.append(
            "Bizonytalan eredménynél nem indul automatikus transzformáció. "
            "Kézi felülbírálással folytatható."
        )
    if result.confidence is Confidence.FAILED and not manual_override:
        problems.append(
            "Egyik vizsgált jelölt sem megfelelő; nem készíthető kimenet."
        )
    return problems


def _candidate_target_coords(
    transform: Optional[CandidateTransform],
    gcps: Sequence[GcpPair],
) -> Tuple[List[float], List[float]]:
    e = [g.eov_easting for g in gcps]
    n = [g.eov_northing for g in gcps]
    if transform is None:
        return list(e), list(n)
    x, y, invalid = transform.eov_to_target(e, n)
    return [float(v) for v in x], [float(v) for v in y]


def run_export(
    analyzer: Analyzer,
    result: AnalysisResult,
    candidate: CrsCandidate,
    settings: ExportSettings,
    feedback: Optional[Any] = None,
    manual_override: bool = False,
) -> ExportOutcome:
    """A kiválasztott jelölt alapján georeferál és EOV-ba vetít.

    A kimeneti stratégiát a :func:`decide_export_mode` határozza meg:

    *   **valódi történeti CRS**: ``pixelrács -> történeti CRS GeoTIFF ->
        EOV GeoTIFF`` (a köztes CRS-t sosem ugorjuk át);
    *   **EOV**: közvetlen EOV-georeferálás, dupla warp nélkül;
    *   **VTN / helyi modell**: közvetlen, GCP-alapú EOV-illesztés, hamis
        történeti CRS-ű kimenet nélkül.
    """
    candidate_result = result.candidate(candidate.candidate_id)
    problems = check_confidence_gate(
        result, candidate, candidate_result, settings, manual_override
    )
    if problems:
        raise RasterOutputError("Az export nem indítható:\n- " + "\n- ".join(problems))
    assert candidate_result is not None

    export_mode, mode_reason = decide_export_mode(candidate, candidate_result)
    if export_mode is ExportMode.BLOCKED:
        raise RasterOutputError("Az export nem indítható: " + mode_reason)

    outcome = ExportOutcome()
    outcome.export_mode = export_mode
    outcome.warnings.append(mode_reason)
    if export_mode is ExportMode.LOCAL_GCP_TO_EOV:
        outcome.output_note = (
            "helyi GCP-alapú EOV-illesztés, az eredeti vetület nem azonosítható"
        )
    elif export_mode is ExportMode.DIRECT_EOV:
        outcome.output_note = (
            "közvetlen EOV-georeferálás; a felismert forrásvetület maga az EOV"
        )
    else:
        outcome.output_note = (
            "kétlépcsős export a(z) „{0}” történeti CRS-en keresztül".format(
                candidate.name
            )
        )
    if settings.warp_mode is WarpMode.PROJECTION_FAITHFUL:
        model, reason = choose_export_model(candidate_result)
    elif settings.warp_mode is WarpMode.POLYNOMIAL2:
        model, reason = FitModel.AFFINE, (
            "A felhasználó másodfokú, lokálisan korrigált módot választott; a "
            "vetületi rangsorolás továbbra is a Helmert/affin modellen alapul."
        )
    else:
        model, reason = FitModel.AFFINE, (
            "A felhasználó TPS (gumilemez) módot választott; ez helyi deformáció, "
            "nem vetületi transzformáció."
        )
    outcome.model = model
    outcome.model_reason = reason

    transform = analyzer.candidate_transform(candidate.candidate_id)
    params_per_raster = analyzer.final_fit(candidate.candidate_id, model)
    if export_mode is ExportMode.LOCAL_GCP_TO_EOV:
        # A helyi modell illesztése közvetlenül EOV-koordinátákat ad, ezért a
        # kimenet cél-CRS-e maga az EOV.
        target_wkt = EOV_AUTHID
        operation = (
            "nincs geodéziai koordinátaművelet: közvetlen, GCP-alapú "
            "EOV-illesztés"
        )
    else:
        target_wkt = (
            transform.target_wkt if transform is not None and transform.target_wkt
            else candidate.definition
        )
        operation = transform.operation_description if transform is not None else ""

    output_dir = settings.output_dir or os.getcwd()
    os.makedirs(output_dir, exist_ok=True)
    suffix = safe_filename(candidate.candidate_id)
    extension = output_extension(settings.output_format)

    reference_pixel_size = None
    if settings.resolution_mode == "reference":
        reference_pixel_size = read_reference_pixel_size(settings.reference_raster)

    used_bases = set()
    total = max(1, len(analyzer.rasters))
    for index, raster in enumerate(analyzer.rasters):
        if feedback is not None and getattr(feedback, "is_canceled", None):
            if feedback.is_canceled():
                outcome.warnings.append("Az exportot a felhasználó megszakította.")
                return outcome
        params = params_per_raster.get(raster.raster_id)
        if params is None:
            outcome.warnings.append(
                "A(z) {0} raszterhez nem készült illesztés, ezért kimaradt az "
                "exportból.".format(raster.name)
            )
            continue
        raster_gcps = [
            g for g in analyzer.active if g.raster_id == raster.raster_id
        ]
        target_x, target_y = _candidate_target_coords(transform, raster_gcps)
        pixel_size = suggest_pixel_size(
            raster, params, settings.resolution_mode,
            settings.manual_pixel_size, reference_pixel_size,
        )
        # Azonos nevű szelvények (pl. A/1.tif és B/1.tif) ne írják felül egymást.
        stem = safe_filename(raster.name or raster.raster_id)
        base, counter = stem, 1
        while base.lower() in used_bases:
            counter += 1
            base = "{0}_{1}".format(stem, counter)
        used_bases.add(base.lower())
        if export_mode is ExportMode.LOCAL_GCP_TO_EOV:
            georef_path = os.path.join(
                output_dir, "{0}_local_gcp_to_EOV{1}".format(base, extension)
            )
        elif export_mode is ExportMode.DIRECT_EOV:
            georef_path = os.path.join(
                output_dir, "{0}_EOV{1}".format(base, extension)
            )
        else:
            georef_path = os.path.join(
                output_dir, "{0}_georef_{1}{2}".format(base, suffix, extension)
            )
        if settings.write_source_crs_output or settings.write_eov_output:
            georef = georeference_raster(
                raster=raster,
                params=params,
                target_crs_wkt=target_wkt,
                output_path=georef_path,
                warp_mode=settings.warp_mode,
                gcps=raster_gcps,
                target_x=target_x,
                target_y=target_y,
                resampling=settings.resampling,
                output_format=settings.output_format,
                compression=settings.compression,
                pixel_size=pixel_size,
                build_overviews=settings.build_overviews,
                candidate_name=candidate.name,
                model=model,
                model_reason=reason,
                rmse=candidate_result.cv_rmse,
                project_reference=result.project_name,
                feedback=feedback,
                extra_metadata={
                    "HCCD_CONFIDENCE": result.confidence.value,
                    "HCCD_MANUAL_OVERRIDE": str(bool(manual_override)),
                    "HCCD_VERIFIED_DEFINITION": str(bool(candidate.verified)),
                    "HCCD_COORDINATE_OPERATION": operation,
                    "HCCD_EXPORT_MODE": export_mode.value,
                    "HCCD_OUTPUT_NOTE": outcome.output_note,
                    "HCCD_CANDIDATE_CATEGORY": candidate.category.value,
                    "HCCD_CANDIDATE_TYPE": candidate.candidate_type.value,
                },
            )
            outcome.source_crs_outputs.append(georef)
            outcome.warnings.extend(georef.warnings)

            if transform is not None and raster_gcps:
                try:
                    crs_positions = None
                    if settings.warp_mode is not WarpMode.PROJECTION_FAITHFUL:
                        crs_positions = warped_gcp_positions(
                            raster_gcps, target_x, target_y, target_wkt,
                            settings.warp_mode,
                        )
                    outcome.verification[raster.raster_id] = verify_gcp_accuracy(
                        georef.output_path,
                        raster_gcps,
                        params,
                        transform,
                        output_geotransform=georef.geotransform,
                        output_size=(georef.width, georef.height),
                        crs_positions=crs_positions,
                    )
                except Exception as exc:  # pragma: no cover
                    outcome.warnings.append(
                        "A(z) {0} kimenet visszamérése nem sikerült: {1}".format(
                            raster.name, exc
                        )
                    )

            if export_mode is not ExportMode.HISTORICAL_TWO_STEP:
                # Az EOV- és a helyi módban a georeferált állomány MÁR
                # EOV-ban van: felesleges (és pontatlanságot okozó) lenne
                # újabb warpot végezni rajta.
                outcome.eov_outputs.append(
                    WarpResult(
                        output_path=georef.output_path,
                        crs_wkt=georef.crs_wkt,
                        geotransform=georef.geotransform,
                        width=georef.width,
                        height=georef.height,
                        pixel_size=georef.pixel_size,
                        operation_description=outcome.output_note,
                    )
                )
                outcome.source_crs_outputs.remove(georef)
            elif settings.write_eov_output:
                eov_path = os.path.join(
                    output_dir, "{0}_EOV{1}".format(base, extension)
                )
                eov = warp_to_eov(
                    source_path=georef.output_path,
                    output_path=eov_path,
                    resampling=settings.resampling,
                    output_format=settings.output_format,
                    compression=settings.compression,
                    pixel_size=pixel_size,
                    clip_extent=settings.clip_extent,
                    build_overviews=settings.build_overviews,
                    coordinate_operation=candidate.to_eov_pipeline,
                    feedback=feedback,
                    extra_metadata={
                        "HCCD_SOURCE_CRS_FILE": os.path.basename(georef.output_path),
                        "HCCD_CANDIDATE": candidate.name,
                    },
                )
                outcome.eov_outputs.append(eov)
                outcome.warnings.extend(eov.warnings)

            if (
                not settings.write_source_crs_output
                and export_mode is ExportMode.HISTORICAL_TWO_STEP
                # a VRT csak hivatkozik a georeferált állományra
                and gdal_driver_name(settings.output_format) != "VRT"
            ):
                try:
                    os.remove(georef.output_path)
                    outcome.source_crs_outputs.remove(georef)
                except OSError:  # pragma: no cover
                    pass
        if feedback is not None:
            try:
                feedback.set_progress(100.0 * (index + 1) / total)
            except Exception:  # pragma: no cover
                pass

    if settings.warp_mode is WarpMode.TPS and outcome.verification:
        outcome.warnings.append(
            "A TPS kimenet az illesztőpontokon pontosan átmegy, ezért a "
            "visszamért hibájuk közel nulla. Ez nem a kimenet pontossága."
        )
    if settings.build_mosaic and len(outcome.eov_outputs) > 1:
        outcome.mosaic = build_mosaic(
            [o.output_path for o in outcome.eov_outputs],
            os.path.join(
                output_dir, os.path.splitext(settings.mosaic_name)[0] + extension
            ),
            output_format=settings.output_format,
            compression=settings.compression,
            pixel_size=(
                settings.manual_pixel_size
                if settings.resolution_mode == "manual" else reference_pixel_size
            ),
            clip_extent=settings.clip_extent,
            priority=settings.raster_priority,
            resampling=settings.resampling,
            build_overviews=settings.build_overviews,
            feedback=feedback,
        )
    elif settings.build_mosaic:
        outcome.warnings.append(
            "A mozaikhoz legalább két EOV-kimenet szükséges."
        )
    return outcome
