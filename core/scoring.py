"""Hibamutatók, jelöltrangsor, összetett pontszám és bizonyossági kategóriák.

A teljes rangsorolási logika itt, egy helyen, dokumentáltan található.
Nincs semmilyen rejtett „mesterséges intelligencia pontszám”.

Rangsorolás
-----------
1.  **Elsődleges változó**: a robusztus, térbeli keresztvalidációs EOV-RMSE
    (``cv_rmse``), a Helmert-modellre számítva.
2.  Ha két jelölt ``cv_rmse``-je egymás ``TIE_RELATIVE`` (alapértelmezetten
    2%) környezetében van **és** az abszolút különbség kisebb, mint
    ``TIE_ABSOLUTE_M`` (alapértelmezetten 0,25 m), akkor döntetlennek
    tekintjük őket, és a másodlagos szempontok sorrendjében döntünk:
    területi megfelelőség → P95 → residual-trend → affin anizotrópia →
    nyírás → inlier-arány → bootstrap-stabilitás → ellenőrzött definíció.

    A területi megfelelőség azért került a döntetlen-szempontok élére, mert
    statisztikailag megkülönböztethetetlen eredményeknél értelmetlen egy
    területileg kizárt rendszert előre sorolni.  Ez **nem** írja felül a
    tényleges pontillesztési eredményt: ha egy területen kívüli jelölt
    érdemben (a fenti küszöbökön túl) jobb hibát ad, továbbra is ő vezet.

Az összetett pontszám (``composite_score``) csak tájékoztató; a rangsort a
fenti szabály adja.  A nyers hibamutatókat a felület mindig megjeleníti.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .models import (
    AFFINE_NULL_MODEL_ID,
    AnalysisSettings,
    CandidateResult,
    Confidence,
    FitDiagnostics,
    FitModel,
    NULL_MODEL_ID,
)

__all__ = [
    "compute_diagnostics",
    "rank_candidates",
    "composite_score",
    "classify_confidence",
    "TIE_RELATIVE",
    "TIE_ABSOLUTE_M",
]

TIE_RELATIVE = 0.02
TIE_ABSOLUTE_M = 0.25


# ---------------------------------------------------------------------------
# Hibamutatók
# ---------------------------------------------------------------------------

def compute_diagnostics(
    residual_e: Sequence[float],
    residual_n: Sequence[float],
    weights: Optional[Sequence[float]] = None,
    is_inlier: Optional[Sequence[bool]] = None,
) -> FitDiagnostics:
    """A 10. pont szerinti hibamutatók EOV-méterben."""
    re = np.asarray(residual_e, dtype=float).ravel()
    rn = np.asarray(residual_n, dtype=float).ravel()
    diag = FitDiagnostics()
    if re.size == 0:
        return diag
    lengths = np.hypot(re, rn)
    finite = np.isfinite(lengths)
    if not np.any(finite):
        return diag
    re, rn, lengths = re[finite], rn[finite], lengths[finite]
    w = (
        np.ones_like(lengths)
        if weights is None
        else np.asarray(weights, dtype=float).ravel()[finite]
    )
    w = np.where(np.isfinite(w) & (w > 0), w, 1e-9)

    diag.n_points = int(lengths.size)
    diag.rmse = float(np.sqrt(np.mean(lengths ** 2)))
    diag.weighted_rmse = float(np.sqrt(np.sum(w * lengths ** 2) / np.sum(w)))
    diag.median_error = float(np.median(lengths))
    diag.mad = float(1.4826 * np.median(np.abs(lengths - diag.median_error)))
    diag.p68 = float(np.percentile(lengths, 68.0))
    diag.p90 = float(np.percentile(lengths, 90.0))
    diag.p95 = float(np.percentile(lengths, 95.0))
    diag.max_error = float(lengths.max())
    diag.bias_east = float(np.mean(re))
    diag.bias_north = float(np.mean(rn))
    diag.mean_vector_length = float(math.hypot(diag.bias_east, diag.bias_north))
    if is_inlier is not None:
        inl = np.asarray(is_inlier, dtype=bool).ravel()[finite]
        diag.inlier_ratio = float(np.count_nonzero(inl)) / float(inl.size)
        diag.outlier_count = int(inl.size - np.count_nonzero(inl))
    else:
        diag.inlier_ratio = 1.0
        diag.outlier_count = 0
    return diag


# ---------------------------------------------------------------------------
# Összetett pontszám
# ---------------------------------------------------------------------------

def _normalise(values: Sequence[float], invert: bool = False) -> np.ndarray:
    """0..1 skálázás; a nem véges értékek a legrosszabb helyre kerülnek."""
    arr = np.asarray(values, dtype=float).astype(float)
    finite = np.isfinite(arr)
    if not np.any(finite):
        return np.ones_like(arr)
    lo = float(np.min(arr[finite]))
    hi = float(np.max(arr[finite]))
    out = np.ones_like(arr)
    if hi - lo <= 1e-12:
        out[finite] = 0.0
    else:
        out[finite] = (arr[finite] - lo) / (hi - lo)
    if invert:
        out = 1.0 - out
        out[~finite] = 1.0
    return out


def composite_score(
    candidates: Sequence[CandidateResult],
    weights: Optional[Dict[str, float]] = None,
) -> Dict[str, float]:
    """Dokumentált, súlyozott összetett pontszám (kisebb = jobb).

    A képlet::

        score = w_cv   * norm(cv_rmse)
              + w_p95  * norm(p95_error)
              + w_trend* norm(trend_score)
              + w_aniso* norm(|anisotropy - 1|)
              + w_inl  * (1 - inlier_ratio)

    ahol ``norm`` a jelöltek közötti 0..1 min-max skálázás.  A súlyok a
    Beállítások lapon módosíthatók.
    """
    if not candidates:
        return {}
    w = {
        "cv_rmse": 0.50,
        "p95": 0.15,
        "trend": 0.15,
        "anisotropy": 0.10,
        "inlier": 0.10,
    }
    if weights:
        w.update({k: float(v) for k, v in weights.items() if k in w})
    total = sum(w.values()) or 1.0

    cv = _normalise([c.cv_rmse for c in candidates])
    p95 = _normalise([c.p95_error for c in candidates])
    trend = _normalise([c.trend_score for c in candidates])
    aniso = _normalise(
        [
            abs(c.affine_anisotropy - 1.0) if np.isfinite(c.affine_anisotropy) else float("nan")
            for c in candidates
        ]
    )
    inlier = np.array(
        [1.0 - (c.inlier_ratio if np.isfinite(c.inlier_ratio) else 0.0) for c in candidates]
    )

    scores: Dict[str, float] = {}
    for i, c in enumerate(candidates):
        value = (
            w["cv_rmse"] * float(cv[i])
            + w["p95"] * float(p95[i])
            + w["trend"] * float(trend[i])
            + w["anisotropy"] * float(aniso[i])
            + w["inlier"] * float(inlier[i])
        ) / total
        scores[c.candidate_id] = float(value)
    return scores


# ---------------------------------------------------------------------------
# Rangsor
# ---------------------------------------------------------------------------

def _secondary_key(c: CandidateResult) -> Tuple[float, ...]:
    def safe(value: float, default: float) -> float:
        return float(value) if value is not None and np.isfinite(value) else default

    return (
        0.0 if c.area_ok else 1.0,
        safe(c.p95_error, 1e18),
        safe(c.trend_score, 1.0),
        abs(safe(c.affine_anisotropy, 10.0) - 1.0),
        abs(safe(c.affine_shear, 10.0)),
        -safe(c.inlier_ratio, 0.0),
        -safe(c.rank_stability, 0.0),
        0.0 if c.verified else 1.0,
        safe(c.cv_rmse, 1e18),
    )


def rank_candidates(
    candidates: List[CandidateResult],
    settings: Optional[AnalysisSettings] = None,
) -> List[CandidateResult]:
    """A jelöltek rangsorolása; a ``rank`` mezőt 1-től kezdve beállítja."""
    if not candidates:
        return []
    settings = settings or AnalysisSettings()
    scores = composite_score(candidates, settings.composite_weights)
    for c in candidates:
        c.composite_score = scores.get(c.candidate_id, float("inf"))

    ordered = sorted(
        candidates,
        key=lambda c: (
            float(c.cv_rmse) if np.isfinite(c.cv_rmse) else float("inf"),
            _secondary_key(c),
        ),
    )

    # Döntetlen-csoportok újrarendezése a másodlagos szempontok szerint
    result: List[CandidateResult] = []
    i = 0
    while i < len(ordered):
        group = [ordered[i]]
        base = ordered[i].cv_rmse
        j = i + 1
        while j < len(ordered):
            other = ordered[j].cv_rmse
            if not (np.isfinite(base) and np.isfinite(other)):
                break
            if (
                abs(other - base) <= TIE_ABSOLUTE_M
                or (base > 0 and abs(other - base) / base <= TIE_RELATIVE)
            ):
                group.append(ordered[j])
                j += 1
            else:
                break
        group.sort(key=_secondary_key)
        result.extend(group)
        i = j

    for index, c in enumerate(result, start=1):
        c.rank = index
    return result


# ---------------------------------------------------------------------------
# Bizonyosság
# ---------------------------------------------------------------------------

def classify_confidence(
    ranked: Sequence[CandidateResult],
    settings: AnalysisSettings,
    coverage_severe: bool,
    cv_stable: bool,
    bootstrap_unstable: bool,
) -> Tuple[Confidence, List[str]]:
    """A 14. pont szerinti bizonyossági kategória meghatározása."""
    notes: List[str] = []
    real = [c for c in ranked if not c.is_null_model]
    if not real:
        return Confidence.FAILED, ["Nincs kiértékelhető jelölt."]

    best = real[0]
    if not np.isfinite(best.cv_rmse):
        return Confidence.FAILED, ["A legjobb jelölt sem adott érvényes eredményt."]

    # Az összehasonlítási alap az ELSŐDLEGES (VTN, helyi similarity)
    # nullmodell: azonos szabadságfokú a vetületi jelöltek elsődleges
    # modelljével.  A helyi affin nullmodell csak diagnosztika, mert nagyobb
    # szabadságfoka elfedheti a valódi vetületi eltéréseket.
    null_model = next(
        (c for c in ranked if c.candidate_id == NULL_MODEL_ID), None
    )
    if null_model is None:
        null_model = next(
            (
                c for c in ranked
                if c.is_null_model and c.primary_model is FitModel.SIMILARITY
            ),
            None,
        )

    # Matematikailag egyenértékű jelöltek (például ugyanaz a vetület eltérő
    # hamis kezdőponttal) ugyanabba az egyenértékűségi csoportba kerülnek.
    # Ezek nem "versenytársai" egymásnak: a bootstrap-győzelmi arányt
    # összegezzük, és a második helyezettet az első csoporton kívülről
    # választjuk.  Enélkül két azonos jelölt kölcsönösen elrontaná egymás
    # bizonyosságát.
    group = [c for c in real if c.equivalence_group == best.equivalence_group]
    second = next(
        (c for c in real if c.equivalence_group != best.equivalence_group), None
    )
    if best.equivalent_with:
        notes.append(
            "A következő jelöltek definíció szerint egyenértékűek, ezért "
            "egyetlen megoldásként kezeljük őket: "
            + ", ".join(c.candidate_name for c in group)
            + ". A közülük való választás nem statisztikai, hanem "
            "forráskritikai kérdés."
        )

    if second is not None and np.isfinite(second.cv_rmse) and second.cv_rmse > 0:
        gain = (second.cv_rmse - best.cv_rmse) / second.cv_rmse
        gap = second.cv_rmse - best.cv_rmse
    else:
        gain = 1.0
        gap = float("inf")

    win = float(sum(c.bootstrap_win_probability or 0.0 for c in group))

    if null_model is not None and np.isfinite(null_model.cv_rmse):
        if null_model.cv_rmse <= best.cv_rmse * 1.02:
            notes.append(
                "Országos vetületi rendszer nem azonosítható megbízhatóan. "
                "A térkép helyi vagy vetület nélküli rendszerben lehet, illetve "
                "a raszter deformációja elfedheti a vetületi jellemzőket. "
                "(A helyi nullmodell keresztvalidációs hibája nem rosszabb "
                "érdemben a legjobb vetületi jelölténél.)"
            )
            return Confidence.UNCERTAIN, notes

    if bootstrap_unstable:
        notes.append("A bootstrap-rangsor instabil.")
    if coverage_severe:
        notes.append("Súlyos ponteloszlási vagy pontszám-figyelmeztetés áll fenn.")
    if not cv_stable:
        notes.append("A térbeli keresztvalidáció nem stabil.")

    transform_ok = best.transform_available

    high = (
        win >= settings.high_conf_win_prob
        and gain >= settings.high_conf_relative_gain
        and gap >= settings.high_conf_min_gap_m
        and not coverage_severe
        and not bootstrap_unstable
        and cv_stable
        and best.verified
        and transform_ok
        # Ha a győztes csoportban több, definíció szerint egyenértékű jelölt
        # van, a VETÜLETCSALÁD azonosított, de a konkrét bejegyzés kiválasztása
        # forráskritikai és nem statisztikai döntés.  Ilyenkor nem adunk nagy
        # bizonyosságot, mert az azt sugallná, hogy a rangsor éllovasa
        # bizonyítottan a helyes változat.
        and not best.equivalent_with
    )
    if high:
        return Confidence.HIGH, notes
    if best.equivalent_with:
        notes.append(
            "A bizonyosság azért nem „nagy”, mert a győztes csoport több, "
            "definíció szerint egyenértékű jelöltet tartalmaz; a közülük való "
            "választáshoz forrásadat kell."
        )

    medium = (
        win >= settings.medium_conf_win_prob
        and gain >= settings.medium_conf_relative_gain
        and transform_ok
    )
    if medium:
        if not best.verified:
            notes.append(
                "A legjobb jelölt CRS-definíciója nem ellenőrzött, ezért nagy "
                "bizonyosság nem adható."
            )
        return Confidence.MEDIUM, notes

    if second is not None and np.isfinite(second.cv_rmse):
        notes.append(
            "A két legjobb eredmény statisztikailag nem különíthető el "
            "(különbség: {0:.2f} m, relatív előny: {1:.1%}).".format(gap, gain)
        )
    return Confidence.UNCERTAIN, notes


def confidence_allows_export(
    confidence: Confidence, manual_override: bool
) -> bool:
    """Bizonyossági szabály az exporthoz.

    Magas bizonyosságnál automatikusan engedélyezett, közepesnél
    megerősítést kérünk (a hívó felelőssége), bizonytalannál csak kézi
    felülbírálással.
    """
    if confidence is Confidence.HIGH:
        return True
    if confidence is Confidence.MEDIUM:
        return True
    return manual_override
