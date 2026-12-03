# Copyright (C) 2021 ISIS Rutherford Appleton Laboratory UKRI
# SPDX - License - Identifier: GPL-3.0-or-later
from __future__ import annotations

import time
import typing
from multiprocessing import Queue, Process, Event
from multiprocessing.synchronize import Event as EventClass
from operator import attrgetter
from typing import TYPE_CHECKING
from pathlib import Path
from logging import getLogger

import numpy as np
from PyQt5.QtCore import QFileSystemWatcher, QObject, pyqtSignal, QTimer

from mantidimaging.core.utility.sensible_roi import SensibleROI
from mantidimaging.core.utility.custom_exceptions import ImageLoadFailError

if TYPE_CHECKING:
    from os import stat_result
    from mantidimaging.gui.windows.live_viewer.view import LiveViewerWindowPresenter

LOG = getLogger(__name__)


class ImageCache:
    """
    An ImageCache class to be used to store recent images in memory
    """
    cache_dict: dict[Image_Data, np.ndarray]
    max_cache_size: int | None = None
    loading_func: typing.Callable
    faulty_file_paths: list[Path] = []

    def __init__(self, max_cache_size=None):
        self.max_cache_size = max_cache_size
        self.cache_dict = {}

    def _add_to_cache(self, image: Image_Data, image_array: np.ndarray) -> None:
        if image not in self.cache_dict.keys():
            if self.max_cache_size is not None:
                if self.max_cache_size <= len(self.cache_dict):
                    self._remove_oldest_image()
            self.cache_dict[image] = image_array

    def _get_oldest_image(self) -> Image_Data:
        time_ordered_cache = min(self.cache_dict.keys(), key=attrgetter('image_modified_time'))
        return time_ordered_cache

    def _remove_oldest_image(self) -> None:
        del self.cache_dict[self._get_oldest_image()]

    def use_loading_function(self, func: typing.Callable) -> None:
        self.loading_func = func

    def load_image(self, image: Image_Data) -> np.ndarray:
        if image in self.cache_dict.keys():
            return self.cache_dict[image]
        else:
            try:
                image_array = self.loading_func(image.image_path)
            except ImageLoadFailError as err:
                self.faulty_file_paths.append(image.image_path)
                raise ImageLoadFailError(image.image_path, err) from err
            self._add_to_cache(image, image_array)
            return image_array


class Image_Data:
    """
    Image Data Class to store represent image data.

    ...

    Attributes
    ----------
    image_path : Path
        path to image file
    image_name : str
        name of image file
    image_size : int
        size of image file
    image_modified_time : float
        last modified time of image file
    """
    image_path: Path
    image_name: str

    def __init__(self, image_path: Path):
        """
        Constructor for Image_Data class.

        Parameters
        ----------
        image_path : str
            path to image file
        """
        self.image_path = image_path
        self.image_name = image_path.name
        self._stat = image_path.stat()
        self.image_modified_time = self._stat.st_mtime

    @property
    def stat(self) -> stat_result:
        return self._stat

    @property
    def image_modified_time_stamp(self) -> str:
        """Return the image modified time as a string"""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.image_modified_time))


class SubDirectory:

    def __init__(self, path: Path) -> None:
        self.path = path
        self._stat = path.stat()
        self.mtime = self._stat.st_mtime

    @property
    def modification_time(self) -> float:
        return self.mtime


class LiveViewerWindowModel:
    """
    The model for the spectrum viewer window.

    ...

    Attributes
    ----------
    presenter : LiveViewerWindowPresenter
        presenter for the spectrum viewer window
    path : Path
        path to dataset
    images : list
        list of images in directory
    """

    def __init__(self, presenter: LiveViewerWindowPresenter):
        """
        Constructor for LiveViewerWindowModel class.

        Parameters
        ----------
        presenter : LiveViewerWindowPresenter
            presenter for the spectrum viewer window
        """

        self.presenter = presenter
        self._dataset_path: Path | None = None
        self.image_watcher: ImageWatcher | None = None
        self.images: list[Image_Data] = []
        self.mean_nan_mask: np.ma.MaskedArray = np.ma.empty(0)
        self.roi: SensibleROI | None = None
        self.image_cache = ImageCache(max_cache_size=100)
        self.mean_calc_finished = False

    @property
    def path(self) -> Path | None:
        return self._dataset_path

    @path.setter
    def path(self, path: Path) -> None:
        self._dataset_path = path
        self.image_watcher = ImageWatcher(path)
        self.image_watcher.image_changed.connect(self._handle_image_changed_in_list)
        self.image_watcher.recent_image_changed.connect(self.handle_image_modified)
        self.image_watcher._handle_notified_of_directry_change(str(path))

    def _handle_image_changed_in_list(self, image_files: list[Image_Data]) -> None:
        """
        Handle an image changed event. Update the image in the view.
        This method is called when the image_watcher detects a change
        which could be a new image, edited image or deleted image.

        :param image_files: list of image files
        """
        self.images = image_files
        self.presenter.notify_update_image_list()

    def handle_image_modified(self, image_path: Path) -> None:
        self.presenter.update_image_modified(image_path)

    def close(self) -> None:
        """Close the model."""
        if self.image_watcher:
            self.image_watcher.remove_path()
            if self.image_watcher.exit_event is not None:
                self.image_watcher.exit_event.set()
            self.image_watcher.process.kill()
            self.image_watcher = None
        self.presenter = None  # type: ignore # Model instance to be destroyed -type can be inconsistent

    def add_mean(self, image_array: np.ndarray | None) -> None:
        if image_array is None:
            mean_to_add = np.nan
        elif self.roi is not None:
            left, top, right, bottom = self.roi
            mean_to_add = np.mean(image_array[top:bottom, left:right])
        else:
            mean_to_add = np.mean(image_array)
        self.update_mean(mean_to_add)

    def update_mean(self, mean_to_add: float) -> None:
        self.mean_nan_mask = np.ma.append(self.mean_nan_mask, np.array(mean_to_add))

    def clear_mean_partial(self) -> None:
        self.mean_nan_mask = np.ma.asarray(np.full(len(self.images), np.nan))

    def calc_mean_chunk(self, chunk_size: int = 100) -> None:
        if self.images is not None:
            nanInds = np.argwhere(np.isnan(self.mean_nan_mask))
            if self.roi:
                left, top, right, bottom = self.roi
            else:
                left, top, right, bottom = (0, 0, -1, -1)
            if nanInds.size > 0:
                for ind in nanInds[-1:-chunk_size:-1]:
                    try:
                        buffer_data = self.image_cache.load_image(self.images[ind[0]])
                        buffer_mean = np.mean(buffer_data[top:bottom, left:right])
                    except ImageLoadFailError:
                        buffer_mean = np.nan
                    if np.isnan(buffer_mean):
                        self.mean_nan_mask[ind[0]] = np.ma.masked
                    else:
                        np.put(self.mean_nan_mask, ind, buffer_mean)


class ImageWatcher(QObject):
    """
    A class to watch a directory for new images.

    ...

    Attributes
    ----------
    directory : Path
        path to directory to watch
    watcher : QFileSystemWatcher
        file system watcher to watch directory
    image_changed : pyqtSignal
        signal emitted when an image is added or removed

    Methods
    -------
    find_images()
        Find all the images in the directory
    sort_images_by_modified_time(images)
        Sort the images by modified time.
    """
    image_changed = pyqtSignal(list)
    """Signal emitted when an image is added or removed"""
    update_spectrum = pyqtSignal(np.ndarray)
    """Signal emitted to update the Live Viewer Spectrum"""
    recent_image_changed = pyqtSignal(Path)
    """Signal emitted when the most recent image is modified"""
    handle_directory_change = pyqtSignal()
    handle_number_images_change = pyqtSignal()

    queue: Queue | None = None
    out_queue: Queue | None = None
    go_event: EventClass | None = None
    exit_event: EventClass | None = None

    def __init__(self, directory: Path):
        """
        Constructor for ImageWatcher class which inherits from QObject.

        Parameters
        ----------
        directory : Path
            path to directory to watch
        """

        super().__init__()
        self.directory = directory
        self.watcher = QFileSystemWatcher()
        self.watcher.directoryChanged.connect(self._handle_notified_of_directry_change)
        self.handle_change_timer = QTimer(self)
        self.handle_change_timer.setSingleShot(True)
        self.handle_change_timer.timeout.connect(self._handle_directory_change)
        self.changed_directory = directory

        self.recent_file_watcher = QFileSystemWatcher()
        self.recent_file_watcher.fileChanged.connect(self.handle_image_modified)

        self.sub_directories: dict[Path, SubDirectory] = {}
        self.add_sub_directory(SubDirectory(self.directory))

        self.timer = QTimer()
        self.timer.setInterval(1)
        self.timer.timeout.connect(self.check_queue)

        self.handle_number_images_change.connect(self._handle_images_change)
        self.create_queues_and_events()
        self.create_and_start_process()
        self.file_image_number_tracker: dict[SubDirectory, int] = {}
        self.processed_image_paths: dict[Path, Image_Data] = {}

    def create_queues_and_events(self):
        self.queue = Queue()
        self.out_queue = Queue()
        self.go_event = Event()
        self.exit_event = Event()

    def create_and_start_process(self):
        self.process = Process(
            target=find_sub_directories,
            args=(
                self.queue,
                self.out_queue,
                self.go_event,
                self.exit_event,
            ),
        )
        self.process.start()

    def find_images(self, directory: Path) -> list[Image_Data]:
        """
        Find all the images in the directory.
        """
        image_files = []
        for file_path in directory.iterdir():
            if self._is_image_file(file_path.name):
                if file_path not in self.processed_image_paths:
                    try:
                        image_obj = Image_Data(file_path)
                        image_files.append(image_obj)
                        self.processed_image_paths[file_path] = image_obj
                    except FileNotFoundError:
                        continue
                else:
                    image_files.append(self.processed_image_paths[file_path])

        return image_files

    def sort_sub_directory_by_modified_time(self) -> None:
        self.sub_directories = dict(
            sorted(self.sub_directories.items(), key=lambda p: p[1].modification_time, reverse=True))

    @staticmethod
    def sort_images_by_modified_time(images: list[Image_Data]) -> list[Image_Data]:
        """
        Sort the images by modified time.

        :param images: list of image objects to sort by modified time
        :return: sorted list of images
        """
        return sorted(images, key=lambda x: x.image_modified_time)

    def _handle_notified_of_directry_change(self, directory: str) -> None:
        """
        Quickly handle the notification event for a change, and start the timer if needed. If files are arriving faster
        than _handle_directory_change() can process them, we don't end up with a queue of work to do. The timeout is set
        small so that we can pull multiple notification off the queue and then run _handle_directory_change() once.
        """
        self.changed_directory = Path(directory)
        if not self.handle_change_timer.isActive():
            self.handle_change_timer.start(10)

    def _handle_directory_change(self) -> None:
        """
        Handle a directory change event. Update the list of images
        to reflect directory changes and emit the image_changed signal
        with the sorted image list.
        """
        directory_path = self.changed_directory

        # Force the modification time of signal directory, because file changes may not update
        # parent dir mtime
        if directory_path.exists():
            this_dir = SubDirectory(directory_path)
            this_dir.mtime = time.time()
            self.add_sub_directory(this_dir)

        self.clear_deleted_sub_directories(directory_path)
        if not self.sub_directories:
            raise FileNotFoundError(f"Live directory not found: {self.directory}"
                                    "\nHas it been deleted?")

        if self.queue is not None:
            self.queue.put(directory_path)
        if self.go_event is not None:
            self.go_event.set()
        self.timer.start()

    def _handle_images_change(self):
        for newest_directory in self.sub_directories.values():
            try:
                images = self.find_images(newest_directory.path)
            except FileNotFoundError:
                images = []

            if len(images) > 0:
                break
        images = self.sort_images_by_modified_time(images)
        self.update_recent_watcher(images[-1:])
        self.image_changed.emit(images)

    @staticmethod
    def _is_image_file(file_name: str) -> bool:
        """
        Check if a file is an tiff or tif image file.

        :param file_name: name of file
        :return: True if file is an image file
        """
        image_extensions = ('tif', 'tiff', 'fits')
        return file_name.rpartition(".")[2].lower() in image_extensions

    def remove_path(self) -> None:
        """
        Remove the currently set path
        """
        self.watcher.removePaths([str(path) for path in self.sub_directories.keys()])
        self.recent_file_watcher.removePaths(self.recent_file_watcher.files())
        assert len(self.watcher.files()) == 0
        assert len(self.watcher.directories()) == 0
        assert len(self.recent_file_watcher.files()) == 0
        assert len(self.recent_file_watcher.directories()) == 0

    def update_recent_watcher(self, images: list[Image_Data]) -> None:
        self.recent_file_watcher.removePaths(self.recent_file_watcher.files())
        self.recent_file_watcher.addPaths([str(image.image_path) for image in images])

    def handle_image_modified(self, file_path) -> None:
        self.recent_image_changed.emit(Path(file_path))

    def add_sub_directory(self, sub_dir: SubDirectory) -> None:
        if sub_dir.path not in self.sub_directories:
            self.watcher.addPath(str(sub_dir.path))
        else:
            if sub_dir.mtime < self.sub_directories[sub_dir.path].mtime:
                return

        self.sub_directories[sub_dir.path] = sub_dir

    def remove_sub_directory(self, sub_dir: Path) -> None:
        if sub_dir in self.sub_directories:
            self.watcher.removePath(str(sub_dir))

        del self.sub_directories[sub_dir]
        self.processed_image_paths = {}

    def clear_deleted_sub_directories(self, directory: Path) -> None:
        for sub_dir in list(self.sub_directories):
            if sub_dir.is_relative_to(directory) and not sub_dir.exists():
                self.remove_sub_directory(sub_dir)

    def check_queue(self):
        """Check for new data in the queue."""
        if self.process is None or not self.process.is_alive():
            self.timer.stop()

        self.out_queue.put(None)
        for item in iter(self.out_queue.get, None):
            if isinstance(item, list):
                self.update_recent_watcher(item[-1:])
                self.image_changed.emit(item)


def find_sub_directories(queue: Queue, out_queue: Queue, go_event: EventClass, exit_event: EventClass):
    while True:
        go_event.wait()
        if exit_event.is_set():
            return
        directory = queue.get()
        file_images_tracker = {}
        try:
            for dirpath, _, filenames in directory.walk():
                file_images_tracker[SubDirectory(Path(dirpath))] = len(filenames)
        except FileNotFoundError:
            pass

        sorted_sub_dirs = dict(sorted(file_images_tracker.items(), key=lambda p: p[0].modification_time, reverse=True))

        def is_image_file(file_name):
            image_extensions = ('tif', 'tiff', 'fits')
            return file_name.rpartition(".")[2].lower() in image_extensions

        def find_images(directory):
            image_files = []
            for file_path in directory.iterdir():
                if is_image_file(file_path.name):
                    try:
                        image_obj = Image_Data(file_path)
                        image_files.append(image_obj)
                    except FileNotFoundError:
                        continue

            return image_files

        for newest_directory in sorted_sub_dirs.keys():
            try:
                images = find_images(newest_directory.path)
            except FileNotFoundError:
                images = []

            if len(images) > 0:
                break

        images = sorted(images, key=lambda x: x.image_modified_time)

        out_queue.put(images)
        go_event.clear()
