import argparse
import json
import platform
import sys
import time
from importlib.metadata import distributions
from threading import Event

from src.core import LEGACY as DATA
from src.core import Settings
from src.gpu import snapshot
from src.models import download, installed
from src.transcription import Engine


def check(args, report):
    import av
    import ctranslate2 as ct
    from PySide6 import QtCore

    assert sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32, "Use Python 3.12 x64"
    report.update(
        gpu=snapshot(),
        cuda_devices=ct.get_cuda_device_count(),
        ffmpeg=av.library_versions,
        qt=QtCore.qVersion(),
    )
    print(report["gpu"], report["ffmpeg"])
    modes = sorted(ct.get_supported_compute_types("cuda", 0))
    report["compute"] = modes
    if not {"float16", "int8_float16"}.issubset(modes):
        raise RuntimeError(f"Unsupported CUDA types: {modes}")
    cancel = Event()
    models = ["large-v3"]
    if args.both:
        models.append("large-v3-turbo")

    def progress(done, total):
        if done == total or done % (32 * 1024 * 1024) < 524288:
            print(f"{done / total:.1%}", flush=True)

    for name in models + (["speaker"] if args.diarization else []):
        print(name, flush=True)
        if args.offline:
            if not installed(name):
                raise FileNotFoundError(name)
        else:
            download(name, progress, cancel)
    engine = Engine()
    for name in models:
        settings = Settings(model=name, language=None, words=True, diarize=args.diarization)
        engine.load(settings)
        start = time.perf_counter()
        result = engine.run(str(DATA / "sample.wav"), settings, lambda *_: None, cancel)
        elapsed = time.perf_counter() - start
        segments = result["segments"]
        if not any(s["words"] for s in segments):
            raise ValueError("No speech or word timestamps")
        if args.diarization and not any(s["speaker"] for s in segments):
            raise ValueError("No speaker detected")
        row = dict(
            model=name,
            device=engine.model.model.device,
            compute=engine.model.model.compute_type,
            seconds=elapsed,
            duration=result["duration"],
            segments=len(segments),
            language=result["language"],
            gpu=snapshot(),
        )
        report["runs"].append(row)
        print(row, flush=True)
    engine.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("both", "offline", "diarization"):
        parser.add_argument("--" + key, action="store_true")
    report = dict(
        platform=platform.platform(),
        python=sys.version,
        runs=[],
        packages={d.name: d.version for d in distributions()},
    )
    try:
        check(parser.parse_args(), report)
        report["ok"] = True
    except Exception as exc:
        report.update(ok=False, error=str(exc))
        raise
    finally:
        (DATA / "diagnostics.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
        )
