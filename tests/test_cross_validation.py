"""A keresztvalidáció és a lefedettségi diagnosztika tesztjei."""

from __future__ import annotations

import os
import sys
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.cross_validation import (  # noqa: E402
    build_folds,
    kmeans_blocks,
    regular_grid_blocks,
)
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    CvStrategy,
    GcpPair,
    RasterInput,
)
from hungarian_cadastral_crs_detector.core.validation import (  # noqa: E402
    assess_coverage,
    check_run_preconditions,
    convex_hull,
    nearest_neighbour_distances,
    polygon_area,
)


def make_grid(n=64, centre=(700000.0, 190000.0), extent=4000.0, seed=1):
    rng = np.random.default_rng(seed)
    side = int(np.ceil(np.sqrt(n)))
    xs = np.linspace(-extent / 2, extent / 2, side)
    gx, gy = np.meshgrid(xs, xs)
    pts = np.column_stack([gx.ravel(), gy.ravel()])[:n]
    pts += rng.uniform(-30, 30, pts.shape)
    return pts[:, 0] + centre[0], pts[:, 1] + centre[1]


class BlockTest(unittest.TestCase):
    def test_kmeans_is_deterministic(self) -> None:
        e, n = make_grid(64)
        coords = np.column_stack([e, n])
        a = kmeans_blocks(coords, 5, seed=7)
        b = kmeans_blocks(coords, 5, seed=7)
        self.assertTrue(np.array_equal(a, b))
        self.assertEqual(len(set(a.tolist())), 5)

    def test_kmeans_groups_neighbours(self) -> None:
        coords = np.array(
            [[0.0, 0.0], [1.0, 1.0], [2.0, 0.0], [1000.0, 1000.0],
             [1001.0, 1001.0], [1002.0, 1000.0]]
        )
        labels = kmeans_blocks(coords, 2, seed=3)
        self.assertEqual(labels[0], labels[1])
        self.assertEqual(labels[1], labels[2])
        self.assertEqual(labels[3], labels[4])
        self.assertNotEqual(labels[0], labels[3])

    def test_regular_grid_blocks(self) -> None:
        e, n = make_grid(36)
        labels = regular_grid_blocks(np.column_stack([e, n]), 4)
        self.assertEqual(labels.size, 36)


class FoldTest(unittest.TestCase):
    def test_leave_one_out_for_small_sets(self) -> None:
        e, n = make_grid(16)
        plan = build_folds(e, n, ["r1"] * 16, CvStrategy.AUTO, loo_max_points=40)
        self.assertIs(plan.strategy, CvStrategy.LEAVE_ONE_OUT)
        self.assertEqual(plan.n_folds, 16)
        for fold in range(plan.n_folds):
            self.assertEqual(plan.indices_for(fold).size, 1)
            self.assertEqual(plan.training_indices(fold).size, 15)

    def test_spatial_blocks_for_large_sets(self) -> None:
        e, n = make_grid(100)
        plan = build_folds(e, n, ["r1"] * 100, CvStrategy.AUTO, n_folds=5,
                           loo_max_points=40)
        self.assertIs(plan.strategy, CvStrategy.SPATIAL_BLOCK)
        self.assertGreaterEqual(plan.n_folds, 4)
        total = sum(plan.indices_for(f).size for f in range(plan.n_folds))
        self.assertEqual(total, 100)

    def test_spatial_blocks_keep_neighbours_together(self) -> None:
        """Közeli pontok többségében ugyanabba a foldba kerülnek."""
        e, n = make_grid(100)
        plan = build_folds(e, n, ["r1"] * 100, CvStrategy.SPATIAL_BLOCK, n_folds=5)
        coords = np.column_stack([e, n])
        same = 0
        for i in range(coords.shape[0]):
            distances = np.hypot(coords[:, 0] - coords[i, 0], coords[:, 1] - coords[i, 1])
            distances[i] = np.inf
            nearest = int(np.argmin(distances))
            if plan.fold_of_point[i] == plan.fold_of_point[nearest]:
                same += 1
        self.assertGreater(same / coords.shape[0], 0.6)

    def test_leave_one_raster_out(self) -> None:
        e, n = make_grid(40)
        rasters = ["r1"] * 20 + ["r2"] * 20
        plan = build_folds(e, n, rasters, CvStrategy.LEAVE_ONE_RASTER_OUT)
        self.assertIs(plan.strategy, CvStrategy.LEAVE_ONE_RASTER_OUT)
        self.assertEqual(plan.n_folds, 2)
        self.assertTrue(plan.warnings)

    def test_leave_one_raster_out_falls_back(self) -> None:
        e, n = make_grid(40)
        plan = build_folds(e, n, ["r1"] * 40, CvStrategy.LEAVE_ONE_RASTER_OUT)
        self.assertIsNot(plan.strategy, CvStrategy.LEAVE_ONE_RASTER_OUT)
        self.assertTrue(any("legalább két raszter" in w for w in plan.warnings))

    def test_unstable_flag_for_few_points(self) -> None:
        e, n = make_grid(6)
        plan = build_folds(e, n, ["r1"] * 6, CvStrategy.SPATIAL_BLOCK, n_folds=5)
        self.assertFalse(plan.stable)


class GeometryTest(unittest.TestCase):
    def test_convex_hull_and_area(self) -> None:
        points = [(0, 0), (10, 0), (10, 10), (0, 10), (5, 5)]
        hull = convex_hull(points)
        self.assertEqual(len(hull), 4)
        self.assertAlmostEqual(polygon_area(hull), 100.0)

    def test_nearest_neighbour(self) -> None:
        coords = np.array([[0.0, 0.0], [3.0, 4.0], [100.0, 0.0]])
        nn = nearest_neighbour_distances(coords)
        self.assertAlmostEqual(nn[0], 5.0)
        self.assertAlmostEqual(nn[1], 5.0)


class CoverageTest(unittest.TestCase):
    def _raster(self) -> RasterInput:
        return RasterInput(
            raster_id="r1", path="x.tif", width=5000, height=4000,
            display_name="teszt",
        )

    def _gcps(self, e, n, pixels, lines):
        return [
            GcpPair(
                gcp_id="P{0}".format(i + 1), raster_id="r1",
                pixel=float(pixels[i]), line=float(lines[i]),
                eov_easting=float(e[i]), eov_northing=float(n[i]),
            )
            for i in range(len(e))
        ]

    def test_good_coverage_has_no_severe_flag(self) -> None:
        e, n = make_grid(36)
        rng = np.random.default_rng(2)
        pixels = rng.uniform(100, 4900, 36)
        lines = rng.uniform(100, 3900, 36)
        diag = assess_coverage(self._gcps(e, n, pixels, lines), [self._raster()])
        self.assertFalse(diag.severe)
        self.assertEqual(diag.enabled_points, 36)
        self.assertGreater(diag.hull_area_m2, 1e6)

    def test_too_few_points_is_severe(self) -> None:
        e, n = make_grid(5)
        diag = assess_coverage(
            self._gcps(e, n, [10, 20, 30, 40, 50], [10, 20, 30, 40, 50]),
            [self._raster()],
        )
        self.assertTrue(diag.severe)

    def test_collinear_points_are_flagged(self) -> None:
        t = np.linspace(0, 3000, 20)
        e = 700000.0 + t
        n = 190000.0 + 2.0 * t
        pixels = t / 2.0 + 100
        lines = t / 3.0 + 100
        diag = assess_coverage(self._gcps(e, n, pixels, lines), [self._raster()])
        self.assertTrue(diag.severe)
        self.assertTrue(any("kollineáris" in w for w in diag.warnings))

    def test_clustered_points_are_flagged(self) -> None:
        rng = np.random.default_rng(9)
        e = np.concatenate([
            700000.0 + rng.normal(0, 5, 18), 705000.0 + rng.normal(0, 5, 2)
        ])
        n = np.concatenate([
            190000.0 + rng.normal(0, 5, 18), 195000.0 + rng.normal(0, 5, 2)
        ])
        pixels = rng.uniform(100, 4900, 20)
        lines = rng.uniform(100, 3900, 20)
        diag = assess_coverage(self._gcps(e, n, pixels, lines), [self._raster()])
        self.assertTrue(diag.warnings)

    def test_preconditions(self) -> None:
        e, n = make_grid(12)
        rng = np.random.default_rng(4)
        gcps = self._gcps(e, n, rng.uniform(0, 4900, 12), rng.uniform(0, 3900, 12))
        self.assertEqual(
            check_run_preconditions([self._raster()], gcps, ["a"], None), []
        )
        self.assertTrue(check_run_preconditions([], gcps, ["a"], None))
        self.assertTrue(
            check_run_preconditions([self._raster()], gcps, [], None)
        )
        self.assertTrue(
            check_run_preconditions([self._raster()], gcps[:2], ["a"], None)
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
