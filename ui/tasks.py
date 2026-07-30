"""Háttérfeldolgozás ``QgsTask`` segítségével.

Követelmények, amelyeket ez a modul biztosít:

*   folyamatjelző és megszakíthatóság;
*   UI-objektumok **soha** nem módosulnak worker threadből – az eredmény
    jelzésen (signal) keresztül jut vissza a fő szálra;
*   tiszta leállás és ideiglenes fájlok törlése;
*   hiba esetén értelmes napló és felhasználói üzenet.
"""

from __future__ import annotations

import traceback
from typing import Any, Callable, Dict, List, Optional, Sequence

from qgis.core import QgsApplication, QgsTask
from qgis.PyQt import QtCore

from ..compat import log_message
from ..core.analysis import AnalysisCanceled, AnalysisFeedback, Analyzer
from ..core.export_pipeline import ExportOutcome, run_export
from ..core.models import (
    AnalysisResult,
    AnalysisSettings,
    CrsCandidate,
    ExportSettings,
    GcpPair,
    MapContext,
    RasterInput,
)


class _TaskFeedback(AnalysisFeedback):
    """A ``QgsTask`` és az elemzési mag közötti illesztés."""

    def __init__(self, task: QgsTask, emitter: QtCore.QObject) -> None:
        self._task = task
        self._emitter = emitter

    def set_progress(self, percent: float) -> None:
        try:
            self._task.setProgress(max(0.0, min(100.0, float(percent))))
        except Exception:  # pragma: no cover
            pass

    def push_info(self, message: str) -> None:
        self._emitter.messageEmitted.emit(str(message), "Info")

    def push_warning(self, message: str) -> None:
        self._emitter.messageEmitted.emit(str(message), "Warning")

    def is_canceled(self) -> bool:
        return bool(self._task.isCanceled())


class _Emitter(QtCore.QObject):
    messageEmitted = QtCore.pyqtSignal(str, str)


class AnalysisTask(QgsTask):
    """Az elemzés futtatása háttérszálon."""

    def __init__(
        self,
        rasters: Sequence[RasterInput],
        gcps: Sequence[GcpPair],
        candidates: Sequence[CrsCandidate],
        settings: AnalysisSettings,
        transform_context: Optional[Any],
        project_name: str,
        environment: Dict[str, str],
        map_context: Optional[MapContext] = None,
    ) -> None:
        super().__init__("Kataszteri vetületfelismerés", QgsTask.CanCancel)
        self._rasters = list(rasters)
        self._gcps = list(gcps)
        self._candidates = list(candidates)
        self._settings = settings
        self._transform_context = transform_context
        self._project_name = project_name
        self._environment = dict(environment)
        self._map_context = map_context
        self.emitter = _Emitter()
        self.result: Optional[AnalysisResult] = None
        self.analyzer: Optional[Analyzer] = None
        self.error_message: str = ""

    def run(self) -> bool:  # noqa: D401
        try:
            feedback = _TaskFeedback(self, self.emitter)
            self.analyzer = Analyzer(
                rasters=self._rasters, gcps=self._gcps,
                candidates=self._candidates, settings=self._settings,
                transform_context=self._transform_context,
                feedback=feedback, project_name=self._project_name,
                environment=self._environment,
                map_context=self._map_context,
            )
            self.result = self.analyzer.run()
            return not self.isCanceled()
        except AnalysisCanceled:
            self.error_message = "Az elemzés megszakítva."
            return False
        except Exception as exc:  # pragma: no cover - védőháló
            self.error_message = "Az elemzés hibával leállt: {0}".format(exc)
            log_message(self.error_message + "\n" + traceback.format_exc(), "Critical")
            return False

    def cancel(self) -> None:
        self.emitter.messageEmitted.emit("Megszakítás kérve…", "Info")
        super().cancel()


class ExportTask(QgsTask):
    """A georeferálás és az EOV-warp futtatása háttérszálon."""

    def __init__(
        self,
        analyzer: Analyzer,
        result: AnalysisResult,
        candidate: CrsCandidate,
        settings: ExportSettings,
        manual_override: bool,
    ) -> None:
        super().__init__("Georeferálás és EOV-export", QgsTask.CanCancel)
        self._analyzer = analyzer
        self._result = result
        self._candidate = candidate
        self._settings = settings
        self._manual_override = manual_override
        self.emitter = _Emitter()
        self.outcome: Optional[ExportOutcome] = None
        self.error_message: str = ""

    def run(self) -> bool:
        try:
            feedback = _TaskFeedback(self, self.emitter)
            self.outcome = run_export(
                self._analyzer, self._result, self._candidate, self._settings,
                feedback=feedback, manual_override=self._manual_override,
            )
            return not self.isCanceled()
        except Exception as exc:
            self.error_message = "Az export hibával leállt: {0}".format(exc)
            log_message(self.error_message + "\n" + traceback.format_exc(), "Critical")
            return False


def run_task(task: QgsTask) -> None:
    """A feladat beütemezése a QGIS feladatkezelőjébe."""
    QgsApplication.taskManager().addTask(task)
