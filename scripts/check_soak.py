"""Exercise the same Qt process and CUDA engine over multiple wall-clock hours."""

import argparse
import json
import os
import tempfile
import time
from pathlib import Path


def run(seconds, interval):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from scripts.check_long_queue import memory
    from scripts.verify_app import wait
    from src.core import set_model_root
    from src.ui import MainWindow

    set_model_root("data/models")
    app = QApplication([])
    w = MainWindow()
    w.show()
    try:
        wait(lambda: w.cuda_ready is not None)
        assert w.cuda_ready
        w.apply_preset(1)
        w.select_model("large-v3-turbo")
        w.format.setCurrentIndex(0)
        start = previous = time.monotonic()
        gap = 0

        def tick():
            nonlocal gap, previous
            now = time.monotonic()
            gap = max(gap, now - previous)
            previous = now

        timer = QTimer(interval=50)
        timer.timeout.connect(tick)
        timer.start()
        keys = set()
        while True:
            launched = time.monotonic()
            w.enqueue_single(str(Path("data/sample.wav").resolve()))
            assert w.active == "transcribe"
            wait(lambda: not w.active, 180)
            key = w.last_key
            assert key and key not in keys and w.history.get(key)["result"]["segments"]
            keys.add(key)
            elapsed = time.monotonic() - start
            print(
                json.dumps(dict(seconds=elapsed, jobs=len(keys), memory=memory(), gap=gap)), flush=True
            )
            if elapsed >= seconds:
                break
            due = min(start + seconds, launched + interval)
            wait(lambda: time.monotonic() >= due, interval + 5)
        timer.stop()
        print("PASS", flush=True)
    finally:
        w.worker.cancel.set()
        wait(lambda: not w.active, 120)
        w.close()
        app.processEvents()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=7200)
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()
    if args.seconds < 1 or args.interval < 1:
        parser.error("Use positive durations")
    with tempfile.TemporaryDirectory(dir="build") as tmp:
        os.environ.update(LOCALWHISPER_HOME=str(Path(tmp).resolve()), QT_QPA_PLATFORM="offscreen")
        run(args.seconds, args.interval)
