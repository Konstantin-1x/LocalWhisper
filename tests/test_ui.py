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
        w.hardware(dict(cuda=False, count=0))
        self.assertFalse(w.install_cuda.isVisible())
        w.hardware(dict(cuda=True, count=1))
        self.assertTrue(w.device.model().item(0).isEnabled())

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
