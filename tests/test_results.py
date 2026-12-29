import csv
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from src.core import Cancelled
from src.diarization import _label, download
from src.exporters import FORMATS, export
from src.storage import History


class ResultsTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.segments = [dict(start=75.5, end=78.0, text="Привет, мир!", speaker="Олег", words=[])]

    def test_history_across_threads_and_restarts(self):
        file = self.root / "история.sqlite3"
        history = History(file)
        settings = {"model": "large-v3", "language": None}
        result = {"segments": self.segments, "duration": 90, "batch": 4}
        with ThreadPoolExecutor(1) as pool:
            key = pool.submit(history.save, "file's.mov", settings, result).result()
        second = history.save("file's.mov", settings, result)
        self.assertEqual([row["id"] for row in history.list()], [second, key])
        self.segments[0]["speaker"] = "Анна"
        history.update(key, self.segments)
        new = History(file)
        self.assertEqual(new.get(key), dict(path="file's.mov", settings=settings, result=result))
        self.assertEqual(new.get(second)["result"]["segments"][0]["speaker"], "Олег")
        history.delete(key)
        with self.assertRaises(KeyError):
            new.get(key)

    def test_export(self):
        from docx import Document

        for fmt, ext in FORMATS.items():
            with self.subTest(format=fmt):
                dest = self.root / f"тест.{ext}"
                export(dest, fmt, self.segments)
                if ext == "pdf":
                    data = dest.read_bytes()
                    self.assertTrue(data.startswith(b"%PDF-"))
                    self.assertTrue(data.rstrip().endswith(b"%%EOF"))
                    continue
                if ext == "docx":
                    text = Document(dest).paragraphs[-1].text
                    self.assertIn("Олег: Привет, мир!", text)
                    continue
                value = dest.read_text(encoding="utf-8-sig")
                self.assertIn("Привет, мир!", value)
                if ext == "txt":
                    if "Чистый" in fmt:
                        self.assertEqual(value, "Привет, мир!\n")
                    else:
                        self.assertEqual(value, "[00:01:15] Олег: Привет, мир!\n")
                if ext == "srt":
                    self.assertTrue(value.startswith("1\n00:01:15,500 --> 00:01:18,000\n"))
                if ext == "vtt":
                    self.assertTrue(value.startswith("WEBVTT\n\n00:01:15.500 --> 00:01:18.000\n"))
                if ext == "json":
                    self.assertEqual(json.loads(value), self.segments)
                if ext == "csv":
                    self.assertEqual(list(csv.reader(value.splitlines()))[1][-1], "Привет, мир!")

    def test_csv_blocks_formulas(self):
        dest = self.root / "transcript.csv"
        self.segments[0]["text"] = " =1+1"
        self.segments[0]["speaker"] = "@speaker"
        export(dest, "CSV", self.segments)
        with dest.open(encoding="utf-8-sig") as file:
            self.assertEqual(list(csv.reader(file))[1][2:], ["'@speaker", "' =1+1"])

    def test_failed_export_keeps_existing_file(self):
        dest = self.root / "transcript.json"
        dest.write_bytes(b"previous")
        with self.assertRaises(TypeError):
            export(dest, "JSON", [object()])
        self.assertEqual(dest.read_bytes(), b"previous")
        self.assertEqual(list(self.root.iterdir()), [dest])

    def test_split_speaker_change_and_gap(self):
        turns = [
            SimpleNamespace(start=0, end=1, speaker=8),
            SimpleNamespace(start=2, end=3, speaker=4),
            SimpleNamespace(start=5, end=6, speaker=8),
        ]
        words = [dict(start=0, end=1, word=" Да."), dict(start=2, end=3, word=" Нет.")]
        segments = [
            dict(start=0, end=3, text="Да. Нет.", words=words),
            dict(start=4.8, end=4.9, text="Снова."),
        ]
        _label(segments, turns)
        self.assertEqual([s["speaker"] for s in segments], ["Спикер 1", "Спикер 2", "Спикер 1"])
        self.assertEqual([s["text"] for s in segments], ["Да.", "Нет.", "Снова."])
        self.assertEqual(segments[1]["words"], [words[1]])

    def test_cancel_before_network(self):
        cancel = Event()
        cancel.set()
        with (
            patch("src.diarization.speaker_root", return_value=self.root),
            patch("src.diarization.find_spec"),
            patch("src.diarization.urlopen") as request,
        ):
            with self.assertRaises(Cancelled):
                download(None, cancel)
            request.assert_not_called()
            self.assertFalse(list(self.root.iterdir()))

    def test_single_voice_skips_speaker_model_and_rejects_invalid_counts(self):
        from src.diarization import assign

        with patch("src.diarization.installed") as installed:
            assign("unused", self.segments, Event(), speaker_count=1)
            self.assertEqual(self.segments[0]["speaker"], "Спикер 1")
            for value in (-1, 33, True, "2"):
                with self.assertRaises(ValueError):
                    assign("unused", self.segments, Event(), speaker_count=value)
            installed.assert_not_called()

    def test_short_interjection_inside_long_turn(self):
        turns = [
            SimpleNamespace(start=0, end=4, speaker=0),
            SimpleNamespace(start=1, end=1.3, speaker=1),
        ]
        words = [
            dict(start=0, end=0.8, word="Я"),
            dict(start=1.05, end=1.28, word=" да"),
            dict(start=1.5, end=3, word=" продолжу"),
        ]
        rows = [dict(start=0, end=3, words=words, text="Я да продолжу")]
        _label(rows, turns)
        self.assertEqual([r["speaker"] for r in rows], ["Спикер 1", "Спикер 2", "Спикер 1"])
        self.assertEqual(" ".join(r["text"] for r in rows), "Я да продолжу")
