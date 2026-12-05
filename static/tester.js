/* Limit Tester tab: sweep resolution / duration upwards until a stop rule hits. */
const Tester = (() => {
  const { $, get, post, toast, esc, fmt, drawChart } = App;
  const LS = "vs_tester_v1";
  const DEF = {
    resolutions: "768x448, 960x544, 1280x704", orient: "as_entered", outer: "res", dur_start: 4, dur_step: 2, dur_max: 20, fps: 24, seed: 11, port: 8189,
    prompt: "Science fiction cinematic shot in deep space: a sleek grey military starship hovers against a dark nebula. It fires a rapid burst of bright blue pulse lasers from its forward cannons, each bolt streaking toward the camera with a flash of light. Audio: a low engine hum, then sharp synchronized pulse laser zaps, pew pew pew, exactly as each bolt fires, with a deep bass thump on every shot.",
    on_fail: "next_outer", prune: true, warmup: true, ram_guard: 0.5, step_timeout: 1800, slow_s: 0, soft_vram: 0, soft_ram: 0, max_steps: 0, max_total_min: 0,
    server_args: "", restart_on_fail: true, restart_each: false,
  };
  const PRESETS = ["512x320", "768x448", "960x544", "1280x704", "1536x864", "1920x1088"];
  const NUM = ["dur_start", "dur_step", "dur_max", "fps", "seed", "port", "ram_guard", "step_timeout", "slow_s", "soft_vram", "soft_ram", "max_steps", "max_total_min"];
  const CHK = ["prune", "warmup", "restart_on_fail", "restart_each"], TXT = ["resolutions", "orient", "outer", "prompt", "on_fail", "server_args"];
  const T = id => $("t_" + id);
  let S = null, sel = null, planAxes = null, planTimer = null, detailSig = "", timer = null;
  const lbl = s => t("tst.s_" + s);
  const tag = s => `<span class="tag ${s}">${lbl(s)}</span>`;
  const stepErr = s => s.error_key ? I18N.msg({ key: s.error_key, params: s.error_params, error: s.error }) : (s.error || "");

  function load() {
    let c = {}; try { c = JSON.parse(localStorage.getItem(LS) || "{}"); } catch (e) { } c = { ...DEF, ...c };
    for (const k of TXT) T(k).value = c[k]; for (const k of NUM) T(k).value = c[k]; for (const k of CHK) T(k).checked = !!c[k];
  }
  function cfg() {
    const c = {}; for (const k of TXT) c[k] = T(k).value; for (const k of NUM) c[k] = parseFloat(T(k).value || 0); for (const k of CHK) c[k] = T(k).checked;
    try { localStorage.setItem(LS, JSON.stringify(c)); } catch (e) { } return c;
  }
  function chips() {
    const cur = T("resolutions").value.toLowerCase().replace(/\s/g, "").split(/[,;\n]+/);
    T("resChips").innerHTML = PRESETS.map(p => `<span class="chip ${cur.includes(p) ? "on" : ""}" data-p="${p}" title="${t("tst.res_tip", { res: p })}">${p}</span>`).join("");
    T("resChips").querySelectorAll(".chip").forEach(el => el.onclick = () => {
      let l = T("resolutions").value.split(/[,;\n]+/).map(s => s.trim()).filter(Boolean); const p = el.dataset.p;
      l = l.map(s => s.toLowerCase()).includes(p) ? l.filter(s => s.toLowerCase() !== p) : l.concat(p); T("resolutions").value = l.join(", "); chips(); sched();
    });
  }
  const sched = () => { clearTimeout(planTimer); planTimer = setTimeout(plan, 250); };
  const resLabel = x => x.portrait ? `${x.label} ↕` : x.label;
  async function plan() {
    T("planErr").textContent = "";
    try {
      const p = await post("/api/tester/plan", cfg()); planAxes = p.axes; const a = p.axes;
      T("planBox").innerHTML = t("tst.plan", { n: p.runs, a: a.outer.length, b: a.inner.length }) + `<br>${loc(a.outer.map(x => x.label ? (a.outer_kind === "res" ? resLabel(x) : x.label) : "").join(" · "))}<br>${t("tst.inner")}: ${loc(a.inner.map(x => (a.outer_kind === "res" ? x.label : resLabel(x))).join(" · "))}`;
      if (S && S.status !== "running") drawMatrix();
    } catch (e) { T("planBox").textContent = "–"; T("planErr").textContent = e.message; }
  }

  function render() {
    const st = S.status, p = T("pill"); p.textContent = t("tst.st_" + st); p.className = "tag " + ({ running: "running", finished: "ok", failed: "error", stopped: "cancelled" }[st] || "queued");
    T("bStart").disabled = st === "running"; T("bStop").disabled = st !== "running";
    const total = S.axes ? S.axes.outer.length * S.axes.inner.length : 0, done = S.steps.filter(s => s.status !== "skipped").length;
    T("head").textContent = S.run_id ? t("tst.run") + " " + S.run_id : "";
    const nb = T("note"); nb.hidden = !S.note; if (S.note) nb.textContent = I18N.msg({ key: S.note.key, params: S.note.params });
    const last = S.samples[S.samples.length - 1] || [0, 0, 0, 0, 0, 0, 0], base = S.base || { vram: 0, ram: 0 }, cur = S.cur;
    const k = [[t("tst.k_vram"), `${fmt(last[1])} / ${fmt(S.vram_total, 0)} GiB`, `${t("tst.base")} ${fmt(base.vram, 1)}`],
      [t("tst.k_ram"), `${fmt(last[2])} / ${fmt(S.ram_total, 0)} GiB`, `${t("tst.base")} ${fmt(base.ram, 1)} · ${t("tst.free")} ${fmt(last[6])}`],
      [t("tst.k_proc"), `${fmt(last[4])} GiB`, `${t("tst.swap")} ${fmt(last[5])} GiB`],
      [t("tst.k_progress"), total ? `${done} / ${total}` : "–", cur ? `${t("tst.running_now")}: ${cur.w}x${cur.h}, ${fmt(cur.sec)} s` : ""],
      [t("tst.k_current"), cur ? `${fmt(S.now - cur.t0, 0)} s` : "–", cur ? `${t("tst.peak")} V ${fmt(cur.vram_peak)} · R ${fmt(cur.ram_peak)}` : ""]];
    T("kpis").innerHTML = k.map(x => `<div class="kpi"><span>${x[0]}</span><b>${x[1]}</b><span>${x[2]}</span></div>`).join("");
    redraw(); drawMatrix(); drawTable();
    T("log").textContent = S.log.join("\n"); T("log").scrollTop = 1e9;
  }
  function redraw() {
    if (!S) return; const bounds = S.steps.map(s => s.t0).concat(S.cur ? [S.cur.t0] : []);
    drawChart(T("chart"), S.samples, { vramTotal: S.vram_total, ramTotal: S.ram_total, guard: (S.cfg && S.cfg.ram_guard) || 0, bounds, span: 300 });
  }
  const loc = s => I18N.lang() === "de" ? String(s).replace(/(\d)\.(\d)/g, "$1,$2") : s;     // the server labels use a point
  function drawMatrix() {
    const a = S.axes || planAxes; if (!a) { T("matrix").innerHTML = `<div class="empty">${t("tst.no_run")}</div>`; return; }
    const by = {}; for (const s of S.steps) by[s.oi + "_" + s.ii] = s; const curk = S.cur ? S.cur.oi + "_" + S.cur.ii : null;
    const rowLab = x => loc(a.outer_kind === "res" ? resLabel(x) : x.label), colLab = x => loc(a.outer_kind === "res" ? x.label : resLabel(x));
    let h = `<table class="mx"><tr><th>${a.outer_kind === "res" ? t("tst.corner_res") : t("tst.corner_dur")}</th>${a.inner.map(x => `<th>${colLab(x)}</th>`).join("")}</tr>`;
    a.outer.forEach((o, oi) => {
      h += `<tr><th>${rowLab(o)}</th>`;
      a.inner.forEach((n, ii) => {
        const k = oi + "_" + ii, s = by[k]; let cls = "s-pending", tx = "";
        if (k === curk) { cls = "s-running"; tx = `${t("tst.s_running")}<br><small>${fmt(S.now - S.cur.t0, 0)} s</small>`; }
        else if (s) { cls = "s-" + s.status; tx = (s.status === "ok" || s.status === "limit") ? `${fmt(s.wall_s, 0)} s<br><small>V${fmt(s.vram_peak)} R${fmt(s.ram_peak, 0)}</small>` : lbl(s.status); }
        h += `<td><div class="cell ${cls}" data-k="${k}">${tx}</div></td>`;
      }); h += "</tr>";
    });
    T("matrix").innerHTML = h + "</table>"; T("mxhint").textContent = t("tst.mx_hint");
    T("matrix").querySelectorAll(".cell").forEach(c => c.onclick = () => { sel = c.dataset.k; detail(by[sel]); });
    if (sel) detail(by[sel] || null);
  }
  function detail(s) {
    const sig = s ? JSON.stringify(s) : ""; if (sig === detailSig) return; detailSig = sig; // keep <video> alive between polls
    if (!s) { T("detail").innerHTML = ""; return; }
    const v = s.file ? `<video controls ${App.prefs().loop ? "loop" : ""} src="/out/${s.file.split("/").map(encodeURIComponent).join("/")}"></video>` : "";
    const msg = stepErr(s);
    T("detail").innerHTML = `<dl class="detail"><dt>${t("tst.d_combo")}</dt><dd>${s.w}x${s.h} (${t("orient." + App.orient(s.w, s.h))}), ${fmt(s.sec)} s, ${s.frames} ${t("c.frames_word")} ${tag(s.status)}</dd>
      <dt>${t("tst.d_time")}</dt><dd>${fmt(s.wall_s)} s (${t("tst.d_internal")} ${fmt(s.exec_s)} s)</dd><dt>${t("detail.vram_peak")}</dt><dd>${fmt(s.vram_peak, 2)} GiB</dd>
      <dt>${t("detail.ram_peak")}</dt><dd>${fmt(s.ram_peak)} GiB (${t("tst.d_proc")} ${fmt(s.rss_peak)} GiB, ${t("tst.swap")} ${fmt(s.swap_peak)} GiB)</dd>
      <dt>${t("detail.gpu_avg")}</dt><dd>${s.util_avg ?? "–"} %</dd><dt>${t("detail.file")}</dt><dd>${s.file ? esc(s.file) + " (" + fmt(s.file_mb) + " MB)" : "–"}</dd>${msg ? `<dt>${t("tst.d_msg")}</dt><dd>${esc(msg)}</dd>` : ""}${v}</dl>`;
  }
  function drawTable() {
    const rows = S.steps.map(s => `<tr><td>${s.idx + 1}</td><td>${s.w}x${s.h}</td><td>${fmt(s.sec)} s</td><td>${s.frames}</td><td>${tag(s.status)}</td><td>${fmt(s.wall_s)}</td><td>${fmt(s.vram_peak, 2)}</td><td>${fmt(s.ram_peak)}</td><td>${fmt(s.rss_peak)}</td><td>${fmt(s.swap_peak)}</td><td>${s.util_avg ?? "–"}</td><td>${esc(stepErr(s))}</td></tr>`).join("");
    T("tbl").innerHTML = `<tr><th>#</th><th>${t("tst.h_res")}</th><th>${t("tst.h_dur")}</th><th>${t("tst.h_frames")}</th><th>Status</th><th>${t("tst.h_time")}</th><th>VRAM GiB</th><th>RAM GiB</th><th>${t("tst.h_proc")}</th><th>${t("tst.h_swap")}</th><th>GPU %</th><th>${t("tst.d_msg")}</th></tr>${rows}`;
  }

  // Saved sweeps (video_studio\results\run_*.json): newest first, pick one to view it again after a restart or "Clear".
  let runsSig = "", prevStatus = "";
  async function loadRuns(force) {
    try {
      const j = await get("/api/tester/runs"), sig = JSON.stringify(j.runs) + (S ? S.run_id : "");
      if (sig === runsSig && !force) return; runsSig = sig;
      const cur = S && S.run_id;
      T("runs").innerHTML = `<option value="">${t("tst.saved_runs", { n: j.runs.length })}</option>` + j.runs.map(r =>
        `<option value="${r.id}" ${r.id === cur ? "selected" : ""}>${r.id.slice(9, 11)}:${r.id.slice(11, 13)} · ${t("tst.n_steps", { n: r.steps })} · ${r.status} · ${esc(r.res.slice(0, 28))}</option>`).join("");
    } catch (e) { }
  }
  let active = false;
  async function tick() {
    if (active) {
      try {
        S = await get("/api/tester/state"); render();
        if (S.status !== prevStatus) { prevStatus = S.status; loadRuns(true); } else loadRuns(false);
      } catch (e) { }
    }
    timer = setTimeout(tick, active && S && S.status === "running" ? 700 : 1500);
  }
  // saved or factory values follow COMFYUI_PORT / COMFYUI_EXTRA_ARGS from .env
  async function envDefaults() {
    try {
      const d = (await get("/api/options")).defaults;
      if (+T("port").value === DEF.port) T("port").value = d.port;
      if (!T("server_args").value) T("server_args").value = d.server_args;
    } catch (e) { }
  }
  function init() {
    load(); chips(); plan(); envDefaults();
    document.querySelectorAll("#tab-tester input, #tab-tester select, #tab-tester textarea").forEach(el => el.addEventListener("input", () => { cfg(); sched(); if (el.id === "t_resolutions") chips(); }));
    T("bStart").onclick = async () => { try { sel = null; detailSig = ""; await post("/api/tester/start", cfg()); } catch (e) { toast(e.message, true); } };
    T("bStop").onclick = () => post("/api/tester/stop"); T("bClear").onclick = () => post("/api/tester/clear");
    T("runs").onchange = async e => {
      if (!e.target.value) return;
      try { sel = null; detailSig = ""; await post("/api/tester/load", { id: e.target.value }); S = await get("/api/tester/state"); render(); loadRuns(true); }
      catch (err) { toast(err.message, true); }
    };
    T("bCsv").onclick = () => location = "/api/tester/export.csv"; T("bJson").onclick = () => location = "/api/tester/export.json";
    window.addEventListener("vs:lang", () => { plan(); if (S) { render(); loadRuns(true); } });  // no state before the tab was opened once
    tick();
  }
  return { init, redraw, activate: () => { active = true; clearTimeout(timer); tick(); }, deactivate: () => { active = false; } };
})();
