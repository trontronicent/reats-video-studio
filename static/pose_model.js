/* Pose model: OpenPose (COCO-18) skeletons as plain data, no DOM. Loaded by the browser and by node tests.
   A person is {body: [18 x [x,y]|null], lhand: [21]|null, rhand: [21]|null, face: [[x,y], ...]},
   a document {w, h, keys: [{sec, people}]}. Interpolation mirrors pose.py. */
const PoseModel = (() => {
  const JOINTS = ["nose", "neck", "rsho", "relb", "rwri", "lsho", "lelb", "lwri", "rhip", "rkne", "rank", "lhip", "lkne", "lank", "reye", "leye", "rear", "lear"];
  const LIMBS = [[1, 2], [1, 5], [2, 3], [3, 4], [5, 6], [6, 7], [1, 8], [8, 9], [9, 10], [1, 11], [11, 12], [12, 13], [1, 0], [0, 14], [14, 16], [0, 15], [15, 17]];
  const COLORS = [[255, 0, 0], [255, 85, 0], [255, 170, 0], [255, 255, 0], [170, 255, 0], [85, 255, 0], [0, 255, 0], [0, 255, 85], [0, 255, 170], [0, 255, 255],
    [0, 170, 255], [0, 85, 255], [0, 0, 255], [85, 0, 255], [170, 0, 255], [255, 0, 255], [255, 0, 170], [255, 0, 85]];
  const HAND_EDGES = [[0, 1], [1, 2], [2, 3], [3, 4], [0, 5], [5, 6], [6, 7], [7, 8], [0, 9], [9, 10], [10, 11], [11, 12], [0, 13], [13, 14], [14, 15], [15, 16], [0, 17], [17, 18], [18, 19], [19, 20]];
  const TREE = [[1, 0], [1, 2], [2, 3], [3, 4], [1, 5], [5, 6], [6, 7], [1, 8], [8, 9], [9, 10], [1, 11], [11, 12], [12, 13], [0, 14], [14, 16], [0, 15], [15, 17]];
  const SWAP = [0, 1, 5, 6, 7, 2, 3, 4, 11, 12, 13, 8, 9, 10, 15, 14, 17, 16];
  const HANDS = [["rhand", 4, 3], ["lhand", 7, 6]];       // key, wrist, elbow
  const HEAD_JOINTS = [0, 14, 15, 16, 17];                // nose, eyes, ears
  const LEG_JOINTS = [9, 10, 12, 13];                     // knees, ankles

  const clone = o => JSON.parse(JSON.stringify(o));
  const emptyPerson = () => ({ body: Array(18).fill(null), lhand: null, rhand: null, face: [] });
  const point = v => (Array.isArray(v) && isFinite(v[0]) && isFinite(v[1]) && v[0] !== null && v[1] !== null) ? [+v[0], +v[1]] : null;
  const points = (v, n) => Array.from({ length: n }, (_, i) => point(Array.isArray(v) ? v[i] : null));
  function normPerson(p) {
    p = p || {};
    const o = emptyPerson();
    o.body = points(p.body, 18);
    for (const k of ["lhand", "rhand"]) { const q = Array.isArray(p[k]) ? points(p[k], 21) : null; o[k] = q && q.some(Boolean) ? q : null; }
    o.face = (Array.isArray(p.face) ? p.face : []).map(point).filter(Boolean).slice(0, 80);
    return o;
  }
  function normDoc(d, w, h) {
    d = d || {};
    const keys = Array.isArray(d.keys) ? d.keys : [{ sec: 0, people: d.people || [] }];
    const out = keys.map(k => ({ sec: Math.max(0, +k.sec || 0), people: (k.people || []).slice(0, 8).map(normPerson) })).sort((a, b) => a.sec - b.sec).slice(0, 40);
    return { w: +d.w || w || 768, h: +d.h || h || 768, keys: out.length ? out : [{ sec: 0, people: [] }] };
  }

  const allPoints = p => [...p.body, ...(p.lhand || []), ...(p.rhand || []), ...p.face].filter(Boolean);
  const hasContent = p => allPoints(p).length > 0;
  const docHasContent = d => !!d && Array.isArray(d.keys) && d.keys.some(k => k.people.some(hasContent));
  function bbox(p) {
    const q = allPoints(p); if (!q.length) return null;
    const xs = q.map(a => a[0]), ys = q.map(a => a[1]);
    const x = Math.min(...xs), y = Math.min(...ys);
    return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
  }

  /* ---------------------------------------------------------------- transforms (all mutate the person) */
  function mapPoints(p, f) {
    const g = q => (q ? f(q) : null);
    p.body = p.body.map(g);
    for (const k of ["lhand", "rhand"]) if (p[k]) p[k] = p[k].map(g);
    p.face = p.face.map(f);
    return p;
  }
  const translate = (p, dx, dy) => mapPoints(p, q => [q[0] + dx, q[1] + dy]);
  const scaleAbout = (p, f, cx, cy) => mapPoints(p, q => [cx + (q[0] - cx) * f, cy + (q[1] - cy) * f]);
  function rotateAbout(p, a, cx, cy) {
    const c = Math.cos(a), s = Math.sin(a);
    return mapPoints(p, q => [cx + (q[0] - cx) * c - (q[1] - cy) * s, cy + (q[0] - cx) * s + (q[1] - cy) * c]);
  }
  function fitInto(doc, w, h) {            // same rule as the server: uniform scale, centred
    const s = Math.min(w / doc.w, h / doc.h), ox = (w - doc.w * s) / 2, oy = (h - doc.h * s) / 2;
    const d = clone(doc);
    for (const k of d.keys) k.people.forEach(p => mapPoints(p, q => [q[0] * s + ox, q[1] * s + oy]));
    d.w = w; d.h = h;
    return d;
  }
  /** box around every point of every keyframe, null for an empty pose */
  function docBounds(doc) {
    const q = doc.keys.flatMap(k => k.people.flatMap(allPoints)); if (!q.length) return null;
    const xs = q.map(a => a[0]), ys = q.map(a => a[1]), x = Math.min(...xs), y = Math.min(...ys);
    return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
  }
  const outside = doc => doc.keys.reduce((n, k) => n + k.people.flatMap(allPoints).filter(q => q[0] < 0 || q[1] < 0 || q[0] > doc.w || q[1] > doc.h).length, 0);
  /** scale and centre all keyframes together so the whole movement fills the canvas up to `margin` (mutates the doc) */
  function fitFigures(doc, margin = 0.06) {
    const b = docBounds(doc); if (!b || (b.w < 1e-6 && b.h < 1e-6)) return doc;
    const f = Math.min(b.w > 1e-6 ? doc.w * (1 - 2 * margin) / b.w : Infinity, b.h > 1e-6 ? doc.h * (1 - 2 * margin) / b.h : Infinity);
    const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
    for (const k of doc.keys) k.people.forEach(p => mapPoints(p, q => [doc.w / 2 + (q[0] - cx) * f, doc.h / 2 + (q[1] - cy) * f]));
    return doc;
  }
  function mirror(p) {
    const b = bbox(p); if (!b) return p;
    const cx = b.x + b.w / 2;
    mapPoints(p, q => [2 * cx - q[0], q[1]]);
    p.body = SWAP.map(i => p.body[i]);
    [p.lhand, p.rhand] = [p.rhand, p.lhand];
    return p;
  }
  function subtree(j) {
    const out = new Set([j]);
    for (const [a, b] of TREE) if (out.has(a)) out.add(b);
    return out;
  }
  /** move body joint j to (x,y). mode "chain": its limb comes along; "rotate": swing around the parent, bone length fixed;
      "single": only this joint. Hands follow their wrist, the face follows the nose. */
  function moveJoint(p, j, x, y, mode) {
    const from = p.body[j];
    if (!from) { p.body[j] = [x, y]; return p; }
    if (j === 1 && mode !== "single") return translate(p, x - from[0], y - from[1]);
    const parent = (TREE.find(e => e[1] === j) || [])[0];
    const set = mode === "single" ? new Set([j]) : subtree(j);
    let move;
    if (mode === "rotate" && parent !== undefined && p.body[parent]) {
      const o = p.body[parent];
      const a = Math.atan2(y - o[1], x - o[0]) - Math.atan2(from[1] - o[1], from[0] - o[0]), c = Math.cos(a), s = Math.sin(a);
      move = q => [o[0] + (q[0] - o[0]) * c - (q[1] - o[1]) * s, o[1] + (q[0] - o[0]) * s + (q[1] - o[1]) * c];
    } else { const dx = x - from[0], dy = y - from[1]; move = q => [q[0] + dx, q[1] + dy]; }
    for (const i of set) if (p.body[i]) p.body[i] = move(p.body[i]);
    for (const [k, wrist] of HANDS) if (p[k] && set.has(wrist)) p[k] = p[k].map(q => (q ? move(q) : null));
    if (set.has(0)) p.face = p.face.map(move);
    return p;
  }
  /** hand point i: 0 moves the whole hand, others drag the rest of their finger along */
  function moveHandPoint(p, key, i, x, y, mode) {
    const h = p[key]; if (!h || !h[i]) return p;
    const dx = x - h[i][0], dy = y - h[i][1];
    const set = i === 0 ? h.map((_, n) => n) : mode === "single" ? [i] : Array.from({ length: 4 - ((i - 1) % 4) }, (_, n) => i + n);
    for (const n of set) if (h[n]) h[n] = [h[n][0] + dx, h[n][1] + dy];
    return p;
  }

  /* ---------------------------------------------------------------- hands */
  function makeHand(p, key, shape) {
    const [, wrist, elbow] = HANDS.find(h => h[0] === key);
    if (shape === "none" || !p.body[wrist]) { p[key] = null; return p; }
    const w = p.body[wrist], e = p.body[elbow] || [w[0], w[1] - 40];
    const fore = Math.hypot(w[0] - e[0], w[1] - e[1]) || 40, size = fore * 0.62;
    const dir = Math.atan2(w[1] - e[1], w[0] - e[0]), side = key === "rhand" ? 1 : -1;
    const spread = shape === "open" ? [-52, -17, 0, 15, 31] : shape === "point" ? [-30, -6, 8, 18, 28] : [-34, -12, 0, 11, 22];
    const out = [w.slice()];
    for (let f = 0; f < 5; f++) {
      const a = dir + side * spread[f] * Math.PI / 180;
      const curled = shape === "fist" || (shape === "point" && f !== 1);
      let r = (f === 0 ? 0.2 : 0.46), x = w[0] + Math.cos(a) * size * r, y = w[1] + Math.sin(a) * size * r, ang = a;
      out.push([x, y]);
      const seg = f === 0 ? [0.2, 0.17, 0.15] : [0.23, 0.17, 0.14].map(v => v * (f === 4 ? 0.8 : 1));
      for (let s = 0; s < 3; s++) {
        if (curled) ang -= side * (f === 0 ? -0.35 : 0.2) + (f === 0 ? 0 : side * 0.85 * (s + 1) * 0.6);
        x += Math.cos(ang) * size * seg[s] * (curled ? 0.75 : 1); y += Math.sin(ang) * size * seg[s] * (curled ? 0.75 : 1);
        out.push([x, y]);
      }
    }
    p[key] = out;
    return p;
  }

  /* ---------------------------------------------------------------- presets (figure height = 1, x = 0 is the middle) */
  const BASE = [[0, .09], [0, .19], [-.11, .19], [-.135, .35], [-.15, .50], [.11, .19], [.135, .35], [.15, .50],
    [-.065, .50], [-.07, .72], [-.075, .95], [.065, .50], [.07, .72], [.075, .95], [-.022, .072], [.022, .072], [-.05, .083], [.05, .083]];
  const PRESETS = {
    stand: {},
    tpose: { 3: [-.27, .19], 4: [-.42, .19], 6: [.27, .19], 7: [.42, .19] },
    arms_up: { 3: [-.19, .06], 4: [-.24, -.08], 6: [.19, .06], 7: [.24, -.08] },
    hips: { 3: [-.23, .33], 4: [-.085, .46], 6: [.23, .33], 7: [.085, .46] },
    wave: { 3: [-.25, .19], 4: [-.27, .03] },
    point: { 6: [.27, .21], 7: [.42, .20] },
    walk: { 3: [-.17, .34], 4: [-.2, .47], 6: [.12, .35], 7: [.07, .48], 9: [-.13, .71], 10: [-.2, .93], 12: [.1, .71], 13: [.17, .9] },
    run: { 3: [-.22, .29], 4: [-.12, .17], 6: [.2, .32], 7: [.31, .24], 9: [-.2, .64], 10: [-.35, .76], 12: [.16, .69], 13: [.12, .93] },
    sit: { 0: [0, .24], 1: [0, .34], 2: [-.11, .34], 3: [-.15, .49], 4: [-.09, .62], 5: [.11, .34], 6: [.15, .49], 7: [.09, .62], 8: [-.075, .64], 9: [-.15, .68], 10: [-.15, .93], 11: [.075, .64], 12: [.15, .68], 13: [.15, .93], 14: [-.022, .222], 15: [.022, .222], 16: [-.05, .233], 17: [.05, .233] },
    kneel: { 0: [0, .23], 1: [0, .33], 2: [-.11, .33], 3: [-.19, .45], 4: [-.12, .58], 5: [.11, .33], 6: [.18, .47], 7: [.16, .62], 8: [-.065, .63], 9: [-.2, .7], 10: [-.2, .94], 11: [.065, .63], 12: [.09, .92], 13: [.28, .94], 14: [-.022, .212], 15: [.022, .212], 16: [-.05, .223], 17: [.05, .223] },
    jump: { 3: [-.23, .09], 4: [-.33, -.03], 6: [.23, .09], 7: [.33, -.03], 9: [-.17, .67], 10: [-.14, .83], 12: [.17, .67], 13: [.14, .83] },
    back: { 0: null, 14: null, 15: null },
  };
  function preset(name, w, h, cx) {
    const over = PRESETS[name] || {};
    const body = BASE.map((q, i) => (i in over ? over[i] : q));
    if (name === "back") { body.forEach((q, i) => { if (q) body[i] = [-q[0], q[1]]; }); }
    const size = Math.min(h * 0.82, w / 0.62);
    const x = cx === undefined ? w / 2 : cx, y = (h - size) / 2 + size * 0.03;
    return normPerson({ body: body.map(q => (q ? [x + q[0] * size, y + q[1] * size] : null)) });
  }

  /* ---------------------------------------------------------------- interpolation (mirrors pose.py) */
  const lerp = (a, b, t) => (!a || !b) ? (t < 0.5 ? a : b) : [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
  function mixBody(a, b, t) {
    const out = a.map((q, i) => lerp(q, b[i], t));
    for (const [p, c] of TREE) {
      if (!(a[p] && b[p] && a[c] && b[c] && out[p])) continue;
      const ax = a[c][0] - a[p][0], ay = a[c][1] - a[p][1], bx = b[c][0] - b[p][0], by = b[c][1] - b[p][1];
      const la = Math.hypot(ax, ay), lb = Math.hypot(bx, by), a0 = Math.atan2(ay, ax), a1 = Math.atan2(by, bx);
      const tau = 2 * Math.PI, d = (((a1 - a0 + Math.PI) % tau) + tau) % tau - Math.PI;
      const ang = a0 + d * t, len = la + (lb - la) * t;
      out[c] = [out[p][0] + Math.cos(ang) * len, out[p][1] + Math.sin(ang) * len];
    }
    return out;
  }
  function mixAttached(a, b, t, ra, rb, root) {
    if (!a || !b || a.length !== b.length) {
      const [pick, base] = t < 0.5 ? [a, ra] : [b, rb];
      if (!pick) return null;
      if (!(base && root)) return pick;
      return pick.map(q => (q ? [q[0] + root[0] - base[0], q[1] + root[1] - base[1]] : null));
    }
    if (!(ra && rb && root)) return a.map((x, i) => lerp(x, b[i], t));
    return a.map((x, i) => {
      const y = b[i];
      if (!x || !y) { const [q, base] = t < 0.5 ? [x, ra] : [y, rb]; return q ? [q[0] + root[0] - base[0], q[1] + root[1] - base[1]] : null; }
      const m = lerp([x[0] - ra[0], x[1] - ra[1]], [y[0] - rb[0], y[1] - rb[1]], t);
      return [m[0] + root[0], m[1] + root[1]];
    });
  }
  function mixPerson(a, b, t) {
    const body = mixBody(a.body, b.body, t);
    return {
      body, rhand: mixAttached(a.rhand, b.rhand, t, a.body[4], b.body[4], body[4]),
      lhand: mixAttached(a.lhand, b.lhand, t, a.body[7], b.body[7], body[7]),
      face: mixAttached(a.face.length ? a.face : null, b.face.length ? b.face : null, t, a.body[0], b.body[0], body[0]) || [],
    };
  }
  function peopleAt(doc, sec, ease = true) {
    const keys = doc.keys;
    if (sec <= keys[0].sec) return keys[0].people;
    if (sec >= keys[keys.length - 1].sec) return keys[keys.length - 1].people;
    const i = keys.findIndex((k, n) => n > 0 && k.sec >= sec), a = keys[i - 1], b = keys[i];
    let t = (sec - a.sec) / Math.max(b.sec - a.sec, 1e-9);
    if (ease) t = t * t * (3 - 2 * t);
    const out = [];
    for (let k = 0; k < Math.max(a.people.length, b.people.length); k++) {
      if (k < a.people.length && k < b.people.length) out.push(mixPerson(a.people[k], b.people[k], t));
      else { const src = t < 0.5 ? a.people : b.people; if (k < src.length) out.push(src[k]); }
    }
    return out;
  }
  /** index of the keyframe at `sec` (within tol), else -1 */
  const keyAt = (doc, sec, tol = 0.021) => doc.keys.findIndex(k => Math.abs(k.sec - sec) <= tol);
  /** make sure there is a keyframe at `sec` (copy of the interpolated pose) and return its index */
  function ensureKey(doc, sec) {
    let i = keyAt(doc, sec);
    if (i >= 0) return i;
    const k = { sec: Math.round(sec * 1000) / 1000, people: clone(peopleAt(doc, sec)) };
    doc.keys.push(k); doc.keys.sort((a, b) => a.sec - b.sec);
    return doc.keys.indexOf(k);
  }

  /* ---------------------------------------------------------------- OpenPose JSON */
  function toOpenPose(people, w, h) {
    const flat = (pts, n) => { const out = []; for (let i = 0; i < n; i++) { const q = pts && pts[i]; out.push(q ? +q[0].toFixed(2) : 0, q ? +q[1].toFixed(2) : 0, q ? 1 : 0); } return out; };
    return {
      canvas_width: w, canvas_height: h, people: people.map(p => ({
        pose_keypoints_2d: flat(p.body, 18), face_keypoints_2d: flat(p.face, p.face.length),
        hand_right_keypoints_2d: p.rhand ? flat(p.rhand, 21) : [], hand_left_keypoints_2d: p.lhand ? flat(p.lhand, 21) : [],
      }))
    };
  }
  /** accepts our own document, an OpenPose frame, or a list of frames (becomes keyframes at `step` seconds) */
  function fromJson(j, step = 1) {
    if (j && Array.isArray(j.keys)) return normDoc(j);
    const frames = Array.isArray(j) ? j : [j];
    const first = frames[0] || {};
    if (!Array.isArray(first.people)) return null;
    if (first.people.length && first.people[0].body) return normDoc(first);
    let w = +first.canvas_width || 0, h = +first.canvas_height || 0;
    const rows = frames.slice(0, 40).map(f => (f.people || []).map(p => {
      const read = (flat, n) => Array.from({ length: n }, (_, i) => (flat && flat.length >= 3 * i + 3 && flat[3 * i + 2] > 0.3 && (flat[3 * i] || flat[3 * i + 1])) ? [flat[3 * i], flat[3 * i + 1]] : null);
      return normPerson({ body: read(p.pose_keypoints_2d, 18), rhand: read(p.hand_right_keypoints_2d, 21), lhand: read(p.hand_left_keypoints_2d, 21), face: read(p.face_keypoints_2d, 68) });
    }));
    const pts = rows.flat().flatMap(allPoints);
    if (!pts.length) return null;
    const mx = Math.max(...pts.map(q => q[0])), my = Math.max(...pts.map(q => q[1]));
    if (mx <= 1.5 && my <= 1.5) { w = w || 768; h = h || 768; rows.flat().forEach(p => mapPoints(p, q => [q[0] * w, q[1] * h])); }
    else { w = w || Math.ceil(mx * 1.1); h = h || Math.ceil(my * 1.1); }
    return { w, h, keys: rows.map((people, i) => ({ sec: i * step, people })) };
  }

  /* ---------------------------------------------------------------- drawing on a 2d context (looks like pose.render) */
  const rgb = (c, f = 1) => `rgb(${Math.floor(c[0] * f)},${Math.floor(c[1] * f)},${Math.floor(c[2] * f)})`;
  /** people in canvas coordinates cw x ch, drawn into the rectangle (ox, oy, scale).
      opts.head === false leaves out nose, eyes, ears and face dots (the neck stays), opts.legs === false knees and
      ankles, like pose.render */
  function draw(g, people, cw, ch, ox, oy, scale, opts = {}) {
    const unit = Math.max(0.5, Math.min(cw, ch) / 512) * scale, stick = 4 * unit, rad = 4 * unit;
    const tr = q => [ox + q[0] * scale, oy + q[1] * scale];
    const dot = (q, r, c) => { g.beginPath(); g.arc(q[0], q[1], r, 0, 7); g.fillStyle = c; g.fill(); };
    const noHead = opts.head === false, shown = j => !(noHead && HEAD_JOINTS.includes(j)) && !(opts.legs === false && LEG_JOINTS.includes(j));
    for (const p of people) LIMBS.forEach(([a, b], i) => {
      if (!p.body[a] || !p.body[b] || !shown(a) || !shown(b)) return;
      const A = tr(p.body[a]), B = tr(p.body[b]), len = Math.hypot(A[0] - B[0], A[1] - B[1]);
      if (len < 1) return;
      g.beginPath(); g.ellipse((A[0] + B[0]) / 2, (A[1] + B[1]) / 2, len / 2, stick, Math.atan2(A[1] - B[1], A[0] - B[0]), 0, 7);
      g.fillStyle = rgb(COLORS[i], 0.6); g.fill();
    });
    for (const p of people) {
      p.body.forEach((q, i) => { if (q && shown(i)) dot(tr(q), rad, rgb(COLORS[i])); });
      if (opts.hands !== false) for (const [k] of HANDS) {
        if (!p[k]) continue;
        HAND_EDGES.forEach(([a, b], i) => {
          if (!p[k][a] || !p[k][b]) return;
          const A = tr(p[k][a]), B = tr(p[k][b]);
          g.strokeStyle = `hsl(${i * 18},100%,50%)`; g.lineWidth = Math.max(1, 2 * unit); g.beginPath(); g.moveTo(A[0], A[1]); g.lineTo(B[0], B[1]); g.stroke();
        });
        p[k].forEach(q => { if (q) dot(tr(q), 2.5 * unit, "rgb(0,0,255)"); });
      }
      if (opts.face !== false && !noHead) p.face.forEach(q => dot(tr(q), Math.max(0.7, 1.8 * unit), "#fff"));
    }
  }

  return { JOINTS, LIMBS, COLORS, HAND_EDGES, TREE, HANDS, PRESETS, clone, emptyPerson, normPerson, normDoc, allPoints, hasContent, docHasContent, bbox,
    mapPoints, translate, scaleAbout, rotateAbout, fitInto, docBounds, outside, fitFigures, mirror, subtree, moveJoint, moveHandPoint, makeHand, preset, mixPerson, peopleAt, keyAt, ensureKey, toOpenPose, fromJson, draw };
})();
if (typeof module !== "undefined") module.exports = PoseModel;
