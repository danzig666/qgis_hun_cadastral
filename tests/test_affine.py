"""Az affin illesztés és a mátrixfelbontás tesztjei."""

from __future__ import annotations

import math
import os
import sys
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.fitting import (  # noqa: E402
    FitError,
    apply_params,
    apply_polynomial2,
    apply_tps,
    decompose_linear,
    fit_affine,
    fit_polynomial2,
    fit_tps,
)
from hungarian_cadastral_crs_detector.core.models import FitModel, TransformParams  # noqa: E402


def make_affine(sx, sy, rotation_deg, shear, tx, ty):
    """Ismert affin a jobbsodrású ``(u, w=-v)`` rendszerben."""
    theta = math.radians(rotation_deg)
    rot = np.array(
        [[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]]
    )
    upper = np.array([[sx, shear * sy], [0.0, sy]])
    a = rot @ upper
    # a képi v tengely lefelé mutat: A = A' * diag(1, -1)
    a = a @ np.array([[1.0, 0.0], [0.0, -1.0]])
    return TransformParams(
        a0=tx, a1=a[0, 0], a2=a[0, 1],
        b0=ty, b1=a[1, 0], b2=a[1, 1],
        model=FitModel.AFFINE,
    )


class AffineTest(unittest.TestCase):
    def setUp(self) -> None:
        rng = np.random.default_rng(99)
        self.u = rng.uniform(0, 5000, 40)
        self.v = rng.uniform(0, 4000, 40)

    def test_recovers_known_affine(self) -> None:
        truth = make_affine(0.61, 0.59, 7.5, 0.012, 700000.0, 195000.0)
        x, y = apply_params(truth, self.u, self.v)
        fitted = fit_affine(self.u, self.v, x, y)
        for a, b in zip(truth.as_geotransform(), fitted.as_geotransform()):
            self.assertAlmostEqual(a, b, places=6)

    def test_decomposition_recovers_scales_and_shear(self) -> None:
        sx, sy, rotation, shear = 0.64, 0.58, 11.0, 0.035
        truth = make_affine(sx, sy, rotation, shear, 0.0, 0.0)
        decomposition = decompose_linear(truth)
        self.assertAlmostEqual(decomposition.rotation_deg % 360.0, rotation, places=6)
        self.assertAlmostEqual(decomposition.shear, shear, places=6)
        # A felbontás a jobbsodrású (u, w=-v) rendszerben történik, ezért a
        # tükrözésmentes eset determinánsa POZITÍV.
        self.assertGreater(decomposition.determinant, 0.0)
        self.assertFalse(decomposition.is_mirrored)
        self.assertGreater(decomposition.anisotropy, 1.0)
        self.assertAlmostEqual(
            decomposition.scale_major * decomposition.scale_minor,
            abs(sx * sy),
            places=6,
        )

    def test_mirrored_matrix_is_detected(self) -> None:
        truth = make_affine(0.6, 0.6, 5.0, 0.0, 0.0, 0.0)
        mirrored = TransformParams(
            a0=truth.a0, a1=-truth.a1, a2=truth.a2,
            b0=truth.b0, b1=-truth.b1, b2=truth.b2,
            model=FitModel.AFFINE,
        )
        self.assertFalse(decompose_linear(truth).is_mirrored)
        self.assertTrue(decompose_linear(mirrored).is_mirrored)

    def test_isotropic_affine_has_unit_anisotropy(self) -> None:
        truth = make_affine(0.6, 0.6, 3.0, 0.0, 0.0, 0.0)
        decomposition = decompose_linear(truth)
        self.assertAlmostEqual(decomposition.anisotropy, 1.0, places=9)
        self.assertAlmostEqual(decomposition.shear, 0.0, places=9)

    def test_too_few_points(self) -> None:
        with self.assertRaises(FitError):
            fit_affine([0.0, 1.0], [0.0, 1.0], [0.0, 1.0], [0.0, 1.0])

    def test_collinear_points_raise(self) -> None:
        u = np.linspace(0, 100, 10)
        v = 2.0 * u
        x = 3.0 * u
        y = -1.5 * u
        with self.assertRaises(FitError):
            fit_affine(u, v, x, y)


class HigherOrderModelTest(unittest.TestCase):
    def setUp(self) -> None:
        rng = np.random.default_rng(7)
        self.u = rng.uniform(0, 2000, 60)
        self.v = rng.uniform(0, 2000, 60)

    def test_polynomial2_fits_quadratic_distortion(self) -> None:
        base = make_affine(0.6, 0.6, 2.0, 0.0, 100.0, 200.0)
        x, y = apply_params(base, self.u, self.v)
        un = (self.u - self.u.mean()) / 1000.0
        vn = (self.v - self.v.mean()) / 1000.0
        x = x + 0.8 * un ** 2
        y = y + 0.5 * vn ** 2
        model = fit_polynomial2(self.u, self.v, x, y)
        px, py = apply_polynomial2(model, self.u, self.v)
        self.assertLess(float(np.max(np.hypot(px - x, py - y))), 1e-6)

    def test_tps_interpolates_exactly(self) -> None:
        base = make_affine(0.6, 0.6, 0.0, 0.0, 0.0, 0.0)
        x, y = apply_params(base, self.u, self.v)
        rng = np.random.default_rng(5)
        x = x + rng.normal(0.0, 0.5, x.shape)
        y = y + rng.normal(0.0, 0.5, y.shape)
        model = fit_tps(self.u, self.v, x, y)
        px, py = apply_tps(model, self.u, self.v)
        # A TPS a megadott pontokon gyakorlatilag hibátlanul interpolál –
        # ez pontosan az az ok, amiért nem használható vetületazonosításra.
        self.assertLess(float(np.max(np.hypot(px - x, py - y))), 1e-3)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
