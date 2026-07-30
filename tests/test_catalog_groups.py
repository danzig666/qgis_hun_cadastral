"""Katalógus- és típusbiztonsági tesztek a séma 2. verziójához.

Lefedi a promptkiegészítés 14.1. és 14.2. pontját.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.crs_catalog import (  # noqa: E402
    LEGACY_ID_MAP,
    CrsCatalog,
    default_catalog_path,
    migrate_candidate_id,
    validate_catalog_dict,
)
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    AFFINE_NULL_MODEL_ID,
    CATALOG_SCHEMA_VERSION,
    CandidateCategory,
    CandidateType,
    CrsCandidate,
    NULL_MODEL_ID,
)

REQUIRED_IDS = (
    "stg_budapest",
    "her",
    "hkr",
    "hdr",
    "bov_budapest",
    "eov",
    "vtn_local",
    "etrs89_utm33n",
    "etrs89_utm34n",
    "wgs84_utm33n",
    "wgs84_utm34n",
)

GAUSS_KRUGER_IDS = (
    "gk_s42_83_zone3",
    "gk_s42_83_zone4",
    "gk_s42_58_zone3",
    "gk_s42_58_zone4",
)


class CatalogContentTest(unittest.TestCase):
    """14.1. Katalógusteszt."""

    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()

    def test_schema_version_is_two(self) -> None:
        with open(default_catalog_path(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(data.get("schema_version"), CATALOG_SCHEMA_VERSION)
        self.assertEqual(validate_catalog_dict(data), [])

    def test_all_required_systems_are_present(self) -> None:
        for candidate_id in REQUIRED_IDS:
            with self.subTest(candidate_id=candidate_id):
                self.assertIsNotNone(
                    self.catalog.get(candidate_id),
                    "Hiányzó jelölt: {0}".format(candidate_id),
                )

    def test_gauss_kruger_entries_are_per_zone(self) -> None:
        """Nincs értelmezhetetlen „általános Gauss–Krüger” jelölt."""
        found = [self.catalog.get(i) for i in GAUSS_KRUGER_IDS]
        self.assertTrue(all(c is not None for c in found))
        for candidate in found:
            self.assertTrue(candidate.verified, candidate.candidate_id)
            self.assertIn("zóna", candidate.name_hu)
            self.assertIs(candidate.category, CandidateCategory.TOPOGRAPHIC_MILITARY)
            self.assertFalse(candidate.enabled_by_default)
        for candidate in self.catalog:
            self.assertNotEqual(
                candidate.name_hu.strip().lower(), "gauss-krüger",
                "Általános, zóna nélküli Gauss–Krüger jelölt nem megengedett.",
            )

    def test_short_names_are_present_for_main_systems(self) -> None:
        expected = {
            "stg_budapest": "STG",
            "her": "HÉR",
            "hkr": "HKR",
            "hdr": "HDR",
            "bov_budapest": "BÖV",
            "eov": "EOV",
            "vtn_local": "VTN",
        }
        for candidate_id, short in expected.items():
            self.assertEqual(self.catalog.get(candidate_id).short_name, short)

    def test_categories_cover_all_required_groups(self) -> None:
        categories = set(self.catalog.categories())
        for required in (
            CandidateCategory.HUNGARIAN_CADASTRAL,
            CandidateCategory.BUDAPEST_LOCAL,
            CandidateCategory.LOCAL_UNKNOWN,
            CandidateCategory.TOPOGRAPHIC_MILITARY,
            CandidateCategory.MODERN_UTM,
        ):
            self.assertIn(required, categories)

    def test_grouped_is_ordered_and_complete(self) -> None:
        grouped = self.catalog.grouped()
        orders = [category.order for category, _items in grouped]
        self.assertEqual(orders, sorted(orders))
        total = sum(len(items) for _category, items in grouped)
        self.assertEqual(total, len(self.catalog))

    def test_cadastral_defaults_are_enabled(self) -> None:
        for candidate_id in ("stg_budapest", "her", "hkr", "hdr", "eov", "vtn_local"):
            self.assertTrue(
                self.catalog.get(candidate_id).enabled_by_default, candidate_id
            )

    def test_optional_groups_are_disabled_by_default(self) -> None:
        for candidate in self.catalog:
            if candidate.category.is_optional_group:
                self.assertFalse(
                    candidate.enabled_by_default, candidate.candidate_id
                )

    def test_bov_is_disabled_outside_budapest_by_default(self) -> None:
        bov = self.catalog.get("bov_budapest")
        self.assertFalse(bov.enabled_by_default)
        self.assertIsNotNone(bov.geographic_priority)
        self.assertTrue(bov.geographic_priority.exclusive)
        self.assertTrue(bov.geographic_priority.preferred_area.is_defined)


class TypeSafetyTest(unittest.TestCase):
    """14.2. Típusbiztonsági teszt."""

    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()

    def test_vtn_has_no_fake_crs_definition(self) -> None:
        vtn = self.catalog.get("vtn_local")
        self.assertIs(vtn.candidate_type, CandidateType.LOCAL_NULL_MODEL)
        self.assertEqual(vtn.definition, "")
        self.assertEqual(vtn.definition_type, "NONE")
        self.assertIsNone(vtn.bound_crs_definition)
        self.assertIsNone(vtn.to_eov_operation)
        self.assertTrue(vtn.is_null_model)

    def test_vtn_cannot_be_transformed_with_crs_operation(self) -> None:
        for candidate_id in (NULL_MODEL_ID, AFFINE_NULL_MODEL_ID):
            candidate = self.catalog.get(candidate_id)
            self.assertFalse(candidate.transformable_to_eov, candidate_id)
            self.assertFalse(candidate.can_transform_to_eov, candidate_id)

    def test_two_distinct_null_models_exist(self) -> None:
        primary = self.catalog.null_model()
        affine = self.catalog.affine_null_model()
        self.assertEqual(primary.candidate_id, NULL_MODEL_ID)
        self.assertEqual(affine.candidate_id, AFFINE_NULL_MODEL_ID)
        self.assertEqual(primary.null_model_fit, "similarity")
        self.assertEqual(affine.null_model_fit, "affine")
        self.assertEqual(len(self.catalog.null_models()), 2)

    def test_eov_is_epsg_23700(self) -> None:
        eov = self.catalog.get("eov")
        self.assertTrue(eov.verified)
        self.assertIn("23700", eov.definition)
        self.assertIn("EPSG:23700", eov.aliases)

    def test_stg_and_bov_are_separate_candidates(self) -> None:
        stg = self.catalog.get("stg_budapest")
        bov = self.catalog.get("bov_budapest")
        self.assertIsNotNone(stg)
        self.assertIsNotNone(bov)
        self.assertNotEqual(stg.candidate_id, bov.candidate_id)
        self.assertIsNot(stg.category, bov.category)
        self.assertNotEqual(stg.definition, bov.definition)
        # A BÖV külön háromszögelési hálózaton áll – ez a figyelmeztetésekben
        # is szerepel, hogy a felhasználó ne olvassza össze a kettőt.
        self.assertTrue(
            any("STG" in w or "háromszögelési" in w for w in bov.warnings)
        )
        self.assertTrue(any("BÖV" in w for w in stg.warnings))

    def test_unverified_candidates_cannot_be_auto_exported(self) -> None:
        """Ellenőrizetlen definícióból nincs automatikus export."""
        from hungarian_cadastral_crs_detector.core.export_pipeline import (
            check_confidence_gate,
        )
        from hungarian_cadastral_crs_detector.core.models import (
            AnalysisResult, CandidateResult, Confidence, ExportSettings,
        )

        candidate = self.catalog.get("bov_budapest")
        self.assertFalse(candidate.verified)
        candidate_result = CandidateResult(
            candidate_id=candidate.candidate_id, transform_available=True,
            verified=False, rank=1,
        )
        result = AnalysisResult(confidence=Confidence.HIGH)
        result.candidates = [candidate_result]
        problems = check_confidence_gate(
            result, candidate, candidate_result,
            ExportSettings(approved_unverified=False), manual_override=False,
        )
        self.assertTrue(any("nem ellenőrzött" in p for p in problems))
        problems_ok = check_confidence_gate(
            result, candidate, candidate_result,
            ExportSettings(approved_unverified=True), manual_override=False,
        )
        self.assertFalse(any("nem ellenőrzött" in p for p in problems_ok))

    def test_null_model_definition_is_rejected_by_validator(self) -> None:
        problems = validate_catalog_dict(
            {
                "candidates": [
                    {
                        "id": "hamis", "name_hu": "Hamis nullmodell",
                        "definition_type": "PROJ", "definition": "+proj=merc",
                        "verified": False, "candidate_type": "local_null_model",
                    }
                ]
            }
        )
        self.assertTrue(any("nullmodell" in p for p in problems))

    def test_null_model_transformable_flag_is_rejected(self) -> None:
        problems = validate_catalog_dict(
            {
                "candidates": [
                    {
                        "id": "hamis2", "name_hu": "Hamis", "definition_type": "NONE",
                        "definition": "", "verified": False,
                        "candidate_type": "local_null_model",
                        "transformable_to_eov": True,
                    }
                ]
            }
        )
        self.assertTrue(any("transformable_to_eov" in p for p in problems))


class LegacyIdTest(unittest.TestCase):
    """A séma 1. verziójú azonosítók feloldása."""

    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()

    def test_legacy_ids_resolve(self) -> None:
        for old, new in LEGACY_ID_MAP.items():
            resolved, warning = self.catalog.resolve_id(old)
            self.assertEqual(resolved, new, old)
            self.assertIsNone(warning)
            self.assertIsNotNone(self.catalog.get(resolved))

    def test_ambiguous_budapest_id_is_not_guessed(self) -> None:
        new_id, warning = migrate_candidate_id("budapest_ismeretlen")
        self.assertEqual(new_id, "budapest_ismeretlen")
        self.assertIsNotNone(warning)
        self.assertIn("STG", warning)
        self.assertIn("BÖV", warning)

    def test_lookup_by_short_name_and_alias(self) -> None:
        self.assertEqual(self.catalog.find("STG").candidate_id, "stg_budapest")
        self.assertEqual(self.catalog.find("BOV").candidate_id, "bov_budapest")
        self.assertEqual(self.catalog.find("EPSG:23700").candidate_id, "eov")

    def test_schema_v1_entry_still_loads(self) -> None:
        """A séma 1. verziójú bejegyzés minden új mező nélkül betölthető."""
        candidate = CrsCandidate.from_dict(
            {
                "id": "regi", "name_hu": "Régi bejegyzés",
                "definition_type": "EPSG", "definition": "EPSG:23700",
                "verified": True, "to_eov_pipeline": "+proj=noop",
                "source_reference": "régi forrás",
            }
        )
        self.assertIs(candidate.candidate_type, CandidateType.PROJECTED_CRS)
        self.assertIs(candidate.category, CandidateCategory.HUNGARIAN_CADASTRAL)
        self.assertEqual(candidate.to_eov_operation, "+proj=noop")
        self.assertEqual(candidate.source_references, ("régi forrás",))
        self.assertEqual(candidate.priority, 50)
        self.assertTrue(candidate.transformable_to_eov)

    def test_schema_v1_null_model_entry_still_loads(self) -> None:
        candidate = CrsCandidate.from_dict(
            {
                "id": "regi_null", "name_hu": "Régi nullmodell",
                "definition_type": "NONE", "definition": "",
                "verified": False, "is_null_model": True,
            }
        )
        self.assertIs(candidate.candidate_type, CandidateType.LOCAL_NULL_MODEL)
        self.assertIs(candidate.category, CandidateCategory.LOCAL_UNKNOWN)
        self.assertFalse(candidate.transformable_to_eov)
        self.assertEqual(candidate.null_model_fit, "affine")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
