# Copyright (C) 2021 ISIS Rutherford Appleton Laboratory UKRI
# SPDX - License - Identifier: GPL-3.0-or-later
from __future__ import annotations

import unittest
from unittest import mock

from PyQt6.QtCore import QCoreApplication, QEvent
from pyqtgraph import ViewBox

from mantidimaging.gui.windows.main import MainWindowView
from mantidimaging.gui.windows.operations.filter_previews import FilterPreviews
from mantidimaging.gui.windows.operations.view import FiltersWindowView
from mantidimaging.test_helpers import start_qapplication, mock_versions
from mantidimaging.gui.windows.operations.presenter import FLAT_FIELDING


@mock_versions
@start_qapplication
class OperationsWindowsViewTest(unittest.TestCase):

    def setUp(self):
        # mock the view so it has the same methods
        with mock.patch("mantidimaging.gui.windows.main.view.MainWindowView.show_welcome_screen"):
            self.main_window = MainWindowView()
        self.window = FiltersWindowView(self.main_window)

    def tearDown(self):
        self.window.cleanup()
        del self.window

    def test_collapse(self):
        self.assertEqual("<<", self.window.collapseToggleButton.text())
        # check that left column is not 0
        self.assertNotEqual(0, self.window.splitter.sizes()[0])

        self.window.collapseToggleButton.click()

        self.assertEqual(">>", self.window.collapseToggleButton.text())
        # check that left column is 0 as expected as it has been collapsed
        self.assertEqual(0, self.window.splitter.sizes()[0])

    def test_on_auto_update_triggered_with_auto_selected(self):
        self.window.previewAutoUpdate = mock.Mock()
        self.window.previewAutoUpdate.isChecked.return_value = True
        self.window.isVisible = mock.Mock()
        self.window.isVisible.return_value = True

        with mock.patch("mantidimaging.gui.windows.operations.presenter.FiltersWindowPresenter.do_update_previews")\
                as mock_do_update_previews:
            self.window.on_auto_update_triggered()
            mock_do_update_previews.assert_called_once()

    def test_on_auto_update_triggered_with_auto_not_selected(self):
        self.window.previewAutoUpdate = mock.Mock()
        self.window.previewAutoUpdate.isChecked.return_value = False
        self.window.isVisible = mock.Mock()
        self.window.isVisible.return_value = True

        with mock.patch("mantidimaging.gui.windows.operations.presenter.FiltersWindowPresenter.do_update_previews")\
                as mock_do_update_previews:
            self.window.on_auto_update_triggered()
            mock_do_update_previews.assert_not_called()

    def test_lock_zoom_changed_deselected(self):
        self.window.lockZoomCheckBox.setChecked(False)
        self.window.previews.auto_range = mock.Mock()
        self.window.lock_zoom_changed()

        self.window.previews.auto_range.assert_called_once()

    def test_lock_zoom_changed_selected(self):
        self.window.lockZoomCheckBox.setChecked(True)
        self.window.previews.auto_range = mock.Mock()
        self.window.lock_zoom_changed()

        self.window.previews.auto_range.assert_not_called()

    def test_lock_scale_changed_deselected(self):
        self.window.lockScaleCheckBox.setChecked(False)
        self.window.presenter.do_update_previews = mock.Mock()
        self.window.lock_scale_changed()

        self.window.presenter.do_update_previews.assert_called_once()

    def test_lock_scale_changed_selected_not_flat_fielding(self):
        self.window.lockScaleCheckBox.setChecked(True)
        self.window.presenter.do_update_previews = mock.Mock()
        self.window.get_selected_filter = mock.Mock(return_value="Test")
        self.window.lock_scale_changed()

        self.window.presenter.do_update_previews.assert_not_called()

    def test_lock_scale_changed_selected_flat_fielding(self):
        self.window.lockScaleCheckBox.setChecked(True)
        self.window.presenter.do_update_previews = mock.Mock()
        self.window.get_selected_filter = mock.Mock(return_value=FLAT_FIELDING)
        self.window.lock_scale_changed()

        self.window.presenter.do_update_previews.assert_called_once()


@start_qapplication
class FilterPreviewsTest(unittest.TestCase):

    def test_cleanup_releases_named_viewboxes_before_garbage_collection(self):
        previews = FilterPreviews()
        image_views = previews.all_imageviews.copy()
        names = [view.vb.name for view in image_views]

        previews.cleanup()
        for view in image_views:
            QCoreApplication.sendPostedEvents(view, QEvent.Type.DeferredDelete)

        for name in names:
            self.assertNotIn(name, ViewBox.NamedViews)
