"""Run both local models against a time-aligned JSON reference without publishing transcripts."""

import argparse
import json
import os
import tempfile
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch


def evaluate(audio, reference, language, profile):
    import sherpa_onnx as so

    from scripts.score_speech import score
    from src import diarization
    from src.audio import windows
    from src.core import Settings, set_model_root
    from src.diarization.__main__ import process
    from src.transcription import Engine

    set_model_root("data/models")
    cancel = Event()
    count = len({r["speaker"] for r in reference})
    with (profile / "audio.pcm").open("wb") as pcm:
        for _, samples, _ in windows(str(audio), cancel):
            pcm.write(samples)
    # The reference count is an experimental upper bound on information available to the user.
    config = so.FastClusteringConfig
    with patch.object(so, "FastClusteringConfig", lambda **kw: config(**{**kw, "num_clusters": count})):
        process(profile)
    known = json.loads((profile / "result.json").read_bytes())
    engine = Engine()
    label = diarization._label
    for model in ("large-v3-turbo", "large-v3"):
        settings = Settings(model=model, language=language, diarize=True, words=True)
        with patch.object(diarization, "_label", wraps=label) as observe:
            result = engine.run(str(audio), settings, lambda *_: None, cancel)
        turns = [vars(t) for t in observe.call_args.args[1]] if observe.called else []
        auto = score(reference, result, turns)
        label(result["segments"], [SimpleNamespace(**t) for t in known])
        print(
            json.dumps(dict(model=model, auto=auto, fixed=score(reference, result, known))), flush=True
        )
    engine.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--language", default="ru")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        os.environ["LOCALWHISPER_HOME"] = folder
        evaluate(
            args.audio.resolve(), json.loads(args.reference.read_bytes()), args.language, Path(folder)
        )
