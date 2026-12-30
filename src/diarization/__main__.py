"""Run a private PCM job created by the parent, including in windowed builds."""

import json
import mmap
import sys
from pathlib import Path

from src.diarization import EMBEDDER, speaker_root


def process(work, speaker_count=0):
    import numpy as np
    import sherpa_onnx as so

    cfg = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(speaker_root() / "model.onnx")
            ),
            num_threads=2,
            provider="cpu",
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(
            model=str(speaker_root() / EMBEDDER),
            num_threads=2,
            provider="cpu",
        ),
        clustering=so.FastClusteringConfig(num_clusters=speaker_count or -1, threshold=0.8),
        min_duration_on=0.18,
        min_duration_off=0.3,
    )
    if not cfg.validate():
        raise RuntimeError("Проверьте файлы модели диаризации.")
    engine = so.OfflineSpeakerDiarization(cfg)
    with (
        (work / "audio.pcm").open("rb") as handle,
        mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mapped,
    ):
        result = engine.process(np.frombuffer(mapped, dtype=np.float32))
        turns = [dict(start=t.start, end=t.end, speaker=t.speaker) for t in result.sort_by_start_time()]
        if (
            not speaker_count
            and len(mapped) >= 180 * 16000 * 4
            and len({t["speaker"] for t in turns}) >= 4
        ):
            from .refine import consolidate, samples

            extractor = so.SpeakerEmbeddingExtractor(cfg.embedding)
            turns = consolidate(
                turns, samples(turns, np.frombuffer(mapped, dtype=np.float32), extractor)
            )
    (work / "result.json").write_text(json.dumps(turns), "utf8")


def main():
    from src.core import TEMP

    work = Path(sys.argv[-1]).resolve(strict=True)
    if work.parent != TEMP.resolve() or not (work / "audio.pcm").is_file():
        raise ValueError("Invalid PCM job")
    try:
        count = int(sys.argv[-2])
        if not 0 <= count <= 32:
            raise ValueError("Invalid speaker count")
        process(work, count)
    except Exception as exc:
        (work / "error.txt").write_text(str(exc), "utf8")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
