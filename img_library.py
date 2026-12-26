"""Unified categorized Image Library for Reat's Video Studio.

Stores images in `video_studio/img_library/` with WebP thumbnails in `thumbs/`,
categories (builtin + custom), tags, ratings, and rich generation/swap metadata.
Automatically migrates legacy v1 `image_library.json` lists on load.
"""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import time
import uuid

from PIL import Image, ImageOps

import common as C
import libstore
import platform_compat as PC
from common import LK, Msg, log

LIB_FILE = os.path.join(C.HERE, "image_library.json")
DIR = os.path.join(C.HERE, "img_library")
THUMBS = os.path.join(DIR, "thumbs")
LEGACY_IMG = os.path.join(C.HERE, "drafts", "images")

BUILTIN_CATEGORIES = [
    {"id": "generated", "name": "Generated", "builtin": True, "color": "#5b9cf5"},
    {"id": "characters", "name": "Characters / Faces", "builtin": True, "color": "#f59e3d"},
    {"id": "styles", "name": "Styles", "builtin": True, "color": "#a855f7"},
    {"id": "scenes", "name": "Scenes & Backgrounds", "builtin": True, "color": "#3fb27f"},
    {"id": "props", "name": "Objects & Props", "builtin": True, "color": "#ec4899"},
    {"id": "frames", "name": "Video Frames", "builtin": True, "color": "#14b8a6"},
]

STATE = {
    "version": 2,
    "categories": [dict(c) for c in BUILTIN_CATEGORIES],
    "items": [],
    "rev": 0,
}


def _ensure_dirs():
    os.makedirs(DIR, exist_ok=True)
    os.makedirs(THUMBS, exist_ok=True)


def _make_thumb(src_path, item_id):
    _ensure_dirs()
    tname = "%s.webp" % item_id
    tpath = os.path.join(THUMBS, tname)
    try:
        with Image.open(src_path) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            im.thumbnail((360, 360), Image.LANCZOS)
            im.save(tpath, "WEBP", quality=84)
        return tname
    except Exception as e:
        log("img_library: thumb failed for %s: %s" % (src_path, e))
        return ""


def _save():
    _ensure_dirs()
    if libstore.blocked(LIB_FILE):                     # not readable at the start: never write over it, try again now
        items, cats = STATE["items"], STATE["categories"]
        load(tries=1)
        STATE["items"] = libstore.merged(STATE["items"], items)
        STATE["categories"] = libstore.merged(STATE["categories"], cats)
        if libstore.blocked(LIB_FILE):
            STATE["rev"] += 1
            return
    libstore.write(LIB_FILE, {"version": 2, "categories": STATE["categories"], "items": STATE["items"]})
    STATE["rev"] += 1


def _save_loaded():
    """What load() corrected. It is done again at the next start, so a file that cannot be written now stops nothing."""
    try:
        _save()
    except OSError as e:
        log("img_library: corrections not saved: %s" % e)


def _migrate_v1_item(old):
    item_id = str(old.get("id") or uuid.uuid4().hex[:10])
    fname = str(old.get("file") or "")
    dest = os.path.join(DIR, fname) if fname else ""
    legacy = os.path.join(LEGACY_IMG, fname) if fname else ""
    if fname and not os.path.isfile(dest) and os.path.isfile(legacy):
        try:
            shutil.copy2(legacy, dest)
        except OSError:
            pass
    thumb = ""
    if dest and os.path.isfile(dest):
        thumb = _make_thumb(dest, item_id)
    prompt = str(old.get("prompt") or "")
    name = str(old.get("name") or (prompt.strip().splitlines()[0][:50] if prompt.strip() else fname))
    meta = {
        "prompt": prompt,
        "model": old.get("model", "klein-4b"),
        "seed": old.get("seed"),
        "steps": old.get("steps"),
        "guidance": old.get("guidance"),
        "wall_s": old.get("wall_s"),
        "batch_id": old.get("batch_id"),
    }
    if old.get("ref_image"):
        meta["refs"] = [{"index": 1, "file": old["ref_image"]}]
    return {
        "id": item_id,
        "file": fname,
        "thumb": thumb,
        "name": name,
        "source": old.get("source") or "generated",
        "category": old.get("category") or "generated",
        "tags": list(old.get("tags") or []),
        "rating": int(old.get("rating") or 0),
        "w": int(old.get("w") or 0),
        "h": int(old.get("h") or 0),
        "created": float(old.get("created") or time.time()),
        "meta": meta,
    }


def _merge_builtin_cats(cats):
    by_id = {c["id"]: dict(c) for c in cats if isinstance(c, dict) and c.get("id")}
    out = []
    for bc in BUILTIN_CATEGORIES:
        cur = by_id.pop(bc["id"], None)
        out.append({**bc, **({"name": cur["name"]} if cur and cur.get("name") else {}), "builtin": True})
    for c in by_id.values():
        out.append({
            "id": str(c["id"]),
            "name": str(c.get("name") or c["id"])[:40],
            "builtin": False,
            "color": str(c.get("color") or "#8e877b"),
        })
    return out


def load(tries=5):
    _ensure_dirs()
    raw = libstore.read(LIB_FILE, (dict, list), tries)
    if raw is None:
        STATE["categories"] = [dict(c) for c in BUILTIN_CATEGORIES]
        STATE["items"] = []
        return

    if isinstance(raw, list):
        STATE["categories"] = [dict(c) for c in BUILTIN_CATEGORIES]
        STATE["items"] = [_migrate_v1_item(it) for it in raw if isinstance(it, dict) and it.get("file")]
        _save_loaded()
        log("img_library: migrated %d v1 items to v2" % len(STATE["items"]))
    elif isinstance(raw, dict):
        STATE["categories"] = _merge_builtin_cats(raw.get("categories") or [])
        items = raw.get("items") or []
        changed = False
        valid_cats = {c["id"] for c in STATE["categories"]}
        cleaned = []
        for it in items:
            if not isinstance(it, dict) or not it.get("file"):
                continue
            if it.get("category") not in valid_cats:
                it["category"] = "generated"
                changed = True
            if not it.get("thumb") and os.path.isfile(os.path.join(DIR, it["file"])):
                it["thumb"] = _make_thumb(os.path.join(DIR, it["file"]), it["id"])
                changed = True
            cleaned.append(it)
        STATE["items"] = cleaned
        if changed:
            _save_loaded()


def list_all():
    with LK:
        return {
            "version": 2,
            "categories": list(STATE["categories"]),
            "items": list(reversed(STATE["items"])),
            "rev": STATE["rev"],
        }


def get_item(item_id):
    with LK:
        return next((dict(i) for i in STATE["items"] if i["id"] == item_id), None)


def item_file_path(item_id):
    it = get_item(item_id)
    if not it:
        raise Msg("err.image_missing", "Image not found: {name}", name=item_id)
    return safe_file_path(it["file"])


def safe_file_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+\.(png|jpg|jpeg|webp)", name or ""):
        raise Msg("err.bad_image", "Unknown image")
    for base in (DIR, LEGACY_IMG):
        f = os.path.join(base, name)
        if os.path.isfile(f):
            return f
    raise Msg("err.image_missing", "Image file is missing: {name}", name=name)


def safe_thumb_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+\.(webp|png|jpg|jpeg)", name or ""):
        raise Msg("err.bad_image", "Unknown thumbnail")
    f = os.path.join(THUMBS, name)
    if os.path.isfile(f):
        return f
    raise Msg("err.image_missing", "Thumbnail is missing: {name}", name=name)


def _clean_tags(tags):
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    if not isinstance(tags, list):
        return []
    seen = set()
    out = []
    for t in tags:
        s = str(t or "").strip()[:30]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:15]


def _valid_category(cat_id):
    if any(c["id"] == cat_id for c in STATE["categories"]):
        return cat_id
    return "generated"


def add_upload(name, data_url, category="characters", tags=None, source="upload"):
    m = re.match(r"data:image/(png|jpeg|jpg|webp);base64,(.+)$", data_url or "", re.S)
    if not m:
        raise Msg("err.upload_type", "Only PNG / JPEG / WEBP images are accepted")
    raw = base64.b64decode(m.group(2))
    if len(raw) > 30 * 2 ** 20:
        raise Msg("err.upload_size", "Image is larger than 30 MB")
    try:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
        w, h = im.size
    except Exception:
        raise Msg("err.upload_type", "Only PNG / JPEG / WEBP images are accepted")

    _ensure_dirs()
    ext = ".jpg" if m.group(1) in ("jpeg", "jpg") else "." + m.group(1)
    item_id = uuid.uuid4().hex[:10]
    digest = hashlib.sha1(raw).hexdigest()[:12]
    fname = "lib_%s_%s%s" % (digest, item_id[:4], ext)
    dest = os.path.join(DIR, fname)
    with open(dest, "wb") as fh:
        fh.write(raw)

    thumb = _make_thumb(dest, item_id)
    base_name = os.path.splitext(PC.client_name(name) or "image")[0][:60] or "Image"
    with LK:
        entry = {
            "id": item_id,
            "file": fname,
            "thumb": thumb,
            "name": base_name,
            "source": source,
            "category": _valid_category(category),
            "tags": _clean_tags(tags),
            "rating": 0,
            "w": w,
            "h": h,
            "created": time.time(),
            "meta": {"original_name": PC.client_name(name)[:80]},
        }
        STATE["items"].append(entry)
        _save()
    return entry


def add_from_file(src_path, category="generated", name="", source="generated", tags=None, meta=None, move=False):
    if not os.path.isfile(src_path):
        raise Msg("err.image_missing", "Image file is missing: {name}", name=src_path)
    _ensure_dirs()
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im)
        w, h = im.size
    item_id = uuid.uuid4().hex[:10]
    ext = os.path.splitext(src_path)[1].lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".png"
    fname = "%s_%s%s" % (source[:6], item_id, ext)
    dest = os.path.join(DIR, fname)
    if move:
        shutil.move(src_path, dest)
    else:
        shutil.copy2(src_path, dest)
    thumb = _make_thumb(dest, item_id)
    clean_name = str(name or "").strip()[:80]
    if not clean_name:
        p = (meta or {}).get("prompt") or ""
        clean_name = p.strip().splitlines()[0][:50] if p.strip() else fname
    with LK:
        entry = {
            "id": item_id,
            "file": fname,
            "thumb": thumb,
            "name": clean_name,
            "source": source,
            "category": _valid_category(category),
            "tags": _clean_tags(tags),
            "rating": 0,
            "w": w,
            "h": h,
            "created": time.time(),
            "meta": dict(meta or {}),
        }
        STATE["items"].append(entry)
        _save()
    return entry


def update_item(item_id, name=None, category=None, tags=None, rating=None):
    with LK:
        it = next((i for i in STATE["items"] if i["id"] == item_id), None)
        if not it:
            raise Msg("err.not_found", "Image not found")
        if name is not None:
            it["name"] = str(name).strip()[:80] or it["name"]
        if category is not None:
            it["category"] = _valid_category(category)
        if tags is not None:
            it["tags"] = _clean_tags(tags)
        if rating is not None:
            r = int(rating)
            it["rating"] = 1 if r > 0 else (-1 if r < 0 else 0)
        _save()
        return dict(it)


def bulk_update(ids, category=None, add_tags=None, rating=None):
    id_set = set(ids or [])
    if not id_set:
        return 0
    extra_tags = _clean_tags(add_tags) if add_tags is not None else []
    count = 0
    with LK:
        valid_cat = _valid_category(category) if category is not None else None
        for it in STATE["items"]:
            if it["id"] not in id_set:
                continue
            if valid_cat is not None:
                it["category"] = valid_cat
            if extra_tags:
                it["tags"] = _clean_tags(list(it.get("tags") or []) + extra_tags)
            if rating is not None:
                r = int(rating)
                it["rating"] = 1 if r > 0 else (-1 if r < 0 else 0)
            count += 1
        if count:
            _save()
    return count


def remove_many(ids):
    id_set = set(ids or [])
    if not id_set:
        return 0
    removed = []
    with LK:
        kept = []
        for it in STATE["items"]:
            if it["id"] in id_set:
                removed.append(it)
            else:
                kept.append(it)
        STATE["items"] = kept
        if removed:
            _save()
    for it in removed:
        for path in (
            os.path.join(DIR, it.get("file") or ""),
            os.path.join(THUMBS, it.get("thumb") or ""),
        ):
            try:
                if path and os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass
    return len(removed)


def remove(item_id):
    return remove_many([item_id])


def category_create(name, color="#8e877b"):
    clean = str(name or "").strip()[:40]
    if not clean:
        raise Msg("err.name_empty", "Please enter a name")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(color or "")):
        color = "#8e877b"
    slug = re.sub(r"[^a-z0-9]+", "_", clean.lower()).strip("_") or "cat"
    with LK:
        cat_id = slug
        n = 2
        existing = {c["id"] for c in STATE["categories"]}
        while cat_id in existing:
            cat_id = "%s_%d" % (slug, n)
            n += 1
        cat = {"id": cat_id, "name": clean, "builtin": False, "color": color}
        STATE["categories"].append(cat)
        _save()
        return cat


def category_rename(cat_id, name=None, color=None):
    with LK:
        cat = next((c for c in STATE["categories"] if c["id"] == cat_id), None)
        if not cat:
            raise Msg("err.not_found", "Category not found")
        if name is not None:
            clean = str(name).strip()[:40]
            if not clean:
                raise Msg("err.name_empty", "Please enter a name")
            cat["name"] = clean
        if color is not None and re.fullmatch(r"#[0-9a-fA-F]{6}", str(color)):
            cat["color"] = color
        _save()
        return dict(cat)


def category_delete(cat_id):
    with LK:
        cat = next((c for c in STATE["categories"] if c["id"] == cat_id), None)
        if not cat:
            raise Msg("err.not_found", "Category not found")
        if cat.get("builtin"):
            raise Msg("err.bad_request", "Built-in categories cannot be deleted")
        STATE["categories"] = [c for c in STATE["categories"] if c["id"] != cat_id]
        for it in STATE["items"]:
            if it.get("category") == cat_id:
                it["category"] = "generated"
        _save()
