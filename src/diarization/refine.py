"""Conservative second pass for fragmented speaker tracks in long group recordings."""

from collections import defaultdict

import numpy as np


def samples(turns, audio, extractor):
    # Limit the extra inference cost even on multi-hour files.
    candidates = defaultdict(list)
    previous_end = 0.0
    for i, t in enumerate(turns):
        start = max(previous_end, t["start"])
        previous_end = max(previous_end, t["end"])
        end = min(t["end"], turns[i + 1]["start"]) if i + 1 < len(turns) else t["end"]
        if end - start >= 1.25:
            candidates[t["speaker"]].append((start, min(end, start + 8)))
    vectors = {}
    for speaker, spans in candidates.items():
        for index in np.linspace(0, len(spans) - 1, min(32, len(spans)), dtype=int):
            start, end = spans[index]
            stream = extractor.create_stream()
            stream.accept_waveform(16000, audio[round(start * 16000) : round(end * 16000)])
            stream.input_finished()
            if extractor.is_ready(stream):
                v = np.asarray(extractor.compute(stream))
                vectors[speaker] = vectors.get(speaker, 0) + v / max(np.linalg.norm(v), 1e-8)
    return vectors


def consolidate(turns, vectors):
    """Merge mutually similar pairs only, never chains or concurrent voices."""
    durations = defaultdict(float)
    shared = defaultdict(float)
    active = []
    for t in turns:
        s = t["speaker"]
        durations[s] += t["end"] - t["start"]
        active = [a for a in active if a["end"] > t["start"]]
        for a in active:
            shared[frozenset((s, a["speaker"]))] += min(a["end"], t["end"]) - t["start"]
        active.append(t)
    ids = list(vectors)
    if len(ids) < 2:
        return turns
    centers = np.stack([vectors[s] / max(np.linalg.norm(vectors[s]), 1e-8) for s in ids])
    similarity = centers @ centers.T
    np.fill_diagonal(similarity, -1)
    nearest = similarity.argmax(axis=1)
    mapping = {}
    for i, j in enumerate(nearest):
        if j <= i or nearest[j] != i:
            continue
        small, large = sorted((i, j), key=lambda k: durations[ids[k]])
        a, b = ids[small], ids[large]
        if similarity[i, j] < 0.75:
            # A single short sample is noisy. Require a clear separation from
            # every alternative and a sustained, non-overlapping counterpart.
            if (
                len(ids) < 4
                or durations[a] > 3
                or durations[b] < 30
                or shared[frozenset((a, b))]
                or similarity[i, j] < 0.48
                or similarity[i, j] - np.partition(similarity[small], -2)[-2] < 0.3
            ):
                continue
        if shared[frozenset((a, b))] <= 0.05 * durations[a]:
            mapping[a] = b
    return [dict(t, speaker=mapping.get(t["speaker"], t["speaker"])) for t in turns]
