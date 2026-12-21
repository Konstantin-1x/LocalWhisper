"""Bounded PCM peak extraction off the GUI thread and a zoomable ruler."""

from math import ceil
from threading import Event

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QWidget

from src.audio import RATE, windows
from src.core import Cancelled

from .widgets import clock


def peaks(path, duration, cancel):
    import numpy as np

    # At most ~180k values per recording, with 20 ms detail for shorter clips.
    block = max(320, ceil(duration * RATE / 180000))
    partial = np.empty(0, dtype=np.float32)
    chunks = []
    for _, audio, _ in windows(path, cancel, seconds=20):
        samples = np.concatenate((partial, audio))
        n = len(samples) // block * block
        if n:
            chunks.append(np.abs(samples[:n].reshape(-1, block)).max(axis=1))
        partial = samples[n:].copy()
    if len(partial):
        chunks.append(np.array([np.abs(partial).max()]))
    return np.concatenate(chunks)


class Results(QObject):
    finished = Signal(object, object, str)


class BuildWave(QRunnable):
    def __init__(self, path, duration, cancel, results):
        super().__init__()
        self.path, self.duration = path, duration
        self.cancel, self.results = cancel, results

    def run(self):
        try:
            values = peaks(self.path, self.duration, self.cancel)
        except Cancelled:
            return
        except Exception as exc:
            self.results.finished.emit(self.cancel, None, str(exc))
        else:
            self.results.finished.emit(self.cancel, values, "")


class Waveform(QWidget):
    seek = Signal(int)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(84)
        self.setCursor(Qt.PointingHandCursor)
        self.results = Results()
        self.results.finished.connect(self._ready)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.cancel = Event()
        self.duration = 1
        self.position = self.left = 0
        self.zoom = 1
        self.values = None
        self.message = ""
        self.setAccessibleName("Звуковая волна и шкала времени")

    def stop(self):
        self.cancel.set()
        self.pool.clear()

    def load(self, path, duration):
        self.stop()
        self.cancel = Event()
        self.duration = max(1, duration)
        self.position = self.left = 0
        self.zoom = 1
        self.values = None
        self.setToolTip("Щелчок или перетаскивание для перемотки. Колесо мыши меняет масштаб.")
        if path.is_file():
            self.message = "Построение звуковой волны…"
            self.pool.start(BuildWave(str(path), duration / 1000, self.cancel, self.results))
        else:
            self.message = "Исходная запись недоступна"
        self.update()

    def _ready(self, event, values, error):
        if event is not self.cancel or event.is_set():
            return
        self.values = values
        self.message = "Не удалось прочитать аудиодорожку" if error else ""
        if error:
            self.setToolTip(error)
        self.update()

    @property
    def span(self):
        return self.duration / self.zoom

    def set_position(self, ms):
        self.position = max(0, min(self.duration, ms))
        if not self.left <= ms <= self.left + self.span:
            self.left = max(0, min(self.duration - self.span, ms - self.span / 5))
        self.update()

    def scale(self, factor, anchor=0.5):
        point = self.left + anchor * self.span
        self.zoom = min(max(1, self.duration / 5000), max(1, self.zoom * factor))
        self.left = max(0, min(self.duration - self.span, point - anchor * self.span))
        self.update()

    def wheelEvent(self, event):
        self.scale(2 if event.angleDelta().y() > 0 else 0.5, event.position().x() / self.width())
        event.accept()

    def mousePressEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            ratio = min(1, max(0, event.position().x() / self.width()))
            self.seek.emit(round(self.left + self.span * ratio))

    mouseMoveEvent = mousePressEvent

    def paintEvent(self, event):
        p = QPainter(self)
        pal = self.palette()
        p.fillRect(self.rect(), pal.base())
        width, height = self.width(), self.height()
        center = (height + 18) // 2
        marker = round(width * (self.position - self.left) / self.span)
        muted = pal.placeholderText().color()
        active = pal.highlight().color()
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(muted)
        steps = max(1, width // 110)
        for j in range(steps):
            x = round(j * width / steps)
            p.drawLine(x, 3, x, 13)
            p.drawText(x + 5, 13, clock((self.left + self.span * j / steps) / 1000))
        if self.values is None:
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
        else:
            import numpy as np

            count = max(1, width // 2)
            first = self.left * len(self.values) / self.duration
            last = (self.left + self.span) * len(self.values) / self.duration
            indices = np.linspace(first, last, count + 1).astype(int).clip(0, len(self.values) - 1)
            data = np.maximum.reduceat(self.values, indices)[:-1]
            p.setPen(QPen(active, 1.4))
            for i, amplitude in enumerate(data):
                x = 2 * i + 1
                if x >= marker and x - 2 < marker or i == 0 and marker < 0:
                    p.setPen(QPen(muted, 1.4))
                size = max(1, round(min(1, amplitude * 1.3) * (height - center - 5)))
                p.drawLine(x, center - size, x, center + size)
        p.setPen(QPen(active, 2))
        p.drawLine(marker, 0, marker, height)
        p.end()
