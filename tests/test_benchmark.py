import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from src import benchmark as bench
from src.core import Cancelled


class BenchmarkTests(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(bench.errors("Ёж,   привет!", "ёж привет."), (0, 0))
        self.assertEqual(bench.errors("а б в", "А Б Г"), (33.3333, 20))
        self.assertEqual(bench.errors("a", "a b c"), (200, 400))
        self.assertEqual(bench.errors("", "нет эталона"), (None, None))

    def test_rank(self):
        row = dict(speed=10, batch=4, peak_mb=3900, segments=2, error="", wer=5, cer=3)
        smaller = dict(row, speed=9.8, batch=2)
        faster = dict(row, speed=11, wer=6)
        invalid = [dict(row, speed=80, error="OOM"), dict(row, speed=55, segments=0)]
        self.assertIsNone(bench.best(invalid))
        self.assertIs(bench.best([row, smaller, faster] + invalid), smaller)
        self.assertIs(bench.best([row, faster]), row)
        self.assertEqual(bench.best([dict(r, wer=None, cer=None) for r in (row, faster)])["speed"], 11)

    def test_nvml_aggregate(self):
        samples = [dict(util=0, used=100), dict(util=None, used=200), dict(util=80, used=150)]
        sampler = bench.Sampler()
        with patch.object(bench, "snapshot", side_effect=samples):
            for _ in samples:
                sampler._sample()
        self.assertEqual(sampler.readings(), dict(samples=2, avg_gpu=40, peak_gpu=80, peak_mb=200))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.enterContext(patch.object(bench, "DATA", self.directory))
        self.enterContext(
            patch.object(
                bench, "snapshot", return_value=dict(util=None, used=None, total=None, name=None)
            )
        )

    def test_grid_and_oom(self):
        def transcribe(path, settings, progress, cancel, retry):
            self.assertFalse(retry)
            if settings.batch == 16:
                raise RuntimeError("CUDA out of memory")
            self.assertLess(settings.batch, 16)
            return dict(batch=settings.batch, duration=60, segments=[{"text": "тест"}])

        progress = Mock()
        with patch("src.transcription.Engine") as engine:
            engine.return_value.run.side_effect = transcribe
            report = bench.run("test.wav", "тест", progress, Event())
            self.assertEqual(engine.return_value.run.call_count, 40)
            engine.return_value.release.assert_called()
        self.assertEqual(progress.call_count, 48)
        self.assertEqual(len(report["rows"]), 48)
        self.assertTrue(report["complete"])
        self.assertEqual(sum(bool(r["error"]) for r in report["rows"]), 16)
        for row in report["rows"]:
            if not row["error"]:
                self.assertEqual(row["wer"], 0)
                self.assertAlmostEqual(row["rtf"] * row["speed"], 1)
                self.assertAlmostEqual(row["seconds"] / 60, row["rtf"])
                self.assertIsNone(row["avg_gpu"])
        directory = Path(report["directory"])
        self.assertEqual(json.loads((directory / "results.json").read_text(encoding="utf-8")), report)
        with (directory / "results.csv").open(encoding="utf-8-sig") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 48)

    def test_cancel_keeps_partial_report(self):
        cancel = Event()
        with patch("src.transcription.Engine") as engine:
            engine.return_value.run.return_value = dict(batch=1, duration=3, segments=[])
            with self.assertRaises(Cancelled):
                bench.run("test.wav", "", lambda *_: cancel.set(), cancel)
            engine.return_value.release.assert_called()
        report = json.loads(next(self.directory.rglob("results.json")).read_text(encoding="utf-8"))
        self.assertFalse(report["complete"])
        self.assertEqual(len(report["rows"]), 1)


if __name__ == "__main__":
    unittest.main()
