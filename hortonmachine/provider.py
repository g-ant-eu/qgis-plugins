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
The Processing provider of the HortonMachine modules.
"""

import os

from qgis.core import Qgis, QgsMessageLog, QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from . import hm_install
from .algorithm import HortonMachineAlgorithm

LOG_TAG = "HortonMachine"


class HortonMachineProvider(QgsProcessingProvider):

    def __init__(self):
        super().__init__()
        self._version = None
        self.status_message = None

    def id(self):
        return "hortonmachine"

    def name(self):
        return "HortonMachine"

    def longName(self):
        return "HortonMachine {}".format(self._version) if self._version else "HortonMachine"

    def icon(self):
        return QIcon(os.path.join(os.path.dirname(__file__), "icon.png"))

    def supportedOutputRasterLayerExtensions(self):
        return ["tif", "asc"]

    def supportedOutputVectorLayerExtensions(self):
        return ["shp", "gpkg"]

    def defaultVectorFileExtension(self, hasGeometry=True):
        return "shp"

    def defaultRasterFileExtension(self):
        return "tif"

    def loadAlgorithms(self):
        self._version = None
        home = hm_install.get_home()
        error = hm_install.check_home(home)
        if error is None:
            java, error = hm_install.check_java(home)
        if error is None:
            try:
                description = hm_install.describe(home)
            except Exception as e:
                error = str(e)
        self.status_message = error
        if error is not None:
            QgsMessageLog.logMessage("The HortonMachine algorithms are not available: " + error, LOG_TAG, Qgis.MessageLevel.Warning)
            return
        self._version = description.get("version", "").split(" ")[0]
        for module in description.get("modules", []):
            self.addAlgorithm(HortonMachineAlgorithm(module))
