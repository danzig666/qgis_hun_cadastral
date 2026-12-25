"""Exportmód- és projektmigrációs tesztek.

Lefedi a promptkiegészítés 13. és 14.6. pontját.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.analysis import Analyzer  # noqa: E402
from hungarian_cadastral_crs_detector.core.coordinate_ops import backend_name  # noqa: E402
from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog  # noqa: E402
from hungarian_cadastral_crs_detector.core.export_pipeline import (  # noqa: E402
    check_confidence_gate,
    decide_export_mode,
    run_export,
)
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    AFFINE_NULL_MODEL_ID,
    AnalysisResult,
    AnalysisSettings,
    CandidateResult,
    Confidence,
    ExportMode,
    ExportSettings,
    FitModel,
    GcpPair,
    NULL_MODEL_ID,
    PROJECT_SCHEMA_VERSION,
    RasterInput,
    WarpMode,
)
from hungarian_cadastral_crs_detector.core.project_io import (  # noqa: E402
    Project,
    backup_path_for,
    migrate_project_dict,
)
from hungarian_cadastral_crs_detector.core.raster_georeference import (  # noqa: E402
    RasterOutputError,
    build_gcp_list,
    warped_gcp_positions,
)
from hungarian_cadastral_crs_detector.tests.synthetic_data import make_scenario  # noqa: E402


def _gdal_available() -> bool:
    try:
        from osgeo import gdal  # noqa: F401
    except Exception:
        return False
    return True


HAS_GDAL = _gdal_available()
HAS_CRS_BACKEND = backend_name() != "none"


class ExportModeDecisionTest(unittest.TestCase):
    """A kimeneti stratégia meghatározása (10. pont)."""

    def setUp(self) -> None:
        self.catalog = CrsCatalog.load()

    def test_real_historical_crs_uses_two_step(self) -> None:
        mode, reason = decide_export_mode(self.catalog.get("stg_budapest"))
        self.assertIs(mode, ExportMode.HISTORICAL_TWO_STEP)
        self.assertIn("Kétlépcsős", reason)

    def test_eov_uses_direct_export(self) -> None:
        mode, reason = decide_export_mode(self.catalog.get("eov"))
        self.assertIs(mode, ExportMode.DIRECT_EOV)
        self.assertIn("nem végez felesleges", reason)

    def test_null_models_use_local_gcp_export(self) -> None:
        for candidate_id in (NULL_MODEL_ID, AFFINE_NULL_MODEL_ID):
            mode, reason = decide_export_mode(self.catalog.get(candidate_id))
            self.assertIs(mode, ExportMode.LOCAL_GCP_TO_EOV, candidate_id)
            self.assertIn("GCP-alapú", reason)

    def test_missing_definition_blocks_export(self) -> None:
        for candidate_id in ("ivanic_cassini",):
            mode, _reason = decide_export_mode(self.catalog.get(candidate_id))
            self.assertIs(mode, ExportMode.BLOCKED, candidate_id)

    def test_missing_transform_blocks_export(self) -> None:
        candidate = self.catalog.get("stg_budapest")
        result = CandidateResult(
            candidate_id=candidate.candidate_id, transform_available=False
        )
        mode, reason = decide_export_mode(candidate, result)
        self.assertIs(mode, ExportMode.BLOCKED)
        self.assertIn("koordinátaművelet", reason)

    def test_null_model_gate_allows_projection_faithful_only(self) -> None:
        candidate = self.catalog.get(NULL_MODEL_ID)
        candidate_result = CandidateResult(
            candidate_id=candidate.candidate_id, is_null_model=True
        )
        result = AnalysisResult(confidence=Confidence.UNCERTAIN)
        ok = check_confidence_gate(
            result, candidate, candidate_result,
            ExportSettings(warp_mode=WarpMode.PROJECTION_FAITHFUL),
            manual_override=False,
        )
        self.assertEqual(ok, [])
        blocked = check_confidence_gate(
            result, candidate, candidate_result,
            ExportSettings(warp_mode=WarpMode.TPS), manual_override=False,
        )
        self.assertTrue(blocked)


@unittest.skipUnless(HAS_GDAL and HAS_CRS_BACKEND, "GDAL vagy CRS-háttér hiányzik.")
class ExportExecutionTest(unittest.TestCase):
    """14.6. Exporttesztek – valódi GDAL-kimenettel."""

    def setUp(self) -> None:
        from osgeo import gdal

        gdal.UseExceptions()
        self.folder = tempfile.mkdtemp(prefix="hccd_export_")
        self.catalog = CrsCatalog.load()
        self.scenario = make_scenario(
            "stg_budapest", n_points=49, extent_m=150000.0, noise_m=0.3, seed=17
        )
        path = os.path.join(self.folder, "szelvény.tif")
        source = self.scenario.rasters[0]
        width = min(source.width, 500)
        height = min(source.height, 500)
        dataset = gdal.GetDriverByName("GTiff").Create(
            path, width, height, 1, gdal.GDT_Byte, ["COMPRESS=DEFLATE"]
        )
        data = np.full((height, width), 180, dtype=np.uint8)
        data[::20, :] = 0
        dataset.GetRasterBand(1).WriteArray(data)
        dataset.GetRasterBand(1).SetNoDataValue(0)
        dataset.FlushCache()
        dataset = None
        self.raster = RasterInput(
            source.raster_id, path, source.width, source.height,
            display_name="szelvény", band_count=1, nodata_values=(0.0,),
        )
        self.settings = AnalysisSettings(bootstrap_iterations=40)

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.folder, ignore_errors=True)

    def _analyze(self, candidate_ids):
        candidates = [self.catalog.get(i) for i in candidate_ids]
        analyzer = Analyzer(
            [self.raster], self.scenario.gcps, candidates, self.settings
        )
        return analyzer, analyzer.run()

    def test_historical_winner_produces_two_outputs(self) -> None:
        analyzer, result = self._analyze(["stg_budapest", NULL_MODEL_ID])
        candidate = self.catalog.get("stg_budapest")
        result.selected_candidate_id = candidate.candidate_id
        outcome = run_export(
            analyzer, result, candidate,
            ExportSettings(output_dir=self.folder, resampling="near",
                           build_overviews=False),
            manual_override=True,
        )
        self.assertIs(outcome.export_mode, ExportMode.HISTORICAL_TWO_STEP)
        self.assertEqual(len(outcome.source_crs_outputs), 1)
        self.assertEqual(len(outcome.eov_outputs), 1)
        self.assertIn("_georef_", outcome.source_crs_outputs[0].output_path)
        self.assertTrue(outcome.eov_outputs[0].output_path.endswith("_EOV.tif"))

    def test_cylindric_winner_warps_into_eov(self) -> None:
        """A hiteles paraméterezésű hengervetületekből valóban készül EOV-raszter."""
        for candidate_id in ("her", "hkr", "hdr"):
            analyzer, result = self._analyze([candidate_id, NULL_MODEL_ID])
            candidate = self.catalog.get(candidate_id)
            self.assertTrue(candidate.verified, candidate_id)
            self.assertTrue(candidate.transformable_to_eov, candidate_id)
            result.selected_candidate_id = candidate.candidate_id
            outcome = run_export(
                analyzer, result, candidate,
                ExportSettings(output_dir=self.folder, resampling="near",
                               build_overviews=False),
                manual_override=True,
            )
            self.assertIs(
                outcome.export_mode, ExportMode.HISTORICAL_TWO_STEP, candidate_id
            )
            self.assertEqual(len(outcome.eov_outputs), 1, candidate_id)
            from osgeo import gdal, osr

            dataset = gdal.Open(outcome.eov_outputs[0].output_path)
            self.assertIsNotNone(dataset, candidate_id)
            srs = osr.SpatialReference()
            srs.ImportFromWkt(dataset.GetProjection())
            self.assertEqual(srs.GetAuthorityCode(None), "23700", candidate_id)
            dataset = None

    def test_eov_winner_has_no_double_warp(self) -> None:
        analyzer, result = self._analyze(["eov", NULL_MODEL_ID])
        candidate = self.catalog.get("eov")
        result.selected_candidate_id = candidate.candidate_id
        outcome = run_export(
            analyzer, result, candidate,
            ExportSettings(output_dir=self.folder, resampling="near",
                           build_overviews=False),
            manual_override=True,
        )
        self.assertIs(outcome.export_mode, ExportMode.DIRECT_EOV)
        self.assertEqual(len(outcome.source_crs_outputs), 0)
        self.assertEqual(len(outcome.eov_outputs), 1)
        path = outcome.eov_outputs[0].output_path
        self.assertTrue(path.endswith("_EOV.tif"))
        from osgeo import gdal, osr

        dataset = gdal.Open(path)
        srs = osr.SpatialReference()
        srs.ImportFromWkt(dataset.GetProjection())
        self.assertEqual(srs.GetAuthorityCode(None), "23700")
        dataset = None

    def test_local_null_model_winner_produces_local_export(self) -> None:
        analyzer, result = self._analyze([NULL_MODEL_ID])
        candidate = self.catalog.get(NULL_MODEL_ID)
        result.selected_candidate_id = candidate.candidate_id
        outcome = run_export(
            analyzer, result, candidate,
            ExportSettings(output_dir=self.folder, resampling="near",
                           build_overviews=False),
            manual_override=True,
        )
        self.assertIs(outcome.export_mode, ExportMode.LOCAL_GCP_TO_EOV)
        self.assertEqual(len(outcome.source_crs_outputs), 0)
        self.assertEqual(len(outcome.eov_outputs), 1)
        path = outcome.eov_outputs[0].output_path
        self.assertTrue(
            path.endswith("_local_gcp_to_EOV.tif"),
            "A helyi export fájlneve jelezze a módot: {0}".format(path),
        )
        self.assertIn("nem azonosítható", outcome.output_note)
        from osgeo import gdal, osr

        dataset = gdal.Open(path)
        srs = osr.SpatialReference()
        srs.ImportFromWkt(dataset.GetProjection())
        self.assertEqual(srs.GetAuthorityCode(None), "23700")
        metadata = dataset.GetMetadata()
        self.assertEqual(metadata.get("HCCD_EXPORT_MODE"), "local_gcp_to_eov")
        dataset = None
        # nincs hamis történeti CRS-ű állomány
        produced = os.listdir(self.folder)
        self.assertFalse([p for p in produced if "_georef_" in p])

    def _export(self, candidate_id, **kwargs):
        analyzer, result = self._analyze([candidate_id, NULL_MODEL_ID])
        result.selected_candidate_id = candidate_id
        return run_export(
            analyzer, result, self.catalog.get(candidate_id),
            ExportSettings(output_dir=self.folder, resampling="near",
                           build_overviews=False, **kwargs),
            manual_override=True,
        )

    def test_direct_output_survives_without_source_output(self) -> None:
        """A történeti kimenet kikapcsolása nem törölheti az EOV-kimenetet."""
        for candidate_id in ("eov", NULL_MODEL_ID):
            with self.subTest(candidate_id=candidate_id):
                outcome = self._export(candidate_id, write_source_crs_output=False)
                self.assertEqual(len(outcome.eov_outputs), 1)
                self.assertTrue(os.path.isfile(outcome.eov_outputs[0].output_path))

    def test_vrt_output_is_readable(self) -> None:
        from osgeo import gdal

        for candidate_id in ("stg_budapest", "eov"):
            for source_output in (True, False):
                with self.subTest(candidate_id=candidate_id, source=source_output):
                    outcome = self._export(
                        candidate_id, output_format="VRT",
                        write_source_crs_output=source_output,
                    )
                    dataset = gdal.Open(outcome.eov_outputs[0].output_path)
                    data = dataset.GetRasterBand(1).ReadAsArray()
                    self.assertEqual(int(data.max()), 180)
                    dataset = None

    def test_same_named_rasters_do_not_overwrite_each_other(self) -> None:
        import shutil

        from osgeo import gdal

        copy = os.path.join(self.folder, "masik.tif")
        shutil.copy2(self.raster.path, copy)
        second = RasterInput(
            "raster_masik", copy, self.raster.width, self.raster.height,
            display_name="Szelveny", band_count=1, nodata_values=(0.0,),
        )
        candidate = self.catalog.get("stg_budapest")
        gcps = list(self.scenario.gcps) + [
            GcpPair("M{0}".format(g.gcp_id), "raster_masik", g.pixel, g.line,
                    g.eov_easting, g.eov_northing)
            for g in self.scenario.gcps
        ]
        analyzer = Analyzer([self.raster, second], gcps, [candidate], self.settings)
        result = analyzer.run()
        result.selected_candidate_id = candidate.candidate_id
        for output_format in ("GTiff", "VRT"):
            with self.subTest(output_format=output_format):
                outcome = run_export(
                    analyzer, result, candidate,
                    ExportSettings(output_dir=self.folder, resampling="near",
                                   build_overviews=False, build_mosaic=True,
                                   output_format=output_format),
                    manual_override=True,
                )
                paths = {o.output_path.lower() for o in outcome.eov_outputs}
                self.assertEqual(len(paths), 2)
                extension = os.path.splitext(outcome.eov_outputs[0].output_path)[1]
                self.assertTrue(outcome.mosaic.output_path.endswith(extension))
                dataset = gdal.Open(outcome.mosaic.output_path)
                self.assertGreater(int(dataset.GetRasterBand(1).ReadAsArray().max()), 0)
                dataset = None

    def _two_plain_sheets(self, palette=False):
        """Két, egymás melletti elforgatott szelvény NoData és alfa nélkül.

        Az illesztőpontok helyén fekete (0) négyzet van a 180-as papíron.
        """
        from osgeo import gdal

        scenario = make_scenario(
            "eov", n_points=32, n_rasters=2, extent_m=20000.0,
            scale_m_per_px=60.0, noise_m=0.0,
        )
        rasters = []
        folder = tempfile.mkdtemp(dir=self.folder)
        for raster in scenario.rasters:
            path = os.path.join(folder, raster.raster_id + ".tif")
            data = np.full((raster.height, raster.width), 180, dtype=np.uint8)
            for g in scenario.gcps:
                if g.raster_id == raster.raster_id:
                    row, col = int(g.line), int(g.pixel)
                    data[row - 4:row + 5, col - 4:col + 5] = 0
            dataset = gdal.GetDriverByName("GTiff").Create(
                path, raster.width, raster.height, 1, gdal.GDT_Byte
            )
            if palette:
                table = gdal.ColorTable()
                table.SetColorEntry(0, (10, 20, 30, 255))
                table.SetColorEntry(180, (250, 240, 230, 255))
                dataset.GetRasterBand(1).SetColorTable(table)
            dataset.GetRasterBand(1).WriteArray(data)
            dataset = None
            rasters.append(RasterInput(
                raster.raster_id, path, raster.width, raster.height,
                display_name=raster.raster_id, band_count=1,
            ))
        return rasters, scenario.gcps

    def _export_sheets(self, rasters, gcps, candidate_id="eov", **kwargs):
        candidate = self.catalog.get(candidate_id)
        analyzer = Analyzer(
            rasters, gcps, [candidate], AnalysisSettings(bootstrap_enabled=False)
        )
        result = analyzer.run()
        kwargs.setdefault("resampling", "near")
        return result, run_export(
            analyzer, result, candidate,
            ExportSettings(output_dir=self.folder, build_overviews=False, **kwargs),
            manual_override=True,
        )

    @staticmethod
    def _value_at(path, gcp, band=1):
        from osgeo import gdal

        dataset = gdal.Open(path)
        gt = dataset.GetGeoTransform()
        col = int((gcp.eov_easting - gt[0]) / gt[1])
        row = int((gcp.eov_northing - gt[3]) / gt[5])
        source = dataset.GetRasterBand(band)
        return (
            int(source.ReadAsArray(col, row, 1, 1)[0, 0]),
            int(source.GetMaskBand().ReadAsArray(col, row, 1, 1)[0, 0]),
        )

    def test_empty_corners_are_transparent_but_black_lines_are_not(self) -> None:
        from osgeo import gdal

        for palette in (False, True):
            for output_format in ("GTiff", "GPKG", "VRT"):
                with self.subTest(output_format=output_format, palette=palette):
                    rasters, gcps = self._two_plain_sheets(palette=palette)
                    _result, outcome = self._export_sheets(
                        rasters, gcps, output_format=output_format, build_mosaic=True
                    )
                    for output, raster in zip(outcome.eov_outputs, rasters):
                        dataset = gdal.Open(output.output_path)
                        mask = dataset.GetRasterBand(1).GetMaskBand().ReadAsArray()
                        dataset = None
                        self.assertEqual(int(mask[1, 1]), 0)
                        for g in gcps:
                            if g.raster_id != raster.raster_id:
                                continue
                            value, opaque = self._value_at(output.output_path, g)
                            self.assertEqual(opaque, 255, g.gcp_id)
                            self.assertLess(value, 50, g.gcp_id)

    def test_mosaic_is_not_covered_by_the_neighbours_corner(self) -> None:
        rasters, gcps = self._two_plain_sheets()
        _result, outcome = self._export_sheets(rasters, gcps, build_mosaic=True)
        first, second = [o.output_path for o in outcome.eov_outputs]
        from osgeo import gdal

        dataset = gdal.Open(second)
        gt = dataset.GetGeoTransform()
        mask = dataset.GetRasterBand(1).GetMaskBand().ReadAsArray()
        dataset = None
        checked = 0
        # a második szelvény üres sarkai alatt az első szelvény papírja látszik
        for row, col in np.argwhere(mask == 0)[::97]:
            point = GcpPair(
                "x", "x", 0.0, 0.0,
                gt[0] + (col + 0.5) * gt[1], gt[3] + (row + 0.5) * gt[5],
            )
            try:
                value, opaque = self._value_at(first, point)
            except Exception:
                continue  # az első szelvény kiterjedésén kívül
            if opaque == 255 and value == 180:
                checked += 1
                self.assertNotEqual(
                    self._value_at(outcome.mosaic.output_path, point)[1], 0
                )
        self.assertGreater(checked, 5)

    def test_leftover_manual_pixel_size_is_ignored(self) -> None:
        rasters, gcps = self._two_plain_sheets()
        for mode, expected in (("auto_square", 60.0), ("manual", 150.0)):
            with self.subTest(mode=mode):
                _result, outcome = self._export_sheets(
                    rasters, gcps, build_mosaic=True,
                    resolution_mode=mode, manual_pixel_size=150.0,
                )
                self.assertAlmostEqual(
                    outcome.mosaic.pixel_size[0], expected, delta=0.5
                )

    def test_reference_raster_sets_the_pixel_size(self) -> None:
        from osgeo import gdal, osr

        rasters, gcps = self._two_plain_sheets()

        def reference(epsg, size):
            path = os.path.join(self.folder, "ref_{0}.tif".format(epsg))
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(epsg)
            dataset = gdal.GetDriverByName("GTiff").Create(path, 4, 4, 1)
            dataset.SetProjection(srs.ExportToWkt())
            dataset.SetGeoTransform((19.0, size, 0.0, 47.0, 0.0, -size))
            dataset = None
            return path

        _result, outcome = self._export_sheets(
            rasters, gcps, build_mosaic=True, resolution_mode="reference",
            reference_raster=reference(23700, 75.0),
        )
        for output in outcome.eov_outputs + [outcome.mosaic]:
            self.assertAlmostEqual(output.pixel_size[0], 75.0, places=6)
        # fokban megadott vagy hiányzó referencia nem használható
        for path in (reference(4326, 0.5), None, os.path.join(self.folder, "nincs.tif")):
            with self.assertRaises(RasterOutputError):
                self._export_sheets(
                    rasters, gcps, resolution_mode="reference", reference_raster=path
                )

    def test_affine_null_model_is_exported_with_affine_fit(self) -> None:
        rasters, gcps = self._two_plain_sheets()
        for g in gcps:
            g.pixel *= 1.01
        _result, outcome = self._export_sheets(
            rasters, gcps, candidate_id=AFFINE_NULL_MODEL_ID
        )
        self.assertIs(outcome.model, FitModel.AFFINE)
        for stats in outcome.verification.values():
            self.assertLess(stats["rmse"], 0.5)

    def test_verification_describes_the_warped_output(self) -> None:
        """Hajlított papírnál a polinom és a TPS hibája kisebb a lineárisénál."""
        rasters, gcps = self._two_plain_sheets()
        for g in gcps:
            g.line += 30.0 * (g.pixel / 400.0 - 0.5) ** 2
        errors = {}
        for mode in WarpMode:
            _result, outcome = self._export_sheets(rasters, gcps, warp_mode=mode)
            errors[mode] = max(s["rmse"] for s in outcome.verification.values())
        self.assertGreater(errors[WarpMode.PROJECTION_FAITHFUL], 60.0)
        self.assertLess(errors[WarpMode.POLYNOMIAL2], 1.0)
        self.assertLess(errors[WarpMode.TPS], 0.1)

    def test_warped_positions_lead_back_to_the_gcp_pixels(self) -> None:
        """A számított helyzetből a warp függvénye a pont pixelére mutat vissza."""
        from osgeo import gdal, osr

        rasters, gcps = self._two_plain_sheets()
        gcps = [g for g in gcps if g.raster_id == rasters[0].raster_id]
        for g in gcps:
            g.line += 14.0 * np.sin(g.pixel / 60.0) + 8.0 * np.sin(g.line / 80.0)
        xs = [g.eov_easting for g in gcps]
        ys = [g.eov_northing for g in gcps]
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(23700)
        wkt = srs.ExportToWkt()
        dataset = gdal.GetDriverByName("MEM").Create("", 1, 1, 1)
        dataset.SetGCPs(build_gcp_list(gcps, xs, ys), wkt)
        for mode, options in (
            (WarpMode.POLYNOMIAL2, ["METHOD=GCP_POLYNOMIAL", "MAX_GCP_ORDER=2"]),
            (WarpMode.TPS, ["METHOD=GCP_TPS"]),
        ):
            with self.subTest(mode=mode):
                px, py = warped_gcp_positions(gcps, xs, ys, wkt, mode)
                transformer = gdal.Transformer(dataset, None, options)
                back, _ok = transformer.TransformPoints(1, list(zip(px, py)))
                for g, point in zip(gcps, back):
                    self.assertAlmostEqual(point[0], g.pixel, delta=0.05)
                    self.assertAlmostEqual(point[1], g.line, delta=0.05)

    def test_unverified_candidate_is_not_auto_exported(self) -> None:
        analyzer, result = self._analyze(["bov_budapest", NULL_MODEL_ID])
        candidate = self.catalog.get("bov_budapest")
        self.assertFalse(candidate.verified)
        result.selected_candidate_id = candidate.candidate_id
        with self.assertRaises(Exception) as caught:
            run_export(
                analyzer, result, candidate,
                ExportSettings(output_dir=self.folder, approved_unverified=False),
                manual_override=True,
            )
        self.assertIn("nem ellenőrzött", str(caught.exception))
        # jóváhagyással viszont elkészül
        outcome = run_export(
            analyzer, result, candidate,
            ExportSettings(output_dir=self.folder, resampling="near",
                           build_overviews=False, approved_unverified=True),
            manual_override=True,
        )
        self.assertIs(outcome.export_mode, ExportMode.HISTORICAL_TWO_STEP)


class ProjectMigrationTest(unittest.TestCase):
    """13. Projektfájl-migráció."""

    def _legacy_project(self):
        return {
            "schema": "hccd-project/1",
            "plugin_version": "1.0.0",
            "project_name": "régi projekt",
            "gcp_reference_crs": "EPSG:23700",
            "rasters": [
                {"raster_id": "r1", "path": "a.tif", "width": 100, "height": 200}
            ],
            "gcps": [
                {"gcp_id": "P1", "raster_id": "r1", "pixel": 1.0, "line": 2.0,
                 "eov_easting": 700000.0, "eov_northing": 190000.0}
            ],
            "settings": {"random_seed": 7},
            "export_settings": {"output_dir": "/tmp"},
            "enabled_candidates": [
                "budapest_stereo_500k", "budapest_stereo_origin", "eov_control",
                "her_1908", "hkr_1908", "hdr_1908", "local_affine_null_model",
            ],
            "selected_candidate_id": "budapest_stereo_500k",
            "manual_override": True,
        }

    def test_legacy_ids_are_migrated(self) -> None:
        migrated, warnings = migrate_project_dict(self._legacy_project())
        self.assertEqual(migrated["schema_version"], PROJECT_SCHEMA_VERSION)
        self.assertEqual(
            migrated["enabled_candidates"],
            ["stg_budapest", "stg_budapest_origin", "eov", "her", "hkr", "hdr",
             "local_affine_null_model"],
        )
        self.assertEqual(migrated["selected_candidate_id"], "stg_budapest")
        self.assertTrue(any("migrálva" in w for w in warnings))
        self.assertTrue(
            any("nem értelmezi újra" in w for w in warnings),
            "A migráció jelezze, hogy a régi eredményeket nem értelmezi újra.",
        )

    def test_ambiguous_budapest_id_produces_warning(self) -> None:
        data = self._legacy_project()
        data["enabled_candidates"] = ["budapest_ismeretlen_rendszer"]
        migrated, warnings = migrate_project_dict(data)
        self.assertEqual(
            migrated["enabled_candidates"], ["budapest_ismeretlen_rendszer"]
        )
        self.assertTrue(any("nem állapítható meg egyértelműen" in w for w in warnings))

    def test_already_migrated_project_is_untouched(self) -> None:
        data = self._legacy_project()
        data["schema_version"] = PROJECT_SCHEMA_VERSION
        migrated, warnings = migrate_project_dict(data)
        self.assertEqual(warnings, [])
        self.assertEqual(
            migrated["enabled_candidates"], data["enabled_candidates"]
        )

    def test_legacy_project_file_loads(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "regi.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(self._legacy_project(), handle)
            project = Project.load(path)
            self.assertEqual(project.project_name, "régi projekt")
            self.assertEqual(len(project.rasters), 1)
            self.assertEqual(len(project.gcps), 1)
            self.assertIn("stg_budapest", project.enabled_candidates)
            self.assertEqual(project.selected_candidate_id, "stg_budapest")
            self.assertTrue(project.migration_warnings)
            # a mentés az új sémával történik
            project.save(path)
            with open(path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(saved["schema_version"], PROJECT_SCHEMA_VERSION)
            # és készült biztonsági másolat
            backups = [f for f in os.listdir(folder) if ".backup_" in f]
            self.assertEqual(len(backups), 1)

    def test_backup_path_is_distinct(self) -> None:
        path = backup_path_for("/tmp/projekt.json")
        self.assertTrue(path.endswith(".json"))
        self.assertIn(".backup_", path)
        self.assertNotEqual(path, "/tmp/projekt.json")

    def test_new_project_saves_map_context(self) -> None:
        from hungarian_cadastral_crs_detector.core.models import MapContext, MapType

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "uj.json")
            project = Project(
                project_name="új",
                map_context=MapContext(
                    map_type=MapType.CADASTRAL, nominal_scale="1:2880",
                    original_survey_year=1880, publication_year=1985,
                ),
            )
            project.save(path)
            loaded = Project.load(path)
            self.assertIs(loaded.map_context.map_type, MapType.CADASTRAL)
            self.assertEqual(loaded.map_context.nominal_scale, "1:2880")
            self.assertEqual(loaded.map_context.original_survey_year, 1880)
            self.assertEqual(loaded.map_context.publication_year, 1985)
            self.assertEqual(loaded.migration_warnings, [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
