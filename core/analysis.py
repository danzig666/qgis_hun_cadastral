"""Az elemzési mag: jelölt vetületek kiértékelése és rangsorolása.

Ez a modul köti össze a transzformációkat, az illesztést, a robusztus
becslést, a keresztvalidációt, a bootstrapet és a rangsorolást.  A GUI és a
Processing algoritmusok egyaránt **ezt** használják, üzleti logika sehol
máshol nincs.

Az eljárás jelöltenként:

1. az EOV-pontokat visszatranszformálja a jelölt vetületbe (gyorsítótárazva);
2. raszterenként robusztus Helmert- és affin transzformációt illeszt;
3. az illesztett pontokat visszatranszformálja EOV-ba;
4. EOV-méterben számítja a maradékhibákat;
5. térbeli keresztvalidációt végez;
6. vizsgálja a hibák nagyságát, eloszlását és térbeli szerkezetét;
7. bootstrap-pel becsli a rangsor stabilitását.
"""

from __future__ import annotations

import datetime
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import bootstrap as bootstrap_mod
from .coordinate_ops import (
    CandidateTransform,
    CrsError,
    CrsValidationReport,
    build_transform,
    definition_hash,
)
from .cross_validation import FoldPlan, build_folds
from .fitting import (
    FitError,
    apply_params,
    decompose_linear,
    fit_linear,
    fit_similarity,
)
from .models import (
    AFFINE_NULL_MODEL_ID,
    AnalysisResult,
    AnalysisSettings,
    CandidateRelevance,
    CandidateResult,
    Confidence,
    CoverageDiagnostics,
    CrsCandidate,
    CvStrategy,
    ExportMode,
    FitModel,
    GcpPair,
    MapContext,
    ModelResult,
    NULL_MODEL_ID,
    RasterInput,
    RasterWeighting,
    ResidualRecord,
    TransformParams,
)
from .recommendation import (
    SpatialContext,
    build_spatial_context,
    evaluate_catalog,
)
from .residual_analysis import analyse_residuals
from .robust import RobustFit, robust_fit
from .scoring import classify_confidence, compute_diagnostics, rank_candidates
from .validation import assess_coverage, convex_hull, polygon_area

__all__ = [
    "Analyzer",
    "AnalysisFeedback",
    "CandidateCache",
    "EQUIVALENCE_TOLERANCE_M",
    "equivalence_reference_grid",
]


# ---------------------------------------------------------------------------
# Definíciós egyenértékűség
# ---------------------------------------------------------------------------

#: Két CRS-definíciót akkor tekintünk egyenértékűnek, ha az alábbi rögzített
#: rácson egyetlen hasonlósági transzformációval ennél kisebb eltéréssel
#: egymásba vihetők.  A katalógus jelöltjein mérve a ténylegesen egyenértékű
#: párok eltérése 2,3 mm alatt marad, a legközelebbi ténylegesen KÜLÖNBÖZŐ
#: vetületpáré 38 mm; az 1 cm-es küszöb e két nagyságrend közé esik.
EQUIVALENCE_TOLERANCE_M = 0.01

#: A referenciarács EOV-ban, a történeti Magyarországot lefedő téglalapon.
_EQUIVALENCE_GRID_E = (430000.0, 930000.0)
_EQUIVALENCE_GRID_N = (50000.0, 360000.0)
_EQUIVALENCE_GRID_STEPS = 6


def equivalence_reference_grid() -> Tuple[np.ndarray, np.ndarray]:
    """Rögzített EOV-rács a definíciós egyenértékűség vizsgálatához.

    Szándékosan független a felhasználó illesztőpontjaitól: a jelöltek
    egyenértékűsége a definíciók tulajdonsága, nem a szelvény méretéé.
    """
    e_axis = np.linspace(
        _EQUIVALENCE_GRID_E[0], _EQUIVALENCE_GRID_E[1], _EQUIVALENCE_GRID_STEPS
    )
    n_axis = np.linspace(
        _EQUIVALENCE_GRID_N[0], _EQUIVALENCE_GRID_N[1], _EQUIVALENCE_GRID_STEPS
    )
    grid_e, grid_n = np.meshgrid(e_axis, n_axis)
    return grid_e.ravel(), grid_n.ravel()


def _similarity_gap(reference: np.ndarray, other: np.ndarray) -> float:
    """A két koordinátakészlet közötti legjobb hasonlósági illesztés max. hibája."""
    try:
        params = fit_similarity(
            reference[:, 0],
            reference[:, 1],
            other[:, 0],
            other[:, 1],
            allow_mirroring=True,
        )
    except FitError:
        return float("inf")
    fitted_x, fitted_y = apply_params(params, reference[:, 0], reference[:, 1])
    return float(
        np.max(np.hypot(fitted_x - other[:, 0], fitted_y - other[:, 1]))
    )


# ---------------------------------------------------------------------------
# Visszajelzés
# ---------------------------------------------------------------------------

class AnalysisFeedback:
    """Visszajelző felület (null-objektum alapértelmezésekkel).

    A Processing ``QgsProcessingFeedback`` és a ``QgsTask`` illesztője
    egyaránt ezt az API-t valósítja meg.  Az alapértelmezett viselkedés a
    csendes elnyelés: így az elemzési mag visszajelzés nélkül, például
    egységtesztekben is futtatható.
    """

    def set_progress(self, percent: float) -> None:
        """Folyamatjelző beállítása 0..100 között (alapértelmezetten nincs teendő)."""
        return None

    def push_info(self, message: str) -> None:
        """Tájékoztató üzenet (alapértelmezetten nincs teendő)."""
        return None

    def push_warning(self, message: str) -> None:
        """Figyelmeztetés; alapértelmezetten az információs csatornára kerül."""
        self.push_info(message)

    def is_canceled(self) -> bool:
        """Megszakítás kérése; az alapértelmezett visszajelző sosem szakít meg."""
        return False


class _NullFeedback(AnalysisFeedback):
    """Az alapértelmezett, mindent elnyelő visszajelző."""

    __slots__ = ()


class AnalysisCanceled(RuntimeError):
    """A felhasználó megszakította az elemzést."""


# ---------------------------------------------------------------------------
# Gyorsítótár egy jelölthöz
# ---------------------------------------------------------------------------

@dataclass
class CandidateCache:
    """Egy jelölt előre kiszámított adatai (a bootstrap ezt használja újra)."""

    candidate: CrsCandidate
    transform: Optional[CandidateTransform] = None
    target_x: Optional[np.ndarray] = None
    target_y: Optional[np.ndarray] = None
    invalid: Optional[np.ndarray] = None
    report: Optional[CrsValidationReport] = None
    frozen_weights: Dict[str, np.ndarray] = field(default_factory=dict)
    usable: bool = False
    failure: str = ""


# ---------------------------------------------------------------------------
# Elemző
# ---------------------------------------------------------------------------

class Analyzer:
    """A teljes jelöltelemzés végrehajtója."""

    def __init__(
        self,
        rasters: Sequence[RasterInput],
        gcps: Sequence[GcpPair],
        candidates: Sequence[CrsCandidate],
        settings: Optional[AnalysisSettings] = None,
        transform_context: Optional[Any] = None,
        feedback: Optional[AnalysisFeedback] = None,
        project_name: str = "",
        environment: Optional[Dict[str, str]] = None,
        map_context: Optional[MapContext] = None,
    ) -> None:
        self.rasters = list(rasters)
        self.settings = settings or AnalysisSettings()
        self.candidates = [c for c in candidates]
        self.transform_context = transform_context
        self.feedback = feedback or _NullFeedback()
        self.project_name = project_name
        self.environment = dict(environment or {})
        self.map_context = map_context or MapContext()

        self.all_gcps = list(gcps)
        self.active = [g for g in self.all_gcps if g.enabled]
        self._log: List[str] = []

        self._prepare_arrays()
        self.spatial_context: SpatialContext = build_spatial_context(self.all_gcps)
        if self.map_context.is_budapest is None:
            self.map_context.is_budapest = self.spatial_context.in_budapest
        self.relevances: Dict[str, CandidateRelevance] = evaluate_catalog(
            self.candidates,
            self.spatial_context,
            self.map_context,
            geographic_prefilter=self.settings.geographic_prefilter,
            enable_cadastral=self.settings.enable_cadastral_systems,
            enable_topographic=self.settings.enable_topographic_systems,
            enable_modern_utm=self.settings.enable_modern_utm,
            enable_local_null=self.settings.enable_local_null_models,
        )

    # -- előkészítés ------------------------------------------------------
    def _prepare_arrays(self) -> None:
        self.pixel = np.array([g.pixel for g in self.active], dtype=float)
        self.line = np.array([g.line for g in self.active], dtype=float)
        self.eov_e = np.array([g.eov_easting for g in self.active], dtype=float)
        self.eov_n = np.array([g.eov_northing for g in self.active], dtype=float)
        self.raster_of_point = [g.raster_id for g in self.active]
        self.gcp_ids = [g.gcp_id for g in self.active]
        self.is_check = np.array([not g.is_control for g in self.active], dtype=bool)
        if self.settings.use_user_weights:
            self.user_weight = np.array(
                [g.user_weight for g in self.active], dtype=float
            )
        else:
            self.user_weight = np.ones(len(self.active), dtype=float)
        self.raster_weight = self._compute_raster_weights()
        self.combined_weight = self.user_weight * self.raster_weight
        self.raster_ids = sorted({g.raster_id for g in self.active})
        self.index_by_raster: Dict[str, np.ndarray] = {
            rid: np.array(
                [i for i, r in enumerate(self.raster_of_point) if r == rid], dtype=int
            )
            for rid in self.raster_ids
        }

    def _compute_raster_weights(self) -> np.ndarray:
        n = len(self.active)
        weights = np.ones(n, dtype=float)
        if n == 0:
            return weights
        mode = self.settings.raster_weighting
        counts: Dict[str, int] = {}
        for rid in self.raster_of_point:
            counts[rid] = counts.get(rid, 0) + 1
        if mode is RasterWeighting.BY_POINT_COUNT:
            return weights
        if mode is RasterWeighting.EQUAL_PER_RASTER:
            for i, rid in enumerate(self.raster_of_point):
                weights[i] = 1.0 / float(counts[rid])
            return weights * (float(n) / float(np.sum(weights)))
        # BY_AREA – a raszterenkénti pontfelhő EOV-beli konvex burkának területe
        areas: Dict[str, float] = {}
        for rid in counts:
            idx = [i for i, r in enumerate(self.raster_of_point) if r == rid]
            pts = np.column_stack([self.eov_e[idx], self.eov_n[idx]])
            areas[rid] = max(polygon_area(convex_hull(pts.tolist())), 1.0)
        total_area = sum(areas.values()) or 1.0
        for i, rid in enumerate(self.raster_of_point):
            share = areas[rid] / total_area
            weights[i] = share / float(counts[rid])
        return weights * (float(n) / float(np.sum(weights)))

    # -- napló ------------------------------------------------------------
    def _log_line(self, message: str) -> None:
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        self._log.append("[{0}] {1}".format(stamp, message))
        self.feedback.push_info(message)

    def _check_canceled(self) -> None:
        if self.feedback.is_canceled():
            raise AnalysisCanceled("Az elemzést a felhasználó megszakította.")

    # -- fő futtatás ------------------------------------------------------
    def run(self) -> AnalysisResult:
        result = AnalysisResult(
            project_name=self.project_name,
            created_at=datetime.datetime.now().isoformat(timespec="seconds"),
            settings=self.settings,
            map_context=self.map_context,
            spatial_context=self.spatial_context.to_dict(),
            rasters=list(self.rasters),
            gcps=list(self.all_gcps),
            environment=dict(self.environment),
        )
        for note in self.spatial_context.notes:
            result.warnings.append(note)
        coverage = assess_coverage(self.all_gcps, self.rasters)
        result.coverage = coverage
        for w in coverage.warnings:
            result.warnings.append(w)

        if len(self.active) < 4:
            result.confidence = Confidence.FAILED
            result.warnings.append(
                "Az elemzéshez legalább 4 aktív illesztőpont szükséges."
            )
            result.log_lines = list(self._log)
            return result

        self._log_line(
            "Elemzés indul: {0} aktív pont, {1} raszter, {2} jelölt.".format(
                len(self.active), len(self.raster_ids), len(self.candidates)
            )
        )

        folds = build_folds(
            self.eov_e, self.eov_n, self.raster_of_point,
            strategy=self.settings.cv_strategy,
            n_folds=self.settings.cv_folds,
            loo_max_points=self.settings.cv_loo_max_points,
            seed=self.settings.random_seed,
        )
        self.folds = folds
        for w in folds.warnings:
            result.warnings.append(w)
        self._log_line(
            "Keresztvalidáció: {0}, {1} fold.".format(folds.strategy.value, folds.n_folds)
        )

        caches: Dict[str, CandidateCache] = {}
        candidate_results: List[CandidateResult] = []
        total = max(1, len(self.candidates))
        for index, candidate in enumerate(self.candidates):
            self._check_canceled()
            self.feedback.set_progress(70.0 * index / total)
            self._log_line("Jelölt kiértékelése: {0}".format(candidate.name))
            cache = self._build_cache(candidate)
            caches[candidate.candidate_id] = cache
            candidate_results.append(self._evaluate_candidate(candidate, cache, folds))

        self.caches = caches
        self._assign_equivalence_groups(candidate_results, caches)

        # --- bootstrap ---------------------------------------------------
        usable_ids = [
            c.candidate_id
            for c in candidate_results
            if np.isfinite(c.cv_rmse)
        ]
        if self.settings.bootstrap_enabled and len(usable_ids) >= 2:
            iterations = (
                self.settings.bootstrap_quick_iterations
                if self.settings.quick_mode
                else self.settings.bootstrap_iterations
            )
            self._log_line("Bootstrap indul ({0} ismétlés).".format(iterations))

            def progress(i: int, total_iter: int) -> bool:
                self.feedback.set_progress(70.0 + 25.0 * i / max(1, total_iter))
                return not self.feedback.is_canceled()

            boot = bootstrap_mod.run_bootstrap(
                n_points=len(self.active),
                strata=self.raster_of_point,
                evaluator=lambda tr, te: self._bootstrap_evaluator(
                    caches, usable_ids, tr, te
                ),
                candidate_ids=usable_ids,
                iterations=iterations,
                seed=self.settings.random_seed,
                progress=progress,
            )
            result.bootstrap = boot
            for c in candidate_results:
                c.bootstrap_win_probability = boot.win_probability.get(
                    c.candidate_id, 0.0
                )
                c.rank_stability = boot.rank_stability.get(c.candidate_id, 0.0)
            if boot.unstable:
                result.warnings.append(
                    "A bootstrap-rangsor instabil: a legjobb jelölt győzelmi "
                    "aránya alacsony vagy kevés érvényes ismétlés készült."
                )
        else:
            result.bootstrap = bootstrap_mod.BootstrapResult(
                iterations=0, seed=self.settings.random_seed, unstable=True
            )
            if self.settings.bootstrap_enabled:
                result.warnings.append(
                    "A bootstrap kimaradt: kettőnél kevesebb kiértékelhető jelölt."
                )

        ranked = rank_candidates(candidate_results, self.settings)
        result.candidates = ranked
        self._compute_local_model_improvement(ranked)

        confidence, notes = classify_confidence(
            ranked,
            self.settings,
            coverage_severe=coverage.severe,
            cv_stable=folds.stable,
            bootstrap_unstable=result.bootstrap.unstable,
        )
        result.confidence = confidence
        result.warnings.extend(notes)
        for c in ranked:
            c.confidence = confidence if c.rank == 1 else Confidence.UNCERTAIN

        for c in ranked:
            self._assign_export_mode(c, result.confidence)

        winner = result.winner
        best = result.best
        if winner is not None and winner.is_null_model:
            # A helyi/VTN modell nyert: nem állítunk országos vetületet.
            result.selected_candidate_id = winner.candidate_id
            result.warnings.append(
                "Országos vetületi rendszer nem azonosítható megbízhatóan. A "
                "térkép helyi vagy vetület nélküli rendszerben lehet, illetve a "
                "raszter deformációja elfedheti a vetületi jellemzőket. A "
                "kimenet csak közvetlen, GCP-alapú EOV-illesztéssel készíthető."
            )
        elif best is not None and confidence in (Confidence.HIGH, Confidence.MEDIUM):
            result.selected_candidate_id = best.candidate_id
        self._log_line(
            "Elemzés kész. Bizonyosság: {0}.".format(confidence.label_hu)
        )
        self.feedback.set_progress(100.0)
        result.log_lines = list(self._log)
        return result

    # -- egyenértékűségi csoportok -----------------------------------------
    def _assign_equivalence_groups(
        self,
        candidate_results: List[CandidateResult],
        caches: Dict[str, CandidateCache],
        tolerance_m: float = EQUIVALENCE_TOLERANCE_M,
    ) -> None:
        """Definíció szerint egyenértékű jelöltek azonos csoportba sorolása.

        Két jelölt akkor egyenértékű, ha a KÉT CRS-DEFINÍCIÓ egymásba vihető
        egyetlen hasonlósági (Helmert-) transzformációval ``tolerance_m``-nél
        kisebb eltéréssel, egy rögzített, a történeti Magyarországot lefedő
        rácson.  Tipikus eset: ugyanaz a vetület eltérő hamis kezdőponttal,
        eltérő dátumrealizációval vagy származtatott definícióval.  Ilyenkor a
        két jelölt nem versenytársa egymásnak: a raszterillesztés hasonlósági
        tagja a különbséget maradéktalanul elnyeli, tehát SEMMILYEN illesztő-
        pontkészlet nem tudja őket szétválasztani.

        Az összehasonlítás szándékosan **nem** a felhasználó pontjain, hanem
        rögzített rácson történik.  Így a csoportosítás a szelvény méretétől
        független: egy 3 km-es szelvényen az EOV és a sztereografikus rendszer
        maradékhibái is milliméterre egyeznek, de ez nem definíciós
        egyenértékűség, hanem a kis kiterjedés következménye – azt a helyzetet
        a „nem dönthető el egyértelműen” eredménynek kell jeleznie, nem
        csoportösszevonásnak.

        A nullmodellek soha nem kerülnek közös csoportba vetületi jelölttel.
        """
        signatures: Dict[str, np.ndarray] = {}
        grid_e, grid_n = equivalence_reference_grid()
        for cr in candidate_results:
            if cr.is_null_model or not cr.transform_available:
                continue
            cache = caches.get(cr.candidate_id)
            if cache is None or cache.transform is None:
                continue
            try:
                x, y, failed = cache.transform.eov_to_target(grid_e, grid_n)
            except Exception:  # pragma: no cover - háttér-API hibája
                continue
            if bool(np.any(failed)) or not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
                continue
            signatures[cr.candidate_id] = np.column_stack(
                [np.asarray(x, dtype=float), np.asarray(y, dtype=float)]
            )

        group_index = 0
        assigned: List[Tuple[int, str]] = []
        for cr in candidate_results:
            signature = signatures.get(cr.candidate_id)
            matched: Optional[int] = None
            if signature is not None:
                for gid, reference_id in assigned:
                    reference = signatures[reference_id]
                    if _similarity_gap(reference, signature) <= tolerance_m:
                        matched = gid
                        break
            if matched is None:
                group_index += 1
                matched = group_index
                if signature is not None:
                    assigned.append((matched, cr.candidate_id))
            cr.equivalence_group = matched

        by_group: Dict[int, List[CandidateResult]] = {}
        for cr in candidate_results:
            by_group.setdefault(cr.equivalence_group, []).append(cr)
        for group in by_group.values():
            if len(group) < 2:
                continue
            for cr in group:
                cr.equivalent_with = [
                    other.candidate_id for other in group
                    if other.candidate_id != cr.candidate_id
                ]
                cr.warnings.append(
                    "A definíciója hasonlósági transzformáció erejéig megegyezik a "
                    "következő jelölt(ek)ével: {0}. Ezeket semmilyen illesztőpont-"
                    "készlet nem választja szét, ezért a rangsorban egy csoportot "
                    "alkotnak. A választás nem statisztikai, hanem forráskritikai "
                    "kérdés.".format(", ".join(cr.equivalent_with))
                )

    # -- jelölt gyorsítótár ------------------------------------------------
    def _build_cache(self, candidate: CrsCandidate) -> CandidateCache:
        cache = CandidateCache(candidate=candidate)
        if not candidate.has_definition:
            cache.failure = (
                "A jelölthöz nem tartozik CRS-definíció, ezért nem értékelhető ki. "
                "Adja meg a hiteles definíciót a Jelöltek lapon."
            )
            return cache
        try:
            transform = build_transform(candidate, self.transform_context)
        except CrsError as exc:
            cache.failure = str(exc)
            return cache
        except Exception as exc:  # pragma: no cover - váratlan API-hiba
            cache.failure = "A transzformáció felépítése meghiúsult: {0}".format(exc)
            return cache
        cache.transform = transform
        try:
            tx, ty, invalid = transform.eov_to_target(self.eov_e, self.eov_n)
        except Exception as exc:
            cache.failure = "Az EOV -> jelölt transzformáció hibája: {0}".format(exc)
            return cache
        cache.target_x, cache.target_y, cache.invalid = tx, ty, invalid
        sample = min(len(self.active), 25)
        step = max(1, len(self.active) // sample)
        cache.report = transform.validate(
            self.eov_e[::step], self.eov_n[::step],
            area_margin_deg=self.settings.area_filter_margin_deg,
        )
        if not cache.report.usable:
            cache.failure = "; ".join(cache.report.messages) or (
                "A koordinátaművelet nem használható."
            )
            return cache
        if int(np.count_nonzero(invalid)) > len(self.active) // 2:
            cache.failure = "A pontok több mint felét nem sikerült transzformálni."
            return cache
        cache.usable = True
        return cache

    # -- egy jelölt kiértékelése ------------------------------------------
    def _models_for(self, candidate: CrsCandidate) -> Tuple[FitModel, ...]:
        models = tuple(self.settings.models)
        primary = self._primary_model_for(candidate)
        if primary not in models:
            models = models + (primary,)
        return models

    def _primary_model_for(self, candidate: CrsCandidate) -> FitModel:
        """A jelölt elsődleges illesztési modellje.

        A vetületi jelölteknél ez a beállított modell (alapértelmezetten
        Helmert).  A nullmodelleknél a katalógus ``null_model_fit`` mezője
        dönt: a VTN **similarity**, a diagnosztikai helyi modell **affin**.
        Így a vetületi jelölteket azonos szabadságfokú helyi modellhez
        hasonlítjuk.
        """
        if candidate.is_null_model:
            return candidate.null_model_primary_fit
        return self.settings.primary_model

    def _evaluate_candidate(
        self,
        candidate: CrsCandidate,
        cache: CandidateCache,
        folds: FoldPlan,
    ) -> CandidateResult:
        cr = CandidateResult(
            candidate_id=candidate.candidate_id,
            candidate_name=candidate.name,
            short_name=candidate.short_name,
            category=candidate.category,
            candidate_type=candidate.candidate_type,
            enabled_by_default=candidate.enabled_by_default,
            verified=candidate.verified,
            transformable_to_eov=candidate.can_transform_to_eov,
            is_null_model=candidate.is_null_model,
            relevance=self.relevances.get(
                candidate.candidate_id, CandidateRelevance()
            ),
        )
        for warning in candidate.warnings:
            cr.warnings.append(warning)
        if cache.report is not None:
            cr.area_ok = cache.report.area_ok
            cr.roundtrip_error_m = cache.report.roundtrip_error_m
            cr.failed_transform_count = cache.report.failed_points
            cr.warnings.extend(cache.report.messages)
        if not cache.usable:
            cr.warnings.append(cache.failure)
            cr.transform_available = False
            return cr
        if (
            self.settings.area_filter_enabled
            and not cr.area_ok
            and not self.settings.run_out_of_area_candidates
        ):
            cr.warnings.append(
                "A jelölt területileg nem megfelelő, és a beállítások szerint "
                "nem futtatjuk le."
            )
            return cr

        cr.transform_available = True
        cr.primary_model = self._primary_model_for(candidate)
        valid = ~np.asarray(cache.invalid, dtype=bool)

        for model in self._models_for(candidate):
            self._check_canceled()
            mr = self._evaluate_model(candidate, cache, model, folds, valid)
            cr.model_results[model.value] = mr
            if mr.failed:
                cr.warnings.append(
                    "{0}: {1}".format(model.label_hu, mr.failure_reason)
                )
            cr.warnings.extend(mr.warnings)

        primary = cr.model_results.get(cr.primary_model.value)
        affine = cr.model_results.get(FitModel.AFFINE.value)

        if primary is not None and not primary.failed:
            cr.cv_rmse = primary.validation.weighted_rmse
            cr.train_rmse = primary.train.rmse
            cr.median_error = primary.validation.median_error
            cr.p95_error = primary.validation.p95
            cr.max_error = primary.validation.max_error
            cr.inlier_ratio = primary.train.inlier_ratio
            residuals = primary.residuals
            trend = analyse_residuals(
                [r.observed_e for r in residuals],
                [r.observed_n for r in residuals],
                [r.residual_e for r in residuals],
                [r.residual_n for r in residuals],
                [r.raster_id for r in residuals],
            )
            cr.trend = trend
            cr.trend_score = trend.trend_score
        if affine is not None and not affine.failed:
            cr.cv_rmse_affine = affine.validation.weighted_rmse
            anis = [d.anisotropy for d in affine.decomposition_per_raster.values()]
            shears = [d.shear for d in affine.decomposition_per_raster.values()]
            if anis:
                cr.affine_anisotropy = float(np.nanmax(np.asarray(anis, dtype=float)))
            if shears:
                cr.affine_shear = float(
                    np.nanmax(np.abs(np.asarray(shears, dtype=float)))
                )
            if primary is not None and not primary.failed:
                cr.helmert_affine_gap = float(
                    primary.validation.weighted_rmse
                    - affine.validation.weighted_rmse
                )
        if self.settings.diagnose_mirroring and primary is not None:
            for rid, dec in primary.decomposition_per_raster.items():
                # A felbontás a jobbsodrású (u, w = -line) rendszerben történik,
                # ezért a szabályos, tükrözésmentes eset determinánsa pozitív.
                # Ha itt negatív determináns adódik, a raszter tükrözött.
                if dec.is_mirrored:
                    cr.warnings.append(
                        "FIGYELEM: a(z) {0} raszternél az illesztés tükrözést "
                        "igényel. Ellenőrizze, nem tükrözve szkennelt vagy "
                        "hibásan beolvasott állományról van-e szó.".format(rid)
                    )
        return cr

    def _evaluate_model(
        self,
        candidate: CrsCandidate,
        cache: CandidateCache,
        model: FitModel,
        folds: FoldPlan,
        valid: np.ndarray,
    ) -> ModelResult:
        mr = ModelResult(model=model)
        tx = np.asarray(cache.target_x, dtype=float)
        ty = np.asarray(cache.target_y, dtype=float)

        train_res_e = np.full(len(self.active), np.nan)
        train_res_n = np.full(len(self.active), np.nan)
        robust_w = np.ones(len(self.active))
        inlier = np.zeros(len(self.active), dtype=bool)

        any_fit = False
        for rid in self.raster_ids:
            idx = self.index_by_raster[rid]
            idx = idx[valid[idx]]
            if idx.size < model.min_points:
                mr.warnings.append(
                    "A(z) {0} raszterhez {1} használható pont tartozik, a {2} "
                    "modellhez legalább {3} kell.".format(
                        rid, idx.size, model.label_hu, model.min_points
                    )
                )
                continue
            try:
                fit = robust_fit(
                    model,
                    self.pixel[idx], self.line[idx], tx[idx], ty[idx],
                    user_weights=self.user_weight[idx],
                    loss=self.settings.robust_loss,
                    huber_k=self.settings.huber_k,
                    tukey_c=self.settings.tukey_c,
                    max_iterations=self.settings.irls_iterations,
                    tolerance=self.settings.irls_tolerance,
                    ransac_enabled=self.settings.ransac_enabled,
                    ransac_iterations=self.settings.ransac_iterations,
                    ransac_threshold=self.settings.ransac_threshold_m,
                    ransac_min_inlier_ratio=self.settings.ransac_min_inlier_ratio,
                    seed=self.settings.random_seed,
                    allow_mirroring=self.settings.allow_mirroring,
                )
            except FitError as exc:
                mr.warnings.append(
                    "A(z) {0} raszter illesztése meghiúsult ({1}): {2}".format(
                        rid, model.label_hu, exc
                    )
                )
                continue
            any_fit = True
            mr.params_per_raster[rid] = fit.params
            try:
                mr.decomposition_per_raster[rid] = decompose_linear(fit.params)
                mr.estimated_scale_m_per_pixel[rid] = float(
                    0.5
                    * (
                        mr.decomposition_per_raster[rid].scale_major
                        + mr.decomposition_per_raster[rid].scale_minor
                    )
                )
            except FitError:
                pass
            robust_w[idx] = fit.robust_weights
            inlier[idx] = fit.is_inlier
            for offset, i in enumerate(idx):
                if fit.exclusion_reason[offset]:
                    mr.exclusion_reason[self.gcp_ids[i]] = fit.exclusion_reason[offset]
                mr.robust_weights[self.gcp_ids[i]] = float(fit.robust_weights[offset])
                mr.is_inlier[self.gcp_ids[i]] = bool(fit.is_inlier[offset])
            cache.frozen_weights.setdefault(model.value, np.ones(len(self.active)))
            cache.frozen_weights[model.value][idx] = fit.robust_weights
            mr.warnings.extend(fit.warnings)

            pe, pn = self._predict_eov(cache, fit.params, idx)
            train_res_e[idx] = pe - self.eov_e[idx]
            train_res_n[idx] = pn - self.eov_n[idx]
            rr = np.hypot(train_res_e[idx], train_res_n[idx])
            finite = np.isfinite(rr)
            if np.any(finite):
                mr.rmse_per_raster[rid] = float(np.sqrt(np.mean(rr[finite] ** 2)))

        if not any_fit:
            mr.failed = True
            mr.failure_reason = (
                "Egyetlen raszterhez sem sikerült illesztést készíteni."
            )
            return mr

        mask = np.isfinite(train_res_e) & np.isfinite(train_res_n)
        mr.train = compute_diagnostics(
            train_res_e[mask], train_res_n[mask],
            weights=self.combined_weight[mask],
            is_inlier=inlier[mask],
        )

        # --- keresztvalidáció ---------------------------------------------
        val_e = np.full(len(self.active), np.nan)
        val_n = np.full(len(self.active), np.nan)
        fold_ids = np.full(len(self.active), -1, dtype=int)
        frozen = cache.frozen_weights.get(model.value, np.ones(len(self.active)))
        for fold in range(folds.n_folds):
            self._check_canceled()
            test_idx = folds.indices_for(fold)
            train_idx = folds.training_indices(fold)
            test_idx = test_idx[valid[test_idx]]
            train_idx = train_idx[valid[train_idx]]
            if test_idx.size == 0 or train_idx.size == 0:
                continue
            fold_ids[test_idx] = fold
            for rid in self.raster_ids:
                r_train = np.array(
                    [i for i in train_idx if self.raster_of_point[i] == rid], dtype=int
                )
                r_test = np.array(
                    [i for i in test_idx if self.raster_of_point[i] == rid], dtype=int
                )
                if r_test.size == 0:
                    continue
                if r_train.size < model.min_points:
                    mr.warnings.append(
                        "A(z) {0} raszternél a(z) {1}. foldban túl kevés tanítópont "
                        "maradt; ezek a pontok kimaradnak az ellenőrzésből.".format(
                            rid, fold + 1
                        )
                    )
                    continue
                try:
                    params = fit_linear(
                        model,
                        self.pixel[r_train], self.line[r_train],
                        tx[r_train], ty[r_train],
                        weights=self.user_weight[r_train] * np.maximum(
                            frozen[r_train], 1e-9
                        ),
                        allow_mirroring=self.settings.allow_mirroring,
                    )
                except FitError:
                    continue
                pe, pn = self._predict_eov(cache, params, r_test)
                val_e[r_test] = pe - self.eov_e[r_test]
                val_n[r_test] = pn - self.eov_n[r_test]

        # A rangsorolás alapja a **robusztus** keresztvalidációs hiba: az
        # aggregáláskor a pontsúlyt a befagyasztott robusztus súllyal
        # szorozzuk, így néhány durván hibás pontpár nem nyomja el a
        # jelöltek közötti valódi különbséget.  A nyers (súlyozatlan) RMSE
        # a jelentésben és a felületen továbbra is megjelenik.
        robust_combined = self.combined_weight * np.maximum(frozen, 1e-6)

        vmask = np.isfinite(val_e) & np.isfinite(val_n)
        if not np.any(vmask):
            mr.warnings.append(
                "A keresztvalidáció egyetlen érvényes ellenőrzési hibát sem adott; "
                "a tanító hibát használjuk helyette."
            )
            mr.validation = mr.train
        else:
            mr.validation = compute_diagnostics(
                val_e[vmask], val_n[vmask],
                weights=robust_combined[vmask],
                is_inlier=inlier[vmask],
            )
            for fold in range(folds.n_folds):
                sel = vmask & (fold_ids == fold)
                if np.any(sel):
                    lengths = np.hypot(val_e[sel], val_n[sel])
                    mr.rmse_per_fold[str(fold)] = float(
                        np.sqrt(np.mean(lengths ** 2))
                    )

        # --- residual rekordok --------------------------------------------
        for i in range(len(self.active)):
            if not (np.isfinite(train_res_e[i]) and np.isfinite(train_res_n[i])):
                continue
            observed_e = float(self.eov_e[i])
            observed_n = float(self.eov_n[i])
            res_e = float(train_res_e[i])
            res_n = float(train_res_n[i])
            mr.residuals.append(
                ResidualRecord(
                    raster_id=self.raster_of_point[i],
                    gcp_id=self.gcp_ids[i],
                    candidate_id=candidate.candidate_id,
                    model=model.value,
                    observed_e=observed_e,
                    observed_n=observed_n,
                    predicted_e=observed_e + res_e,
                    predicted_n=observed_n + res_n,
                    residual_e=res_e,
                    residual_n=res_n,
                    residual_length=float(math.hypot(res_e, res_n)),
                    weight=float(self.combined_weight[i]),
                    robust_weight=float(robust_w[i]),
                    is_inlier=bool(inlier[i]),
                    fold_id=int(fold_ids[i]),
                    note=mr.exclusion_reason.get(self.gcp_ids[i], ""),
                )
            )
        return mr

    # -- segédek ----------------------------------------------------------
    def _predict_eov(
        self, cache: CandidateCache, params: TransformParams, idx: np.ndarray
    ) -> Tuple[np.ndarray, np.ndarray]:
        px, py = apply_params(params, self.pixel[idx], self.line[idx])
        if cache.transform is None or cache.candidate.is_null_model:
            return px, py
        ex, en, invalid = cache.transform.target_to_eov(px, py)
        ex = np.where(invalid, np.nan, ex)
        en = np.where(invalid, np.nan, en)
        return ex, en

    def _bootstrap_evaluator(
        self,
        caches: Dict[str, CandidateCache],
        candidate_ids: Sequence[str],
        train_idx: np.ndarray,
        test_idx: np.ndarray,
    ) -> Dict[str, float]:
        """Egy bootstrap-ismétlés kiértékelése minden jelöltre.

        Gyorsítás: a robusztus súlyokat a teljes illesztésből "befagyasztva"
        használjuk, így ismétlésenként elég egy súlyozott legkisebb négyzetes
        illesztés raszterenként.  A raszter nem kerül újraolvasásra, és nem
        készül új QGIS-réteg.
        """
        out: Dict[str, float] = {}
        for cid in candidate_ids:
            cache = caches.get(cid)
            if cache is None or not cache.usable:
                continue
            model = self._primary_model_for(cache.candidate)
            tx = np.asarray(cache.target_x, dtype=float)
            ty = np.asarray(cache.target_y, dtype=float)
            frozen = cache.frozen_weights.get(model.value)
            if frozen is None:
                frozen = np.ones(len(self.active))
            residuals: List[float] = []
            weights: List[float] = []
            for rid in self.raster_ids:
                r_train = np.array(
                    [i for i in train_idx if self.raster_of_point[i] == rid], dtype=int
                )
                r_test = np.array(
                    [i for i in test_idx if self.raster_of_point[i] == rid], dtype=int
                )
                if r_test.size == 0 or r_train.size < model.min_points:
                    continue
                try:
                    params = fit_linear(
                        model,
                        self.pixel[r_train], self.line[r_train],
                        tx[r_train], ty[r_train],
                        weights=self.user_weight[r_train]
                        * np.maximum(frozen[r_train], 1e-9),
                        allow_mirroring=self.settings.allow_mirroring,
                    )
                except FitError:
                    continue
                pe, pn = self._predict_eov(cache, params, r_test)
                dist = np.hypot(pe - self.eov_e[r_test], pn - self.eov_n[r_test])
                good = np.isfinite(dist)
                residuals.extend(dist[good].tolist())
                weights.extend(
                    (
                        self.combined_weight[r_test]
                        * np.maximum(frozen[r_test], 1e-6)
                    )[good].tolist()
                )
            if len(residuals) >= 2:
                arr = np.asarray(residuals, dtype=float)
                wt = np.asarray(weights, dtype=float)
                out[cid] = float(np.sqrt(np.sum(wt * arr ** 2) / np.sum(wt)))
        return out

    # -- nullmodellhez viszonyítás és exportmód ----------------------------
    def _compute_local_model_improvement(
        self, candidate_results: List[CandidateResult]
    ) -> None:
        """A helyi nullmodellekhez képesti relatív javulás kiszámítása.

        A referencia az **elsődleges** (VTN, helyi similarity) nullmodell,
        mert az azonos szabadságfokú a vetületi jelöltek elsődleges
        modelljével.  A helyi affin nullmodellhez képesti javulás külön
        oszlopként, diagnosztikaként jelenik meg.
        """
        by_id = {c.candidate_id: c for c in candidate_results}
        similarity_ref = by_id.get(NULL_MODEL_ID)
        if similarity_ref is None:
            similarity_ref = next(
                (
                    c for c in candidate_results
                    if c.is_null_model and c.primary_model is FitModel.SIMILARITY
                ),
                None,
            )
        affine_ref = by_id.get(AFFINE_NULL_MODEL_ID)

        def improvement(value: float, reference: Optional[CandidateResult]) -> float:
            if reference is None:
                return float("nan")
            base = reference.cv_rmse
            if not (np.isfinite(base) and np.isfinite(value)) or base <= 0:
                return float("nan")
            return float((base - value) / base)

        for c in candidate_results:
            if similarity_ref is not None and c.candidate_id == similarity_ref.candidate_id:
                c.improvement_over_local = 0.0
            else:
                c.improvement_over_local = improvement(c.cv_rmse, similarity_ref)
            if affine_ref is not None and c.candidate_id == affine_ref.candidate_id:
                c.improvement_over_local_affine = 0.0
            else:
                c.improvement_over_local_affine = improvement(c.cv_rmse, affine_ref)

    def _assign_export_mode(
        self, candidate_result: CandidateResult, confidence: Confidence
    ) -> None:
        """A jelölthöz tartozó javasolt kimeneti stratégia meghatározása."""
        candidate = next(
            (c for c in self.candidates
             if c.candidate_id == candidate_result.candidate_id),
            None,
        )
        if candidate is None:
            candidate_result.recommended_export_mode = ExportMode.BLOCKED
            candidate_result.auto_export_allowed = False
            return

        if candidate.is_null_model:
            candidate_result.recommended_export_mode = ExportMode.LOCAL_GCP_TO_EOV
            candidate_result.auto_export_allowed = False
            return
        if not candidate_result.transform_available:
            candidate_result.recommended_export_mode = ExportMode.BLOCKED
            candidate_result.auto_export_allowed = False
            return
        if candidate.candidate_id == "eov" or _is_eov_definition(candidate):
            candidate_result.recommended_export_mode = ExportMode.DIRECT_EOV
        else:
            candidate_result.recommended_export_mode = ExportMode.HISTORICAL_TWO_STEP
        candidate_result.auto_export_allowed = bool(
            candidate.verified
            and candidate_result.rank == 1
            and confidence is Confidence.HIGH
        )

    # -- utólagos illesztés az exporthoz -----------------------------------
    def final_fit(
        self, candidate_id: str, model: Optional[FitModel] = None
    ) -> Dict[str, TransformParams]:
        """A kiválasztott jelölthöz tartozó végleges, raszterenkénti paraméterek."""
        cache = getattr(self, "caches", {}).get(candidate_id)
        if cache is None or not cache.usable:
            raise CrsError(
                "A(z) {0} jelölthöz nincs használható elemzési eredmény.".format(
                    candidate_id
                )
            )
        model = model or self._primary_model_for(cache.candidate)
        params: Dict[str, TransformParams] = {}
        valid = ~np.asarray(cache.invalid, dtype=bool)
        tx = np.asarray(cache.target_x, dtype=float)
        ty = np.asarray(cache.target_y, dtype=float)
        for rid in self.raster_ids:
            idx = self.index_by_raster[rid]
            idx = idx[valid[idx]]
            if idx.size < model.min_points:
                continue
            fit = robust_fit(
                model, self.pixel[idx], self.line[idx], tx[idx], ty[idx],
                user_weights=self.user_weight[idx],
                loss=self.settings.robust_loss,
                huber_k=self.settings.huber_k,
                tukey_c=self.settings.tukey_c,
                max_iterations=self.settings.irls_iterations,
                tolerance=self.settings.irls_tolerance,
                ransac_enabled=self.settings.ransac_enabled,
                ransac_iterations=self.settings.ransac_iterations,
                ransac_threshold=self.settings.ransac_threshold_m,
                ransac_min_inlier_ratio=self.settings.ransac_min_inlier_ratio,
                seed=self.settings.random_seed,
                allow_mirroring=self.settings.allow_mirroring,
            )
            params[rid] = fit.params
        return params

    def candidate_transform(self, candidate_id: str) -> Optional[CandidateTransform]:
        cache = getattr(self, "caches", {}).get(candidate_id)
        return cache.transform if cache else None


def _is_eov_definition(candidate: CrsCandidate) -> bool:
    """Igaz, ha a jelölt maga az EOV (EPSG:23700).

    Ilyenkor felesleges lenne EOV → EOV újravetítést végezni: a plugin
    közvetlenül EOV-ban georeferál.
    """
    if candidate.candidate_id == "eov":
        return True
    if "23700" in str(candidate.definition or ""):
        return True
    return any("23700" in str(a) for a in candidate.aliases)


def choose_export_model(
    candidate_result: CandidateResult,
    affine_advantage_threshold: float = 0.25,
    relative_threshold: float = 0.15,
) -> Tuple[FitModel, str]:
    """A végleges georeferáláshoz használt modell kiválasztása.

    Alapértelmezés a Helmert; affinra váltunk, ha az affin ellenőrzési RMSE
    abszolút értékben legalább ``affine_advantage_threshold`` méterrel **és**
    relatívan legalább ``relative_threshold`` arányban jobb.  Ez az irányfüggő
    szkennelési vagy papírtorzulás esete.  A helyi affin nullmodell mindig
    affin, mert az elemzés is azt értékelte.
    """
    if (
        candidate_result.is_null_model
        and candidate_result.primary_model is FitModel.AFFINE
    ):
        return FitModel.AFFINE, "A helyi affin nullmodell illesztése affin."
    helmert = candidate_result.cv_rmse
    affine = candidate_result.cv_rmse_affine
    if not np.isfinite(affine):
        return FitModel.SIMILARITY, "Nincs érvényes affin eredmény; Helmert-modell."
    if not np.isfinite(helmert):
        return FitModel.AFFINE, "Nincs érvényes Helmert-eredmény; affin modell."
    gap = helmert - affine
    rel = gap / helmert if helmert > 0 else 0.0
    if gap >= affine_advantage_threshold and rel >= relative_threshold:
        return (
            FitModel.AFFINE,
            "Az affin modell ellenőrzési RMSE-je {0:.2f} m-rel ({1:.0%}) jobb, ami "
            "irányfüggő szkennelési vagy papírtorzulásra utal.".format(gap, rel),
        )
    return (
        FitModel.SIMILARITY,
        "A Helmert-modell hibája nem lényegesen rosszabb az affinnál "
        "(különbség: {0:.2f} m), ezért a kevesebb szabadságfokú, vetülethű "
        "modellt használjuk.".format(gap),
    )
