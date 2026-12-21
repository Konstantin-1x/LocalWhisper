"""Batch saturation check with explicit fixed-length clips."""

import json
import wave
from threading import Event

from src.benchmark import _measure
from src.core import LEGACY as DATA
from src.core import Settings
from src.transcription import Engine


def main():
    path = DATA / "long.wav"
    with wave.open(str(DATA / "control.wav")) as src, wave.open(str(path), "wb") as out:
        out.setparams(src.getparams())
        out.writeframes(src.readframes(src.getnframes()) * 7)
    reference = (DATA / "control.txt").read_text("utf8")
    engine = Engine()
    rows = []
    for model in ("large-v3", "large-v3-turbo"):
        cfg = Settings(model=model, beam=1, vad=False)
        engine.load(cfg)
        engine.run(str(DATA / "sample.wav"), cfg, lambda *_: None, Event())
        for batch in (1, 2, 4, 8, 16, 32):
            cfg.batch = batch
            row = dict(vars(cfg))
            try:
                _measure(engine, str(path), cfg, " ".join([reference] * 7), Event(), row)
            except RuntimeError as exc:
                row.update(error=str(exc))
                engine.release()
                if "out of memory" not in str(exc).lower():
                    raise
            print(row, flush=True)
            rows.append(row)
            (DATA / "stress.json").write_text(json.dumps(rows, indent=2))
            if row.get("error"):
                break
        engine.release()


if __name__ == "__main__":
    main()
