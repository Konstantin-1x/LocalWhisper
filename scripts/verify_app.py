"""Opt-in packaged smoke test with no downloads unless explicitly requested."""

import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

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


def verify_result_routes(w, path, segments, report):
    """Exercise the same controls as users, then inspect the visible editor."""
    key = w.last_key
    passed = report["result_routes"] = []

    def click(widget):
        QTest.qWait(35)
        assert widget.isVisible() and widget.isEnabled(), widget.text()
        QTest.mouseClick(widget, Qt.LeftButton)
        QTest.qWait(35)

    def check(route):
        QTest.qWait(50)
        view = w.editor.view
        assert view.isVisible() and w.editor.key == key, route
        assert view.model().rowCount() == len(segments), route
        for i in {0, len(segments) - 1}:
            assert view.model().index(i, 2).data() == segments[i]["text"], route
        passed.append(route)

    def double(table):
        pos = table.visualItemRect(table.item(0, 0)).center()
        assert table.viewport().rect().contains(pos)
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=pos)
        QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=pos)

    click(w.open_last)
    check("home")
    click(w.nav[1])
    click(w.open_queue)
    check("queue-button")
    click(w.nav[1])
    double(w.tasks)
    check("queue-double-click")
    click(w.nav[2])
    click(next(b for b in w.history_actions.findChildren(QPushButton) if b.text() == "Открыть"))
    check("history-button")
    click(w.nav[2])
    double(w.log)
    check("history-double-click")
    click(w.nav[2])

    def choose_open():
        menu = QApplication.activePopupWidget()
        if menu:
            for action in menu.actions():
                if action.text() == "Открыть":
                    QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
                    return
            menu.close()

    viewport = w.log.viewport()
    pos = w.log.visualItemRect(w.log.item(0, 0)).center()
    guard = QTimer()
    guard.setSingleShot(True)
    guard.timeout.connect(
        lambda: QApplication.activePopupWidget() and QApplication.activePopupWidget().close()
    )
    guard.start(3000)
    QTimer.singleShot(80, choose_open)
    QApplication.sendEvent(
        viewport, QContextMenuEvent(QContextMenuEvent.Mouse, pos, viewport.mapToGlobal(pos))
    )
    guard.stop()
    check("history-menu")
    click(w.nav[0])
    w.add_files([str(path)])
    QTest.qWait(50)
    QTest.mouseClick(
        w.files.viewport(), Qt.LeftButton, pos=w.files.visualItemRect(w.files.item(0, 0)).center()
    )
    click(w.remove)
    double(w.recent)
    check("recent-double-click")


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
            if "--speaker-count" in sys.argv:
                count = int(sys.argv[sys.argv.index("--speaker-count") + 1])
                if not w.diarize.isChecked() or not 1 <= count <= 32:
                    raise ValueError("Use --speakers --speaker-count 1..32")
                index = w.speaker_count.findData(count)
                w.speaker_count.setCurrentIndex(index if index >= 0 else w.speaker_count.findData(-1))
                w.custom_count.setValue(count)
            w.format.setCurrentIndex(0)
            w.add_files([str(path)])
            wait(lambda: bool(w.selected))
            start = time.monotonic()
            QTest.mouseClick(w.start, Qt.LeftButton)
            wait(lambda: not w.active, 1200)
            if not w.last_key:
                raise RuntimeError(w.state.text())
            elapsed = time.monotonic() - start
            result = w.history.get(w.last_key)["result"]
            segments = result["segments"]
            assert segments and any(s.get("words") for s in segments)
            if "--speakers" in sys.argv:
                assert any(s.get("speaker") for s in segments)
                report["speakers"] = len({s["speaker"] for s in segments if s.get("speaker")})
                if "--speaker-count" in sys.argv:
                    assert w.history.get(w.last_key)["settings"]["speaker_count"] == count
                    assert report["speakers"] <= count
            for i, (fmt, ext) in enumerate(FORMATS.items()):
                export(DATA / "temp" / f"check-{i}.{ext}", fmt, segments)
            report.update(
                model=name,
                segments=len(segments),
                exports=len(FORMATS),
                duration=result["duration"],
                elapsed=elapsed,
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
        if "--media" in sys.argv:
            verify_result_routes(w, path, segments, report)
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
