"""Search Qt controls and take the user to the matching property."""
from dataclasses import dataclass
import re

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget, QScrollArea, QVBoxLayout, QWidget


def normalize(text):
    text = text.lower().replace("colour", "color").replace("centre", "center").replace("storey", "story")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


@dataclass(frozen=True)
class Setting:
    name: str
    keywords: str
    location: str
    panels: tuple
    control: QWidget
    fallback: QWidget | None = None
    hint: str = ""


class SettingsSearch(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.entries = []
        self.matches = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 3)
        layout.setSpacing(4)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search settings…")
        self.query.setAccessibleName("Search settings")
        self.query.setClearButtonEnabled(True)
        self.query.setToolTip(f"Search settings ({QKeySequence('Ctrl+K').toString(QKeySequence.SequenceFormat.NativeText)})")
        self.query.installEventFilter(self)
        self.query.textChanged.connect(self.refresh)
        self.query.returnPressed.connect(self.open_selected)
        self.results = QListWidget()
        self.results.setAccessibleName("Matching settings")
        self.results.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.itemClicked.connect(self.open_selected)
        self.results.hide()
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty("panelHint", True)
        self.message.hide()
        layout.addWidget(self.query)
        layout.addWidget(self.results)
        layout.addWidget(self.message)
        self.shortcut = QShortcut(QKeySequence("Ctrl+K"), window)
        self.shortcut.activated.connect(self.focus_query)

    def add(self, location, panels, rows):
        for name, control, terms, *availability in rows:
            self.entries.append(Setting(name, normalize(" ".join((name, location, terms))),
                                        location, panels, control, *availability))

    def focus_query(self):
        if self.isVisible() and self.isEnabled():
            self.query.setFocus()
            self.query.selectAll()
            self.refresh()

    def notice(self, text):
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def refresh(self):
        needle = normalize(self.query.text())
        words = needle.split()
        ranked = []
        for entry in self.entries:
            if words and all(word in entry.keywords for word in words):
                title = normalize(entry.name)
                rank = (0 if title == needle else 1 if title.startswith(needle) else
                        2 if all(word in title for word in words) else 3)
                ranked.append((rank, title, entry))
        self.matches = [entry for _, _, entry in sorted(ranked, key=lambda result: result[:2])]
        self.results.clear()
        for match in self.matches:
            self.results.addItem(f"{match.name}\n{match.location}")
        if self.matches:
            self.results.setCurrentRow(0)
            self.results.setFixedHeight(min(5, len(self.matches)) * self.results.sizeHintForRow(0) + 8)
        self.results.setVisible(bool(self.matches))
        self.notice("No matching settings." if needle and not self.matches else "")

    def eventFilter(self, watched, event):
        if watched is self.query:
            if event.type() == QEvent.Type.FocusIn:
                self.refresh()
            elif event.type() == QEvent.Type.FocusOut:
                self.results.hide()
            elif event.type() == QEvent.Type.KeyPress:
                key = event.key()
                if key == Qt.Key.Key_Escape and (self.query.text() or self.message.isVisible()):
                    self.query.clear()
                    self.notice("")
                    return True
                if self.results.isVisible() and key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                    step = 1 if key == Qt.Key.Key_Down else -1
                    self.results.setCurrentRow((self.results.currentRow() + step) % len(self.matches))
                    return True
        return super().eventFilter(watched, event)

    def open_selected(self, *_args):
        index = self.results.currentRow()
        if not self.results.isVisible() or index < 0:
            return
        entry = self.matches[index]
        self.query.clear()
        if not entry.panels and self.window.view_mode != "draw":
            self.window.show_mode("draw")
        for tabs, index in entry.panels:
            tabs.setCurrentIndex(index)
        target = entry.control
        if not target.isVisible() or not target.isEnabled():
            self.notice(entry.hint or "This setting is unavailable in the current drawing.")
            target = entry.fallback
            if target is None or not target.isVisible() or not target.isEnabled():
                target = entry.panels[-1][0].tabBar() if entry.panels else self.query
        target.setFocus(Qt.FocusReason.OtherFocusReason)
        area = target.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:
            area.ensureWidgetVisible(target, xmargin=6, ymargin=8)
