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

import os

from qgis.core import Qgis, QgsApplication
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QPushButton

try:
    # Qt6
    from qgis.PyQt.QtGui import QAction
except ImportError:
    from qgis.PyQt.QtWidgets import QAction

from .provider import HortonMachineProvider

MENU = "&HortonMachine"


class HortonMachinePlugin:

    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.setup_action = None
        self.setup_dialog = None

    def initProcessing(self):
        if self.provider is None:
            self.provider = HortonMachineProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):
        self.initProcessing()
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icon.png"))
        self.setup_action = QAction(icon, "HortonMachine setup...", self.iface.mainWindow())
        self.setup_action.triggered.connect(self.show_setup)
        self.iface.addPluginToMenu(MENU, self.setup_action)

        if self.provider.status_message:
            bar = self.iface.messageBar()
            message = bar.createMessage("HortonMachine", "The modules need a HortonMachine installation.")
            button = QPushButton("Set up")
            button.clicked.connect(self.show_setup)
            message.layout().addWidget(button)
            bar.pushWidget(message, Qgis.MessageLevel.Info, 15)

    def show_setup(self):
        from .setup_dialog import SetupDialog
        if self.setup_dialog is None:
            self.setup_dialog = SetupDialog(self.reload_algorithms, self.iface.mainWindow())
        self.setup_dialog.show()
        self.setup_dialog.raise_()

    def reload_algorithms(self):
        if self.provider is not None:
            self.provider.refreshAlgorithms()

    def unload(self):
        if self.setup_action is not None:
            self.iface.removePluginMenu(MENU, self.setup_action)
            self.setup_action = None
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
