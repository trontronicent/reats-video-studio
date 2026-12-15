/* Reat's Video Studio Visual Browser Installer · Frontend State Machine & Live SSE UI */
(() => {
  const TOKEN = window.__INSTALLER_TOKEN__ || "";
  const STEPS = [
    { id: 0, key: "nav.s0" },
    { id: 1, key: "nav.s1" },
    { id: 2, key: "nav.s2" },
    { id: 3, key: "nav.s3" },
    { id: 4, key: "nav.s4" },
    { id: 5, key: "nav.s5" },
    { id: 6, key: "nav.s6" },
    { id: 7, key: "nav.s7" },
  ];

  const S = {
    lang: "en",
    dict: {},
    expert: false,
    step: 0,
    boot: null,
    // Wizard configuration state
    cfg: {
      mode: "fresh", // fresh | config_only | repair_venv | manage_models
      cuda_wheel: "cu128",
      venv_action: "create", // create | existing
      venv_dir: "",
      python_path: "",
      venv_readonly: false,
      recreate_venv: false,
      reinstall_torch: false,
      install_image_faceswap_pkgs: true,
      comfy_action: "existing", // existing | install | manual
      comfy_dir: "",
      comfy_port: 8189,
      comfy_extra_args: "",
      install_custom_nodes: [],
      model_search_paths: [],
      download_models: [],
      hf_token: "",
      hf_home: "",
      output_dir: "",
      studio_port: 8190,
      ffmpeg_path: "",
      cleanup: null, // { uploads_days, ... } only while the studio has no settings.json yet
    },
    probes: {
      python: null,
      comfy: null,
      models: null,
      output: null,
      studio_port: null,
      hf_test: null,
    },
    job: null,
    showLogs: false,
    sse: null,
    uiError: null,
    validation: null,
    visited: new Set([0]),
    stepGen: 0,
    outEdited: false,
    launchUrl: "",
    profileToken: "",
    profileCopied: false,
  };

  // identifies this page to the server, which stops itself once the page is closed
  const CLIENT = Math.random().toString(36).slice(2) + Date.now().toString(36);
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function t(key, params = {}) {
    // the server cannot name an unknown program in the user's language
    if (params.service === "") params = { ...params, service: t("s5.port_other") };
    // {launcher} is install.bat or install.sh, as the probes report it
    params = { launcher: (S.boot && S.boot.system && S.boot.system.launcher) || "install.bat", ...params };
    let txt = S.dict[key] || key;
    for (const [k, v] of Object.entries(params)) {
      txt = txt.replaceAll(`{${k}}`, String(v));
    }
    return txt;
  }

  const validPort = (v) => Number.isInteger(Number(v)) && Number(v) >= 1024 && Number(v) <= 65535;
  const portValue = (raw) => (raw.trim() === "" ? "" : Number(raw));

  // paths for the machine the installer runs on (the page may be open in a Windows browser while it runs on Linux)
  const onWindows = () => !(S.boot && S.boot.system && S.boot.system.is_windows === false);
  function pjoin(base, ...parts) {
    const sep = onWindows() ? "\\" : "/";
    return [String(base).replace(/[\\/]+$/, ""), ...parts.map((p) => p.replace(/[\\/]/g, sep))].join(sep);
  }
  const samePath = (a, b) => onWindows() ? a.toLowerCase() === b.toLowerCase() : a === b;

  // the output folder follows the ComfyUI folder until the user picks their own
  function setComfyDir(dir) {
    S.cfg.comfy_dir = dir;
    S.probes.comfy = null;
    if (!S.outEdited) {
      S.cfg.output_dir = dir ? pjoin(dir, "output") : "";
      S.probes.output = null;
    }
  }

  function detectBrowserLang() {
    const langs = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || "en"];
    for (const l of langs) {
      if (String(l).toLowerCase().startsWith("de")) return "de";
    }
    return "en";
  }

  async function loadLang(lang, doRender = true) {
    S.lang = lang === "de" ? "de" : "en";
    const r = await fetch(`/i18n/${S.lang}.json`);
    S.dict = await r.json();
    document.documentElement.lang = S.lang;
    $("lang_sel").value = S.lang;
    applyStaticI18n();
    if (doRender && S.boot) render();
  }

  function applyStaticI18n() {
    document.title = t("app.title");
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
  }

  async function api(path, body = null) {
    const opts = body === null
      ? { method: "GET" }
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Installer-Token": TOKEN },
          body: JSON.stringify(body),
        };
    try {
      const r = await fetch(path, opts);
      const data = await r.json().catch(() => ({ ok: false, error: `HTTP ${r.status}` }));
      if (!r.ok) {
        if (data && data.validation) {
          S.validation = data.validation;
        } else if (r.status === 403 && data && data.error === "invalid_session_token") {
          S.uiError = {
            title_key: "err.session_expired_title",
            msg_key: "err.session_expired_msg",
            hint_key: "err.session_expired_hint",
            detail: "invalid_session_token (HTTP 403)",
            reload: true,
          };
        } else if (data && data.title_key) {
          S.uiError = data;
        } else {
          S.uiError = {
            title_key: "err.generic_title",
            msg_key: "err.generic_msg",
            hint_key: "err.generic_hint",
            detail: (data && (data.detail || data.error)) || `HTTP ${r.status}`,
          };
        }
        renderStage();
      }
      return data;
    } catch (e) {
      S.uiError = {
        title_key: "err.server_lost_title",
        msg_key: "err.server_lost_msg",
        hint_key: "err.server_lost_hint",
        detail: String(e),
      };
      renderStage();
      return { ok: false, error: String(e) };
    }
  }

  async function browseFolder(title, initial = "") {
    const res = await api("/api/browse_folder", { title, initial });
    if (res.no_dialog) alert(t("ui.no_dialog"));      // no desktop (SSH) or no dialog program: the field takes typed paths
    return res.path || "";
  }

  function connectSSE() {
    if (S.sse) S.sse.close();
    const es = new EventSource(`/api/events?client=${CLIENT}`);
    es.addEventListener("state", (ev) => {
      try {
        S.job = JSON.parse(ev.data);
        if (S.step === 1 || S.step === 6 || S.step === 7) renderStage();
        if (S.step === 6 && S.job.status === "done" && S.job.mode !== "cuda_download") {
          S.step = 7;
          render();
        }
      } catch (_) {}
    });
    es.addEventListener("log", (ev) => {
      try {
        const { line } = JSON.parse(ev.data);
        if (S.job) {
          S.job.logs = (S.job.logs || []).concat([line]).slice(-400);
          const lb = $("live_log");
          if (lb) {
            lb.textContent = S.job.logs.join("\n");
            lb.scrollTop = lb.scrollHeight;
          }
        }
      } catch (_) {}
    });
    S.sse = es;
  }

  /** closing the page now would lose something: a running job, or a setup that was started but not finished */
  function unfinished() {
    if (S.leaving) return false;
    if (S.job && S.job.status === "running") return true;
    return S.step > 0 && S.step < 7;
  }
  window.addEventListener("beforeunload", (e) => {
    if (!unfinished()) return;
    e.preventDefault();
    e.returnValue = "";          // browsers show their own wording
  });
  window.addEventListener("pagehide", () => {
    navigator.sendBeacon(`/api/bye?token=${encodeURIComponent(TOKEN)}&client=${CLIENT}`);
  });

  function visibleSteps() {
    const m = S.cfg.mode;
    if (m === "config_only") return [0, 3, 4, 5, 6, 7];
    if (m === "repair_venv") return [0, 1, 2, 6, 7];
    if (m === "manage_models") return [0, 3, 4, 6, 7];
    return [0, 1, 2, 3, 4, 5, 6, 7];
  }

  // the cleanup suggestion only travels with the modes that show step 5
  const installRequest = () => ({ ...S.cfg, cleanup: visibleSteps().includes(5) ? S.cfg.cleanup : null, lang: S.lang });

  function tierText(req) {
    if (!req || !req.tier) return t("s1.tier_good");
    if (req.tier === "unsupported" && Array.isArray(req.tier_reasons) && req.tier_reasons.length) {
      const reasons = req.tier_reasons.map(r => t("s1.tier_reason_" + r)).join(", ");
      return t("s1.tier_unsupported_reasons", { reasons });
    }
    return t(`s1.tier_${req.tier}`);
  }

  function getStepIssues(stepId) {
    const errs = [];
    const warns = [];
    if (!S.boot) return { errs, warns };

    if (stepId === 1) {
      const tier = S.boot.requirements && S.boot.requirements.tier;
      if (tier === "unsupported") warns.push(tierText(S.boot.requirements));
      else if (tier === "limited") warns.push(t("s1.tier_limited"));
    }

    if (stepId === 2) {
      // a broken venv is exactly what "recreate" repairs: the probe must not block it
      const recreating = S.cfg.mode === "repair_venv" && S.cfg.recreate_venv;
      if (recreating) {
        // checked by the server before the install starts
      } else if (S.cfg.venv_action === "existing") {
        if (!S.cfg.python_path.trim()) {
          errs.push(t("val.python_missing", { path: "(empty)" }));
        } else if (S.probes.python && (!S.probes.python.exists || !S.probes.python.version_ok || S.probes.python.error)) {
          errs.push(t("val.python_incompatible", {
            path: S.cfg.python_path,
            ver: S.probes.python.version || S.probes.python.error || "?",
          }));
        } else if (S.probes.python && S.probes.python.conflicts && S.probes.python.conflicts.length) {
          warns.push(t("val.existing_venv_conflicts", { count: S.probes.python.conflicts.length }));
        }
      } else if (!S.cfg.venv_dir.trim()) {
        errs.push(t("val.venv_not_writable", { path: "(empty)" }));
      }
    }

    if (stepId === 3) {
      if (!validPort(S.cfg.comfy_port)) errs.push(t("val.port_invalid", { port: S.cfg.comfy_port }));
      if (S.cfg.comfy_action === "install") {
        if (!S.boot.tools.git.installed) errs.push(t("val.git_required_comfy"));
        if (!S.cfg.comfy_dir.trim()) errs.push(t("val.comfy_not_writable", { path: "(empty)" }));
      } else {
        if (!S.cfg.comfy_dir.trim()) {
          errs.push(t("val.comfy_not_found", { path: "(empty)" }));
        } else if (S.probes.comfy) {
          const c = S.probes.comfy;
          if (!c.exists || c.error) {
            errs.push(t("val.comfy_not_found", { path: S.cfg.comfy_dir }));
          } else {
            if (c.missing_native_nodes && c.missing_native_nodes.length) {
              errs.push(t("val.comfy_missing_nodes", { nodes: c.missing_native_nodes.slice(0, 5).join(", ") }));
            }
            if (c.port && !c.port.free && c.port.service !== "comfyui") {
              errs.push(t("val.comfy_port_busy", { port: c.port.port }));
            }
          }
        }
      }
    }

    if (stepId === 4) {
      const models = (S.probes.models && S.probes.models.models) || S.boot.manifest.models || [];
      const gatedPicked = models
        .filter((m) => S.cfg.download_models.includes(m.id) && m.gated)
        .map((m) => m.name);
      if (gatedPicked.length && !S.cfg.hf_token.trim() && !S.boot.has_hf_token) {
        errs.push(t("val.gated_needs_token", { models: gatedPicked.join(", ") }));
      }
    }

    if (stepId === 5) {
      if (!S.cfg.output_dir.trim()) {
        errs.push(t("val.out_not_writable", { path: "(empty)" }));
      } else if (S.probes.output && !S.probes.output.writable) {
        errs.push(t("val.out_not_writable", { path: S.cfg.output_dir }));
      } else if (S.probes.output && S.probes.output.free_gb < 15) {
        warns.push(t("val.out_low_space", { free: S.probes.output.free_gb, drive: S.probes.output.drive || "" }));
      }
      if (!validPort(S.cfg.studio_port)) {
        errs.push(t("val.port_invalid", { port: S.cfg.studio_port }));
      } else if (Number(S.cfg.studio_port) === Number(S.cfg.comfy_port)) {
        errs.push(t("val.same_port", { port: S.cfg.studio_port }));
      } else if (S.probes.studio_port && !S.probes.studio_port.free && S.probes.studio_port.service !== "video_studio") {
        errs.push(t("val.studio_port_busy", { port: S.cfg.studio_port, service: S.probes.studio_port.service === "comfyui" ? "ComfyUI" : t("s5.port_other") }));
      }
      if (S.cfg.cleanup && Object.entries(S.cfg.cleanup).some(([k, v]) => !cleanupOk(k, v))) errs.push(t("s5.cl_invalid"));
    }

    return { errs, warns };
  }

  function getStepStatus(stepId) {
    const finishReady = S.job && S.job.status === "done" && S.job.mode !== "cuda_download";
    if (stepId === 7) return finishReady ? "done" : "locked";
    const { errs, warns } = getStepIssues(stepId);
    if (errs.length) return "err";
    if (stepId === 6 && S.job && S.job.status === "error" && S.job.mode !== "cuda_download") return "err";
    if (stepId === 6 && finishReady) return "done";
    if (S.visited.has(stepId) && stepId !== S.step) {
      if (warns.length) return "warn";
      return "done";
    }
    if (warns.length && stepId === S.step) return "warn";
    return "pending";
  }

  function getAllBlockingSteps() {
    const vis = visibleSteps().filter((id) => id < 6);
    return vis
      .map((id) => ({ id, key: STEPS[id].key, ...getStepIssues(id) }))
      .filter((x) => x.errs.length > 0);
  }

  function renderStepper() {
    const vis = visibleSteps();
    const nav = $("stepper");
    nav.innerHTML = STEPS.filter((st) => vis.includes(st.id)).map((st, idx) => {
      const status = getStepStatus(st.id);
      const isCur = st.id === S.step;
      const cls = [
        isCur ? "on" : "",
        status === "err" ? "err" : (status === "warn" && !isCur ? "warn" : (status === "done" && !isCur ? "done" : "")),
        status === "locked" ? "locked" : "",
      ].filter(Boolean).join(" ");
      const icon = status === "err" ? "✕" : (status === "done" ? "✓" : (status === "warn" && !isCur ? "!" : idx + 1));
      return `<button class="step-btn ${cls}" data-goto="${st.id}" ${status === "locked" ? "disabled" : ""} type="button">
        <span class="snum">${icon}</span>
        <span>${esc(t(st.key))}</span>
      </button>`;
    }).join("");
    nav.querySelectorAll("[data-goto]").forEach((btn) => {
      btn.onclick = () => {
        if (S.job && S.job.status === "running") return;
        const target = Number(btn.dataset.goto);
        if (getStepStatus(target) === "locked") return;
        S.step = target;
        S.visited.add(target);
        S.stepGen++;
        render();
        onEnterStep(S.stepGen);
      };
    });
  }

  function renderFootbar() {
    const vis = visibleSteps();
    const idx = vis.indexOf(S.step);
    const running = S.job && S.job.status === "running";
    $("btn_back").disabled = idx <= 0 || running;
    $("btn_next").hidden = S.step >= 6;
    $("btn_next").disabled = running;
  }

  function render() {
    document.body.classList.toggle("expert", S.expert);
    $("btn_expert").classList.toggle("on", S.expert);
    renderStepper();
    renderFootbar();
    renderStage();
  }

  async function onEnterStep(gen = S.stepGen) {
    if (S.step === 2 && S.cfg.python_path && !S.probes.python) {
      const res = await api("/api/probe/python", { path: S.cfg.python_path });
      if (gen === S.stepGen) { S.probes.python = res; render(); }
    }
    if (S.step === 3 && S.cfg.comfy_dir && !S.probes.comfy) {
      const res = await api("/api/probe/comfyui", { path: S.cfg.comfy_dir, port: S.cfg.comfy_port });
      if (gen === S.stepGen) { S.probes.comfy = res; render(); }
    }
    if (S.step === 4) {
      await scanModels(gen);
    }
    if (S.step === 5 && S.cfg.output_dir) {
      const [op, sp] = await Promise.all([
        api("/api/probe/path", { path: S.cfg.output_dir }),
        api("/api/probe/port", { port: S.cfg.studio_port }),
      ]);
      if (gen === S.stepGen) { S.probes.output = op; S.probes.studio_port = sp; render(); }
    }
    if (S.step === 6) {
      const val = await api("/api/install/validate", installRequest());
      if (gen === S.stepGen) { S.validation = val; render(); }
    }
  }

  async function scanModels(gen = S.stepGen) {
    const res = await api("/api/probe/models", {
      search_paths: S.cfg.model_search_paths,
      comfy_dir: S.cfg.comfy_dir,
      hf_home: S.cfg.hf_home,
    });
    if (gen !== S.stepGen) return;
    S.probes.models = res;
    // Auto-select required missing models on fresh install if user hasn't picked any yet
    if (S.cfg.mode === "fresh" && S.cfg.download_models.length === 0 && S.probes.models && S.probes.models.models) {
      S.cfg.download_models = S.probes.models.models
        .filter((m) => !m.found && (m.required || m.recommended) && hasDownload(m))
        .map((m) => m.id);
    }
    render();
  }

  // bug report: a ZIP the user saves and passes on, or not (secrets and the user name stay out, see diagnostics.py)
  const diagButton = () => `<button class="btn sm" data-diag type="button" title="${esc(t("diag.tip"))}">🩺 ${esc(t("diag.btn"))}</button>`;
  async function saveDiagnostics(btn) {
    const label = btn ? btn.innerHTML : "";
    if (btn) { btn.disabled = true; btn.textContent = t("diag.busy"); }
    try {
      const cfg = { ...S.cfg, hf_token: undefined };
      const r = await fetch("/api/diagnostics", {
        method: "POST", headers: { "Content-Type": "application/json", "X-Installer-Token": TOKEN },
        body: JSON.stringify({ cfg }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const name = (/filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "") || [])[1] || "installer-diagnostics.zip";
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a");
      a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      const fs = $("foot_status"); if (fs) fs.textContent = t("diag.done", { name });
    } catch (e) {
      const fs = $("foot_status"); if (fs) fs.textContent = t("diag.failed", { error: String(e.message || e) });
    } finally {
      if (btn) { btn.disabled = false; btn.innerHTML = label; }
    }
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest && e.target.closest("[data-diag]");
    if (!b) return;
    e.preventDefault();
    saveDiagnostics(b.tagName === "BUTTON" ? b : null);
  });

  function renderErrorBanner(info, dismissable = true) {
    if (!info) return "";
    const title = info.title_key ? t(info.title_key, info.params || {}) : t("err.generic_title");
    const msg = info.msg_key ? t(info.msg_key, info.params || {}) : (info.detail || t("err.generic_msg"));
    const hint = info.hint_key ? t(info.hint_key, info.params || {}) : "";
    return `
      <div class="err-banner">
        <div class="err-banner-h">
          <span>⚠ ${esc(title)}</span>
          ${dismissable ? `<button class="btn sm ghost" id="b_dismiss_err" type="button">✕</button>` : ""}
        </div>
        <div>${esc(msg)}</div>
        ${hint ? `<div class="hint" style="color:var(--text);margin-top:4px">💡 ${esc(hint)}</div>` : ""}
        ${info.reload ? `<div style="margin-top:10px"><button class="btn pri sm" id="b_reload_page" type="button">↻ ${esc(t("err.reload_btn"))}</button></div>` : ""}
        ${info.reload ? "" : `<div style="margin-top:10px">${diagButton()}</div>`}
        ${info.detail ? `<details><summary>${esc(t("err.tech_details"))}</summary><pre>${esc(info.detail)}</pre></details>` : ""}
      </div>`;
  }

  // ------------------------------------------------------------------ Stage Renderers
  function renderStage() {
    if (!S.boot) return;
    const el = $("stage");
    let html = S.uiError ? renderErrorBanner(S.uiError, true) : "";
    if (S.step === 0) html += renderEnvWarnings() + renderS0();
    else if (S.step === 1) html += renderS1();
    else if (S.step === 2) html += renderS2();
    else if (S.step === 3) html += renderS3();
    else if (S.step === 4) html += renderS4();
    else if (S.step === 5) html += renderS5();
    else if (S.step === 6) html += renderS6();
    else if (S.step === 7) html += renderS7();
    el.innerHTML = html;
    bindStageEvents();
  }

  function renderEnvWarnings() {
    const list = S.boot.env_warnings || [];
    if (!list.length) return "";
    return `
      <div class="err-banner warn">
        <div class="err-banner-h"><span>⚠ ${esc(t("s0.env_warnings"))}</span></div>
        ${list.map((w) => `<div>• ${esc(w)}</div>`).join("")}
      </div>`;
  }

  function renderS0() {
    const existed = S.boot.env_existed;
    const modes = [
      { id: "fresh", title: t("s0.mode_fresh"), desc: t("s0.mode_fresh_desc") },
      { id: "config_only", title: t("s0.mode_config"), desc: t("s0.mode_config_desc") },
      { id: "repair_venv", title: t("s0.mode_repair"), desc: t("s0.mode_repair_desc") },
      { id: "manage_models", title: t("s0.mode_models"), desc: t("s0.mode_models_desc") },
    ];
    return `
      <h1 class="stitle">${esc(t("s0.title"))}</h1>
      <p class="ssub">${esc(t("s0.sub"))}</p>

      <div class="card privacy">
        <h3>🛡 ${esc(t("s0.privacy_title"))}</h3>
        <div style="color:var(--text)">${esc(t("s0.privacy_body"))}</div>
      </div>

      ${existed ? `<div class="card accent">
        <h3>↺ ${esc(t("s0.existing_banner"))}</h3>
        <div class="grid2" style="margin-top:10px">
          ${modes.map((m) => `
            <div class="opt-card ${S.cfg.mode === m.id ? "on" : ""}" data-mode="${m.id}">
              <b>${esc(m.title)}</b>
              <small>${esc(m.desc)}</small>
            </div>`).join("")}
        </div>
      </div>` : ""}

      <div class="card">
        <h3>${esc(t("s0.exp_card_title"))}</h3>
        <div class="grid2" style="margin-top:8px">
          <div class="opt-card ${!S.expert ? "on" : ""}" data-exp="0">
            <b>✦ ${esc(t("s0.exp_simple"))}</b>
            <small>${esc(t("s0.exp_simple_desc"))}</small>
          </div>
          <div class="opt-card ${S.expert ? "on" : ""}" data-exp="1">
            <b>⚙ ${esc(t("s0.exp_expert"))}</b>
            <small>${esc(t("s0.exp_expert_desc"))}</small>
          </div>
        </div>
      </div>`;
  }

  function renderS1() {
    const g = S.boot.gpu;
    const sys = S.boot.system;
    const cpu = S.boot.cpu || { name: "-", physical_cores: 0, logical_threads: 0, is_64bit: true };
    const req = S.boot.requirements || { tier: "good", checks: {}, recommendations: [], preset: {} };
    const tools = S.boot.tools;
    const cudaJob = S.job && S.job.mode === "cuda_download" ? S.job : null;
    const cudaDlPath = (S.job && S.job.cuda_download_path) || "";
    const wheels = S.boot.manifest.cuda_wheels || [];
    const pill = (ok, warn) => ok ? `<span class="pill ok">${esc(t("s1.ok"))}</span>` : (warn ? `<span class="pill warn">${esc(t("s1.warn"))}</span>` : `<span class="pill err">${esc(t("s1.missing"))}</span>`);
    const tierKey = `s1.tier_${req.tier || "good"}`;
    const tierBadge = req.tier === "optimal" ? "ok" : (req.tier === "good" ? "info" : (req.tier === "limited" ? "warn" : "err"));

    return `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px">
        <div>
          <h1 class="stitle">${esc(t("s1.title"))}</h1>
          <p class="ssub">${esc(t("s1.sub"))}</p>
        </div>
        <button class="btn sm" id="b_recheck_sys" type="button">↻ ${esc(t("btn.recheck"))}</button>
      </div>

      <div class="tier-banner ${esc(req.tier || "good")}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
          <b>${esc(t("s1.tier_title"))}</b>
          <span class="pill ${tierBadge}">${esc(tierText(req))}</span>
        </div>
        <div class="preset-bar">
          <span class="lbl" style="align-self:center">${esc(t("s1.preset_label"))}:</span>
          <span class="pill mut">LTX-2.3: <b>${esc(req.preset.ltx_res || "-")}</b> (${esc(req.preset.ltx_dur || "-")})</span>
          <span class="pill mut">Image Studio: <b>${esc(req.preset.flux || "-")}</b></span>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <h3>${esc(t("s1.gpu"))} ${pill(g.status === "ok", g.status === "warn")}</h3>
          ${g.nvidia_found
            ? `<div><b>${esc(g.gpu_name)}</b> · ${g.vram_gb} GB VRAM</div>`
            : `<div style="color:var(--err)">${esc(t("s1.gpu_none"))}</div><div class="hint">${esc(t("s1.gpu_none_hint"))}</div>`}
        </div>
        <div class="card">
          <h3>${esc(t("s1.driver"))} ${pill(g.nvidia_found && !g.needs_driver_update, g.needs_driver_update)}</h3>
          <div>${esc(t("ui.driver"))}: <b>${esc(g.driver_version || "-")}</b> · Max CUDA: <b>${esc(g.driver_cuda_max || "-")}</b></div>
          <div class="hint">CUDA Toolkit (nvcc): ${g.nvcc_installed ? `v${esc(g.nvcc_version)}` : esc(t("ui.nvcc_none"))}</div>
        </div>
        <div class="card">
          <h3>${esc(t("s1.cpu"))} ${pill(cpu.is_64bit && cpu.logical_threads >= 8, cpu.is_64bit && cpu.logical_threads > 0)}</h3>
          <div><b>${esc(cpu.name)}</b></div>
          <div class="hint">${esc(t("ui.cores_threads", { cores: cpu.physical_cores, threads: cpu.logical_threads }))} · ${cpu.is_64bit ? "64-bit" : "32-bit"}</div>
        </div>
        <div class="card">
          <h3>${esc(t("s1.ram"))} ${pill(sys.ram_total_gb >= 32, sys.ram_total_gb >= 16)}</h3>
          <div><b>${esc(t("ui.ram_line", { total: sys.ram_total_gb, free: sys.ram_avail_gb }))}</b> · ${esc(sys.os_pretty || `Windows ${sys.os_release}`)} (${esc(sys.arch)})</div>
          ${sys.ram_total_gb < 32 ? `<div class="hint" style="color:var(--warn)">${esc(t("s1.ram_warn"))}</div>` : ""}
        </div>
      </div>

      <div class="card">
        <h3>${esc(t("s1.tools"))} ${pill(tools.git.installed && tools.ffmpeg.installed && sys.vcpp_ok, true)}</h3>
        <div style="font:12px var(--mono);color:var(--mut)">
          Git: ${tools.git.installed ? "✓" : "✕"} · FFmpeg: ${tools.ffmpeg.installed ? "✓" : "✕"} · uv: ${tools.uv.installed ? "✓" : "-"}${sys.vcpp_needed === false ? ` · FFprobe: ${tools.ffprobe && tools.ffprobe.installed ? "✓" : "✕"}` : ` · VC++ Runtime: ${sys.vcpp_ok ? "✓" : "✕"}`}
        </div>
      </div>

      ${req.recommendations && req.recommendations.length ? `
        <div class="card">
          <h3>💡 ${esc(t("s1.recs_title"))}</h3>
          <div class="rec-list">
            ${req.recommendations.map((r) => `
              <div class="rec-item ${esc(r.level)}">
                <span>${r.level === "ok" ? "✓" : (r.level === "fail" ? "✕" : (r.level === "warn" ? "⚠" : "ℹ"))}</span>
                <span>${esc(t(r.key, r.params || {}))}</span>
              </div>`).join("")}
          </div>
        </div>` : ""}

      <div class="card">
        <h3>⚡ ${esc(t("s1.cuda_box_title"))}</h3>
        <div class="hint" style="margin-bottom:10px">${esc(t(sys.is_windows === false ? "s1.cuda_box_desc_linux" : "s1.cuda_box_desc"))}</div>
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
          ${sys.is_windows === false ? "" : `<button class="btn sm" id="b_cuda_dl" type="button" ${cudaJob && cudaJob.status === "running" ? "disabled" : ""}>⬇ ${esc(t("btn.cuda_download"))}</button>`}
          ${cudaDlPath && sys.is_windows !== false ? `<button class="btn sm pri" id="b_cuda_run" type="button">▶ ${esc(t("btn.cuda_launch"))}</button>` : ""}
          <a class="btn sm" href="${esc(S.boot.manifest.cuda_downloads.driver_url)}" target="_blank" rel="noopener">${esc(t("btn.cuda_driver_page"))} ↗</a>
        </div>
        ${cudaJob ? `<div style="margin-top:10px">${renderJobSteps(cudaJob)}${cudaJob.error_info ? renderErrorBanner(cudaJob.error_info, false) : ""}</div>` : ""}

        <div class="field expert-only" style="margin-top:14px;margin-bottom:0">
          <label>${esc(t("s1.cuda_wheel"))}</label>
          <select id="sel_wheel">
            ${wheels.map((w) => `<option value="${esc(w.id)}" ${S.cfg.cuda_wheel === w.id ? "selected" : ""}>${esc(w.label)} (${esc(w.id)})</option>`).join("")}
          </select>
        </div>
      </div>`;
  }

  function renderS2() {
    const py = S.probes.python;
    const disc = S.boot.discovered_venvs || [];
    return `
      <h1 class="stitle">${esc(t("s2.title"))}</h1>
      <p class="ssub">${esc(t("s2.sub"))}</p>

      <div class="grid2" style="margin-bottom:14px">
        <div class="opt-card ${S.cfg.venv_action === "create" ? "on" : ""}" data-va="create">
          <b>✦ ${esc(t("s2.opt_create"))}</b>
          <small>${esc(t("s2.opt_create_desc"))}</small>
        </div>
        <div class="opt-card ${S.cfg.venv_action === "existing" ? "on" : ""}" data-va="existing">
          <b>◈ ${esc(t("s2.opt_existing"))}</b>
          <small>${esc(t("s2.opt_existing_desc"))}</small>
        </div>
      </div>

      ${S.cfg.venv_action === "create" ? `
        <div class="card">
          <div class="field" style="margin-bottom:0">
            <label>${esc(t("s2.venv_dir"))}</label>
            <div class="row-in">
              <input id="in_venv_dir" type="text" value="${esc(S.cfg.venv_dir)}">
              <button class="btn sm" id="b_browse_venv" type="button">${esc(t("btn.browse"))}</button>
            </div>
          </div>
        </div>
      ` : `
        <div class="err-banner warn">
          <div class="err-banner-h"><span>⚠ ${esc(t("s2.existing_warn_title"))}</span></div>
          <div style="font-size:13px">${esc(t("s2.existing_warn_body"))}</div>
          ${S.cfg.mode !== "repair_venv" ? `
            <label class="chk" style="margin-top:8px;margin-bottom:0">
              <input type="checkbox" id="ck_venv_ro" ${S.cfg.venv_readonly ? "checked" : ""}>
              <span>${esc(t("s2.readonly"))}</span>
            </label>` : ""}
        </div>
        <div class="card">
          <div class="field">
            <label>${esc(t("s2.python_path"))}</label>
            <div class="row-in">
              <input id="in_py_path" type="text" value="${esc(S.cfg.python_path)}">
              <button class="btn sm" id="b_browse_py" type="button">${esc(t("btn.browse"))}</button>
              <button class="btn sm pri" id="b_check_py" type="button">${esc(t("btn.check"))}</button>
            </div>
          </div>
          ${disc.length ? `
            <div class="lbl" style="margin-bottom:6px">${esc(t("s2.discovered"))}</div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px">
              ${disc.map((d) => `<button class="btn sm" data-pick-py="${esc(d.path)}" type="button">${esc(d.path)} (Py ${esc(d.version || "?")})</button>`).join("")}
            </div>` : ""}
          ${py ? renderPyProbe(py) : ""}
        </div>
      `}

      <div class="card">
        <label class="chk"><input type="checkbox" id="ck_extra_pkgs" ${S.cfg.install_image_faceswap_pkgs ? "checked" : ""}><span>${esc(t("s2.install_extra"))}</span></label>
        ${S.cfg.mode === "repair_venv" ? `
          <label class="chk"><input type="checkbox" id="ck_recreate" ${S.cfg.recreate_venv ? "checked" : ""}><span>${esc(t("s2.recreate"))}</span></label>
          <label class="chk"><input type="checkbox" id="ck_retorch" ${S.cfg.reinstall_torch ? "checked" : ""}><span>${esc(t("s2.reinstall_torch"))}</span></label>
        ` : ""}
      </div>`;
  }

  function renderPyProbe(py) {
    if (!py.exists) return `<div class="pill err">✕ ${esc(t("ui.py_not_found"))}: ${esc(py.error || "")}</div>`;
    const torch = py.torch || {};
    const conflicts = py.conflicts || [];
    const toInstall = [...(py.missing_core || []), ...(S.cfg.install_image_faceswap_pkgs ? (py.missing_extra || []) : [])];
    return `
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px">
        <span class="pill ${py.version_ok ? "ok" : "err"}">Python ${esc(py.version)}</span>
        <span class="pill ${py.is_venv || py.is_portable ? "ok" : "warn"}">${py.is_portable ? "Portable" : (py.is_venv ? "Venv" : t("ui.system_python"))}</span>
        <span class="pill ${torch.installed && torch.cuda_available ? "ok" : "warn"}">Torch ${esc(torch.version || t("ui.missing"))} ${torch.cuda_available ? `(CUDA ${esc(torch.cuda_version)})` : `(${esc(t("ui.no_cuda"))})`}</span>
        <span class="pill ${py.missing_core.length === 0 ? "ok" : "info"}">${esc(py.missing_core.length === 0 ? t("ui.core_ok") : t("ui.core_missing", { n: py.missing_core.length }))}</span>
      </div>
      ${toInstall.length && !S.cfg.venv_readonly ? `
        <div class="hint" style="margin-top:8px"><b>${esc(t("s2.will_install"))}:</b> <code>${esc(toInstall.join(", "))}</code></div>` : ""}
      ${conflicts.length ? `
        <div class="rec-list" style="margin-top:10px">
          <div class="lbl" style="color:var(--warn)">⚠ ${esc(t("s2.conflicts_title"))} (${conflicts.length})</div>
          ${conflicts.map((c) => `
            <div class="rec-item ${esc(c.level || "warn")}">
              <span>⚠</span>
              <span>${esc(t(c.key, c.params || {}))}</span>
            </div>`).join("")}
        </div>` : ""}`;
  }

  function renderS3() {
    const c = S.probes.comfy;
    const disc = S.boot.discovered_comfyui || [];
    const customNodes = (c && c.custom_nodes) || S.boot.manifest.comfyui.custom_nodes || [];
    return `
      <h1 class="stitle">${esc(t("s3.title"))}</h1>
      <p class="ssub">${esc(t("s3.sub"))}</p>

      <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-bottom:14px">
        <div class="opt-card ${S.cfg.comfy_action === "existing" ? "on" : ""}" data-ca="existing">
          <b>◈ ${esc(t("s3.opt_existing"))}</b>
          <small>${esc(t("s3.opt_existing_desc"))}</small>
        </div>
        <div class="opt-card ${S.cfg.comfy_action === "install" ? "on" : ""}" data-ca="install">
          <b>⬇ ${esc(t("s3.opt_auto"))}</b>
          <small>${esc(t("s3.opt_auto_desc"))}</small>
        </div>
        <div class="opt-card ${S.cfg.comfy_action === "manual" ? "on" : ""}" data-ca="manual">
          <b>✎ ${esc(t("s3.opt_manual"))}</b>
          <small>${esc(t("s3.opt_manual_desc"))}</small>
        </div>
      </div>

      <div class="card">
        <div class="grid2">
          <div class="field" style="margin-bottom:0">
            <label>${esc(t("s3.comfy_dir"))}</label>
            <div class="row-in">
              <input id="in_comfy_dir" type="text" value="${esc(S.cfg.comfy_dir)}">
              <button class="btn sm" id="b_browse_comfy" type="button">${esc(t("btn.browse"))}</button>
              <button class="btn sm pri" id="b_check_comfy" type="button">${esc(t("btn.check"))}</button>
            </div>
          </div>
          <div class="field" style="margin-bottom:0">
            <label>${esc(t("s3.comfy_port"))}</label>
            <input id="in_comfy_port" type="number" min="1024" max="65535" value="${esc(S.cfg.comfy_port)}">
          </div>
        </div>

        ${disc.length ? `
          <div class="lbl" style="margin:12px 0 6px">${esc(t("s3.discovered"))}</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px">
            ${disc.map((d) => `<button class="btn sm" data-pick-comfy="${esc(d.path)}" type="button">${esc(d.path)} (${esc(d.layout)}${d.version ? ` v${esc(d.version)}` : ""})</button>`).join("")}
          </div>` : ""}

        ${c ? renderComfyProbe(c) : ""}
      </div>

      <div class="card">
        <h3>${esc(t("s3.custom_nodes"))}</h3>
        ${customNodes.map((n) => {
          const checked = S.cfg.install_custom_nodes.includes(n.id);
          const desc = S.lang === "de" ? n.desc_de : n.desc_en;
          return `<label class="chk">
            <input type="checkbox" data-cn="${esc(n.id)}" ${checked ? "checked" : ""} ${n.installed ? "disabled" : ""}>
            <span><b>${esc(n.name)}</b> ${n.installed ? `<span class="pill ok">${esc(t("ui.installed"))}</span>` : ""} · <span style="color:var(--mut)">${esc(desc)}</span></span>
          </label>`;
        }).join("")}
      </div>`;
  }

  function renderComfyProbe(c) {
    // a fresh install target is supposed to be missing or empty: that is the good case, not an error
    if (S.cfg.comfy_action === "install" && S.cfg.comfy_dir && c.error !== "empty") {
      if (!c.exists) return `<div style="margin-top:10px"><span class="pill info">⬇ ${esc(t("s3.install_here", { path: S.cfg.comfy_dir }))}</span></div>`;
      if (c.error === "not_comfyui_dir") return `<div style="margin-top:10px"><span class="pill warn">${esc(t("s3.install_dir_exists", { path: S.cfg.comfy_dir }))}</span></div>`;
    }
    if (c.error && c.error !== "not_comfyui_dir" && c.error !== "empty") {
      return `<div style="margin-top:10px"><span class="pill err">✕ ${esc(c.error)}</span></div>`;
    }
    if (!c.exists || c.error === "not_comfyui_dir" || c.error === "empty") {
      return `<div style="margin-top:10px"><span class="pill err">✕ ${esc(t("val.comfy_not_found", { path: S.cfg.comfy_dir || "(empty)" }))}</span></div>`;
    }
    const pt = c.port || {};
    const portPill = pt.free
      ? `<span class="pill ok">Port ${pt.port}: ${esc(t("s3.port_free"))}</span>`
      : (pt.service === "comfyui"
        ? `<span class="pill info">Port ${pt.port}: ${esc(t("s3.port_comfy"))}</span>`
        : `<span class="pill err">Port ${pt.port}: ${esc(t("s3.port_busy"))}</span>`);

    const nodes = Object.entries(c.native_nodes || {}).map(([name, ok]) =>
      `<span class="pill ${ok ? "ok" : "err"}">${ok ? "✓" : "✕"} ${esc(name)}</span>`
    ).join("");

    return `
      <div style="margin-top:12px">
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px">
          <span class="pill ok">ComfyUI ${esc(c.version || c.layout)}</span>
          ${portPill}
        </div>
        <div class="lbl">${esc(t("s3.native_nodes"))}</div>
        <div class="node-chips">${nodes}</div>
        ${(c.missing_image_nodes || []).length
          ? `<div class="hint" style="margin-top:8px;color:var(--warn)">⚠ ${esc(t("val.comfy_image_nodes", { nodes: c.missing_image_nodes.slice(0, 5).join(", "), ver: c.image_known_good_version || "?" }))}</div>`
          : `<div class="hint" style="margin-top:8px">✓ ${esc(t("s3.image_nodes_ok"))}</div>`}
      </div>`;
  }

  function renderS4() {
    const scan = S.probes.models;
    const paths = S.cfg.model_search_paths;
    return `
      <h1 class="stitle">${esc(t("s4.title"))}</h1>
      <p class="ssub">${esc(t("s4.sub"))}</p>

      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <span class="lbl">${esc(t("s4.paths_label"))}</span>
          <div style="display:flex;gap:6px">
            <button class="btn sm" id="b_add_path" type="button">${esc(t("btn.add_path"))}</button>
            <button class="btn sm pri" id="b_scan_models" type="button">↻ ${esc(t("btn.scan_models"))}</button>
          </div>
        </div>
        <div class="hint" style="margin-bottom:10px">${esc(t("s4.paths_hint"))}</div>
        ${paths.map((p, i) => `
          <div class="path-row">
            <input type="text" data-sp-idx="${i}" value="${esc(p)}" placeholder="${onWindows() ? "D:\\AI\\Models" : "/home/me/models"}">
            <button class="btn sm" data-sp-browse="${i}" type="button">${esc(t("btn.browse"))}</button>
            <button class="btn sm" data-sp-up="${i}" type="button" ${i === 0 ? "disabled" : ""}>↑</button>
            <button class="btn sm" data-sp-rm="${i}" type="button">✕</button>
          </div>`).join("")}
      </div>

      ${scan ? `
        <div class="card ${scan.found_count > 0 ? "privacy" : ""}">
          <h3>📦 ${esc(t("s4.saved_banner", { found: scan.found_count, total: scan.total_count, gb: scan.saved_gb }))}</h3>
          <div class="hint" style="margin:0">${esc(t("s4.lic_note"))}</div>
          <div style="margin-top:10px">
            ${[
              { id: "core_video", key: "s4.cat_core_video" },
              { id: "pose_control", key: "s4.cat_pose_control" },
              { id: "video_upscale", key: "s4.cat_video_upscale" },
              { id: "image_gen", key: "s4.cat_image_gen" },
              { id: "faceswap", key: "s4.cat_faceswap" },
            ].map((cat) => {
              const items = scan.models.filter((m) => (m.category || "core_video") === cat.id);
              if (!items.length) return "";
              const foundInCat = items.filter((m) => m.found).length;
              return `
                <div class="mcat-head">
                  <span class="lbl">${esc(t(cat.key))}</span>
                  <span class="pill ${foundInCat === items.length ? "ok" : (foundInCat > 0 ? "info" : "mut")}">${foundInCat}/${items.length}</span>
                </div>
                ${items.map((m) => {
                  const desc = S.lang === "de" ? m.desc_de : m.desc_en;
                  const checked = S.cfg.download_models.includes(m.id);
                  const canDl = !m.found && hasDownload(m);
                  return `
                    <div class="model-row ${m.found ? "found" : ""}">
                      <div>
                        <div>
                          <b>${esc(m.name)}</b> <span style="color:var(--mut);font:11.5px var(--mono)">(${m.size_gb} GB)</span>
                          ${m.required ? `<span class="pill info">${esc(t("s4.req_badge"))}</span>` : ""}
                          ${m.gated ? `<span class="pill warn">${esc(t("s4.gated_badge"))}</span>` : ""}
                        </div>
                        <div class="hint" style="margin-top:2px">${esc(desc)}</div>
                        ${renderModelLicense(m)}
                        ${canDl && m.license_use === "noncommercial" ? `<div class="model-meta nc-note">⚠ ${esc(t("s4.nc_note", { origin: m.origin || m.name }))}</div>` : ""}
                        ${m.found ? `<div class="model-meta" style="color:var(--ok)">✓ ${esc(t("s4.found_in"))}: ${esc(m.matched_path)}</div>` : ""}
                        ${!m.found && m.convert_source ? `<div class="model-meta" style="color:var(--ok)">↻ ${esc(t("s4.convert_hint"))}: ${esc(m.convert_source)}</div>` : ""}
                        ${!m.found && !canDl && m.comfy_subdir ? `<div class="model-meta">${esc(t("s4.manual_place", {
                          files: (m.filenames || []).slice(0, 1).join(""),
                          dir: pjoin(S.cfg.comfy_dir || "ComfyUI", "models", m.comfy_subdir) }))}</div>` : ""}
                      </div>
                      <div>
                        ${m.found
                          ? `<span class="pill ok">✓ ${esc(t("ui.ready"))}</span>`
                          : (canDl
                            ? `<label class="chk" style="margin:0"><input type="checkbox" data-dlm="${esc(m.id)}" ${checked ? "checked" : ""}><span>${esc(t("s4.select_dl"))}</span></label>`
                            : `<span class="pill mut">${esc(t("s4.not_found"))}</span>`)}
                      </div>
                    </div>`;
                }).join("")}`;
            }).join("")}
          </div>
        </div>` : ""}

      <div class="card">
        <h3>🔑 ${esc(t("s4.hf_title"))}</h3>
        <div class="hint" style="margin-bottom:8px">
          ${esc(t("s4.hf_desc"))} · <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noopener">${esc(t("s4.hf_link"))}</a>
        </div>
        ${S.boot.has_hf_token ? `<div class="hint" style="color:var(--ok);margin-bottom:8px">✓ ${esc(t("s4.hf_saved"))}</div>` : ""}
        <div class="row-in">
          <input id="in_hf_token" type="password" value="${esc(S.cfg.hf_token)}" placeholder="${esc(t("s4.hf_placeholder"))}" autocomplete="off">
          <button class="btn sm" id="b_test_hf" type="button">${esc(t("btn.test_token"))}</button>
        </div>
        ${S.probes.hf_test ? `<div style="margin-top:8px"><span class="pill ${S.probes.hf_test.ok ? "ok" : "err"}">${S.probes.hf_test.ok ? `✓ Verified: ${esc(S.probes.hf_test.name)}` : `✕ ${esc(S.probes.hf_test.error)}`}</span></div>` : ""}

        <div class="field expert-only" style="margin-top:12px;margin-bottom:0">
          <label>${esc(t("s4.hf_home"))}</label>
          <div class="row-in">
            <input id="in_hf_home" type="text" value="${esc(S.cfg.hf_home)}" placeholder="${esc(t("ui.hf_default"))}">
            <button class="btn sm" id="b_browse_hfhome" type="button">${esc(t("btn.browse"))}</button>
          </div>
        </div>
      </div>`;
  }

  // where a model comes from and under which license; links only to the addresses in the manifest
  const hasDownload = (m) => !!(m.hf_repo || (m.download && m.download.length));
  const LICENSE_USE = { free: ["ok", "s4.lic_free"], terms: ["info", "s4.lic_terms"], noncommercial: ["warn", "s4.lic_noncommercial"] };
  const safeUrl = (u) => (/^https:\/\//.test(String(u || "")) ? u : "");
  function renderModelLicense(m) {
    if (!m.license && !m.origin) return "";
    const use = LICENSE_USE[m.license_use];
    const lic = safeUrl(m.license_url)
      ? `<a href="${esc(m.license_url)}" target="_blank" rel="noopener">${esc(m.license)}</a>` : esc(m.license || "");
    const src = safeUrl(m.source_url);
    return `<div class="model-lic">
      ${m.origin ? `<span>${esc(t("s4.lic_origin"))}: <b>${esc(m.origin)}</b></span>` : ""}
      ${m.license ? `<span>${esc(t("s4.lic_license"))}: ${lic}</span>` : ""}
      ${use ? `<span class="pill ${use[0]}" title="${esc(t(use[1] + "_tip"))}">${esc(t(use[1]))}</span>` : ""}
      ${src ? `<a href="${esc(src)}" target="_blank" rel="noopener">${esc(t(m.found || !hasDownload(m) ? "s4.lic_source" : "s4.lic_download_from"))} ${esc(new URL(src).host)} ↗</a>` : ""}
    </div>`;
  }

  function studioPortPill(sp) {
    const [cls, key] = sp.free ? ["ok", "s3.port_free"]
      : sp.service === "video_studio" ? ["info", "s5.port_studio"] : ["err", "s5.port_busy"];
    return `<span class="pill ${cls}">Port ${sp.port}: ${esc(t(key))}</span>`;
  }

  // the same rule the server applies: Windows needs a drive letter plus slash or a network share, Linux a path from /
  const isFullPath = (p) => {
    const s = String(p || "").trim().replace(/^["']+|["']+$/g, "");
    if (!onWindows()) return s.startsWith("/") && !s.includes("\0");
    const m = /^(?:[^\\/]:|[\\/]{2}[^\\/]+[\\/][^\\/]+)([\\/].*)$/.exec(s);
    return !!m && !/[<>:"|?*]/.test(m[1]);
  };

  function renderS5() {
    const op = S.probes.output;
    const sp = S.probes.studio_port;
    return `
      <h1 class="stitle">${esc(t("s5.title"))}</h1>
      <p class="ssub">${esc(t("s5.sub"))}</p>

      <div class="card">
        <div class="field">
          <label>${esc(t("s5.output_dir"))}</label>
          <div class="row-in">
            <input id="in_out_dir" type="text" value="${esc(S.cfg.output_dir)}">
            <button class="btn sm" id="b_browse_out" type="button">${esc(t("btn.browse"))}</button>
            <button class="btn sm pri" id="b_check_out" type="button">${esc(t("btn.check"))}</button>
          </div>
          <div class="hint">${esc(t("s5.output_hint"))}</div>
          ${op ? `<div style="margin-top:8px">
            ${S.cfg.output_dir.trim() && !isFullPath(S.cfg.output_dir)
              ? `<span class="pill err">${esc(t("val.path_invalid", { path: S.cfg.output_dir }))}</span>`
              : !op.writable
              ? `<span class="pill err">${esc(t("s5.not_writable"))}</span>`
              : (op.free_gb < 20
                ? `<span class="pill warn">${esc(t("s5.disk_low", { free: op.free_gb, drive: op.drive }))}</span>`
                : `<span class="pill ok">${esc(t("s5.disk_ok", { free: op.free_gb, drive: op.drive }))}</span>`)}
          </div>` : ""}
        </div>

        <div class="grid2">
          <div class="field" style="margin-bottom:0">
            <label>${esc(t("s5.studio_port"))}</label>
            <input id="in_studio_port" type="number" min="1024" max="65535" value="${esc(S.cfg.studio_port)}">
            ${sp ? `<div style="margin-top:6px">${studioPortPill(sp)}</div>` : ""}
          </div>
          <div class="field expert-only" style="margin-bottom:0">
            <label>${esc(t("s5.comfy_args"))}</label>
            <input id="in_comfy_args" type="text" value="${esc(S.cfg.comfy_extra_args)}" placeholder="--disable-pinned-memory">
          </div>
        </div>

        <div class="field expert-only" style="margin-top:12px;margin-bottom:0">
          <label>${esc(t("s5.ffmpeg_path"))}</label>
          <input id="in_ffmpeg" type="text" value="${esc(S.cfg.ffmpeg_path)}" placeholder="${esc(t("ui.auto_detect"))}">
        </div>
      </div>
      ${renderCleanupCard()}`;
  }

  // the cleanup thresholds of the studio's settings page, suggested with their defaults
  const CLEANUP_UNITS = { uploads_days: "s5.cl_days", input_days: "s5.cl_days", history_keep: "s5.cl_entries", proxy_days: "s5.cl_days", trash_days: "s5.cl_days" };
  function renderCleanupCard() {
    const cl = S.boot && S.boot.cleanup;
    if (!cl) return "";
    const fixed = cl.exists;
    const vals = fixed ? cl.values : (S.cfg.cleanup || cl.values);
    return `
      <div class="card">
        <h3>${esc(t(fixed ? "s5.cl_title_set" : "s5.cl_title"))}</h3>
        <div class="hint" style="margin:0 0 10px">${esc(t(fixed ? "s5.cl_exists" : "s5.cl_sub"))}</div>
        <div class="cl-grid">
          ${Object.entries(cl.schema).map(([k, sc]) => {
            const bad = !fixed && !cleanupOk(k, vals[k]);
            const off = vals[k] === CLEANUP_NEVER, nv = k === "history_keep" ? "s5.cl_never_keep" : "s5.cl_never";
            return `
            <label for="in_cl_${k}" title="${esc(t("s5.cl_" + k + "_tip"))}">${esc(t("s5.cl_" + k))}</label>
            <input id="in_cl_${k}" data-cl="${k}" type="number" min="${sc.default}" max="${sc.max}" step="1" value="${esc(off ? sc.default : vals[k])}"
              title="${esc(t("s5.cl_" + k + "_tip"))}" ${fixed || off ? "disabled" : ""} ${bad ? 'class="bad"' : ""}>
            <span class="cl-unit">${esc(t(CLEANUP_UNITS[k] || "s5.cl_days"))}</span>
            <span class="cl-def">${bad ? `<span class="pill err">${esc(t("s5.cl_range", { min: sc.default, max: sc.max }))}</span>` : esc(t("s5.cl_default", { v: sc.default }))}</span>
            <label class="cl-never" title="${esc(t(nv + "_tip"))}"><input type="checkbox" data-cl-never="${k}" ${off ? "checked" : ""} ${fixed ? "disabled" : ""}> ${esc(t(nv))}</label>`;
          }).join("")}
        </div>
        ${!fixed ? `<div style="margin-top:10px;display:flex;gap:10px;align-items:center;flex-wrap:wrap">
          <button class="btn sm" id="b_cl_reset" type="button">${esc(t("s5.cl_reset"))}</button>
          <span class="hint" style="margin:0">${esc(t("s5.cl_later"))} ${esc(t("s5.cl_lower_there"))}</span></div>` : ""}
      </div>`;
  }
  const CLEANUP_NEVER = 0;    // "do not delete automatically" (history: keep every entry); deletes nothing, so always fine
  function cleanupOk(k, v) {
    const sc = S.boot.cleanup.schema[k];
    return Number.isInteger(v) && (v === CLEANUP_NEVER || (v >= sc.default && v <= sc.max));     // lower values only on the studio's settings page
  }

  function renderOverallProgress(job) {
    const steps = job.steps || [];
    const total = steps.length || 1;
    const doneCount = steps.filter((s) => s.status === "done").length;
    const overallPct = Math.round(steps.reduce((acc, s) => acc + (s.status === "done" ? 100 : Number(s.pct || 0)), 0) / total);
    const statusMap = {
      running: { cls: "info", key: "s6.status_running" },
      done: { cls: "ok", key: "s6.status_done" },
      error: { cls: "err", key: "s6.status_error" },
      cancelled: { cls: "warn", key: "s6.status_cancelled" },
    };
    const st = statusMap[job.status] || { cls: "mut", key: "s6.status_running" };
    return `
      <div class="overall-prog ${esc(job.status)}">
        <div class="overall-head">
          <div>
            <b>${esc(t("s6.overall_progress"))}</b>
            <span class="pill ${st.cls}" style="margin-left:8px">${esc(t(st.key))}</span>
          </div>
          <span style="font:600 12px var(--mono);color:var(--text)">${overallPct}% · ${esc(t("s6.steps_done", { done: doneCount, total }))}</span>
        </div>
        <div class="pbar overall-bar"><i style="width:${overallPct}%"></i></div>
      </div>`;
  }

  function renderJobSteps(job) {
    return (job.steps || []).map((st) => {
      const icon = st.status === "done" ? "✓" : (st.status === "error" ? "✕" : (st.status === "running" ? "◌" : "○"));
      const pctTxt = st.status === "done" ? "100%" : (st.status === "running" ? `${Number(st.pct || 0)}%` : "");
      return `
      <div class="pstep ${esc(st.status)}">
        <div class="pstep-head">
          <span class="pstep-title"><span class="pstep-ico">${icon}</span><b>${esc(st.label_key ? t(st.label_key) : (st.label || st.id))}</b></span>
          <span style="font:11.5px var(--mono);color:var(--mut)">${esc(st.detail || st.status)}${pctTxt ? ` · ${pctTxt}` : ""}</span>
        </div>
        <div class="pbar"><i style="width:${Number(st.pct || 0)}%"></i></div>
      </div>`;
    }).join("");
  }

  function renderMilestones(job) {
    const ms = (job && job.milestones) || [];
    if (!ms.length) return "";
    return `
      <div class="ms-box">
        <div class="lbl" style="margin-bottom:6px">${esc(t("s6.activity_log"))}</div>
        <div class="ms-list">
          ${ms.map((m) => {
            const ico = { done: "✓", error: "✕", skip: "↷", warn: "!" }[m.status] || "•";
            return `
              <div class="ms-row ${esc(m.status)}">
                <span class="ms-ts">${esc(m.ts)}</span>
                <span class="ms-ico">${ico}</span>
                <span class="ms-txt"><b>${esc(t(m.key, m.params || {}))}</b>${m.detail ? ` <span class="ms-det">· ${esc(m.detail)}</span>` : ""}</span>
              </div>`;
          }).join("")}
        </div>
      </div>`;
  }

  function renderS6() {
    const job = S.job && S.job.status !== "idle" && S.job.mode !== "cuda_download" ? S.job : null;
    const running = job && job.status === "running";
    const dlList = S.cfg.download_models || [];
    const dlNonCom = (S.probes.models ? S.probes.models.models : [])
      .filter((m) => dlList.includes(m.id) && m.license_use === "noncommercial").map((m) => m.name);
    const totalDlGb = (S.probes.models ? S.probes.models.models : [])
      .filter((m) => dlList.includes(m.id))
      .reduce((acc, m) => acc + Number(m.size_gb || 0), 0);

    const val = S.validation;
    const valErrs = (val && val.errors) || [];
    const valWarns = (val && val.warnings) || [];
    const blockedSteps = getAllBlockingSteps();
    const hasBlockers = valErrs.length > 0 || blockedSteps.length > 0;
    const listed = new Set(blockedSteps.map((bs) => bs.errs[0]));   // do not repeat them below
    return `
      <h1 class="stitle">${esc(t("s6.title"))}</h1>
      <p class="ssub">${esc(t("s6.sub"))}</p>

      ${hasBlockers ? `
        <div class="err-banner">
          <div class="err-banner-h"><span>✕ ${esc(t("val.title_err"))}</span></div>
          ${blockedSteps.length ? `<div style="margin-bottom:6px">${esc(t("val.step_blocked_hint"))}</div>` : ""}
          ${blockedSteps.map((bs) => `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin:4px 0">
              <span>• <b>${esc(t(bs.key))}:</b> ${esc(bs.errs[0])}</span>
              <button class="btn sm err" data-jump-step="${bs.id}" type="button">${esc(t("val.fix_step"))} →</button>
            </div>`).join("")}
          ${valErrs.map((e) => t(e.key, e.params || {})).filter((m) => !listed.has(m)).map((m) => `<div>• ${esc(m)}</div>`).join("")}
        </div>` : ""}

      ${valWarns.length ? `
        <div class="err-banner warn">
          <div class="err-banner-h"><span>⚠ ${esc(t("val.title_warn"))}</span></div>
          ${valWarns.map((w) => `<div>• ${esc(t(w.key, w.params || {}))}</div>`).join("")}
        </div>` : ""}

      <div class="card">
        <div class="grid2" style="font-size:13px">
          <div><span class="lbl">${esc(t("s6.summary_mode"))}</span><div><b>${esc(t({ fresh: "s0.mode_fresh", config_only: "s0.mode_config", repair_venv: "s0.mode_repair", manage_models: "s0.mode_models" }[S.cfg.mode] || S.cfg.mode))}</b></div></div>
          <div><span class="lbl">${esc(t("s6.summary_python"))}</span><div style="font-family:var(--mono);font-size:12px">${esc(S.cfg.venv_action === "create" ? S.cfg.venv_dir : S.cfg.python_path)}</div></div>
          <div><span class="lbl">${esc(t("s6.summary_comfy"))}</span><div style="font-family:var(--mono);font-size:12px">${esc(S.cfg.comfy_dir)} (${esc(t("ui.comfy_" + S.cfg.comfy_action))})</div></div>
          <div><span class="lbl">${esc(t("s6.summary_output"))}</span><div style="font-family:var(--mono);font-size:12px">${esc(S.cfg.output_dir)}</div></div>
          <div><span class="lbl">${esc(t("s6.summary_paths"))}</span><div>${S.probes.models ? esc(t("s6.summary_paths_with_models", { paths: S.cfg.model_search_paths.length, found: S.probes.models.found_count || 0 })) : esc(t("s6.summary_paths_val", { paths: S.cfg.model_search_paths.length }))}</div></div>
          <div><span class="lbl">${esc(t("s6.summary_downloads"))}</span><div>${dlList.length ? esc(t("ui.dl_summary", { n: dlList.length, gb: totalDlGb.toFixed(1) })) : esc(t("s6.summary_none"))}${dlNonCom.length ? `<div class="hint nc-note">⚠ ${esc(t("s6.summary_noncom", { names: dlNonCom.join(", ") }))}</div>` : ""}</div></div>
        </div>
        <div style="margin-top:14px;display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn pri" id="b_run_install" type="button" ${running || hasBlockers ? "disabled" : ""}>▶ ${esc(t("btn.start_install"))}</button>
          ${running ? `<button class="btn err" id="b_cancel_install" type="button">■ ${esc(t("btn.cancel"))}</button>` : ""}
          <button class="btn sm" id="b_toggle_logs" type="button">${esc(t("btn.toggle_logs"))}</button>
          ${S.showLogs ? `<button class="btn sm" id="b_copy_logs" type="button">${esc(t("btn.copy_logs"))}</button>` : ""}
        </div>
      </div>

      ${job ? `
        <div class="card">
          ${renderOverallProgress(job)}
          ${renderJobSteps(job)}
          ${renderMilestones(job)}
          ${job.error_info ? `<div style="margin-top:10px">${renderErrorBanner(job.error_info, false)}</div>` : (job.error ? `<div class="pill err" style="margin-top:8px">✕ ${esc(job.error)}</div>` : "")}
          ${S.showLogs ? `<pre class="logbox" id="live_log">${esc((job.logs || []).join("\n"))}</pre>` : ""}
        </div>` : ""}`;
  }

  function renderS7() {
    const res = (S.job && S.job.result) || {};
    const envRes = res.env || {};
    return `
      <h1 class="stitle">${(res.issues || []).length ? "⚠" : "✓"} ${esc(t("s7.title"))}</h1>
      <p class="ssub">${esc(t((res.issues || []).length ? "s7.sub_issues" : "s7.sub"))}</p>
      ${(res.issues || []).length ? `
        <div class="err-banner warn">
          <div class="err-banner-h"><span>⚠ ${esc(t("s7.issues_title"))}</span></div>
          ${res.issues.map((i) => `<div>• ${esc(t(i.key, i.params || {}))}</div>`).join("")}
          <div style="margin-top:8px">${diagButton()}</div>
        </div>` : ""}

      <div class="card privacy">
        <div style="display:grid;gap:8px;font-size:13px">
          <div><b>${esc(t("s7.env_written"))}:</b> <code>${esc(envRes.path || S.boot.env_path)}</code></div>
          ${envRes.backup ? `<div><b>${esc(t("s7.backup_note"))}:</b> <code>${esc(envRes.backup)}</code></div>` : ""}
          ${res.settings ? `<div><b>${esc(t("s7.settings_note"))}:</b> <code>${esc(res.settings)}</code></div>` : ""}
          ${res.launcher ? `<div><b>${esc(t("s7.launcher_note"))}:</b> <code>${esc(res.launcher)}</code></div>` : ""}
        </div>
        ${renderMilestones(S.job)}
        <div style="margin-top:16px;display:flex;gap:10px;flex-wrap:wrap">
          <button class="btn ok" id="b_launch_studio" type="button">▶ ${esc(t("btn.launch_studio"))}</button>
          <button class="btn" id="b_copy_profile" type="button">📋 ${esc(t("btn.copy_profile"))}</button>
          <button class="btn" id="b_open_credits" type="button">🛡 ${esc(t("app.privacy_btn"))}</button>
        </div>
        ${S.profileToken ? `<div style="margin-top:10px;font-size:12px"><div class="hint" style="margin-bottom:4px">${esc(t(S.profileCopied ? "s7.profile_copied" : "s7.profile_ready"))}</div><input id="inp_profile_token" type="text" readonly value="${esc(S.profileToken)}" style="width:100%;font:11px var(--mono)"></div>` : ""}
        ${S.launchUrl ? `<div style="margin-top:10px;font-size:13px">${esc(t("s7.studio_at"))} <a href="${esc(S.launchUrl)}" target="_blank" rel="noopener">${esc(S.launchUrl)}</a></div>` : ""}
      </div>`;
  }

  // ------------------------------------------------------------------ Events
  function renderCloseNote() {
    const el = $("foot_status");
    if (el) el.textContent = S.job && S.job.status === "running" ? t("app.close_running") : "";
  }

  function bindStageEvents() {
    renderCloseNote();
    const bDismiss = $("b_dismiss_err");
    if (bDismiss) bDismiss.onclick = () => { S.uiError = null; renderStage(); };
    const bReload = $("b_reload_page");
    if (bReload) bReload.onclick = () => { S.leaving = true; window.location.reload(); };

    document.querySelectorAll("[data-mode]").forEach((el) => {
      el.onclick = () => { S.cfg.mode = el.dataset.mode; render(); };
    });
    document.querySelectorAll("[data-exp]").forEach((el) => {
      el.onclick = () => { S.expert = el.dataset.exp === "1"; render(); };
    });
    const recheckSys = $("b_recheck_sys");
    if (recheckSys) recheckSys.onclick = async () => {
      const r = await api("/api/probe/system");
      if (r && r.system) {
        S.boot.system = r.system; S.boot.cpu = r.cpu; S.boot.gpu = r.gpu; S.boot.tools = r.tools; S.boot.requirements = r.requirements;
      }
      renderStage();
    };
    const bCudaDl = $("b_cuda_dl");
    if (bCudaDl) bCudaDl.onclick = async () => { await api("/api/cuda/download", {}); };
    const bCudaRun = $("b_cuda_run");
    if (bCudaRun) bCudaRun.onclick = async () => { await api("/api/cuda/launch", {}); };
    const selWheel = $("sel_wheel");
    if (selWheel) selWheel.onchange = () => { S.cfg.cuda_wheel = selWheel.value; };

    document.querySelectorAll("[data-va]").forEach((el) => {
      el.onclick = () => { S.cfg.venv_action = el.dataset.va; render(); };
    });
    const inVenvDir = $("in_venv_dir");
    if (inVenvDir) inVenvDir.oninput = () => { S.cfg.venv_dir = inVenvDir.value; };
    const bBrowseVenv = $("b_browse_venv");
    if (bBrowseVenv) bBrowseVenv.onclick = async () => {
      const p = await browseFolder(t("ui.pick_venv"), S.cfg.venv_dir);
      if (p) { S.cfg.venv_dir = p; renderStage(); }
    };
    const inPy = $("in_py_path");
    if (inPy) inPy.oninput = () => { S.cfg.python_path = inPy.value; S.probes.python = null; };
    const bBrowsePy = $("b_browse_py");
    if (bBrowsePy) bBrowsePy.onclick = async () => {
      const p = await browseFolder(t("ui.pick_existing_venv"), S.cfg.python_path);
      if (p) { S.cfg.python_path = p; S.probes.python = await api("/api/probe/python", { path: p }); renderStage(); }
    };
    document.querySelectorAll("[data-jump-step]").forEach((btn) => {
      btn.onclick = () => {
        const target = Number(btn.dataset.jumpStep);
        S.step = target;
        S.visited.add(target);
        S.stepGen++;
        render();
        onEnterStep(S.stepGen);
      };
    });

    const bCheckPy = $("b_check_py");
    if (bCheckPy) bCheckPy.onclick = async () => {
      S.probes.python = await api("/api/probe/python", { path: S.cfg.python_path });
      render();
    };
    document.querySelectorAll("[data-pick-py]").forEach((b) => {
      b.onclick = async () => {
        S.cfg.python_path = b.dataset.pickPy;
        S.probes.python = await api("/api/probe/python", { path: S.cfg.python_path });
        renderStage();
      };
    });
    const ckRo = $("ck_venv_ro");
    if (ckRo) ckRo.onchange = () => { S.cfg.venv_readonly = ckRo.checked; render(); };
    const ckExtra = $("ck_extra_pkgs");
    if (ckExtra) ckExtra.onchange = () => { S.cfg.install_image_faceswap_pkgs = ckExtra.checked; renderStage(); };
    const ckRec = $("ck_recreate");
    if (ckRec) ckRec.onchange = () => { S.cfg.recreate_venv = ckRec.checked; render(); };
    const ckRet = $("ck_retorch");
    if (ckRet) ckRet.onchange = () => { S.cfg.reinstall_torch = ckRet.checked; };

    document.querySelectorAll("[data-ca]").forEach((el) => {
      el.onclick = () => { S.cfg.comfy_action = el.dataset.ca; renderStage(); };
    });
    const inComfyDir = $("in_comfy_dir");
    if (inComfyDir) inComfyDir.oninput = () => { setComfyDir(inComfyDir.value); };
    const inComfyPort = $("in_comfy_port");
    if (inComfyPort) inComfyPort.oninput = () => { S.cfg.comfy_port = portValue(inComfyPort.value); S.probes.comfy = null; renderStepper(); };
    const bBrowseComfy = $("b_browse_comfy");
    if (bBrowseComfy) bBrowseComfy.onclick = async () => {
      const p = await browseFolder(t("ui.pick_comfy"), S.cfg.comfy_dir);
      if (p) {
        setComfyDir(p);
        S.probes.comfy = await api("/api/probe/comfyui", { path: p, port: S.cfg.comfy_port });
        renderStage();
      }
    };
    const bCheckComfy = $("b_check_comfy");
    if (bCheckComfy) bCheckComfy.onclick = async () => {
      S.probes.comfy = await api("/api/probe/comfyui", { path: S.cfg.comfy_dir, port: S.cfg.comfy_port });
      render();
    };
    document.querySelectorAll("[data-pick-comfy]").forEach((b) => {
      b.onclick = async () => {
        setComfyDir(b.dataset.pickComfy);
        S.cfg.comfy_action = "existing";
        S.probes.comfy = await api("/api/probe/comfyui", { path: S.cfg.comfy_dir, port: S.cfg.comfy_port });
        render();
      };
    });
    document.querySelectorAll("[data-cn]").forEach((cb) => {
      cb.onchange = () => {
        const id = cb.dataset.cn;
        S.cfg.install_custom_nodes = cb.checked
          ? [...new Set([...S.cfg.install_custom_nodes, id])]
          : S.cfg.install_custom_nodes.filter((x) => x !== id);
      };
    });

    // Step 4: Model Search Paths & HF Token
    const bAddPath = $("b_add_path");
    if (bAddPath) bAddPath.onclick = async () => {
      const p = await browseFolder(t("ui.pick_model_add"));
      S.cfg.model_search_paths.push(p || "");
      renderStage();
      if (p) await scanModels();
    };
    const bScan = $("b_scan_models");
    if (bScan) bScan.onclick = () => scanModels();
    document.querySelectorAll("[data-sp-idx]").forEach((inp) => {
      inp.oninput = () => { S.cfg.model_search_paths[Number(inp.dataset.spIdx)] = inp.value; };
    });
    document.querySelectorAll("[data-sp-browse]").forEach((btn) => {
      btn.onclick = async () => {
        const idx = Number(btn.dataset.spBrowse);
        const p = await browseFolder(t("ui.pick_model"), S.cfg.model_search_paths[idx]);
        if (p) { S.cfg.model_search_paths[idx] = p; await scanModels(); }
      };
    });
    document.querySelectorAll("[data-sp-up]").forEach((btn) => {
      btn.onclick = async () => {
        const idx = Number(btn.dataset.spUp);
        if (idx > 0) {
          const arr = S.cfg.model_search_paths;
          [arr[idx - 1], arr[idx]] = [arr[idx], arr[idx - 1]];
          await scanModels();
        }
      };
    });
    document.querySelectorAll("[data-sp-rm]").forEach((btn) => {
      btn.onclick = async () => {
        S.cfg.model_search_paths.splice(Number(btn.dataset.spRm), 1);
        await scanModels();
      };
    });
    document.querySelectorAll("[data-dlm]").forEach((cb) => {
      cb.onchange = () => {
        const id = cb.dataset.dlm;
        S.cfg.download_models = cb.checked
          ? [...new Set([...S.cfg.download_models, id])]
          : S.cfg.download_models.filter((x) => x !== id);
      };
    });
    const inHf = $("in_hf_token");
    if (inHf) inHf.oninput = () => { S.cfg.hf_token = inHf.value; };
    const bTestHf = $("b_test_hf");
    if (bTestHf) bTestHf.onclick = async () => {
      S.probes.hf_test = await api("/api/probe/hf_token", { token: S.cfg.hf_token });
      renderStage();
    };
    const inHfHome = $("in_hf_home");
    if (inHfHome) inHfHome.oninput = () => { S.cfg.hf_home = inHfHome.value; };
    const bBrowseHfHome = $("b_browse_hfhome");
    if (bBrowseHfHome) bBrowseHfHome.onclick = async () => {
      const p = await browseFolder(t("ui.pick_hf"), S.cfg.hf_home);
      if (p) { S.cfg.hf_home = p; await scanModels(); }
    };

    // Step 5: Output & Ports
    const inOut = $("in_out_dir");
    if (inOut) inOut.oninput = () => { S.cfg.output_dir = inOut.value; S.outEdited = true; S.probes.output = null; };
    const bBrowseOut = $("b_browse_out");
    if (bBrowseOut) bBrowseOut.onclick = async () => {
      const p = await browseFolder(t("ui.pick_output"), S.cfg.output_dir);
      if (p) { S.cfg.output_dir = p; S.outEdited = true; S.probes.output = await api("/api/probe/path", { path: p }); renderStage(); }
    };
    const bCheckOut = $("b_check_out");
    if (bCheckOut) bCheckOut.onclick = async () => {
      S.probes.output = await api("/api/probe/path", { path: S.cfg.output_dir });
      S.probes.studio_port = await api("/api/probe/port", { port: S.cfg.studio_port });
      renderStage();
    };
    const inStudioPort = $("in_studio_port");
    if (inStudioPort) inStudioPort.oninput = () => { S.cfg.studio_port = portValue(inStudioPort.value); S.probes.studio_port = null; renderStepper(); };
    const inComfyArgs = $("in_comfy_args");
    if (inComfyArgs) inComfyArgs.oninput = () => { S.cfg.comfy_extra_args = inComfyArgs.value; };
    const inFfmpeg = $("in_ffmpeg");
    if (inFfmpeg) inFfmpeg.oninput = () => { S.cfg.ffmpeg_path = inFfmpeg.value; };
    document.querySelectorAll("[data-cl]").forEach((inp) => {
      inp.oninput = () => {
        const raw = inp.value.trim();
        S.cfg.cleanup = { ...(S.cfg.cleanup || S.boot.cleanup.values), [inp.dataset.cl]: /^-?\d+$/.test(raw) ? parseInt(raw, 10) : raw };
        renderStepper();
      };
      inp.onchange = () => renderStage();     // range note and the "lowered" warning, without stealing focus while typing
    });
    document.querySelectorAll("[data-cl-never]").forEach((cb) => {
      cb.onchange = () => {
        const k = cb.dataset.clNever, inp = $("in_cl_" + k);
        const raw = inp.value.trim();
        S.cfg.cleanup = { ...(S.cfg.cleanup || S.boot.cleanup.values), [k]: cb.checked ? CLEANUP_NEVER : (/^-?\d+$/.test(raw) ? parseInt(raw, 10) : raw) };
        renderStage();
        renderStepper();
      };
    });
    const bClReset = $("b_cl_reset");
    if (bClReset) bClReset.onclick = () => { S.cfg.cleanup = { ...S.boot.cleanup.values, ...Object.fromEntries(Object.entries(S.boot.cleanup.schema).map(([k, sc]) => [k, sc.default])) }; renderStage(); renderStepper(); };

    // Step 6: Install
    const bRun = $("b_run_install");
    if (bRun) bRun.onclick = async () => {
      await api("/api/install/start", installRequest());
    };
    const bCancel = $("b_cancel_install");
    if (bCancel) bCancel.onclick = async () => { await api("/api/install/cancel", {}); };
    const bLogs = $("b_toggle_logs");
    if (bLogs) bLogs.onclick = () => { S.showLogs = !S.showLogs; renderStage(); };
    const bCopy = $("b_copy_logs");
    if (bCopy) bCopy.onclick = () => {
      if (S.job && S.job.logs) navigator.clipboard?.writeText(S.job.logs.join("\n"));
    };

    // Step 7: Finish
    const bLaunch = $("b_launch_studio");
    if (bLaunch) bLaunch.onclick = async () => {
      bLaunch.disabled = true;
      const r = await api("/api/studio/launch", {});
      if (r.ok && r.url) {
        S.uiError = null;
        S.launchUrl = r.url;
        window.open(r.url, "_blank");
      } else if (!S.uiError) {
        const kind = ["python_not_found", "python_broken", "port_busy", "studio_crashed"].includes(r.error) ? r.error : "studio_crashed";
        S.uiError = {
          title_key: "err.launch_title",
          msg_key: `err.launch_${kind}`,
          hint_key: "err.launch_hint",
          params: { port: r.port || "" },
          detail: r.detail || r.error || "",
        };
      }
      renderStage();
    };
    const bCopyProf = $("b_copy_profile");
    if (bCopyProf) bCopyProf.onclick = async () => {
      try {
        const res = await api("/api/install/profile");
        if (res && res.token) {
          S.profileToken = res.token;
          S.profileCopied = false;
          try { await navigator.clipboard.writeText(res.token); S.profileCopied = true; } catch (_) {}
          renderStage();
          const inp = $("inp_profile_token");
          if (inp) { inp.focus(); inp.select(); }
        }
      } catch (e) {
        S.uiError = { title: t("err.generic_title"), msg: e.message || String(e), hint: "", detail: "" };
        renderStage();
      }
    };
    const bOpenCreds = $("b_open_credits");
    if (bOpenCreds) bOpenCreds.onclick = () => openPrivacyModal();
  }

  function openPrivacyModal() {
    const cr = S.boot.manifest.credits;
    const ownNote = S.lang === "de" ? cr.own.note_de : cr.own.note_en;
    $("modal_privacy_body").innerHTML = `
      <h4>🛡 ${esc(t("modal.privacy_h"))}</h4>
      <p>${esc(t("modal.privacy_p1"))}</p>
      <p>${esc(t("modal.privacy_p2"))}</p>

      <h4>♥ ${esc(t("modal.credits_own_h"))}</h4>
      <p><b>${esc(cr.own.title)}</b> · ${esc(cr.own.author)}<br><span style="color:var(--mut)">${esc(ownNote)}</span>
        ${cr.own.license ? `<br><span style="font-family:var(--mono);font-size:11.5px;color:var(--mut)">${esc(t("ui.col_license"))}: ${esc(cr.own.license)}</span>` : ""}
        ${cr.own.url ? `<br><a href="${esc(cr.own.url)}" target="_blank" rel="noopener">${esc(cr.own.url.replace(/^https:\/\//, ""))}</a>` : ""}</p>
      <p class="hint">${esc(t("modal.models_own_license"))}</p>

      <h4>★ ${esc(t("modal.credits_3p_h"))}</h4>
      <table class="credit-tbl">
        <thead><tr><th>${esc(t("ui.col_component"))}</th><th>${esc(t("ui.col_role"))}</th><th>${esc(t("ui.col_license"))}</th></tr></thead>
        <tbody>
          ${cr.third_party.map((c) => `
            <tr>
              <td><a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.name)}</a></td>
              <td>${esc(c.role)}</td>
              <td style="font-family:var(--mono);font-size:11.5px;color:var(--mut)">${esc(c.license)}</td>
            </tr>`).join("")}
        </tbody>
      </table>

      <h4>⚠ ${esc(t("modal.disclaimer_h"))}</h4>
      <p>${esc(t("modal.disclaimer_p1"))}</p>
      <p>${esc(t("modal.disclaimer_p2"))}</p>
    `;
    $("modal_privacy").hidden = false;
  }

  let _chromeBound = false;

  async function init() {
    const splash = $("boot_splash");
    const splashMsg = $("splash_msg");
    const splashBar = $("splash_bar");
    const splashErr = $("splash_err");
    const splashErrTitle = $("splash_err_title");
    const splashErrDetail = $("splash_err_detail");
    const splashRetry = $("splash_retry");

    // Reset splash state on retry
    if (splash) {
      splash.hidden = false;
      splash.classList.remove("done", "has-error");
    }
    if (splashBar) splashBar.hidden = false;
    if (splashErr) splashErr.hidden = true;
    document.body.classList.add("is-loading");

    // Load browser language immediately so splash messages are localized right away
    const detectedLang = detectBrowserLang();
    try {
      await loadLang(detectedLang, false);
    } catch (_) {
      // Fallback to built-in English strings in HTML if i18n fetch fails
    }

    const phases = ["boot.phase_hw", "boot.phase_py", "boot.phase_comfy", "boot.phase_cfg"];
    let phaseIdx = 0;
    const setPhase = () => {
      if (splashMsg) splashMsg.textContent = t(phases[phaseIdx]);
    };
    setPhase();
    const phaseTimer = setInterval(() => {
      phaseIdx = (phaseIdx + 1) % phases.length;
      setPhase();
    }, 1500);

    let boot;
    try {
      boot = await api("/api/bootstrap");
    } finally {
      clearInterval(phaseTimer);
    }

    if (!boot || !boot.versions || boot.ok === false) {
      if (splash) splash.classList.add("has-error");
      if (splashBar) splashBar.hidden = true;
      if (splashMsg) splashMsg.textContent = "";
      if (splashErrTitle) splashErrTitle.textContent = t("boot.err_title");
      if (splashErrDetail) {
        splashErrDetail.textContent = (boot && (boot.detail || boot.error)) || (S.uiError && S.uiError.detail) || "Bootstrap failed";
      }
      if (splashRetry) {
        splashRetry.textContent = t("boot.retry");
        splashRetry.onclick = () => init();
      }
      if (splashErr) splashErr.hidden = false;
      return;
    }

    if (splashMsg) splashMsg.textContent = t("boot.phase_cfg");
    S.boot = boot;
    S.job = boot.job;

    $("v_studio").textContent = "v" + (boot.versions.studio_version || "?");
    $("v_inst").textContent = "v" + (boot.versions.installer_version || "?");
    $("foot_ver").textContent = `Studio v${boot.versions.studio_version} · Installer v${boot.versions.installer_version}`;

    // Initialize defaults from existing .env or discovered paths
    const ex = boot.existing_env || {};
    S.cfg.cuda_wheel = (boot.gpu.recommended_wheel && boot.gpu.recommended_wheel.id) || "cu128";
    S.cfg.venv_dir = pjoin(boot.studio_dir, "venv");
    if (ex.STUDIO_PYTHON) {
      S.cfg.venv_action = "existing";
      S.cfg.python_path = ex.STUDIO_PYTHON;
    } else if (boot.discovered_venvs && boot.discovered_venvs.length) {
      S.cfg.venv_action = "existing";
      S.cfg.python_path = boot.discovered_venvs[0].path;   // step 2 probes it again, including the import check
    }
    S.cfg.comfy_port = Number(ex.COMFYUI_PORT) || boot.manifest.ports.comfyui_default;
    S.cfg.studio_port = Number(ex.STUDIO_PORT) || boot.manifest.ports.studio_default;
    S.cfg.comfy_extra_args = ex.COMFYUI_EXTRA_ARGS || "";
    S.cfg.ffmpeg_path = ex.FFMPEG_PATH || "";
    S.cfg.hf_home = ex.HF_HOME || "";
    S.cfg.cleanup = boot.cleanup && !boot.cleanup.exists ? { ...boot.cleanup.values } : null;

    if (ex.COMFYUI_DIR) {
      S.cfg.comfy_action = "existing";
      S.cfg.comfy_dir = ex.COMFYUI_DIR;
    } else if (boot.discovered_comfyui && boot.discovered_comfyui.length) {
      S.cfg.comfy_action = "existing";
      S.cfg.comfy_dir = boot.discovered_comfyui[0].path;
      S.probes.comfy = boot.discovered_comfyui[0];
    } else {
      S.cfg.comfy_action = "install";
      S.cfg.comfy_dir = pjoin(boot.studio_dir, "ComfyUI");
    }

    const comfyOutput = pjoin(S.cfg.comfy_dir, "output");
    S.cfg.output_dir = ex.STUDIO_OUTPUT_DIR || comfyOutput;
    S.outEdited = !samePath(S.cfg.output_dir, comfyOutput);
    if (ex.MODEL_SEARCH_PATHS) {
      S.cfg.model_search_paths = ex.MODEL_SEARCH_PATHS.split(";").map((s) => s.trim()).filter(Boolean);
    }
    if (boot.env_existed) {
      S.cfg.mode = "config_only";
    }

    // Bind global chrome events once
    if (!_chromeBound) {
      _chromeBound = true;
      $("lang_sel").onchange = () => loadLang($("lang_sel").value);
      $("btn_expert").onclick = () => { S.expert = !S.expert; render(); };
      $("btn_privacy").onclick = () => openPrivacyModal();
      $("foot_credits").onclick = (e) => { e.preventDefault(); openPrivacyModal(); };
      $("modal_close").onclick = () => { $("modal_privacy").hidden = true; };
      $("modal_privacy").onclick = (e) => { if (e.target === $("modal_privacy")) $("modal_privacy").hidden = true; };

      $("btn_back").onclick = () => {
        const vis = visibleSteps();
        const idx = vis.indexOf(S.step);
        if (idx > 0) {
          S.step = vis[idx - 1];
          S.visited.add(S.step);
          S.stepGen++;
          render();
          onEnterStep(S.stepGen);
        }
      };
      $("btn_next").onclick = () => {
        const vis = visibleSteps();
        const idx = vis.indexOf(S.step);
        if (idx < vis.length - 1) {
          S.step = vis[idx + 1];
          S.visited.add(S.step);
          S.stepGen++;
          render();
          onEnterStep(S.stepGen);
        }
      };
    }

    connectSSE();

    const initialLang = ex.STUDIO_LANG || detectedLang;
    if (initialLang !== S.lang) {
      await loadLang(initialLang, true);
    } else {
      applyStaticI18n();
      render();
    }

    // Reveal the fully rendered interface and smoothly fade out the splash screen
    requestAnimationFrame(() => {
      document.body.classList.remove("is-loading");
      if (splash) {
        splash.classList.add("done");
        setTimeout(() => { splash.hidden = true; }, 360);
      }
    });
  }

  init();
})();
