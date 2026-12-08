"""Native bug-report and feature-request form for the Drawing Studio issue relay."""
from base64 import b64encode
from functools import partial
from io import BytesIO
import json
import re
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from PIL import Image
from PySide6.QtCore import QByteArray, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QPlainTextEdit, QPushButton, QWidget
)

ISSUES = "https://github.com/heyvian/dr-fixboi-drawing-studio/issues"


def screenshot(path):
    with Image.open(path) as image:
        image.thumbnail((2560, 2560))
        normalized = Image.new("RGB", image.size, "white")
        normalized.paste(image.convert("RGB"))
        for quality in (88, 65):
            stream = BytesIO()
            normalized.save(stream, format="WEBP", quality=quality)
            if stream.tell() <= 2 * 1024 * 1024:
                return {"type": "image/webp", "data": b64encode(stream.getvalue()).decode("ascii")}
    raise ValueError("Crop this screenshot below 2 MB and attach it again.")


class FeedbackDialog(QDialog):
    def __init__(self, parent, origin, diagnostics):
        super().__init__(parent)
        self.setWindowTitle("Send feedback")
        self.resize(510, 650)
        url = urlsplit(origin)
        self.origin = origin.rstrip("/") if url.scheme == "https" and url.hostname and not url.username else ""
        self.diagnostics = diagnostics
        self.network = QNetworkAccessManager(self)
        self.challenge = self.session = None
        self.screenshots = []
        self.identifier = uuid4()
        layout = QFormLayout(self)
        self.kind = QComboBox()
        self.kind.addItem("Bug report", "bug")
        self.kind.addItem("Feature request", "feature")
        layout.addRow("Feedback type", self.kind)
        self.title = QLineEdit()
        self.title.setMaxLength(110)
        layout.addRow("Title", self.title)
        self.description = QPlainTextEdit()
        layout.addRow("Description", self.description)
        self.steps = QPlainTextEdit()
        self.steps.setMaximumHeight(72)
        layout.addRow("Steps to reproduce", self.steps)
        self.expected = QPlainTextEdit()
        self.expected.setMaximumHeight(60)
        layout.addRow("Expected result", self.expected)
        self.attachments = QListWidget()
        layout.addRow("Screenshots", self.attachments)
        self.attachments.setMaximumHeight(76)
        attachments = QWidget()
        buttons = QHBoxLayout(attachments)
        buttons.setContentsMargins(0, 0, 0, 0)
        add, remove = QPushButton("Attach screenshots…"), QPushButton("Remove")
        add.clicked.connect(self.add_attachments)
        remove.clicked.connect(self.remove_attachment)
        buttons.addWidget(add)
        buttons.addWidget(remove)
        layout.addRow(attachments)
        self.scope = QComboBox()
        for key, label in (("focused", "One specific issue"), ("workflow", "Part of a workflow"),
                           ("broad", "Several workflows or core drawing behavior")):
            self.scope.addItem(label, key)
        self.scope.setCurrentIndex(1)
        layout.addRow("Estimated scope", self.scope)
        self.details = QLabel(", ".join(str(value) for key, value in diagnostics.items() if key != "errors"))
        self.details.setWordWrap(True)
        layout.addRow("Diagnostics", self.details)
        self.kind.currentIndexChanged.connect(self.update_kind)
        privacy = QLabel("The report and screenshots will be public on GitHub.")
        privacy.setWordWrap(True)
        layout.addRow(privacy)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addRow(self.status)
        controls = QWidget()
        bar = QHBoxLayout(controls)
        bar.setContentsMargins(0, 0, 0, 0)
        self.connect_button = QPushButton("Connect GitHub" if self.origin else "Open GitHub form")
        self.connect_button.clicked.connect(self.connect_github)
        self.send = QPushButton("Send report")
        self.send.clicked.connect(self.send_report)
        self.send.setEnabled(False)
        self.send.setVisible(bool(self.origin))
        for button in (self.connect_button, self.send):
            bar.addWidget(button)
        bar.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        bar.addWidget(close)
        layout.addRow(controls)
        layout.addRow(QLabel("Like the app? I like oat milk lattes."))
        self.poll_timer = QTimer(self, singleShot=True)
        self.poll_timer.timeout.connect(self.poll)
        self.posting = False
        self.update_kind()

    def update_kind(self):
        bug = self.kind.currentData() == "bug"
        for field in (self.steps, self.expected, self.details):
            field.setEnabled(bug)

    def add_attachments(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Attach up to four screenshots", filter="Images (*.png *.jpg *.jpeg *.webp)")
        for path in files[:4 - len(self.screenshots)]:
            try:
                self.screenshots.append(screenshot(path))
            except (OSError, ValueError) as error:
                self.status.setText(str(error))
            else:
                from pathlib import Path
                self.attachments.addItem(Path(path).name)

    def remove_attachment(self):
        index = self.attachments.currentRow()
        if index >= 0:
            self.attachments.takeItem(index)
            self.screenshots.pop(index)

    def post(self, route, payload, callback):
        request = QNetworkRequest(QUrl(self.origin + route))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setRawHeader(b"Origin", b"studio://app")
        request.setTransferTimeout(30000)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        if route == "/feedback/reports":
            request.setRawHeader(b"Authorization", ("Bearer " + self.session).encode())
        reply = self.network.post(request, QByteArray(json.dumps(payload).encode()))
        reply.finished.connect(partial(self.received, reply, callback))

    def received(self, reply, callback):
        status = 0
        try:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
            data = json.loads(bytes(reply.readAll()))
        except (ValueError, TypeError):
            data = {}
        finally:
            reply.deleteLater()
        if not self.isVisible():
            return
        if 200 <= status <= 299 and isinstance(data, dict):
            callback(data)
        else:
            self.posting = False
            self.connect_button.setEnabled(True)
            if status == 401:
                self.session = None
            self.send.setEnabled(bool(self.session))
            message = data.get("error") if isinstance(data, dict) else None
            self.status.setText(message or "The feedback service could not complete the request.")

    def connect_github(self):
        if not self.origin:
            data = {
                "title": self.title.text().strip(),
                "body": self.description.toPlainText().strip(),
                "labels": "bug" if self.kind.currentData() == "bug" else "enhancement"
            }
            QDesktopServices.openUrl(QUrl(f"{ISSUES}/new?{urlencode(data)}"))
        elif self.challenge:
            QDesktopServices.openUrl(QUrl("https://github.com/login/device"))
        elif self.session is None:
            self.connect_button.setEnabled(False)
            self.post("/feedback/auth/start", {}, self.device_code)

    def device_code(self, data):
        self.challenge = data["challenge"]
        self.status.setText(f"Enter {data['code']} at github.com/login/device.")
        self.connect_button.setText("Open GitHub")
        self.connect_button.setEnabled(True)
        self.poll_timer.start(max(5, int(data.get("interval", 5))) * 1000)

    def poll(self):
        if self.challenge:
            self.post("/feedback/auth/poll", {"challenge": self.challenge}, self.connected)

    def connected(self, data):
        if data.get("waiting"):
            self.poll_timer.start(max(5, int(data.get("interval", 5))) * 1000)
        else:
            self.session = data["session"]
            self.challenge = None
            self.status.setText(f"Connected as {data['login']}.")
            self.connect_button.setEnabled(False)
            self.send.setEnabled(True)

    def send_report(self):
        if self.posting or not self.session:
            return
        title = self.title.text().strip()
        description = self.description.toPlainText().strip()[:5000]
        if not title or not description:
            self.status.setText("Enter a title and description.")
            return
        self.posting = True
        self.send.setEnabled(False)
        self.status.setText("Sending to GitHub…")
        kind = self.kind.currentData()
        report = {"id": str(self.identifier), "kind": kind, "title": title, "description": description,
                  "scope": self.scope.currentData(), "screenshots": self.screenshots}
        if kind == "bug":
            report.update(steps=self.steps.toPlainText().strip()[:2500],
                          expected=self.expected.toPlainText().strip()[:2500], diagnostics=self.diagnostics)
        self.post("/feedback/reports", report, self.submitted)

    def submitted(self, data):
        self.posting = False
        self.send.setEnabled(bool(self.session))
        if re.fullmatch(r"https://github\.com/heyvian/dr-fixboi-drawing-studio/issues/[1-9][0-9]*", data.get("url", "")):
            self.status.setText(f"GitHub issue #{data['number']} created.")
            self.identifier = uuid4()
            self.title.clear()
            self.description.clear()
            self.steps.clear()
            self.expected.clear()
            self.attachments.clear()
            self.screenshots.clear()
        else:
            self.status.setText("The feedback service did not return a valid issue link.")
