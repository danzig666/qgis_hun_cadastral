"""``hungariancadastral:warptoeov`` – georeferált raszter átvetítése EOV-ba."""

from __future__ import annotations

from typing import Any, Dict

from qgis.core import (
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterExtent,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterDestination,
    QgsProcessingParameterRasterLayer,
    QgsProcessingParameterString,
)

from ..core.raster_warp import RasterOutputError, warp_to_eov
from .base_algorithm import (
    FORMAT_CHOICES,
    HccdAlgorithmBase,
    ProcessingFeedbackAdapter,
    RESAMPLING_CHOICES,
)


class WarpToEovAlgorithm(HccdAlgorithmBase):
    """A történeti CRS-ű georeferált raszter valódi átvetítése EPSG:23700-ba."""

    def name(self) -> str:
        return "warptoeov"

    def displayName(self) -> str:  # noqa: N802
        return "Raszter EOV-ba transzformálása"

    def shortHelpString(self) -> str:  # noqa: N802
        return (
            "<p>A már georeferált, történeti vetületi rendszerű rasztert valódi "
            "koordináta-transzformációval átvetíti EOV-ba (EPSG:23700).</p>"
            "<p>Ez <b>nem</b> CRS-hozzárendelés: a pixelrács újramintavételezésre "
            "kerül a történeti dátum és az EOV közötti geodéziai művelettel.</p>"
            "<p>Ha a forrásállománynak nincs CRS-e, az algoritmus hibával leáll: "
            "a köztes történeti CRS nem ugorható át.</p>"
        )

    def initAlgorithm(self, config=None) -> None:  # noqa: N802
        self.addParameter(
            QgsProcessingParameterRasterLayer(
                "INPUT", "Georeferált raszter a történeti CRS-ben"
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "RESAMPLING", "Újramintavételezés", options=RESAMPLING_CHOICES,
                defaultValue=1,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                "PIXEL_SIZE", "Kimeneti pixelméret (m); 0 = automatikus",
                type=QgsProcessingParameterNumber.Double, defaultValue=0.0,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                "COORDINATE_OPERATION",
                "Explicit PROJ-pipeline a történeti CRS -> EOV művelethez "
                "(üresen a PROJ választ)",
                defaultValue="", optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterExtent(
                "CLIP_EXTENT", "Vágási kiterjedés EOV-ban", optional=True
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                "FORMAT", "Kimeneti formátum", options=FORMAT_CHOICES, defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                "OVERVIEWS", "Belső overviews készítése", defaultValue=True
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination("OUTPUT", "EOV raszter")
        )

    def processAlgorithm(  # noqa: N802
        self, parameters: Dict[str, Any], context: Any, feedback: Any
    ) -> Dict[str, Any]:
        adapter = ProcessingFeedbackAdapter(feedback)
        layer = self.parameterAsRasterLayer(parameters, "INPUT", context)
        if layer is None:
            raise QgsProcessingException("A bemeneti raszter nem tölthető be.")
        source_path = layer.source()
        pixel_size = self.parameterAsDouble(parameters, "PIXEL_SIZE", context)
        operation = (
            self.parameterAsString(parameters, "COORDINATE_OPERATION", context) or ""
        ).strip()
        extent = self.parameterAsExtent(parameters, "CLIP_EXTENT", context)
        clip = None
        if extent is not None and not extent.isEmpty():
            clip = (
                extent.xMinimum(), extent.yMinimum(),
                extent.xMaximum(), extent.yMaximum(),
            )
        output_path = self.parameterAsOutputLayer(parameters, "OUTPUT", context)
        try:
            result = warp_to_eov(
                source_path=source_path,
                output_path=output_path,
                resampling=RESAMPLING_CHOICES[
                    self.parameterAsEnum(parameters, "RESAMPLING", context)
                ],
                output_format=FORMAT_CHOICES[
                    self.parameterAsEnum(parameters, "FORMAT", context)
                ],
                pixel_size=pixel_size or None,
                clip_extent=clip,
                build_overviews=self.parameterAsBoolean(parameters, "OVERVIEWS", context),
                coordinate_operation=operation or None,
                feedback=adapter,
            )
        except RasterOutputError as exc:
            raise QgsProcessingException(str(exc)) from exc
        feedback.pushInfo(
            "Alkalmazott koordinátaművelet: {0}".format(result.operation_description)
        )
        return {
            "OUTPUT": result.output_path,
            "WIDTH": result.width,
            "HEIGHT": result.height,
            "PIXEL_SIZE": result.pixel_size[0],
        }
