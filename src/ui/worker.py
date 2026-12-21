"""Serialize CUDA, model installs and benchmark runs on a dedicated thread."""
from dataclasses import asdict
from queue import Empty, Queue
from threading import Event
from time import monotonic

from PySide6.QtCore import QThread, Signal
from src.core import Cancelled
from src import models


class Worker(QThread):
    progress = Signal(object)
    done = Signal(object, str, bool)

    def __init__(self, history):
        super().__init__()
        self.history = history
        self.jobs = Queue()
        self.cancel = Event()
        self.idle_minutes = 5
        self.engine = None

    def report(self, *args):
        now = monotonic()
        if len(args) == 3 or now-self.last > 0.1 or args[0] == args[1]:
            self.last = now
            self.progress.emit(args)

    def process(self, kind, args):
        if kind == "download":
            models.download(args[0], self.report, self.cancel)
            return
        if kind == "benchmark":
            self.release()
            from src.benchmark import run
            path, reference, options = args
            return run(path, reference, self.report, self.cancel, **options)
        if self.engine is None:
            from src.transcription import Engine
            self.engine = Engine()
        path, settings = args
        data = self.engine.run(path, settings, self.report, self.cancel)
        if self.cancel.is_set():
            raise Cancelled()
        key = self.history.save(path, asdict(settings), data)
        return key, data["batch"], data["duration"]

    def release(self):
        if self.engine:
            self.engine.release()
            self.engine = None

    def run(self):
        while True:
            try:
                kind, args = self.jobs.get(timeout=max(1, self.idle_minutes*60))
            except Empty:
                self.release()
                continue
            if kind in ("exit", "release"):
                self.release()
                if kind == "exit":
                    return
                continue
            self.last = 0
            try:
                result = self.process(kind, args)
                self.done.emit(result, "", False)
            except Cancelled:
                self.done.emit(None, "", True)
            except Exception as e:
                self.done.emit(None, str(e) or type(e).__name__, self.cancel.is_set())

