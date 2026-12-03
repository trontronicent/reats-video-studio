// The computed transitions of the preview (static/editor_xfade.js) against ffmpeg's xfade.  Run:  node --test tests/editor_xfade.test.cjs
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const { spawnSync } = require("node:child_process");
const X = require("../static/editor_xfade.js");

const W = 96, H = 64, N = 20;
/** two opaque pictures with edges and gradients, so that wrong shapes, blocks or blur show up */
const picture = fn => { const d = Buffer.alloc(W * H * 4); for (let y = 0, i = 0; y < H; y++) for (let x = 0; x < W; x++, i += 4) { d.set(fn(x, y), i); d[i + 3] = 255; } return d; };
const A = picture((x, y) => [x * 2 + 20, ((x >> 3) + (y >> 3)) & 1 ? 220 : 40, y * 3]);
const B = picture((x, y) => [40, 255 - x * 2, ((x - 48) ** 2 + (y - 32) ** 2 < 500) ? 240 : 60]);

const ffmpeg = process.env.FFMPEG || "ffmpeg";
const have = spawnSync(ffmpeg, ["-version"]).status === 0;
function reference(type) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "xf-"));
  try {
    const files = [A, B].map((d, i) => { const f = path.join(dir, i + ".raw"); fs.writeFileSync(f, Buffer.concat(Array(N + 2).fill(d))); return f; });
    const input = f => ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", W + "x" + H, "-r", String(N), "-i", f];
    const r = spawnSync(ffmpeg, ["-v", "error", ...input(files[0]), ...input(files[1]),
      "-filter_complex", `[0]format=gbrp[a];[1]format=gbrp[b];[a][b]xfade=transition=${type}:duration=1:offset=0,format=rgb24`,
      "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], { maxBuffer: 1 << 27 });
    assert.strictEqual(r.status, 0, String(r.stderr));
    return n => r.stdout.subarray(n * W * H * 3, (n + 1) * W * H * 3);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
}
function difference(type, n, ref) {
  const out = X.mix(type, n / N, A, B, W, H, new Uint8ClampedArray(W * H * 4)), r = ref(n);
  let sum = 0;
  for (let i = 0; i < W * H; i++) for (let c = 0; c < 3; c++) sum += Math.abs(out[i * 4 + c] - r[i * 3 + c]);
  return sum / (W * H * 3);
}

for (const type of ["fadeblack", "fadewhite", "dissolve", "circleopen", "circleclose", "radial", "smoothleft", "smoothright", "pixelize", "zoomin", "hblur"]) {
  test(`${type} looks like the export`, { skip: !have && "no ffmpeg" }, () => {
    const ref = reference(type);
    for (const n of [4, 10, 15]) {
      const d = difference(type, n, ref);
      assert.ok(d < (type === "dissolve" ? 12 : 3), `${type} at ${n}/${N}: mean difference ${d.toFixed(2)}`);
    }
  });
}

test("an empty side stays transparent and the other keeps its colours", () => {
  const none = new Uint8ClampedArray(W * H * 4);
  const out = X.mix("smoothleft", 0.5, A, none, W, H, new Uint8ClampedArray(W * H * 4));
  assert.deepStrictEqual([...out.subarray(0, 4)], [...A.subarray(0, 4)]);       // left edge still a
  assert.strictEqual(out[(W - 1) * 4 + 3], 0);                                  // right edge already gone
});
