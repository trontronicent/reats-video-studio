/* Image fitting editor for image modes: rotate, crop (locked to the target aspect or free), then Fill / Fit (pad) / Stretch to the target size.
   The server does the same steps with Pillow (drafts.process); the canvases here are a live preview of that result. */
const Fit = (() => {
  const { $, esc, imgUrl } = App;
  const DEF = { mode: "fill", x: 0, y: 0, w: 1, h: 1, rot: 0, pad: "blur", color: "#000000" };
  const defaults = () => ({ ...DEF });
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  let st = null, img = null, rotCv = null, onApply = null, drag = null;
  const stage = () => $("fit_stage");

  const rdims = () => (st.rot % 180 ? [st.ih, st.iw] : [st.iw, st.ih]);
  const aspect = () => st.W / st.H;
  // largest centered crop with the target aspect inside the (rotated) image, in normalized coordinates
  function maxCrop(rw, rh, asp) {
    let w = 1, h = (rw / asp) / rh;
    if (h > 1) { h = 1; w = (rh * asp) / rw; }
    return { x: (1 - w) / 2, y: (1 - h) / 2, w, h };
  }
  function summary(f, iw, ih, W, H) {
    f = { ...DEF, ...(f || {}) };
    const rot = f.rot % 180 ? [ih, iw] : [iw, ih];
    const full = f.x < 0.001 && f.y < 0.001 && f.w > 0.999 && f.h > 0.999;
    const mode = t("fit.m_" + f.mode);
    const bits = [mode, full ? t("fit.s_full") : t("fit.s_crop", { p: Math.round(f.w * f.h * 100) })];
    if (f.rot) bits.push(f.rot + "°");
    if (iw && Math.abs(rot[0] / rot[1] - W / H) > 0.02 && full && f.mode === "fill") bits.push(t("fit.s_auto"));
    return bits.join(" · ");
  }

  function drawRot() {
    const [rw, rh] = rdims();
    rotCv = document.createElement("canvas"); rotCv.width = rw; rotCv.height = rh;
    const g = rotCv.getContext("2d"); g.translate(rw / 2, rh / 2); g.rotate(st.rot * Math.PI / 180); g.drawImage(img, -st.iw / 2, -st.ih / 2, st.iw, st.ih);
  }

  function layoutStage() {
    const [rw, rh] = rdims(), maxW = Math.min(560, stage().parentElement.clientWidth || 560), maxH = 380;
    const s = Math.min(maxW / rw, maxH / rh);
    const cv = stage(); cv.width = Math.round(rw * s); cv.height = Math.round(rh * s); st.s = s;
  }
  function drawStage() {
    const cv = stage(), g = cv.getContext("2d"), [rw, rh] = rdims();
    g.clearRect(0, 0, cv.width, cv.height); g.drawImage(rotCv, 0, 0, cv.width, cv.height);
    const x = st.x * cv.width, y = st.y * cv.height, w = st.w * cv.width, h = st.h * cv.height;
    g.fillStyle = "rgba(0,0,0,.58)";
    g.fillRect(0, 0, cv.width, y); g.fillRect(0, y + h, cv.width, cv.height - y - h); g.fillRect(0, y, x, h); g.fillRect(x + w, y, cv.width - x - w, h);
    g.strokeStyle = "#f59e3d"; g.lineWidth = 2; g.strokeRect(x + 1, y + 1, w - 2, h - 2);
    g.strokeStyle = "rgba(245,158,61,.45)"; g.lineWidth = 1;
    for (let i = 1; i < 3; i++) { g.beginPath(); g.moveTo(x + w * i / 3, y); g.lineTo(x + w * i / 3, y + h); g.moveTo(x, y + h * i / 3); g.lineTo(x + w, y + h * i / 3); g.stroke(); }
    g.fillStyle = "#f59e3d";
    for (const [hx, hy] of [[x, y], [x + w, y], [x, y + h], [x + w, y + h]]) g.fillRect(hx - 5, hy - 5, 10, 10);
  }

  function drawPrev() {
    const cv = $("fit_prev"), W = st.W, H = st.H, sc = Math.min(380 / W, 300 / H), PW = Math.max(8, Math.round(W * sc)), PH = Math.max(8, Math.round(H * sc));
    cv.width = PW; cv.height = PH; const g = cv.getContext("2d"), [rw, rh] = rdims();
    const cx = st.x * rw, cy = st.y * rh, cw = Math.max(1, st.w * rw), ch = Math.max(1, st.h * rh);
    g.imageSmoothingQuality = "high";
    if (st.mode === "stretch") g.drawImage(rotCv, cx, cy, cw, ch, 0, 0, PW, PH);
    else if (st.mode === "fit") {
      if (st.pad === "blur") {
        const s2 = Math.max(PW / cw, PH / ch), bw = cw * s2, bh = ch * s2;
        g.save(); g.filter = `blur(${Math.max(PW, PH) / 30}px)`; g.drawImage(rotCv, cx, cy, cw, ch, (PW - bw) / 2, (PH - bh) / 2, bw, bh); g.restore();
      } else { g.fillStyle = st.pad === "color" ? st.color : "#000"; g.fillRect(0, 0, PW, PH); }
      const s = Math.min(PW / cw, PH / ch), fw = cw * s, fh = ch * s;
      g.drawImage(rotCv, cx, cy, cw, ch, (PW - fw) / 2, (PH - fh) / 2, fw, fh);
    } else {
      const s = Math.max(PW / cw, PH / ch), sw = PW / s, sh = PH / s;
      g.drawImage(rotCv, cx + (cw - sw) / 2, cy + (ch - sh) / 2, sw, sh, 0, 0, PW, PH);
    }
    $("fit_dim").textContent = `${W}×${H}`;
    const small = st.mode === "fill" ? (Math.min(cw / W, ch / H) < 1) : st.mode === "fit" ? (Math.max(cw / W, ch / H) < 1 && Math.min(W / cw, H / ch) > 1) : (cw < W || ch < H);
    $("fit_warn").textContent = small ? t("fit.warn_small", { a: Math.round(cw) + "×" + Math.round(ch), b: W + "×" + H }) : "";
  }

  function refresh() {
    document.querySelectorAll("#fit_mode button").forEach(b => b.classList.toggle("on", b.dataset.fm === st.mode));
    $("fit_padbox").hidden = st.mode !== "fit"; $("fit_pad").value = st.pad; $("fit_color").value = st.color; $("fit_color").disabled = st.pad !== "color";
    $("fit_mode_hint").textContent = t("fit.hint_" + st.mode);
    const [rw, rh] = rdims(), mc = maxCrop(rw, rh, aspect());
    $("fit_zoom").disabled = !st.lock; $("fit_zoom").value = clamp(Math.round(st.w / mc.w * 100), 5, 100); $("fit_zoom_v").textContent = $("fit_zoom").value;
    drawStage(); drawPrev();
  }

  // keep the rect inside the image (and at the target aspect when locked)
  function fixRect() {
    const [rw, rh] = rdims();
    st.w = clamp(st.w, 0.02, 1); st.h = clamp(st.h, 0.02, 1);
    if (st.lock) { const asp = aspect(); st.h = st.w * rw / asp / rh; if (st.h > 1) { st.h = 1; st.w = st.h * rh * asp / rw; } }
    st.x = clamp(st.x, 0, 1 - st.w); st.y = clamp(st.y, 0, 1 - st.h);
  }
  function resetRect(full) {
    const [rw, rh] = rdims();
    Object.assign(st, (st.lock && !full) ? maxCrop(rw, rh, aspect()) : { x: 0, y: 0, w: 1, h: 1 });
  }

  function pos(e) { const r = stage().getBoundingClientRect(); return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]; }
  function down(e) {
    const [px, py] = pos(e), r = stage().getBoundingClientRect(), hx = 12 / r.width, hy = 12 / r.height;
    const corners = [[st.x, st.y, "tl"], [st.x + st.w, st.y, "tr"], [st.x, st.y + st.h, "bl"], [st.x + st.w, st.y + st.h, "br"]];
    const c = corners.find(([cx, cy]) => Math.abs(px - cx) < hx && Math.abs(py - cy) < hy);
    if (c) drag = { kind: "resize", corner: c[2], ox: c[2][1] === "l" ? st.x + st.w : st.x, oy: c[2][0] === "t" ? st.y + st.h : st.y };
    else if (px >= st.x && px <= st.x + st.w && py >= st.y && py <= st.y + st.h) drag = { kind: "move", dx: px - st.x, dy: py - st.y };
    if (drag) { stage().setPointerCapture(e.pointerId); e.preventDefault(); }
  }
  function move(e) {
    if (!drag) return;
    const [px, py] = pos(e), [rw, rh] = rdims();
    if (drag.kind === "move") { st.x = clamp(px - drag.dx, 0, 1 - st.w); st.y = clamp(py - drag.dy, 0, 1 - st.h); }
    else {
      let w = Math.abs(px - drag.ox), h = Math.abs(py - drag.oy);
      if (st.lock) { h = w * rw / aspect() / rh; }
      w = clamp(w, 0.02, 1); h = clamp(h, 0.02, 1);
      const left = drag.corner[1] === "l", top = drag.corner[0] === "t";
      let x = left ? drag.ox - w : drag.ox, y = top ? drag.oy - h : drag.oy;
      if (x < 0) { w += x; x = 0; if (st.lock) h = w * rw / aspect() / rh; if (top) y = drag.oy - h; }
      if (y < 0) { h += y; y = 0; if (st.lock) w = h * rh * aspect() / rw; if (left) x = drag.ox - w; }
      if (x + w > 1) { w = 1 - x; if (st.lock) h = w * rw / aspect() / rh; if (top) y = drag.oy - h; }
      if (y + h > 1) { h = 1 - y; if (st.lock) w = h * rh * aspect() / rw; if (left) x = drag.ox - w; }
      Object.assign(st, { x: clamp(x, 0, 1), y: clamp(y, 0, 1), w: clamp(w, 0.02, 1), h: clamp(h, 0.02, 1) });
    }
    refresh();
  }
  function up() { drag = null; }

  function open(o, apply) {
    onApply = apply;
    const f = { ...DEF, ...(o.fit || {}) };
    st = { ...f, iw: o.iw, ih: o.ih, W: o.W, H: o.H, lock: true, s: 1 };
    $("fit_title").textContent = o.title || t("fit.title");
    img = new Image();
    img.onload = () => {
      st.iw = img.naturalWidth; st.ih = img.naturalHeight;
      drawRot(); layoutStage();
      const full = f.w > 0.999 && f.h > 0.999 && f.x < 0.001 && f.y < 0.001;
      st.lock = full || Math.abs((f.w * (st.rot % 180 ? st.ih : st.iw)) / (f.h * (st.rot % 180 ? st.iw : st.ih)) - aspect()) < 0.02;
      $("fit_lock").checked = st.lock;
      if (full && st.lock) resetRect(false);
      fixRect(); refresh();
    };
    img.src = imgUrl(o.file);
    $("m_fit").hidden = false;
  }

  function init() {
    const cv = stage();
    cv.addEventListener("pointerdown", down); cv.addEventListener("pointermove", move); cv.addEventListener("pointerup", up); cv.addEventListener("pointercancel", up);
    const rot = d => { st.rot = (st.rot + d + 360) % 360; drawRot(); layoutStage(); resetRect(false); fixRect(); refresh(); };
    $("fit_rotl").onclick = () => rot(-90); $("fit_rotr").onclick = () => rot(90);
    $("fit_lock").onchange = e => { st.lock = e.target.checked; if (st.lock) { resetRect(false); } fixRect(); refresh(); };
    $("fit_full").onclick = () => { resetRect(true); if (st.lock) { $("fit_lock").checked = false; st.lock = false; } refresh(); };
    $("fit_zoom").oninput = e => {
      const [rw, rh] = rdims(), mc = maxCrop(rw, rh, aspect()), k = e.target.value / 100, cxm = st.x + st.w / 2, cym = st.y + st.h / 2;
      st.w = mc.w * k; st.h = mc.h * k; st.x = cxm - st.w / 2; st.y = cym - st.h / 2; fixRect(); refresh();
    };
    document.querySelectorAll("#fit_mode button").forEach(b => b.onclick = () => { st.mode = b.dataset.fm; refresh(); });
    $("fit_pad").onchange = e => { st.pad = e.target.value; refresh(); };
    $("fit_color").oninput = e => { st.color = e.target.value; st.pad = "color"; refresh(); };
    $("fit_reset").onclick = () => { st.mode = "fill"; st.rot = 0; st.pad = "blur"; st.lock = true; $("fit_lock").checked = true; drawRot(); layoutStage(); resetRect(false); fixRect(); refresh(); };
    $("fit_apply").onclick = () => {
      const f = { mode: st.mode, x: +st.x.toFixed(5), y: +st.y.toFixed(5), w: +st.w.toFixed(5), h: +st.h.toFixed(5), rot: st.rot, pad: st.pad, color: st.color };
      $("m_fit").hidden = true; if (onApply) onApply(f);
    };
  }
  return { init, open, summary, defaults, maxCrop };
})();
