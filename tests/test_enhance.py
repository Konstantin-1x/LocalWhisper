from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from src.core import Cancelled
from src.diarization import _label
from src.diarization.refine import consolidate
from src.transcription.enhance import dictionary, suppress_noise


def test_aliases_respect_boundaries_punctuation_and_word_times():
    correct = dictionary("эйч ар => HR\nэйч => H\nайфон => iPhone\nС++ => C++")
    tokens = [" Эйч", " ар,", " айфон", " и", " айфоны."]
    row = dict(
        text="".join(tokens).strip(),
        words=[dict(start=i, end=i + 1, word=w) for i, w in enumerate(tokens)],
    )
    correct(row)
    assert row["text"] == "HR, iPhone и айфоны."
    assert row["words"][0] == dict(start=0, end=2, word=" HR,")
    assert "".join(w["word"] for w in row["words"]).strip() == row["text"]
    row = dict(text="С++ и айфон!", words=[])
    correct(row)
    assert row["text"] == "C++ и iPhone!"
    assert dictionary("обычная подсказка\n => тест\nключ =>") is None


def test_noise_suppression_is_bounded_and_cancellable():
    rng = np.random.default_rng(42)
    raw = rng.normal(0, 0.02, 262147).astype("f")
    before = raw.copy()
    result = suppress_noise(raw, Event())
    assert np.array_equal(raw, before)
    assert result.shape == raw.shape and result.dtype == raw.dtype
    assert np.isfinite(result).all() and 0 < result.std() < raw.std()
    assert not suppress_noise(np.zeros(16001, "f"), Event()).any()
    cancel = Event()
    cancel.set()
    with pytest.raises(Cancelled):
        suppress_noise(raw, cancel)


def test_similar_voices_must_not_merge_when_concurrent():
    turns = [
        dict(start=0, end=4, speaker=3),
        dict(start=5, end=12, speaker=7),
        dict(start=8, end=11, speaker=12),
    ]
    v = {3: np.array([1.0, 0]), 7: np.array([1.0, 0.05]), 12: np.array([0.0, 1])}
    assert [t["speaker"] for t in consolidate(turns, v)] == [7, 7, 12]
    v[3], v[12] = v[12], v[3]
    assert consolidate(turns, v) == turns
    assert consolidate(turns, {}) == turns


def test_overlap_preserves_text_without_false_same_voice_marks():
    turns = [
        SimpleNamespace(start=0, end=4, speaker=1),
        SimpleNamespace(start=0.3, end=1, speaker=1),
        SimpleNamespace(start=1.5, end=2.2, speaker=2),
    ]
    rows = [dict(start=0, end=3, text="Один текст", words=[])]
    _label(rows, turns)
    assert len(rows) == 1 and rows[0]["overlaps"] == [[1.5, 2.2]]
    assert rows[0]["text"] == "Один текст"


def test_short_fragment_needs_unambiguous_match():
    t = [
        dict(start=0, end=40, speaker=0),
        dict(start=41, end=43, speaker=1),
        dict(start=45, end=60, speaker=2),
        dict(start=61, end=75, speaker=3),
    ]
    v = {i: row for i, row in enumerate(np.eye(4))}
    v[1] = np.array([0.55, 0.84, 0.0, 0.0])
    assert consolidate(t, v)[1]["speaker"] == 0
    v[2] = np.array([0.0, 0.5, 0.87, 0.0])
    assert consolidate(t, v) == t
