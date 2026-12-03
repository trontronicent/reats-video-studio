"""Title clips: the text is drawn once with Pillow into a transparent PNG of the project size. The browser preview loads the
very same PNG, so preview and export show identical glyphs."""
import hashlib, io, json, os

import editor

FONTS = (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf")


def _font(px):
    from PIL import ImageFont
    for f in FONTS:
        if os.path.isfile(f):
            return ImageFont.truetype(f, px)
    return ImageFont.load_default(px)


def _margin(w, h):
    return int(round(min(w, h) * 0.06))


def _wrap(d, text, font, maxw):
    """Break lines that are wider than maxw between words; a single word that is too wide is cut."""
    wide = lambda s: (lambda b: b[2] - b[0])(d.textbbox((0, 0), s, font=font)) > maxw
    out = []
    for para in text.split("\n"):
        line = ""
        for word in para.rstrip().split(" "):
            both = line + " " + word if line else word
            if not wide(both):
                line = both
                continue
            if line:
                out.append(line)
            line = word
            while len(line) > 1 and wide(line):
                k = len(line) - 1
                while k > 1 and wide(line[:k]):
                    k -= 1
                out.append(line[:k])
                line = line[k:]
        out.append(line)
    return "\n".join(out)


def _layout(d, t, text, w, h):
    """-> (text with its line breaks, font, px, line gap, bounding box). The size is a share of the frame height and stays:
    long text wraps. Titles from before that (no `wrap`) shrink to the width instead, as they always did."""
    px = max(8, int(round(h * t["size"] / 100.0)))
    room = w - 2 * _margin(w, h)
    while True:
        font = _font(px)
        gap = int(px * 0.22)
        lines = _wrap(d, text, font, room) if t["wrap"] else text
        box = d.multiline_textbbox((0, 0), lines, font=font, spacing=gap, align="center")
        if t["wrap"] or box[2] - box[0] <= room or px <= 8:
            return lines, font, px, gap, box
        px = max(8, int(px * 0.92))


def _text(t):
    return t["text"].replace("\r", "").strip("\n")


def render(title, w, h):
    """-> PIL RGBA image (w x h). `title` is cleaned like on save."""
    from PIL import Image, ImageDraw
    t = editor._title(title)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    text = _text(t)
    if not text.strip():
        return im
    d = ImageDraw.Draw(im)
    text, font, px, gap, box = _layout(d, t, text, w, h)
    tw, th = box[2] - box[0], box[3] - box[1]
    margin = _margin(w, h)
    x = (w - tw) / 2 - box[0]
    top = margin if t["pos"] == "top" else h - margin - th if t["pos"] == "bottom" else (h - th) / 2
    y = top - box[1]
    rgb = tuple(int(t["color"][i:i + 2], 16) for i in (1, 3, 5))
    if t["box"]:
        pad = int(px * 0.35)
        d.rounded_rectangle((x + box[0] - pad, top - pad, x + box[2] + pad, top + th + pad), radius=pad // 2, fill=(0, 0, 0, 160))
        shadow = 0
    else:
        shadow = max(1, px // 24)                      # thin dark outline keeps light text readable on any picture
    d.multiline_text((x, y), text, font=font, spacing=gap, align="center", fill=rgb + (255,), stroke_width=shadow, stroke_fill=(0, 0, 0, 200))
    return im


def upgrade(clip, w, h):
    """Turn a title of the old kind into one whose size says how tall the text really is: the automatic shrinking and a
    fixed zoom (dragged on the monitor) move into `size`. It looks the same afterwards. Changes `clip`; True if it did."""
    from PIL import Image, ImageDraw
    old = clip.get("title") or {}
    if old.get("wrap"):
        return False
    t = editor._title(old)
    text = _text(t)
    clip["title"] = dict(t, wrap=True)
    if not text.strip():
        return True
    d = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    px, box = _layout(d, t, text, w, h)[2::2]
    curves = clip.get("curves") or {}
    scale = 1.0 if curves.get("scale") else float(clip.get("scale") or 1.0)
    lo, hi = editor.TITLE_SIZE
    fits = lambda size: _layout(d, dict(t, size=size, wrap=True), text, w, h)[0].count("\n") == text.rstrip().count("\n")
    size = max(lo, min(hi, round(px * scale * 100.0 / h, 2)))
    if scale != 1.0 and not fits(size):                # enlarged beyond the width: wrapping would change it, the zoom stays
        scale, size = 1.0, max(lo, min(hi, round(px * 100.0 / h, 2)))
    rest = round(px * scale / max(8, round(h * size / 100.0)), 4)       # what the size limits could not take over
    if abs(rest - 1) < 0.02:
        rest = 1.0
    clip["title"]["size"] = size
    if scale == 1.0:
        return True
    # the zoom was about the frame centre: keep the middle of the text where it was
    def middle(th):
        m = _margin(w, h)
        return m + th / 2 if t["pos"] == "top" else h - m - th / 2 if t["pos"] == "bottom" else h / 2
    nbox = _layout(d, clip["title"], text, w, h)[4]
    shift = scale * (middle(box[3] - box[1]) - h / 2) - rest * (middle(nbox[3] - nbox[1]) - h / 2)
    if rest == 1.0:
        clip.pop("scale", None)
    else:
        clip["scale"] = rest
    if curves.get("y"):
        for k in curves["y"]:
            k["v"] = round(k["v"] + shift)
    elif round(float(clip.get("y") or 0) + shift):
        clip["y"] = round(float(clip.get("y") or 0) + shift)
    else:
        clip.pop("y", None)
    return True


def png_bytes(title, w, h):
    buf = io.BytesIO()
    render(title, w, h).save(buf, "PNG")
    return buf.getvalue()


def cache_file(title, w, h, folder):
    """Render into `folder` (reused when text, style and size are unchanged); returns the path."""
    key = hashlib.sha1(json.dumps([editor._title(title), w, h], sort_keys=True).encode()).hexdigest()[:16]
    f = os.path.join(folder, "title_%s.png" % key)
    if not os.path.isfile(f):
        os.makedirs(folder, exist_ok=True)
        with open(f + ".tmp", "wb") as fh:
            fh.write(png_bytes(title, w, h))
        os.replace(f + ".tmp", f)
    return f
