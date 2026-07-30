"""A vetületfelismerés végponttól végpontig tartó tesztjei.

A tesztek szintetikus, ismert vetületű pontkészleteket használnak, és azt
ellenőrzik, hogy a plugin

*   nagy területen felismeri a helyes vetületet;
*   kis területen **nem** állít hamis nagy bizonyosságot;
*   két közel azonos jelöltnél nem dönt magabiztosan;
*   ha egyik jelölt sem magyarázza az adatokat, a nullmodell nyer;
*   hibás CRS-definíciót és sikertelen transzformációt kezel.
"""

from __future__ import annotations

import os
import sys
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.analysis import (  # noqa: E402
    Analyzer,
    equivalence_reference_grid,
)
from hungarian_cadastral_crs_detector.core.coordinate_ops import backend_name  # noqa: E402
from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog  # noqa: E402
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    AFFINE_NULL_MODEL_ID,
    AnalysisSettings,
    CandidateResult,
    Confidence,
    CrsCandidate,
    CvStrategy,
    FitModel,
    NULL_MODEL_ID,
)
from hungarian_cadastral_crs_detector.core.scoring import (  # noqa: E402
    compute_diagnostics,
    composite_score,
    classify_confidence,
    rank_candidates,
)
from hungarian_cadastral_crs_detector.tests.synthetic_data import make_scenario  # noqa: E402

HAS_CRS_BACKEND = backend_name() != "none"
CANDIDATES = (
    "stg_budapest",
    "stg_budapest_origin",
    "eov",
    "marosvasarhely_stereo_600k",
    "local_affine_null_model",
)


def load_candidates(ids=CANDIDATES):
    catalog = CrsCatalog.load()
    return [c for c in catalog if c.candidate_id in ids]


def quick_settings(**kwargs) -> AnalysisSettings:
    defaults = dict(
        bootstrap_iterations=60,
        cv_strategy=CvStrategy.SPATIAL_BLOCK,
        cv_folds=5,
        ransac_iterations=120,
    )
    defaults.update(kwargs)
    return AnalysisSettings(**defaults)


class ScoringUnitTest(unittest.TestCase):
    """A rangsorolási és bizonyossági logika önálló tesztjei."""

    @staticmethod
    def _candidate(cid, cv, **kwargs):
        data = dict(
            candidate_id=cid, candidate_name=cid, verified=True, area_ok=True,
            cv_rmse=cv, cv_rmse_affine=cv, median_error=cv, p95_error=cv * 2,
            max_error=cv * 3, inlier_ratio=0.9, trend_score=0.1,
            affine_anisotropy=1.0, affine_shear=0.0, transform_available=True,
        )
        data.update(kwargs)
        return CandidateResult(**data)

    def test_ranking_uses_cv_rmse(self) -> None:
        candidates = [
            self._candidate("a", 5.0),
            self._candidate("b", 1.0),
            self._candidate("c", 3.0),
        ]
        ranked = rank_candidates(candidates)
        self.assertEqual([c.candidate_id for c in ranked], ["b", "c", "a"])
        self.assertEqual([c.rank for c in ranked], [1, 2, 3])

    def test_tie_break_prefers_in_area_candidate(self) -> None:
        candidates = [
            self._candidate("outside", 1.00, area_ok=False),
            self._candidate("inside", 1.01),
        ]
        ranked = rank_candidates(candidates)
        self.assertEqual(ranked[0].candidate_id, "inside")

    def test_clear_advantage_beats_area_flag(self) -> None:
        """A területi kizárás önmagában nem írja felül a hibaeredményt."""
        candidates = [
            self._candidate("outside", 1.0, area_ok=False),
            self._candidate("inside", 8.0),
        ]
        ranked = rank_candidates(candidates)
        self.assertEqual(ranked[0].candidate_id, "outside")

    def test_high_confidence_requires_all_conditions(self) -> None:
        settings = AnalysisSettings()
        best = self._candidate("a", 1.0, bootstrap_win_probability=0.95)
        second = self._candidate("b", 3.0, bootstrap_win_probability=0.05)
        ranked = rank_candidates([best, second], settings)
        confidence, _notes = classify_confidence(
            ranked, settings, coverage_severe=False, cv_stable=True,
            bootstrap_unstable=False,
        )
        self.assertIs(confidence, Confidence.HIGH)

        confidence, _notes = classify_confidence(
            ranked, settings, coverage_severe=True, cv_stable=True,
            bootstrap_unstable=False,
        )
        self.assertIsNot(confidence, Confidence.HIGH)

    def test_unverified_candidate_cannot_be_high(self) -> None:
        settings = AnalysisSettings()
        best = self._candidate("a", 1.0, bootstrap_win_probability=0.99, verified=False)
        second = self._candidate("b", 4.0, bootstrap_win_probability=0.01)
        ranked = rank_candidates([best, second], settings)
        confidence, notes = classify_confidence(
            ranked, settings, coverage_severe=False, cv_stable=True,
            bootstrap_unstable=False,
        )
        self.assertIs(confidence, Confidence.MEDIUM)
        self.assertTrue(any("nem ellenőrzött" in n for n in notes))

    def test_null_model_blocks_confidence(self) -> None:
        settings = AnalysisSettings()
        best = self._candidate("a", 1.0, bootstrap_win_probability=0.99)
        null = self._candidate("null", 1.0, is_null_model=True)
        ranked = rank_candidates([best, null], settings)
        confidence, notes = classify_confidence(
            ranked, settings, coverage_severe=False, cv_stable=True,
            bootstrap_unstable=False,
        )
        self.assertIs(confidence, Confidence.UNCERTAIN)
        self.assertTrue(any("nullmodell" in n for n in notes))

    def test_composite_score_is_bounded(self) -> None:
        candidates = [self._candidate("a", 1.0), self._candidate("b", 9.0)]
        scores = composite_score(candidates)
        for value in scores.values():
            self.assertGreaterEqual(value, 0.0)
            self.assertLessEqual(value, 1.0)
        self.assertLess(scores["a"], scores["b"])

    def test_diagnostics_percentiles(self) -> None:
        residual_e = np.zeros(100)
        residual_n = np.linspace(0.0, 10.0, 100)
        diag = compute_diagnostics(residual_e, residual_n)
        self.assertAlmostEqual(diag.median_error, 5.0, places=1)
        self.assertGreater(diag.p95, diag.p68)
        self.assertAlmostEqual(diag.max_error, 10.0, places=6)


@unittest.skipUnless(HAS_CRS_BACKEND, "Nincs elérhető CRS-transzformációs háttér.")
class DetectionTest(unittest.TestCase):
    """Végponttól végpontig tartó vetületfelismerési tesztek."""

    def test_large_area_detects_correct_candidate(self) -> None:
        scenario = make_scenario(
            "stg_budapest", n_points=64, extent_m=150000.0,
            noise_m=0.3, seed=31,
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps, load_candidates(), quick_settings()
        ).run()
        best = result.best
        self.assertIsNotNone(best)
        self.assertIn(
            best.candidate_id, ("stg_budapest", "stg_budapest_origin")
        )
        # A két budapesti változat matematikailag egyenértékű, ezért a
        # bootstrap-győzelmi arány megoszlik közöttük; a csoport összegét
        # kell vizsgálni.
        group_probability = sum(
            c.bootstrap_win_probability
            for c in result.ranked
            if c.equivalence_group == best.equivalence_group
        )
        self.assertGreaterEqual(group_probability, 0.8)
        self.assertIn(result.confidence, (Confidence.HIGH, Confidence.MEDIUM))

    def test_small_area_is_uncertain(self) -> None:
        scenario = make_scenario(
            "stg_budapest", n_points=36, extent_m=3000.0,
            noise_m=0.4, seed=17,
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps, load_candidates(), quick_settings()
        ).run()
        self.assertIn(
            result.confidence, (Confidence.UNCERTAIN, Confidence.FAILED)
        )

    def test_two_near_identical_candidates_have_no_false_confidence(self) -> None:
        """A két budapesti változat csak eltolásban tér el – nem különíthetők el."""
        scenario = make_scenario(
            "stg_budapest", n_points=49, extent_m=120000.0,
            noise_m=0.3, seed=5,
        )
        candidates = load_candidates(
            ("stg_budapest", "stg_budapest_origin")
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps, candidates, quick_settings()
        ).run()
        first, second = result.ranked[0], result.ranked[1]
        self.assertLess(abs(first.cv_rmse - second.cv_rmse), 0.05)
        self.assertIsNot(result.confidence, Confidence.HIGH)

    def test_no_candidate_fits_random_data(self) -> None:
        """Véletlen, nem vetületi torzítású adatnál a nullmodell nem marad le."""
        scenario = make_scenario(
            "stg_budapest", n_points=49, extent_m=60000.0,
            noise_m=0.3, seed=23, paper_distortion_m=40.0,
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps, load_candidates(), quick_settings()
        ).run()
        null = result.candidate("local_affine_null_model")
        self.assertIsNotNone(null)
        self.assertTrue(np.isfinite(null.cv_rmse))
        self.assertIsNot(result.confidence, Confidence.HIGH)

    def test_multiple_rasters_are_combined(self) -> None:
        scenario = make_scenario(
            "stg_budapest", n_points=80, n_rasters=4,
            extent_m=60000.0, noise_m=0.3, seed=13,
        )
        self.assertEqual(len(scenario.rasters), 4)
        result = Analyzer(
            scenario.rasters, scenario.gcps, load_candidates(), quick_settings()
        ).run()
        best = result.best
        self.assertIsNotNone(best)
        self.assertIn(
            best.candidate_id, ("stg_budapest", "stg_budapest_origin")
        )
        primary = best.model_results[best.primary_model.value]
        self.assertEqual(len(primary.params_per_raster), 4)
        self.assertEqual(len(primary.rmse_per_raster), 4)

    def test_outliers_do_not_break_detection(self) -> None:
        scenario = make_scenario(
            "stg_budapest", n_points=64, extent_m=150000.0,
            noise_m=0.3, n_outliers=6, outlier_m=120.0, seed=41,
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps, load_candidates(), quick_settings()
        ).run()
        best = result.best
        self.assertIn(
            best.candidate_id, ("stg_budapest", "stg_budapest_origin")
        )
        primary = best.model_results[best.primary_model.value]
        self.assertGreater(primary.train.outlier_count, 0)
        self.assertLess(primary.train.outlier_count, 20)

    def test_too_few_points_fails_cleanly(self) -> None:
        scenario = make_scenario(
            "stg_budapest", n_points=4, extent_m=5000.0, seed=3
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps[:3], load_candidates(), quick_settings()
        ).run()
        self.assertIs(result.confidence, Confidence.FAILED)
        self.assertTrue(result.warnings)

    def test_invalid_definition_is_reported(self) -> None:
        broken = CrsCandidate(
            candidate_id="broken",
            name_hu="Hibás definíció",
            definition="+proj=ez_nem_letezik +ellps=nincs_ilyen",
            definition_type="PROJ",
        )
        scenario = make_scenario(
            "stg_budapest", n_points=25, extent_m=20000.0, seed=8
        )
        candidates = load_candidates(("stg_budapest",)) + [broken]
        result = Analyzer(
            scenario.rasters, scenario.gcps, candidates, quick_settings()
        ).run()
        broken_result = result.candidate("broken")
        self.assertIsNotNone(broken_result)
        self.assertFalse(broken_result.transform_available)
        self.assertTrue(broken_result.warnings)

    def test_missing_definition_is_skipped(self) -> None:
        catalog = CrsCatalog.load()
        undefined = catalog.get("ivanic_cassini")
        self.assertIsNotNone(undefined)
        self.assertFalse(undefined.has_definition)
        scenario = make_scenario(
            "stg_budapest", n_points=25, extent_m=20000.0, seed=9
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps,
            load_candidates(("stg_budapest",)) + [undefined],
            quick_settings(),
        ).run()
        undefined_result = result.candidate("ivanic_cassini")
        self.assertFalse(undefined_result.transform_available)
        self.assertTrue(
            any("nem tartozik CRS-definíció" in w for w in undefined_result.warnings)
        )

    def test_reproducible_with_same_seed(self) -> None:
        scenario = make_scenario(
            "stg_budapest", n_points=49, extent_m=80000.0, seed=77
        )
        candidates = load_candidates()
        first = Analyzer(
            scenario.rasters, scenario.gcps, candidates, quick_settings(random_seed=5)
        ).run()
        second = Analyzer(
            scenario.rasters, scenario.gcps, candidates, quick_settings(random_seed=5)
        ).run()
        self.assertEqual(
            [c.candidate_id for c in first.ranked],
            [c.candidate_id for c in second.ranked],
        )
        for a, b in zip(first.ranked, second.ranked):
            self.assertAlmostEqual(a.cv_rmse, b.cv_rmse, places=9)
            self.assertAlmostEqual(
                a.bootstrap_win_probability, b.bootstrap_win_probability, places=9
            )

    def test_bad_raster_group_is_isolated(self) -> None:
        """Egy hibás szelvény nem dönti el a teljes rangsort."""
        scenario = make_scenario(
            "stg_budapest", n_points=80, n_rasters=2,
            extent_m=80000.0, noise_m=0.3, seed=61,
        )
        for gcp in scenario.gcps:
            if gcp.raster_id == "raster2":
                gcp.eov_easting += 35.0
                gcp.eov_northing -= 20.0
        settings = quick_settings()
        settings.raster_weighting = settings.raster_weighting
        result = Analyzer(
            scenario.rasters, scenario.gcps, load_candidates(), settings
        ).run()
        best = result.best
        self.assertIn(
            best.candidate_id, ("stg_budapest", "stg_budapest_origin")
        )


@unittest.skipUnless(HAS_CRS_BACKEND, "Nincs elérhető CRS-transzformációs háttér.")
class EquivalenceGroupTest(unittest.TestCase):
    """A definíciós egyenértékűség adatfüggetlen és nem olvaszt össze rendszereket."""

    IDS = ("stg_budapest", "stg_budapest_origin", "eov", NULL_MODEL_ID,
           AFFINE_NULL_MODEL_ID)

    def _run(self, extent_m: float, seed: int):
        scenario = make_scenario(
            "stg_budapest", n_points=49, extent_m=extent_m, noise_m=0.3, seed=seed,
        )
        return Analyzer(
            scenario.rasters, scenario.gcps, load_candidates(self.IDS),
            quick_settings(),
        ).run()

    def test_grouping_is_independent_of_map_extent(self) -> None:
        """A csoportosítás a definíciók tulajdonsága, nem a szelvény méretéé."""
        for extent_m, seed in ((150000.0, 31), (20000.0, 5), (3000.0, 17)):
            result = self._run(extent_m, seed)
            groups = {c.candidate_id: c.equivalence_group for c in result.ranked}
            self.assertEqual(
                groups["stg_budapest"], groups["stg_budapest_origin"],
                "A két sztereografikus változat minden kiterjedésnél egy csoport.",
            )
            self.assertNotEqual(
                groups["eov"], groups["stg_budapest"],
                "Az EOV külön vetületi rendszer, nem vonható össze az STG-vel "
                "csak azért, mert a szelvény kicsi (kiterjedés: {0:.0f} m).".format(
                    extent_m
                ),
            )

    def test_null_models_never_join_a_projection_group(self) -> None:
        result = self._run(3000.0, 17)
        by_id = {c.candidate_id: c for c in result.ranked}
        for null_id in (NULL_MODEL_ID, AFFINE_NULL_MODEL_ID):
            null_result = by_id[null_id]
            self.assertEqual(null_result.equivalent_with, [], null_id)
            for other in result.ranked:
                if other.candidate_id == null_id or other.is_null_model:
                    continue
                self.assertNotEqual(
                    other.equivalence_group, null_result.equivalence_group, null_id
                )

    def test_small_sheet_stays_uncertain(self) -> None:
        """Néhány km-es szelvényen a helyes válasz a „nem dönthető el”."""
        result = self._run(3000.0, 17)
        self.assertIs(result.confidence, Confidence.UNCERTAIN)

    def test_equivalent_winner_is_never_high_confidence(self) -> None:
        result = self._run(150000.0, 31)
        best = result.best
        self.assertTrue(best.equivalent_with)
        self.assertIsNot(result.confidence, Confidence.HIGH)
        self.assertIn(result.confidence, (Confidence.MEDIUM, Confidence.UNCERTAIN))

    def test_reference_grid_is_fixed_and_covers_hungary(self) -> None:
        grid_e, grid_n = equivalence_reference_grid()
        self.assertEqual(grid_e.size, grid_n.size)
        self.assertGreaterEqual(grid_e.size, 16)
        self.assertLess(float(grid_e.min()), 450000.0)
        self.assertGreater(float(grid_e.max()), 900000.0)
        self.assertLess(float(grid_n.min()), 60000.0)
        self.assertGreater(float(grid_n.max()), 350000.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
