"""Földrajzi előszűrés, prioritás és nullmodell-tesztek.

Lefedi a promptkiegészítés 14.3., 14.4. és 14.5. pontját.
"""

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

from hungarian_cadastral_crs_detector.core.analysis import Analyzer  # noqa: E402
from hungarian_cadastral_crs_detector.core.coordinate_ops import backend_name  # noqa: E402
from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog  # noqa: E402
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    AFFINE_NULL_MODEL_ID,
    AnalysisSettings,
    Confidence,
    CvStrategy,
    FitModel,
    GcpPair,
    MapContext,
    MapType,
    NULL_MODEL_ID,
    RasterInput,
)
from hungarian_cadastral_crs_detector.core.recommendation import (  # noqa: E402
    BUDAPEST_AREA,
    UTM_ZONE_BOUNDARY_LON,
    build_spatial_context,
    context_warnings,
    evaluate_catalog,
    priority_order,
    recommend_candidate_ids,
)
from hungarian_cadastral_crs_detector.tests.synthetic_data import make_scenario  # noqa: E402

HAS_CRS_BACKEND = backend_name() != "none"

# Jellemző EOV-koordináták
RURAL_EOV = (700000.0, 190000.0)       # Alföld, Budapesttől távol
BUDAPEST_EOV = (650000.0, 237000.0)    # Gellérthegy környéke
WEST_EOV = (450000.0, 250000.0)        # Nyugat-Magyarország (18°E-től nyugatra)


def make_gcps(centre, span=4000.0, count=25):
    east, north = centre
    return [
        GcpPair(
            gcp_id="P{0}".format(i + 1), raster_id="r1",
            pixel=float(i * 10), line=float(i * 8),
            eov_easting=east + (i % 5) * span / 5.0,
            eov_northing=north + (i // 5) * span / 5.0,
        )
        for i in range(count)
    ]


@unittest.skipUnless(HAS_CRS_BACKEND, "Nincs elérhető CRS-transzformációs háttér.")
class SpatialContextTest(unittest.TestCase):
    def test_rural_context(self) -> None:
        context = build_spatial_context(make_gcps(RURAL_EOV))
        self.assertTrue(context.available)
        self.assertFalse(context.in_budapest)
        self.assertEqual(context.utm_zone, 34)
        self.assertTrue(16.0 < context.centroid_lon < 23.0)
        self.assertTrue(45.5 < context.centroid_lat < 48.6)

    def test_budapest_is_detected(self) -> None:
        context = build_spatial_context(make_gcps(BUDAPEST_EOV))
        self.assertTrue(context.in_budapest)
        self.assertTrue(
            BUDAPEST_AREA.contains(context.centroid_lon, context.centroid_lat)
        )
        self.assertTrue(any("Budapest" in n for n in context.notes))

    def test_western_area_is_utm_zone_33(self) -> None:
        context = build_spatial_context(make_gcps(WEST_EOV))
        self.assertLess(context.centroid_lon, UTM_ZONE_BOUNDARY_LON)
        self.assertEqual(context.utm_zone, 33)

    def test_span_is_reported(self) -> None:
        context = build_spatial_context(make_gcps(RURAL_EOV, span=60000.0))
        self.assertGreater(context.span_km, 40.0)

    def test_empty_input_is_handled(self) -> None:
        context = build_spatial_context([])
        self.assertFalse(context.available)
        self.assertTrue(context.notes)


@unittest.skipUnless(HAS_CRS_BACKEND, "Nincs elérhető CRS-transzformációs háttér.")
class PriorityTest(unittest.TestCase):
    """14.3. Prioritásteszt."""

    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()
        self.candidates = self.catalog.candidates

    def _order(self, centre, map_context, **kwargs):
        context = build_spatial_context(make_gcps(centre))
        ids, relevances = recommend_candidate_ids(
            self.candidates, context, map_context, **kwargs
        )
        return ids, priority_order(self.candidates, relevances), relevances

    def test_rural_cadastral_2880(self) -> None:
        """Vidéki 1:2880-as kataszteri térkép."""
        recommended, order, _rel = self._order(
            RURAL_EOV,
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880",
                       publication_year=1985),
        )
        # STG és a hengervetületek elöl
        self.assertEqual(order[0], "stg_budapest")
        top = order[:5]
        for cylinder in ("her", "hkr", "hdr"):
            self.assertIn(cylinder, top, "Hiányzó hengervetület az élmezőnyből.")
        # BÖV nem elsődleges, és nincs ajánlva Budapesten kívül
        self.assertNotIn("bov_budapest", recommended)
        self.assertGreater(order.index("bov_budapest"), order.index("hkr"))
        # UTM kikapcsolva marad
        for utm in ("etrs89_utm33n", "etrs89_utm34n", "wgs84_utm33n", "wgs84_utm34n"):
            self.assertNotIn(utm, recommended)
        # a nullmodellek viszont mindig futnak
        self.assertIn(NULL_MODEL_ID, recommended)
        self.assertIn(AFFINE_NULL_MODEL_ID, recommended)

    def test_geographically_relevant_cylinder_comes_first(self) -> None:
        """A területileg illeszkedő hengervetület megelőzi a másik kettőt."""
        _rec, order, _rel = self._order(
            RURAL_EOV,
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880"),
        )
        # 47,06° körüli szélesség -> HKR zónája
        self.assertLess(order.index("hkr"), order.index("her"))
        self.assertLess(order.index("hkr"), order.index("hdr"))

    def test_other_cylinders_are_not_excluded(self) -> None:
        """A területi metaadat nem zárja ki a többi hengervetületet."""
        _rec, _order, relevances = self._order(
            RURAL_EOV,
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880"),
        )
        for cylinder in ("her", "hdr"):
            reason = relevances[cylinder].blocking_reason
            self.assertNotIn("területén kívül", reason)

    def test_budapest_cadastral(self) -> None:
        """Budapesti kataszteri térkép: a BÖV és az STG is bekerül."""
        recommended, order, relevances = self._order(
            BUDAPEST_EOV,
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:1000",
                       publication_year=1960),
        )
        self.assertIn("bov_budapest", recommended)
        self.assertIn("stg_budapest", recommended)
        self.assertGreaterEqual(relevances["bov_budapest"].geographic, 0.9)
        self.assertLess(order.index("bov_budapest"), order.index("eov"))

    def test_topographic_map_prefers_gauss_kruger(self) -> None:
        """Topográfiai térkép: a kataszteri rendszerek nem kapnak elsőbbséget."""
        recommended, order, _rel = self._order(
            RURAL_EOV,
            MapContext(map_type=MapType.TOPOGRAPHIC, nominal_scale="1:25000",
                       publication_year=1980),
        )
        self.assertIn("gk_s42_83_zone4", recommended)
        self.assertLess(order.index("gk_s42_83_zone4"), order.index("stg_budapest"))
        # a keleti területen a 4. zóna megelőzi a 3.-at
        self.assertLess(
            order.index("gk_s42_83_zone4"), order.index("gk_s42_83_zone3")
        )

    def test_topographic_map_can_enable_utm(self) -> None:
        recommended, _order, _rel = self._order(
            RURAL_EOV,
            MapContext(map_type=MapType.TOPOGRAPHIC, nominal_scale="1:50000"),
            enable_modern_utm=True,
        )
        self.assertIn("etrs89_utm34n", recommended)
        self.assertNotIn("etrs89_utm33n", recommended)

    def test_utm_zone_is_selected_by_longitude(self) -> None:
        recommended, _order, _rel = self._order(
            WEST_EOV,
            MapContext(map_type=MapType.TOPOGRAPHIC, nominal_scale="1:50000"),
            enable_modern_utm=True,
        )
        self.assertIn("etrs89_utm33n", recommended)
        self.assertNotIn("etrs89_utm34n", recommended)

    def test_eov_is_always_a_control_candidate(self) -> None:
        for map_context in (
            MapContext(),
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880"),
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:10000",
                       publication_year=2015),
        ):
            recommended, _order, _rel = self._order(RURAL_EOV, map_context)
            self.assertIn("eov", recommended, str(map_context.nominal_scale))

    def test_publication_year_never_excludes_historical_systems(self) -> None:
        """14.5. Továbbvezetett térkép: az 1985-ös kiadás nem zár ki semmit."""
        for year in (1900, 1950, 1985, 2005, 2020):
            recommended, order, relevances = self._order(
                RURAL_EOV,
                MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880",
                           publication_year=year),
            )
            self.assertIn("stg_budapest", recommended, "év: {0}".format(year))
            for cylinder in ("ivanic_cassini",):
                self.assertNotIn(
                    "kiadási év", relevances[cylinder].blocking_reason,
                    "Az évszám nem lehet kizáró feltétel ({0}).".format(year),
                )
                self.assertGreater(relevances[cylinder].period, 0.0)
            self.assertLessEqual(order.index("stg_budapest"), 2)

    def test_explicit_survey_year_raises_period_relevance(self) -> None:
        _rec, _order, with_survey = self._order(
            RURAL_EOV,
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880",
                       original_survey_year=1880, publication_year=1985),
        )
        self.assertEqual(with_survey["stg_budapest"].period, 1.0)

    def test_group_switches_control_availability(self) -> None:
        recommended, _order, _rel = self._order(
            RURAL_EOV, MapContext(), enable_cadastral=False,
        )
        self.assertNotIn("stg_budapest", recommended)
        self.assertIn(NULL_MODEL_ID, recommended)

    def test_undefined_candidates_are_not_recommended_but_stay_visible(self) -> None:
        recommended, order, relevances = self._order(
            RURAL_EOV,
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880"),
        )
        for cylinder in ("ivanic_cassini",):
            self.assertNotIn(cylinder, recommended)
            self.assertIn(cylinder, order)
            self.assertIn("nem tartozik CRS-definíció",
                          relevances[cylinder].blocking_reason)

    def test_context_warnings_mention_key_facts(self) -> None:
        context = build_spatial_context(make_gcps(RURAL_EOV))
        warnings = context_warnings(
            context,
            MapContext(map_type=MapType.CADASTRAL, nominal_scale="1:2880",
                       publication_year=1985),
        )
        text = " ".join(warnings)
        self.assertIn("1:2880", text)
        self.assertIn("kiadási éve nem feltétlenül", text)
        self.assertIn("Gauss–Krüger", text)
        self.assertIn("nem valódi CRS", text)


@unittest.skipUnless(HAS_CRS_BACKEND, "Nincs elérhető CRS-transzformációs háttér.")
class NullModelTest(unittest.TestCase):
    """14.4. Nullmodellteszt."""

    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()
        self.candidates = [
            c for c in self.catalog
            if c.candidate_id in (
                "stg_budapest", "eov", NULL_MODEL_ID, AFFINE_NULL_MODEL_ID
            )
        ]
        self.settings = AnalysisSettings(
            bootstrap_iterations=60, cv_strategy=CvStrategy.SPATIAL_BLOCK,
            ransac_iterations=120,
        )

    def test_null_models_use_declared_fit_models(self) -> None:
        scenario = make_scenario("stg_budapest", n_points=36, extent_m=40000.0, seed=2)
        result = Analyzer(
            scenario.rasters, scenario.gcps, self.candidates, self.settings
        ).run()
        vtn = result.candidate(NULL_MODEL_ID)
        affine = result.candidate(AFFINE_NULL_MODEL_ID)
        self.assertIs(vtn.primary_model, FitModel.SIMILARITY)
        self.assertIs(affine.primary_model, FitModel.AFFINE)

    def test_local_system_wins_and_blocks_historical_output(self) -> None:
        """Helyi affin rendszerből származó pontok: a nullmodell nyer."""
        rng = np.random.default_rng(5)
        # Ismert helyi affin rendszer: EOV-ból nyírással és eltérő skálával
        east = 700000.0 + rng.uniform(-25000, 25000, 60)
        north = 190000.0 + rng.uniform(-25000, 25000, 60)
        pixels = (east - 700000.0) / 0.6 + 0.11 * (north - 190000.0) / 0.6
        lines = -(north - 190000.0) / 0.55
        pixels = pixels - pixels.min() + 50.0
        lines = lines - lines.min() + 50.0
        gcps = [
            GcpPair(
                gcp_id="P{0}".format(i + 1), raster_id="r1",
                pixel=float(pixels[i]), line=float(lines[i]),
                eov_easting=float(east[i]), eov_northing=float(north[i]),
            )
            for i in range(east.size)
        ]
        rasters = [
            RasterInput("r1", "<szintetikus>", int(pixels.max()) + 50,
                        int(lines.max()) + 50, display_name="helyi")
        ]
        result = Analyzer(rasters, gcps, self.candidates, self.settings).run()

        winner = result.winner
        self.assertIsNotNone(winner)
        self.assertTrue(
            winner.is_null_model,
            "A helyi rendszerből származó adatnál a nullmodellnek kell nyernie.",
        )
        self.assertIsNot(result.confidence, Confidence.HIGH)
        self.assertTrue(
            any("nem azonosítható megbízhatóan" in w for w in result.warnings)
        )
        # nincs hamis, nagy bizonyosságú történeti eredmény
        stg = result.candidate("stg_budapest")
        self.assertFalse(stg.auto_export_allowed)

    def test_improvement_over_local_is_reported(self) -> None:
        scenario = make_scenario(
            "stg_budapest", n_points=49, extent_m=150000.0, noise_m=0.3, seed=9
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps, self.candidates, self.settings
        ).run()
        best = result.best
        self.assertTrue(math.isfinite(best.improvement_over_local))
        self.assertGreater(best.improvement_over_local, 0.1)
        vtn = result.candidate(NULL_MODEL_ID)
        self.assertAlmostEqual(vtn.improvement_over_local, 0.0, places=9)
        affine = result.candidate(AFFINE_NULL_MODEL_ID)
        self.assertAlmostEqual(affine.improvement_over_local_affine, 0.0, places=9)

    def test_confidence_uses_similarity_null_model(self) -> None:
        """A bizonyosság a similarity-nullmodellhez viszonyít."""
        from hungarian_cadastral_crs_detector.core.models import CandidateResult
        from hungarian_cadastral_crs_detector.core.scoring import (
            classify_confidence, rank_candidates,
        )

        best = CandidateResult(
            candidate_id="stg_budapest", cv_rmse=1.0, verified=True,
            transform_available=True, bootstrap_win_probability=0.99,
            p95_error=2.0, inlier_ratio=0.95, trend_score=0.1,
        )
        second = CandidateResult(
            candidate_id="eov", cv_rmse=4.0, verified=True,
            transform_available=True, p95_error=8.0, inlier_ratio=0.9,
            trend_score=0.2,
        )
        # A DIAGNOSZTIKAI affin nullmodell jó eredménye önmagában nem ronthatja
        # el a bizonyosságot – csak a similarity-nullmodell számít.
        affine_null = CandidateResult(
            candidate_id=AFFINE_NULL_MODEL_ID, cv_rmse=1.0, is_null_model=True,
            primary_model=FitModel.AFFINE, p95_error=2.0, inlier_ratio=0.95,
            trend_score=0.1,
        )
        similarity_null = CandidateResult(
            candidate_id=NULL_MODEL_ID, cv_rmse=4.0, is_null_model=True,
            primary_model=FitModel.SIMILARITY, p95_error=8.0, inlier_ratio=0.9,
            trend_score=0.2,
        )
        settings = AnalysisSettings()
        ranked = rank_candidates(
            [best, second, affine_null, similarity_null], settings
        )
        confidence, _notes = classify_confidence(
            ranked, settings, coverage_severe=False, cv_stable=True,
            bootstrap_unstable=False,
        )
        self.assertIs(confidence, Confidence.HIGH)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
