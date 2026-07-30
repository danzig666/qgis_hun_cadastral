"""A maradékhibák térbeli szerkezetének vizsgálata.

A hibás vetület jellemzően nem véletlenszerű, hanem térben **rendezett**
hibamezőt hoz létre.  Ez a modul kizárólag diagnosztikát számol; a
másodfokú residual-felületet soha nem használjuk a pontok automatikus
javítására.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

import numpy as np

from .models import SpatialTrendDiagnostics

__all__ = ["analyse_residuals", "safe_correlation", "quadratic_surface_r2"]


def safe_correlation(a: Sequence[float], b: Sequence[float]) -> float:
    """Pearson-korreláció, amely degenerált bemenetnél NaN-t ad."""
    x = np.asarray(a, dtype=float).ravel()
    y = np.asarray(b, dtype=float).ravel()
    mask = np.isfinite(x) & np.isfinite(y)
    x, y = x[mask], y[mask]
    if x.size < 3:
        return float("nan")
    sx, sy = float(np.std(x)), float(np.std(y))
    if sx <= 1e-12 or sy <= 1e-12:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def _r2(observed: np.ndarray, predicted: np.ndarray) -> float:
    ss_res = float(np.sum((observed - predicted) ** 2))
    ss_tot = float(np.sum((observed - np.mean(observed)) ** 2))
    if ss_tot <= 1e-18:
        return 0.0
    return max(0.0, min(1.0, 1.0 - ss_res / ss_tot))


def _fit_surface(design: np.ndarray, values: np.ndarray) -> Optional[np.ndarray]:
    if design.shape[0] <= design.shape[1]:
        return None
    try:
        coef, _res, rank, _sv = np.linalg.lstsq(design, values, rcond=None)
    except np.linalg.LinAlgError:  # pragma: no cover
        return None
    if rank < design.shape[1]:
        return None
    return coef


def quadratic_surface_r2(
    eastings: Sequence[float],
    northings: Sequence[float],
    residual_e: Sequence[float],
    residual_n: Sequence[float],
) -> float:
    """A residual-mező másodfokú felülettel magyarázott varianciájának aránya.

    A két koordinátairány magyarázott varianciájának a residual-varianciával
    súlyozott átlaga.
    """
    e = np.asarray(eastings, dtype=float).ravel()
    n = np.asarray(northings, dtype=float).ravel()
    re = np.asarray(residual_e, dtype=float).ravel()
    rn = np.asarray(residual_n, dtype=float).ravel()
    if e.size < 8:
        return float("nan")
    es = float(np.ptp(e)) or 1.0
    ns = float(np.ptp(n)) or 1.0
    en = (e - e.mean()) / es
    nn = (n - n.mean()) / ns
    design = np.column_stack(
        [np.ones_like(en), en, nn, en * en, en * nn, nn * nn]
    )
    total = []
    weights = []
    for values in (re, rn):
        coef = _fit_surface(design, values)
        if coef is None:
            continue
        total.append(_r2(values, design @ coef))
        weights.append(float(np.var(values)))
    if not total:
        return float("nan")
    weights_arr = np.asarray(weights)
    if float(weights_arr.sum()) <= 1e-18:
        return float(np.mean(total))
    return float(np.average(total, weights=weights_arr))


def _linear_trend_r2(
    e: np.ndarray, n: np.ndarray, re: np.ndarray, rn: np.ndarray
) -> float:
    if e.size < 5:
        return float("nan")
    es = float(np.ptp(e)) or 1.0
    ns = float(np.ptp(n)) or 1.0
    design = np.column_stack(
        [np.ones_like(e), (e - e.mean()) / es, (n - n.mean()) / ns]
    )
    total = []
    for values in (re, rn):
        coef = _fit_surface(design, values)
        if coef is None:
            continue
        total.append(_r2(values, design @ coef))
    return float(np.mean(total)) if total else float("nan")


def _coherent_patch_ratio(
    e: np.ndarray, n: np.ndarray, re: np.ndarray, rn: np.ndarray
) -> float:
    """A legnagyobb, azonos irányú hibavektorokat tartalmazó csoport aránya.

    A hibavektorok irányát 8 szektorba soroljuk, és megadjuk a leggyakoribb
    szektorba eső pontok arányát.  Véletlen hibáknál ez ~1/8 körül van,
    rendszeres eltolásnál 1-hez közelít.
    """
    lengths = np.hypot(re, rn)
    mask = lengths > 1e-9
    if np.count_nonzero(mask) < 4:
        return float("nan")
    angles = np.arctan2(rn[mask], re[mask])
    sector = np.floor((angles + math.pi) / (2 * math.pi) * 8).astype(int) % 8
    counts = np.bincount(sector, minlength=8)
    return float(counts.max()) / float(np.count_nonzero(mask))


def analyse_residuals(
    eastings: Sequence[float],
    northings: Sequence[float],
    residual_e: Sequence[float],
    residual_n: Sequence[float],
    raster_ids: Optional[Sequence[str]] = None,
) -> SpatialTrendDiagnostics:
    """A residual-mező teljes térbeli diagnosztikája."""
    e = np.asarray(eastings, dtype=float).ravel()
    n = np.asarray(northings, dtype=float).ravel()
    re = np.asarray(residual_e, dtype=float).ravel()
    rn = np.asarray(residual_n, dtype=float).ravel()
    lengths = np.hypot(re, rn)

    diag = SpatialTrendDiagnostics()
    diag.corr_re_east = safe_correlation(re, e)
    diag.corr_re_north = safe_correlation(re, n)
    diag.corr_rn_east = safe_correlation(rn, e)
    diag.corr_rn_north = safe_correlation(rn, n)

    if e.size:
        cx, cy = float(e.mean()), float(n.mean())
        dist = np.hypot(e - cx, n - cy)
        diag.corr_len_dist_centroid = safe_correlation(lengths, dist)

    diag.linear_trend_r2 = _linear_trend_r2(e, n, re, rn)
    diag.quadratic_surface_r2 = quadratic_surface_r2(e, n, re, rn)
    diag.largest_coherent_patch_ratio = _coherent_patch_ratio(e, n, re, rn)

    if raster_ids is not None:
        per_raster: Dict[str, float] = {}
        ids = list(raster_ids)
        for rid in sorted(set(ids)):
            idx = [i for i, v in enumerate(ids) if v == rid]
            if len(idx) < 3:
                continue
            mean_e = float(np.mean(re[idx]))
            mean_n = float(np.mean(rn[idx]))
            if math.hypot(mean_e, mean_n) < 1e-9:
                continue
            per_raster[rid] = math.degrees(math.atan2(mean_n, mean_e)) % 360.0
        diag.per_raster_trend_direction_deg = per_raster

    # Összevont trendpontszám: 0 = nincs szerkezet, 1 = teljesen rendezett.
    components: List[float] = []
    for value in (
        diag.corr_re_east, diag.corr_re_north,
        diag.corr_rn_east, diag.corr_rn_north,
        diag.corr_len_dist_centroid,
    ):
        if value is not None and np.isfinite(value):
            components.append(abs(float(value)))
    if np.isfinite(diag.linear_trend_r2):
        components.append(float(diag.linear_trend_r2))
    if np.isfinite(diag.largest_coherent_patch_ratio):
        components.append(
            max(0.0, (float(diag.largest_coherent_patch_ratio) - 0.125) / 0.875)
        )
    diag.trend_score = float(np.mean(components)) if components else float("nan")
    return diag
