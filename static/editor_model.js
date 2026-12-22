/* Editor model: pure timeline operations on a project object (no DOM). Time in integer frames at project fps.
   Every operation mutates the given project and returns true when something changed; callers clone for undo/drag previews.
   `lenOf(asset)` gives an asset's source length in project frames (Infinity for still images). Loaded by the browser and by node tests. */
const EdModel = (() => {
  const dur = c => c.src_out - c.src_in;
  const end = c => c.start + dur(c);
  const uid = p => p + Math.random().toString(36).slice(2, 10);
  const clone = o => JSON.parse(JSON.stringify(o));
  const trackOf = (p, id) => p.tracks.find(t => t.id === id);
  const clipOf = (p, id) => p.clips.find(c => c.id === id);
  const clipsOn = (p, tid) => p.clips.filter(c => c.track === tid).sort((a, b) => a.start - b.start);
  const projectEnd = p => p.clips.reduce((m, c) => Math.max(m, end(c)), 0);
  const isStill = c => c.asset.type === "image" || c.asset.type === "title";     // no source length

  // ---------------------------------------------------------------- keyframe curves (same maths as editor.curve_at)
  /** clip parameters that can be animated; t of a key is in frames relative to the clip start (may lie outside the clip) */
  const PARAMS = {
    video: { opacity: { min: 0, max: 1, def: 1, step: 0.05 }, scale: { min: 0.05, max: 8, def: 1, step: 0.05 },
      x: { min: -4000, max: 4000, def: 0, step: 1 }, y: { min: -4000, max: 4000, def: 0, step: 1 },
      // percent of the picture cut away at an edge (opposite edges together at most CROP_MAX); degrees clockwise
      crop_l: { min: 0, max: 95, def: 0, step: 1 }, crop_r: { min: 0, max: 95, def: 0, step: 1 },
      crop_t: { min: 0, max: 95, def: 0, step: 1 }, crop_b: { min: 0, max: 95, def: 0, step: 1 },
      rot: { min: -3600, max: 3600, def: 0, step: 1 } },
    audio: { volume: { min: -60, max: 12, def: 0, step: 0.5 }, pan: { min: -1, max: 1, def: 0, step: 0.05 } },
  };
  const EASES = ["linear", "inout", "in", "out", "hold", "bezier"];
  /** every easing except "hold" is a cubic bezier; these control points reproduce the named ones exactly */
  const EASE_CP = { linear: [1 / 3, 1 / 3, 2 / 3, 2 / 3], in: [1 / 3, 0, 2 / 3, 1 / 3], out: [1 / 3, 2 / 3, 2 / 3, 1], inout: [1 / 3, 0, 2 / 3, 1] };
  const BEZ_DEF = [0.42, 0, 0.58, 1], BEZ_Y = [-10, 10];     // wide: splitting a bulge between two close values needs far handles
  const clampCp = cp => {
    if (!Array.isArray(cp) || cp.length !== 4 || !cp.every(v => typeof v === "number" && isFinite(v))) return BEZ_DEF.slice();
    return cp.map((v, i) => (i % 2 ? Math.max(BEZ_Y[0], Math.min(BEZ_Y[1], v)) : Math.max(0, Math.min(1, v))));
  };
  /** control points of the segment that starts at key k (null for "hold") */
  const cpOf = k => (k.ease === "hold" ? null : k.ease === "bezier" ? clampCp(k.cp) : EASE_CP[k.ease] || EASE_CP.linear);
  const bz = (s, a, b) => 3 * (1 - s) * (1 - s) * s * a + 3 * (1 - s) * s * s * b + s * s * s;
  /** curve parameter s with x(s) = u; x is monotonic because both x handles lie in 0..1. 24 halvings, as in the Python code */
  function bezS(cp, u) {
    let lo = 0, hi = 1;
    for (let i = 0; i < 24; i++) { const mid = (lo + hi) / 2; if (bz(mid, cp[0], cp[2]) < u) lo = mid; else hi = mid; }
    return (lo + hi) / 2;
  }
  const easeU = (k, u) => {
    const e = k.ease;
    if (e === "bezier") { const cp = clampCp(k.cp); return bz(bezS(cp, u), cp[1], cp[3]); }
    return e === "hold" ? 0 : e === "in" ? u * u : e === "out" ? 1 - (1 - u) * (1 - u) : e === "inout" ? u * u * (3 - 2 * u) : u;
  };
  /** value of a key list at clip-relative frame t; `range` ({min, max}) limits an overshooting bezier */
  function curveAt(keys, t, def, range) {
    if (!keys || !keys.length) return def;
    if (t <= keys[0].t) return keys[0].v;
    for (let i = 1; i < keys.length; i++) {
      const a = keys[i - 1], b = keys[i];
      if (t < b.t) {
        const v = a.v + (b.v - a.v) * easeU(a, (t - a.t) / (b.t - a.t));
        return range ? Math.max(range.min, Math.min(range.max, v)) : v;
      }
    }
    return keys[keys.length - 1].v;
  }
  const keysOf = (c, name) => (c.curves && c.curves[name]) || [];
  /** the static value of a parameter (used while it has no keyframes) */
  function baseOf(c, kind, name) {
    if (name === "pan") return c.pan || 0;
    if (name === "volume") return 0;                               // dB on top of the clip gain
    const v = c[name];
    return v == null ? PARAMS[kind][name].def : v;
  }
  const valueAt = (c, kind, name, k) => curveAt(keysOf(c, name), k, baseOf(c, kind, name), PARAMS[kind][name]);
  const clampP = (kind, name, v) => Math.max(PARAMS[kind][name].min, Math.min(PARAMS[kind][name].max, v));
  /** add or replace the key at frame t (ease = shape of the segment that starts here; cp = bezier handles).
      Without `ease` an existing key keeps its shape; switching to "bezier" without `cp` keeps the current shape as handles. */
  function setKey(c, kind, name, t, v, ease, cp) {
    const keys = keysOf(c, name).slice(), i = keys.findIndex(k => k.t === t), old = i >= 0 ? keys[i] : null;
    const key = { t, v: clampP(kind, name, v), ease: EASES.includes(ease) ? ease : old ? old.ease : "linear" };
    if (key.ease === "bezier") key.cp = clampCp(cp || (old && cpOf(old)) || BEZ_DEF);
    if (i >= 0) keys[i] = key; else keys.push(key);
    keys.sort((a, b) => a.t - b.t);
    c.curves = { ...(c.curves || {}), [name]: keys };
    return true;
  }
  /** move a key to frame `to` / value v, keeping its easing; refuses to land on another key */
  function moveKey(c, kind, name, from, to, v) {
    const key = keysOf(c, name).find(k => k.t === from);
    if (!key || (to !== from && keysOf(c, name).some(k => k.t === to))) return false;
    removeKey(c, name, from);
    return setKey(c, kind, name, to, v, key.ease, key.cp);
  }
  /** add a key on the existing curve without changing its shape (bezier segments are split in two) */
  function insertKey(c, kind, name, t) {
    const keys = keysOf(c, name);
    if (keys.some(k => k.t === t)) return false;
    const i = keys.findIndex(k => k.t > t), a = i > 0 ? keys[i - 1] : null, b = i > 0 ? keys[i] : null;
    const v = valueAt(c, kind, name, t);
    if (!a || a.ease === "linear" || a.ease === "hold" || a.v === b.v) return setKey(c, kind, name, t, v, a ? a.ease : "linear", a && a.cp);
    const cp = cpOf(a), u = (t - a.t) / (b.t - a.t), s = bezS(cp, u), y = bz(s, cp[1], cp[3]);
    if (Math.abs(y) < 1e-3 || Math.abs(1 - y) < 1e-3) return setKey(c, kind, name, t, v, "bezier", cp);
    const mix = (p, q) => [p[0] + (q[0] - p[0]) * s, p[1] + (q[1] - p[1]) * s];                    // de Casteljau
    const p0 = [0, 0], p1 = [cp[0], cp[1]], p2 = [cp[2], cp[3]], p3 = [1, 1];
    const q0 = mix(p0, p1), q1 = mix(p1, p2), q2 = mix(p2, p3), r0 = mix(q0, q1), r1 = mix(q1, q2);
    setKey(c, kind, name, a.t, a.v, "bezier", [q0[0] / u, q0[1] / y, r0[0] / u, r0[1] / y]);
    return setKey(c, kind, name, t, v, "bezier", [(r1[0] - u) / (1 - u), (r1[1] - y) / (1 - y), (q2[0] - u) / (1 - u), (q2[1] - y) / (1 - y)]);
  }
  function removeKey(c, name, t) {
    const keys = keysOf(c, name);
    if (!keys.some(k => k.t === t)) return false;
    const rest = keys.filter(k => k.t !== t);
    if (rest.length) c.curves = { ...c.curves, [name]: rest }; else clearCurve(c, name);
    return true;
  }
  function clearCurve(c, name) {
    if (!c.curves || !c.curves[name]) return false;
    delete c.curves[name];
    if (!Object.keys(c.curves).length) delete c.curves;
    return true;
  }
  /** keep keys on the same source moment when the clip's start moves by d frames */
  function shiftCurves(c, d) {
    if (c.curves) for (const k in c.curves) c.curves[k] = c.curves[k].map(x => ({ ...x, t: x.t - d }));
  }

  /** the clip plus every clip sharing its link id */
  const group = (p, c) => c.link ? p.clips.filter(x => x.link === c.link) : [c];
  /** selection expanded by links, unique */
  function expand(p, ids) {
    const out = new Map();
    for (const id of ids) { const c = clipOf(p, id); if (c) for (const g of group(p, c)) out.set(g.id, g); }
    return [...out.values()];
  }

  /** true when [start, start+len) on track is free of clips (ignoring `skip` ids) */
  function free(p, tid, start, len, skip) {
    if (start < 0) return false;
    return !p.clips.some(c => c.track === tid && !(skip && skip.has(c.id)) && c.start < start + len && end(c) > start);
  }
  function overlapsAny(p) {
    const by = {};
    for (const c of p.clips) (by[c.track] = by[c.track] || []).push(c);
    return Object.values(by).some(cs => { cs.sort((a, b) => a.start - b.start); return cs.some((c, i) => i && end(cs[i - 1]) > c.start); });
  }

  /** snap frame `f` to the nearest target within `tol` frames; returns {f, hit} */
  function snapTo(f, targets, tol) {
    let best = null;
    for (const x of targets) if (Math.abs(x - f) <= tol && (best === null || Math.abs(x - f) < Math.abs(best - f))) best = x;
    return best === null ? { f, hit: null } : { f: best, hit: best };
  }
  function edges(p, skip) {
    const s = new Set([0]);
    for (const c of p.clips) if (!skip || !skip.has(c.id)) { s.add(c.start); s.add(end(c)); }
    for (const m of p.markers || []) s.add(m.t);
    return [...s];
  }

  /** move clips (with linked partners) by `d` frames; `trackFor` optionally maps a clip id to a new track (same kind).
      All-or-nothing: if any moved clip would overlap or start below 0, nothing changes. */
  function move(p, ids, d, trackFor) {
    const cs = expand(p, ids);
    if (!cs.length) return false;
    const skip = new Set(cs.map(c => c.id));
    const plan = cs.map(c => {
      let tr = (trackFor && trackFor[c.id]) || c.track;
      const tt = trackOf(p, tr);
      if (!tt || tt.kind !== trackOf(p, c.track).kind || tt.lock) tr = c.track;
      return { c, start: c.start + d, track: tr };
    });
    if (plan.some(x => trackOf(p, x.c.track).lock)) return false;
    if (plan.every(x => x.start === x.c.start && x.track === x.c.track)) return false;
    const tmp = clone(p);
    tmp.clips = tmp.clips.filter(c => !skip.has(c.id));
    for (const x of plan) {
      if (!free(tmp, x.track, x.start, dur(x.c))) return false;
      tmp.clips.push({ ...x.c, start: x.start, track: x.track });
    }
    for (const x of plan) { x.c.start = x.start; x.c.track = x.track; }
    return true;
  }

  /** trim the left ("l") or right ("r") edge of a clip (and its linked partners) by `d` frames, clamped to source
      length, neighbours and a 1-frame minimum. Returns the applied delta (0 = nothing changed). */
  function trim(p, id, side, d, lenOf) {
    const c0 = clipOf(p, id);
    if (!c0) return 0;
    const cs = group(p, c0);
    if (cs.some(c => trackOf(p, c.track).lock)) return 0;
    let lo = -Infinity, hi = Infinity;
    for (const c of cs) {
      const others = p.clips.filter(x => x.track === c.track && x.id !== c.id);
      if (side === "l") {
        hi = Math.min(hi, dur(c) - 1);
        lo = Math.max(lo, -c.start, isStill(c) ? -Infinity : -c.src_in);
        for (const o of others) if (end(o) <= c.start) lo = Math.max(lo, end(o) - c.start);
      } else {
        lo = Math.max(lo, 1 - dur(c));
        const max = lenOf ? lenOf(c.asset) : Infinity;
        hi = Math.min(hi, isStill(c) ? Infinity : max - c.src_out);
        for (const o of others) if (o.start >= end(c)) hi = Math.min(hi, o.start - end(c));
      }
    }
    const dd = Math.max(lo, Math.min(hi, d));
    if (!dd || !isFinite(dd)) return 0;
    for (const c of cs) {
      if (side === "l") {
        c.start += dd;
        if (isStill(c)) c.src_out -= dd; else c.src_in += dd;
        shiftCurves(c, dd);
      } else c.src_out += dd;
      if (c.fade_in != null) { c.fade_in = Math.min(c.fade_in, dur(c)); c.fade_out = Math.min(c.fade_out, dur(c)); }
    }
    return dd;
  }

  /** split every clip in `ids` (or, if empty, every unlocked clip) that strictly contains frame t. Linked pairs stay paired. */
  function split(p, ids, t) {
    const pool = ids && ids.length ? expand(p, ids) : p.clips.slice();
    const hit = pool.filter(c => c.start < t && end(c) > t && !trackOf(p, c.track).lock);
    if (!hit.length) return [];
    const links = {};
    const made = [];
    for (const c of hit) {
      const k = t - c.start;
      const b = { ...clone(c), id: uid("c"), start: t, src_in: c.src_in + k };
      if (isStill(c)) { b.src_in = c.src_in; b.src_out = c.src_in + (dur(c) - k); }
      shiftCurves(b, k);
      if (c.link) b.link = links[c.link] = links[c.link] || uid("L");
      for (const x of p.transitions || []) if (x.a === c.id) x.a = b.id;          // the outgoing transition now starts at the right piece
      c.src_out = c.src_in + k;
      if (c.fade_in != null) { c.fade_out = 0; b.fade_in = 0; c.fade_in = Math.min(c.fade_in, dur(c)); b.fade_out = Math.min(b.fade_out, dur(b)); }
      p.clips.push(b);
      made.push(b.id);
    }
    return made;
  }

  /** delete clips (with linked partners). ripple: close the gap on each affected track; what moves up takes its linked
      partners on other tracks along. Where that is impossible (no room, locked partner) the gap stays: returns "gap". */
  function remove(p, ids, ripple) {
    const cs = expand(p, ids).filter(c => !trackOf(p, c.track).lock);
    if (!cs.length) return false;
    const gone = new Set(cs.map(c => c.id));
    p.clips = p.clips.filter(c => !gone.has(c.id));
    if (!ripple) return true;
    const by = new Map();                                 // clip id -> frames to move up
    for (const o of p.clips) {
      const d = cs.reduce((n, c) => (c.track === o.track && o.start >= end(c) ? n + dur(c) : n), 0);
      if (d) for (const g of group(p, o)) by.set(g.id, Math.max(d, by.get(g.id) || 0));
    }
    const was = overlapsAny(p), old = p.clips.map(c => c.start);
    const stuck = p.clips.some(c => by.has(c.id) && (trackOf(p, c.track).lock || c.start < by.get(c.id)));
    if (!stuck) for (const c of p.clips) c.start -= by.get(c.id) || 0;
    if (stuck || (!was && overlapsAny(p))) { p.clips.forEach((c, i) => { c.start = old[i]; }); return "gap"; }
    return true;
  }

  function unlink(p, ids) {
    let ch = false;
    for (const c of expand(p, ids)) if (c.link) { delete c.link; ch = true; }
    return ch;
  }
  /** link exactly one video-ish and one audio clip */
  function link(p, ids) {
    const cs = ids.map(id => clipOf(p, id)).filter(Boolean);
    if (cs.length !== 2) return false;
    const kinds = cs.map(c => trackOf(p, c.track).kind).sort().join();
    if (kinds !== "audio,video") return false;
    const L = uid("L");
    cs.forEach(c => { c.link = L; });
    return true;
  }

  /** first track of `kind` (top-most) where [start, start+len) is free, preferring `prefer` */
  function findTrack(p, kind, start, len, prefer) {
    const ts = p.tracks.filter(t => t.kind === kind && !t.lock);
    const pt = ts.find(t => t.id === prefer);
    if (pt && free(p, pt.id, start, len)) return pt.id;
    const ok = (kind === "video" ? ts.slice().reverse() : ts).find(t => free(p, t.id, start, len));
    return ok ? ok.id : null;
  }
  function addTrack(p, kind) {
    const n = p.tracks.filter(t => t.kind === kind).length + 1;
    let id = kind[0] + n;
    while (trackOf(p, id)) id = kind[0] + uid("").slice(0, 4);
    const t = kind === "video" ? { id, kind, name: "V" + n, mute: false, lock: false }
      : { id, kind, name: "A" + n, mute: false, solo: false, lock: false, gain_db: 0, pan: 0 };
    if (kind === "video") p.tracks.unshift(t); else p.tracks.push(t);
    return id;
  }
  /** remove a track with its own clips; linked partners on other tracks stay (a link with nothing left to link goes) */
  function removeTrack(p, tid) {
    const t = trackOf(p, tid);
    if (!t || t.lock || p.tracks.filter(x => x.kind === t.kind).length < 2) return false;
    p.clips = p.clips.filter(c => c.track !== tid);
    for (const c of p.clips) if (c.link && group(p, c).length < 2) delete c.link;
    p.tracks = p.tracks.filter(x => x.id !== tid);
    return true;
  }

  /** change the project fps: every frame value is rescaled so clips keep their time. Start and end are rounded (not start
      and length), so clips that touch still touch and never overlap. */
  function setFps(p, nf) {
    const k = nf / p.settings.fps, r = v => Math.round(v * k);
    if (k === 1) return false;
    const span = ([a, b]) => [r(a), Math.max(r(a) + 1, r(b))];
    p.settings.fps = nf;
    const last = {};
    for (const c of p.clips.slice().sort((a, b) => a.start - b.start)) {
      const e = r(end(c)), si = r(c.src_in), so = r(c.src_out);
      c.start = Math.max(r(c.start), last[c.track] || 0);      // only a clip rounded up to one frame pushes the next one
      const d = Math.max(1, e - c.start);
      last[c.track] = c.start + d;
      c.src_in = Math.max(0, Math.min(si, so - d)); c.src_out = c.src_in + d;       // never past the end of the source
      if (c.fade_in != null) { c.fade_in = Math.min(d, r(c.fade_in)); c.fade_out = Math.min(d, r(c.fade_out)); }
      for (const n in c.curves || {}) c.curves[n] = c.curves[n].map(x => ({ ...x, t: r(x.t) }));
    }
    for (const x of p.transitions || []) x.dur = Math.max(2, r(x.dur));
    for (const m of p.markers || []) m.t = r(m.t);
    if (p.range) p.range = span(p.range);
    if (p.export_range) p.export_range = span(p.export_range);
    return true;
  }

  /** insert an asset at frame `start`. spec: {type, id, len, name, audio (video has sound), track?}.
      A video with sound becomes a linked video + audio pair. Returns the new clip ids or null when there is no room. */
  function addAsset(p, spec, start, prefTrack) {
    const len = Math.max(1, Math.round(spec.len));
    const vKind = spec.type === "audio" ? "audio" : "video";
    let main = findTrack(p, vKind, start, len, prefTrack);
    if (!main) main = addTrack(p, vKind);
    const ids = [];
    const base = { src_in: 0, src_out: len, start, name: spec.name || "" };
    if (vKind === "video") {
      const c = { ...base, id: uid("c"), track: main, asset: { type: spec.type, id: spec.id }, fit: "fit" };
      if (spec.type === "title") c.title = { text: spec.text || "", size: TITLE_SIZES.l, color: "#ffffff", pos: "center", box: false, wrap: true };
      p.clips.push(c); ids.push(c.id);
      if (spec.type === "video" && spec.audio) {
        let at = findTrack(p, "audio", start, len);
        if (!at) at = addTrack(p, "audio");
        const L = uid("L");
        c.link = L;
        const a = { ...base, id: uid("c"), track: at, asset: { type: "video_audio", id: spec.id }, link: L, gain_db: 0, pan: 0, fade_in: 0, fade_out: 0 };
        p.clips.push(a); ids.push(a.id);
      }
    } else {
      const a = { ...base, id: uid("c"), track: main, asset: { type: "audio", id: spec.id }, gain_db: 0, pan: 0, fade_in: 0, fade_out: 0 };
      p.clips.push(a); ids.push(a.id);
    }
    return ids;
  }

  // ---------------------------------------------------------------- placing on a chosen track
  const trackEnd = (p, tid) => clipsOn(p, tid).reduce((m, c) => Math.max(m, end(c)), 0);
  const kindOf = type => (type === "audio" || type === "video_audio" ? "audio" : "video");
  /** the track "append" and "at playhead" start from: the base (lowest) video track / the first audio track */
  function mainTrack(p, kind) {
    const ts = p.tracks.filter(t => t.kind === kind && !t.lock);
    return ts.length ? (kind === "video" ? ts[ts.length - 1] : ts[0]).id : null;
  }
  /** insert exactly where asked. target: {mode: "end"} after the last clip of the timeline, {mode: "new", at} on a new track,
      {mode: "track", track, at} on that track - at `at` if free there, else after its last clip (never silently elsewhere).
      Returns {ids, track, start} or null. */
  function placeAsset(p, spec, target) {
    const kind = kindOf(spec.type), len = Math.max(1, Math.round(spec.len));
    let tid, start;
    if (target.mode === "new") { tid = addTrack(p, kind); start = Math.max(0, Math.round(target.at || 0)); }
    else if (target.mode === "track") {
      const t = trackOf(p, target.track);
      if (!t || t.kind !== kind || t.lock) return null;
      tid = t.id;
      start = Math.max(0, Math.round(target.at || 0));
      if (!free(p, tid, start, len)) start = trackEnd(p, tid);
    } else {
      tid = mainTrack(p, kind) || addTrack(p, kind);
      start = projectEnd(p);
    }
    const ids = addAsset(p, spec, start, tid);
    return ids ? { ids, track: clipOf(p, ids[0]).track, start } : null;
  }

  // ---------------------------------------------------------------- generating a video for a stretch of the timeline
  /** LTX length for `len` frames at project fps F: the nearest generation fps, frames 8n+1 rounded up (so the video
      covers the range), at most 20 s / 481 frames. */
  function ltxSlot(len, F) {
    const fps = [24, 25, 48, 50].includes(F) ? F : F >= 49 ? 50 : F > 40 ? 48 : F >= 25 ? 25 : 24;
    const s = len / F, maxSec = Math.min(20, 481 / fps);
    const frames = Math.min(481, 8 * Math.max(1, Math.ceil((s * fps - 1) / 8 - 1e-9)) + 1);
    return { fps, frames, sec: Math.min(20, frames / fps), maxSec, ok: s <= maxSec + 1e-9 };
  }
  /** generation size with the project's aspect: long side 768-1280, both sides on the 32 grid */
  function ltxSize(w, h) {
    const long = Math.max(w, h), k = Math.min(1280, Math.max(768, long)) / long;
    return [w, h].map(v => Math.max(256, Math.round(v * k / 32 - 1e-6) * 32));            // ties go down, like Create's presets (1280x704)
  }
  /** put a generated picture over its range: on the top video track if it is free, shown and unlocked there, else on a
      new one above (so every further take of the same range gets a track of its own). No sound (the timeline already
      plays it). `from` is the timeline frame of the video's frame 0; `opts.skip` leaves out its first frames (a
      continuation repeats the last picture of its predecessor there), `opts.trackName` names a newly made track.
      Returns {ids, track, start, newTrack}. */
  function placeResult(p, spec, from, opts) {
    const o = opts || {};
    const len = Math.max(1, Math.round(spec.len)), skip = Math.max(0, Math.min(len - 1, Math.round(o.skip || 0)));
    // a video that would begin before 0 loses its head instead of moving: the frames stay where their sound is
    const cut = Math.max(skip, -Math.round(from)), start = Math.round(from) + cut, n = len - cut;
    if (n < 1) return null;
    const top = p.tracks.find(t => t.kind === "video");
    const reuse = top && !top.lock && !top.mute && free(p, top.id, start, n);
    const tid = reuse ? top.id : addTrack(p, "video");
    if (!reuse && o.trackName) trackOf(p, tid).name = String(o.trackName).slice(0, 24);
    const ids = addAsset(p, { ...spec, len: n, audio: false }, start, tid);
    const c = clipOf(p, ids[0]);
    c.fit = "fill";
    if (cut) { c.src_in = cut; c.src_out = cut + n; }
    return { ids, track: tid, start, newTrack: !reuse };
  }
  function _audioHash(fname) {
    const m = /^au?_([0-9a-f]{16})\./i.exec(String(fname || ""));
    return m ? m[1].toLowerCase() : "";
  }
  /** If an a2v video's source audio (or a slice/loop of it) is already on an audio track of project `p`,
      return `{ frame, clip, song, audioStart }` for the best matching timeline position, else null. */
  function findAudioMatch(p, vidItem, audLib, playhead, ignoreClipId) {
    const au = vidItem && vidItem.inputs && vidItem.inputs.audio;
    if (!p || !au || !au.file || !Array.isArray(audLib) || !audLib.length) return null;
    const fps = (p.settings && p.settings.fps) || 24;
    const rawHash = _audioHash(au.file);
    if (!rawHash) return null;
    const vidOrigin = audLib.find(x => _audioHash(x.file) === rawHash && x.origin && x.origin.draft_audio);
    const vidHash = vidOrigin ? (_audioHash(vidOrigin.origin.draft_audio) || rawHash) : rawHash;
    const vidStartSec = (vidOrigin ? (Number(vidOrigin.origin.start) || 0) : 0) + (Number(au.start) || 0);
    const vidDurSec = Number(au.duration) || Number(vidItem.sec) || ((vidItem.frames && vidItem.fps) ? vidItem.frames / vidItem.fps : 1);
    const vidLenF = Math.max(1, Math.floor(vidDurSec * fps + 1e-6));

    const byId = Object.create(null);
    for (const it of audLib) if (it && it.id) byId[it.id] = it;

    // a video clip (other than the one being aligned) already shows something where the video would go
    const coveredAt = frame => (p.clips || []).some(v => {
      if (ignoreClipId && v.id === ignoreClipId) return false;
      const vt = trackOf(p, v.track);
      return vt && vt.kind === "video" && v.start < frame + vidLenF && end(v) > frame;
    });
    const hits = [];
    for (const c of p.clips || []) {
      if (!c.asset || c.asset.type !== "audio") continue;
      const tr = trackOf(p, c.track);
      if (!tr || tr.kind !== "audio") continue;
      const it = byId[c.asset.id];
      if (!it) continue;
      const itHash = _audioHash(it.file);
      const itOrigHash = it.origin && it.origin.draft_audio ? _audioHash(it.origin.draft_audio) : "";
      let clipOriginSec = null;
      if (itHash && itHash === rawHash) {
        clipOriginSec = vidOrigin ? (Number(vidOrigin.origin.start) || 0) : 0;
      } else if (itOrigHash && itOrigHash === vidHash) {
        clipOriginSec = Number(it.origin.start) || 0;
      } else if (itHash && itHash === vidHash) {
        clipOriginSec = 0;
      } else {
        continue;
      }
      const clipSrcStart = clipOriginSec + (c.src_in || 0) / fps;
      const clipSrcEnd = clipOriginSec + (c.src_out || 0) / fps;
      const tol = 0.05;
      if (clipSrcEnd <= vidStartSec + tol || clipSrcStart >= vidStartSec + vidDurSec - tol) continue;
      const frame = c.start + Math.round((vidStartSec - clipSrcStart) * fps);
      if (frame + vidLenF <= 0) continue;                                     // a head before 0 is cut off when placing
      hits.push({ frame, clip: c, song: it.name || it.file || "", audioStart: vidStartSec, covered: coveredAt(frame) });
    }
    // Also match videos generated from a timeline mix of this project (recorded in drafts/origins.json)
    if (!hits.length && au.origin && au.origin.project && p.id && au.origin.project === p.id && au.origin.sec != null) {
      const originSec = (Number(au.origin.sec) || 0) + (Number(au.start) || 0);
      const frame = Math.round(originSec * fps);
      if (frame + vidLenF > 0) {
        const covered = coveredAt(frame);
        for (const c of p.clips || []) {
          if (!c.asset || c.asset.type !== "audio") continue;
          const tr = trackOf(p, c.track);
          if (!tr || tr.kind !== "audio") continue;
          if (c.start >= frame + vidLenF || end(c) <= frame) continue;
          const it = byId[c.asset.id];
          hits.push({ frame, clip: c, song: (it && (it.name || it.file)) || c.name || "", audioStart: originSec, covered });
        }
      }
    }
    if (!hits.length) return null;
    const ph = Number(playhead) || 0;
    hits.sort((a, b) => (a.covered - b.covered) || (Math.abs(a.frame - ph) - Math.abs(b.frame - ph)) || (a.frame - b.frame));
    return hits[0];
  }
  /** Align an existing video clip `clipId` to its matching audio clip on the timeline.
      `mode`: "start" | "end" | "both". Always keeps/restores exact audio sync (`start - src_in === match.frame`). */
  function alignToAudio(p, clipId, mode, match, srcLen) {
    const c = clipOf(p, clipId);
    if (!c || !match || !match.clip) return false;
    const tr = trackOf(p, c.track);
    if (!tr || tr.lock) return false;
    const maxLen = Math.max(1, Math.round(srcLen || dur(c)));
    const syncStart = Math.round(match.frame);
    const syncEnd = syncStart + maxLen;
    const audClip = match.clip;
    const targetStart = Math.max(audClip.start, syncStart);
    const targetEnd = Math.min(end(audClip), syncEnd);
    if (targetEnd <= targetStart) return false;

    const curDur = dur(c);
    const inSync = (c.start - (c.src_in || 0)) === syncStart;
    let newStart, newIn, newOut;
    if (mode === "both") {
      newStart = targetStart;
      newIn = Math.max(0, Math.min(maxLen - 1, targetStart - syncStart));
      newOut = Math.max(newIn + 1, Math.min(maxLen, targetEnd - syncStart));
    } else if (mode === "start") {
      newIn = Math.max(0, Math.min(maxLen - 1, targetStart - syncStart));
      newStart = syncStart + newIn;
      if (inSync && c.src_out > newIn) newOut = Math.min(maxLen, c.src_out);
      else newOut = Math.max(newIn + 1, Math.min(maxLen, newIn + curDur));
    } else if (mode === "end") {
      newOut = Math.max(1, Math.min(maxLen, targetEnd - syncStart));
      if (inSync && (c.src_in || 0) < newOut) {
        newIn = c.src_in || 0;
        newStart = c.start;
      } else {
        newIn = Math.max(0, newOut - curDur);
        newStart = syncStart + newIn;
      }
    } else {
      return false;
    }
    if (newStart < 0 || newOut <= newIn) return false;
    const newLen = newOut - newIn;
    if (c.start === newStart && c.src_in === newIn && c.src_out === newOut) return false;

    const grp = group(p, c);
    const ignore = new Set(grp.map(x => x.id));
    let vTid = c.track;
    if (!free(p, vTid, newStart, newLen, ignore)) {
      const top = p.tracks.find(t => t.kind === "video" && !t.lock && !t.mute && free(p, t.id, newStart, newLen, ignore));
      vTid = top ? top.id : addTrack(p, "video");
    }
    const dLeft = newIn - (c.src_in || 0);
    for (const x of grp) {
      let tid = x.id === c.id ? vTid : x.track;
      if (x.id !== c.id && !free(p, tid, newStart, newLen, ignore)) {
        const k = trackOf(p, x.track).kind;
        const alt = p.tracks.find(t => t.kind === k && !t.lock && free(p, t.id, newStart, newLen, ignore));
        tid = alt ? alt.id : addTrack(p, k);
      }
      x.track = tid;
      x.start = newStart;
      x.src_in = newIn;
      x.src_out = newOut;
      if (dLeft) shiftCurves(x, -dLeft);
    }
    prune(p);
    return true;
  }

  // ---------------------------------------------------------------- clipboard
  /** snapshot of clips (with linked partners) and the transitions among them */
  function copy(p, ids) {
    const cs = expand(p, ids);
    if (!cs.length) return null;
    const t0 = Math.min(...cs.map(c => c.start)), set = new Set(cs.map(c => c.id));
    return clone({ len: Math.max(...cs.map(end)) - t0, clips: cs.map(c => ({ ...c, start: c.start - t0, kind: trackOf(p, c.track).kind })),
      transitions: (p.transitions || []).filter(x => (x.a || x.b) && (!x.a || set.has(x.a)) && (!x.b || set.has(x.b))) });
  }
  /** insert a clipboard at frame `at`. Clips of one source track stay together: on the preferred track, else their own,
      else any free one of the same kind, else a new one. Returns the new ids. */
  function paste(p, board, at, prefTrack) {
    if (!board || !board.clips.length) return [];
    at = Math.max(0, Math.round(at));
    const map = {}, links = {}, tracks = {}, out = [];
    const pref = prefTrack && trackOf(p, prefTrack);
    for (const src of board.clips) {
      const { kind, ...c } = clone(src);
      if (!tracks[src.track]) {
        const own = board.clips.filter(x => x.track === src.track), taken = Object.values(tracks);
        const fits = id => { const t = trackOf(p, id); return t && t.kind === kind && !t.lock && !taken.includes(id) && own.every(x => free(p, id, at + x.start, dur(x))); };
        const want = pref && pref.kind === kind ? [pref.id] : [];
        tracks[src.track] = [...want, src.track, ...p.tracks.filter(t => t.kind === kind).map(t => t.id)].find(fits) || addTrack(p, kind);
      }
      c.start = at + c.start;
      c.track = tracks[src.track];
      map[c.id] = c.id = uid("c");
      if (c.link) c.link = links[c.link] = links[c.link] || uid("L");
      p.clips.push(c); out.push(c.id);
    }
    for (const x of board.transitions || []) {
      p.transitions = p.transitions || [];
      const a = x.a ? map[x.a] : null, b = x.b ? map[x.b] : null;
      p.transitions.push({ ...x, id: uid("t"), track: clipOf(p, a || b).track, a, b,
        ...(x.link ? { link: links[x.link] = links[x.link] || uid("X") } : {}) });
    }
    prune(p);
    return out;
  }
  /** a copy right behind the originals */
  function duplicate(p, ids) {
    const cs = expand(p, ids);
    if (!cs.length) return [];
    return paste(p, copy(p, ids), Math.max(...cs.map(end)));
  }

  /** the empty stretch around frame f on a track, or null (no clip after it = nothing to close) */
  function gapAt(p, tid, f) {
    const cs = clipsOn(p, tid);
    if (cs.some(c => c.start <= f && end(c) > f)) return null;
    const next = cs.find(c => c.start > f);
    if (!next) return null;
    const from = cs.filter(c => end(c) <= f).reduce((m, c) => Math.max(m, end(c)), 0);
    return { from, len: next.start - from };
  }
  /** pull everything behind the gap (and linked partners) forward by its length */
  function closeGap(p, tid, f) {
    const g = gapAt(p, tid, f);
    if (!g) return false;
    return move(p, clipsOn(p, tid).filter(c => c.start >= g.from + g.len).map(c => c.id), -g.len);
  }

  /** move the source window of a clip (and partners) by d frames without moving the clip; returns the applied delta */
  function slip(p, id, d, lenOf) {
    const c0 = clipOf(p, id);
    if (!c0 || isStill(c0)) return 0;
    const cs = group(p, c0);
    if (cs.some(c => trackOf(p, c.track).lock || isStill(c))) return 0;
    let lo = -Infinity, hi = Infinity;
    for (const c of cs) {
      lo = Math.max(lo, -c.src_in);
      hi = Math.min(hi, Math.max(0, (lenOf ? lenOf(c.asset) : Infinity) - c.src_out));
    }
    const dd = Math.max(lo, Math.min(hi, Math.round(d)));
    if (!dd || !isFinite(dd)) return 0;
    for (const c of cs) { c.src_in += dd; c.src_out += dd; }
    return dd;
  }

  /** reorder a track among the tracks of its kind (dir -1 up, +1 down) */
  function moveTrack(p, tid, dir) {
    const i = p.tracks.findIndex(t => t.id === tid);
    if (i < 0) return false;
    const j = i + dir;
    if (!p.tracks[j] || p.tracks[j].kind !== p.tracks[i].kind) return false;
    [p.tracks[i], p.tracks[j]] = [p.tracks[j], p.tracks[i]];
    return true;
  }

  // ---------------------------------------------------------------- markers, edit points, beats
  function toggleMarker(p, f) {
    p.markers = p.markers || [];
    const i = p.markers.findIndex(m => m.t === f);
    if (i >= 0) p.markers.splice(i, 1); else { p.markers.push({ t: f, label: "" }); p.markers.sort((a, b) => a.t - b.t); }
    return true;
  }
  /** previous (dir -1) / next (dir 1) clip edge or marker seen from frame f; null when there is none */
  function editPoint(p, f, dir) {
    const all = edges(p).sort((a, b) => a - b);
    const hit = dir > 0 ? all.find(x => x > f) : all.reverse().find(x => x < f);
    return hit === undefined ? null : hit;
  }
  /** beat positions in timeline frames for every audio clip whose asset has a tempo: gridOf(asset) -> {bpm, offset (s)} | null */
  function beats(p, gridOf, limit) {
    const F = p.settings.fps, out = new Set();
    for (const c of p.clips) {
      const g = trackOf(p, c.track).kind === "audio" ? gridOf(c.asset) : null;
      if (!g || !(g.bpm > 20)) continue;
      const step = 60 / g.bpm, t0 = c.src_in / F, t1 = c.src_out / F, off = g.offset || 0;
      for (let s = off + Math.ceil((t0 - off) / step - 1e-9) * step; s <= t1 + 1e-9 && out.size < (limit || 4000); s += step)
        out.add(c.start + Math.round(s * F) - c.src_in);
    }
    return [...out].sort((a, b) => a - b);
  }

  // ---------------------------------------------------------------- transitions and effects (see editor.prune)
  const XF = ["fade", "dissolve", "fadeblack", "fadewhite", "wipeleft", "wiperight", "wipeup", "wipedown", "slideleft", "slideright",
    "slideup", "slidedown", "circleopen", "circleclose", "radial", "smoothleft", "smoothright", "pixelize", "zoomin", "hblur"];
  const halves = d => { const L = Math.floor(d / 2); return [L, d - L]; };
  /** [L, R]: frames of x before and after its anchor. Between two clips it is centred on the cut. With one clip only
      (a or b null) it is an effect inside that clip: in from its start, or out up to its end. */
  const win = x => (!x.a ? [0, x.dur] : !x.b ? [x.dur, 0] : halves(x.dur));
  /** timeline frame the window of x hangs on: the start of clip b, else the end of clip a */
  function anchor(p, x) {
    const c = clipOf(p, x.b || x.a);
    return !c ? null : x.b ? c.start : end(c);
  }
  /** keep only valid transitions: clips touch on the transition's track, one per clip side, no overlap inside a clip.
      One-sided effects follow their clip to another track. Same rules as editor.prune */
  function prune(p) {
    const xs = p.transitions || [];
    const cand = [];
    for (const x of xs) {
      const a = x.a ? clipOf(p, x.a) : null, b = x.b ? clipOf(p, x.b) : null;
      if ((!x.a && !x.b) || (x.a && !a) || (x.b && !b)) continue;
      if (a && b && (a.track !== x.track || b.track !== x.track || end(a) !== b.start)) continue;
      cand.push({ x, a, b, t: b ? b.start : end(a), track: (b || a).track });
    }
    cand.sort((u, v) => u.t - v.t || (u.track < v.track ? -1 : u.track > v.track ? 1 : 0));
    const keep = [], ua = new Set(), ub = new Set();
    for (const { x, a, b, track } of cand) {
      if ((a && ua.has(a.id)) || (b && ub.has(b.id))) continue;
      let d = Math.round(x.dur);
      if (a) {
        const inc = keep.find(y => y.b === a.id), room = dur(a) - (inc ? win(inc)[1] : 0);
        d = Math.min(d, b ? 2 * room : room);
      }
      if (b) d = Math.min(d, a ? 2 * dur(b) : dur(b));
      if (d < 2) continue;
      keep.push({ ...x, track, a: a ? a.id : null, b: b ? b.id : null, dur: d });
      if (a) ua.add(a.id);
      if (b) ub.add(b.id);
    }
    const changed = JSON.stringify(keep) !== JSON.stringify(xs);
    p.transitions = keep;
    return changed;
  }
  /** clip id -> {pre, post, tin, tout} (frames shown before start / after end because of transitions) */
  function spans(p) {
    const o = {};
    for (const c of p.clips) o[c.id] = { pre: 0, post: 0, tin: null, tout: null };
    for (const x of p.transitions || []) {
      const [L, R] = win(x);
      if (o[x.a]) Object.assign(o[x.a], { post: R, tout: x });
      if (o[x.b]) Object.assign(o[x.b], { pre: L, tin: x });
    }
    return o;
  }
  /** cuts on a track: adjacent clip pairs */
  function cuts(p, tid) {
    const cs = clipsOn(p, tid), out = [];
    for (let i = 1; i < cs.length; i++) if (end(cs[i - 1]) === cs[i].start) out.push({ a: cs[i - 1], b: cs[i], t: cs[i].start });
    return out;
  }
  function nearestCut(p, tid, f, tol) {
    let best = null;
    for (const c of cuts(p, tid)) if (Math.abs(c.t - f) <= tol && (!best || Math.abs(c.t - f) < Math.abs(best.t - f))) best = c;
    return best;
  }
  const transOf = (p, id) => (p.transitions || []).find(x => x.id === id);
  const linkedTrans = (p, x) => (x.link ? (p.transitions || []).filter(y => y.link === x.link) : [x]);
  /** add (or retype) the transition at a cut; a video cut between linked clips also crossfades their sound. Returns its id. */
  function addTransition(p, tid, cut, type, d) {
    const tr = trackOf(p, tid);
    if (!tr || tr.lock) return null;
    const c = cuts(p, tid).find(x => x.t === cut);
    return c ? putTransition(p, tr, c.a, c.b, type, d) : null;
  }
  /** at one edge of a clip (side "in" | "out"): between the two clips where it touches a neighbour, else a one-sided effect */
  function addAtEdge(p, cid, side, type, d) {
    const c = clipOf(p, cid), tr = c && trackOf(p, c.track);
    if (!tr || tr.lock) return null;
    const cut = cuts(p, c.track).find(k => k.t === (side === "in" ? c.start : end(c)));
    if (cut) return putTransition(p, tr, cut.a, cut.b, type, d);
    return putTransition(p, tr, side === "in" ? null : c, side === "in" ? c : null, type, d);
  }
  /** the clip edge meant by frame f on a track: the nearer edge of the clip under f, else the nearest edge within tol */
  function edgeAt(p, tid, f, tol) {
    const cs = clipsOn(p, tid), under = cs.find(c => c.start <= f && end(c) > f);
    let best = null;
    for (const c of under ? [under] : cs) for (const [side, t] of [["in", c.start], ["out", end(c)]]) {
      const d = Math.abs(t - f);
      if ((under || d <= tol) && (!best || d < best.d)) best = { clip: c, side, t, d };
    }
    return best;
  }
  /** one transition per clip side: free the end of clip a and the start of clip b. On a video track the linked sound goes
      too; on an audio track only the sound is replaced and its picture partner stays. */
  function clearSides(p, tr, a, b) {
    for (const y of (p.transitions || []).filter(y => (a && y.a === a.id) || (b && y.b === b.id))) {
      if (tr.kind === "video") { removeTransition(p, y.id); continue; }
      p.transitions = p.transitions.filter(z => z.id !== y.id);
      if (y.link) for (const z of p.transitions) if (z.link === y.link) delete z.link;
    }
  }
  function putTransition(p, tr, a, b, type, d) {
    if (dur(a || b) < 2) return null;
    p.transitions = p.transitions || [];
    const ida = a ? a.id : null, idb = b ? b.id : null;
    let x = p.transitions.find(y => (y.a || null) === ida && (y.b || null) === idb);
    const typ = tr.kind === "video" ? (XF.includes(type) ? type : "fade") : "crossfade";
    if (x) {
      if (tr.kind === "video" && type) x.type = typ;
      if (d) linkedTrans(p, x).forEach(y => { y.dur = d; });
      prune(p);
      return x.id;
    }
    const before = p.transitions.map(y => ({ ...y }));
    clearSides(p, tr, a, b);
    x = { id: uid("t"), track: tr.id, a: ida, b: idb, type: typ, dur: d || 12 };
    p.transitions.push(x);
    if (tr.kind === "video") {                                          // the linked sound follows: same clips, same edges
      const sound = c => (c && c.link ? group(p, c).find(o => o.id !== c.id && trackOf(p, o.track).kind === "audio") : null);
      const pa = sound(a), pb = sound(b), one = pa || pb;
      const fits = (!a || (pa && end(pa) === end(a))) && (!b || (pb && pb.start === b.start)) && (!pa || !pb || (pa.track === pb.track && end(pa) === pb.start));
      if (one && fits && !trackOf(p, one.track).lock && !p.transitions.some(y => (pa && y.a === pa.id) || (pb && y.b === pb.id))) {
        x.link = uid("X");
        p.transitions.push({ id: uid("t"), track: one.track, a: pa ? pa.id : null, b: pb ? pb.id : null, type: "crossfade", dur: x.dur, link: x.link });
      }
    }
    prune(p);
    if (transOf(p, x.id)) return x.id;
    p.transitions = before;                                             // no room for it: nothing gets replaced
    return null;
  }
  function removeTransition(p, id) {
    const x = transOf(p, id);
    if (!x) return false;
    const gone = new Set(linkedTrans(p, x).map(y => y.id));
    p.transitions = p.transitions.filter(y => !gone.has(y.id));
    return true;
  }
  /** upd: {type, dur, audio:false} - duration applies to the linked sound crossfade too */
  function setTransition(p, id, upd) {
    const x = transOf(p, id);
    if (!x) return false;
    if (upd.type && trackOf(p, x.track).kind === "video" && XF.includes(upd.type)) x.type = upd.type;
    if (upd.dur) linkedTrans(p, x).forEach(y => { y.dur = Math.max(2, Math.round(upd.dur)); });
    if (upd.audio === false && x.link) {
      const L = x.link;
      p.transitions = p.transitions.filter(y => y.id === x.id || y.link !== L);
      delete x.link;
    }
    prune(p);
    return true;
  }
  /** what a track shows at frame f: {clip} or, inside a transition, {x, a, b, prog 0..1} (a or b null for an effect) */
  function at(p, tid, f) {
    for (const x of p.transitions || []) {
      if (x.track !== tid) continue;
      const t = anchor(p, x);
      if (t === null) continue;
      const [L, R] = win(x);
      if (f >= t - L && f < t + R) return { x, a: (x.a && clipOf(p, x.a)) || null, b: (x.b && clipOf(p, x.b)) || null, prog: (f - (t - L)) / x.dur };
    }
    const c = p.clips.find(x => x.track === tid && x.start <= f && end(x) > f);
    return c ? { clip: c } : null;
  }
  /** frozen frames a transition needs because a clip has no source material beyond its in/out point */
  function frozen(p, x, lenOf) {
    const a = clipOf(p, x.a), b = clipOf(p, x.b);
    if (!a || !b) return 0;
    const [L, R] = halves(x.dur);
    const fa = isStill(a) ? 0 : Math.max(0, R - Math.max(0, (lenOf ? lenOf(a.asset) : Infinity) - a.src_out));
    const fb = isStill(b) ? 0 : Math.max(0, L - b.src_in);
    return Math.max(fa, fb);
  }

  // ---------------------------------------------------------------- picture geometry (monitor, project pixels)
  /** [x, y, w, h] of a sw x sh source inside the W x H frame (same rules as the export's scale filter) */
  function fitRect(fit, sw, sh, W, H) {
    if (fit === "stretch" || !sw || !sh) return [0, 0, W, H];
    const k = fit === "fill" ? Math.max(W / sw, H / sh) : Math.min(W / sw, H / sh);
    const w = sw * k, h = sh * k;
    return [(W - w) / 2, (H - h) / 2, w, h];
  }
  /** geo: {sw, sh, inner?} - source size; `inner` [x, y, w, h] as fractions limits the box to the painted part (titles) */
  function innerRect(c, geo, W, H) {
    const r = c.fit === "fill" ? [0, 0, W, H] : fitRect(c.fit, geo.sw, geo.sh, W, H), i = geo.inner;   // "fill" is cropped to the frame
    return i ? [r[0] + i[0] * r[2], r[1] + i[1] * r[3], i[2] * r[2], i[3] * r[3]] : r;
  }
  const transformAt = (c, k) => ({ x: valueAt(c, "video", "x", k), y: valueAt(c, "video", "y", k), scale: valueAt(c, "video", "scale", k), rot: valueAt(c, "video", "rot", k) });
  const CROP_MAX = 95;
  /** crop of clip c at frame k as fractions {l, r, t, b}; the second edge of a pair gives way. Same as editor.crop_at */
  function cropAt(c, k) {
    const v = {};
    for (const e of "lrtb") v[e] = Math.max(0, Math.min(CROP_MAX, valueAt(c, "video", "crop_" + e, k)));
    v.r = Math.min(v.r, CROP_MAX - v.l); v.b = Math.min(v.b, CROP_MAX - v.t);
    return { l: v.l / 100, r: v.r / 100, t: v.t / 100, b: v.b / 100 };
  }
  /** rect [x, y, w, h] with the crop fractions cut away */
  const cutRect = (r, cr) => [r[0] + cr.l * r[2], r[1] + cr.t * r[3], r[2] * (1 - cr.l - cr.r), r[3] * (1 - cr.t - cr.b)];
  /** the part of the picture left after the crop, in untransformed frame pixels */
  const visibleRect = (c, geo, W, H, k) => cutRect(innerRect(c, geo, W, H), cropAt(c, k));
  /** a clip is a "tile" (own chain in preview and export) once it is cropped, rotated, moved or scaled - also by keys */
  const TILE_P = ["x", "y", "scale", "crop_l", "crop_r", "crop_t", "crop_b", "rot"];
  const tiled = c => TILE_P.some(n => keysOf(c, n).length || (c[n] != null && c[n] !== PARAMS.video[n].def)) || !!decorOf(c);
  /** tile look (not animatable), in frame pixels at the tile's settled size. Same table as editor.DECOR */
  const DECOR = { radius: { min: 0, max: 400, def: 0, step: 1 }, border_w: { min: 0, max: 100, def: 0, step: 1 },
    shadow: { min: 0, max: 1, def: 0, step: 0.05 }, shadow_blur: { min: 0, max: 200, def: 24, step: 1 },
    shadow_x: { min: -200, max: 200, def: 0, step: 1 }, shadow_y: { min: -200, max: 200, def: 12, step: 1 } };
  const BORDER_COLOR = "#ffffff";
  /** the clip's look with defaults filled in, or null without corners, border and shadow (= editor.decor) */
  function decorOf(c) {
    const d = {};
    for (const [k, v] of Object.entries(DECOR)) d[k] = c[k] == null ? v.def : c[k];
    if (d.radius <= 0 && d.border_w <= 0 && d.shadow <= 0) return null;
    d.border_color = c.border_color || BORDER_COLOR;
    return d;
  }
  /** set one look value (clamped; the default is not stored) */
  function setDecor(c, name, v) {
    if (name === "border_color") { if (/^#[0-9a-f]{6}$/i.test(v) && v.toLowerCase() !== BORDER_COLOR) c.border_color = v.toLowerCase(); else delete c.border_color; return; }
    const d = DECOR[name];
    v = Math.max(d.min, Math.min(d.max, +v || 0));
    if (v === d.def) delete c[name]; else c[name] = v;
  }
  /** the value a tile settles at, for sizes that cannot follow keys: static value, or the largest scale key (motion
      presets start or end tiny) / the last key of anything else (= editor.settled) */
  function settled(c, name) {
    const ks = keysOf(c, name);
    if (!ks.length) return c[name] == null ? PARAMS.video[name].def : c[name];
    return name === "scale" ? Math.max(...ks.map(k => k.v)) : ks[ks.length - 1].v;
  }
  /** look that is actually drawn: none while the crop is animated (corners and border could not follow it) */
  const lookOf = c => (["l", "r", "t", "b"].some(e => keysOf(c, "crop_" + e).length) ? null : decorOf(c));
  /** the look in tile pixels (the tile before its scale; rw x rh): corner radius, border width, shadow sigma, the shadow
      offset turned back by the tile's rotation and the margin the shadow needs (= editor_export.look_geometry) */
  function lookGeometry(c, d, rw, rh) {
    const s = Math.max(0.05, settled(c, "scale")), half = Math.min(rw, rh) / 2;
    const g = { r: Math.min(half, d.radius / s), b: Math.min(half, d.border_w / s), sig: 0, ox: 0, oy: 0, m: 0 };
    if (d.shadow > 0) {
      const a = settled(c, "rot") * Math.PI / 180, dx = d.shadow_x / s, dy = d.shadow_y / s;
      g.ox = dx * Math.cos(a) + dy * Math.sin(a); g.oy = -dx * Math.sin(a) + dy * Math.cos(a);
      g.sig = d.shadow_blur / 2 / s;
      const need = 3 * g.sig + Math.max(Math.abs(g.ox), Math.abs(g.oy)), cap = Math.max(rw, rh);
      if (need > cap) { const f = cap / need; g.sig *= f; g.ox *= f; g.oy *= f; }    // a tiny tile with a big shadow: margin at most its size
      g.m = Math.ceil((3 * g.sig + Math.max(Math.abs(g.ox), Math.abs(g.oy))) / 2) * 2 + 2;
    }
    return g;
  }
  /** two clips that show as the very same tile (fixed, straight, opaque videos at one place; ga / gb: their source sizes):
      a transition between them runs inside the tile. Same as editor_export.same_tile */
  function sameTile(a, b, ga, gb) {
    if (a.asset.type !== "video" || b.asset.type !== "video" || !ga || !gb || ga.sw !== gb.sw || ga.sh !== gb.sh) return false;
    if ((a.fit || "fit") !== (b.fit || "fit")) return false;
    const fixed = c => tiled(c) && ![...TILE_P, "opacity"].some(n => keysOf(c, n).length) && (c.opacity == null || c.opacity === 1) && !c.rot;
    const v = (c, n) => (c[n] == null ? PARAMS.video[n].def : c[n]);
    const look = c => JSON.stringify(decorOf(c));
    return fixed(a) && fixed(b) && TILE_P.every(n => v(a, n) === v(b, n)) && look(a) === look(b);
  }
  /** where clip c is seen at clip-relative frame k: centre, size and rotation of its visible part. The frame is scaled
      about its centre and moved; the crop never moves the picture; the rotation turns about the visible centre. */
  function boxOf(c, geo, W, H, k) {
    const t = transformAt(c, k), v = visibleRect(c, geo, W, H, k);
    return { cx: W / 2 + t.x + t.scale * (v[0] + v[2] / 2 - W / 2), cy: H / 2 + t.y + t.scale * (v[1] + v[3] / 2 - H / 2), w: v[2] * t.scale, h: v[3] * t.scale, rot: t.rot };
  }
  /** point (x, y) turned by -rot about the box centre: box-aligned coordinates */
  function unturn(b, x, y) {
    const a = -(b.rot || 0) * Math.PI / 180, dx = x - b.cx, dy = y - b.cy;
    return { x: b.cx + dx * Math.cos(a) - dy * Math.sin(a), y: b.cy + dx * Math.sin(a) + dy * Math.cos(a) };
  }
  const inBox = (b, x, y) => { const q = unturn(b, x, y); return Math.abs(q.x - b.cx) <= b.w / 2 && Math.abs(q.y - b.cy) <= b.h / 2; };
  /** the four corners tl, tr, br, bl of a (turned) box */
  function cornersOf(b) {
    const a = (b.rot || 0) * Math.PI / 180, co = Math.cos(a), si = Math.sin(a);
    return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([sx, sy]) => {
      const dx = sx * b.w / 2, dy = sy * b.h / 2;
      return { x: b.cx + dx * co - dy * si, y: b.cy + dx * si + dy * co };
    });
  }
  /** axis-aligned rectangle around a (turned) box, as a box without rotation */
  function boundsOf(b) {
    if (!b.rot) return { cx: b.cx, cy: b.cy, w: b.w, h: b.h };
    const p = cornersOf(b), xs = p.map(q => q.x), ys = p.map(q => q.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    return { cx: (x0 + x1) / 2, cy: (y0 + y1) / 2, w: x1 - x0, h: y1 - y0 };
  }
  /** x / y / scale that put the visible centre of clip c at (cx, cy) with the given scale */
  function placeAt(c, geo, W, H, k, cx, cy, scale) {
    const v = visibleRect(c, geo, W, H, k);
    return { scale, x: cx - W / 2 - scale * (v[0] + v[2] / 2 - W / 2), y: cy - H / 2 - scale * (v[1] + v[3] / 2 - H / 2) };
  }
  /** transform after scaling transform t by factor f while the point `a` stays where it is */
  function scaleAbout(t, W, H, a, f) {
    const s = clampP("video", "scale", t.scale * f), g = s / t.scale;
    return { scale: s, x: a.x + (W / 2 + t.x - a.x) * g - W / 2, y: a.y + (H / 2 + t.y - a.y) * g - H / 2 };
  }
  /** scale factor for a corner that started at `from` and is dragged to `to`, measured along the diagonal from the anchor */
  function dragFactor(a, from, to) {
    const dx = from.x - a.x, dy = from.y - a.y, n = dx * dx + dy * dy;
    return n ? Math.max(0.001, ((to.x - a.x) * dx + (to.y - a.y) * dy) / n) : 1;
  }
  /** pull the edges or centre of a box (its bounds when turned) onto frame edges, thirds and centre, onto the edges and
      centres of `opt.others` (boxes of the other pictures) and to `opt.gap` beside edges; -> {dx, dy, gx, gy}
      (g*: the guide that caught, else null) */
  function snapBox(b, W, H, tol, opt) {
    const o = opt || {}, gap = o.gap || 0, bb = boundsOf(b);
    const xs = [0, W / 3, W / 2, 2 * W / 3, W], ys = [0, H / 3, H / 2, 2 * H / 3, H];
    if (gap) { xs.push(gap, W - gap); ys.push(gap, H - gap); }
    for (const q of o.others || []) {
      const r = boundsOf(q), x0 = r.cx - r.w / 2, x1 = r.cx + r.w / 2, y0 = r.cy - r.h / 2, y1 = r.cy + r.h / 2;
      xs.push(x0, r.cx, x1); ys.push(y0, r.cy, y1);
      if (gap) { xs.push(x0 - gap, x1 + gap); ys.push(y0 - gap, y1 + gap); }
    }
    const one = (c, size, lines) => {
      let best = null;
      for (const g of lines) for (const p of [c - size / 2, c, c + size / 2]) if (Math.abs(g - p) <= tol && (!best || Math.abs(g - p) < Math.abs(best.d))) best = { d: g - p, g };
      return best || { d: 0, g: null };
    };
    const x = one(bb.cx, bb.w, xs), y = one(bb.cy, bb.h, ys);
    return { dx: x.d, dy: y.d, gx: x.g, gy: y.g };
  }
  /** static value, or a key at clip-relative frame k as soon as the parameter is animated (volume always uses keys) */
  function setParam(c, kind, name, k, v) {
    v = clampP(kind, name, v);
    if (keysOf(c, name).length || name === "volume") return setKey(c, kind, name, k, v);
    if (name !== "pan" && v === PARAMS[kind][name].def) delete c[name]; else c[name] = v;
    return true;
  }
  /** write the given parts of a transform; parameters that keep their value are not touched */
  function setTransform(c, k, t) {
    let ch = false;
    for (const name of ["x", "y", "scale", "rot", "crop_l", "crop_r", "crop_t", "crop_b"]) {
      if (t[name] == null) continue;
      const v = clampP("video", name, name === "scale" ? Math.round(t[name] * 10000) / 10000 : name === "x" || name === "y" ? Math.round(t[name]) || 0 : Math.round(t[name] * 100) / 100 || 0);
      if (v === valueAt(c, "video", name, k)) continue;
      setParam(c, "video", name, k, v); ch = true;
    }
    return ch;
  }
  // ---------------------------------------------------------------- titles: `size` (% of the frame height) is the one number
  const TITLE_SIZE = [1, 40], TITLE_SIZES = { s: 3.5, m: 5, l: 7, xl: 10 };
  /** a fixed zoom on a title (dragged on the monitor, arranged from the menu) becomes its font size; the text stays where
      it is. An animated zoom is left alone. */
  function bakeTitle(p, c) {
    if (!c.title || keysOf(c, "scale").length) return false;
    const s = baseOf(c, "video", "scale");
    if (s === 1) return false;
    const W = p.settings.w, H = p.settings.h, old = c.title.size || 12;
    const size = Math.max(TITLE_SIZE[0], Math.min(TITLE_SIZE[1], Math.round(old * s * 100) / 100)), rest = s * old / size;
    // top and bottom titles sit at a margin: zooming about the frame centre moved them towards or away from it
    const m = Math.round(Math.min(W, H) * 0.06), edge = c.title.pos === "top" ? m - H / 2 : c.title.pos === "bottom" ? H / 2 - m : 0;
    const dy = Math.round((s - rest) * edge);
    c.title = { ...c.title, size };
    if (Math.abs(rest - 1) < 0.001) delete c.scale; else c.scale = Math.round(rest * 10000) / 10000;
    if (dy) {
      if (keysOf(c, "y").length) c.curves.y = c.curves.y.map(k => ({ ...k, v: k.v + dy }));
      else { const y = Math.round(baseOf(c, "video", "y") + dy); if (y) c.y = y; else delete c.y; }
    }
    return true;
  }
  /** give every other title the look of title `id`: size, colour and box, with `place` also the position on the frame */
  function styleTitles(p, id, place) {
    const src = clipOf(p, id);
    if (!src || !src.title) return 0;
    bakeTitle(p, src);
    let n = 0;
    for (const c of p.clips) {
      if (c === src || !c.title || (trackOf(p, c.track) || {}).lock) continue;
      const before = JSON.stringify(c);
      bakeTitle(p, c);
      c.title = { ...c.title, size: src.title.size, color: src.title.color, box: src.title.box };
      if (!keysOf(c, "scale").length) { if (src.scale != null && !keysOf(src, "scale").length) c.scale = src.scale; else delete c.scale; }
      if (place) {
        c.title.pos = src.title.pos;
        for (const k of ["x", "y"]) if (!keysOf(c, k).length) { if (src[k] != null) c[k] = src[k]; else delete c[k]; }
      }
      if (JSON.stringify(c) !== before) n++;
    }
    return n;
  }

  const PLACES = ["center", "tl", "tr", "bl", "br"];
  /** one-click arrangements. op: a PLACES entry, {size: factor}, "original" (1 source pixel = 1 frame pixel) or "reset" */
  function arrange(c, geo, W, H, k, op) {
    if (op === "reset") return setTransform(c, k, { x: 0, y: 0, scale: 1, rot: 0, crop_l: 0, crop_r: 0, crop_t: 0, crop_b: 0 });
    const before = boxOf(c, geo, W, H, k), t = transformAt(c, k), r = visibleRect(c, geo, W, H, k);
    let scale = t.scale;
    if (op === "original") {
      const fk = c.fit === "fill" ? Math.max(W / geo.sw, H / geo.sh) : Math.min(W / geo.sw, H / geo.sh);
      scale = 1 / fk;
    } else if (op.size) scale = op.size;
    else if (op !== "center" && (before.w > W * 0.7 || before.h > H * 0.7)) scale = t.scale * Math.min(W * 0.4 / before.w, H * 0.4 / before.h);   // a corner needs a small picture
    scale = clampP("video", "scale", scale);
    const w = r[2] * scale, h = r[3] * scale, m = Math.round(Math.min(W, H) * 0.04);
    let cx = before.cx, cy = before.cy;
    if (op === "center") { cx = W / 2; cy = H / 2; }
    else if (typeof op === "string" && op !== "original") {
      cx = op[1] === "l" ? m + w / 2 : W - m - w / 2;
      cy = op[0] === "t" ? m + h / 2 : H - m - h / 2;
    }
    return setTransform(c, k, placeAt(c, geo, W, H, k, cx, cy, scale));
  }

  // ---------------------------------------------------------------- tiles: cells, align, distribute
  /** cell name -> [columns, rows, column, row] */
  const CELLS = { full: [1, 1, 0, 0], l: [2, 1, 0, 0], r: [2, 1, 1, 0], t: [1, 2, 0, 0], b: [1, 2, 0, 1],
    tl: [2, 2, 0, 0], tr: [2, 2, 1, 0], bl: [2, 2, 0, 1], br: [2, 2, 1, 1],
    c1: [3, 1, 0, 0], c2: [3, 1, 1, 0], c3: [3, 1, 2, 0], r1: [1, 3, 0, 0], r2: [1, 3, 0, 1], r3: [1, 3, 0, 2] };
  /** [x, y, w, h] of a cell; `gap` pixels around and between the cells */
  function cellRect(cell, W, H, gap) {
    const [n, m, i, j] = CELLS[cell] || CELLS.full, g = gap || 0;
    const w = (W - g * (n + 1)) / n, h = (H - g * (m + 1)) / m;
    return [g + i * (w + g), g + j * (h + g), w, h];
  }
  /** make clip c cover a cell: scaled to cover it, the overflow cut away evenly, straight */
  function fillCell(c, geo, W, H, k, cell, gap) {
    const P = innerRect(c, geo, W, H), r = cellRect(cell, W, H, gap);
    const s = clampP("video", "scale", Math.max(r[2] / P[2], r[3] / P[3]));
    const cx = Math.max(0, (1 - r[2] / (P[2] * s)) / 2) * 100, cy = Math.max(0, (1 - r[3] / (P[3] * s)) / 2) * 100;
    let ch = setTransform(c, k, { rot: 0, crop_l: cx, crop_r: cx, crop_t: cy, crop_b: cy });
    ch = setTransform(c, k, placeAt(c, geo, W, H, k, r[0] + r[2] / 2, r[1] + r[3] / 2, s)) || ch;
    return ch;
  }
  /** items: [{c, geo, k}]. how: l, hc, r, t, vc, b - against the box around all of them (one item: against the frame) */
  function align(items, W, H, how) {
    const bs = items.map(it => boundsOf(boxOf(it.c, it.geo, W, H, it.k)));
    const ref = items.length === 1 ? [0, 0, W, H] : (() => {
      const x0 = Math.min(...bs.map(b => b.cx - b.w / 2)), x1 = Math.max(...bs.map(b => b.cx + b.w / 2));
      const y0 = Math.min(...bs.map(b => b.cy - b.h / 2)), y1 = Math.max(...bs.map(b => b.cy + b.h / 2));
      return [x0, y0, x1 - x0, y1 - y0];
    })();
    let ch = false;
    items.forEach((it, i) => {
      const b = bs[i], t = transformAt(it.c, it.k);
      const dx = how === "l" ? ref[0] - (b.cx - b.w / 2) : how === "r" ? ref[0] + ref[2] - (b.cx + b.w / 2) : how === "hc" ? ref[0] + ref[2] / 2 - b.cx : 0;
      const dy = how === "t" ? ref[1] - (b.cy - b.h / 2) : how === "b" ? ref[1] + ref[3] - (b.cy + b.h / 2) : how === "vc" ? ref[1] + ref[3] / 2 - b.cy : 0;
      if (dx || dy) ch = setTransform(it.c, it.k, { x: t.x + dx, y: t.y + dy }) || ch;
    });
    return ch;
  }
  /** equal space between three or more pictures along "h" or "v"; the outer two stay */
  function distribute(items, W, H, axis) {
    if (items.length < 3) return false;
    const h = axis === "h", L = it => { const b = boundsOf(boxOf(it.c, it.geo, W, H, it.k)); return { it, a: (h ? b.cx - b.w / 2 : b.cy - b.h / 2), n: h ? b.w : b.h }; };
    const xs = items.map(L).sort((p, q) => p.a + p.n / 2 - (q.a + q.n / 2));
    const first = xs[0], last = xs[xs.length - 1];
    const space = (last.a + last.n - first.a - xs.reduce((m, q) => m + q.n, 0)) / (xs.length - 1);
    let at = first.a + first.n + space, ch = false;
    for (const q of xs.slice(1, -1)) {
      const t = transformAt(q.it.c, q.it.k), d = at - q.a;
      if (Math.abs(d) >= 0.5) ch = setTransform(q.it.c, q.it.k, h ? { x: t.x + d } : { y: t.y + d }) || ch;
      at += q.n + space;
    }
    return ch;
  }

  // ---------------------------------------------------------------- motion presets: plain keyframes, edited like any others
  const MOTIONS = ["fly_l", "fly_r", "fly_t", "fly_b", "zoom", "pop"];
  /** keys that bring clip c in ("in": its first `n` frames) or take it out ("out": its last ones) from where it is.
      Only keys inside that window are replaced; a clip shorter than two windows gives each side half of it. */
  function motion(c, geo, W, H, preset, side, n) {
    const len = dur(c);
    let d = Math.max(1, Math.min(n || 12, len));
    if (len < 2 * d) d = Math.max(1, Math.floor(len / 2));
    const a = side === "in" ? 0 : len - d, b = side === "in" ? d : len, rest = side === "in" ? b : a;
    const t = transformAt(c, rest), bb = boundsOf(boxOf(c, geo, W, H, rest)), op = valueAt(c, "video", "opacity", rest);
    const away = {};                                     // parameter -> value outside the picture / invisible
    if (preset === "fly_l") away.x = t.x - (bb.cx + bb.w / 2) - 2;
    else if (preset === "fly_r") away.x = t.x + (W - (bb.cx - bb.w / 2)) + 2;
    else if (preset === "fly_t") away.y = t.y - (bb.cy + bb.h / 2) - 2;
    else if (preset === "fly_b") away.y = t.y + (H - (bb.cy - bb.h / 2)) + 2;
    else if (preset === "zoom") { away.scale = PARAMS.video.scale.min; away.opacity = 0; }
    else if (preset === "pop") away.scale = PARAMS.video.scale.min;
    else return false;
    const restOf = { x: t.x, y: t.y, scale: t.scale, opacity: op };
    for (const name of Object.keys(away)) {
      const keep = keysOf(c, name).filter(q => q.t < a || q.t > b);
      c.curves = { ...(c.curves || {}), [name]: keep };
      const v0 = name === "x" || name === "y" ? Math.round(away[name]) : away[name], v1 = restOf[name];
      if (preset === "pop" && name === "scale") {
        const big = Math.min(PARAMS.video.scale.max, v1 * 1.12);
        if (side === "in") { setKey(c, "video", name, a, v0, "out"); setKey(c, "video", name, a + Math.round(d * 0.7), big, "inout"); setKey(c, "video", name, b, v1); }
        else { setKey(c, "video", name, a, v1, "inout"); setKey(c, "video", name, a + Math.round(d * 0.3), big, "in"); setKey(c, "video", name, b, v0); }
      } else if (side === "in") { setKey(c, "video", name, a, v0, "out"); setKey(c, "video", name, b, v1); }
      else { setKey(c, "video", name, a, v1, "in"); setKey(c, "video", name, b, v0); }
      if (name !== "volume") delete c[name];             // the keys carry the value now
    }
    return true;
  }

  // ---------------------------------------------------------------- loop playback
  const MIN_LOOP = 4;
  /** [a, b) that loop playback repeats: the in/out range, else the whole timeline; null when too short to loop */
  function loopRange(p) {
    const r = p.range || [0, projectEnd(p)];
    return r[1] - r[0] >= MIN_LOOP ? [r[0], r[1]] : null;
  }
  /** playhead after `el` frames of playback that started at t0 (inside [a, b)) and wraps at b; n counts the wraps */
  function loopPos(el, t0, a, b) {
    const first = b - t0, len = b - a;
    if (el < first) return { f: t0 + el, n: 0 };
    const n = Math.floor((el - first) / len);
    return { f: a + Math.max(0, el - first - n * len), n: n + 1 };
  }
  /** the part of clip c (with its transition handles sp) that sounds while the timeline plays [from, to):
      k0..k1 clip-relative frames, at = frames after `from` where it begins; null when it is silent there */
  function segment(c, sp, from, to) {
    const k0 = Math.max(-sp.pre, from - c.start) || 0, k1 = Math.min(dur(c) + sp.post, to - c.start);
    return k1 > k0 ? { k0, k1, at: Math.max(0, c.start + k0 - from) } : null;
  }

  const db2lin = db => Math.pow(10, db / 20);
  /** constant-power pan, unity at the centre (same as editor_export.pan_gains) */
  function panGains(pan) {
    const a = (Math.max(-1, Math.min(1, pan || 0)) + 1) * Math.PI / 4;
    return [Math.cos(a) * Math.SQRT2, Math.sin(a) * Math.SQRT2];
  }
  /** clip envelope (linear gain) at clip-relative frame k, same maths as editor_export.envelope:
      gain, linear fades on the body, equal-power crossfades over transitions (k may run into the handles) */
  function envAt(c, k, sp) {
    sp = sp || { pre: 0, post: 0 };
    const d = dur(c);
    if (k < -sp.pre || k >= d + sp.post) return 0;
    let g = db2lin((c.gain_db || 0) + curveAt(keysOf(c, "volume"), k, 0, PARAMS.audio.volume));
    if (k >= 0 && k < d) {
      if (c.fade_in > 0 && k < c.fade_in) g *= k / c.fade_in;
      if (c.fade_out > 0 && k > d - c.fade_out) g *= (d - k) / c.fade_out;
    }
    const cl = v => Math.max(0, Math.min(1, v));
    if (sp.tin) { const [L, R] = win(sp.tin); if (k < R) g *= Math.sin(cl((k + L) / sp.tin.dur) * Math.PI / 2); }
    if (sp.tout) { const [L] = win(sp.tout); if (k >= d - L) g *= Math.cos(cl((k - (d - L)) / sp.tout.dur) * Math.PI / 2); }
    return g;
  }

  return { dur, end, uid, clone, trackOf, clipOf, clipsOn, projectEnd, group, expand, free, overlapsAny, snapTo, edges,
    move, trim, split, remove, unlink, link, findTrack, addTrack, removeTrack, setFps, addAsset, loopRange, loopPos, segment, db2lin, panGains, envAt,
    XF, halves, win, anchor, prune, spans, cuts, nearestCut, edgeAt, transOf, addTransition, addAtEdge, removeTransition, setTransition, at, frozen,
    isStill, TITLE_SIZE, TITLE_SIZES, bakeTitle, styleTitles, PARAMS, EASES, BEZ_DEF, BEZ_Y, cpOf, clampCp, curveAt, keysOf, baseOf, valueAt, setKey, moveKey, insertKey, removeKey, clearCurve, shiftCurves,
    CELLS, cellRect, fillCell, align, distribute, MOTIONS, motion, fitRect, innerRect, cutRect, boxOf, inBox, CROP_MAX, cropAt, visibleRect, tiled, sameTile, DECOR, BORDER_COLOR, decorOf, setDecor, settled, lookOf, lookGeometry, cornersOf, boundsOf, placeAt, transformAt, scaleAbout, dragFactor, snapBox, setParam, setTransform, arrange, PLACES,
    trackEnd, kindOf, mainTrack, placeAsset, ltxSlot, ltxSize, placeResult, findAudioMatch, alignToAudio, copy, paste, duplicate, gapAt, closeGap, slip, moveTrack, toggleMarker, editPoint, beats };
})();
if (typeof module !== "undefined") module.exports = EdModel;
