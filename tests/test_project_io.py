"""Projekt- és illesztőpont-be/kimenet, valamint jelentéskészítés tesztjei."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.analysis import Analyzer  # noqa: E402
from hungarian_cadastral_crs_detector.core.coordinate_ops import backend_name  # noqa: E402
from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog  # noqa: E402
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    AnalysisSettings,
    CrsCandidate,
    ExportSettings,
    GcpPair,
    GcpRole,
    RasterInput,
    WarpMode,
)
from hungarian_cadastral_crs_detector.core.project_io import (  # noqa: E402
    Project,
    ProjectIOError,
    import_gcps,
    read_gcp_csv,
    read_qgis_points_file,
    split_catalog_changes,
    write_gcp_csv,
)
from hungarian_cadastral_crs_detector.core.report import write_reports  # noqa: E402
from hungarian_cadastral_crs_detector.tests.synthetic_data import make_scenario  # noqa: E402

HAS_CRS_BACKEND = backend_name() != "none"


class GcpIoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.gcps = [
            GcpPair("P1", "r1", 10.5, 20.25, 700000.125, 190000.5),
            GcpPair("P2", "r1", 110.5, 220.25, 700100.125, 190200.5,
                    enabled=False, role=GcpRole.CHECK, user_weight=2.5,
                    note="ellenőrző"),
        ]

    def test_csv_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "gcp.csv")
            write_gcp_csv(self.gcps, path)
            loaded, problems = read_gcp_csv(path)
            self.assertEqual(problems, [])
            self.assertEqual(len(loaded), 2)
            for original, restored in zip(self.gcps, loaded):
                self.assertEqual(original.gcp_id, restored.gcp_id)
                self.assertAlmostEqual(original.pixel, restored.pixel, places=6)
                self.assertAlmostEqual(original.line, restored.line, places=6)
                self.assertAlmostEqual(
                    original.eov_easting, restored.eov_easting, places=4
                )
                self.assertEqual(original.enabled, restored.enabled)
                self.assertEqual(original.role, restored.role)
                self.assertAlmostEqual(
                    original.user_weight, restored.user_weight, places=6
                )

    def test_csv_with_hungarian_decimal_comma(self) -> None:
        content = (
            "pixel;line;eov_easting;eov_northing\n"
            "10,5;20,25;700000,125;190000,5\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "hu.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
            loaded, problems = read_gcp_csv(path)
            self.assertEqual(problems, [])
            self.assertAlmostEqual(loaded[0].pixel, 10.5)
            self.assertAlmostEqual(loaded[0].eov_easting, 700000.125)

    def test_tsv_alias_headers(self) -> None:
        content = "col\trow\teast\tnorth\n10\t20\t700000\t190000\n"
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.tsv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
            loaded, problems = import_gcps(path)
            self.assertEqual(problems, [])
            self.assertEqual(len(loaded), 1)

    def test_missing_columns_reported(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "bad.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("a;b\n1;2\n")
            loaded, problems = read_gcp_csv(path)
            self.assertEqual(loaded, [])
            self.assertTrue(problems)

    def test_qgis_points_file(self) -> None:
        content = (
            "#CRS: EPSG:23700\n"
            "mapX,mapY,pixelX,pixelY,enable,dX,dY,residual\n"
            "700000.0,190000.0,100.0,-200.0,1,0,0,0\n"
            "700500.0,190500.0,900.0,-800.0,0,0,0,0\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.points")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
            loaded, problems = import_gcps(path)
            self.assertEqual(problems, [])
            self.assertEqual(len(loaded), 2)
            self.assertAlmostEqual(loaded[0].line, 200.0)
            self.assertTrue(loaded[0].enabled)
            self.assertFalse(loaded[1].enabled)

    def test_unicode_and_long_paths(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            nested = os.path.join(folder, "árvíztűrő", "tükörfúrógép")
            os.makedirs(nested, exist_ok=True)
            path = os.path.join(nested, "illesztőpontok_ékezettel.csv")
            write_gcp_csv(self.gcps, path)
            self.assertTrue(os.path.isfile(path))
            loaded, problems = read_gcp_csv(path)
            self.assertEqual(problems, [])
            self.assertEqual(len(loaded), 2)

    def test_json_import(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"gcps": [g.to_dict() for g in self.gcps]}, handle)
            loaded, problems = import_gcps(path)
            self.assertEqual(len(loaded), 2)

    def test_new_qgis_points_header(self) -> None:
        """Az újabb QGIS sourceX/sourceY oszlopnevet ír a .points fájlba."""
        content = (
            "#CRS: PROJCRS[\"HD72 / EOV\"]\n"
            "mapX,mapY,sourceX,sourceY,enable,dX,dY,residual\n"
            "700000.0,190000.0,100.5,-200.25,1,0,0,0\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "uj.points")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
            loaded, problems = import_gcps(path)
            self.assertEqual(problems, [])
            self.assertEqual(
                [(g.pixel, g.line, g.eov_easting) for g in loaded],
                [(100.5, 200.25, 700000.0)],
            )

    def test_windows_1250_csv(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "excel.csv")
            with open(path, "w", encoding="cp1250") as handle:
                handle.write(
                    "id;pixel;line;easting;northing;note\n"
                    "P1;10,5;20,25;700000;190000;templom, őrtorony\n"
                )
            loaded, problems = import_gcps(path)
            self.assertEqual(problems, [])
            self.assertEqual(loaded[0].note, "templom, őrtorony")

    def test_broken_files_raise_project_io_error(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"gcps": [{"gcp_id": "P1"}]}, handle)
            with self.assertRaises(ProjectIOError):
                import_gcps(path)
            with self.assertRaises(ProjectIOError):
                Project.load(path)
            broken = os.path.join(folder, "nem_gpkg.gpkg")
            with open(broken, "w", encoding="utf-8") as handle:
                handle.write("ez nem GeoPackage")
            with self.assertRaises(ProjectIOError):
                import_gcps(broken)

    def test_geopackage_keeps_status_fields(self) -> None:
        try:
            from osgeo import ogr
        except ImportError:
            self.skipTest("GDAL/OGR nem érhető el.")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "gcp.gpkg")
            source = ogr.GetDriverByName("GPKG").CreateDataSource(path)
            layer = source.CreateLayer("gcp", None, ogr.wkbPoint)
            for name, kind in (
                ("gcp_id", ogr.OFTString), ("pixel", ogr.OFTReal),
                ("line", ogr.OFTReal), ("enabled", ogr.OFTInteger),
                ("role", ogr.OFTString), ("user_weight", ogr.OFTReal),
                ("note", ogr.OFTString),
            ):
                layer.CreateField(ogr.FieldDefn(name, kind))
            for values in (("P1", 0, "check", 2.5, "ő"), ("P2", None, None, None, None)):
                feature = ogr.Feature(layer.GetLayerDefn())
                feature.SetField("gcp_id", values[0])
                feature.SetField("pixel", 10.5)
                feature.SetField("line", 20.25)
                for name, value in zip(
                    ("enabled", "role", "user_weight", "note"), values[1:]
                ):
                    if value is not None:
                        feature.SetField(name, value)
                feature.SetGeometry(ogr.CreateGeometryFromWkt("POINT (700000.125 190000.5)"))
                layer.CreateFeature(feature)
                feature = None
            layer = None
            source = None
            loaded, problems = import_gcps(path)
            self.assertEqual(problems, [])
            first, second = loaded
            self.assertEqual((first.pixel, first.line), (10.5, 20.25))
            self.assertEqual(
                (first.eov_easting, first.eov_northing), (700000.125, 190000.5)
            )
            self.assertFalse(first.enabled)
            self.assertIs(first.role, GcpRole.CHECK)
            self.assertEqual((first.user_weight, first.note), (2.5, "ő"))
            self.assertTrue(second.enabled)
            self.assertEqual(second.user_weight, 1.0)


class ProjectTest(unittest.TestCase):
    def test_project_roundtrip(self) -> None:
        project = Project(
            project_name="teszt",
            rasters=[RasterInput("r1", "a.tif", 100, 200, display_name="A")],
            gcps=[GcpPair("P1", "r1", 1.0, 2.0, 700000.0, 190000.0)],
            settings=AnalysisSettings(bootstrap_iterations=123, random_seed=7),
            export_settings=ExportSettings(
                output_dir="/tmp", warp_mode=WarpMode.POLYNOMIAL2
            ),
            enabled_candidates=["stg_budapest"],
            selected_candidate_id="stg_budapest",
            manual_override=True,
        )
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.json")
            project.save(path)
            loaded = Project.load(path)
        self.assertEqual(loaded.project_name, "teszt")
        self.assertEqual(len(loaded.rasters), 1)
        self.assertEqual(loaded.rasters[0].display_name, "A")
        self.assertEqual(loaded.settings.bootstrap_iterations, 123)
        self.assertEqual(loaded.settings.random_seed, 7)
        self.assertIs(loaded.export_settings.warp_mode, WarpMode.POLYNOMIAL2)
        self.assertEqual(loaded.enabled_candidates, ["stg_budapest"])
        self.assertTrue(loaded.manual_override)

    def test_unknown_schema_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"schema": "valami-mas/9"}, handle)
            with self.assertRaises(ProjectIOError):
                Project.load(path)

    def _catalog_with_changes(self):
        catalog = CrsCatalog.load()
        data = catalog.get("her").to_dict()
        data.update(id="sajat", name_hu="Saját")
        catalog.add(CrsCandidate.from_dict(data))
        data = catalog.get("hkr").to_dict()
        data["to_eov_operation"] = "+proj=noop"
        catalog.add(CrsCandidate.from_dict(data), replace=True)
        return catalog

    def test_user_candidates_are_stored_in_the_project(self) -> None:
        custom, external = split_catalog_changes(self._catalog_with_changes())
        self.assertEqual({c.candidate_id for c in custom}, {"sajat", "hkr"})
        self.assertEqual(external, [])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.json")
            Project(custom_candidates=custom).save(path)
            loaded = Project.load(path)
        self.assertEqual(loaded.custom_candidates, custom)
        self.assertEqual(loaded.load_warnings, [])

    def test_unchanged_catalog_stores_nothing(self) -> None:
        self.assertEqual(split_catalog_changes(CrsCatalog.load()), ([], []))

    def test_external_catalog_is_kept_as_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            catalog = self._catalog_with_changes()
            catalog.save(os.path.join(folder, "katalogus.json"))
            custom, external = split_catalog_changes(catalog)
        self.assertEqual(custom, [])
        self.assertEqual({c.candidate_id for c in external}, {"sajat", "hkr"})

    def test_old_and_damaged_candidate_lists(self) -> None:
        data = Project(project_name="régi").to_dict()
        del data["custom_candidates"], data["catalog_candidates"]
        old = Project.from_dict(data)
        self.assertEqual((old.custom_candidates, old.load_warnings), ([], []))
        data["custom_candidates"] = [{"name_hu": "azonosító nélkül"}]
        damaged = Project.from_dict(data)
        self.assertEqual(damaged.custom_candidates, [])
        self.assertEqual(len(damaged.load_warnings), 1)

    def test_unwritable_target_gives_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            blocker = os.path.join(folder, "fajl")
            with open(blocker, "w", encoding="utf-8") as handle:
                handle.write("x")
            with self.assertRaises(ProjectIOError) as caught:
                Project().save(os.path.join(blocker, "p.json"))
            self.assertIn("nem menthető", str(caught.exception))
            # a cél egy mappa: az ideiglenes fájl sem maradhat ott
            target = os.path.join(folder, "p.json")
            os.mkdir(target)
            with self.assertRaises(ProjectIOError):
                Project().save(target)
            self.assertEqual(sorted(os.listdir(folder)), ["fajl", "p.json"])

    def test_atomic_write_leaves_no_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "p.json")
            Project(project_name="x").save(path)
            self.assertEqual(os.listdir(folder), ["p.json"])


@unittest.skipUnless(HAS_CRS_BACKEND, "Nincs elérhető CRS-transzformációs háttér.")
class ReportTest(unittest.TestCase):
    def test_reports_are_written(self) -> None:
        catalog = CrsCatalog.load()
        candidates = [
            c for c in catalog
            if c.candidate_id in ("stg_budapest", "eov",
                                  "local_affine_null_model")
        ]
        scenario = make_scenario(
            "stg_budapest", n_points=36, extent_m=80000.0, seed=44
        )
        result = Analyzer(
            scenario.rasters, scenario.gcps, candidates,
            AnalysisSettings(bootstrap_iterations=40),
            project_name="teszt", environment={"qgis": "teszt"},
        ).run()
        with tempfile.TemporaryDirectory() as folder:
            bundle = write_reports(result, candidates, folder, base_name="teszt")
            for path in (
                bundle.html_path, bundle.json_path, bundle.ranking_csv_path,
                bundle.gcp_csv_path, bundle.crs_definitions_path, bundle.log_path,
            ):
                self.assertTrue(os.path.isfile(path), path)
                self.assertGreater(os.path.getsize(path), 0, path)
            with open(bundle.html_path, "r", encoding="utf-8") as handle:
                html = handle.read()
            self.assertNotIn("{{", html)
            self.assertIn("<svg", html)
            self.assertIn("Bizonyosság", html)
            self.assertIn("adatminőségi", html.lower())
            with open(bundle.json_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            self.assertEqual(payload["schema"], "hccd-analysis/1")
            self.assertIn("candidates", payload)
            self.assertIn("coverage", payload)
            self.assertIn("bootstrap", payload)
            self.assertTrue(bundle.residual_layer_path)
            self.assertTrue(os.path.isfile(bundle.residual_layer_path))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
