"""A munkafelület Qt-ablak nélkül is ellenőrizhető döntései."""

from __future__ import annotations

import os
import sys
import unittest
from dataclasses import replace
from types import SimpleNamespace

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog  # noqa: E402
from hungarian_cadastral_crs_detector.core.models import GcpPair  # noqa: E402

try:
    from hungarian_cadastral_crs_detector.ui.dock_widget import HccdDockWidget
except ImportError:  # pragma: no cover
    HccdDockWidget = None


@unittest.skipIf(HccdDockWidget is None, "QGIS nem érhető el.")
class DockLogicTest(unittest.TestCase):
    def test_unverified_candidates_follow_the_setting(self) -> None:
        catalog = CrsCatalog.load()
        for allowed in (True, False):
            dock = SimpleNamespace(
                chk_allow_unverified=SimpleNamespace(isChecked=lambda: allowed)
            )
            for candidate_id, expected in (
                ("stg_budapest", True),
                ("vtn_local", True),
                ("local_affine_null_model", True),
                ("bov_budapest", allowed),
            ):
                with self.subTest(candidate_id=candidate_id, allowed=allowed):
                    self.assertEqual(
                        HccdDockWidget._may_run(dock, catalog.get(candidate_id)),
                        expected,
                    )

    def _dock(self):
        points = [
            GcpPair(str(i), "a" if i < 3 else "b", 10.0 * i, 5.0, 650000.0 + i, 240000.0)
            for i in range(6)
        ]
        dock = SimpleNamespace(
            _rasters=[SimpleNamespace(raster_id="a"), SimpleNamespace(raster_id="b")],
            gcp_model=SimpleNamespace(gcps=lambda: points),
        )
        dock._current_inputs = lambda: HccdDockWidget._current_inputs(dock)
        dock._analysis_inputs = dock._current_inputs()
        return dock, points

    def test_changed_points_make_the_result_stale(self) -> None:
        dock, points = self._dock()
        self.assertFalse(HccdDockWidget._analysis_is_stale(dock))
        original = points[0]
        for change in (
            {"pixel": 1.0}, {"line": 1.0}, {"eov_easting": 1.0},
            {"eov_northing": 1.0}, {"user_weight": 0.5}, {"enabled": False},
        ):
            with self.subTest(change=change):
                points[0] = replace(original, **change)
                self.assertTrue(HccdDockWidget._analysis_is_stale(dock))
                points[0] = original
                self.assertFalse(HccdDockWidget._analysis_is_stale(dock))

    def test_removed_raster_makes_the_result_stale(self) -> None:
        dock, _points = self._dock()
        dock._rasters.append(SimpleNamespace(raster_id="c"))
        self.assertFalse(HccdDockWidget._analysis_is_stale(dock))
        del dock._rasters[0]
        self.assertTrue(HccdDockWidget._analysis_is_stale(dock))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
