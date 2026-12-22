/* Curve editor: the keyframes of one clip parameter as a graph, in place of the timeline (the monitor stays visible).
   Keys are dragged in time and value; the segment that starts at the selected key shows its two bezier handles -
   dragging a handle turns any easing into a free bezier. One drag = one undo step (api.preview / api.endGesture). */
const EdCurves = (() => {
  const M = EdModel;
  const { $, esc, toast } = App;
  const api = () => Editor.api;
  const ML = 54, MR = 14, MT = 24, MB = 10;               // margins: value labels left, ruler on top
  const DIG = { opacity: 2, scale: 2, x: 0, y: 0, volume: 1, pan: 2 };
  const SPAN = { opacity: [0, 1], scale: [0.5, 1.5], x: [-100, 100], y: [-100, 100], volume: [-12, 6], pan: [-1, 1],
    crop_l: [0, 20], crop_r: [0, 20], crop_t: [0, 20], crop_b: [0, 20], rot: [-15, 15] };   // shown at least
  const PRESETS = [["soft", [0.42, 0, 0.58, 1]], ["start", [0.6, 0, 0.9, 0.4]], ["land", [0.1, 0.6, 0.3, 1]],
    ["over", [0.34, 1.56, 0.64, 1]], ["windup", [0.36, -0.5, 0.66, 1]]];
  let box, cv, g, wrap, isOpen = false, clipId = null, param = null, selKey = null, drag = null, frozen = null, view = null, sig = "";

  function init() {
    box = $("ed_curves");
    if (!box) return;
    box.innerHTML = `<div class="ed-cvbar">
        <button class="icon" id="cv_prev">‹</button><select id="cv_clip" class="cv-clip"></select><button class="icon" id="cv_next">›</button>
        <span class="grow"></span>
        <button class="btn sm ghost" id="cv_key">◆ <span></span></button>
        <input type="number" id="cv_val" class="cv-val" hidden>
        <select id="cv_ease" class="cv-sel"></select>
        <select id="cv_preset" class="cv-sel"></select>
        <span class="ed-sep"></span>
        <button class="icon" id="cv_zout">－</button>
        <button class="icon" id="cv_fit_keys">◆</button>
        <button class="icon" id="cv_fit_all">⤢</button>
        <button class="icon" id="cv_zin">＋</button>
        <button class="icon" id="cv_keys" data-i18n-title="keys.title">⌨</button>
        <button class="btn sm" id="cv_close">✕ <span></span></button>
      </div><div class="cv-body"><div class="cv-params" id="cv_params"></div><div class="cv-wrap"><canvas id="cv_canvas" tabindex="0"></canvas></div></div>`;
    cv = $("cv_canvas"); g = cv.getContext("2d"); wrap = cv.parentElement;
    cv.addEventListener("pointerdown", down);
    cv.addEventListener("pointermove", move);
    cv.addEventListener("pointerup", up);
    cv.addEventListener("pointercancel", up);
    cv.addEventListener("wheel", wheel, { passive: false });
    cv.addEventListener("dblclick", dbl);
    cv.addEventListener("keydown", key);
    Menu.bind(cv, menu);
    $("cv_clip").onchange = () => pick($("cv_clip").value);
    $("cv_prev").onclick = () => stepClip(-1);
    $("cv_next").onclick = () => stepClip(1);
    $("cv_params").onclick = e => { const b = e.target.closest("[data-p]"); if (b) { param = b.dataset.p; selKey = null; draw(); } };
    $("cv_key").onclick = toggleKey;
    $("cv_val").onchange = () => {
      const s = state();
      if (!s || selKey == null || $("cv_val").value === "") return;
      commit((c, kind) => M.setKey(c, kind, param, selKey, +$("cv_val").value));
    };
    $("cv_ease").onchange = () => setEase($("cv_ease").value);
    $("cv_preset").onchange = () => { const p = PRESETS.find(x => x[0] === $("cv_preset").value); $("cv_preset").value = ""; if (p) setEase("bezier", p[1]); };
    $("cv_zout").onclick = () => zoomView(1.4);
    $("cv_zin").onclick = () => zoomView(1 / 1.4);
    $("cv_fit_keys").onclick = fitKeys;
    $("cv_fit_all").onclick = () => { view = null; draw(); };
    $("cv_keys").onclick = () => App.showKeys("curves");
    $("cv_keys").title = t("keys.title");
    $("cv_close").onclick = close;
    $("ed_curves_btn").onclick = toggle;
    // buttons must not keep the focus: Space would press them again instead of playing
    box.addEventListener("mousedown", e => { if (e.target.closest("button")) e.preventDefault(); });
    new ResizeObserver(() => draw()).observe(wrap);
    window.addEventListener("vs:lang", () => { sig = ""; draw(); });
  }

  // ---------------------------------------------------------------- which clip, which parameter
  /** the chosen clip, its linked partner and the parameter being edited; null when nothing can be shown */
  function state() {
    const p = api().proj();
    if (!p) return null;
    const sel = api().selection().filter(id => M.clipOf(p, id));
    if (sel.length && !sel.includes(clipId) && !(clipId && M.clipOf(p, clipId) && M.group(p, M.clipOf(p, clipId)).some(c => sel.includes(c.id)))) { clipId = sel[0]; param = null; selKey = null; view = null; }
    const main = M.clipOf(p, clipId);
    if (!main) return null;
    const group = [main, ...M.group(p, main).filter(c => c.id !== main.id)];
    const list = [];
    for (const c of group) {
      const kind = M.trackOf(p, c.track).kind;
      for (const name in M.PARAMS[kind]) if (!list.some(x => x.name === name)) list.push({ name, kind, c });
    }
    let cur = list.find(x => x.name === param);
    if (!cur) { cur = list.find(x => M.keysOf(x.c, x.name).length) || list[0]; param = cur.name; selKey = null; }
    const keys = M.keysOf(cur.c, cur.name);
    if (selKey != null && !keys.some(k => k.t === selKey)) selKey = null;
    return { p, list, c: cur.c, kind: cur.kind, keys, locked: !!M.trackOf(p, cur.c.track).lock, F: p.settings.fps };
  }
  const clipList = p => p.clips.slice().sort((a, b) => a.start - b.start || p.tracks.findIndex(t => t.id === a.track) - p.tracks.findIndex(t => t.id === b.track));
  function pick(id) { clipId = id; param = null; selKey = null; view = null; api().setSel([id]); }
  function stepClip(d) {
    const p = api().proj(), list = clipList(p), i = list.findIndex(c => c.id === clipId);
    if (list.length) pick(list[(i + d + list.length) % list.length].id);
  }
  /** playhead as a frame relative to the shown clip, kept inside it */
  const headK = s => Math.max(0, Math.min(M.dur(s.c) - 1, api().time() - s.c.start));
  /** index of the segment whose handles are shown: the one starting at the selected key, for the last key the one before */
  const segment = s => (selKey == null || s.keys.length < 2 ? -1 : Math.min(s.keys.findIndex(k => k.t === selKey), s.keys.length - 2));

  // ---------------------------------------------------------------- edits
  function commit(fn) {
    const s = state();
    if (!s) return false;
    if (s.locked) { toast(t("send.locked"), true); return false; }
    const id = s.c.id, kind = s.kind;
    return api().commit(p => { const c = M.clipOf(p, id); return c ? fn(c, kind) : false; });
  }
  /** edit, then select the key at `t` - only after the edit, because state() drops a selection that points nowhere */
  function commitSelect(t, fn) { if (commit(fn)) { selKey = t; draw(); } }
  function toggleKey() {
    const s = state();
    if (!s) return;
    const k = headK(s);
    if (s.keys.some(q => q.t === k)) { commit(c => M.removeKey(c, param, k)); return; }
    commitSelect(k, (c, kind) => M.insertKey(c, kind, param, k));
  }
  function removeSel() { if (selKey == null) return; const k = selKey; selKey = null; commit(c => M.removeKey(c, param, k)); }
  function setEase(ease, cp) {
    const s = state(), i = s ? segment(s) : -1;
    if (!s) return;
    const a = i >= 0 ? s.keys[i] : s.keys.find(k => k.t === selKey);
    if (!a) { toast(t("ed.cv_pick_key"), true); return; }
    commit((c, kind) => M.setKey(c, kind, param, a.t, a.v, ease, cp));
  }

  // ---------------------------------------------------------------- geometry & zoom/pan
  function fullBounds(s) {
    const d = M.dur(s.c);
    return { t0: Math.min(0, s.keys.length ? s.keys[0].t : 0), t1: Math.max(d, s.keys.length ? s.keys[s.keys.length - 1].t : d) };
  }
  function zoomView(factor, anchorF) {
    const s = state();
    if (!s) return;
    const b = fullBounds(s), cur = view || b, span = cur.t1 - cur.t0, full = Math.max(1, b.t1 - b.t0);
    const nextSpan = Math.max(Math.min(12, full), Math.min(full, span * factor));
    if (nextSpan >= full - 0.5) { view = null; draw(); return; }
    const af = anchorF == null ? (cur.t0 + cur.t1) / 2 : anchorF;
    const frac = span > 0 ? (af - cur.t0) / span : 0.5;
    let t0 = af - frac * nextSpan, t1 = t0 + nextSpan;
    if (t0 < b.t0) { t0 = b.t0; t1 = t0 + nextSpan; }
    if (t1 > b.t1) { t1 = b.t1; t0 = t1 - nextSpan; }
    view = { t0, t1 };
    draw();
  }
  function panView(df) {
    const s = state();
    if (!s || !view) return;
    const b = fullBounds(s), span = view.t1 - view.t0;
    const t0 = Math.max(b.t0, Math.min(b.t1 - span, view.t0 + df));
    view = { t0, t1: t0 + span };
    draw();
  }
  function fitKeys() {
    const s = state();
    if (!s || !s.keys.length) { view = null; draw(); return; }
    const b = fullBounds(s);
    const k0 = s.keys[0].t, k1 = s.keys[s.keys.length - 1].t;
    const span = Math.max(s.F * 2, k1 - k0), pad = span * 0.15;
    view = { t0: Math.max(b.t0, k0 - pad), t1: Math.min(b.t1, k1 + pad) };
    if (view.t1 - view.t0 >= b.t1 - b.t0 - 1) view = null;
    draw();
  }
  function wheel(e) {
    const s = state();
    if (!s) return;
    e.preventDefault();
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      const m = mapper(s), dx = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
      panView((dx / Math.max(1, m.W - ML - MR)) * (m.r.t1 - m.r.t0));
    } else {
      const m = mapper(s), L = locate(e);
      zoomView(e.deltaY < 0 ? 0.75 : 1.33, m.f(L.x));
    }
  }
  function ranges(s) {
    if (frozen) return frozen;
    const b = fullBounds(s);
    const t0 = view ? Math.max(b.t0, view.t0) : b.t0;
    const t1 = view ? Math.min(b.t1, view.t1) : b.t1;
    let [lo, hi] = SPAN[param];
    const see = v => { lo = Math.min(lo, v); hi = Math.max(hi, v); };
    if (!s.keys.length) see(M.baseOf(s.c, s.kind, param));
    s.keys.forEach((k, i) => {
      see(k.v);
      const n = s.keys[i + 1], cp = n && M.cpOf(k);
      if (cp) { see(k.v + (n.v - k.v) * cp[1]); see(k.v + (n.v - k.v) * cp[3]); }
    });
    const pad = (hi - lo) * 0.1;
    return { t0, t1: Math.max(t0 + 1, t1), lo: lo - pad, hi: hi + pad };
  }
  const size = () => ({ W: wrap.clientWidth, H: wrap.clientHeight });
  function mapper(s) {
    const r = ranges(s), { W, H } = size(), w = Math.max(1, W - ML - MR), h = Math.max(1, H - MT - MB), span = Math.max(1, r.t1 - r.t0);
    return {
      r, W, H, x: f => ML + (f - r.t0) / span * w, f: x => r.t0 + (x - ML) / w * span,
      y: v => MT + (r.hi - v) / (r.hi - r.lo) * h, v: y => r.hi - (y - MT) / h * (r.hi - r.lo),
    };
  }
  /** the two handles of the active segment as canvas points */
  function handles(s, m) {
    const i = segment(s);
    if (i < 0) return [];
    const a = s.keys[i], b = s.keys[i + 1], cp = M.cpOf(a);
    if (!cp) return [];
    const pt = (n, k) => ({ n, a, b, x: m.x(a.t + (b.t - a.t) * cp[n * 2]), y: m.y(a.v + (b.v - a.v) * cp[n * 2 + 1]), kx: m.x(k.t), ky: m.y(k.v) });
    return [pt(0, a), pt(1, b)];
  }
  function locate(e) { const r = cv.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
  function hit(e) {
    const s = state();
    if (!s) return null;
    const m = mapper(s), L = locate(e), near = (p, d) => Math.hypot(p.x - L.x, p.y - L.y) <= d;
    const h = handles(s, m).find(p => near(p, 9));
    if (h) return { s, m, L, handle: h };
    const k = s.keys.find(q => near({ x: m.x(q.t), y: m.y(q.v) }, 9));
    if (k) return { s, m, L, key: k };
    const t = m.f(L.x), onCurve = L.y > MT && Math.abs(m.y(M.valueAt(s.c, s.kind, param, t)) - L.y) <= 8;
    return { s, m, L, t, onCurve, ruler: L.y <= MT };
  }

  // ---------------------------------------------------------------- pointer & keys
  function down(e) {
    cv.focus({ preventScroll: true });
    const h = hit(e);
    if (!h) return;
    if (e.button === 1) { e.preventDefault(); cv.setPointerCapture(e.pointerId); drag = { kind: "pan", x0: h.L.x, v0: view ? { ...view } : fullBounds(h.s) }; return; }
    if (e.button === 2) { if (h.key) { selKey = h.key.t; draw(); } return; }
    if (e.button !== 0) return;
    cv.setPointerCapture(e.pointerId);
    if (h.handle) {
      if (h.s.locked) return;
      if (h.handle.a.v === h.handle.b.v) toast(t("ed.cv_flat"), true);
      drag = { kind: "handle", n: h.handle.n, aT: h.handle.a.t, bT: h.handle.b.t, started: false };
      frozen = h.m.r;
    } else if (h.key) {
      if (e.altKey) { selKey = h.key.t; removeSel(); return; }
      selKey = h.key.t;
      if (!h.s.locked) { drag = { kind: "key", t: h.key.t, v: h.key.v, x0: h.L.x, y0: h.L.y, started: false }; frozen = h.m.r; }
      api().seek(h.s.c.start + Math.max(0, Math.min(M.dur(h.s.c) - 1, h.key.t)));
    } else {
      if (h.onCurve && h.s.keys.length > 1) {                     // a click on the curve picks that segment
        const before = h.s.keys.filter(k => k.t <= h.t);
        if (before.length) selKey = before[before.length - 1].t;
      }
      drag = { kind: "scrub" };
      scrub(h.s, h.t == null ? h.m.f(h.L.x) : h.t);
    }
    draw();
  }
  const scrub = (s, t) => api().seek(s.c.start + Math.max(0, Math.min(M.dur(s.c) - 1, Math.round(t))));

  function move(e) {
    if (!drag) {
      const h = hit(e);
      cv.style.cursor = !h ? "" : h.handle ? "crosshair" : h.key ? "move" : h.ruler ? "col-resize" : "";
      return;
    }
    const s = state();
    if (!s) return;
    const m = mapper(s), L = locate(e), id = s.c.id, kind = s.kind, name = param;
    if (drag.kind === "pan") {
      const b = fullBounds(s), span = drag.v0.t1 - drag.v0.t0;
      const df = -((L.x - drag.x0) / Math.max(1, m.W - ML - MR)) * span;
      const t0 = Math.max(b.t0, Math.min(b.t1 - span, drag.v0.t0 + df));
      view = { t0, t1: t0 + span };
      draw();
      return;
    }
    if (drag.kind === "scrub") { scrub(s, m.f(L.x)); return; }
    if (drag.kind === "key") {
      if (!drag.started && Math.hypot(L.x - drag.x0, L.y - drag.y0) < 3) return;
      drag.started = true;
      const base = M.keysOf(M.clipOf(api().base(), id), name), i = base.findIndex(k => k.t === drag.t);
      const lo = i > 0 ? base[i - 1].t + 1 : Math.ceil(m.r.t0), hi = i < base.length - 1 ? base[i + 1].t - 1 : Math.floor(m.r.t1) - 1;
      let to = Math.round(m.f(L.x - drag.x0 + m.x(drag.t)));
      const head = api().time() - s.c.start;
      if (Math.abs(m.x(head) - m.x(to)) < 6 && head !== selKey) to = head;     // snap to the playhead
      to = Math.max(lo, Math.min(Math.max(lo, hi), to));
      let v = +m.v(L.y - drag.y0 + m.y(drag.v)).toFixed(DIG[name]);
      if (e.shiftKey) { if (Math.abs(L.x - drag.x0) > Math.abs(L.y - drag.y0)) v = drag.v; else to = drag.t; }   // one axis only
      selKey = to;
      api().preview(p => M.moveKey(M.clipOf(p, id), kind, name, drag.t, to, v));
    } else if (drag.kind === "handle") {
      drag.started = true;
      const base = M.keysOf(M.clipOf(api().base(), id), name), a = base.find(k => k.t === drag.aT), b = base.find(k => k.t === drag.bT);
      if (!a || !b) return;
      const cp = M.cpOf(a).slice();
      cp[drag.n * 2] = +((m.f(L.x) - a.t) / (b.t - a.t)).toFixed(3);
      if (a.v !== b.v) cp[drag.n * 2 + 1] = +((m.v(L.y) - a.v) / (b.v - a.v)).toFixed(3);
      api().preview(p => M.setKey(M.clipOf(p, id), kind, name, a.t, a.v, "bezier", M.clampCp(cp)));
    }
    draw();
  }
  function up() {
    if (!drag) return;
    const d = drag;
    drag = null; frozen = null;
    if (d.kind !== "scrub" && d.kind !== "pan") api().endGesture(d.started);
    draw();
  }
  function dbl(e) {
    const h = hit(e);
    if (!h || h.key || h.handle || h.ruler || h.s.locked) return;
    const k = Math.max(0, Math.min(M.dur(h.s.c) - 1, Math.round(h.t)));
    if (h.s.keys.some(q => q.t === k)) { selKey = k; draw(); return; }
    const v = +h.m.v(h.L.y).toFixed(DIG[param]);
    commitSelect(k, (c, kind) => (h.onCurve ? M.insertKey(c, kind, param, k) : M.setKey(c, kind, param, k, v)));
  }
  function key(e) {
    const s = state();
    if (!s || e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key, big = e.shiftKey ? 10 : 1;
    if (k === "Escape") { if (selKey != null) { selKey = null; draw(); } else close(); }
    else if (selKey != null && (k === "Delete" || k === "Backspace")) removeSel();
    else if (selKey != null && /^Arrow/.test(k)) {
      const q = s.keys.find(x => x.t === selKey), P = M.PARAMS[s.kind][param];
      const to = selKey + (k === "ArrowLeft" ? -big : k === "ArrowRight" ? big : 0);
      const v = +(q.v + (k === "ArrowUp" ? 1 : k === "ArrowDown" ? -1 : 0) * P.step * big).toFixed(4);
      const from = selKey;
      if (to !== from && s.keys.some(x => x.t === to)) { e.preventDefault(); e.stopPropagation(); return; }
      commitSelect(to, (c, kind) => M.moveKey(c, kind, param, from, to, v));
    } else if (k !== "Delete" && k !== "Backspace") return;      // without a selected key Delete does nothing: the clip is not visible here
    e.preventDefault(); e.stopPropagation();                    // not also an editor shortcut
  }
  function menu(e) {
    const h = hit(e);
    if (!h) return null;
    const s = h.s;
    if (h.key) {
      selKey = h.key.t; draw();
      const i = s.keys.indexOf(h.key), a = s.keys[Math.min(i, s.keys.length - 2)];
      return { title: t("ed.p_" + param), items: [
        ...(s.keys.length > 1 ? M.EASES.map(x => ({ label: t("ed.ease_" + x), checked: a.ease === x, disabled: s.locked, run: () => setEase(x) })) : []),
        s.keys.length > 1 && "-",
        { label: t("ed.cv_del_key"), icon: "✕", kbd: t("edm.k_del"), danger: true, disabled: s.locked, run: removeSel },
      ] };
    }
    const k = Math.max(0, Math.min(M.dur(s.c) - 1, Math.round(h.t == null ? 0 : h.t)));
    return { title: t("ed.p_" + param), items: [
      { label: t("ed.cv_add_here"), icon: "◆", disabled: s.locked || s.keys.some(q => q.t === k), run: () => commitSelect(k, (c, kind) => M.insertKey(c, kind, param, k)) },
      { label: t("ed.key_clear"), icon: "✕", danger: true, disabled: s.locked || !s.keys.length, run: () => commit(c => M.clearCurve(c, param)) },
      "-",
      { label: t("ed.cv_close"), icon: "▤", run: close },
    ] };
  }

  // ---------------------------------------------------------------- drawing
  function renderBar(s) {
    const p = api().proj();
    const label = c => `${M.trackOf(p, c.track).name} · ${EdTimeline.tc(c.start, p.settings.fps, true)} · ${c.name || api().media(c.asset).name || ""}`.slice(0, 60);
    const next = JSON.stringify([clipList(p).map(c => [c.id, label(c)]), clipId, s && s.list.map(x => [x.name, M.keysOf(x.c, x.name).length > 0]), param, I18N.lang]);
    if (next !== sig) {
      sig = next;
      $("cv_clip").innerHTML = (s ? "" : `<option value="">${esc(t("ed.cv_pick_clip"))}</option>`) +
        clipList(p).map(c => `<option value="${esc(c.id)}" ${c.id === clipId ? "selected" : ""}>${esc(label(c))}</option>`).join("");
      $("cv_params").innerHTML = s ? s.list.map(x => `<button class="cv-p ${x.name === param ? "on" : ""}" data-p="${x.name}" title="${esc(t("ed.p_" + x.name))}"><span>${esc(t("ed.p_" + x.name))}</span>${M.keysOf(x.c, x.name).length ? "<i>◆</i>" : ""}</button>`).join("") : "";
      $("cv_ease").innerHTML = M.EASES.map(x => `<option value="${x}">${esc(t("ed.ease_" + x))}</option>`).join("");
      $("cv_preset").innerHTML = `<option value="">${esc(t("ed.cv_presets"))}</option>` + PRESETS.map(x => `<option value="${x[0]}">${esc(t("ed.cv_p_" + x[0]))}</option>`).join("");
      $("cv_key").lastElementChild.textContent = t("ed.cv_key");
      $("cv_close").lastElementChild.textContent = t("ed.cv_close");
      for (const [id, k] of [["cv_prev", "ed.cv_prev"], ["cv_next", "ed.cv_next"], ["cv_clip", "ed.clip"], ["cv_key", "ed.key_toggle"], ["cv_val", "ed.cv_value"], ["cv_ease", "ed.cv_ease"], ["cv_preset", "ed.cv_presets"], ["cv_zout", "ed.zoom_out"], ["cv_zin", "ed.zoom_in"], ["cv_fit_keys", "ed.cv_fit_keys"], ["cv_fit_all", "ed.zoom_fit"], ["cv_close", "ed.cv_close_tip"]]) $(id).title = t(k);
    }
    const q = s && selKey != null ? s.keys.find(k => k.t === selKey) : null, i = s ? segment(s) : -1;
    $("cv_key").disabled = !s || s.locked;
    $("cv_key").classList.toggle("on", !!(s && s.keys.some(k => k.t === api().time() - s.c.start)));
    $("cv_val").hidden = !q;
    $("cv_val").disabled = !q || s.locked;
    if (document.activeElement !== $("cv_val")) $("cv_val").value = q ? +q.v.toFixed(DIG[param]) : "";
    $("cv_ease").disabled = $("cv_preset").disabled = i < 0 || s.locked;
    if (i >= 0) $("cv_ease").value = s.keys[i].ease;
    $("cv_fit_keys").disabled = !s || !s.keys.length;
  }
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const nice = x => { const p = Math.pow(10, Math.floor(Math.log10(x))); return [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= x); };

  function draw() {
    if (!isOpen || !api().proj()) return;
    const s = state();
    renderBar(s);
    const { W, H } = size(), dpr = window.devicePixelRatio || 1;
    if (!W || !H) return;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); cv.style.width = W + "px"; cv.style.height = H + "px"; }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const C = { bg: css("--bg"), panel: css("--panel"), line: css("--line"), line2: css("--line2"), mut: css("--mut"), dim: css("--dim"), acc: css("--acc"), text: css("--text") };
    g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
    g.font = "10.5px " + css("--mono"); g.textBaseline = "middle";
    const centre = txt => { g.fillStyle = C.mut; g.textAlign = "center"; g.fillText(txt, W / 2, H / 2 + 18); g.textAlign = "left"; };
    if (!s) { centre(t("ed.cv_pick_clip")); return; }
    const m = mapper(s), d = M.dur(s.c), F = s.F;
    g.fillStyle = C.panel; g.fillRect(m.x(0), MT, m.x(d) - m.x(0), H - MT - MB);               // the clip itself; outside it stays dark
    g.strokeStyle = C.line; g.lineWidth = 1;
    const vs = nice((m.r.hi - m.r.lo) / Math.max(2, (H - MT - MB) / 34));
    g.fillStyle = C.dim; g.textAlign = "right";
    for (let v = Math.ceil(m.r.lo / vs) * vs; v <= m.r.hi; v += vs) {
      const y = Math.round(m.y(v)) + .5;
      g.beginPath(); g.moveTo(ML, y); g.lineTo(W - MR, y); g.stroke();
      g.fillText(String(+v.toFixed(3)), ML - 8, y);
    }
    g.textAlign = "left";
    const ts = nice(Math.max(1 / F, (m.r.t1 - m.r.t0) / F / Math.max(2, (W - ML - MR) / 80)));
    for (let sec = Math.ceil(m.r.t0 / F / ts) * ts; sec * F <= m.r.t1 + 1e-6; sec += ts) {
      const x = Math.round(m.x(sec * F)) + .5;
      g.beginPath(); g.moveTo(x, MT); g.lineTo(x, H - MB); g.stroke();
      g.fillText(+sec.toFixed(3) + " s", x + 3, MT / 2);
    }
    // curve
    g.strokeStyle = C.acc; g.lineWidth = 2;
    if (!s.keys.length) g.setLineDash([5, 5]);
    g.beginPath();
    for (let x = ML; x <= W - MR; x += 2) { const y = m.y(M.valueAt(s.c, s.kind, param, m.f(x))); x === ML ? g.moveTo(x, y) : g.lineTo(x, y); }
    g.stroke(); g.setLineDash([]);
    // handles of the active segment
    for (const h of handles(s, m)) {
      g.strokeStyle = C.mut; g.lineWidth = 1; g.beginPath(); g.moveTo(h.kx, h.ky); g.lineTo(h.x, h.y); g.stroke();
      g.fillStyle = C.bg; g.strokeStyle = C.text; g.lineWidth = 1.5; g.beginPath(); g.arc(h.x, h.y, 5, 0, Math.PI * 2); g.fill(); g.stroke();
    }
    for (const k of s.keys) {
      const x = m.x(k.t), y = m.y(k.v), on = k.t === selKey, r = on ? 7 : 5.5;
      g.fillStyle = on ? C.acc : C.bg; g.strokeStyle = on ? C.text : C.acc; g.lineWidth = 1.5;
      g.beginPath(); g.moveTo(x, y - r); g.lineTo(x + r, y); g.lineTo(x, y + r); g.lineTo(x - r, y); g.closePath(); g.fill(); g.stroke();
    }
    // playhead
    const px = m.x(api().time() - s.c.start);
    if (px >= ML && px <= W - MR) { g.strokeStyle = C.text; g.lineWidth = 1; g.beginPath(); g.moveTo(Math.round(px) + .5, 0); g.lineTo(Math.round(px) + .5, H - MB); g.stroke(); }
    const i = segment(s), cp = i >= 0 && M.cpOf(s.keys[i]);
    g.fillStyle = C.mut; g.textAlign = "right";
    if (cp) g.fillText(`cubic-bezier(${cp.map(v => +v.toFixed(2)).join(", ")})`, W - MR - 6, MT + 12);
    g.textAlign = "left";
    if (!s.keys.length) centre(t("ed.cv_empty"));
    else if (s.keys.length === 1) centre(t("ed.cv_one"));
  }

  // ---------------------------------------------------------------- open / close
  /** show the graph for a clip (default: the selected one) and optionally one parameter */
  function open(id, name) {
    if (!box || !api().proj()) return;
    const p = api().proj();
    isOpen = true;
    box.hidden = false;
    $("tab-editor").classList.add("curves");
    $("ed_curves_btn").classList.add("on");
    if (id && M.clipOf(p, id)) { clipId = id; param = name || null; selKey = null; view = null; if (!api().selection().includes(id)) api().setSel([id]); }
    else if (!api().selection().length && !M.clipOf(p, clipId)) {                    // nothing selected: take the clip under the playhead
      const at = api().time(), c = clipList(p).find(x => x.start <= at && M.end(x) > at) || clipList(p)[0];
      if (c) api().setSel([c.id]);
    }
    draw();
    cv.focus({ preventScroll: true });
  }
  function close() {
    if (!isOpen) return;
    isOpen = false; drag = null; frozen = null;
    box.hidden = true;
    $("tab-editor").classList.remove("curves");
    $("ed_curves_btn").classList.remove("on");
    EdTimeline.size(); EdTimeline.draw();
  }
  const toggle = () => (isOpen ? close() : open());

  return { init, draw, open, close, toggle, isOpen: () => isOpen };
})();
