"""Report completed sheets and estimate time from recent comparable draws on this machine."""
from math import ceil, log2
from statistics import median
from time import monotonic

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QProgressBar


class DrawingProgress(QObject):
    floor_rendered = Signal(int, int)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.status = window.statusBar()
        self.preferences = window.preferences
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(142)
        self.bar.hide()
        self.status.addPermanentWidget(self.bar)
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self.tick)
        self.floor_rendered.connect(self.set_floor)
        self.key = None
        self.stage = ""
        self.samples = []
        self.start = 0.0

    def begin(self, stage, model, quality, work, floors=False):
        if self.key is not None:
            return False
        settings = work["settings"]
        triangle_band = int(log2(max(1, model.triangle_count // 1024)))
        cad_band = int(log2(max(1, sum(obj.cad is not None for obj in model.objects))))
        work_kind = "floors" if floors else settings.get("view", "axo")
        self.key = f"timing/{work_kind}/{quality}/{triangle_band}-{cad_band}-{len(settings['planes'])}-{len(settings.get('volumes', []))}"
        history = self.preferences.value(self.key, [])
        try:
            self.samples = [float(value) for value in history if .02 < float(value) < 3600]
        except (TypeError, ValueError):
            self.samples = []
        self.stage = stage
        self.start = monotonic()
        self.bar.setRange(0, 0)
        self.bar.show()
        self.tick()
        self.timer.start()
        return True

    def tick(self):
        if not self.key:
            return
        elapsed = monotonic() - self.start
        label = self.stage
        if len(self.samples) >= 2:
            pace = median(self.samples)
            low = max(1, ceil(pace * .7 - elapsed))
            high = ceil(max(pace * 1.5, max(self.samples)) - elapsed)
            if high >= low:
                label += f" · about {low}–{high} s left" if low != high else f" · about {high} s left"
        if label == self.stage and elapsed >= 2:
            label += f" · {int(elapsed)} s elapsed"
        self.status.showMessage(label)

    def set_floor(self, done, total):
        if self.key is not None:
            self.stage = f"Drawing floor set · {done} of {total} sheets"
            self.bar.setRange(0, total)
            self.bar.setValue(done)
            self.tick()

    def finish(self, remember=True):
        if self.key is not None and remember:
            self.preferences.setValue(self.key, (self.samples + [monotonic() - self.start])[-7:])
        self.key = None
        self.timer.stop()
        self.bar.hide()
