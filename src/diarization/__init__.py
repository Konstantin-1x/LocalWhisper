"""Optional local speaker segmentation and clustering, independent of CUDA ASR."""

import json
import subprocess
import sys
import tarfile
from hashlib import file_digest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from src.core import Cancelled


def speaker_root():
    from src.models import location

    return location("speaker")


BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
SEGMENTER = "sherpa-onnx-pyannote-segmentation-3-0"
EMBEDDER = "nemo_en_titanet_small.onnx"
SEGMENTER_SHA256 = "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"
ASSETS = (
    (
        f"speaker-segmentation-models/{SEGMENTER}.tar.bz2",
        6_958_444,
        "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    ),
    (
        f"speaker-recongition-models/{EMBEDDER}",
        40_257_283,
        "ad4a1802485d8b34c722d2a9d04249662f2ece5d28a7a039063ca22f515a789e",
    ),
)


def installed():
    return find_spec("sherpa_onnx") is not None and all(
        (speaker_root() / name).is_file() and (speaker_root() / name).stat().st_size == size
        for name, size in (("model.onnx", 5_992_913), (EMBEDDER, ASSETS[1][1]))
    )


def _valid():
    if not installed():
        return False
    for name, digest in (("model.onnx", SEGMENTER_SHA256), (EMBEDDER, ASSETS[1][2])):
        with (speaker_root() / name).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                return False
    return True


def _check(cancel):
    if cancel.is_set():
        raise Cancelled()


def download(progress, cancel):
    from src.models import fetch_file

    _check(cancel)
    if find_spec("sherpa_onnx") is None:
        raise RuntimeError("Сначала установите компонент диаризации: .\\install.ps1 -Diarization")
    root = speaker_root()
    root.mkdir(parents=True, exist_ok=True)
    total = sum(size for _, size, _ in ASSETS)
    if _valid():
        progress(total, total)
        return
    done = 0
    with TemporaryDirectory(dir=root) as work:
        stage = Path(work)
        for asset, size, digest in ASSETS:
            _check(cancel)
            target = stage / Path(asset).name
            fetch_file(BASE + asset, target, size, digest, done, total, progress, cancel)
            done += size
        with tarfile.open(stage / f"{SEGMENTER}.tar.bz2", "r:bz2") as archive:
            for name in ("LICENSE", "model.onnx"):
                with archive.extractfile(f"{SEGMENTER}/{name}") as file:
                    (stage / name).write_bytes(file.read())
        with (stage / "model.onnx").open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != SEGMENTER_SHA256:
                raise ValueError("Ошибка проверки модели сегментации.")
        _check(cancel)
        for name in ("LICENSE", "model.onnx", EMBEDDER):
            (stage / name).replace(root / name)


def _label(segments, turns):
    """Split only on recognized word boundaries. Preserve original ASR text."""
    if not turns:
        raise RuntimeError("Диаризация не обнаружила голоса. Повторите без разделения.")
    names = {}
    pos = 0

    def speaker(start, end):
        nonlocal pos
        while pos + 1 < len(turns) and turns[pos].end < start:
            pos += 1
        best, score = None, (float("-inf"), float("-inf"))
        for index in range(max(0, pos - 1), len(turns)):
            t = turns[index]
            overlap = min(t.end, end) - max(t.start, start)
            # Prefer a short interjection over an enclosing turn on equal word coverage.
            rank = (overlap, -(t.end - t.start))
            if rank > score:
                score, best = rank, t.speaker
            if t.start > end:
                break
        return names.setdefault(best, f"Спикер {len(names) + 1}")

    labeled = []
    for seg in segments:
        words = seg.get("words") or []
        text = "".join(w.get("word", "") for w in words)
        if not words or text.strip() != seg["text"].strip():
            labeled.append({**seg, "speaker": speaker(seg["start"], seg["end"])})
            continue
        groups = []
        for word in words:
            name = speaker(word["start"], word["end"])
            if not groups or groups[-1][0] != name:
                groups.append((name, []))
            groups[-1][1].append(word)
        for name, group in groups:
            labeled.append(
                {
                    **seg,
                    "speaker": name,
                    "words": group,
                    "start": group[0]["start"],
                    "end": group[-1]["end"],
                    "text": "".join(w["word"] for w in group).strip(),
                }
            )
    segments[:] = labeled
    _mark_overlap(segments, turns)


def _mark_overlap(segments, turns):
    """Keep actual concurrent intervals, without duplicating the recognized text."""
    from bisect import bisect_right

    intervals = []
    active = []
    for t in turns:
        active = [a for a in active if a.end > t.start]
        end = max((min(t.end, a.end) for a in active if a.speaker != t.speaker), default=t.start)
        if end > t.start:
            if intervals and intervals[-1][1] >= t.start:
                intervals[-1][1] = max(intervals[-1][1], end)
            else:
                intervals.append([t.start, end])
        active.append(t)
    ends = [b for _, b in intervals]
    for seg in segments:
        seg.pop("overlaps", None)
        i = bisect_right(ends, seg["start"])
        while i < len(intervals) and intervals[i][0] < seg["end"]:
            a, b = intervals[i]
            if b - a >= 0.12:
                seg.setdefault("overlaps", []).append([max(a, seg["start"]), min(b, seg["end"])])
            i += 1


def assign(path: str, segments: list, cancel, audio=None, prepared=None, speaker_count=0):
    if not segments:
        return
    _check(cancel)
    if type(speaker_count) is not int or not 0 <= speaker_count <= 32:
        raise ValueError("Укажите от 1 до 32 участников или выберите автоматический режим.")
    if speaker_count == 1:
        for seg in segments:
            seg["speaker"] = "Спикер 1"
        return
    if not installed():
        raise RuntimeError("Скачайте модель для диаризации в разделе «Модели».")
    from src.core import ROOT, TEMP

    # A windowed PyInstaller bootloader has no standard streams.
    args = ["--diarize-pcm"] if getattr(sys, "frozen", False) else ["-m", "src.diarization"]
    with TemporaryDirectory(dir=TEMP) as work:
        if prepared is not None:
            Path(prepared).replace(Path(work) / "audio.pcm")
        else:
            with (Path(work) / "audio.pcm").open("wb") as pcm:
                if audio is not None:
                    pcm.write(audio)
                else:
                    from src.audio import windows

                    for _, chunk, _ in windows(path, cancel):
                        pcm.write(chunk)
        _check(cancel)
        with subprocess.Popen(
            [sys.executable, *args, str(speaker_count), work],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=ROOT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as worker:
            while True:
                try:
                    raw, errors = worker.communicate(timeout=0.15)
                    break
                except subprocess.TimeoutExpired:
                    if cancel.is_set():
                        worker.kill()
                        worker.communicate()
                        raise Cancelled() from None
            if worker.returncode != 0:
                log = Path(work) / "error.txt"
                reason = (
                    log.read_text("utf8") if log.exists() else errors.decode("utf-8", "replace")[-500:]
                )
                raise RuntimeError(f"Ошибка диаризации ({worker.returncode}): {reason}")
            raw = (Path(work) / "result.json").read_bytes()
    _check(cancel)
    _label(segments, json.loads(raw, object_hook=lambda values: SimpleNamespace(**values)))
