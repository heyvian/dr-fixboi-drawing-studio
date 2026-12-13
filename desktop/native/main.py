"""Drawing Studio's desktop application using Qt widgets and the compiled engine."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import sys
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QEvent, QRectF, QSettings, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter, QPalette, QPen, QPixmap, QSurfaceFormat
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter,
    QStackedWidget, QTabBar, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import exports
from cut_guides import plane_wire, sheet_projector, volume_wire
from drawing import (
    DEFAULT_WIDTHS, PAPER, SCALES, VIEWS, annotate, camera_for, cut_plane, floor_requests,
    make_scene, perspective_for, plane_equation, plane_tilt, request, rotate_plane, sheet_for, title_for,
)
from feedback_dialog import FeedbackDialog
from model import open_model, read_model
from project import MODEL_EXTENSIONS
from progress import DrawingProgress
from settings_search import SettingsSearch
from site_controls import SiteControls
from site_section import read_site_section
from tiling import plan_tiles
from updater import Updates
from viewport import SheetViewport, Viewport
from workspace_style import ColourSwatch, PenSample, WORKSPACE_STYLE, action_style, icon, theme

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
NATIVE_BUILD = ROOT if getattr(sys, "frozen", False) else ROOT / "desktop/build/native"
BRAND = ROOT / "src/assets/share"
VERSION = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
APP_NAME = "Dr. FixBoi’s Drawing Studio"
MODEL_FILTER = "3D models (*.3dm *.obj *.ifc *.gltf *.glb)"
PROJECT_FILTER = "Drawing Studio projects (*.fixboi)"
PAPER_LABELS = {"letter": "Letter · 8.5 × 11 in", "tabloid": "Tabloid · 11 × 17 in",
                **{key: f"{key.upper()} · {width} × {height} mm"
                   for key, (width, height) in PAPER.items() if key in ("a0", "a1", "a2", "a3", "a4")},
                **{key: f"ARCH {key[5:].upper()} · {width / 25.4:g} × {height / 25.4:g} in"
                   for key, (width, height) in PAPER.items() if key.startswith("arch-")}}


def command_button(text, glyph=None, primary=False):
    button = QPushButton(text)
    if glyph:
        button.setIcon(icon(glyph))
    return action_style(button) if primary else button


def combo(labels):
    control = QComboBox()
    for key, label in labels.items():
        control.addItem(label, key)
    return control


def select(control, value):
    index = control.findData(value)
    if index >= 0:
        control.setCurrentIndex(index)


def numeric(minimum, maximum, step=.1, decimals=3):
    control = QDoubleSpinBox()
    control.setRange(minimum, maximum)
    control.setSingleStep(step)
    control.setDecimals(decimals)
    control.setKeyboardTracking(False)
    return control


def pane():
    widget = QWidget()
    content = QFormLayout(widget)
    content.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    content.setContentsMargins(9, 9, 9, 9)
    content.setVerticalSpacing(8)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area, content


def property_group(parent, title):
    card = QFrame()
    card.setProperty("panelCard", True)
    form = QFormLayout(card)
    form.setContentsMargins(10, 9, 10, 10)
    form.setHorizontalSpacing(10)
    form.setVerticalSpacing(6)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    caption = QLabel(title)
    caption.setProperty("panelHeading", True)
    form.addRow(caption)
    parent.addRow(card)
    return form


def text_label(text, bold=False):
    label = QLabel(text)
    if bold:
        font = QFont(label.font())
        font.setBold(True)
        label.setFont(font)
    return label


class Header(QWidget):
    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#251e30"))
            painter.setPen(QPen(QColor("#40334d"), 1))
            for x in range(self.width() // 3, self.width(), 36):
                painter.drawLine(x, self.height(), x + 92, 0)
            painter.setPen(QColor("#a38eb0"))
            painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)


class SplashArt(QWidget):
    def __init__(self):
        super().__init__()
        picture = QPixmap(str(BRAND / "social-card.png"))
        self.picture = picture.copy(picture.width() // 2, 12, picture.width() // 2, picture.height() - 12)

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            scaled = self.picture.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            painter.drawPixmap((self.width() - scaled.width()) // 2, (self.height() - scaled.height()) // 2, scaled)


class TilePreview(QWidget):
    def __init__(self, sheet):
        super().__init__()
        self.sheet = sheet
        self.plan = None
        self.setFixedSize(100, 74)

    def set_plan(self, plan):
        self.plan = plan
        self.update()

    def paintEvent(self, _event):
        if not self.plan:
            return
        scale = min((self.width() - 4) / self.sheet.width, (self.height() - 4) / self.sheet.height)
        with QPainter(self) as painter:
            painter.translate((self.width() - self.sheet.width * scale) / 2,
                              (self.height() - self.sheet.height * scale) / 2)
            painter.setPen(QPen(QColor("#754398"), 1))
            for tile in self.plan.tiles:
                painter.setBrush(QColor("#d6bfe3" if tile.rotated else "#eee5f2"))
                painter.drawRect(QRectF(tile.x * scale, tile.y * scale, tile.trim_width * scale, tile.trim_height * scale))


class Window(QMainWindow):
    completed = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(BRAND / "icon-512.png")))
        self.resize(1430, 920)
        self.setMinimumSize(800, 525)
        self.setAcceptDrops(True)
        self.preferences = QSettings()
        self.model = self.project = self.scene = None
        self.source_path = None
        self.current_sheet = None
        self.current_frame = None
        self.site_trace_kind = None
        self.active_cut = None
        self.cut_wires = {}
        self.volume_sources_model = None
        self.importing = self.rendering = self.syncing = self.closing = False
        self.exporting = self.deferred_render = False
        self.close_after_export = False
        self.revision = 0
        self.view_mode = "nav"
        self.sheet_orbit = False
        self.linked = None
        self.link_revision = self.link_observed = self.link_failed = None
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="DrawingStudio")
        self.completed.connect(self.task_finished)
        self.render_timer = QTimer(self, interval=95, singleShot=True)
        self.render_timer.timeout.connect(self.render)
        self.link_timer = QTimer(self, interval=700)
        self.link_timer.timeout.connect(self.inspect_link)
        self.build_interface()
        self.progress = DrawingProgress(self)
        self.updates = Updates(self)

    def section(self, text):
        label = text_label(text, True)
        label.setAutoFillBackground(True)
        label.setMargin(8)
        palette = label.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#2c2337"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#fff8ff"))
        label.setPalette(palette)
        return label

    def action(self, menu, label, callback, shortcut=None):
        entry = menu.addAction(label, callback)
        if shortcut:
            entry.setShortcut(shortcut)
        self.addAction(entry)
        return entry

    def build_interface(self):
        central = QWidget()
        central.setStyleSheet(WORKSPACE_STYLE)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setCentralWidget(central)
        header = Header()
        top = QHBoxLayout(header)
        top.setContentsMargins(16, 13, 16, 13)
        self.file_button, self.help_button = QToolButton(), QToolButton()
        for button, caption in ((self.file_button, "File"), (self.help_button, "Help")):
            button.setText(caption)
            button.setProperty("menuRole", True)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setMenu(QMenu(button))
            top.addWidget(button)
        action_style(self.file_button)
        action_style(self.help_button, "workspace")
        self.filename = text_label("")
        self.filename.setProperty("documentName", True)
        self.filename.hide()
        top.addWidget(self.filename)
        self.mode_buttons = {}
        for mode, text in (("nav", "3D Model"), ("draw", "Drawing Sheet")):
            button = action_style(QPushButton(text, checkable=True), "workspace")
            button.clicked.connect(lambda _checked, m=mode: self.show_mode(m))
            button.setEnabled(False)
            self.mode_buttons[mode] = button
            top.addWidget(button)
        top.addStretch()
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(32, 32))
        top.addWidget(logo)
        identity = text_label("Dr. FixBoi®’s\nDRAWING STUDIO  |  V" + VERSION, True)
        identity_palette = identity.palette()
        identity_palette.setColor(QPalette.ColorRole.WindowText, QColor("#faf3eb"))
        identity.setPalette(identity_palette)
        top.addWidget(identity)
        outer.addWidget(header)
        self.make_menus()
        self.modes = QStackedWidget()
        outer.addWidget(self.modes, 1)
        splash = QWidget()
        splash_layout = QHBoxLayout(splash)
        splash_layout.setContentsMargins(0, 0, 0, 0)
        intro = QVBoxLayout()
        intro.setContentsMargins(35, 20, 25, 20)
        splash_layout.addLayout(intro, 3)
        splash_layout.addWidget(SplashArt(), 2)
        intro.addStretch()
        splash_title = text_label("Dr. FixBoi®’s\nDrawing Studio", True)
        title_font = QFont("Sans Serif", 39, QFont.Weight.Black)
        splash_title.setFont(title_font)
        intro.addWidget(splash_title)
        subtitle = text_label("Make plans, sections, elevations and axonometrics from your 3D model.")
        subtitle.setWordWrap(True)
        intro.addWidget(subtitle)
        buttons = QHBoxLayout()
        open_button = command_button("Open model or project", "open", primary=True)
        open_button.clicked.connect(lambda: self.pick_file("open"))
        sample_button = QPushButton("Load sample")
        sample_button.clicked.connect(lambda: self.open_path(None))
        buttons.addWidget(open_button)
        buttons.addWidget(sample_button)
        buttons.addStretch()
        intro.addLayout(buttons)
        hint = text_label("Drop a .3dm, .obj, .ifc, .gltf, .glb or .fixboi file here.")
        hint.setWordWrap(True)
        intro.addWidget(hint)
        intro.addStretch()
        self.modes.addWidget(splash)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.modes.addWidget(split)
        self.left = QWidget()
        self.left.setMinimumWidth(185)
        left = QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 0)
        left.addWidget(self.section("PROJECT BROWSER"))
        side = QVBoxLayout()
        side.setContentsMargins(8, 3, 8, 8)
        side.setSpacing(7)
        left.addLayout(side, 1)
        side.addWidget(text_label("Saved views", True))
        self.saved = QListWidget()
        self.saved.setAccessibleName("Saved views")
        self.saved.setMaximumHeight(180)
        self.saved.itemDoubleClicked.connect(lambda _item: self.edit_view("open"))
        side.addWidget(self.saved)
        self.saved_empty = QLabel("No saved views")
        self.saved_empty.setProperty("panelHint", True)
        side.addWidget(self.saved_empty)
        self.saved.hide()
        view_buttons = QHBoxLayout()
        save_view = command_button("Save view…", "add")
        save_view.clicked.connect(lambda: self.edit_view("new"))
        view_buttons.addWidget(save_view, 1)
        more = QToolButton()
        more.setText("⋯")
        more.setAccessibleName("Saved view actions")
        more.setToolTip("Open, update, rename, or delete the selected view")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(more)
        for command, label in (("open", "Open view"), ("update", "Update view"),
                               ("rename", "Rename…"), ("delete", "Delete…")):
            menu.addAction(label).triggered.connect(lambda _checked, c=command: self.edit_view(c))
        more.setMenu(menu)
        more.setEnabled(False)
        self.saved.currentRowChanged.connect(lambda index: more.setEnabled(index >= 0))
        view_buttons.addWidget(more)
        side.addLayout(view_buttons)
        side.addSpacing(7)
        side.addWidget(text_label("Model layers", True))
        self.layer_scroll = QScrollArea()
        self.layer_scroll.setWidgetResizable(True)
        self.layer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.layer_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(self.layer_scroll, 1)
        split.addWidget(self.left)
        center = QWidget()
        content = QVBoxLayout(center)
        content.setContentsMargins(9, 9, 9, 6)
        self.workspace_tools = QHBoxLayout()
        self.workspace_title = text_label("Model space", True)
        self.workspace_tools.addWidget(self.workspace_title)
        self.workspace_actions = QHBoxLayout()
        self.workspace_actions.addStretch()
        self.capture = command_button("Capture to sheet", "capture", primary=True)
        self.capture.clicked.connect(self.capture_view)
        self.orbit = command_button("Orbit view", "orbit")
        self.orbit.clicked.connect(self.toggle_sheet_orbit)
        self.export = command_button("Export…", "export", primary=True)
        self.export.clicked.connect(self.export_dialog)
        for item in (self.capture, self.orbit, self.export):
            self.workspace_actions.addWidget(item)
        self.workspace_tools.addLayout(self.workspace_actions)
        content.addLayout(self.workspace_tools)
        self.toolbar = QWidget()
        toolbar = QHBoxLayout(self.toolbar)
        toolbar.setContentsMargins(0, 0, 0, 0)
        self.projections = {}
        for key, name in VIEWS.items():
            button = action_style(QPushButton(name, checkable=True), "projection")
            button.clicked.connect(lambda _checked, k=key: self.projection(k))
            toolbar.addWidget(button)
            self.projections[key] = button
        self.compact_projection = combo({})
        self.compact_projection.setAccessibleName("Drawing projection")
        self.compact_projection.setToolTip("Choose a projection")
        self.compact_projection.activated.connect(lambda index: self.projection(self.compact_projection.itemData(index)))
        self.compact_projection.hide()
        toolbar.addWidget(self.compact_projection)
        toolbar.addStretch()
        self.scale = combo({key: "Auto scale" if key == "auto" else "1:" + key for key in SCALES})
        self.scale.setAccessibleName("Drawing scale")
        self.scale.setToolTip("Choose a scale, fit the drawing to the sheet, or match the captured 3D view")
        self.scale.currentIndexChanged.connect(lambda: self.setting("scale", self.scale.currentData()))
        toolbar.addWidget(self.scale)
        self.fit = command_button("Fit", "fit")
        self.fit.clicked.connect(self.fit_view)
        toolbar.addWidget(self.fit)
        self.pick_center = QPushButton("Set orbit centre")
        self.pick_center.clicked.connect(self.place_orbit_focus)
        toolbar.addWidget(self.pick_center)
        self.toolbar.installEventFilter(self)
        content.addWidget(self.toolbar)
        self.drawings = QStackedWidget()
        self.viewport = Viewport()
        self.viewport.camera_changed.connect(self.store_camera)
        self.viewport.failed.connect(self.status_bar)
        self.sheet_view = SheetViewport()
        self.sheet_view.orbit.connect(self.toggle_sheet_orbit)
        self.sheet_view.moved.connect(self.move_sheet)
        self.sheet_view.handle_moved.connect(self.move_handle)
        self.sheet_view.handle_preview.connect(self.preview_plane_handle)
        self.sheet_view.handle_cancelled.connect(self.sync_guide)
        self.sheet_view.trace_changed.connect(self.sync_site_controls)
        self.sheet_view.trace_finished.connect(self.finish_site_trace)
        self.sheet_view.trace_cancelled.connect(self.cancel_site_trace)
        self.drawings.addWidget(self.viewport)
        self.drawings.addWidget(self.sheet_view)
        content.addWidget(self.drawings, 1)
        split.addWidget(center)
        right = QWidget()
        right.setMinimumWidth(302)
        inspector = QVBoxLayout(right)
        inspector.setContentsMargins(0, 0, 0, 0)
        inspector.addWidget(self.section("PROPERTIES"))
        self.settings_search = SettingsSearch(self)
        inspector.addWidget(self.settings_search)
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self.inspector_changed)
        inspector.addWidget(self.tabs, 1)
        split.addWidget(right)
        split.setSizes([224, 849, 343])
        split.setStretchFactor(1, 1)
        self.make_inspector()
        self.index_settings()
        self.banner = QWidget()
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.setContentsMargins(12, 3, 12, 4)
        self.link_message = text_label("")
        self.link_message.setWordWrap(True)
        banner_layout.addWidget(self.link_message, 1)
        self.apply_link = QPushButton("Update model")
        self.apply_link.clicked.connect(self.update_linked)
        banner_layout.addWidget(self.apply_link)
        self.banner.hide()
        outer.insertWidget(1, self.banner)
        self.statusBar().setSizeGripEnabled(False)

    def make_menus(self):
        file = self.file_button.menu()
        self.action(file, "Open model or project…", lambda: self.pick_file("open"), QKeySequence.StandardKey.Open)
        self.action(file, "Open project…", lambda: self.pick_file("project"))
        self.replace_action = self.action(file, "Replace Rhino model…", lambda: self.pick_file("replace"))
        self.action(file, "Link Rhino file…", lambda: self.pick_file("link"))
        self.auto_link = self.action(file, "Update linked Rhino model automatically", self.inspect_link)
        self.auto_link.setCheckable(True)
        self.auto_link.setEnabled(False)
        self.stop_link_action = self.action(file, "Stop watching Rhino file", self.stop_link)
        self.stop_link_action.setEnabled(False)
        self.save_action = self.action(file, "Save project…", self.save_project, QKeySequence.StandardKey.Save)
        self.print_action = self.action(file, "Print…", lambda: self.export_dialog("print"), QKeySequence.StandardKey.Print)
        self.action(file, "Load sample", lambda: self.open_path(None))
        self.details_action = self.action(file, "File details…", self.file_details)
        self.action(file, "Quit Drawing Studio", self.close, QKeySequence.StandardKey.Quit)
        help_menu = self.help_button.menu()
        self.action(help_menu, "User guide", lambda: QDesktopServices.openUrl(QUrl(
            "https://heyvian.github.io/dr-fixboi-drawing-studio/wiki/desktop.html")))
        self.action(help_menu, "Send feedback…", self.feedback)
        self.action(help_menu, "Check for updates…", lambda: self.updates.check(manual=True))
        self.action(help_menu, "About Drawing Studio", lambda:
                    QMessageBox.about(self, APP_NAME, f"Drawing Studio V{VERSION}\n\nI like oat milk lattes."))
        if sys.platform == "darwin":
            menu = self.menuBar()
            for label, original in (("File", file), ("Help", help_menu)):
                native = menu.addMenu(label)
                native.addActions(original.actions())
            if menu.isNativeMenuBar():
                self.file_button.hide()
                self.help_button.hide()
        for action in (self.replace_action, self.save_action, self.print_action, self.details_action):
            action.setEnabled(False)

    def make_inspector(self):
        view, form = pane()
        self.tabs.addTab(view, "View")
        camera = property_group(form, "Orientation")
        self.heading = combo({i * 45: name for i, name in enumerate(("N", "NE", "E", "SE", "S", "SW", "W", "NW"))})
        self.heading.currentIndexChanged.connect(self.change_heading)
        camera.addRow("Direction", self.heading)
        form = property_group(form, "Drawing appearance")
        self.render_mode = combo({"linework": "Linework", "color": "Shaded colours", "flat": "Flat colours"})
        self.render_mode.currentIndexChanged.connect(lambda: self.setting("mode", self.render_mode.currentData()))
        form.addRow("Rendering", self.render_mode)
        self.quality = combo({"fast": "Fast · Saved mesh", "medium": "Medium · Refined mesh", "detail": "Detail · CAD surfaces"})
        select(self.quality, self.preferences.value("geometryQuality", "detail"))
        self.quality.currentIndexChanged.connect(self.change_quality)
        form.addRow("Drawing quality", self.quality)
        self.glazing = QCheckBox("See through glazing")
        self.glazing.toggled.connect(lambda value: self.setting("glazing", value))
        form.addRow(self.glazing)

        paper, form = pane()
        self.tabs.addTab(paper, "Paper")
        page_setup = property_group(form, "Page setup")
        self.paper_size = combo(PAPER_LABELS)
        self.paper_size.currentIndexChanged.connect(lambda: self.setting("paper", self.paper_size.currentData()))
        page_setup.addRow("Paper size", self.paper_size)
        self.custom_paper_button = command_button("Custom paper size…", "add")
        self.custom_paper_button.clicked.connect(self.custom_paper)
        page_setup.addRow(self.custom_paper_button)
        self.orientation = combo({"landscape": "Landscape", "portrait": "Portrait"})
        self.orientation.currentIndexChanged.connect(lambda: self.setting("orientation", self.orientation.currentData()))
        page_setup.addRow("Orientation", self.orientation)
        self.paper_ink = ColourSwatch("Paper colour")
        self.paper_ink.clicked.connect(lambda: self.set_color("paper", pen=True))
        page_setup.addRow("Paper colour", self.paper_ink)
        form = property_group(form, "Title block")
        self.titles = [QLineEdit() for _ in range(4)]
        for index, label in enumerate(("Sheet title", "Sheet no.", "Revision", "View title")):
            field = self.titles[index]
            field.textEdited.connect(lambda value, i=index: self.change_title(i, value))
            form.addRow(label, field)
        self.titles[3].setPlaceholderText("Automatic")
        for name, key in (("North arrow", "showNorthArrow"), ("Scale bar", "showScaleBar")):
            check = QCheckBox(name)
            check.toggled.connect(lambda value, k=key: self.setting(k, value, annotations=True))
            form.addRow(check)
            setattr(self, key, check)

        pens, form = pane()
        self.tabs.addTab(pens, "Pens")
        weights = property_group(form, "Line weights")
        self.pen_mode = combo({"distance": "Camera distance", "component": "Layers", "profile": "Outlines and detail",
                               "rhino": "Rhino print widths by layer"})
        self.pen_mode.currentIndexChanged.connect(lambda: self.pen_setting("mode", self.pen_mode.currentData()))
        weights.addRow("Assignment", self.pen_mode)
        self.pen_count = QSpinBox()
        self.pen_count.setRange(1, 5)
        self.pen_count.valueChanged.connect(self.change_pen_count)
        weights.addRow("Number of pens", self.pen_count)
        self.pen_widths = []
        self.pen_colors = []
        self.pen_samples = []
        self.pen_rows = []
        for i in range(5):
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            line = numeric(.01, 5, .01, 2)
            line.setAccessibleName(f"Pen {i + 1} width in millimetres")
            line.setSuffix(" mm")
            line.valueChanged.connect(lambda value, index=i: self.change_pen(index, "widths", value))
            color = ColourSwatch(f"Pen {i + 1} colour", compact=True)
            color.clicked.connect(lambda _, index=i: self.set_pen_color(index))
            sample = PenSample()
            layout.addWidget(sample)
            layout.addWidget(line, 1)
            layout.addWidget(color)
            caption = QLabel(f"Pen {i + 1}")
            weights.addRow(caption, row)
            self.pen_widths.append(line)
            self.pen_colors.append(color)
            self.pen_samples.append(sample)
            self.pen_rows.append((caption, row))
        form = property_group(form, "Edge emphasis")
        self.outlines = QCheckBox("Key outlines")
        self.outlines.toggled.connect(lambda value: self.pen_setting("componentOutlines", value))
        form.addRow(self.outlines)
        self.silhouette = QCheckBox("Overall silhouette")
        self.silhouette.toggled.connect(lambda value: self.pen_setting("silhouette", value))
        form.addRow(self.silhouette)

        self.cut_tabs = QTabWidget()
        self.tabs.addTab(self.cut_tabs, "Cuts")
        objects, cuts = pane()
        appearance, fill = pane()
        self.cut_tabs.addTab(objects, "Objects")
        self.cut_tabs.addTab(appearance, "Fill and hatch")
        site_area, site_form = pane()
        self.site_controls = SiteControls()
        self.site_controls.changed.connect(self.set_site_value)
        self.site_controls.start_trace.connect(self.start_site_trace)
        self.site_controls.trace_action.connect(self.site_trace_action)
        site_form.addRow(self.site_controls)
        self.cut_tabs.addTab(site_area, "Ground & water")
        self.cut_tabs.currentChanged.connect(self.inspector_changed)

        form = property_group(cuts, "Clipping objects")
        self.volume_kind = combo({"box": "Rectangular prism", "spheroid": "Spheroid",
                                  "plane": "Plane", "model": "Model object"})
        form.addRow("Shape", self.volume_kind)
        self.volume_source = QComboBox()
        self.volume_source.setAccessibleName("Source clipping object")
        self.volume_source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.volume_source.setMinimumContentsLength(16)
        form.addRow("Source object", self.volume_source)
        form.setRowVisible(self.volume_source, False)
        self.volume_kind.currentIndexChanged.connect(lambda _index, layout=form:
            layout.setRowVisible(self.volume_source, self.volume_kind.currentData() == "model"))
        self.volume_kind.currentIndexChanged.connect(self.populate_volume_sources)
        self.add_object_button = command_button("Add object", "add")
        self.add_object_button.clicked.connect(self.add_cut_object)
        form.addRow(self.add_object_button)
        selected = QWidget()
        row = QHBoxLayout(selected)
        row.setContentsMargins(0, 0, 0, 0)
        self.cut_objects = QComboBox()
        self.cut_objects.setAccessibleName("Selected clipping object")
        self.cut_objects.currentIndexChanged.connect(self.select_cut_object)
        row.addWidget(self.cut_objects, 1)
        self.remove_cut = QPushButton("Remove")
        self.remove_cut.clicked.connect(self.remove_cut_object)
        row.addWidget(self.remove_cut)
        form.addRow(selected)

        form = property_group(fill, "Exposed cut faces")
        self.cut_treatment = combo({"none": "Outline only", "solid": "Solid fill", "diagonal": "Diagonal hatch",
                                     "crosshatch": "Crosshatch"})
        self.cut_treatment.currentIndexChanged.connect(lambda: self.setting("cutTreatment", self.cut_treatment.currentData()))
        form.addRow("Treatment", self.cut_treatment)
        self.cut_ink = ColourSwatch("Cut colour")
        self.cut_ink.clicked.connect(lambda: self.set_color("cutColor"))
        form.addRow("Cut colour", self.cut_ink)
        self.hatch_spacing = numeric(.5, 20, .5, 1)
        self.hatch_spacing.valueChanged.connect(lambda value: self.setting("hatchSpacing", value))
        form.addRow("Hatch spacing (mm)", self.hatch_spacing)
        self.fill_form = form
        form = property_group(cuts, "Plane position")
        self.plane_group = form.parentWidget()
        self.axis = combo({"vertical": "Vertical", "horizontal": "Horizontal"})
        self.axis.currentIndexChanged.connect(lambda: self.plane_setting("axis", self.axis.currentData()))
        form.addRow("Orientation", self.axis)
        self.angle = numeric(0, 360, 5, 1)
        self.angle.valueChanged.connect(lambda value: self.plane_setting("angle", value))
        form.addRow("Direction (°)", self.angle)
        self.tilt = numeric(-90, 90, 1, 1)
        self.tilt.valueChanged.connect(lambda value: self.plane_setting("tilt", value))
        form.addRow("Normal elevation (°)", self.tilt)
        plane_help = text_label("Drag the arrow to move the plane. In Plan or Elevation, drag the ring to rotate. Hold Shift to snap by 15°.")
        plane_help.setProperty("panelHint", True)
        plane_help.setWordWrap(True)
        form.addRow(plane_help)
        self.offset = numeric(-1000000, 1000000, .1)
        self.offset.valueChanged.connect(lambda value: self.plane_setting("offset", value))
        form.addRow("Offset (m)", self.offset)
        offset_controls = QWidget()
        offset_row = QHBoxLayout(offset_controls)
        offset_row.setContentsMargins(0, 0, 0, 0)
        self.cut_slider = QSlider(Qt.Orientation.Horizontal)
        self.cut_slider.setAccessibleName("Clipping plane offset")
        self.cut_slider.setTracking(False)
        self.cut_slider.valueChanged.connect(lambda value: self.plane_setting("offset", value / 1000))
        self.zero_plane = QPushButton("Zero")
        self.zero_plane.clicked.connect(lambda: self.set_plane_offset(0))
        offset_row.addWidget(self.cut_slider, 1)
        offset_row.addWidget(self.zero_plane)
        form.addRow(offset_controls)
        self.flip = QCheckBox("Flip kept side")
        self.flip.toggled.connect(lambda value: self.plane_setting("flip", value))
        form.addRow(self.flip)
        self.align_plane = command_button("Align view to plane", "fit")
        self.align_plane.clicked.connect(lambda: self.projection("aligned"))
        form.addRow(self.align_plane)
        form = property_group(cuts, "Section view")
        self.section_projection = combo({"orthographic": "Orthographic", "perspective": "Section perspective"})
        self.section_projection.currentIndexChanged.connect(lambda:
            self.setting("sectionProjection", self.section_projection.currentData()))
        self.section_projection.currentIndexChanged.connect(self.update_cut_fields)
        form.addRow("Section projection", self.section_projection)
        self.section_lens = numeric(8, 200, 1, 0)
        self.section_lens.valueChanged.connect(lambda value: self.setting("sectionLens", value))
        form.addRow("Lens (mm)", self.section_lens)
        self.section_origin = combo({"sheet": "Point on sheet", "camera": "Captured 3D camera"})
        self.section_origin.currentIndexChanged.connect(lambda:
            self.setting("sectionOrigin", self.section_origin.currentData()))
        self.section_origin.currentIndexChanged.connect(self.update_cut_fields)
        form.addRow("Perspective origin", self.section_origin)
        self.section_camera_button = command_button("Use current 3D camera", "capture")
        self.section_camera_button.clicked.connect(self.capture_section_camera)
        form.addRow(self.section_camera_button)
        self.section_origin_x = numeric(0, 100, 5, 0)
        self.section_origin_x.valueChanged.connect(lambda value: self.change_section_origin(0, value))
        form.addRow("Perspective origin X (%)", self.section_origin_x)
        self.section_origin_y = numeric(0, 100, 5, 0)
        self.section_origin_y.valueChanged.connect(lambda value: self.change_section_origin(1, value))
        form.addRow("Perspective origin Y (%)", self.section_origin_y)
        self.section_form = form
        form = property_group(cuts, "Volume position and size")
        self.volume_group = form.parentWidget()
        self.volume_mode = combo({"outside": "Outside every volume", "inside": "Inside any volume"})
        self.volume_mode.currentIndexChanged.connect(lambda: self.setting("volumeMode", self.volume_mode.currentData()))
        form.addRow("Keep", self.volume_mode)
        self.volume_values = []
        for group, labels in (("Position (m)", ("X", "Y", "Z")), ("Dimensions (m)", ("Width", "Depth", "Height"))):
            fields = QWidget()
            columns = QHBoxLayout(fields)
            columns.setContentsMargins(0, 0, 0, 0)
            columns.setSpacing(4)
            for label in labels:
                column = QVBoxLayout()
                column.setSpacing(3)
                index = len(self.volume_values)
                field = numeric(-1e6 if index < 3 else .001, 1e6)
                field.setAccessibleName(f"{label} {'position' if index < 3 else 'size'} in metres")
                field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                field.valueChanged.connect(lambda value, i=index: self.volume_value(i, value))
                self.volume_values.append(field)
                column.addWidget(QLabel(label))
                column.addWidget(field)
                columns.addLayout(column, 1)
            form.addRow(QLabel(group))
            form.addRow(fields)
        hint = QLabel("Drag an axis handle on the sheet to move the selected object.")
        hint.setProperty("panelHint", True)
        hint.setWordWrap(True)
        form.addRow(hint)
        form = property_group(cuts, "Floor plans")
        self.storey = numeric(1, 20, .1)
        self.storey.valueChanged.connect(lambda value: self.setting("storey", value))
        form.addRow("Storey height (m)", self.storey)
        self.cut_treatment.currentIndexChanged.connect(self.update_cut_fields)

    def index_settings(self):
        search = self.settings_search
        search.add("View", ((self.tabs, 0),), [
            ("Direction", self.heading, "orientation camera compass azimuth"),
            ("Rendering", self.render_mode, "linework shaded flat model colours"),
            ("Drawing quality", self.quality, "geometry mode fast medium detail mesh B-rep CAD solids"),
            ("See through glazing", self.glazing, "glass transparency", self.render_mode,
             "Available when the model contains glazing."),
        ])
        search.add("Paper", ((self.tabs, 1),), [
            ("Paper size", self.paper_size, "sheet format letter tabloid A4 A3 A2 A1 A0"),
            ("Custom paper size", self.custom_paper_button, "page dimensions width height"),
            ("Page orientation", self.orientation, "portrait landscape"),
            ("Paper colour", self.paper_ink, "page background"),
            ("Sheet title", self.titles[0], "name title block"),
            ("Sheet number", self.titles[1], "page number title block"),
            ("Revision", self.titles[2], "title block revision number"),
            ("View title", self.titles[3], "drawing name label title block"),
            ("North arrow", self.showNorthArrow, "compass annotation"),
            ("Scale bar", self.showScaleBar, "ruler graphic annotation"),
        ])
        search.add("Pens", ((self.tabs, 2),), [
            ("Line weight assignment", self.pen_mode, "stroke thickness print weights camera distance Rhino layers"),
            ("Number of pens", self.pen_count, "line widths line weights"),
            ("Key outlines", self.outlines, "edge emphasis"),
            ("Overall silhouette", self.silhouette, "edge emphasis profile outer outline"),
        ])
        search.add("Pens", ((self.tabs, 2),), [
            (f"Pen {index + 1} {prop}", control, terms, self.pen_count,
             f"Add pen {index + 1} to edit this setting.")
            for index, (width, colour) in enumerate(zip(self.pen_widths, self.pen_colors))
            for prop, control, terms in (("width", width, "line weight thickness millimetres"),
                                         ("colour", colour, "ink black stroke"))
        ])
        cut_panels = ((self.tabs, 3), (self.cut_tabs, 0))
        search.add("Cuts › Objects", cut_panels, [
            ("Clipping object shape", self.volume_kind, "cutter plane spheroid sphere box rectangular prism model object"),
            ("Add clipping object", self.add_object_button, "new plane section volume cutter"),
            ("Clipping source object", self.volume_source, "closed mesh cutter", self.volume_kind,
             "Choose Model object to select a source."),
            ("Clipping object keep mode", self.volume_mode, "inside outside include exclude union", self.volume_kind,
             "Add or select a clipping volume to choose what to keep."),
            ("Clipping plane orientation", self.axis, "horizontal vertical section", self.volume_kind,
             "Add or select a plane to change its orientation."),
            ("Clipping plane direction", self.angle, "rotate plane angle degrees", self.volume_kind,
             "Select a plane with a visible direction in plan."),
            ("Clipping plane normal elevation", self.tilt, "rotate tilt gumball", self.volume_kind,
             "Add or select a clipping plane to change its tilt."),
            ("Clipping plane offset", self.offset, "move cut position", self.volume_kind,
             "Add or select a plane to set its offset."),
            ("Flip kept side", self.flip, "reverse clipping plane inside outside", self.volume_kind,
             "Add or select a plane to flip its kept side."),
            ("Section projection", self.section_projection, "perspective orthographic", self.volume_kind,
             "Add or select a plane to adjust section projection."),
            ("Perspective lens", self.section_lens, "focal length mm", self.section_projection,
             "Choose Section perspective to adjust the lens."),
            ("Perspective origin", self.section_origin, "camera point on sheet", self.section_projection,
             "Choose Section perspective to adjust its origin."),
            ("Storey height", self.storey, "floor levels plan set"),
        ])
        search.add("Cuts › Objects", cut_panels, [
            (f"Clipping object {name}", control, terms, self.volume_kind,
             "Add or select a clipping volume to edit its dimensions or position.")
            for name, control, terms in zip(("X position", "Y position", "Z position", "width", "depth", "height"),
                                            self.volume_values, ("move axis",) * 3 + ("resize size",) * 3)
        ])
        search.add("Cuts › Fill and hatch", ((self.tabs, 3), (self.cut_tabs, 1)), [
            ("Cut fill and hatch", self.cut_treatment, "cut solids poche treatment pattern crosshatch diagonal solid"),
            ("Cut colour", self.cut_ink, "ink fill hatch colour"),
            ("Hatch spacing", self.hatch_spacing, "interval distance millimetres pattern", self.cut_treatment,
             "Choose a hatch treatment to set the spacing."),
        ])
        search.add("Cuts › Ground & water", ((self.tabs, 3), (self.cut_tabs, 2)), [
            (f"{kind.capitalize()} {label}", fields[key], terms, fields["mode"], hint)
            for kind, (_, fields, *_) in self.site_controls.groups.items()
            for label, key, terms, hint in (
                ("source", "mode", "terrain topography site basin waterline profile elevation", "Open an elevation or vertical section."),
                ("boundary weight", "weight", "cut line thickness outline waterline", f"Choose a {kind} source to style its boundary."),
                ("fill and hatch", "treatment", "poche material solid pattern", f"Choose a {kind} source to style its hatch."),
            )
        ])
        search.add("Drawing Sheet › Toolbar", (), [("Drawing scale", self.scale, "ratio print match view 1:50 1:100 auto fit")])

    def update_cut_fields(self):
        treatment = self.cut_treatment.currentData()
        self.fill_form.setRowVisible(self.hatch_spacing, treatment in ("diagonal", "crosshatch"))
        perspective = self.section_projection.currentData() == "perspective"
        from_camera = self.section_origin.currentData() == "camera"
        for field, visible in ((self.section_lens, perspective), (self.section_origin, perspective),
                               (self.section_camera_button, perspective and from_camera),
                               (self.section_origin_x, perspective and not from_camera),
                               (self.section_origin_y, perspective and not from_camera)):
            self.section_form.setRowVisible(field, visible)

    def status_bar(self, text):
        self.statusBar().showMessage(text)

    def feedback(self):
        source = self.project and self.project.manifest["source"]
        model_kind = ("Sample" if source.get("type") == "optics-sample"
                      else Path(source["name"]).suffix[1:].upper()) if source else "None"
        config = NATIVE_BUILD / "feedback-config.json"
        origin = json.loads(config.read_text(encoding="utf-8")).get("origin", "") if config.is_file() else ""
        diagnostics = {
            "version": f"V{VERSION}", "platform": {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, "Linux"),
            "runtime": "Other", "model": model_kind, "viewport": f"{self.width()} × {self.height()}",
            "view": ("Drawing Sheet" if self.view_mode == "draw" else "3D Model") if self.project else "Home",
            "errors": []
        }
        FeedbackDialog(self, os.environ.get("STUDIO_FEEDBACK_URL", origin), diagnostics).exec()

    def dispatch(self, task, callback):
        future = self.pool.submit(task)
        future.add_done_callback(lambda result: self.completed.emit(callback, result) if not self.closing else None)

    def task_finished(self, callback, future):
        if not self.closing:
            callback(future)

    def pick_file(self, command):
        filter = {"project": PROJECT_FILTER, "replace": "Rhino models (*.3dm)", "link": "Rhino models (*.3dm)"}.get(
            command, f"{MODEL_FILTER};;{PROJECT_FILTER}")
        path, _ = QFileDialog.getOpenFileName(self, "Open in Drawing Studio", self.preferences.value("lastFolder", ""), filter)
        if path:
            file = Path(path)
            self.preferences.setValue("lastFolder", str(file.parent))
            if command == "link":
                self.watch_file(file)
            else:
                self.open_path(file, replace=command == "replace")

    def open_path(self, path, replace=False, callback=None):
        if self.importing:
            return
        self.importing = True
        self.status_bar(f"Opening {path.name if path else 'The Optics Building'}…")
        previous = deepcopy(self.project) if replace else None

        def load():
            project, model = open_model(path, NATIVE_BUILD / "optics.dat", previous)
            return project, model, make_scene(model)

        def done(result):
            self.importing = False
            try:
                self.project, self.model, self.scene = result.result()
            except (OSError, ValueError, RuntimeError, TypeError, MemoryError, OverflowError) as error:
                issue = "The import ran out of memory." if isinstance(error, MemoryError) else str(error)
                self.status_bar(f"Could not open model. {issue}")
                if callback:
                    callback(False)
                return
            self.source_path = path
            self.current_sheet = self.current_frame = None
            self.sheet_view.set_sheet(None)
            self.active_cut = None
            self.cut_wires.clear()
            self.filename.setText(self.filename.fontMetrics().elidedText(self.project.name, Qt.TextElideMode.ElideRight, 210))
            self.filename.setToolTip(self.project.name)
            self.filename.show()
            self.modes.setCurrentIndex(1)
            for button in self.mode_buttons.values():
                button.setEnabled(True)
            for action in (self.save_action, self.details_action):
                action.setEnabled(True)
            self.replace_action.setEnabled(self.project.manifest["source"].get("name", "").lower().endswith(".3dm"))
            if not replace:
                if self.linked is not None and path != self.linked:
                    self.stop_link()
                self.viewport.camera = perspective_for(self.model, self.project)
                self.viewport.focus = (self.project.manifest.get("navigation") or {}).get("focus")
            self.viewport.change_model(self.model, self.project.working)
            self.refresh_volume_sources()
            self.refresh_layers()
            self.refresh_views()
            self.show_mode(self.view_mode if replace else self.project.manifest.get("mode", "nav"))
            self.status_bar(f"{len(self.model.layers)} layers · {self.model.triangle_count:,} triangles")
            if not replace and path is not None and path.suffix.lower() == ".3dm" and self.linked != path:
                self.watch_file(path)
            if callback:
                callback(True)

        self.dispatch(load, done)

    def refresh_views(self):
        self.saved.clear()
        self.saved.addItems([view["name"] for view in self.project.views])
        self.saved.setVisible(bool(self.project.views))
        self.saved_empty.setVisible(not self.project.views)

    def refresh_layers(self):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(6, 3, 6, 3)
        hidden = set(self.project.working.get("hiddenLayers", []))
        colors = self.project.working.get("layerColours", {})
        for layer in self.model.layers:
            row = QHBoxLayout()
            row.setSpacing(5)
            visible = QCheckBox()
            visible.setAccessibleName(f"Show {layer.label}")
            visible.setToolTip(f"Show {layer.label}")
            visible.setChecked(layer.key not in hidden)
            visible.toggled.connect(lambda value, key=layer.key: self.layer_changed(key, value))
            name = QLabel(layer.label)
            name.setWordWrap(True)
            name.setToolTip(layer.label)
            name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            choose = ColourSwatch(f"{layer.label} colour", compact=True)
            color = colors.get(layer.key, QColor(*layer.color).name())
            choose.set_colour(color)
            choose.clicked.connect(lambda _, key=layer.key, current=color: self.layer_color(key, current))
            row.addWidget(visible)
            row.addWidget(name, 1)
            row.addWidget(choose)
            layout.addLayout(row)
        layout.addStretch()
        self.layer_scroll.setWidget(content)

    def layer_changed(self, key, visible):
        hidden = set(self.project.working.get("hiddenLayers", []))
        hidden.discard(key) if visible else hidden.add(key)
        self.project.working["hiddenLayers"] = sorted(hidden)
        self.viewport.change_model(self.model, self.project.working)
        self.queue_sheet()

    def layer_color(self, key, current):
        color = QColorDialog.getColor(QColor(current), self, "Layer colour")
        if color.isValid():
            self.project.working.setdefault("layerColours", {})[key] = color.name()
            self.refresh_layers()
            self.viewport.change_model(self.model, self.project.working)
            self.queue_sheet()

    def edit_view(self, command):
        if not self.project:
            return
        index = self.saved.currentRow()
        if command == "open" and index >= 0:
            snapshot = deepcopy(self.project.views[index])
            snapshot.pop("name", None)
            self.project.manifest["drawings"]["working"] = snapshot
            self.active_cut = None
            self.viewport.change_model(self.model, snapshot)
            self.refresh_layers()
            self.show_mode("draw")
        elif command in ("new", "rename") and (command == "new" or index >= 0):
            original = self.project.views[index]["name"] if command == "rename" else ""
            name, entered = QInputDialog.getText(self, "Saved view", "View name", text=original)
            name = name.strip()[:80]
            if not entered or not name:
                return
            if any(view["name"].casefold() == name.casefold() and
                   (command == "new" or i != index) for i, view in enumerate(self.project.views)):
                self.status_bar("A saved view already uses that name.")
                return
            if command == "new":
                self.project.views.append({**deepcopy(self.project.working), "name": name})
                index = len(self.project.views) - 1
            else:
                self.project.views[index]["name"] = name
            self.refresh_views()
            self.saved.setCurrentRow(index)
        elif command == "update" and index >= 0:
            name = self.project.views[index]["name"]
            self.project.views[index] = {**deepcopy(self.project.working), "name": name}
        elif command == "delete" and index >= 0:
            if QMessageBox.question(self, "Delete saved view", "Delete this saved view?") == QMessageBox.StandardButton.Yes:
                self.project.views.pop(index)
                self.refresh_views()

    def show_mode(self, mode):
        if not self.project:
            return
        self.view_mode = "draw" if mode == "draw" else "nav"
        self.project.manifest["mode"] = self.view_mode
        self.sheet_orbit = False
        self.viewport.planes = []
        self.viewport.scene = self.scene
        self.viewport.change_model(self.model, self.project.working)
        self.sync_controls()
        self.queue_sheet()

    def sync_controls(self):
        if self.project is None:
            return
        self.syncing = True
        try:
            work, settings = self.project.working, self.project.settings
            drawing = self.view_mode == "draw"
            self.drawings.setCurrentIndex(1 if drawing and not self.sheet_orbit else 0)
            self.display_mode_actions(drawing)
            view = settings.get("view", "axo")
            self.compact_projection.clear()
            for key, button in self.projections.items():
                button.setChecked(view == key)
                enabled = (key != "aligned" or bool(settings["planes"])) and (key != "nav" or bool(work.get("base")))
                button.setEnabled(enabled)
                if drawing or key in ("axo", "plan", "elevation"):
                    self.compact_projection.addItem(VIEWS[key], key)
                    self.compact_projection.model().item(self.compact_projection.count() - 1).setEnabled(enabled)
            select(self.compact_projection, view)
            select(self.scale, str(settings.get("scale", "auto")))
            self.scale.setVisible(drawing)
            self.fit_toolbar()
            select(self.heading, settings.get("viewHeadings", {}).get(view, 0))
            select(self.render_mode, settings.get("mode", "linework"))
            self.glazing.setVisible(any(obj.glazing for obj in self.model.objects))
            self.glazing.setChecked(bool(settings.get("glazing")))
            self.paper_size.clear()
            for key, label in PAPER_LABELS.items():
                self.paper_size.addItem(label, key)
            for paper in self.project.manifest["drawings"].get("papers", []):
                self.paper_size.addItem(paper["name"], paper["id"])
            select(self.paper_size, settings.get("paper", "letter"))
            select(self.orientation, settings.get("orientation", "landscape"))
            values = list(work.get("titles", [])) + [""] * 3
            for i in range(3):
                self.titles[i].setText(values[i])
            self.titles[3].setText(settings.get("viewTitle", ""))
            self.titles[3].setPlaceholderText(title_for(self.model, work)[2])
            self.showNorthArrow.setChecked(settings.get("showNorthArrow", True))
            self.showScaleBar.setChecked(settings.get("showScaleBar", True))
            pen = settings.get("pens", {})
            widths = pen.get("widths", DEFAULT_WIDTHS)
            colors = pen.get("colors", ["#000000"] * len(widths))
            self.pen_count.setValue(len(widths))
            select(self.pen_mode, pen.get("mode", "distance"))
            self.outlines.setChecked(pen.get("componentOutlines", False))
            self.silhouette.setChecked(pen.get("silhouette", False))
            for i, (label, row) in enumerate(self.pen_rows):
                label.setVisible(i < len(widths))
                row.setVisible(i < len(widths))
                if i < len(widths):
                    self.pen_widths[i].setValue(widths[i])
                    self.pen_colors[i].set_colour(colors[i])
                    self.pen_samples[i].set_pen(widths[i], colors[i])
            self.paper_ink.set_colour(pen.get("paper", "#ffffff"))
            self.cut_ink.set_colour(settings.get("cutColor", "#000000"))
            plane = cut_plane(settings)
            volume = self.selected_volume()
            self.sync_cut_objects(plane, volume)
            if plane:
                select(self.axis, plane["axis"])
                self.angle.setValue(plane["angle"])
                self.tilt.setValue(plane_tilt(plane))
                self.offset.setValue(plane["offset"])
                extent = min(1_000_000, math.ceil(max(abs(plane["offset"]), np.max(np.abs(self.model.low)),
                                                      np.max(np.abs(self.model.high)), 1) + 2))
                self.cut_slider.setRange(-extent * 1000, extent * 1000)
                self.cut_slider.setValue(round(plane["offset"] * 1000))
                self.flip.setChecked(bool(plane.get("flip")))
            self.angle.setEnabled(bool(plane) and abs(plane_tilt(plane)) != 90)
            select(self.cut_treatment, settings.get("cutTreatment", "solid"))
            self.hatch_spacing.setValue(settings.get("hatchSpacing", 2))
            self.storey.setValue(settings.get("storey", self.model.storey))
            select(self.section_projection, settings.get("sectionProjection", "orthographic"))
            self.section_lens.setValue(settings.get("sectionLens", 35))
            select(self.section_origin, settings.get("sectionOrigin", "sheet"))
            point = settings.get("sectionPoint", [.5, .5])
            self.section_origin_x.setValue(point[0] * 100)
            self.section_origin_y.setValue(point[1] * 100)
            select(self.volume_mode, settings.get("volumeMode", "inside" if volume else "outside"))
            if volume:
                x, z, y = volume["center"]
                width, height, depth = volume["size"]
                for field, value in zip(self.volume_values, (-x, y, z, width, depth, height)):
                    field.setValue(value)
        finally:
            self.syncing = False
        self.update_cut_fields()
        self.sync_guide()
        self.sync_site_controls()

    def inspector_changed(self):
        if self.tabs.tabText(self.tabs.currentIndex()) != "Cuts" or self.cut_tabs.currentIndex() != 2:
            self.cancel_site_trace()
        self.sync_guide()

    def site_view_ready(self):
        return (self.project is not None and self.view_mode == "draw" and not self.sheet_orbit and
                self.current_frame is not None and self.current_frame.get("siteView", False))

    def sync_site_controls(self):
        ready = self.site_view_ready()
        settings = self.project.settings.get("siteSection") if self.project else None
        self.site_controls.sync(self.model, self.current_frame, settings, ready, self.site_trace_kind,
                                self.sheet_view.can_finish_trace(), len(self.sheet_view.trace_points or []),
                                ready and not self.rendering and not self.render_timer.isActive())

    def set_site_value(self, kind, key, value):
        if not self.site_view_ready():
            return
        settings = read_site_section(self.project.settings.get("siteSection"))
        settings[kind][key] = value
        self.project.settings["siteSection"] = settings
        self.queue_sheet()

    def start_site_trace(self, kind):
        if self.site_view_ready() and not self.rendering and not self.render_timer.isActive():
            self.site_trace_kind = kind
            self.sheet_view.begin_trace()

    def cancel_site_trace(self):
        self.site_trace_kind = None
        self.sheet_view.stop_trace()

    def finish_site_trace(self, points):
        if self.site_trace_kind and self.site_view_ready():
            frame = self.current_frame
            origin_x, origin_y, scale = frame["mapping"]
            self.set_site_value(self.site_trace_kind, "trace", {
                "az": frame["camera"]["az"], "station": frame["siteStation"],
                "points": [[(x - origin_x) / scale, (origin_y - y) / scale] for x, y in points],
            })

    def site_trace_action(self, action):
        if action == "finish":
            self.sheet_view.finish_trace()
        elif action == "undo":
            self.sheet_view.undo_trace_point()
        else:
            self.cancel_site_trace()

    def display_mode_actions(self, drawing):
        self.workspace_title.setText("Sheet orbit" if self.sheet_orbit else "Drawing sheet" if drawing else "Model space")
        self.capture.setVisible(not drawing or self.sheet_orbit)
        self.capture.setText("Apply view to sheet" if self.sheet_orbit else "Capture to sheet")
        self.orbit.setVisible(drawing)
        self.orbit.setText("Back to sheet" if self.sheet_orbit else "Orbit view")
        self.export.setVisible(drawing and not self.sheet_orbit)
        ready = (drawing and not self.sheet_orbit and self.current_sheet is not None and
                 not self.rendering and not self.exporting and not self.render_timer.isActive())
        self.export.setEnabled(ready)
        self.print_action.setEnabled(ready)
        self.pick_center.setVisible(not drawing or self.sheet_orbit)
        for mode, button in self.mode_buttons.items():
            button.setChecked(mode == self.view_mode)

    def eventFilter(self, watched, event):
        if watched is self.toolbar and event.type() == QEvent.Type.Resize and self.project:
            self.fit_toolbar()
        return super().eventFilter(watched, event)

    def fit_toolbar(self):
        space = self.toolbar.width()
        title_width = self.workspace_title.sizeHint().width()
        actions_width = self.workspace_actions.sizeHint().width()
        stacked = space < title_width + self.workspace_tools.spacing() + actions_width
        self.workspace_tools.setDirection(QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight)
        allowed = [self.compact_projection.itemData(i) for i in range(self.compact_projection.count())]
        buttons = [self.projections[key] for key in allowed]
        full = buttons + [control for control in (self.fit, self.pick_center, self.scale) if not control.isHidden()]
        width = sum(control.sizeHint().width() for control in full)
        width += self.toolbar.layout().spacing() * len(full)
        compact = space < width
        for key, button in self.projections.items():
            button.setVisible(key in allowed and not compact)
        self.compact_projection.setVisible(compact)

    def setting(self, key, value, annotations=False):
        if self.syncing or not self.project:
            return
        self.project.settings[key] = value
        if annotations:
            self.refresh_annotations()
        else:
            self.queue_sheet()

    def pen_setting(self, key, value):
        if not self.syncing and self.project:
            self.project.settings.setdefault("pens", {})[key] = value
            self.queue_sheet()

    def change_pen_count(self, count):
        if self.syncing or not self.project:
            return
        pens = self.project.settings.setdefault("pens", {})
        pens["widths"] = (pens.get("widths", DEFAULT_WIDTHS) + [.08, .05, .035, .025, .018])[:count]
        pens["colors"] = (pens.get("colors", []) + ["#000000"] * 5)[:count]
        pens.pop("depthBreaks", None)
        self.sync_controls()
        self.queue_sheet()

    def change_pen(self, index, key, value):
        if not self.syncing and self.project:
            pens = self.project.settings.setdefault("pens", {})
            array = pens.setdefault(key, list(DEFAULT_WIDTHS) if key == "widths" else ["#000000"] * 3)
            if index < len(array):
                array[index] = value
                if key == "colors":
                    self.pen_colors[index].set_colour(value)
                widths = pens.get("widths", DEFAULT_WIDTHS)
                colors = pens.get("colors", ["#000000"] * len(widths))
                self.pen_samples[index].set_pen(widths[index], colors[index])
                self.queue_sheet()

    def set_pen_color(self, index):
        colors = self.project.settings.get("pens", {}).get("colors", ["#000000"] * 3)
        color = QColorDialog.getColor(QColor(colors[index]), self, "Pen colour")
        if color.isValid():
            self.change_pen(index, "colors", color.name())
            self.sync_controls()

    def set_color(self, key, pen=False):
        settings = self.project.settings.get("pens", {}) if pen else self.project.settings
        color = QColorDialog.getColor(QColor(settings.get(key, "#ffffff" if pen else "#000000")), self)
        if color.isValid():
            self.pen_setting(key, color.name()) if pen else self.setting(key, color.name())
            self.sync_controls()

    def custom_paper(self):
        if not self.project:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Custom paper size")
        form = QFormLayout(dialog)
        name = QLineEdit()
        name.setMaxLength(60)
        form.addRow("Name", name)
        units = combo({"mm": "Millimetres", "in": "Inches"})
        form.addRow("Units", units)
        width, height = numeric(101.6, 1219.2, 1, 2), numeric(101.6, 1219.2, 1, 2)
        width.setValue(420)
        height.setValue(297)
        form.addRow("Width", width)
        form.addRow("Height", height)

        def convert():
            inches = units.currentData() == "in"
            factor = 1 / 25.4 if inches else 25.4
            for field in (width, height):
                value = field.value() * factor
                field.setRange(4, 48) if inches else field.setRange(101.6, 1219.2)
                field.setValue(value)

        units.currentIndexChanged.connect(convert)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        name.textChanged.connect(lambda text: buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(text.strip())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            factor = 1 / 25.4 if units.currentData() == "mm" else 1
            id = "custom-" + uuid4().hex
            self.project.manifest["drawings"].setdefault("papers", []).append({
                "id": id, "name": name.text().strip(), "unit": units.currentData(),
                "width": width.value() * factor, "height": height.value() * factor
            })
            self.project.settings["paper"] = id
            self.project.settings["orientation"] = "landscape" if width.value() >= height.value() else "portrait"
            self.sync_controls()
            self.queue_sheet()

    def change_title(self, index, value):
        if self.syncing or not self.project:
            return
        if index == 3:
            self.project.settings["viewTitle"] = value
        else:
            titles = self.project.working.setdefault("titles", [])
            titles.extend([""] * (3 - len(titles)))
            titles[index] = value
        self.refresh_annotations()

    def refresh_annotations(self):
        sheet = self.current_sheet
        if sheet and self.project and self.model:
            sheet.layers.pop("Title and scale", None)
            sheet.title, identification, _ = title_for(self.model, self.project.working)
            annotate(sheet, self.project.settings, sheet.title, identification, camera_for(self.project.working))
            self.sheet_view.update()

    def projection(self, key):
        if not self.project:
            return
        if self.view_mode == "nav":
            self.viewport.camera.update({"el": {"plan": math.pi / 2, "elevation": 0}.get(key, .57)})
            self.viewport.update()
            self.store_camera()
        else:
            if key == "aligned" and not self.project.settings["planes"]:
                return
            self.project.settings["view"] = key
            self.sync_controls()
            self.queue_sheet()

    def change_heading(self):
        if self.syncing or not self.project:
            return
        heading = self.heading.currentData()
        if self.view_mode == "nav":
            self.viewport.camera["az"] = math.radians(90 + heading)
            self.viewport.update()
            self.store_camera()
        else:
            self.project.settings.setdefault("viewHeadings", {})[self.project.settings.get("view", "axo")] = heading
            self.queue_sheet()

    def change_quality(self):
        self.preferences.setValue("geometryQuality", self.quality.currentData())
        self.queue_sheet()

    def store_camera(self):
        if self.project and not self.sheet_orbit:
            navigation = self.project.manifest.get("navigation") or {}
            self.project.manifest["navigation"] = {**navigation, "camera": self.viewport.camera_state(),
                                                    "focus": self.viewport.focus, "focusPicked": bool(self.viewport.focus)}

    def place_orbit_focus(self):
        self.viewport.placing_focus = True
        self.viewport.setCursor(Qt.CursorShape.CrossCursor)
        self.viewport.setFocus()

    def capture_view(self):
        if not self.model:
            return
        base = self.viewport.camera_state()
        if self.viewport.focus:
            base["target"] = list(self.viewport.focus)
            base["orbitCenter"] = list(self.viewport.focus)
        base["captureFraming"] = True
        self.project.working["base"] = base
        self.project.settings.update(view="nav", scale="auto", placement={"x": 0, "y": 0})
        if self.sheet_orbit:
            self.viewport.camera = self.previous_camera
            self.viewport.focus = self.previous_focus
        else:
            self.store_camera()
        self.show_mode("draw")

    def toggle_sheet_orbit(self):
        if self.view_mode != "draw" or not self.project:
            return
        self.cancel_site_trace()
        self.sheet_orbit = not self.sheet_orbit
        if self.sheet_orbit:
            self.previous_camera = self.viewport.camera.copy()
            self.previous_focus = self.viewport.focus
            base = self.project.working.get("base") or {}
            self.viewport.camera = {**self.viewport.camera, **base, **camera_for(self.project.working)}
            self.viewport.focus = base.get("orbitCenter")
            settings = self.project.settings
            self.viewport.planes = [plane_equation(plane, settings.get("storey", self.model.storey))
                                    for plane in settings["planes"]]
            clipped = self.current_frame["model"] if self.current_frame else self.model
            self.viewport.scene = self.scene if clipped is self.model else getattr(clipped, "clipped_scene", None)
            self.viewport.change_model(clipped, self.project.working)
        else:
            self.viewport.camera = self.previous_camera
            self.viewport.focus = self.previous_focus
            self.viewport.planes = []
            self.viewport.scene = self.scene
            self.viewport.change_model(self.model, self.project.working)
        self.viewport.update()
        self.sync_controls()

    def fit_view(self):
        if self.view_mode == "nav" or self.sheet_orbit:
            self.viewport.fit()
        elif self.project:
            self.project.settings.update(scale="auto", placement={"x": 0, "y": 0, "fit": True})
            self.sync_controls()
            self.queue_sheet()

    def move_sheet(self, dx, dy):
        if self.project:
            placement = self.project.settings.setdefault("placement", {})
            placement.update(x=placement.get("x", 0) + dx, y=placement.get("y", 0) + dy)
            self.sheet_view.preview_pan(dx, dy)
            self.queue_sheet()

    def sync_cut_objects(self, plane, volume):
        settings = self.project.settings
        self.cut_objects.clear()
        choices = []
        for index, item in enumerate(settings["planes"], 1):
            choices.append((f"Plane {index} · {item['axis'].title()}", f"plane:{item['id']}"))
        names = {"box": "Prism", "spheroid": "Spheroid", "model": "Model object"}
        for index, item in enumerate(settings.get("volumes", []), 1):
            choices.append((f"{names.get(item['kind'], 'Volume')} {index}", f"volume:{item['id']}"))
        for label, key in choices:
            self.cut_objects.addItem(label, key)
        if self.cut_objects.findData(self.active_cut) < 0:
            if plane and (settings.get("view") == "aligned" or not volume):
                self.active_cut = f"plane:{plane['id']}"
            else:
                self.active_cut = f"volume:{volume['id']}" if volume else None
        select(self.cut_objects, self.active_cut)
        self.cut_objects.setEnabled(bool(choices))
        self.remove_cut.setEnabled(bool(choices))
        plane_active = bool(self.active_cut and self.active_cut.startswith("plane:"))
        self.plane_group.setVisible(plane_active)
        self.section_form.parentWidget().setVisible(plane_active)
        self.volume_group.setVisible(bool(self.active_cut) and not plane_active)

    def add_cut_object(self):
        if self.volume_kind.currentData() == "plane":
            self.add_plane()
        else:
            self.add_volume()

    def remove_cut_object(self):
        if self.active_cut and self.active_cut.startswith("plane:"):
            self.remove_plane()
        elif self.active_cut:
            self.remove_volume()

    def add_plane(self):
        planes = self.project.settings["planes"]
        number = max([p["id"] for p in planes] + [0]) + 1
        planes.append(dict(id=number, axis="vertical", angle=0, offset=0, floor=None, flip=False))
        self.project.settings["selected"] = number
        self.active_cut = f"plane:{number}"
        self.sync_controls()
        self.queue_sheet()

    def remove_plane(self):
        settings = self.project.settings
        plane = cut_plane(settings)
        if plane:
            settings["planes"].remove(plane)
            if not settings["planes"] and settings.get("view") == "aligned":
                settings["view"] = "axo"
            self.sync_controls()
            self.queue_sheet()

    def select_cut_object(self):
        key = self.cut_objects.currentData()
        if self.syncing or not self.project or key is None:
            return
        kind, number = key.split(":")
        settings = self.project.settings
        redraw = kind == "plane" and settings.get("view") == "aligned" and cut_plane(settings)["id"] != int(number)
        settings["selected" if kind == "plane" else "selectedVolume"] = int(number)
        self.active_cut = key
        self.sync_controls()
        if redraw:
            self.queue_sheet()

    def plane_setting(self, key, value):
        if not self.syncing and self.project and (plane := cut_plane(self.project.settings)):
            plane[key] = value
            if key == "axis":
                plane.pop("tilt", None)
            if key in ("axis", "offset", "tilt"):
                self.sync_controls()
            else:
                self.sync_guide()
            self.queue_sheet()

    def change_section_origin(self, axis, value):
        if not self.syncing and self.project:
            self.project.settings.setdefault("sectionPoint", [.5, .5])[axis] = value / 100
            self.queue_sheet()

    def capture_section_camera(self):
        if self.project:
            self.project.settings.update(sectionCamera=self.viewport.camera_state(), sectionOrigin="camera")
            self.sync_controls()
            self.queue_sheet()

    def set_plane_offset(self, value):
        self.plane_setting("offset", value)

    def refresh_volume_sources(self):
        self.volume_source.clear()
        self.volume_sources_model = None
        self.populate_volume_sources()

    def populate_volume_sources(self):
        if self.model is None or self.volume_kind.currentData() != "model" or self.volume_sources_model is self.model:
            return
        for obj in self.model.objects:
            if len(obj.triangles):
                self.volume_source.addItem(f"{obj.name} · {obj.layer.label}", obj.id)
        self.volume_sources_model = self.model

    def selected_volume(self):
        if not self.project:
            return None
        volumes = self.project.settings.get("volumes", [])
        return next((v for v in volumes if v["id"] == self.project.settings.get("selectedVolume")),
                    volumes[0] if volumes else None)

    def add_volume(self):
        settings = self.project.settings
        volumes = settings.setdefault("volumes", [])
        kind = self.volume_kind.currentData()
        number = max([v["id"] for v in volumes] + [0]) + 1
        center = (self.model.low + self.model.high) / 2
        dimensions = np.maximum((self.model.high - self.model.low) * .6, .001)
        item = {"id": number, "kind": kind, "size": dimensions.tolist(), "center": center.tolist()}
        if kind == "model":
            chosen = next((obj for obj in self.model.objects if obj.id == self.volume_source.currentData()), None)
            if not chosen:
                return
            low = chosen.triangles.min(axis=(0, 1))
            high = chosen.triangles.max(axis=(0, 1))
            if np.min(high - low) <= .001:
                self.status_bar("Choose a closed three-dimensional clipping object.")
                return
            item.update(objectId=chosen.id, center=((low + high) / 2).tolist(), size=(high - low).tolist())
        settings.setdefault("volumeMode", "inside" if volumes else "outside")
        volumes.append(item)
        settings["selectedVolume"] = number
        self.active_cut = f"volume:{number}"
        self.sync_controls()
        self.queue_sheet()

    def remove_volume(self):
        if item := self.selected_volume():
            self.project.settings["volumes"].remove(item)
            self.project.settings["selectedVolume"] = None
            self.sync_controls()
            self.queue_sheet()

    def volume_value(self, index, value):
        if self.syncing or not (item := self.selected_volume()):
            return
        if index < 3:
            item["center"][(0, 2, 1)[index]] = -value if index == 0 else value
        else:
            item["size"][(0, 2, 1)[index - 3]] = value
        self.sync_guide()
        self.queue_sheet()

    def sync_guide(self, preview=None, pivot=None):
        if not hasattr(self, "cut_tabs"):
            return
        self.sheet_view.guide = None
        self.sheet_view.plane_rotation = None
        self.sheet_view.cut_outline = self.viewport.cut_outline = None
        if self.active_cut and self.project and self.tabs.currentWidget() is self.cut_tabs:
            is_plane = self.active_cut.startswith("plane:")
            if is_plane:
                plane = preview if preview is not None else cut_plane(self.project.settings)
                equation = plane_equation(plane, self.project.settings.get("storey", self.model.storey))
                normal = np.asarray(equation[:3])
                center, paths = plane_wire(normal, equation[3], self.model, pivot)
                axes = [(normal, "#593572")]
            else:
                volume = self.selected_volume()
                center = np.asarray(volume["center"])
                wire = self.source_cut_wire(volume["objectId"]) if volume["kind"] == "model" else None
                paths = volume_wire(volume, wire)
                axes = list(zip(np.eye(3), ("#aa3431", "#27864e", "#285a96")))
            self.viewport.cut_outline = paths, is_plane
            if self.current_frame:
                project = sheet_projector(self.current_frame, self.model)
                self.sheet_view.cut_outline = [project(path) for path in paths], is_plane
                origin = project(center)
                directions = [((self.active_cut, i), (project(center + .01 * direction) - origin) * 100, color)
                              for i, (direction, color) in enumerate(axes)]
                self.sheet_view.guide = origin, directions
                if is_plane and self.project.settings.get("view") in ("plan", "elevation") and np.linalg.norm(directions[0][1]) > .01:
                    self.sheet_view.plane_rotation = self.active_cut, "rotate"
        self.sheet_view.update()
        self.viewport.update()

    def source_cut_wire(self, object_id):
        if object_id not in self.cut_wires:
            wire = None
            for index, item in enumerate(self.model.objects):
                if item.id == object_id and len(item.triangles):
                    low, high = item.triangles.min(axis=(0, 1)), item.triangles.max(axis=(0, 1))
                    if np.min(high - low) > 0:
                        wire = (self.scene.object_wire(index).reshape(-1, 2, 3) - (low + high) / 2) / (high - low)
                    break
            self.cut_wires[object_id] = wire
        return self.cut_wires[object_id]

    def plane_handle(self, plane, command, amount):
        if command[1] != "rotate":
            offset = plane["offset"] + (-amount if plane.get("flip") else amount)
            return dict(plane, offset=0 if abs(offset) < .05 else offset), None
        storey = self.project.settings.get("storey", self.model.storey)
        equation = plane_equation(plane, storey)
        normal = np.asarray(equation[:3])
        midpoint = (self.model.low + self.model.high) / 2
        pivot = midpoint + normal * (equation[3] - normal @ midpoint)
        return rotate_plane(plane, self.current_frame["camera"], amount, pivot, storey), pivot

    def preview_plane_handle(self, command, amount):
        if command[0] == self.active_cut and (plane := cut_plane(self.project.settings)):
            self.sync_guide(*self.plane_handle(plane, command, amount))

    def move_handle(self, command, amount):
        if command[0] != self.active_cut:
            return
        if self.active_cut.startswith("volume:") and (volume := self.selected_volume()):
            volume["center"][command[1]] += amount
        elif (plane := cut_plane(self.project.settings)):
            plane.update(self.plane_handle(plane, command, amount)[0])
        self.sync_controls()
        self.queue_sheet()

    def queue_sheet(self):
        self.cancel_site_trace()
        self.revision += 1
        if self.view_mode == "draw":
            self.export.setEnabled(False)
            self.print_action.setEnabled(False)
            self.render_timer.start()
        self.sync_site_controls()

    def render(self):
        if not self.model or self.view_mode != "draw" or self.rendering:
            return
        if self.exporting:
            self.deferred_render = True
            return
        self.rendering = True
        model, engine = self.model, self.scene
        manifest, work = self.project.manifest, deepcopy(self.project.working)
        work["geometryQuality"] = self.quality.currentData()
        revision = self.revision
        progress = self.progress.begin("Generating drawing…", model, work["geometryQuality"], work)

        def draw():
            frame = request(model, engine, manifest, work)
            if revision != self.revision:
                return None, None
            sheet = sheet_for(model, work, frame)
            context = {key: frame[key] for key in ("model", "camera", "mapping", "perspectiveMapping", "paper",
                                                    "warnings", "siteView", "siteStation")}
            context["siteMarks"] = {kind for kind, _, _, _ in frame["site"]}
            return context, sheet

        def done(result):
            self.rendering = False
            if progress:
                self.progress.finish(remember=result.exception() is None)
            if revision != self.revision:
                if self.view_mode == "draw":
                    self.render_timer.start()
                return
            try:
                frame, self.current_sheet = result.result()
                self.current_frame = frame
            except (ValueError, TypeError, RuntimeError, MemoryError, OverflowError) as error:
                issue = "The drawing ran out of memory." if isinstance(error, MemoryError) else str(error)
                self.status_bar(f"Could not draw the sheet. {issue}")
                self.sync_site_controls()
                return
            self.sheet_view.set_sheet(self.current_sheet)
            self.refresh_annotations()
            self.display_mode_actions(True)
            self.sync_guide()
            self.sync_site_controls()
            warning = f" · {frame['warnings'][0]}" if frame["warnings"] else ""
            self.status_bar(f"{title_for(model, self.project.working)[2]} · 1:{self.current_sheet.denominator}{warning}")

        self.dispatch(draw, done)

    def file_details(self):
        if self.model:
            QMessageBox.information(self, "File details",
                                    f"{self.project.name}\n\n{len(self.model.layers)} layers · "
                                    f"{self.model.triangle_count:,} triangles\n"
                                    f"{self.model.high[1] - self.model.low[1]:.2f} m tall"
                                    + ("\n\n" + "\n".join(self.model.warnings) if self.model.warnings else ""))

    def save_project(self):
        if not self.project:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save project", self.project.name + ".fixboi", PROJECT_FILTER)
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != ".fixboi":
            target = target.with_suffix(".fixboi")
        self.store_camera()
        try:
            self.project.save(target)
            self.status_bar(f"Saved {target.name}")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not save project", str(error))

    def export_dialog(self, initial=None):
        if not self.current_sheet or not self.project or self.rendering or self.exporting:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Export drawing")
        dialog.setStyleSheet(WORKSPACE_STYLE)
        dialog.setMinimumWidth(360)
        fields = QFormLayout(dialog)
        sheet = self.current_sheet
        context = text_label(f"{sheet.width:g} × {sheet.height:g} mm · 1:{sheet.denominator}")
        context.setProperty("panelHint", True)
        fields.addRow(context)
        formats = QTabBar()
        formats.setAccessibleName("Output format")
        formats.setExpanding(True)
        for kind, label in (("svg", "SVG"), ("pdf", "PDF"), ("psd", "PSD"), ("print", "Print")):
            formats.setTabData(formats.addTab(label), kind)
        fields.addRow(formats)
        options = property_group(fields, "Output options")
        paper = QCheckBox("Include paper background")
        paper.setChecked(True)
        options.addRow(paper)
        annotations = QCheckBox("Include titles and scale")
        annotations.setChecked(True)
        options.addRow(annotations)
        floors = QCheckBox("One sheet per floor")
        storey_height = self.project.settings.get("storey", self.model.storey)
        floors.setToolTip(f"Make a plan per {storey_height:g} m storey at a common scale.")
        options.addRow(floors)
        resolution = combo({})
        options.addRow("Resolution", resolution)
        psd_notice = text_label("Use a smaller sheet for PSD, or choose PDF or SVG for this paper size.")
        psd_notice.setWordWrap(True)
        psd_notice.setProperty("panelHint", True)
        options.addRow(psd_notice)
        tile_enabled = QCheckBox("Tile across smaller sheets")
        options.addRow(tile_enabled)
        tile_panel = QWidget()
        tile_fields = QFormLayout(tile_panel)
        tile_fields.setContentsMargins(0, 0, 0, 0)
        tile_fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        sizes, size_labels = dict(PAPER), dict(PAPER_LABELS)
        for preset in self.project.manifest["drawings"].get("papers", []):
            sizes[preset["id"]] = sorted([preset["width"] * 25.4, preset["height"] * 25.4])
            size_labels[preset["id"]] = preset["name"]
        tile_paper = combo(size_labels)
        tile_layout = combo({"auto": "Fewest sheets", "portrait": "Portrait grid", "landscape": "Landscape grid"})
        tile_margin, tile_overlap = numeric(0, 25, .5, 1), numeric(0, 50, .5, 1)
        tile_marks = combo({"edge": "Edge ticks", "full": "Light lines across the page", "none": "None"})
        for label, control in (("Tile paper", tile_paper), ("Layout", tile_layout), ("Printer margin (mm)", tile_margin),
                               ("Overlap (mm)", tile_overlap), ("Trim marks", tile_marks)):
            tile_fields.addRow(label, control)
        tile_preview = TilePreview(sheet)
        tile_summary = text_label("")
        tile_summary.setWordWrap(True)
        tile_summary.setProperty("panelHint", True)
        preview = QHBoxLayout()
        preview.addWidget(tile_preview)
        preview.addWidget(tile_summary, 1)
        tile_fields.addRow(preview)
        options.addRow(tile_panel)

        saved = (self.project.working.get("export") or {}).get("tile") or {}
        tile_enabled.setChecked(saved.get("enabled") is True)
        select(tile_paper, saved.get("paper") if saved.get("paper") in sizes else "tabloid")
        select(tile_layout, saved.get("layout", "auto"))
        select(tile_marks, saved.get("marks", "edge"))
        for control, key, default in ((tile_margin, "margin", 6.4), (tile_overlap, "overlap", 12.7)):
            value = saved.get(key)
            control.setValue(value if isinstance(value, (int, float)) and math.isfinite(value) and
                             control.minimum() <= value <= control.maximum() else default)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        save = action_style(buttons.button(QDialogButtonBox.StandardButton.Ok))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        fields.addRow(buttons)

        plan = None
        def show_output():
            nonlocal plan
            kind = formats.tabData(formats.currentIndex())
            page_output = kind in ("pdf", "print")
            tiled = tile_enabled.isChecked()
            plan, problem = None, ""
            options.setRowVisible(tile_panel, tiled)
            if tiled:
                try:
                    plan = plan_tiles(sheet.width, sheet.height, *sizes[tile_paper.currentData()],
                                      tile_layout.currentData(), tile_margin.value(), tile_overlap.value())
                    floor_count = min(60, max(1, math.ceil((self.model.high[1] - self.model.low[1]) / storey_height)))
                    total = len(plan.tiles) * (floor_count if page_output and floors.isChecked() else 1)
                    direction = "landscape" if plan.width > plan.height else "portrait"
                    rotation = " · some tiles rotated" if plan.mixed else ""
                    tile_summary.setText(f"{total} {'page' if total == 1 else 'pages'} · {direction} output{rotation}. Print at 100%.")
                except ValueError as error:
                    problem = str(error)
                    tile_summary.setText(problem)
                tile_preview.set_plan(plan)

            previous_ppi = resolution.currentData() or 300
            resolution.clear()
            size = plan or sheet
            supported = []
            for ppi in (72, 150, 300, 600):
                width, height = exports.psd_size(size, ppi)
                if width * height <= exports.PSD_MAX_PIXELS:
                    supported.append(ppi)
                    resolution.addItem(f"{ppi} ppi · {width:,} × {height:,} px", ppi)
            if supported:
                select(resolution, max((ppi for ppi in supported if ppi <= previous_ppi), default=supported[0]))
            for field in (paper, annotations):
                options.setRowVisible(field, kind != "print")
            options.setRowVisible(floors, page_output)
            options.setRowVisible(resolution, kind == "psd" and bool(supported))
            options.setRowVisible(psd_notice, kind == "psd" and not supported)
            save.setEnabled(not problem and (kind != "psd" or bool(supported)))
            tiled_labels = {"print": "Print tiles…", "pdf": "Save tiled PDF…", "svg": "Save SVG tiles (.zip)…",
                            "psd": "Save PSD tiles (.zip)…"}
            save.setText(tiled_labels[kind] if tiled else "Choose printer…" if kind == "print" else f"Save {kind.upper()}…")

        formats.currentChanged.connect(show_output)
        for control in (tile_paper, tile_layout, tile_marks):
            control.currentIndexChanged.connect(show_output)
        for control in (tile_margin, tile_overlap):
            control.valueChanged.connect(show_output)
        for control in (tile_enabled, floors):
            control.toggled.connect(show_output)
        if initial:
            for index in range(formats.count()):
                if formats.tabData(index) == initial:
                    formats.setCurrentIndex(index)
                    break
        show_output()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        kind, model = formats.tabData(formats.currentIndex()), self.model
        tile_preferences = {"enabled": tile_enabled.isChecked(), "paper": tile_paper.currentData(),
                            "layout": tile_layout.currentData(), "margin": tile_margin.value(),
                            "overlap": tile_overlap.value(), "marks": tile_marks.currentData()}
        self.project.working.setdefault("export", {})["tile"] = tile_preferences
        path = None
        if kind != "print":
            ext = "zip" if plan and kind in ("svg", "psd") else kind
            labels = f"-{kind}-tiles" if ext == "zip" else "-tiled" if plan else ""
            name = f"{self.project.name}-{self.project.settings.get('view', 'axo')}-1-{sheet.denominator}{labels}.{ext}"
            path, _ = QFileDialog.getSaveFileName(self, "Export drawing", name, f"{ext.upper()} (*.{ext})")
            if not path:
                return
            if not path.lower().endswith("." + ext):
                path += "." + ext

        device = None
        if kind == "print":
            size = plan or sheet
            device = exports.choose_printer(self, size.width, size.height, tiled=plan is not None)
            if device is None:
                return
        options = {"paper": paper.isChecked(), "annotations": annotations.isChecked()}
        ppi = resolution.currentData()
        floor_set = kind in ("pdf", "print") and floors.isChecked()
        if not floor_set:
            sheet = sheet.snapshot()
        engine, manifest, work = self.scene, self.project.manifest, deepcopy(self.project.working)
        work["geometryQuality"] = self.quality.currentData()
        progress = False
        if floor_set:
            work["settings"]["view"] = "plan"
            progress = self.progress.begin("Preparing floor set…", model, work["geometryQuality"], work, floors=True)
        else:
            self.status_bar("Exporting drawing…" if path else "Sending to printer…")
        report = self.progress.floor_rendered.emit if progress else None

        def output():
            if floor_set:
                frames = floor_requests(model, engine, manifest, work, report)
                sheets = (sheet_for(model, work, frame, "Ground floor" if i == 0 else f"Level {i + 1}")
                          for i, frame in enumerate(frames))
            else:
                sheets = (sheet,)
            pages = exports.tiled_sheets(sheets, plan, tile_preferences["marks"]) if plan else sheets
            if kind == "print":
                exports.draw_pages(device, pages)
            elif kind == "pdf":
                exports.pdf(path, pages, **options)
            elif plan:
                exports.tile_archive(path, pages, kind, len(plan.tiles), ppi, **options)
            elif kind == "svg":
                exports.svg(path, sheet, **options)
            else:
                exports.psd(path, sheet, ppi, **options)

        def finish(result):
            self.exporting = False
            if progress:
                self.progress.finish(remember=result.exception() is None)
            self.display_mode_actions(self.view_mode == "draw")
            if self.deferred_render:
                self.deferred_render = False
                self.render_timer.start()
            try:
                result.result()
                self.status_bar(f"Exported {Path(path).name}" if path else "Sent to print")
            except (OSError, ValueError, RuntimeError, MemoryError, OverflowError) as error:
                issue = "The export ran out of memory." if isinstance(error, MemoryError) else str(error)
                QMessageBox.warning(self, "Output failed", issue)
            if self.close_after_export:
                self.close()

        self.exporting = True
        self.display_mode_actions(self.view_mode == "draw")
        self.dispatch(output, finish)

    def watch_file(self, path):
        self.stop_link()
        self.linked = path
        self.auto_link.setEnabled(True)
        self.stop_link_action.setEnabled(True)
        self.link_timer.start()
        if self.source_path == path:
            self.link_revision = self.stat_revision(path)
        elif not self.project:
            self.open_path(path, callback=lambda ok: self.finish_link(path, self.stat_revision(path), ok))
        else:
            self.link_note(f"Rhino file linked. Update model to use {path.name}.")
        self.inspect_link()

    @staticmethod
    def stat_revision(path):
        try:
            info = path.stat()
            return info.st_mtime_ns, info.st_size, info.st_ino
        except OSError:
            return None

    def stop_link(self):
        self.link_timer.stop()
        self.linked = None
        self.link_revision = self.link_observed = self.link_failed = None
        self.auto_link.setChecked(False)
        self.auto_link.setEnabled(False)
        self.stop_link_action.setEnabled(False)
        self.banner.hide()

    def link_note(self, text, allow=True):
        self.link_message.setText(text)
        self.apply_link.setVisible(allow)
        self.banner.setVisible(bool(text))

    def inspect_link(self):
        if not self.linked or self.importing:
            return
        observed = self.stat_revision(self.linked)
        if observed is None:
            self.link_note(f"Waiting for access to {self.linked.name}.", False)
        elif observed == self.link_revision:
            self.banner.hide()
        elif observed != self.link_observed:
            self.link_observed = observed
        elif observed != self.link_failed:
            self.link_note(f"Rhino file updated on disk. {self.linked.name}")
            if self.auto_link.isChecked():
                self.update_linked()

    def update_linked(self):
        if self.linked and not self.importing:
            path, revision = self.linked, self.stat_revision(self.linked)
            if revision:
                self.open_path(path, replace=bool(self.project), callback=lambda ok: self.finish_link(path, revision, ok))

    def finish_link(self, path, revision, ok):
        if path == self.linked:
            if ok:
                self.link_revision = revision
                self.banner.hide()
            else:
                self.link_failed = revision
                self.link_note("The Rhino update could not be read. Try again after Rhino finishes writing.")

    def dragEnterEvent(self, event):
        if any(Path(url.toLocalFile()).suffix.lower() in MODEL_EXTENSIONS | {".fixboi"} for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        path = next((path for path in paths if path.suffix.lower() in MODEL_EXTENSIONS | {".fixboi"}), None)
        if path:
            self.open_path(path)
            event.acceptProposedAction()

    def closeEvent(self, event):
        if self.exporting:
            self.close_after_export = True
            self.status_bar("Finishing the export before closing…")
            event.ignore()
            return
        self.closing = True
        self.render_timer.stop()
        self.link_timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


class Application(QApplication):
    window = None
    pending_file = None

    def event(self, event):
        if event.type() == QEvent.Type.FileOpen and event.file():
            path = Path(event.file())
            if self.window:
                self.window.open_path(path)
            else:
                self.pending_file = path
            return True
        return super().event(event)


def application():
    surface = QSurfaceFormat()
    surface.setVersion(3, 3)
    surface.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    surface.setDepthBufferSize(24)
    surface.setSamples(4)
    QSurfaceFormat.setDefaultFormat(surface)
    app = Application([str(sys.argv[0])])
    app.setApplicationName("Drawing Studio")
    app.setOrganizationName("Dr. FixBoi")
    theme(app)
    return app


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path, nargs="?")
    parser.add_argument("--self-test", type=Path, metavar="REPORT")
    parser.add_argument("--project-in", type=Path)
    parser.add_argument("--project-out", type=Path)
    parser.add_argument("--benchmark", type=Path, metavar="RHINO_FILE")
    args = parser.parse_args()
    if args.self_test:
        from verification import self_test

        self_test(args.self_test, Window, application, args.project_in, args.project_out)
        return 0
    if args.project_in or args.project_out:
        parser.error("--project-in and --project-out are for --self-test")
    if args.benchmark:
        from verification import benchmark

        print(json.dumps(benchmark(args.benchmark), indent=2))
        return 0
    if os.getenv("STUDIO_NATIVE_UPDATE_TEST"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = application()
    app.window = Window()
    app.window.show()
    if marker := os.getenv("STUDIO_NATIVE_UPDATE_TEST"):
        def verify_relaunch():
            target = Path(marker)
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(VERSION), encoding="utf-8")
            temporary.replace(target)
            app.window.close()

        QTimer.singleShot(0, verify_relaunch)
    path = args.file or app.pending_file
    if path:
        QTimer.singleShot(0, lambda: app.window.open_path(path))
    return app.exec()


if __name__ == "__main__":
    sys.exit(run())
