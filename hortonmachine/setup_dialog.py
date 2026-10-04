# -*- coding: utf-8 -*-
#
# This file is part of HortonMachine (http://www.hortonmachine.org)
# (C) Andrea Antonello - https://g-ant.eu
#
# The HortonMachine is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
"""
The dialog to set up the HortonMachine: download a release or choose an installation,
download a Java runtime where needed, and set the memory of the modules.
"""

import json
import os

from qgis.core import QgsApplication, QgsBlockingNetworkRequest, QgsFileDownloader, QgsTask
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from . import hm_install


class SetupDialog(QDialog):

    def __init__(self, on_change, parent=None):
        """
        :param on_change: called when the installation or the runtime change, to reload the algorithms.
        """
        super().__init__(parent)
        self._on_change = on_change
        self._downloader = None
        self._task = None
        self.setWindowTitle("HortonMachine setup")
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)

        install_box = QGroupBox("HortonMachine installation")
        install_layout = QVBoxLayout(install_box)
        path_layout = QHBoxLayout()
        self._home_edit = QLineEdit(hm_install.get_home())
        self._home_edit.setReadOnly(True)
        path_layout.addWidget(self._home_edit)
        browse_button = QPushButton("Choose...")
        browse_button.setToolTip("Use a HortonMachine already installed on this computer.")
        browse_button.clicked.connect(self._choose_home)
        path_layout.addWidget(browse_button)
        install_layout.addLayout(path_layout)
        self._home_status = QLabel()
        self._home_status.setWordWrap(True)
        install_layout.addWidget(self._home_status)
        buttons_layout = QHBoxLayout()
        self._download_release_button = QPushButton("Download the latest release")
        self._download_release_button.clicked.connect(self._download_release)
        buttons_layout.addWidget(self._download_release_button)
        self._reload_button = QPushButton("Reload modules")
        self._reload_button.setToolTip("Read the modules of the installation again, for example after updating its libraries.")
        self._reload_button.clicked.connect(self._reload_modules)
        buttons_layout.addWidget(self._reload_button)
        install_layout.addLayout(buttons_layout)
        layout.addWidget(install_box)

        java_box = QGroupBox("Java runtime")
        java_layout = QVBoxLayout(java_box)
        self._java_status = QLabel()
        self._java_status.setWordWrap(True)
        java_layout.addWidget(self._java_status)
        self._download_jre_button = QPushButton("Download a Java runtime")
        self._download_jre_button.setToolTip("Download a Java runtime for this system into the HortonMachine installation.")
        self._download_jre_button.clicked.connect(self._download_jre)
        java_layout.addWidget(self._download_jre_button)
        layout.addWidget(java_box)

        memory_layout = QHBoxLayout()
        memory_layout.addWidget(QLabel("Maximum memory of the modules:"))
        self._memory_edit = QLineEdit(hm_install.get_memory())
        self._memory_edit.setToolTip("A number with the unit, m for megabytes or g for gigabytes, as 512m or 8g.")
        self._memory_edit.setMaximumWidth(100)
        memory_layout.addWidget(self._memory_edit)
        memory_layout.addStretch()
        layout.addLayout(memory_layout)

        self._progress = QProgressBar()
        self._progress.setVisible(False)
        layout.addWidget(self._progress)
        self._progress_label = QLabel()
        self._progress_label.setWordWrap(True)
        layout.addWidget(self._progress_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._update_status()

    # ------------------------------------------------------------ status

    def _update_status(self):
        home = hm_install.get_home()
        self._home_edit.setText(home)
        home_error = hm_install.check_home(home)
        self._home_status.setText(home_error or "Ready.")

        java, java_error = hm_install.check_java(home)
        if java_error:
            self._java_status.setText(java_error)
        else:
            version = hm_install.java_version(java)
            if java == hm_install.bundled_java(home):
                self._java_status.setText("Java {}, included in the HortonMachine installation.".format(version))
            else:
                self._java_status.setText("Java {} found at {}.".format(version, java))
        # only when needed: no usable java and none in the installation
        can_download_jre = (java_error is not None and hm_install.jre_download_url() is not None and home_error is None
                            and hm_install.bundled_java(home) is None)
        self._download_jre_button.setVisible(can_download_jre)
        busy = self._downloader is not None or self._task is not None
        self._download_release_button.setEnabled(not busy)
        self._reload_button.setEnabled(not busy and home_error is None)
        self._download_jre_button.setEnabled(not busy)

    def _set_busy(self, message):
        self._progress.setVisible(message is not None)
        self._progress.setRange(0, 0)
        self._progress_label.setText(message or "")
        self._update_status()

    def _changed(self):
        self._update_status()
        self._on_change()

    # ------------------------------------------------------------ installation

    def _reload_modules(self):
        home = hm_install.get_home()
        hm_install.clear_describe_cache(home)
        self._changed()
        try:
            count = len(hm_install.describe(home).get("modules", []))
            self._progress_label.setText("Reloaded {} modules.".format(count))
        except Exception as e:
            self._progress_label.setText("Unable to reload the modules: {}".format(e))

    def _choose_home(self):
        folder = QFileDialog.getExistingDirectory(self, "HortonMachine installation folder", hm_install.get_home())
        if not folder:
            return
        error = hm_install.check_home(folder)
        if error:
            QMessageBox.warning(self, "HortonMachine", error)
            return
        hm_install.set_home(folder)
        self._changed()

    def _download_release(self):
        request = QgsBlockingNetworkRequest()
        error = request.get(QNetworkRequest(QUrl(hm_install.RELEASES_API + "/latest")))
        if error != QgsBlockingNetworkRequest.ErrorCode.NoError:
            QMessageBox.warning(self, "HortonMachine", "Unable to find the latest release: " + request.errorMessage())
            return
        try:
            release = json.loads(bytes(request.reply().content()).decode("utf-8"))
        except ValueError:
            QMessageBox.warning(self, "HortonMachine", "Unable to read the information of the latest release.")
            return
        asset = hm_install.release_asset(release)
        if asset is None:
            QMessageBox.warning(self, "HortonMachine", "The latest release has no archive to download.")
            return
        name, url = asset
        archive = os.path.join(hm_install.data_folder(), name)
        self._download(url, archive, "Downloading {}...".format(name),
                       lambda: self._extract(lambda: hm_install.install_release(archive), archive, "Installing {}...".format(name),
                                             self._release_installed))

    def _release_installed(self, home):
        hm_install.set_home(home)
        java, java_error = hm_install.check_java(home)
        self._changed()
        if java_error and hm_install.jre_download_url() is not None:
            answer = QMessageBox.question(self, "HortonMachine",
                                          java_error + "\n\nDownload a Java runtime for this system (about 50 MB)?")
            if answer == QMessageBox.StandardButton.Yes:
                self._download_jre()

    # ------------------------------------------------------------ java

    def _download_jre(self):
        home = hm_install.get_home()
        url = hm_install.jre_download_url()
        if url is None or hm_install.check_home(home):
            return
        archive = os.path.join(hm_install.data_folder(), "jre.tar.gz")
        self._download(url, archive, "Downloading the Java runtime...",
                       lambda: self._extract(lambda: hm_install.install_jre(archive, home), archive,
                                             "Installing the Java runtime...", lambda java: self._changed()))

    # ------------------------------------------------------------ download and extraction

    def _download(self, url, path, message, on_done):
        self._downloader = QgsFileDownloader(QUrl(url), path, "", True)
        self._set_busy(message)

        def progress(received, total):
            if total > 0:
                self._progress.setRange(0, 100)
                self._progress.setValue(int(100 * received / total))
                self._progress_label.setText("{} {:.0f} of {:.0f} MB".format(message, received / 1e6, total / 1e6))

        def completed(*args):
            self._downloader = None
            on_done()

        def failed(errors):
            self._downloader = None
            self._set_busy(None)
            QMessageBox.warning(self, "HortonMachine", "The download failed:\n" + "\n".join(errors))

        def canceled():
            self._downloader = None
            self._set_busy(None)

        self._downloader.downloadProgress.connect(progress)
        self._downloader.downloadCompleted.connect(completed)
        self._downloader.downloadError.connect(failed)
        self._downloader.downloadCanceled.connect(canceled)
        self._downloader.startDownload()

    def _extract(self, function, archive, message, on_done):
        self._set_busy(message)

        def run(task):
            return function()

        def finished(exception, result=None):
            self._task = None
            try:
                os.remove(archive)
            except OSError:
                pass
            self._set_busy(None)
            if exception is not None:
                QMessageBox.warning(self, "HortonMachine", str(exception))
                return
            on_done(result)

        self._task = QgsTask.fromFunction(message, run, on_finished=finished)
        QgsApplication.taskManager().addTask(self._task)

    # ------------------------------------------------------------ closing

    def reject(self):
        memory = self._memory_edit.text().strip()
        if memory != hm_install.get_memory():
            if hm_install.is_valid_memory(memory):
                hm_install.set_memory(memory)
            else:
                QMessageBox.warning(self, "HortonMachine",
                                    "The memory must be a number with the unit, as 512m or 8g: it was not changed.")
        if self._downloader is not None:
            self._downloader.cancelDownload()
        super().reject()
