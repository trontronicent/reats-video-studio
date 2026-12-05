// Run: node --test tests/pose_model.test.cjs
const test = require("node:test");
const assert = require("node:assert");
const M = require("../static/pose_model.js");

const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

test("presets are complete and lie on the canvas", () => {
  for (const name of ["stand", "tpose", "arms_up", "hips", "wave", "point", "walk", "run", "sit", "kneel", "jump", "back"]) {
    const p = M.preset(name, 768, 448);
    assert.strictEqual(p.body.length, 18, name);
    for (const q of p.body) if (q) assert.ok(q[0] >= 0 && q[0] <= 768 && q[1] >= 0 && q[1] <= 448, name + " " + q);
  }
});

test("dragging a joint takes the limb along and keeps bone lengths", () => {
  const p = M.preset("stand", 768, 768), forearm = dist(p.body[3], p.body[4]);
  const before = p.body[4].slice();
  M.moveJoint(p, 3, p.body[3][0] + 40, p.body[3][1] - 20, "chain");
  assert.ok(Math.abs(dist(p.body[3], p.body[4]) - forearm) < 0.05);
  assert.ok(dist(p.body[4], before) > 30);
  const wrist = p.body[4].slice();
  M.moveJoint(p, 3, 10, 10, "single");
  assert.deepStrictEqual(p.body[4], wrist);
});

test("mirror twice gives the original figure", () => {
  const p = M.preset("wave", 768, 768), q = M.clone(p);
  M.mirror(q); assert.notDeepStrictEqual(q.body, p.body);
  M.mirror(q);
  p.body.forEach((a, i) => a && assert.ok(dist(a, q.body[i]) < 0.05, "joint " + i));
});

test("interpolation swings joints around their parent", () => {
  const a = M.preset("stand", 768, 768), b = M.clone(a);
  const len = dist(a.body[2], a.body[3]);
  M.moveJoint(b, 3, b.body[2][0], b.body[2][1] - len, "rotate");
  const m = M.mixPerson(a, b, 0.5);
  assert.ok(Math.abs(dist(m.body[2], m.body[3]) - len) < 0.2);
});

test("keyframes: lookup, insert and OpenPose JSON round trip", () => {
  const doc = M.normDoc({ w: 640, h: 640, keys: [{ sec: 2, people: [M.preset("arms_up", 640, 640)] }, { sec: 0, people: [M.preset("stand", 640, 640)] }] });
  assert.deepStrictEqual(doc.keys.map(k => k.sec), [0, 2]);
  const i = M.ensureKey(doc, 1);
  assert.strictEqual(i, 1); assert.strictEqual(doc.keys.length, 3); assert.strictEqual(M.keyAt(doc, 1), 1);
  const back = M.fromJson(M.toOpenPose(doc.keys[0].people, 640, 640));
  assert.strictEqual(back.w, 640);
  assert.ok(dist(back.keys[0].people[0].body[4], doc.keys[0].people[0].body[4]) < 0.05);
});

test("fitting into another canvas scales uniformly and centres", () => {
  const doc = M.normDoc({ w: 500, h: 500, keys: [{ sec: 0, people: [{ body: [[0, 0], [500, 500]] }] }] });
  const f = M.fitInto(doc, 1000, 500);
  assert.deepStrictEqual(f.keys[0].people[0].body[0], [250, 0]);
  assert.deepStrictEqual(f.keys[0].people[0].body[1], [750, 500]);
});

test("head off draws neither head joints, their bones nor face dots", () => {
  const p = M.preset("stand", 512, 512);
  p.face = [[256, 90], [260, 95]];
  const count = opts => {
    let shapes = 0;
    const g = { beginPath() { }, ellipse() { shapes++; }, arc() { shapes++; }, fill() { }, moveTo() { }, lineTo() { }, stroke() { } };
    M.draw(g, [p], 512, 512, 0, 0, 1, opts);
    return shapes;
  };
  const bare = M.clone(p);
  for (const j of [0, 14, 15, 16, 17]) bare.body[j] = null;
  bare.face = [];
  const off = count({ head: false });
  assert.strictEqual(off, (() => { const q = p.body; p.body = bare.body; const f = p.face; p.face = []; const n = count({}); p.body = q; p.face = f; return n; })());
  assert.strictEqual(count({}) - off, 5 + 5 + 2);        // five head joints, five head bones, two face dots
});

test("legs off leaves out knees, ankles and the bones to them", () => {
  const p = M.preset("stand", 512, 512);
  const count = opts => {
    let shapes = 0;
    const g = { beginPath() { }, ellipse() { shapes++; }, arc() { shapes++; }, fill() { }, moveTo() { }, lineTo() { }, stroke() { } };
    M.draw(g, [p], 512, 512, 0, 0, 1, opts);
    return shapes;
  };
  assert.strictEqual(count({}) - count({ legs: false }), 4 + 4);   // four joints, four bones; the hips stay
});

test("fitFigures brings every keyframe into the canvas, scaled together", () => {
  const p = M.preset("stand", 500, 500), q = M.clone(p);
  M.translate(q, 900, 0);                                  // second keyframe far outside
  const doc = { w: 500, h: 500, keys: [{ sec: 0, people: [p] }, { sec: 1, people: [q] }] };
  assert.ok(M.outside(doc) > 0);
  const before = M.bbox(doc.keys[0].people[0]).h;
  M.fitFigures(doc);
  assert.strictEqual(M.outside(doc), 0);
  const b = M.docBounds(doc);
  assert.ok(Math.abs(b.x - 30) < 1e-6 && Math.abs(b.w - 440) < 1e-6);
  const a = M.bbox(doc.keys[0].people[0]).h, c = M.bbox(doc.keys[1].people[0]).h;
  assert.ok(a < before && Math.abs(a - c) < 1e-6);         // same factor everywhere
});
