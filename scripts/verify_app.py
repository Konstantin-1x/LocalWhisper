"""Opt-in packaged smoke test with no downloads unless explicitly requested."""

import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from src.core import DATA, VERSION
from src.gpu import runtime


def wait(test, seconds=90):
    deadline = time.monotonic() + seconds
    while not test():
        if time.monotonic() > deadline:
            raise TimeoutError("Qt worker timed out")
        loop = QEventLoop()
        QTimer.singleShot(50, loop.quit)
        loop.exec()


def verify(w):
    from src.exporters import FORMATS, export
    from src.models import installed
    from src.ui.wizard import Wizard

    report = {"version": VERSION, "frozen": getattr(sys, "frozen", False)}
    out = DATA / "logs"

    def save():
        (out / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")

    def grab(name):
        QTest.qWait(180)
        if not w.grab().save(str(out / (name + ".png"))):
            raise OSError(name)

    try:
        w.show()
        report["runtime"] = runtime()
        save()
        if "--check-cuda-install" in sys.argv:
            from PySide6.QtWidgets import QMessageBox

            wait(lambda: w.cuda_ready is not None)
            assert w.install_cuda.isVisible() and not w.cuda_ready

            def confirm():
                dialog = QApplication.activeModalWidget()
                if isinstance(dialog, QMessageBox):
                    dialog.button(QMessageBox.Yes).click()

            QTimer.singleShot(100, confirm)
            w.install_cuda.click()
            wait(lambda: not w.active, 180)
            assert w.cuda_ready and w.device.currentData() == "cuda:0"
            report["restored"] = runtime()
            save()
        wizard = Wizard(w)
        wizard.show()
        wait(lambda: wizard.recommended is not None)
        QTest.qWait(100)
        wizard.grab().save(str(out / "wizard.png"))
        if "--download-tiny" in sys.argv:
            wizard.model.setCurrentIndex(wizard.model.findData("tiny"))
            wizard.action.click()
            wait(lambda: wizard.job is None, 1200)
            if not wizard.selected_model:
                raise RuntimeError(wizard.status.text())
            report["download"] = wizard.selected_model
        else:
            wizard.reject()
        save()
        w.color.setCurrentIndex(1)
        if "--media" in sys.argv:

            def block_network(event, args):
                if event in ("socket.connect", "socket.getaddrinfo"):
                    raise RuntimeError("Network access forbidden while transcribing")

            sys.addaudithook(block_network)
            path = Path(sys.argv[sys.argv.index("--media") + 1]).resolve(strict=True)
            name = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "tiny"
            if not installed(name):
                raise FileNotFoundError(name)
            w.select_model(name)
            if "--cpu" in sys.argv:
                w.device.setCurrentIndex(w.device.findData("cpu"))
            w.words.setChecked(True)
            w.diarize.setChecked("--speakers" in sys.argv)
            w.format.setCurrentIndex(0)
            w.add_files([str(path)])
            wait(lambda: bool(w.selected))
            start = time.monotonic()
            w.start.click()
            wait(lambda: not w.active, 1200)
            if not w.last_key:
                raise RuntimeError(w.state.text())
            w.open_last.click()
            result = w.history.get(w.last_key)["result"]
            segments = result["segments"]
            assert segments and any(s.get("words") for s in segments)
            if "--speakers" in sys.argv:
                assert any(s.get("speaker") for s in segments)
            for i, (fmt, ext) in enumerate(FORMATS.items()):
                export(DATA / "temp" / f"check-{i}.{ext}", fmt, segments)
            report.update(
                model=name,
                segments=len(segments),
                exports=len(FORMATS),
                duration=result["duration"],
                elapsed=time.monotonic() - start,
                offline_guard=True,
            )
            save()
        if "--report" in sys.argv:
            w.bench.restore_report(Path(sys.argv[sys.argv.index("--report") + 1]))
        sizes = (
            [(1084, 790), (1280, 720), (1920, 1080), (2560, 1440)]
            if "--screens" in sys.argv
            else [(1280, 720)]
        )
        for width, height in sizes:
            w.resize(width, height)
            for page, name in enumerate(
                ["home", "queue", "history", "models", "benchmark", "settings", "editor"]
            ):
                w.show_page(page)
                grab(f"{width}-{name}")
            w.show_page(0)
            w.color.setCurrentIndex(0)
            grab(f"{width}-light")
            w.color.setCurrentIndex(1)
        report.update(ok=True, dpr=w.devicePixelRatioF(), sizes=sizes)
        return 0
    except Exception as exc:
        import traceback

        report.update(ok=False, error=str(exc), trace=traceback.format_exc())
        return 1
    finally:
        save()
        w.close()
        QApplication.processEvents()
