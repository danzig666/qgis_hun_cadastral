"""Keresztvalidáció: leave-one-out, térbeli blokkos és leave-one-raster-out.

A modul nem függ scikit-learn csomagtól; a k-means saját, determinisztikus
NumPy-implementáció (k-means++ jellegű kezdés rögzített véletlenmaggal).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .models import CvStrategy

__all__ = [
    "FoldPlan",
    "build_folds",
    "kmeans_blocks",
    "regular_grid_blocks",
]


@dataclass
class FoldPlan:
    """A keresztvalidációs foldok kiosztása."""

    strategy: CvStrategy
    fold_of_point: np.ndarray                 # egészek, 0..n_folds-1
    n_folds: int
    labels: Dict[int, str] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    stable: bool = True

    def indices_for(self, fold: int) -> np.ndarray:
        return np.flatnonzero(self.fold_of_point == fold)

    def training_indices(self, fold: int) -> np.ndarray:
        return np.flatnonzero(self.fold_of_point != fold)


# ---------------------------------------------------------------------------
# Térbeli blokkok
# ---------------------------------------------------------------------------

def kmeans_blocks(
    coords: np.ndarray,
    n_clusters: int,
    seed: int = 20240101,
    max_iter: int = 100,
) -> np.ndarray:
    """Determinisztikus k-means a pontok térbeli blokkokba sorolásához.

    ``coords`` alakja ``(n, 2)``.  A visszatérési érték a klaszterindexek
    tömbje.
    """
    points = np.asarray(coords, dtype=float)
    n = points.shape[0]
    k = int(max(1, min(n_clusters, n)))
    if k == 1:
        return np.zeros(n, dtype=int)

    rng = np.random.default_rng(seed)
    # k-means++ inicializálás, determinisztikus első középponttal
    centers = np.empty((k, 2), dtype=float)
    first = int(np.argmin(np.sum((points - points.mean(axis=0)) ** 2, axis=1)))
    centers[0] = points[first]
    closest = np.sum((points - centers[0]) ** 2, axis=1)
    for i in range(1, k):
        total = float(closest.sum())
        if total <= 0.0:
            centers[i] = points[int(rng.integers(0, n))]
        else:
            probs = closest / total
            centers[i] = points[int(rng.choice(n, p=probs))]
        dist = np.sum((points - centers[i]) ** 2, axis=1)
        closest = np.minimum(closest, dist)

    labels = np.zeros(n, dtype=int)
    for _ in range(max_iter):
        d = np.sum((points[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        new_labels = np.argmin(d, axis=1)
        if np.array_equal(new_labels, labels):
            labels = new_labels
            break
        labels = new_labels
        for i in range(k):
            mask = labels == i
            if np.any(mask):
                centers[i] = points[mask].mean(axis=0)
    return labels.astype(int)


def regular_grid_blocks(coords: np.ndarray, n_blocks: int) -> np.ndarray:
    """Szabályos térbeli rács alapú blokkosztás (k-means tartaléka)."""
    points = np.asarray(coords, dtype=float)
    n = points.shape[0]
    if n == 0:
        return np.zeros(0, dtype=int)
    side = int(max(1, round(math.sqrt(max(1, n_blocks)))))
    xs, ys = points[:, 0], points[:, 1]
    x_edges = np.quantile(xs, np.linspace(0.0, 1.0, side + 1))
    y_edges = np.quantile(ys, np.linspace(0.0, 1.0, side + 1))
    xi = np.clip(np.searchsorted(x_edges, xs, side="right") - 1, 0, side - 1)
    yi = np.clip(np.searchsorted(y_edges, ys, side="right") - 1, 0, side - 1)
    return (yi * side + xi).astype(int)


def _compact_labels(labels: np.ndarray) -> np.ndarray:
    unique = np.unique(labels)
    remap = {int(v): i for i, v in enumerate(unique)}
    return np.array([remap[int(v)] for v in labels], dtype=int)


def _balance_folds(labels: np.ndarray, target_folds: int) -> np.ndarray:
    """A blokkokat foldokba vonja össze, kiegyensúlyozott elemszámmal."""
    labels = _compact_labels(labels)
    unique, counts = np.unique(labels, return_counts=True)
    if unique.size <= target_folds:
        return labels
    order = np.argsort(-counts)
    fold_of_block: Dict[int, int] = {}
    fold_sizes = np.zeros(target_folds, dtype=int)
    for idx in order:
        block = int(unique[idx])
        target = int(np.argmin(fold_sizes))
        fold_of_block[block] = target
        fold_sizes[target] += int(counts[idx])
    return np.array([fold_of_block[int(v)] for v in labels], dtype=int)


# ---------------------------------------------------------------------------
# Foldterv
# ---------------------------------------------------------------------------

def build_folds(
    eastings: Sequence[float],
    northings: Sequence[float],
    raster_ids: Sequence[str],
    strategy: CvStrategy = CvStrategy.AUTO,
    n_folds: int = 5,
    loo_max_points: int = 40,
    seed: int = 20240101,
) -> FoldPlan:
    """A keresztvalidációs foldok kiosztása a kért stratégia szerint."""
    e = np.asarray(eastings, dtype=float).ravel()
    n_north = np.asarray(northings, dtype=float).ravel()
    rasters = list(raster_ids)
    n = e.size
    warnings: List[str] = []

    if n == 0:
        return FoldPlan(CvStrategy.LEAVE_ONE_OUT, np.zeros(0, dtype=int), 0,
                        warnings=["Nincs pont a keresztvalidációhoz."], stable=False)

    effective = strategy
    if strategy is CvStrategy.AUTO:
        if n <= loo_max_points:
            effective = CvStrategy.LEAVE_ONE_OUT
        else:
            effective = CvStrategy.SPATIAL_BLOCK

    if effective is CvStrategy.LEAVE_ONE_RASTER_OUT:
        unique_rasters = sorted(set(rasters))
        if len(unique_rasters) < 2:
            warnings.append(
                "A raszterenkénti kihagyáshoz legalább két raszter kell; "
                "a plugin térbeli blokkos validációra vált."
            )
            effective = CvStrategy.SPATIAL_BLOCK
        else:
            index = {r: i for i, r in enumerate(unique_rasters)}
            fold_of_point = np.array([index[r] for r in rasters], dtype=int)
            labels = {i: r for r, i in index.items()}
            return FoldPlan(
                strategy=CvStrategy.LEAVE_ONE_RASTER_OUT,
                fold_of_point=fold_of_point,
                n_folds=len(unique_rasters),
                labels=labels,
                warnings=[
                    "Raszterenkénti kihagyás: mivel minden raszternek saját "
                    "illesztési paraméterei vannak, a kihagyott raszter "
                    "paramétereit a saját pontjaiból, a jelölt vetületet "
                    "viszont a többi raszter pontjaiból származó rangsor "
                    "értékeli. Ez a mutató a vetület általánosíthatóságát "
                    "jelzi, nem a kihagyott raszter georeferálási hibáját."
                ],
                stable=True,
            )

    if effective is CvStrategy.LEAVE_ONE_OUT:
        fold_of_point = np.arange(n, dtype=int)
        return FoldPlan(
            strategy=CvStrategy.LEAVE_ONE_OUT,
            fold_of_point=fold_of_point,
            n_folds=n,
            labels={i: "pont {0}".format(i + 1) for i in range(n)},
            warnings=warnings,
            stable=n >= 6,
        )

    # --- térbeli blokkos ---------------------------------------------------
    target = int(max(2, min(n_folds, n)))
    if n < 4 * target:
        target = int(max(2, n // 4)) or 2
        warnings.append(
            "Kevés pont: a térbeli foldok száma {0}-re csökkent.".format(target)
        )
    coords = np.column_stack([e, n_north])
    try:
        labels = kmeans_blocks(coords, n_clusters=max(target * 2, target), seed=seed)
    except Exception:  # pragma: no cover - numerikus szélsőség
        labels = regular_grid_blocks(coords, target)
        warnings.append("A k-means nem konvergált, szabályos rácsos blokkosztás készült.")
    fold_of_point = _balance_folds(labels, target)
    fold_of_point = _compact_labels(fold_of_point)
    actual = int(fold_of_point.max()) + 1 if fold_of_point.size else 0

    stable = True
    sizes = np.bincount(fold_of_point, minlength=actual)
    if actual < 4:
        warnings.append(
            "A ponteloszlás csak {0} térbeli foldot tesz lehetővé; a "
            "keresztvalidáció eredménye kevésbé stabil.".format(actual)
        )
        stable = False
    if np.any(sizes < 2):
        warnings.append(
            "Legalább egy térbeli fold kettőnél kevesebb pontot tartalmaz."
        )
        stable = False

    # Több raszter esetén ellenőrizzük, hogy a foldok több rasztert érintenek-e
    if len(set(rasters)) > 1:
        touched = []
        for f in range(actual):
            idx = np.flatnonzero(fold_of_point == f)
            touched.append(len({rasters[i] for i in idx}))
        if max(touched or [0]) <= 1:
            warnings.append(
                "Minden térbeli fold csak egyetlen rasztert érint – a "
                "raszterek térben elkülönülnek, ezért a térbeli és a "
                "raszterenkénti validáció gyakorlatilag egybeesik."
            )

    return FoldPlan(
        strategy=CvStrategy.SPATIAL_BLOCK,
        fold_of_point=fold_of_point,
        n_folds=actual,
        labels={i: "blokk {0}".format(i + 1) for i in range(actual)},
        warnings=warnings,
        stable=stable,
    )
