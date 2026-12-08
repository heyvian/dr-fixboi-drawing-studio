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
from PySide6.QtCore import QEvent, QSettings, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPalette, QPen, QPixmap, QSurfaceFormat
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMessageBox, QPushButton, QScrollArea, QSlider, QSpinBox, QSplitter,
    QStackedWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import exports
from drawing import (
    DEFAULT_WIDTHS, PAPER, SCALES, VIEWS, annotate, camera_for, cut_plane, floor_requests,
    make_scene, perspective_for, plane_equation, request, sheet_for, title_for,
)
from feedback_dialog import FeedbackDialog
from model import open_model, read_model
from project import MODEL_EXTENSIONS
from progress import DrawingProgress
from updater import Updates
from viewport import SheetViewport, Viewport, basis

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
NATIVE_BUILD = ROOT if getattr(sys, "frozen", False) else ROOT / "desktop/build/native"
BRAND = ROOT / "src/assets/share"
VERSION = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
APP_NAME = "Dr. FixBoi’s Drawing Studio"
MODEL_FILTER = "3D models (*.3dm *.obj *.ifc *.gltf *.glb)"
PROJECT_FILTER = "Drawing Studio projects (*.fixboi)"
PAPER_LABELS = {"letter": "Letter · 8.5 × 11 in", "tabloid": "Tabloid · 11 × 17 in",
                "a4": "A4 · 210 × 297 mm", "a3": "A3 · 297 × 420 mm", "a2": "A2 · 420 × 594 mm"}


def theme(app):
    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in {
        QPalette.ColorRole.Window: "#f2eee8", QPalette.ColorRole.Base: "#fcfaf6",
        QPalette.ColorRole.WindowText: "#211b2a", QPalette.ColorRole.Text: "#211b2a",
        QPalette.ColorRole.Button: "#e9e2ec", QPalette.ColorRole.ButtonText: "#211b2a",
        QPalette.ColorRole.Highlight: "#54336c", QPalette.ColorRole.HighlightedText: "#ffffff"
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)


def primary(button):
    palette = button.palette()
    palette.setColor(QPalette.ColorRole.Button, QColor("#dbfc57"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#211b2a"))
    button.setPalette(palette)
    return button


def swatch(widget, color):
    palette = widget.palette()
    palette.setColor(QPalette.ColorRole.Button, QColor(color))
    palette.setColor(QPalette.ColorRole.ButtonText,
                     QColor("#ffffff" if QColor(color).lightnessF() < .45 else "#211b2a"))
    widget.setPalette(palette)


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
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(widget)
    return area, content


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


class Window(QMainWindow):
    completed = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(BRAND / "icon-512.png")))
        self.resize(1430, 920)
        self.setMinimumSize(680, 525)
        self.setAcceptDrops(True)
        self.preferences = QSettings()
        self.model = self.project = self.scene = None
        self.source_path = None
        self.current_sheet = None
        self.current_frame = None
        self.guide_kind = "volume"
        self.importing = self.rendering = self.syncing = self.closing = False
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
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setCentralWidget(central)
        header = Header()
        top = QHBoxLayout(header)
        top.setContentsMargins(16, 13, 16, 13)
        self.file_button, self.help_button = QToolButton(), QToolButton()
        for button, caption in ((self.file_button, "File"), (self.help_button, "Help")):
            from PySide6.QtWidgets import QMenu
            button.setText(caption)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setMenu(QMenu(button))
            top.addWidget(button)
        primary(self.file_button)
        self.filename = text_label("")
        self.filename.setAutoFillBackground(True)
        self.filename.setMargin(5)
        name_palette = self.filename.palette()
        name_palette.setColor(QPalette.ColorRole.Window, QColor("#e8dfd0"))
        self.filename.setPalette(name_palette)
        self.filename.hide()
        top.addWidget(self.filename)
        self.mode_buttons = {}
        for mode, text in (("nav", "3D Model"), ("draw", "Drawing Sheet")):
            button = QPushButton(text, checkable=True)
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
        open_button = primary(QPushButton("Open model or project"))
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
        self.left.setMinimumWidth(170)
        left = QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 0)
        left.addWidget(self.section("PROJECT BROWSER"))
        left.addWidget(text_label("Saved views", True))
        self.saved = QListWidget()
        self.saved.setAccessibleName("Saved views")
        self.saved.setMaximumHeight(180)
        self.saved.itemDoubleClicked.connect(lambda _item: self.edit_view("open"))
        left.addWidget(self.saved)
        view_buttons = QGridLayout()
        for i, (command, label) in enumerate((("open", "Open view"), ("new", "Save as…"), ("update", "Update"),
                                            ("rename", "Rename"), ("delete", "Delete"))):
            button = QPushButton(label)
            button.clicked.connect(lambda _, c=command: self.edit_view(c))
            view_buttons.addWidget(button, i // 2, i % 2)
        left.addLayout(view_buttons)
        left.addWidget(text_label("Model layers", True))
        self.layer_scroll = QScrollArea()
        self.layer_scroll.setWidgetResizable(True)
        self.layer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left.addWidget(self.layer_scroll, 1)
        split.addWidget(self.left)
        center = QWidget()
        content = QVBoxLayout(center)
        content.setContentsMargins(9, 9, 9, 6)
        tools = QHBoxLayout()
        self.workspace_title = text_label("Model space", True)
        tools.addWidget(self.workspace_title)
        tools.addStretch()
        self.capture = primary(QPushButton("Capture to sheet"))
        self.capture.clicked.connect(self.capture_view)
        self.orbit = QPushButton("Orbit view")
        self.orbit.clicked.connect(self.toggle_sheet_orbit)
        self.export = primary(QPushButton("Export…"))
        self.export.clicked.connect(self.export_dialog)
        for item in (self.capture, self.orbit, self.export):
            tools.addWidget(item)
        content.addLayout(tools)
        self.toolbar = QWidget()
        toolbar = QHBoxLayout(self.toolbar)
        toolbar.setContentsMargins(0, 0, 0, 0)
        self.projections = {}
        for key, name in VIEWS.items():
            button = QPushButton(name, checkable=True)
            button.clicked.connect(lambda _checked, k=key: self.projection(k))
            toolbar.addWidget(button)
            self.projections[key] = button
        toolbar.addStretch()
        self.scale = combo({key: "Auto fit / match view" if key == "auto" else "1:" + key for key in SCALES})
        self.scale.currentIndexChanged.connect(lambda: self.setting("scale", self.scale.currentData()))
        toolbar.addWidget(self.scale)
        self.fit = QPushButton("Fit")
        self.fit.clicked.connect(self.fit_view)
        toolbar.addWidget(self.fit)
        self.pick_center = QPushButton("Set orbit centre")
        self.pick_center.clicked.connect(self.place_orbit_focus)
        toolbar.addWidget(self.pick_center)
        content.addWidget(self.toolbar)
        self.drawings = QStackedWidget()
        self.viewport = Viewport()
        self.viewport.camera_changed.connect(self.store_camera)
        self.viewport.failed.connect(self.status_bar)
        self.sheet_view = SheetViewport()
        self.sheet_view.orbit.connect(self.toggle_sheet_orbit)
        self.sheet_view.moved.connect(self.move_sheet)
        self.sheet_view.handle_moved.connect(self.move_handle)
        self.drawings.addWidget(self.viewport)
        self.drawings.addWidget(self.sheet_view)
        content.addWidget(self.drawings, 1)
        split.addWidget(center)
        right = QWidget()
        right.setMinimumWidth(245)
        inspector = QVBoxLayout(right)
        inspector.setContentsMargins(0, 0, 0, 0)
        inspector.addWidget(self.section("PROPERTIES"))
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(lambda: self.sync_guide())
        inspector.addWidget(self.tabs, 1)
        split.addWidget(right)
        split.setSizes([205, 910, 262])
        split.setStretchFactor(1, 1)
        self.make_inspector()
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
        self.action(help_menu, "Send feedback…", self.feedback)
        self.action(help_menu, "Check for updates…", lambda: self.updates.check(manual=True))
        self.action(help_menu, "About Drawing Studio", lambda:
                    QMessageBox.about(self, APP_NAME, f"Drawing Studio V{VERSION}\n\nI like oat milk lattes."))
        if sys.platform == "darwin":
            menu = self.menuBar()
            for label, original in (("File", file), ("Help", help_menu)):
                native = menu.addMenu(label)
                native.addActions(original.actions())
        for action in (self.replace_action, self.save_action, self.print_action, self.details_action):
            action.setEnabled(False)

    def make_inspector(self):
        view, form = pane()
        self.tabs.addTab(view, "View")
        self.heading = combo({i * 45: name for i, name in enumerate(("N", "NE", "E", "SE", "S", "SW", "W", "NW"))})
        self.heading.currentIndexChanged.connect(self.change_heading)
        form.addRow("Orientation", self.heading)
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
        self.paper_size = combo(PAPER_LABELS)
        self.paper_size.currentIndexChanged.connect(lambda: self.setting("paper", self.paper_size.currentData()))
        form.addRow("Paper size", self.paper_size)
        custom = QPushButton("Custom paper size…")
        custom.clicked.connect(self.custom_paper)
        form.addRow(custom)
        self.orientation = combo({"landscape": "Landscape", "portrait": "Portrait"})
        self.orientation.currentIndexChanged.connect(lambda: self.setting("orientation", self.orientation.currentData()))
        form.addRow("Orientation", self.orientation)
        self.paper_ink = QPushButton("Choose…")
        self.paper_ink.clicked.connect(lambda: self.set_color("paper", pen=True))
        form.addRow("Paper colour", self.paper_ink)
        form.addRow(text_label("Title block", True))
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
        self.pen_mode = combo({"distance": "Camera distance", "component": "Layers", "profile": "Outlines and detail",
                               "rhino": "Rhino print widths by layer"})
        self.pen_mode.currentIndexChanged.connect(lambda: self.pen_setting("mode", self.pen_mode.currentData()))
        form.addRow("Weight assignment", self.pen_mode)
        self.pen_count = QSpinBox()
        self.pen_count.setRange(1, 5)
        self.pen_count.valueChanged.connect(self.change_pen_count)
        form.addRow("Number of pens", self.pen_count)
        self.pen_widths = []
        self.pen_colors = []
        self.pen_rows = []
        for i in range(5):
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            line = numeric(.01, 5, .01, 2)
            line.valueChanged.connect(lambda value, index=i: self.change_pen(index, "widths", value))
            color = QPushButton("Colour")
            color.clicked.connect(lambda _, index=i: self.set_pen_color(index))
            layout.addWidget(line)
            layout.addWidget(color)
            caption = QLabel(f"Pen {i + 1} (mm)")
            form.addRow(caption, row)
            self.pen_widths.append(line)
            self.pen_colors.append(color)
            self.pen_rows.append((caption, row))
        self.outlines = QCheckBox("Key outlines")
        self.outlines.toggled.connect(lambda value: self.pen_setting("componentOutlines", value))
        form.addRow(self.outlines)
        self.silhouette = QCheckBox("Overall silhouette")
        self.silhouette.toggled.connect(lambda value: self.pen_setting("silhouette", value))
        form.addRow(self.silhouette)

        cuts, form = pane()
        self.tabs.addTab(cuts, "Cuts")
        self.cut_treatment = combo({"none": "Outline only", "solid": "Solid fill", "diagonal": "Diagonal hatch",
                                     "crosshatch": "Crosshatch"})
        self.cut_treatment.currentIndexChanged.connect(lambda: self.setting("cutTreatment", self.cut_treatment.currentData()))
        form.addRow("Treatment", self.cut_treatment)
        self.cut_ink = QPushButton("Choose…")
        self.cut_ink.clicked.connect(lambda: self.set_color("cutColor"))
        form.addRow("Cut colour", self.cut_ink)
        self.hatch_spacing = numeric(.5, 20, .5, 1)
        self.hatch_spacing.valueChanged.connect(lambda value: self.setting("hatchSpacing", value))
        form.addRow("Hatch spacing (mm)", self.hatch_spacing)
        form.addRow(text_label("Clipping planes", True))
        buttons = QWidget()
        row = QHBoxLayout(buttons)
        row.setContentsMargins(0, 0, 0, 0)
        add, delete = QPushButton("Add plane"), QPushButton("Remove")
        add.clicked.connect(self.add_plane)
        delete.clicked.connect(self.remove_plane)
        row.addWidget(add)
        row.addWidget(delete)
        form.addRow(buttons)
        self.plane_choice = QComboBox()
        self.plane_choice.currentIndexChanged.connect(self.select_plane)
        form.addRow("Plane", self.plane_choice)
        self.axis = combo({"vertical": "Vertical", "horizontal": "Horizontal"})
        self.axis.currentIndexChanged.connect(lambda: self.plane_setting("axis", self.axis.currentData()))
        form.addRow("Orientation", self.axis)
        self.angle = numeric(0, 360, 5, 1)
        self.angle.valueChanged.connect(lambda value: self.plane_setting("angle", value))
        form.addRow("Angle (°)", self.angle)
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
        centered = QPushButton("Zero")
        centered.clicked.connect(lambda: self.set_plane_offset(0))
        offset_row.addWidget(self.cut_slider, 1)
        offset_row.addWidget(centered)
        form.addRow(offset_controls)
        self.flip = QCheckBox("Flip kept side")
        self.flip.toggled.connect(lambda value: self.plane_setting("flip", value))
        form.addRow(self.flip)
        align = QPushButton("Align view to plane")
        align.clicked.connect(lambda: self.projection("aligned"))
        form.addRow(align)
        self.section_projection = combo({"orthographic": "Orthographic", "perspective": "Section perspective"})
        self.section_projection.currentIndexChanged.connect(lambda:
            self.setting("sectionProjection", self.section_projection.currentData()))
        form.addRow("Section projection", self.section_projection)
        self.section_lens = numeric(8, 200, 1, 0)
        self.section_lens.valueChanged.connect(lambda value: self.setting("sectionLens", value))
        form.addRow("Lens (mm)", self.section_lens)
        self.section_origin = combo({"sheet": "Point on sheet", "camera": "Captured 3D camera"})
        self.section_origin.currentIndexChanged.connect(lambda:
            self.setting("sectionOrigin", self.section_origin.currentData()))
        form.addRow("Perspective origin", self.section_origin)
        camera_button = QPushButton("Use current 3D camera")
        camera_button.clicked.connect(self.capture_section_camera)
        form.addRow(camera_button)
        self.section_origin_x = numeric(0, 100, 5, 0)
        self.section_origin_x.valueChanged.connect(lambda value: self.change_section_origin(0, value))
        form.addRow("Perspective origin X (%)", self.section_origin_x)
        self.section_origin_y = numeric(0, 100, 5, 0)
        self.section_origin_y.valueChanged.connect(lambda value: self.change_section_origin(1, value))
        form.addRow("Perspective origin Y (%)", self.section_origin_y)
        self.storey = numeric(1, 20, .1)
        self.storey.valueChanged.connect(lambda value: self.setting("storey", value))
        form.addRow("Storey height (m)", self.storey)
        form.addRow(text_label("Clipping objects", True))
        self.volume_kind = combo({"box": "Rectangular prism", "spheroid": "Spheroid", "model": "Model object"})
        self.volume_kind.currentIndexChanged.connect(lambda: self.volume_source.setVisible(self.volume_kind.currentData() == "model"))
        form.addRow("Shape", self.volume_kind)
        self.volume_source = QComboBox()
        self.volume_source.setAccessibleName("Source clipping object")
        self.volume_source.hide()
        form.addRow(self.volume_source)
        volume_actions = QWidget()
        actions = QHBoxLayout(volume_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        add_object, remove_object = QPushButton("Add object"), QPushButton("Remove")
        add_object.clicked.connect(self.add_volume)
        remove_object.clicked.connect(self.remove_volume)
        actions.addWidget(add_object)
        actions.addWidget(remove_object)
        form.addRow(volume_actions)
        self.volumes = QComboBox()
        self.volumes.currentIndexChanged.connect(self.select_volume)
        form.addRow("Clipping object", self.volumes)
        self.volume_mode = combo({"inside": "Keep inside objects", "outside": "Keep outside objects"})
        self.volume_mode.currentIndexChanged.connect(lambda: self.setting("volumeMode", self.volume_mode.currentData()))
        form.addRow("Keep geometry", self.volume_mode)
        self.volume_values = []
        for i, label in enumerate(("X position (m)", "Y position (m)", "Z position (m)",
                                   "Width (m)", "Depth (m)", "Height (m)")):
            field = numeric(-1e6 if i < 3 else .001, 1e6)
            field.valueChanged.connect(lambda value, index=i: self.volume_value(index, value))
            self.volume_values.append(field)
            form.addRow(label, field)
        self.guide_choice = combo({"plane": "Move selected plane", "volume": "Move selected object"})
        select(self.guide_choice, "volume")
        self.guide_choice.currentIndexChanged.connect(self.select_guide)
        form.addRow("Drawing handle", self.guide_choice)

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
            except (OSError, ValueError, RuntimeError, TypeError) as error:
                self.status_bar(f"Could not open model. {error}")
                if callback:
                    callback(False)
                return
            self.source_path = path
            self.current_sheet = self.current_frame = self.sheet_view.sheet = None
            self.filename.setText(self.project.name)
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

    def refresh_layers(self):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(6, 3, 6, 3)
        hidden = set(self.project.working.get("hiddenLayers", []))
        colors = self.project.working.get("layerColours", {})
        for layer in self.model.layers:
            row = QHBoxLayout()
            visible = QCheckBox(layer.label)
            visible.setChecked(layer.key not in hidden)
            visible.toggled.connect(lambda value, key=layer.key: self.layer_changed(key, value))
            choose = QPushButton()
            choose.setFixedWidth(24)
            choose.setAccessibleName(f"{layer.label} colour")
            color = colors.get(layer.key, QColor(*layer.color).name())
            swatch(choose, color)
            choose.clicked.connect(lambda _, key=layer.key, current=color: self.layer_color(key, current))
            row.addWidget(visible, 1)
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
            for key, button in self.projections.items():
                button.setVisible(drawing or key in ("axo", "plan", "elevation"))
                button.setChecked(view == key)
                button.setEnabled((key != "aligned" or bool(settings["planes"])) and (key != "nav" or bool(work.get("base"))))
            select(self.scale, str(settings.get("scale", "auto")))
            self.scale.setVisible(drawing)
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
                    swatch(self.pen_colors[i], colors[i])
            swatch(self.paper_ink, pen.get("paper", "#ffffff"))
            swatch(self.cut_ink, settings.get("cutColor", "#000000"))
            self.plane_choice.clear()
            plane = cut_plane(settings)
            for i, row in enumerate(settings["planes"]):
                self.plane_choice.addItem(f"Plane {i + 1} · {row['axis'].title()}", row["id"])
            if plane:
                select(self.plane_choice, plane["id"])
                select(self.axis, plane["axis"])
                self.angle.setValue(plane["angle"])
                self.offset.setValue(plane["offset"])
                extent = min(1_000_000, math.ceil(max(abs(plane["offset"]), np.max(np.abs(self.model.low)),
                                                      np.max(np.abs(self.model.high)), 1) + 2))
                self.cut_slider.setRange(-extent * 1000, extent * 1000)
                self.cut_slider.setValue(round(plane["offset"] * 1000))
                self.flip.setChecked(bool(plane.get("flip")))
            for field in (self.plane_choice, self.axis, self.angle, self.offset, self.cut_slider, self.flip):
                field.setEnabled(bool(plane))
            select(self.cut_treatment, settings.get("cutTreatment", "solid"))
            self.hatch_spacing.setValue(settings.get("hatchSpacing", 2))
            self.storey.setValue(settings.get("storey", self.model.storey))
            select(self.section_projection, settings.get("sectionProjection", "orthographic"))
            self.section_lens.setValue(settings.get("sectionLens", 35))
            select(self.section_origin, settings.get("sectionOrigin", "sheet"))
            point = settings.get("sectionPoint", [.5, .5])
            self.section_origin_x.setValue(point[0] * 100)
            self.section_origin_y.setValue(point[1] * 100)
            select(self.volume_mode, settings.get("volumeMode", "inside"))
            self.volumes.clear()
            tags = {"box": "Prism", "spheroid": "Spheroid", "model": "Model object"}
            for index, volume in enumerate(settings.get("volumes", [])):
                self.volumes.addItem(f"{index + 1}. {tags.get(volume['kind'], 'Object')}", volume["id"])
            volume = self.selected_volume()
            self.volumes.setEnabled(volume is not None)
            if volume:
                select(self.volumes, volume["id"])
                x, z, y = volume["center"]
                width, height, depth = volume["size"]
                for field, value in zip(self.volume_values, (-x, y, z, width, depth, height)):
                    field.setValue(value)
            for field in self.volume_values:
                field.setEnabled(volume is not None)
        finally:
            self.syncing = False
        self.sync_guide()

    def display_mode_actions(self, drawing):
        self.workspace_title.setText("Sheet orbit" if self.sheet_orbit else "Drawing sheet" if drawing else "Model space")
        self.capture.setVisible(not drawing or self.sheet_orbit)
        self.capture.setText("Apply view to sheet" if self.sheet_orbit else "Capture to sheet")
        self.orbit.setVisible(drawing)
        self.orbit.setText("Back to sheet" if self.sheet_orbit else "Orbit view")
        self.export.setVisible(drawing and not self.sheet_orbit)
        self.export.setEnabled(self.current_sheet is not None and not self.rendering)
        self.pick_center.setVisible(not drawing or self.sheet_orbit)
        for mode, button in self.mode_buttons.items():
            button.setChecked(mode == self.view_mode)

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
            array = self.project.settings.setdefault("pens", {}).setdefault(key, list(DEFAULT_WIDTHS) if key == "widths"
                                                                           else ["#000000"] * 3)
            if index < len(array):
                array[index] = value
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
            self.queue_sheet()

    def add_plane(self):
        planes = self.project.settings["planes"]
        number = max([p["id"] for p in planes] + [0]) + 1
        planes.append(dict(id=number, axis="vertical", angle=0, offset=0, floor=None, flip=False))
        self.project.settings["selected"] = number
        select(self.guide_choice, "plane")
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

    def select_plane(self):
        if not self.syncing and self.project and self.plane_choice.currentData() is not None:
            self.project.settings["selected"] = self.plane_choice.currentData()
            self.sync_controls()
            self.queue_sheet()

    def plane_setting(self, key, value):
        if not self.syncing and self.project and (plane := cut_plane(self.project.settings)):
            plane[key] = value
            if key in ("axis", "offset"):
                self.sync_controls()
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
        for obj in self.model.objects:
            if len(obj.triangles):
                self.volume_source.addItem(f"{obj.name} · {obj.layer.label}", obj.id)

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
        volumes.append(item)
        settings["selectedVolume"] = number
        select(self.guide_choice, "volume")
        self.sync_controls()
        self.queue_sheet()

    def remove_volume(self):
        if item := self.selected_volume():
            self.project.settings["volumes"].remove(item)
            self.project.settings["selectedVolume"] = None
            self.sync_controls()
            self.queue_sheet()

    def select_volume(self):
        if not self.syncing and self.project:
            self.project.settings["selectedVolume"] = self.volumes.currentData()
            self.sync_controls()
            self.queue_sheet()

    def volume_value(self, index, value):
        if self.syncing or not (item := self.selected_volume()):
            return
        if index < 3:
            item["center"][(0, 2, 1)[index]] = -value if index == 0 else value
        else:
            item["size"][(0, 2, 1)[index - 3]] = value
        self.queue_sheet()

    def select_guide(self):
        self.guide_kind = self.guide_choice.currentData()
        self.sync_guide()

    def sync_guide(self):
        if not hasattr(self, "sheet_view") or not hasattr(self, "tabs"):
            return
        self.sheet_view.guide = None
        if self.current_frame and self.project and self.tabs.currentIndex() == 3:
            camera = self.current_frame["camera"]
            right, up, _ = basis(camera)
            x, y, scale = self.current_frame["mapping"]
            projection = scale * np.stack((right, -up), axis=1)
            if self.guide_kind == "volume" and (item := self.selected_volume()):
                center = np.asarray(item["center"]) @ projection + [x, y]
                self.sheet_view.guide = (center, [(("volume", i), vector, color)
                    for i, (vector, color) in enumerate(zip(projection, ("#aa3431", "#27864e", "#285a96")))])
            elif self.guide_kind == "plane" and (plane := cut_plane(self.project.settings)):
                equation = plane_equation(plane, self.project.settings.get("storey", self.model.storey))
                normal = np.asarray(equation[:3])
                center = (self.model.low + self.model.high) / 2
                center += normal * (equation[3] - normal @ center)
                self.sheet_view.guide = (center @ projection + [x, y], [(("plane", 0), normal @ projection, "#593572")])
        self.sheet_view.update()

    def move_handle(self, command, amount):
        if command[0] == "volume" and (volume := self.selected_volume()):
            volume["center"][command[1]] += amount
        elif command[0] == "plane" and (plane := cut_plane(self.project.settings)):
            plane["offset"] += -amount if plane.get("flip") else amount
        self.sync_controls()
        self.queue_sheet()

    def queue_sheet(self):
        self.revision += 1
        if self.view_mode == "draw":
            self.export.setEnabled(False)
            self.render_timer.start()

    def render(self):
        if not self.model or self.view_mode != "draw" or self.rendering:
            return
        self.rendering = True
        model, engine = self.model, self.scene
        manifest, work = self.project.manifest, deepcopy(self.project.working)
        work["geometryQuality"] = self.quality.currentData()
        revision = self.revision
        progress = self.progress.begin("Generating drawing…", model, work["geometryQuality"], work)

        def done(result):
            self.rendering = False
            if progress:
                self.progress.finish(remember=result.exception() is None)
            if revision != self.revision:
                if self.view_mode == "draw":
                    self.render_timer.start()
                return
            try:
                frame = result.result()
                self.current_sheet = sheet_for(model, self.project.working, frame)
                self.current_frame = frame
            except (ValueError, TypeError, RuntimeError) as error:
                self.status_bar(f"Could not draw the sheet. {error}")
                return
            self.sheet_view.sheet = self.current_sheet
            self.sheet_view.update()
            self.export.setEnabled(True)
            self.sync_guide()
            warning = f" · {frame['warnings'][0]}" if frame["warnings"] else ""
            self.status_bar(f"{title_for(model, self.project.working)[2]} · 1:{self.current_sheet.denominator}{warning}")

        self.dispatch(lambda: request(model, engine, manifest, work), done)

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
        if not self.current_sheet or not self.project or self.rendering:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Export drawing")
        fields = QFormLayout(dialog)
        format = combo({"svg": "SVG vector drawing", "pdf": "Vector PDF", "psd": "Layered Photoshop file",
                        "print": "Print to printer"})
        if initial:
            select(format, initial)
        fields.addRow("Format", format)
        paper = QCheckBox("Include paper background")
        paper.setChecked(True)
        fields.addRow(paper)
        annotations = QCheckBox("Include titles and scale")
        annotations.setChecked(True)
        fields.addRow(annotations)
        floors = QCheckBox("One sheet per floor")
        floors.setEnabled(format.currentData() in ("pdf", "print"))
        format.currentIndexChanged.connect(lambda: floors.setEnabled(format.currentData() in ("pdf", "print")))
        fields.addRow(floors)
        resolution = combo({72: "72 ppi", 150: "150 ppi", 300: "300 ppi", 600: "600 ppi"})
        select(resolution, 300)
        fields.addRow("PSD resolution", resolution)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        fields.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        kind, model = format.currentData(), self.model
        path = None
        if kind != "print":
            name = f"{self.project.name}-{self.project.settings.get('view', 'axo')}-1-{self.current_sheet.denominator}.{kind}"
            path, _ = QFileDialog.getSaveFileName(self, "Export drawing", name, f"{kind.upper()} (*.{kind})")
            if not path:
                return
            if not path.lower().endswith("." + kind):
                path += "." + kind

        def output(sheets):
            try:
                options = {"paper": paper.isChecked(), "annotations": annotations.isChecked()}
                if kind == "print":
                    exports.printer(self, sheets)
                elif kind == "pdf":
                    exports.pdf(path, sheets, **options)
                elif kind == "svg":
                    exports.svg(path, sheets[0], **options)
                else:
                    exports.psd(path, sheets[0], resolution.currentData(), **options)
                self.status_bar(f"Exported {Path(path).name}" if path else "Sent to print")
            except (OSError, ValueError, RuntimeError) as error:
                QMessageBox.warning(self, "Output failed", str(error))

        if floors.isEnabled() and floors.isChecked():
            engine, manifest, work = self.scene, self.project.manifest, deepcopy(self.project.working)
            work["geometryQuality"] = self.quality.currentData()
            work["settings"]["view"] = "plan"
            progress = self.progress.begin("Preparing floor set…", model, work["geometryQuality"], work, floors=True)

            def finish(result):
                if progress:
                    self.progress.finish(remember=result.exception() is None)
                try:
                    output([sheet_for(model, work, frame, "Ground floor" if i == 0 else f"Level {i + 1}")
                            for i, frame in enumerate(result.result())])
                except (ValueError, RuntimeError) as error:
                    QMessageBox.warning(self, "Floor-set output failed", str(error))

            report = self.progress.floor_rendered.emit if progress else None
            self.dispatch(lambda: floor_requests(model, engine, manifest, work, report), finish)
        else:
            output([self.current_sheet])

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
