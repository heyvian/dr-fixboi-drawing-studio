"""Qt window, native dialogs and OS integration for the Drawing Studio workspace."""
import argparse
import json
import mimetypes
import os
import sys
import uuid
from functools import partial
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QFile, QIODevice, QMarginsF, QObject, QSettings, QSizeF, QTimer, QUrl, Slot
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineSettings,
    QWebEngineUrlRequestInterceptor,
    QWebEngineUrlRequestJob,
    QWebEngineUrlScheme,
    QWebEngineUrlSchemeHandler,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMainWindow, QMessageBox

from updater import Updates

APP_NAME = "Dr. FixBoi’s Drawing Studio"
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
SITE = ROOT / "_site"
HOME = QUrl("studio://app/index.html")
MIME = {".js": "text/javascript", ".jsx": "text/plain", ".wasm": "application/wasm", ".webmanifest": "application/manifest+json"}
EXTENSIONS = {".3dm", ".obj", ".ifc", ".gltf", ".glb", ".bin", ".fixboi"}
MODELS = "3D models (*.3dm *.obj *.ifc *.gltf *.glb *.bin)"
PROJECTS = "Drawing Studio projects (*.fixboi)"
ALL_FILES = "Models and projects (*.3dm *.obj *.ifc *.gltf *.glb *.bin *.fixboi)"


def register_scheme():
    scheme = QWebEngineUrlScheme(b"studio")
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(
        QWebEngineUrlScheme.Flag.SecureScheme
        | QWebEngineUrlScheme.Flag.CorsEnabled
        | QWebEngineUrlScheme.Flag.FetchApiAllowed
    )
    QWebEngineUrlScheme.registerScheme(scheme)


class WorkspaceAssets(QWebEngineUrlSchemeHandler):
    def __init__(self, parent):
        super().__init__(parent)
        self.open_files = {}

    def readable_file(self, path):
        token = uuid.uuid4().hex
        self.open_files[token] = path
        QTimer.singleShot(60000, lambda: self.open_files.pop(token, None))
        return {"url": f"/open/{token}", "name": path.name, "lastModified": path.stat().st_mtime_ns // 1_000_000}

    def requestStarted(self, request):
        url = request.requestUrl()
        if url.host() != "app" or request.requestMethod() != b"GET":
            request.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
            return
        route = url.path()
        if route.startswith("/open/"):
            path = self.open_files.pop(route.removeprefix("/open/"), None)
            mime = "application/octet-stream"
        else:
            path = (SITE / route.lstrip("/")).resolve()
            if not path.is_relative_to(SITE.resolve()):
                request.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
                return
            mime = MIME.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path is None or not path.is_file():
            request.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        device = QFile(str(path), request)
        if not device.open(QIODevice.OpenModeFlag.ReadOnly):
            request.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
            return
        request.reply(QByteArray(mime.encode("ascii")), device)


class WorkspaceRequests(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        url = info.requestUrl()
        if url.scheme() not in {"blob", "data"} and (url.scheme() != "studio" or url.host() != "app"):
            info.block(True)


class WorkspacePage(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, is_main_frame):
        if url.scheme() == "studio" and url.host() == "app":
            return True
        if is_main_frame and kind == self.NavigationType.NavigationTypeLinkClicked and url.scheme() == "https":
            QDesktopServices.openUrl(url)
        return False

    def chooseFiles(self, mode, _old_files, accepted_types):
        filters = {
            frozenset({".fixboi"}): PROJECTS,
            frozenset({".3dm"}): "Rhino models (*.3dm)",
        }.get(frozenset(accepted_types), MODELS if ".fixboi" not in accepted_types else ALL_FILES)
        if mode == self.FileSelectionMode.FileSelectOpenMultiple:
            return QFileDialog.getOpenFileNames(self.view(), "Open in Drawing Studio", filter=filters)[0]
        file, _ = QFileDialog.getOpenFileName(self.view(), "Open in Drawing Studio", filter=filters)
        return [file] if file else []


class PrintBridge(QObject):
    @Slot(float, float)
    def printSheet(self, width, height):
        self.parent().show_print_dialog(width, height)


class StudioWindow(QMainWindow):
    def __init__(self, startup_files, download_directory):
        super().__init__()
        test_profile = os.environ.get("STUDIO_TEST_PROFILE") if download_directory else None
        self.settings = QSettings(str(Path(test_profile) / "studio.ini"), QSettings.Format.IniFormat) if test_profile else QSettings()
        self.download_directory = download_directory
        self.startup_files = startup_files
        self.loaded = False
        self.printer = None
        self.setWindowTitle(APP_NAME)
        self.resize(1440, 960)
        geometry = self.settings.value("windowGeometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

        self.view = QWebEngineView(self)
        self.profile = QWebEngineProfile(self) if test_profile else QWebEngineProfile("drawing-studio", self)
        if test_profile:
            self.profile.setPersistentStoragePath(str(Path(test_profile) / "profile"))
            self.profile.setCachePath(str(Path(test_profile) / "cache"))
        self.assets = WorkspaceAssets(self.profile)
        self.requests = WorkspaceRequests(self.profile)
        self.profile.installUrlSchemeHandler(b"studio", self.assets)
        self.profile.setUrlRequestInterceptor(self.requests)
        self.page = WorkspacePage(self.profile, self.view)
        self.view.setPage(self.page)
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
        self.profile.downloadRequested.connect(self.save_download)
        self.view.printFinished.connect(self.print_complete)
        self.page.pdfPrintingFinished.connect(lambda _path, success: self.print_complete(success))
        self.view.loadFinished.connect(self.loaded_workspace)
        self.setCentralWidget(self.view)
        self.install_print_bridge()
        self.updates = Updates(self)
        self.setup_menus()
        self.view.setUrl(HOME)

    def setup_menus(self):
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction("Open Model or Project…", QKeySequence.StandardKey.Open, partial(self.choose_open, ALL_FILES))
        file_menu.addAction("Open Project…", partial(self.choose_open, PROJECTS))
        file_menu.addAction("Save Project…", QKeySequence.StandardKey.Save, partial(self.activate, "saveProject"))
        file_menu.addSeparator()
        file_menu.addAction("Export or Print…", QKeySequence.StandardKey.Print, partial(self.activate, "openSheetExport"))
        file_menu.addAction("Load Sample", partial(self.activate, "loadSample"))
        file_menu.addSeparator()
        file_menu.addAction("Quit", QKeySequence.StandardKey.Quit, self.close)
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction("3D Model", partial(self.activate, "modeNav"))
        view_menu.addAction("Drawing Sheet", partial(self.activate, "modeDraw"))
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("Check for Updates…", partial(self.updates.check, True))
        help_menu.addAction("Credits", partial(self.activate, "openCredits"))

    def activate(self, button):
        self.page.runJavaScript(f"document.getElementById({json.dumps(button)})?.click()")

    def loaded_workspace(self, ready):
        self.loaded = ready
        if not ready:
            QMessageBox.critical(self, APP_NAME, "The Drawing Studio workspace could not load.")
            return
        if self.startup_files:
            self.open_files(self.startup_files)
            self.startup_files = []

    def choose_open(self, filters):
        paths, _ = QFileDialog.getOpenFileNames(self, "Open in Drawing Studio", filter=filters)
        self.open_files(paths)

    def open_files(self, paths):
        if not self.loaded:
            self.startup_files.extend(paths)
            return
        files = []
        for name in paths:
            path = Path(name).expanduser().resolve()
            if path.suffix.lower() in EXTENSIONS and path.is_file():
                files.append(self.assets.readable_file(path))
        if files:
            self.page.runJavaScript(f"window.openStudioFiles({json.dumps(files)})")

    def save_download(self, item):
        name = item.downloadFileName()
        if self.download_directory:
            target = Path(self.download_directory) / name
        else:
            location = Path(self.settings.value("downloadDirectory", str(Path.home()))) / name
            filename, _ = QFileDialog.getSaveFileName(self, "Save " + name, str(location))
            if not filename:
                item.cancel()
                return
            target = Path(filename)
        self.settings.setValue("downloadDirectory", str(target.parent))
        item.setDownloadDirectory(str(target.parent))
        item.setDownloadFileName(target.name)
        item.accept()

    def install_print_bridge(self):
        self.channel = QWebChannel(self.page)
        self.print_bridge = PrintBridge(self)
        self.channel.registerObject("studioPrint", self.print_bridge)
        self.page.setWebChannel(self.channel)
        source = QFile(":/qtwebchannel/qwebchannel.js")
        if not source.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError("The Qt WebChannel JavaScript resource is missing.")
        script = QWebEngineScript()
        script.setName("Drawing Studio print integration")
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setSourceCode(source.readAll().data().decode("utf-8") + """
          new QWebChannel(qt.webChannelTransport, ({objects}) => {
            window.studioPrintSheet = (width, height) => objects.studioPrint.printSheet(width, height);
          });
        """)
        self.page.scripts().insert(script)

    def show_print_dialog(self, width, height):
        if not (0 < width <= 120 and 0 < height <= 120) or self.printer:
            return
        page_size = QPageSize(
            QSizeF(width, height), QPageSize.Unit.Inch,
            matchPolicy=QPageSize.SizeMatchPolicy.ExactMatch,
        )
        layout = QPageLayout(page_size, QPageLayout.Orientation.Portrait, QMarginsF())
        if self.download_directory:
            self.page.printToPdf(str(self.download_directory / "floor-set-print.pdf"), layout)
            return
        self.printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        self.printer.setPageLayout(layout)
        self.printer.setFullPage(True)
        if QPrintDialog(self.printer, self).exec() == QDialog.DialogCode.Accepted:
            self.view.print(self.printer)
        else:
            self.print_complete(False)

    def print_complete(self, _success):
        self.printer = None
        self.page.runJavaScript("window.dispatchEvent(new Event('afterprint'))")

    def closeEvent(self, event):
        self.settings.setValue("windowGeometry", self.saveGeometry())
        self.page.deleteLater()
        super().closeEvent(event)


class StudioApplication(QApplication):
    def __init__(self):
        super().__init__(sys.argv[:1])
        self.window = None
        self.pending_files = []

    def event(self, event):
        if event.type() == QEvent.Type.FileOpen:
            if self.window:
                self.window.open_files([event.file()])
            else:
                self.pending_files.append(event.file())
            return True
        return super().event(event)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="*")
    parser.add_argument("--test-download-directory", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not (SITE / "index.html").is_file():
        parser.error("Run npm run build:web before starting Drawing Studio from source.")
    register_scheme()
    app = StudioApplication()
    app.setOrganizationName("Dr. FixBoi")
    app.setApplicationName("Drawing Studio")
    app.setApplicationVersion(json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"])
    app.setWindowIcon(QIcon(str(SITE / "src/assets/share/icon-512.png")))
    app.window = StudioWindow(args.files + app.pending_files, args.test_download_directory)
    app.window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
