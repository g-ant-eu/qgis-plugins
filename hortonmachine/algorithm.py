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
A HortonMachine module as a Processing algorithm, built from its description and run
through the HortonMachine command line.
"""

import html
import os
import queue
import re
import sys

from qgis.core import (
    Qgis,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputString,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterCrs,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterFolderDestination,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterDestination,
    QgsProcessingParameterRasterLayer,
    QgsProcessingParameterString,
    QgsProcessingParameterVectorDestination,
    QgsProcessingParameterVectorLayer,
    QgsProcessingUtils,
    QgsRasterFileWriter,
    QgsRasterPipe,
)

from . import hm_install

PROGRESS_PATTERN = re.compile(r"^Progress: (\d+)%$")
TASK_PREFIX = "Task: "
OUTPUT_PATTERN = re.compile(r"^Output: (\w+) = (.*)$")

# rasters and vectors that the HortonMachine reads directly, others are converted
READABLE_RASTER_EXTENSIONS = (".tif", ".tiff", ".asc")

FILE_EXTENSIONS = {"las": "las", "csv": "csv"}


def group_id(folder):
    return re.sub(r"[^a-z0-9]+", "_", folder.lower()).strip("_") or "other"


class HortonMachineAlgorithm(QgsProcessingAlgorithm):
    """
    A HortonMachine module. Parameters of types the command line can't set are left out.
    """

    def __init__(self, module):
        super().__init__()
        self._module = module

    # ------------------------------------------------------------ description

    def createInstance(self):
        return HortonMachineAlgorithm(self._module)

    def name(self):
        return self._module["name"].lower()

    def displayName(self):
        return self._module["name"]

    def group(self):
        return self._module.get("folder") or "Other"

    def groupId(self):
        return group_id(self.group())

    def tags(self):
        return list(self._module.get("keywords", [])) + ["hortonmachine"]

    def shortHelpString(self):
        parts = ["<p>{}</p>".format(html.escape(self._module.get("description", "")))]
        if self._module.get("status") == "experimental":
            parts.append("<p><i>This module is experimental.</i></p>")
        items = []
        for parameter in self._parameters():
            details = [html.escape(parameter.get("description", ""))]
            if parameter.get("unit"):
                details.append("Unit: " + html.escape(parameter["unit"]) + ".")
            if parameter.get("min") is not None or parameter.get("max") is not None:
                details.append("Range: {} to {}.".format(_number(parameter.get("min")), _number(parameter.get("max"))))
            items.append("<li><b>{}</b>: {}</li>".format(html.escape(parameter["name"]), " ".join(details)))
        if items:
            parts.append("<ul>{}</ul>".format("".join(items)))
        parts.append("<p>HortonMachine module <code>{}</code>.</p>".format(html.escape(self._module.get("class", ""))))
        return "".join(parts)

    def _parameters(self):
        """The parameters that can be set from the command line."""
        return [p for p in self._module.get("parameters", []) if not p.get("computed") and p.get("type") != "other"]

    # ------------------------------------------------------------ parameters

    def initAlgorithm(self, config=None):
        for parameter in self._parameters():
            definition = self._create_parameter(parameter)
            if definition is not None:
                self.addParameter(definition)
        for parameter in self._module.get("parameters", []):
            if parameter.get("computed"):
                self.addOutput(QgsProcessingOutputString(parameter["name"], parameter.get("description", parameter["name"])))

    def _create_parameter(self, parameter):
        name = parameter["name"]
        description = parameter.get("description") or name
        kind = parameter.get("kind")
        data_type = parameter.get("type")
        default = parameter.get("default")
        # the modules don't tell which inputs are mandatory, the module itself checks them
        optional = default is None

        if kind == "output":
            if data_type == "raster":
                return QgsProcessingParameterRasterDestination(name, description)
            if data_type == "vector":
                return QgsProcessingParameterVectorDestination(name, description)
            if data_type == "folder":
                return QgsProcessingParameterFolderDestination(name, description)
            return QgsProcessingParameterFileDestination(name, description)

        if data_type == "raster":
            return QgsProcessingParameterRasterLayer(name, description, optional=True)
        if data_type == "vector":
            return QgsProcessingParameterVectorLayer(name, description, [Qgis.ProcessingSourceType.VectorAnyGeometry],
                                                     optional=True)
        if data_type in ("las", "csv", "file"):
            extension = parameter.get("extension") or FILE_EXTENSIONS.get(data_type, "")
            return QgsProcessingParameterFile(name, description, Qgis.ProcessingFileParameterBehavior.File,
                                              extension, optional=True)
        if data_type == "folder":
            return QgsProcessingParameterFile(name, description, Qgis.ProcessingFileParameterBehavior.Folder,
                                              optional=True)
        if data_type == "choice":
            choices = parameter.get("choices", [])
            index = choices.index(default) if default in choices else 0
            return QgsProcessingParameterEnum(name, description, choices, False, index, False)
        if data_type == "boolean":
            return QgsProcessingParameterBoolean(name, description, bool(default), False)
        if data_type in ("number", "integer"):
            number_type = (Qgis.ProcessingNumberParameterType.Integer if data_type == "integer"
                           else Qgis.ProcessingNumberParameterType.Double)
            minimum = parameter.get("min")
            maximum = parameter.get("max")
            definition = QgsProcessingParameterNumber(
                name, description, number_type, default, optional,
                minimum if minimum is not None else -sys.float_info.max,
                maximum if maximum is not None else sys.float_info.max)
            return definition
        if data_type == "crs":
            return QgsProcessingParameterCrs(name, description, default, optional=True)
        if data_type in ("string", "text"):
            return QgsProcessingParameterString(name, description, default, data_type == "text", optional)
        if data_type == "numbers":
            return QgsProcessingParameterString(name, description + " A list of numbers separated by commas.",
                                                None, False, True)
        return None

    # ------------------------------------------------------------ execution

    def processAlgorithm(self, parameters, context, feedback):
        home = hm_install.get_home()
        args = ["run", self._module["name"]]
        destinations = {}
        for parameter in self._parameters():
            value = self._argument(parameter, parameters, context, feedback, destinations)
            if value is not None:
                args.append("--{}={}".format(parameter["name"], value))

        try:
            command = hm_install.cli_command(home, args)
        except hm_install.HmError as e:
            raise QgsProcessingException(str(e))
        feedback.pushCommandInfo(" ".join(_quote(part) for part in command))

        computed = self._run(home, args, feedback)
        if computed is None:
            # canceled, the outputs are not complete
            return {}

        results = dict(destinations)
        results.update(computed)
        return results

    def _argument(self, parameter, parameters, context, feedback, destinations):
        """The command line value of a parameter, or None to leave it to the module."""
        name = parameter["name"]
        data_type = parameter.get("type")
        if parameter.get("kind") == "output":
            if data_type in ("raster", "vector"):
                path = self.parameterAsOutputLayer(parameters, name, context)
            else:
                path = self.parameterAsFileOutput(parameters, name, context)
            if not path:
                return None
            if data_type == "folder":
                os.makedirs(path, exist_ok=True)
            destinations[name] = path
            return path

        raw_value = parameters.get(name)
        if raw_value is None or raw_value == "":
            return None
        if data_type == "raster":
            layer = self.parameterAsRasterLayer(parameters, name, context)
            return self._raster_path(layer, context, feedback) if layer else None
        if data_type == "vector":
            path = self.parameterAsCompatibleSourceLayerPath(parameters, name, context, ["shp"], "shp", feedback)
            return path or None
        if data_type in ("las", "csv", "file", "folder"):
            return self.parameterAsFile(parameters, name, context) or None
        if data_type == "choice":
            return parameter.get("choices", [])[self.parameterAsEnum(parameters, name, context)]
        if data_type == "boolean":
            checked = self.parameterAsBoolean(parameters, name, context)
            if not checked and parameter.get("default") is None:
                # a switch without default: unset is not the same as false for the module
                return None
            return "true" if checked else "false"
        if data_type == "integer":
            return str(self.parameterAsInt(parameters, name, context))
        if data_type == "number":
            return repr(self.parameterAsDouble(parameters, name, context))
        if data_type == "crs":
            crs = self.parameterAsCrs(parameters, name, context)
            return crs.authid() if crs.isValid() else None
        return self.parameterAsString(parameters, name, context) or None

    def _raster_path(self, layer, context, feedback):
        """The path of a raster the HortonMachine can read, converting the layer to GeoTIFF if needed."""
        source = layer.source().split("|")[0]
        if layer.providerType() == "gdal" and os.path.isfile(source) and source.lower().endswith(READABLE_RASTER_EXTENSIONS):
            return source
        path = QgsProcessingUtils.generateTempFilename(layer.name() + ".tif", context)
        feedback.pushInfo("Converting {} to GeoTIFF for the HortonMachine.".format(layer.name()))
        writer = QgsRasterFileWriter(path)
        pipe = QgsRasterPipe()
        pipe.set(layer.dataProvider().clone())
        error = writer.writeRaster(pipe, layer.width(), layer.height(), layer.extent(), layer.crs(),
                                   context.transformContext())
        if error != Qgis.RasterFileWriterResult.Success:
            raise QgsProcessingException("Unable to convert the layer {} to GeoTIFF.".format(layer.name()))
        return path

    def _run(self, home, args, feedback):
        """Run the module, following its progress; return the computed values, or None if canceled."""
        try:
            process, lines = hm_install.start_cli(home, args)
        except (OSError, hm_install.HmError) as e:
            raise QgsProcessingException("Unable to start the HortonMachine: {}".format(e))

        computed = {}
        errors = []
        open_streams = 2
        while open_streams > 0:
            if feedback.isCanceled():
                process.kill()
                process.wait()
                feedback.pushInfo("Canceled.")
                return None
            try:
                kind, line = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if kind == "end":
                open_streams -= 1
            elif kind == "err":
                errors.append(line)
                feedback.reportError(line)
            else:
                self._handle_line(line, feedback, computed)
        exit_code = process.wait()
        if exit_code != 0:
            # the command line errors start with Error:, the other lines are details already in the log
            messages = [e[len("Error: "):] for e in errors if e.startswith("Error: ")]
            raise QgsProcessingException("\n".join(messages) or "The module failed with exit code {}.".format(exit_code))
        return computed

    @staticmethod
    def _handle_line(line, feedback, computed):
        match = PROGRESS_PATTERN.match(line)
        if match:
            feedback.setProgress(int(match.group(1)))
            return
        if line.startswith(TASK_PREFIX):
            task = line[len(TASK_PREFIX):]
            feedback.setProgressText(task)
            feedback.pushInfo(task)
            return
        match = OUTPUT_PATTERN.match(line)
        if match:
            computed[match.group(1)] = match.group(2)
        feedback.pushConsoleInfo(line)


def _number(value):
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else str(value)


def _quote(part):
    return '"{}"'.format(part) if " " in part else part
