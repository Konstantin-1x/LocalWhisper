"""Offline Windows stress test with the real Qt queue and an isolated profile."""

import argparse
import ctypes
import json
import os
import tempfile
import time
import wave
from pathlib import Path


def memory():
    from src.gpu import snapshot

    class Counters(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
            (name, ctypes.c_size_t) for name in ("peak", "rss", "pp", "p", "np", "n", "swap", "maxswap")
        ]

    info = Counters()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(-1), ctypes.byref(info), ctypes.sizeof(info)
    ):
        raise ctypes.WinError()
    return round(info.rss / 2**20), round(info.peak / 2**20), snapshot()["used"]


def check(folder, repeats):
    from PySide6.QtCore import QEventLoop, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from scripts.verify_app import wait
    from src.core import set_model_root
    from src.models import installed
    from src.ui import MainWindow

    set_model_root("data/models")
    assert installed("large-v3-turbo")
    files = {}
    with wave.open("data/sample.wav") as src:
        clip = src.readframes(src.getnframes())
        for i, seconds in enumerate([7200] + [1260] * repeats):
            path = folder / f"queue-{i}.wav"
            with wave.open(str(path), "wb") as out:
                out.setparams(src.getparams())
                while out.getnframes() < seconds * src.getframerate():
                    out.writeframes(clip)
                files[str(path)] = out.getnframes() / src.getframerate()
    app = QApplication([])
    w = MainWindow()
    w.show()
    try:
        wait(lambda: w.cuda_ready is not None)
        assert w.cuda_ready
        w.apply_preset(1)
        w.select_model("large-v3-turbo")
        w.auto_batch.setChecked(False)
        w.beam.setValue(1)
        w.format.setCurrentIndex(1)
        w.output.setText(str(folder))
        w.add_files(list(files))
        assert w.device.currentData() == "cuda:0"
        samples = []

        def finished(result, error, cancelled):
            samples.append(memory())
            print("Job", len(samples), "RSS, peak RSS, device MiB", samples[-1], flush=True)

        w.worker.done.connect(finished)
        print("seconds", files, "batch", w.batch.currentData(), "baseline MiB", memory(), flush=True)
        start = time.monotonic()
        last_tick = start
        longest_gap = 0.0

        def heartbeat():
            nonlocal last_tick, longest_gap
            now = time.monotonic()
            longest_gap = max(longest_gap, now - last_tick)
            last_tick = now

        timer = QTimer(interval=50)
        timer.timeout.connect(heartbeat)
        timer.start()
        QTest.mouseClick(w.start, Qt.LeftButton)
        assert w.active == "transcribe"
        peak = 0
        last = -30
        while w.active or w.pending:
            loop = QEventLoop()
            QTimer.singleShot(500, loop.quit)
            loop.exec()
            elapsed = time.monotonic() - start
            sample = memory()
            peak = max(peak, sample[2])
            if elapsed - last >= 30:
                print(round(elapsed), w.index, round(w.elapsed_media), sample, flush=True)
                last = elapsed
            if elapsed > 3600:
                raise TimeoutError("Queue did not finish")
        timer.stop()
        print("Longest Qt timer gap (50 ms interval), ms", round(longest_gap * 1000), flush=True)
        assert len(samples) == len(w.history.list()) == len(files)
        for i, (path, duration) in enumerate(files.items()):
            key = w.queue_key(i)
            assert key, w.tasks.item(i, 2).toolTip()
            row = w.history.get(key)
            result = row["result"]
            assert row["path"] == path and not w.history.incomplete(key)
            assert abs(result["duration"] - duration) < 0.01
            assert result["segments"] and Path(path).with_suffix(".txt").stat().st_size
            print(i, len(result["segments"]), result["duration"], flush=True)
        w.worker.jobs.put(("release", ()))
        wait(lambda: w.worker.engine is None)
        QTest.qWait(1500)
        print(
            json.dumps(dict(seconds=elapsed, peak_device_mib=peak, after_release=memory(), jobs=samples))
        )
    finally:
        w.worker.cancel.set()
        w.pending.clear()
        wait(lambda: not w.active, 120)
        w.close()
        app.processEvents()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, choices=range(2, 13), default=2)
    args = parser.parse_args()
    Path("build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir="build") as tmp:
        profile = Path(tmp).resolve()
        os.environ.update(LOCALWHISPER_HOME=str(profile), QT_QPA_PLATFORM="offscreen")
        check(profile, args.repeats)
