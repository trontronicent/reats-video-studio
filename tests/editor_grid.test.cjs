// Beat grid maths (static/editor_grid.js).  Run:  node --test tests/editor_grid.test.cjs
const test = require("node:test");
const assert = require("node:assert");
const G = require("../static/editor_grid.js");

const near = (a, b, e = 1e-9) => assert.ok(Math.abs(a - b) < e, `${a} != ${b}`);
const two = () => ({ anchors: [{ beat: 0, t: 1, lock: false }, { beat: 8, t: 5, lock: false }, { beat: 16, t: 8, lock: false }],
  meter: [{ beat: 0, num: 4 }] });

test("time <-> beat, piecewise linear with extrapolation (same numbers as the python test)", () => {
  const g = two();
  near(G.timeOf(g, 4), 3); near(G.timeOf(g, 12), 6.5); near(G.timeOf(g, -2), 0); near(G.timeOf(g, 20), 9.5);
  near(G.beatOf(g, 6.5), 12); near(G.beatOf(g, 0), -2);
  for (const b of [-3, 0, 5.5, 9, 30]) near(G.beatOf(g, G.timeOf(g, b)), b);
  const one = G.legacy(120, 0.25);
  near(G.timeOf(one, 4), 2.25); near(G.beatOf(one, 2.25), 4);
  near(G.meanBpm(g), 60 * 16 / 7);
  near(G.timeOf(G.shift(g, 2), 4), 5);
});

test("bar.beat numbering across a meter change and before beat 0", () => {
  const g = { ...two(), meter: [{ beat: 0, num: 4 }, { beat: 8, num: 3 }] };
  assert.deepStrictEqual([0, 3, 4, 7, 8, 10, 11, 14].map(b => { const x = G.barBeat(g, b); return `${x.bar}.${x.beat}`; }),
    ["1.1", "1.4", "2.1", "2.4", "3.1", "3.3", "4.1", "5.1"]);
  const y = G.barBeat(g, -1);
  assert.strictEqual(`${y.bar}.${y.beat}`, "0.4");
  assert.ok(G.isBarStart(g, 11) && !G.isBarStart(g, 12));
  assert.strictEqual(G.label(g, G.timeOf(g, 9)), "3.2");
});

test("points per resolution, triplets, levels", () => {
  const g = G.legacy(120, 0);                                            // a beat every 0.5 s, bar every 2 s
  const at = div => G.points(g, 0, 3.999, div).map(p => +p.t.toFixed(4));
  assert.deepStrictEqual(at("bar"), [0, 2]);
  assert.deepStrictEqual(at("1/2"), [0, 1, 2, 3]);
  assert.deepStrictEqual(at("1/4"), [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5]);
  assert.strictEqual(at("1/8").length, 16);
  assert.strictEqual(at("1/16").length, 32);
  assert.deepStrictEqual(G.points(g, 0, 1.999, "1/4T").map(p => +p.t.toFixed(4)), [0, 0.3333, 0.6667, 1, 1.3333, 1.6667]);
  assert.strictEqual(G.points(g, 0, 1.999, "1/8T").length, 12);
  const lv = G.points(g, 0, 16, "1/8").filter(p => p.t <= 8.01).map(p => p.lvl);
  assert.strictEqual(lv[0], 0);                                          // bar 1: phrase
  assert.strictEqual(lv[8], 1); assert.strictEqual(lv[2], 2); assert.strictEqual(lv[1], 3);
  assert.deepStrictEqual(G.points(g, 0, 33, "phrase").map(p => p.t), [0, 8, 16, 24, 32]);
});

test("ruler lines pick the finest level that keeps the spacing", () => {
  const g = G.legacy(120, 0);
  assert.strictEqual(G.lines(g, 0, 3.999, 0.1).length, 32);                  // 1/16 = 0.125 s
  assert.strictEqual(G.lines(g, 0, 3.999, 0.4).length, 8);                   // beats
  assert.strictEqual(G.lines(g, 0, 15.999, 1).length, 8);                    // bars
  assert.strictEqual(G.lines(g, 0, 63.9, 5).length, 8);                    // phrases
});

test("edits: anchors, lock, renumbering, downbeat, meter, tempo", () => {
  const g = two();
  const a = G.addAnchor(g, 3.02);                                        // beat 4 gets an anchor at 3.02
  assert.ok(a.anchors.some(x => x.beat === 4 && x.t === 3.02 && x.lock) && a.source === "edited");
  assert.strictEqual(G.moveAnchor(g, 8, 0.5), null);                     // would run backwards
  near(G.moveAnchor(g, 8, 5.1).anchors[1].t, 5.1);
  const r = G.removeAnchor(G.removeAnchor(g, 8), 16);
  assert.strictEqual(r.anchors.length, 1); near(r.bpm, 60 / (7 / 16));
  assert.ok(G.toggleLock(g, 0).anchors[0].lock);
  const ins = G.insertBeat(g, 3);
  assert.deepStrictEqual(ins.anchors.map(x => x.beat), [0, 9, 17]);
  assert.deepStrictEqual(G.removeBeat(ins, 3).anchors.map(x => x.beat), [0, 8, 16]);
  const d = G.setDownbeat(g, 2);                                         // beat 2 becomes a bar start: renumbered
  assert.ok(G.isBarStart(d, G.beatOf(d, G.timeOf(g, 2))));
  near(G.timeOf(d, 0), G.timeOf(g, 2));
  const m = G.setMeter(g, 9, 3);
  assert.deepStrictEqual(m.meter, [{ beat: 0, num: 4 }, { beat: 8, num: 3 }]);
  const b = G.setSectionBpm(g, 0, 120);                                  // 8 beats at 120 = 4 s: anchor 8 at 5 (already)
  near(b.anchors[1].t, 5); near(b.anchors[2].t, 8);
  const c = G.setSectionBpm(g, 0, 96);                                   // 8 beats = 5 s: anchor 8 at 6, anchor 16 at 9
  near(c.anchors[1].t, 6); near(c.anchors[2].t, 9);
  const s = G.scaleSection(g, 0, 2);
  assert.deepStrictEqual(s.anchors.map(x => x.beat), [0, 16, 24]); near(G.bpmAt(s, 4), 240);
  assert.deepStrictEqual(G.scaleSection(s, 0, 0.5).anchors.map(x => x.beat), [0, 8, 16]);
  near(G.tapBpm([0, 0.5, 1.0, 1.52, 2.0]), 120, 2);
  assert.strictEqual(G.tapBpm([0, 0.5, 1]), null);
});

test("snap frames and nearest point", () => {
  const g = G.legacy(120, 0.25);
  const fr = G.snapFrames(g, 24, 96, "1/4");
  assert.deepStrictEqual(fr.slice(0, 4), [6, 18, 30, 42]);
  assert.strictEqual(G.nearest(g, 24, 20, "1/4"), 18);
  assert.strictEqual(G.nearest(g, 24, 20, "bar"), 6);
  assert.strictEqual(G.stepPoint(g, 24, 18, 1, "1/4"), 30);
  assert.strictEqual(G.stepPoint(g, 24, 18, -1, "1/4"), 6);
  assert.strictEqual(G.stepPoint(g, 24, 6, 1, "bar"), 54);
});

test("makeConstant flattens multi-anchor grid using current section tempo and phase", () => {
  const g = two();                                                       // section 0: 120 BPM (0.5s), section 1: 160 BPM (0.375s)
  const c0 = G.makeConstant(g, 4);
  assert.strictEqual(c0.anchors.length, 2);
  near(G.bpmAt(c0, 0), 120, 1e-3);
  near(G.timeOf(c0, 4), 3, 1e-3);
  const c1 = G.makeConstant(g, 12);
  assert.strictEqual(c1.anchors.length, 2);
  near(G.bpmAt(c1, 0), 160, 1e-3);
  near(G.timeOf(c1, 12), 6.5, 1e-3);
  assert.strictEqual(G.makeConstant(c0, 0), null);                       // already constant
});
