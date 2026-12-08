"""Drawing Studio's native workspace controls and visual palette."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QPushButton


def theme(app):
    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in {
        QPalette.ColorRole.Window: "#f3efe9", QPalette.ColorRole.Base: "#fcfaf6",
        QPalette.ColorRole.WindowText: "#211b2a", QPalette.ColorRole.Text: "#211b2a",
        QPalette.ColorRole.Button: "#ede7ee", QPalette.ColorRole.ButtonText: "#211b2a",
        QPalette.ColorRole.Highlight: "#54336c", QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.PlaceholderText: "#6c6072",
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)


def action_style(widget, role="primary"):
    widget.setProperty("actionRole", role)
    return widget


def icon(name):
    strokes = {
        "open": (((2, 11), (2, 5), (7, 5), (9, 7), (15, 7), (15, 10)),
                 ((2, 11), (17, 11), (14, 16), (2, 16), (2, 11))),
        "capture": (((2, 7), (2, 3), (6, 3)), ((13, 3), (17, 3), (17, 7)),
                    ((2, 12), (2, 16), (6, 16)), ((13, 16), (17, 16), (17, 12)),
                    ((6, 9), (10, 9), (10, 6), (14, 10), (10, 14), (10, 11), (6, 11))),
        "orbit": (((9, 3), (15, 6), (15, 12), (9, 16), (3, 12), (3, 6), (9, 3)),
                  ((3, 6), (9, 10), (15, 6)), ((9, 10), (9, 16))),
        "export": (((10, 2), (10, 12)), ((6, 8), (10, 12), (14, 8)),
                   ((3, 12), (3, 16), (17, 16), (17, 12))),
        "fit": (((2, 7), (2, 3), (6, 3)), ((13, 3), (17, 3), (17, 7)),
                ((2, 12), (2, 16), (6, 16)), ((13, 16), (17, 16), (17, 12)),
                ((7, 7), (12, 7), (12, 12), (7, 12), (7, 7))),
        "add": (((9, 3), (9, 15)), ((3, 9), (15, 9))),
    }[name]
    picture = QPixmap(40, 40)
    picture.setDevicePixelRatio(2)
    picture.fill(Qt.GlobalColor.transparent)
    with QPainter(picture) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#4e3263"), 1.45, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for stroke in strokes:
            for (x, y), (end_x, end_y) in zip(stroke, stroke[1:]):
                painter.drawLine(x, y, end_x, end_y)
    return QIcon(picture)


class ColourSwatch(QPushButton):
    def __init__(self, label, compact=False):
        super().__init__()
        self.label = label
        self.compact = compact
        self.setProperty("actionRole", "swatch")
        if compact:
            self.setFixedWidth(33)
        self.set_colour("#000000")

    def set_colour(self, value):
        colour = QColor(value)
        name = colour.name().upper()
        picture = QPixmap(32, 32)
        picture.setDevicePixelRatio(2)
        picture.fill(Qt.GlobalColor.transparent)
        with QPainter(picture) as painter:
            painter.setPen(QColor("#786e7e"))
            painter.setBrush(colour)
            painter.drawRect(QRectF(.5, .5, 14.5, 14.5))
        self.setIcon(QIcon(picture))
        self.setText("" if self.compact else name)
        self.setAccessibleName(f"{self.label}, {name}")
        self.setToolTip(f"Change {self.label.lower()} ({name})")


class PenSample(QLabel):
    def __init__(self):
        super().__init__()
        self.setFixedWidth(33)

    def set_pen(self, width, colour):
        picture = QPixmap(66, 24)
        picture.setDevicePixelRatio(2)
        picture.fill(Qt.GlobalColor.transparent)
        with QPainter(picture) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(colour), min(9, max(.65, width * 9)),
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(4, 6, 29, 6)
        self.setPixmap(picture)


WORKSPACE_STYLE = """
QPushButton, QToolButton {
    color: #2b2034; background: #f8f4ee; border: 1px solid #ab9daf;
    border-radius: 4px; padding: 4px 9px; min-height: 19px;
}
QPushButton:hover, QToolButton:hover { background: #eee4f0; border-color: #79578d; }
QPushButton:pressed, QToolButton:pressed { background: #dfcce6; }
QPushButton:focus, QToolButton:focus { border-color: #674086; }
QPushButton:disabled, QToolButton:disabled { color: #746879; border-color: #ddd4dd; background: #eee8ef; }
QPushButton[actionRole="primary"], QToolButton[actionRole="primary"] {
    color: #271b32; background: #dcfa70; border-color: #30233c; font-weight: 700;
}
QPushButton[actionRole="primary"]:hover, QToolButton[actionRole="primary"]:hover { background: #ecff9e; }
QPushButton[actionRole="primary"]:disabled { color: #6a606e; background: #e7dfe9; border-color: #dbd0dc; }
QPushButton[actionRole="workspace"], QToolButton[actionRole="workspace"] {
    color: #f4eaf6; background: #3a2d48; border-color: #796387; padding: 6px 10px;
}
QPushButton[actionRole="workspace"]:hover, QToolButton[actionRole="workspace"]:hover { background: #554166; }
QPushButton[actionRole="workspace"]:checked { color: #241a2d; background: #dcfa70; border-color: #dcfa70; font-weight: 700; }
QPushButton[actionRole="workspace"]:disabled { color: #c4b5cd; background: #352a40; }
QPushButton[actionRole="projection"]:checked {
    color: #402c50; background: #e7d9ee; border-color: #79578d; font-weight: 700;
}
QPushButton[actionRole="swatch"] { padding: 3px 6px; }
QToolButton::menu-indicator { subcontrol-position: right center; right: 3px; }
QToolButton[menuRole="true"] { padding-right: 16px; }
QTabWidget::pane { border: 1px solid #d9cfdc; background: #f3efe9; }
QTabBar::tab { color: #4b3d53; background: #ebe3ed; border-bottom: 2px solid #ddd2e1;
              padding: 7px 11px; font-weight: 600; }
QTabBar::tab:hover { color: #392445; background: #e5d7eb; }
QTabBar::tab:selected { color: #392445; background: #f9f5ef; border-bottom-color: #603776; }
QFrame[panelCard="true"] { background: #fbf7f1; border: 1px solid #ded2df; border-radius: 5px; }
QLabel[panelHeading="true"] { color: #513361; font-weight: 700; }
QLabel[panelHint="true"] { color: #61526a; }
QLabel[documentName="true"] { color: #382a3f; background: #efe5d7; border-radius: 3px; padding: 5px 8px; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget {
    color: #2b2034; background: #fffdfa; border: 1px solid #bdafc2;
    border-radius: 3px; padding: 3px 5px; min-height: 18px;
}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #674086; }
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { color: #746879; background: #eee8ef; }
QComboBox QAbstractItemView { background: #fffdfa; border: 1px solid #8d7499; selection-background-color: #624375; }
QSpinBox, QDoubleSpinBox { padding-right: 16px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { width: 14px; subcontrol-position: top right; }
QSpinBox::down-button, QDoubleSpinBox::down-button { width: 14px; subcontrol-position: bottom right; }
QListWidget::item { padding: 4px; }
QListWidget::item:selected { background: #624375; color: white; }
QSplitter::handle { background: #dfd4e1; }
QSplitter::handle:hover { background: #ac94b7; }
"""
