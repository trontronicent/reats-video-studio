/* Beat grid maths (mirror of beat_grid.py). A grid maps beat numbers to seconds with anchors {beat, t, lock}: linear
   between anchors, the nearest section's tempo outside them (a one-anchor grid carries `bpm`). Beat 0 is a downbeat;
   `meter` lists where bars of `num` beats start. Every edit returns a new grid (or null when it is not possible), so the
   callers can preview and undo. Pure: no DOM. */
const EdGrid = (() => {
  const DIVS = ["bar", "1/2", "1/4", "1/8", "1/16", "1/4T", "1/8T"];
  const STEP = { "1/2": 2, "1/4": 1, "1/8": 0.5, "1/16": 0.25, "1/4T": 2 / 3, "1/8T": 1 / 3 };   // in beats; bar = num
  const clone = g => JSON.parse(JSON.stringify(g));
  const anchors = g => (g && g.anchors ? [...g.anchors].sort((a, b) => a.beat - b.beat) : []);
  const meter = g => (g && g.meter && g.meter.length ? [...g.meter].sort((a, b) => a.beat - b.beat) : [{ beat: 0, num: 4 }]);

  function legacy(bpm, offset) {
    if (!(bpm > 20) || offset == null) return null;
    return { anchors: [{ beat: 0, t: +offset, lock: false }], bpm: +bpm, meter: [{ beat: 0, num: 4 }], source: "legacy" };
  }

  /** seconds per beat of section i (anchor i .. i+1) */
  function spb(g, i) {
    const A = anchors(g);
    if (A.length < 2) return 60 / (g.bpm || 120);
    i = Math.max(0, Math.min(A.length - 2, i || 0));
    return (A[i + 1].t - A[i].t) / (A[i + 1].beat - A[i].beat);
  }
  /** section index a beat number falls in (0 .. anchors-2; ends extrapolate the outer sections) */
  function sectionAt(g, beat) {
    const A = anchors(g);
    let i = 0;
    while (i < A.length - 2 && beat > A[i + 1].beat) i++;
    return i;
  }
  function timeOf(g, beat) {
    const A = anchors(g);
    if (!A.length) return null;
    if (A.length === 1) return A[0].t + (beat - A[0].beat) * spb(g);
    const i = sectionAt(g, beat), a = A[i], b = A[i + 1];
    return a.t + (beat - a.beat) * (b.t - a.t) / (b.beat - a.beat);
  }
  function beatOf(g, t) {
    const A = anchors(g);
    if (!A.length) return null;
    if (A.length === 1) return A[0].beat + (t - A[0].t) / spb(g);
    let i = 0;
    while (i < A.length - 2 && t > A[i + 1].t) i++;
    const a = A[i], b = A[i + 1];
    return a.beat + (t - a.t) * (b.beat - a.beat) / (b.t - a.t);
  }
  const bpmAt = (g, beat) => 60 / spb(g, sectionAt(g, beat));
  function meanBpm(g) {
    const A = anchors(g);
    return A.length < 2 ? g.bpm : 60 * (A[A.length - 1].beat - A[0].beat) / (A[A.length - 1].t - A[0].t);
  }
  /** the same grid moved by dt seconds (a song placed on the timeline) */
  function shift(g, dt) {
    const o = clone(g);
    o.anchors.forEach(a => { a.t += dt; });
    return o;
  }

  // ---------------------------------------------------------------- bars
  /** {bar, beat, num, start}: 1-based bar and beat-in-bar of an integer beat; `start` is the bar's first beat */
  function barBeat(g, beat) {
    const ms = meter(g), b = Math.floor(beat);
    const barsTo = b => {                                  // bars from meter[0].beat up to beat b (b inside its section)
      let n = 0, i = 0;
      for (; i < ms.length - 1 && b >= ms[i + 1].beat; i++) n += Math.ceil((ms[i + 1].beat - ms[i].beat) / ms[i].num);
      const m = ms[i], k = Math.floor((b - m.beat) / m.num);
      return { n: n + k, m, start: m.beat + k * m.num };
    };
    const at = barsTo(b), zero = barsTo(0).n;
    return { bar: at.n - zero + 1, beat: b - at.start + 1, num: at.m.num, start: at.start };
  }
  const isBarStart = (g, beat) => barBeat(g, beat).beat === 1;
  function label(g, t) {
    const b = beatOf(g, t), bb = barBeat(g, b);
    return `${bb.bar}.${bb.beat}`;
  }

  /** bar starts (beat numbers) from the bar containing beat b0 up to b1: [{beat, num, bar}] */
  function bars(g, b0, b1, cap) {
    const out = [];
    let bb = barBeat(g, Math.floor(b0)), s = bb.start;
    while (s <= b1 && out.length < (cap || 20000)) {
      const cur = barBeat(g, s);
      out.push({ beat: cur.start, num: cur.num, bar: cur.bar });
      s = cur.start + cur.num;
    }
    return out;
  }

  /** grid points in [t0, t1] seconds at a snap resolution: [{t, beat, lvl}] with lvl 0 phrase (every 4th bar),
      1 bar, 2 beat, 3 subdivision */
  function points(g, t0, t1, div, cap) {
    if (!g || !anchors(g).length || !(t1 > t0)) return [];
    const b0 = beatOf(g, t0), b1 = beatOf(g, t1), out = [];
    for (const bar of bars(g, b0 - 1, b1 + 1, cap)) {
      const step = div === "bar" ? bar.num : div === "phrase" ? bar.num * 4 : STEP[div] || 1;
      if (div === "phrase" && (bar.bar - 1) % 4) continue;
      for (let k = 0; ; k++) {
        const beat = bar.beat + k * step;
        if (k && beat >= bar.beat + bar.num - 1e-9) break;
        const t = timeOf(g, beat);
        if (t < t0 - 1e-9 || t > t1 + 1e-9) continue;
        const whole = Math.abs(beat - Math.round(beat)) < 1e-9;
        const lvl = k === 0 ? ((bar.bar - 1) % 4 === 0 ? 0 : 1) : whole ? 2 : 3;
        out.push({ t, beat, lvl });
        if (out.length >= (cap || 20000)) return out;
      }
    }
    return out;
  }

  /** ruler lines: the finest level whose spacing is at least minSec seconds (around t0) */
  function lines(g, t0, t1, minSec) {
    if (!g || !anchors(g).length) return [];
    const s = spb(g, sectionAt(g, beatOf(g, t0))), num = barBeat(g, beatOf(g, t0)).num;
    const div = s / 4 >= minSec ? "1/16" : s / 2 >= minSec ? "1/8" : s >= minSec ? "1/4" : s * num >= minSec ? "bar"
      : s * num * 4 >= minSec ? "phrase" : null;
    return div ? points(g, t0, t1, div) : [];
  }

  /** tempo and meter changes for ruler flags: [{t, text}] (first section included) */
  function flags(g) {
    const A = anchors(g), out = [];
    let last = null;
    for (let i = 0; i < Math.max(1, A.length - 1); i++) {
      const bpm = 60 / spb(g, i);
      if (last === null || Math.abs(bpm - last) / last > 0.005) out.push({ t: A[i].t, text: bpm.toFixed(1), kind: "bpm" });
      last = bpm;
    }
    meter(g).forEach((m, i) => { if (i || m.num !== 4) out.push({ t: timeOf(g, m.beat), text: `${m.num}/4`, kind: "meter" }); });
    return out;
  }

  // ---------------------------------------------------------------- edits (return a new grid or null)
  function valid(g) {
    const A = anchors(g);
    if (!A.length) return false;
    for (let i = 1; i < A.length; i++) {
      if (A[i].beat <= A[i - 1].beat || A[i].t <= A[i - 1].t) return false;
      const bpm = 60 * (A[i].beat - A[i - 1].beat) / (A[i].t - A[i - 1].t);
      if (bpm < 20 || bpm > 400) return false;
    }
    if (A.length === 1 && !(g.bpm >= 20 && g.bpm <= 400)) return false;
    return true;
  }
  const done = g => { g.anchors.sort((a, b) => a.beat - b.beat); g.source = "edited"; return valid(g) ? g : null; };

  /** set (or move) the anchor of the beat nearest to t onto t; manual anchors are locked */
  function addAnchor(g, t) {
    const o = clone(g), beat = Math.round(beatOf(g, t)), a = o.anchors.find(x => x.beat === beat);
    if (a) { a.t = t; a.lock = true; }
    else {
      if (o.anchors.length === 1) o.bpm = 60 / spb(g);
      o.anchors.push({ beat, t, lock: true });
    }
    return done(o);
  }
  function moveAnchor(g, beat, t) {
    const o = clone(g), a = o.anchors.find(x => x.beat === beat);
    if (!a) return null;
    a.t = t; a.lock = true;
    return done(o);
  }
  function removeAnchor(g, beat) {
    const o = clone(g);
    if (o.anchors.length < 2) return null;
    if (o.anchors.length === 2) o.bpm = 60 / spb(g);
    o.anchors = o.anchors.filter(x => x.beat !== beat);
    return done(o);
  }
  function toggleLock(g, beat) {
    const o = clone(g), a = o.anchors.find(x => x.beat === beat);
    if (!a) return null;
    a.lock = !a.lock;
    return done(o);
  }
  /** beats after `beat` get the next number: the section around it holds one beat more (or fewer) */
  function renumber(g, after, d) {
    const o = clone(g);
    o.anchors.forEach(a => { if (a.beat > after) a.beat += d; });
    (o.meter || []).forEach((m, i) => { if (i && m.beat > after) m.beat += d; });
    return done(o);
  }
  const insertBeat = (g, beat) => renumber(g, Math.floor(beat), 1);
  function removeBeat(g, beat) {
    const b = Math.floor(beat), A = anchors(g);
    if (A.some(a => a.beat === b + 1) && A.some(a => a.beat === b)) return null;      // two anchors would collide
    return renumber(g, b, -1);
  }
  /** make an integer beat the first beat of its bar */
  function setDownbeat(g, beat) {
    const b = Math.round(beat), bb = barBeat(g, b), d = bb.beat - 1;
    if (!d) return clone(g);
    const o = clone(g);
    o.meter = meter(g);
    const mi = o.meter.findIndex((m, i) => m.beat <= b && (i === o.meter.length - 1 || o.meter[i + 1].beat > b));
    if (mi <= 0) {                                         // first meter section: renumber so beat 0 stays a downbeat
      o.anchors.forEach(a => { a.beat -= d; });
      o.meter.forEach((m, i) => { if (i) m.beat -= d; });
    } else {
      o.meter[mi].beat += d;
      if (o.meter[mi].beat <= o.meter[mi - 1].beat) return null;
    }
    return done(o);
  }
  /** bars of `num` beats from the bar containing beat on (until the next meter change) */
  function setMeter(g, beat, num) {
    if (!(num >= 1 && num <= 16)) return null;
    const o = clone(g), start = barBeat(g, Math.round(beat)).start;
    o.meter = meter(g).filter(m => m.beat !== start);
    o.meter.push({ beat: start, num });
    o.meter.sort((a, b) => a.beat - b.beat);
    if (o.meter[0].beat > Math.min(0, anchors(g)[0].beat)) o.meter.unshift({ beat: Math.min(0, anchors(g)[0].beat), num: 4 });
    return done(o);
  }
  /** tempo of section i: its end anchor (and everything after, keeping its timing) moves */
  function setSectionBpm(g, i, bpm) {
    if (!(bpm >= 20 && bpm <= 400)) return null;
    const o = clone(g);
    o.anchors.sort((a, b) => a.beat - b.beat);
    if (o.anchors.length < 2) { o.bpm = bpm; return done(o); }
    i = Math.max(0, Math.min(o.anchors.length - 2, i));
    const a = o.anchors[i], b = o.anchors[i + 1], dt = a.t + (b.beat - a.beat) * 60 / bpm - b.t;
    for (let k = i + 1; k < o.anchors.length; k++) o.anchors[k].t += dt;
    return done(o);
  }
  /** double (f=2) or halve (f=0.5) the tempo of section i: its beat count changes, times stay */
  function scaleSection(g, i, f) {
    const o = clone(g);
    o.anchors.sort((a, b) => a.beat - b.beat);
    if (o.anchors.length < 2) { o.bpm = (o.bpm || 120) * f; return done(o); }
    i = Math.max(0, Math.min(o.anchors.length - 2, i));
    const a = o.anchors[i], b = o.anchors[i + 1], n = b.beat - a.beat, nn = Math.max(1, Math.round(n * f)), d = nn - n;
    if (!d) return null;
    const after = b.beat - 1;
    o.anchors.forEach(x => { if (x.beat > after) x.beat += d; });
    (o.meter || []).forEach((m, k) => { if (k && m.beat > after) m.beat += d; });
    return done(o);
  }
  /** collapse a multi-anchor grid to a single constant tempo taken from the section at `beat`, keeping phase there */
  function makeConstant(g, beat) {
    const A = anchors(g);
    if (A.length <= 2) return null;
    const bRef = Math.round(beat == null ? A[0].beat : beat);
    const s = spb(g, sectionAt(g, bRef)), tRef = timeOf(g, bRef);
    let b0 = A[0].beat, b1 = A[A.length - 1].beat;
    if (tRef + (b0 - bRef) * s < 0) b0 = Math.ceil(bRef - tRef / s);
    if (b1 <= b0) b1 = b0 + 4;
    const o = clone(g);
    delete o.warn;
    delete o.bpm;
    o.anchors = [
      { beat: b0, t: +(tRef + (b0 - bRef) * s).toFixed(4), lock: false },
      { beat: b1, t: +(tRef + (b1 - bRef) * s).toFixed(4), lock: false },
    ];
    return done(o);
  }
  /** next (dir > 0) or previous (dir < 0) grid point in frames from frame f */
  function stepPoint(g, F, f, dir, div) {
    if (!g || !anchors(g).length) return null;
    const t = f / F, s = spb(g, sectionAt(g, beatOf(g, t))) * (div === "bar" ? 16 : 6);
    const ps = points(g, Math.max(0, t - s), t + s, div || "1/4").map(p => Math.round(p.t * F));
    const uniq = [...new Set(ps)].sort((a, b) => a - b);
    return dir > 0 ? (uniq.find(x => x > f) ?? null) : (uniq.slice().reverse().find(x => x < f) ?? null);
  }
  /** tempo from taps (seconds): median interval of the last taps, null below 4 taps */
  function tapBpm(taps) {
    if (taps.length < 4) return null;
    const d = [];
    for (let i = 1; i < taps.length; i++) d.push(taps[i] - taps[i - 1]);
    d.sort((a, b) => a - b);
    const m = d[Math.floor(d.length / 2)];
    return m > 0 ? 60 / m : null;
  }

  // ---------------------------------------------------------------- timeline helpers (frames)
  /** snap targets in frames for [0, endF] at a resolution */
  function snapFrames(g, F, endF, div) {
    if (!g) return [];
    const out = new Set();
    for (const p of points(g, 0, endF / F, div || "1/4", 40000)) out.add(Math.round(p.t * F));
    return [...out].sort((a, b) => a - b);
  }
  /** nearest grid point (frames) to frame f at a resolution */
  function nearest(g, F, f, div) {
    const t = f / F, s = spb(g, sectionAt(g, beatOf(g, t))) * (div === "bar" ? 16 : 4);
    const ps = points(g, Math.max(0, t - s), t + s, div || "1/4");
    if (!ps.length) return f;
    return Math.round(ps.reduce((a, p) => (Math.abs(p.t - t) < Math.abs(a.t - t) ? p : a)).t * F);
  }

  return { DIVS, STEP, legacy, anchors, meter, spb, sectionAt, timeOf, beatOf, bpmAt, meanBpm, shift, barBeat, isBarStart,
    label, bars, points, lines, flags, valid, addAnchor, moveAnchor, removeAnchor, toggleLock, insertBeat, removeBeat,
    setDownbeat, setMeter, setSectionBpm, scaleSection, makeConstant, stepPoint, tapBpm, snapFrames, nearest };
})();
if (typeof module !== "undefined") module.exports = EdGrid;
