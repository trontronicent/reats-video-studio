/* Grid editor: the beat grid of one song (or the project's own grid) in place of the timeline, like the curve editor.
   Waveform + transient curve + graded grid lines; anchors are handles (filled = locked, hollow = from the analysis).
   Drag an anchor (it settles on the nearest transient, Alt = free), double-click to set one, Del / L / arrows on the
   selected one. Section tools act on the section under the cursor. Song grids are saved to the library (own undo with
   Ctrl+Z / Ctrl+Y here), the free project grid goes through the project's undo. */
const EdGridView = (() => {
  const G = EdGrid;
  const { $, esc, toast, post, get } = App;
  const api = () => Editor.api;
  const RT = 30, HB = 16;                                  // ruler on top, anchor band height
  let box, cv, g, wrap, isOpen = false;
  let src = null;          // {kind: "song", clip, asset, kind2: "audio"|"video", F} | {kind: "free"}
  let grid = null, view = { t0: 0, pps: 80 }, sel = null, cursor = null, drag = null, hist = [], fut = [];
  let wave = null, onset = null, waveKey = "", onsetKey = "", busy = false, taps = [], metro = false, metroT = 0, metroNext = 0;
  let saveT = 0, pending = null;

  function init() {
    box = $("ed_gridv");
    if (!box) return;
    box.innerHTML = `<div class="ed-cvbar">
        <select id="gv_src" class="cv-clip" data-i18n-title="gv.src_tip"></select>
        <small id="gv_info" class="gv-info"></small>
        <span class="grow"></span>
        <button class="btn sm ghost" id="gv_x2" data-i18n-title="gv.x2_tip">×2</button>
        <button class="btn sm ghost" id="gv_h2" data-i18n-title="gv.h2_tip">÷2</button>
        <input type="number" id="gv_bpm" class="cv-val" step="0.01" min="20" max="400" data-i18n-title="gv.bpm_tip">
        <button class="btn sm ghost" id="gv_tap" data-i18n-title="gv.tap_tip"><span data-i18n="gv.tap"></span></button>
        <button class="btn sm ghost" id="gv_const" data-i18n-title="gv.const_tip">≡ <span data-i18n="gv.const"></span></button>
        <button class="btn sm ghost" id="gv_down" data-i18n-title="gv.down_tip">1↓</button>
        <select id="gv_meter" class="cv-sel" data-i18n-title="gv.meter_tip"></select>
        <button class="btn sm ghost" id="gv_ins" data-i18n-title="gv.ins_tip">+♩</button>
        <button class="btn sm ghost" id="gv_rem" data-i18n-title="gv.rem_tip">−♩</button>
        <span class="ed-sep"></span>
        <button class="btn sm ghost" id="gv_sec" data-i18n-title="gv.sec_tip">⟳ <span data-i18n="gv.sec"></span></button>
        <button class="btn sm ghost" id="gv_all" data-i18n-title="gv.all_tip">⟳ <span data-i18n="gv.all"></span></button>
        <button class="btn sm ghost" id="gv_metro" data-i18n-title="gv.metro_tip">♪ <span data-i18n="gv.metro"></span></button>
        <span class="ed-sep"></span>
        <button class="icon" id="gv_zout" data-i18n-title="ed.zoom_out">－</button>
        <button class="icon" id="gv_zfit" data-i18n-title="ed.zoom_fit">⤢</button>
        <button class="icon" id="gv_zin" data-i18n-title="ed.zoom_in">＋</button>
        <button class="icon" id="gv_keys" data-i18n-title="keys.title">⌨</button>
        <button class="btn sm" id="gv_close" data-i18n-title="gv.close_tip">✕ <span data-i18n="gv.close"></span></button>
      </div><div class="cv-wrap"><canvas id="gv_canvas" tabindex="0"></canvas></div>`;
    I18N.apply(box);
    cv = $("gv_canvas"); g = cv.getContext("2d"); wrap = cv.parentElement;
    cv.addEventListener("pointerdown", down);
    cv.addEventListener("pointermove", move);
    cv.addEventListener("pointerup", up);
    cv.addEventListener("pointercancel", up);
    cv.addEventListener("dblclick", dbl);
    cv.addEventListener("wheel", wheel, { passive: false });
    cv.addEventListener("keydown", key);
    Menu.bind(cv, contextMenu);
    $("gv_src").onchange = () => pickSource($("gv_src").value);
    $("gv_x2").onclick = () => sectionEdit(i => G.scaleSection(grid, i, 2));
    $("gv_h2").onclick = () => sectionEdit(i => G.scaleSection(grid, i, 0.5));
    $("gv_bpm").onchange = () => { const v = +$("gv_bpm").value; if (v) sectionEdit(i => G.setSectionBpm(grid, i, v)); };
    $("gv_tap").onclick = tap;
    $("gv_const").onclick = () => { const b = curBeat(); if (b != null) apply(G.makeConstant(grid, b)); };
    $("gv_down").onclick = () => { const b = curBeat(); if (b != null) apply(G.setDownbeat(grid, b)); };
    $("gv_meter").innerHTML = [2, 3, 4, 5, 6, 7, 9, 12].map(n => `<option value="${n}">${n}/4</option>`).join("");
    $("gv_meter").onchange = () => { const b = curBeat(); if (b != null) apply(G.setMeter(grid, b, +$("gv_meter").value)); };
    $("gv_ins").onclick = () => { const b = curBeat(); if (b != null) apply(G.insertBeat(grid, b)); };
    $("gv_rem").onclick = () => { const b = curBeat(); if (b != null) apply(G.removeBeat(grid, b)); };
    $("gv_sec").onclick = () => analyze(true);
    $("gv_all").onclick = () => analyze(false);
    $("gv_metro").onclick = () => { metro = !metro; $("gv_metro").classList.toggle("on", metro); };
    $("gv_zout").onclick = () => zoomBy(1 / 1.35);
    $("gv_zin").onclick = () => zoomBy(1.35);
    $("gv_zfit").onclick = fitSong;
    $("gv_keys").onclick = () => App.showKeys("grid");
    $("gv_close").onclick = close;
    $("ed_grid_btn").onclick = toggle;
    box.addEventListener("mousedown", e => { if (e.target.closest("button")) e.preventDefault(); });
    new ResizeObserver(() => draw()).observe(wrap);
    window.addEventListener("vs:lang", () => { I18N.apply(box); if (isOpen) { renderBar(); draw(); } });
  }

  // ---------------------------------------------------------------- source & data
  const F = () => api().F();
  /** song seconds <-> timeline frames for the clip being edited (free grid: timeline seconds) */
  const toFrame = t => (src && src.kind === "song" ? Math.round(t * F() + clipOf().start - clipOf().src_in) : Math.round(t * F()));
  const toSec = f => (src && src.kind === "song" ? (f - clipOf().start + clipOf().src_in) / F() : f / F());
  const clipOf = () => EdModel.clipOf(api().proj(), src.clip) || { start: 0, src_in: 0 };

  function sources() {
    const p = api().proj(), out = [];
    const seen = new Set();
    for (const c of p.clips.filter(c => EdModel.trackOf(p, c.track).kind === "audio").sort((a, b) => a.start - b.start)) {
      if (seen.has(c.asset.id)) continue;
      seen.add(c.asset.id);
      out.push({ value: c.id, label: api().media(c.asset).name || c.asset.id });
    }
    out.push({ value: "free", label: t("gv.free") });
    return out;
  }
  function pickSource(v) {
    const p = api().proj();
    stopMetro();
    flush();
    if (v === "free") {
      src = { kind: "free" };
      const pg = p.grid && p.grid.mode === "free" && p.grid.anchors ? p.grid : null;
      grid = pg ? JSON.parse(JSON.stringify(pg)) : null;
      if (!grid) {                                          // a free grid starts from what the ruler shows now (or 120 BPM)
        const cur = api().grid();
        grid = cur ? JSON.parse(JSON.stringify(cur.g)) : G.legacy(120, 0);
        grid.source = "edited";
      }
    } else {
      const c = EdModel.clipOf(p, v);
      if (!c) return;
      src = { kind: "song", clip: c.id, asset: c.asset, gkind: api().gridKind(c.asset) };
      grid = api().gridOf(c.asset);
      grid = grid ? JSON.parse(JSON.stringify(grid)) : null;
    }
    hist = []; fut = []; sel = null;
    loadMedia();
    centreOnPlayhead();
    renderBar(); draw();
  }
  function loadMedia() {
    if (!src || src.kind !== "song") { wave = onset = null; waveKey = onsetKey = ""; return; }
    const m = api().media(src.asset);
    const wk = m.peaksUrl || "";
    if (wk !== waveKey) {                                    // the same song again keeps what is already loaded
      waveKey = wk; wave = null;
      if (wk) fetch(wk).then(r => (r.ok ? r.json() : null)).then(j => { if (j && waveKey === wk) { wave = j; draw(); } else if (waveKey === wk) waveKey = ""; }).catch(() => { if (waveKey === wk) waveKey = ""; });
    }
    const ok = `/api/grid/onset?kind=${src.gkind}&id=${encodeURIComponent(src.asset.id)}&n=60000`;
    if (ok !== onsetKey) {
      onsetKey = ok; onset = null;
      get(ok).then(j => { if (onsetKey === ok) { onset = j; draw(); } }).catch(() => { if (onsetKey === ok) onsetKey = ""; });
    }
  }
  function songDur() {
    if (src && src.kind === "song") { const m = api().media(src.asset); return m.dur || (wave && wave.duration) || 0; }
    return Math.max(10, EdModel.projectEnd(api().proj()) / F());
  }

  // ---------------------------------------------------------------- edits, undo, save
  function apply(ng, keepSel) {
    if (!ng) { toast(t("gv.not_possible"), true); return false; }
    hist.push(grid); if (hist.length > 100) hist.shift(); fut = [];
    grid = ng;
    if (!keepSel && sel != null && !G.anchors(grid).some(a => a.beat === sel)) sel = null;
    persist(); renderBar(); draw();
    return true;
  }
  function undo() { if (!hist.length) return; fut.push(grid); grid = hist.pop(); persist(); renderBar(); draw(); }
  function redo() { if (!fut.length) return; hist.push(grid); grid = fut.pop(); persist(); renderBar(); draw(); }
  /** songs: saved to the library shortly after the last change; free grid: into the project (its own undo step) */
  function persist() {
    if (!src || !grid) return;
    if (src.kind === "free") {
      const g0 = grid;
      api().commit(p => { p.grid = { ...g0, mode: "free", snap: p.grid && p.grid.snap, ruler: p.grid && p.grid.ruler }; if (!p.grid.snap) delete p.grid.snap; if (!p.grid.ruler) delete p.grid.ruler; return true; });
      return;
    }
    const it = libItem();
    if (it) it.grid = grid;                                  // the ruler follows at once, the server copy a moment later
    api().gridChanged();
    clearTimeout(saveT);
    const s = src, g0 = grid;
    pending = async () => {
      pending = null;
      try { const r = await post("/api/grid/save", { kind: s.gkind, id: s.asset.id, grid: g0 }); if (grid === g0 && r.grid) { const x = libItem(s); if (x) x.grid = r.grid; } }
      catch (e) { toast(e.message, true); }
    };
    saveT = setTimeout(() => pending && pending(), 400);
  }
  /** write a waiting change now (before an analysis reads the stored grid, or when the view closes) */
  async function flush() { clearTimeout(saveT); if (pending) await pending(); }
  function libItem(s = src) {
    if (!s || s.kind !== "song") return null;
    const lib = s.gkind === "audio" ? AudioLib.getLib() || [] : App.getLib() || [];
    return lib.find(x => x.id === s.asset.id) || null;
  }
  async function analyze(section) {
    if (!src || src.kind !== "song" || busy) return;
    const s0 = src, body = { kind: src.gkind, id: src.asset.id };
    const same = () => src && src.kind === "song" && src.gkind === s0.gkind && src.asset.id === s0.asset.id;
    if (section) {
      const s = sectionSpan();
      if (!s) return;
      body.t0 = s[0]; body.t1 = s[1];
    }
    busy = true; renderBar();
    try {
      await flush();
      const r = await post("/api/grid/analyze", body);
      if (r.grid) {
        if (same()) { hist.push(grid); fut = []; grid = r.grid; }       // the source may have changed meanwhile
        const it = libItem(s0); if (it) it.grid = r.grid;
        api().gridChanged();
        if (r.grid.warn && r.grid.warn.length) toast(t("gv.warn", { n: r.grid.warn.length }), true);
      }
    } catch (e) { toast(e.message, true); }
    busy = false;
    if (!isOpen) return;
    renderBar(); draw();
    if (!same() && src && src.kind === "song" && !grid) analyze(false);        // it had to wait for this analysis
  }
  /** seconds of the section (between two anchors) the cursor is in; whole visible span without anchors around */
  function sectionSpan() {
    const A = G.anchors(grid), t = cursorT();
    if (A.length < 2) return [view.t0, view.t0 + wrap.clientWidth / view.pps];
    const i = G.sectionAt(grid, G.beatOf(grid, t));
    return [A[i].t, A[i + 1].t];
  }
  function sectionEdit(fn) {
    if (!grid) return;
    apply(fn(G.sectionAt(grid, G.beatOf(grid, cursorT()))));
  }
  const cursorT = () => (cursor != null ? cursor : toSec(api().time()));
  const curBeat = () => (grid ? Math.round(G.beatOf(grid, cursorT())) : null);
  function tap() {
    const now = performance.now() / 1000;
    if (taps.length && now - taps[taps.length - 1] > 2) taps = [];
    taps.push(now); if (taps.length > 12) taps.shift();
    const bpm = G.tapBpm(taps);
    $("gv_tap").querySelector("span").textContent = bpm ? bpm.toFixed(1) : `${t("gv.tap")} ${taps.length}/4`;
    if (bpm && grid) sectionEdit(i => G.setSectionBpm(grid, i, Math.round(bpm * 10) / 10));
  }

  // ---------------------------------------------------------------- view
  const x2t = x => view.t0 + x / view.pps;
  const t2x = s => (s - view.t0) * view.pps;
  function centreOnPlayhead() {
    const W = wrap.clientWidth || 800, t0 = toSec(api().time());
    const s = grid ? G.spb(grid, G.sectionAt(grid, G.beatOf(grid, t0))) : 0.5;
    view.pps = Math.max(10, Math.min(2000, W / (s * 4 * 8)));          // about eight bars
    view.t0 = Math.max(-1, t0 - W / view.pps / 3);
  }
  function zoomBy(k) {
    const W = wrap.clientWidth || 800, cx = W / 2, at = x2t(cx);
    view.pps = Math.max(5, Math.min(4000, view.pps * k));
    view.t0 = at - cx / view.pps;
    draw();
  }
  function fitSong() {
    const W = wrap.clientWidth || 800, dur = Math.max(4, songDur());
    view.pps = Math.max(5, Math.min(4000, (W - 24) / dur));
    view.t0 = -12 / view.pps;
    draw();
  }
  function jumpAnchor(dir) {
    if (!grid) return;
    const A = G.anchors(grid);
    if (!A.length) return;
    const cur = sel != null ? A.find(a => a.beat === sel)?.t ?? cursorT() : cursorT();
    const tgt = dir > 0 ? A.find(a => a.t > cur + 1e-4) : A.slice().reverse().find(a => a.t < cur - 1e-4);
    if (!tgt) return;
    sel = tgt.beat; cursor = tgt.t;
    const W = wrap.clientWidth || 800;
    if (t2x(tgt.t) < 40 || t2x(tgt.t) > W - 40) view.t0 = tgt.t - W / view.pps / 3;
    const f = toFrame(tgt.t);
    if (f >= 0) api().seek(f);
    renderBar(); draw();
  }
  function contextMenu(e) {
    if (!src) return null;
    const p = pt(e), a = anchorAt(p.x, p.y), t0 = x2t(p.x), song = src.kind === "song";
    if (a) {
      sel = a.beat; cursor = a.t; renderBar(); draw();
      const bb = G.barBeat(grid, a.beat);
      return { title: `${t("ed.bar")} ${bb.bar}.${bb.beat}`, items: [
        { label: t(a.lock ? "gv.unlock_anchor" : "gv.lock_anchor"), icon: "svg:lock", kbd: "L", run: () => apply(G.toggleLock(grid, a.beat), true) },
        { label: t("gv.set_downbeat"), icon: "1↓", run: () => apply(G.setDownbeat(grid, a.beat)) },
        { label: t("gv.del_anchor"), icon: "svg:trash", kbd: t("edm.k_del"), danger: true, disabled: G.anchors(grid).length < 2, run: () => apply(G.removeAnchor(grid, a.beat)) },
      ] };
    }
    cursor = t0; renderBar(); draw();
    const b = grid ? Math.round(G.beatOf(grid, t0)) : null;
    const many = grid && G.anchors(grid).length > 2;
    return { title: grid ? `${t("ed.bar")} ${G.label(grid, t0)}` : t("ed.grid_edit"), items: [
      grid && { label: t("gv.add_anchor"), icon: "＋", run: () => { const ts = e.altKey ? t0 : settle(t0); if (apply(G.addAnchor(grid, ts))) { sel = Math.round(G.beatOf(grid, ts)); draw(); } } },
      grid && { label: t("gv.set_downbeat"), icon: "1↓", run: () => b != null && apply(G.setDownbeat(grid, b)) },
      grid && "-",
      grid && { label: t("gv.x2_tip"), icon: "×2", run: () => sectionEdit(i => G.scaleSection(grid, i, 2)) },
      grid && { label: t("gv.h2_tip"), icon: "÷2", run: () => sectionEdit(i => G.scaleSection(grid, i, 0.5)) },
      many && { label: t("gv.const"), icon: "≡", run: () => b != null && apply(G.makeConstant(grid, b)) },
      song && "-",
      song && { label: t("gv.sec_tip"), icon: "⟳", disabled: busy, run: () => analyze(true) },
      song && { label: t("gv.all_tip"), icon: "⟳", disabled: busy, run: () => analyze(false) },
    ] };
  }
  function wheel(e) {
    e.preventDefault();
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) { view.t0 += (e.deltaX || e.deltaY) / view.pps; draw(); return; }
    const r = cv.getBoundingClientRect(), x = e.clientX - r.left, at = x2t(x);
    view.pps = Math.max(5, Math.min(4000, view.pps * (e.deltaY < 0 ? 1.2 : 1 / 1.2)));
    view.t0 = at - x / view.pps;
    draw();
  }

  // ---------------------------------------------------------------- pointer & keys
  function pt(e) { const r = cv.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
  function anchorAt(x, y) {
    if (!grid || y > RT + HB + 4) return null;
    let best = null;
    for (const a of G.anchors(grid)) { const d = Math.abs(t2x(a.t) - x); if (d <= 7 && (!best || d < best.d)) best = { a, d }; }
    return best && best.a;
  }
  /** nearest transient peak within +-25 ms (seconds), or t */
  function settle(t) {
    if (!onset || !onset.onset || !onset.duration) return t;
    const n = onset.n, k = n / onset.duration, w = Math.max(1, Math.round(0.025 * k));
    const i = Math.round(t * k);
    let bi = -1, bv = 40;
    for (let j = Math.max(0, i - w); j <= Math.min(n - 1, i + w); j++) if (onset.onset[j] > bv) { bv = onset.onset[j]; bi = j; }
    return bi < 0 ? t : (bi + 0.5) / k;
  }
  function down(e) {
    if (e.button !== 0 || !src) return;
    cv.focus({ preventScroll: true });
    cv.setPointerCapture(e.pointerId);
    const p = pt(e), a = anchorAt(p.x, p.y);
    if (a) { sel = a.beat; drag = { kind: "anchor", beat: a.beat, x0: p.x, started: false, base: grid }; draw(); return; }
    drag = { kind: "pan", x0: p.x, t0: view.t0, started: false };
  }
  function move(e) {
    const p = pt(e);
    if (!drag) { cv.style.cursor = anchorAt(p.x, p.y) ? "ew-resize" : p.y < RT ? "pointer" : "grab"; return; }
    if (!drag.started && Math.abs(p.x - drag.x0) < 3) return;
    drag.started = true;
    if (drag.kind === "pan") { view.t0 = drag.t0 - (p.x - drag.x0) / view.pps; cv.style.cursor = "grabbing"; draw(); return; }
    let t = x2t(p.x);
    if (!e.altKey) t = settle(t);
    const ng = G.moveAnchor(drag.base, drag.beat, t);
    if (ng) { grid = ng; draw(); }
  }
  function up(e) {
    if (!drag) return;
    const d = drag; drag = null; cv.style.cursor = "";
    if (d.kind === "anchor") {
      if (d.started && grid !== d.base) { const ng = grid; grid = d.base; apply(ng, true); }
      return;
    }
    if (!d.started) {                                       // a click: cursor (and playhead) here
      const t0 = x2t(pt(e).x);
      cursor = t0; sel = null;
      const f = toFrame(t0);
      if (f >= 0) api().seek(f);
      renderBar(); draw();
    }
  }
  function dbl(e) {
    if (!grid) return;
    const p = pt(e), t0 = e.altKey ? x2t(p.x) : settle(x2t(p.x));
    const ng = G.addAnchor(grid, t0);
    if (apply(ng)) { sel = Math.round(G.beatOf(grid, t0)); draw(); }
  }
  function key(e) {
    if (!src) return;
    // AltGr (German "[" and "]") arrives as Ctrl+Alt: a printed character, not a shortcut with modifiers
    const ag = (e.getModifierState && e.getModifierState("AltGraph")) || (e.ctrlKey && e.altKey && !e.metaKey && e.key.length === 1 && !/^[a-z0-9]$/i.test(e.key));
    const k = e.key, c = !ag && (e.ctrlKey || e.metaKey);
    let done = true;
    if (c && k.toLowerCase() === "z") (e.shiftKey ? redo() : undo());
    else if (c && k.toLowerCase() === "y") redo();
    else if (c || (e.altKey && !ag)) done = false;
    else if (k === "Escape") { if (sel != null) { sel = null; draw(); } else close(); }
    else if (k.toLowerCase() === "t") tap();
    else if (k.toLowerCase() === "m") { metro = !metro; $("gv_metro").classList.toggle("on", metro); }
    else if (k.toLowerCase() === "g") close();
    else if (k === "[") jumpAnchor(-1);
    else if (k === "]") jumpAnchor(1);
    else if (k === "+" || k === "=") zoomBy(1.35);
    else if (k === "-" || k === "_") zoomBy(1 / 1.35);
    else if (k === "0") fitSong();
    else if (sel != null && (k === "Delete" || k === "Backspace")) apply(G.removeAnchor(grid, sel));
    else if (sel != null && k.toLowerCase() === "l") apply(G.toggleLock(grid, sel), true);
    else if (sel != null && (k === "ArrowLeft" || k === "ArrowRight")) {
      const a = G.anchors(grid).find(x => x.beat === sel), d = (k === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 0.01 : 0.001);
      if (a) apply(G.moveAnchor(grid, sel, a.t + d), true);
    } else done = false;
    if (done) { e.preventDefault(); e.stopPropagation(); }
  }

  // ---------------------------------------------------------------- metronome (clicks through the preview's audio bus)
  function stopMetro() { metroNext = 0; }
  function metroTick() {
    if (!isOpen || !metro || !grid || !EdPlayer.isPlaying()) { metroNext = 0; return; }
    const { ac, out, latency } = EdPlayer.audio(), nowS = toSec(EdPlayer.time()), ahead = 0.25;
    if (metroNext > nowS + ahead + 0.5 || metroNext < nowS - 0.5) metroNext = nowS;     // jumped or looped
    const from = Math.max(nowS, metroNext);
    for (const p of G.points(grid, from, nowS + ahead, "1/4")) {
      const when = ac.currentTime + (p.t - nowS) - (latency || 0);     // nowS is what is heard now, it left the context earlier
      if (when < ac.currentTime) continue;
      const o = ac.createOscillator(), v = ac.createGain();
      o.frequency.value = p.lvl <= 1 ? 1760 : 1180;
      v.gain.setValueAtTime(0.0001, when); v.gain.exponentialRampToValueAtTime(p.lvl <= 1 ? 0.5 : 0.3, when + 0.002);
      v.gain.exponentialRampToValueAtTime(0.0001, when + 0.05);
      o.connect(v); v.connect(out); o.start(when); o.stop(when + 0.06);
      metroNext = p.t + 1e-4;
    }
  }

  // ---------------------------------------------------------------- drawing
  function renderBar() {
    if (!isOpen) return;
    const opts = sources(), cur = src ? (src.kind === "free" ? "free" : src.clip) : "";
    $("gv_src").innerHTML = opts.map(o => `<option value="${esc(o.value)}"${o.value === cur ? " selected" : ""}>${esc(o.label)}</option>`).join("");
    const song = src && src.kind === "song";
    for (const id of ["gv_sec", "gv_all"]) $(id).disabled = !song || busy;
    for (const id of ["gv_x2", "gv_h2", "gv_bpm", "gv_tap", "gv_down", "gv_meter", "gv_ins", "gv_rem"]) $(id).disabled = !grid;
    $("gv_const").disabled = !grid || G.anchors(grid).length <= 2;
    if (!grid) { $("gv_info").textContent = song ? t("gv.none") : ""; return; }
    const b = G.beatOf(grid, cursorT()), i = G.sectionAt(grid, b), bb = G.barBeat(grid, Math.round(b));
    if (document.activeElement !== $("gv_bpm")) $("gv_bpm").value = (60 / G.spb(grid, i)).toFixed(2);
    $("gv_meter").value = String(bb.num);
    const A = G.anchors(grid);
    $("gv_info").textContent = t("gv.info", { n: A.length, bpm: (G.meanBpm(grid) || 0).toFixed(2), pos: `${bb.bar}.${bb.beat}`,
      src: t(grid.source === "edited" ? "gv.edited" : "gv.auto") }) + (busy ? " · " + t("gv.analyzing") : "");
  }
  function draw() {
    if (!isOpen || !cv) return;
    const W = wrap.clientWidth, H = wrap.clientHeight, dpr = window.devicePixelRatio || 1;
    if (!W || !H) return;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); cv.style.width = W + "px"; cv.style.height = H + "px"; }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
    const C = { bg: css("--bg"), bg2: css("--bg2"), line: css("--line"), mut: css("--mut"), dim: css("--dim"), acc: css("--acc"), text: css("--text"), ok: css("--ok"), err: css("--err") };
    g.fillStyle = C.bg; g.fillRect(0, 0, W, H);
    g.fillStyle = C.bg2; g.fillRect(0, 0, W, RT + HB);
    g.fillStyle = C.line; g.fillRect(0, RT + HB, W, 1);
    g.font = "10px " + css("--mono"); g.textBaseline = "top";
    if (!src) return;
    const top = RT + HB + 1, mid = top + (H - top) / 2, amp = (H - top) / 2 - 6;
    // song extent
    const dur = songDur();
    g.fillStyle = "rgba(255,255,255,.025)"; g.fillRect(Math.max(0, t2x(0)), top, Math.min(W, t2x(dur)) - Math.max(0, t2x(0)), H - top);
    // waveform
    if (wave && wave.n && wave.peaks) {
      const n = wave.n, k = n / (wave.duration || dur || 1);
      g.fillStyle = "rgba(91,156,245,.28)";
      for (let x = 0; x < W; x++) {
        const i0 = Math.floor(x2t(x) * k), i1 = Math.max(i0 + 1, Math.floor(x2t(x + 1) * k));
        if (i1 <= 0 || i0 >= n) continue;
        let lo = 0, hi = 0;
        for (let i = Math.max(0, i0); i < Math.min(i1, n); i++) { lo = Math.min(lo, wave.peaks[2 * i]); hi = Math.max(hi, wave.peaks[2 * i + 1]); }
        g.fillRect(x, mid - hi / 127 * amp, 1, Math.max(1, (hi - lo) / 127 * amp));
      }
    }
    // transients
    if (onset && onset.onset && onset.duration) {
      const n = onset.n, k = n / onset.duration;
      g.strokeStyle = "rgba(255,212,138,.85)"; g.lineWidth = 1; g.beginPath();
      for (let x = 0; x < W; x++) {
        const i0 = Math.floor(x2t(x) * k), i1 = Math.max(i0 + 1, Math.floor(x2t(x + 1) * k));
        let v = 0;
        for (let i = Math.max(0, i0); i < Math.min(i1, n); i++) v = Math.max(v, onset.onset[i]);
        const y = H - 4 - v / 255 * (H - top) * 0.45;
        x ? g.lineTo(x + 0.5, y) : g.moveTo(x + 0.5, y);
      }
      g.stroke();
    }
    if (!grid) { g.fillStyle = C.mut; g.textAlign = "center"; g.fillText(t("gv.none_hint"), W / 2, mid); g.textAlign = "left"; return; }
    // warned sections
    for (const [a, b] of grid.warn || []) {
      const x0 = t2x(G.timeOf(grid, a)), x1 = t2x(G.timeOf(grid, b));
      g.fillStyle = "rgba(229,83,75,.12)"; g.fillRect(x0, top, x1 - x0, H - top);
    }
    // section under the cursor
    const A = G.anchors(grid);
    if (A.length >= 2) {
      const i = G.sectionAt(grid, G.beatOf(grid, cursorT()));
      const x0 = t2x(A[i].t), x1 = t2x(A[i + 1].t);
      g.fillStyle = "rgba(245,158,61,.06)"; g.fillRect(x0, top, x1 - x0, H - top);
    }
    // grid lines + labels
    const ls = G.lines(grid, x2t(0), x2t(W), 5 / view.pps);
    const AL = [0.55, 0.36, 0.2, 0.1];
    const beatPx = G.spb(grid, G.sectionAt(grid, G.beatOf(grid, x2t(W / 2)))) * view.pps;
    for (const l of ls) {
      const x = Math.round(t2x(l.t)) + 0.5;
      g.fillStyle = `rgba(91,156,245,${AL[l.lvl]})`; g.fillRect(x - 0.5, top, 1, H - top);
      g.fillStyle = l.lvl <= 1 ? "rgba(91,156,245,.9)" : "rgba(91,156,245,.5)";
      g.fillRect(x - 0.5, RT - (l.lvl <= 1 ? 12 : 6), 1, l.lvl <= 1 ? 12 : 6);
      const bb = G.barBeat(grid, Math.round(l.beat));
      if (l.lvl <= 1 || (l.lvl === 2 && beatPx > 40)) { g.fillStyle = l.lvl <= 1 ? C.text : C.mut; g.fillText(l.lvl <= 1 ? String(bb.bar) : `${bb.bar}.${bb.beat}`, x + 3, 4); }
    }
    // tempo flags
    g.font = "9.5px " + css("--mono");
    for (const fl of G.flags(grid)) {
      const x = Math.round(t2x(fl.t));
      if (x < -60 || x > W) continue;
      const w = g.measureText(fl.text).width + 6;
      g.fillStyle = fl.kind === "bpm" ? "rgba(91,156,245,.9)" : C.ok; g.fillRect(x, RT - 12, w, 11);
      g.fillStyle = "#0b0d10"; g.fillText(fl.text, x + 3, RT - 11);
    }
    g.font = "10px " + css("--mono");
    // anchors
    for (const a of A) {
      const x = t2x(a.t);
      if (x < -10 || x > W + 10) continue;
      const on = a.beat === sel, y = RT + HB / 2;
      g.strokeStyle = on ? C.acc : a.lock ? C.ok : C.text; g.lineWidth = on ? 2 : 1;
      g.beginPath(); g.moveTo(x, y + 6); g.lineTo(x, H); g.globalAlpha = 0.5; g.stroke(); g.globalAlpha = 1;
      g.beginPath(); g.arc(x, y, on ? 6 : 5, 0, Math.PI * 2);
      g.fillStyle = a.lock ? (on ? C.acc : C.ok) : C.bg; g.fill(); g.stroke();
    }
    // cursor and playhead
    if (cursor != null) { const x = Math.round(t2x(cursor)) + 0.5; g.fillStyle = C.acc; g.globalAlpha = 0.6; g.fillRect(x - 0.5, top, 1, H - top); g.globalAlpha = 1; }
    const px = Math.round(t2x(toSec(api().time()))) + 0.5;
    if (px >= 0 && px <= W) { g.fillStyle = C.text; g.fillRect(px - 0.5, 0, 1.5, H); }
  }

  // ---------------------------------------------------------------- open / close
  /** open for an audio clip (default: the selected one, the one under the playhead, the first song; else the free grid) */
  function open(clipId) {
    if (!box || !api().proj()) return;
    const p = api().proj();
    if (typeof EdCurves !== "undefined" && EdCurves.isOpen()) EdCurves.close();
    isOpen = true;
    box.hidden = false;
    $("tab-editor").classList.add("curves");
    $("ed_grid_btn").classList.add("on");
    const audio = p.clips.filter(c => EdModel.trackOf(p, c.track).kind === "audio");
    const at = api().time();
    const c = (clipId && EdModel.clipOf(p, clipId)) || audio.find(x => api().selection().includes(x.id))
      || (api().gridClip() && EdModel.clipOf(p, api().gridClip())) || audio.find(x => x.start <= at && EdModel.end(x) > at) || audio[0];
    cursor = null;
    pickSource(c ? c.id : "free");
    if (src && src.kind === "song" && !grid) analyze(false);
    clearInterval(metroT); metroT = setInterval(metroTick, 50);
    cv.focus({ preventScroll: true });
  }
  function close() {
    if (!isOpen) return;
    isOpen = false; drag = null; stopMetro(); clearInterval(metroT); metroT = 0; flush();
    box.hidden = true;
    $("tab-editor").classList.remove("curves");
    $("ed_grid_btn").classList.remove("on");
    EdTimeline.size(); EdTimeline.draw();
  }
  const toggle = () => (isOpen ? close() : open());
  /** the playhead moved (playback, seek): keep it in view while playing */
  function tick() {
    if (!isOpen) return;
    if (EdPlayer.isPlaying() && src) {
      const s = toSec(api().time()), W = wrap.clientWidth;
      if (t2x(s) > W * 0.85 || t2x(s) < 0) view.t0 = s - W * 0.15 / view.pps;
    }
    draw();
  }

  return { init, open, close, toggle, draw: tick, isOpen: () => isOpen };
})();
