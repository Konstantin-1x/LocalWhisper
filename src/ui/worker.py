"""Serialize CUDA, model installs and benchmark runs on a dedicated thread."""

import errno
import logging
import sqlite3
from dataclasses import asdict
from pathlib import Path
from queue import Empty, Queue
from threading import Event
from time import monotonic

from PySide6.QtCore import QThread, Signal

from src import gpu
from src.core import Cancelled
from src.exporters import FORMATS, export

from .widgets import EXTENSIONS


def resource_error(exc, device):
    from src.transcription import is_oom

    if (
        getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
        or getattr(exc, "errno", None) == errno.ENOSPC
        or getattr(exc, "winerror", None) in (39, 112)
    ):
        return "Недостаточно места на диске. Освободите место для истории и временных файлов."
    if is_oom(exc):
        if isinstance(exc, MemoryError) or device == "cpu" or "bad_alloc" in str(exc):
            return "Недостаточно оперативной памяти. Закройте лишние приложения или выберите меньшую модель."
        return "Недостаточно видеопамяти. Выберите меньшую модель или переключитесь на CPU."
    return ""


class Worker(QThread):
    phase = Signal(str)
    progress = Signal(object)
    done = Signal(object, str, bool)
    partial = Signal(object)

    def __init__(self, history):
        super().__init__()
        self.history = history
        self.jobs = Queue()
        self.cancel = Event()
        self.idle_minutes = 5
        self.engine = None

    def report(self, *args):
        now = monotonic()
        if len(args) == 3 or now - self.last > 0.1 or args[0] == args[1]:
            self.last = now
            self.progress.emit(args)

    def process(self, kind, args):
        if kind in ("updates", "upgrade"):
            from src import updates

            if kind == "updates":
                return updates.check()
            self.release()
            return updates.prepare(args[0], self.report, self.cancel)
        if kind == "cuda":
            import sys

            from src.core import RUNTIME_DIR, register_cuda
            from src.gpu.installer import install

            if not getattr(sys, "frozen", False):
                raise RuntimeError(
                    "Для запуска из исходников установите зависимости из requirements-lock.txt."
                )
            self.release()
            install(RUNTIME_DIR, self.report, self.cancel)
            register_cuda(RUNTIME_DIR)
            return gpu.runtime()
        if kind == "benchmark":
            self.release()
            from src.benchmark import run

            path, reference, options = args
            return run(path, reference, self.report, self.cancel, **options)
        if self.engine is None:
            from src.transcription import Engine

            self.engine = Engine()
        from src.audio import fingerprint

        path, settings, output, fmt, *resume = args
        source = fingerprint(path)
        key = resume[0] if resume else None
        previous = self.history.get(key)["result"] if key is not None else None
        if previous and previous.get("source") != source:
            raise ValueError("Исходная запись изменилась. Начните новую расшифровку.")
        if previous and previous.get("export"):
            output = previous["export"]["folder"]
            fmt = previous["export"]["format"]
        count = len(previous["segments"]) if previous else 0

        def checkpoint(data):
            nonlocal key, count
            if fingerprint(path) != source:
                raise ValueError("Исходная запись изменилась во время распознавания")
            meta = dict(data, source=source)
            if output:
                meta["export"] = {"folder": str(output), "format": fmt}
            key = self.history.save(path, asdict(settings), meta, key=key, state="partial", start=count)
            count = len(data["segments"])

        data = self.engine.run(
            path,
            settings,
            self.report,
            self.cancel,
            partial=self.partial.emit,
            checkpoint=checkpoint,
            resume=previous,
            phase=self.phase.emit,
        )
        if self.cancel.is_set():
            raise Cancelled()
        key = self.history.save(
            path, asdict(settings), data, key=key, start=0 if settings.diarize else count
        )
        target, warning = "", ""
        if output:
            try:
                destination = Path(output)
                if (
                    not destination.is_absolute()
                    or str(destination).startswith("\\\\")
                    or fmt not in FORMATS
                ):
                    raise ValueError("Проверьте папку и формат экспорта.")
                destination.mkdir(parents=True, exist_ok=True)
                stem, ext = Path(path).stem, FORMATS[fmt]
                dest = destination / f"{stem}.{ext}"
                number = 1
                while True:
                    try:
                        dest.touch(exist_ok=False)
                        break
                    except FileExistsError:
                        number += 1
                        dest = destination / f"{stem} ({number}).{ext}"
                try:
                    export(dest, fmt, data["segments"])
                except Exception:
                    dest.unlink(missing_ok=True)
                    raise
                target = str(dest)
            except Exception as exc:
                logging.exception("Automatic transcript export failed")
                reason = (
                    "Освободите место в папке экспорта."
                    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC
                    else str(exc)
                )
                warning = f"Текст сохранён в истории. Не удалось экспортировать файл. {reason}"
        return key, data["batch"], data["duration"], target, warning

    def release(self):
        if self.engine:
            self.engine.release()
            self.engine = None

    def run(self):
        while True:
            try:
                kind, args = self.jobs.get(timeout=max(1, self.idle_minutes * 60))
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
                logging.exception("Background job %s failed", kind)
                message = ""
                if kind == "transcribe":
                    message = resource_error(e, args[1].device)
                    if message:
                        self.release()
                self.done.emit(None, message or str(e) or type(e).__name__, self.cancel.is_set())


class Inspector(QThread):
    """Read file headers and detect the CUDA runtime outside the GUI thread."""

    history_rows = Signal(int, object, str)
    hardware = Signal(object)
    found = Signal(object)
    metadata = Signal(str, object, object)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.jobs = Queue()

    def stop(self):
        self.requestInterruption()
        self.jobs.put(None)
        self.wait()

    def run(self):
        try:
            self.hardware.emit(gpu.runtime())
        except Exception as exc:
            self.hardware.emit(dict(cuda=False, error=str(exc)))
        while not self.isInterruptionRequested():
            task = self.jobs.get()
            if task is None:
                return
            try:
                kind, path = task
                if kind == "search":
                    seq, history, query, offset = path
                    try:
                        rows = history.list(limit=101, offset=offset, query=query)
                        self.history_rows.emit(seq, rows, "")
                    except sqlite3.Error as exc:
                        self.history_rows.emit(seq, [], str(exc))
                elif kind == "folder":
                    paths = []
                    for file in Path(path).rglob("*"):
                        if self.isInterruptionRequested():
                            return
                        if file.suffix.lower()[1:] in EXTENSIONS and file.is_file():
                            paths.append(str(file))
                    if paths:
                        self.found.emit(sorted(paths))
                    else:
                        self.failed.emit("В папке нет поддерживаемых записей")
                else:
                    size = Path(path).stat().st_size
                    try:
                        import av

                        with av.open(path, options={"protocol_whitelist": "file"}) as file:
                            duration = file.duration / av.time_base if file.duration else None
                    except Exception:
                        duration = None
                    self.metadata.emit(path, size, duration)
            except OSError as exc:
                self.failed.emit(str(exc))
