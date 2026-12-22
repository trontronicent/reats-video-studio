// Editor timeline model (static/editor_model.js).  Run:  node --test tests/editor_model.test.cjs
const test = require("node:test");
const assert = require("node:assert");
const M = require("../static/editor_model.js");

const proj = () => ({
  settings: { fps: 24, w: 320, h: 240 },
  tracks: [{ id: "v1", kind: "video" }, { id: "a1", kind: "audio" }],
  clips: [], markers: [],
});
const len = a => (a.type === "image" ? Infinity : 100);

test("video with sound becomes a linked pair; audio-only goes to an audio track", () => {
  const p = proj();
  const ids = M.addAsset(p, { type: "video", id: "v", len: 48, audio: true }, 0);
  assert.strictEqual(ids.length, 2);
  const [v, a] = ids.map(id => M.clipOf(p, id));
  assert.strictEqual(v.track, "v1"); assert.strictEqual(a.track, "a1");
  assert.ok(v.link && v.link === a.link);
  assert.strictEqual(a.asset.type, "video_audio");
  // second video at the same place opens a new track pair instead of overlapping
  M.addAsset(p, { type: "video", id: "v", len: 10, audio: true }, 5);
  assert.strictEqual(p.tracks.length, 4);
  assert.ok(!M.overlapsAny(p));
});

test("move keeps links together and refuses overlaps", () => {
  const p = proj();
  const [v] = M.addAsset(p, { type: "video", id: "v", len: 24, audio: true }, 0);
  const [w] = M.addAsset(p, { type: "image", id: "i", len: 24 }, 48);
  assert.ok(M.move(p, [v], 10));
  assert.deepStrictEqual(p.clips.filter(c => c.link).map(c => c.start), [10, 10]);
  assert.ok(!M.move(p, [v], 20));                 // would overlap the image at 48
  assert.strictEqual(M.clipOf(p, v).start, 10);
  assert.ok(!M.move(p, [v], -50));                // below 0
  assert.ok(M.move(p, [w], -10));
});

test("trim clamps to source length, neighbours and minimum length", () => {
  const p = proj();
  const [v] = M.addAsset(p, { type: "video", id: "v", len: 50, audio: true }, 10);
  assert.strictEqual(M.trim(p, v, "r", 80, len), 50);  // source has 100 frames
  assert.strictEqual(M.clipOf(p, v).src_out, 100);
  assert.strictEqual(M.trim(p, v, "l", -30, len), 0);  // src_in is 0 already
  assert.strictEqual(M.trim(p, v, "l", 500, len), 99); // down to 1 frame
  const c = M.clipOf(p, v);
  assert.deepStrictEqual([c.start, c.src_in, c.src_out], [109, 99, 100]);
  assert.ok(p.clips.every(x => x.src_in === 99));      // linked audio trimmed too
  const [im] = M.addAsset(p, { type: "image", id: "i", len: 24 }, 200);
  assert.strictEqual(M.trim(p, im, "l", -50, len), -50); // stills extend freely
  assert.strictEqual(M.trim(p, im, "l", -500, len), -40); // ...up to the video clip ending at 110
  assert.strictEqual(M.clipOf(p, im).start, 110);
});

test("split at the playhead keeps pairs linked separately", () => {
  const p = proj();
  M.addAsset(p, { type: "video", id: "v", len: 48, audio: true }, 0);
  const made = M.split(p, [], 20);
  assert.strictEqual(made.length, 2);
  assert.strictEqual(p.clips.length, 4);
  const right = made.map(id => M.clipOf(p, id));
  assert.ok(right[0].link === right[1].link);
  assert.ok(right.every(c => c.start === 20 && c.src_in === 20 && c.src_out === 48));
  assert.ok(p.clips.filter(c => !made.includes(c.id)).every(c => c.src_out === 20));
  assert.deepStrictEqual(M.split(p, [], 20), []);   // on an edge: nothing
});

test("ripple delete closes the gap per track", () => {
  const p = proj();
  const [a] = M.addAsset(p, { type: "image", id: "i", len: 10 }, 0);
  const [b] = M.addAsset(p, { type: "image", id: "i", len: 10 }, 10);
  assert.ok(M.remove(p, [a], true));
  assert.strictEqual(M.clipOf(p, b).start, 0);
  assert.ok(M.remove(p, [b], false));
  assert.strictEqual(p.clips.length, 0);
});

test("ripple delete keeps linked picture and sound together", () => {
  const p = proj();
  const [im] = M.addAsset(p, { type: "image", id: "i", len: 10 }, 0);
  const pair = M.addAsset(p, { type: "video", id: "v", len: 20, audio: true }, 10);
  const music = { id: "m", track: "a1", asset: { type: "audio", id: "m" }, start: 40, src_in: 0, src_out: 30 };
  p.clips.push(music);
  assert.strictEqual(M.remove(M.clone(p), [im], true), true);
  const q = M.clone(p);
  M.remove(q, [im], true);
  assert.deepStrictEqual(pair.map(id => M.clipOf(q, id).start), [0, 0]);
  assert.strictEqual(M.clipOf(q, "m").start, 40);          // loose music stays where it is
  // the sound has no room to follow, or is locked: the clip goes, the gap stays, nothing drifts apart
  for (const spoil of [x => x.clips.push({ ...music, id: "n", start: 0, src_out: 10 }), x => { x.tracks[1].lock = true; }]) {
    const x = M.clone(p); spoil(x);
    assert.strictEqual(M.remove(x, [im], true), "gap");
    assert.ok(!M.clipOf(x, im));
    assert.deepStrictEqual(pair.map(id => M.clipOf(x, id).start), [10, 10]);
  }
});

test("ripple delete of several clips closes every gap once", () => {
  const p = proj();
  const ids = [0, 20, 40, 60].map(s => M.addAsset(p, { type: "video", id: "v", len: 20, audio: true }, s));
  assert.strictEqual(M.remove(p, [ids[0][0], ids[2][0]], true), true);
  assert.deepStrictEqual([...ids[1], ...ids[3]].map(id => M.clipOf(p, id).start), [0, 0, 20, 20]);
});

test("removing a track leaves linked clips on other tracks alone, locked tracks stay", () => {
  const p = proj();
  const [v] = M.addAsset(p, { type: "video", id: "v", len: 20, audio: true }, 0);
  M.addTrack(p, "audio");
  p.tracks.find(t => t.id === "a1").lock = true;
  assert.strictEqual(M.removeTrack(p, "a1"), false);
  assert.strictEqual(p.clips.length, 2);
  p.tracks.find(t => t.id === "a1").lock = false;
  assert.ok(M.removeTrack(p, "a1"));
  assert.deepStrictEqual(p.clips.map(c => [c.id, c.link]), [[v, undefined]]);
  assert.ok(!M.removeTrack(p, "a2"));                      // the last of its kind
});

test("a change of fps keeps touching clips touching and rescales every range", () => {
  for (const [from, to] of [[24, 25], [25, 24], [30, 24], [24, 60], [60, 16]]) {
    const p = proj(); p.settings.fps = from;
    let at = 3;
    for (let n = 0; n < 60; n++) {
      const l = 1 + (n * 7) % 23;
      p.clips.push({ id: "c" + n, track: "v1", asset: { type: "video", id: "v" }, start: at, src_in: n, src_out: n + l, fade_in: 2, fade_out: 0 });
      at += l;
    }
    p.range = [24, 48]; p.export_range = [48, 96]; p.markers = [{ t: 48 }];
    assert.ok(M.setFps(p, to));
    assert.ok(!M.overlapsAny(p), `${from} to ${to}`);
    const k = to / from, cs = M.clipsOn(p, "v1");
    if (k >= 1) cs.forEach((c, i) => assert.ok(!i || M.end(cs[i - 1]) === c.start, "no new gaps"));
    assert.ok(cs.every(c => M.dur(c) >= 1 && c.src_in >= 0));
    assert.deepStrictEqual([p.range, p.export_range, p.markers[0].t], [[24, 48], [48, 96], 48].map(x => (Array.isArray(x) ? x.map(v => Math.round(v * k)) : Math.round(x * k))));
  }
  const p = proj();
  assert.ok(!M.setFps(p, 24));
});

test("locked tracks are untouchable", () => {
  const p = proj();
  const [v] = M.addAsset(p, { type: "image", id: "i", len: 10 }, 0);
  p.tracks[0].lock = true;
  assert.ok(!M.move(p, [v], 5));
  assert.strictEqual(M.trim(p, v, "r", 5, len), 0);
  assert.ok(!M.remove(p, [v]));
  assert.deepStrictEqual(M.split(p, [], 5), []);
});

test("envelope and pan match the export maths", () => {
  const c = { src_in: 0, src_out: 48, gain_db: -6.0206, fade_in: 12, fade_out: 12 };
  assert.strictEqual(M.envAt(c, 0), 0);
  assert.ok(Math.abs(M.envAt(c, 24) - 0.5) < 1e-4);
  assert.ok(Math.abs(M.envAt(c, 42) - 0.25) < 1e-4);
  const [l, r] = M.panGains(0);
  assert.ok(Math.abs(l - 1) < 1e-9 && Math.abs(r - 1) < 1e-9);
  assert.ok(Math.abs(M.panGains(-1)[1]) < 1e-9);
});

test("snap picks the nearest target in tolerance", () => {
  assert.deepStrictEqual(M.snapTo(46, [0, 50, 44], 4), { f: 44, hit: 44 });
  assert.deepStrictEqual(M.snapTo(30, [0, 50], 4), { f: 30, hit: null });
});

test("transition at a linked cut also crossfades the sound; prune follows edits", () => {
  const p = proj();
  const [v1] = M.addAsset(p, { type: "video", id: "v", len: 48, audio: true }, 0);
  const [v2] = M.addAsset(p, { type: "video", id: "v", len: 48, audio: true }, 48);
  const id = M.addTransition(p, "v1", 48, "wipeleft", 12);
  assert.ok(id);
  assert.strictEqual(p.transitions.length, 2);
  const vx = p.transitions.find(x => x.track === "v1"), ax = p.transitions.find(x => x.track === "a1");
  assert.deepStrictEqual([vx.type, ax.type, ax.track, vx.link === ax.link], ["wipeleft", "crossfade", "a1", true]);
  M.setTransition(p, id, { dur: 20 });
  assert.deepStrictEqual(p.transitions.map(x => x.dur), [20, 20]);
  // what the track shows in the middle of the transition
  const w = M.at(p, "v1", 48);
  assert.strictEqual(w.x.id, id); assert.strictEqual(w.prog, 0.5);
  // moving the second pair away breaks the cut -> both transitions disappear on prune
  M.move(p, [v2], 5);
  assert.ok(M.prune(p));
  assert.strictEqual(p.transitions.length, 0);
});

test("split keeps a transition on the right piece; frozen frames are reported", () => {
  const p = proj();
  const [a] = M.addAsset(p, { type: "image", id: "i", len: 24 }, 0);
  M.addAsset(p, { type: "video", id: "v", len: 24 }, 24);   // video from source frame 0: nothing before its in-point
  const id = M.addTransition(p, "v1", 24, "fade", 10);
  M.split(p, [a], 10);
  M.prune(p);
  const x = M.transOf(p, id);
  assert.ok(x && x.a !== a && M.clipOf(p, x.a).start === 10);
  assert.strictEqual(M.frozen(p, x, len), 5);                // B needs 5 frames before src_in 0
  assert.ok(!M.addTransition(p, "v1", 3, "fade", 10));      // no cut there
});

test("an effect needs no second clip: fade in or out at a free edge, with the linked sound", () => {
  const p = proj();
  const [v, a] = M.addAsset(p, { type: "video", id: "v", len: 48, audio: true }, 24);
  const i = M.addAtEdge(p, v, "in", "wipeleft", 12), o = M.addAtEdge(p, v, "out", "fade", 24);
  assert.ok(i && o);
  const on = tid => p.transitions.filter(x => x.track === tid).map(x => [x.a, x.b, x.type, x.dur]);
  assert.deepStrictEqual(on("v1"), [[null, v, "wipeleft", 12], [v, null, "fade", 24]]);
  assert.deepStrictEqual(on("a1"), [[null, a, "crossfade", 12], [a, null, "crossfade", 24]]);
  const sp = M.spans(p);
  assert.deepStrictEqual([sp[v].pre, sp[v].post], [0, 0]);               // nothing outside the clip
  assert.strictEqual(M.at(p, "v1", 23), null);
  const w = M.at(p, "v1", 30);
  assert.deepStrictEqual([w.a, w.b.id, w.prog], [null, v, 0.5]);
  assert.strictEqual(M.at(p, "v1", 60).b, null);
  const A = M.clipOf(p, a);
  const gains = [0, 6, 12, 24, 36, 47.99].map(k => Math.round(M.envAt(A, k, sp[a]) * 1000) / 1000);
  assert.deepStrictEqual(gains, [0, 0.707, 1, 1, 0.707, 0.001]);
  M.addAtEdge(p, v, "in", "fade", 30);                                   // same edge again: retyped, not doubled
  assert.deepStrictEqual([p.transitions.length, M.transOf(p, i).type, M.transOf(p, i).dur], [4, "fade", 30]);
  M.removeTransition(p, o);
  assert.strictEqual(p.transitions.length, 2);
});

test("effects follow their clip and share the room inside it", () => {
  const p = proj();
  p.tracks.unshift({ id: "v2", kind: "video" });
  const [c] = M.addAsset(p, { type: "image", id: "i", len: 20 }, 0, "v1");
  M.addAtEdge(p, c, "in", "fade", 12);
  const o = M.addAtEdge(p, c, "out", "fade", 40);
  assert.strictEqual(M.transOf(p, o).dur, 8);                            // 20 frames, 12 taken by the fade-in
  M.clipOf(p, c).track = "v2"; M.clipOf(p, c).start = 100; M.prune(p);
  assert.deepStrictEqual(p.transitions.map(x => x.track), ["v2", "v2"]);
  const copy = M.paste(p, M.copy(p, [c]), 200);
  assert.strictEqual(p.transitions.filter(x => x.a === copy[0] || x.b === copy[0]).length, 2);
  M.split(p, [c], 110); M.prune(p);
  assert.strictEqual(M.clipOf(p, M.transOf(p, o).a).start, 110);         // the fade-out moved to the right piece
});

test("a cut replaces the effects on its two sides; an edge with a neighbour gets a real transition", () => {
  const p = proj();
  const [a] = M.addAsset(p, { type: "image", id: "i", len: 24 }, 0);
  const [b] = M.addAsset(p, { type: "image", id: "i", len: 24 }, 40);
  M.addAtEdge(p, a, "out", "fade", 8); M.addAtEdge(p, b, "in", "fade", 8);
  M.clipOf(p, b).start = 24; M.prune(p);
  assert.strictEqual(p.transitions.length, 2);                           // fade out, then fade in: both stay
  const id = M.addAtEdge(p, b, "in", "dissolve", 10);
  assert.deepStrictEqual(p.transitions.map(x => [x.id, x.a, x.b]), [[id, a, b]]);
  const [s] = M.addAsset(p, { type: "image", id: "i", len: 12 }, 100), [u] = M.addAsset(p, { type: "image", id: "i", len: 24 }, 130);
  M.addAtEdge(p, s, "in", "fade", 12); M.addAtEdge(p, u, "in", "fade", 8);
  M.clipOf(p, u).start = 112; M.prune(p);
  const kept = JSON.stringify(p.transitions);
  assert.strictEqual(M.addAtEdge(p, u, "in", "dissolve", 10), null);     // no room at this cut ...
  assert.strictEqual(JSON.stringify(p.transitions), kept);               // ... so nothing is replaced
  M.remove(p, [s, u]); M.prune(p);
  const e = M.edgeAt(p, "v1", 22, 24);
  assert.deepStrictEqual([e.clip.id, e.side, e.t], [a, "out", 24]);
  assert.strictEqual(M.edgeAt(p, "v1", 3, 24).side, "in");
  assert.strictEqual(M.edgeAt(p, "v1", 60, 24).side, "out");             // behind the last clip
  assert.strictEqual(M.edgeAt(p, "v1", 90, 24), null);
});

test("crossfade envelope equals the export maths", () => {
  const c = { src_in: 24, src_out: 72, gain_db: 0 };
  const sp = { pre: 0, post: 12, tin: null, tout: { a: "a", b: "b", dur: 24 } };
  const v = [-1, 0, 36, 48, 59.99, 60].map(k => Math.round(M.envAt(c, k, sp) * 1e4) / 1e4);
  assert.deepStrictEqual(v, [0, 1, 1, Math.round(Math.cos(Math.PI / 4) * 1e4) / 1e4, 0.0007, 0]);
});

// the same table is checked in test_editor.py (editor.curve_at / editor_export.curve_np)
const KEYS = [{ t: 0, v: 0, ease: "linear" }, { t: 10, v: 1, ease: "in" }, { t: 20, v: 0, ease: "inout" },
  { t: 30, v: 1, ease: "hold" }, { t: 40, v: 0.5, ease: "out" }, { t: 50, v: 0 }];
const FIXTURE = [[-5, 0], [0, 0], [5, 0.5], [10, 1], [15, 0.75], [20, 0], [22.5, 0.15625], [30, 1], [39, 1], [40, 0.5], [45, 0.125], [60, 0]];

// bezier: same numbers in test_editor.py; 0.802403 is CSS "ease" at 50 %
const BEZ = [{ t: 0, v: 0, ease: "bezier", cp: [0.25, 0.1, 0.25, 1] }, { t: 100, v: 1, ease: "bezier", cp: [0.34, 1.56, 0.64, 1] }, { t: 200, v: 0 }];
const BEZ_FIX = [[0, 0], [25, 0.408511], [50, 0.802403], [100, 1], [150, -0.087401], [200, 0]];

test("bezier segments: fixture, range limit, handles survive edits", () => {
  for (const [t, v] of BEZ_FIX) assert.ok(Math.abs(M.curveAt(BEZ, t, 9) - v) < 2e-6, `t=${t}: ${M.curveAt(BEZ, t, 9)}`);
  assert.strictEqual(M.curveAt(BEZ, 150, 9, { min: 0, max: 1 }), 0);
  const c = { src_in: 0, src_out: 200 };
  M.setKey(c, "video", "x", 0, 0, "in");
  M.setKey(c, "video", "x", 100, 100, "linear");
  const before = [...Array(101).keys()].map(t => M.valueAt(c, "video", "x", t));
  M.setKey(c, "video", "x", 0, 0, "bezier");                                    // switching keeps the shape as handles
  [...Array(101).keys()].forEach(t => assert.ok(Math.abs(M.valueAt(c, "video", "x", t) - before[t]) < 1e-4, `switch t=${t}`));
  assert.ok(M.insertKey(c, "video", "x", 37));                                  // splitting keeps it too
  assert.strictEqual(c.curves.x.length, 3);
  [...Array(101).keys()].forEach(t => assert.ok(Math.abs(M.valueAt(c, "video", "x", t) - before[t]) < 1e-3, `insert t=${t}`));
  const cp = c.curves.x[0].cp.slice();
  assert.ok(M.moveKey(c, "video", "x", 0, 5, 3));
  assert.deepStrictEqual(c.curves.x[0].cp, cp);
  assert.ok(!M.moveKey(c, "video", "x", 5, 37, 3), "never onto another key");
  M.shiftCurves(c, 5);
  assert.deepStrictEqual(c.curves.x[0].cp, cp);
  assert.deepStrictEqual(M.clampCp([-1, 99, 2, -99]), [0, 10, 1, -10]);
  const o = { src_in: 0, src_out: 200 };                                        // a bulge between two nearly equal values
  M.setKey(o, "video", "x", 0, 0, "bezier", [0.33, 5, 0.67, 5]);
  M.setKey(o, "video", "x", 100, 40, "linear");
  const was = [...Array(101).keys()].map(t => M.valueAt(o, "video", "x", t));
  M.insertKey(o, "video", "x", 30);
  [...Array(101).keys()].forEach(t => assert.ok(Math.abs(M.valueAt(o, "video", "x", t) - was[t]) < 0.05, `bulge t=${t}`));
  assert.deepStrictEqual(M.clampCp("x"), M.BEZ_DEF);
});

test("keyframe curves match the export maths", () => {
  for (const [t, v] of FIXTURE) assert.ok(Math.abs(M.curveAt(KEYS, t, 9) - v) < 1e-9, `t=${t}`);
  assert.strictEqual(M.curveAt([], 3, 9), 9);
  const c = { src_in: 0, src_out: 48, curves: { volume: [{ t: 0, v: 0 }, { t: 24, v: -6.0206 }] } };
  assert.ok(Math.abs(M.envAt(c, 0) - 1) < 1e-9);
  assert.ok(Math.abs(M.envAt(c, 24) - 0.5) < 1e-4);
});

test("keys follow their source moment through trim and split", () => {
  const p = proj();
  const [a] = M.addAsset(p, { type: "image", id: "i", len: 40 }, 0);
  const c = M.clipOf(p, a);
  M.setKey(c, "video", "opacity", 10, 0.5);
  M.setKey(c, "video", "opacity", 30, 7);                       // clamped
  assert.deepStrictEqual(c.curves.opacity.map(k => [k.t, k.v]), [[10, 0.5], [30, 1]]);
  M.trim(p, a, "l", 4, len);
  assert.deepStrictEqual(M.clipOf(p, a).curves.opacity.map(k => k.t), [6, 26]);
  const [b] = M.split(p, [a], 24);
  assert.deepStrictEqual(M.clipOf(p, b).curves.opacity.map(k => k.t), [-14, 6]);
  assert.ok(M.removeKey(M.clipOf(p, a), "opacity", 6));
  assert.deepStrictEqual(M.clipOf(p, a).curves.opacity.map(k => k.t), [26]);
});

test("placing on a chosen track never silently picks another one", () => {
  const p = proj();
  p.tracks.unshift({ id: "v2", kind: "video" });
  M.addAsset(p, { type: "image", id: "i", len: 24 }, 0, "v1");
  const spec = { type: "image", id: "j", len: 10 };
  assert.deepStrictEqual(pick(M.placeAsset(p, spec, { mode: "track", track: "v1", at: 5 })), ["v1", 24]);    // busy at 5 -> end of V1
  assert.deepStrictEqual(pick(M.placeAsset(p, spec, { mode: "track", track: "v2", at: 5 })), ["v2", 5]);
  assert.deepStrictEqual(pick(M.placeAsset(p, spec, { mode: "end" })), ["v1", 34]);
  const n = M.placeAsset(p, spec, { mode: "new", at: 3 });
  assert.strictEqual(n.start, 3); assert.strictEqual(p.tracks[0].id, n.track);
  assert.strictEqual(M.placeAsset(p, spec, { mode: "track", track: "a1", at: 0 }), null);                    // wrong kind
  const au = M.placeAsset(p, { type: "audio", id: "s", len: 12 }, { mode: "end" });
  assert.deepStrictEqual([au.track, au.start], ["a1", 44]);
  assert.ok(!M.overlapsAny(p));
});
const pick = r => [r.track, r.start];

test("copy, paste and duplicate keep links and transitions apart from the originals", () => {
  const p = proj();
  const [a] = M.addAsset(p, { type: "video", id: "v", len: 24, audio: true }, 0);
  const [b] = M.addAsset(p, { type: "video", id: "v", len: 24, audio: true }, 24);
  M.addTransition(p, "v1", 24, "fade", 8);
  const board = M.copy(p, [a, b]);
  assert.deepStrictEqual([board.len, board.clips.length, board.transitions.length], [48, 4, 2]);
  const made = M.paste(p, board, 100);
  assert.strictEqual(made.length, 4);
  assert.strictEqual(p.transitions.length, 4);
  assert.strictEqual(p.tracks.length, 2);
  assert.strictEqual(new Set(p.clips.map(c => c.link)).size, 4);
  assert.ok(!M.overlapsAny(p));
  const dup = M.duplicate(p, [made[0]]);                          // right behind: busy -> must not overlap
  assert.ok(dup.length === 2 && !M.overlapsAny(p));
  M.paste(p, board, 0);                                           // occupied everywhere -> new tracks
  assert.ok(p.tracks.length === 4 && !M.overlapsAny(p));
});

test("close gap, slip, markers, edit points, beats", () => {
  const p = proj();
  const [a] = M.addAsset(p, { type: "video", id: "v", len: 20, audio: true }, 0);
  const [b] = M.addAsset(p, { type: "video", id: "v", len: 20, audio: true }, 50);
  assert.deepStrictEqual(M.gapAt(p, "v1", 30), { from: 20, len: 30 });
  assert.strictEqual(M.gapAt(p, "v1", 80), null);
  assert.ok(M.closeGap(p, "v1", 30));
  assert.ok(p.clips.filter(c => c.link === M.clipOf(p, b).link).every(c => c.start === 20));
  assert.strictEqual(M.slip(p, a, -5, len), 0);
  assert.strictEqual(M.slip(p, a, 500, len), 80);
  assert.ok(p.clips.filter(c => c.link === M.clipOf(p, a).link).every(c => c.src_in === 80 && c.src_out === 100 && c.start === 0));
  M.toggleMarker(p, 33); assert.strictEqual(M.editPoint(p, 20, 1), 33); assert.strictEqual(M.editPoint(p, 33, -1), 20);
  M.toggleMarker(p, 33); assert.strictEqual(p.markers.length, 0);
  assert.strictEqual(M.editPoint(p, 40, 1), null);
  const q = proj();
  M.addAsset(q, { type: "audio", id: "s", len: 48 }, 10);
  assert.deepStrictEqual(M.beats(q, () => ({ bpm: 120, offset: 0.25 })), [16, 28, 40, 52]);
  assert.deepStrictEqual(M.beats(q, () => null), []);
});

test("loop playback: range, wrapping playhead and clipping of what sounds", () => {
  const p = proj();
  assert.strictEqual(M.loopRange(p), null);                       // empty timeline
  M.addAsset(p, { type: "audio", id: "s", len: 48 }, 0);
  assert.deepStrictEqual(M.loopRange(p), [0, 48]);
  p.range = [10, 30];
  assert.deepStrictEqual(M.loopRange(p), [10, 30]);
  p.range = [10, 12];
  assert.strictEqual(M.loopRange(p), null);                       // too short
  // started at 25 inside [10, 30): 5 frames to the end, then passes of 20
  assert.deepStrictEqual(M.loopPos(0, 25, 10, 30), { f: 25, n: 0 });
  assert.deepStrictEqual(M.loopPos(4, 25, 10, 30), { f: 29, n: 0 });
  assert.deepStrictEqual(M.loopPos(5, 25, 10, 30), { f: 10, n: 1 });
  assert.deepStrictEqual(M.loopPos(26, 25, 10, 30), { f: 11, n: 2 });
  const c = { start: 8, src_in: 0, src_out: 40 }, sp = { pre: 0, post: 0 };
  assert.deepStrictEqual(M.segment(c, sp, 10, 30), { k0: 2, k1: 22, at: 0 });     // clipped at both ends
  assert.deepStrictEqual(M.segment(c, sp, 0, Infinity), { k0: 0, k1: 40, at: 8 });
  assert.strictEqual(M.segment(c, sp, 48, 60), null);
  assert.deepStrictEqual(M.segment(c, { pre: 3, post: 3 }, 6, 50), { k0: -2, k1: 42, at: 0 });
});

test("picture box follows fit, scale and position; titles use their painted part", () => {
  const c = { fit: "fit", src_in: 0, src_out: 24 };
  assert.deepStrictEqual(M.boxOf(c, { sw: 400, sh: 200 }, 320, 240, 0), { cx: 160, cy: 120, w: 320, h: 160, rot: 0 });
  const d = { fit: "fill", scale: 0.5, x: 10, y: -20 };
  assert.deepStrictEqual(M.boxOf(d, { sw: 400, sh: 200 }, 320, 240, 0), { cx: 170, cy: 100, w: 160, h: 120, rot: 0 });
  assert.deepStrictEqual(M.boxOf({ fit: "fit", scale: 2 }, { sw: 320, sh: 240, inner: [0.5, 0.5, 0.25, 0.25] }, 320, 240, 0), { cx: 240, cy: 180, w: 160, h: 120, rot: 0 });
  assert.ok(M.inBox({ cx: 10, cy: 10, w: 4, h: 4 }, 12, 8) && !M.inBox({ cx: 10, cy: 10, w: 4, h: 4 }, 13, 10));
});

test("corner scaling keeps the opposite corner where it is", () => {
  const c = { fit: "fit", scale: 0.5, x: 30, y: 10 }, geo = { sw: 320, sh: 240 };
  const b = M.boxOf(c, geo, 320, 240, 0), anchor = { x: b.cx - b.w / 2, y: b.cy - b.h / 2 }, pull = { x: b.cx + b.w / 2, y: b.cy + b.h / 2 };
  const f = M.dragFactor(anchor, pull, { x: pull.x + b.w, y: pull.y + b.h });
  assert.ok(Math.abs(f - 2) < 1e-9);
  const n = M.boxOf({ fit: "fit", ...M.scaleAbout(M.transformAt(c, 0), 320, 240, anchor, f) }, geo, 320, 240, 0);
  assert.ok(Math.abs(n.cx - n.w / 2 - anchor.x) < 1e-9 && Math.abs(n.cy - n.h / 2 - anchor.y) < 1e-9);
  assert.strictEqual(M.scaleAbout({ scale: 1, x: 0, y: 0 }, 320, 240, anchor, 1000).scale, 8);   // limited like the curve
});

test("snapping pulls edges and centre onto the frame", () => {
  const s = M.snapBox({ cx: 52, cy: 117, w: 100, h: 50 }, 320, 240, 6);
  assert.deepStrictEqual(s, { dx: -2, dy: 3, gx: 0, gy: 120 });
  assert.deepStrictEqual(M.snapBox({ cx: 90, cy: 60, w: 20, h: 20 }, 320, 240, 6), { dx: 0, dy: 0, gx: null, gy: null });
});

test("moving writes static values, or keys where the parameter is animated", () => {
  const c = { fit: "fit", curves: { x: [{ t: 0, v: 0, ease: "linear" }] } };
  assert.ok(M.setTransform(c, 12, { x: 40.4, y: 7, scale: 1 }));
  assert.deepStrictEqual(c.curves.x.map(k => [k.t, k.v]), [[0, 0], [12, 40]]);
  assert.strictEqual(c.y, 7);
  assert.ok(!("x" in c) && !("scale" in c));
  assert.ok(M.setTransform(c, 12, { y: 0 }));
  assert.ok(!("y" in c));                                    // back at the default: nothing stored
  assert.ok(!M.setTransform(c, 12, { x: 40, y: 0 }));
});

test("arrangements: corners shrink a full picture, original size is pixel exact, reset clears", () => {
  const geo = { sw: 400, sh: 200 }, c = { fit: "fit" };
  M.arrange(c, geo, 320, 240, 0, "br");
  let b = M.boxOf(c, geo, 320, 240, 0);
  assert.ok(b.w <= 320 * 0.4 + 0.1 && Math.abs(b.cx + b.w / 2 - (320 - 10)) <= 1 && Math.abs(b.cy + b.h / 2 - (240 - 10)) <= 1);
  M.arrange(c, geo, 320, 240, 0, "center");
  b = M.boxOf(c, geo, 320, 240, 0);
  assert.ok(Math.abs(b.cx - 160) <= 1 && Math.abs(b.cy - 120) <= 1);
  M.arrange(c, geo, 320, 240, 0, "original");
  assert.ok(Math.abs(M.boxOf(c, geo, 320, 240, 0).w - 400) < 0.1);
  M.arrange(c, geo, 320, 240, 0, "reset");
  assert.deepStrictEqual(c, { fit: "fit" });
});

test("ltxSlot rounds a range up to 8n+1 frames and knows the limit", () => {
  assert.deepStrictEqual(M.ltxSlot(120, 24), { fps: 24, frames: 121, sec: 121 / 24, maxSec: 20, ok: true });
  assert.strictEqual(M.ltxSlot(121, 24).frames, 121);
  assert.strictEqual(M.ltxSlot(122, 24).frames, 129);
  assert.strictEqual(M.ltxSlot(1, 24).frames, 9);
  assert.deepStrictEqual([M.ltxSlot(480, 24).frames, M.ltxSlot(480, 24).sec, M.ltxSlot(480, 24).ok], [481, 20, true]);
  assert.strictEqual(M.ltxSlot(481, 24).ok, false);
  assert.deepStrictEqual([30, 29.97, 23.976, 60, 12, 48].map(f => M.ltxSlot(48, f).fps), [25, 25, 24, 50, 24, 48]);
  assert.strictEqual(M.ltxSlot(500, 50).ok, false);               // 481 frames are 9.6 s there
});

test("ltxSize keeps the aspect on the 32 grid", () => {
  assert.deepStrictEqual(M.ltxSize(704, 1280), [704, 1280]);
  assert.deepStrictEqual(M.ltxSize(1920, 1080), [1280, 704]);       // the studio's 16:9 preset
  assert.deepStrictEqual(M.ltxSize(1080, 1920), [704, 1280]);
  assert.deepStrictEqual(M.ltxSize(320, 240), [768, 576]);
});

test("placeResult uses the top video track only when the picture is visible there, without sound", () => {
  const p = proj();
  const first = M.placeResult(p, { type: "video", id: "r", len: 48 }, 24);
  assert.deepStrictEqual([first.ids.length, first.track, first.start], [1, "v1", 24]);
  assert.strictEqual(M.clipOf(p, first.ids[0]).fit, "fill");
  const second = M.placeResult(p, { type: "video", id: "r2", len: 48 }, 24);
  assert.notStrictEqual(second.track, "v1");
  assert.strictEqual(p.tracks[0].id, second.track);                // new track on top
  assert.strictEqual(p.clips.filter(c => c.asset.type === "video_audio").length, 0);
  p.tracks[0].mute = true;
  assert.notStrictEqual(M.placeResult(p, { type: "video", id: "r3", len: 8 }, 200).track, second.track);
  assert.ok(!M.overlapsAny(p));
});

test("titles: a fixed zoom becomes the font size and edge titles stay where they are", () => {
  const p = { settings: { fps: 24, w: 1000, h: 2000 }, tracks: [{ id: "v1", kind: "video" }], clips: [], markers: [] };
  const [id] = M.addAsset(p, { type: "title", id: "title", len: 48, text: "Hi" }, 0);
  const c = M.clipOf(p, id);
  assert.deepStrictEqual([c.title.size, c.title.wrap], [M.TITLE_SIZES.l, true]);
  c.title.size = 10; c.title.pos = "top"; c.scale = 0.5;
  assert.ok(M.bakeTitle(p, c));
  assert.strictEqual(c.title.size, 5); assert.strictEqual(c.scale, undefined);
  assert.strictEqual(c.y, 470);                       // margin 60: the zoom about the centre had moved it 470 px down
  c.scale = 8; M.bakeTitle(p, c);                      // exactly the upper limit of the size
  assert.deepStrictEqual([c.title.size, c.scale], [40, undefined]);
  c.scale = 2; M.bakeTitle(p, c);                      // beyond it the zoom keeps the rest
  assert.deepStrictEqual([c.title.size, c.scale], [40, 2]);
  c.curves = { scale: [{ t: 0, v: 2, ease: "linear" }] };
  assert.strictEqual(M.bakeTitle(p, c), false);        // an animated zoom stays an animation
});

test("titles: one look for all, optionally with the position", () => {
  const p = { settings: { fps: 24, w: 1000, h: 2000 }, tracks: [{ id: "v1", kind: "video" }], clips: [], markers: [] };
  const [a] = M.addAsset(p, { type: "title", id: "title", len: 24, text: "A" }, 0);
  const [b] = M.addAsset(p, { type: "title", id: "title", len: 24, text: "B" }, 24);
  const x = M.clipOf(p, a), y = M.clipOf(p, b);
  Object.assign(x.title, { size: 4, color: "#ff0000", box: true, pos: "bottom" }); x.y = -20;
  y.scale = 0.5;
  assert.strictEqual(M.styleTitles(p, a, false), 1);
  assert.deepStrictEqual([y.title.size, y.title.color, y.title.box, y.title.pos, y.title.text, y.scale, y.y], [4, "#ff0000", true, "center", "B", undefined, undefined]);
  assert.strictEqual(M.styleTitles(p, a, true), 1);
  assert.deepStrictEqual([y.title.pos, y.y], ["bottom", -20]);
  assert.strictEqual(M.styleTitles(p, a, true), 0);
});

test("crop and rotation: shared crop numbers, the crop never moves the picture, turned boxes", () => {
  const c = { fit: "fit", crop_l: 20, crop_r: 200, curves: { crop_b: [{ t: 0, v: 0 }, { t: 10, v: 50 }] } };
  c.crop_r = 95;                                                              // normalize clamps; same numbers in test_editor.py
  assert.deepStrictEqual(M.cropAt(c, 0), { l: 0.2, r: 0.75, t: 0, b: 0 });
  assert.deepStrictEqual(M.cropAt({ crop_l: 60, crop_r: 60 }, 0), { l: 0.6, r: 0.35, t: 0, b: 0 });
  assert.strictEqual(M.cropAt(c, 5).b, 0.25);
  const geo = { sw: 320, sh: 240 };
  const d = { fit: "fit", scale: 0.5, x: 10 };
  const full = M.boxOf(d, geo, 320, 240, 0);
  d.crop_l = 50;                                                              // left half gone: the right half stays where it was
  const b = M.boxOf(d, geo, 320, 240, 0);
  assert.deepStrictEqual([b.w, b.h, b.cx, b.cy], [full.w / 2, full.h, full.cx + full.w / 4, full.cy]);
  assert.ok(M.tiled(d) && !M.tiled({ fit: "fit" }) && M.tiled({ curves: { rot: [{ t: 0, v: 3 }] } }) && !M.tiled({ opacity: 0.5 }));
  const r = { cx: 100, cy: 100, w: 80, h: 20, rot: 90 };                      // a wide box turned upright
  assert.ok(M.inBox(r, 100, 135) && !M.inBox(r, 135, 100));
  const bb = M.boundsOf(r);
  assert.ok(Math.abs(bb.w - 20) < 1e-9 && Math.abs(bb.h - 80) < 1e-9);
  const q = M.boundsOf({ cx: 0, cy: 0, w: 10, h: 10, rot: 45 });
  assert.ok(Math.abs(q.w - 10 * Math.SQRT2) < 1e-9);
  const tl = M.cornersOf({ cx: 0, cy: 0, w: 10, h: 4, rot: 90 })[0];          // clockwise: top-left goes to the top right
  assert.ok(Math.abs(tl.x - 2) < 1e-9 && Math.abs(tl.y + 5) < 1e-9);
  const e = { fit: "fit", crop_l: 50 };                                       // placing puts the visible centre where asked
  M.setTransform(e, 0, M.placeAt(e, geo, 320, 240, 0, 40, 30, 0.25));
  const pb = M.boxOf(e, geo, 320, 240, 0);
  assert.ok(Math.abs(pb.cx - 40) < 0.6 && Math.abs(pb.cy - 30) < 0.6);
  M.arrange(e, geo, 320, 240, 0, "reset");
  assert.deepStrictEqual([e.crop_l, e.x, e.scale], [undefined, undefined, undefined]);
});

test("tiles: snap to other pictures with a gap, fill a cell, align, distribute", () => {
  const other = { cx: 100, cy: 100, w: 100, h: 60 };                         // right edge at 150
  const s = M.snapBox({ cx: 207, cy: 300, w: 100, h: 40 }, 1280, 704, 6, { others: [other], gap: 10 });
  assert.strictEqual(s.dx, 3); assert.strictEqual(s.gx, 160);                 // left edge 157 -> 150 + gap
  assert.strictEqual(M.snapBox({ cx: 432, cy: 300, w: 20, h: 20 }, 1280, 704, 6).gx, 1280 / 3);   // thirds
  const geo = { sw: 1920, sh: 1080 }, c = { fit: "fit" };
  M.fillCell(c, geo, 1280, 704, 0, "l", 0);                                   // 16:9 into the left half: covers it
  let b = M.boxOf(c, geo, 1280, 704, 0);
  assert.ok(Math.abs(b.w - 640) < 1 && Math.abs(b.h - 704) < 1, JSON.stringify(b));
  assert.ok(Math.abs(b.cx - 320) < 1 && Math.abs(b.cy - 352) < 1);
  assert.ok(c.crop_l > 0 && c.crop_l === c.crop_r && !c.crop_t);
  M.fillCell(c, geo, 1280, 704, 0, "br", 8);                                  // quarter with a gap of 8
  b = M.boxOf(c, geo, 1280, 704, 0);
  assert.ok(Math.abs(b.cx - (8 + 628 + 8 + 314)) < 1 && Math.abs(b.w - 628) < 1 && Math.abs(b.h - 340) < 1, JSON.stringify(b));
  const mk = (x, y) => ({ c: { fit: "fit", scale: 0.25, x, y }, geo: { sw: 1280, sh: 704 }, k: 0 });
  const its = [mk(-400, 0), mk(0, 50), mk(100, -30)];
  M.align(its, 1280, 704, "t");
  const tops = its.map(it => { const q = M.boxOf(it.c, it.geo, 1280, 704, 0); return Math.round(q.cy - q.h / 2); });
  assert.deepStrictEqual(new Set(tops).size, 1);
  M.distribute(its, 1280, 704, "h");                                          // 320 wide each: 0 .. 400 apart
  const xs = its.map(it => M.boxOf(it.c, it.geo, 1280, 704, 0).cx).sort((a, b2) => a - b2);
  assert.ok(Math.abs((xs[1] - xs[0]) - (xs[2] - xs[1])) < 1, xs.join());
  const one = [mk(-400, 0)];
  M.align(one, 1280, 704, "r");                                               // alone: against the frame
  assert.ok(Math.abs(M.boxOf(one[0].c, one[0].geo, 1280, 704, 0).cx - (1280 - 160)) < 1);
});

test("motion presets: keys from outside the picture to where the clip is", () => {
  const geo = { sw: 1280, sh: 704 }, c = { fit: "fit", src_in: 0, src_out: 48, scale: 0.5, x: 100 };
  M.motion(c, geo, 1280, 704, "fly_l", "in", 12);
  assert.deepStrictEqual(c.curves.x.map(k => [k.t, k.ease]), [[0, "out"], [12, "linear"]]);
  assert.strictEqual(c.curves.x[1].v, 100);
  const b0 = M.boxOf(c, geo, 1280, 704, 0);
  assert.ok(b0.cx + b0.w / 2 < 0 && b0.cx + b0.w / 2 > -4, "starts just left of the frame");
  assert.strictEqual(c.x, undefined);
  M.motion(c, geo, 1280, 704, "fly_r", "out", 12);                            // the in keys stay
  assert.deepStrictEqual(c.curves.x.map(k => k.t), [0, 12, 36, 48]);
  assert.strictEqual(c.curves.x[2].ease, "in");
  const e = M.boxOf(c, geo, 1280, 704, 48);
  assert.ok(e.cx - e.w / 2 > 1280);
  const s = { fit: "fit", src_in: 0, src_out: 10 };                           // short clip: half for each side
  M.motion(s, geo, 1280, 704, "zoom", "in", 12);
  assert.deepStrictEqual(s.curves.scale.map(k => [k.t, k.v]), [[0, 0.05], [5, 1]]);
  assert.deepStrictEqual(s.curves.opacity.map(k => [k.t, k.v]), [[0, 0], [5, 1]]);
  const p = { fit: "fit", src_in: 0, src_out: 48 };
  M.motion(p, geo, 1280, 704, "pop", "in", 10);
  assert.deepStrictEqual(p.curves.scale.map(k => k.t), [0, 7, 10]);
  assert.ok(Math.abs(p.curves.scale[1].v - 1.12) < 1e-9);
});

test("sameTile: only fixed, straight, opaque videos at one place", () => {
  const v = o => ({ asset: { type: "video", id: "x" }, fit: "fit", crop_r: 50, ...o }), g = { sw: 640, sh: 360 };
  assert.ok(M.sameTile(v(), v(), g, g));
  assert.ok(!M.sameTile(v(), v({ x: 4 }), g, g));
  assert.ok(!M.sameTile(v({ rot: 5 }), v({ rot: 5 }), g, g));
  assert.ok(!M.sameTile(v({ opacity: 0.5 }), v({ opacity: 0.5 }), g, g));
  assert.ok(!M.sameTile(v(), v(), g, { sw: 320, sh: 240 }));
  assert.ok(!M.sameTile(v({ crop_r: 0 }), v({ crop_r: 0 }), g, g), "not a tile at all");
  assert.ok(!M.sameTile(v({ curves: { x: [{ t: 0, v: 0 }] } }), v(), g, g));
});

test("tile look: defaults, settled size, shadow turned back", () => {
  assert.strictEqual(M.decorOf({}), null);
  const c = { radius: 900 };
  M.setDecor(c, "radius", 900); M.setDecor(c, "shadow_blur", 24); M.setDecor(c, "border_color", "#FF0000");
  assert.deepStrictEqual([c.radius, c.shadow_blur, c.border_color], [400, undefined, "#ff0000"]);
  assert.ok(M.tiled({ border_w: 2 }));
  const d = M.decorOf({ radius: 20, shadow: 0.5, shadow_blur: 10, shadow_y: 10 });
  let g = M.lookGeometry({ curves: { scale: [{ t: 0, v: 0.05 }, { t: 12, v: 0.5 }] } }, d, 320, 240);
  assert.strictEqual(g.r, 40); assert.strictEqual(g.oy, 20); assert.ok(g.m < 60);
  g = M.lookGeometry({ rot: 90, scale: 0.5 }, d, 320, 240);
  assert.ok(Math.abs(g.ox - 20) < 1e-9 && Math.abs(g.oy) < 1e-9);
  const big = { scale: 0.05, shadow: 1, shadow_blur: 200, shadow_x: 200, shadow_y: 200 };
  assert.ok(M.lookGeometry(big, M.decorOf(big), 320, 240).m <= 324);
  assert.strictEqual(M.lookOf({ radius: 9, curves: { crop_l: [{ t: 0, v: 0 }, { t: 4, v: 9 }] } }), null);
  const v = { asset: { type: "video" }, crop_r: 50 };
  assert.ok(!M.sameTile(v, { ...v, radius: 8 }, { sw: 320, sh: 240 }, { sw: 320, sh: 240 }));
});

test("findAudioMatch: matches full song, trimmed clip, saved loop, and ignores unrelated audio", () => {
  const songHash = "367034dc507abefb";
  const loopHash = "1122334455667788";
  const otherHash = "abcdef0123456789";
  const audLib = [
    { id: "au_song", file: `au_${songHash}.mp3`, name: "Orbital Chaos", duration: 130.56 },
    { id: "au_loop", file: `au_${loopHash}.flac`, name: "Orbital Chaos Loop", duration: 7.68, origin: { draft_audio: `a_${songHash}.mp3`, start: 64.338, length: 7.68 } },
    { id: "au_other", file: `au_${otherHash}.mp3`, name: "Other Song", duration: 120 },
  ];
  const vid = { id: "v1", sec: 7.68, frames: 184, fps: 24, inputs: { audio: { file: `a_${songHash}.mp3`, start: 64.338, duration: 7.68 } } };

  // 1) Full song on timeline starting at frame 0
  const p1 = proj();
  M.addAsset(p1, { type: "audio", id: "au_song", len: 3133, name: "Orbital Chaos" }, 0);
  const m1 = M.findAudioMatch(p1, vid, audLib, 0);
  assert.ok(m1);
  assert.strictEqual(m1.frame, Math.round(64.338 * 24));
  assert.strictEqual(m1.song, "Orbital Chaos");

  // 2) Trimmed song slice on timeline (60s..100s placed at frame 240)
  const p2 = proj();
  p2.clips.push({ id: "c1", track: "a1", asset: { type: "audio", id: "au_song" }, start: 240, src_in: 60 * 24, src_out: 100 * 24 });
  const m2 = M.findAudioMatch(p2, vid, audLib, 0);
  assert.ok(m2);
  assert.strictEqual(m2.frame, 240 + Math.round((64.338 - 60) * 24));

  // 3) Trimmed song slice that does NOT include 64.338s (only 0..30s) -> null
  const p3 = proj();
  p3.clips.push({ id: "c1", track: "a1", asset: { type: "audio", id: "au_song" }, start: 0, src_in: 0, src_out: 30 * 24 });
  assert.strictEqual(M.findAudioMatch(p3, vid, audLib, 0), null);

  // 4) Saved loop on timeline matches video generated from the full song at that loop's timestamp
  const p4 = proj();
  M.addAsset(p4, { type: "audio", id: "au_loop", len: 184, name: "Orbital Chaos Loop" }, 48);
  const m4 = M.findAudioMatch(p4, vid, audLib, 0);
  assert.ok(m4);
  assert.strictEqual(m4.frame, 48);

  // 5) Full song on timeline matches video generated from the saved loop
  const vidFromLoop = { id: "v2", sec: 7.68, frames: 184, fps: 24, inputs: { audio: { file: `a_${loopHash}.flac`, start: 0, duration: 7.68 } } };
  const m5 = M.findAudioMatch(p1, vidFromLoop, audLib, 0);
  assert.ok(m5);
  assert.strictEqual(m5.frame, Math.round(64.338 * 24));

  // 6) Unrelated song on timeline -> null
  const p6 = proj();
  M.addAsset(p6, { type: "audio", id: "au_other", len: 2880, name: "Other Song" }, 0);
  assert.strictEqual(M.findAudioMatch(p6, vid, audLib, 0), null);

  // 7) Repeated loop on timeline prefers an uncovered copy over one already covered by a video
  const p7 = proj();
  M.addAsset(p7, { type: "audio", id: "au_loop", len: 184, name: "Loop 1" }, 0);
  M.addAsset(p7, { type: "audio", id: "au_loop", len: 184, name: "Loop 2" }, 184);
  M.addAsset(p7, { type: "video", id: "vx", len: 184, audio: false }, 0);
  const m7 = M.findAudioMatch(p7, vid, audLib, 0);
  assert.ok(m7);
  assert.strictEqual(m7.frame, 184);

  // 8) Video generated from timeline mixdown (playhead/range) matches via inputs.audio.origin
  const p8 = { ...proj(), id: "p_proj1" };
  M.addAsset(p8, { type: "audio", id: "au_other", len: 6816, name: "Heat (1)" }, 0);
  const vidMix = { id: "vm", sec: 12.042, frames: 289, fps: 24, inputs: { audio: { file: "a_23d92045debaa710.wav", start: 0, duration: 12.042, origin: { project: "p_proj1", sec: 81.333 } } } };
  const m8 = M.findAudioMatch(p8, vidMix, audLib, 2000);
  assert.ok(m8);
  assert.strictEqual(m8.frame, Math.round(81.333 * 24));
  // Different project -> no match
  const p8Other = { ...proj(), id: "p_other" };
  M.addAsset(p8Other, { type: "audio", id: "au_other", len: 6816, name: "Heat (1)" }, 0);
  assert.strictEqual(M.findAudioMatch(p8Other, vidMix, audLib, 2000), null);
});

test("alignToAudio: match start, match end, and match start & end keep exact audio sync", () => {
  const songHash = "367034dc507abefb";
  const audLib = [{ id: "au_song", file: `au_${songHash}.mp3`, name: "Orbital Chaos", duration: 130.56 }];
  const vid = { id: "v1", sec: 7.68, frames: 184, fps: 24, inputs: { audio: { file: `a_${songHash}.mp3`, start: 64.338, duration: 7.68 } } };
  const syncStart = Math.round(64.338 * 24); // 1544
  const srcLen = 184;

  // 1) Out-of-sync trimmed clip (len 100 at frame 0): match start moves to syncStart keeping len 100
  const p1 = proj();
  M.addAsset(p1, { type: "audio", id: "au_song", len: 3133, name: "Orbital Chaos" }, 0);
  const [v1] = M.addAsset(p1, { type: "video", id: "v1", len: 100, audio: false }, 0);
  const m1 = M.findAudioMatch(p1, vid, audLib, 0, v1);
  assert.ok(M.alignToAudio(p1, v1, "start", m1, srcLen));
  const c1 = M.clipOf(p1, v1);
  assert.deepStrictEqual([c1.start, c1.src_in, c1.src_out], [syncStart, 0, 100]);

  // 2) Already in sync (start=syncStart, src_in=0, src_out=100): match end extends right edge to syncStart+184
  assert.ok(M.alignToAudio(p1, v1, "end", m1, srcLen));
  assert.deepStrictEqual([c1.start, c1.src_in, c1.src_out], [syncStart, 0, 184]);

  // 3) Out-of-sync trimmed clip (len 100 at frame 0): match end moves so end lands at syncStart+184 and stays in sync
  const p2 = proj();
  M.addAsset(p2, { type: "audio", id: "au_song", len: 3133, name: "Orbital Chaos" }, 0);
  const [v2] = M.addAsset(p2, { type: "video", id: "v1", len: 100, audio: false }, 0);
  const m2 = M.findAudioMatch(p2, vid, audLib, 0, v2);
  assert.ok(M.alignToAudio(p2, v2, "end", m2, srcLen));
  const c2 = M.clipOf(p2, v2);
  assert.deepStrictEqual([c2.start, c2.src_in, c2.src_out], [syncStart + 84, 84, 184]);
  assert.strictEqual(M.end(c2), syncStart + 184);

  // 4) Already in sync at end (src_in=84, src_out=184): match start restores left edge to syncStart keeping right edge
  assert.ok(M.alignToAudio(p2, v2, "start", m2, srcLen));
  assert.deepStrictEqual([c2.start, c2.src_in, c2.src_out], [syncStart, 0, 184]);

  // 5) Match start & end on a trimmed audio slice (audio covers only 65.0s..70.0s placed at frame 200)
  const p3 = proj();
  p3.clips.push({ id: "a_sl", track: "a1", asset: { type: "audio", id: "au_song" }, start: 200, src_in: 65 * 24, src_out: 70 * 24 });
  const [v3] = M.addAsset(p3, { type: "video", id: "v1", len: 184, audio: false }, 0);
  const m3 = M.findAudioMatch(p3, vid, audLib, 0, v3);
  assert.ok(M.alignToAudio(p3, v3, "both", m3, srcLen));
  const c3 = M.clipOf(p3, v3);
  assert.strictEqual(c3.start, 200);
  assert.strictEqual(M.end(c3), 320);
  assert.strictEqual(c3.start - c3.src_in, m3.frame); // still 100% in audio sync!
});

test("placeResult: a continuation hides its repeated first frame, a head before 0 is cut instead of moved", () => {
  const p = proj();
  const r = M.placeResult(p, { type: "video", id: "c", len: 65 }, 101, { skip: 1 });
  const c = M.clipOf(p, r.ids[0]);
  assert.deepStrictEqual([r.start, c.src_in, c.src_out, c.start - c.src_in], [102, 1, 65, 101]);   // frame 0 stays at 101
  const head = M.placeResult(p, { type: "video", id: "h", len: 48 }, -10);
  const h = M.clipOf(p, head.ids[0]);
  assert.deepStrictEqual([head.start, h.src_in, h.src_out, h.start - h.src_in], [0, 10, 48, -10]);
  assert.strictEqual(M.placeResult(p, { type: "video", id: "x", len: 8 }, -20), null);              // nothing left to show
  assert.ok(!M.overlapsAny(p));
});

test("placeResult: further takes of one range land on tracks of their own, named after the take", () => {
  const p = proj();
  const t1 = M.placeResult(p, { type: "video", id: "t1", len: 48 }, 24);
  const t2 = M.placeResult(p, { type: "video", id: "t2", len: 48 }, 24, { trackName: "Take 2" });
  const t3 = M.placeResult(p, { type: "video", id: "t3", len: 48 }, 24, { trackName: "Take 3" });
  assert.strictEqual(new Set([t1.track, t2.track, t3.track]).size, 3);
  assert.deepStrictEqual([t1.newTrack, t2.newTrack, t3.newTrack], [false, true, true]);
  assert.deepStrictEqual([M.trackOf(p, t2.track).name, M.trackOf(p, t3.track).name], ["Take 2", "Take 3"]);
  assert.strictEqual(p.tracks[0].id, t3.track);                     // the newest take is on top, the others below it
  assert.ok([t1, t2, t3].every(x => x.start === 24));
});

test("findAudioMatch: a video whose sound starts before the song's clip on the timeline still matches", () => {
  const songHash = "367034dc507abefb";
  const audLib = [{ id: "au_song", file: `au_${songHash}.mp3`, name: "Song", duration: 130 }];
  const vid = { id: "v", sec: 4, frames: 96, fps: 24, inputs: { audio: { file: `a_${songHash}.mp3`, start: 0.5, duration: 4 } } };
  const p = proj();
  p.clips.push({ id: "c1", track: "a1", asset: { type: "audio", id: "au_song" }, start: 0, src_in: 48, src_out: 480 });   // song from 2 s at frame 0
  const m = M.findAudioMatch(p, vid, audLib, 0);
  assert.ok(m);
  assert.strictEqual(m.frame, -36);                                  // 0.5 s of the song lies 1.5 s before the timeline
  const r = M.placeResult(p, { type: "video", id: "v", len: 96 }, m.frame);
  const c = M.clipOf(p, r.ids[0]);
  assert.strictEqual(c.start - c.src_in, -36);                       // still in sync with its sound
});
