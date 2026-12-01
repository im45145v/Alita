"""Synthetic recordings for video-viva tests (needs PyAV; else a stub)."""

import importlib.util
import io
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
HAS_AV = all(importlib.util.find_spec(m) for m in ("av", "numpy"))
HAS_CV = HAS_AV and importlib.util.find_spec("cv2") is not None


def make_webm(seconds: float = 2.0, face: bool = False, tone: bool = True) -> bytes:
    if not HAS_AV:
        # Opaque blob; analysis degrades to "not analysed" without PyAV.
        return b"\x1a\x45\xdf\xa3" + b"\x00" * 4096
    import av
    import numpy as np

    img = np.full((240, 320, 3), 90, np.uint8)
    if face:
        import cv2

        pic = cv2.imread(str(FIXTURES / "face.jpg"))
        pic = cv2.cvtColor(cv2.resize(pic, (240, 240)), cv2.COLOR_BGR2RGB)
        img[:, 40:280] = pic
    rate = 48000
    t = np.arange(int(rate * seconds)) / rate
    if tone:
        # Syllable-like bursts so the energy detector sees "speech".
        pcm = 0.3 * np.sin(2 * np.pi * 220 * t) * (np.sin(2 * np.pi * 3 * t) > 0)
    else:
        pcm = np.random.default_rng(0).normal(0, 0.0005, t.shape)
    pcm = pcm.astype("float32")
    buf = io.BytesIO()
    c = av.open(buf, "w", format="webm")
    vs = c.add_stream("libvpx", rate=10)
    vs.width, vs.height, vs.pix_fmt = 320, 240, "yuv420p"
    aus = c.add_stream("libopus", rate=rate)
    aus.layout = "mono"
    for _ in range(int(seconds * 10)):
        for p in vs.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
            c.mux(p)
    step = 960
    for i in range(0, len(pcm) - step, step):
        f = av.AudioFrame.from_ndarray(
            pcm[i : i + step].reshape(1, -1), format="flt", layout="mono"
        )
        f.sample_rate = rate
        f.pts = i
        for p in aus.encode(f):
            c.mux(p)
    for p in vs.encode():
        c.mux(p)
    for p in aus.encode():
        c.mux(p)
    c.close()
    return buf.getvalue()
