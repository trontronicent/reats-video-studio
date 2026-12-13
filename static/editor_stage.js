/* Direct manipulation on the monitor: click a picture to select it, drag to place it, drag a corner to scale it, the round
   grip to turn it; in crop mode (C held, or the crop button) the edge grips cut the picture. Works the same for video, image
   and title clips. It only writes the clip's parameters (keyframes where those are animated). The frame and handles live in
   their own layer, never in the picture. */
const EdStage = (() => {
  const { $, esc } = App;
  const M = EdModel;
  const api = () => Editor.api;
  const SNAP = 8, DROP_SCALE = 0.5;                       // snap distance in screen pixels; size of a picture dropped onto the monitor
  let box, cv, layer, frame, ghost, gx, gy, gesture = null, cropHeld = false, cropOn = false;
  const cropping = () => cropHeld || cropOn;
  const bounds = new Map();                               // title url -> {img, inner}

  const W = () => api().proj().settings.w, H = () => api().proj().settings.h;
  const nowFrame = () => Math.round(api().time());
  const local = (c, fr) => Math.max(0, Math.min(M.dur(c) - 1, fr - c.start));

  /** painted part of a title picture (the PNG has the size of the whole frame), as fractions */
  function titleInner(url) {
    let e = bounds.get(url);
    if (e) return e.inner;
    e = { img: new Image(), inner: null };
    bounds.set(url, e);
    e.img.onload = () => {
      const w = 240, h = Math.max(1, Math.round(w * e.img.naturalHeight / e.img.naturalWidth));
      const c = document.createElement("canvas"); c.width = w; c.height = h;
      const g = c.getContext("2d", { willReadFrequently: true }); g.drawImage(e.img, 0, 0, w, h);
      const d = g.getImageData(0, 0, w, h).data;
      let x0 = w, y0 = h, x1 = -1, y1 = -1;
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (d[(y * w + x) * 4 + 3] > 24) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
      if (x1 >= 0) e.inner = [x0 / w, y0 / h, (x1 - x0 + 1) / w, (y1 - y0 + 1) / h];
      update();
    };
    e.img.src = url;
    return null;
  }
  /** source size of a clip (and the painted part for titles), or null while nothing can be seen */
  function geo(c) {
    if (c.asset.type === "title") {
      const url = api().titleUrl(c), inner = url && titleInner(url);
      return inner ? { sw: W(), sh: H(), inner } : null;
    }
    const m = api().media(c.asset);
    return m.offline ? null : { sw: m.w || W(), sh: m.h || H() };
  }
  /** pictures on screen at frame fr, top-most first */
  function shown(fr) {
    const p = api().proj(), out = [];
    for (const tr of p.tracks) {
      if (tr.kind !== "video" || tr.mute) continue;
      const w = M.at(p, tr.id, fr);
      if (w) for (const c of (w.clip ? [w.clip] : w.prog < 0.5 ? [w.a, w.b] : [w.b, w.a]).filter(Boolean)) { const g = geo(c); if (g) out.push({ c, g, tr }); }
    }
    return out;
  }
  const boxAt = (s, fr) => M.boxOf(s.c, s.g, W(), H(), local(s.c, fr));
  /** boxes of the other pictures on screen (snap targets) */
  const othersAt = (id, fr) => shown(fr).filter(s => s.c.id !== id).map(s => boxAt(s, fr));

  /** screen mapping of the monitor: canvas offset inside the screen box and CSS pixels per project pixel */
  function view() {
    const a = cv.getBoundingClientRect(), b = box.getBoundingClientRect();
    return { x: a.left - b.left, y: a.top - b.top, s: a.width / W(), left: a.left, top: a.top };
  }
  const toFrame = (e, v) => ({ x: (e.clientX - v.left) / v.s, y: (e.clientY - v.top) / v.s });
  function hitAt(clientX, clientY) {
    if (!api().proj() || !cv.offsetParent) return null;
    const v = view(), p = toFrame({ clientX, clientY }, v), fr = nowFrame();
    return shown(fr).find(s => M.inBox(boxAt(s, fr), p.x, p.y)) || null;
  }
  const hit = (x, y) => { const s = hitAt(x, y); return s ? s.c.id : null; };

  /** the one selected clip that has a picture on screen right now */
  function target(fr) {
    const p = api().proj(), sel = api().selClips().filter(c => M.trackOf(p, c.track).kind === "video");
    return sel.length === 1 ? shown(fr).find(s => s.c.id === sel[0].id) || null : null;
  }
  function update() {
    if (!layer || !api().proj() || !cv.offsetParent) return;
    const fr = nowFrame(), s = EdPlayer.isPlaying() ? null : target(fr);
    frame.hidden = !s;
    if (!s) return;
    const v = view(), b = boxAt(s, fr);
    frame.style.left = v.x + (b.cx - b.w / 2) * v.s + "px"; frame.style.top = v.y + (b.cy - b.h / 2) * v.s + "px";
    frame.style.width = b.w * v.s + "px"; frame.style.height = b.h * v.s + "px";
    frame.style.transform = b.rot ? `rotate(${b.rot}deg)` : "";
    frame.classList.toggle("rot-in", v.y + (b.cy - b.h / 2) * v.s < 30);   // no room above: the round grip goes inside
    frame.classList.toggle("locked", !!s.tr.lock);
    const crop = cropping();
    frame.classList.toggle("cropping", crop);
    ghost.hidden = !crop;
    if (crop) {                                           // the whole picture, cut parts shown faintly
      const k = local(s.c, fr), P = M.innerRect(s.c, s.g, W(), H()), cr = M.cropAt(s.c, k), sc = M.transformAt(s.c, k).scale * v.s;
      ghost.style.left = -cr.l * P[2] * sc + "px"; ghost.style.top = -cr.t * P[3] * sc + "px";
      ghost.style.width = P[2] * sc + "px"; ghost.style.height = P[3] * sc + "px";
    }
  }
  function setCropMode(on) { cropOn = on; const b = $("ed_crop"); if (b) b.classList.toggle("on", on); update(); }
  function guides(x, y) {
    const v = view();
    gx.hidden = x == null; gy.hidden = y == null;
    if (x != null) { gx.style.left = v.x + x * v.s + "px"; gx.style.top = v.y + "px"; gx.style.height = H() * v.s + "px"; }
    if (y != null) { gy.style.top = v.y + y * v.s + "px"; gy.style.left = v.x + "px"; gy.style.width = W() * v.s + "px"; }
  }

  function down(e) {
    if (e.button !== 0 || !api().proj() || gesture) return;
    e.preventDefault();                                   // keeps Space for playback
    const ae = document.activeElement;
    if (ae && $("ed_insp").contains(ae)) ae.blur();       // a value being typed is committed first
    if (EdPlayer.isPlaying()) EdPlayer.pause();
    const fr = nowFrame(), corner = e.target.dataset.corner, edge = e.target.dataset.edge, turn = e.target.dataset.rot != null;
    let s = corner || edge || turn ? target(fr) : null;
    if (!s) {
      const sel = target(fr), v = view(), p = toFrame(e, v);
      // the selected picture keeps the drag, even where another one lies above it
      s = sel && M.inBox(boxAt(sel, fr), p.x, p.y) && !e.ctrlKey ? sel : hitAt(e.clientX, e.clientY);
      if (!s) { api().setSel([]); return; }
      if (!sel || sel.c.id !== s.c.id) api().setSel([s.c.id]);
    }
    if (s.tr.lock) return;
    const v = view(), k = local(s.c, fr), b0 = M.boxOf(s.c, s.g, W(), H(), k), t0 = M.transformAt(s.c, k);
    const g = gesture = { id: s.c.id, geo: s.g, k, v, b0, t0, from: toFrame(e, v), x: e.clientX, y: e.clientY, moved: false, corner, edge, turn };
    if (edge) {
      g.cr0 = M.cropAt(s.c, k);
      g.P = M.innerRect(s.c, s.g, W(), H());
    } else if (turn) {
      g.a0 = Math.atan2(g.from.y - b0.cy, g.from.x - b0.cx);
    } else if (corner) {
      const sx = corner[1] === "l" ? -1 : 1, sy = corner[0] === "t" ? -1 : 1;
      g.pull = { x: b0.cx + sx * b0.w / 2, y: b0.cy + sy * b0.h / 2 };
      g.opposite = { x: b0.cx - sx * b0.w / 2, y: b0.cy - sy * b0.h / 2 };
    }
    layer.setPointerCapture(e.pointerId);
  }
  function move(e) {
    const g = gesture;
    if (!g) { hover(e); return; }
    if (!g.moved && Math.hypot(e.clientX - g.x, e.clientY - g.y) < 3) return;
    if (!g.moved) { g.moved = true; api().base(); }
    const p = toFrame(e, g.v), dx = p.x - g.from.x, dy = p.y - g.from.y;
    let t;
    if (g.edge) {
      // pointer movement in the box's own (unturned) axes, as a share of the whole picture at this scale
      const a = -(g.b0.rot || 0) * Math.PI / 180, ux = dx * Math.cos(a) - dy * Math.sin(a), uy = dx * Math.sin(a) + dy * Math.cos(a);
      const e0 = g.edge, horiz = e0 === "l" || e0 === "r", size = (horiz ? g.P[2] : g.P[3]) * g.t0.scale;
      const sign = e0 === "l" || e0 === "t" ? 1 : -1, d = (horiz ? ux : uy) * sign / size * 100;
      const opp = { l: "r", r: "l", t: "b", b: "t" }[e0];
      const lim = v => Math.max(0, Math.min(M.CROP_MAX, v));
      t = {};
      if (e.altKey) {                                     // both opposite edges together
        const v = lim(g.cr0[e0] * 100 + d), w = lim(g.cr0[opp] * 100 + d);
        t["crop_" + e0] = Math.min(v, M.CROP_MAX / 2 + Math.max(0, v - w) / 2); t["crop_" + opp] = Math.min(w, M.CROP_MAX - t["crop_" + e0]);
      } else t["crop_" + e0] = Math.min(lim(g.cr0[e0] * 100 + d), M.CROP_MAX - g.cr0[opp] * 100);
    } else if (g.turn) {
      let r = g.t0.rot + (Math.atan2(p.y - g.b0.cy, p.x - g.b0.cx) - g.a0) * 180 / Math.PI;
      if (e.shiftKey) r = Math.round(r / 15) * 15;
      t = { rot: Math.round(r * 10) / 10 };
    } else if (g.corner && g.b0.rot) {                    // a turned picture scales about its centre
      const anchor = { x: g.b0.cx, y: g.b0.cy }, q = M.cornersOf(g.b0)[{ tl: 0, tr: 1, br: 2, bl: 3 }[g.corner]];
      const f = M.dragFactor(anchor, q, { x: q.x + dx, y: q.y + dy });
      t = M.scaleAbout(g.t0, W(), H(), anchor, f);
    } else if (g.corner) {
      const anchor = e.altKey ? { x: g.b0.cx, y: g.b0.cy } : g.opposite;
      t = M.scaleAbout(g.t0, W(), H(), anchor, M.dragFactor(anchor, g.pull, { x: g.pull.x + dx, y: g.pull.y + dy }));
    } else {
      const b = { cx: g.b0.cx + dx, cy: g.b0.cy + dy, w: g.b0.w, h: g.b0.h, rot: g.b0.rot };
      if (!g.others) g.others = othersAt(g.id, nowFrame());
      const sn = e.shiftKey ? { dx: 0, dy: 0, gx: null, gy: null } : M.snapBox(b, W(), H(), SNAP / g.v.s, { others: g.others, gap: api().proj().settings.gap || 0 });
      t = { x: g.t0.x + dx + sn.dx, y: g.t0.y + dy + sn.dy };
      guides(sn.gx, sn.gy);
    }
    g.t = t;
    api().preview(q => { const c = M.clipOf(q, g.id); return !!c && M.setTransform(c, g.k, t); });
    EdInspector.tick(nowFrame());
    update();
  }
  function end(keep) {
    const g = gesture;
    if (!g) return;
    gesture = null;
    guides(null, null);
    if (g.moved) {
      if (!keep) api().preview(() => true);               // back to the picture the drag started with
      // a dragged corner of a title sets its font size: the zoom was only the live preview
      else if (g.corner && g.t) api().preview(q => { const c = M.clipOf(q, g.id); if (!c) return false; M.setTransform(c, g.k, g.t); M.bakeTitle(q, c); return true; });
      api().endGesture(keep);
      if (keep && g.corner) EdInspector.render();
    }
    EdInspector.tick(nowFrame());
    update();
  }
  function hover(e) {
    if (e.target.dataset.corner || e.target.dataset.edge || e.target.dataset.rot != null) return;
    const s = EdPlayer.isPlaying() ? null : hitAt(e.clientX, e.clientY);
    layer.style.cursor = s && !s.tr.lock ? "move" : "default";
  }

  // ---------------------------------------------------------------- arrangements (menu, inspector)
  function arrange(id, op) {
    const c0 = M.clipOf(api().proj(), id), g = c0 && geo(c0);
    if (!g) return;
    const k = local(c0, nowFrame());
    api().commit(q => { const c = M.clipOf(q, id), a = M.arrange(c, g, q.settings.w, q.settings.h, k, op), b = M.bakeTitle(q, c); return a || b; });
  }
  /** menu entries for a clip with a picture */
  function menu(id) {
    const c = M.clipOf(api().proj(), id), lock = !!M.trackOf(api().proj(), c.track).lock;
    const item = (label, icon, op) => ({ label, icon, disabled: lock, why: t("send.locked"), run: () => arrange(id, op) });
    return [
      ...M.PLACES.map(op => item(t("ed.place_" + op), { center: "✛", tl: "◤", tr: "◥", bl: "◣", br: "◢" }[op], op)),
      "-",
      ...[0.25, 0.5, 0.75].map(s => item(t("ed.size_pct", { n: s * 100 }), "▫", { size: s })),
      c.asset.type !== "title" && item(t("ed.size_original"), "1:1", "original"),
      "-",
      item(t("ed.place_reset"), "↺", "reset"),
    ];
  }

  // ---------------------------------------------------------------- cells, align / distribute, motion presets
  const CELL_GROUPS = [["full"], ["l", "r", "t", "b"], ["tl", "tr", "bl", "br"], ["c1", "c2", "c3"], ["r1", "r2", "r3"]];
  const CELL_ICON = { full: "▣", l: "◧", r: "◨", t: "⬒", b: "⬓", tl: "◰", tr: "◳", bl: "◱", br: "◲", c1: "▥", c2: "▥", c3: "▥", r1: "▤", r2: "▤", r3: "▤" };
  function cellMenu(id) {
    const c0 = M.clipOf(api().proj(), id), lock = !!M.trackOf(api().proj(), c0.track).lock;
    const out = [];
    CELL_GROUPS.forEach((grp, i) => {
      if (i) out.push("-");
      for (const cell of grp) out.push({ label: t("ed.cell_" + cell), icon: CELL_ICON[cell], disabled: lock, why: t("send.locked"), run: () => fill(id, cell) });
    });
    return out;
  }
  function fill(id, cell) {
    const c0 = M.clipOf(api().proj(), id), g = c0 && geo(c0);
    if (!g) return;
    const k = local(c0, nowFrame());
    api().commit(q => { const c = M.clipOf(q, id); return !!c && M.fillCell(c, g, q.settings.w, q.settings.h, k, cell, q.settings.gap || 0); });
  }
  /** the selected pictures that can be measured, as {id, geo, k} */
  function selItems() {
    const p = api().proj(), fr = nowFrame();
    return api().selClips().filter(c => M.trackOf(p, c.track).kind === "video" && !M.trackOf(p, c.track).lock)
      .map(c => ({ id: c.id, geo: geo(c), k: local(c, fr) })).filter(x => x.geo);
  }
  function alignSel(how, axis) {
    const its = selItems();
    if (!its.length) return;
    api().commit(q => {
      const items = its.map(x => ({ c: M.clipOf(q, x.id), geo: x.geo, k: x.k })).filter(x => x.c);
      return axis ? M.distribute(items, q.settings.w, q.settings.h, axis) : M.align(items, q.settings.w, q.settings.h, how);
    });
  }
  function alignMenu() {
    const n = selItems().length;
    return [
      ...["l", "hc", "r", "t", "vc", "b"].map(h => ({ label: t("ed.align_" + h), icon: { l: "⇤", hc: "↔", r: "⇥", t: "⤒", vc: "↕", b: "⤓" }[h], disabled: !n, run: () => alignSel(h) })),
      "-",
      ...["h", "v"].map(a => ({ label: t("ed.distribute_" + a), icon: a === "h" ? "⋯" : "⋮", disabled: n < 3, why: t("ed.distribute_why"), run: () => alignSel(null, a) })),
    ];
  }
  const MOTION_ICON = { fly_l: "→", fly_r: "←", fly_t: "↓", fly_b: "↑", zoom: "⤢", pop: "✦" };
  function motionMenu(id) {
    const c0 = M.clipOf(api().proj(), id), lock = !!M.trackOf(api().proj(), c0.track).lock;
    const group = side => M.MOTIONS.map(pr => ({ label: t("ed.mo_" + pr + "_" + side), icon: MOTION_ICON[pr], disabled: lock, why: t("send.locked"), run: () => motion(id, pr, side) }));
    return [{ label: t("ed.motion_in"), icon: "⇤", items: () => group("in") }, { label: t("ed.motion_out"), icon: "⇥", items: () => group("out") }];
  }
  function motion(id, preset, side) {
    const c0 = M.clipOf(api().proj(), id), g = c0 && geo(c0);
    if (!g) return;
    api().commit(q => { const c = M.clipOf(q, id); return !!c && M.motion(c, g, q.settings.w, q.settings.h, preset, side, MOTION_LEN); });
  }
  const MOTION_LEN = 12;

  // ---------------------------------------------------------------- drops onto the picture
  const visual = a => a && (a.transition || a.type === "video" || a.type === "image" || a.type === "title");   // effects too
  const hasFiles = e => [...(e.dataTransfer.types || [])].includes("Files");
  function over(e) {
    if (!api().proj() || !(visual(api().dragAsset()) || hasFiles(e))) return;
    e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = "copy"; box.classList.add("dropping");
  }
  function drop(e) {
    box.classList.remove("dropping");
    const a = api().dragAsset(), files = e.dataTransfer.files;
    if (!api().proj() || !(visual(a) || (files && files.length))) return;
    e.preventDefault(); e.stopPropagation();
    const v = view(), p = toFrame(e, v), pos = { x: Math.max(0, Math.min(W(), p.x)), y: Math.max(0, Math.min(H(), p.y)), scale: DROP_SCALE, clip: hit(e.clientX, e.clientY) };
    if (visual(a)) api().dropOnMonitor(a, pos);
    else Editor.importFiles(files, { f: nowFrame(), track: null, pos });
  }

  function init(screenBox, canvas) {
    box = screenBox; cv = canvas;
    layer = document.createElement("div"); layer.className = "ed-stage";
    layer.innerHTML = `<div class="ed-guide v" hidden></div><div class="ed-guide h" hidden></div>
      <div class="ed-sel" hidden><div class="ed-ghost" hidden></div>${["tl", "tr", "bl", "br"].map(k => `<i class="ed-grip ${k}" data-corner="${k}"></i>`).join("")}
        ${["l", "r", "t", "b"].map(k => `<i class="ed-grip edge ${k}" data-edge="${k}"></i>`).join("")}
        <i class="ed-grip rot" data-rot="1" data-i18n-title="ed.rot_grip_tip" title="${esc(t("ed.rot_grip_tip"))}"></i></div>`;
    box.appendChild(layer);
    gx = layer.querySelector(".ed-guide.v"); gy = layer.querySelector(".ed-guide.h"); frame = layer.querySelector(".ed-sel");
    ghost = layer.querySelector(".ed-ghost");
    layer.addEventListener("pointerdown", down);
    layer.addEventListener("pointermove", move);
    layer.addEventListener("pointerup", () => end(true));
    layer.addEventListener("pointercancel", () => end(false));
    layer.addEventListener("dblclick", e => {
      if (e.target.dataset.rot != null) {                // the round grip: straight again
        const s = target(nowFrame());
        if (s && !s.tr.lock) { const k = local(s.c, nowFrame()); api().commit(q => { const c = M.clipOf(q, s.c.id); return !!c && M.setTransform(c, k, { rot: 0 }); }); }
        return;
      }
      const s = hitAt(e.clientX, e.clientY), el = $("ed_t_text");
      if (s && s.c.asset.type === "title" && el) { el.focus(); el.select(); }
    });
    box.addEventListener("dragover", over);
    box.addEventListener("dragleave", e => { if (!box.contains(e.relatedTarget)) box.classList.remove("dropping"); });
    box.addEventListener("drop", drop);
    document.addEventListener("keydown", e => { if (gesture && e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); end(false); } }, true);
    // C held: crop mode while it is down (not while typing)
    const typing = e => e.target && e.target.closest && (e.target.closest("input:not([type=checkbox]), textarea, select") || e.target.isContentEditable);
    document.addEventListener("keydown", e => {
      if (e.repeat || e.ctrlKey || e.metaKey || e.altKey || typing(e) || e.key.toLowerCase() !== "c" || !cv.offsetParent) return;
      cropHeld = true; update();
    });
    document.addEventListener("keyup", e => { if (e.key.toLowerCase() === "c" && cropHeld) { cropHeld = false; update(); } });
    window.addEventListener("blur", () => { if (cropHeld) { cropHeld = false; update(); } });
  }

  /** painted part of a title clip as fractions (null until known) - the player cuts tiles of titles to it */
  const innerOf = c => { const url = api().titleUrl(c); return url ? titleInner(url) : null; };

  return { init, update, hit, menu, arrange, innerOf, setCropMode, cropMode: () => cropOn, cellMenu, alignMenu, motionMenu };
})();
