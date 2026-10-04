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
The HortonMachine installation used by the plugin: settings, Java runtime, command line
invocation, cached module descriptions, and the download and extraction of releases and runtimes.

Nothing here uses widgets, so it also works in qgis_process.
"""

import glob
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import tarfile
import threading
import zipfile

from qgis.core import QgsApplication, QgsSettings

SETTINGS_PREFIX = "hortonmachine/"
CLI_CLASS = "org.hortonmachine.cli.HmCli"
CLI_CLASS_FILE = "org/hortonmachine/cli/HmCli.class"
MIN_JAVA_VERSION = 17
DEFAULT_MEMORY = "2g"
# the formats of the describe command this plugin understands
SUPPORTED_DESCRIBE_FORMATS = (1,)

RELEASES_API = "https://api.github.com/repos/TheHortonMachine/hortonmachine/releases"
RELEASE_ASSET_PATTERN = re.compile(r"^hortonmachine_.+\.tar\.gz$")
JRE_URL = "https://api.adoptium.net/v3/binary/latest/21/ga/{os}/{arch}/jre/hotspot/normal/eclipse"

IS_WINDOWS = platform.system() == "Windows"


class HmError(Exception):
    """An error with a message meant for the user."""


# ---------------------------------------------------------------- settings

def data_folder():
    """The folder of the plugin data in the QGIS profile, where releases are installed."""
    folder = os.path.join(QgsApplication.qgisSettingsDirPath(), "hortonmachine")
    os.makedirs(folder, exist_ok=True)
    return folder


def get_home():
    """The folder of the HortonMachine installation, or an empty string."""
    return QgsSettings().value(SETTINGS_PREFIX + "home", "", type=str)


def set_home(path):
    QgsSettings().setValue(SETTINGS_PREFIX + "home", path or "")


def get_memory():
    """The maximum memory of the modules, as 2g or 512m."""
    default = os.environ.get("HM_MEM", DEFAULT_MEMORY)
    return QgsSettings().value(SETTINGS_PREFIX + "memory", default, type=str) or default


def set_memory(memory):
    QgsSettings().setValue(SETTINGS_PREFIX + "memory", memory.strip())


def is_valid_memory(memory):
    return re.fullmatch(r"\d+[mMgG]", memory.strip() or "") is not None


# ---------------------------------------------------------------- installation and java

def find_modules_jar(home):
    jars = sorted(glob.glob(os.path.join(home, "libs", "hm-modules-*.jar")))
    jars = [j for j in jars if not j.endswith(("-sources.jar", "-javadoc.jar", "-tests.jar"))]
    return jars[0] if jars else None


def check_home(home):
    """
    Check an installation folder.

    :return: an error message, or None if the installation can be used.
    """
    if not home:
        return "No HortonMachine installation is set."
    if not os.path.isdir(os.path.join(home, "libs")):
        return "The folder {} is not a HortonMachine installation: it has no libs folder.".format(home)
    jar = find_modules_jar(home)
    if jar is None:
        return "The HortonMachine installation in {} has no modules library.".format(home)
    try:
        with zipfile.ZipFile(jar) as zip_file:
            if CLI_CLASS_FILE not in zip_file.namelist():
                return ("The HortonMachine installation in {} is too old: it has no command line. "
                        "Download a newer release.").format(home)
    except (OSError, zipfile.BadZipFile) as e:
        return "Unable to read {}: {}".format(jar, e)
    return None


def bundled_java(home):
    """The java executable of the jre folder of the installation, if any."""
    java = os.path.join(home, "jre", "bin", "java.exe" if IS_WINDOWS else "java")
    return java if os.path.isfile(java) else None


def find_java(home):
    """The java executable to use: the one of the installation, else the one on the path, or None."""
    return (bundled_java(home) if home else None) or shutil.which("java")


def java_version(java):
    """The major version of a java executable, or None if it can't be run."""
    try:
        result = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=30, **_popen_options())
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r'version "(\d+)(?:\.(\d+))?', result.stderr + result.stdout)
    if not match:
        return None
    major = int(match.group(1))
    # old versions are named 1.8 and so on
    return int(match.group(2) or 0) if major == 1 else major


def check_java(home):
    """
    Check the java runtime.

    :return: (java executable or None, error message or None).
    """
    java = find_java(home)
    if java is None:
        return None, "No Java runtime found."
    version = java_version(java)
    if version is None:
        return java, "The Java runtime {} can't be run.".format(java)
    if version < MIN_JAVA_VERSION:
        return java, "The Java runtime {} is version {}, but {} or newer is needed.".format(java, version, MIN_JAVA_VERSION)
    return java, None


def jre_download_url():
    """The url of a Java runtime for this system, or None if the release already contains one (Windows)."""
    if IS_WINDOWS:
        return None
    system = "mac" if platform.system() == "Darwin" else "linux"
    machine = platform.machine().lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") else "x64"
    return JRE_URL.format(os=system, arch=arch)


# ---------------------------------------------------------------- command line

def _popen_options():
    if IS_WINDOWS:
        # no console window for each run
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def cli_command(home, args):
    """The command that runs the HortonMachine command line with the given arguments."""
    java, error = check_java(home)
    if error:
        raise HmError(error)
    error = check_home(home)
    if error:
        raise HmError(error)
    return [
        java,
        "-Xmx" + get_memory(),
        "-Xss64m",
        "-Djava.awt.headless=true",
        "-Djava.util.logging.config.file=" + os.path.join(home, "quiet-logging.properties"),
        "-Djava.library.path=" + os.path.join(home, "natives"),
        "-cp", os.path.join(home, "libs", "*"),
        CLI_CLASS,
    ] + list(args)


def _environment(home):
    env = dict(os.environ)
    if IS_WINDOWS:
        env["PATH"] = os.path.join(home, "natives") + os.pathsep + env.get("PATH", "")
    return env


def run_cli(home, args, timeout=300):
    """Run the command line and wait for it, returning the completed process."""
    return subprocess.run(cli_command(home, args), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=_environment(home), **_popen_options())


def start_cli(home, args):
    """
    Start the command line, returning the process and a queue of its output lines as
    ("out", line) and ("err", line), with ("end", None) once per stream when it closes.
    """
    process = subprocess.Popen(cli_command(home, args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8", errors="replace", bufsize=1,
                               env=_environment(home), **_popen_options())
    lines = queue.Queue()

    def pump(stream, kind):
        for line in iter(stream.readline, ""):
            lines.put((kind, line.rstrip("\r\n")))
        stream.close()
        lines.put(("end", None))

    threading.Thread(target=pump, args=(process.stdout, "out"), daemon=True).start()
    threading.Thread(target=pump, args=(process.stderr, "err"), daemon=True).start()
    return process, lines


def _describe_cache_file(home):
    key = hashlib.sha1(os.path.abspath(home).encode("utf-8")).hexdigest()[:16]
    return os.path.join(data_folder(), "describe_{}.json".format(key))


def _libraries_stamp(home):
    """A stamp of the HortonMachine libraries, which changes when any of them changes."""
    parts = []
    for jar in sorted(glob.glob(os.path.join(home, "libs", "hm-*.jar"))):
        stat = os.stat(jar)
        parts.append("{}:{}:{}".format(os.path.basename(jar), stat.st_mtime, stat.st_size))
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def clear_describe_cache(home):
    """Remove the cached description of the modules, so that it is read again."""
    try:
        os.remove(_describe_cache_file(home))
    except OSError:
        pass


def describe(home):
    """
    The description of the modules of an installation, as given by the describe command.

    It is cached and read again only when the HortonMachine libraries of the installation change.
    """
    stamp = _libraries_stamp(home)
    cache_file = _describe_cache_file(home)
    if os.path.isfile(cache_file):
        try:
            with open(cache_file, encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("stamp") == stamp:
                return cached["description"]
        except (OSError, ValueError, KeyError):
            pass

    result = run_cli(home, ["describe"])
    if result.returncode != 0:
        raise HmError("Unable to describe the HortonMachine modules: " + (result.stderr.strip() or result.stdout.strip()))
    description = json.loads(result.stdout)
    if description.get("format") not in SUPPORTED_DESCRIBE_FORMATS:
        raise HmError("The HortonMachine installation describes its modules in format {}, which this plugin doesn't "
                      "support: update the plugin.".format(description.get("format")))
    with open(cache_file, "w", encoding="utf-8") as f:
        json.dump({"stamp": stamp, "description": description}, f)
    return description


# ---------------------------------------------------------------- releases and runtimes

def release_asset(release):
    """The (name, url) of the archive of a release from the GitHub API, or None."""
    for asset in release.get("assets", []):
        if RELEASE_ASSET_PATTERN.match(asset.get("name", "")):
            return asset["name"], asset["browser_download_url"]
    return None


def _safe_extract(archive, destination):
    with tarfile.open(archive, "r:gz") as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(destination, filter="data")
        else:
            for member in tar.getmembers():
                target = os.path.realpath(os.path.join(destination, member.name))
                if not target.startswith(os.path.realpath(destination) + os.sep):
                    raise HmError("The archive contains an unsafe path: " + member.name)
            tar.extractall(destination)


def install_release(archive, destination_folder=None):
    """
    Extract a release archive into the data folder.

    :return: the folder of the installation.
    """
    destination_folder = destination_folder or data_folder()
    with tarfile.open(archive, "r:gz") as tar:
        top_folders = {name.split("/")[0] for name in tar.getnames() if name}
    if len(top_folders) != 1:
        raise HmError("The archive is not a HortonMachine release.")
    home = os.path.join(destination_folder, top_folders.pop())
    if os.path.isdir(home):
        shutil.rmtree(home)
    _safe_extract(archive, destination_folder)
    error = check_home(home)
    if error:
        shutil.rmtree(home, ignore_errors=True)
        raise HmError(error)
    return home


def install_jre(archive, home):
    """Extract a Java runtime archive into the jre folder of an installation, replacing it."""
    work_folder = os.path.join(home, "jre-download")
    if os.path.isdir(work_folder):
        shutil.rmtree(work_folder)
    os.makedirs(work_folder)
    try:
        _safe_extract(archive, work_folder)
        java_home = None
        for root, dirs, files in os.walk(work_folder):
            if os.path.basename(root) == "bin" and "java" in files:
                java_home = os.path.dirname(root)
                break
        if java_home is None:
            raise HmError("The downloaded archive doesn't contain a Java runtime.")
        jre_folder = os.path.join(home, "jre")
        if os.path.isdir(jre_folder):
            shutil.rmtree(jre_folder)
        shutil.move(java_home, jre_folder)
    finally:
        shutil.rmtree(work_folder, ignore_errors=True)
    java = bundled_java(home)
    if java is None or (java_version(java) or 0) < MIN_JAVA_VERSION:
        raise HmError("The downloaded Java runtime can't be run on this system.")
    return java
