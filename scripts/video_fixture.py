"""Generate a private, synthetic 22-minute MP4 from the Windows speech sample."""

import wave

import av
import numpy as np

with wave.open("data/control.wav", "rb") as src:
    pcm = np.frombuffer(src.readframes(src.getnframes()), dtype="<i2")
    rate = src.getframerate()
with av.open("build/meeting.mp4", "w") as dst:
    v = dst.add_stream("mpeg4", rate=1)
    v.cctx.width, v.cctx.height, v.cctx.pix_fmt = 320, 180, "yuv420p"
    a = dst.add_stream("aac", rate=rate)
    a.cctx.layout = "mono"
    samples = np.tile(pcm, 9)
    for offset in range(0, len(samples), rate):
        picture = np.zeros((180, 320, 3), dtype=np.uint8)
        picture[:, :, 2] = 90
        picture[:, : (offset // rate) % 320, 0] = 45
        dst.mux(v.encode(av.VideoFrame.from_ndarray(picture, format="rgb24")))
        frame = av.AudioFrame.from_ndarray(
            samples[None, offset : offset + rate], format="s16", layout="mono"
        )
        frame.sample_rate = rate
        dst.mux(a.encode(frame))
    dst.mux(a.encode())
    dst.mux(v.encode())
