"""Local CUDA benchmarks. Reports never include audio, reference or transcript."""

import csv
import json
import re
import unicodedata
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Event, Thread
from time import perf_counter

from rapidfuzz.distance import Levenshtein

from src import models as catalog
from src.core import DATA, Cancelled, Settings
from src.gpu import snapshot

COMPUTE = ("float16", "int8_float16")
BEAMS = (1, 5)
BATCHES = (1, 2, 4, 8, 16, 32)
PER_MODEL = len(COMPUTE) * len(BEAMS) * len(BATCHES)


def available_models():
    return tuple(name for name in catalog.MODELS if name != "speaker" and catalog.installed(name))


def _normalize(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold()))


def errors(reference, text):
    """WER and CER in percent. CER includes normalized inter-word spaces."""
    ref, hyp = _normalize(reference), _normalize(text)
    if not ref:
        return None, None
    wer = Levenshtein.distance(ref.split(), hyp.split()) / len(ref.split())
    cer = Levenshtein.distance(ref, hyp) / len(ref)
    return round(100 * wer, 4), round(100 * cer, 4)


class Sampler:
    """Sample whole-device counters at 10 Hz without retaining a time series."""

    def __init__(self):
        self.stop = Event()
        self.thread = Thread(target=self._poll, daemon=True)
        self.total = self.count = 0
        self.peak_gpu = self.peak_mb = None

    def _sample(self):
        data = snapshot()
        util, used = data["util"], data["used"]
        if util is not None:
            self.total += util
            self.count += 1
            self.peak_gpu = max(self.peak_gpu or 0, util)
        if used is not None:
            self.peak_mb = max(self.peak_mb or 0, used)

    def _poll(self):
        while not self.stop.wait(0.1):
            self._sample()

    def __enter__(self):
        self._sample()
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()
        self._sample()

    def readings(self):
        return dict(
            peak_mb=self.peak_mb,
            peak_gpu=self.peak_gpu,
            samples=self.count,
            avg_gpu=round(self.total / self.count, 2) if self.count else None,
        )


def best(rows):
    """Minimize WER, then CER. Within 3% of top speed prefer a smaller batch."""
    valid = [r for r in rows if not r["error"] and r["speed"] and r["segments"]]
    if not valid:
        return None
    scored = [r for r in valid if r["wer"] is not None]
    if scored:
        quality = min((r["wer"], r["cer"]) for r in scored)
        valid = [r for r in scored if (r["wer"], r["cer"]) == quality]
    limit = max(r["speed"] for r in valid) * 0.97
    return min(
        (r for r in valid if r["speed"] >= limit),
        key=lambda r: (r["batch"], r["peak_mb"] or float("inf"), -r["speed"]),
    )


def recommendation(rows):
    r = best(rows)
    if not r:
        return "Нет успешных замеров с распознанной речью."
    quality = "качество не оценено" if r["wer"] is None else f"WER {r['wer']:.2f}%, CER {r['cer']:.2f}%"
    return (
        f"На этой записи — {r['model']} · {r['compute']} · batch {r['batch']} · "
        f"beam {r['beam']} · {r['speed']:.2f}× · {quality}."
    )


def _save(report):
    directory = Path(report["directory"])
    rows = report["rows"]
    tmp = directory / "results.json.tmp"
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(directory / "results.json")
    if rows:
        tmp = directory / "results.csv.tmp"
        with tmp.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        tmp.replace(directory / "results.csv")


def _measure(engine, path, settings, reference, cancel, row):
    sampler = Sampler()
    try:
        with sampler:
            start = perf_counter()
            result = engine.run(path, settings, lambda *_: None, cancel, retry=False)
            elapsed = perf_counter() - start
    finally:
        row.update(sampler.readings())
    duration = result["duration"]
    if duration <= 0 or elapsed <= 0:
        raise ValueError("Нулевая длительность записи или замера")
    if result["batch"] != settings.batch:
        raise ValueError("Движок изменил запрошенный batch")
    text = " ".join(seg["text"] for seg in result["segments"])
    wer, cer = errors(reference, text)
    row.update(
        seconds=elapsed,
        duration=duration,
        rtf=elapsed / duration,
        speed=duration / elapsed,
        wer=wer,
        cer=cer,
        segments=len(result["segments"]) if text.strip() else 0,
    )


def _series(engine, path, settings, reference, cancel, warmup):
    from src.transcription import is_oom

    loaded = False
    load_error = ""
    for beam in BEAMS:
        oom = False
        for batch in BATCHES:
            if cancel.is_set():
                raise Cancelled()
            cfg = replace(settings, beam=beam, batch=batch)
            row = dict(
                model=cfg.model,
                compute=cfg.compute,
                beam=beam,
                batch=batch,
                language=cfg.language,
                vad=cfg.vad,
                words=cfg.words,
                seconds=None,
                duration=None,
                speed=None,
                rtf=None,
                peak_mb=None,
                avg_gpu=None,
                peak_gpu=None,
                samples=0,
                wer=None,
                cer=None,
                segments=None,
                error="",
            )
            if load_error or oom:
                row["error"] = load_error or "Пропуск после OOM на меньшем batch"
                yield row
                continue
            try:
                if not loaded:
                    engine.load(cfg)
                    if warmup:
                        engine.run(warmup, replace(cfg, batch=1), lambda *_: None, cancel, retry=False)
                    loaded = True
                _measure(engine, path, cfg, reference, cancel, row)
            except Cancelled:
                raise
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
                if not loaded:
                    load_error = row["error"]
                oom = is_oom(exc)
                loaded = False
            if not loaded:
                engine.release()
            yield row


def run(
    path: str,
    reference: str,
    progress,
    cancel,
    *,
    language="ru",
    vad=True,
    words=False,
    warmup=None,
    models=None,
) -> dict:
    """Measure each configuration once. Preserve completed rows on interruption."""
    from src.transcription import Engine

    installed = available_models()
    models = installed if models is None else tuple(dict.fromkeys(models))
    if not models or not set(models).issubset(installed):
        raise ValueError("Выберите установленные модели распознавания.")
    directory = DATA / "benchmarks" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    directory.mkdir(parents=True)
    device = snapshot()
    rows = []
    report = dict(
        directory=str(directory),
        gpu=device["name"],
        models=list(models),
        total_mb=device["total"],
        rows=rows,
        recommendation="",
        complete=False,
        warmup=bool(warmup),
    )
    total = len(models) * PER_MODEL
    engine = Engine()
    try:
        for model in models:
            for compute in COMPUTE:
                settings = Settings(
                    model=model, compute=compute, language=language, vad=vad, words=words
                )
                for row in _series(engine, path, settings, reference, cancel, warmup):
                    rows.append(row)
                    _save(report)
                    progress(len(rows), total, row)
                engine.release()
        report.update(recommendation=recommendation(rows), complete=True)
        _save(report)
        return report
    finally:
        engine.release()
