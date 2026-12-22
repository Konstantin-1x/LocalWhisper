"""Bounded PCM peak extraction off the GUI thread and a zoomable ruler."""

from math import ceil
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QSignalBlocker, Qt, QThreadPool, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QScrollBar, QWidget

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
            chunks.append(np.sqrt(np.mean(samples[:n].reshape(-1, block) ** 2, axis=1)))
        partial = samples[n:].copy()
    if len(partial):
        chunks.append(np.array([np.sqrt(np.mean(partial**2))]))
    return np.concatenate(chunks)


def envelope(values, first, last, count):
    """Average short RMS frames per bar. A single loud sample cannot fill a whole second."""
    import numpy as np

    edges = np.linspace(first, last, count + 1).astype(int)
    starts = edges[:-1].clip(0, len(values) - 1)
    ends = np.maximum(starts + 1, edges[1:]).clip(max=len(values))
    # Only sum the visible interval. Duplicate indices repeat frames at high zoom.
    base = starts[0]
    sums = np.r_[0.0, np.cumsum(values[base : ends[-1]], dtype=float)]
    levels = (sums[ends - base] - sums[starts - base]) / (ends - starts)
    return np.minimum(1, levels / max(0.001, np.percentile(levels, 99) * 1.05))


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
        self.scroll = QScrollBar(Qt.Horizontal)
        self.scroll.setAccessibleName("Прокрутка звуковой дорожки")
        self.scroll.hide()
        self.scroll.valueChanged.connect(self.pan)
        self.browsing = False
        self.drag = None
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
        self.browsing = False
        self._sync_scroll()
        self.values = None
        self.setToolTip(
            "Щелчок или перетаскивание для перемотки. Колесо меняет масштаб. "
            "Shift + колесо или перетаскивание правой кнопкой прокручивает дорожку."
        )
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

    def _sync_scroll(self):
        with QSignalBlocker(self.scroll):
            self.scroll.setRange(0, round(self.duration - self.span))
            self.scroll.setPageStep(round(self.span))
            self.scroll.setSingleStep(max(1, round(self.span / 12)))
            self.scroll.setValue(round(self.left))
            self.scroll.setVisible(self.zoom > 1)
        self.update()

    def pan(self, left):
        self.left = max(0, min(self.duration - self.span, left))
        self.browsing = not self.left <= self.position <= self.left + self.span
        self._sync_scroll()

    def set_position(self, ms, seek=False):
        self.position = max(0, min(self.duration, ms))
        if seek or self.left <= ms <= self.left + self.span:
            self.browsing = False
        if not self.browsing and not self.left <= ms <= self.left + self.span:
            self.pan(ms - self.span / 5)
        self.update()

    def scale(self, factor, anchor=None):
        if anchor is None:
            point, anchor = self.position, 0.5
        else:
            point = self.left + anchor * self.span
        self.zoom = min(max(1, self.duration / 5000), max(1, self.zoom * factor))
        self.pan(point - anchor * self.span)

    def wheelEvent(self, event):
        delta = event.angleDelta()
        if delta.x() or event.modifiers() & Qt.ShiftModifier:
            self.pan(self.left - (delta.x() or delta.y()) * self.span / 960)
        elif delta.y():
            self.scale(2 if delta.y() > 0 else 0.5, event.position().x() / self.width())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() in (Qt.RightButton, Qt.MiddleButton):
            self.drag = (event.position().x(), self.left)
            self.setCursor(Qt.ClosedHandCursor)
        else:
            self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            start, left = self.drag
            self.pan(left + (start - event.position().x()) * self.span / self.width())
            return
        if event.buttons() & Qt.LeftButton:
            ratio = min(1, max(0, event.position().x() / self.width()))
            self.seek.emit(round(self.left + self.span * ratio))

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.setCursor(Qt.PointingHandCursor)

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
            count = max(1, width // 2)
            first = self.left * len(self.values) / self.duration
            last = (self.left + self.span) * len(self.values) / self.duration
            data = envelope(self.values, first, last, count)
            p.setPen(QPen(active, 1))
            for i, amplitude in enumerate(data):
                x = 2 * i + 1
                if x >= marker and x - 2 < marker or i == 0 and marker < 0:
                    p.setPen(QPen(muted, 1))
                size = max(1, round(amplitude * (height - center - 5)))
                p.drawLine(x, center - size, x, center + size)
        p.setPen(QPen(active, 2))
        p.drawLine(marker, 0, marker, height)
        p.end()
