"""Check the installed Qt Installer Framework channel without blocking the workspace."""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PySide6.QtCore import QProcess, QTimer, Qt
from PySide6.QtWidgets import QMessageBox


def maintenance_tool():
    if not getattr(sys, "frozen", False):
        return None
    program = Path(sys.executable)
    if sys.platform == "win32":
        executable = program.parent.parent / "DrawingStudioMaintenance.exe"
    elif sys.platform == "darwin":
        executable = (
            program.parents[3] / "DrawingStudioMaintenance.app" / "Contents" / "MacOS" / "DrawingStudioMaintenance"
        )
    else:
        return None
    return executable if executable.is_file() else None


def available_version(output):
    start, end = output.find("<updates"), output.rfind("</updates>")
    if start < 0 or end < 0:
        return None
    try:
        root = ET.fromstring(output[start:end + len("</updates>")])
    except ET.ParseError:
        return None
    return next((element.get("version") for element in root.findall("update") if element.get("version")), None)


class Updates:
    def __init__(self, window):
        self.window = window
        self.tool = maintenance_tool()
        self.process = QProcess(window)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        self.manual = False
        self.reported_version = None
        if self.tool:
            self.timer = QTimer(window)
            self.timer.timeout.connect(self.check)
            self.timer.start(4 * 60 * 60 * 1000)
            QTimer.singleShot(10000, self.check)

    def check(self, manual=False):
        if not self.tool:
            if manual:
                QMessageBox.information(self.window, "Drawing Studio Updates", "Updates are available in builds installed from a configured update channel.")
            return
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.manual |= manual
            return
        self.manual = manual
        self.process.start(str(self.tool), ["check-updates"])

    def failed(self, _error):
        if self.manual:
            QMessageBox.warning(self.window, "Drawing Studio Updates", "Could not start the installed update tool.")
        self.manual = False

    def finished(self, code, status):
        output = self.process.readAllStandardOutput().data().decode(errors="replace")
        version = available_version(output)
        manual, self.manual = self.manual, False
        if version and (manual or self.reported_version != version):
            self.reported_version = version
            box = QMessageBox(self.window)
            box.setWindowTitle("Drawing Studio Updates")
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setText(f"Drawing Studio {version} is available.")
            box.setInformativeText("Save any open project before installing the update.")
            install = box.addButton("Open Updater", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == install:
                started, _ = QProcess.startDetached(str(self.tool), ["--updater"])
                if not started:
                    QMessageBox.warning(self.window, "Drawing Studio Updates", "Could not open the updater.")
        elif manual:
            if code == 0 and status == QProcess.ExitStatus.NormalExit:
                QMessageBox.information(self.window, "Drawing Studio Updates", "Drawing Studio is up to date.")
            else:
                QMessageBox.warning(self.window, "Drawing Studio Updates", "Could not check the update channel.")
