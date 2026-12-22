"""Video continuation helpers: probe a source clip and join it with its continuation.

The continuation is generated from the last K frames of the source (LTXVAddGuide at frame 0), so its first K frames repeat the
end of the source. join() keeps the whole source, drops those K frames from the new clip and appends the rest. Audio is joined
with a short crossfade (the model generates a fresh soundtrack for the new part, it is not conditioned on the old one)."""
import os
from fractions import Fraction

XFADE_S = 0.06
RATE = 48000

_PROBE = {}


def probe(path):
    """{frames, fps, w, h, audio} of a video file (frames counted by decoding; cached per file+mtime)."""
    import av
    key = (path, os.path.getmtime(path))
    if key in _PROBE:
        return _PROBE[key]
    c = av.open(path)
    v = c.streams.video[0]
    n = sum(1 for _ in c.decode(video=0))
    r = {"frames": n, "fps": float(v.average_rate), "w": v.codec_context.width, "h": v.codec_context.height, "audio": len(c.streams.audio) > 0}
    c.close()
    _PROBE[key] = r
    return r


def _audio(path):
    """All audio of a file as float32 (2, n) at 48 kHz, or None."""
    import av
    import numpy as np
    import common as C
    c = C.av_open(path)
    if not c.streams.audio:
        c.close()
        return None
    rs = av.AudioResampler(format="fltp", layout="stereo", rate=RATE)
    parts = []
    for fr in c.decode(audio=0):
        for rf in rs.resample(fr):
            parts.append(rf.to_ndarray())
    for rf in rs.resample(None) or []:
        parts.append(rf.to_ndarray())
    c.close()
    return np.concatenate(parts, axis=1) if parts else None


def _mixed_audio(src, new, skip, fps):
    """Source audio followed by the new clip's audio from the seam on (crossfaded), float32 (2, n). A part without sound
    is silent; None when neither has any."""
    import numpy as np
    a, b = _audio(src), _audio(new)
    if a is None and b is None:
        return None
    if a is None:
        a = np.zeros((2, int(round(probe(src)["frames"] / float(fps) * RATE))), np.float32)
    if b is None:
        b = np.zeros((2, int(round(probe(new)["frames"] / float(fps) * RATE))), np.float32)
    xf = int(XFADE_S * RATE)
    b = b[:, max(0, int(skip / float(fps) * RATE) - xf):]
    if a.shape[1] >= xf and b.shape[1] >= xf:
        fade = np.linspace(0.0, 1.0, xf, dtype=np.float32)
        mix = a[:, -xf:] * (1.0 - fade) + b[:, :xf] * fade
        aud = np.concatenate([a[:, :-xf], mix, b[:, xf:]], axis=1)
    else:
        aud = np.concatenate([a, b], axis=1)
    return np.ascontiguousarray(np.clip(aud, -1.0, 1.0).astype(np.float32))


def join(src, new, skip, out, crf=18):
    """src + new[skip:] -> out (H.264 + AAC MP4). Returns the number of frames written."""
    import av
    A, B = av.open(src), av.open(new)
    va = A.streams.video[0]
    fps = va.average_rate
    W, H = va.codec_context.width, va.codec_context.height
    aud = _mixed_audio(src, new, skip, fps)
    o = av.open(out, "w")
    vs = o.add_stream("libx264", rate=fps)
    vs.width, vs.height, vs.pix_fmt = W, H, "yuv420p"
    vs.options = {"crf": str(crf)}
    st = None
    if aud is not None:                       # both streams must exist before the first packet is written
        st = o.add_stream("aac", rate=RATE)
        st.layout = "stereo"
    n = 0

    def put(frame):
        nonlocal n
        f = frame.reformat(width=W, height=H, format="yuv420p")
        f.pts, f.time_base = n, Fraction(1, 1) / fps
        for pk in vs.encode(f):
            o.mux(pk)
        n += 1

    for fr in A.decode(video=0):
        put(fr)
    for i, fr in enumerate(B.decode(video=0)):
        if i >= skip:
            put(fr)
    for pk in vs.encode():
        o.mux(pk)
    if st is not None:
        pos = 0
        for s in range(0, aud.shape[1], 1024):
            chunk = aud[:, s:s + 1024]
            fr = av.AudioFrame.from_ndarray(chunk, format="fltp", layout="stereo")
            fr.sample_rate, fr.pts, fr.time_base = RATE, pos, Fraction(1, RATE)
            pos += chunk.shape[1]
            for pk in st.encode(fr):
                o.mux(pk)
        for pk in st.encode():
            o.mux(pk)
    o.close()
    A.close()
    B.close()
    return n
