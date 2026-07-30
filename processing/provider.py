"""Processing-provider a Kataszteri vetületfelismerőhöz."""

from __future__ import annotations

import os

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from ..core.models import PLUGIN_VERSION
from .detect_and_warp_algorithm import DetectAndWarpAlgorithm
from .detect_crs_algorithm import DetectCrsAlgorithm
from .georeference_algorithm import GeoreferenceRasterAlgorithm
from .warp_to_eov_algorithm import WarpToEovAlgorithm

PROVIDER_ID = "hungariancadastral"


class HccdProvider(QgsProcessingProvider):
    """A plugin Processing algoritmusait regisztráló provider."""

    def loadAlgorithms(self) -> None:  # noqa: N802 (QGIS API)
        self.addAlgorithm(DetectCrsAlgorithm())
        self.addAlgorithm(GeoreferenceRasterAlgorithm())
        self.addAlgorithm(WarpToEovAlgorithm())
        self.addAlgorithm(DetectAndWarpAlgorithm())

    def id(self) -> str:
        return PROVIDER_ID

    def name(self) -> str:
        return "Kataszteri vetületfelismerő"

    def longName(self) -> str:  # noqa: N802
        return "Hungarian Cadastral CRS Detector {0}".format(PLUGIN_VERSION)

    def icon(self) -> QIcon:
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "icons", "icon.svg",
        )
        if os.path.isfile(path):
            return QIcon(path)
        return QgsProcessingProvider.icon(self)

    def versionInfo(self) -> str:  # noqa: N802
        return PLUGIN_VERSION

    def supportsNonFileBasedOutput(self) -> bool:  # noqa: N802
        return False
