"""Run the native local diarizer against the seekable PCM handle on stdin."""
import json
import mmap
import os
import sys

from src.diarization import ROOT, EMBEDDER


def main():
    import numpy as np
    import sherpa_onnx as so

    sys.stderr.reconfigure(encoding="utf-8")
    cfg = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(ROOT / "model.onnx")
            ), num_threads=2, provider="cpu",
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(
            model=str(ROOT / EMBEDDER), num_threads=2, provider="cpu",
        ),
        clustering=so.FastClusteringConfig(num_clusters=-1, threshold=0.5),
        min_duration_on=0.3, min_duration_off=0.5,
    )
    if not cfg.validate():
        raise RuntimeError("Проверьте файлы модели диаризации.")
    engine = so.OfflineSpeakerDiarization(cfg)
    # Windows mmap treats descriptor 0 as an anonymous mapping.
    with os.fdopen(os.dup(sys.stdin.fileno()), "rb") as handle, \
            mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
        result = engine.process(np.frombuffer(mapped, dtype=np.float32))
    turns = [dict(start=t.start, end=t.end, speaker=t.speaker)
             for t in result.sort_by_start_time()]
    json.dump(turns, sys.stdout)


if __name__ == "__main__":
    main()
