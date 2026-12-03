/* What the xfade transitions of the export look like, drawn in the browser: the monitor and the hover preview of the
   effect list use the same code. Wipes, slides and the plain fade are canvas operations; the others are computed pixel by
   pixel with the formulas of ffmpeg's vf_xfade.c (its `progress` runs from 1 down to 0; here q runs from 0 to 1). */
const EdXfade = (() => {
  const clip01 = v => (v < 0 ? 0 : v > 1 ? 1 : v);
  const smooth = (a, b, v) => { const t = clip01((v - a) / (b - a)); return t * t * (3 - 2 * t); };
  const fr = Math.fround;
  const noise = (x, y) => { const r = fr(fr(Math.sin(fr(fr(x * fr(12.9898)) + fr(y * fr(78.233))))) * fr(43758.545)); return r - Math.floor(r); };

  /* each entry: (q, W, H) -> (x, y, out) writing out = [share of a, share of b, a's x, a's y, b's x, b's y] */
  const share = (o, a, b, x, y) => { o[0] = a; o[1] = b; o[2] = o[4] = x; o[3] = o[5] = y; };
  const byWeight = weight => (q, W, H) => { const w = weight(1 - q, q, W, H); return (x, y, o) => { const b = w(x, y); share(o, 1 - b, b, x, y); }; };
  const circle = open => byWeight((P, q, W, H) => {
    const cx = W >> 1, cy = H >> 1, z = Math.hypot(W / 2, H / 2), p = ((open ? P : q) - 0.5) * 3;
    return (x, y) => { const s = smooth(0, 1, Math.hypot(x - cx, y - cy) / z + p); return open ? 1 - s : s; };
  });
  /** a colour dip: the shares of a and b, the rest is the colour */
  const dipShares = q => { const P = 1 - q; return [P * smooth(0.8, 1, P), q * (1 - smooth(0.2, 1, P))]; };
  const dip = level => (q) => {
    const [a, b] = dipShares(q);
    return (x, y, o) => { share(o, a, b, x, y); o[6] = level * (1 - a - b); };          // o[6]: how much of the dip colour
  };
  const PIXEL = {
    fadeblack: dip(0), fadewhite: dip(255),
    dissolve: byWeight(P => (x, y) => (noise(x, y) * 2 + P * 2 - 1.5 >= 0.5 ? 0 : 1)),
    circleopen: circle(true), circleclose: circle(false),
    radial: byWeight((P, q, W, H) => { const cx = W >> 1, cy = H >> 1, off = (P - 0.5) * Math.PI * 2.5; return (x, y) => smooth(0, 1, Math.atan2(x - cx, y - cy) - off); }),
    smoothleft: byWeight((P, q, W) => x => smooth(0, 1, 1 + x / W - P * 2)),
    smoothright: byWeight((P, q, W) => x => smooth(0, 1, 1 + (W - 1 - x) / W - P * 2)),
    pixelize: (q, W, H) => {
      const P = 1 - q, d = Math.ceil(Math.min(P, q) * 50) / 50, s = 2 * d * Math.min(W, H) / 20;
      return (x, y, o) => share(o, P, q, d > 0 ? Math.min((Math.floor(x / s) + 0.5) * s, W - 1) | 0 : x, d > 0 ? Math.min((Math.floor(y / s) + 0.5) * s, H - 1) | 0 : y);
    },
    zoomin: (q, W, H) => {
      const P = 1 - q, zf = smooth(0.5, 1, P), a = smooth(0, 0.5, P);
      return (x, y, o) => {
        share(o, a, 1 - a, x, y);
        o[2] = Math.ceil((0.5 + (x / W - 0.5) * zf) * (W - 1)); o[3] = Math.ceil((0.5 + (y / H - 0.5) * zf) * (H - 1));
      };
    },
  };

  /** horizontal box blur over [x, x + n) of premultiplied rows, as hblur does */
  function boxBlur(src, W, H, n) {
    const out = new Float32Array(src.length), sum = [0, 0, 0, 0];
    for (let y = 0; y < H; y++) {
      const row = y * W * 4;
      sum.fill(0);
      let cnt = Math.min(n, W);
      for (let x = 0; x < cnt; x++) for (let c = 0; c < 4; c++) sum[c] += src[row + x * 4 + c];
      for (let x = 0; x < W; x++) {
        for (let c = 0; c < 4; c++) out[row + x * 4 + c] = sum[c] / cnt;
        const add = x + n < W;
        for (let c = 0; c < 4; c++) sum[c] += (add ? src[row + (x + n) * 4 + c] : 0) - src[row + x * 4 + c];
        if (!add) cnt--;
      }
    }
    return out;
  }
  /** RGBA bytes -> premultiplied floats */
  function premul(d) {
    const out = new Float32Array(d.length);
    for (let i = 0; i < d.length; i += 4) { const a = d[i + 3] / 255; out[i] = d[i] * a; out[i + 1] = d[i + 1] * a; out[i + 2] = d[i + 2] * a; out[i + 3] = d[i + 3]; }
    return out;
  }
  const computed = type => type === "hblur" || type in PIXEL;
  /** the picture at q of transition `type` between the RGBA bytes a and b (W x H) into `out` */
  function mix(type, q, a, b, W, H, out) {
    let A = premul(a), B = premul(b);
    if (type === "hblur") {
      const n = 1 + Math.floor((W >> 1) * Math.min(q, 1 - q) * 2);
      A = boxBlur(A, W, H, n); B = boxBlur(B, W, H, n);
    }
    const at = type === "hblur" ? (x, y, o) => share(o, 1 - q, q, x, y) : PIXEL[type](q, W, H), o = [0, 0, 0, 0, 0, 0, 0], px = [0, 0, 0, 0];
    const level = type === "fadewhite" ? 255 : 0;
    for (let y = 0, i = 0; y < H; y++) for (let x = 0; x < W; x++, i += 4) {
      at(x, y, o);
      const ia = (o[3] * W + o[2]) * 4, ib = (o[5] * W + o[4]) * 4;
      for (let c = 0; c < 4; c++) px[c] = A[ia + c] * o[0] + B[ib + c] * o[1];
      if (type === "fadeblack" || type === "fadewhite") { const k = 1 - o[0] - o[1]; px[0] += level * k; px[1] += level * k; px[2] += level * k; px[3] += 255 * k; }
      const al = px[3] / 255;
      out[i] = al ? px[0] / al : 0; out[i + 1] = al ? px[1] / al : 0; out[i + 2] = al ? px[2] / al : 0; out[i + 3] = px[3];
    }
    return out;
  }

  const MAX_SIDE = 480, MOVING_SIDE = 360;               // computed effects work on a smaller picture (smaller still while playing)
  const pads = [];
  function pad(i, w, h) {
    const c = pads[i] || (pads[i] = document.createElement("canvas"));
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    const g = c.getContext("2d", { willReadFrequently: i < 2 });
    g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, w, h);
    return g;
  }
  /** draw transition `type` at q (0..1) into context g (W x H). paintA / paintB(ctx, dx, dy) draw one side, or are null
      for the empty side of an effect on a single clip; `upper`: the clip is not on the base track */
  function draw(g, type, q, paintA, paintB, W, H, upper, moving) {
    const paint = (p, dx, dy) => { if (p) p(g, dx, dy); };
    /** `front` shows inside the shape, `back` everywhere - or only outside it when there is no front clip */
    const reveal = (back, front, shape) => {
      g.save();
      if (!front) { g.beginPath(); g.rect(0, 0, W, H); shape(); g.clip("evenodd"); }
      paint(back, 0, 0);
      g.restore();
      g.save(); g.beginPath(); shape(); g.clip(); paint(front, 0, 0); g.restore();
    };
    const rect = (x, y, w, h) => () => g.rect(x, y, w, h);
    if ((type === "fadeblack" || type === "fadewhite") && upper && !(paintA && paintB)) type = "fade";     // a colour dip would hide the tracks underneath
    switch (type) {
      case "wipeleft": reveal(paintA, paintB, rect(W * (1 - q), 0, W * q, H)); return;
      case "wiperight": reveal(paintA, paintB, rect(0, 0, W * q, H)); return;
      case "wipeup": reveal(paintA, paintB, rect(0, H * (1 - q), W, H * q)); return;
      case "wipedown": reveal(paintA, paintB, rect(0, 0, W, H * q)); return;
      case "slideleft": paint(paintA, -W * q, 0); paint(paintB, W * (1 - q), 0); return;
      case "slideright": paint(paintA, W * q, 0); paint(paintB, -W * (1 - q), 0); return;
      case "slideup": paint(paintA, 0, -H * q); paint(paintB, 0, H * (1 - q)); return;
      case "slidedown": paint(paintA, 0, H * q); paint(paintB, 0, -H * (1 - q)); return;
    }
    if (type === "fadeblack" || type === "fadewhite") {   // the same weights everywhere: adding on the canvas is enough
      const [a, b] = dipShares(q), c = pad(2, W, H);
      c.globalCompositeOperation = "lighter";
      c.globalAlpha = Math.max(0, 1 - a - b); c.fillStyle = type === "fadeblack" ? "#000" : "#fff"; c.fillRect(0, 0, W, H);
      for (const [p, w] of [[paintA, a], [paintB, b]]) if (p) { c.globalAlpha = w; p(c, 0, 0); }
      c.globalAlpha = 1; c.globalCompositeOperation = "source-over";
      g.drawImage(c.canvas, 0, 0);
      return;
    }
    if (!computed(type)) { g.save(); g.globalAlpha *= paintB ? 1 : 1 - q; paint(paintA, 0, 0); g.restore(); g.save(); g.globalAlpha *= q; paint(paintB, 0, 0); g.restore(); return; }
    const k = Math.min(1, (moving ? MOVING_SIDE : MAX_SIDE) / Math.max(W, H)), w = Math.max(2, Math.round(W * k)), h = Math.max(2, Math.round(H * k));
    // the empty side of a one-sided effect stays transparent: what lies underneath (or the background) shows there
    const side = (i, p) => {
      const c = pad(i, w, h);
      if (p) { c.setTransform(w / W, 0, 0, h / H, 0, 0); p(c, 0, 0); c.setTransform(1, 0, 0, 1, 0, 0); }
      return c.getImageData(0, 0, w, h).data;
    };
    const a = side(0, paintA), b = side(1, paintB), out = pad(2, w, h), img = out.createImageData(w, h);
    mix(type, q, a, b, w, h, img.data);
    out.putImageData(img, 0, 0);
    g.drawImage(out.canvas, 0, 0, W, H);
  }

  /* ---- hover preview in the effect list: two sample pictures running through the transition */
  let box = null, raf = 0, timer = 0;
  const PW = 240, PH = 136;
  function sample(letter, from, to) {
    return (g, dx, dy) => {
      g.save(); g.translate(dx, dy);
      const f = g.createLinearGradient(0, 0, PW, PH); f.addColorStop(0, from); f.addColorStop(1, to);
      g.fillStyle = f; g.fillRect(0, 0, PW, PH);
      g.fillStyle = "#ffffff30";
      for (let i = 0; i < 6; i++) { g.beginPath(); g.arc(PW * (0.12 + i * 0.16), PH * (letter === "A" ? 0.82 : 0.18), PH * 0.09, 0, Math.PI * 2); g.fill(); }
      g.fillStyle = "#fff"; g.font = "700 68px system-ui,sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
      g.fillText(letter, PW / 2, PH / 2);
      g.restore();
    };
  }
  function hide() { clearTimeout(timer); cancelAnimationFrame(raf); if (box) box.hidden = true; }
  /** show the preview of `type` next to element el after a short rest on it */
  function hover(el, type, label) {
    hide();
    timer = setTimeout(() => {
      if (!el.isConnected || (typeof Menu !== "undefined" && Menu.isOpen())) return;
      if (!box) {
        box = document.createElement("div"); box.id = "xfpv"; box.innerHTML = `<canvas width="${PW}" height="${PH}"></canvas><div class="kv"></div>`; document.body.appendChild(box);
        for (const ev of ["click", "contextmenu", "scroll", "dragstart"]) document.addEventListener(ev, hide, true);
      }
      box.querySelector(".kv").textContent = label; box.hidden = false;
      const r = el.getBoundingClientRect(), left = r.right + 10 + box.offsetWidth <= window.innerWidth ? r.right + 10 : r.left - 10 - box.offsetWidth;
      Object.assign(box.style, { left: Math.max(8, left) + "px", top: Math.max(60, Math.min(window.innerHeight - box.offsetHeight - 12, r.top - 40)) + "px" });
      const cv = box.querySelector("canvas"), g = cv.getContext("2d"), a = sample("A", "#f59e3d", "#a3341f"), b = sample("B", "#2f6fb0", "#14213d"), t0 = performance.now();
      const frame = () => {
        if (box.hidden || !el.isConnected) return hide();
        const q = clip01(((performance.now() - t0) % 2200 - 500) / 1200);       // rest, run, rest
        g.fillStyle = "#000"; g.fillRect(0, 0, cv.width, cv.height);
        if (q <= 0) a(g, 0, 0); else if (q >= 1) b(g, 0, 0); else draw(g, type, q, a, b, cv.width, cv.height, false);
        raf = requestAnimationFrame(frame);
      };
      frame();
    }, 250);
  }

  return { computed, mix, draw, hover, hide };
})();
if (typeof module !== "undefined") module.exports = EdXfade;
