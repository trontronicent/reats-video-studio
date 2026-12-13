/* Editor timeline: one canvas (ruler + lanes) beside DOM track headers. Draws clips with thumbnails / waveforms,
   handles scrub, select, move (also across tracks of the same kind), edge trim, snapping and drops from the bin.
   Mutations go through host.preview(fn) during a drag and host.commit(fn) at the end, so one gesture = one undo step. */
const EdTimeline = (() => {
  const M = EdModel;
  const RULER = 26, TH = { video: 58, audio: 50 }, TH_MIN = 36, TH_MAX = 240, EDGE = 7, SNAP_PX = 8;
  const LS_TH = "vs_ed_th";
  let cv, g, host, wrap;
  let ppf = 4, scroll = 0;                  // pixels per frame, first visible frame
  let drag = null, hover = null, hoverKey = null, hoverCurve = null, hud = null, snapHit = null, dropAt = null, needFit = false;
  const thumbs = new Map(), peaks = new Map(), strips = new Map();
  // track heights per project and track ("<project>:<track>"): track ids repeat across projects
  const TH_KEEP = 400;                       // newest entries kept, so the value stays small (it is mirrored to the studio)
  let trackHs = {};
  try { trackHs = JSON.parse(localStorage.getItem(LS_TH) || "{}") || {}; } catch (e) { trackHs = {}; }
  for (const k of Object.keys(trackHs)) if (!k.includes(":")) delete trackHs[k];      // entries of the old shared form
  const thKey = tid => { const p = host && host.project(); return ((p && p.id) || "") + ":" + tid; };
  const saveTrackHs = () => {
    const ks = Object.keys(trackHs);
    for (const k of ks.slice(0, Math.max(0, ks.length - TH_KEEP))) delete trackHs[k];
    try { localStorage.setItem(LS_TH, JSON.stringify(trackHs)); } catch (e) { }
  };
  const setH = (tid, h) => { const k = thKey(tid); delete trackHs[k]; trackHs[k] = h; };      // re-insert: newest last
  const stored = tr => { const v = tr && trackHs[thKey(tr.id)]; return typeof v === "number" && v >= TH_MIN && v <= TH_MAX ? v : null; };
  // video tracks nobody sized by hand share the visible height: they shrink (down to TH_MIN) until every track fits.
  // Audio tracks keep their height: their head holds a second row (the gain slider)
  let autoK = 1;
  const trackH = tr => stored(tr) ?? ((tr && tr.kind) === "audio" ? TH.audio : Math.max(TH_MIN, Math.round(TH.video * autoK)));
  function autoFit() {
    const p = host && host.project(), box = wrap && wrap.parentElement;
    let k = 1;
    if (p && box && box.clientHeight) {
      let fixed = 0, flex = 0;
      for (const tr of p.tracks) {
        const v = stored(tr);
        if (v != null) fixed += v; else if (tr.kind === "audio") fixed += TH.audio; else flex += TH.video;
      }
      if (flex) k = Math.max(TH_MIN / TH.video, Math.min(1, (box.clientHeight - RULER - fixed) / flex));
    }
    if (Math.abs(k - autoK) < 0.005) return false;
    autoK = k;
    return true;
  }
  function setTrackH(tid, h) {
    const clamped = Math.max(TH_MIN, Math.min(TH_MAX, Math.round(h)));
    setH(tid, clamped);
    saveTrackHs();
    size();
    return clamped;
  }
  function resetTrackH(tid) {
    delete trackHs[thKey(tid)];
    saveTrackHs();
    size();
  }
  function scaleTracks(delta) {
    if (!P()) return;
    for (const tr of P().tracks) setH(tr.id, Math.max(TH_MIN, Math.min(TH_MAX, Math.round(trackH(tr) + delta))));
    saveTrackHs();
    size();
    host && host.headsResized && host.headsResized();
  }

  function init(canvas, h) {
    cv = canvas; g = cv.getContext("2d"); host = h; wrap = cv.parentElement;
    cv.addEventListener("pointerdown", down);
    cv.addEventListener("pointermove", movePtr);
    cv.addEventListener("pointerup", up);
    cv.addEventListener("pointercancel", up);
    cv.addEventListener("pointerleave", () => { if (!drag) { hover = null; hoverKey = null; hoverCurve = null; cv.style.cursor = ""; draw(); } });
    cv.addEventListener("wheel", wheel, { passive: false });
    cv.addEventListener("dblclick", e => {
      const h = hit(e);
      if (!h || !h.clip) return;
      host.select([h.clip.id], false);
      if (h.key) { host.openCurves(h.clip.id, h.key.name); return; }
      if (h.curve && !M.trackOf(P(), h.clip.track).lock) {
        host.addKey && host.addKey(h.clip.id, h.curve.name, h.curve.t, h.curve.v);
      }
    });
    Menu.bind(cv, e => { const h = hit(e); return host.menu({ ...h, f: Math.max(0, Math.round(h.f)) }); });
    const files = e => e.dataTransfer && [...(e.dataTransfer.types || [])].includes("Files");
    cv.addEventListener("dragover", e => {
      if (!host.dragAsset() && !files(e)) return;
      e.preventDefault(); e.dataTransfer.dropEffect = "copy"; dropAt = locate(e); draw();
    });
    cv.addEventListener("dragleave", () => { dropAt = null; draw(); });
    cv.addEventListener("drop", e => {
      const a = host.dragAsset();
      if (!a && !files(e)) return;
      e.preventDefault(); e.stopPropagation(); const l = locate(e); dropAt = null; draw();
      const f = Math.max(0, Math.round(l.f)), tr = l.track ? l.track.id : null;
      if (a) host.dropAsset(a, tr, f); else host.dropFiles(e.dataTransfer.files, tr, f);
    });
    const ro = new ResizeObserver(() => size());
    ro.observe(wrap); ro.observe(wrap.parentElement);           // the lanes' width, and the room the splitter gives
    wrap.parentElement.addEventListener("scroll", () => draw());
    size();
  }
  /** how far the lanes are scrolled vertically: the ruler stays at the top of the visible area */
  const top = () => wrap.parentElement.scrollTop;
  /** scroll vertically so that a track is visible below the ruler */
  function showTrack(tid) {
    const l = lanes().find(l => l.t.id === tid), box = wrap.parentElement;
    if (!l || !box.clientHeight) return;
    if (l.y - RULER < box.scrollTop) box.scrollTop = l.y - RULER;
    else if (l.y + l.h > box.scrollTop + box.clientHeight) box.scrollTop = l.y + l.h - box.clientHeight;
  }

  const P = () => host.project();
  const fps = () => P().settings.fps;
  const x2f = x => scroll + x / ppf;
  const f2x = f => (f - scroll) * ppf;
  function lanes() {
    let y = RULER;
    if (!P()) return [];
    return P().tracks.map(t => { const r = { t, y, h: trackH(t) }; y += r.h; return r; });
  }
  const height = () => lanes().reduce((s, l) => s + l.h, RULER);
  function size() {
    if (autoFit() && host && host.headsResized) host.headsResized();
    const dpr = window.devicePixelRatio || 1, w = wrap.clientWidth, h = Math.max(height(), 60);
    cv.style.width = w + "px"; cv.style.height = h + "px";
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (needFit && w && P()) fit();
    draw();
  }
  function locate(e) {
    const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    const l = lanes().find(l => y >= l.y && y < l.y + l.h);
    const ruler = y < top() + RULER;
    return { x, y, f: x2f(x), track: l && !ruler ? l.t : null, ruler };
  }
  /** transition box geometry in a lane: lower 60 % of the lane across [cut-L, cut+R). `one` marks an effect on a single
      clip ("in" | "out"): it lies inside that clip and `cut` is the clip's edge */
  function tbox(x, l) {
    const t = M.anchor(P(), x);
    if (t === null) return null;
    const [Lf, Rf] = M.win(x), one = !x.a ? "in" : !x.b ? "out" : null;
    let x0 = f2x(t - Lf), x1 = f2x(t + Rf);
    if (x1 - x0 < 8) { if (one === "out") x0 = x1 - 8; else x1 = x0 + 8; }
    const top = l.y + Math.round(l.h * 0.4);
    return { x0, x1, y0: top, y1: l.y + l.h - 4, cut: f2x(t), one };
  }
  function hit(e) {
    const L = locate(e);
    if (L.ruler || !L.track) return L;
    const lane = lanes().find(l => l.t.id === L.track.id);
    for (const x of P().transitions || []) {
      if (x.track !== L.track.id) continue;
      const bx = tbox(x, lane);
      if (!bx || L.x < bx.x0 - 4 || L.x > bx.x1 + 4 || L.y < bx.y0 || L.y > bx.y1) continue;
      // the outer edge of an effect is the clip's own edge: that stays free for trimming
      const own = Math.min(EDGE, (bx.x1 - bx.x0) / 3);
      if ((bx.one === "in" && L.x - bx.x0 < own) || (bx.one === "out" && bx.x1 - L.x < own)) continue;
      return { ...L, trans: x, tedge: bx.one !== "in" && L.x - bx.x0 < 6 ? "l" : bx.one !== "out" && bx.x1 - L.x < 6 ? "r" : null };
    }
    const c = P().clips.find(c => c.track === L.track.id && f2x(c.start) <= L.x && f2x(M.end(c)) >= L.x);
    if (!c) return L;
    const key = keyPoints(c, lane).find(k => Math.hypot(k.x - L.x, k.y - L.y) <= 7);
    if (key) return { ...L, clip: c, key };
    const x0 = f2x(c.start), x1 = f2x(M.end(c));
    const w = x1 - x0, ew = Math.min(EDGE, w / 3);
    const edge = L.x - x0 < ew ? "l" : x1 - L.x < ew ? "r" : null;
    if (!edge && L.y > lane.y + 15) {
      const curve = hitCurve(c, lane, L.x, L.y);
      if (curve) return { ...L, clip: c, curve };
    }
    return { ...L, clip: c, edge };
  }

  // ---------------------------------------------------------------- keyframes & direct rubber-band curves on clips
  /** parameters whose value maps to the height of a clip; the others sit on its bottom line and move in time only */
  const SCALE_Y = { volume: [-36, 12], opacity: [0, 1] };
  const area = l => ({ top: l.y + 19, bot: l.y + l.h - 9 });
  const valueY = (name, v, l) => { const [lo, hi] = SCALE_Y[name], a = area(l); return a.bot - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo) * (a.bot - a.top); };
  const yValue = (name, y, l) => { const [lo, hi] = SCALE_Y[name], a = area(l); return lo + (a.bot - Math.max(a.top, Math.min(a.bot, y))) / (a.bot - a.top) * (hi - lo); };
  const curveValAt = (c, name, k) => {
    const kind = name === "volume" ? "audio" : "video";
    return M.valueAt(c, kind, name, k);
  };
  const showBandFor = (c, l, selected) => {
    if (l.t.kind === "audio") return "volume";
    if (selected || (c.curves && c.curves.opacity && c.curves.opacity.length) || (c.opacity != null && c.opacity < 1)) return "opacity";
    return null;
  };
  function hitCurve(c, l, x, y) {
    const sel = host.selection().includes(c.id);
    const name = showBandFor(c, l, sel);
    if (!name) return null;
    const k = Math.max(0, Math.min(M.dur(c) - 1, Math.round(x2f(x) - c.start)));
    const v = curveValAt(c, name, k);
    const cy = valueY(name, v, l);
    if (Math.abs(cy - y) > 5) return null;
    return { name, t: k, v, y: cy };
  }
  const fmtCurveVal = (name, v) => (name === "volume" ? `${v > 0 ? "+" : ""}${v.toFixed(1)} dB` : `${Math.round(v * 100)}%`);
  /** keyframes of a clip that lie inside it, as canvas points */
  function keyPoints(c, l) {
    const out = [];
    for (const name in c.curves || {}) {
      for (const k of c.curves[name]) {
        if (k.t < 0 || k.t >= M.dur(c)) continue;
        out.push({ name, t: k.t, v: k.v, ease: k.ease, x: f2x(c.start + k.t), y: SCALE_Y[name] ? valueY(name, k.v, l) : l.y + l.h - 8 });
      }
    }
    return out;
  }

  // ---------------------------------------------------------------- pointer
  function down(e) {
    if (e.button === 2) {                                             // right click: act on what is under the pointer
      const h = hit(e);
      if (h.trans) host.selectTransition(h.trans.id);
      else if (h.clip && !host.selection().includes(h.clip.id)) host.select([h.clip.id], false);
      return;
    }
    if (e.button !== 0) return;
    cv.setPointerCapture(e.pointerId);
    const h = hit(e);
    if (h.key) {
      if (!host.selection().includes(h.clip.id)) host.select([h.clip.id], false);
      if (M.trackOf(P(), h.clip.track).lock) return;
      if (e.altKey) { host.removeKey(h.clip.id, h.key.name, h.key.t); return; }
      drag = { kind: "key", id: h.clip.id, name: h.key.name, t: h.key.t, v: h.key.v, x0: h.x, y0: h.y, started: false };
      host.seek(h.clip.start + h.key.t);
      return;
    }
    if (h.curve) {
      if (!host.selection().includes(h.clip.id)) host.select([h.clip.id], false);
      if (M.trackOf(P(), h.clip.track).lock) return;
      if (e.altKey) {
        if (host.addKey && host.addKey(h.clip.id, h.curve.name, h.curve.t, h.curve.v)) {
          drag = { kind: "key", id: h.clip.id, name: h.curve.name, t: h.curve.t, v: h.curve.v, x0: h.x, y0: h.y, started: false };
        }
        return;
      }
      const hasKeys = M.keysOf(h.clip, h.curve.name).length > 0;
      if (!hasKeys) {
        drag = { kind: "band", id: h.clip.id, name: h.curve.name, v0: h.curve.v, y0: h.y, x0: h.x, started: false };
        return;
      }
    }
    if (h.trans) {
      host.selectTransition(h.trans.id);
      if (h.tedge && !M.trackOf(P(), h.trans.track).lock) drag = { kind: "xdur", id: h.trans.id, x0: h.x, started: false };
      return;
    }
    const xm = h.ruler && exportFlag(h.x);
    if (xm) { drag = { kind: "xmark", side: xm, x0: h.x, started: false }; return; }
    const mk = h.ruler && markerHit(h.x);
    if (mk != null) { drag = { kind: "marker", idx: mk, t0: P().markers[mk].t, x0: h.x, started: false }; return; }
    const rm = h.ruler && rangeHandle(h.x);
    if (rm) { drag = { kind: "rmark", side: rm, x0: h.x, f0: h.f, started: false }; return; }
    if (h.ruler) {
      drag = { kind: "scrub" };
      host.seek(Math.max(0, Math.round(h.f)));
      return;
    }
    if (!h.clip) {
      drag = { kind: "box", x0: h.x, y0: h.y, x1: h.x, y1: h.y, f0: h.f, add: e.shiftKey || e.ctrlKey, baseSel: host.selection().slice(), started: false };
      return;
    }
    const sel = host.selection();
    if (e.shiftKey || e.ctrlKey) host.select([h.clip.id], true);
    else if (!sel.includes(h.clip.id)) host.select([h.clip.id], false);
    if (M.trackOf(P(), h.clip.track).lock) return;
    drag = { kind: e.altKey && !h.edge ? "slip" : h.edge ? "trim" : "move", side: h.edge, id: h.clip.id, x0: h.x, f0: h.f, track0: h.clip.track, started: false,
      ids: host.selection().slice() };
  }

  function movePtr(e) {
    if (!drag) {
      const h = hit(e);
      hover = h.trans ? h.trans.id : h.clip ? h.clip.id : null;
      const nk = h.key ? `${h.clip.id}:${h.key.name}:${h.key.t}` : null;
      const nc = h.curve ? `${h.clip.id}:${h.curve.name}` : null;
      if (nk !== hoverKey || nc !== hoverCurve) { hoverKey = nk; hoverCurve = nc; draw(); }
      const rMk = h.ruler ? markerHit(h.x) : null;
      const rFlag = h.ruler && (exportFlag(h.x) || rangeHandle(h.x) || rMk != null);
      cv.style.cursor = rFlag ? "ew-resize" : h.ruler ? "col-resize" : h.key ? "move" : h.curve ? (e.altKey ? "copy" : "ns-resize") : h.trans ? (h.tedge ? "ew-resize" : "pointer") : h.clip ? (h.edge ? "ew-resize" : e.altKey ? "all-scroll" : "grab") : "";
      const mkObj = rMk != null ? P().markers[rMk] : null;
      cv.title = mkObj ? `◆ ${tc(mkObj.t, fps(), true)}${mkObj.label ? " · " + mkObj.label : ""}` : h.key ? host.keyTip(h.key) : h.curve ? `${fmtCurveVal(h.curve.name, h.curve.v)} · ${t("ed.band_tip")}` : "";
      return;
    }
    const L = locate(e);
    if (drag.kind === "scrub") { host.seek(Math.max(0, Math.round(L.f))); return; }
    if (drag.kind === "box") {
      drag.x1 = L.x; drag.y1 = L.y;
      if (!drag.started && Math.hypot(L.x - drag.x0, L.y - drag.y0) < 4) return;
      drag.started = true;
      const rx0 = Math.min(drag.x0, drag.x1), rx1 = Math.max(drag.x0, drag.x1);
      const ry0 = Math.min(drag.y0, drag.y1), ry1 = Math.max(drag.y0, drag.y1);
      const picked = new Set(drag.add ? drag.baseSel : []);
      for (const l of lanes()) {
        if (l.y + l.h < ry0 || l.y > ry1) continue;
        for (const c of P().clips) {
          if (c.track !== l.t.id) continue;
          if (f2x(M.end(c)) >= rx0 && f2x(c.start) <= rx1) picked.add(c.id);
        }
      }
      // selecting rebuilds the inspector: only when the box takes in or lets go of a clip, not on every move
      const key = [...picked].sort().join("|");
      if (key !== drag.pickedKey) { drag.pickedKey = key; host.select([...picked], false); }
      draw();
      return;
    }
    if (drag.kind === "xmark") {                                        // export start / end flag
      if (!drag.started && Math.abs(L.x - drag.x0) < 3) return;
      drag.started = true;
      const p0 = host.base();
      let f = Math.max(0, Math.round(L.f));
      snapHit = null;
      if (host.snap() && !e.shiftKey) {
        const s = M.snapTo(f, M.edges(p0, new Set()).concat([Math.round(host.time())], host.beats(), p0.range || []), SNAP_PX / ppf);
        if (s.hit !== null) { f = s.f; snapHit = s.hit; }
      }
      const [a, b] = p0.export_range;
      host.preview(p => { p.export_range = drag.side === "a" ? [Math.min(f, b - 1), b] : [a, Math.max(f, a + 1)]; return true; });
      return;
    }
    if (drag.kind === "rmark") {                                        // I/O range start / end handle
      if (!drag.started && Math.abs(L.x - drag.x0) < 3) return;
      drag.started = true;
      const p0 = host.base();
      let f = Math.max(0, Math.round(L.f));
      snapHit = null;
      if (host.snap() && !e.shiftKey) {
        const s = M.snapTo(f, M.edges(p0, new Set()).concat([Math.round(host.time())], host.beats()), SNAP_PX / ppf);
        if (s.hit !== null) { f = s.f; snapHit = s.hit; }
      }
      const [a, b] = p0.range;
      const nr = drag.side === "a" ? [Math.min(f, b - 1), b] : [a, Math.max(f, a + 1)];
      hud = { x: L.x, y: RULER + 16, text: `${tc(nr[0], fps(), true)} - ${tc(nr[1], fps(), true)} (${((nr[1] - nr[0]) / fps()).toFixed(2)}s)` };
      host.preview(p => { p.range = nr; return true; });
      return;
    }
    if (drag.kind === "marker") {                                       // ruler marker drag
      if (!drag.started && Math.abs(L.x - drag.x0) < 3) return;
      drag.started = true;
      const p0 = host.base();
      let f = Math.max(0, Math.round(L.f));
      snapHit = null;
      if (host.snap() && !e.shiftKey) {
        const s = M.snapTo(f, M.edges(p0, new Set()).concat([Math.round(host.time())], host.beats(), p0.range || []), SNAP_PX / ppf);
        if (s.hit !== null) { f = s.f; snapHit = s.hit; }
      }
      const Fp = fps(), gr = host.grid && host.grid(), bars = gr && host.ruler && host.ruler() === "bars";
      hud = { x: L.x, y: RULER + 16, text: `◆ ${bars ? EdGrid.label(gr.g, f / Fp) : tc(f, Fp, true)}` };
      host.preview(p => { if (!p.markers || !p.markers[drag.idx]) return false; p.markers[drag.idx].t = f; return true; });
      return;
    }
    if (drag.kind === "slip") {                                         // content follows the pointer, the clip stays
      if (!drag.started && Math.abs(L.x - drag.x0) < 3) return;
      drag.started = true; cv.style.cursor = "all-scroll";
      const d = -Math.round(L.f - drag.f0);
      host.preview(p => M.slip(p, drag.id, d, host.lenOf) !== 0);
      const cur = M.clipOf(P(), drag.id), c0 = M.clipOf(host.base(), drag.id);
      if (cur && c0) {
        const dd = (cur.src_in - c0.src_in) / fps();
        hud = { x: L.x, y: Math.max(RULER + 16, L.y - 16), text: `${tc(cur.src_in, fps(), true)} (${dd >= 0 ? "+" : ""}${dd.toFixed(2)}s)` };
      }
      return;
    }
    if (drag.kind === "band") {
      if (!drag.started && Math.abs(L.y - drag.y0) < 2) return;
      drag.started = true; cv.style.cursor = "ns-resize";
      const p0 = host.base(), c0 = M.clipOf(p0, drag.id), l = lanes().find(l => l.t.id === c0.track);
      let v = yValue(drag.name, L.y - drag.y0 + valueY(drag.name, drag.v0, l), l);
      v = drag.name === "volume" ? Math.round(v * 2) / 2 : Math.round(v * 100) / 100;
      hud = { x: L.x, y: Math.max(RULER + 16, L.y - 14), text: fmtCurveVal(drag.name, v) };
      host.preview(p => {
        const c = M.clipOf(p, drag.id);
        if (!c) return false;
        if (drag.name === "volume") c.gain_db = v; else c.opacity = v;
        return true;
      });
      return;
    }
    if (drag.kind === "key") {
      if (!drag.started && Math.hypot(L.x - drag.x0, L.y - drag.y0) < 3) return;
      drag.started = true;
      const p0 = host.base(), c0 = M.clipOf(p0, drag.id), l = lanes().find(l => l.t.id === c0.track), kind = M.trackOf(p0, c0.track).kind;
      const keys = M.keysOf(c0, drag.name), i = keys.findIndex(k => k.t === drag.t);
      const lo = Math.max(0, i > 0 ? keys[i - 1].t + 1 : 0), hi = Math.min(M.dur(c0) - 1, i < keys.length - 1 ? keys[i + 1].t - 1 : Infinity);
      let tF = Math.max(lo, Math.min(hi, Math.round(L.f) - c0.start));
      let v = drag.v;
      if (SCALE_Y[drag.name]) { v = yValue(drag.name, L.y - drag.y0 + valueY(drag.name, drag.v, l), l); v = drag.name === "volume" ? Math.round(v * 2) / 2 : Math.round(v * 100) / 100; }
      if (e.shiftKey) { if (Math.abs(L.x - drag.x0) > Math.abs(L.y - drag.y0)) v = drag.v; else tF = drag.t; }
      hud = { x: f2x(c0.start + tF), y: Math.max(RULER + 16, (SCALE_Y[drag.name] ? valueY(drag.name, v, l) : l.y + l.h - 14) - 14), text: `${SCALE_Y[drag.name] ? fmtCurveVal(drag.name, v) + " · " : ""}${tc(c0.start + tF, fps(), true)}` };
      host.preview(p => M.moveKey(M.clipOf(p, drag.id), kind, drag.name, drag.t, tF, v));
      host.seek(c0.start + tF);
      return;
    }
    if (drag.kind === "xdur") {                                         // between clips symmetric: the edge distance to the cut is half the duration
      if (!drag.started && Math.abs(L.x - drag.x0) < 3) return;
      drag.started = true;
      const x0 = M.transOf(host.base(), drag.id), t = x0 ? M.anchor(host.base(), x0) : null;
      if (t === null) return;
      const d = Math.max(2, Math.round(!x0.a ? L.f - t : !x0.b ? t - L.f : 2 * Math.abs(L.f - t)));
      host.preview(p => M.setTransition(p, drag.id, { dur: d }));
      return;
    }
    if (!drag.started && Math.abs(L.x - drag.x0) < 3 && (drag.kind !== "move" || !L.track || L.track.id === drag.track0)) return;
    drag.started = true;
    cv.style.cursor = drag.kind === "trim" ? "ew-resize" : "grabbing";
    let d = Math.round(L.f - drag.f0);
    const p0 = host.base();                                           // project before the gesture
    const c0 = M.clipOf(p0, drag.id);
    const moving = new Set(M.expand(p0, drag.kind === "move" ? drag.ids : [drag.id]).map(c => c.id));
    snapHit = null;
    if (host.snap()) {
      const tg = M.edges(p0, moving).concat([Math.round(host.time())], host.beats(moving), p0.range || []);
      const tol = SNAP_PX / ppf;
      const cand = drag.kind === "trim" ? [drag.side === "l" ? c0.start : M.end(c0)] : [c0.start, M.end(c0)];
      let best = null;
      for (const e0 of cand) {
        const s = M.snapTo(e0 + d, tg, tol);
        if (s.hit !== null && (best === null || Math.abs(s.f - e0 - d) < Math.abs(best.d - d))) best = { d: s.f - e0, at: s.hit };
      }
      if (best) { d = best.d; snapHit = best.at; }
    }
    const tgtTrack = L.track && L.track.kind === M.trackOf(p0, drag.track0).kind ? L.track.id : drag.track0;
    host.preview(p => {
      if (drag.kind === "trim") return M.trim(p, drag.id, drag.side, d, host.lenOf);
      const map = tgtTrack !== drag.track0 ? { [drag.id]: tgtTrack } : null;
      if (M.move(p, drag.ids, d, map)) return true;
      if (map && M.move(p, drag.ids, d)) return true;               // keep the time move when the other track is busy
      return false;
    });
    const cur = M.clipOf(P(), drag.id);
    if (cur && c0) {
      const Fp = fps(), gr = host.grid && host.grid(), bars = gr && host.ruler && host.ruler() === "bars";
      if (drag.kind === "trim") {
        const dd = (M.dur(cur) - M.dur(c0)) / Fp;
        hud = { x: L.x, y: Math.max(RULER + 16, L.y - 16), text: `${(M.dur(cur) / Fp).toFixed(2)}s (${dd >= 0 ? "+" : ""}${dd.toFixed(2)}s)` };
      } else {
        const dd = (cur.start - c0.start) / Fp;
        const pos = bars ? EdGrid.label(gr.g, cur.start / Fp) : tc(cur.start, Fp, true);
        hud = { x: L.x, y: Math.max(RULER + 16, L.y - 16), text: `${pos} (${dd >= 0 ? "+" : ""}${dd.toFixed(2)}s)` };
      }
      draw();
    }
  }

  function up() {
    if (!drag) return;
    const d = drag; drag = null; hud = null; snapHit = null; cv.style.cursor = "";
    if (d.kind === "box") {
      if (!d.started) {
        if (!d.add) host.select([], false);
        host.seek(Math.max(0, Math.round(d.f0)));
      }
      draw();
      return;
    }
    if (d.kind === "marker" && !d.started) {
      host.seek(d.t0);
      draw();
      return;
    }
    if (d.kind === "rmark" && !d.started) {            // a plain click on the range edge still moves the playhead
      host.endGesture(false);
      host.seek(Math.max(0, Math.round(d.f0)));
      draw();
      return;
    }
    if (d.kind !== "scrub") host.endGesture(d.started);
    draw();
  }

  /** "a" / "b" when x is on the export start / end flag */
  function exportFlag(x) {
    const r = P() && P().export_range;
    if (!r) return null;
    const da = Math.abs(f2x(r[0]) - x), db = Math.abs(f2x(r[1]) - x);
    return Math.min(da, db) > 6 ? null : da <= db ? "a" : "b";
  }
  /** "a" / "b" when x is on the I/O range start / end edge */
  function rangeHandle(x) {
    const r = P() && P().range;
    if (!r) return null;
    const da = Math.abs(f2x(r[0]) - x), db = Math.abs(f2x(r[1]) - x);
    return Math.min(da, db) > 6 ? null : da <= db ? "a" : "b";
  }
  /** index into P().markers when x is on a ruler marker */
  function markerHit(x) {
    const ms = P() && P().markers;
    if (!ms || !ms.length) return null;
    let best = null, bd = 7;
    for (let i = 0; i < ms.length; i++) {
      const d = Math.abs(f2x(ms[i].t) - x);
      if (d < bd) { bd = d; best = i; }
    }
    return best;
  }

  function wheel(e) {
    e.preventDefault();
    if (e.altKey) {
      scaleTracks(e.deltaY < 0 ? 12 : -12);
    } else if (e.ctrlKey || e.metaKey) {
      const L = locate(e);
      zoomAt(e.deltaY < 0 ? 1.25 : 0.8, L.x);
    } else {
      const dx = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      scroll = Math.max(0, scroll + dx / ppf);
      draw();
    }
  }
  function zoomAt(k, x) {
    const f = x2f(x);
    ppf = Math.max(0.05, Math.min(40, ppf * k));
    scroll = Math.max(0, f - x / ppf);
    draw(); host.zoomed && host.zoomed();
  }
  /** zoom around the playhead; around the middle of the view when it is scrolled out of sight */
  function zoom(k) { const x = f2x(host.time()), w = wrap.clientWidth; zoomAt(k, x >= 0 && x <= w ? x : w / 2); }
  function fit() {
    if (!P()) return;
    if (!wrap.clientWidth) { needFit = true; return; }                 // hidden tab: fit once there is a width
    needFit = false;
    const endF = Math.max(M.projectEnd(P()), fps() * 10);
    ppf = Math.max(0.05, Math.min(40, (wrap.clientWidth - 30) / endF));
    scroll = 0; draw();
  }
  /** zoom and scroll to show frame range [a, b] with a small margin */
  function fitRange(a, b) {
    if (!P() || !wrap.clientWidth) return;
    const span = Math.max(1, b - a), pad = Math.max(span * 0.08, 12);
    ppf = Math.max(0.05, Math.min(40, (wrap.clientWidth - 24) / (span + pad * 2)));
    scroll = Math.max(0, a - pad);
    draw(); host.zoomed && host.zoomed();
  }
  /** keep the playhead visible while playing */
  function follow(f) {
    const x = f2x(f), w = wrap.clientWidth;
    if (x > w - 40 || x < 0) { scroll = Math.max(0, f - 40 / ppf); }
  }
  /** scroll so that frames [a, b] can be seen (a wins when both do not fit) */
  function reveal(a, b) {
    const w = wrap.clientWidth;
    if (!w) return;
    if (f2x(a) < 0 || f2x(b == null ? a : b) > w) scroll = Math.max(0, a - 40 / ppf);
    draw();
  }
  /** client coordinates -> {f, track} (used for pasting at the pointer) */
  const pointOf = e => locate(e);

  // ---------------------------------------------------------------- drawing
  function css(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim() || "#888"; }
  function thumb(url) {
    if (!url) return null;
    let im = thumbs.get(url);
    if (!im) { im = new Image(); im.onload = () => draw(); im.src = url; thumbs.set(url, im); }
    return im.complete && im.naturalWidth ? im : null;
  }
  function peaksFor(m) {
    if (!m || !m.peaksUrl) return null;
    let e = peaks.get(m.peaksUrl);
    if (!e) {
      e = { data: null };
      peaks.set(m.peaksUrl, e);
      fetch(m.peaksUrl).then(r => r.ok ? r.json() : null).then(j => { if (j) { e.data = j; draw(); } }).catch(() => { });
    }
    return e.data;
  }

  // ---------------------------------------------------------------- filmstrips
  const STRIP_N = 24, STRIP_H = 48;
  let stripQueue = Promise.resolve();
  /** STRIP_N small frames spread over a video, captured once per file in a hidden <video> (one file at a time) */
  function stripFor(m) {
    if (!m || !m.url || !m.video) return null;
    let s = strips.get(m.url);
    if (!s) {
      s = { frames: [], dur: 0 };
      strips.set(m.url, s);
      stripQueue = stripQueue.then(() => capture(m.viewUrl || m.url, s)).catch(() => { });
    }
    return s.frames.length ? s : null;
  }
  async function capture(url, s) {
    const v = document.createElement("video");
    v.muted = true; v.preload = "auto"; v.src = url;
    const wait = ev => new Promise((res, rej) => {
      const done = ok => { clearTimeout(to); v.removeEventListener(ev, yes); v.removeEventListener("error", no); ok ? res() : rej(new Error("strip")); };
      const yes = () => done(true), no = () => done(false), to = setTimeout(no, 8000);
      v.addEventListener(ev, yes); v.addEventListener("error", no);
    });
    try {
      await wait("loadeddata");
      s.dur = v.duration || 0;
      if (!s.dur || !v.videoWidth) return;
      const w = Math.max(1, Math.round(STRIP_H * v.videoWidth / v.videoHeight));
      for (let i = 0; i < STRIP_N; i++) {
        const p = wait("seeked");
        v.currentTime = Math.min(s.dur - 0.01, (i + 0.5) / STRIP_N * s.dur);
        await p;
        const c = document.createElement("canvas"); c.width = w; c.height = STRIP_H;
        c.getContext("2d").drawImage(v, 0, 0, w, STRIP_H);
        s.frames[i] = c;
        if (i % 6 === 5 || i === STRIP_N - 1) draw();
      }
    } finally { v.removeAttribute("src"); v.load(); }
  }

  function tcStep() {
    const F = fps(), cand = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600].map(s => s * F);
    const fr = [1, 2, 5, 10].filter(n => n < F);
    return [...fr, ...cand].find(s => s * ppf >= 70) || cand[cand.length - 1];
  }

  function draw() {
    if (!cv || !P() || !wrap.clientWidth) return;
    const p = P(), F = fps();
    const W = wrap.clientWidth, H = height();
    if (Math.abs(cv.clientHeight - H) > 1) { size(); return; }
    const C = { bg: css("--bg"), lane: css("--panel"), lane2: css("--bg2"), line: css("--line"), line2: css("--line2"), mut: css("--mut"), dim: css("--dim"),
      acc: css("--acc"), text: css("--text"), err: css("--err"), info: css("--info"), ok: css("--ok") };
    g.clearRect(0, 0, W, H);
    g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
    const sel = new Set(host.selection());
    const ls = lanes();
    ls.forEach((l, i) => {
      g.fillStyle = i % 2 ? C.lane2 : C.lane; g.fillRect(0, l.y, W, l.h);
      g.fillStyle = C.line; g.fillRect(0, l.y + l.h - 1, W, 1);
    });
    // project end shading
    const endX = f2x(M.projectEnd(p));
    if (endX < W) { g.fillStyle = "rgba(0,0,0,.25)"; g.fillRect(Math.max(0, endX), RULER, W, H - RULER); }

    for (const l of ls) {
      const tr = l.t;
      for (const c of p.clips) {
        if (c.track !== tr.id) continue;
        const x0 = f2x(c.start), x1 = f2x(M.end(c));
        if (x1 < 0 || x0 > W) continue;
        drawClip(c, tr, x0, l.y + 2, Math.max(2, x1 - x0), l.h - 5, sel.has(c.id), hover === c.id, C);
        drawKeys(c, l, sel.has(c.id), C);
      }
      for (const x of p.transitions || []) if (x.track === tr.id) drawTrans(x, l, C);
      if (tr.mute || (tr.kind === "audio" && p.tracks.some(t => t.solo) && !tr.solo)) { g.fillStyle = "rgba(0,0,0,.45)"; g.fillRect(0, l.y, W, l.h - 1); }
    }

    if (!p.clips.length) {                                              // an empty project says how to start
      g.fillStyle = C.mut; g.font = "12.5px " + css("--sans"); g.textAlign = "center"; g.textBaseline = "middle";
      const y = Math.min(H - 16, RULER + Math.max(ls.reduce((a, l) => a + l.h, 0) + 28, 40));
      g.fillText(t("ed.empty_timeline"), W / 2, y, W - 24);
      g.textAlign = "left";
    }

    // ruler (pinned to the top of the visible area)
    const sy = top();
    g.save(); g.translate(0, sy);
    g.fillStyle = C.lane2; g.fillRect(0, 0, W, RULER);
    g.fillStyle = C.line2; g.fillRect(0, RULER - 1, W, 1);
    const grid = host.grid ? host.grid() : null, bars = grid && host.ruler && host.ruler() === "bars";
    g.font = "10px " + css("--mono"); g.textBaseline = "top";
    if (!bars) {
      const step = tcStep(), sub = step >= F ? step / (step >= 5 * F ? 5 : step / F >= 2 ? 2 : 4) : step;
      const f0 = Math.floor(scroll / sub) * sub;
      for (let f = f0; f2x(f) < W; f += sub) {
        const x = Math.round(f2x(f)) + 0.5, major = Math.round(f) % step === 0;
        g.fillStyle = major ? C.mut : C.dim;
        g.fillRect(x, major ? 12 : 18, 1, major ? 13 : 7);
        if (major && x >= -1) g.fillText(tc(f, F, step < F), Math.max(3, x + 3), 3);
      }
    }
    if (grid) drawGrid(grid.g, W, H, F, bars, C);
    if (p.range) {                                                      // in / out range: bracket on the ruler, dimmed outside
      const a = f2x(p.range[0]), b = f2x(p.range[1]);
      g.fillStyle = "rgba(245,158,61,.18)"; g.fillRect(a, 0, b - a, RULER - 1);
      g.fillStyle = C.acc; g.fillRect(a, RULER - 4, b - a, 3); g.fillRect(a, 12, 2, RULER - 13); g.fillRect(b - 2, 12, 2, RULER - 13);
      g.fillStyle = "rgba(0,0,0,.3)"; g.fillRect(0, RULER, Math.max(0, a), H - RULER); g.fillRect(Math.max(0, b), RULER, Math.max(0, W - b), H - RULER);
    }
    if (p.export_range) {                                               // export start / end: flags hanging from the ruler
      const [a, b] = p.export_range.map(f2x);
      g.fillStyle = "rgba(0,0,0,.18)"; g.fillRect(0, RULER, Math.max(0, a), H - RULER); g.fillRect(Math.max(0, b), RULER, Math.max(0, W - b), H - RULER);
      g.fillStyle = C.ok;
      for (const [x, dir] of [[a, 1], [b, -1]]) {
        if (x < -10 || x > W + 10) continue;
        const X = Math.round(x);
        g.fillRect(X - (dir < 0 ? 1 : 0), 0, 2, H);
        g.beginPath(); g.moveTo(X, 0); g.lineTo(X + 9 * dir, 0); g.lineTo(X + 9 * dir, 7); g.lineTo(X, 11); g.closePath(); g.fill();
      }
    }
    for (const m of p.markers || []) {
      const x = Math.round(f2x(m.t));
      if (x < -80 || x > W) continue;
      g.fillStyle = C.info; g.beginPath(); g.moveTo(x - 4, 0); g.lineTo(x + 4, 0); g.lineTo(x + 4, 6); g.lineTo(x, 10); g.lineTo(x - 4, 6); g.closePath(); g.fill();
      g.globalAlpha = .5; g.fillRect(x, 10, 1, H - 10); g.globalAlpha = 1;
      if (m.label) { g.font = "10px " + css("--sans"); g.fillStyle = C.info; g.fillText(m.label, x + 6, 12, 120); }
    }
    g.restore();

    // drop indicator
    const da = host.dragAsset();
    if (dropAt && dropAt.track && da && da.transition) {
      const l = ls.find(l => l.t.id === dropAt.track.id);
      const e = M.edgeAt(p, dropAt.track.id, Math.round(dropAt.f), Math.round(fps()));
      if (e) {                                                          // where it will land: on the cut, or inside the one clip
        const cut = M.cuts(p, dropAt.track.id).some(k => k.t === e.t), half = f2x(fps() / 2) - f2x(0);
        g.fillStyle = C.acc;
        g.globalAlpha = .3; g.fillRect(f2x(e.t) - (cut ? half / 2 : e.side === "out" ? half : 0), l.y, half, l.h); g.globalAlpha = 1;
        g.fillRect(f2x(e.t) - 2, l.y, 4, l.h);
      }
    } else if (dropAt && dropAt.track) {
      const l = ls.find(l => l.t.id === dropAt.track.id);
      g.fillStyle = C.acc; g.globalAlpha = .35; g.fillRect(f2x(Math.max(0, Math.round(dropAt.f))), l.y, 3, l.h); g.globalAlpha = 1;
    }
    if (snapHit !== null) { g.fillStyle = C.info; g.fillRect(Math.round(f2x(snapHit)), RULER, 1, H - RULER); }
    // marquee selection box
    if (drag && drag.kind === "box" && drag.started) {
      const rx = Math.min(drag.x0, drag.x1), ry = Math.min(drag.y0, drag.y1);
      const rw = Math.abs(drag.x1 - drag.x0), rh = Math.abs(drag.y1 - drag.y0);
      g.fillStyle = "rgba(245,158,61,.14)"; g.fillRect(rx, ry, rw, rh);
      g.strokeStyle = C.acc; g.lineWidth = 1; g.strokeRect(rx + 0.5, ry + 0.5, rw, rh);
    }
    // playhead
    const px = Math.round(f2x(host.time())) + 0.5;
    if (px >= 0 && px <= W) {
      g.fillStyle = C.acc; g.fillRect(px - 0.5, 0, 1.5, H);
      g.beginPath(); g.moveTo(px - 6, sy); g.lineTo(px + 6, sy); g.lineTo(px, sy + 8); g.closePath(); g.fill();
    }
    // live curve/gain HUD pill during drag
    if (hud) {
      g.font = "600 10.5px " + css("--mono"); g.textBaseline = "middle";
      const tw = g.measureText(hud.text).width + 12, bx = Math.max(4, Math.min(W - tw - 4, hud.x - tw / 2)), by = Math.max(sy + RULER + 2, hud.y - 10);
      g.fillStyle = "rgba(12,14,18,.92)"; g.strokeStyle = C.acc; g.lineWidth = 1;
      g.beginPath(); g.roundRect ? g.roundRect(bx, by, tw, 18, 4) : g.rect(bx, by, tw, 18); g.fill(); g.stroke();
      g.fillStyle = C.text; g.fillText(hud.text, bx + 6, by + 9);
    }
  }

  /** beat grid: graded lines (phrase, bar, beat, subdivision - only levels at least 6 px apart), ticks in the ruler,
      bar.beat labels in bar mode, tempo / meter flags. Drawn in ruler coordinates (translated to the visible top). */
  function drawGrid(gr, W, H, F, bars, C) {
    const pps = ppf * F, t0 = x2f(0) / F, t1 = x2f(W) / F;
    const ls = EdGrid.lines(gr, Math.max(t0, -1e9), t1, 6 / pps);
    if (!ls.length) return;
    const spb = EdGrid.spb(gr, EdGrid.sectionAt(gr, EdGrid.beatOf(gr, Math.max(0, t0)))), num = EdGrid.barBeat(gr, EdGrid.beatOf(gr, Math.max(0, t0))).num;
    const beatPx = spb * pps, barPx = beatPx * num;
    const A = [0.26, 0.15, 0.08, 0.04], TK = [13, 10, 6, 4];
    for (const l of ls) {
      const x = Math.round(l.t * pps - scroll * ppf) + 0.5;
      if (x < -1 || x > W + 1) continue;
      g.fillStyle = `rgba(91,156,245,${A[l.lvl]})`; g.fillRect(x - 0.5, RULER, 1, H - RULER);
      g.fillStyle = l.lvl <= 1 ? "rgba(91,156,245,.85)" : "rgba(91,156,245,.5)"; g.fillRect(x - 0.5, RULER - 1 - TK[l.lvl], 1, TK[l.lvl]);
      if (!bars) continue;
      const bb = EdGrid.barBeat(gr, Math.round(l.beat));
      const lab = l.lvl === 2 && beatPx >= 34 ? `${bb.bar}.${bb.beat}` : l.lvl <= 1 && (barPx >= 34 || (l.lvl === 0 && barPx * 4 >= 34)) ? String(bb.bar) : "";
      if (lab) { g.fillStyle = l.lvl <= 1 ? C.text : C.mut; g.fillText(lab, x + 3, 3); }
    }
    g.font = "9.5px " + css("--mono");
    for (const fl of EdGrid.flags(gr)) {
      const rawX = Math.round(fl.t * pps - scroll * ppf);
      const w = g.measureText(fl.text).width + 6;
      if (rawX + w < 0 || rawX > W) continue;
      const x = Math.max(2, rawX);
      g.fillStyle = fl.kind === "bpm" ? "rgba(91,156,245,.9)" : C.ok;
      g.fillRect(x, RULER - 11, w, 10);
      g.fillStyle = "#0b0d10"; g.fillText(fl.text, x + 3, RULER - 10.5);
    }
    g.font = "10px " + css("--mono");
  }

  /** curve lines / rubber-band for volume & opacity and a diamond for every keyframe */
  function drawKeys(c, l, selected, C) {
    const x0 = Math.max(0, f2x(c.start)), x1 = Math.min(wrap.clientWidth, f2x(M.end(c)));
    if (x1 <= x0) return;
    const bandName = showBandFor(c, l, selected);
    const hasCurves = c.curves && Object.keys(c.curves).length > 0;
    if (!bandName && !hasCurves) return;
    g.save(); g.beginPath(); g.rect(x0, l.y, x1 - x0, l.h); g.clip();
    if (bandName === "volume" && l.h >= 68) {
      const y0 = Math.round(valueY("volume", 0, l)) + 0.5;
      g.strokeStyle = "rgba(255,255,255,.14)"; g.lineWidth = 1; g.setLineDash([3, 3]);
      g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y0); g.stroke(); g.setLineDash([]);
    }
    const toDraw = new Set();
    if (bandName) toDraw.add(bandName);
    if (c.curves) for (const name in SCALE_Y) if (c.curves[name] && c.curves[name].length) toDraw.add(name);
    for (const name of toDraw) {
      const keys = c.curves && c.curves[name];
      const hov = hoverCurve === `${c.id}:${name}`;
      g.strokeStyle = name === "volume" ? "#ffd48a" : "#c9b4ff";
      g.lineWidth = hov ? 2.2 : keys && keys.length ? 1.6 : 1.25;
      g.globalAlpha = hov ? 1 : (selected || (keys && keys.length)) ? .9 : .45;
      g.beginPath();
      if (keys && keys.length) {
        for (let x = x0; x <= x1 + 2; x += 3) {
          const y = valueY(name, curveValAt(c, name, x2f(Math.min(x, x1)) - c.start), l);
          x === x0 ? g.moveTo(x, y) : g.lineTo(Math.min(x, x1), y);
        }
      } else {
        const y = valueY(name, curveValAt(c, name, 0), l);
        g.moveTo(x0, y); g.lineTo(x1, y);
      }
      g.stroke(); g.globalAlpha = 1;
    }
    for (const k of keyPoints(c, l)) {
      const hov = hoverKey === `${c.id}:${k.name}:${k.t}`;
      const r = hov ? 6 : 4.5;
      g.fillStyle = k.name === "volume" ? "#ffd48a" : k.name === "opacity" ? "#c9b4ff" : C.acc;
      g.strokeStyle = hov ? "#ffffff" : "rgba(0,0,0,.85)"; g.lineWidth = hov ? 1.5 : 1;
      g.beginPath(); g.moveTo(k.x, k.y - r); g.lineTo(k.x + r, k.y); g.lineTo(k.x, k.y + r); g.lineTo(k.x - r, k.y); g.closePath(); g.fill(); g.stroke();
    }
    g.restore();
  }

  function drawTrans(x, l, C) {
    const bx = tbox(x, l);
    if (!bx || bx.x1 < 0 || bx.x0 > wrap.clientWidth) return;
    const sel = host.selTransition() === x.id, hov = hover === x.id;
    const frz = M.frozen(P(), x, host.lenOf);
    const w = bx.x1 - bx.x0, h = bx.y1 - bx.y0;
    g.save();
    g.beginPath(); g.roundRect ? g.roundRect(bx.x0, bx.y0, w, h, 4) : g.rect(bx.x0, bx.y0, w, h);
    g.fillStyle = "rgba(10,9,8,.78)"; g.fill();
    g.clip();
    if (frz) {                                                          // frozen frames: warning stripes
      g.strokeStyle = "rgba(227,171,50,.35)"; g.lineWidth = 3;
      for (let xx = bx.x0 - h; xx < bx.x1; xx += 9) { g.beginPath(); g.moveTo(xx, bx.y1); g.lineTo(xx + h, bx.y0); g.stroke(); }
    }
    g.strokeStyle = sel ? C.acc : hov ? C.text : "rgba(245,158,61,.75)"; g.lineWidth = 1.5;
    g.beginPath();
    if (!bx.one) { g.moveTo(bx.x0 + 3, bx.y0 + 3); g.lineTo(bx.x1 - 3, bx.y1 - 3); g.moveTo(bx.x0 + 3, bx.y1 - 3); g.lineTo(bx.x1 - 3, bx.y0 + 3); }
    else {                                                              // an effect: one ramp, up for in and down for out
      const [low, high] = bx.one === "in" ? [bx.x0 + 3, bx.x1 - 3] : [bx.x1 - 3, bx.x0 + 3];
      g.moveTo(low, bx.y1 - 3); g.lineTo(high, bx.y0 + 3); g.lineTo(high, bx.y1 - 3); g.closePath();
      g.fillStyle = "rgba(245,158,61,.18)"; g.fill();
    }
    g.stroke();
    if (w > 70) {
      g.fillStyle = C.text; g.font = "600 9.5px " + css("--mono"); g.textBaseline = "middle";
      const lbl = host.transLabel(x), tw = g.measureText(lbl).width + 8, mid = bx.one ? (bx.x0 + bx.x1) / 2 : bx.cut;
      g.fillStyle = "rgba(10,9,8,.85)"; g.fillRect(mid - tw / 2, bx.y0 + h / 2 - 7, tw, 14);
      g.fillStyle = sel ? C.acc : C.text; g.fillText(lbl, mid - tw / 2 + 4, bx.y0 + h / 2);
    }
    g.restore();
    g.strokeStyle = sel ? C.acc : hov ? C.mut : "rgba(245,158,61,.55)"; g.lineWidth = sel ? 2 : 1;
    g.beginPath(); g.roundRect ? g.roundRect(bx.x0 + .5, bx.y0 + .5, w - 1, h - 1, 4) : g.rect(bx.x0 + .5, bx.y0 + .5, w - 1, h - 1); g.stroke();
    if (sel) { g.fillStyle = C.acc; if (bx.one !== "in") g.fillRect(bx.x0, bx.y0 + h / 2 - 6, 3, 12); if (bx.one !== "out") g.fillRect(bx.x1 - 3, bx.y0 + h / 2 - 6, 3, 12); }
  }

  function drawClip(c, tr, x, y, w, h, selected, hov, C) {
    const m = host.media(c.asset), F = fps();
    const off = !m || m.offline;
    const isA = tr.kind === "audio";
    const base = off ? C.err : isA ? (c.asset.type === "video_audio" ? "#3f8f86" : "#3f9a5f") : c.asset.type === "image" ? "#8a6fd0" : c.asset.type === "title" ? "#c07a3c" : "#4f7fc9";
    g.save();
    g.beginPath(); g.roundRect ? g.roundRect(x, y, w, h, 4) : g.rect(x, y, w, h); g.clip();
    g.fillStyle = base; g.globalAlpha = .28; g.fillRect(x, y, w, h); g.globalAlpha = 1;
    if (!off && !isA) {
      const strip = stripFor(m), im = strip ? strip.frames.find(Boolean) : thumb(m.thumbUrl);
      if (im) {
        const th = h - 16, tw = th * (im.naturalWidth || im.width) / (im.naturalHeight || im.height);
        g.globalAlpha = .85;
        const W = wrap.clientWidth;
        for (let xx = x + Math.max(0, Math.floor(-x / tw)) * tw; xx < Math.min(x + w, W); xx += tw) {
          let pic = im;
          if (strip) {                                                    // the frame that is really at this position
            const s = (c.src_in + (xx + tw / 2 - x) / ppf) / F;
            pic = strip.frames[Math.max(0, Math.min(STRIP_N - 1, Math.floor(s / strip.dur * STRIP_N)))] || im;
          }
          g.drawImage(pic, xx, y + 15, tw, th);
        }
        g.globalAlpha = 1;
      }
      if (c.asset.type === "title") { g.fillStyle = C.text; g.font = "600 13px " + css("--sans"); g.textBaseline = "middle"; g.fillText("T  " + ((c.title && c.title.text) || "").replace(/\n/g, " "), x + 6, y + 15 + (h - 15) / 2); }
    }
    if (!off && isA) {
      const pk = peaksFor(m);
      if (pk && pk.peaks && pk.n) {
        const dur = pk.duration || m.dur || 1, mid = y + 15 + (h - 15) / 2, amp = (h - 18) / 2;
        g.fillStyle = base;
        const x0 = Math.max(x, 0), x1 = Math.min(x + w, wrap.clientWidth);
        for (let xx = x0; xx < x1; xx++) {
          const s = (c.src_in + (xx - x) / ppf) / F, e = (c.src_in + (xx + 1 - x) / ppf) / F;
          let i0 = Math.floor(s / dur * pk.n), i1 = Math.max(i0 + 1, Math.ceil(e / dur * pk.n));
          if (i0 >= pk.n) break;
          let lo = 0, hi = 0;
          for (let i = i0; i < Math.min(i1, pk.n); i++) { lo = Math.min(lo, pk.peaks[2 * i]); hi = Math.max(hi, pk.peaks[2 * i + 1]); }
          const env = M.envAt(c, (xx - x) / ppf);
          g.fillRect(xx, mid - hi / 127 * amp * env, 1, Math.max(1, (hi - lo) / 127 * amp * env));
        }
      }
      // fades
      g.strokeStyle = "rgba(255,255,255,.7)"; g.lineWidth = 1;
      if (c.fade_in > 0) { g.beginPath(); g.moveTo(x, y + h); g.lineTo(x + c.fade_in * ppf, y + 14); g.stroke(); }
      if (c.fade_out > 0) { g.beginPath(); g.moveTo(x + w - c.fade_out * ppf, y + 14); g.lineTo(x + w, y + h); g.stroke(); }
    }
    if (off) {
      g.strokeStyle = "rgba(229,83,75,.5)";
      for (let xx = x - h; xx < x + w; xx += 8) { g.beginPath(); g.moveTo(xx, y + h); g.lineTo(xx + h, y); g.stroke(); }
    }
    // label bar
    g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(x, y, w, 14);
    g.fillStyle = C.text; g.font = "10.5px " + css("--sans"); g.textBaseline = "top";
    if (c.link) { g.save(); g.translate(x + 3, y + 1.5); g.scale(.46, .46); g.strokeStyle = C.text; g.lineWidth = 2.2; g.lineCap = "round"; g.stroke(Icon.path("link")); g.restore(); }
    const ind = c.link ? 18 : 4;
    const lbl = (c.name || (m && m.name) || c.asset.id) + (isA && c.gain_db ? ` ${c.gain_db > 0 ? "+" : ""}${c.gain_db.toFixed(1)} dB` : "");
    g.fillText(lbl, x + ind, y + 2);
    g.restore();
    g.strokeStyle = selected ? C.acc : hov ? C.mut : "rgba(255,255,255,.12)";
    g.lineWidth = selected ? 2 : 1;
    g.beginPath(); g.roundRect ? g.roundRect(x + .5, y + .5, w - 1, h - 1, 4) : g.rect(x + .5, y + .5, w - 1, h - 1); g.stroke();
  }

  function tc(f, F, withFrames) {
    const s = Math.floor(f / F), fr = Math.round(f - s * F);
    const mm = Math.floor(s / 60), ss = s % 60;
    return `${mm}:${String(ss).padStart(2, "0")}${withFrames ? "." + String(fr).padStart(2, "0") : ""}`;
  }

  return { init, draw, size, zoom, fit, fitRange, follow, reveal, showTrack, pointOf, lanes, tc, RULER, TH, trackH, setTrackH, resetTrackH, scaleTracks, isDragging: () => !!drag };
})();
