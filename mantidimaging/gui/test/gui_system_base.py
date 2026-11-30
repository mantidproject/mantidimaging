# Copyright (C) 2021 ISIS Rutherford Appleton Laboratory UKRI
# SPDX - License - Identifier: GPL-3.0-or-later
from __future__ import annotations

from pathlib import Path
import logging
import unittest
from unittest import mock

from PyQt6 import QtCore
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QInputDialog, QDialog
import pytest
import pyqtgraph as pg

from mantidimaging.core.utility.data_containers import FILE_TYPES
from mantidimaging.test_helpers.qt_test_message_handler import qt_message_handler

from mantidimaging.core.utility.leak_tracker import leak_tracker
from mantidimaging.gui.windows.main import MainWindowView
from mantidimaging.test_helpers.qt_test_helpers import wait_until
from mantidimaging.test_helpers import start_qapplication, mock_versions

LOAD_SAMPLE = str(Path.home()) + "/mantidimaging-data/ISIS/IMAT/IMAT00010675/Tomo/IMAT_Flower_Tomo_000000.tif"
LOAD_SAMPLE_FOLDER = str(Path.home()) + "/mantidimaging-data/ISIS/IMAT/IMAT00010675/Tomo/"
LOAD_SAMPLE_MISSING_MESSAGE = """Data not present, please clone to your home directory e.g.
git clone https://github.com/mantidproject/mantidimaging-data.git"""

SHOW_DELAY = 10  # Can be increased to watch tests
SHORT_DELAY = 100

QtCore.qInstallMessageHandler(qt_message_handler)
LOG = logging.getLogger(__name__)


@mock_versions
@pytest.mark.system
@unittest.skipUnless(Path(LOAD_SAMPLE).exists(), LOAD_SAMPLE_MISSING_MESSAGE)
@unittest.skipUnless(Path(LOAD_SAMPLE_FOLDER).exists(), LOAD_SAMPLE_MISSING_MESSAGE)
@start_qapplication
class GuiSystemBase(unittest.TestCase):
    app: QApplication
    leak_count_limit: int = 0

    def setUp(self) -> None:
        leak_tracker.clear()
        self.main_window = MainWindowView()
        self.main_window.show()
        QTest.qWait(SHORT_DELAY)

    def tearDown(self) -> None:
        """
        Closes the main window
        Will report any leaked images
        Expects all other windows to be closed, otherwise will raise a RuntimeError
        """
        self._check_no_open_dialogs()

        QTimer.singleShot(SHORT_DELAY, lambda: self._click_messageBox("Yes"))
        self.main_window.close()
        wait_until(lambda: not self.main_window.isVisible(),
                   delay=0.05,
                   max_retry=60,
                   message="Main window did not close within 3 seconds")
        self.assertDictEqual(self.main_window.presenter.model.datasets, {})
        del self.main_window
        # Clear stored views to avoid build-up in graveyard slowing down subsequent tests on rebuild
        pg.ViewBox.AllViews.clear()
        pg.ViewBox.NamedViews.clear()

        # if self._outcome.result._excinfo is None then there were no AssertionErrors during the test
        test_error = self._outcome.result._excinfo  # type: ignore

        # if the test passed but there were some leaked objects, log basic info
        if test_error is None and (leak_count := leak_tracker.count()):
            LOG.warning(f"\nItems still alive: {leak_count}")
            leak_tracker.pretty_print(debug_init=False, debug_owners=False, trace_depth=5)
            # if too many objects leaked, log debug info
            if leak_count > self.leak_count_limit:
                LOG.info("details:")
                leak_tracker.pretty_print(debug_init=True, debug_owners=True, trace_depth=5)
                raise RuntimeError(f"Too many leaked objects: {leak_count}")

        for widget in self.app.topLevelWidgets():
            if widget.isVisible():
                raise RuntimeError(f"\n\nWindow still open {widget=}")

    @classmethod
    def _check_no_open_dialogs(cls) -> None:
        QTest.qWait(SHORT_DELAY)
        for widget in cls.app.topLevelWidgets():
            if widget.isVisible():
                if isinstance(widget, QMessageBox):
                    raise RuntimeError(f"QMessageBox is visible: {widget.text()}")
                if isinstance(widget, QDialog):
                    raise RuntimeError(f"QDialog is visible: {widget.windowTitle()}")

    @classmethod
    def _click_messageBox(cls, button_text: str):
        """Needs to be queued with QTimer.singleShot before triggering the message box"""
        for widget in cls.app.topLevelWidgets():
            if isinstance(widget, QMessageBox) and widget.isVisible():
                for button in widget.buttons():
                    if button.text().replace("&", "") == button_text:
                        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                        return
                button_texts = [button.text() for button in widget.buttons()]
                raise ValueError(f"Could not find button '{button_text}' in {button_texts}.\n"
                                 f"Message box: {widget.windowTitle()} {widget.text()}")

    @classmethod
    def _click_InputDialog(cls, set_int: int | None = None):
        """
        Needs to be queued with QTimer.singleShot before triggering the message box
        Will raise a RuntimeError if a QInputDialog is not found
        """
        for widget in cls.app.topLevelWidgets():
            if isinstance(widget, QInputDialog) and widget.isVisible():
                if set_int:
                    widget.setIntValue(set_int)
                QTest.qWait(SHORT_DELAY)
                widget.accept()
                return
        raise RuntimeError("_click_InputDialog did not find QInputDialog")

    def _close_welcome(self):
        self.main_window.welcome_screen.close()

    @classmethod
    def _wait_for_widget_visible(cls, widget_type, delay=0.1, max_retry=100):
        for _ in range(max_retry):
            for widget in cls.app.topLevelWidgets():
                if isinstance(widget, widget_type) and widget.isVisible():
                    return True
            QTest.qWait(int(delay * 1000))
        raise RuntimeError("_wait_for_stack_selector reach max retries")

    @mock.patch("mantidimaging.gui.windows.image_load_dialog.view.ImageLoadDialog.select_file")
    def _load_data_set(self, mocked_select_file, load_log=True):
        mocked_select_file.return_value = LOAD_SAMPLE
        initial_stacks = len(self.main_window.presenter.get_active_stack_visualisers())

        def test_func() -> bool:
            current_stacks = len(self.main_window.presenter.get_active_stack_visualisers())
            return (current_stacks - initial_stacks) >= 5

        self.main_window.actionLoadDataset.trigger()
        QTest.qWait(SHOW_DELAY)
        self.main_window.image_load_dialog.presenter.do_update_field(self.main_window.image_load_dialog.sample)

        # Uncheck if load_log is set to False
        self.main_window.image_load_dialog.fields[FILE_TYPES.SAMPLE_LOG.fname].use = load_log

        QTest.qWait(SHOW_DELAY)
        self.main_window.image_load_dialog.accept()
        wait_until(test_func, max_retry=600)

    def _open_operations(self):
        self.main_window.actionFilters.trigger()

    def _open_reconstruction(self):
        self.main_window.actionRecon.trigger()

    def _open_spectrum_viewer(self):
        self.main_window.actionSpectrumViewer.trigger()

    def _open_live_viewer(self):
        self.main_window.show_live_viewer(Path(LOAD_SAMPLE_FOLDER))

    def _close_image_stacks(self):
        while self.main_window.dataset_tree_widget.topLevelItemCount():
            self.main_window.dataset_tree_widget.topLevelItem(0).setSelected(True)
            self.main_window._delete_container()

    @classmethod
    def _close_window(cls, window_type):
        cls._wait_for_widget_visible(window_type)
        for widget in cls.app.topLevelWidgets():
            if isinstance(widget, window_type):
                QTest.qWait(SHORT_DELAY)
                widget.close()
