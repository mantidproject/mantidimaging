# Copyright (C) 2021 ISIS Rutherford Appleton Laboratory UKRI
# SPDX - License - Identifier: GPL-3.0-or-later
from __future__ import annotations

import uuid
from logging import getLogger
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal, QUrl, QPoint, QDir
from PyQt6.QtGui import QIcon, QDragEnterEvent, QDropEvent, QDesktopServices, QFont, QPalette, QColor
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QDialog, QLabel, QMessageBox, QMenu, QFileDialog, QSplitter, \
    QTreeWidgetItem, QTreeWidget, QDockWidget, QWidget, QVBoxLayout, QApplication
from qt_material import apply_stylesheet

from mantidimaging.core.data import ImageStack
from mantidimaging.core.io.utility import find_first_file_that_is_possibly_a_sample
from mantidimaging.core.utility import finder
from mantidimaging.core.utility.command_line_arguments import CommandLineArguments
from mantidimaging.core.utility.projection_angle_parser import ProjectionAngleFileParser
from mantidimaging.core.utility.version_check import versions
from mantidimaging.gui.dialogs.multiple_stack_select.view import MultipleStackSelect
from mantidimaging.gui.mvp_base import BaseMainWindowView
from mantidimaging.gui.utility.qt_helpers import populate_menu
from mantidimaging.gui.widgets.dataset_selector_dialog.dataset_selector_dialog import DatasetSelectorDialog
from mantidimaging.gui.windows.add_images_to_dataset_dialog.view import AddImagesToDatasetDialog
from mantidimaging.gui.windows.image_load_dialog import ImageLoadDialog
from mantidimaging.gui.windows.main.nexus_save_dialog import NexusSaveDialog
from mantidimaging.gui.windows.main.presenter import MainWindowPresenter, Notification, StackId
from mantidimaging.gui.windows.main.presenter import Notification as PresNotification
from mantidimaging.gui.windows.main.image_save_dialog import ImageSaveDialog
from mantidimaging.gui.windows.move_stack_dialog.view import MoveStackDialog
from mantidimaging.gui.windows.nexus_load_dialog.view import NexusLoadDialog
from mantidimaging.gui.windows.operations import FiltersWindowView
from mantidimaging.gui.windows.stack_rename_dialog.view import StackRenameDialog
from mantidimaging.gui.windows.viewer_3d.view import MI3DViewerWindowView as MI3DViewer
from mantidimaging.gui.windows.recon import ReconstructWindowView
from mantidimaging.gui.windows.geometry import GeometryWindowView
from mantidimaging.gui.windows.settings.view import SettingsWindowView
from mantidimaging.gui.windows.spectrum_viewer.view import SpectrumViewerWindowView
from mantidimaging.gui.windows.live_viewer.view import LiveViewerWindowView
from mantidimaging.gui.windows.stack_choice.compare_presenter import StackComparePresenter
from mantidimaging.gui.windows.stack_properties_dialog.view import StackPropertiesDialog
from mantidimaging.gui.windows.stack_visualiser import StackVisualiserView
from mantidimaging.gui.windows.welcome_screen.presenter import WelcomeScreenPresenter
from mantidimaging.gui.windows.wizard.presenter import WizardPresenter
from mantidimaging.gui.widgets.gif_parameters import GifParametersWidget
from mantidimaging.__main__ import process_start_time

if TYPE_CHECKING:
    from mantidimaging.core.data.dataset import Dataset

RECON_GROUP_TEXT = "Recons"
SINO_TEXT = "Sinograms"

LOG = getLogger(__name__)
perf_logger = getLogger("perf." + __name__)
_applied_theme_state: tuple[Any, ...] | None = None


def _application_theme_state(app: QApplication) -> tuple[Any, ...]:
    return (app.font(), app.palette(), app.style().objectName(), app.styleSheet(), app.styleHints().colorScheme())


class QTreeDatasetWidgetItem(QTreeWidgetItem):

    def __init__(self, parent: QTreeWidget, dataset_id: UUID):
        self._id = dataset_id
        super().__init__(parent)

    @property
    def id(self):
        return self._id


class MainWindowView(BaseMainWindowView):
    NOT_THE_LATEST_VERSION = "This is not the latest version"

    model_changed = pyqtSignal()
    """Emitted when a new stack is created or an existing one deleted"""
    stack_modified = pyqtSignal()
    """Emitted when an existing stack is modified"""
    metadata_changed = pyqtSignal()
    """Emitted when the meta data is modified"""
    backend_message = pyqtSignal(bytes)
    """Emitted when a message is received from the backend"""

    menuFile: QMenu
    menuWorkflow: QMenu
    menuImage: QMenu
    menuHelp: QMenu
    menuView: QMenu
    menuTreeView: QMenu | None = None

    actionRecon: QAction
    actionFilters: QAction
    actionGeometry: QAction
    actionCompareImages: QAction
    actionSpectrumViewer: QAction
    actionViewer3d: QAction
    actionLiveViewer: QAction
    actionSampleLoadLog: QAction
    actionShutterCounts: QAction
    actionLoadProjectionAngles: QAction
    actionLoadDataset: QAction
    actionLoadImages: QAction
    actionLoadNeXusFile: QAction
    actionSaveImages: QAction
    actionSaveNeXusFile: QAction
    actionExportGIF: QAction
    actionSettings: QAction
    actionExit: QAction

    filters: FiltersWindowView | None = None
    recon: ReconstructWindowView | None = None
    geometry: GeometryWindowView | None = None
    spectrum_viewer: SpectrumViewerWindowView | None = None
    live_viewer_list: list[LiveViewerWindowView] = []
    settings_window: SettingsWindowView | None = None
    viewer3d: MI3DViewer | None = None
    welcome_presenter: WelcomeScreenPresenter | None = None
    welcome_dock: QDockWidget | None = None

    image_load_dialog: ImageLoadDialog | None = None
    image_save_dialog: ImageSaveDialog | None = None
    nexus_load_dialog: NexusLoadDialog | None = None
    nexus_save_dialog: NexusSaveDialog | None = None
    add_to_dataset_dialog: AddImagesToDatasetDialog | None = None
    move_stack_dialog: MoveStackDialog | None = None

    default_theme_enabled: int = 1
    wizard: WizardPresenter | None = None

    def __init__(self, open_dialogs: bool = True):
        super().__init__(None, "gui/ui/main_window.ui")

        self.menuView = self.menuBar().addMenu("View")

        self.setWindowTitle("Mantid Imaging")

        self.presenter = MainWindowPresenter(self)

        self.args = CommandLineArguments()

        if not self.args.path():
            self.create_welcome_screen()

        status_bar = self.statusBar()
        self.status_bar_label = QLabel("", self)
        status_bar.addPermanentWidget(self.status_bar_label)

        self.setup_shortcuts()
        self.update_shortcuts()
        self.setAcceptDrops(True)

        base_path = Path(finder.ROOT_PATH)
        self.open_dialogs = open_dialogs

        if self.open_dialogs and versions.is_prerelease():
            self.setWindowTitle("Mantid Imaging Unstable")
            image_path = "gui/ui/images/mantid_imaging_unstable_64px.png"
        else:
            image_path = "gui/ui/images/mantid_imaging_64px.png"
        bg_image = base_path / image_path
        self.setWindowIcon(QIcon(str(bg_image)))
        self.wizard = None

        # Recon and operation windows are launched from view using self.args
        # if passed as flags through cli once data is loaded
        if self.args.path():
            # DON'T OPEN WELCOME WINDOW
            for filepath in list(self.args.path()):
                self.presenter.load_stacks_from_folder(filepath)
        if self.args.live_viewer() != "":
            self.show_live_viewer(live_data_path=Path(self.args.live_viewer()))

        self.dataset_tree_widget = QTreeWidget()
        self.dataset_tree_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.dataset_tree_widget.customContextMenuRequested.connect(self._open_tree_menu)
        self.dataset_tree_widget.itemClicked.connect(self._bring_stack_tab_to_front)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.addWidget(self.dataset_tree_widget)

        self.dataset_tree_widget.setMinimumWidth(250)
        self.dataset_tree_widget.setMaximumWidth(300)
        self.dataset_tree_widget.setHeaderLabel("")

        self.setCentralWidget(self.splitter)

        self.tabifiedDockWidgetActivated.connect(self._on_tab_bar_clicked)

        self.presenter.do_update_UI()

    def create_welcome_screen(self) -> None:
        self.welcome_presenter = WelcomeScreenPresenter(self)
        self.welcome_screen = self.welcome_presenter.view
        self.welcome_screen.closed.connect(self.close_welcome_screen)
        self.welcome_dock = QDockWidget("About Mantid Imaging", self)
        self.welcome_dock.setWidget(self.welcome_screen)
        self._hide_dock_widget_title(self.welcome_dock)
        self.welcome_dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.welcome_dock.setStyleSheet("QDockWidget::title { background: transparent; }")
        self.welcome_dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea)

        self.welcome_dock.id = "welcome_screen"
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.welcome_dock)

    @staticmethod
    def _hide_dock_widget_title(dock: QDockWidget) -> None:
        hidden_title_bar = QWidget()
        hidden_title_bar.setLayout(QVBoxLayout())
        dock.setTitleBarWidget(hidden_title_bar)

    def refresh_welcome_links(self):
        """
        Called when the theme changes, so we can rebuild or re-color
        the welcome screen’s links if it's still visible.
        """
        if self.welcome_presenter:
            self.welcome_presenter.recolor_links()

    def apply_theme(self, theme: str, dark_mode: bool | None, font_family: str, extra_style: dict[str, Any]) -> None:
        """
        Apply theme to application, updating specific UI elements as needed.
        Use global theme state to avoid redundant updates wich may otherwise trigger unnecessary UI
        refreshes impacting system test performance.
        """
        global _applied_theme_state
        app = QApplication.instance()
        requested_state = (app, theme, dark_mode, font_family, tuple(sorted(extra_style.items())))
        if _applied_theme_state != (*requested_state, _application_theme_state(app)):
            font_size = int(extra_style['font_size'].replace('px', ''))
            app.setFont(QFont(font_family, font_size))
            if theme == 'Fusion':
                self.apply_fusion_theme(dark_mode)
            else:
                apply_stylesheet(app, theme=theme, invert_secondary=False, extra=extra_style)
                # qt-material uses px by default so need to switch to selected pt
                font_override = f'\n*, QGroupBox {{ font-size: {font_size}pt; }}'
                app.setStyleSheet(app.styleSheet() + font_override)
            _applied_theme_state = (*requested_state, _application_theme_state(app))
        self.refresh_welcome_links()

    @staticmethod
    def apply_fusion_theme(dark_mode: bool | None) -> None:
        app = QApplication.instance()
        if dark_mode is True:
            palette = QPalette()
            palette.setColor(QPalette.ColorRole.Window, QColor(53, 53, 53))
            palette.setColor(QPalette.ColorRole.WindowText, Qt.GlobalColor.white)
            palette.setColor(QPalette.ColorRole.Base, QColor(25, 25, 25))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor(53, 53, 53))
            palette.setColor(QPalette.ColorRole.ToolTipBase, Qt.GlobalColor.black)
            palette.setColor(QPalette.ColorRole.ToolTipText, Qt.GlobalColor.white)
            palette.setColor(QPalette.ColorRole.Text, Qt.GlobalColor.white)
            palette.setColor(QPalette.ColorRole.Button, QColor(53, 53, 53))
            palette.setColor(QPalette.ColorRole.ButtonText, Qt.GlobalColor.white)
            palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.red)
            palette.setColor(QPalette.ColorRole.Link, QColor(42, 130, 218))
            palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
            palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.black)
            disabled = QPalette.ColorGroup.Disabled
            disabled_text = QColor(127, 127, 127)
            palette.setColor(disabled, QPalette.ColorRole.WindowText, disabled_text)
            palette.setColor(disabled, QPalette.ColorRole.Text, disabled_text)
            palette.setColor(disabled, QPalette.ColorRole.ButtonText, disabled_text)
            palette.setColor(disabled, QPalette.ColorRole.Button, QColor(45, 45, 45))
            app.setPalette(palette)
        elif dark_mode is False:
            app.styleHints().setColorScheme(Qt.ColorScheme.Light)
            app.setPalette(QPalette(QColor("#efefef")))

        ui_dir = Path(finder.ROOT_PATH) / "gui/ui"
        QDir.setSearchPaths("miicons", [str(ui_dir / "images")])
        stylesheet = (ui_dir / "fusion_checkboxes.qss").read_text(encoding="utf-8")
        app.setStyle("Fusion")
        app.setStyleSheet(stylesheet)

    def show_welcome_screen(self, show: bool = True):
        if self.welcome_dock:
            if show:
                self.welcome_dock.show()
                self.welcome_dock.repaint()
            else:
                self.welcome_dock.hide()

    def _window_ready(self) -> None:
        if perf_logger.isEnabledFor(1):
            perf_logger.info(f"Mantid Imaging ready in {time.monotonic() - process_start_time}")
        super()._window_ready()

    def show_about(self) -> None:
        if self.welcome_dock is None:
            self.create_welcome_screen()

        if self.welcome_dock:
            self.welcome_dock.setVisible(True)

            if self.presenter.has_active_stacks:
                self.presenter._tabify_stack_window(self.welcome_dock)

    def setup_shortcuts(self) -> None:
        self.actionLoadDataset.triggered.connect(self.show_image_load_dialog)
        self.actionLoadImages.triggered.connect(self.load_image_stack)
        self.actionLoadNeXusFile.triggered.connect(self.show_nexus_load_dialog)
        self.actionSampleLoadLog.triggered.connect(self.load_sample_log_dialog)
        self.actionShutterCounts.triggered.connect(self.load_shuttercounts_dialog)
        self.actionLoadProjectionAngles.triggered.connect(self.load_projection_angles)
        self.actionSaveImages.triggered.connect(self.show_image_save_dialog)
        self.actionSaveNeXusFile.triggered.connect(self.show_nexus_save_dialog)
        self.actionExportGIF.triggered.connect(self.export_gif_from_active_stack)
        self.actionExit.triggered.connect(self.close)

        self.menuImage.aboutToShow.connect(self.populate_image_menu)

        self.actionOnlineDocumentation.triggered.connect(self.open_online_documentation)
        self.actionAbout.triggered.connect(self.show_about)
        self.actionWizard.triggered.connect(self.show_wizard)

        self.actionFilters.triggered.connect(self.show_filters_window)
        self.actionRecon.triggered.connect(self.show_recon_window)
        self.actionGeometry.triggered.connect(self.show_geometry_window)
        self.actionSpectrumViewer.triggered.connect(self.show_spectrum_viewer_window)
        self.actionViewer3d.triggered.connect(self.open_3d_viewer)
        self.actionLiveViewer.triggered.connect(self.live_view_choose_directory)
        self.actionSettings.triggered.connect(self.show_settings_window)
        self.actionSpectrumViewer.triggered.connect(self.show_spectrum_viewer_window)

        self.actionCompareImages.triggered.connect(self.show_stack_select_dialog)

        self.model_changed.connect(self.update_shortcuts)

        self.actionResetLayout = QAction("Reset Layout", self)
        self.actionResetLayout.setShortcut("Ctrl+Shift+R")
        self.actionResetLayout.triggered.connect(self.reset_layout)

        # Spectrum Viewer
        self.actionSpectrumViewer.setShortcut("Ctrl+P")

        # Add to View menu (menuView always exists now)
        self.menuView.addAction(self.actionResetLayout)

    def populate_image_menu(self) -> None:
        self.menuImage.clear()
        current_stack = self.current_showing_stack()
        if current_stack is None:
            self.menuImage.addAction("No stack loaded!")
        else:
            populate_menu(self.menuImage, current_stack.actions)

    def current_showing_stack(self) -> StackVisualiserView | None:
        for stack in self.findChildren(StackVisualiserView):
            if not stack.visibleRegion().isEmpty():
                return stack
        return None

    def update_shortcuts(self) -> None:
        datasets = list(self.presenter.datasets)
        has_datasets = len(datasets) > 0

        self.actionSaveImages.setEnabled(has_datasets)
        self.actionSaveNeXusFile.setEnabled(has_datasets)
        self.actionExportGIF.setEnabled(has_datasets)
        self.actionSampleLoadLog.setEnabled(has_datasets)
        self.actionShutterCounts.setEnabled(has_datasets)
        self.actionLoadProjectionAngles.setEnabled(has_datasets)
        self.menuWorkflow.setEnabled(has_datasets)
        self.menuImage.setEnabled(has_datasets)

    @staticmethod
    def open_online_documentation() -> None:
        url = QUrl("https://mantidproject.github.io/mantidimaging/")
        QDesktopServices.openUrl(url)

    def show_image_load_dialog(self) -> None:
        self.image_load_dialog = ImageLoadDialog(self)
        self.image_load_dialog.show()

    def show_image_load_dialog_with_path(self, file_path: Path) -> bool:
        """
        Open the dataset loading dialog with a given file_path preset as the sample
        """
        sample_file = find_first_file_that_is_possibly_a_sample(file_path)
        if sample_file is None:
            sample_file = find_first_file_that_is_possibly_a_sample(file_path.parent)
        if sample_file is not None:
            self.image_load_dialog = ImageLoadDialog(self)
            self.image_load_dialog.presenter.do_update_sample(str(sample_file))
            self.image_load_dialog.show()
        return sample_file is not None

    def show_nexus_load_dialog(self) -> None:
        self.nexus_load_dialog = NexusLoadDialog(self)
        self.nexus_load_dialog.show()

    def show_wizard(self) -> None:
        if self.wizard is None:
            self.wizard = WizardPresenter(self)
        self.wizard.show()

    @staticmethod
    def _get_file_name(caption: str, file_filter: str = "All (*.*)") -> str:
        if file_filter == "All (*.*)":
            full_filter = file_filter
        else:
            full_filter = f"{file_filter};;All (*.*)"
        selected_file, _ = QFileDialog.getOpenFileName(caption=caption, filter=full_filter, initialFilter=file_filter)
        return selected_file

    def load_image_stack(self) -> None:
        # Open file dialog
        selected_file = self._get_file_name("Image", "Image File (*.tif *.tiff)")

        # Cancel/Close was clicked
        if selected_file == "":
            return

        self.presenter.load_image_stack(selected_file)

        self.close_welcome_screen()

    def load_sample_log_dialog(self) -> None:
        stack_selector = DatasetSelectorDialog(main_window=self,
                                               title="Stack Selector",
                                               message="Which stack is the log being loaded for?",
                                               show_stacks=True)
        # Was closed without accepting (e.g. via x button or ESC)
        if QDialog.DialogCode.Accepted != stack_selector.exec():
            return

        stack_to_add_log_to = stack_selector.selected_id

        if stack_to_add_log_to is None:
            QMessageBox.critical(self, "Error", "No stack selected.")
            return

        # Open file dialog
        selected_file = self._get_file_name("Log to be loaded", "Log File (*.txt *.log *.csv)")

        # Cancel/Close was clicked
        if selected_file == "":
            return

        self.presenter.add_log_to_sample(stack_id=stack_to_add_log_to, log_file=Path(selected_file))
        self.stack_modified.emit()
        if self.recon is not None:
            # Update recon with log
            self.recon.activateWindow()
            self.recon.raise_()
            presenter = getattr(self.recon, 'presenter', None)
            if presenter:
                uuid = getattr(self.recon.stackSelector, 'current', lambda: None)() if hasattr(
                    self.recon, 'stackSelector') else None
                if uuid and hasattr(presenter, 'set_current_stack'):
                    presenter.set_current_stack(uuid)
                for method_name, kwargs in [('_update_geometry_dependent_ui', {}),
                                            ('do_preview_reconstruct_slice', {
                                                'reset_roi': True
                                            }), ('do_update_projection', {})]:
                    method = getattr(presenter, method_name, None)
                    if callable(method):
                        method(**kwargs)
        QMessageBox.information(self, "Load complete",
                                f"{selected_file} was loaded as a log into {stack_to_add_log_to}.")

    def load_shuttercounts_dialog(self) -> None:
        stack_selector = DatasetSelectorDialog(main_window=self,
                                               title="Stack Selector",
                                               message="Which stack is the shutter count file being loaded for?",
                                               show_stacks=True)
        # Was closed without accepting (e.g. via x button or ESC)
        if QDialog.DialogCode.Accepted != stack_selector.exec():
            return
        stack_to_add_shuttercounts_to = stack_selector.selected_id

        if stack_to_add_shuttercounts_to is None:
            QMessageBox.critical(self, "Error", "No stack selected.")
            return

        # Open file dialog
        selected_file = self._get_file_name("Shutter count file to be loaded", "Shutter count File (*.txt *.csv)")

        # Cancel/Close was clicked
        if selected_file == "":
            return

        self.presenter.add_shuttercounts_to_sample(stack_id=stack_to_add_shuttercounts_to,
                                                   shuttercount_file=Path(selected_file))
        QMessageBox.information(
            self, "Load complete",
            f"{selected_file} was loaded as a shutter count file into {stack_to_add_shuttercounts_to}.")
        if self.spectrum_viewer:
            self.spectrum_viewer.handle_shuttercount_change()

    LOAD_PROJECTION_ANGLES_DIALOG_MESSAGE = "Which stack are the projection angles in DEGREES being loaded for?"
    LOAD_PROJECTION_ANGLES_FILE_DIALOG_CAPTION = "File with projection angles in DEGREES"

    def load_projection_angles(self) -> None:
        stack_selector = DatasetSelectorDialog(main_window=self,
                                               title="Stack Selector",
                                               message=self.LOAD_PROJECTION_ANGLES_DIALOG_MESSAGE,
                                               show_stacks=True)
        # Was closed without accepting (e.g. via x button or ESC)
        if QDialog.DialogCode.Accepted != stack_selector.exec():
            return

        stack_id = stack_selector.selected_id

        if stack_id is None:
            QMessageBox.critical(self, "Error", "No stack selected.")
            return

        selected_file = self._get_file_name(self.LOAD_PROJECTION_ANGLES_FILE_DIALOG_CAPTION)
        if selected_file == "":
            return

        pafp = ProjectionAngleFileParser(selected_file)
        projection_angles = pafp.get_projection_angles()

        self.presenter.add_projection_angles_to_sample(stack_id, projection_angles)
        QMessageBox.information(self, "Load complete", f"Angles from {selected_file} were loaded into "
                                f"{stack_id}.")

    def close_welcome_screen(self):
        if self.welcome_dock:
            self.removeDockWidget(self.welcome_dock)
            self.welcome_dock.setParent(None)
            self.welcome_dock = None
            self.welcome_screen = None
            self.welcome_presenter = None

    def execute_image_file_save(self) -> None:
        self.presenter.notify(PresNotification.IMAGE_FILE_SAVE)

    def execute_image_file_load(self) -> None:
        self.presenter.notify(PresNotification.IMAGE_FILE_LOAD)

    def execute_nexus_load(self) -> None:
        self.presenter.notify(PresNotification.NEXUS_LOAD)

    def execute_nexus_save(self) -> None:
        self.presenter.notify(PresNotification.NEXUS_SAVE)

    def execute_add_to_dataset(self) -> None:
        self.presenter.notify(PresNotification.DATASET_ADD)

    def execute_move_stack(self, origin_dataset_id: uuid.UUID, stack_id: uuid.UUID, destination_stack_type: str,
                           destination_dataset_id: uuid.UUID) -> None:
        self.presenter.notify(PresNotification.MOVE_STACK,
                              origin_dataset_id=origin_dataset_id,
                              stack_id=stack_id,
                              destination_stack_type=destination_stack_type,
                              destination_dataset_id=destination_dataset_id)

    def execute_rename_dataset(self, origin_dataset_stack: Dataset | ImageStack, new_dataset_name: str) -> None:
        self.presenter.notify(PresNotification.RENAME_DATASET,
                              origin_dataset_stack=origin_dataset_stack,
                              new_name=new_dataset_name)

    def show_image_save_dialog(self) -> None:
        self.image_save_dialog = ImageSaveDialog(self, self.stack_list, self.selected_stack_from_tree)
        self.image_save_dialog.show()

    def show_nexus_save_dialog(self) -> None:
        self.nexus_save_dialog = NexusSaveDialog(self, self.presenter.datasets)
        self.nexus_save_dialog.show()

    def show_settings_window(self) -> None:
        if not self.settings_window:
            self.settings_window = SettingsWindowView(self)
            self.settings_window.show()
        else:
            self.settings_window.activateWindow()
            self.settings_window.raise_()
            self.settings_window.show()

    def show_recon_window(self) -> None:
        self.close_welcome_screen()

        if not self.recon:
            self.recon = ReconstructWindowView(self)
            self.recon.show()
        else:
            self.recon.activateWindow()
            self.recon.raise_()
            self.recon.show()

    def show_geometry_window(self) -> None:
        self.close_welcome_screen()

        if not self.geometry:
            self.geometry = GeometryWindowView(self)
            self.geometry.geometry_changed.connect(self.handle_geometry_changed)
            self.geometry.show()
        else:
            self.geometry.activateWindow()
            self.geometry.raise_()
            self.geometry.show()

    def handle_geometry_changed(self) -> None:
        self.metadata_changed.emit()
        if self.recon is not None:
            self.recon.presenter.on_geometry_updated()

    def show_filters_window(self) -> None:
        if not self.filters:
            self.filters = FiltersWindowView(self)
            self.filters.filter_applied.connect(self.stack_modified.emit)
            self.filters.show()
        else:
            self.filters.activateWindow()
            self.filters.raise_()

    def show_spectrum_viewer_window(self) -> None:
        if not self.spectrum_viewer:
            self.spectrum_viewer = SpectrumViewerWindowView(self)
            self.spectrum_viewer.show()
        else:
            self.spectrum_viewer.activateWindow()
            self.spectrum_viewer.raise_()
            self.spectrum_viewer.show()

    def open_3d_viewer(self):
        self.viewer3d = MI3DViewer(self)
        self.viewer3d.show()

    def live_view_choose_directory(self) -> None:
        caption = "Choose live data directory"
        live_data_directory: str = QFileDialog.getExistingDirectory(self,
                                                                    caption=caption,
                                                                    options=QFileDialog.Option.ShowDirsOnly)
        if live_data_directory != "":
            self.show_live_viewer(Path(live_data_directory))

    def show_live_viewer(self, live_data_path: Path) -> None:
        live_viewer = LiveViewerWindowView(self, live_data_path)
        self.live_viewer_list.append(live_viewer)
        self.live_viewer_list[-1].show()

    @property
    def stack_list(self) -> list[StackId]:
        return self.presenter.stack_visualiser_list

    @property
    def selected_stack_from_tree(self) -> uuid.UUID | None:
        selected_id = self._tree_item_id(self.dataset_tree_widget.currentItem())
        if selected_id is None:
            return None

        if selected_id in self.presenter.all_stack_ids:
            return selected_id

        return None

    @staticmethod
    def _tree_item_id(item: QTreeWidgetItem | None) -> uuid.UUID | None:
        if isinstance(item, QTreeDatasetWidgetItem):
            return item.id
        return None

    @property
    def stack_names(self) -> list[str]:
        return self.presenter.stack_visualiser_names

    def get_stack_visualiser(self, stack_uuid) -> StackVisualiserView:
        return self.presenter.get_stack_visualiser(stack_uuid)

    def get_stack(self, stack_uuid: uuid.UUID) -> ImageStack | None:
        return self.presenter.get_stack(stack_uuid)

    def get_dataset_id_from_stack_uuid(self, stack_id: uuid.UUID) -> uuid.UUID:
        return self.presenter.get_dataset_id_for_stack(stack_id)

    def get_dataset(self, dataset_id: uuid.UUID) -> Dataset | None:
        return self.presenter.get_dataset(dataset_id)

    def get_all_stacks(self) -> list[ImageStack]:
        return self.presenter.get_all_stacks()

    def get_all_180_projections(self) -> list[ImageStack]:
        return self.presenter.get_all_180_projections()

    def get_stack_history(self, stack_uuid) -> dict[str, Any]:
        return self.presenter.get_stack_visualiser_history(stack_uuid)

    def create_new_stack(self, images: ImageStack) -> None:
        self.presenter.create_single_tabbed_images_stack(images)

    def get_stack_with_images(self, images: ImageStack) -> StackVisualiserView:
        return self.presenter.get_stack_with_images(images)

    def create_stack_window(self,
                            stack: ImageStack,
                            position: Qt.DockWidgetArea = Qt.DockWidgetArea.RightDockWidgetArea,
                            floating: bool = False) -> StackVisualiserView:
        self.close_welcome_screen()
        stack.make_name_unique(self.stack_names)
        stack_vis = StackVisualiserView(self, stack)

        # this puts the new stack window into the centre of the window
        self.splitter.addWidget(stack_vis)
        self.setCentralWidget(self.splitter)

        # add the dock widget into the main window
        self.addDockWidget(position, stack_vis)

        stack_vis.setFloating(floating)

        self.presenter.add_stack_to_dictionary(stack_vis)
        return stack_vis

    def rename_stack(self, current_name: str, new_name: str) -> None:
        self.presenter.notify(PresNotification.RENAME_STACK, current_name=current_name, new_name=new_name)

    def closeEvent(self, event) -> None:
        """
        Handles a request to quit the application from the user.
        """
        should_close = True

        if self.presenter.has_active_stacks and self.open_dialogs:
            should_close = self.show_question_dialog("Quit", "Are you sure you want to quit with loaded data?")

        if should_close:
            super().closeEvent(event)
            # Close additional windows which do not have the MainWindow as parent
            if self.recon:
                self.recon.close()
            if self.geometry:
                self.geometry.close()
            while self.live_viewer_list:
                self.live_viewer_list[-1].close()
            if self.spectrum_viewer:
                self.spectrum_viewer.close()
            if self.filters:
                self.filters.close()
            if self.settings_window:
                self.settings_window.close()
            if self.viewer3d:
                self.viewer3d.close()

        else:
            # Ignore the close event, keeping window open
            event.ignore()

    def cleanup(self) -> None:
        # Release shared memory from loaded stacks
        for stack in self.get_all_stacks():
            stack.cleanup()

    def uncaught_exception(self, user_error_msg: str, log_error_msg: str) -> None:
        getLogger(__name__).error(log_error_msg)
        self.show_error_dialog(f"Uncaught exception {user_error_msg}")

    def show_stack_select_dialog(self) -> StackComparePresenter | None:
        dialog = MultipleStackSelect(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            stack_one_id: UUID | None = dialog.stack_one.current()
            stack_two_id: UUID | None = dialog.stack_two.current()

            if stack_one_id is not None and stack_two_id is not None:
                one = self.presenter.get_stack(stack_one_id)
                two = self.presenter.get_stack(stack_two_id)

                if one is not None and two is not None:
                    stack_choice: StackComparePresenter = StackComparePresenter(one, two, self)
                    stack_choice.show()
                    return stack_choice
        return None

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            file_path = Path(url.toLocalFile())
            if not file_path.exists():
                continue
            if file_path.is_dir():
                sample_loading = self.show_image_load_dialog_with_path(file_path)
                if not sample_loading:
                    QMessageBox.critical(
                        self, "Load not possible!", "Please provide a directory that has .tif or .tiff files in it, or "
                        "a sub directory that do not contain dark, flat, or 180 in their title name, that represents a"
                        " sample.")
                    return
            else:
                QMessageBox.critical(self, "Load not possible!", "Please drag and drop only folders/directories!")
                return

    def ask_to_use_closest_to_180(self, diff_rad: float) -> bool:
        """
        Asks the user if they want to use the projection that is closest to 180 degrees as the 180deg.
        :param diff_rad: The difference from the closest projection to 180 in radians.
        :return: True if the answer wants to use the closest projection, False otherwise.
        """
        diff_deg = round(np.rad2deg(diff_rad), 2)
        response = self.show_question_dialog(
            "180 Projection",
            f"Unable to find a 180 degree projection. The closest projection is {str(diff_deg)} degrees away from 180. "
            f"Use anyway?")
        return response

    def clear_dataset_tree_widget(self) -> None:
        self.dataset_tree_widget.clear()

    def add_toplevel_item_to_dataset_tree_widget(self, title: str, id: uuid.UUID) -> QTreeDatasetWidgetItem:
        item = self.new_dataset_tree_widget_item(title, id, self.dataset_tree_widget)
        return item

    def add_item_to_dataset_tree_widget(self, title: str, id: uuid.UUID,
                                        parent_item: QTreeDatasetWidgetItem) -> QTreeDatasetWidgetItem:
        item = self.new_dataset_tree_widget_item(title, id, parent_item)
        parent_item.setExpanded(True)
        return item

    @staticmethod
    def new_dataset_tree_widget_item(title: str, id: uuid.UUID,
                                     parent_item: QTreeDatasetWidgetItem | QTreeWidget) -> QTreeDatasetWidgetItem:
        dataset_tree_item = QTreeDatasetWidgetItem(parent_item, id)
        dataset_tree_item.setText(0, title)
        return dataset_tree_item

    @staticmethod
    def get_sinograms_item(parent: QTreeDatasetWidgetItem) -> QTreeDatasetWidgetItem | None:
        """
        Tries to look for a sinograms entry in a dataset tree view item.
        :return: The sinograms entry if found, None otherwise.
        """
        for i in range(parent.childCount()):
            child = parent.child(i)
            if child.text(0) == SINO_TEXT:
                return cast(QTreeDatasetWidgetItem, child)
        return None

    def _open_tree_menu(self, position: QPoint) -> None:
        """
        Opens the tree view menu.
        :param position: The position of the cursor when the menu was opened relative to the main window.
        """
        self.menuTreeView = QMenu()

        if self.dataset_tree_widget.itemAt(position) is not None:
            if (self.dataset_tree_widget.itemAt(position).id in self.presenter.all_stack_ids
                    or self.dataset_tree_widget.itemAt(position).id in self.presenter.all_dataset_ids):
                add_action = self.menuTreeView.addAction("Add / Replace Stack")
                add_action.triggered.connect(self._add_images_to_existing_dataset)
                delete_action = self.menuTreeView.addAction("Delete")
                delete_action.triggered.connect(self._delete_container)
            if self.dataset_tree_widget.itemAt(position).id in self.presenter.all_dataset_ids:
                rename_action = self.menuTreeView.addAction("Rename Dataset")
                rename_action.triggered.connect(self._rename_dataset)
            if self.dataset_tree_widget.itemAt(position).id in self.presenter.all_stack_ids:
                properties_action = self.menuTreeView.addAction("Stack Properties")
                properties_action.triggered.connect(self._stack_properties)
                move_action = self.menuTreeView.addAction("Move Stack")
                move_action.triggered.connect(self._move_stack)
                rename_action = self.menuTreeView.addAction("Rename Stack")
                rename_action.triggered.connect(self._rename_dataset)

            self.menuTreeView.exec(self.dataset_tree_widget.viewport().mapToGlobal(position))

    def _delete_container(self) -> None:
        """
        Sends the signal to the presenter to delete data corresponding with an item on the dataset tree view.
        """
        container_id = self.dataset_tree_widget.selectedItems()[0].id
        self.presenter.notify(PresNotification.REMOVE_STACK, container_id=container_id)

    def _add_images_to_existing_dataset(self) -> None:
        """
        Notifies presenter to add image stack of dataset of the selected item.
        """
        container_id = self.dataset_tree_widget.selectedItems()[0].id
        self.presenter.notify(PresNotification.SHOW_ADD_STACK_DIALOG, container_id=container_id)

    def _move_stack(self) -> None:
        stack_id = self.dataset_tree_widget.selectedItems()[0].id
        self.presenter.notify(PresNotification.SHOW_MOVE_STACK_DIALOG, stack_id=stack_id)

    def _stack_properties(self) -> None:
        stack_id = self.dataset_tree_widget.selectedItems()[0].id
        self.presenter.notify(PresNotification.SHOW_PROPERTIES_DIALOG, stack_id=stack_id)

    def _rename_dataset(self) -> None:
        stack_id = self.dataset_tree_widget.selectedItems()[0].id
        self.presenter.notify(PresNotification.SHOW_RENAME_DIALOG, stack_id=stack_id)

    def _bring_stack_tab_to_front(self, item: QTreeDatasetWidgetItem) -> None:
        """
        Sends the signal to the presenter to bring a make a stack tab visible and bring it to the front.
        :param item: The QTreeDatasetWidgetItem that was clicked.
        """
        self.presenter.notify(PresNotification.FOCUS_TAB, stack_id=item.id)

    def add_recon_to_dataset(self, recon_data: ImageStack, stack_id: uuid.UUID) -> None:
        self.presenter.notify(PresNotification.ADD_RECON, recon_data=recon_data, stack_id=stack_id)

    @staticmethod
    def add_recon_group(dataset_item: QTreeDatasetWidgetItem, recon_id: uuid.UUID) -> QTreeDatasetWidgetItem:
        """
        Adds a recon group to a dataset item in the tree view.
        :param dataset_item: The dataset item.
        :return: The recon group that was added.
        """
        recon_group = QTreeDatasetWidgetItem(dataset_item, recon_id)
        recon_group.setText(0, RECON_GROUP_TEXT)
        dataset_item.addChild(recon_group)
        recon_group.setExpanded(True)
        return recon_group

    @staticmethod
    def get_recon_group(dataset_item: QTreeDatasetWidgetItem) -> QTreeDatasetWidgetItem | None:
        """
        Looks for an existing recon group in a dataset tree view item.
        :param dataset_item: The dataset item to look for the recon group in.
        :return: The recon group if found.
        """
        for i in range(dataset_item.childCount()):
            child = dataset_item.child(i)
            if child.text(0) == RECON_GROUP_TEXT:
                return cast(QTreeDatasetWidgetItem, child)
        return None

    def get_dataset_tree_view_item(self, dataset_id: uuid.UUID) -> QTreeDatasetWidgetItem:
        """
        Looks for the dataset tree view item matching a given ID.
        :param dataset_id: The dataset ID.
        :return: The tree view item if found.
        """
        top_level_item_count = self.dataset_tree_widget.topLevelItemCount()
        for i in range(top_level_item_count):
            top_level_item = self.dataset_tree_widget.topLevelItem(i)
            if top_level_item is not None and getattr(top_level_item, "id", None) == dataset_id:
                return cast(QTreeDatasetWidgetItem, top_level_item)
        raise RuntimeError(f"Unable to find dataset with ID {dataset_id}")

    @property
    def sino_text(self) -> str:
        """
        :return: The sinogram entry text. Used to avoid circular imports.
        """
        return SINO_TEXT

    def show_add_stack_to_existing_dataset_dialog(self, dataset_id: uuid.UUID) -> None:
        """
        Displays the dialog for adding an image stack to an existing dataset.
        :param dataset_id: The ID of the dataset to update.
        """
        dataset = self.presenter.get_dataset(dataset_id)
        if dataset is None:
            raise RuntimeError(f"Unable to find dataset with ID {dataset_id}")
        self.add_to_dataset_dialog = AddImagesToDatasetDialog(self, dataset_id, dataset.name)
        self.add_to_dataset_dialog.show()

    def _on_tab_bar_clicked(self, stack: StackVisualiserView) -> None:
        self.presenter.notify(Notification.TAB_CLICKED, stack=stack)

    def show_move_stack_dialog(self, origin_dataset_id: uuid.UUID, stack_id: uuid.UUID, origin_dataset_name: str,
                               stack_data_type: str) -> None:
        self.move_stack_dialog = MoveStackDialog(self, origin_dataset_id, stack_id, origin_dataset_name,
                                                 stack_data_type)
        self.move_stack_dialog.show()

    def show_stack_properties_dialog(self, stack_id: uuid.UUID, origin_dataset: Dataset, stack_data_type: str) -> None:
        stack = self.presenter.model.get_images_by_uuid(stack_id)
        assert stack is not None
        stack_properties_dialog = StackPropertiesDialog(self, stack, origin_dataset, stack_data_type)
        stack_properties_dialog.show()

    def show_dataset_rename_dialog(self, stack: ImageStack | Dataset) -> None:
        stack_rename_dialog = StackRenameDialog(self, stack)
        stack_rename_dialog.show()

    def reset_layout(self):
        """Close and reopen all stacks, showing critical GUI errors for unsuccessful actions."""
        try:
            # Close all open stack windows
            for vis in list(self.presenter.stack_visualisers.values()):
                vis.close()
            self.presenter.stack_visualisers.clear()

            # Get all stacks
            stacks = self.get_all_stacks()
            if not stacks:
                QMessageBox.critical(self, "Error", "No stacks detected.")
                return

            # Recreate all stacks
            for stack in stacks:
                self.create_new_stack(stack)

        except (AttributeError, RuntimeError, TypeError) as unexpected_error:
            QMessageBox.critical(self, "Error",
                                 f"Reset Layout could not completely reset the stacks.\n\nDetails: {unexpected_error}")

    def show_gif_parameters_dialog(self, image_stack: ImageStack, optimal_skip: int) -> tuple[int, float, bool]:
        """
        Show GIF parameters dialog and return user selections

        :param image_stack: The image stack to create the GIF from
        :param optimal_skip: The optimal frame skip step value calculated for the image stack
        :return: A tuple containing (frame_skip, rotation_duration, accepted) where:
                 - frame_skip: The selected frame skip value
                 - rotation_duration: Total animation duration in seconds
                 - accepted: Whether the user clicked OK (True) or Cancel (False)
        """
        dialog = GifParametersWidget(self, image_stack, optimal_skip)
        result = dialog.exec()
        return (dialog.get_frame_skip(), dialog.get_duration(), result == QDialog.DialogCode.Accepted)

    def get_gif_output_path(self, image_stack: ImageStack) -> str:
        """
        Show file save dialog to get GIF output path from user

        :param image_stack: The image stack to create the GIF from (used for default filename/directory)
        :return: The selected output file path, or empty string if user cancelled
        """
        if image_stack.filenames:
            default_dir = str(image_stack.filenames[0].parent)
        else:
            default_dir = str(Path.home())
        default_filename = f"{image_stack.name}.gif"
        default_path = str(Path(default_dir) / default_filename)

        output_path, _ = QFileDialog.getSaveFileName(self, "Save GIF", default_path, "GIF Files (*.gif)")
        return output_path

    def export_gif_from_active_stack(self) -> None:
        """
        Export the currently displayed stack as an animated GIF.
        Displays warning if no stack is currently visible.
        """
        active_stack = self.current_showing_stack()
        if active_stack is None:
            QMessageBox.warning(self, "No Stack Selected", "Please select a stack to export")
            return
        self.presenter._create_gif(active_stack.presenter.images)
