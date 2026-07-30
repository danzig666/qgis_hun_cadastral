"""Robusztus becslés: reprodukálható RANSAC + IRLS (Huber / Tukey).

A modul nem törli a kiugró pontokat, csak megjelöli őket, és megadja a
kizárás indokát, valamint a kizárás előtti és utáni hibát.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .fitting import FitError, apply_params, fit_linear
from .models import FitModel, RobustLoss, TransformParams

__all__ = ["RobustFit", "robust_fit", "huber_weights", "tukey_weights", "robust_scale"]


@dataclass
class RobustFit:
    """Egy robusztus illesztés teljes eredménye."""

    params: TransformParams
    robust_weights: np.ndarray
    is_inlier: np.ndarray
    residual_length: np.ndarray
    residual_x: np.ndarray
    residual_y: np.ndarray
    scale_estimate: float = float("nan")
    iterations_used: int = 0
    ransac_inlier_count: int = 0
    rmse_before_robust: float = float("nan")
    rmse_after_robust: float = float("nan")
    exclusion_reason: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def inlier_ratio(self) -> float:
        if self.is_inlier.size == 0:
            return 0.0
        return float(np.count_nonzero(self.is_inlier)) / float(self.is_inlier.size)


# ---------------------------------------------------------------------------
# Súlyfüggvények
# ---------------------------------------------------------------------------

def huber_weights(standardized: np.ndarray, k: float = 1.345) -> np.ndarray:
    """Huber-féle súlyok a standardizált maradékhibákra."""
    abs_r = np.abs(standardized)
    w = np.ones_like(abs_r)
    mask = abs_r > k
    w[mask] = k / abs_r[mask]
    return w


def tukey_weights(standardized: np.ndarray, c: float = 4.685) -> np.ndarray:
    """Tukey-féle bisquare súlyok."""
    abs_r = np.abs(standardized)
    w = np.zeros_like(abs_r)
    mask = abs_r < c
    w[mask] = (1.0 - (abs_r[mask] / c) ** 2) ** 2
    return w


def robust_scale(residuals: np.ndarray, floor: float = 1e-6) -> float:
    """MAD-alapú robusztus szórásbecslés (konzisztenciakorrekcióval)."""
    finite = residuals[np.isfinite(residuals)]
    if finite.size == 0:
        return floor
    median = float(np.median(finite))
    mad = float(np.median(np.abs(finite - median)))
    scale = 1.4826 * mad
    if scale < floor:
        scale = max(float(np.mean(np.abs(finite))) * 0.5, floor)
    return max(scale, floor)


# ---------------------------------------------------------------------------
# RANSAC
# ---------------------------------------------------------------------------

def _minimal_sample_size(model: FitModel) -> int:
    return max(model.min_points, 2)


def _enumerate_samples(
    rng: np.random.Generator, n: int, sample_size: int, iterations: int
) -> List[Tuple[int, ...]]:
    """Reprodukálható mintakészlet.

    Kis pontszámnál az összes kombinációt determinisztikusan felsoroljuk,
    így az eredmény a véletlenmagtól függetlenül is stabil.  Nagyobb
    pontszámnál a megadott véletlenmagból generált mintákat használjuk.
    """
    total = math.comb(n, sample_size) if n >= sample_size else 0
    if total == 0:
        return []
    if total <= iterations:
        return list(itertools.combinations(range(n), sample_size))
    samples: List[Tuple[int, ...]] = []
    seen = set()
    attempts = 0
    max_attempts = iterations * 20
    while len(samples) < iterations and attempts < max_attempts:
        attempts += 1
        idx = tuple(sorted(rng.choice(n, size=sample_size, replace=False).tolist()))
        if idx in seen:
            continue
        seen.add(idx)
        samples.append(idx)
    return samples


def _ransac(
    model: FitModel,
    u: np.ndarray,
    v: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    weights: np.ndarray,
    threshold: float,
    iterations: int,
    seed: int,
    allow_mirroring: bool,
) -> Tuple[Optional[TransformParams], np.ndarray]:
    n = u.size
    sample_size = _minimal_sample_size(model)
    if n <= sample_size:
        return None, np.ones(n, dtype=bool)
    rng = np.random.default_rng(seed)
    samples = _enumerate_samples(rng, n, sample_size, iterations)
    best_params: Optional[TransformParams] = None
    best_inliers = np.zeros(n, dtype=bool)
    best_score = -1.0
    for idx in samples:
        sel = np.array(idx, dtype=int)
        try:
            params = fit_linear(
                model, u[sel], v[sel], x[sel], y[sel], None, allow_mirroring
            )
        except FitError:
            continue
        px, py = apply_params(params, u, v)
        dist = np.hypot(px - x, py - y)
        inliers = dist <= threshold
        # A pontszám a súlyozott inlier-szám, döntetlen esetén a kisebb hiba nyer.
        score = float(np.sum(weights[inliers])) - 1e-9 * float(
            np.sum(dist[inliers])
        )
        if score > best_score:
            best_score = score
            best_inliers = inliers
            best_params = params
    if best_params is None:
        return None, np.ones(n, dtype=bool)
    return best_params, best_inliers


# ---------------------------------------------------------------------------
# Fő belépési pont
# ---------------------------------------------------------------------------

def robust_fit(
    model: FitModel,
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    user_weights: Optional[Sequence[float]] = None,
    loss: RobustLoss = RobustLoss.HUBER,
    huber_k: float = 1.345,
    tukey_c: float = 4.685,
    max_iterations: int = 25,
    tolerance: float = 1e-6,
    ransac_enabled: bool = True,
    ransac_iterations: int = 500,
    ransac_threshold: float = 5.0,
    ransac_min_inlier_ratio: float = 0.5,
    seed: int = 20240101,
    allow_mirroring: bool = False,
) -> RobustFit:
    """RANSAC-kezdőbecslés + IRLS finomítás.

    A visszaadott ``is_inlier`` tömb csak **megjelöli** a kiugró pontokat,
    az illesztésben azok a robusztus súlyukon keresztül vesznek részt.
    """
    u = np.asarray(pixels, dtype=float).ravel()
    v = np.asarray(lines, dtype=float).ravel()
    x = np.asarray(xs, dtype=float).ravel()
    y = np.asarray(ys, dtype=float).ravel()
    n = u.size
    if user_weights is None:
        w_user = np.ones(n)
    else:
        w_user = np.asarray(user_weights, dtype=float).ravel().copy()
        w_user[~np.isfinite(w_user)] = 1.0
        w_user[w_user <= 0] = 1e-9

    warnings: List[str] = []
    reasons = [""] * n

    # --- 1. lépés: nyers legkisebb négyzetes illesztés (referenciaérték) ----
    base_params = fit_linear(model, u, v, x, y, w_user, allow_mirroring)
    bx, by = apply_params(base_params, u, v)
    base_res = np.hypot(bx - x, by - y)
    rmse_before = float(np.sqrt(np.mean(base_res ** 2))) if n else float("nan")

    # --- 2. lépés: RANSAC ---------------------------------------------------
    start_params = base_params
    ransac_inliers = np.ones(n, dtype=bool)
    if ransac_enabled and n > _minimal_sample_size(model) + 1:
        params, inliers = _ransac(
            model, u, v, x, y, w_user,
            threshold=ransac_threshold,
            iterations=max(1, ransac_iterations),
            seed=seed,
            allow_mirroring=allow_mirroring,
        )
        ratio = float(np.count_nonzero(inliers)) / float(n)
        if params is not None and ratio >= ransac_min_inlier_ratio:
            ransac_inliers = inliers
            try:
                start_params = fit_linear(
                    model, u[inliers], v[inliers], x[inliers], y[inliers],
                    w_user[inliers], allow_mirroring,
                )
            except FitError:
                start_params = params
        elif params is not None:
            warnings.append(
                "A RANSAC inlier-aránya ({0:.0%}) a beállított minimum "
                "({1:.0%}) alatt maradt, ezért a kezdőbecslés a teljes "
                "pontkészletből származik.".format(ratio, ransac_min_inlier_ratio)
            )

    # --- 3. lépés: IRLS -----------------------------------------------------
    params = start_params
    robust_w = np.ones(n)
    scale = float("nan")
    iterations_used = 0
    previous = np.array(params.as_geotransform(), dtype=float)
    for iteration in range(1, max(1, max_iterations) + 1):
        px, py = apply_params(params, u, v)
        res = np.hypot(px - x, py - y)
        scale = robust_scale(res)
        standardized = res / scale
        if loss is RobustLoss.HUBER:
            robust_w = huber_weights(standardized, huber_k)
        elif loss is RobustLoss.TUKEY:
            robust_w = tukey_weights(standardized, tukey_c)
        else:
            robust_w = np.ones(n)
        combined = w_user * np.maximum(robust_w, 1e-9)
        try:
            params = fit_linear(model, u, v, x, y, combined, allow_mirroring)
        except FitError as exc:
            warnings.append(
                "Az IRLS {0}. iterációjában az illesztés meghiúsult: {1}".format(
                    iteration, exc
                )
            )
            break
        iterations_used = iteration
        current = np.array(params.as_geotransform(), dtype=float)
        denom = np.maximum(np.abs(previous), 1.0)
        if float(np.max(np.abs(current - previous) / denom)) < tolerance:
            previous = current
            break
        previous = current

    px, py = apply_params(params, u, v)
    res_x = px - x
    res_y = py - y
    res = np.hypot(res_x, res_y)
    scale = robust_scale(res)
    standardized = res / scale

    # Az outlier-küszöb a maradékhiba **hosszára** vonatkozik.  Ha a két
    # koordinátakomponens független, azonos szórású normális eloszlású, akkor a
    # hossz Rayleigh-eloszlású, amelynek MAD-alapú skálája kb. 0,82-szerese a
    # komponensek szórásának.  Ezért a normális eloszlásnál szokásos 2–2,5-es
    # küszöb helyett tágabb, kb. 4-es küszöböt használunk, hogy a szabályos
    # mérési zaj ne minősüljön kiugrónak.
    if loss is RobustLoss.TUKEY:
        is_inlier = standardized < tukey_c
        cutoff_label = "Tukey c={0}".format(tukey_c)
    elif loss is RobustLoss.HUBER:
        is_inlier = standardized <= max(huber_k * 3.0, 4.0)
        cutoff_label = "Huber 3*k (min. 4) a residual-hosszra"
    else:
        is_inlier = np.ones(n, dtype=bool)
        cutoff_label = "nincs robusztus súlyozás"

    if ransac_enabled:
        # Az abszolút küszöböt a **végleges** modellre alkalmazzuk, nem a
        # minimális mintából illesztett RANSAC-hipotézisre: így a
        # kezdőbecslés véletlenszerűsége nem jelöl meg feleslegesen jó
        # pontokat kiugróként.
        within_threshold = res <= ransac_threshold
        is_inlier = is_inlier & within_threshold
        cutoff_label += " és {0:.3g} m abszolút küszöb".format(ransac_threshold)

    for i in range(n):
        if not is_inlier[i]:
            reasons[i] = (
                "standardizált hiba {0:.2f} ({1}); nyers hiba {2:.3f} m"
                .format(float(standardized[i]), cutoff_label, float(res[i]))
            )

    inlier_mask = is_inlier if np.any(is_inlier) else np.ones(n, dtype=bool)
    rmse_after = float(np.sqrt(np.mean(res[inlier_mask] ** 2))) if n else float("nan")

    if n and float(np.count_nonzero(is_inlier)) / float(n) < 0.5:
        warnings.append(
            "A pontok több mint fele kiugrónak minősült – ellenőrizze a "
            "pontpárosítást vagy a jelölt vetületet."
        )

    return RobustFit(
        params=params,
        robust_weights=robust_w,
        is_inlier=is_inlier,
        residual_length=res,
        residual_x=res_x,
        residual_y=res_y,
        scale_estimate=scale,
        iterations_used=iterations_used,
        ransac_inlier_count=int(np.count_nonzero(ransac_inliers)),
        rmse_before_robust=rmse_before,
        rmse_after_robust=rmse_after,
        exclusion_reason=reasons,
        warnings=warnings,
    )
