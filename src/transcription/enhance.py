"""Optional enhancements for ASR only. Never modify source audio or checkpoint anchors."""

import re

from src.core import Cancelled


def dictionary(lines):
    entries = {}
    for line in lines.splitlines():
        key, sep, value = line.partition("=>")
        if sep and key.strip() and value.strip() and sep not in value:
            entries[key.strip().lower()] = value.strip()
    if not entries:
        return None
    alternatives = "|".join(re.escape(k) for k in sorted(entries, key=len, reverse=True))
    pattern = re.compile(r"(?<!\w)(?:" + alternatives + r")(?!\w)", re.I)

    def correct(segment):
        words = segment["words"]
        text = "".join(w["word"] for w in words)
        if not words or text.strip() != segment["text"]:
            if not words:
                segment["text"] = pattern.sub(lambda m: entries.get(m[0].lower(), m[0]), segment["text"])
            return
        # Replace from right to left so earlier character offsets remain valid.
        for match in reversed(list(pattern.finditer(text))):
            start, end = match.span()
            pos = 0
            for i, word in enumerate(words):
                if pos + len(word["word"]) > start:
                    break
                pos += len(word["word"])
            j = i
            span = words[i]["word"]
            while pos + len(span) < end:
                j += 1
                span += words[j]["word"]
            value = entries.get(match[0].lower(), match[0])
            merged = span[: start - pos] + value + span[end - pos :]
            words[i : j + 1] = [dict(words[i], word=merged, end=words[j]["end"])]
        segment["text"] = "".join(w["word"] for w in words).strip()

    return correct


def suppress_noise(audio, cancel):
    """Bounded spectral attenuation using a local low percentile noise estimate."""
    import numpy as np

    if len(audio) < 16000:
        return audio
    hop = 256
    win = np.sqrt(np.hanning(513)[:-1]).astype(np.float32)
    output = np.zeros_like(audio)
    for start in range(0, len(audio), hop * 512):
        if cancel.is_set():
            raise Cancelled()
        end = min(start + hop * 512, len(audio))
        pad = hop + (-end % hop) if end == len(audio) else 0
        x = np.pad(audio[max(0, start - hop) : end], (hop if not start else 0, pad))
        frames = np.lib.stride_tricks.sliding_window_view(x, 512)[::hop]
        spectrum = np.fft.rfft(frames * win)
        mag = np.abs(spectrum)
        noise = np.percentile(mag, 15, axis=0)
        gain = np.clip(1 - noise / (mag + 1e-8), 0.38, 1)
        clean = np.fft.irfft(spectrum * gain) * win
        for k, frame in enumerate(clean):
            left = start + (k - 1) * hop
            if left >= len(audio):
                break
            lo, hi = max(0, left), min(len(audio), left + 512)
            output[lo:hi] += frame[lo - left : hi - left]
    return output
