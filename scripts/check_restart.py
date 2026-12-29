"""Run recognition, stop the isolated process after a durable checkpoint, then resume via Qt."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import wave
from contextlib import closing
from pathlib import Path


def child(folder, resume):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from scripts.verify_app import wait
    from src.core import set_model_root
    from src.models import installed
    from src.ui import MainWindow

    set_model_root("data/models")
    if not installed("large-v3-turbo"):
        raise RuntimeError("Install large-v3-turbo in data/models before this offline test")
    app = QApplication([])
    w = MainWindow()
    w.show()
    try:
        wait(lambda: w.cuda_ready is not None)
        assert w.cuda_ready, "Requires CUDA"
        if resume:
            QTest.mouseClick(w.nav[2], Qt.LeftButton)
            assert w.resume_button.isVisible() and w.resume_button.isEnabled()
            QTest.mouseClick(w.resume_button, Qt.LeftButton)
        else:
            w.apply_preset(1)
            w.format.setCurrentIndex(1)
            w.output.setText(str(folder))
            w.add_files([str(folder / "long.wav")])
            QTest.mouseClick(w.start, Qt.LeftButton)
        assert w.active == "transcribe"
        wait(lambda: not w.active, 600)
        assert resume and w.last_key, w.state.text()
        QTest.mouseClick(w.open_queue, Qt.LeftButton)
        assert w.editor.view.isVisible() and w.editor.key == w.last_key
    finally:
        if not w.active:
            w.close()
            app.processEvents()


def main(hours=0):
    Path("build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir="build") as tmp:
        folder = Path(tmp).resolve()
        with wave.open("data/sample.wav") as src, wave.open(str(folder / "long.wav"), "wb") as out:
            out.setparams(src.getparams())
            clip = src.readframes(src.getnframes())
            repeats = 40
            if hours:
                from math import ceil

                repeats = ceil(hours * 3600 * src.getframerate() / src.getnframes())
            for _ in range(repeats):
                out.writeframes(clip)
            duration = out.getnframes() / out.getframerate()
        env = dict(os.environ, LOCALWHISPER_HOME=str(folder), QT_QPA_PLATFORM="offscreen")
        cmd = [sys.executable, "-m", "scripts.check_restart"]
        db = folder / "database/history.sqlite3"
        proc = subprocess.Popen([*cmd, "start"], env=env)
        try:
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError("Exited before checkpoint")
                time.sleep(0.1)
                if not db.exists():
                    continue
                with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
                    if (
                        con.execute("SELECT name FROM sqlite_master WHERE name='jobs'").fetchone()
                        and con.execute("SELECT 1 FROM jobs WHERE state='partial'").fetchone()
                    ):
                        break
            else:
                raise TimeoutError("No checkpoint")
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        from src.storage import History

        history = History(db)
        (row,) = history.list()
        key = row["id"]
        saved = history.get(key)["result"]
        prefix = saved["segments"]
        assert row["state"] == "partial" and prefix and 0 < saved["duration"] < duration
        print("Checkpoint", saved["duration"], len(prefix), flush=True)
        subprocess.run([*cmd, "resume"], env=env, check=True, timeout=630)
        (row,) = history.list()
        final = history.get(key)["result"]
        assert row["id"] == key and row["state"] == "done"
        assert abs(final["duration"] - duration) < 0.01
        assert final["segments"][: len(prefix)] == prefix
        suffix = final["segments"][len(prefix) :]
        assert suffix and suffix[0]["start"] >= saved["duration"] - 0.01
        assert (folder / "long.txt").stat().st_size > 0
        print(json.dumps(dict(duration=duration, segments=len(final["segments"]), resumed=True)))


if __name__ == "__main__":
    if sys.argv[1:2] not in (["start"], ["resume"]):
        import argparse

        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--hours", type=int, choices=(2, 4), default=0)
        main(parser.parse_args().hours)
    else:
        folder = Path(os.environ["LOCALWHISPER_HOME"]).resolve()
        if (
            sys.argv[1] not in ("start", "resume")
            or folder.parent != Path("build").resolve()
            or not (folder / "long.wav").exists()
        ):
            raise SystemExit("Use python -m scripts.check_restart without arguments")
        child(folder, sys.argv[1] == "resume")
