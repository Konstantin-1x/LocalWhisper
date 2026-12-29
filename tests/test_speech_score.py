from scripts.score_speech import diarization, score


def turn(start, end, speaker, text=""):
    return dict(start=start, end=end, speaker=speaker, text=text)


def test_label_permutation_and_overlap():
    ref = [turn(0, 2, "A", "Один"), turn(1, 3, "B", "два")]
    hyp = [turn(0, 2, 4, "один!"), turn(1, 3, 2, "Два")]
    result = score(ref, dict(segments=hyp, duration=3), hyp)
    assert result["wer"] == result["der"] == result["cpwer"] == 0
    assert result["overlap_seconds"] == result["detected_overlap_seconds"] == 1
    dropped = diarization(ref, [turn(0, 2, 4), turn(2, 3, 2)], 3)
    assert dropped["miss"] == dropped["der"] == 25
    assert dropped["detected_overlap_seconds"] == 0


def test_split_voice_and_false_alarm():
    ref = [turn(0, 2, "A", "one two")]
    hyp = [turn(0, 1, 0, "one"), turn(1, 3, 1, "two")]
    result = score(ref, dict(segments=hyp, duration=3), hyp)
    assert result["wer"] == 0 and result["cpwer"] == 100
    assert result["extra"] == result["confusion"] == 50
    assert result["der"] == 100
    assert diarization(ref, [], 3)["der"] == 100
