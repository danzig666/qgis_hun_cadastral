"""A robusztus becslés (RANSAC + IRLS) tesztjei."""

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
    apply_params,
    fit_similarity,
)
from hungarian_cadastral_crs_detector.core.models import FitModel, RobustLoss  # noqa: E402
from hungarian_cadastral_crs_detector.core.robust import (  # noqa: E402
    huber_weights,
    robust_fit,
    robust_scale,
    tukey_weights,
)
from hungarian_cadastral_crs_detector.tests.test_similarity import (  # noqa: E402
    forward_similarity,
)


class WeightFunctionTest(unittest.TestCase):
    def test_huber_weights(self) -> None:
        r = np.array([0.0, 1.0, 1.345, 2.69, 13.45])
        w = huber_weights(r, 1.345)
        self.assertAlmostEqual(w[0], 1.0)
        self.assertAlmostEqual(w[1], 1.0)
        self.assertAlmostEqual(w[2], 1.0)
        self.assertAlmostEqual(w[3], 0.5, places=6)
        self.assertAlmostEqual(w[4], 0.1, places=6)

    def test_tukey_weights(self) -> None:
        r = np.array([0.0, 2.3425, 4.685, 10.0])
        w = tukey_weights(r, 4.685)
        self.assertAlmostEqual(w[0], 1.0)
        self.assertAlmostEqual(w[1], (1 - 0.25) ** 2, places=6)
        self.assertEqual(w[2], 0.0)
        self.assertEqual(w[3], 0.0)

    def test_robust_scale_is_outlier_resistant(self) -> None:
        values = np.concatenate([np.random.default_rng(3).normal(0, 1.0, 200), [500.0]])
        self.assertLess(robust_scale(np.abs(values)), 3.0)


class RobustFitTest(unittest.TestCase):
    def setUp(self) -> None:
        rng = np.random.default_rng(2024)
        self.u = rng.uniform(0, 4000, 50)
        self.v = rng.uniform(0, 3000, 50)
        self.x, self.y = forward_similarity(
            self.u, self.v, 0.6, 4.0, 700000.0, 190000.0
        )
        self.x = self.x + rng.normal(0.0, 0.2, self.x.shape)
        self.y = self.y + rng.normal(0.0, 0.2, self.y.shape)
        self.outliers = [3, 17, 41]
        for index in self.outliers:
            self.x[index] += 60.0
            self.y[index] -= 45.0

    def test_outliers_are_flagged_not_deleted(self) -> None:
        fit = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y,
            ransac_threshold=3.0, seed=11,
        )
        self.assertEqual(fit.is_inlier.size, self.u.size)
        for index in self.outliers:
            self.assertFalse(bool(fit.is_inlier[index]))
            self.assertTrue(fit.exclusion_reason[index])
            self.assertLess(float(fit.robust_weights[index]), 0.2)
        self.assertGreater(fit.inlier_ratio, 0.85)

    def test_robust_fit_beats_plain_least_squares(self) -> None:
        plain = fit_similarity(self.u, self.v, self.x, self.y)
        fit = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y,
            ransac_threshold=3.0, seed=11,
        )
        good = np.ones(self.u.size, dtype=bool)
        good[self.outliers] = False
        px, py = apply_params(plain, self.u[good], self.v[good])
        plain_rmse = float(
            np.sqrt(np.mean((px - self.x[good]) ** 2 + (py - self.y[good]) ** 2))
        )
        rx, ry = apply_params(fit.params, self.u[good], self.v[good])
        robust_rmse = float(
            np.sqrt(np.mean((rx - self.x[good]) ** 2 + (ry - self.y[good]) ** 2))
        )
        self.assertLess(robust_rmse, plain_rmse)
        self.assertLess(robust_rmse, 0.5)

    def test_reports_before_and_after_error(self) -> None:
        fit = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y,
            ransac_threshold=3.0, seed=11,
        )
        self.assertTrue(math.isfinite(fit.rmse_before_robust))
        self.assertTrue(math.isfinite(fit.rmse_after_robust))
        self.assertLess(fit.rmse_after_robust, fit.rmse_before_robust)

    def test_reproducible_with_same_seed(self) -> None:
        a = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y, seed=1234,
            ransac_iterations=80,
        )
        b = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y, seed=1234,
            ransac_iterations=80,
        )
        self.assertEqual(a.params.as_geotransform(), b.params.as_geotransform())

    def test_user_weights_are_respected(self) -> None:
        weights = np.ones(self.u.size)
        weights[self.outliers] = 1e-6
        fit = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y,
            user_weights=weights, ransac_threshold=3.0, seed=11,
        )
        good = np.ones(self.u.size, dtype=bool)
        good[self.outliers] = False
        rx, ry = apply_params(fit.params, self.u[good], self.v[good])
        self.assertLess(
            float(np.sqrt(np.mean((rx - self.x[good]) ** 2 + (ry - self.y[good]) ** 2))),
            0.5,
        )

    def test_tukey_loss_runs(self) -> None:
        fit = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y,
            loss=RobustLoss.TUKEY, ransac_threshold=3.0, seed=11,
        )
        self.assertGreater(fit.inlier_ratio, 0.8)

    def test_no_robust_loss_keeps_all_inliers(self) -> None:
        fit = robust_fit(
            FitModel.SIMILARITY, self.u, self.v, self.x, self.y,
            loss=RobustLoss.NONE, ransac_enabled=False, seed=11,
        )
        self.assertEqual(fit.inlier_ratio, 1.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
