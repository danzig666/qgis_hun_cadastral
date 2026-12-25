"""A történeti CRS-ű georeferált raszter átvetítése EOV-ba (EPSG:23700).

Ez **valódi koordináta-transzformáció**, nem CRS-hozzárendelés.  A folyamat:

    szkennelt pixelrács
    -> georeferálás a kiválasztott történeti CRS-ben  (raster_georeference)
    -> történeti CRS -> EOV geodéziai transzformáció  (ez a modul)
    -> EOV GeoTIFF

A köztes történeti CRS-t sosem ugorjuk át.
"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .models import EOV_AUTHID, ExportSettings, PLUGIN_VERSION
from .raster_georeference import (
    RasterOutputError,
    collar_mask_source,
    creation_options,
    gdal_driver_name,
    output_extension,
    resampling_algorithm,
    _apply_progress,
)

__all__ = ["WarpResult", "warp_to_eov", "build_mosaic", "verify_gcp_accuracy"]


@dataclass
class WarpResult:
    output_path: str
    crs_wkt: str
    geotransform: Tuple[float, ...]
    width: int
    height: int
    pixel_size: Tuple[float, float]
    operation_description: str = ""
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "output_path": self.output_path,
            "crs_wkt": self.crs_wkt,
            "geotransform": list(self.geotransform),
            "width": self.width,
            "height": self.height,
            "pixel_size": list(self.pixel_size),
            "operation_description": self.operation_description,
            "warnings": list(self.warnings),
        }


def _eov_srs() -> Any:
    from .gdal_utils import gdal_modules

    _gdal, _ogr, osr = gdal_modules()
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(23700)
    try:
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except Exception:  # pragma: no cover
        pass
    return srs


def warp_to_eov(
    source_path: str,
    output_path: str,
    resampling: str = "bilinear",
    output_format: str = "GTiff",
    compression: str = "DEFLATE",
    pixel_size: Optional[float] = None,
    clip_extent: Optional[Tuple[float, float, float, float]] = None,
    build_overviews: bool = True,
    coordinate_operation: Optional[str] = None,
    feedback: Optional[Any] = None,
    extra_metadata: Optional[Dict[str, str]] = None,
) -> WarpResult:
    """A georeferált történeti CRS-ű raszter átvetítése EPSG:23700-ba."""
    from .gdal_utils import gdal_modules

    gdal, _ogr, _osr = gdal_modules()

    if not os.path.isfile(source_path):
        raise RasterOutputError(
            "A georeferált forrásállomány nem található: {0}".format(source_path)
        )
    source = gdal.Open(source_path, gdal.GA_ReadOnly)
    if source is None:
        raise RasterOutputError(
            "A georeferált forrásállomány nem nyitható meg: {0}".format(source_path)
        )
    if not source.GetProjection():
        raise RasterOutputError(
            "A forrásállománynak nincs CRS-e; előbb georeferálni kell."
        )

    warnings: List[str] = []
    eov = _eov_srs()
    directory = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(directory, exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="hccd_eov_", dir=directory)
    tmp_path = os.path.join(tmp_dir, "out" + output_extension(output_format))
    if gdal_driver_name(output_format) == "VRT":
        # áthelyezéskor elromlanának a relatív hivatkozások
        tmp_path = output_path
        if os.path.isfile(output_path):
            os.remove(output_path)

    options: Dict[str, Any] = {
        "format": gdal_driver_name(output_format),
        "dstSRS": eov.ExportToWkt(),
        "resampleAlg": resampling_algorithm(resampling),
        "creationOptions": creation_options(output_format, compression),
        "multithread": True,
        "errorThreshold": 0.0,
    }
    if pixel_size and pixel_size > 0:
        options["xRes"] = float(pixel_size)
        options["yRes"] = float(pixel_size)
    if clip_extent:
        options["outputBounds"] = tuple(float(v) for v in clip_extent)
    if coordinate_operation:
        options["coordinateOperation"] = coordinate_operation
    warp_source = source
    nodata = None
    for band_index in range(1, source.RasterCount + 1):
        value = source.GetRasterBand(band_index).GetNoDataValue()
        if value is not None:
            nodata = float(value)
            break
    if nodata is not None:
        options["srcNodata"] = nodata
        options["dstNodata"] = nodata
    else:
        warp_source, collar, note = collar_mask_source(source, output_format)
        options.update(collar)
        if note:
            warnings.append(note)
    callback = _apply_progress(feedback)
    if callback is not None:
        options["callback"] = callback

    try:
        result = gdal.Warp(tmp_path, warp_source, **options)
        if result is None:
            raise RasterOutputError("A GDAL warp nem adott vissza adathalmazt.")
        metadata = dict(source.GetMetadata() or {})
        metadata.update(
            {
                "HCCD_OUTPUT_CRS": EOV_AUTHID,
                "HCCD_PLUGIN_VERSION": PLUGIN_VERSION,
                "HCCD_COORDINATE_OPERATION": coordinate_operation
                or "a PROJ által választott művelet",
            }
        )
        if extra_metadata:
            metadata.update({str(k): str(v) for k, v in extra_metadata.items()})
        result.SetMetadata(metadata)
        gt = result.GetGeoTransform()
        width, height = result.RasterXSize, result.RasterYSize
        wkt = result.GetProjection()
        if build_overviews and gdal_driver_name(output_format) == "GTiff":
            result.BuildOverviews("AVERAGE", [2, 4, 8, 16])
        result.FlushCache()
        result = None
        warp_source = None
        source = None
        if tmp_path != output_path:
            shutil.move(tmp_path, output_path)
    except Exception as exc:
        raise RasterOutputError(
            "Az EOV-ba történő átvetítés meghiúsult: {0}".format(exc)
        ) from exc
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return WarpResult(
        output_path=output_path,
        crs_wkt=wkt,
        geotransform=tuple(gt),
        width=int(width),
        height=int(height),
        pixel_size=(abs(float(gt[1])), abs(float(gt[5]))),
        operation_description=coordinate_operation or "PROJ automatikus választás",
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Mozaik
# ---------------------------------------------------------------------------

def build_mosaic(
    inputs: Sequence[str],
    output_path: str,
    output_format: str = "GTiff",
    compression: str = "DEFLATE",
    pixel_size: Optional[float] = None,
    clip_extent: Optional[Tuple[float, float, float, float]] = None,
    priority: Optional[Sequence[str]] = None,
    resampling: str = "bilinear",
    build_overviews: bool = True,
    feedback: Optional[Any] = None,
) -> WarpResult:
    """Közös EOV-mozaik több georeferált EOV-raszterből.

    A ``priority`` sorrend első eleme kerül **legfelülre**; a GDAL VRT-ben a
    később hozzáadott forrás fedi a korábbit, ezért a listát megfordítjuk.
    """
    from .gdal_utils import gdal_modules

    gdal, _ogr, _osr = gdal_modules()

    files = [p for p in inputs if p and os.path.isfile(p)]
    if not files:
        raise RasterOutputError("Nincs érvényes bemeneti állomány a mozaikhoz.")
    if priority:
        order = {name: index for index, name in enumerate(priority)}
        files.sort(key=lambda p: order.get(os.path.basename(p), len(order)), reverse=True)

    directory = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(directory, exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="hccd_mos_", dir=directory)
    is_vrt = gdal_driver_name(output_format) == "VRT"
    # A végleges VRT-t rögtön a helyén kell létrehozni: áthelyezéskor
    # elromlanának a relatív hivatkozásai.
    vrt_path = output_path if is_vrt else os.path.join(tmp_dir, "mosaic.vrt")
    tmp_path = os.path.join(tmp_dir, "out" + output_extension(output_format))
    try:
        vrt_options = gdal.BuildVRTOptions(
            resolution="highest" if not pixel_size else "user",
            xRes=pixel_size, yRes=pixel_size,
            outputBounds=tuple(clip_extent) if clip_extent else None,
            addAlpha=True,
        )
        vrt = gdal.BuildVRT(vrt_path, files, options=vrt_options)
        if vrt is None:
            raise RasterOutputError("A VRT nem hozható létre.")
        vrt.FlushCache()
        if is_vrt:
            vrt = None
            dataset = gdal.Open(output_path)
            gt = dataset.GetGeoTransform()
            return WarpResult(
                output_path=output_path,
                crs_wkt=dataset.GetProjection(),
                geotransform=tuple(gt),
                width=dataset.RasterXSize,
                height=dataset.RasterYSize,
                pixel_size=(abs(gt[1]), abs(gt[5])),
                operation_description="VRT mozaik",
            )
        options: Dict[str, Any] = {
            "format": gdal_driver_name(output_format),
            "creationOptions": creation_options(output_format, compression),
            "resampleAlg": resampling_algorithm(resampling),
            "multithread": True,
        }
        if clip_extent:
            options["outputBounds"] = tuple(float(v) for v in clip_extent)
        if pixel_size:
            options["xRes"] = float(pixel_size)
            options["yRes"] = float(pixel_size)
        callback = _apply_progress(feedback)
        if callback is not None:
            options["callback"] = callback
        result = gdal.Warp(tmp_path, vrt, **options)
        vrt = None
        if result is None:
            raise RasterOutputError("A mozaik warp meghiúsult.")
        gt = result.GetGeoTransform()
        width, height = result.RasterXSize, result.RasterYSize
        wkt = result.GetProjection()
        if build_overviews and gdal_driver_name(output_format) == "GTiff":
            result.BuildOverviews("AVERAGE", [2, 4, 8, 16])
        result.FlushCache()
        result = None
        shutil.move(tmp_path, output_path)
    except Exception as exc:
        raise RasterOutputError("A mozaik készítése meghiúsult: {0}".format(exc)) from exc
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return WarpResult(
        output_path=output_path,
        crs_wkt=wkt,
        geotransform=tuple(gt),
        width=int(width),
        height=int(height),
        pixel_size=(abs(float(gt[1])), abs(float(gt[5]))),
        operation_description="EOV mozaik {0} állományból".format(len(files)),
    )


# ---------------------------------------------------------------------------
# Kimenet-ellenőrzés
# ---------------------------------------------------------------------------

def verify_gcp_accuracy(
    eov_raster_path: str,
    gcps: Sequence[Any],
    source_params: Any,
    source_to_eov: Any,
    output_geotransform: Optional[Sequence[float]] = None,
    output_size: Optional[Tuple[int, int]] = None,
    crs_positions: Optional[Tuple[Sequence[float], Sequence[float]]] = None,
) -> Dict[str, float]:
    """A kontroll- és ellenőrzőpontok független visszamérése a kimeneten.

    A számítás a **forrásraszter** pixel/sor koordinátáiból indul, a
    georeferáláshoz ténylegesen felhasznált ``source_params`` lineáris
    modellel, mert a GCP-k a forrás pixelrácsára vonatkoznak – nem a
    warpolt, északra tájolt kimenet rácsára.

    A lépések:

    1. forrás pixel/sor -> történeti CRS koordináta (``source_params``);
    2. történeti CRS -> EOV (``source_to_eov``);
    3. összevetés a megadott EOV-koordinátákkal.

    Polinomos és TPS kimenetnél nem a lineáris modell érvényes: ilyenkor a
    pontok kimeneti helyzetét (történeti CRS-ben) a ``crs_positions`` adja meg.

    Ha megadja az ``output_geotransform`` és ``output_size`` értékeket, a
    függvény azt is megmondja, hogy a pontok hány százaléka esik ténylegesen
    a kimeneti raszter területére (``inside_ratio``).
    """
    import numpy as np

    xs = []
    ys = []
    for gcp in gcps:
        xs.append(
            source_params.a0 + source_params.a1 * gcp.pixel + source_params.a2 * gcp.line
        )
        ys.append(
            source_params.b0 + source_params.b1 * gcp.pixel + source_params.b2 * gcp.line
        )
    if crs_positions is not None:
        xs, ys = list(crs_positions[0]), list(crs_positions[1])
    ex, en, invalid = source_to_eov.target_to_eov(xs, ys)
    obs_e = np.array([g.eov_easting for g in gcps], dtype=float)
    obs_n = np.array([g.eov_northing for g in gcps], dtype=float)
    good = ~np.asarray(invalid, dtype=bool)
    if not good.any():
        return {"rmse": float("nan"), "max": float("nan"), "count": 0}
    dist = np.hypot(ex[good] - obs_e[good], en[good] - obs_n[good])
    stats: Dict[str, float] = {
        "rmse": float(np.sqrt(np.mean(dist ** 2))),
        "max": float(np.max(dist)),
        "median": float(np.median(dist)),
        "count": int(good.sum()),
        "raster": eov_raster_path,
    }
    if output_geotransform is not None and output_size is not None:
        gt = list(output_geotransform)
        det = gt[1] * gt[5] - gt[2] * gt[4]
        if abs(det) > 1e-18:
            width, height = int(output_size[0]), int(output_size[1])
            dx = np.asarray(xs, dtype=float) - gt[0]
            dy = np.asarray(ys, dtype=float) - gt[3]
            col = (gt[5] * dx - gt[2] * dy) / det
            row = (-gt[4] * dx + gt[1] * dy) / det
            inside = (
                (col >= -0.5) & (col <= width + 0.5)
                & (row >= -0.5) & (row <= height + 0.5)
            )
            stats["inside_ratio"] = float(np.count_nonzero(inside)) / float(len(xs))
    return stats
