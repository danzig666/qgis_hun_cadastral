"""Bootstrap-eljárás a jelöltrangsor bizonyosságának becslésére.

Az eljárás raszterenként rétegzett újramintavételezést végez
(visszatevéssel).  Minden ismétlésben a mintába került pontokból illesztünk,
és a mintából **kimaradt** (out-of-bag) pontokon mérjük a hibát; ez független
ellenőrzést ad anélkül, hogy a teljes keresztvalidációt minden ismétlésben
újra le kellene futtatni.

A tényleges illesztést a hívó által átadott ``evaluator`` végzi, így a modul
sem QGIS-től, sem a jelöltkezeléstől nem függ.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from .models import BootstrapResult

__all__ = ["run_bootstrap", "stratified_resample"]

Evaluator = Callable[[np.ndarray, np.ndarray], Dict[str, float]]
"""``evaluator(train_indices, test_indices) -> {candidate_id: rmse}``."""


def stratified_resample(
    strata: Sequence[str], rng: np.random.Generator
) -> np.ndarray:
    """Rétegzett (raszterenkénti) újramintavételezés visszatevéssel."""
    ids = list(strata)
    out: List[int] = []
    for key in sorted(set(ids)):
        idx = np.array([i for i, v in enumerate(ids) if v == key], dtype=int)
        if idx.size == 0:
            continue
        picked = rng.integers(0, idx.size, size=idx.size)
        out.extend(idx[picked].tolist())
    return np.array(sorted(out), dtype=int)


def run_bootstrap(
    n_points: int,
    strata: Sequence[str],
    evaluator: Evaluator,
    candidate_ids: Sequence[str],
    iterations: int = 500,
    seed: int = 20240101,
    progress: Optional[Callable[[int, int], bool]] = None,
) -> BootstrapResult:
    """Bootstrap futtatása.

    ``progress(i, total)`` visszatérési értéke ``False`` esetén a futás
    megszakad, és a részeredményekből készül a kimenet.
    """
    result = BootstrapResult(iterations=0, seed=seed)
    ids = list(candidate_ids)
    if n_points < 4 or not ids:
        result.unstable = True
        return result

    rng = np.random.default_rng(seed)
    wins: Dict[str, int] = {cid: 0 for cid in ids}
    top3: Dict[str, int] = {cid: 0 for cid in ids}
    gaps: List[float] = []
    done = 0

    for i in range(1, int(max(1, iterations)) + 1):
        train = stratified_resample(strata, rng)
        oob = np.array(sorted(set(range(n_points)) - set(train.tolist())), dtype=int)
        if oob.size < 2 or np.unique(train).size < 3:
            continue
        try:
            scores = evaluator(train, oob)
        except Exception:
            continue
        usable = {
            cid: float(v)
            for cid, v in scores.items()
            if cid in wins and v is not None and np.isfinite(v)
        }
        if len(usable) < 1:
            continue
        order = sorted(usable.items(), key=lambda kv: kv[1])
        wins[order[0][0]] += 1
        for cid, _ in order[:3]:
            top3[cid] += 1
        if len(order) > 1:
            gaps.append(order[1][1] - order[0][1])
        done += 1
        if progress is not None and not progress(i, iterations):
            break

    result.iterations = done
    if done == 0:
        result.unstable = True
        return result

    result.win_probability = {cid: wins[cid] / done for cid in ids}
    result.rank_stability = {cid: top3[cid] / done for cid in ids}
    if gaps:
        arr = np.asarray(gaps, dtype=float)
        result.best_second_gap_median = float(np.median(arr))
        result.best_second_gap_ci = (
            float(np.percentile(arr, 2.5)),
            float(np.percentile(arr, 97.5)),
        )
    best_prob = max(result.win_probability.values()) if result.win_probability else 0.0
    result.unstable = bool(best_prob < 0.6 or done < max(30, iterations // 10))
    return result
