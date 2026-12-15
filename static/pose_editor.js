/* Pose editor: full-screen OpenPose editor with presets, hands, several figures, keyframes for video,
   import from pose pictures / photos (SDPose) / JSON, saved poses, tracing underlay, undo. */
const PoseEditor = (() => {
  const M = PoseModel;
  const { post, get, toast, esc, fmt } = App;
  let root = null, cv = null, g = null;
  let doc = null, o = null, sel = 0, selPt = null, sec = 0, playing = 0, undo = [], redo = [], dirty = false;
  let view = { s: 1, x: 0, y: 0, auto: true }, under = null, underAlpha = 0.45, drag = null, hover = null, space = false;
  let showHands = true, showFace = true, showHead = true, showLegs = true, anchored = false, detecting = null, saved = [], opener = null;
  const $ = s => root.querySelector(s);
  const UNDER_DEF = () => ({ mode: "fit", zoom: 1, x: 0, y: 0, move: false });
  let uview = UNDER_DEF();
  const SIZES = [[768, 448], [448, 768], [960, 576], [576, 960], [768, 768], [1024, 1024], [1280, 704], [704, 1280], [1920, 1088], [1088, 1920]];
  const grid = () => (o && o.video ? 64 : 32);          // same rounding the forms apply while a pose is on
  const snapSide = v => Math.max(256, Math.min(2048, Math.round((+v || 0) / grid()) * grid()));
  const PRESET_NAMES = ["stand", "tpose", "arms_up", "hips", "wave", "point", "walk", "run", "sit", "kneel", "jump", "back"];

  function build() {
    root = document.createElement("div");
    root.className = "modal pe-modal"; root.id = "m_pose"; root.hidden = true;
    root.innerHTML = `<div class="pe-box" role="dialog" aria-modal="true">
      <div class="pe-head">
        <b data-i18n="pose.editor"></b>
        <div class="pe-res">
          <select class="pe-sizes" data-i18n-title="pose.size_preset_tip"></select>
          <input type="number" class="pe-w" min="256" max="2048" data-i18n-title="pose.width_tip">
          <button class="btn sm ghost" data-a="swap" data-i18n-title="pose.swap_tip">⇄</button>
          <input type="number" class="pe-h" min="256" max="2048" data-i18n-title="pose.height_tip">
        </div>
        <span class="pe-sp"></span>
        <button class="btn sm ghost" data-a="undo" data-i18n-title="pose.undo">↶</button>
        <button class="btn sm ghost" data-a="redo" data-i18n-title="pose.redo">↷</button>
        <button class="btn sm ghost" data-a="fit" data-i18n="pose.fit_view"></button>
        <button class="btn sm ghost" data-a="fitfig" data-i18n="pose.fit_figure"></button>
        <button class="btn sm ghost keys-btn" data-a="keys" data-i18n-title="meta.keys_tip">⌨ <span data-i18n="keys.btn"></span></button>
        <button class="btn sm" data-a="cancel" data-i18n="pose.cancel"></button>
        <button class="btn sm pri" data-a="apply" data-i18n="pose.apply"></button>
      </div>
      <div class="pe-main">
        <div class="pe-side pe-left">
          <div class="lbl" data-i18n="pose.presets"></div>
          <div class="pe-presets"></div>
          <div class="hint" data-i18n="pose.preset_hint"></div>
          <div class="lbl" data-i18n="pose.figures"></div>
          <div class="pe-people chips"></div>
          <div class="pe-row">
            <button class="btn sm" data-a="add" data-i18n="pose.add"></button>
            <button class="btn sm ghost" data-a="dup" data-i18n="pose.duplicate"></button>
            <button class="btn sm ghost" data-a="mirror" data-i18n="pose.mirror"></button>
            <button class="btn sm ghost" data-a="delp" data-i18n="pose.remove"></button>
          </div>
          <div class="r2">
            <div><label class="f" data-i18n="pose.rhand"></label><select data-hand="rhand"></select></div>
            <div><label class="f" data-i18n="pose.lhand"></label><select data-hand="lhand"></select></div>
          </div>
          <div class="pe-row">
            <button class="btn sm ghost" data-a="restore" data-i18n="pose.restore"></button>
            <button class="btn sm ghost" data-a="noface" data-i18n="pose.noface"></button>
          </div>
          <label class="tg"><input type="checkbox" data-show="head" checked><span class="sw"></span><span class="t" data-i18n="pose.show_head"></span></label>
          <div class="hint pe-headnote" data-i18n="pose.head_free" hidden></div>
          <label class="tg pe-legs" hidden><input type="checkbox" data-show="legs" checked><span class="sw"></span><span class="t" data-i18n="pose.show_legs"></span></label>
          <label class="tg"><input type="checkbox" data-show="hands" checked><span class="sw"></span><span class="t" data-i18n="pose.show_hands"></span></label>
          <label class="tg"><input type="checkbox" data-show="face" checked><span class="sw"></span><span class="t" data-i18n="pose.show_face"></span></label>
        </div>
        <div class="pe-stage">
          <canvas tabindex="0"></canvas>
          <div class="pe-tip"></div>
          <div class="pe-busy" hidden><span></span> <button class="btn sm" data-a="stopdet" data-i18n="job.cancel"></button></div>
        </div>
        <div class="pe-side pe-right">
          <div class="lbl" data-i18n="pose.import"></div>
          <div class="pe-col">
            <button class="btn sm" data-a="imp_photo" data-i18n="pose.from_photo"></button>
            <button class="btn sm" data-a="imp_photo_lib" data-i18n="pose.from_photo_lib"></button>
            <button class="btn sm" data-a="imp_png" data-i18n="pose.from_picture"></button>
            <button class="btn sm ghost" data-a="imp_json" data-i18n="pose.from_json"></button>
          </div>
          <div class="hint warn pe-detnote" hidden></div>
          <div class="lbl" data-i18n="pose.underlay"></div>
          <div class="pe-row">
            <button class="btn sm ghost" data-a="under" data-i18n="pose.underlay_load"></button>
            <button class="btn sm ghost" data-a="under_off" data-i18n="pose.underlay_off" hidden></button>
          </div>
          <input type="range" class="pe-alpha" min="0.05" max="1" step="0.05" value="0.45" data-i18n-title="pose.alpha_tip" hidden>
          <div class="pe-uctl" hidden>
            <div class="seg two pe-umode"><button type="button" data-u="fit" data-i18n="pose.u_fit"></button><button type="button" data-u="fill" data-i18n="pose.u_fill"></button></div>
            <div class="pe-row"><button class="btn sm ghost" data-a="umove" data-i18n="pose.u_move"></button><button class="btn sm ghost" data-a="ureset" data-i18n="pose.u_reset"></button></div>
          </div>
          <div class="lbl" data-i18n="pose.saved"></div>
          <div class="pe-row"><input type="text" class="pe-name" data-i18n-title="pose.name_tip" data-i18n-ph="pose.name_ph" maxlength="60"><button class="btn sm" data-a="save" data-i18n="pose.save"></button></div>
          <div class="pe-lib"></div>
          <div class="lbl" data-i18n="pose.export"></div>
          <div class="pe-row"><button class="btn sm ghost" data-a="exp_png" data-i18n-title="pose.exp_png_tip">PNG</button><button class="btn sm ghost" data-a="exp_json" data-i18n-title="pose.exp_json_tip">JSON</button></div>
        </div>
      </div>
      <div class="pe-time">
        <button class="btn sm" data-a="play" data-i18n-title="pose.play_tip">▶</button>
        <span class="kv pe-clock"></span>
        <div class="pe-track" tabindex="0"><div class="pe-head-line"></div></div>
        <button class="btn sm" data-a="addkey" data-i18n="pose.add_key"></button>
        <button class="btn sm ghost" data-a="delkey" data-i18n="pose.del_key"></button>
      </div>
      <input type="file" class="pe-file" hidden>
    </div>`;
    document.body.appendChild(root);
    cv = $("canvas"); g = cv.getContext("2d");
    root.addEventListener("click", onClick);
    root.querySelectorAll("[data-hand]").forEach(s => s.onchange = () => { const v = s.value; if (v === "keep") return; edit(p => M.makeHand(p, s.dataset.hand, v)); });
    root.querySelectorAll("[data-show]").forEach(c => c.onchange = () => { const k = c.dataset.show; if (k === "hands") showHands = c.checked; else if (k === "face") showFace = c.checked; else if (k === "legs") showLegs = c.checked; else showHead = c.checked; syncShow(); render(); });
    $(".pe-alpha").oninput = e => { underAlpha = +e.target.value; render(); };
    $(".pe-sizes").onchange = e => { const [w, h] = e.target.value.split("x").map(Number); if (w) setSize(w, h); };
    $(".pe-w").onchange = e => setSize(e.target.value, doc.h);
    $(".pe-h").onchange = e => setSize(doc.w, e.target.value);
    cv.addEventListener("pointerdown", down);
    cv.addEventListener("pointermove", move);
    cv.addEventListener("pointerup", up);
    cv.addEventListener("pointercancel", up);
    cv.addEventListener("wheel", wheel, { passive: false });
    cv.addEventListener("contextmenu", e => e.preventDefault());
    cv.addEventListener("dblclick", dbl);
    const track = $(".pe-track");
    track.addEventListener("pointerdown", trackDown);
    const stage = $(".pe-stage");
    stage.ondragover = e => { e.preventDefault(); stage.classList.add("dragover"); };
    stage.ondragleave = () => stage.classList.remove("dragover");
    stage.ondrop = e => { e.preventDefault(); stage.classList.remove("dragover"); const f = e.dataTransfer.files[0]; if (f) dropFile(f); };
    new ResizeObserver(() => { if (!root.hidden) { if (view.auto) fitView(); render(); } }).observe(stage);
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("keyup", e => { if (e.code === "Space") space = false; }, true);
    window.addEventListener("vs:lang", () => { if (!root.hidden) ui(); });
    I18N.apply(root);
  }

  /* ------------------------------------------------ open / close */
  /** opts: {doc, W, H, video, seconds, onApply(doc)} */
  function open(opts) {
    if (!root) build();
    o = opts; opener = document.activeElement;
    let d = opts.doc && M.docHasContent(opts.doc) ? M.normDoc(opts.doc) : { w: opts.W, h: opts.H, keys: [{ sec: 0, people: [M.preset("stand", opts.W, opts.H)] }] };
    if (d.w !== opts.W || d.h !== opts.H) d = M.fitInto(d, opts.W, opts.H);
    uview.move = false;
    if (!opts.video) d.keys = [{ sec: 0, people: d.keys[0].people }];
    doc = d; sel = 0; selPt = null; sec = doc.keys[0].sec; undo = []; redo = []; dirty = false; view.auto = true; drag = null;
    const show = opts.show || {};
    showHands = show.hands !== false; showFace = show.face !== false; showHead = show.head !== false;
    showLegs = show.legs !== false; anchored = !!show.anchors; syncShow();
    root.hidden = false;
    root.classList.toggle("pe-still", !opts.video);
    $('[data-a="apply"]').hidden = !opts.onApply;
    I18N.apply(root);
    fitView(); ui(); loadSaved(); cv.focus();
    App.refreshKeys();
  }
  async function close(apply) {
    if (!apply && dirty && o && o.onApply && !(await App.confirm(t("pose.discard"), t("pose.discard_ok")))) return;
    stopPlay(); cancelDetect(); root.hidden = true;
    App.refreshKeys();
    if (apply && o && o.onApply) o.onApply(M.clone(doc), { hands: showHands, face: showFace, head: showHead, legs: showLegs });
    if (opener && opener.focus) opener.focus();
  }

  const legsOn = () => showLegs || !anchored;
  function syncShow() {
    const box = k => $(`[data-show="${k}"]`);
    box("hands").checked = showHands; box("head").checked = showHead; box("face").checked = showFace && showHead; box("face").disabled = !showHead;
    $(".pe-headnote").hidden = showHead;
    box("legs").checked = showLegs; $(".pe-legs").hidden = !anchored;
  }

  /* ------------------------------------------------ editing core */
  const duration = () => Math.max(o && o.seconds ? o.seconds : 0, doc.keys[doc.keys.length - 1].sec, 0.1);
  const people = () => { const i = M.keyAt(doc, sec); return i >= 0 ? doc.keys[i].people : M.peopleAt(doc, sec); };
  const snapshot = () => JSON.stringify(doc);
  function remember(before) { if (before === snapshot()) return; undo.push(before); if (undo.length > 80) undo.shift(); redo = []; dirty = true; }
  /** the keyframe that edits go to: between two keys a new one is created, so dragging "just works" */
  function editKey() {
    if (!o.video) return doc.keys[0];
    if (doc.keys.length === 1) return doc.keys[0];          // a single pose holds for the whole clip
    return doc.keys[M.ensureKey(doc, sec)];
  }
  function edit(fn) {
    const before = snapshot(), k = editKey();
    if (!k.people.length) return;
    sel = Math.min(sel, k.people.length - 1);
    fn(k.people[sel], k);
    remember(before); ui();
  }
  function step(from, to) {
    if (!from.length) return;
    const w = doc.w, h = doc.h;
    to.push(snapshot()); doc = JSON.parse(from.pop()); dirty = true; sel = Math.max(0, Math.min(sel, people().length - 1));
    if (doc.w !== w || doc.h !== h) fitView();
    ui();
  }
  /** another canvas size: the pose is scaled uniformly and centred, "apply" hands the size back to the form */
  function setSize(w, h) {
    w = snapSide(w); h = snapSide(h);
    if (w !== doc.w || h !== doc.h) { stopPlay(); const before = snapshot(); doc = M.fitInto(doc, w, h); remember(before); fitView(); }
    ui();
  }
  function fitFigure() {
    const before = snapshot();
    M.fitFigures(doc); remember(before); fitView(); ui();
    toast(t(before === snapshot() ? "pose.fit_figure_same" : "pose.fit_figure_done"));
  }
  /** "fit view": the canvas and every point, also those dragged outside */
  function showAll() {
    fitView(); render();
    const n = M.outside(doc);
    toast(n ? t("pose.view_outside", { n }) : t("pose.view_done"));
  }
  /** figures are added to / removed from every keyframe, so their numbering stays the same over time */
  function addPerson(p) {
    const before = snapshot();
    if (doc.keys.some(k => k.people.length >= 8)) return;
    for (const k of doc.keys) k.people.push(M.clone(p));
    sel = doc.keys[0].people.length - 1; remember(before); ui();
  }
  function removePerson() {
    const before = snapshot();
    for (const k of doc.keys) k.people.splice(sel, 1);
    sel = Math.max(0, sel - 1); selPt = null; remember(before); ui();
  }
  const torso = p => (p.body[1] && p.body[8] && p.body[11]) ? Math.hypot(p.body[1][0] - (p.body[8][0] + p.body[11][0]) / 2, p.body[1][1] - (p.body[8][1] + p.body[11][1]) / 2) : 0;
  /** swap the pose but keep the figure's size (torso length), its horizontal place and the floor it stands on */
  function applyPreset(name) {
    if (!people().length) { addPerson(M.preset(name, doc.w, doc.h)); return; }
    edit((p, k) => {
      const nu = M.preset(name, doc.w, doc.h), ref = M.preset("stand", doc.w, doc.h), old = M.bbox(p);
      if (old && old.h > 4) {
        const f = (torso(p) || old.h * 0.34) / torso(ref), neck = ref.body[1], rb = M.bbox(ref);
        M.scaleAbout(nu, f, neck[0], neck[1]);
        const floor = neck[1] + (rb.y + rb.h - neck[1]) * f;
        M.translate(nu, (p.body[1] ? p.body[1][0] : old.x + old.w / 2) - neck[0], old.y + old.h - floor);
      }
      k.people[sel] = nu;
    });
  }

  /* ------------------------------------------------ canvas */
  function fitView() {
    const r = $(".pe-stage").getBoundingClientRect();
    const b = M.docBounds(doc) || { x: 0, y: 0, w: 0, h: 0 };
    const x0 = Math.min(0, b.x), y0 = Math.min(0, b.y), w = Math.max(doc.w, b.x + b.w) - x0, h = Math.max(doc.h, b.y + b.h) - y0;
    const s = Math.max(0.02, Math.min((r.width - 40) / w, (r.height - 40) / h) || 1);
    view = { s, x: (r.width - w * s) / 2 - x0 * s, y: (r.height - h * s) / 2 - y0 * s, auto: true };
  }
  const toDoc = e => { const r = cv.getBoundingClientRect(); return [(e.clientX - r.left - view.x) / view.s, (e.clientY - r.top - view.y) / view.s]; };
  const toScr = q => [view.x + q[0] * view.s, view.y + q[1] * view.s];
  function handleBox(p) {
    const b = M.bbox(p); if (!b) return null;
    const [x, y] = toScr([b.x, b.y]), w = b.w * view.s, h = b.h * view.s, pad = 14;
    return { b, x: x - pad, y: y - pad, w: w + 2 * pad, h: h + 2 * pad };
  }
  function hit(e) {
    const r = cv.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top, list = people();
    const d = q => { const s = toScr(q); return Math.hypot(s[0] - mx, s[1] - my); };
    const box = list[sel] && handleBox(list[sel]);
    if (box) {
      if (Math.hypot(mx - (box.x + box.w), my - (box.y + box.h)) < 11) return { type: "scale", person: sel };
      if (Math.hypot(mx - (box.x + box.w / 2), my - (box.y - 20)) < 11) return { type: "rotate", person: sel };
    }
    let best = null, bd = 11;
    const order = list.map((_, i) => i).sort((a, b) => (a === sel ? -1 : b === sel ? 1 : 0));
    for (const i of order) {
      const p = list[i];
      p.body.forEach((q, j) => { if (q && d(q) < bd) { bd = d(q); best = { type: "joint", person: i, j }; } });
      if (showHands) for (const [k] of M.HANDS) if (p[k]) p[k].forEach((q, j) => {
        if (!q) return;
        const dist = d(q), lim = j === 0 ? 0 : 7;          // the hand root sits on the wrist: the wrist wins there
        if (dist < lim && dist < bd - 0.5) { bd = dist; best = { type: "hand", person: i, key: k, j }; }
      });
      if (best && i === sel) break;
    }
    if (best) return best;
    for (const i of order) for (const [a, b] of M.LIMBS) {          // grab a bone: move the whole figure
      const p = list[i]; if (!p.body[a] || !p.body[b]) continue;
      const A = toScr(p.body[a]), B = toScr(p.body[b]), vx = B[0] - A[0], vy = B[1] - A[1];
      const u = Math.max(0, Math.min(1, ((mx - A[0]) * vx + (my - A[1]) * vy) / (vx * vx + vy * vy || 1)));
      if (Math.hypot(A[0] + vx * u - mx, A[1] + vy * u - my) < 9) return { type: "person", person: i };
    }
    if (box && mx >= box.x && mx <= box.x + box.w && my >= box.y && my <= box.y + box.h) return { type: "person", person: sel };
    return null;
  }
  function down(e) {
    cv.focus(); cv.setPointerCapture(e.pointerId); stopPlay();
    if (uview.move && under && e.button === 0 && !space) { drag = { type: "under", x: e.clientX, y: e.clientY, ux: uview.x, uy: uview.y }; return; }
    if (e.button === 1 || space) { drag = { type: "pan", x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }; e.preventDefault(); return; }
    const h = hit(e), at = toDoc(e);
    if (e.button === 2) {                                         // right click: hide a joint
      if (h && h.type === "joint") { sel = h.person; edit(p => { p.body[h.j] = null; if (h.j === 4) p.rhand = null; if (h.j === 7) p.lhand = null; if (h.j === 0) p.face = []; }); selPt = null; }
      else if (h && h.type === "hand") { sel = h.person; edit(p => { p[h.key][h.j] = null; }); }
      return;
    }
    if (!h) { selPt = null; drag = { type: "pan", x: e.clientX, y: e.clientY, vx: view.x, vy: view.y }; render(); return; }
    sel = h.person; selPt = h.type === "joint" || h.type === "hand" ? h : null;
    const p = people()[sel], b = M.bbox(p);
    drag = { ...h, before: snapshot(), from: at, orig: M.clone(p), c: [b.x + b.w / 2, b.y + b.h / 2], moved: false };
    if (h.type === "joint") drag.off = [p.body[h.j][0] - at[0], p.body[h.j][1] - at[1]];
    if (h.type === "hand") drag.off = [p[h.key][h.j][0] - at[0], p[h.key][h.j][1] - at[1]];
    ui();
  }
  function move(e) {
    if (!drag && uview.move && under) { hover = null; cv.style.cursor = space ? "grab" : "move"; $(".pe-tip").hidden = true; render(); return; }
    if (!drag) { hover = hit(e); cv.style.cursor = space ? "grab" : !hover ? "default" : hover.type === "scale" ? "nwse-resize" : hover.type === "rotate" ? "crosshair" : hover.type === "person" ? "move" : "pointer"; tip(e); render(); return; }
    if (drag.type === "pan") { view.x = drag.vx + e.clientX - drag.x; view.y = drag.vy + e.clientY - drag.y; view.auto = false; render(); return; }
    if (drag.type === "under") { uview.x = drag.ux + (e.clientX - drag.x) / view.s; uview.y = drag.uy + (e.clientY - drag.y) / view.s; render(); return; }
    const at = toDoc(e);
    if (!drag.moved && Math.hypot(at[0] - drag.from[0], at[1] - drag.from[1]) * view.s < 3) return;
    drag.moved = true;
    const k = editKey(), p = M.clone(drag.orig);
    if (drag.type === "joint") M.moveJoint(p, drag.j, at[0] + drag.off[0], at[1] + drag.off[1], e.altKey ? "single" : e.shiftKey ? "rotate" : "chain");
    else if (drag.type === "hand") M.moveHandPoint(p, drag.key, drag.j, at[0] + drag.off[0], at[1] + drag.off[1], e.altKey ? "single" : "chain");
    else if (drag.type === "person") {
      let dx = at[0] - drag.from[0], dy = at[1] - drag.from[1];
      if (e.shiftKey) { if (Math.abs(dx) > Math.abs(dy)) dy = 0; else dx = 0; }
      M.translate(p, dx, dy);
    } else if (drag.type === "scale") {
      const d0 = Math.hypot(drag.from[0] - drag.c[0], drag.from[1] - drag.c[1]) || 1;
      M.scaleAbout(p, Math.max(0.05, Math.hypot(at[0] - drag.c[0], at[1] - drag.c[1]) / d0), drag.c[0], drag.c[1]);
    } else if (drag.type === "rotate") {
      let a = Math.atan2(at[1] - drag.c[1], at[0] - drag.c[0]) - Math.atan2(drag.from[1] - drag.c[1], drag.from[0] - drag.c[0]);
      if (e.shiftKey) a = Math.round(a / (Math.PI / 12)) * (Math.PI / 12);
      M.rotateAbout(p, a, drag.c[0], drag.c[1]);
    }
    k.people[drag.person] = p; render();
  }
  function up() { if (drag && drag.moved) { remember(drag.before); ui(); } drag = null; }
  function dbl(e) {                       // double click on empty space: new figure there
    if (uview.move || hit(e)) return;
    const at = toDoc(e);
    if (at[0] < 0 || at[1] < 0 || at[0] > doc.w || at[1] > doc.h) return;
    const p = M.preset("stand", doc.w, doc.h * 0.8), b = M.bbox(p);
    M.translate(p, at[0] - (b.x + b.w / 2), at[1] - (b.y + b.h / 2)); addPerson(p);
  }
  function wheel(e) {
    e.preventDefault();
    if (uview.move && under) { uview.zoom = Math.max(0.05, Math.min(20, uview.zoom * (e.deltaY < 0 ? 1.05 : 1 / 1.05))); render(); return; }
    if (e.ctrlKey || e.metaKey) {                   // Ctrl+wheel: resize the selected figure
      const p = people()[sel]; if (!p) return; const b = M.bbox(p); if (!b) return;
      edit(q => M.scaleAbout(q, e.deltaY < 0 ? 1.04 : 1 / 1.04, b.x + b.w / 2, b.y + b.h / 2)); return;
    }
    const r = cv.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
    const s = Math.max(0.05, Math.min(30, view.s * (e.deltaY < 0 ? 1.15 : 1 / 1.15)));
    view = { s, x: mx - (mx - view.x) * s / view.s, y: my - (my - view.y) * s / view.s, auto: false }; render();
  }
  function tip(e) {
    const el = $(".pe-tip");
    if (!hover || (hover.type !== "joint" && hover.type !== "hand")) { el.hidden = true; return; }
    const r = $(".pe-stage").getBoundingClientRect();
    el.textContent = hover.type === "joint" ? t("pose.j_" + M.JOINTS[hover.j]) : t(hover.key === "rhand" ? "pose.rhand" : "pose.lhand") + " · " + hover.j;
    el.style.left = (e.clientX - r.left + 14) + "px"; el.style.top = (e.clientY - r.top + 12) + "px"; el.hidden = false;
  }
  function render() {
    if (!root || root.hidden) return;
    const r = $(".pe-stage").getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(r.width * dpr) || cv.height !== Math.round(r.height * dpr)) { cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr); }
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, r.width, r.height);
    const w = doc.w * view.s, h = doc.h * view.s;
    g.fillStyle = "#000"; g.fillRect(view.x, view.y, w, h);
    if (under) {
      const pick = uview.mode === "fill" ? Math.max : Math.min, s = pick(doc.w / under.width, doc.h / under.height) * uview.zoom * view.s;
      g.save(); g.beginPath(); g.rect(view.x, view.y, w, h); g.clip();
      g.globalAlpha = underAlpha; g.drawImage(under, view.x + (w - under.width * s) / 2 + uview.x * view.s, view.y + (h - under.height * s) / 2 + uview.y * view.s, under.width * s, under.height * s);
      g.restore();
    }
    const css = n => getComputedStyle(root).getPropertyValue(n).trim();
    g.strokeStyle = css("--line2") || "#444"; g.lineWidth = 1; g.strokeRect(view.x - .5, view.y - .5, w + 1, h + 1);
    g.setLineDash([3, 6]); g.strokeStyle = "rgba(255,255,255,.09)"; g.beginPath();
    for (const f of [1 / 3, 2 / 3]) { g.moveTo(view.x + w * f, view.y); g.lineTo(view.x + w * f, view.y + h); g.moveTo(view.x, view.y + h * f); g.lineTo(view.x + w, view.y + h * f); }
    g.stroke(); g.setLineDash([]);
    if (o.video && doc.keys.length > 1 && !playing) {            // onion skin: neighbouring keyframes, faint
      const i = doc.keys.findIndex(k => k.sec > sec + 0.021), prev = [...doc.keys].reverse().find(k => k.sec < sec - 0.021), next = i >= 0 ? doc.keys[i] : null;
      g.globalAlpha = 0.18; for (const k of [prev, next]) if (k) M.draw(g, k.people, doc.w, doc.h, view.x, view.y, view.s, { hands: showHands, face: false, head: showHead, legs: legsOn() }); g.globalAlpha = 1;
    }
    const list = people();
    if (!showHead || !legsOn()) { g.globalAlpha = 0.25; M.draw(g, list, doc.w, doc.h, view.x, view.y, view.s, { hands: showHands, face: showFace }); g.globalAlpha = 1; }   // left-out parts: faint, not sent
    M.draw(g, list, doc.w, doc.h, view.x, view.y, view.s, { hands: showHands, face: showFace, head: showHead, legs: legsOn() });
    if (playing) return;
    const acc = css("--acc") || "#f59e3d", box = list[sel] && handleBox(list[sel]);
    if (box) {
      g.strokeStyle = acc; g.globalAlpha = .55; g.setLineDash([4, 4]); g.strokeRect(box.x, box.y, box.w, box.h); g.setLineDash([]);
      g.beginPath(); g.moveTo(box.x + box.w / 2, box.y); g.lineTo(box.x + box.w / 2, box.y - 20); g.stroke(); g.globalAlpha = 1;
      for (const [x, y] of [[box.x + box.w, box.y + box.h], [box.x + box.w / 2, box.y - 20]]) { g.beginPath(); g.arc(x, y, 5.5, 0, 7); g.fillStyle = acc; g.fill(); }
    }
    for (const mark of [hover, selPt]) {
      if (!mark || !list[mark.person]) continue;
      const q = mark.type === "joint" ? list[mark.person].body[mark.j] : mark.type === "hand" ? (list[mark.person][mark.key] || [])[mark.j] : null;
      if (!q) continue;
      const s = toScr(q); g.strokeStyle = "#fff"; g.lineWidth = 1.5; g.beginPath(); g.arc(s[0], s[1], 8, 0, 7); g.stroke();
    }
  }

  /* ------------------------------------------------ side panels + timeline */
  function ui() {
    const list = people();
    sel = Math.max(0, Math.min(sel, list.length - 1));
    sizeUi(); underUi();
    $(".pe-people").innerHTML = list.map((_, i) => `<span class="chip${i === sel ? " on" : ""}" data-p="${i}" title="${esc(t("pose.figure_tip"))}">${esc(t("pose.figure", { n: i + 1 }))}</span>`).join("") || `<span class="hint">${esc(t("pose.no_figure"))}</span>`;
    const p = list[sel];
    root.querySelectorAll("[data-hand]").forEach(s => {
      const has = !!(p && p[s.dataset.hand]);
      s.innerHTML = (has ? `<option value="keep">${esc(t("pose.hand_on"))}</option>` : "") + ["none", "open", "fist", "point"].map(v => `<option value="${v}">${esc(t("pose.hand_" + v))}</option>`).join("");
      s.value = has ? "keep" : "none"; s.disabled = !p || !p.body[s.dataset.hand === "rhand" ? 4 : 7];
    });
    for (const a of ["dup", "mirror", "delp", "restore"]) $(`[data-a="${a}"]`).disabled = !p;
    $('[data-a="noface"]').disabled = !p || !p.face.length;
    $('[data-a="undo"]').disabled = !undo.length; $('[data-a="redo"]').disabled = !redo.length;
    const canDet = detAvailable(), detMsg = canDet ? "" : detMissingMsg();
    for (const a of ["imp_photo", "imp_photo_lib"]) { const el = $(`[data-a="${a}"]`); el.disabled = !canDet; el.title = detMsg; }
    $(".pe-detnote").hidden = canDet;
    if (!canDet) $(".pe-detnote").textContent = detMsg;
    $(".pe-presets").querySelectorAll("button").length || fillPresets();
    $(".pe-presets").querySelectorAll("button").forEach(b => b.title = t("pose.p_" + b.dataset.preset));
    timeline(); render();
  }
  function sizeUi() {
    const cur = `${doc.w}x${doc.h}`, list = SIZES.some(([w, h]) => `${w}x${h}` === cur) ? SIZES : [[doc.w, doc.h], ...SIZES];
    const sl = $(".pe-sizes");
    sl.innerHTML = list.map(([w, h]) => `<option value="${w}x${h}">${w}×${h} · ${esc(t("orient." + App.orient(w, h)))}</option>`).join("");
    sl.value = cur;
    for (const [c, v] of [[".pe-w", doc.w], [".pe-h", doc.h]]) { const el = $(c); el.step = grid(); el.value = v; }
  }
  function underUi() {
    $(".pe-uctl").hidden = !under;
    if (!under) uview.move = false;
    root.querySelectorAll("[data-u]").forEach(b => b.classList.toggle("on", b.dataset.u === uview.mode));
    $('[data-a="umove"]').classList.toggle("on", uview.move);
    $(".pe-stage").classList.toggle("umove", uview.move);
  }
  function fillPresets() {
    const box = $(".pe-presets");
    box.innerHTML = PRESET_NAMES.map(n => `<button type="button" class="pe-preset" data-preset="${n}"><canvas width="96" height="112"></canvas><span></span></button>`).join("");
    box.querySelectorAll("button").forEach(b => { const c = b.querySelector("canvas").getContext("2d"); c.fillStyle = "#000"; c.fillRect(0, 0, 96, 112); M.draw(c, [M.preset(b.dataset.preset, 384, 448)], 384, 448, 0, 0, 0.25); });
    box.querySelectorAll("button").forEach(b => b.querySelector("span").dataset.i18n = "pose.p_" + b.dataset.preset);
    I18N.apply(box);
  }
  function timeline() {
    if (!o.video) return;
    const d = duration(), track = $(".pe-track");
    track.querySelectorAll(".pe-key").forEach(k => k.remove());
    doc.keys.forEach((k, i) => {
      const el = document.createElement("div");
      el.className = "pe-key" + (Math.abs(k.sec - sec) <= 0.021 ? " on" : "") + (k.sec > (o.seconds || d) + 0.001 ? " late" : "");
      el.style.left = (100 * k.sec / d) + "%"; el.dataset.i = i; el.title = fmt(k.sec, 2) + " s";
      track.appendChild(el);
    });
    clock();
    $('[data-a="delkey"]').disabled = doc.keys.length < 2 || M.keyAt(doc, sec) < 0;
    $('[data-a="addkey"]').disabled = M.keyAt(doc, sec) >= 0 || doc.keys.length >= 40;
  }
  function clock() {
    const d = duration();
    $(".pe-clock").textContent = `${fmt(sec, 2)} / ${fmt(o.seconds || d, 2)} s · ${t("pose.n_keys", { n: doc.keys.length })}`;
    $(".pe-head-line").style.left = (100 * Math.min(1, sec / d)) + "%";
  }
  function trackDown(e) {
    stopPlay();
    const track = $(".pe-track"), r = track.getBoundingClientRect(), d = duration(), keyEl = e.target.closest(".pe-key");
    const snap = v => { const f = o.fps || 24; return Math.max(0, Math.min(d, Math.round(v * f) / f)); };
    const at = ev => snap((ev.clientX - r.left) / r.width * d);
    let key = keyEl ? doc.keys[+keyEl.dataset.i] : null;
    const before = snapshot(), x0 = e.clientX;
    sec = key ? key.sec : at(e); ui();
    const mv = ev => {
      if (key) {
        if (Math.abs(ev.clientX - x0) < 3) return;
        const s = at(ev);
        if (doc.keys.some(k => k !== key && Math.abs(k.sec - s) <= 0.021)) return;
        key.sec = Math.round(s * 1000) / 1000; doc.keys.sort((a, b) => a.sec - b.sec); sec = key.sec;
      } else sec = at(ev);
      ui();
    };
    const end = () => { window.removeEventListener("pointermove", mv); window.removeEventListener("pointerup", end); remember(before); ui(); };
    window.addEventListener("pointermove", mv); window.addEventListener("pointerup", end);
  }
  function togglePlay() {
    if (playing) { stopPlay(); return; }
    const d = o.seconds || duration();
    let t0 = performance.now() - (sec >= d - 0.01 ? 0 : sec * 1000);
    const tick = now => {
      let s = (now - t0) / 1000;
      if (s > d) { t0 = now; s = 0; }
      sec = s; clock(); render(); playing = requestAnimationFrame(tick);
    };
    playing = requestAnimationFrame(tick); $('[data-a="play"]').textContent = "⏸";
  }
  function stopPlay() {
    if (!playing) return;
    cancelAnimationFrame(playing); playing = 0; $('[data-a="play"]').textContent = "▶";
    const f = o.fps || 24; sec = Math.round(sec * f) / f; ui();
  }

  /* ------------------------------------------------ import / export / saved poses */
  function pickFile(accept, cb) {
    const f = $(".pe-file"); f.accept = accept; f.value = ""; f.onchange = () => { if (f.files[0]) cb(f.files[0]); }; f.click();
  }
  const readUrl = file => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(file); });
  const loadImg = url => new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = url; });
  async function upload(file) {
    let url = await readUrl(file);
    if (!/^data:image\/(png|jpe?g|webp);/.test(url)) {
      const i = await loadImg(url), c = document.createElement("canvas"); c.width = i.width; c.height = i.height; c.getContext("2d").drawImage(i, 0, 0); url = c.toDataURL("image/png");
    }
    return { ...(await post("/api/upload", { name: file.name, data: url })), url };
  }
  function setUnder(img) {
    under = img; uview = UNDER_DEF(); $('[data-a="under_off"]').hidden = !img; $(".pe-alpha").hidden = !img; underUi(); render();
  }
  /** bring figures from another canvas into the current keyframe (replaces the figures) */
  function takePeople(src, list) {
    const fitted = M.fitInto({ w: src.w, h: src.h, keys: [{ sec: 0, people: list }] }, doc.w, doc.h).keys[0].people;
    const before = snapshot();
    if (!o.video || doc.keys.length === 1) doc.keys[0].people = fitted;
    else doc.keys[M.ensureKey(doc, sec)].people = fitted;
    sel = 0; selPt = null; remember(before); ui();
  }
  async function importPicture(file) {
    try {
      const u = await upload(file), r = await post("/api/pose/parse", { file: u.file });
      takePeople(r, r.people); setUnder(await loadImg(u.url));
      toast([t("pose.imported"), ...r.warnings.map(k => t(k))].join(" "));
    } catch (e) { toast(e.message, true, e.hint); }
  }
  function busy(text) { const b = $(".pe-busy"); b.hidden = !text; if (text) b.querySelector("span").textContent = text; }
  function cancelDetect() {
    if (!detecting) return;
    post("/api/create/cancel", { id: detecting }).catch(() => { }); detecting = null; busy("");
  }
  async function detect(name, w, h, url) {
    cancelDetect();
    try {
      setUnder(await loadImg(url));
      busy(t("pose.detecting"));
      const { id } = await post("/api/pose/detect", { file: name });
      detecting = id;
      while (detecting === id) {
        await new Promise(r => setTimeout(r, 900));
        const j = (await get("/api/create/state")).jobs.find(x => x.id === id);
        if (detecting !== id) return;
        if (!j) throw new Error(t("job.cancelled"));
        if (j.status === "queued") busy(t("pose.detect_wait"));
        else if (j.status === "running") busy(t("pose.detecting") + " " + t(j.label || "job.starting"));
        else {
          detecting = null; busy("");
          if (j.status !== "ok") throw new Error(I18N.msg({ key: j.error_key, params: j.error_params, error: j.error }));
          takePeople(j.pose, j.pose.people); toast(t("pose.detected", { n: j.pose.people.length }));
        }
      }
    } catch (e) { detecting = null; busy(""); toast(e.message, true, e.hint); }
  }
  async function importPhoto(file) {
    try { const u = await upload(file); await detect(u.file, u.w, u.h, u.url); } catch (e) { toast(e.message, true, e.hint); }
  }
  async function importJson(file) {
    try {
      const d = M.fromJson(JSON.parse(await file.text()));
      if (!d || !M.docHasContent(d)) throw new Error(t("pose.bad_json"));
      if (o.video && d.keys.length > 1) { const before = snapshot(); doc = M.fitInto(d, doc.w, doc.h); sec = doc.keys[0].sec; sel = 0; remember(before); ui(); }
      else takePeople(d, d.keys[0].people);
    } catch (e) { toast(e instanceof SyntaxError ? t("pose.bad_json") : e.message, true); }
  }
  const detAvailable = () => { const av = o && o.available ? o.available() : null; return !av || !!av.detector; };
  const detMissingMsg = () => { const av = o && o.available ? o.available() : null; return t("pose.disabled_detect", { m: (av && av.detector_file) || "sdpose_wholebody_fp16.safetensors" }); };
  function dropFile(f) {
    if (/\.json$/i.test(f.name) || f.type === "application/json") { importJson(f); return; }
    if (!f.type.startsWith("image/")) return;
    // an OpenPose picture is mostly black; anything else is treated as a photo
    readUrl(f).then(loadImg).then(i => {
      const c = document.createElement("canvas"); c.width = c.height = 64; const x = c.getContext("2d"); x.drawImage(i, 0, 0, 64, 64);
      const d = x.getImageData(0, 0, 64, 64).data; let dark = 0; for (let n = 0; n < d.length; n += 4) if (Math.max(d[n], d[n + 1], d[n + 2]) < 40) dark++;
      if (dark > 64 * 64 * 0.75) importPicture(f);
      else if (!detAvailable()) toast(detMissingMsg(), true);
      else importPhoto(f);
    }).catch(() => toast(t("err.upload_type"), true));
  }
  function download(name, url) { const a = document.createElement("a"); a.href = url; a.download = name; a.click(); }
  async function exportPng() {
    try { const r = await post("/api/pose/render", { doc, sec, hands: showHands, face: showFace, head: showHead, legs: legsOn() }); download(`pose_${doc.w}x${doc.h}.png`, "data:image/png;base64," + r.png); }
    catch (e) { toast(e.message, true); }
  }
  function exportJson() {
    const data = o.video && doc.keys.length > 1 ? doc : M.toOpenPose(people(), doc.w, doc.h);
    const url = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" }));
    download("pose.json", url); setTimeout(() => URL.revokeObjectURL(url), 5000);
  }
  async function loadSaved() {
    try { saved = (await get("/api/pose/library")).items; } catch (e) { saved = []; }
    const box = $(".pe-lib");
    box.innerHTML = saved.length ? saved.map(it => `<div class="pe-saved" data-id="${it.id}" title="${esc(it.name)}"><canvas width="96" height="96"></canvas><span>${esc(it.name)}</span>${it.doc.keys.length > 1 ? `<em>${it.doc.keys.length}◆</em>` : ""}<button type="button" class="chip-del" data-del="${it.id}">✕</button></div>`).join("") : `<div class="hint">${esc(t("pose.none_saved"))}</div>`;
    box.querySelectorAll(".pe-saved").forEach(el => {
      const it = saved.find(x => x.id === el.dataset.id), c = el.querySelector("canvas").getContext("2d");
      c.fillStyle = "#000"; c.fillRect(0, 0, 96, 96);
      const s = Math.min(96 / it.doc.w, 96 / it.doc.h);
      M.draw(c, it.doc.keys[0].people, it.doc.w, it.doc.h, (96 - it.doc.w * s) / 2, (96 - it.doc.h * s) / 2, s);
    });
  }
  function useSaved(id) {
    const it = saved.find(x => x.id === id); if (!it) return;
    const d = M.normDoc(it.doc);
    if (o.video && d.keys.length > 1) { const before = snapshot(); doc = M.fitInto(d, doc.w, doc.h); sec = doc.keys[0].sec; sel = 0; remember(before); ui(); }
    else takePeople(d, d.keys[0].people);
    $(".pe-name").value = it.name;
  }
  async function save() {
    try {
      const r = await post("/api/pose/save", { name: $(".pe-name").value, doc: o.video ? doc : { w: doc.w, h: doc.h, keys: [{ sec: 0, people: people() }] } });
      $(".pe-name").value = r.name; toast(t("pose.saved_ok", { name: r.name })); loadSaved();
    } catch (e) { toast(e.message, true); }
  }

  /* ------------------------------------------------ events */
  async function onClick(e) {
    const del = e.target.closest("[data-del]");
    if (del) { if (await App.confirm(t("pose.confirm_delete"), t("detail.remove"))) { await post("/api/pose/delete", { id: del.dataset.del }).catch(x => toast(x.message, true)); loadSaved(); } return; }
    const sv = e.target.closest(".pe-saved"); if (sv) { useSaved(sv.dataset.id); return; }
    const pr = e.target.closest("[data-preset]"); if (pr) { stopPlay(); applyPreset(pr.dataset.preset); return; }
    const ch = e.target.closest("[data-p]"); if (ch) { sel = +ch.dataset.p; selPt = null; ui(); return; }
    const um = e.target.closest("[data-u]"); if (um) { uview = { ...UNDER_DEF(), mode: um.dataset.u, move: uview.move }; underUi(); render(); return; }
    const b = e.target.closest("[data-a]"); if (!b) return;
    const a = b.dataset.a;
    if (a !== "play") stopPlay();
    if (a === "apply") close(true);
    else if (a === "cancel") close(false);
    else if (a === "undo") step(undo, redo);
    else if (a === "redo") step(redo, undo);
    else if (a === "fit") showAll();
    else if (a === "fitfig") fitFigure();
    else if (a === "keys") App.showKeys("pose");
    else if (a === "swap") setSize(doc.h, doc.w);
    else if (a === "umove") { uview.move = !uview.move; underUi(); render(); }
    else if (a === "ureset") { uview = { ...UNDER_DEF(), mode: uview.mode, move: uview.move }; render(); }
    else if (a === "add") { const n = people().length; addPerson(M.preset("stand", doc.w, doc.h * 0.92, doc.w * [0.5, 0.25, 0.75, 0.12, 0.88, 0.38, 0.62, 0.5][n % 8])); }
    else if (a === "dup") { const p = M.clone(people()[sel]); M.translate(p, doc.w * 0.08, 0); addPerson(p); }
    else if (a === "delp") removePerson();
    else if (a === "mirror") edit(p => M.mirror(p));
    else if (a === "restore") edit(p => {                      // bring hidden joints back, placed like in the standing pose
      const ref = M.preset("stand", doc.w, doc.h);
      for (const [par, c] of [[1, 1], ...M.TREE]) if (!p.body[c]) {
        const base = p.body[par] || ref.body[par];
        p.body[c] = c === 1 ? ref.body[1] : [base[0] + ref.body[c][0] - ref.body[par][0], base[1] + ref.body[c][1] - ref.body[par][1]];
      }
    });
    else if (a === "noface") edit(p => { p.face = []; });
    else if (a === "play") togglePlay();
    else if (a === "addkey") { const before = snapshot(); M.ensureKey(doc, sec); remember(before); ui(); }
    else if (a === "delkey") { const i = M.keyAt(doc, sec); if (i >= 0 && doc.keys.length > 1) { const before = snapshot(); doc.keys.splice(i, 1); remember(before); ui(); } }
    else if (a === "imp_png") pickFile("image/*", importPicture);
    else if (a === "imp_photo") { if (!detAvailable()) { toast(detMissingMsg(), true); return; } pickFile("image/*", importPhoto); }
    else if (a === "imp_photo_lib") { if (!detAvailable()) { toast(detMissingMsg(), true); return; } Images.openPicker({ title: t("pose.from_photo_lib"), multi: false, onPick: it => detect(it.file, it.w, it.h, "/imglib/" + encodeURIComponent(it.file)) }); }
    else if (a === "imp_json") pickFile(".json,application/json", importJson);
    else if (a === "under") pickFile("image/*", async f => { try { setUnder(await loadImg(await readUrl(f))); } catch (x) { toast(t("err.upload_type"), true); } });
    else if (a === "under_off") setUnder(null);
    else if (a === "stopdet") cancelDetect();
    else if (a === "save") save();
    else if (a === "exp_png") exportPng();
    else if (a === "exp_json") exportJson();
  }
  /** while the editor is open it owns the keyboard; dialogs stacked on top of it keep theirs */
  function onKey(e) {
    if (!root || root.hidden) return;
    if ([...document.querySelectorAll(".modal:not([hidden])")].some(m => m !== root)) return;
    e.stopPropagation();
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && e.target.type !== "range" && e.target.type !== "checkbox";
    if (e.key === "Escape") { e.preventDefault(); if (detecting) cancelDetect(); else close(false); return; }
    if (typing) { if (e.key === "Enter" && e.target.classList.contains("pe-name")) save(); return; }
    const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    if (mod && k === "z") { e.preventDefault(); stopPlay(); e.shiftKey ? step(redo, undo) : step(undo, redo); }
    else if (mod && k === "y") { e.preventDefault(); stopPlay(); step(redo, undo); }
    else if (mod && e.key === "Enter" && o && o.onApply) { e.preventDefault(); close(true); }
    else if (mod) return;
    else if (e.code === "Space") { e.preventDefault(); if (!e.repeat) space = true; if (o.video && !e.repeat && e.target !== cv) togglePlay(); }
    else if (k === "p" && o.video) togglePlay();
    else if (k === "k" && o.video) { const before = snapshot(); M.ensureKey(doc, sec); remember(before); ui(); }
    else if (k === "m") edit(p => M.mirror(p));
    else if (k === "f") { stopPlay(); e.shiftKey ? fitFigure() : showAll(); }
    else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      if (e.shiftKey) { if (people().length) removePerson(); }
      else if (selPt) { const s = selPt; edit(p => { if (s.type === "joint") p.body[s.j] = null; else if (p[s.key]) p[s.key][s.j] = null; }); selPt = null; render(); }
    } else if (e.key.startsWith("Arrow")) {
      e.preventDefault();
      const n = e.shiftKey ? 10 : 1, dx = e.key === "ArrowLeft" ? -n : e.key === "ArrowRight" ? n : 0, dy = e.key === "ArrowUp" ? -n : e.key === "ArrowDown" ? n : 0;
      if (selPt && selPt.type === "joint") edit(p => { const q = p.body[selPt.j]; if (q) M.moveJoint(p, selPt.j, q[0] + dx, q[1] + dy, "chain"); });
      else edit(p => M.translate(p, dx, dy));
    } else if ((e.key === "," || e.key === ".") && o.video) {
      const f = o.fps || 24; stopPlay(); sec = Math.max(0, Math.min(duration(), Math.round(sec * f + (e.key === "." ? 1 : -1)) / f)); ui();
    }
  }

  return { open, isOpen: () => !!root && !root.hidden };
})();
