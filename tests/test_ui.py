"""Offscreen Qt integration. This exercises the queue, never benchmarks a fake GPU."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from src.storage import History
from src.ui import MainWindow


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        history = History(self.root / "test.sqlite3")
        with (
            patch("src.ui.DATA", self.root),
            patch("src.ui.SETTINGS_DIR", self.root),
            patch("src.ui.History", return_value=history),
        ):
            self.win = MainWindow()
        self.addCleanup(self.win.close)
        self.win.show()
        QTest.qWait(50)

    def test_speaker_count_queue_and_merge(self):
        from PySide6.QtWidgets import QDialog, QListWidget, QMessageBox, QPushButton

        from scripts.verify_app import wait

        w = self.win
        self.assertTrue(w.speaker_options.isHidden())
        w.diarize.click()
        self.assertFalse(w.speaker_options.isHidden())
        self.assertEqual(w.speaker_count.currentData(), 0)
        w.speaker_count.setCurrentIndex(w.speaker_count.findData(-1))
        self.assertFalse(w.custom_count.isHidden())
        w.custom_count.setValue(8)
        w.denoise.setChecked(True)
        w.use_terms.setChecked(True)
        w.terms.setPlainText("айфон => iPhone\nWi-Fi")
        w.save_options()
        w.denoise.setChecked(False)
        w.speaker_count.setCurrentIndex(0)
        w.custom_count.setValue(7)
        w.restore_options()
        self.assertEqual(w.custom_count.value(), 8)
        path = self.root / "talk.wav"
        path.touch()
        w.add_files([str(path)])
        segments = [
            dict(start=i, end=i + 1, text=str(i), speaker=name, words=[])
            for i, name in enumerate("ABCB")
        ]
        with (
            patch("src.models.installed", return_value=True),
            patch(
                "src.transcription.Engine.run", return_value=dict(duration=4, batch=8, segments=segments)
            ) as run,
        ):
            w.start.click()
            wait(lambda: not w.active)
        self.assertEqual(run.call_args.args[1].speaker_count, 8)
        self.assertTrue(run.call_args.args[1].denoise)
        self.assertEqual(run.call_args.args[1].hotwords, "iPhone, Wi-Fi")
        self.assertIn("айфон => iPhone", run.call_args.args[1].aliases)
        self.assertEqual(w.history.get(w.last_key)["settings"]["speaker_count"], 8)
        w.open_result()
        editor = w.editor

        def choose():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QDialog):
                choices = dialog.findChild(QListWidget)
                for i in range(choices.count()):
                    choices.item(i).setSelected(True)
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "Объединить").click()

        QTimer.singleShot(30, choose)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            editor.merge_speakers()

        def names():
            return "".join(s["speaker"] for s in editor.model.segments)

        self.assertEqual(names(), "AAAA")
        editor.undo.click()
        self.assertEqual(names(), "ABCB")
        editor.redo.click()
        self.assertTrue(editor.save())
        self.assertEqual(
            [s["speaker"] for s in w.history.get(w.last_key)["result"]["segments"]], ["A"] * 4
        )

    def test_result_actions_and_reading(self):
        w = self.win
        self.assertTrue(w.output.isHidden())
        w.format.setCurrentIndex(1)
        self.assertFalse(w.output.isHidden())
        self.assertTrue(w.advanced.isHidden())
        key = w.history.save(
            "notes.wav",
            {"model": "tiny"},
            dict(duration=10, segments=[dict(start=0, end=2, text="Привет", speaker="Анна", words=[])]),
        )
        w.last_key = key
        w.copy_result()
        self.assertEqual(self.app.clipboard().text(), "Анна: Привет")
        with patch(
            "src.ui.QFileDialog.getSaveFileName",
            return_value=(str(self.root / "quick"), "TXT · Чистый текст (*.txt)"),
        ):
            w.export_result()
        self.assertIn("Привет", (self.root / "quick.txt").read_text("utf8"))
        self.assertEqual(w.stack.currentIndex(), 0)
        w.open_result()
        w.editor.read_mode.click()
        self.assertEqual(w.editor.reading.toPlainText(), "Анна: Привет")
        self.assertTrue(w.editor.reading.isReadOnly())
        w.editor.read_mode.click()
        self.assertTrue(w.editor.view.isVisible())
        from PySide6.QtCore import Qt

        w.editor.view.setFocus()
        QTest.keyClick(w.editor.view, Qt.Key_F, Qt.ControlModifier)
        self.assertTrue(w.editor.search.hasFocus())
        QTest.keyClick(w.editor.search, Qt.Key_H, Qt.ControlModifier)
        self.assertTrue(w.editor.replacement.hasFocus())
        QTest.keyClick(w.editor.replacement, Qt.Key_Space)
        self.assertEqual(w.editor.replacement.text(), " ")

    def test_missing_download_and_continue(self):
        w = self.win
        with (
            patch("src.models.installed", return_value=False),
            patch("src.ui.install_selected", return_value=0) as download,
        ):
            with patch.object(w, "confirm_download", return_value=True):
                self.assertTrue(w.ready(["tiny", "speaker"]))
                download.assert_called_once_with(["tiny", "speaker"], setup=False)

    def test_history_filter_and_draft(self):
        w = self.win
        key = w.history.save(
            "notes.wav",
            {"model": "tiny"},
            dict(duration=60, segments=[dict(text="Запись")]),
            state="partial",
        )
        w.history.save("second.wav", {"model": "tiny"}, dict(duration=5, segments=[]))
        w.show_page(2)
        self.assertTrue(w.resume_button.isHidden())
        w.history_search.setText("ЗАПИСЬ")
        from scripts.verify_app import wait

        wait(lambda: w.log.rowCount() == 1, 5)
        self.assertEqual(w.log.rowCount(), 1)
        self.assertTrue(w.resume_button.isVisible())
        with patch("src.ui.QInputDialog.getText", return_value=("Звонок", True)):
            w.rename_record()
        self.assertEqual(w.history.get(key)["title"], "Звонок")
        self.assertEqual(w.history.get(key)["path"], "notes.wav")

    def test_download_declined(self):
        w = self.win
        w.set_files(["sample.wav"])
        with (
            patch("src.models.installed", return_value=False),
            patch.object(w, "confirm_download", return_value=False),
            patch("src.ui.install_selected") as download,
        ):
            w.enqueue()
            download.assert_not_called()
            self.assertEqual(w.selected, ["sample.wav"])
            self.assertFalse(w.pending)

    def test_local_terms_and_check(self):
        w = self.win
        self.assertEqual(w.dictionary_terms(), "")
        w.use_terms.setChecked(True)
        w.terms.setPlainText("  Иван   Петров  \n\nИван Петров\nCUDA\ncuda")
        self.assertEqual(w.dictionary_terms(), "Иван Петров, CUDA")
        self.assertTrue(w.prefs.value("dictionary/enabled", type=bool))
        w.use_terms.setChecked(False)
        self.assertEqual(w.dictionary_terms(), "")
        with patch("src.updates.check", return_value=None):
            w.update_button.click()
            deadline = monotonic() + 5
            while w.active and monotonic() < deadline:
                QTest.qWait(10)
        self.assertEqual(w.update_status.text(), "Новых версий нет")

    def test_cuda_recovery(self):
        w = self.win
        w.prefs.setValue("device", "cuda:0")
        w.hardware(dict(cuda=False, count=1, missing=True))
        self.assertEqual(w.device.currentData(), "cpu")
        self.assertTrue(w.install_cuda.isVisible())
        w.save_options()
        self.assertEqual(w.prefs.value("device"), "cuda:0")
        w.hardware(dict(cuda=False, count=0))
        self.assertFalse(w.install_cuda.isVisible())
        w.hardware(dict(cuda=True, count=1))
        self.assertTrue(w.device.model().item(0).isEnabled())
        self.assertEqual(w.device.currentData(), "cuda:0")
        w.auto_batch.setChecked(True)
        w.device.setCurrentIndex(w.device.findData("cpu"))
        self.assertFalse(w.auto_batch.isEnabled())
        self.assertTrue(w.batch.isEnabled())
        self.assertTrue(w.cpu_warning.isVisible())
        w.cpu_warning.click()
        self.assertEqual(w.device.currentData(), "cuda:0")
        self.assertTrue(w.auto_batch.isEnabled())

    def test_pages_and_chart(self):
        win = self.win
        for page in (1, 2, 3, 5, 0, 4):
            win.nav[page].click()
            QTest.qWait(20)
            self.assertEqual(win.stack.currentIndex(), page)
        win.color.setCurrentIndex(1)
        win.bench.append(
            1, 1, dict(batch=4, speed=2.5, peak_mb=2000, beam=3, compute="float16", model="large-v3")
        )
        QTest.qWait(50)
        for chart in win.bench.charts:
            self.assertEqual(len(chart.points), 1)

    def test_results_fill_available_width(self):
        win = self.win
        win.show_page(4)
        if win.collapsed:
            win.toggle_menu()
        bench = win.bench
        for has_rows in (False, True):
            if has_rows:
                bench.restore_report(Path(__file__).resolve().parents[1] / "docs/results.json")
                self.assertEqual(bench.table.rowCount(), 48)
                self.assertEqual(bench.best["batch"], 8)
            for width, height in ((1084, 790), (1280, 720), (1920, 1080), (2560, 1440)):
                win.resize(width, height)
                QTest.qWait(60)
                self.assertEqual(bench.header.length(), bench.table.viewport().width())
                self.assertEqual(bench.table.horizontalScrollBar().maximum(), 0)
        bench.table.selectRow(8)
        self.assertIs(bench.charts[0].selected, bench.rows[8])
        invalid = self.root / "report.json"
        invalid.write_text('{"rows":[]}')
        with self.assertRaises(ValueError):
            bench.restore_report(invalid)
        self.assertEqual(len(bench.rows), 48)

    def test_navigation_all_sections_by_mouse(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QPushButton

        w = self.win
        for width in (1280, 900):
            w.resize(width, 720)
            QTest.qWait(50)
            for i, control in enumerate(
                (
                    w.preset,
                    w.tasks,
                    w.history_search,
                    w.models_page.grid,
                    w.bench.media,
                    w.color,
                    w.editor,
                )
            ):
                with self.subTest(width=width, page=i):
                    self.assertTrue(w.nav[i].isVisible())
                    QTest.mouseClick(w.nav[i], Qt.LeftButton)
                    QTest.qWait(30)
                    self.assertTrue(control.isVisible())
                    self.assertTrue(w.nav[i].isChecked())
            browse = next(b for b in w.editor.findChildren(QPushButton) if b.text() == "Открыть историю")
            QTest.mouseClick(browse, Qt.LeftButton)
            self.assertTrue(w.history_search.isVisible())

    def test_queue_open_without_prior_selection(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QPushButton

        from scripts.verify_app import wait

        w = self.win

        def click(widget):
            QTest.mouseClick(widget, Qt.LeftButton)

        paths = [self.root / f"{n}.wav" for n in range(2)]
        for path in paths:
            path.touch()

        def recognize(path, *args, **kwargs):
            return dict(
                duration=2,
                batch=2,
                language="ru",
                segments=[dict(start=0, end=1, text=Path(path).name, words=[])],
            )

        w.add_files(list(map(str, paths)))
        with (
            patch("src.models.installed", return_value=True),
            patch("src.transcription.Engine.run", side_effect=recognize),
        ):
            click(w.start)
            wait(lambda: not w.active, 10)
        click(w.nav[1])
        QTest.qWait(30)
        action = next(b for b in w.findChildren(QPushButton) if b.text() == "Открыть результат")
        click(action)
        self.assertEqual(w.stack.currentIndex(), 6)
        self.assertEqual(w.editor.model.segments[0]["text"], "1.wav")
        click(w.nav[1])
        QTest.mouseClick(
            w.tasks.viewport(), Qt.LeftButton, pos=w.tasks.visualItemRect(w.tasks.item(0, 0)).center()
        )
        click(action)
        self.assertEqual(w.editor.model.segments[0]["text"], "0.wav")

        click(w.nav[2])
        w.log.selectRow(1)
        from PySide6.QtWidgets import QMessageBox

        with patch("src.ui.QMessageBox.question", return_value=QMessageBox.Yes):
            click(next(b for b in w.history_actions.findChildren(QPushButton) if b.text() == "Удалить"))
        click(w.nav[1])
        self.assertFalse(action.isEnabled())
        self.assertEqual(w.tasks.item(0, 2).text(), "Удалено из истории")
        self.assertTrue(paths[0].exists())

    def test_queue_unfinished_cancelled_and_failed(self):
        from threading import Event

        from PySide6.QtCore import Qt

        from scripts.verify_app import wait

        w = self.win
        entered, release = Event(), Event()

        def fail(*args, **kwargs):
            entered.set()
            release.wait(5)
            raise RuntimeError("Ошибка декодирования")

        paths = [self.root / f"bad{i}.wav" for i in range(2)]
        for path in paths:
            path.touch()
        w.add_files(list(map(str, paths)))
        with (
            patch("src.models.installed", return_value=True),
            patch("src.transcription.Engine.run", side_effect=fail),
        ):
            QTest.mouseClick(w.start, Qt.LeftButton)
            wait(entered.is_set, 5)
            QTest.mouseClick(w.nav[1], Qt.LeftButton)
            try:
                for i in (0, 1):
                    QTest.mouseClick(
                        w.tasks.viewport(),
                        Qt.LeftButton,
                        pos=w.tasks.visualItemRect(w.tasks.item(i, 0)).center(),
                    )
                    self.assertFalse(w.open_queue.isEnabled())
                from PySide6.QtWidgets import QPushButton

                cancel = next(
                    b
                    for b in w.findChildren(QPushButton)
                    if b.text() == "Отменить выбранную" and b.isVisible()
                )
                QTest.mouseClick(cancel, Qt.LeftButton)
                self.assertEqual(w.tasks.item(1, 2).text(), "Отменено")
                self.assertFalse(w.open_queue.isEnabled())
            finally:
                release.set()
                wait(lambda: not w.active, 10)
        self.assertEqual(w.tasks.item(0, 2).text(), "Ошибка")
        w.tasks.selectRow(0)
        self.assertFalse(w.open_queue.isEnabled())

    def test_memory_error_names_failed_file_and_continues_queue(self):
        from PySide6.QtWidgets import QMessageBox

        from scripts.verify_app import wait

        w = self.win
        paths = [self.root / name for name in ("failed.wav", "next.wav")]
        for path in paths:
            path.touch()
        w.add_files([str(path) for path in paths])
        result = dict(duration=2, batch=1, segments=[dict(start=0, end=1, text="OK", words=[])])
        with (
            patch("src.models.installed", return_value=True),
            patch("src.transcription.Engine.run", side_effect=[MemoryError(), result]),
        ):
            w.start.click()
            wait(lambda: not w.active and not w.pending, 10)
        self.assertIsNone(w.queue_key(0))
        self.assertEqual(w.history.get(w.queue_key(1))["path"], str(paths[1]))
        (box,) = [b for b in w.findChildren(QMessageBox) if b.isVisible()]
        self.assertIn("failed.wav", box.text())
        self.assertNotIn("next.wav", box.text())
        self.assertIn("оперативной памяти", box.text())
        box.accept()

    def test_result_routes_in_ci(self):
        from PySide6.QtCore import Qt

        from scripts.verify_app import verify_result_routes, wait

        w = self.win
        path = self.root / "example.wav"
        path.touch()
        segments = [
            dict(start=0, end=1, text="Начало", words=[]),
            dict(start=1, end=2, text="Конец", words=[]),
        ]
        w.add_files([str(path)])
        self.assertFalse(w.open_queue.isEnabled())
        with (
            patch("src.models.installed", return_value=True),
            patch(
                "src.transcription.Engine.run",
                return_value=dict(duration=2, batch=2, language="ru", segments=segments),
            ),
        ):
            QTest.mouseClick(w.start, Qt.LeftButton)
            wait(lambda: not w.active, 10)
        report = {}
        verify_result_routes(w, path, segments, report)
        self.assertEqual(len(set(report["result_routes"])), 7)

    def test_batch_history_editor(self):
        win = self.win
        paths = [self.root / f"тест {i}.wav" for i in range(2)]
        for file in paths:
            file.touch()
        win.add_files(list(map(str, paths)))
        win.apply_preset(1)
        self.assertEqual(win.model.currentText(), "large-v3-turbo")

        def recognize(path, settings, progress, cancel, partial, **kwargs):
            progress(1, 2)
            partial(dict(start=0.2, text="Привет"))
            return dict(
                duration=2,
                batch=2,
                language="ru",
                segments=[dict(start=0.2, end=1, text="Привет", speaker="Иван", words=[])],
            )

        with (
            patch("src.models.installed", return_value=True),
            patch("src.transcription.Engine.run", side_effect=recognize),
        ):
            win.start.click()
            timeout = monotonic() + 10
            while win.active and monotonic() < timeout:
                QTest.qWait(20)
        self.assertIsNone(win.active)
        self.assertIn("Привет", win.preview.toPlainText())
        self.assertEqual(len(win.history.list()), 2)
        win.open_last.click()
        editor = win.editor
        self.assertEqual(win.stack.currentIndex(), 6)
        editor.search.setText("ивет")
        editor.find()
        self.assertEqual(editor.view.currentIndex().row(), 0)
        editor.view.edit(editor.model.index(0, 2))
        QTest.qWait(30)
        edit = editor.view.findChild(QPlainTextEdit)
        self.assertIsNotNone(edit)
        edit.setPlainText("Добрый день")
        editor.search.setFocus()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            loop = QEventLoop()
            QTimer.singleShot(30, loop.quit)
            loop.exec()
            if win.history.get(win.last_key)["result"]["segments"][0]["text"] == "Добрый день":
                break
        current = win.history.get(win.last_key)["result"]["segments"][0]
        self.assertEqual(current["text"], "Добрый день")
        with (
            patch("src.ui.editor.QInputDialog.getItem", return_value=("Иван", True)),
            patch("src.ui.editor.QInputDialog.getText", return_value=("Анна", True)),
        ):
            editor.change_name()
        win.show_page(2)
        self.assertEqual(win.history.get(win.last_key)["result"]["segments"][0]["speaker"], "Анна")
