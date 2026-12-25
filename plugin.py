"""A plugin belépési osztálya (menü, eszköztár, panel, Processing-provider)."""

from __future__ import annotations

import os
import sys
from typing import Optional

from qgis.PyQt import QtCore, QtGui, QtWidgets

from .compat import (
    WA_DeleteOnClose,
    check_minimum_version,
    log_message,
    message_bar_level,
)
from .core.models import PLUGIN_VERSION

MENU_TITLE = "&Kataszteri vetületfelismerő"


class HungarianCadastralCrsDetector:
    """A QGIS által példányosított plugin osztály."""

    def __init__(self, iface) -> None:
        self.iface = iface
        self.plugin_dir = os.path.dirname(os.path.abspath(__file__))
        self.actions = []
        self.dock = None
        self.provider = None
        self._translator: Optional[QtCore.QTranslator] = None

    # -- életciklus -------------------------------------------------------
    def initGui(self) -> None:  # noqa: N802 (QGIS API)
        self._install_translator()
        warning = check_minimum_version()
        if warning:
            log_message(warning, "Warning")
            try:
                self.iface.messageBar().pushMessage(
                    "Kataszteri vetületfelismerő", warning,
                    level=message_bar_level("Warning"), duration=10,
                )
            except Exception:  # pragma: no cover
                pass

        icon = QtGui.QIcon(os.path.join(self.plugin_dir, "icons", "icon.svg"))
        action = QtWidgets.QAction(icon, "Kataszteri vetületfelismerő", self.iface.mainWindow())
        action.setToolTip(
            "Régi magyar kataszteri térképek vetületének felismerése és "
            "georeferálása EOV-illesztőpontok alapján"
        )
        action.setCheckable(True)
        action.triggered.connect(self.toggle_dock)
        self.iface.addPluginToRasterMenu(MENU_TITLE, action)
        self.iface.addToolBarIcon(action)
        self.actions.append(action)
        self.main_action = action

        help_action = QtWidgets.QAction("Súgó és korlátozások", self.iface.mainWindow())
        help_action.triggered.connect(self.show_help)
        self.iface.addPluginToRasterMenu(MENU_TITLE, help_action)
        self.actions.append(help_action)

        self.init_processing()

    def init_processing(self) -> None:
        try:
            from qgis.core import QgsApplication

            from .processing.provider import HccdProvider

            self.provider = HccdProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)
        except Exception as exc:  # pragma: no cover - Processing hiánya
            log_message(
                "A Processing-provider nem regisztrálható: {0}".format(exc), "Warning"
            )
            self.provider = None

    def unload(self) -> None:
        for action in self.actions:
            try:
                self.iface.removePluginRasterMenu(MENU_TITLE, action)
                self.iface.removeToolBarIcon(action)
            except Exception:  # pragma: no cover
                pass
        self.actions = []
        if self.dock is not None:
            try:
                self.dock.shutdown()
                self.iface.removeDockWidget(self.dock)
                self.dock.close()
                self.dock.deleteLater()
            except Exception:  # pragma: no cover
                pass
            self.dock = None
        if self.provider is not None:
            try:
                from qgis.core import QgsApplication

                QgsApplication.processingRegistry().removeProvider(self.provider)
            except Exception:  # pragma: no cover
                pass
            self.provider = None
        if self._translator is not None:
            try:
                QtCore.QCoreApplication.removeTranslator(self._translator)
            except Exception:  # pragma: no cover
                pass
            self._translator = None

    # -- panel ------------------------------------------------------------
    def toggle_dock(self, checked: bool) -> None:
        if checked:
            self.show_dock()
        elif self.dock is not None:
            self.dock.hide()

    def show_dock(self) -> None:
        if self.dock is None:
            from .ui.dock_widget import HccdDockWidget

            self.dock = HccdDockWidget(self.iface, self.iface.mainWindow())
            self.dock.setAttribute(WA_DeleteOnClose, False)
            self.iface.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
            self.dock.visibilityChanged.connect(self._on_dock_visibility)
        self.dock.show()
        self.dock.raise_()

    def _on_dock_visibility(self, visible: bool) -> None:
        if hasattr(self, "main_action"):
            self.main_action.setChecked(bool(visible))

    # -- súgó -------------------------------------------------------------
    def show_help(self) -> None:
        guide = os.path.join(self.plugin_dir, "USER_GUIDE_HU.md")
        text = (
            "<h3>Kataszteri vetületfelismerő {0}</h3>"
            "<p>A plugin régi, szkennelt magyar kataszteri térképek valószínű "
            "eredeti vetületét határozza meg EOV-koordinátájú illesztőpontok "
            "statisztikai kiértékelésével, majd georeferálja és EOV-ba vetíti a "
            "rasztert.</p>"
            "<p><b>Fontos korlátozások:</b></p>"
            "<ul>"
            "<li>A legkisebb matematikai hiba nem automatikusan történeti "
            "bizonyíték.</li>"
            "<li>Egyetlen, néhány km kiterjedésű 1:2880-as szelvényen a "
            "jelöltek jellemzően <b>nem</b> különíthetők el; ilyenkor a plugin "
            "„nem dönthető el egyértelműen” eredményt ad. Megbízható "
            "megkülönböztetéshez több szelvényt átfogó, több tíz kilométeres "
            "kiterjedés kell.</li>"
            "<li>Hibás történeti CRS-definíció jó illesztés mellett is hibás "
            "transzformációt ad.</li>"
            "<li>TPS-sel szinte bármely térkép ráhúzható a referenciaadatra, "
            "ezért TPS nem használható vetületazonosításra.</li>"
            "<li>A plugin nem helyettesíti a földmérési vagy "
            "ingatlan-nyilvántartási hitelesítést.</li>"
            "</ul>"
            "<p>Részletes magyar használati útmutató: <code>{1}</code></p>"
        ).format(PLUGIN_VERSION, guide)
        box = QtWidgets.QMessageBox(self.iface.mainWindow())
        box.setWindowTitle("Kataszteri vetületfelismerő – súgó")
        box.setTextFormat(QtCore.Qt.TextFormat.RichText)
        box.setText(text)
        box.exec() if hasattr(box, "exec") else box.exec_()

    # -- fordítás ---------------------------------------------------------
    def _install_translator(self) -> None:
        locale = QtCore.QSettings().value("locale/userLocale", "hu")
        if not isinstance(locale, str):
            locale = "hu"
        path = os.path.join(
            self.plugin_dir, "i18n", "hccd_{0}.qm".format(locale[:2])
        )
        if not os.path.isfile(path):
            return
        translator = QtCore.QTranslator()
        if translator.load(path):
            QtCore.QCoreApplication.installTranslator(translator)
            self._translator = translator
