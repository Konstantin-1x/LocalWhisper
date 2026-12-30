import os
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton

from src.storage import History
from src.ui.editor import Editor
from src.ui.editor_model import Transcript, seconds, stamp
from src.ui.editor_waveform import envelope


class EditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        history = History(home / "history.db")
        self.editor = Editor(history)
        self.addCleanup(self.editor.close)
        self.addCleanup(self.editor.shutdown)
        media = home / "two.wav"
        with wave.open(str(media), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", ""))
            file.writeframes(b"\0\0" * 16000 + b"\0\x40" * 16000)
        segments = [
            dict(
                start=0.0,
                end=1.0,
                text="Добрый день",
                speaker="Иван",
                words=[dict(word="Добрый", start=0, end=0.5), dict(word=" день", start=0.5, end=1)],
            ),
            dict(start=1.0, end=2.0, text="Второй день", speaker="Иван", words=[]),
        ]
        key = history.save(str(media), {"model": "small"}, {"segments": segments, "duration": 2.0})
        self.editor.resize(980, 570)
        self.editor.open(key)
        self.editor.show()
        QTest.qWait(20)

    def test_review_overlap_and_edit(self):
        from PySide6.QtCore import Qt

        ed = self.editor
        ed.model.patch("Перекрытие", {1: {"overlaps": [[1.25, 1.75]]}})
        ed.select(0)
        ed.next_overlap()
        assert ed.view.currentIndex().row() == 1 and ed.pending == 1250
        assert "Одновременная речь" in ed.model.index(1, 1).data(Qt.ToolTipRole)
        ed.model.split(1, 6, 1.5)
        assert ed.model.segments[2]["overlaps"] == [[1.5, 1.75]]
        ed.model.undo.undo()
        ed.model.retime(1, 1.8, 2, 2)
        assert not ed.model.segments[1]["overlaps"]
        ed.model.undo.undo()
        ed.model.merge(0)
        assert ed.model.segments[0]["overlaps"] == [[1.25, 1.75]]

    def test_busy_database_keeps_event_loop_alive_and_saves(self):
        import sqlite3
        from contextlib import closing

        ed = self.editor
        ed.model.patch("Правка", {0: {"text": "Исправлено"}})
        ticks = []
        with closing(sqlite3.connect(ed.history.database)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            poll = QTimer(interval=20)
            poll.timeout.connect(lambda: ticks.append(True))
            poll.start()
            QTimer.singleShot(180, lock.rollback)
            self.assertTrue(ed.save())
            poll.stop()
        self.assertGreaterEqual(len(ticks), 2)
        self.assertEqual(ed.history.get(ed.key)["result"]["segments"][0]["text"], "Исправлено")

    def test_failed_save_can_be_retried(self):
        from unittest.mock import patch

        ed = self.editor
        ed.model.patch("Правка", {0: {"text": "Исправлено"}})
        with (
            patch.object(ed.history, "update", side_effect=OSError("disk full")),
            patch("src.ui.editor.QMessageBox.warning"),
        ):
            self.assertFalse(ed.save())
        self.assertTrue(ed.dirty)
        self.assertTrue(ed.save())
        self.assertEqual(ed.history.get(ed.key)["result"]["segments"][0]["text"], "Исправлено")

    def test_undo_time_replace_autosave(self):
        editor = self.editor
        editor.model.retime(1, 1.25, 1.99, 2)
        editor.jump(1100)
        self.assertEqual(editor.model.active, -1)
        editor.click(editor.model.index(1, 2))
        self.assertEqual(editor.wave.position, 1250)
        self.assertEqual(editor.model.active, 1)
        editor.search.setText("ДЕНЬ")
        editor.replacement.setText("вечер")
        editor.replace_all()
        self.assertEqual(editor.model.segments[0]["text"], "Добрый вечер")
        editor.undo.click()
        self.assertEqual(editor.model.segments[0]["text"], "Добрый день")
        editor.redo.click()
        loop = QEventLoop()
        poll = QTimer(interval=25)
        poll.timeout.connect(lambda: loop.quit() if not editor.dirty and editor.job is None else None)
        poll.start()
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        poll.stop()
        self.assertEqual(editor.status.text(), "Сохранено")
        saved = editor.history.get(editor.key)["result"]["segments"]
        self.assertEqual(saved[1]["text"], "Второй вечер")
        self.assertEqual(saved[1]["start"], 1.25)
        self.assertEqual(editor.model.segments, saved)

    def test_dialog_split_merge(self):
        editor = self.editor

        def accept():
            dialog = QApplication.activeModalWidget()
            for b in dialog.findChildren(QPushButton):
                if b.isDefault():
                    b.click()
                    break
            if dialog.isVisible():
                dialog.reject()

        QTimer.singleShot(30, accept)
        editor.divide.click()
        self.assertEqual(editor.model.rowCount(), 3)
        self.assertEqual(editor.model.segments[1]["text"], "день")
        editor.select(0)
        editor.join.click()
        self.assertEqual(editor.model.rowCount(), 2)
        self.assertEqual(len(editor.model.segments[0]["words"]), 2)
        editor.undo.click()
        self.assertEqual(editor.model.rowCount(), 3)
        editor.undo.click()
        self.assertEqual(editor.model.segments[0]["text"], "Добрый день")
        self.assertTrue(editor.save())

    def test_background_wave_and_edit(self):
        editor = self.editor
        editor.wave.pool.waitForDone()
        QTest.qWait(30)
        self.assertEqual(len(editor.wave.values), 100)
        self.assertEqual(editor.wave.values[0], 0)
        self.assertEqual(editor.wave.values[-1], 0.5)
        editor.view.edit(editor.model.index(0, 2))
        QTest.qWait(20)
        text = editor.view.findChild(QPlainTextEdit)
        text.setPlainText("В процессе")
        editor.set_position(1500)
        self.assertEqual(text.toPlainText(), "В процессе")
        editor.search.setFocus()
        QTest.qWait(25)
        self.assertTrue(editor.save())
        self.assertEqual(editor.history.get(editor.key)["result"]["segments"][0]["text"], "В процессе")

    def test_long_recording_and_invalid_boundaries(self):
        model = Transcript([dict(start=i, end=i + 1, text="да") for i in range(100000)])
        self.assertEqual(model.at(90000.2), 90000)
        self.assertEqual(seconds(stamp(90000.123)), 90000.123)
        with self.assertRaises(ValueError):
            model.retime(4, 7, 8, 100000)
        with self.assertRaises(ValueError):
            model.split(4, 0, 4.1)
        model.setData(model.index(99999, 2), "нет")
        self.assertEqual(len(model.undo.command(0).changes), 1)

    def test_paused_seek_and_silence(self):
        ed = self.editor
        rows = [dict(start=i, end=i + 0.5, text=str(i)) for i in range(100)]
        ed.open(ed.history.save("missing.wav", {"model": "small"}, {"segments": rows, "duration": 100}))
        ed.wave.seek.emit(81200)
        self.assertEqual(ed.view.currentIndex().row(), 81)
        self.assertTrue(
            ed.view.viewport().rect().contains(ed.view.visualRect(ed.view.currentIndex()).center())
        )
        ed.skip(-5000)
        self.assertEqual(ed.view.currentIndex().row(), 76)
        ed.jump(30900)
        self.assertEqual(ed.model.active, -1)
        self.assertEqual(ed.view.currentIndex().row(), 31)
        ed.follow.setChecked(False)
        ed.jump(90000)
        self.assertEqual(ed.view.currentIndex().row(), 31)
        ed.follow.setChecked(True)
        self.assertEqual(ed.view.currentIndex().row(), 90)

    def test_zoom_pan_and_dynamic_range(self):
        import numpy as np

        wave = self.editor.wave
        wave.duration = 100000
        wave.scale(4)
        self.assertTrue(wave.scroll.isVisible())
        wave.scroll.setValue(40000)
        wave.set_position(2000)
        self.assertEqual(wave.left, 40000)
        wave.set_position(8000, seek=True)
        self.assertLessEqual(wave.left, 8000)
        wave.pan(999999)
        self.assertEqual(wave.left, 75000)
        wave.scale(0.25)
        self.assertTrue(wave.scroll.isHidden())
        values = np.tile(np.repeat([0.01, 0.12, 0.3], 100), 10)
        values[::100] = 1
        bars = envelope(values, 0, len(values), 30)
        self.assertLess(bars[0], 0.1)
        self.assertGreater(bars[2], 0.9)

    def test_popup_alignment(self):
        speed = self.editor.speed
        for index in (0, 2, 5, 6):
            speed.setCurrentIndex(index)
            speed.showPopup()
            self.app.processEvents()
            view = speed.view()
            item = view.visualRect(speed.model().index(index, 0))
            y = view.viewport().mapToGlobal(item.center()).y()
            speed.hidePopup()
            self.assertLessEqual(abs(y - speed.mapToGlobal(speed.rect().center()).y()), 2)
