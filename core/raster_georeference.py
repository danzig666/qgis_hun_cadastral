"""A raszter georeferálása a kiválasztott történeti vetületi rendszerben.

Kizárólag a **GDAL Python API**-t használjuk; a plugin soha nem futtat
``gdalwarp``, ``gdal_translate`` vagy ``projinfo`` parancsot, és nem
feltételezi, hogy ezek a ``PATH``-ban szerepelnek.

Az írás mindig ideiglenes fájlon keresztül, atomi módon történik, így
megszakítás vagy hiba esetén nem marad féllkész állomány a végleges néven.
"""

from __future__ import annotations

import datetime
import math
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .fitting import FitError, apply_params
from .models import (
    FitModel,
    GcpPair,
    PLUGIN_VERSION,
    RasterInput,
    TransformParams,
    WarpMode,
)

__all__ = [
    "RasterOutputError",
    "GeoreferenceResult",
    "resampling_algorithm",
    "creation_options",
    "params_to_geotransform",
    "georeference_raster",
    "build_gcp_list",
    "collar_mask_source",
    "warped_gcp_positions",
    "reference_pixel_size",
]


class RasterOutputError(RuntimeError):
    """A raszterkimenet nem készíthető el."""


RESAMPLING_LABELS_HU = {
    "near": "legközelebbi szomszéd – élhű, de lépcsős; vonalas, fekete-fehér "
            "kataszteri térképnél a rajzi tartalom nem mosódik el",
    "bilinear": "bilineáris – simább, szürkeárnyalatos szkennhez ajánlott; "
                "vonalas rajznál enyhén elmossa a vonalakat",
    "cubic": "köbös – simább, de túllövést (halo) okozhat éles vonalak mellett",
    "cubicspline": "köbös spline – legsimább, a rajzi kontraszt csökken",
    "lanczos": "Lanczos – éles, de erős túllövést okozhat szkennelt vonalas rajznál",
}


def resampling_algorithm(name: str) -> int:
    """A GDAL újramintavételezési konstansa név alapján."""
    from .gdal_utils import gdal_modules

    gdal, _ogr, _osr = gdal_modules()
    table = {
        "near": gdal.GRA_NearestNeighbour,
        "nearest": gdal.GRA_NearestNeighbour,
        "bilinear": gdal.GRA_Bilinear,
        "cubic": gdal.GRA_Cubic,
        "cubicspline": gdal.GRA_CubicSpline,
        "lanczos": gdal.GRA_Lanczos,
    }
    key = (name or "bilinear").strip().lower()
    if key not in table:
        raise RasterOutputError(
            "Ismeretlen újramintavételezési módszer: {0}".format(name)
        )
    return table[key]


def creation_options(
    output_format: str = "GTiff",
    compression: str = "DEFLATE",
    tiled: bool = True,
) -> List[str]:
    """Veszteségmentes tömörítés, csempézés, BIGTIFF biztonsági beállítás."""
    fmt = (output_format or "GTiff").upper()
    comp = (compression or "DEFLATE").upper()
    if comp in ("JPEG", "WEBP"):
        raise RasterOutputError(
            "Veszteséges tömörítés ({0}) kataszteri térkép archiválásához nem "
            "engedélyezett.".format(comp)
        )
    options = ["COMPRESS={0}".format(comp), "BIGTIFF=IF_SAFER"]
    if comp in ("DEFLATE", "ZSTD", "LZW"):
        options.append("PREDICTOR=2")
    if tiled:
        options.append("TILED=YES")
    if fmt == "COG":
        return ["COMPRESS={0}".format(comp), "BIGTIFF=IF_SAFER", "OVERVIEWS=AUTO"]
    if fmt == "GPKG":
        return ["TILE_FORMAT=PNG"]
    if fmt == "VRT":
        return []
    return options


def gdal_driver_name(output_format: str) -> str:
    fmt = (output_format or "GTiff").upper()
    return {
        "GTIFF": "GTiff",
        "COG": "COG",
        "GPKG": "GPKG",
        "VRT": "VRT",
    }.get(fmt, "GTiff")


def output_extension(output_format: str) -> str:
    return {
        "GTIFF": ".tif",
        "COG": ".tif",
        "GPKG": ".gpkg",
        "VRT": ".vrt",
    }.get((output_format or "GTiff").upper(), ".tif")


# ---------------------------------------------------------------------------
# Geotranszformáció
# ---------------------------------------------------------------------------

def params_to_geotransform(
    params: TransformParams,
) -> Tuple[float, float, float, float, float, float]:
    """A lineáris modellből GDAL geotranszformáció.

    A GDAL geotranszformáció definíciója::

        X = GT[0] + P * GT[1] + L * GT[2]
        Y = GT[3] + P * GT[4] + L * GT[5]

    ahol ``P`` és ``L`` a pixel **bal felső sarkának** oszlop- és
    sorindexe.  A plugin lineáris modellje pontosan ugyanezt a
    konvenciót használja (lásd ``core.models``), ezért az együtthatók
    közvetlenül átvehetők – nincs félpixeles eltolás.
    """
    return (
        float(params.a0), float(params.a1), float(params.a2),
        float(params.b0), float(params.b1), float(params.b2),
    )


def geotransform_to_params(gt: Sequence[float]) -> TransformParams:
    return TransformParams(
        a0=float(gt[0]), a1=float(gt[1]), a2=float(gt[2]),
        b0=float(gt[3]), b1=float(gt[4]), b2=float(gt[5]),
        model=FitModel.AFFINE,
    )


def build_gcp_list(
    gcps: Sequence[GcpPair],
    target_x: Sequence[float],
    target_y: Sequence[float],
) -> List[Any]:
    """GDAL GCP-lista a jelölt vetület koordinátáival.

    A GDAL ``GCPPixel``/``GCPLine`` a pixel bal felső **sarkától** számít,
    ugyanúgy, ahogy a plugin belső ``pixel``/``line`` értékei.
    """
    from .gdal_utils import gdal_modules

    gdal, _ogr, _osr = gdal_modules()
    out: List[Any] = []
    for index, gcp in enumerate(gcps):
        out.append(
            gdal.GCP(
                float(target_x[index]), float(target_y[index]), 0.0,
                float(gcp.pixel), float(gcp.line),
                str(gcp.name or gcp.gcp_id), str(gcp.gcp_id),
            )
        )
    return out


def _gcp_transformer_options(warp_mode: WarpMode) -> List[str]:
    if warp_mode is WarpMode.POLYNOMIAL2:
        return ["METHOD=GCP_POLYNOMIAL", "MAX_GCP_ORDER=2"]
    return ["METHOD=GCP_TPS"]


def warped_gcp_positions(
    gcps: Sequence[GcpPair],
    target_x: Sequence[float],
    target_y: Sequence[float],
    target_crs_wkt: str,
    warp_mode: WarpMode,
) -> Tuple[List[float], List[float]]:
    """Hová kerülnek az illesztőpontok a polinomos vagy TPS kimeneten.

    A warp a cél -> forrás irányú függvényt használja, amely a másodfokú
    polinomnál nem pontos inverze a forrás -> cél irányúnak, ezért a helyzetet
    iterációval keressük meg.
    """
    from .gdal_utils import gdal_modules

    gdal, _ogr, osr = gdal_modules()
    srs = osr.SpatialReference()
    srs.SetFromUserInput(target_crs_wkt)
    dataset = gdal.GetDriverByName("MEM").Create("", 1, 1, 1)
    dataset.SetGCPs(build_gcp_list(gcps, target_x, target_y), srs.ExportToWkt())
    transformer = gdal.Transformer(dataset, None, _gcp_transformer_options(warp_mode))

    def run(to_source: int, points: np.ndarray) -> np.ndarray:
        out, _ok = transformer.TransformPoints(to_source, points.tolist())
        return np.array([p[:2] for p in out], dtype=float)

    pixels = np.array([[g.pixel, g.line] for g in gcps], dtype=float)
    start = run(0, pixels)
    position = start
    for _ in range(100):
        step = start - run(0, run(1, position))
        position = position + step
        if float(np.max(np.abs(step))) < 1e-4:
            return position[:, 0].tolist(), position[:, 1].tolist()
    raise RasterOutputError(
        "a pontok helyzete a torzított kimeneten nem számítható ki"
    )


# ---------------------------------------------------------------------------
# Eredmény
# ---------------------------------------------------------------------------

@dataclass
class GeoreferenceResult:
    raster_id: str
    output_path: str
    crs_wkt: str
    geotransform: Tuple[float, ...]
    width: int
    height: int
    pixel_size: Tuple[float, float]
    warp_mode: WarpMode
    model: FitModel
    model_reason: str = ""
    rmse: float = float("nan")
    gcp_count: int = 0
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raster_id": self.raster_id,
            "output_path": self.output_path,
            "crs_wkt": self.crs_wkt,
            "geotransform": list(self.geotransform),
            "width": self.width,
            "height": self.height,
            "pixel_size": list(self.pixel_size),
            "warp_mode": self.warp_mode.value,
            "model": self.model.value,
            "model_reason": self.model_reason,
            "rmse": None if not math.isfinite(self.rmse) else self.rmse,
            "gcp_count": self.gcp_count,
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Fő függvény
# ---------------------------------------------------------------------------

def _metadata(
    raster: RasterInput,
    candidate_name: str,
    model: FitModel,
    warp_mode: WarpMode,
    rmse: float,
    gcp_count: int,
    project_reference: str,
    extra: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    meta = {
        "HCCD_PLUGIN": "Hungarian Cadastral CRS Detector",
        "HCCD_PLUGIN_VERSION": PLUGIN_VERSION,
        "HCCD_CREATED": datetime.datetime.now().isoformat(timespec="seconds"),
        "HCCD_SOURCE_RASTER": os.path.basename(raster.path),
        "HCCD_SOURCE_RASTER_ID": raster.raster_id,
        "HCCD_CANDIDATE": candidate_name,
        "HCCD_FIT_MODEL": model.value,
        "HCCD_WARP_MODE": warp_mode.value,
        "HCCD_GCP_COUNT": str(gcp_count),
        "HCCD_RMSE_M": "{0:.4f}".format(rmse) if math.isfinite(rmse) else "",
        "HCCD_ANALYSIS_PROJECT": project_reference,
    }
    if extra:
        meta.update({str(k): str(v) for k, v in extra.items()})
    return meta


def _apply_progress(feedback: Optional[Any]) -> Optional[Any]:
    """GDAL progress callback a Processing/QgsTask visszajelzéshez."""
    if feedback is None:
        return None

    def callback(complete: float, message: str, _data: Any) -> int:
        try:
            feedback.set_progress(float(complete) * 100.0)
            if getattr(feedback, "is_canceled", None) and feedback.is_canceled():
                return 0
        except Exception:  # pragma: no cover
            return 1
        return 1

    return callback


def georeference_raster(
    raster: RasterInput,
    params: Optional[TransformParams],
    target_crs_wkt: str,
    output_path: str,
    warp_mode: WarpMode = WarpMode.PROJECTION_FAITHFUL,
    gcps: Optional[Sequence[GcpPair]] = None,
    target_x: Optional[Sequence[float]] = None,
    target_y: Optional[Sequence[float]] = None,
    resampling: str = "bilinear",
    output_format: str = "GTiff",
    compression: str = "DEFLATE",
    pixel_size: Optional[float] = None,
    build_overviews: bool = True,
    candidate_name: str = "",
    model: FitModel = FitModel.SIMILARITY,
    model_reason: str = "",
    rmse: float = float("nan"),
    project_reference: str = "",
    feedback: Optional[Any] = None,
    extra_metadata: Optional[Dict[str, str]] = None,
) -> GeoreferenceResult:
    """Georeferált, északra tájolt GeoTIFF a kiválasztott történeti CRS-ben.

    *   ``WarpMode.PROJECTION_FAITHFUL``: a ``params`` lineáris modellből
        képzett geotranszformációval, majd északra tájoló warppal.
    *   ``WarpMode.POLYNOMIAL2``: GCP-alapú másodfokú polinomos warp.
    *   ``WarpMode.TPS``: GCP-alapú Thin Plate Spline warp.
    """
    from .gdal_utils import gdal_modules

    gdal, _ogr, osr = gdal_modules()

    if not os.path.isfile(raster.path):
        raise RasterOutputError(
            "A forrásraszter nem található: {0}".format(raster.path)
        )
    source = gdal.Open(raster.path, gdal.GA_ReadOnly)
    if source is None:
        raise RasterOutputError(
            "A forrásraszter nem nyitható meg: {0}".format(raster.path)
        )

    warnings: List[str] = []
    srs = osr.SpatialReference()
    if srs.SetFromUserInput(target_crs_wkt) != 0:
        raise RasterOutputError("A cél-CRS definíciója nem értelmezhető.")
    try:
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except Exception:  # pragma: no cover
        pass
    wkt = srs.ExportToWkt()

    is_vrt = gdal_driver_name(output_format) == "VRT"
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)
    if is_vrt:
        # A VRT kimenet csak hivatkozik a forrására, ezért a köztes
        # adathalmaznak is megmaradó állománynak kell lennie.
        intermediate = gdal.GetDriverByName("VRT").CreateCopy(
            os.path.splitext(os.path.abspath(output_path))[0] + "_forras.vrt",
            source, 0,
        )
    else:
        intermediate = gdal.GetDriverByName("MEM").CreateCopy("", source, 0)
    intermediate.SetProjection(wkt)

    if warp_mode is WarpMode.PROJECTION_FAITHFUL:
        if params is None:
            raise RasterOutputError(
                "A vetülethű módhoz szükség van az illesztett transzformációra."
            )
        intermediate.SetGeoTransform(params_to_geotransform(params))
        transformer_options: List[str] = []
    else:
        if not gcps or target_x is None or target_y is None:
            raise RasterOutputError(
                "A polinomos és a TPS módhoz illesztőpontok szükségesek."
            )
        gcp_list = build_gcp_list(gcps, target_x, target_y)
        intermediate.SetGCPs(gcp_list, wkt)
        # A GCP-k mellől el kell távolítani az esetleges geotranszformációt
        intermediate.SetGeoTransform((0.0, 1.0, 0.0, 0.0, 0.0, 1.0))
        transformer_options = _gcp_transformer_options(warp_mode)
        if warp_mode is WarpMode.POLYNOMIAL2:
            if len(gcp_list) < 6:
                raise RasterOutputError(
                    "A másodfokú polinomos warphoz legalább 6 illesztőpont kell."
                )
            warnings.append(
                "FIGYELEM: másodfokú polinomos, lokálisan korrigált kimenet készül. "
                "Ez már nem tisztán vetülethű átszámítás."
            )
        else:
            warnings.append(
                "FIGYELEM: Thin Plate Spline (gumilemez) kimenet készül. Ez HELYI "
                "DEFORMÁCIÓ, nem vetületi transzformáció, és nem használható "
                "földmérési pontosság bizonyítására."
            )

    if is_vrt:
        intermediate.FlushCache()
    tmp_dir = tempfile.mkdtemp(prefix="hccd_", dir=os.path.dirname(os.path.abspath(output_path)))
    tmp_path = os.path.join(tmp_dir, "out" + output_extension(output_format))
    if is_vrt:
        # áthelyezéskor elromlanának a relatív hivatkozások
        tmp_path = output_path
        if os.path.isfile(output_path):
            os.remove(output_path)

    warp_options = {
        "format": gdal_driver_name(output_format),
        "dstSRS": wkt,
        "resampleAlg": resampling_algorithm(resampling),
        "creationOptions": creation_options(output_format, compression),
        "multithread": True,
        "errorThreshold": 0.0,
    }
    if transformer_options:
        warp_options["transformerOptions"] = transformer_options
    if pixel_size and pixel_size > 0:
        warp_options["xRes"] = float(pixel_size)
        warp_options["yRes"] = float(pixel_size)
        warp_options["targetAlignedPixels"] = False
    nodata = _source_nodata(source)
    if nodata is not None:
        warp_options["srcNodata"] = nodata
        warp_options["dstNodata"] = nodata
    else:
        intermediate, collar, note = collar_mask_source(intermediate, output_format)
        warp_options.update(collar)
        if note:
            warnings.append(note)
    callback = _apply_progress(feedback)
    if callback is not None:
        warp_options["callback"] = callback

    try:
        result = gdal.Warp(tmp_path, intermediate, **warp_options)
        if result is None:
            raise RasterOutputError("A GDAL warp nem adott vissza adathalmazt.")
        result.SetMetadata(
            _metadata(
                raster, candidate_name, model, warp_mode, rmse,
                len(gcps or []), project_reference, extra_metadata,
            )
        )
        gt = result.GetGeoTransform()
        width, height = result.RasterXSize, result.RasterYSize
        out_wkt = result.GetProjection()
        if build_overviews and gdal_driver_name(output_format) == "GTiff":
            result.BuildOverviews("AVERAGE", [2, 4, 8, 16])
        result.FlushCache()
        result = None
        intermediate = None
        source = None
        if tmp_path != output_path:
            shutil.move(tmp_path, output_path)
    except Exception as exc:
        raise RasterOutputError("A georeferálás meghiúsult: {0}".format(exc)) from exc
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return GeoreferenceResult(
        raster_id=raster.raster_id,
        output_path=output_path,
        crs_wkt=out_wkt,
        geotransform=tuple(gt),
        width=int(width),
        height=int(height),
        pixel_size=(abs(float(gt[1])), abs(float(gt[5]))),
        warp_mode=warp_mode,
        model=model,
        model_reason=model_reason,
        rmse=rmse,
        gcp_count=len(gcps or []),
        warnings=warnings,
    )


def _source_nodata(dataset: Any) -> Optional[float]:
    for band_index in range(1, dataset.RasterCount + 1):
        value = dataset.GetRasterBand(band_index).GetNoDataValue()
        if value is not None:
            return float(value)
    return None


def _has_alpha(dataset: Any, gdal: Any) -> bool:
    for band_index in range(1, dataset.RasterCount + 1):
        interp = dataset.GetRasterBand(band_index).GetColorInterpretation()
        if interp == gdal.GCI_AlphaBand:
            return True
    return False


def collar_mask_source(
    dataset: Any, output_format: str
) -> Tuple[Any, Dict[str, Any], str]:
    """NoData nélküli forrás előkészítése, hogy a warp üres sarkai átlátszóak legyenek.

    A sarkokat alfasáv jelöli, nem 0 értékű NoData, mert az a rajz fekete
    vonalait is átlátszóvá tenné.  Lebegőpontos rasztereknél az alfasávot a
    GDAL nem veszi maszknak, ott a rajzban elő nem forduló NaN a NoData.
    A visszatérés ``(adathalmaz, warp-beállítások, figyelmeztetés)``.
    """
    from .gdal_utils import gdal_modules

    gdal, _ogr, _osr = gdal_modules()
    if _has_alpha(dataset, gdal):
        return dataset, {"dstAlpha": True}, ""
    if dataset.GetRasterBand(1).DataType in (gdal.GDT_Float32, gdal.GDT_Float64):
        return dataset, {"dstNodata": float("nan")}, ""
    if gdal_driver_name(output_format) == "GPKG":
        band = dataset.GetRasterBand(1)
        if band.DataType != gdal.GDT_Byte or dataset.RasterCount not in (1, 3):
            return dataset, {}, (
                "Ehhez a rasztertípushoz a GeoPackage nem tud átlátszóságot "
                "tárolni, ezért a kimenet üres sarkai feketék maradnak. "
                "Átlátszó sarkokhoz válasszon GeoTIFF formátumot."
            )
        if band.GetColorTable() is not None:
            # a GeoPackage a színpalettát alfasáv mellett nem őrzi meg
            dataset = gdal.Translate("", dataset, format="MEM", rgbExpand="rgba")
    return dataset, {"dstAlpha": True}, ""


def estimate_ground_resolution(
    raster: RasterInput, params: TransformParams
) -> float:
    """A becsült terepi felbontás (méter/pixel) az illesztett modellből."""
    from .fitting import decompose_linear

    decomposition = decompose_linear(params)
    return float(0.5 * (decomposition.scale_major + decomposition.scale_minor))


def reference_pixel_size(path: Optional[str]) -> float:
    """A referenciaraszter pixelmérete méterben."""
    from .gdal_utils import gdal_modules

    gdal, _ogr, osr = gdal_modules()
    if not path:
        raise RasterOutputError(
            "A „referenciaraszter pixelmérete” felbontáshoz válasszon "
            "referenciarasztert."
        )
    try:
        dataset = gdal.Open(path, gdal.GA_ReadOnly)
    except RuntimeError as exc:
        raise RasterOutputError(
            "A referenciaraszter nem nyitható meg: {0}".format(exc)
        ) from exc
    gt = dataset.GetGeoTransform(can_return_null=True)
    size = math.hypot(gt[1], gt[4]) if gt else 0.0
    if dataset.GetProjection():
        srs = osr.SpatialReference()
        srs.ImportFromWkt(dataset.GetProjection())
        size = 0.0 if srs.IsGeographic() else size * srs.GetLinearUnits()
    # 1 mm alatt a raszter fokban van megadva, csak a CRS-e hiányzik
    if not math.isfinite(size) or size < 0.001:
        raise RasterOutputError(
            "A referenciaraszternek nincs méterben értelmezhető pixelmérete: "
            "{0}".format(path)
        )
    return float(size)


def suggest_pixel_size(
    raster: RasterInput,
    params: TransformParams,
    mode: str = "auto_square",
    manual: Optional[float] = None,
    reference_pixel_size: Optional[float] = None,
) -> Optional[float]:
    """A kimeneti pixelméret meghatározása a választott mód szerint."""
    if mode == "manual":
        if not manual or manual <= 0:
            raise RasterOutputError("Kézi pixelméret módban pozitív értéket adjon meg.")
        return float(manual)
    if mode == "reference":
        if not reference_pixel_size or reference_pixel_size <= 0:
            raise RasterOutputError(
                "A referenciaraszter pixelmérete nem határozható meg."
            )
        return float(reference_pixel_size)
    if mode == "keep":
        return None
    return estimate_ground_resolution(raster, params)


def estimate_output_size(
    raster: RasterInput, params: TransformParams, pixel_size: Optional[float]
) -> Tuple[int, int, float]:
    """A várható kimeneti méret és nyers fájlméret becslése (byte).

    A visszatérés ``(szélesség, magasság, becsült_byte)``.
    """
    corners = [
        (0.0, 0.0),
        (float(raster.width), 0.0),
        (0.0, float(raster.height)),
        (float(raster.width), float(raster.height)),
    ]
    xs, ys = apply_params(
        params, [c[0] for c in corners], [c[1] for c in corners]
    )
    width_m = float(np.max(xs) - np.min(xs))
    height_m = float(np.max(ys) - np.min(ys))
    size = pixel_size or estimate_ground_resolution(raster, params)
    if size <= 0:
        raise RasterOutputError("A becsült pixelméret nem pozitív.")
    width = int(math.ceil(width_m / size))
    height = int(math.ceil(height_m / size))
    bands = max(1, raster.band_count)
    raw_bytes = float(width) * float(height) * bands
    return width, height, raw_bytes
