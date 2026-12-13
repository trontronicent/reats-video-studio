// Tiny test media, made once with ffmpeg and cached, then put into a test studio through its own upload endpoints.
// Going through the endpoints keeps the stored data in the format the current code writes; nothing is hand-written.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { REPO, TMP_ROOT, tools } from "./studio.mjs";

const MEDIA_VERSION = "m3";                      // bump when the list below changes, so the cache is rebuilt
export const MEDIA_DIR = path.join(TMP_ROOT, "media-" + MEDIA_VERSION);

// name -> ffmpeg arguments (output file appended)
const RECIPES = {
  "clip_landscape.mp4": ["-f", "lavfi", "-i", "testsrc2=size=320x192:rate=24:duration=2", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"],
  "clip_silent.mp4": ["-f", "lavfi", "-i", "smptebars=size=320x192:rate=24:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p"],
  "clip_portrait.mp4": ["-f", "lavfi", "-i", "testsrc=size=192x320:rate=24:duration=2", "-f", "lavfi", "-i", "sine=frequency=330:duration=2",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"],
  "picture_a.png": ["-f", "lavfi", "-i", "testsrc2=size=256x256", "-frames:v", "1"],
  "picture_b.png": ["-f", "lavfi", "-i", "mandelbrot=size=320x192", "-frames:v", "1"],
  // 8 s at 120 BPM: a short click on every beat, so a beat grid has something to find. It starts right on a click on
  // purpose: such a 48 kHz WAV fools FFmpeg's format guess (common.av_open handles it)
  "beat_120.wav": ["-f", "lavfi", "-i", "aevalsrc=0.8*sin(2*PI*1000*t)*lt(mod(t\\,0.5)\\,0.03):s=48000:d=8", "-ac", "2"],
};

/** make the media once (cached across runs in the temp folder) */
export function ensureMedia() {
  const { ffmpeg } = tools();
  fs.mkdirSync(MEDIA_DIR, { recursive: true });
  for (const [name, args] of Object.entries(RECIPES)) {
    const file = path.join(MEDIA_DIR, name);
    if (fs.existsSync(file) && fs.statSync(file).size > 0) continue;
    const r = spawnSync(ffmpeg, ["-y", "-hide_banner", "-loglevel", "error", ...args, file], { encoding: "utf8" });
    if (r.status !== 0) throw new Error(`ffmpeg could not make ${name}: ${r.stderr || r.error}`);
  }
  return MEDIA_DIR;
}

async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(`${opts.method || "GET"} ${url}: ${r.status} ${j.error || ""}`);
  return j;
}
const postJson = (url, body) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const postRaw = (url, file) => api(url, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: fs.readFileSync(file) });

/**
 * Fill a fixture studio: three videos, two pictures, one song and one editor project that uses them.
 * Returns the ids the tests refer to.
 */
export async function seed(studio) {
  const base = studio.url, m = p => path.join(MEDIA_DIR, p);
  const videos = ["clip_landscape.mp4", "clip_silent.mp4", "clip_portrait.mp4"];
  for (const v of videos) await postRaw(`${base}/api/video/upload?name=${encodeURIComponent(v)}`, m(v));
  // the import runs in the background (probe, thumbnail): wait until every job is done
  const t0 = Date.now();
  for (;;) {
    const st = await api(`${base}/api/video/import/state`);
    const jobs = st.jobs || [];
    const bad = jobs.find(j => j.status === "error" || j.status === "cancelled");
    if (bad) throw new Error("video import failed: " + JSON.stringify(bad.error || bad.status));
    if (jobs.length >= videos.length && jobs.every(j => j.status === "ok")) break;
    if (Date.now() - t0 > 60000) throw new Error("video import did not finish: " + JSON.stringify(jobs));
    await new Promise(r => setTimeout(r, 200));
  }
  const pictures = [];
  for (const [name, cat] of [["picture_a.png", "characters"], ["picture_b.png", "scenes"]]) {
    const data = "data:image/png;base64," + fs.readFileSync(m(name)).toString("base64");
    pictures.push((await postJson(`${base}/api/images/upload`, { name, data, category: cat })).item);
  }
  const song = (await postRaw(`${base}/api/audio_lib/upload?name=${encodeURIComponent("Beat 120.wav")}`, m("beat_120.wav"))).item;
  const lib = (await api(`${base}/api/library`)).items;

  // an editor project with a video (and its sound), a picture and the song, built with the editor's own model
  const require = createRequire(import.meta.url);
  const M = require(path.join(REPO, "static", "editor_model.js"));
  const proj = await postJson(`${base}/api/editor/project/create`, { name: "UI Test", settings: { w: 1280, h: 704, fps: 24 } });
  const fps = proj.settings.fps, land = lib.find(i => /landscape/i.test(i.title || i.file || "")) || lib[0];
  const frames = sec => Math.max(1, Math.round(sec * fps));
  M.addAsset(proj, { type: "video", id: land.id, len: frames(land.sec || 2), audio: !!land.audio }, 0);
  M.addAsset(proj, { type: "image", id: pictures[0].id, len: frames(2) }, frames(land.sec || 2));
  M.addAsset(proj, { type: "audio", id: song.id, len: frames(4) }, 0);
  const saved = await postJson(`${base}/api/editor/project/save`, { project: proj, base_rev: proj.rev });
  if (saved.conflict) throw new Error("editor project could not be saved");
  return { videos: lib.map(i => i.id), landscape: land.id, pictures: pictures.map(p => p.id), song: song.id, project: proj.id };
}
