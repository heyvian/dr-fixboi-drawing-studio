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
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence, QPageLayout, QPageSize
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
RHINO_FILES = "Rhino models (*.3dm)"
SAVE_FILTERS = {
    ".fixboi": PROJECTS,
    ".svg": "Scalable vector graphics (*.svg)",
    ".pdf": "PDF documents (*.pdf)",
    ".psd": "Photoshop documents (*.psd)",
}


def file_revision(stat):
    return f"{stat.st_mtime_ns}:{stat.st_size}:{stat.st_ino}"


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

    def readable_file(self, path, stat=None):
        stat = path.stat() if stat is None else stat
        token = uuid.uuid4().hex
        revision = file_revision(stat)
        self.open_files[token] = (path, revision)
        QTimer.singleShot(60000, lambda: self.open_files.pop(token, None))
        return {"url": f"/open/{token}", "name": path.name, "lastModified": stat.st_mtime_ns // 1_000_000, "revision": revision}

    def requestStarted(self, request):
        url = request.requestUrl()
        if url.host() != "app" or request.requestMethod() != b"GET":
            request.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
            return
        route = url.path()
        if route.startswith("/open/"):
            path, revision = self.open_files.pop(route.removeprefix("/open/"), (None, None))
            try:
                if path is None or file_revision(path.stat()) != revision:
                    request.fail(QWebEngineUrlRequestJob.Error.RequestFailed)
                    return
            except OSError:
                request.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
                return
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
    def __init__(self, profile):
        super().__init__(profile)
        config = SITE / "feedback-config.json"
        self.feedback = QUrl(json.loads(config.read_text(encoding="utf-8"))["origin"] if config.is_file() else "")

    def interceptRequest(self, info):
        url = info.requestUrl()
        if (
            not self.feedback.isEmpty()
            and (url.scheme(), url.host(), url.port()) == (self.feedback.scheme(), self.feedback.host(), self.feedback.port())
            and url.path() in {"/feedback/auth/start", "/feedback/auth/poll", "/feedback/reports"}
            and bytes(info.requestMethod()) in {b"POST", b"OPTIONS"}
        ):
            return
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
        if any(value.startswith("image/") or value.lower() in {".png", ".jpg", ".jpeg", ".webp"} for value in accepted_types):
            return QFileDialog.getOpenFileNames(self.view(), "Attach screenshots", filter="Images (*.png *.jpg *.jpeg *.webp)")[0]
        filters = {
            frozenset({".fixboi"}): PROJECTS,
            frozenset({".3dm"}): RHINO_FILES,
        }.get(frozenset(accepted_types), MODELS if ".fixboi" not in accepted_types else ALL_FILES)
        if mode == self.FileSelectionMode.FileSelectOpenMultiple:
            return QFileDialog.getOpenFileNames(self.view(), "Open in Drawing Studio", filter=filters)[0]
        file, _ = QFileDialog.getOpenFileName(self.view(), "Open in Drawing Studio", filter=filters)
        return [file] if file else []


class WorkspaceView(QWebEngineView):
    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if any(Path(path).suffix.lower() in EXTENSIONS for path in paths):
            self.window().open_files(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class PrintBridge(QObject):
    @Slot(float, float)
    def printSheet(self, width, height):
        self.parent().show_print_dialog(width, height)


class WindowBridge(QObject):
    @Slot(bool, bool)
    def setCommandAvailability(self, can_save, can_print):
        window = self.parent()
        window.save_action.setEnabled(can_save)
        window.print_action.setEnabled(can_print)

    @Slot()
    def checkForUpdates(self):
        self.parent().updates.check(True)

    @Slot()
    def quit(self):
        self.parent().close()


class FileBridge(QObject):
    """Only files selected through native UI or opened by the OS can be read."""
    def __init__(self, window):
        super().__init__(window)
        self.sources = {}

    def describe_files(self, names, watch_only=False):
        entries = []
        for name in names:
            path = Path(name).expanduser().absolute()
            if path.suffix.lower() not in EXTENSIONS or not path.is_file():
                continue
            try:
                entry = {"name": path.name} if watch_only else self.parent().assets.readable_file(path)
            except OSError:
                continue
            if path.suffix.lower() == ".3dm":
                reference = uuid.uuid4().hex
                self.sources[reference] = path
                entry["rhinoSource"] = reference
            entries.append(entry)
        return entries

    @Slot(str, result="QVariantList")
    def chooseFiles(self, mode):
        filters = {"all": ALL_FILES, "model": MODELS, "project": PROJECTS, "replace": RHINO_FILES, "rhino": RHINO_FILES}
        if mode not in filters:
            return []
        settings = self.parent().settings
        directory = settings.value("openDirectory", str(Path.home()))
        if mode in {"project", "replace", "rhino"}:
            title = {"project": "Open Drawing Studio project", "replace": "Replace Rhino model", "rhino": "Link Rhino file"}[mode]
            name, _ = QFileDialog.getOpenFileName(self.parent(), title, directory, filters[mode])
            names = [name] if name else []
        else:
            title = "Open model or project" if mode == "all" else "Open model"
            names, _ = QFileDialog.getOpenFileNames(self.parent(), title, directory, filters[mode])
        if names:
            settings.setValue("openDirectory", str(Path(names[0]).parent))
        return self.describe_files(names, watch_only=mode == "rhino")

    @Slot(str, result="QVariantMap")
    def inspectRhino(self, reference):
        path = self.sources.get(reference)
        try:
            return {"revision": file_revision(path.stat())} if path else {}
        except OSError:
            return {}

    @Slot(str, str, result="QVariantMap")
    def readRhino(self, reference, revision):
        path = self.sources.get(reference)
        if not path:
            return {}
        try:
            stat = path.stat()
            return self.parent().assets.readable_file(path, stat) if file_revision(stat) == revision else {}
        except OSError:
            return {}

    @Slot(str)
    def releaseRhino(self, reference):
        self.sources.pop(reference, None)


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

        self.view = WorkspaceView(self)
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
        self.page.settings().setDefaultTextEncoding("UTF-8")
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
        self.profile.downloadRequested.connect(self.save_download)
        self.view.printFinished.connect(self.print_complete)
        self.page.pdfPrintingFinished.connect(lambda _path, success: self.print_complete(success))
        self.view.loadFinished.connect(self.loaded_workspace)
        self.setCentralWidget(self.view)
        self.install_workspace_bridge()
        self.updates = Updates(self)
        self.setup_commands()
        self.view.setUrl(HOME)

    def command(self, label, key, callback):
        action = QAction(label, self)
        action.setShortcuts(key)
        action.triggered.connect(callback)
        self.addAction(action)
        return action

    def setup_commands(self):
        open_model = self.command("Open Model or Project…", QKeySequence.StandardKey.Open, partial(self.activate, "openFileZone"))
        self.save_action = self.command("Save Project…", QKeySequence.StandardKey.Save, partial(self.activate, "saveProject"))
        self.print_action = self.command("Print…", QKeySequence.StandardKey.Print, self.open_print)
        self.save_action.setEnabled(False)
        self.print_action.setEnabled(False)
        quit_app = self.command("Quit Drawing Studio", QKeySequence.StandardKey.Quit, self.close)
        if sys.platform != "darwin":
            return

        # macOS displays the standard menus in the system menu bar, outside the window.
        bar = self.menuBar()
        bar.setNativeMenuBar(True)
        file_menu = bar.addMenu("&File")
        file_menu.addAction(open_model)
        file_menu.addAction("Open Project…", partial(self.activate, "openProject"))
        file_menu.addAction(self.save_action)
        file_menu.addAction("Link Rhino File…", partial(self.activate, "linkRhinoModel"))
        file_menu.addSeparator()
        file_menu.addAction(self.print_action)
        file_menu.addAction("Load Sample", partial(self.activate, "loadSample"))
        file_menu.addSeparator()
        quit_app.setMenuRole(QAction.MenuRole.QuitRole)
        file_menu.addAction(quit_app)
        view_menu = bar.addMenu("&View")
        view_menu.addAction("3D Model", partial(self.activate, "modeNav"))
        view_menu.addAction("Drawing Sheet", partial(self.activate, "modeDraw"))
        help_menu = bar.addMenu("&Help")
        help_menu.addAction("Check for Updates…", partial(self.updates.check, True))
        help_menu.addAction("Send Feedback…", partial(self.activate, "openFeedback"))
        help_menu.addAction("Credits", partial(self.activate, "openCredits"))

    def activate(self, button):
        self.page.runJavaScript(f"document.getElementById({json.dumps(button)})?.click()")

    def open_print(self):
        self.page.runJavaScript("window.openStudioPrint?.()")

    def loaded_workspace(self, ready):
        self.loaded = ready
        if not ready:
            QMessageBox.critical(self, APP_NAME, "The Drawing Studio workspace could not load.")
            return
        if self.startup_files:
            self.open_files(self.startup_files)
            self.startup_files = []

    def open_files(self, paths):
        if not self.loaded:
            self.startup_files.extend(paths)
            return
        files = self.file_bridge.describe_files(paths)
        if files:
            self.page.runJavaScript(f"window.openStudioFiles({json.dumps(files)})")

    def save_download(self, item):
        name = item.downloadFileName()
        if self.download_directory:
            target = Path(self.download_directory) / name
        else:
            location = Path(self.settings.value("downloadDirectory", str(Path.home()))) / name
            suffix = location.suffix.lower()
            dialog = QFileDialog(self, "Save " + name, str(location.parent), SAVE_FILTERS.get(suffix, "All files (*)"))
            dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            dialog.setDefaultSuffix(suffix.lstrip("."))
            dialog.selectFile(location.name)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                item.cancel()
                return
            target = Path(dialog.selectedFiles()[0])
        self.settings.setValue("downloadDirectory", str(target.parent))
        item.setDownloadDirectory(str(target.parent))
        item.setDownloadFileName(target.name)
        item.accept()

    def install_workspace_bridge(self):
        self.channel = QWebChannel(self.page)
        self.print_bridge = PrintBridge(self)
        self.file_bridge = FileBridge(self)
        self.window_bridge = WindowBridge(self)
        self.channel.registerObject("studioPrint", self.print_bridge)
        self.channel.registerObject("studioFiles", self.file_bridge)
        self.channel.registerObject("studioWindow", self.window_bridge)
        self.page.setWebChannel(self.channel)
        source = QFile(":/qtwebchannel/qwebchannel.js")
        if not source.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError("The Qt WebChannel JavaScript resource is missing.")
        script = QWebEngineScript()
        script.setName("Drawing Studio desktop integration")
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setSourceCode(source.readAll().data().decode("utf-8") + """
          new QWebChannel(qt.webChannelTransport, ({objects}) => {
            window.studioPrintSheet = (width, height) => objects.studioPrint.printSheet(width, height);
            window.studioFileAccess = objects.studioFiles;
            window.studioWindow = objects.studioWindow;
            const save = document.getElementById('saveProject');
            const output = document.getElementById('openSheetExport');
            const stage = document.getElementById('drawingStage');
            const syncCommands = () => objects.studioWindow.setCommandAvailability(!save.disabled, !stage.hidden && !output.disabled);
            const observer = new MutationObserver(syncCommands);
            observer.observe(save, {attributeFilter: ['disabled']});
            observer.observe(output, {attributeFilter: ['disabled']});
            observer.observe(stage, {attributeFilter: ['hidden']});
            syncCommands();
            window.dispatchEvent(new Event('studio-file-access-ready'));
          });
        """)
        self.page.scripts().insert(script)

    def show_print_dialog(self, width, height):
        if not (0 < width <= 120 and 0 < height <= 120) or self.printer:
            return
        landscape = width > height
        paper_width, paper_height = (height, width) if landscape else (width, height)
        page_size = QPageSize(
            QSizeF(paper_width, paper_height), QPageSize.Unit.Inch,
            matchPolicy=QPageSize.SizeMatchPolicy.ExactMatch,
        )
        orientation = QPageLayout.Orientation.Landscape if landscape else QPageLayout.Orientation.Portrait
        layout = QPageLayout(page_size, orientation, QMarginsF())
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
