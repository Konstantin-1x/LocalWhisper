"""Exercise the bundled FFmpeg encoder and local track reader without network assets."""

from threading import Event

import av
import numpy as np
import pytest

from src.audio import windows


@pytest.mark.parametrize(
    "suffix,codec,video",
    [
        ("mp3", "libmp3lame", None),
        ("wav", "pcm_s16le", None),
        ("flac", "flac", None),
        ("m4a", "aac", None),
        ("ogg", "libopus", None),
        ("aac", "aac", None),
        ("mp4", "aac", "mpeg4"),
        ("mkv", "aac", "mpeg4"),
        ("avi", "pcm_s16le", "mpeg4"),
        ("mov", "aac", "mpeg4"),
        ("webm", "libopus", "libvpx-vp9"),
    ],
)
def test_tracks(tmp_path, suffix, codec, video):
    path = tmp_path / ("дорожка." + suffix)
    with av.open(str(path), "w") as out:
        if video:
            v = out.add_stream(video, rate=1)
            v.cctx.width = v.cctx.height = 64
            v.cctx.pix_fmt = "yuv420p"
        a = out.add_stream(codec, rate=48000)
        a.cctx.layout = "mono"
        if video:
            picture = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), dtype=np.uint8), format="rgb24")
            out.mux(v.encode(picture))
            out.mux(v.encode())
        array = (9000 * np.sin(np.arange(48000) * 0.07)).astype(np.int16)
        samples = av.AudioFrame.from_ndarray(array[None, :], format="s16", layout="mono")
        samples.sample_rate = 48000
        out.mux(a.encode(samples))
        out.mux(a.encode())
    _, pcm, _ = next(windows(path, Event()))
    assert 15000 < len(pcm) < 18000
    assert np.max(pcm) > 0.1
