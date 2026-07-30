"""CRS-katalógus, koordinátatranszformációk és a Gauss-gömb rekonstrukció tesztjei."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.coordinate_ops import (  # noqa: E402
    CrsError,
    backend_name,
    build_transform,
    definition_hash,
    eov_centroid_to_wgs84,
)
from hungarian_cadastral_crs_detector.core.crs_catalog import (  # noqa: E402
    BESSEL_1841,
    CatalogError,
    CrsCatalog,
    GRS67,
    GaussSphere,
    build_reconstructed_candidate,
    default_catalog_path,
    degrees_to_dms,
    dms_to_degrees,
    reconstruct_somerc_lat0,
    validate_catalog_dict,
)
from hungarian_cadastral_crs_detector.core.models import CrsCandidate  # noqa: E402

HAS_CRS_BACKEND = backend_name() != "none"


def _wkt_number(wkt: str, parameter_name: str) -> str:
    """Egy WKT2 PARAMETER numerikus értékének kiolvasása."""
    marker = 'PARAMETER["{0}",'.format(parameter_name)
    start = wkt.index(marker) + len(marker)
    end = start
    while end < len(wkt) and wkt[end] not in ",]":
        end += 1
    return wkt[start:end]


class CatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()

    def test_default_catalog_loads_and_validates(self) -> None:
        self.assertGreaterEqual(len(self.catalog), 5)
        with open(default_catalog_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(validate_catalog_dict(data), [])

    def test_null_model_exists_and_has_no_definition(self) -> None:
        null = self.catalog.null_model()
        self.assertIsNotNone(null)
        self.assertTrue(null.is_null_model)
        self.assertEqual(null.definition, "")

    def test_unverified_candidates_are_marked(self) -> None:
        for candidate in self.catalog:
            if candidate.candidate_id in ("stg_budapest", "stg_budapest_origin",
                                          "her", "hkr", "hdr", "eov"):
                self.assertTrue(candidate.verified, candidate.candidate_id)
            if candidate.candidate_id in ("bov_budapest", "ivanic_cassini",
                                          "marosvasarhely_stereo_600k"):
                self.assertFalse(candidate.verified, candidate.candidate_id)

    def test_cylindric_systems_are_parameterized_from_the_source(self) -> None:
        """HÉR/HKR/HDR: Timár–Molnár–Márta (2003), GK 55(3): 16–21.

        A cikk 18. oldala adja a vetületi középpontok szélességét, a közös
        hosszúságot és azt, hogy a méretarány-tényező 1, a középpont vetületi
        koordinátái pedig (0; 0).
        """
        expected = {
            "her": 48.0 + 42.0 / 60.0 + 56.31789 / 3600.0,
            "hkr": 47.0 + 8.0 / 60.0 + 46.72658 / 3600.0,
            "hdr": 45.0 + 34.0 / 60.0 + 36.58682 / 3600.0,
        }
        lon0 = 19.0 + 2.0 / 60.0 + 56.9441 / 3600.0
        for cid, lat0 in expected.items():
            candidate = self.catalog.get(cid)
            self.assertIsNotNone(candidate)
            self.assertTrue(candidate.verified, cid)
            self.assertTrue(candidate.transformable_to_eov, cid)
            self.assertTrue(candidate.has_definition, cid)
            text = candidate.definition
            self.assertIn("Hotine Oblique Mercator (variant B)", text, cid)
            self.assertIn("Bessel 1841", text, cid)
            self.assertIn(_wkt_number(text, "Latitude of projection centre"), text)
            self.assertAlmostEqual(
                float(_wkt_number(text, "Latitude of projection centre")),
                lat0, places=9, msg=cid,
            )
            self.assertAlmostEqual(
                float(_wkt_number(text, "Longitude of projection centre")),
                lon0, places=9, msg=cid,
            )
            self.assertAlmostEqual(
                float(_wkt_number(text, "Azimuth of initial line")), 90.0, places=9,
                msg=cid,
            )
            self.assertAlmostEqual(
                float(_wkt_number(text, "Scale factor on initial line")), 1.0,
                places=9, msg=cid,
            )
            for name in ("Easting at projection centre", "Northing at projection centre"):
                self.assertAlmostEqual(
                    float(_wkt_number(text, name)), 0.0, places=9, msg=cid
                )

    def test_hotine_false_easting_confirms_the_projection_geometry(self) -> None:
        """A cikk Erdas/Hotine False Easting értékei = -R·π/2.

        Ez a független numerikus ellenőrzés igazolja, hogy a kezdővonal
        azimutja 90°, a gömbsugár pedig a vetületi középpont szélességén vett
        Gauss-féle középsugár – vagyis a rendszer a 'somerc' konstrukció.
        """
        a, inv_f = 6377397.155, 299.1528128
        f = 1.0 / inv_f
        e2 = 2.0 * f - f * f
        published = {
            48.0 + 42.0 / 60.0 + 56.31789 / 3600.0: -10021876.015,
            47.0 + 8.0 / 60.0 + 46.72658 / 3600.0: -10020047.154,
            45.0 + 34.0 / 60.0 + 36.58682 / 3600.0: -10018211.249,
        }
        for lat0_deg, false_easting in published.items():
            sin_phi = math.sin(math.radians(lat0_deg))
            radius = a * math.sqrt(1.0 - e2) / (1.0 - e2 * sin_phi * sin_phi)
            self.assertAlmostEqual(-radius * math.pi / 2.0, false_easting, places=3)

    def test_incomplete_candidates_have_no_invented_parameters(self) -> None:
        """A hiányzó paraméterű rendszerekhez NINCS kitalált definíció."""
        for cid in ("ivanic_cassini",):
            candidate = self.catalog.get(cid)
            self.assertIsNotNone(candidate)
            self.assertEqual(candidate.definition, "")
            self.assertFalse(candidate.verified)
            self.assertFalse(candidate.transformable_to_eov)
            self.assertFalse(candidate.can_transform_to_eov)
            self.assertTrue(candidate.source_references)
            self.assertTrue(candidate.warnings)

    def test_every_candidate_documents_its_sources(self) -> None:
        for candidate in self.catalog:
            if candidate.is_null_model:
                continue
            self.assertTrue(
                candidate.parameter_provenance,
                "Hiányzó forrásmegjelölés: {0}".format(candidate.candidate_id),
            )

    def test_add_remove_enable_and_save(self) -> None:
        catalog = CrsCatalog.load()
        candidate = CrsCandidate(
            candidate_id="teszt", name_hu="Teszt", definition="EPSG:23700",
            definition_type="EPSG",
        )
        catalog.add(candidate)
        self.assertIsNotNone(catalog.get("teszt"))
        with self.assertRaises(CatalogError):
            catalog.add(candidate)
        catalog.set_enabled("teszt", False)
        self.assertNotIn("teszt", catalog.enabled_ids())
        catalog.set_enabled("teszt", True)
        self.assertIn("teszt", catalog.enabled_ids())
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "cat.json")
            catalog.save(path)
            reloaded = CrsCatalog.load(path)
            self.assertIsNotNone(reloaded.get("teszt"))
        self.assertTrue(catalog.remove("teszt"))
        self.assertIsNone(catalog.get("teszt"))

    def test_invalid_catalog_is_rejected(self) -> None:
        problems = validate_catalog_dict({"candidates": [{"name_hu": "x"}]})
        self.assertTrue(problems)
        problems = validate_catalog_dict(
            {"candidates": [{"id": "a", "name_hu": "A", "definition_type": "ZZZ",
                             "definition": "", "verified": False}]}
        )
        self.assertTrue(any("definition_type" in p for p in problems))

    def test_definition_hash_is_stable(self) -> None:
        self.assertEqual(definition_hash("abc"), definition_hash("abc"))
        self.assertNotEqual(definition_hash("abc"), definition_hash("abd"))


class GaussSphereTest(unittest.TestCase):
    """A Gauss-gömb konstrukció ellenőrzése az EOV ismert értékein."""

    def test_eov_sphere_radius_is_reproduced(self) -> None:
        sphere = GaussSphere(a=GRS67[0], inv_f=GRS67[1], phi_n_deg=47.0 + 10.0 / 60.0)
        self.assertAlmostEqual(sphere.radius, 6379743.001, places=2)

    def test_normal_parallel_is_recovered_from_radius(self) -> None:
        phi_n = GaussSphere.solve_normal_parallel(GRS67[0], GRS67[1], 6379743.001)
        self.assertAlmostEqual(phi_n, 47.0 + 10.0 / 60.0, places=6)

    def test_reconstruction_is_marked_unverified(self) -> None:
        # A katalógus HÉR/HKR/HDR bejegyzései már hiteles paraméterezésűek,
        # ezért a rekonstrukciós eszközt egy dokumentált gömbsugarú, de
        # definíció nélküli jelölten ellenőrizzük – ez az eszköz tényleges
        # használati esete.
        base = CrsCandidate(
            candidate_id="ismeretlen_hengervetulet",
            name_hu="Ismeretlen hengervetület",
            reconstruction_hint={
                "gauss_sphere_radius_m": 6378512.966,
                "ellipsoid": "bessel",
                "longitude_of_origin_greenwich_deg": 19.0491511388889,
                "scale_factor": 1.0,
                "false_easting": 0.0,
                "false_northing": 0.0,
            },
        )
        reconstructed = build_reconstructed_candidate(base, 47.0 + 6.0 / 60.0)
        self.assertFalse(reconstructed.verified)
        self.assertFalse(reconstructed.enabled_by_default)
        self.assertIn("REKONSTRUKCIÓ", reconstructed.notes)
        self.assertTrue(reconstructed.definition.startswith("+proj=somerc"))

    def test_reconstruction_requires_documented_sphere(self) -> None:
        candidate = CrsCandidate(candidate_id="x", name_hu="X")
        with self.assertRaises(CatalogError):
            build_reconstructed_candidate(candidate, 47.0)

    def test_reconstruct_returns_diagnostics(self) -> None:
        result = reconstruct_somerc_lat0(47.1, 6378512.966, BESSEL_1841)
        for key in ("normal_parallel_deg", "reconstructed_lat0_deg",
                    "sphere_radius_m", "n", "difference_arcsec"):
            self.assertIn(key, result)
        self.assertAlmostEqual(result["sphere_radius_m"], 6378512.966, places=2)

    def test_dms_conversion_roundtrip(self) -> None:
        self.assertAlmostEqual(dms_to_degrees("47°29'09,6380\""), 47.4860105556, places=9)
        self.assertAlmostEqual(dms_to_degrees("19 03 07.5533"), 19.0520981389, places=9)
        text = degrees_to_dms(47.4860105556)
        self.assertTrue(text.startswith("47°29'"))
        self.assertAlmostEqual(dms_to_degrees(text), 47.4860105556, places=8)


@unittest.skipUnless(HAS_CRS_BACKEND, "Nincs elérhető CRS-transzformációs háttér.")
class TransformTest(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()
        rng = np.random.default_rng(21)
        self.e = 700000.0 + rng.uniform(-40000, 40000, 25)
        self.n = 190000.0 + rng.uniform(-40000, 40000, 25)

    def test_roundtrip_error_is_negligible(self) -> None:
        for cid in ("stg_budapest", "stg_budapest_origin", "eov"):
            candidate = self.catalog.get(cid)
            transform = build_transform(candidate)
            x, y, invalid = transform.eov_to_target(self.e, self.n)
            self.assertFalse(bool(np.any(invalid)), cid)
            back_e, back_n, invalid_back = transform.target_to_eov(x, y)
            self.assertFalse(bool(np.any(invalid_back)), cid)
            error = float(np.max(np.hypot(back_e - self.e, back_n - self.n)))
            self.assertLess(error, 0.01, "{0}: round-trip {1} m".format(cid, error))

    def test_validation_report(self) -> None:
        candidate = self.catalog.get("stg_budapest")
        report = build_transform(candidate).validate(self.e, self.n)
        self.assertTrue(report.usable)
        self.assertTrue(report.area_ok)
        self.assertEqual(report.failed_points, 0)
        self.assertLess(report.roundtrip_error_m, 0.01)

    def test_out_of_area_candidate_is_flagged(self) -> None:
        candidate = self.catalog.get("marosvasarhely_stereo_600k")
        report = build_transform(candidate).validate(self.e, self.n)
        self.assertFalse(report.area_ok)
        self.assertTrue(any("területén kívül" in m for m in report.messages))

    def test_identity_null_model(self) -> None:
        null = self.catalog.null_model()
        transform = build_transform(null)
        x, y, invalid = transform.eov_to_target(self.e, self.n)
        self.assertFalse(bool(np.any(invalid)))
        self.assertTrue(np.allclose(x, self.e))
        self.assertTrue(np.allclose(y, self.n))

    def test_invalid_definition_raises(self) -> None:
        candidate = CrsCandidate(
            candidate_id="x", name_hu="X",
            definition="+proj=nincs_ilyen_vetulet", definition_type="PROJ",
        )
        with self.assertRaises(CrsError):
            build_transform(candidate)

    def test_missing_definition_raises(self) -> None:
        candidate = CrsCandidate(candidate_id="x", name_hu="X", definition="")
        with self.assertRaises(CrsError):
            build_transform(candidate)

    def test_eov_centroid_to_wgs84_is_in_hungary(self) -> None:
        lon, lat = eov_centroid_to_wgs84(self.e, self.n)
        self.assertIsNotNone(lon)
        self.assertTrue(16.0 < lon < 23.0, lon)
        self.assertTrue(45.5 < lat < 48.6, lat)

    def test_budapest_variants_differ_only_by_false_origin(self) -> None:
        a = build_transform(self.catalog.get("stg_budapest"))
        b = build_transform(self.catalog.get("stg_budapest_origin"))
        ax, ay, _ = a.eov_to_target(self.e, self.n)
        bx, by, _ = b.eov_to_target(self.e, self.n)
        self.assertTrue(np.allclose(ax - bx, 500000.0, atol=1e-6))
        self.assertTrue(np.allclose(ay - by, 500000.0, atol=1e-6))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
