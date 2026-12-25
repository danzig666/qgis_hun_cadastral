"""A plugin dokkolható, nem modális munkafelülete."""

from __future__ import annotations

import math
import os
from dataclasses import replace
from typing import Any, Dict, List, Optional, Sequence

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.gui import QgsProjectionSelectionDialog
from qgis.PyQt import QtCore, QtGui, QtWidgets

from ..compat import (
    Checked,
    DisplayRole,
    Unchecked,
    UserRole,
    environment_info,
    exec_dialog,
    log_message,
    message_bar_level,
)
from ..core.analysis import Analyzer, choose_export_model
from ..core.coordinate_ops import eov_centroid_to_wgs84
from ..core.crs_catalog import (
    CatalogError,
    CrsCatalog,
    build_reconstructed_candidate,
    default_catalog_path,
    dms_to_degrees,
)
from ..core.export_pipeline import (
    check_confidence_gate,
    decide_export_mode,
    run_export,
)
from ..core.models import (
    AnalysisResult,
    AnalysisSettings,
    CandidateCategory,
    Confidence,
    CrsCandidate,
    CvStrategy,
    EOV_AUTHID,
    ExportMode,
    ExportSettings,
    FitModel,
    GcpPair,
    GcpRole,
    MapContext,
    MapType,
    NOMINAL_SCALES,
    PLUGIN_VERSION,
    RasterInput,
    RasterWeighting,
    RobustLoss,
    WarpMode,
    new_id,
    sequential_gcp_id,
)
from ..core.recommendation import (
    build_spatial_context,
    context_warnings,
    evaluate_catalog,
    recommend_candidate_ids,
)
from ..core.project_io import (
    Project,
    ProjectIOError,
    import_gcps,
    split_catalog_changes,
    write_gcp_csv,
)
from ..core.raster_georeference import RESAMPLING_LABELS_HU, estimate_output_size
from ..core.report import write_reports
from ..core.validation import assess_coverage, check_run_preconditions
from .candidate_model import CandidateTreeModel
from .gcp_table_model import GcpFilterProxyModel, GcpTableModel
from .map_tools import EovPointTool, GcpMarkerManager
from .raster_view import RasterViewWidget
from .results_widget import ResultsWidget
from .tasks import AnalysisTask, ExportTask, run_task

WORKFLOW_STEPS = [
    "Raszterek betöltve",
    "Kontrollpontok rögzítve",
    "Ponteloszlás ellenőrizve",
    "Jelöltek kiválasztva",
    "Elemzés elkészült",
    "Vetület kiválasztva",
    "Raszter georeferálva",
    "EOV-kimenet elkészült",
]

STALE_MESSAGE = (
    "Az elemzés óta módosultak az illesztőpontok vagy a raszterek, ezért a "
    "korábbi eredmény nem exportálható. Futtassa újra az elemzést."
)


class HccdDockWidget(QtWidgets.QDockWidget):
    """A teljes munkafelület: hét lap, állapotjelző és folyamatjelző."""

    def __init__(self, iface, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__("Kataszteri vetületfelismerő", parent)
        self.setObjectName("HccdDockWidget")
        self.iface = iface

        self._rasters: List[RasterInput] = []
        self._analysis_result: Optional[AnalysisResult] = None
        self._analyzer: Optional[Analyzer] = None
        self._analysis_inputs: Optional[Any] = None
        self._analysis_task: Optional[AnalysisTask] = None
        self._export_task: Optional[ExportTask] = None
        self._selected_candidate_id: Optional[str] = None
        self._auto_candidate_id: Optional[str] = None
        self._manual_override = False
        self._view_released = False
        self._shut_down = False
        self._pending_pixel: Optional[Sequence[float]] = None
        self._completed_steps = 0
        self._project_path = ""
        self._map_tool: Optional[EovPointTool] = None
        self._previous_map_tool = None
        self._markers = GcpMarkerManager(iface.mapCanvas()) if iface else None

        self.gcp_model = GcpTableModel(self)
        self.gcp_proxy = GcpFilterProxyModel(self)
        self.gcp_proxy.setSourceModel(self.gcp_model)
        try:
            self.catalog = CrsCatalog.load()
        except CatalogError as exc:
            log_message(str(exc), "Critical")
            self.catalog = CrsCatalog([])
        self.candidate_model = CandidateTreeModel(self.catalog, self)

        self._spatial_context = None
        self._build_ui()
        self._connect()
        self._refresh_relevances()
        self._update_state()

    # ------------------------------------------------------------------
    # Felépítés
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        container = QtWidgets.QWidget()
        outer = QtWidgets.QVBoxLayout(container)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(4)

        self.step_label = QtWidgets.QLabel()
        self.step_label.setWordWrap(True)
        self.step_label.setStyleSheet("color:#4b5563;")
        outer.addWidget(self.step_label)

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self._build_rasters_tab(), "1. Raszterek")
        self.tabs.addTab(self._build_gcp_tab(), "2. Illesztőpontok")
        self.tabs.addTab(self._build_candidates_tab(), "3. Jelölt vetületek")
        self.tabs.addTab(self._build_analysis_tab(), "4. Elemzés")
        self.results_widget = ResultsWidget()
        self.tabs.addTab(self.results_widget, "5. Eredmények")
        self.tabs.addTab(self._build_export_tab(), "6. Exportálás")
        self.tabs.addTab(self._build_settings_tab(), "7. Beállítások")
        outer.addWidget(self.tabs, 1)

        bottom = QtWidgets.QHBoxLayout()
        self.progress = QtWidgets.QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.btn_cancel = QtWidgets.QPushButton("Megszakítás")
        self.btn_cancel.setEnabled(False)
        bottom.addWidget(self.progress, 1)
        bottom.addWidget(self.btn_cancel)
        outer.addLayout(bottom)

        self.status_label = QtWidgets.QLabel("Készen áll.")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)

        self.setWidget(container)

    # -- 1. Raszterek ---------------------------------------------------
    def _build_rasters_tab(self) -> QtWidgets.QWidget:
        widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(widget)

        buttons = QtWidgets.QHBoxLayout()
        self.btn_add_raster = QtWidgets.QPushButton("Raszter hozzáadása…")
        self.btn_add_rasters = QtWidgets.QPushButton("Több raszter hozzáadása…")
        self.btn_remove_raster = QtWidgets.QPushButton("Eltávolítás")
        self.btn_rename_raster = QtWidgets.QPushButton("Átnevezés…")
        self.btn_toggle_layer = QtWidgets.QPushButton("Láthatóság a projektben")
        for button in (
            self.btn_add_raster, self.btn_add_rasters, self.btn_remove_raster,
            self.btn_rename_raster, self.btn_toggle_layer,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.raster_table = QtWidgets.QTableWidget(0, 9)
        self.raster_table.setHorizontalHeaderLabels(
            [
                "Név", "Fájl", "Szélesség", "Magasság", "Sávok", "DPI",
                "NoData / alfa", "Közelítő CRS", "Geotranszformáció",
            ]
        )
        self.raster_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.raster_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.raster_table, 1)

        info = QtWidgets.QLabel(
            "A hozzávetőlegesen elhelyezett raszter előzetes georeferálását a "
            "plugin felismeri és megjeleníti, de <b>nem</b> tekinti bizonyítéknak "
            "a vetület azonosításakor, és nem befolyásolja a statisztikai rangsort."
        )
        info.setWordWrap(True)
        info.setTextFormat(QtCore.Qt.TextFormat.RichText)
        layout.addWidget(info)
        return widget

    # -- 2. Illesztőpontok ----------------------------------------------
    def _build_gcp_tab(self) -> QtWidgets.QWidget:
        widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(widget)

        tools = QtWidgets.QHBoxLayout()
        self.btn_new_pair = QtWidgets.QPushButton("Új pontpár")
        self.btn_new_pair.setCheckable(True)
        self.btn_manual_pair = QtWidgets.QPushButton("Kézi koordinátabevitel…")
        self.btn_undo = QtWidgets.QPushButton("Visszavonás")
        self.btn_delete_point = QtWidgets.QPushButton("Pont törlése")
        self.btn_toggle_points = QtWidgets.QPushButton("Kijelöltek ki-/bekapcsolása")
        self.btn_import_gcp = QtWidgets.QPushButton("Import…")
        self.btn_export_gcp = QtWidgets.QPushButton("CSV-export…")
        self.btn_copy_gcp = QtWidgets.QPushButton("Másolás")
        for button in (
            self.btn_new_pair, self.btn_manual_pair, self.btn_undo,
            self.btn_delete_point, self.btn_toggle_points,
            self.btn_import_gcp, self.btn_export_gcp, self.btn_copy_gcp,
        ):
            tools.addWidget(button)
        tools.addStretch(1)
        layout.addLayout(tools)

        self.pair_hint = QtWidgets.QLabel(
            "Az „Új pontpár” bekapcsolása után előbb a szkennelt raszteren, "
            "majd a QGIS fő térképi vásznán kattintson. A referencia-pontot a "
            "plugin a projekt CRS-étől függetlenül mindig EPSG:23700-ba alakítja."
        )
        self.pair_hint.setWordWrap(True)
        layout.addWidget(self.pair_hint)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.raster_view = RasterViewWidget()
        splitter.addWidget(self.raster_view)

        lower = QtWidgets.QWidget()
        lower_layout = QtWidgets.QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)

        filters = QtWidgets.QHBoxLayout()
        self.gcp_filter = QtWidgets.QLineEdit()
        self.gcp_filter.setPlaceholderText("Szűrés…")
        self.chk_only_outliers = QtWidgets.QCheckBox("Csak kiugró pontok")
        self.chk_only_enabled = QtWidgets.QCheckBox("Csak engedélyezettek")
        self.cmb_raster_filter = QtWidgets.QComboBox()
        self.cmb_raster_filter.addItem("Minden raszter", None)
        filters.addWidget(self.gcp_filter, 1)
        filters.addWidget(self.cmb_raster_filter)
        filters.addWidget(self.chk_only_outliers)
        filters.addWidget(self.chk_only_enabled)
        lower_layout.addLayout(filters)

        self.gcp_table = QtWidgets.QTableView()
        self.gcp_table.setModel(self.gcp_proxy)
        self.gcp_table.setSortingEnabled(True)
        self.gcp_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.gcp_table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.gcp_table.setAlternatingRowColors(True)
        lower_layout.addWidget(self.gcp_table, 1)

        self.coverage_label = QtWidgets.QLabel("—")
        self.coverage_label.setWordWrap(True)
        self.coverage_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        lower_layout.addWidget(self.coverage_label)

        splitter.addWidget(lower)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        return widget

    # -- 3. Jelölt vetületek --------------------------------------------
    def _build_candidates_tab(self) -> QtWidgets.QWidget:
        widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(widget)

        buttons = QtWidgets.QHBoxLayout()
        self.btn_add_from_qgis = QtWidgets.QPushButton("Hozzáadás QGIS CRS-választóból…")
        self.btn_add_definition = QtWidgets.QPushButton("Definíció beillesztése…")
        self.btn_edit_pipeline = QtWidgets.QPushButton("PROJ-pipeline megadása…")
        self.btn_validate_candidate = QtWidgets.QPushButton("Kiválasztott validálása")
        self.btn_reconstruct = QtWidgets.QPushButton("Gauss-gömb rekonstrukció…")
        self.btn_remove_candidate = QtWidgets.QPushButton("Törlés")
        self.btn_import_catalog = QtWidgets.QPushButton("Katalógus importálása…")
        self.btn_export_catalog = QtWidgets.QPushButton("Katalógus exportálása…")
        for button in (
            self.btn_add_from_qgis, self.btn_add_definition, self.btn_edit_pipeline,
            self.btn_validate_candidate, self.btn_reconstruct,
            self.btn_remove_candidate, self.btn_import_catalog,
            self.btn_export_catalog,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        context_box = QtWidgets.QGroupBox("A térkép ismert adatai (opcionális)")
        context_form = QtWidgets.QFormLayout(context_box)
        self.cmb_map_type = QtWidgets.QComboBox()
        for map_type in MapType:
            self.cmb_map_type.addItem(map_type.label_hu, map_type.value)
        self.cmb_scale = QtWidgets.QComboBox()
        self.cmb_scale.setEditable(True)
        self.cmb_scale.addItems(list(NOMINAL_SCALES))
        self.cmb_scale.setCurrentText("ismeretlen")
        self.spin_survey_year = QtWidgets.QSpinBox()
        self.spin_survey_year.setRange(0, 2200)
        self.spin_survey_year.setSpecialValueText("nem ismert")
        self.spin_publication_year = QtWidgets.QSpinBox()
        self.spin_publication_year.setRange(0, 2200)
        self.spin_publication_year.setSpecialValueText("nem ismert")
        self.spin_update_year = QtWidgets.QSpinBox()
        self.spin_update_year.setRange(0, 2200)
        self.spin_update_year.setSpecialValueText("nem ismert")
        context_form.addRow("Térkép típusa:", self.cmb_map_type)
        context_form.addRow("Névleges méretarány:", self.cmb_scale)
        context_form.addRow("Eredeti felmérés éve:", self.spin_survey_year)
        context_form.addRow("Kiadás / másolás éve:", self.spin_publication_year)
        context_form.addRow("Utolsó változásvezetés éve:", self.spin_update_year)
        layout.addWidget(context_box)

        recommend_row = QtWidgets.QHBoxLayout()
        self.btn_recommend = QtWidgets.QPushButton("Ajánlott jelöltek kiválasztása")
        self.btn_recommend.setMinimumHeight(28)
        self.btn_expand_all = QtWidgets.QToolButton()
        self.btn_expand_all.setText("Csoportok kinyitása")
        self.btn_collapse_all = QtWidgets.QToolButton()
        self.btn_collapse_all.setText("Csoportok összecsukása")
        recommend_row.addWidget(self.btn_recommend, 1)
        recommend_row.addWidget(self.btn_expand_all)
        recommend_row.addWidget(self.btn_collapse_all)
        layout.addLayout(recommend_row)

        self.candidate_table = QtWidgets.QTreeView()
        self.candidate_table.setModel(self.candidate_model)
        self.candidate_table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.candidate_table.setAlternatingRowColors(True)
        self.candidate_table.setUniformRowHeights(True)
        self.candidate_table.header().setStretchLastSection(True)
        self.candidate_table.expandAll()
        layout.addWidget(self.candidate_table, 1)

        self.context_warning_label = QtWidgets.QLabel()
        self.context_warning_label.setWordWrap(True)
        self.context_warning_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.context_warning_label.setStyleSheet("color:#8a5a17;")
        layout.addWidget(self.context_warning_label)

        self.candidate_details = QtWidgets.QTextBrowser()
        self.candidate_details.setMaximumHeight(190)
        layout.addWidget(self.candidate_details)

        group_box = QtWidgets.QGroupBox("Vizsgálandó csoportok és szűrés")
        group_layout = QtWidgets.QGridLayout(group_box)
        self.chk_group_cadastral = QtWidgets.QCheckBox(
            "Magyar kataszteri rendszerek (STG, HÉR, HKR, HDR, BÖV, EOV)"
        )
        self.chk_group_cadastral.setChecked(True)
        self.chk_group_local = QtWidgets.QCheckBox(
            "Helyi és vetület nélküli modellek (VTN)"
        )
        self.chk_group_local.setChecked(True)
        self.chk_group_topographic = QtWidgets.QCheckBox(
            "Topográfiai és katonai rendszerek (Gauss–Krüger)"
        )
        self.chk_group_utm = QtWidgets.QCheckBox("Modern UTM-rendszerek")
        self.chk_geographic_prefilter = QtWidgets.QCheckBox(
            "Földrajzi előszűrés (Budapest, UTM- és GK-zóna)"
        )
        self.chk_geographic_prefilter.setChecked(True)
        self.chk_allow_unverified = QtWidgets.QCheckBox(
            "Nem ellenőrzött CRS-definíciók vizsgálata"
        )
        self.chk_allow_unverified.setChecked(True)
        self.chk_area_filter = QtWidgets.QCheckBox(
            "Területi előszűrés bekapcsolása (a területen kívüli jelöltek "
            "figyelmeztetést kapnak)"
        )
        self.chk_area_filter.setChecked(True)
        self.chk_run_out_of_area = QtWidgets.QCheckBox(
            "A területen kívüli jelöltek is fussanak le"
        )
        self.chk_run_out_of_area.setChecked(True)
        for row, (left, right) in enumerate((
            (self.chk_group_cadastral, self.chk_group_local),
            (self.chk_group_topographic, self.chk_group_utm),
            (self.chk_geographic_prefilter, self.chk_allow_unverified),
            (self.chk_area_filter, self.chk_run_out_of_area),
        )):
            group_layout.addWidget(left, row, 0)
            group_layout.addWidget(right, row, 1)
        layout.addWidget(group_box)
        return widget

    # -- 4. Elemzés ------------------------------------------------------
    def _build_analysis_tab(self) -> QtWidgets.QWidget:
        widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(widget)

        form = QtWidgets.QFormLayout()
        self.cmb_models = QtWidgets.QComboBox()
        self.cmb_models.addItems(
            ["Helmert (hasonlósági)", "Elsőfokú affin", "Mindkettő (ajánlott)"]
        )
        self.cmb_models.setCurrentIndex(2)
        self.cmb_cv = QtWidgets.QComboBox()
        self.cmb_cv.addItems(
            ["automatikus", "leave-one-out", "térbeli blokkos",
             "raszterenkénti kihagyás"]
        )
        self.spin_folds = QtWidgets.QSpinBox()
        self.spin_folds.setRange(2, 50)
        self.spin_folds.setValue(5)
        self.spin_bootstrap = QtWidgets.QSpinBox()
        self.spin_bootstrap.setRange(0, 100000)
        self.spin_bootstrap.setValue(500)
        self.chk_quick = QtWidgets.QCheckBox("Gyors előnézeti mód (kevesebb ismétlés)")
        self.cmb_weighting = QtWidgets.QComboBox()
        self.cmb_weighting.addItems(
            ["pontszám szerinti", "raszterenként azonos", "területi kiterjedés szerinti"]
        )
        self.output_dir_edit = QtWidgets.QLineEdit()
        self.btn_browse_output = QtWidgets.QToolButton()
        self.btn_browse_output.setText("…")
        output_row = QtWidgets.QHBoxLayout()
        output_row.addWidget(self.output_dir_edit, 1)
        output_row.addWidget(self.btn_browse_output)
        output_widget = QtWidgets.QWidget()
        output_widget.setLayout(output_row)

        form.addRow("Illesztési modellek:", self.cmb_models)
        form.addRow("Keresztvalidáció:", self.cmb_cv)
        form.addRow("Térbeli foldok:", self.spin_folds)
        form.addRow("Bootstrap-ismétlések:", self.spin_bootstrap)
        form.addRow("", self.chk_quick)
        form.addRow("Raszterek súlyozása:", self.cmb_weighting)
        form.addRow("Kimeneti mappa:", output_widget)
        layout.addLayout(form)

        self.btn_run = QtWidgets.QPushButton("Futtatás")
        self.btn_run.setMinimumHeight(32)
        layout.addWidget(self.btn_run)

        self.precondition_label = QtWidgets.QLabel()
        self.precondition_label.setWordWrap(True)
        self.precondition_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        layout.addWidget(self.precondition_label)

        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        layout.addWidget(self.log_view, 1)
        return widget

    # -- 6. Exportálás ---------------------------------------------------
    def _build_export_tab(self) -> QtWidgets.QWidget:
        widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(widget)

        self.selected_label = QtWidgets.QLabel("Nincs kiválasztott vetület.")
        self.selected_label.setWordWrap(True)
        self.selected_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        layout.addWidget(self.selected_label)

        form = QtWidgets.QFormLayout()
        self.cmb_warp_mode = QtWidgets.QComboBox()
        self.cmb_warp_mode.addItems([m.label_hu for m in WarpMode])
        self.cmb_resampling = QtWidgets.QComboBox()
        for key, label in RESAMPLING_LABELS_HU.items():
            self.cmb_resampling.addItem(key, key)
        self.cmb_resampling.setCurrentIndex(1)
        self.resampling_hint = QtWidgets.QLabel()
        self.resampling_hint.setWordWrap(True)
        self.cmb_resolution = QtWidgets.QComboBox()
        self.cmb_resolution.addItems(
            ["eredeti becsült talajfelbontás", "automatikus négyzetes pixel",
             "kézi pixelméret", "referenciaraszter pixelmérete"]
        )
        self.cmb_resolution.setCurrentIndex(1)
        self.spin_pixel = QtWidgets.QDoubleSpinBox()
        self.spin_pixel.setRange(0.0, 10000.0)
        self.spin_pixel.setDecimals(4)
        self.spin_pixel.setValue(0.0)
        self.reference_edit = QtWidgets.QLineEdit()
        self.btn_browse_reference = QtWidgets.QToolButton()
        self.btn_browse_reference.setText("…")
        reference_row = QtWidgets.QHBoxLayout()
        reference_row.setContentsMargins(0, 0, 0, 0)
        reference_row.addWidget(self.reference_edit, 1)
        reference_row.addWidget(self.btn_browse_reference)
        self.reference_widget = QtWidgets.QWidget()
        self.reference_widget.setLayout(reference_row)
        self.reference_widget.setEnabled(False)
        self.cmb_format = QtWidgets.QComboBox()
        self.cmb_format.addItems(["GTiff", "COG", "GPKG", "VRT"])
        self.cmb_compression = QtWidgets.QComboBox()
        self.cmb_compression.addItems(["DEFLATE", "LZW", "ZSTD", "PACKBITS", "NONE"])
        self.chk_overviews = QtWidgets.QCheckBox("Belső overviews")
        self.chk_overviews.setChecked(True)
        self.chk_source_output = QtWidgets.QCheckBox(
            "Georeferált kimenet a történeti CRS-ben"
        )
        self.chk_source_output.setChecked(True)
        self.chk_eov_output = QtWidgets.QCheckBox("EOV kimenet (EPSG:23700)")
        self.chk_eov_output.setChecked(True)
        self.chk_mosaic = QtWidgets.QCheckBox("Közös EOV-mozaik több raszterből")
        self.chk_approve_unverified = QtWidgets.QCheckBox(
            "Nem ellenőrzött CRS-definíció használatának jóváhagyása"
        )
        self.chk_manual_override = QtWidgets.QCheckBox(
            "Kézi felülbírálás (bizonytalan eredmény ellenére is exportálok)"
        )
        self.chk_auto_export = QtWidgets.QCheckBox(
            "Magas bizonyosságnál automatikusan indítsa el az exportot"
        )

        form.addRow("Transzformációs mód:", self.cmb_warp_mode)
        form.addRow("Újramintavételezés:", self.cmb_resampling)
        form.addRow("", self.resampling_hint)
        form.addRow("Felbontás:", self.cmb_resolution)
        form.addRow("Kézi pixelméret (m):", self.spin_pixel)
        form.addRow("Referenciaraszter:", self.reference_widget)
        form.addRow("Formátum:", self.cmb_format)
        form.addRow("Tömörítés:", self.cmb_compression)
        form.addRow("", self.chk_overviews)
        form.addRow("", self.chk_source_output)
        form.addRow("", self.chk_eov_output)
        form.addRow("", self.chk_mosaic)
        form.addRow("", self.chk_approve_unverified)
        form.addRow("", self.chk_manual_override)
        form.addRow("", self.chk_auto_export)
        layout.addLayout(form)

        self.size_label = QtWidgets.QLabel("—")
        self.size_label.setWordWrap(True)
        layout.addWidget(self.size_label)

        self.stale_label = QtWidgets.QLabel(STALE_MESSAGE)
        self.stale_label.setWordWrap(True)
        self.stale_label.setStyleSheet("color:#b25b1e;")
        self.stale_label.setVisible(False)
        layout.addWidget(self.stale_label)

        self.btn_export = QtWidgets.QPushButton("Georeferálás és EOV-export")
        self.btn_export.setMinimumHeight(32)
        layout.addWidget(self.btn_export)

        self.export_status = QtWidgets.QTextBrowser()
        layout.addWidget(self.export_status, 1)
        return widget

    # -- 7. Beállítások --------------------------------------------------
    def _build_settings_tab(self) -> QtWidgets.QWidget:
        widget = QtWidgets.QWidget()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(inner)

        self.cmb_loss = QtWidgets.QComboBox()
        self.cmb_loss.addItems(["Huber", "Tukey", "nincs"])
        self.spin_huber = QtWidgets.QDoubleSpinBox()
        self.spin_huber.setRange(0.1, 10.0)
        self.spin_huber.setValue(1.345)
        self.spin_huber.setDecimals(3)
        self.spin_tukey = QtWidgets.QDoubleSpinBox()
        self.spin_tukey.setRange(0.1, 20.0)
        self.spin_tukey.setValue(4.685)
        self.spin_tukey.setDecimals(3)
        self.spin_irls = QtWidgets.QSpinBox()
        self.spin_irls.setRange(1, 200)
        self.spin_irls.setValue(25)
        self.spin_ransac_iter = QtWidgets.QSpinBox()
        self.spin_ransac_iter.setRange(0, 100000)
        self.spin_ransac_iter.setValue(500)
        self.spin_ransac_thr = QtWidgets.QDoubleSpinBox()
        self.spin_ransac_thr.setRange(0.001, 10000.0)
        self.spin_ransac_thr.setValue(5.0)
        self.spin_ransac_thr.setDecimals(3)
        self.spin_ransac_inlier = QtWidgets.QDoubleSpinBox()
        self.spin_ransac_inlier.setRange(0.0, 1.0)
        self.spin_ransac_inlier.setSingleStep(0.05)
        self.spin_ransac_inlier.setValue(0.5)
        self.spin_seed = QtWidgets.QSpinBox()
        self.spin_seed.setRange(0, 2 ** 31 - 1)
        self.spin_seed.setValue(20240101)
        self.chk_mirroring = QtWidgets.QCheckBox(
            "Tükrözött vagy hibásan beolvasott raszter vizsgálata"
        )
        self.chk_user_weights = QtWidgets.QCheckBox("Felhasználói pontsúlyok használata")
        self.chk_user_weights.setChecked(True)

        self.spin_high_win = QtWidgets.QDoubleSpinBox()
        self.spin_high_win.setRange(0.0, 1.0)
        self.spin_high_win.setSingleStep(0.01)
        self.spin_high_win.setValue(0.90)
        self.spin_high_gain = QtWidgets.QDoubleSpinBox()
        self.spin_high_gain.setRange(0.0, 1.0)
        self.spin_high_gain.setSingleStep(0.01)
        self.spin_high_gain.setValue(0.15)
        self.spin_high_gap = QtWidgets.QDoubleSpinBox()
        self.spin_high_gap.setRange(0.0, 1000.0)
        self.spin_high_gap.setDecimals(3)
        self.spin_high_gap.setValue(1.0)
        self.spin_medium_win = QtWidgets.QDoubleSpinBox()
        self.spin_medium_win.setRange(0.0, 1.0)
        self.spin_medium_win.setSingleStep(0.01)
        self.spin_medium_win.setValue(0.70)
        self.spin_medium_gain = QtWidgets.QDoubleSpinBox()
        self.spin_medium_gain.setRange(0.0, 1.0)
        self.spin_medium_gain.setSingleStep(0.01)
        self.spin_medium_gain.setValue(0.05)

        self.weight_spins: Dict[str, QtWidgets.QDoubleSpinBox] = {}
        for key, label in (
            ("cv_rmse", "CV-RMSE súlya"),
            ("p95", "P95 súlya"),
            ("trend", "Residual-trend súlya"),
            ("anisotropy", "Anizotrópia súlya"),
            ("inlier", "Inlier-arány súlya"),
        ):
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(0.0, 1.0)
            spin.setSingleStep(0.05)
            spin.setDecimals(3)
            self.weight_spins[key] = spin
        defaults = AnalysisSettings().composite_weights
        for key, spin in self.weight_spins.items():
            spin.setValue(defaults[key])

        form.addRow(QtWidgets.QLabel("<b>Robusztus becslés</b>"))
        form.addRow("Súlyfüggvény:", self.cmb_loss)
        form.addRow("Huber k:", self.spin_huber)
        form.addRow("Tukey c:", self.spin_tukey)
        form.addRow("IRLS iterációk:", self.spin_irls)
        form.addRow(QtWidgets.QLabel("<b>RANSAC</b>"))
        form.addRow("Iterációszám:", self.spin_ransac_iter)
        form.addRow("Küszöb (EOV méter):", self.spin_ransac_thr)
        form.addRow("Minimális inlier-arány:", self.spin_ransac_inlier)
        form.addRow("Véletlenmag:", self.spin_seed)
        form.addRow("", self.chk_mirroring)
        form.addRow("", self.chk_user_weights)
        form.addRow(QtWidgets.QLabel("<b>Bizonyossági küszöbök</b>"))
        form.addRow("Magas – bootstrap győzelmi arány:", self.spin_high_win)
        form.addRow("Magas – relatív RMSE-javulás:", self.spin_high_gain)
        form.addRow("Magas – minimális különbség (m):", self.spin_high_gap)
        form.addRow("Közepes – győzelmi arány:", self.spin_medium_win)
        form.addRow("Közepes – relatív javulás:", self.spin_medium_gain)
        form.addRow(QtWidgets.QLabel("<b>Összetett pontszám súlyai</b>"))
        for key, label in (
            ("cv_rmse", "CV-RMSE súlya"),
            ("p95", "P95 súlya"),
            ("trend", "Residual-trend súlya"),
            ("anisotropy", "Anizotrópia súlya"),
            ("inlier", "Inlier-arány súlya"),
        ):
            form.addRow(label + ":", self.weight_spins[key])

        project_buttons = QtWidgets.QHBoxLayout()
        self.btn_save_project = QtWidgets.QPushButton("Projekt mentése…")
        self.btn_load_project = QtWidgets.QPushButton("Projekt betöltése…")
        project_buttons.addWidget(self.btn_save_project)
        project_buttons.addWidget(self.btn_load_project)
        project_buttons.addStretch(1)
        holder = QtWidgets.QWidget()
        holder.setLayout(project_buttons)
        form.addRow(QtWidgets.QLabel("<b>Projekt</b>"))
        form.addRow(holder)

        version = QtWidgets.QLabel(
            "Hungarian Cadastral CRS Detector {0}<br>{1}".format(
                PLUGIN_VERSION,
                "<br>".join(
                    "{0}: {1}".format(k, v)
                    for k, v in sorted(environment_info().items())
                ),
            )
        )
        version.setTextFormat(QtCore.Qt.TextFormat.RichText)
        form.addRow(version)

        scroll.setWidget(inner)
        layout = QtWidgets.QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll)
        return widget

    # ------------------------------------------------------------------
    # Jelzések
    # ------------------------------------------------------------------
    def _connect(self) -> None:
        self.btn_add_raster.clicked.connect(lambda: self._add_rasters(False))
        self.btn_add_rasters.clicked.connect(lambda: self._add_rasters(True))
        self.btn_remove_raster.clicked.connect(self._remove_raster)
        self.btn_rename_raster.clicked.connect(self._rename_raster)
        self.btn_toggle_layer.clicked.connect(self._toggle_layer_visibility)

        self.btn_new_pair.toggled.connect(self._toggle_pair_tool)
        self.btn_manual_pair.clicked.connect(self._manual_pair)
        self.btn_undo.clicked.connect(self._undo_last_point)
        self.btn_delete_point.clicked.connect(self._delete_selected_points)
        self.btn_toggle_points.clicked.connect(self._toggle_selected_points)
        self.btn_import_gcp.clicked.connect(self._import_gcps)
        self.btn_export_gcp.clicked.connect(self._export_gcps)
        self.btn_copy_gcp.clicked.connect(self._copy_gcps)
        self.gcp_filter.textChanged.connect(self._apply_gcp_filter)
        self.chk_only_outliers.toggled.connect(self.gcp_proxy.set_only_outliers)
        self.chk_only_enabled.toggled.connect(self.gcp_proxy.set_only_enabled)
        self.cmb_raster_filter.currentIndexChanged.connect(
            lambda _i: self.gcp_proxy.set_raster_filter(
                self.cmb_raster_filter.currentData()
            )
        )
        self.gcp_model.gcpsChanged.connect(self._on_gcps_changed)
        self.raster_view.raster_combo.currentIndexChanged.connect(
            self._on_view_raster_changed
        )
        self.raster_view.pointPicked.connect(self._on_raster_point_picked)
        self.raster_view.pointMoved.connect(self._on_raster_point_moved)
        self.raster_view.pointSelected.connect(self._on_raster_point_selected)

        for check in (
            self.chk_group_cadastral, self.chk_group_local,
            self.chk_group_topographic, self.chk_group_utm,
            self.chk_geographic_prefilter, self.chk_allow_unverified,
        ):
            check.toggled.connect(lambda _v: self._refresh_relevances())
        self.chk_allow_unverified.toggled.connect(lambda _v: self._update_state())
        self.btn_recommend.clicked.connect(self._apply_recommendation)
        self.btn_expand_all.clicked.connect(self.candidate_table.expandAll)
        self.btn_collapse_all.clicked.connect(self.candidate_table.collapseAll)
        self.cmb_map_type.currentIndexChanged.connect(
            lambda _i: self._refresh_relevances()
        )
        self.cmb_scale.currentTextChanged.connect(
            lambda _t: self._refresh_relevances()
        )
        for spin in (
            self.spin_survey_year, self.spin_publication_year, self.spin_update_year
        ):
            spin.valueChanged.connect(lambda _v: self._refresh_relevances())
        self.btn_add_from_qgis.clicked.connect(self._add_candidate_from_qgis)
        self.btn_add_definition.clicked.connect(self._add_candidate_from_text)
        self.btn_edit_pipeline.clicked.connect(self._edit_pipeline)
        self.btn_validate_candidate.clicked.connect(self._validate_candidate)
        self.btn_reconstruct.clicked.connect(self._reconstruct_candidate)
        self.btn_remove_candidate.clicked.connect(self._remove_candidate)
        self.btn_import_catalog.clicked.connect(self._import_catalog)
        self.btn_export_catalog.clicked.connect(self._export_catalog)
        self.candidate_table.selectionModel().selectionChanged.connect(
            lambda *_: self._show_candidate_details()
        )
        self.candidate_model.selectionChanged.connect(self._update_state)

        self.btn_browse_output.clicked.connect(self._browse_output)
        self.output_dir_edit.textChanged.connect(lambda _t: self._update_state())
        self.btn_run.clicked.connect(self._run_analysis)
        self.btn_cancel.clicked.connect(self._cancel_task)

        self.results_widget.candidateSelected.connect(self._select_candidate)
        self.results_widget.createResidualLayersRequested.connect(
            self._create_residual_layers
        )
        self.results_widget.exportReportsRequested.connect(self._write_reports)

        self.cmb_resampling.currentIndexChanged.connect(self._update_resampling_hint)
        self.cmb_resolution.currentIndexChanged.connect(self._update_size_estimate)
        self.cmb_resolution.currentIndexChanged.connect(
            lambda index: self.reference_widget.setEnabled(index == 3)
        )
        self.spin_pixel.valueChanged.connect(lambda _v: self._update_size_estimate())
        self.reference_edit.editingFinished.connect(self._update_size_estimate)
        self.btn_browse_reference.clicked.connect(self._browse_reference)
        self.cmb_warp_mode.currentIndexChanged.connect(lambda _i: self._update_state())
        self.chk_approve_unverified.toggled.connect(lambda _v: self._update_state())
        self.chk_manual_override.toggled.connect(lambda _v: self._update_state())
        self.btn_export.clicked.connect(self._run_export)

        self.btn_save_project.clicked.connect(self._save_project)
        self.btn_load_project.clicked.connect(self._load_project)
        self._update_resampling_hint()

    # ------------------------------------------------------------------
    # Raszterek
    # ------------------------------------------------------------------
    def _add_rasters(self, multiple: bool) -> None:
        filters = (
            "Raszterek (*.tif *.tiff *.jpg *.jpeg *.png *.jp2 *.ecw *.sid *.vrt);;"
            "Minden fájl (*)"
        )
        if multiple:
            paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
                self, "Raszterek hozzáadása", "", filters
            )
        else:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "Raszter hozzáadása", "", filters
            )
            paths = [path] if path else []
        for path in paths:
            self._add_raster_path(path)
        self._refresh_rasters()

    def _add_raster_path(self, path: str) -> None:
        if not path or any(r.path == path for r in self._rasters):
            return
        try:
            from ..core.gdal_utils import gdal_modules

            gdal, _ogr, _osr = gdal_modules()
            dataset = gdal.Open(path, gdal.GA_ReadOnly)
            if dataset is None:
                self._message("A raszter nem nyitható meg: {0}".format(path), "Warning")
                return
            nodata = []
            has_alpha = False
            for index in range(1, dataset.RasterCount + 1):
                band = dataset.GetRasterBand(index)
                nodata.append(band.GetNoDataValue())
                if band.GetColorInterpretation() == gdal.GCI_AlphaBand:
                    has_alpha = True
            gt = dataset.GetGeoTransform(can_return_null=True)
            metadata = dataset.GetMetadata() or {}
            dpi = None
            for key in ("TIFFTAG_XRESOLUTION", "XRESOLUTION", "DPI"):
                if key in metadata:
                    try:
                        dpi = float(metadata[key])
                        break
                    except (TypeError, ValueError):
                        pass
            raster = RasterInput(
                raster_id=new_id("r"),
                path=path,
                width=int(dataset.RasterXSize),
                height=int(dataset.RasterYSize),
                display_name=os.path.splitext(os.path.basename(path))[0],
                approximate_crs=dataset.GetProjection() or None,
                approximate_geotransform=tuple(gt) if gt else None,
                band_count=int(dataset.RasterCount),
                nodata_values=tuple(nodata),
                has_alpha=has_alpha,
                dpi=dpi,
            )
            dataset = None
            self._rasters.append(raster)
        except Exception as exc:
            self._message("Hiba a raszter hozzáadásakor: {0}".format(exc), "Critical")

    def _refresh_rasters(self) -> None:
        self.raster_table.setRowCount(len(self._rasters))
        for row, raster in enumerate(self._rasters):
            values = [
                raster.name,
                raster.path,
                str(raster.width),
                str(raster.height),
                str(raster.band_count),
                "{0:.0f}".format(raster.dpi) if raster.dpi else "–",
                "{0} / {1}".format(
                    ", ".join(
                        "–" if v is None else "{0:g}".format(v)
                        for v in raster.nodata_values
                    ) or "–",
                    "van" if raster.has_alpha else "nincs",
                ),
                (raster.approximate_crs or "–")[:60],
                (
                    ", ".join("{0:.6g}".format(v) for v in raster.approximate_geotransform)
                    if raster.approximate_geotransform else "nincs"
                ),
            ]
            for column, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                item.setData(UserRole, raster.raster_id)
                self.raster_table.setItem(row, column, item)
        self.raster_table.resizeColumnsToContents()
        self.raster_view.set_rasters(self._rasters)
        self.gcp_model.set_raster_names({r.raster_id: r.name for r in self._rasters})
        current = self.cmb_raster_filter.currentData()
        self.cmb_raster_filter.blockSignals(True)
        self.cmb_raster_filter.clear()
        self.cmb_raster_filter.addItem("Minden raszter", None)
        for raster in self._rasters:
            self.cmb_raster_filter.addItem(raster.name, raster.raster_id)
        index = self.cmb_raster_filter.findData(current)
        self.cmb_raster_filter.setCurrentIndex(max(0, index))
        self.cmb_raster_filter.blockSignals(False)
        self._on_view_raster_changed()
        self._update_state()

    def _selected_raster(self) -> Optional[RasterInput]:
        rows = {i.row() for i in self.raster_table.selectedIndexes()}
        if not rows:
            return None
        row = sorted(rows)[0]
        if 0 <= row < len(self._rasters):
            return self._rasters[row]
        return None

    def _remove_raster(self) -> None:
        raster = self._selected_raster()
        if raster is None:
            return
        gcps = [g for g in self.gcp_model.gcps() if g.raster_id != raster.raster_id]
        self._rasters = [r for r in self._rasters if r.raster_id != raster.raster_id]
        self.gcp_model.set_gcps(gcps)
        self._refresh_rasters()

    def _rename_raster(self) -> None:
        raster = self._selected_raster()
        if raster is None:
            return
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Raszter átnevezése", "Új név:", text=raster.name
        )
        if not ok or not name.strip():
            return
        index = self._rasters.index(raster)
        data = raster.to_dict()
        data["display_name"] = name.strip()
        self._rasters[index] = RasterInput.from_dict(data)
        self._refresh_rasters()

    def _toggle_layer_visibility(self) -> None:
        raster = self._selected_raster()
        if raster is None:
            return
        project = QgsProject.instance()
        existing = [
            layer for layer in project.mapLayers().values()
            if isinstance(layer, QgsRasterLayer) and layer.source() == raster.path
        ]
        if existing:
            root = project.layerTreeRoot()
            for layer in existing:
                node = root.findLayer(layer.id())
                if node is not None:
                    node.setItemVisibilityChecked(not node.isVisible())
            return
        layer = QgsRasterLayer(raster.path, raster.name)
        if layer.isValid():
            project.addMapLayer(layer)
        else:
            self._message(
                "A raszter nem adható a projekthez (nincs érvényes CRS-e). "
                "A vetületfelismeréshez ez nem szükséges.", "Info",
            )

    # ------------------------------------------------------------------
    # Illesztőpontok
    # ------------------------------------------------------------------
    def _on_view_raster_changed(self) -> None:
        raster_id = self.raster_view.current_raster_id()
        raster = next((r for r in self._rasters if r.raster_id == raster_id), None)
        self.raster_view.canvas.set_raster(raster)
        self.raster_view.canvas.set_gcps(self.gcp_model.gcps())

    def _toggle_pair_tool(self, checked: bool) -> None:
        self.raster_view.canvas.set_picking(checked)
        if not checked:
            self._pending_pixel = None
            self._deactivate_map_tool()
            self.pair_hint.setText(
                "Az „Új pontpár” bekapcsolása után előbb a szkennelt raszteren, "
                "majd a QGIS fő térképi vásznán kattintson."
            )
            return
        if self.raster_view.current_raster_id() is None:
            self.btn_new_pair.setChecked(False)
            self._message("Előbb adjon hozzá és válasszon rasztert.", "Warning")
            return
        self.pair_hint.setText(
            "<b>1. lépés:</b> kattintson a szkennelt raszteren a pont helyére."
        )

    def _on_raster_point_picked(self, pixel: float, line: float) -> None:
        self._pending_pixel = (pixel, line)
        self.pair_hint.setText(
            "<b>2. lépés:</b> most kattintson ugyanarra a pontra a QGIS fő "
            "térképi vásznán (jobb gomb: mégse). Pixel: {0:.2f}, sor: {1:.2f}".format(
                pixel, line
            )
        )
        self._activate_map_tool()

    def _activate_map_tool(self) -> None:
        if self.iface is None:
            return
        canvas = self.iface.mapCanvas()
        if self._map_tool is None:
            self._map_tool = EovPointTool(canvas)
            self._map_tool.eovPointPicked.connect(self._on_eov_point_picked)
            self._map_tool.canceled.connect(self._cancel_pending_pair)
        if canvas.mapTool() is not self._map_tool:
            self._previous_map_tool = canvas.mapTool()
        canvas.setMapTool(self._map_tool)

    def _deactivate_map_tool(self) -> None:
        if self.iface is None or self._map_tool is None:
            return
        canvas = self.iface.mapCanvas()
        if canvas.mapTool() is self._map_tool:
            if self._previous_map_tool is not None:
                canvas.setMapTool(self._previous_map_tool)
            else:
                canvas.unsetMapTool(self._map_tool)
        self._map_tool.clear_marker()

    def _cancel_pending_pair(self) -> None:
        self._pending_pixel = None
        self._deactivate_map_tool()
        self.pair_hint.setText("A pontpár felvétele megszakítva.")

    def _on_eov_point_picked(self, easting: float, northing: float) -> None:
        if self._pending_pixel is None:
            return
        raster_id = self.raster_view.current_raster_id()
        if raster_id is None:
            return
        pixel, line = self._pending_pixel
        self._pending_pixel = None
        gcp = GcpPair(
            gcp_id=sequential_gcp_id([g.gcp_id for g in self.gcp_model.gcps()]),
            raster_id=raster_id,
            pixel=float(pixel), line=float(line),
            eov_easting=float(easting), eov_northing=float(northing),
        )
        self.gcp_model.add_gcp(gcp)
        self._deactivate_map_tool()
        self.pair_hint.setText(
            "Pontpár rögzítve: {0}. Folytathatja a következő ponttal a "
            "raszteren.".format(gcp.gcp_id)
        )

    def _manual_pair(self) -> None:
        raster_id = self.raster_view.current_raster_id()
        if raster_id is None:
            self._message("Előbb válasszon rasztert.", "Warning")
            return
        dialog = ManualPointDialog(self)
        if exec_dialog(dialog) != QtWidgets.QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        if values is None:
            return
        gcp = GcpPair(
            gcp_id=values["gcp_id"] or sequential_gcp_id(
                [g.gcp_id for g in self.gcp_model.gcps()]
            ),
            raster_id=raster_id,
            pixel=values["pixel"], line=values["line"],
            eov_easting=values["easting"], eov_northing=values["northing"],
            user_weight=values["weight"],
            role=GcpRole.CHECK if values["check"] else GcpRole.CONTROL,
            note=values["note"],
        )
        self.gcp_model.add_gcp(gcp)

    def _undo_last_point(self) -> None:
        gcps = self.gcp_model.gcps()
        if not gcps:
            return
        self.gcp_model.remove_rows([len(gcps) - 1])

    def _selected_source_rows(self) -> List[int]:
        rows = set()
        for index in self.gcp_table.selectionModel().selectedRows():
            rows.add(self.gcp_proxy.mapToSource(index).row())
        return sorted(rows)

    def _delete_selected_points(self) -> None:
        rows = self._selected_source_rows()
        if not rows:
            return
        self.gcp_model.remove_rows(rows)

    def _toggle_selected_points(self) -> None:
        rows = self._selected_source_rows()
        if not rows:
            return
        enabled = not all(
            self.gcp_model.gcp_at(row).enabled for row in rows
            if self.gcp_model.gcp_at(row)
        )
        self.gcp_model.set_enabled_for_rows(rows, enabled)

    def _on_raster_point_moved(self, gcp_id: str, pixel: float, line: float) -> None:
        row = self.gcp_model.row_of(gcp_id)
        if row < 0:
            return
        gcp = self.gcp_model.gcp_at(row)
        if gcp is None:
            return
        gcp.pixel = float(pixel)
        gcp.line = float(line)
        top = self.gcp_model.index(row, 0)
        bottom = self.gcp_model.index(row, self.gcp_model.columnCount() - 1)
        self.gcp_model.dataChanged.emit(top, bottom)
        self._update_export_button()

    def _on_raster_point_selected(self, gcp_id: str) -> None:
        self.raster_view.canvas.select_gcp(gcp_id)
        row = self.gcp_model.row_of(gcp_id)
        if row >= 0:
            proxy_index = self.gcp_proxy.mapFromSource(self.gcp_model.index(row, 0))
            if proxy_index.isValid():
                self.gcp_table.selectRow(proxy_index.row())
        if self._markers is not None:
            self._markers.refresh(self.gcp_model.gcps(), gcp_id)

    def _apply_gcp_filter(self, text: str) -> None:
        if hasattr(self.gcp_proxy, "setFilterRegularExpression"):
            self.gcp_proxy.setFilterRegularExpression(
                QtCore.QRegularExpression.escape(text)
            )
        else:  # pragma: no cover
            self.gcp_proxy.setFilterFixedString(text)

    def _on_gcps_changed(self) -> None:
        self.raster_view.canvas.set_gcps(self.gcp_model.gcps())
        if self._markers is not None:
            self._markers.refresh(self.gcp_model.gcps())
        self._update_coverage()
        self._refresh_relevances()
        self._update_state()

    def _update_coverage(self) -> None:
        gcps = self.gcp_model.gcps()
        if not gcps or not self._rasters:
            self.coverage_label.setText("Még nincs értékelhető ponteloszlás.")
            return
        coverage = assess_coverage(gcps, self._rasters)
        colour = "#a83232" if coverage.severe else "#4b5563"
        lines = [
            "<b>Aktív pont:</b> {0} &nbsp; <b>Konvex burok:</b> {1:,.0f} m² &nbsp; "
            "<b>Kollinearitás:</b> {2:.3f} &nbsp; <b>Kondíciószám:</b> {3:.3g}".format(
                coverage.enabled_points, coverage.hull_area_m2,
                coverage.collinearity if math.isfinite(coverage.collinearity) else float("nan"),
                coverage.condition_number if math.isfinite(coverage.condition_number) else float("nan"),
            ).replace(",", " ")
        ]
        for warning in coverage.warnings[:6]:
            lines.append("• " + warning)
        self.coverage_label.setText(
            "<span style='color:{0}'>{1}</span>".format(colour, "<br>".join(lines))
        )

    def _import_gcps(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Illesztőpontok importálása", "",
            "Támogatott (*.csv *.tsv *.points *.gpkg *.json);;Minden fájl (*)",
        )
        if not path:
            return
        default_raster = (
            self.raster_view.current_raster_id()
            or (self._rasters[0].raster_id if self._rasters else "raster1")
        )
        try:
            gcps, problems = import_gcps(path, default_raster)
        except ProjectIOError as exc:
            self._message(str(exc), "Critical")
            return
        known = {r.raster_id for r in self._rasters}
        by_name = {r.display_name: r.raster_id for r in self._rasters}
        by_file = {os.path.basename(r.path): r.raster_id for r in self._rasters}
        for gcp in gcps:
            if gcp.raster_id in known:
                continue
            if gcp.raster_id in by_name:
                gcp.raster_id = by_name[gcp.raster_id]
            elif os.path.basename(gcp.raster_id) in by_file:
                gcp.raster_id = by_file[os.path.basename(gcp.raster_id)]
            else:
                gcp.raster_id = default_raster
        existing = self.gcp_model.gcps()
        used = [g.gcp_id for g in existing]
        for gcp in gcps:
            if gcp.gcp_id in used:
                gcp.gcp_id = sequential_gcp_id(used)
            used.append(gcp.gcp_id)
        self.gcp_model.set_gcps(existing + gcps)
        message = "{0} pont importálva.".format(len(gcps))
        if problems:
            message += " {0} sor kimaradt.".format(len(problems))
            log_message("GCP-import problémák:\n" + "\n".join(problems), "Warning")
        self._message(message, "Info")

    def _export_gcps(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Illesztőpontok exportálása", "illesztopontok.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            write_gcp_csv(self.gcp_model.gcps(), path)
        except OSError as exc:
            self._message("A fájl nem menthető: {0}".format(exc), "Critical")
            return
        self._message("Mentve: {0}".format(path), "Success")

    def _copy_gcps(self) -> None:
        rows = self._selected_source_rows()
        text = self.gcp_model.to_csv_text(rows or None)
        QtWidgets.QApplication.clipboard().setText(text)
        self._message("A táblázat a vágólapra másolva.", "Info")

    # ------------------------------------------------------------------
    # Jelöltek
    # ------------------------------------------------------------------
    def _selected_candidate(self) -> Optional[CrsCandidate]:
        indexes = self.candidate_table.selectionModel().selectedRows()
        if not indexes:
            return None
        return self.candidate_model.candidate_for_index(indexes[0])

    def _collect_map_context(self) -> MapContext:
        """A felületen megadott térképmetaadatok."""
        def year(spin: QtWidgets.QSpinBox) -> Optional[int]:
            return None if spin.value() <= 0 else int(spin.value())

        return MapContext(
            map_type=MapType(self.cmb_map_type.currentData() or "unknown"),
            nominal_scale=self.cmb_scale.currentText().strip() or "ismeretlen",
            original_survey_year=year(self.spin_survey_year),
            publication_year=year(self.spin_publication_year),
            last_update_year=year(self.spin_update_year),
        )

    def _refresh_relevances(self) -> None:
        """A jelöltek relevanciájának és a magyarázó figyelmeztetéseknek a
        frissítése a pontok és a térképmetaadatok alapján."""
        gcps = self.gcp_model.gcps()
        map_context = self._collect_map_context()
        try:
            spatial = build_spatial_context(gcps)
        except Exception as exc:  # pragma: no cover - CRS-háttér hiánya
            log_message("A földrajzi előszűrés kimarad: {0}".format(exc), "Warning")
            return
        self._spatial_context = spatial
        relevances = evaluate_catalog(
            self.catalog.candidates, spatial, map_context,
            geographic_prefilter=self.chk_geographic_prefilter.isChecked(),
            enable_cadastral=self.chk_group_cadastral.isChecked(),
            enable_topographic=self.chk_group_topographic.isChecked(),
            enable_modern_utm=self.chk_group_utm.isChecked(),
            enable_local_null=self.chk_group_local.isChecked(),
        )
        self.candidate_model.set_relevances(relevances)
        self.candidate_model.set_area_flags(
            {
                c.candidate_id: (
                    c.area_of_use.contains(
                        spatial.centroid_lon, spatial.centroid_lat, 0.5
                    )
                    if spatial.available and c.area_of_use.is_defined
                    else None
                )
                for c in self.catalog
            }
        )
        self.candidate_table.expandAll()
        warnings = context_warnings(spatial, map_context)
        self.context_warning_label.setText(
            "<b>Fontos tudnivalók:</b><br>• " + "<br>• ".join(warnings)
        )

    def _apply_recommendation(self) -> None:
        """Az „Ajánlott jelöltek kiválasztása” gomb."""
        gcps = self.gcp_model.gcps()
        if not [g for g in gcps if g.enabled]:
            self._message(
                "Az ajánláshoz előbb vegyen fel illesztőpontokat.", "Warning"
            )
            return
        map_context = self._collect_map_context()
        spatial = build_spatial_context(gcps)
        ids, relevances = recommend_candidate_ids(
            self.catalog.candidates, spatial, map_context,
            geographic_prefilter=self.chk_geographic_prefilter.isChecked(),
            enable_cadastral=self.chk_group_cadastral.isChecked(),
            enable_topographic=self.chk_group_topographic.isChecked(),
            enable_modern_utm=self.chk_group_utm.isChecked(),
            enable_local_null=self.chk_group_local.isChecked(),
        )
        ids = [i for i in ids if self._may_run(self.catalog.get(i))]
        self.candidate_model.set_relevances(relevances)
        self.candidate_model.set_enabled_ids(ids)
        self.candidate_table.expandAll()
        self._refresh_relevances()
        names = [
            (self.catalog.get(i).short_name or self.catalog.get(i).name_hu)
            for i in ids if self.catalog.get(i)
        ]
        self._message(
            "Ajánlott jelöltek kiválasztva: {0}. A listát kézzel bármikor "
            "módosíthatja.".format(", ".join(names) or "nincs"),
            "Success",
        )

    def _may_run(self, candidate: Optional[CrsCandidate]) -> bool:
        """Megengedik-e a beállítások a jelölt vizsgálatát.

        A nullmodelleknek nincs ellenőrizhető definíciójuk, és viszonyítási
        alapként mindig szükség van rájuk.
        """
        return candidate is not None and (
            self.chk_allow_unverified.isChecked()
            or candidate.verified
            or candidate.is_null_model
        )

    def _show_candidate_details(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            self.candidate_details.setPlainText("")
            return
        relevance = self.candidate_model.relevance(candidate.candidate_id)
        mode, mode_reason = decide_export_mode(candidate)
        parts = [
            "<h3>{0}{1}</h3>".format(
                (candidate.short_name + " – ") if candidate.short_name else "",
                candidate.name_hu,
            ),
            "<p><b>Csoport:</b> {0} &nbsp; <b>Típus:</b> {1}</p>".format(
                candidate.category.label_hu, candidate.candidate_type.label_hu
            ),
            "<p><b>Ellenőrzött:</b> {0} &nbsp; <b>Definíció:</b> {1} &nbsp; "
            "<b>EOV-transzformáció:</b> {2}</p>".format(
                "igen" if candidate.verified else
                "<span style='color:#b25b1e'>nem</span>",
                candidate.definition_type if candidate.has_definition else "HIÁNYZIK",
                "elérhető" if candidate.can_transform_to_eov else
                "<span style='color:#b25b1e'>nincs</span>",
            ),
            "<p><b>Javasolt kimeneti mód:</b> {0}<br><span style='color:#5b6572'>"
            "{1}</span></p>".format(mode.label_hu, mode_reason),
        ]
        if candidate.aliases:
            parts.append(
                "<p><b>Alternatív megnevezések:</b> {0}</p>".format(
                    ", ".join(candidate.aliases)
                )
            )
        if candidate.typical_map_types:
            parts.append(
                "<p><b>Tipikus térképtípus:</b> {0} &nbsp; "
                "<b>Tipikus méretarány:</b> {1}</p>".format(
                    ", ".join(candidate.typical_map_types),
                    ", ".join(candidate.typical_scales) or "–",
                )
            )
        period = candidate.historical_period
        if period.is_defined:
            parts.append(
                "<p><b>Eredeti alkalmazási időszak:</b> {0}–{1} &nbsp; "
                "<b>Továbbvezetett térképeken:</b> {2}-ig</p>".format(
                    period.original_survey_from or "?",
                    period.original_survey_to or "?",
                    period.continued_use_to or "napjainkig",
                )
            )
        if relevance is not None:
            parts.append(
                "<p><b>Relevancia:</b> térképtípus {0:.0%}, méretarány {1:.0%}, "
                "korszak {2:.0%}, földrajzi {3:.0%} (összesített {4:.0%})</p>".format(
                    relevance.map_type, relevance.scale, relevance.period,
                    relevance.geographic, relevance.combined,
                )
            )
            if relevance.blocking_reason:
                parts.append(
                    "<p style='color:#b25b1e'><b>Alapból kikapcsolva:</b> "
                    "{0}</p>".format(relevance.blocking_reason)
                )
        if candidate.warnings:
            parts.append("<p><b>Ismert korlátozások:</b></p><ul>")
            parts.extend("<li>{0}</li>".format(w) for w in candidate.warnings)
            parts.append("</ul>")
        if candidate.typical_period:
            parts.append("<p><b>Korszak:</b> {0}</p>".format(candidate.typical_period))
        if candidate.parameter_provenance:
            parts.append("<p><b>Paraméterek forrása:</b></p><ul>")
            parts.extend(
                "<li>{0}</li>".format(p) for p in candidate.parameter_provenance
            )
            parts.append("</ul>")
        if candidate.source_references:
            parts.append("<p><b>Források:</b></p><ul>")
            parts.extend(
                "<li>{0}</li>".format(src) for src in candidate.source_references
            )
            parts.append("</ul>")
        elif candidate.source_reference:
            parts.append("<p><b>Forrás:</b> {0}</p>".format(candidate.source_reference))
        if candidate.notes:
            parts.append("<p><b>Megjegyzés:</b> {0}</p>".format(candidate.notes))
        if candidate.definition:
            parts.append(
                "<pre style='white-space:pre-wrap'>{0}</pre>".format(
                    candidate.definition[:1500]
                )
            )
        self.candidate_details.setHtml("".join(parts))

    def _add_candidate_from_qgis(self) -> None:
        dialog = QgsProjectionSelectionDialog(self)
        if exec_dialog(dialog) != QtWidgets.QDialog.DialogCode.Accepted:
            return
        crs = dialog.crs()
        if not crs.isValid():
            return
        try:
            wkt = crs.toWkt(QgsCoordinateReferenceSystem.WKT2_2019)
        except Exception:  # pragma: no cover
            wkt = crs.toWkt()
        candidate = CrsCandidate(
            candidate_id=new_id("user"),
            name_hu=crs.description() or "Felhasználói CRS",
            name_en=crs.description() or "",
            definition=wkt,
            definition_type="WKT2_2019",
            verified=False,
            enabled_by_default=True,
            notes="A QGIS CRS-választójából hozzáadott jelölt.",
            source_reference=crs.authid() or "",
        )
        self.catalog.add(candidate, replace=True)
        self.candidate_model.set_catalog(self.catalog, keep_enabled=True)

    def _add_candidate_from_text(self) -> None:
        dialog = DefinitionDialog(self)
        if exec_dialog(dialog) != QtWidgets.QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        if not values:
            return
        candidate = CrsCandidate(
            candidate_id=values["id"],
            name_hu=values["name"],
            definition=values["definition"],
            definition_type=values["type"],
            to_eov_pipeline=values["pipeline"] or None,
            verified=values["verified"],
            enabled_by_default=True,
            source_reference=values["source"],
            notes=values["notes"],
        )
        try:
            self.catalog.add(candidate, replace=True)
        except CatalogError as exc:
            self._message(str(exc), "Warning")
            return
        self.candidate_model.set_catalog(self.catalog, keep_enabled=True)

    def _edit_pipeline(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            return
        text, ok = QtWidgets.QInputDialog.getText(
            self, "PROJ-pipeline",
            "A jelölt CRS -> EPSG:23700 explicit koordinátaművelete:",
            text=candidate.to_eov_pipeline or "",
        )
        if not ok:
            return
        data = candidate.to_dict()
        data["to_eov_operation"] = text.strip() or None
        self.catalog.add(CrsCandidate.from_dict(data), replace=True)
        self.candidate_model.set_catalog(self.catalog, keep_enabled=True)
        self._message(
            "A pipeline mentve. A plugin csak validálás után használja fel.", "Info"
        )

    def _validate_candidate(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            return
        gcps = [g for g in self.gcp_model.gcps() if g.enabled]
        if not gcps:
            self._message("A validáláshoz illesztőpontok szükségesek.", "Warning")
            return
        from ..core.coordinate_ops import CrsError, build_transform

        try:
            transform = build_transform(
                candidate, QgsProject.instance().transformContext()
            )
        except CrsError as exc:
            self._message("Érvénytelen jelölt: {0}".format(exc), "Critical")
            return
        report = transform.validate(
            [g.eov_easting for g in gcps], [g.eov_northing for g in gcps]
        )
        lines = [
            "CRS érvényes: {0}".format("igen" if report.crs_valid else "nem"),
            "Forward: {0}, inverz: {1}".format(
                "ok" if report.forward_ok else "hiba",
                "ok" if report.inverse_ok else "hiba",
            ),
            "Round-trip hiba: {0:.6f} m".format(report.roundtrip_error_m),
            "Sikertelen pontok: {0}".format(report.failed_points),
            "Területileg megfelelő: {0}".format("igen" if report.area_ok else "nem"),
            "Koordinátaművelet: {0}".format(report.operation_description),
        ]
        lines.extend(report.messages)
        QtWidgets.QMessageBox.information(
            self, "Jelölt validálása", "\n".join(lines)
        )

    def _reconstruct_candidate(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            return
        if not candidate.reconstruction_hint:
            self._message(
                "Ehhez a jelölthöz nincs dokumentált Gauss-gömb konstrukció.",
                "Warning",
            )
            return
        hint = candidate.reconstruction_hint
        default = str(hint.get("spherical_origin_latitude", ""))
        text, ok = QtWidgets.QInputDialog.getText(
            self, "Gauss-gömb alapú rekonstrukció",
            "A vetületi kezdőpont GÖMBI szélessége (pl. 47°06'00,0\"):\n\n"
            "FIGYELEM: az eredmény rekonstrukció, nem hiteles paraméter.",
            text=default,
        )
        if not ok or not text.strip():
            return
        try:
            spherical = dms_to_degrees(text)
            reconstructed = build_reconstructed_candidate(candidate, spherical)
        except (ValueError, CatalogError) as exc:
            self._message(str(exc), "Critical")
            return
        self.catalog.add(reconstructed, replace=True)
        self.candidate_model.set_catalog(self.catalog, keep_enabled=True)
        QtWidgets.QMessageBox.warning(
            self, "Rekonstrukció készült",
            "Létrejött a(z) „{0}” jelölt.\n\n{1}".format(
                reconstructed.name_hu, reconstructed.notes[:600]
            ),
        )

    def _remove_candidate(self) -> None:
        candidate = self._selected_candidate()
        if candidate is None:
            return
        if self.catalog.remove(candidate.candidate_id):
            self.candidate_model.set_catalog(self.catalog, keep_enabled=True)

    def _import_catalog(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Katalógus importálása", "", "JSON (*.json)"
        )
        if not path:
            return
        try:
            other = CrsCatalog.load(path)
        except CatalogError as exc:
            self._message(str(exc), "Critical")
            return
        count = self.catalog.merge(other, overwrite=True)
        self.candidate_model.set_catalog(self.catalog, keep_enabled=True)
        self._message("{0} jelölt importálva.".format(count), "Success")

    def _export_catalog(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Katalógus exportálása", "crs_candidates.json", "JSON (*.json)"
        )
        if not path:
            return
        try:
            self.catalog.save(path)
        except OSError as exc:
            self._message("A fájl nem menthető: {0}".format(exc), "Critical")
            return
        self._message("Mentve: {0}".format(path), "Success")

    # ------------------------------------------------------------------
    # Elemzés
    # ------------------------------------------------------------------
    def _browse_output(self) -> None:
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Kimeneti mappa", self.output_dir_edit.text()
        )
        if path:
            self.output_dir_edit.setText(path)

    def _collect_settings(self) -> AnalysisSettings:
        model_index = self.cmb_models.currentIndex()
        if model_index == 0:
            models = (FitModel.SIMILARITY,)
            primary = FitModel.SIMILARITY
        elif model_index == 1:
            models = (FitModel.AFFINE,)
            primary = FitModel.AFFINE
        else:
            models = (FitModel.SIMILARITY, FitModel.AFFINE)
            primary = FitModel.SIMILARITY
        bootstrap = self.spin_bootstrap.value()
        return AnalysisSettings(
            models=models,
            primary_model=primary,
            allow_mirroring=self.chk_mirroring.isChecked(),
            robust_loss=[RobustLoss.HUBER, RobustLoss.TUKEY, RobustLoss.NONE][
                self.cmb_loss.currentIndex()
            ],
            huber_k=self.spin_huber.value(),
            tukey_c=self.spin_tukey.value(),
            irls_iterations=self.spin_irls.value(),
            ransac_enabled=self.spin_ransac_iter.value() > 0,
            ransac_iterations=max(1, self.spin_ransac_iter.value()),
            ransac_threshold_m=self.spin_ransac_thr.value(),
            ransac_min_inlier_ratio=self.spin_ransac_inlier.value(),
            random_seed=self.spin_seed.value(),
            cv_strategy=[
                CvStrategy.AUTO, CvStrategy.LEAVE_ONE_OUT,
                CvStrategy.SPATIAL_BLOCK, CvStrategy.LEAVE_ONE_RASTER_OUT,
            ][self.cmb_cv.currentIndex()],
            cv_folds=self.spin_folds.value(),
            leave_one_raster_out=self.cmb_cv.currentIndex() == 3,
            bootstrap_enabled=bootstrap > 0,
            bootstrap_iterations=max(1, bootstrap),
            quick_mode=self.chk_quick.isChecked(),
            raster_weighting=[
                RasterWeighting.BY_POINT_COUNT,
                RasterWeighting.EQUAL_PER_RASTER,
                RasterWeighting.BY_AREA,
            ][self.cmb_weighting.currentIndex()],
            use_user_weights=self.chk_user_weights.isChecked(),
            area_filter_enabled=self.chk_area_filter.isChecked(),
            run_out_of_area_candidates=self.chk_run_out_of_area.isChecked(),
            geographic_prefilter=self.chk_geographic_prefilter.isChecked(),
            enable_cadastral_systems=self.chk_group_cadastral.isChecked(),
            enable_topographic_systems=self.chk_group_topographic.isChecked(),
            enable_modern_utm=self.chk_group_utm.isChecked(),
            enable_local_null_models=self.chk_group_local.isChecked(),
            allow_unverified_crs=self.chk_allow_unverified.isChecked(),
            high_conf_win_prob=self.spin_high_win.value(),
            high_conf_relative_gain=self.spin_high_gain.value(),
            high_conf_min_gap_m=self.spin_high_gap.value(),
            medium_conf_win_prob=self.spin_medium_win.value(),
            medium_conf_relative_gain=self.spin_medium_gain.value(),
            composite_weights={
                key: spin.value() for key, spin in self.weight_spins.items()
            },
            auto_export_on_high_confidence=self.chk_auto_export.isChecked(),
        )

    def _run_analysis(self) -> None:
        problems = self._preconditions()
        if problems:
            self._message("Az elemzés nem indítható.", "Warning")
            return
        settings = self._collect_settings()
        enabled = self.candidate_model.enabled_candidates()
        candidates = [c for c in enabled if self._may_run(c)]
        self.log_view.clear()
        for candidate in enabled:
            if candidate not in candidates:
                self.log_view.appendPlainText(
                    "Kihagyva (nem ellenőrzött definíció): {0}".format(candidate.name)
                )
        self._reset_analysis()
        self._analysis_inputs = self._current_inputs()

        task = AnalysisTask(
            rasters=self._rasters,
            # másolat, hogy a későbbi szerkesztés ne írja át az elemzett pontokat
            gcps=[replace(g) for g in self.gcp_model.gcps()],
            candidates=candidates,
            settings=settings,
            transform_context=QgsProject.instance().transformContext(),
            project_name=os.path.basename(self.output_dir_edit.text()) or "projekt",
            environment=environment_info(),
            map_context=self._collect_map_context(),
        )
        task.emitter.messageEmitted.connect(self._on_task_message)
        task.progressChanged.connect(self._on_task_progress)
        task.taskCompleted.connect(lambda: self._on_analysis_finished(True))
        task.taskTerminated.connect(lambda: self._on_analysis_finished(False))
        self._analysis_task = task
        self.btn_run.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.status_label.setText("Elemzés fut…")
        run_task(task)

    def _reset_analysis(self) -> None:
        """A korábbi elemzés eredményének eldobása."""
        self._analysis_result = None
        self._analyzer = None
        self._analysis_inputs = None
        self._auto_candidate_id = None
        self.results_widget.set_result(None)
        self.gcp_model.clear_residuals()

    def _current_inputs(self) -> Any:
        """A raszterek és az illesztésben részt vevő pontok pillanatnyi állapota."""
        return (
            {r.raster_id for r in self._rasters},
            sorted(
                (
                    g.raster_id, g.pixel, g.line,
                    g.eov_easting, g.eov_northing, g.user_weight,
                )
                for g in self.gcp_model.gcps() if g.enabled
            ),
        )

    def _analysis_is_stale(self) -> bool:
        """Igaz, ha az elemzés óta raszter tűnt el vagy a pontok módosultak."""
        if self._analysis_inputs is None:
            return False
        rasters, points = self._analysis_inputs
        current_rasters, current_points = self._current_inputs()
        return points != current_points or not rasters <= current_rasters

    def _on_task_message(self, message: str, level: str) -> None:
        if self._shut_down:
            return
        self.log_view.appendPlainText(message)

    def _on_task_progress(self, value: float) -> None:
        if self._shut_down:
            return
        self.progress.setValue(int(value))

    def _on_analysis_finished(self, success: bool) -> None:
        if self._shut_down:
            return
        task = self._analysis_task
        self.btn_run.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setValue(100 if success else 0)
        if task is None:
            return
        if not success or task.result is None:
            self.status_label.setText(task.error_message or "Az elemzés megszakadt.")
            self._message(task.error_message or "Az elemzés megszakadt.", "Warning")
            self._analysis_task = None
            self._update_state()
            return
        self._analysis_result = task.result
        self._analyzer = task.analyzer
        self._analysis_task = None
        self.results_widget.set_result(self._analysis_result)
        self._update_residual_columns()
        self._completed_steps = max(self._completed_steps, 5)

        result = self._analysis_result
        self._auto_candidate_id = result.selected_candidate_id
        if result.selected_candidate_id:
            self._select_candidate(result.selected_candidate_id, manual=False)
        if result.confidence is Confidence.MEDIUM:
            QtWidgets.QMessageBox.warning(
                self, "Közepes bizonyosság",
                "A legvalószínűbb vetület megerősítést igényel.\n\n"
                "A rangsor élén álló jelölt előnye nem elég nagy a nagy "
                "bizonyossághoz. Ellenőrizze a rangsortáblát és a "
                "diagnosztikákat, mielőtt exportál.",
            )
        elif result.confidence in (Confidence.UNCERTAIN, Confidence.FAILED):
            QtWidgets.QMessageBox.information(
                self, "Bizonytalan eredmény",
                "Az eredmény alapján a vetület {0}.\n\n"
                "Automatikus transzformáció nem indul. Kézzel kiválaszthat egy "
                "jelöltet, de ez a jelentésben kézi felülbírálásként jelenik "
                "meg.".format(result.confidence.label_hu),
            )
        self.tabs.setCurrentIndex(4)
        self.status_label.setText(
            "Elemzés kész – {0}".format(result.confidence.label_hu)
        )
        if (
            result.confidence is Confidence.HIGH
            and self.chk_auto_export.isChecked()
        ):
            self._run_export()
        self._update_state()

    def _update_residual_columns(self) -> None:
        result = self._analysis_result
        if result is None:
            return
        best = result.candidate(result.selected_candidate_id or "") or result.best
        if best is None:
            return
        mr = best.model_results.get(best.primary_model.value)
        if mr is None:
            return
        lengths = [r.residual_length for r in mr.residuals]
        scale = float("nan")
        if lengths:
            import numpy as np

            from ..core.robust import robust_scale

            scale = robust_scale(np.asarray(lengths, dtype=float))
        self.gcp_model.set_residuals(mr.residuals, scale)

    def _cancel_task(self) -> None:
        for task in (self._analysis_task, self._export_task):
            if task is not None:
                task.cancel()
        self.status_label.setText("Megszakítás kérve…")

    # ------------------------------------------------------------------
    # Kiválasztás és export
    # ------------------------------------------------------------------
    def _select_candidate(self, candidate_id: str, manual: bool = True) -> None:
        candidate = self.catalog.get(candidate_id)
        if candidate is None:
            return
        self._selected_candidate_id = candidate_id
        self._manual_override = manual and candidate_id != self._auto_candidate_id
        if self._analysis_result is not None:
            self._analysis_result.selected_candidate_id = candidate_id
            self._analysis_result.manual_override = self._manual_override
        self._completed_steps = max(self._completed_steps, 6)
        self._update_residual_columns()
        parts = [
            "<b>Kiválasztott vetület:</b> {0}".format(candidate.name_hu),
            "<b>Ellenőrzött definíció:</b> {0}".format(
                "igen" if candidate.verified else
                "<span style='color:#b25b1e'>nem – kifejezett jóváhagyás kell</span>"
            ),
        ]
        if self._manual_override:
            parts.append(
                "<span style='color:#b25b1e'><b>Kézi felülbírálás</b> – ez a "
                "jelentésben rögzítésre kerül.</span>"
            )
        if self._analysis_result is not None:
            candidate_result = self._analysis_result.candidate(candidate_id)
            if candidate_result is not None:
                model, reason = choose_export_model(candidate_result)
                parts.append(
                    "<b>Javasolt kimeneti modell:</b> {0} – {1}".format(
                        model.label_hu, reason
                    )
                )
        self.selected_label.setText("<br>".join(parts))
        self.tabs.setCurrentIndex(5)
        self._update_size_estimate()
        self._update_state()

    def _update_resampling_hint(self) -> None:
        key = self.cmb_resampling.currentData() or "bilinear"
        self.resampling_hint.setText(RESAMPLING_LABELS_HU.get(key, ""))

    def _browse_reference(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Referenciaraszter kiválasztása", self.reference_edit.text(),
            "Raszterek (*.tif *.tiff *.jpg *.jpeg *.png *.jp2 *.ecw *.sid *.vrt);;"
            "Minden fájl (*)",
        )
        if path:
            self.reference_edit.setText(path)
            self._update_size_estimate()

    def _collect_export_settings(self) -> ExportSettings:
        resolution = ["keep", "auto_square", "manual", "reference"][
            self.cmb_resolution.currentIndex()
        ]
        return ExportSettings(
            output_dir=self.output_dir_edit.text(),
            warp_mode=list(WarpMode)[self.cmb_warp_mode.currentIndex()],
            resampling=self.cmb_resampling.currentData() or "bilinear",
            resolution_mode=resolution,
            manual_pixel_size=self.spin_pixel.value() or None,
            reference_raster=self.reference_edit.text().strip() or None,
            output_format=self.cmb_format.currentText(),
            compression=self.cmb_compression.currentText(),
            build_overviews=self.chk_overviews.isChecked(),
            write_source_crs_output=self.chk_source_output.isChecked(),
            write_eov_output=self.chk_eov_output.isChecked(),
            build_mosaic=self.chk_mosaic.isChecked(),
            approved_unverified=self.chk_approve_unverified.isChecked(),
        )

    def _update_size_estimate(self) -> None:
        if self._analyzer is None or not self._selected_candidate_id:
            self.size_label.setText("—")
            return
        try:
            params = self._analyzer.final_fit(self._selected_candidate_id)
        except Exception:
            self.size_label.setText("—")
            return
        settings = self._collect_export_settings()
        from ..core.raster_georeference import (
            RasterOutputError,
            estimate_ground_resolution,
            reference_pixel_size,
            suggest_pixel_size,
        )

        reference = None
        if settings.resolution_mode == "reference":
            try:
                reference = reference_pixel_size(settings.reference_raster)
            except RasterOutputError as exc:
                self.size_label.setText(str(exc))
                return
        lines = []
        for raster in self._rasters:
            param = params.get(raster.raster_id)
            if param is None:
                continue
            try:
                pixel = suggest_pixel_size(
                    raster, param, settings.resolution_mode,
                    settings.manual_pixel_size, reference,
                ) or estimate_ground_resolution(raster, param)
                width, height, raw = estimate_output_size(raster, param, pixel)
                lines.append(
                    "{0}: {1} × {2} px, pixelméret {3:.4f} m, nyers méret "
                    "kb. {4:.1f} MB (tömörítve jellemzően lényegesen kevesebb)".format(
                        raster.name, width, height, pixel, raw / 1e6
                    )
                )
            except Exception as exc:
                lines.append("{0}: nem becsülhető ({1})".format(raster.name, exc))
        self.size_label.setText("\n".join(lines) or "—")

    def _run_export(self) -> None:
        if self._analyzer is None or self._analysis_result is None:
            self._message("Előbb futtasson elemzést.", "Warning")
            return
        if not self._selected_candidate_id:
            self._message("Előbb válasszon vetületi jelöltet.", "Warning")
            return
        if self._analysis_is_stale():
            self._message(STALE_MESSAGE, "Warning")
            return
        candidate = self.catalog.get(self._selected_candidate_id)
        if candidate is None:
            return
        settings = self._collect_export_settings()
        if not settings.output_dir:
            self._message("Adjon meg kimeneti mappát az Elemzés lapon.", "Warning")
            return
        manual = self._manual_override or self.chk_manual_override.isChecked()
        problems = check_confidence_gate(
            self._analysis_result, candidate,
            self._analysis_result.candidate(candidate.candidate_id),
            settings, manual,
        )
        if problems:
            QtWidgets.QMessageBox.warning(
                self, "Az export nem indítható", "\n\n".join(problems)
            )
            return
        if settings.warp_mode is not WarpMode.PROJECTION_FAITHFUL:
            answer = QtWidgets.QMessageBox.warning(
                self, "Lokális korrekciós mód",
                "A(z) „{0}” mód helyi deformációt alkalmaz.\n\n"
                "Ez nem tisztán vetületi transzformáció, és nem használható "
                "földmérési pontosság bizonyítására. Folytatja?".format(
                    settings.warp_mode.label_hu
                ),
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        self._analysis_result.manual_override = manual
        task = ExportTask(
            self._analyzer, self._analysis_result, candidate, settings, manual
        )
        task.emitter.messageEmitted.connect(self._on_task_message)
        task.progressChanged.connect(self._on_task_progress)
        task.taskCompleted.connect(lambda: self._on_export_finished(True))
        task.taskTerminated.connect(lambda: self._on_export_finished(False))
        self._export_task = task
        self.btn_run.setEnabled(False)
        self.btn_export.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.status_label.setText("Export fut…")
        run_task(task)

    def _on_export_finished(self, success: bool) -> None:
        if self._shut_down:
            return
        task = self._export_task
        self.btn_export.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        if task is None:
            return
        if not success or task.outcome is None:
            self.export_status.setPlainText(task.error_message or "Az export megszakadt.")
            self._message(task.error_message or "Az export megszakadt.", "Critical")
            self._export_task = None
            self._update_state()
            return
        outcome = task.outcome
        self._export_task = None
        lines = ["<h3>Elkészült állományok</h3><ul>"]
        for item in outcome.source_crs_outputs:
            lines.append("<li>{0}</li>".format(item.output_path))
            self._completed_steps = max(self._completed_steps, 7)
        for item in outcome.eov_outputs:
            lines.append("<li>{0}</li>".format(item.output_path))
            self._completed_steps = max(self._completed_steps, 8)
        if outcome.mosaic is not None:
            lines.append("<li>{0}</li>".format(outcome.mosaic.output_path))
        lines.append("</ul>")
        if outcome.verification:
            lines.append("<h3>Kontrollpontok visszamérése a kimeneten</h3><ul>")
            for raster_id, stats in outcome.verification.items():
                lines.append(
                    "<li>{0}: RMSE {1:.3f} m, max {2:.3f} m ({3} pont)</li>".format(
                        raster_id, stats.get("rmse", float("nan")),
                        stats.get("max", float("nan")), stats.get("count", 0),
                    )
                )
            lines.append("</ul>")
        if outcome.warnings:
            lines.append("<h3>Figyelmeztetések</h3><ul>")
            lines.extend("<li>{0}</li>".format(w) for w in outcome.warnings)
            lines.append("</ul>")
        self.export_status.setHtml("".join(lines))
        self._load_outputs_to_project(outcome)
        self._write_reports(outcome)
        self.status_label.setText("Export kész.")
        self._update_state()

    def _load_outputs_to_project(self, outcome) -> None:
        project = QgsProject.instance()
        for item in outcome.eov_outputs:
            layer = QgsRasterLayer(item.output_path, os.path.basename(item.output_path))
            if layer.isValid():
                project.addMapLayer(layer)
        if outcome.mosaic is not None:
            layer = QgsRasterLayer(
                outcome.mosaic.output_path,
                os.path.basename(outcome.mosaic.output_path),
            )
            if layer.isValid():
                project.addMapLayer(layer)

    def _write_reports(self, outcome=None) -> None:
        if self._analysis_result is None:
            self._message("Nincs menthető eredmény.", "Warning")
            return
        output_dir = self.output_dir_edit.text()
        if not output_dir:
            output_dir = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Jelentések mappája"
            )
            if not output_dir:
                return
        rows = outcome.as_report_rows() if hasattr(outcome, "as_report_rows") else None
        operations = None
        if self._analyzer is not None and self._selected_candidate_id:
            transform = self._analyzer.candidate_transform(self._selected_candidate_id)
            if transform is not None:
                operations = {
                    self._selected_candidate_id: transform.operation_description
                }
        try:
            bundle = write_reports(
                self._analysis_result,
                (
                    self._analyzer.candidates if self._analyzer is not None
                    else self.candidate_model.enabled_candidates()
                ),
                output_dir,
                base_name="vetuletfelismeres",
                outputs=rows,
                operations=operations,
            )
        except OSError as exc:
            self._message("A jelentés nem menthető: {0}".format(exc), "Critical")
            return
        self._message("Jelentés mentve: {0}".format(bundle.html_path), "Success")

    def _create_residual_layers(self) -> None:
        if self._analysis_result is None:
            return
        result = self._analysis_result
        best = result.candidate(result.selected_candidate_id or "") or result.best
        if best is None:
            return
        mr = best.model_results.get(best.primary_model.value)
        if mr is None or not mr.residuals:
            self._message("Nincsenek residual-adatok.", "Warning")
            return
        from ..core.report import residual_layer_fields

        fields = residual_layer_fields()
        type_map = {"str": "string", "float": "double", "int": "integer"}
        field_spec = "&".join(
            "field={0}:{1}".format(name, type_map[kind]) for name, kind in fields
        )
        for geometry, name in (("Point", "residual pontok"), ("LineString", "residual vektorok")):
            uri = "{0}?crs={1}&{2}".format(geometry, EOV_AUTHID, field_spec)
            layer = QgsVectorLayer(uri, "{0} – {1}".format(name, best.candidate_name), "memory")
            if not layer.isValid():
                continue
            provider = layer.dataProvider()
            from qgis.core import QgsFeature, QgsGeometry, QgsPointXY

            features = []
            for record in mr.residuals:
                feature = QgsFeature(layer.fields())
                data = record.to_dict()
                for name_field, kind in fields:
                    value = data.get(name_field)
                    if kind == "int":
                        value = int(bool(value)) if isinstance(value, bool) else int(value)
                    feature.setAttribute(name_field, value)
                if geometry == "Point":
                    feature.setGeometry(
                        QgsGeometry.fromPointXY(
                            QgsPointXY(record.observed_e, record.observed_n)
                        )
                    )
                else:
                    feature.setGeometry(
                        QgsGeometry.fromPolylineXY(
                            [
                                QgsPointXY(record.observed_e, record.observed_n),
                                QgsPointXY(record.predicted_e, record.predicted_n),
                            ]
                        )
                    )
                features.append(feature)
            provider.addFeatures(features)
            layer.updateExtents()
            QgsProject.instance().addMapLayer(layer)
        self._message(
            "A residual-rétegek elkészültek. A vektorok a tényleges ponttól a "
            "becsült pont felé mutatnak; a nagyítási szorzót a réteg "
            "szimbológiájában állíthatja, az adat nem változik.", "Success",
        )

    # ------------------------------------------------------------------
    # Projekt
    # ------------------------------------------------------------------
    def _save_project(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Projekt mentése", self._project_path or "vetuletfelismeres.json",
            "HCCD projekt (*.json)",
        )
        if not path:
            return
        custom, external = split_catalog_changes(self.catalog)
        project = Project(
            project_name=os.path.splitext(os.path.basename(path))[0],
            rasters=self._rasters,
            gcps=self.gcp_model.gcps(),
            settings=self._collect_settings(),
            export_settings=self._collect_export_settings(),
            enabled_candidates=self.candidate_model.enabled_ids(),
            catalog_path=self.catalog.source_path or default_catalog_path(),
            selected_candidate_id=self._selected_candidate_id,
            manual_override=self._manual_override,
            map_context=self._collect_map_context(),
            custom_candidates=custom,
            catalog_candidates=external,
        )
        try:
            project.save(path)
        except ProjectIOError as exc:
            self._message(str(exc), "Critical")
            return
        self._project_path = path
        self._message("Projekt mentve: {0}".format(path), "Success")

    def _load_project(self) -> None:
        if self._analysis_task is not None or self._export_task is not None:
            self._message("Futó feladat közben nem tölthető be projekt.", "Warning")
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Projekt betöltése", "", "HCCD projekt (*.json)"
        )
        if not path:
            return
        try:
            project = Project.load(path)
        except ProjectIOError as exc:
            self._message(str(exc), "Critical")
            return
        self._reset_analysis()
        self._completed_steps = 0
        self._rasters = list(project.rasters)
        self.gcp_model.set_gcps(project.gcps)
        self._load_project_catalog(project)
        if project.enabled_candidates:
            self.candidate_model.set_enabled_ids(project.enabled_candidates)
        self._selected_candidate_id = project.selected_candidate_id
        self._manual_override = project.manual_override
        self.output_dir_edit.setText(project.export_settings.output_dir)
        self._apply_settings(project.settings)
        self._apply_export_settings(project.export_settings)
        self._apply_map_context(project.map_context)
        self._project_path = path
        self._refresh_rasters()
        self._refresh_relevances()
        if project.migration_warnings:
            QtWidgets.QMessageBox.warning(
                self, "Projektmigráció",
                "A projekt régebbi sémaverzióból készült.\n\n"
                + "\n\n".join(project.migration_warnings),
            )
        self._message("Projekt betöltve: {0}".format(path), "Success")
        for warning in project.load_warnings:
            self._message(warning, "Warning")

    def _load_project_catalog(self, project: Project) -> None:
        """A projekt katalógusa a projektben tárolt saját jelöltekkel együtt."""
        extra = list(project.custom_candidates)
        catalog = None
        if project.catalog_path and os.path.isfile(project.catalog_path):
            try:
                catalog = CrsCatalog.load(project.catalog_path)
            except CatalogError as exc:
                log_message(str(exc), "Warning")
        if catalog is None:
            # a katalógusfájl nincs meg (pl. másik gépen): a megnyitott katalógust
            # a projektben tárolt másolat egészíti ki
            extra = list(project.catalog_candidates) + extra
            catalog = self.catalog
        for candidate in extra:
            catalog.add(candidate, replace=True)
        self.catalog = catalog
        self.candidate_model.set_catalog(self.catalog)

    def _apply_settings(self, settings: AnalysisSettings) -> None:
        """A projektben tárolt elemzési beállítások visszatöltése a felületre."""
        models = tuple(settings.models)
        if models == (FitModel.SIMILARITY,):
            self.cmb_models.setCurrentIndex(0)
        elif models == (FitModel.AFFINE,):
            self.cmb_models.setCurrentIndex(1)
        else:
            self.cmb_models.setCurrentIndex(2)
        self.chk_mirroring.setChecked(settings.allow_mirroring)
        self.cmb_loss.setCurrentIndex(
            [RobustLoss.HUBER, RobustLoss.TUKEY, RobustLoss.NONE].index(
                settings.robust_loss
            )
        )
        self.spin_huber.setValue(settings.huber_k)
        self.spin_tukey.setValue(settings.tukey_c)
        self.spin_irls.setValue(settings.irls_iterations)
        self.spin_ransac_iter.setValue(
            settings.ransac_iterations if settings.ransac_enabled else 0
        )
        self.spin_ransac_thr.setValue(settings.ransac_threshold_m)
        self.spin_ransac_inlier.setValue(settings.ransac_min_inlier_ratio)
        self.spin_seed.setValue(settings.random_seed)
        self.cmb_cv.setCurrentIndex(
            [
                CvStrategy.AUTO, CvStrategy.LEAVE_ONE_OUT,
                CvStrategy.SPATIAL_BLOCK, CvStrategy.LEAVE_ONE_RASTER_OUT,
            ].index(settings.cv_strategy)
        )
        self.spin_folds.setValue(settings.cv_folds)
        self.spin_bootstrap.setValue(
            settings.bootstrap_iterations if settings.bootstrap_enabled else 0
        )
        self.chk_quick.setChecked(settings.quick_mode)
        self.cmb_weighting.setCurrentIndex(
            [
                RasterWeighting.BY_POINT_COUNT,
                RasterWeighting.EQUAL_PER_RASTER,
                RasterWeighting.BY_AREA,
            ].index(settings.raster_weighting)
        )
        self.chk_user_weights.setChecked(settings.use_user_weights)
        self.chk_area_filter.setChecked(settings.area_filter_enabled)
        self.chk_run_out_of_area.setChecked(settings.run_out_of_area_candidates)
        self.chk_geographic_prefilter.setChecked(settings.geographic_prefilter)
        self.chk_group_cadastral.setChecked(settings.enable_cadastral_systems)
        self.chk_group_topographic.setChecked(settings.enable_topographic_systems)
        self.chk_group_utm.setChecked(settings.enable_modern_utm)
        self.chk_group_local.setChecked(settings.enable_local_null_models)
        self.chk_allow_unverified.setChecked(settings.allow_unverified_crs)
        self.spin_high_win.setValue(settings.high_conf_win_prob)
        self.spin_high_gain.setValue(settings.high_conf_relative_gain)
        self.spin_high_gap.setValue(settings.high_conf_min_gap_m)
        self.spin_medium_win.setValue(settings.medium_conf_win_prob)
        self.spin_medium_gain.setValue(settings.medium_conf_relative_gain)
        for key, spin in self.weight_spins.items():
            if key in settings.composite_weights:
                spin.setValue(settings.composite_weights[key])
        self.chk_auto_export.setChecked(settings.auto_export_on_high_confidence)

    def _apply_export_settings(self, settings: ExportSettings) -> None:
        """A projektben tárolt exportbeállítások visszatöltése a felületre."""
        self.cmb_warp_mode.setCurrentIndex(list(WarpMode).index(settings.warp_mode))
        self.cmb_resampling.setCurrentIndex(
            max(0, self.cmb_resampling.findData(settings.resampling))
        )
        modes = ["keep", "auto_square", "manual", "reference"]
        if settings.resolution_mode in modes:
            self.cmb_resolution.setCurrentIndex(modes.index(settings.resolution_mode))
        self.spin_pixel.setValue(settings.manual_pixel_size or 0.0)
        self.reference_edit.setText(settings.reference_raster or "")
        self.cmb_format.setCurrentText(settings.output_format)
        self.cmb_compression.setCurrentText(settings.compression)
        self.chk_overviews.setChecked(settings.build_overviews)
        self.chk_source_output.setChecked(settings.write_source_crs_output)
        self.chk_eov_output.setChecked(settings.write_eov_output)
        self.chk_mosaic.setChecked(settings.build_mosaic)
        # az ellenőrizetlen definíció jóváhagyását minden munkamenetben újra
        # meg kell adni, ezért azt a projektből nem vesszük át

    def _apply_map_context(self, context: MapContext) -> None:
        index = self.cmb_map_type.findData(context.map_type.value)
        if index >= 0:
            self.cmb_map_type.setCurrentIndex(index)
        self.cmb_scale.setCurrentText(context.nominal_scale or "ismeretlen")
        self.spin_survey_year.setValue(context.original_survey_year or 0)
        self.spin_publication_year.setValue(context.publication_year or 0)
        self.spin_update_year.setValue(context.last_update_year or 0)

    # ------------------------------------------------------------------
    # Állapot
    # ------------------------------------------------------------------
    def _preconditions(self) -> List[str]:
        return check_run_preconditions(
            self._rasters,
            self.gcp_model.gcps(),
            [
                c.candidate_id for c in self.candidate_model.enabled_candidates()
                if self._may_run(c)
            ],
            self.output_dir_edit.text() or None,
            FitModel.SIMILARITY,
        )

    def _update_state(self) -> None:
        problems = self._preconditions()
        running = self._analysis_task is not None or self._export_task is not None
        self.btn_run.setEnabled(not problems and not running)
        if problems:
            self.precondition_label.setText(
                "<span style='color:#b25b1e'>A futtatás feltételei:<br>• "
                + "<br>• ".join(problems)
                + "</span>"
            )
        else:
            self.precondition_label.setText(
                "<span style='color:#3d7a4a'>Minden feltétel teljesül.</span>"
            )

        gcps = self.gcp_model.gcps()
        steps = 0
        if self._rasters:
            steps = 1
        if any(g.enabled for g in gcps):
            steps = 2
        if len([g for g in gcps if g.enabled]) >= 8:
            steps = 3
        if self.candidate_model.enabled_ids():
            steps = max(steps, 4) if steps >= 3 else steps
        self._completed_steps = max(self._completed_steps, steps)
        marks = []
        for index, label in enumerate(WORKFLOW_STEPS, start=1):
            mark = "✔" if index <= self._completed_steps else "○"
            marks.append("{0} {1}. {2}".format(mark, index, label))
        self.step_label.setText("   ".join(marks))
        self._update_export_button()

    def _update_export_button(self) -> None:
        running = self._analysis_task is not None or self._export_task is not None
        stale = self._analysis_result is not None and self._analysis_is_stale()
        self.stale_label.setVisible(stale)
        can_export = (
            self._analysis_result is not None
            and self._selected_candidate_id is not None
            and self._analyzer is not None
        )
        if can_export:
            candidate = self.catalog.get(self._selected_candidate_id or "")
            settings = self._collect_export_settings()
            manual = self._manual_override or self.chk_manual_override.isChecked()
            can_export = candidate is not None and not check_confidence_gate(
                self._analysis_result, candidate,
                self._analysis_result.candidate(candidate.candidate_id),
                settings, manual,
            )
        self.btn_export.setEnabled(bool(can_export) and not running and not stale)

    def _message(self, text: str, level: str = "Info") -> None:
        log_message(text, level)
        if self.iface is not None:
            try:
                self.iface.messageBar().pushMessage(
                    "Kataszteri vetületfelismerő", text,
                    level=message_bar_level(level), duration=6,
                )
                return
            except Exception:  # pragma: no cover
                pass
        self.status_label.setText(text)

    def shutdown(self) -> None:
        """Futó feladatok leállítása a plugin eltávolításakor."""
        self._shut_down = True
        for task in (self._analysis_task, self._export_task):
            if task is not None:
                task.cancel()

    def showEvent(self, event: QtGui.QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if self._view_released:
            # a bezáráskor elengedett raszter és jelölők visszaállítása
            self._view_released = False
            self._on_view_raster_changed()
            if self._markers is not None:
                self._markers.refresh(self.gcp_model.gcps())

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        self._view_released = True
        self._deactivate_map_tool()
        if self._markers is not None:
            self._markers.clear()
        self.raster_view.canvas.close_dataset()
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# Kisegítő párbeszédablakok
# ---------------------------------------------------------------------------

class ManualPointDialog(QtWidgets.QDialog):
    """Kézi koordinátabevitel egy pontpárhoz."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Kézi koordinátabevitel")
        form = QtWidgets.QFormLayout(self)
        self.edit_id = QtWidgets.QLineEdit()
        self.spin_pixel = QtWidgets.QDoubleSpinBox()
        self.spin_pixel.setRange(-1e7, 1e7)
        self.spin_pixel.setDecimals(3)
        self.spin_line = QtWidgets.QDoubleSpinBox()
        self.spin_line.setRange(-1e7, 1e7)
        self.spin_line.setDecimals(3)
        self.spin_east = QtWidgets.QDoubleSpinBox()
        self.spin_east.setRange(0.0, 1e7)
        self.spin_east.setDecimals(3)
        self.spin_north = QtWidgets.QDoubleSpinBox()
        self.spin_north.setRange(0.0, 1e7)
        self.spin_north.setDecimals(3)
        self.spin_weight = QtWidgets.QDoubleSpinBox()
        self.spin_weight.setRange(0.001, 1000.0)
        self.spin_weight.setValue(1.0)
        self.chk_check = QtWidgets.QCheckBox("Kizárólag ellenőrzőpont")
        self.edit_note = QtWidgets.QLineEdit()
        form.addRow("Pontazonosító:", self.edit_id)
        form.addRow("Pixel (oszlop):", self.spin_pixel)
        form.addRow("Sor:", self.spin_line)
        form.addRow("EOV keleti:", self.spin_east)
        form.addRow("EOV északi:", self.spin_north)
        form.addRow("Súly:", self.spin_weight)
        form.addRow("", self.chk_check)
        form.addRow("Megjegyzés:", self.edit_note)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> Optional[Dict[str, Any]]:
        return {
            "gcp_id": self.edit_id.text().strip(),
            "pixel": self.spin_pixel.value(),
            "line": self.spin_line.value(),
            "easting": self.spin_east.value(),
            "northing": self.spin_north.value(),
            "weight": self.spin_weight.value(),
            "check": self.chk_check.isChecked(),
            "note": self.edit_note.text().strip(),
        }


class DefinitionDialog(QtWidgets.QDialog):
    """WKT2/PROJJSON/PROJ definíció beillesztése."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Jelölt hozzáadása definícióból")
        self.resize(620, 520)
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.edit_id = QtWidgets.QLineEdit(new_id("user"))
        self.edit_name = QtWidgets.QLineEdit()
        self.cmb_type = QtWidgets.QComboBox()
        self.cmb_type.addItems(["WKT2_2019", "PROJJSON", "PROJ", "EPSG", "WKT1"])
        self.edit_source = QtWidgets.QLineEdit()
        self.chk_verified = QtWidgets.QCheckBox(
            "A paraméterek hiteles, hivatkozott geodéziai forrásból származnak"
        )
        form.addRow("Azonosító:", self.edit_id)
        form.addRow("Név:", self.edit_name)
        form.addRow("Definíció típusa:", self.cmb_type)
        form.addRow("Forrás:", self.edit_source)
        form.addRow("", self.chk_verified)
        layout.addLayout(form)
        layout.addWidget(QtWidgets.QLabel("Definíció:"))
        self.edit_definition = QtWidgets.QPlainTextEdit()
        layout.addWidget(self.edit_definition, 1)
        layout.addWidget(QtWidgets.QLabel("Opcionális PROJ-pipeline a jelölt -> EOV művelethez:"))
        self.edit_pipeline = QtWidgets.QLineEdit()
        layout.addWidget(self.edit_pipeline)
        layout.addWidget(QtWidgets.QLabel("Megjegyzés:"))
        self.edit_notes = QtWidgets.QPlainTextEdit()
        self.edit_notes.setMaximumHeight(80)
        layout.addWidget(self.edit_notes)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> Optional[Dict[str, Any]]:
        definition = self.edit_definition.toPlainText().strip()
        if not definition:
            return None
        return {
            "id": self.edit_id.text().strip() or new_id("user"),
            "name": self.edit_name.text().strip() or "Felhasználói jelölt",
            "type": self.cmb_type.currentText(),
            "definition": definition,
            "pipeline": self.edit_pipeline.text().strip(),
            "verified": self.chk_verified.isChecked(),
            "source": self.edit_source.text().strip(),
            "notes": self.edit_notes.toPlainText().strip(),
        }
