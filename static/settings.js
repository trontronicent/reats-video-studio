/* Settings page: cleanup thresholds (with a warning and the studio trash when a value deletes more than before),
   the studio trash, and the .env values (checked, with consequences, before anything is written). */
const Settings = (() => {
  const { $, get, post, toast, esc } = App;
  const FIELDS = [["uploads_days", "set.days"], ["input_days", "set.days"], ["history_keep", "set.entries"],
                  ["proxy_days", "set.days"], ["trash_days", "set.days"]];
  const ENV_GROUPS = [
    ["env.g_ports", ["STUDIO_PORT", "COMFYUI_PORT", "COMFYUI_EXTRA_ARGS", "COMFYUI_MANAGED"]],
    ["env.g_dirs", ["STUDIO_OUTPUT_DIR", "MODEL_SEARCH_PATHS", "FACESWAP_MODEL_DIRS"]],
    ["env.g_programs", ["FFMPEG_PATH", "FFPROBE_PATH"]],
    ["env.g_hf", ["HF_HOME", "HF_TOKEN"]],
  ];
  const NEVER = 0;                       // "do not delete automatically" (history: keep every entry)
  let S = null, E = null, wired = false;
  const msg = e => I18N.msg({ key: e.key, params: e.params || {}, error: "" });
  // sizes: small files must not read "0.0 MB"
  const size = b => b < 1048576 ? I18N.num(Math.max(1, Math.round(b / 1024)), 0) + " KB" : I18N.num(b / 1048576, 1) + " MB";
  const mb = (v, n) => v === 0 && n ? "< " + I18N.num(0.1, 1) : I18N.num(v, 1);

  /* ---------------------------------------------------------------- cleanup */
  function renderFields() {
    $("set_fields").innerHTML = FIELDS.map(([k, unit]) => {
      const sc = S.schema[k], tip = esc(t("set." + k + "_tip")), off = S.values[k] === NEVER;
      const nv = k === "history_keep" ? "set.never_keep" : "set.never";
      return `<div class="set-row" data-k="${k}"><label for="set_${k}" title="${tip}">${esc(t("set." + k))}</label>
        <input type="number" id="set_${k}" min="${sc.min}" max="${sc.max}" step="1" value="${off ? sc.default : S.values[k]}" title="${tip}" ${off ? "disabled" : ""}>
        <span>${esc(t(unit))}</span><span class="def">${esc(t("set.default", { v: sc.default }))}</span>
        <label class="never" title="${esc(t(nv + "_tip"))}"><input type="checkbox" id="set_${k}_never" ${off ? "checked" : ""}> ${esc(t(nv))}</label></div>`;
    }).join("");
    for (const [k] of FIELDS) $("set_" + k + "_never").onchange = e => { $("set_" + k).disabled = e.target.checked; };
    $("set_broken").hidden = !S.broken;
    $("set_busy").hidden = !S.busy;
  }
  function readFields() {
    const v = {};
    for (const [k] of FIELDS) {
      if ($("set_" + k + "_never").checked) { v[k] = NEVER; continue; }
      const raw = $("set_" + k).value.trim(); v[k] = /^-?\d+$/.test(raw) ? parseInt(raw, 10) : raw;
    }
    return v;
  }
  function showErrors(errs) {
    document.querySelectorAll("#set_fields .set-row").forEach(row => {
      const k = row.dataset.k, e = errs && errs[k], inp = row.querySelector("input");
      inp.classList.toggle("bad", !!e);
      row.querySelector(".err")?.remove();
      if (e) row.insertAdjacentHTML("beforeend", `<div class="err">${esc(msg(e))}</div>`);
    });
  }
  function warnBody(pv, trashDays) {
    const until = trashDays === NEVER ? "" : new Date(Date.now() + trashDays * 86400000).toLocaleDateString(I18N.lang());
    const lines = Object.entries(pv.rules).map(([r, x]) =>
      `<li>${esc(t("set.warn_line", { rule: t("set.rule_" + r), n: x.count, mb: mb(x.mb, x.count) }))}<div class="ex">${x.examples.map(esc).join(", ")}${x.count > x.examples.length ? ", …" : ""}</div></li>`);
    return `<p>${esc(t("set.warn_intro"))}</p><ul>${lines.join("")}</ul><p>${esc(until ? t("set.warn_trash", { date: until }) : t("set.warn_trash_never"))}</p>`
      + (pv.rules.trash ? `<p class="note">${esc(t("set.warn_gone"))}</p>` : "");
  }
  function confirmCleanup(pv, trashDays) {
    return new Promise(resolve => {
      const m = $("m_set_warn"), ok = $("m_set_warn_ok");
      $("m_set_warn_body").innerHTML = warnBody(pv, trashDays);
      ok.textContent = t("set.warn_ok", { n: pv.count });
      m.hidden = false;
      // closed any other way (✕, Cancel, Esc): no
      const mo = new MutationObserver(() => { if (m.hidden) { mo.disconnect(); ok.onclick = null; resolve(false); } });
      mo.observe(m, { attributes: true, attributeFilter: ["hidden"] });
      ok.onclick = () => { mo.disconnect(); ok.onclick = null; m.hidden = true; resolve(true); };
    });
  }
  async function saveCleanup() {
    const values = readFields();
    let res;
    try { res = await post("/api/settings/save", { values }); }
    catch (e) {
      const d = e.data || {};
      if (d.errors) { showErrors(d.errors); return; }
      if (d.busy) { $("set_busy").hidden = false; toast(e.message, true); return; }
      if (!d.preview) { toast(e.message, true); return; }
      showErrors(null);
      if (!await confirmCleanup(d.preview, values.trash_days)) return;
      try { res = await post("/api/settings/save", { values, confirm: true, expect: d.preview.expect }); }
      catch (e2) { toast(e2.message, true); await load(); return; }
    }
    showErrors(null);
    const r = res.result || {};
    toast(r.trashed || r.deleted ? t("set.done", { t: r.trashed, d: r.deleted }) : t("set.saved"));
    if (r.failed && r.failed.length) toast(t("set.failed", { n: r.failed.length }), true);
    await load();
  }

  /* ---------------------------------------------------------------- trash */
  function age(ts) {
    const a = App.ago(ts);
    return Date.now() / 1000 - ts < 90 ? a : t("set.trash_age", { t: a });       // never "vor gerade eben"
  }
  async function loadTrash() {
    let tr;
    try { tr = await get("/api/trash"); }
    catch (e) {                                                          // not "empty": its index cannot be read right now
      $("set_trash_head").textContent = ""; $("set_restore").disabled = $("set_empty").disabled = true;
      $("set_trash_list").innerHTML = `<p class="hint">${esc(e.message)}</p>`;
      return null;
    }
    $("set_trash_head").textContent = t("set.trash_head", { n: tr.count, mb: mb(tr.mb, tr.count) });
    $("set_trash_list").innerHTML = tr.count ? `<div class="set-trash">${tr.items.map(e =>
      `<label title="${esc(t("set.trash_pick_tip"))}"><input type="checkbox" data-id="${esc(e.id)}" ${e.restorable ? "" : "disabled"}>
        <span class="nm">${esc(e.name)}</span><span>${size(e.size)}</span>
        <span>${esc(e.rule ? t("set.rule_" + e.rule) : "")}</span><span>${esc(age(e.trashed))}</span></label>`).join("")}</div>`
      : `<p class="hint">${esc(t("set.trash_empty_list"))}</p>`;
    $("set_restore").disabled = $("set_empty").disabled = !tr.count;
    return tr;
  }
  async function restore() {
    const ids = [...document.querySelectorAll("#set_trash_list input:checked")].map(i => i.dataset.id);
    if (!ids.length) return;
    try {
      const r = await post("/api/trash/restore", { ids });
      if (r.restored.length) toast(t("set.trash_restored", { n: r.restored.length }));
      if (r.conflict.length) toast(t("set.trash_conflict", { n: r.conflict.length }), true);
      if (r.failed.length) toast(t("set.trash_no_origin", { n: r.failed.length }), true);
      if (r.history_full && r.history_full.length) toast(t("set.trash_history_full", { n: r.history_full.length }), true);
    } catch (e) { toast(e.message, true); }
    await loadTrash();
  }
  async function emptyTrash() {
    const tr = await get("/api/trash").catch(e => { toast(e.message, true); return null; });
    if (!tr || !tr.count || !await App.confirm(t("set.trash_empty_q", { n: tr.count, mb: mb(tr.mb, tr.count) }), t("set.trash_empty"), t("set.trash_empty_ok"))) return;
    try { await post("/api/trash/empty", {}); } catch (e) { toast(e.message, true); }
    await loadTrash();
  }

  /* ---------------------------------------------------------------- .env */
  function envInput(k) {
    const v = E.values[k] ?? "", locked = E.overridden.includes(k);
    const tip = esc(t("env." + k + "_tip"));
    let field;
    if (k === "COMFYUI_MANAGED") field = `<input type="checkbox" id="env_${k}" ${v !== "false" ? "checked" : ""} ${locked ? "disabled" : ""} title="${tip}">`;
    else if (k === "HF_TOKEN") field = `<span><input type="password" id="env_${k}" autocomplete="off" placeholder="${esc(t(E.has_token ? "env.token_set" : "env.token_none"))}" title="${tip}" ${locked ? "disabled" : ""}>
        ${E.has_token ? `<label class="hint" title="${esc(t("env.token_clear_tip"))}"><input type="checkbox" id="env_token_clear" ${locked ? "disabled" : ""}> ${esc(t("env.token_clear"))}</label>` : ""}</span>`;
    else field = `<input type="text" id="env_${k}" value="${esc(v)}" title="${tip}" ${locked ? "disabled" : ""}>`;
    return `<div class="env-row" data-k="${k}"><label for="env_${k}" title="${tip}">${esc(t("env." + k))}</label>${field}
      ${locked ? `<div class="ovr">${esc(t("env.overridden"))}</div>` : ""}</div>`;
  }
  function renderEnv() {
    if (!E.exists) { $("env_fields").innerHTML = `<p class="hint">${esc(t("env.missing"))}</p>`; $("env_save").disabled = true; return; }
    $("env_save").disabled = false;
    $("env_restart").hidden = !E.restart_needed;
    $("env_fields").innerHTML = ENV_GROUPS.map(([g, keys]) => `<div class="env-group">${esc(t(g))}</div>${keys.map(envInput).join("")}`).join("")
      + `<div class="env-group">${esc(t("env.g_installer"))}</div>`
      + E.installer_only.map(k => `<div class="env-row"><span title="${esc(t("env.installer_tip"))}">${esc(t("env." + k))}</span><span class="ro" title="${esc(t("env.installer_tip"))}">${esc(E.values[k] || "")}</span></div>`).join("");
  }
  function envChanges() {
    const ch = {};
    for (const [, keys] of ENV_GROUPS) for (const k of keys) {
      const el = $("env_" + k);
      if (!el || el.disabled) continue;
      if (k === "COMFYUI_MANAGED") { const v = el.checked ? "true" : "false"; if (v !== (E.values[k] || "true")) ch[k] = v; }
      else if (k === "HF_TOKEN") { const clear = $("env_token_clear")?.checked; if (clear) ch[k] = ""; else if (el.value.trim()) ch[k] = el.value.trim(); }
      else if (el.value.trim() !== (E.values[k] || "")) ch[k] = el.value.trim();
    }
    return ch;
  }
  function envErrors(errs) {
    document.querySelectorAll("#env_fields .env-row").forEach(row => {
      const e = errs && errs[row.dataset.k], inp = row.querySelector("input");
      if (inp) inp.classList.toggle("bad", !!e);
      row.querySelector(".err")?.remove();
      if (e) row.insertAdjacentHTML("beforeend", `<div class="err">${esc(msg(e))}</div>`);
    });
  }
  function envTable(pv) {
    const rows = pv.rows.map(r => `<tr><td>${esc(t("env." + r.key))}</td><td>${esc(r.old)}</td><td>${esc(r.new)}${pv.errors[r.key] ? `<div class="err">${esc(msg(pv.errors[r.key]))}</div>` : ""}${r.notes.map(n => `<div class="note">${esc(msg(n))}</div>`).join("")}</td></tr>`).join("");
    return `<p>${esc(t("env.warn_intro"))}</p><table><tr><th>${esc(t("env.col_key"))}</th><th>${esc(t("env.col_old"))}</th><th>${esc(t("env.col_new"))}</th></tr>${rows}</table>`;
  }
  async function saveEnv() {
    const changes = envChanges();
    if (!Object.keys(changes).length) { toast(t("env.nothing")); return; }
    let pv;
    try { pv = await post("/api/settings/env/preview", { base: E.base, changes }); } catch (e) { toast(e.message, true); return; }
    envErrors(pv.errors);
    if (!pv.rows.length) { toast(t("env.nothing")); return; }
    const m = $("m_env_warn"), ok = $("m_env_warn_ok");
    $("m_env_warn_body").innerHTML = envTable(pv);
    ok.disabled = Object.keys(pv.errors).length > 0;
    m.hidden = false;
    ok.onclick = async () => {
      ok.onclick = null; m.hidden = true;
      try {
        E = await post("/api/settings/env/save", { base: E.base, changes });
        renderEnv();
        toast(t("env.saved"));
        if (E.yaml && E.yaml.ok === false && !E.yaml.skipped) toast(t("env.yaml_failed", { error: E.yaml.error || E.yaml.reason || "" }), true);
      }
      catch (e) { toast(e.message, true); await loadEnv(); }
    };
  }
  async function loadEnv() { E = await get("/api/settings/env"); renderEnv(); }
  /* ---------------------------------------------------------------- bug report */
  // the ZIP is built on demand (GPU probe included, a second or two) and saved like any download
  async function saveDiagnostics() {
    const b = $("about_diag"), label = b.textContent;
    b.disabled = true; b.textContent = t("about.diag_busy");
    try {
      const r = await fetch("/api/diagnostics");
      if (!r.ok) throw new Error(r.status + " " + r.statusText);
      const name = (/filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "") || [])[1] || "diagnostics.zip";
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a");
      a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
      toast(t("about.diag_done", { name }));
    } catch (e) { toast(e.message, true); }
    finally { b.disabled = false; b.textContent = label; }
  }

  async function openInstaller() { try { await post("/api/settings/open_installer", {}); } catch (e) { toast(e.message, true); } }

  /* ---------------------------------------------------------------- page */
  async function load() {
    const st = App.getStatus && App.getStatus();
    $("about_ver").textContent = st && st.version ? t("about.ver", { v: st.version }) : "";
    S = await get("/api/settings");
    renderFields();
    await loadTrash();
  }
  function wire() {
    if (wired) return;
    wired = true;
    $("set_save").onclick = saveCleanup;
    $("set_reset").onclick = () => { for (const [k] of FIELDS) { $("set_" + k + "_never").checked = $("set_" + k).disabled = S.schema[k].default === NEVER; $("set_" + k).value = S.schema[k].default; } showErrors(null); };
    $("set_restore").onclick = restore;
    $("set_empty").onclick = emptyTrash;
    $("env_save").onclick = saveEnv;
    $("env_installer").onclick = openInstaller;
    $("about_diag").onclick = saveDiagnostics;
    window.addEventListener("vs:lang", relabel);
  }
  // language switch: render again in the new language, keeping what was typed and ticked
  function relabel() {
    if (!S || $("tab-settings").hidden) return;
    const keep = [...document.querySelectorAll("#tab-settings input")].map(i => [i.id || i.dataset.id, i.type === "checkbox" ? i.checked : i.value]);
    renderFields();
    if (E) renderEnv();
    loadTrash().then(() => {
      for (const [id, v] of keep) {
        const el = $(id) || document.querySelector(`#set_trash_list input[data-id="${CSS.escape(id || "")}"]`);
        if (el) el[el.type === "checkbox" ? "checked" : "value"] = v;
      }
    }).catch(() => { });
  }
  async function activate() {
    wire();
    try { await Promise.all([load(), loadEnv(), Update.loadSettings()]); } catch (e) { toast(e.message, true); }
  }
  return { activate };
})();
