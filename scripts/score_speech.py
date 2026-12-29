"""Compare timed reference speech with LocalWhisper words and raw speaker turns."""

import argparse
import json
from pathlib import Path

import numpy as np
from rapidfuzz.distance import Levenshtein

from src.benchmark import _normalize, errors


def best_match(scores):
    """Maximize one-to-one matches. Track subsets of the smaller speaker set."""
    if len(scores) > len(scores[0]):
        scores = list(zip(*scores, strict=True))
    if len(scores) > 12:
        raise ValueError("Designed for small group recordings")
    states = {0: 0}
    for column in zip(*scores, strict=True):
        for mask, value in list(states.items()):
            for index, gain in enumerate(column):
                bit = 1 << index
                if not mask & bit:
                    states[mask | bit] = max(states.get(mask | bit, 0), value + gain)
    return max(states.values())


def frames(rows, duration):
    speakers = list(dict.fromkeys(r["speaker"] for r in rows))
    active = np.zeros((len(speakers), round(duration * 100)), dtype=bool)
    for r in rows:
        start, end = (max(0, round(r[k] * 100)) for k in ("start", "end"))
        active[speakers.index(r["speaker"]), start:end] = True
    return active


def diarization(reference, detected, duration):
    ref, hyp = frames(reference, duration), frames(detected, duration)
    a, b = ref.sum(axis=0), hyp.sum(axis=0)
    total = int(a.sum())
    if not total:
        raise ValueError("Reference has no speech")
    matched = best_match([[int((x & y).sum()) for y in hyp] for x in ref]) if len(hyp) else 0
    miss = int(np.maximum(a - b, 0).sum())
    extra = int(np.maximum(b - a, 0).sum())
    confusion = int(np.minimum(a, b).sum()) - matched
    return dict(
        speakers=[len(ref), len(hyp)],
        overlap_seconds=int((a > 1).sum()) / 100,
        detected_overlap_seconds=int(((a > 1) & (b > 1)).sum()) / 100,
        der=round(100 * (miss + extra + confusion) / total, 2),
        miss=round(100 * miss / total, 2),
        extra=round(100 * extra / total, 2),
        confusion=round(100 * confusion / total, 2),
    )


def score(reference, result, turns):
    def texts(rows):
        grouped = {}
        for r in rows:
            grouped.setdefault(r["speaker"], []).extend(_normalize(r["text"]).split())
        return list(grouped.values())

    ref = sorted(reference, key=lambda row: row["start"])
    hyp = result["segments"]
    wer, cer = errors(" ".join(r["text"] for r in ref), " ".join(r["text"] for r in hyp))
    a, b = texts(ref), texts(hyp)
    words = sum(map(len, a))
    # Start with all words deleted/inserted. Pair speakers to minimize edit distance.
    gains = [[len(x) + len(y) - Levenshtein.distance(x, y) for y in b] for x in a]
    cost = words + sum(map(len, b)) - (best_match(gains) if b else 0)
    return dict(
        words=words,
        wer=wer,
        cer=cer,
        cpwer=round(100 * cost / words, 2),
        transcript_speakers=len(b),
        **diarization(ref, turns, result["duration"]),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("reference", "result", "turns"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            score(*(json.loads(p.read_bytes()) for p in (args.reference, args.result, args.turns)))
        )
    )
