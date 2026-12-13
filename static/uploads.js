/* Video uploads: streams files to /api/video/upload (raw body, real upload progress via XHR), then follows the server-side
   import job (hash -> analyse -> convert if the browser can't play it -> thumbnail). A small dock bottom-right lists every
   file with its phase, progress and cancel; finished clips can be opened directly. onDone(itemId) lets callers (the editor)
   place the clip once it exists. */
const VideoUp = (() => {
  const { $, get, post, toast, esc, fmt } = App;
  const EXT_RE = /\.(mp4|mov|m4v|mkv|webm|avi|mts|m2ts|ts|wmv|mpg|mpeg|3gp|flv|ogv)$/i;
  const isVideoFile = f => /^video\//i.test(f.type || "") || EXT_RE.test(f.name || "");
  const rows = [];            // {key, name, size, xhr, pct, phase, status, job, item_id, error, dupe, onDone}
  let queue = Promise.resolve(), pollT = 0, collapsed = false;
  const sizeTxt = b => b >= 2 ** 30 ? fmt(b / 2 ** 30, 2) + " GB" : fmt(b / 2 ** 20, 1) + " MB";

  function upload(files, onDone) {
    const arr = Array.from(files || []).filter(isVideoFile);
    for (const f of arr) {
      const r = { key: Math.random().toString(36).slice(2), name: f.name, size: f.size, pct: 0, phase: "vu.ph_upload", status: "upload", onDone };
      rows.push(r);
      const big = App.uploadTooBig(f, "video");
      if (big) { r.status = "error"; r.error = big; continue; }   // shown in the dock like a refused upload, never sent
      queue = queue.then(() => send(f, r));       // one upload at a time: keeps the disk and the import queue in order
    }
    if (arr.length) { collapsed = false; render(); }
    return arr.length;
  }

  function send(f, r) {
    if (r.status === "cancelled") return Promise.resolve();
    return new Promise(resolve => {
      const xhr = new XMLHttpRequest();
      r.xhr = xhr;
      xhr.open("POST", "/api/video/upload?name=" + encodeURIComponent(f.name));
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      let last = 0;
      xhr.upload.onprogress = e => {
        if (!e.lengthComputable) return;
        r.pct = 100 * e.loaded / e.total;
        if (Date.now() - last > 150) { last = Date.now(); renderRow(r); }
      };
      xhr.onload = () => {
        r.xhr = null;
        let j = {};
        try { j = JSON.parse(xhr.responseText || "{}"); } catch (e) { }
        if (xhr.status === 200 && j.job) { r.job = j.job.id; r.status = "import"; r.phase = j.job.phase; r.pct = 0; poll(); }
        else { r.status = "error"; r.error = I18N.msg({ key: j.key, params: j.params, error: j.error || "HTTP " + xhr.status }); }
        render(); resolve();
      };
      xhr.onerror = () => { r.xhr = null; r.status = "error"; r.error = t("err.upload_incomplete"); render(); resolve(); };
      xhr.onabort = () => { r.xhr = null; r.status = "cancelled"; r.phase = "vu.cancelled"; render(); resolve(); };
      xhr.send(f);
      render();
    });
  }

  async function poll() {
    clearTimeout(pollT);
    if (!rows.some(r => r.status === "import")) return;
    let st;
    try { st = await get("/api/video/import/state"); } catch (e) { pollT = setTimeout(poll, 2000); return; }
    let finished = false;
    for (const r of rows) {
      if (r.status !== "import") continue;
      const j = st.jobs.find(x => x.id === r.job);
      if (!j) continue;
      r.phase = j.phase; r.pct = j.pct || 0;
      if (j.status === "ok") { r.status = "ok"; r.item_id = j.item_id; r.dupe = j.dupe; finished = true; }
      else if (j.status === "error") { r.status = "error"; r.error = j.error ? I18N.t(j.error.key, j.error.params || {}) : t("vu.ph_error"); }
      else if (j.status === "cancelled") r.status = "cancelled";
    }
    if (finished) {
      await App.reloadLib();
      for (const r of rows) if (r.status === "ok" && !r.notified) {
        r.notified = true;
        toast(r.dupe ? t("vu.dupe", { name: r.name }) : t("vu.done", { name: r.name }));
        if (r.onDone) { try { r.onDone(r.item_id); } catch (e) { console.error(e); } }
      }
    }
    render();
    if (rows.some(r => r.status === "import")) pollT = setTimeout(poll, 700);
    else autoFold();
  }

  function cancel(r) {
    if (r.xhr) r.xhr.abort();
    else if (r.status === "import" && r.job) post("/api/video/import/cancel", { id: r.job }).then(poll).catch(e => toast(e.message, true));
    else if (r.status === "upload") { r.status = "cancelled"; r.phase = "vu.cancelled"; render(); }
  }
  /** everything finished without errors: fold the dock after a moment so it stops covering the page */
  let foldT = 0;
  function autoFold() {
    clearTimeout(foldT);
    foldT = setTimeout(() => { if (!busy() && !rows.some(r => r.status === "error") && !collapsed) { collapsed = true; render(); } }, 5000);
  }
  const busy = () => rows.some(r => r.status === "upload" || r.status === "import");

  // ---------------------------------------------------------------- dock
  function dock() {
    let d = $("vu_dock");
    if (!d) {
      d = document.createElement("div"); d.id = "vu_dock"; d.className = "vu-dock";
      document.body.appendChild(d);
    }
    return d;
  }
  function rowHtml(r) {
    const active = r.status === "upload" || r.status === "import";
    const pct = r.status === "ok" ? 100 : r.pct || 0;
    const ind = active && r.status === "import" && (r.phase === "vu.ph_probe" || r.phase === "vu.ph_thumb" || r.phase === "vu.ph_queued");
    const msg = r.status === "error" ? `<small class="vu-err" title="${esc(r.error || "")}">${esc(r.error || "")}</small>`
      : `<small>${esc(t(r.phase || "vu.ph_upload"))}${active && !ind ? " · " + fmt(pct, 0) + " %" : ""}</small>`;
    const act = active ? `<button class="icon sm" data-a="x" title="${esc(t("job.cancel"))}">✕</button>`
      : r.status === "ok" ? `<button class="btn sm ghost" data-a="open">${esc(t("vu.open"))}</button>` : "";
    return `<div class="vu-row ${r.status}" data-k="${r.key}">
      <div class="vu-l"><b title="${esc(r.name)}">${esc(r.name)}</b><span>${sizeTxt(r.size)}</span></div>
      <div class="vu-m">${msg}${active ? `<div class="vu-prog${ind ? " ind" : ""}"><i style="width:${ind ? 100 : Math.max(2, pct)}%"></i></div>` : ""}</div>
      <div class="vu-r">${r.status === "ok" ? '<span class="tag ok">✓</span>' : r.status === "error" ? '<span class="tag error">!</span>' : ""}${act}</div></div>`;
  }
  function render() {
    const d = dock();
    document.body.classList.toggle("vu-on", rows.length > 0);
    if (!rows.length) { d.hidden = true; return; }
    d.hidden = false;
    requestAnimationFrame(() => document.documentElement.style.setProperty("--vu-h", d.offsetHeight + "px"));
    const n = rows.filter(r => r.status === "upload" || r.status === "import").length;
    d.innerHTML = `<div class="vu-head"><span class="lbl">${esc(n ? t("vu.title_busy", { n }) : t("vu.title"))}</span><span class="grow"></span>
        ${!n ? `<button class="icon sm" data-a="clear" title="${esc(t("vu.clear"))}">✕</button>` : ""}
        <button class="icon sm" data-a="fold" title="${esc(t("vu.fold"))}">${collapsed ? "▴" : "▾"}</button></div>
      ${collapsed ? "" : `<div class="vu-list">${rows.slice().reverse().map(rowHtml).join("")}</div>`}`;
    d.querySelector("[data-a=fold]").onclick = () => { collapsed = !collapsed; render(); };
    const cl = d.querySelector("[data-a=clear]");
    if (cl) cl.onclick = () => { rows.splice(0); post("/api/video/import/clear", {}).catch(() => { }); render(); };
    d.querySelectorAll(".vu-row").forEach(el => {
      const r = rows.find(x => x.key === el.dataset.k);
      el.querySelectorAll("button").forEach(b => b.onclick = () => {
        if (b.dataset.a === "x") cancel(r);
        else if (b.dataset.a === "open" && r.item_id) {
          if (typeof MediaLib !== "undefined" && document.getElementById("tab-media") && !document.getElementById("tab-media").hidden) MediaLib.openVideoDetail(r.item_id);
          else { App.select(r.item_id, true); App.setTab("create"); }
        }
      });
    });
  }
  const renderRow = () => render();      // a handful of rows: re-rendering the dock is cheaper than diffing

  function init() {
    // a file dropped next to a drop zone must not make the browser navigate away to it
    const files = e => e.dataTransfer && [...(e.dataTransfer.types || [])].includes("Files");
    window.addEventListener("dragover", e => { if (files(e)) e.preventDefault(); });
    window.addEventListener("drop", e => { if (files(e)) e.preventDefault(); });
    window.addEventListener("beforeunload", e => { if (rows.some(r => r.status === "upload")) { e.preventDefault(); e.returnValue = ""; } });
    window.addEventListener("vs:lang", () => { if (rows.length) render(); });
    // pick up imports still running after a page reload
    get("/api/video/import/state").then(st => {
      for (const j of st.jobs) if (j.status === "running" || j.status === "queued")
        rows.push({ key: j.id, name: j.name, size: j.size, pct: j.pct, phase: j.phase, status: "import", job: j.id });
      if (rows.length) { render(); poll(); }
    }).catch(() => { });
  }

  return { init, upload, isVideoFile, busy };
})();
