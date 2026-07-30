"""A Helmert (similarity) illesztés tesztjei."""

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
    condition_number,
    decompose_linear,
    fit_similarity,
    invert_params,
)
from hungarian_cadastral_crs_detector.core.models import FitModel, TransformParams  # noqa: E402


def forward_similarity(u, v, scale, rotation_deg, tx, ty, mirrored=False):
    """Ismert similarity a jobbsodrású ``(u, w=-v)`` rendszerben."""
    theta = math.radians(rotation_deg)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    w = -np.asarray(v, dtype=float)
    u = np.asarray(u, dtype=float)
    if mirrored:
        u = -u
    x = tx + scale * (cos_t * u - sin_t * w)
    y = ty + scale * (sin_t * u + cos_t * w)
    return x, y


class SimilarityTest(unittest.TestCase):
    def setUp(self) -> None:
        rng = np.random.default_rng(4242)
        self.u = rng.uniform(0, 4000, 30)
        self.v = rng.uniform(0, 3000, 30)

    def test_recovers_known_parameters(self) -> None:
        scale, rotation, tx, ty = 0.5678, 12.5, 650123.456, 189876.543
        x, y = forward_similarity(self.u, self.v, scale, rotation, tx, ty)
        params = fit_similarity(self.u, self.v, x, y)
        px, py = apply_params(params, self.u, self.v)
        self.assertLess(float(np.max(np.hypot(px - x, py - y))), 1e-6)

        decomposition = decompose_linear(params)
        self.assertAlmostEqual(decomposition.scale_major, scale, places=9)
        self.assertAlmostEqual(decomposition.scale_minor, scale, places=9)
        self.assertAlmostEqual(decomposition.anisotropy, 1.0, places=9)
        self.assertAlmostEqual(decomposition.rotation_deg % 360.0, rotation % 360.0, places=6)
        self.assertFalse(decomposition.is_mirrored)

    def test_row_axis_points_downwards(self) -> None:
        """Északra tájolt térképnél a sorindex növekedésével az északi
        koordinátának csökkennie kell."""
        x, y = forward_similarity(self.u, self.v, 0.6, 0.0, 700000.0, 200000.0)
        params = fit_similarity(self.u, self.v, x, y)
        y0 = apply_params(params, [100.0], [100.0])[1][0]
        y1 = apply_params(params, [100.0], [200.0])[1][0]
        self.assertLess(y1, y0)
        # a képi tengelyirány miatt a determináns negatív
        self.assertLess(params.a1 * params.b2 - params.a2 * params.b1, 0.0)

    def test_mirroring_is_rejected_by_default(self) -> None:
        x, y = forward_similarity(self.u, self.v, 0.6, 8.0, 0.0, 0.0, mirrored=True)
        without = fit_similarity(self.u, self.v, x, y, allow_mirroring=False)
        with_mirror = fit_similarity(self.u, self.v, x, y, allow_mirroring=True)
        err_without = float(
            np.max(np.hypot(*[a - b for a, b in zip(apply_params(without, self.u, self.v), (x, y))]))
        )
        err_with = float(
            np.max(np.hypot(*[a - b for a, b in zip(apply_params(with_mirror, self.u, self.v), (x, y))]))
        )
        self.assertLess(err_with, 1e-6)
        self.assertGreater(err_without, 1.0)

    def test_weighting_moves_solution(self) -> None:
        x, y = forward_similarity(self.u, self.v, 0.6, 3.0, 0.0, 0.0)
        x = x.copy()
        x[0] += 50.0
        weights = np.ones_like(self.u)
        heavy = weights.copy()
        heavy[0] = 1000.0
        loose = fit_similarity(self.u, self.v, x, y, weights)
        tight = fit_similarity(self.u, self.v, x, y, heavy)
        loose_error = abs(apply_params(loose, [self.u[0]], [self.v[0]])[0][0] - x[0])
        tight_error = abs(apply_params(tight, [self.u[0]], [self.v[0]])[0][0] - x[0])
        self.assertLess(tight_error, loose_error)

    def test_degenerate_configuration_raises(self) -> None:
        u = np.array([0.0, 0.0, 0.0, 0.0])
        v = np.array([0.0, 0.0, 0.0, 0.0])
        x = np.array([1.0, 2.0, 3.0, 4.0])
        y = np.array([1.0, 2.0, 3.0, 4.0])
        with self.assertRaises(FitError):
            fit_similarity(u, v, x, y)

    def test_too_few_points(self) -> None:
        with self.assertRaises(FitError):
            fit_similarity([1.0], [1.0], [1.0], [1.0])

    def test_inverse_is_consistent(self) -> None:
        x, y = forward_similarity(self.u, self.v, 0.7, 21.0, 12345.0, 6789.0)
        params = fit_similarity(self.u, self.v, x, y)
        inverse = invert_params(params)
        back_u, back_v = apply_params(inverse, x, y)
        self.assertLess(float(np.max(np.abs(back_u - self.u))), 1e-6)
        self.assertLess(float(np.max(np.abs(back_v - self.v))), 1e-6)

    def test_condition_number_detects_collinearity(self) -> None:
        line_u = np.linspace(0, 1000, 20)
        line_v = line_u * 2.0
        self.assertGreater(condition_number(line_u, line_v), 1e6)
        rng = np.random.default_rng(1)
        self.assertLess(
            condition_number(rng.uniform(0, 1000, 20), rng.uniform(0, 1000, 20)),
            1e3,
        )


class PixelConventionTest(unittest.TestCase):
    """A pixelsarok/pixelközéppont konvenció ellenőrzése."""

    def test_no_half_pixel_shift(self) -> None:
        """A modell együtthatói közvetlenül GDAL geotranszformációt adnak.

        A GDAL geotranszformáció a pixel bal felső **sarkára** vonatkozik.
        Ha a pixelkoordinátákat sarok-konvencióban vesszük fel, a
        transzformáció a (0,0) pontban pontosan a raszter bal felső sarkát
        adja – nincs félpixeles eltolás.
        """
        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            geotransform_to_params,
            params_to_geotransform,
        )

        gt = (650000.0, 0.5, 0.0, 240000.0, 0.0, -0.5)
        params = geotransform_to_params(gt)
        # A GDAL definíciója szerint X = gt0 + P*gt1 + L*gt2
        for pixel, line in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (37.0, 19.0)):
            expected_x = gt[0] + pixel * gt[1] + line * gt[2]
            expected_y = gt[3] + pixel * gt[4] + line * gt[5]
            x, y = apply_params(params, [pixel], [line])
            self.assertAlmostEqual(float(x[0]), expected_x, places=9)
            self.assertAlmostEqual(float(y[0]), expected_y, places=9)
        self.assertEqual(params_to_geotransform(params), gt)

    def test_pixel_centre_offset_is_half_pixel(self) -> None:
        """A pixelközéppont pontosan fél pixellel tér el a sarkától."""
        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            geotransform_to_params,
        )

        gt = (0.0, 2.0, 0.0, 0.0, 0.0, -2.0)
        params = geotransform_to_params(gt)
        corner = apply_params(params, [0.0], [0.0])
        centre = apply_params(params, [0.5], [0.5])
        self.assertAlmostEqual(float(centre[0][0] - corner[0][0]), 1.0, places=12)
        self.assertAlmostEqual(float(centre[1][0] - corner[1][0]), -1.0, places=12)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
