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


def render(title, w, h):
    """-> PIL RGBA image (w x h). `title` is cleaned like on save; text that would not fit is shrunk to the width."""
    from PIL import Image, ImageDraw
    t = editor._title(title)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    text = t["text"].replace("\r", "").strip("\n")
    if not text.strip():
        return im
    d = ImageDraw.Draw(im)
    px = max(8, int(round(h * t["size"] / 100.0)))
    margin = int(round(min(w, h) * 0.06))
    while True:
        font = _font(px)
        gap = int(px * 0.22)
        box = d.multiline_textbbox((0, 0), text, font=font, spacing=gap, align="center")
        tw, th = box[2] - box[0], box[3] - box[1]
        if tw <= w - 2 * margin or px <= 8:
            break
        px = max(8, int(px * 0.92))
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
