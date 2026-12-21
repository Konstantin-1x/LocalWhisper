"""Real local GPU + Qt queue. Run from project root after install.ps1 -Both."""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from src.core import LEGACY as DATA
from src.exporters import FORMATS, export
from src.storage import History
from src.ui import MainWindow


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("Network access forbidden in desktop test")


def main():
    sys.addaudithook(offline)
    app = QApplication([])
    for font in ("segoeui", "seguisb", "segoeuib", "seguisym"):
        QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{font}.ttf")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        history = History(root / "check.sqlite3")
        with (
            patch("src.ui.DATA", root),
            patch("src.ui.SETTINGS_DIR", root),
            patch("src.ui.History", return_value=history),
        ):
            win = MainWindow()
        win.show()
        win.apply_preset(2)
        win.words.setChecked(True)
        win.add_files([str(DATA / "sample.wav"), str(DATA / "control.wav")])
        stamps = [monotonic()]
        timer = QTimer(interval=100)
        timer.timeout.connect(lambda: stamps.append(monotonic()))
        timer.start()
        loop = QEventLoop()
        win.start.click()

        def finished():
            if not win.active:
                loop.quit()

        poll = QTimer(interval=200)
        poll.timeout.connect(finished)
        poll.start()
        QTimer.singleShot(180000, loop.quit)
        loop.exec()
        try:
            assert not win.active and len(history.list()) == 2, history.list()
            win.open_last.click()
            app.processEvents()
            assert win.stack.currentIndex() == 6
            result = history.get(win.last_key)["result"]
            assert result["segments"][0]["words"]
            for i, (name, ext) in enumerate(FORMATS.items()):
                file = root / f"{i}.{ext}"
                export(file, name, result["segments"])
                assert file.stat().st_size
            win.grab().save(str(DATA / "editor.png"))
            report = dict(
                jobs=2,
                formats=len(FORMATS),
                duration=result["duration"],
                timer_ticks=len(stamps) - 1,
                max_tick_gap=max(b - a for a, b in zip(stamps, stamps[1:])),
            )
            print(report)
            (DATA / "desktop-check.json").write_text(json.dumps(report, indent=2))
        finally:
            win.close()


if __name__ == "__main__":
    main()
