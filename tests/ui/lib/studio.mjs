// A throwaway copy of the studio for the browser tests: code only (no library, drafts or results), its own .env with
// a free port, empty dummy folders for ComfyUI and the output, and ComfyUI never started. The real studio, its data and
// the real ComfyUI folder are never touched. Every copy carries a marker file, so a copy left behind by an aborted run is
// recognised and removed by the next run (never a folder without the marker).
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
export const TMP_ROOT = path.join(os.tmpdir(), "reats-studio-ui-tests");
const MARKER = ".reats-ui-test-copy";

// top-level entries of the studio folder that are user data, runtime output or not needed to run it
const SKIP_TOP = new Set([".git", ".env", "drafts", "lib_images", "img_library", "audio_lib", "results", "screenshots",
  "docs", "tests", "installer_testlab", "thumbs", "trash", "backups", "editor_projects", "editor_cache", "library.json",
  "image_library.json", "audio_library.json", "poses.json", "settings.json", "venv", ".venv", "models", "dist",
  ".installer_runtime", ".claude", "CODE_REVIEW.md"]);
const SKIP_ANY = new Set(["__pycache__", "node_modules", ".pytest_cache"]);
// copied in "real library" mode (UI_LIB=real): the lists and thumbnails, not the media files themselves
const REAL_LIB = ["library.json", "image_library.json", "audio_library.json", "editor_projects", "thumbs"];

/** KEY=VALUE lines of a .env file (comments and blank lines skipped, surrounding quotes removed) */
export function readEnv(file) {
  const out = {};
  if (!fs.existsSync(file)) return out;
  for (const line of fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "").split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$/);
    if (!m || line.trim().startsWith("#")) continue;
    out[m[1]] = m[2].replace(/^"(.*)"$/, "$1").replace(/^'(.*)'$/, "$1");
  }
  return out;
}

/** Python, ffmpeg and ffprobe of this machine, from the studio's real .env (written by the installer) */
export function tools() {
  const env = readEnv(path.join(REPO, ".env"));
  const win = process.platform === "win32";
  const inVenv = dir => win ? path.join(dir, "Scripts", "python.exe") : path.join(dir, "bin", "python");
  // STUDIO_PYTHON may also name the venv folder
  const exe = p => p && fs.existsSync(p) && fs.statSync(p).isDirectory() ? inVenv(p) : p;
  const pick = (key, ...fallbacks) => [exe(env[key]), ...fallbacks].find(p => p && fs.existsSync(p)) || "";
  const python = pick("STUDIO_PYTHON", inVenv(path.join(REPO, "..", "venv")), inVenv(path.join(REPO, "venv")));
  const ffmpeg = pick("FFMPEG_PATH") || "ffmpeg";
  const ffprobe = pick("FFPROBE_PATH") || (ffmpeg !== "ffmpeg" ? path.join(path.dirname(ffmpeg), win ? "ffprobe.exe" : "ffprobe") : "ffprobe");
  if (!python) throw new Error(`No studio Python found. Run ${win ? "install.bat" : "./install.sh"} once (it writes STUDIO_PYTHON into .env).`);
  return { python, ffmpeg, ffprobe };
}

function alive(pid) {
  if (!pid) return false;
  try { process.kill(pid, 0); return true; } catch (e) { return e.code === "EPERM"; }
}

function killTree(pid) {
  if (!pid) return;
  if (process.platform === "win32") spawnSync("taskkill", ["/PID", String(pid), "/T", "/F"], { stdio: "ignore" });
  else try { process.kill(-pid, "SIGKILL"); } catch (e) { try { process.kill(pid, "SIGKILL"); } catch (e2) { } }   // the group (detached)
}

function rmrf(dir) {
  for (let i = 0; i < 8; i++) {
    try { fs.rmSync(dir, { recursive: true, force: true }); return; }
    catch (e) { spawnSync(process.execPath, ["-e", "setTimeout(()=>{},250)"]); }   // files still locked by the dying server
  }
}

/** remove copies of earlier runs whose server is gone (only folders that carry the marker) */
export function cleanupStale() {
  if (!fs.existsSync(TMP_ROOT)) return;
  for (const name of fs.readdirSync(TMP_ROOT)) {
    const dir = path.join(TMP_ROOT, name), mark = path.join(dir, MARKER);
    if (!fs.existsSync(mark)) continue;
    let pid = 0;
    try { pid = JSON.parse(fs.readFileSync(mark, "utf8")).pid; } catch (e) { }
    if (alive(pid)) continue;
    rmrf(dir);
  }
}

function freePort() {
  return new Promise((res, rej) => {
    const s = net.createServer();
    s.once("error", rej);
    s.listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => res(port)); });
  });
}

function copyCode(dst) {
  fs.cpSync(REPO, dst, {
    recursive: true,
    filter: src => {
      const rel = path.relative(REPO, src);
      if (!rel) return true;
      const parts = rel.split(path.sep);
      if (parts.length === 1 && (SKIP_TOP.has(parts[0]) || parts[0].startsWith(".env"))) return false;
      return !parts.some(p => SKIP_ANY.has(p));
    },
  });
}

const sleep = ms => new Promise(r => setTimeout(r, ms));
const tail = (file, n = 25) => { try { return fs.readFileSync(file, "utf8").split(/\r?\n/).slice(-n).join("\n"); } catch (e) { return "(no log)"; } };

/**
 * Start a throwaway studio. lib: "fixtures" (empty, to be seeded) or "real" (copy of the real library lists).
 * Returns { url, port, dir, out, comfy, pid, stop() }.
 */
export async function launchStudio({ lib = "fixtures", tag = "w" } = {}) {
  const t = tools();
  fs.mkdirSync(TMP_ROOT, { recursive: true });
  const dir = fs.mkdtempSync(path.join(TMP_ROOT, tag + "-"));
  fs.writeFileSync(path.join(dir, MARKER), JSON.stringify({ pid: 0, created: Date.now() }));
  const app = path.join(dir, "studio"), comfy = path.join(dir, "comfy"), out = path.join(dir, "out");
  copyCode(app);
  for (const d of [path.join(comfy, "input"), path.join(comfy, "output"), path.join(comfy, "models"), out]) fs.mkdirSync(d, { recursive: true });
  if (lib === "real") for (const name of REAL_LIB) {
    const src = path.join(REPO, name);
    if (fs.existsSync(src)) fs.cpSync(src, path.join(app, name), { recursive: true });
  }
  const port = await freePort(), comfyPort = await freePort();
  const env = {
    STUDIO_PYTHON: t.python, FFMPEG_PATH: t.ffmpeg, FFPROBE_PATH: t.ffprobe,
    STUDIO_PORT: port, COMFYUI_PORT: comfyPort, COMFYUI_DIR: comfy, COMFYUI_MANAGED: "false", COMFYUI_EXTRA_ARGS: "",
    STUDIO_OUTPUT_DIR: out, STUDIO_LANG: "en", MODEL_SEARCH_PATHS: "", FACESWAP_MODEL_DIRS: "",
    STUDIO_FLUX_PYTHON: "", STUDIO_UPDATE_CHECK: "0",              // never ask GitHub from a test
  };
  fs.writeFileSync(path.join(app, ".env"), Object.entries(env).map(([k, v]) => `${k}=${v}`).join("\n") + "\n");
  // values of the real environment would win over the .env (the studio lets OS variables override it)
  const procEnv = { ...process.env, PYTHONDONTWRITEBYTECODE: "1", PYTHONIOENCODING: "utf-8" };
  for (const k of Object.keys(env)) delete procEnv[k];
  delete procEnv.HF_TOKEN;
  const logOut = path.join(dir, "server.out.log"), logErr = path.join(dir, "server.err.log");
  const child = spawn(t.python, ["server.py"], {
    cwd: app, env: procEnv, windowsHide: true, detached: process.platform !== "win32",   // Linux: own process group
    stdio: ["ignore", fs.openSync(logOut, "a"), fs.openSync(logErr, "a")],
  });
  fs.writeFileSync(path.join(dir, MARKER), JSON.stringify({ pid: child.pid, created: Date.now() }));
  const url = `http://127.0.0.1:${port}`;
  const stop = async () => { killTree(child.pid); await sleep(300); rmrf(dir); };
  let exited = null;
  child.on("exit", code => { exited = code; });
  const t0 = Date.now();
  for (;;) {
    if (exited !== null) { const msg = tail(logErr) || tail(logOut); await stop(); throw new Error(`The test studio quit at start (code ${exited}):\n${msg}`); }
    try { const r = await fetch(url + "/api/status", { signal: AbortSignal.timeout(1500) }); if (r.ok) break; } catch (e) { }
    if (Date.now() - t0 > 30000) { const msg = tail(logErr) + "\n" + tail(logOut); await stop(); throw new Error(`The test studio did not answer within 30 s:\n${msg}`); }
    await sleep(250);
  }
  return { url, port, dir, app, out, comfy, pid: child.pid, lib, stop };
}
