"""Raszterkimeneti tesztek (GDAL szükséges).

Ha a GDAL Python API nem érhető el (például önálló, QGIS nélküli
környezetben), a tesztek kihagyásra kerülnek – a matematikai mag tesztjei
így is lefutnak.
"""

from __future__ import annotations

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
    backend_name,
    build_transform,
)
from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog  # noqa: E402
from hungarian_cadastral_crs_detector.core.fitting import fit_similarity  # noqa: E402
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    FitModel,
    RasterInput,
    TransformParams,
    WarpMode,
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


def _write_test_raster(path: str, width: int = 400, height: int = 300) -> RasterInput:
    from osgeo import gdal

    gdal.UseExceptions()
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(path, width, height, 1, gdal.GDT_Byte, ["COMPRESS=DEFLATE"])
    data = np.zeros((height, width), dtype=np.uint8)
    data[::20, :] = 255
    data[:, ::20] = 255
    dataset.GetRasterBand(1).WriteArray(data)
    dataset.GetRasterBand(1).SetNoDataValue(0)
    dataset.FlushCache()
    dataset = None
    return RasterInput(
        raster_id="r1", path=path, width=width, height=height,
        display_name="teszt", band_count=1, nodata_values=(0.0,),
    )


@unittest.skipUnless(HAS_GDAL and HAS_CRS_BACKEND, "GDAL vagy CRS-háttér hiányzik.")
class GeoreferenceOutputTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="hccd_test_")
        self.raster_path = os.path.join(self.folder, "forrás_ékezettel.tif")
        self.raster = _write_test_raster(self.raster_path)
        self.catalog = CrsCatalog.load()
        self.candidate = self.catalog.get("stg_budapest")
        self.transform = build_transform(self.candidate)
        scenario = make_scenario(
            "stg_budapest", n_points=25, extent_m=20000.0, seed=6
        )
        self.gcps = scenario.gcps
        e = [g.eov_easting for g in self.gcps]
        n = [g.eov_northing for g in self.gcps]
        tx, ty, _invalid = self.transform.eov_to_target(e, n)
        pixels = np.linspace(20, self.raster.width - 20, len(self.gcps))
        lines = np.linspace(20, self.raster.height - 20, len(self.gcps))
        # egyszerű, ismert similarity a teszt-raszterhez
        self.params = TransformParams(
            a0=float(tx.mean()) - 200.0 * 40.0, a1=40.0, a2=0.0,
            b0=float(ty.mean()) + 150.0 * 40.0, b1=0.0, b2=-40.0,
            model=FitModel.SIMILARITY,
        )
        self.target_x = tx
        self.target_y = ty

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.folder, ignore_errors=True)

    def test_georeference_writes_north_up_geotiff(self) -> None:
        from osgeo import gdal

        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            georeference_raster,
        )

        output = os.path.join(self.folder, "kimenet_georef.tif")
        result = georeference_raster(
            raster=self.raster, params=self.params,
            target_crs_wkt=self.transform.target_wkt,
            output_path=output, warp_mode=WarpMode.PROJECTION_FAITHFUL,
            resampling="near", candidate_name=self.candidate.name,
            build_overviews=False,
        )
        self.assertTrue(os.path.isfile(output))
        dataset = gdal.Open(output)
        self.assertIsNotNone(dataset)
        gt = dataset.GetGeoTransform()
        # north-up: nincs forgatás, a pixelmagasság negatív
        self.assertAlmostEqual(gt[2], 0.0, places=9)
        self.assertAlmostEqual(gt[4], 0.0, places=9)
        self.assertLess(gt[5], 0.0)
        self.assertGreater(gt[1], 0.0)
        self.assertTrue(dataset.GetProjection())
        metadata = dataset.GetMetadata()
        self.assertEqual(metadata.get("HCCD_FIT_MODEL"), "similarity")
        self.assertIn("HCCD_PLUGIN_VERSION", metadata)
        self.assertEqual(
            dataset.GetRasterBand(1).GetNoDataValue(), 0.0
        )
        self.assertEqual(result.width, dataset.RasterXSize)
        dataset = None

    def test_pixel_size_is_honoured(self) -> None:
        from osgeo import gdal

        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            georeference_raster,
        )

        output = os.path.join(self.folder, "kimenet_50m.tif")
        georeference_raster(
            raster=self.raster, params=self.params,
            target_crs_wkt=self.transform.target_wkt,
            output_path=output, resampling="near", pixel_size=50.0,
            build_overviews=False,
        )
        dataset = gdal.Open(output)
        gt = dataset.GetGeoTransform()
        self.assertAlmostEqual(abs(gt[1]), 50.0, places=6)
        self.assertAlmostEqual(abs(gt[5]), 50.0, places=6)
        dataset = None

    def test_warp_to_eov_produces_eov_raster(self) -> None:
        from osgeo import gdal, osr

        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            georeference_raster,
        )
        from hungarian_cadastral_crs_detector.core.raster_warp import warp_to_eov

        source = os.path.join(self.folder, "src.tif")
        georeference_raster(
            raster=self.raster, params=self.params,
            target_crs_wkt=self.transform.target_wkt,
            output_path=source, resampling="near", build_overviews=False,
        )
        output = os.path.join(self.folder, "kimenet_EOV.tif")
        result = warp_to_eov(source, output, resampling="near", build_overviews=False)
        self.assertTrue(os.path.isfile(output))
        dataset = gdal.Open(output)
        srs = osr.SpatialReference()
        srs.ImportFromWkt(dataset.GetProjection())
        self.assertEqual(srs.GetAuthorityCode(None), "23700")
        gt = dataset.GetGeoTransform()
        self.assertAlmostEqual(gt[2], 0.0, places=9)
        self.assertAlmostEqual(gt[4], 0.0, places=9)
        # az EOV-kiterjedésnek Magyarország értelmezési tartományába kell esnie
        self.assertTrue(400000 < gt[0] < 950000, gt[0])
        self.assertTrue(30000 < gt[3] < 400000, gt[3])
        self.assertIn("HCCD_OUTPUT_CRS", dataset.GetMetadata())
        dataset = None

    def test_missing_crs_source_is_rejected(self) -> None:
        from hungarian_cadastral_crs_detector.core.raster_warp import (
            RasterOutputError,
            warp_to_eov,
        )

        with self.assertRaises(RasterOutputError):
            warp_to_eov(
                self.raster_path, os.path.join(self.folder, "x.tif")
            )

    def test_lossy_compression_is_refused(self) -> None:
        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            RasterOutputError,
            creation_options,
        )

        with self.assertRaises(RasterOutputError):
            creation_options("GTiff", "JPEG")
        options = creation_options("GTiff", "DEFLATE")
        self.assertIn("TILED=YES", options)
        self.assertIn("BIGTIFF=IF_SAFER", options)

    def test_gcp_accuracy_verification(self) -> None:
        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            georeference_raster,
        )
        from hungarian_cadastral_crs_detector.core.raster_warp import verify_gcp_accuracy

        # az illesztőpontokat a valódi modellel képezzük, így a visszamérésnek
        # gyakorlatilag nulla hibát kell adnia
        from hungarian_cadastral_crs_detector.core.fitting import invert_params
        from hungarian_cadastral_crs_detector.core.models import GcpPair

        inverse = invert_params(self.params)
        gcps = []
        for index, (x, y) in enumerate(zip(self.target_x, self.target_y)):
            u = inverse.a0 + inverse.a1 * x + inverse.a2 * y
            v = inverse.b0 + inverse.b1 * x + inverse.b2 * y
            gcps.append(
                GcpPair(
                    gcp_id="P{0}".format(index + 1), raster_id="r1",
                    pixel=float(u), line=float(v),
                    eov_easting=self.gcps[index].eov_easting,
                    eov_northing=self.gcps[index].eov_northing,
                )
            )
        stats = verify_gcp_accuracy("", gcps, self.params, self.transform)
        self.assertEqual(stats["count"], len(gcps))
        self.assertLess(stats["rmse"], 0.01)

    def test_gcp_verification_reports_inside_ratio(self) -> None:
        """A visszamérés a forrás pixelrácsból indul, és jelzi, hány pont esik
        a kimeneti raszter területére."""
        from hungarian_cadastral_crs_detector.core.fitting import invert_params
        from hungarian_cadastral_crs_detector.core.models import GcpPair
        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            georeference_raster,
        )
        from hungarian_cadastral_crs_detector.core.raster_warp import verify_gcp_accuracy

        inverse = invert_params(self.params)
        gcps = []
        for index, (x, y) in enumerate(zip(self.target_x, self.target_y)):
            u = inverse.a0 + inverse.a1 * x + inverse.a2 * y
            v = inverse.b0 + inverse.b1 * x + inverse.b2 * y
            if not (0 <= u <= self.raster.width and 0 <= v <= self.raster.height):
                continue
            gcps.append(
                GcpPair(
                    gcp_id="Q{0}".format(index + 1), raster_id="r1",
                    pixel=float(u), line=float(v),
                    eov_easting=self.gcps[index].eov_easting,
                    eov_northing=self.gcps[index].eov_northing,
                )
            )
        if not gcps:
            self.skipTest("A szintetikus pontok a teszt-raszteren kívülre esnek.")
        output = os.path.join(self.folder, "verify.tif")
        result = georeference_raster(
            raster=self.raster, params=self.params,
            target_crs_wkt=self.transform.target_wkt,
            output_path=output, resampling="near", build_overviews=False,
        )
        stats = verify_gcp_accuracy(
            output, gcps, self.params, self.transform,
            output_geotransform=result.geotransform,
            output_size=(result.width, result.height),
        )
        self.assertLess(stats["rmse"], 0.01)
        self.assertAlmostEqual(stats["inside_ratio"], 1.0, places=6)

    def test_mosaic_from_two_rasters(self) -> None:
        from osgeo import gdal

        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            georeference_raster,
        )
        from hungarian_cadastral_crs_detector.core.raster_warp import (
            build_mosaic,
            warp_to_eov,
        )

        outputs = []
        for index in range(2):
            params = TransformParams(
                a0=self.params.a0 + index * 8000.0, a1=self.params.a1,
                a2=self.params.a2, b0=self.params.b0, b1=self.params.b1,
                b2=self.params.b2, model=FitModel.SIMILARITY,
            )
            source = os.path.join(self.folder, "m{0}.tif".format(index))
            georeference_raster(
                raster=self.raster, params=params,
                target_crs_wkt=self.transform.target_wkt,
                output_path=source, resampling="near", build_overviews=False,
            )
            eov = os.path.join(self.folder, "m{0}_EOV.tif".format(index))
            warp_to_eov(source, eov, resampling="near", build_overviews=False)
            outputs.append(eov)
        mosaic = os.path.join(self.folder, "mozaik.tif")
        result = build_mosaic(outputs, mosaic, build_overviews=False)
        self.assertTrue(os.path.isfile(mosaic))
        dataset = gdal.Open(mosaic)
        self.assertGreater(dataset.RasterXSize, 0)
        dataset = None

    def test_output_size_estimate(self) -> None:
        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            estimate_output_size,
            suggest_pixel_size,
        )

        pixel = suggest_pixel_size(self.raster, self.params, "auto_square")
        self.assertAlmostEqual(pixel, 40.0, places=6)
        width, height, raw = estimate_output_size(self.raster, self.params, pixel)
        self.assertEqual(width, self.raster.width)
        self.assertEqual(height, self.raster.height)
        self.assertGreater(raw, 0)


@unittest.skipUnless(HAS_GDAL, "GDAL nem érhető el.")
class ResamplingTest(unittest.TestCase):
    def test_all_documented_methods_resolve(self) -> None:
        from hungarian_cadastral_crs_detector.core.raster_georeference import (
            RESAMPLING_LABELS_HU,
            resampling_algorithm,
        )

        for key in RESAMPLING_LABELS_HU:
            self.assertIsInstance(resampling_algorithm(key), int)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
