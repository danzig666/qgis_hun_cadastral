"""Jelentések és mentett eredmények előállítása.

Készül:

1. HTML-jelentés (beágyazott SVG-diagramokkal, önálló fájl);
2. JSON gépi jelentés;
3. CSV-rangsor;
4. GCP CSV;
5. residual GeoPackage (ha a GDAL/OGR elérhető) – különben GeoJSON;
6. a felhasznált CRS-definíciók másolata;
7. futtatási napló;
8. opcionális PDF – csak akkor, ha extra függőség nélkül előállítható.
"""

from __future__ import annotations

import csv
import datetime
import html
import io
import json
import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import charts
from .analysis import choose_export_model
from .coordinate_ops import definition_hash
from .models import (
    AnalysisResult,
    CandidateResult,
    Confidence,
    CrsCandidate,
    EOV_AUTHID,
    FitModel,
    GcpPair,
    PLUGIN_VERSION,
    ResidualRecord,
)
from .project_io import atomic_write_text, write_gcp_csv

__all__ = ["ReportBundle", "write_reports", "residual_layer_fields"]


def _f(value: Any, digits: int = 3, dash: str = "–") -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return dash
    if not math.isfinite(number):
        return dash
    return "{0:.{1}f}".format(number, digits)


def _pct(value: Any, digits: int = 0) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "–"
    if not math.isfinite(number):
        return "–"
    return "{0:.{1}%}".format(number, digits)


def _esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]],
           left_columns: Sequence[int] = (), highlight_first: bool = False) -> str:
    out = ["<table><thead><tr>"]
    for index, header in enumerate(headers):
        cls = ' class="t"' if index in left_columns else ""
        out.append("<th{0}>{1}</th>".format(cls, _esc(header)))
    out.append("</tr></thead><tbody>")
    for row_index, row in enumerate(rows):
        cls = ' class="best"' if (highlight_first and row_index == 0) else ""
        out.append("<tr{0}>".format(cls))
        for index, cell in enumerate(row):
            cell_cls = ' class="t"' if index in left_columns else ""
            out.append("<td{0}>{1}</td>".format(cell_cls, cell))
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out)


@dataclass
class ReportBundle:
    """A létrehozott jelentésfájlok."""

    html_path: str = ""
    json_path: str = ""
    ranking_csv_path: str = ""
    gcp_csv_path: str = ""
    residual_layer_path: str = ""
    crs_definitions_path: str = ""
    log_path: str = ""
    pdf_path: str = ""
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "html": self.html_path,
            "json": self.json_path,
            "ranking_csv": self.ranking_csv_path,
            "gcp_csv": self.gcp_csv_path,
            "residual_layer": self.residual_layer_path,
            "crs_definitions": self.crs_definitions_path,
            "log": self.log_path,
            "pdf": self.pdf_path,
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Residual réteg
# ---------------------------------------------------------------------------

def residual_layer_fields() -> List[Tuple[str, str]]:
    """A residual réteg attribútumai (név, típus)."""
    return [
        ("raster_id", "str"),
        ("gcp_id", "str"),
        ("candidate_id", "str"),
        ("model", "str"),
        ("observed_e", "float"),
        ("observed_n", "float"),
        ("predicted_e", "float"),
        ("predicted_n", "float"),
        ("residual_e", "float"),
        ("residual_n", "float"),
        ("residual_length", "float"),
        ("weight", "float"),
        ("robust_weight", "float"),
        ("is_inlier", "int"),
        ("fold_id", "int"),
        ("note", "str"),
    ]


def write_residual_layers(
    residuals: Sequence[ResidualRecord], path: str
) -> Tuple[str, List[str]]:
    """Pont- és vonalréteg EOV-ban.

    A vonal a tényleges ponttól a becsült pont felé mutat.  Elsődlegesen
    GeoPackage készül; ha a GDAL/OGR nem elérhető, GeoJSON-ra váltunk.
    """
    warnings: List[str] = []
    try:
        from .gdal_utils import gdal_modules

        _gdal, ogr, osr = gdal_modules()
    except Exception:
        return _write_residual_geojson(residuals, os.path.splitext(path)[0] + ".geojson"), [
            "A GDAL/OGR nem érhető el, ezért a residual réteg GeoJSON-ként készült."
        ]

    if os.path.exists(path):
        os.remove(path)
    driver = ogr.GetDriverByName("GPKG")
    if driver is None:
        return _write_residual_geojson(residuals, os.path.splitext(path)[0] + ".geojson"), [
            "Nincs GPKG meghajtó, a residual réteg GeoJSON-ként készült."
        ]
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    source = driver.CreateDataSource(path)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(23700)
    try:
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except Exception:  # pragma: no cover
        pass

    type_map = {
        "str": ogr.OFTString,
        "float": ogr.OFTReal,
        "int": ogr.OFTInteger,
    }
    for layer_name, geom_type in (
        ("residual_points", ogr.wkbPoint),
        ("residual_vectors", ogr.wkbLineString),
    ):
        layer = source.CreateLayer(layer_name, srs, geom_type)
        for name, kind in residual_layer_fields():
            layer.CreateField(ogr.FieldDefn(name, type_map[kind]))
        definition = layer.GetLayerDefn()
        for record in residuals:
            feature = ogr.Feature(definition)
            data = record.to_dict()
            for name, kind in residual_layer_fields():
                value = data.get(name)
                if kind == "int":
                    feature.SetField(name, int(bool(value)) if isinstance(value, bool) else int(value))
                elif kind == "float":
                    feature.SetField(name, float(value))
                else:
                    feature.SetField(name, str(value))
            if geom_type == ogr.wkbPoint:
                geometry = ogr.Geometry(ogr.wkbPoint)
                geometry.AddPoint_2D(record.observed_e, record.observed_n)
            else:
                geometry = ogr.Geometry(ogr.wkbLineString)
                geometry.AddPoint_2D(record.observed_e, record.observed_n)
                geometry.AddPoint_2D(record.predicted_e, record.predicted_n)
            feature.SetGeometry(geometry)
            layer.CreateFeature(feature)
            feature = None
    source = None
    return path, warnings


def _write_residual_geojson(
    residuals: Sequence[ResidualRecord], path: str
) -> str:
    features = []
    for record in residuals:
        data = record.to_dict()
        features.append(
            {
                "type": "Feature",
                "properties": data,
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [record.observed_e, record.observed_n],
                        [record.predicted_e, record.predicted_n],
                    ],
                },
            }
        )
    payload = {
        "type": "FeatureCollection",
        "name": "residual_vectors",
        "crs": {
            "type": "name",
            "properties": {"name": "urn:ogc:def:crs:EPSG::23700"},
        },
        "features": features,
    }
    return atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------------------
# HTML-jelentés
# ---------------------------------------------------------------------------

def _confidence_class(confidence: Confidence) -> str:
    return {
        Confidence.HIGH: "high",
        Confidence.MEDIUM: "medium",
        Confidence.UNCERTAIN: "uncertain",
        Confidence.FAILED: "failed",
    }[confidence]


def _ranking_table(result: AnalysisResult) -> str:
    headers = [
        "#", "Jelölt", "Rövidítés", "Vetületi csoport", "Jelölttípus",
        "Alapértelmezett", "Térképtípus-rel.", "Méretarány-rel.",
        "Korszak-rel.", "Földrajzi rel.",
        "Ellenőrzött", "Területileg megfelelő",
        "Helmert CV-RMSE (m)", "Affin CV-RMSE (m)", "Medián (m)", "P95 (m)",
        "Max (m)", "Inlier", "Residual-trend", "Affin anizotrópia",
        "P(best)", "Javulás a helyi modellhez képest",
        "EOV-transzformáció", "Automatikus export", "Bizonyosság",
        "Javasolt exportmód", "Figyelmeztetés",
    ]
    rows = []
    for c in result.ranked:
        rows.append(
            [
                str(c.rank),
                _esc(c.candidate_name),
                _esc(c.short_name or "–"),
                _esc(c.category.label_hu),
                _esc(c.candidate_type.label_hu),
                "alapértelmezett" if c.enabled_by_default else "opcionális",
                _pct(c.relevance.map_type),
                _pct(c.relevance.scale),
                _pct(c.relevance.period),
                _pct(c.relevance.geographic),
                "igen" if c.verified else "<b>nem</b>",
                "igen" if c.area_ok else "<b>nem</b>",
                _f(c.cv_rmse),
                _f(c.cv_rmse_affine),
                _f(c.median_error),
                _f(c.p95_error),
                _f(c.max_error),
                _pct(c.inlier_ratio),
                _f(c.trend_score),
                _f(c.affine_anisotropy, 5),
                _pct(c.bootstrap_win_probability),
                _pct(c.improvement_over_local, 1),
                "elérhető" if c.transformable_to_eov and c.transform_available else "nincs",
                "igen" if c.auto_export_allowed else "nem",
                _esc(c.confidence.label_hu) if c.rank == 1 else "–",
                _esc(c.recommended_export_mode.label_hu),
                _esc("; ".join(c.warnings[:2])),
            ]
        )
    return _table(
        headers, rows, left_columns=(1, 2, 3, 4, 5, 24, 25, 26), highlight_first=True
    )


def _candidate_info_table(candidates: Sequence[CrsCandidate]) -> str:
    headers = [
        "Jelölt", "Ellenőrzött", "Definíció típusa", "Definíció hash",
        "Jellemző korszak", "Forrás",
    ]
    rows = []
    for c in candidates:
        rows.append(
            [
                _esc(c.name),
                "igen" if c.verified else "<b>nem</b>",
                _esc(c.definition_type if c.has_definition else "hiányzik"),
                "<code>{0}</code>".format(definition_hash(c.definition)),
                _esc(c.typical_period),
                _esc((c.source_reference or "")[:180]),
            ]
        )
    return _table(headers, rows, left_columns=(0, 2, 4, 5))


def _map_context_table(result: AnalysisResult) -> str:
    """A térkép megadott metaadatai és a térbeli környezet."""
    context = result.map_context
    spatial = result.spatial_context or {}
    headers = ["Adat", "Érték"]
    rows = [
        ["Térkép típusa", _esc(context.map_type.label_hu)],
        ["Névleges méretarány", _esc(context.nominal_scale)],
        ["Eredeti felmérés éve",
         str(context.original_survey_year) if context.original_survey_year else "nem ismert"],
        ["Kiadás / másolás éve",
         str(context.publication_year) if context.publication_year else "nem ismert"],
        ["Utolsó változásvezetés éve",
         str(context.last_update_year) if context.last_update_year else "nem ismert"],
    ]
    if spatial.get("available"):
        rows.extend([
            ["Pontfelhő centroidja (WGS84)",
             "{0:.5f}° E, {1:.5f}° N".format(
                 spatial.get("centroid_lon") or 0.0, spatial.get("centroid_lat") or 0.0
             )],
            ["Terület átmérője", _f(spatial.get("span_km"), 2) + " km"],
            ["Budapest területére esik", "igen" if spatial.get("in_budapest") else "nem"],
            ["UTM-zóna", str(spatial.get("utm_zone") or "–")],
            ["Átlépi a 18°E zónahatárt",
             "igen" if spatial.get("crosses_zone_boundary") else "nem"],
        ])
    block = (
        '<div class="info">A térkép <b>kiadási éve nem feltétlenül az eredeti '
        "felmérés éve</b>. Egy 1975 utáni kiadású 1:2880-as szelvény alapja "
        "lehet jóval korábbi STG-, HÉR-, HKR- vagy HDR-felmérés, ezért a plugin "
        "évszám alapján <b>soha nem zár ki</b> történeti vetületet. A "
        "térképtípus, a méretarány és az évszámok kizárólag a jelöltek "
        "felületi sorrendjét és az „ajánlott jelöltek” listát befolyásolják – "
        "a statisztikai rangsort nem.</div>"
    )
    return block + _table(headers, rows, left_columns=(0, 1))


def _raster_table(result: AnalysisResult) -> str:
    headers = ["Raszter", "Fájl", "Méret (px)", "Sávok", "DPI", "Közelítő CRS", "Aktív pontok"]
    rows = []
    counts = result.coverage.points_per_raster
    for r in result.rasters:
        rows.append(
            [
                _esc(r.name),
                "<code>{0}</code>".format(_esc(os.path.basename(r.path))),
                "{0} × {1}".format(r.width, r.height),
                str(r.band_count),
                _f(r.dpi, 0) if r.dpi else "–",
                _esc(r.approximate_crs or "–"),
                str(counts.get(r.raster_id, 0)),
            ]
        )
    return _table(headers, rows, left_columns=(0, 1, 5))


def _coverage_table(result: AnalysisResult) -> str:
    cov = result.coverage
    headers = ["Mutató", "Érték"]
    rows = [
        ["Összes pont", str(cov.total_points)],
        ["Aktív pont", str(cov.enabled_points)],
        ["Kontrollpont / ellenőrzőpont",
         "{0} / {1}".format(cov.control_points, cov.check_points)],
        ["GCP konvex burok területe (m²)", _f(cov.hull_area_m2, 0)],
        ["Legkisebb szomszédtávolság (m)", _f(cov.min_nn_distance_m, 2)],
        ["Medián szomszédtávolság (m)", _f(cov.median_nn_distance_m, 2)],
        ["Kondíciószám", _f(cov.condition_number, 1)],
        ["Kollinearitási mutató", _f(cov.collinearity, 4)],
        ["Csomósodási mutató", _f(cov.clustering_index, 3)],
        ["Legnagyobb pontmentes terület átmérője (m)", _f(cov.largest_gap_m, 0)],
    ]
    for rid, ratio in sorted(cov.hull_area_ratio_per_raster.items()):
        rows.append(
            ["Lefedettség – {0} (a képfelület aránya)".format(rid), _pct(ratio, 1)]
        )
    for rid, ratio in sorted(cov.edge_coverage_ratio_per_raster.items()):
        rows.append(["Szélek lefedettsége – {0}".format(rid), _pct(ratio, 0)])
    return _table(headers, rows, left_columns=(0,))


def _param_table(result: AnalysisResult) -> str:
    best = result.candidate(result.selected_candidate_id or "") or result.best
    if best is None:
        return "<p>Nincs kiértékelt jelölt.</p>"
    out = []
    for model_key, mr in best.model_results.items():
        if mr.failed or not mr.params_per_raster:
            continue
        headers = [
            "Raszter", "a0", "a1", "a2", "b0", "b1", "b2",
            "Forgatás (°)", "Skála 1", "Skála 2", "Nyírás", "Anizotrópia",
            "Determináns", "Tükrözött", "m/pixel", "RMSE (m)",
        ]
        rows = []
        for rid, params in sorted(mr.params_per_raster.items()):
            dec = mr.decomposition_per_raster.get(rid)
            rows.append(
                [
                    _esc(rid),
                    _f(params.a0, 3), _f(params.a1, 6), _f(params.a2, 6),
                    _f(params.b0, 3), _f(params.b1, 6), _f(params.b2, 6),
                    _f(dec.rotation_deg, 4) if dec else "–",
                    _f(dec.scale_major, 6) if dec else "–",
                    _f(dec.scale_minor, 6) if dec else "–",
                    _f(dec.shear, 6) if dec else "–",
                    _f(dec.anisotropy, 6) if dec else "–",
                    _f(dec.determinant, 6) if dec else "–",
                    ("igen" if dec.is_mirrored else "nem") if dec else "–",
                    _f(mr.estimated_scale_m_per_pixel.get(rid), 4),
                    _f(mr.rmse_per_raster.get(rid), 3),
                ]
            )
        out.append("<h3>{0}</h3>".format(_esc(FitModel(model_key).label_hu)))
        out.append(_table(headers, rows, left_columns=(0,)))
    return "".join(out) or "<p>Nincs érvényes illesztés.</p>"


def _residual_table(result: AnalysisResult) -> str:
    headers = [
        "Jelölt", "Modell", "Tanító RMSE", "Súlyozott RMSE", "Ellenőrzési RMSE",
        "Medián", "MAD", "P68", "P90", "P95", "Max",
        "Keleti torzítás", "Északi torzítás", "Átlagos hibavektor",
        "Inlier", "Outlierek",
    ]
    rows = []
    for c in result.ranked:
        for model_key, mr in c.model_results.items():
            if mr.failed:
                continue
            rows.append(
                [
                    _esc(c.candidate_name),
                    _esc(FitModel(model_key).label_hu),
                    _f(mr.train.rmse), _f(mr.train.weighted_rmse),
                    _f(mr.validation.rmse),
                    _f(mr.validation.median_error), _f(mr.validation.mad),
                    _f(mr.validation.p68), _f(mr.validation.p90),
                    _f(mr.validation.p95), _f(mr.validation.max_error),
                    _f(mr.train.bias_east), _f(mr.train.bias_north),
                    _f(mr.train.mean_vector_length),
                    _pct(mr.train.inlier_ratio), str(mr.train.outlier_count),
                ]
            )
    return _table(headers, rows, left_columns=(0, 1))


def _excluded_table(result: AnalysisResult) -> str:
    best = result.candidate(result.selected_candidate_id or "") or result.best
    if best is None:
        return "<p>Nincs kiértékelt jelölt.</p>"
    mr = best.model_results.get(best.primary_model.value)
    if mr is None:
        return "<p>Nincs elsődleges modelleredmény.</p>"
    headers = [
        "Pont", "Raszter", "Robusztus súly", "Státusz", "Hiba (m)",
        "Kizárás indoka",
    ]
    rows = []
    by_id = {r.gcp_id: r for r in mr.residuals}
    for gcp_id, inlier in sorted(mr.is_inlier.items()):
        if inlier:
            continue
        record = by_id.get(gcp_id)
        rows.append(
            [
                _esc(gcp_id),
                _esc(record.raster_id if record else "–"),
                _f(mr.robust_weights.get(gcp_id), 4),
                "outlier",
                _f(record.residual_length if record else float("nan")),
                _esc(mr.exclusion_reason.get(gcp_id, "")),
            ]
        )
    if not rows:
        return '<div class="info">Egyetlen pont sem lett kiugrónak jelölve.</div>'
    return (
        '<div class="info">A plugin a kiugró pontokat <b>nem törli</b>, csak '
        "megjelöli és lecsökkenti a súlyukat.</div>"
        + _table(headers, rows, left_columns=(0, 1, 3, 5))
    )


def _bootstrap_block(result: AnalysisResult) -> str:
    boot = result.bootstrap
    if boot.iterations == 0:
        return '<div class="warn">Bootstrap nem futott le.</div>'
    headers = ["Jelölt", "P(best)", "Rangstabilitás (top-3)"]
    rows = [
        [
            _esc(c.candidate_name),
            _pct(boot.win_probability.get(c.candidate_id, 0.0), 1),
            _pct(boot.rank_stability.get(c.candidate_id, 0.0), 1),
        ]
        for c in result.ranked
    ]
    extra = (
        "<p>Ismétlések: <b>{0}</b>, véletlenmag: <code>{1}</code>. "
        "A legjobb és a második jelölt hibakülönbségének mediánja: "
        "<b>{2} m</b>, 95%-os konfidenciaintervallum: <b>[{3}; {4}] m</b>.</p>"
    ).format(
        boot.iterations, boot.seed,
        _f(boot.best_second_gap_median),
        _f(boot.best_second_gap_ci[0]), _f(boot.best_second_gap_ci[1]),
    )
    unstable = (
        '<div class="warn">A bootstrap-rangsor instabil.</div>' if boot.unstable else ""
    )
    return extra + unstable + _table(headers, rows, left_columns=(0,))


def _charts_block(result: AnalysisResult) -> str:
    ranked = result.ranked
    labels = [c.candidate_name for c in ranked]
    figures = []

    figures.append(
        (
            charts.bar_chart_svg(
                labels, [c.cv_rmse for c in ranked],
                title="Keresztvalidációs EOV-RMSE jelöltenként", unit="m",
                highlight_index=0,
            ),
            "Alacsonyabb érték a jobb. Ez az elsődleges rangsorolási változó.",
        )
    )
    figures.append(
        (
            charts.bar_chart_svg(
                labels, [c.bootstrap_win_probability for c in ranked],
                title="Bootstrap győzelmi arány – P(best)", unit="",
                highlight_index=0,
            ),
            "Annak aránya, hogy az adott jelölt lett első a bootstrap-ismétlésekben.",
        )
    )
    figures.append(
        (
            charts.grouped_bar_chart_svg(
                labels,
                {
                    "Helmert": [c.cv_rmse for c in ranked],
                    "Affin": [c.cv_rmse_affine for c in ranked],
                },
                title="Helmert és affin eredmény összehasonlítása", unit="m",
            ),
            "Nagy különbség irányfüggő papír- vagy szkennelési torzulásra utal.",
        )
    )
    best = result.candidate(result.selected_candidate_id or "") or result.best
    if best is not None:
        mr = best.model_results.get(best.primary_model.value)
        if mr and mr.residuals:
            lengths = [r.residual_length for r in mr.residuals]
            figures.append(
                (
                    charts.histogram_svg(
                        lengths, title="Residual-hosszak eloszlása (legjobb jelölt)",
                        unit="m",
                    ),
                    "A maradékhibák hisztogramja a legjobb jelölt elsődleges modelljénél.",
                )
            )
            cx = sum(r.observed_e for r in mr.residuals) / len(mr.residuals)
            cy = sum(r.observed_n for r in mr.residuals) / len(mr.residuals)
            dist = [
                math.hypot(r.observed_e - cx, r.observed_n - cy) for r in mr.residuals
            ]
            figures.append(
                (
                    charts.scatter_svg(
                        dist, lengths,
                        title="Hiba a pontfelhő centroidjától mért távolság függvényében",
                        x_label="távolság a centroidtól (m)",
                        y_label="residual hossza (m)",
                    ),
                    "Növekvő tendencia rossz vetületre vagy méretaránytévesztésre utalhat.",
                )
            )
            if mr.rmse_per_fold:
                keys = sorted(mr.rmse_per_fold.keys(), key=lambda k: int(k))
                figures.append(
                    (
                        charts.bar_chart_svg(
                            ["fold {0}".format(int(k) + 1) for k in keys],
                            [mr.rmse_per_fold[k] for k in keys],
                            title="Foldonkénti ellenőrzési RMSE", unit="m",
                        ),
                        "Erősen szóró foldhibák instabil térbeli validációt jeleznek.",
                    )
                )
    return "".join(
        "<figure>{0}<figcaption>{1}</figcaption></figure>".format(svg, _esc(caption))
        for svg, caption in figures
    )


def _crs_block(
    result: AnalysisResult,
    candidates: Sequence[CrsCandidate],
    operations: Optional[Dict[str, str]] = None,
) -> str:
    parts = []
    selected = result.selected_candidate_id
    for c in candidates:
        if not c.has_definition:
            continue
        marker = " (kiválasztott)" if c.candidate_id == selected else ""
        parts.append("<h3>{0}{1}</h3>".format(_esc(c.name), marker))
        if c.parameter_provenance:
            parts.append("<ul>")
            for line in c.parameter_provenance:
                parts.append("<li>{0}</li>".format(_esc(line)))
            parts.append("</ul>")
        if operations and c.candidate_id in operations:
            parts.append(
                "<p>Alkalmazott koordinátaművelet a(z) {0} felé: <code>{1}</code></p>".format(
                    EOV_AUTHID, _esc(operations[c.candidate_id])
                )
            )
        parts.append("<pre>{0}</pre>".format(_esc(c.definition)))
    return "".join(parts) or "<p>Nincs definícióval rendelkező jelölt.</p>"


def _warnings_block(warnings: Sequence[str], css: str = "warn") -> str:
    items = [w for w in warnings if w]
    if not items:
        return ""
    return '<div class="{0}"><ul>{1}</ul></div>'.format(
        css, "".join("<li>{0}</li>".format(_esc(w)) for w in items)
    )


def _output_table(outputs: Sequence[Dict[str, Any]]) -> str:
    if not outputs:
        return "<p>Ebben a futásban nem készült raszterkimenet.</p>"
    headers = ["Szerep", "Fájl", "CRS", "Méret (px)", "Pixelméret (m)", "Warp-mód"]
    rows = []
    for item in outputs:
        rows.append(
            [
                _esc(item.get("role", "")),
                "<code>{0}</code>".format(_esc(item.get("path", ""))),
                _esc(item.get("crs", "")),
                "{0} × {1}".format(item.get("width", "?"), item.get("height", "?")),
                _f(item.get("pixel_size"), 4),
                _esc(item.get("warp_mode", "")),
            ]
        )
    return _table(headers, rows, left_columns=(0, 1, 2, 5))


def render_html(
    result: AnalysisResult,
    candidates: Sequence[CrsCandidate],
    outputs: Optional[Sequence[Dict[str, Any]]] = None,
    operations: Optional[Dict[str, str]] = None,
    template_path: Optional[str] = None,
    json_name: str = "jelentes.json",
) -> str:
    """A HTML-jelentés összeállítása."""
    template_path = template_path or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "templates", "report.html",
    )
    with open(template_path, "r", encoding="utf-8") as handle:
        template = handle.read()

    best = result.candidate(result.selected_candidate_id or "") or result.best
    env = result.environment
    environment_line = " · ".join(
        "{0}: {1}".format(k, v) for k, v in sorted(env.items()) if v
    )
    override_block = ""
    if result.manual_override:
        override_block = (
            '<div class="warn"><b>Kézi felülbírálás történt.</b> A kiválasztott '
            "vetületet a felhasználó adta meg, nem a statisztikai rangsor "
            "automatikus eredménye.</div>"
        )
    if best is not None and not best.verified:
        override_block += (
            '<div class="bad"><b>Nem ellenőrzött CRS-definíció.</b> A kiválasztott '
            "jelölt paraméterei nem hiteles, hivatkozott forrásból származnak, "
            "ezért a kimenet geodéziai pontossága nem garantált.</div>"
        )

    values = {
        "TITLE": "Kataszteri vetületfelismerő – elemzési jelentés",
        "PROJECT_NAME": _esc(result.project_name or "névtelen projekt"),
        "CREATED_AT": _esc(result.created_at),
        "ENVIRONMENT_LINE": _esc(environment_line),
        "SELECTED_NAME": _esc(best.candidate_name if best else "nincs kiválasztva"),
        "CONFIDENCE_CLASS": _confidence_class(result.confidence),
        "CONFIDENCE_LABEL": _esc(result.confidence.label_hu),
        "BEST_CV_RMSE": (_f(best.cv_rmse) + " m") if best else "–",
        "GCP_ACTIVE": str(result.coverage.enabled_points),
        "GCP_TOTAL": str(result.coverage.total_points),
        "OVERRIDE_BLOCK": override_block,
        "WARNINGS_BLOCK": _warnings_block(result.warnings),
        "MAP_CONTEXT_TABLE": _map_context_table(result),
        "RASTER_TABLE": _raster_table(result),
        "COVERAGE_TABLE": _coverage_table(result),
        "COVERAGE_WARNINGS": _warnings_block(
            result.coverage.warnings, "bad" if result.coverage.severe else "warn"
        ),
        "CANDIDATE_INFO_TABLE": _candidate_info_table(candidates),
        "RANKING_TABLE": _ranking_table(result),
        "CHARTS": _charts_block(result),
        "PARAM_TABLE": _param_table(result),
        "RESIDUAL_TABLE": _residual_table(result),
        "BOOTSTRAP_BLOCK": _bootstrap_block(result),
        "EXCLUDED_TABLE": _excluded_table(result),
        "OUTPUT_TABLE": _output_table(outputs or []),
        "CRS_BLOCK": _crs_block(result, candidates, operations),
        "LOG": _esc("\n".join(result.log_lines)),
        "PLUGIN_VERSION": PLUGIN_VERSION,
        "JSON_NAME": _esc(json_name),
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)
    return template


# ---------------------------------------------------------------------------
# CSV-k
# ---------------------------------------------------------------------------

def write_ranking_csv(result: AnalysisResult, path: str) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\n")
    writer.writerow(
        [
            "rank", "candidate_id", "candidate_name", "verified", "area_ok",
            "cv_rmse_m", "cv_rmse_affine_m", "train_rmse_m", "median_m",
            "p95_m", "max_m", "inlier_ratio", "trend_score",
            "affine_anisotropy", "affine_shear", "helmert_affine_gap_m",
            "roundtrip_error_m", "failed_transforms",
            "bootstrap_p_best", "rank_stability", "composite_score",
            "confidence", "transform_available", "warnings",
        ]
    )
    for c in result.ranked:
        writer.writerow(
            [
                c.rank, c.candidate_id, c.candidate_name,
                int(c.verified), int(c.area_ok),
                _f(c.cv_rmse, 6), _f(c.cv_rmse_affine, 6), _f(c.train_rmse, 6),
                _f(c.median_error, 6), _f(c.p95_error, 6), _f(c.max_error, 6),
                _f(c.inlier_ratio, 4), _f(c.trend_score, 6),
                _f(c.affine_anisotropy, 8), _f(c.affine_shear, 8),
                _f(c.helmert_affine_gap, 6), _f(c.roundtrip_error_m, 6),
                c.failed_transform_count,
                _f(c.bootstrap_win_probability, 4), _f(c.rank_stability, 4),
                _f(c.composite_score, 6),
                c.confidence.value, int(c.transform_available),
                " | ".join(c.warnings),
            ]
        )
    return atomic_write_text(path, buffer.getvalue())


def write_crs_definitions(candidates: Sequence[CrsCandidate], path: str) -> str:
    payload = {
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "plugin_version": PLUGIN_VERSION,
        "definitions": [
            {
                "id": c.candidate_id,
                "name_hu": c.name_hu,
                "verified": c.verified,
                "definition_type": c.definition_type,
                "definition": c.definition,
                "bound_crs_definition": c.bound_crs_definition,
                "to_eov_pipeline": c.to_eov_pipeline,
                "definition_sha256_16": definition_hash(c.definition),
                "source_reference": c.source_reference,
                "parameter_provenance": list(c.parameter_provenance),
                "notes": c.notes,
            }
            for c in candidates
        ],
    }
    return atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))


def try_write_pdf(html_path: str, pdf_path: str) -> Tuple[str, List[str]]:
    """PDF előállítása **csak** extra függőség nélkül.

    A QGIS-szel szállított Qt WebEngine/QPrinter kombináció nem minden
    platformon és nem minden verzióban elérhető, ezért ha bármi hiányzik,
    a PDF egyszerűen kimarad, és ezt jelezzük.
    """
    try:
        from qgis.PyQt.QtGui import QTextDocument
        from qgis.PyQt.QtPrintSupport import QPrinter
        from qgis.PyQt.QtCore import QSizeF
    except Exception:
        return "", [
            "PDF-jelentés nem készült: a Qt nyomtatási modul nem érhető el."
        ]
    try:
        with open(html_path, "r", encoding="utf-8") as handle:
            content = handle.read()
        document = QTextDocument()
        document.setHtml(content)
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(pdf_path)
        document.print(printer)
        if os.path.isfile(pdf_path) and os.path.getsize(pdf_path) > 0:
            return pdf_path, [
                "A PDF a Qt egyszerű HTML-motorjával készült, ezért az SVG-diagramok "
                "nem jelennek meg benne. Teljes értékű változat a HTML-jelentés."
            ]
    except Exception as exc:
        return "", ["PDF-jelentés nem készült: {0}".format(exc)]
    return "", ["PDF-jelentés nem készült."]


# ---------------------------------------------------------------------------
# Fő belépési pont
# ---------------------------------------------------------------------------

def write_reports(
    result: AnalysisResult,
    candidates: Sequence[CrsCandidate],
    output_dir: str,
    base_name: str = "vetuletfelismeres",
    outputs: Optional[Sequence[Dict[str, Any]]] = None,
    operations: Optional[Dict[str, str]] = None,
    write_pdf: bool = False,
) -> ReportBundle:
    """Az összes jelentésfájl előállítása egy mappába."""
    os.makedirs(output_dir, exist_ok=True)
    bundle = ReportBundle()

    json_name = "{0}_jelentes.json".format(base_name)
    bundle.json_path = atomic_write_text(
        os.path.join(output_dir, json_name),
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
    )
    bundle.html_path = atomic_write_text(
        os.path.join(output_dir, "{0}_jelentes.html".format(base_name)),
        render_html(result, candidates, outputs, operations, json_name=json_name),
    )
    bundle.ranking_csv_path = write_ranking_csv(
        result, os.path.join(output_dir, "{0}_rangsor.csv".format(base_name))
    )
    bundle.gcp_csv_path = write_gcp_csv(
        result.gcps, os.path.join(output_dir, "{0}_gcp.csv".format(base_name))
    )
    bundle.crs_definitions_path = write_crs_definitions(
        candidates, os.path.join(output_dir, "{0}_crs_definiciok.json".format(base_name))
    )
    bundle.log_path = atomic_write_text(
        os.path.join(output_dir, "{0}_naplo.txt".format(base_name)),
        "\n".join(result.log_lines) + "\n",
    )

    best = result.candidate(result.selected_candidate_id or "") or result.best
    residuals: List[ResidualRecord] = []
    if best is not None:
        for mr in best.model_results.values():
            residuals.extend(mr.residuals)
    if residuals:
        path, warnings = write_residual_layers(
            residuals, os.path.join(output_dir, "{0}_residual.gpkg".format(base_name))
        )
        bundle.residual_layer_path = path
        bundle.warnings.extend(warnings)

    if write_pdf:
        pdf_path, warnings = try_write_pdf(
            bundle.html_path,
            os.path.join(output_dir, "{0}_jelentes.pdf".format(base_name)),
        )
        bundle.pdf_path = pdf_path
        bundle.warnings.extend(warnings)
    return bundle
