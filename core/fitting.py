"""Transzformációillesztés: Helmert (similarity), affin, másodfokú polinom, TPS.

Konvenciók
----------
A raszter képi koordinátarendszere ``(u, v) = (pixel, line)``, ahol a ``v``
tengely **lefelé** növekszik.  A terepi koordinátarendszer ``(x, y) =
(easting, northing)``, ahol az ``y`` tengely **felfelé** növekszik.

Ez azt jelenti, hogy egy északra tájolt, tükrözés nélküli térkép esetén a
``(u, v) -> (x, y)`` lineáris rész determinánsa **negatív**.  A modul ezt
kezeli: a belső számításokhoz bevezetjük a ``w = -v`` jobbsodrású képi
tengelyt, így a "tükrözésmentes" eset a szokásos pozitív determinánsú
forgatás+méretarány.

Minden illesztés súlyozott legkisebb négyzetes.  A súly pontonként egyetlen
skalár, amely a pont mindkét koordinátaegyenletére vonatkozik.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .models import FitModel, LinearDecomposition, TransformParams

__all__ = [
    "FitError",
    "fit_similarity",
    "fit_affine",
    "fit_linear",
    "apply_params",
    "decompose_linear",
    "fit_polynomial2",
    "apply_polynomial2",
    "fit_tps",
    "apply_tps",
    "residual_vectors",
    "condition_number",
]


class FitError(RuntimeError):
    """Az illesztés matematikailag nem végezhető el."""


# ---------------------------------------------------------------------------
# Segédfüggvények
# ---------------------------------------------------------------------------

def _as_arrays(
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    weights: Optional[Sequence[float]] = None,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    u = np.asarray(pixels, dtype=float).ravel()
    v = np.asarray(lines, dtype=float).ravel()
    x = np.asarray(xs, dtype=float).ravel()
    y = np.asarray(ys, dtype=float).ravel()
    if not (u.size == v.size == x.size == y.size):
        raise FitError("A koordinátatömbök hossza nem egyezik.")
    if weights is None:
        w = np.ones_like(u)
    else:
        w = np.asarray(weights, dtype=float).ravel()
        if w.size != u.size:
            raise FitError("A súlytömb hossza nem egyezik a pontok számával.")
    if np.any(~np.isfinite(u)) or np.any(~np.isfinite(v)):
        raise FitError("Nem véges pixelkoordináta szerepel a bemenetben.")
    if np.any(~np.isfinite(x)) or np.any(~np.isfinite(y)):
        raise FitError("Nem véges terepi koordináta szerepel a bemenetben.")
    if np.any(w < 0):
        raise FitError("Negatív súly nem megengedett.")
    return u, v, x, y, w


def _solve_weighted(design: np.ndarray, rhs: np.ndarray, sqrt_w: np.ndarray) -> np.ndarray:
    a = design * sqrt_w[:, None]
    b = rhs * sqrt_w
    try:
        solution, _residuals, rank, _sv = np.linalg.lstsq(a, b, rcond=None)
    except np.linalg.LinAlgError as exc:  # pragma: no cover - numerikus szélsőség
        raise FitError("A normálegyenlet nem oldható meg: {0}".format(exc)) from exc
    if rank < design.shape[1]:
        raise FitError(
            "Degenerált ponteloszlás: a normálmátrix rangja {0}, szükséges {1}. "
            "Valószínűleg kollineáris vagy egybeeső pontok.".format(
                rank, design.shape[1]
            )
        )
    if not np.all(np.isfinite(solution)):
        raise FitError("Az illesztés nem véges paramétereket adott.")
    return solution


def condition_number(pixels: Sequence[float], lines: Sequence[float]) -> float:
    """A ``[1, u, v]`` tervmátrix kondíciószáma (normalizált oszlopokkal)."""
    u = np.asarray(pixels, dtype=float).ravel()
    v = np.asarray(lines, dtype=float).ravel()
    if u.size < 3:
        return float("inf")
    design = np.column_stack([np.ones_like(u), u - u.mean(), v - v.mean()])
    scales = np.linalg.norm(design, axis=0)
    scales[scales == 0.0] = 1.0
    design = design / scales
    singular = np.linalg.svd(design, compute_uv=False)
    if singular[-1] <= 0.0:
        return float("inf")
    return float(singular[0] / singular[-1])


# ---------------------------------------------------------------------------
# Similarity (Helmert) illesztés
# ---------------------------------------------------------------------------

def fit_similarity(
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    weights: Optional[Sequence[float]] = None,
    allow_mirroring: bool = False,
) -> TransformParams:
    """Kétdimenziós Helmert-transzformáció (eltolás, egységes méretarány, forgatás).

    ``allow_mirroring=False`` esetén a modell a képi tengelyirány miatt
    negatív determinánsú lineáris részt ad (északra tájolt, tükrözésmentes
    eset).  ``allow_mirroring=True`` esetén a tükrözött megoldást illesztjük.
    """
    u, v, x, y, w = _as_arrays(pixels, lines, xs, ys, weights)
    n = u.size
    if n < FitModel.SIMILARITY.min_points:
        raise FitError(
            "A Helmert-illesztéshez legalább {0} pont kell, kapott: {1}".format(
                FitModel.SIMILARITY.min_points, n
            )
        )

    zeros = np.zeros(n)
    ones = np.ones(n)
    if not allow_mirroring:
        # x = a0 + p*u + q*v ; y = b0 - p*v + q*u
        rows_x = np.column_stack([ones, zeros, u, v])
        rows_y = np.column_stack([zeros, ones, -v, u])
    else:
        # tükrözött: x = a0 + p*u - q*v ; y = b0 + p*v + q*u
        rows_x = np.column_stack([ones, zeros, u, -v])
        rows_y = np.column_stack([zeros, ones, v, u])

    design = np.vstack([rows_x, rows_y])
    rhs = np.concatenate([x, y])
    sqrt_w = np.sqrt(np.concatenate([w, w]))
    a0, b0, p, q = _solve_weighted(design, rhs, sqrt_w)

    if abs(p) < 1e-15 and abs(q) < 1e-15:
        raise FitError("A Helmert-illesztés nulla méretarányt adott.")

    if not allow_mirroring:
        return TransformParams(
            a0=float(a0), a1=float(p), a2=float(q),
            b0=float(b0), b1=float(q), b2=float(-p),
            model=FitModel.SIMILARITY,
        )
    return TransformParams(
        a0=float(a0), a1=float(p), a2=float(-q),
        b0=float(b0), b1=float(q), b2=float(p),
        model=FitModel.SIMILARITY,
    )


# ---------------------------------------------------------------------------
# Affin illesztés
# ---------------------------------------------------------------------------

def fit_affine(
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    weights: Optional[Sequence[float]] = None,
) -> TransformParams:
    """Elsőfokú affin transzformáció (6 paraméter)."""
    u, v, x, y, w = _as_arrays(pixels, lines, xs, ys, weights)
    n = u.size
    if n < FitModel.AFFINE.min_points:
        raise FitError(
            "Az affin illesztéshez legalább {0} pont kell, kapott: {1}".format(
                FitModel.AFFINE.min_points, n
            )
        )
    design = np.column_stack([np.ones(n), u, v])
    sqrt_w = np.sqrt(w)
    coef_x = _solve_weighted(design, x, sqrt_w)
    coef_y = _solve_weighted(design, y, sqrt_w)
    return TransformParams(
        a0=float(coef_x[0]), a1=float(coef_x[1]), a2=float(coef_x[2]),
        b0=float(coef_y[0]), b1=float(coef_y[1]), b2=float(coef_y[2]),
        model=FitModel.AFFINE,
    )


def fit_linear(
    model: FitModel,
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    weights: Optional[Sequence[float]] = None,
    allow_mirroring: bool = False,
) -> TransformParams:
    """A kért lineáris modell illesztése."""
    if model is FitModel.SIMILARITY:
        return fit_similarity(pixels, lines, xs, ys, weights, allow_mirroring)
    if model is FitModel.AFFINE:
        return fit_affine(pixels, lines, xs, ys, weights)
    raise FitError("A {0} modell nem lineáris.".format(model.value))


def apply_params(
    params: TransformParams,
    pixels: Sequence[float],
    lines: Sequence[float],
) -> Tuple[np.ndarray, np.ndarray]:
    """A transzformáció alkalmazása pixelkoordinátákra."""
    u = np.asarray(pixels, dtype=float).ravel()
    v = np.asarray(lines, dtype=float).ravel()
    x = params.a0 + params.a1 * u + params.a2 * v
    y = params.b0 + params.b1 * u + params.b2 * v
    return x, y


def invert_params(params: TransformParams) -> TransformParams:
    """A lineáris transzformáció inverze (terep -> pixel)."""
    det = params.a1 * params.b2 - params.a2 * params.b1
    if abs(det) < 1e-18:
        raise FitError("A transzformáció nem invertálható (determináns ~ 0).")
    inv_a1 = params.b2 / det
    inv_a2 = -params.a2 / det
    inv_b1 = -params.b1 / det
    inv_b2 = params.a1 / det
    inv_a0 = -(inv_a1 * params.a0 + inv_a2 * params.b0)
    inv_b0 = -(inv_b1 * params.a0 + inv_b2 * params.b0)
    return TransformParams(
        a0=inv_a0, a1=inv_a1, a2=inv_a2,
        b0=inv_b0, b1=inv_b1, b2=inv_b2,
        model=params.model,
    )


# ---------------------------------------------------------------------------
# Az affin mátrix felbontása
# ---------------------------------------------------------------------------

def decompose_linear(params: TransformParams) -> LinearDecomposition:
    """A lineáris rész felbontása forgatásra, két főirányú skálára, nyírásra.

    A felbontás a jobbsodrású ``(u, w) = (pixel, -line)`` képi rendszerben
    történik, így a "tükrözésmentes" eset determinánsa pozitív, a
    ``rotation_deg`` pedig a térkép északtól mért elfordulása.
    """
    # A' = A * diag(1, -1)
    a = np.array(
        [
            [params.a1, -params.a2],
            [params.b1, -params.b2],
        ],
        dtype=float,
    )
    det = float(np.linalg.det(a))
    singular = np.linalg.svd(a, compute_uv=False)
    scale_major = float(singular[0])
    scale_minor = float(singular[-1])
    anisotropy = scale_major / scale_minor if scale_minor > 0 else float("inf")

    # QR / Gram-Schmidt felbontás:  A' = R(theta) * [[sx, sh], [0, sy]]
    c1 = a[:, 0]
    norm1 = float(np.hypot(c1[0], c1[1]))
    if norm1 <= 0.0:
        raise FitError("A lineáris rész első oszlopa nulla.")
    theta = math.atan2(c1[1], c1[0])
    cos_t, sin_t = math.cos(-theta), math.sin(-theta)
    rot_inv = np.array([[cos_t, -sin_t], [sin_t, cos_t]], dtype=float)
    k = rot_inv @ a
    sx = float(k[0, 0])
    sy = float(k[1, 1])
    shear = float(k[0, 1] / sy) if abs(sy) > 1e-18 else float("inf")

    rotation_deg = math.degrees(theta) % 360.0
    return LinearDecomposition(
        rotation_deg=rotation_deg,
        scale_major=scale_major if sy >= 0 else scale_major,
        scale_minor=scale_minor,
        shear=shear,
        determinant=det,
        is_mirrored=det < 0.0,
        anisotropy=float(anisotropy),
    )


# ---------------------------------------------------------------------------
# Magasabb fokú diagnosztikai modellek
# ---------------------------------------------------------------------------

def _poly2_design(u: np.ndarray, v: np.ndarray, scale: Tuple[float, float, float, float]) -> np.ndarray:
    u0, us, v0, vs = scale
    un = (u - u0) / us
    vn = (v - v0) / vs
    return np.column_stack(
        [np.ones_like(un), un, vn, un * un, un * vn, vn * vn]
    )


def _poly_scale(u: np.ndarray, v: np.ndarray) -> Tuple[float, float, float, float]:
    us = float(u.max() - u.min()) or 1.0
    vs = float(v.max() - v.min()) or 1.0
    return float(u.mean()), us, float(v.mean()), vs


def fit_polynomial2(
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    weights: Optional[Sequence[float]] = None,
) -> Dict[str, object]:
    """Másodfokú polinom illesztése (kizárólag diagnosztikai / B mód célra)."""
    u, v, x, y, w = _as_arrays(pixels, lines, xs, ys, weights)
    if u.size < FitModel.POLYNOMIAL2.min_points:
        raise FitError(
            "A másodfokú polinomhoz legalább {0} pont kell, kapott: {1}".format(
                FitModel.POLYNOMIAL2.min_points, u.size
            )
        )
    scale = _poly_scale(u, v)
    design = _poly2_design(u, v, scale)
    sqrt_w = np.sqrt(w)
    coef_x = _solve_weighted(design, x, sqrt_w)
    coef_y = _solve_weighted(design, y, sqrt_w)
    return {"coef_x": coef_x, "coef_y": coef_y, "scale": scale}


def apply_polynomial2(
    model: Dict[str, object],
    pixels: Sequence[float],
    lines: Sequence[float],
) -> Tuple[np.ndarray, np.ndarray]:
    u = np.asarray(pixels, dtype=float).ravel()
    v = np.asarray(lines, dtype=float).ravel()
    scale = model["scale"]  # type: ignore[index]
    design = _poly2_design(u, v, scale)  # type: ignore[arg-type]
    return design @ model["coef_x"], design @ model["coef_y"]  # type: ignore[operator]


def _tps_kernel(r2: np.ndarray) -> np.ndarray:
    out = np.zeros_like(r2)
    mask = r2 > 0
    out[mask] = r2[mask] * np.log(r2[mask]) * 0.5
    return out


def fit_tps(
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    regularization: float = 0.0,
) -> Dict[str, object]:
    """Thin Plate Spline illesztés (kizárólag diagnosztika / C mód célra)."""
    u, v, x, y, _w = _as_arrays(pixels, lines, xs, ys, None)
    n = u.size
    if n < FitModel.TPS.min_points:
        raise FitError("A TPS-hez legalább 3 pont kell.")
    scale = max(float(np.ptp(u)), float(np.ptp(v)), 1.0)
    un, vn = u / scale, v / scale
    diff_u = un[:, None] - un[None, :]
    diff_v = vn[:, None] - vn[None, :]
    r2 = diff_u ** 2 + diff_v ** 2
    k = _tps_kernel(r2)
    if regularization > 0:
        k = k + np.eye(n) * regularization
    p = np.column_stack([np.ones(n), un, vn])
    big = np.zeros((n + 3, n + 3))
    big[:n, :n] = k
    big[:n, n:] = p
    big[n:, :n] = p.T
    rhs = np.zeros((n + 3, 2))
    rhs[:n, 0] = x
    rhs[:n, 1] = y
    try:
        solution = np.linalg.lstsq(big, rhs, rcond=None)[0]
    except np.linalg.LinAlgError as exc:  # pragma: no cover
        raise FitError("A TPS-rendszer nem oldható meg: {0}".format(exc)) from exc
    if not np.all(np.isfinite(solution)):
        raise FitError("A TPS-illesztés nem véges eredményt adott.")
    return {"un": un, "vn": vn, "solution": solution, "scale": scale}


def apply_tps(
    model: Dict[str, object],
    pixels: Sequence[float],
    lines: Sequence[float],
) -> Tuple[np.ndarray, np.ndarray]:
    u = np.asarray(pixels, dtype=float).ravel()
    v = np.asarray(lines, dtype=float).ravel()
    scale = float(model["scale"])  # type: ignore[arg-type]
    un_src = np.asarray(model["un"])  # type: ignore[arg-type]
    vn_src = np.asarray(model["vn"])  # type: ignore[arg-type]
    solution = np.asarray(model["solution"])  # type: ignore[arg-type]
    un, vn = u / scale, v / scale
    diff_u = un[:, None] - un[None, :]
    diff_v = vn[:, None] - vn[None, :]
    k = _tps_kernel(diff_u ** 2 + diff_v ** 2)
    p = np.column_stack([np.ones(un.size), un, vn])
    out = k @ solution[: un_src.size, :] + p @ solution[un_src.size:, :]
    return out[:, 0], out[:, 1]


# ---------------------------------------------------------------------------
# Maradékhibák
# ---------------------------------------------------------------------------

def residual_vectors(
    params: TransformParams,
    pixels: Sequence[float],
    lines: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A maradékhiba-vektorok és hosszuk az illesztés terében."""
    pred_x, pred_y = apply_params(params, pixels, lines)
    res_x = pred_x - np.asarray(xs, dtype=float).ravel()
    res_y = pred_y - np.asarray(ys, dtype=float).ravel()
    return res_x, res_y, np.hypot(res_x, res_y)
