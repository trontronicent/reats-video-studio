/* Reat's Video Studio - app shell: tabs, status bar, server control, library sidebar, preferences, shared helpers. */
const App = (() => {
  const $ = id => document.getElementById(id);
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const fmt = (v, d = 1) => I18N.num(v, d);
  let status = null, lib = [], libRev = -1, libFilter = "all", libOrient = "all", libRate = "all", libQuery = "", selId = null, tab = "create", prefs = { lang: "en", loop: false, update_check: true };
  let libStack = true; const libOpen = new Set();        // stack takes of the same prompt (per browser); keys of expanded stacks
  try { libStack = localStorage.getItem("vs_lib_stack") !== "0"; } catch (e) { }

  // Server errors carry {error, key, params, hint_key, hint_params, detail}; messages are translated when keys are known.
  async function call(u, opt) {
    let r;
    try { r = await fetch(u, opt); } catch (netErr) {
      const e = new Error(t("err.studio_unreachable")); e.network = true; throw e;
    }
    let j = {}; try { j = await r.json(); } catch (e) { }
    if (!r.ok) {
      const e = new Error(I18N.msg({ key: j.key, params: j.params, error: j.error || ("HTTP " + r.status) }));
      e.data = j;
      e.hint = j.hint_key ? I18N.msg({ key: j.hint_key, params: j.hint_params || {}, error: "" }) : "";
      e.detail = j.detail || "";
      throw e;
    }
    return j;
  }
  const get = u => call(u);
  const post = (u, b) => call(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) });
  function toast(msg, err, hint, action) {
    let stack = $("toast_stack");
    if (!stack) { stack = document.createElement("div"); stack.id = "toast_stack"; stack.className = "toast-stack"; document.body.appendChild(stack); }
    const el = document.createElement("div"); el.className = "toast" + (err ? " err" : "");
    el.innerHTML = `<div>${esc(msg)}</div>` + (hint ? `<div class="thint">${esc(hint)}</div>` : "") + (action ? `<button type="button" class="btn sm toast-act">${esc(action.label)}</button>` : "");
    el.onclick = () => el.remove();
    if (action) el.querySelector(".toast-act").onclick = () => { el.remove(); action.run(); };
    stack.appendChild(el);
    while (stack.children.length > 5) stack.firstElementChild.remove();
    setTimeout(() => { if (el.isConnected) el.remove(); }, action ? 7000 : err ? (hint ? 10000 : 7500) : 3500);
  }
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ago = ts => { const s = Date.now() / 1000 - ts; return s < 90 ? t("time.now") : s < 5400 ? t("time.min", { n: Math.round(s / 60) }) : s < 129600 ? t("time.h", { n: Math.round(s / 3600) }) : t("time.d", { n: Math.round(s / 86400) }); };
  const MODE = new Proxy({}, { get: (_o, k) => t("mode." + String(k)) });
  const orient = (w, h) => w > h ? "landscape" : w < h ? "portrait" : "square";
  // Source images: uploaded originals live in the studio (/img), legacy ones in the ComfyUI input folder, library copies in /libimg.
  const imgUrl = n => !n ? "" : n.startsWith("studio_") ? "/input/" + encodeURIComponent(n) : "/img/" + encodeURIComponent(n);
  const words = s => (String(s || "").trim().match(/\S+/g) || []).length;

  /* ---- shared chart: VRAM / RAM / GPU load, RAM guard line, step boundaries */
  function drawChart(cv, S, o) {
    o = o || {};
    const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
    cv.width = w * dpr; cv.height = h * dpr;
    const g = cv.getContext("2d"); g.scale(dpr, dpr); g.clearRect(0, 0, w, h);
    const line = css("--line2"), mut = css("--mut");
    if (!S || S.length < 2) { g.fillStyle = mut; g.font = "11px sans-serif"; g.fillText(t("chart.none"), 12, 20); return; }
    const L = 34, R = 6, T = 6, B = 16, pw = w - L - R, ph = h - T - B, span = o.span || 300;
    const t1 = S[S.length - 1][0], t0 = Math.max(S[0][0], t1 - span);
    const ymax = Math.max(o.vramTotal || 24, o.ramTotal || 64);
    const X = x => L + (x - t0) / (t1 - t0) * pw, Y = v => T + ph - (v / ymax) * ph;
    g.strokeStyle = line; g.fillStyle = mut; g.font = "10px " + css("--mono"); g.lineWidth = 1;
    for (let v = 0; v <= ymax + 1; v += 16) { g.beginPath(); g.moveTo(L, Y(v)); g.lineTo(w - R, Y(v)); g.stroke(); g.fillText(v + "", 4, Y(v) + 3); }
    g.strokeStyle = mut; g.setLineDash([2, 4]);
    for (const b of (o.bounds || [])) if (b >= t0 && b <= t1) { g.beginPath(); g.moveTo(X(b), T); g.lineTo(X(b), T + ph); g.stroke(); }
    if (o.guard > 0) { g.strokeStyle = css("--err"); g.setLineDash([6, 4]); g.beginPath(); g.moveTo(L, Y(o.ramTotal - o.guard)); g.lineTo(w - R, Y(o.ramTotal - o.guard)); g.stroke(); }
    g.setLineDash([]);
    for (const [i, c, sc] of [[1, css("--info"), 1], [2, css("--acc"), 1], [3, css("--ok"), (o.vramTotal || 24) / 100]]) {
      g.strokeStyle = c; g.lineWidth = 1.6; g.beginPath(); let f = true;
      for (const s of S) { if (s[0] < t0) continue; const x = X(s[0]), y = Y(s[i] * sc); f ? g.moveTo(x, y) : g.lineTo(x, y); f = false; }
      g.stroke();
    }
    g.fillStyle = mut; g.fillText(t("chart.caption", { n: Math.round(span / 60) }), L + 4, h - 3);
  }

  /* ---- tabs */
  function setTab(name) {
    tab = name;
    try { localStorage.setItem("vs_tab", name); } catch (e) { }
    // Limit Tester and Settings do not use the library: the left column keeps only the navigation, narrower
    document.documentElement.classList.toggle("nolib", name === "tester" || name === "settings");
    document.querySelectorAll(".navi").forEach(b => b.classList.toggle("on", b.dataset.tab === name));
    $("tab-create").hidden = name !== "create";
    $("tab-images").hidden = name !== "images";
    if ($("tab-media")) $("tab-media").hidden = name !== "media";
    if ($("tab-editor")) $("tab-editor").hidden = name !== "editor";
    if (name !== "editor" && typeof Editor !== "undefined") Editor.deactivate();
    if (typeof Menu !== "undefined") Menu.close();
    hidePv();
    if (EdSide.editing() !== (name === "editor")) { EdSide.setEditing(name === "editor"); renderLib(); }
    $("tab-tester").hidden = name !== "tester";
    if ($("tab-settings")) $("tab-settings").hidden = name !== "settings";
    if (name === "tester") Tester.activate();
    else {
      Tester.deactivate();
      if (name === "images") Images.activate();
      else if (name === "media") { if (typeof MediaLib !== "undefined") MediaLib.activate(); }
      else if (name === "editor") { if (typeof Editor !== "undefined") Editor.activate(); }
      else if (name === "settings") { if (typeof Settings !== "undefined") Settings.activate(); }
      else Create.activate();
    }
    setTimeout(() => VHeal.check(), 0);
    refreshPinnedKeys();
  }

  /* ---- header: meters, server pill, server button */
  function renderStatus() {
    const s = status; if (!s) return;
    Build.see(s); Update.see(s);
    const sm = s.sample;
    if (sm) {
      $("m_vram").textContent = fmt(sm.vram) + " / " + fmt(s.vram_total, 0); $("m_ram").textContent = fmt(sm.ram) + " / " + fmt(s.ram_total, 0);
      $("mb_vram").firstElementChild.style.width = Math.min(100, sm.vram / s.vram_total * 100) + "%";
      const rp = sm.ram / s.ram_total * 100; $("mb_ram").firstElementChild.style.width = Math.min(100, rp) + "%"; $("mb_ram").classList.toggle("warn", rp > 93);
    }
    const sv = s.server, sp = $("spill"); sp.className = "spill";
    let txt = t("srv.offline");
    if (s.busy === "image") { sp.classList.add("busy"); txt = t("srv.img_gen"); }
    else if (sv.starting) { sp.classList.add("starting"); txt = t("srv.starting"); }
    else if (sv.online) { sp.classList.add(s.busy ? "busy" : "online"); txt = "ComfyUI :" + sv.port + " · " + (s.busy ? (s.busy === "create" ? t("srv.computing") : t("srv.tester")) : t("srv.ready")); }
    else if (sv.alive) { sp.classList.add("starting"); txt = t("srv.loading"); }
    else if (sv.error) txt = t("srv.error") + ": " + I18N.msg({ key: sv.error_key, params: sv.error_params, error: sv.error }).slice(0, 60);
    $("spill_t").textContent = txt;
    const b = $("srvbtn"); b.textContent = (sv.alive || sv.starting) ? t("srv.stop") : t("srv.start"); b.disabled = !!s.busy || sv.starting;
    const fb = $("srvfree"); if (fb) { fb.hidden = !(sv.online && !s.busy && !sv.starting); fb.disabled = !!s.busy; }
    const eb = $("errbtn"); if (eb) { eb.hidden = !(s.errors_count > 0); $("errcnt").textContent = s.errors_count || 0; }
    if (s.lib_rev !== libRev) loadLib();
    if (typeof Images !== "undefined") Images.checkRev(s.img_lib_rev);
    if (typeof AudioLib !== "undefined") AudioLib.checkRev(s.aud_lib_rev);
  }
  async function openErrors() {
    $("m_errors").hidden = false;
    const box = $("m_err_list"); box.innerHTML = `<div class="empty">…</div>`;
    try {
      const r = await get("/api/errors");
      const list = r.errors || [];
      box.innerHTML = list.length ? list.map(e => {
        const msg = I18N.msg({ key: e.key, params: e.params, error: e.text });
        const hint = e.hint_key ? `<div class="errhint">${esc(I18N.msg({ key: e.hint_key, params: e.hint_params || {}, error: "" }))}</div>` : "";
        const det = e.detail ? `<details class="errdet"><summary>${t("err.details")}</summary><pre>${esc(e.detail)}</pre></details>` : "";
        return `<div class="drow" style="display:block"><div style="display:flex;justify-content:space-between;gap:8px"><b style="color:var(--err)">${esc(msg)}</b><small class="kv">${esc(e.source)} · ${I18N.date(e.t)}</small></div>${hint}${det}</div>`;
      }).join("") : `<div class="empty">${t("err.log_empty")}</div>`;
    } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }
  let statusTimer = null, online = true;                  // online: the studio answered last time
  // calls may overlap (tab shown again, server toggled): whichever ends last leaves the only timer
  async function pollStatus() { clearTimeout(statusTimer); try { status = await get("/api/status"); online = true; renderStatus(); } catch (e) { online = false; $("spill_t").textContent = t("srv.studio_offline"); } clearTimeout(statusTimer); statusTimer = setTimeout(pollStatus, document.hidden ? 6000 : 1500); }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) pollStatus(); });
  async function srvToggle() {
    try {
      if (status && (status.server.alive || status.server.starting)) await post("/api/server/stop");
      else { const c = Create.cfg(); await post("/api/server/start", { port: c.port, args: c.server_args }); }
    } catch (e) { toast(e.message, true); }
  }
  async function srvFree() {
    const fb = $("srvfree"); if (fb) fb.disabled = true;
    try {
      const r = await post("/api/server/free");
      const res = r.resources || {};
      toast(t("srv.freed_toast", { v: fmt(res.vram_used, 1), r: fmt(res.ram_avail, 1) }));
    } catch (e) { toast(e.message, true, e.hint || ""); }
    finally { if (fb) fb.disabled = false; }
  }

  /* ---- library sidebar */
  async function loadLib() {
    try { const j = await get("/api/library"); lib = j.items; libRev = j.rev; renderLib(); Create.libChanged(); Compare.libChanged(); if (typeof MediaLib !== "undefined") MediaLib.render(); if (typeof Editor !== "undefined") Editor.libChanged(); if (typeof Lineage !== "undefined") Lineage.invalidate(); } catch (e) { }
  }
  const RATE = { fav: i => i.rating === 1, unrated: i => !i.rating, nrej: i => i.rating !== -1, rej: i => i.rating === -1 };
  function visibleLib() {
    const q = libQuery.toLowerCase();
    return lib.filter(i => (libFilter === "all" || i.mode === libFilter) && (libOrient === "all" || orient(i.w, i.h) === libOrient)
      && (libRate === "all" || RATE[libRate](i))
      && (!q || (i.title + " " + (i.params.prompt || "") + " " + (i.final_prompt || "") + " " + (i.tags || []).join(" ")).toLowerCase().includes(q)));
  }
  // Takes of the same prompt AND same visual/audio inputs form a stack; stacks are ordered by their newest take.
  function stackKey(i) {
    const p = i.params || {};
    const prompt = String(p.prompt || i.title || "").trim();
    const kfs = Array.isArray(p.keyframes) && p.keyframes.length
      ? p.keyframes.map(k => `${k.idx ?? ""}:${k.image || ""}`).join(",")
      : "";
    const aud = p.audio_file ? `${p.audio_file}@${p.audio_start ?? 0}` : "";
    const cont = i.cont && i.cont.source_id ? i.cont.source_id : "";
    return [prompt, p.mode || i.mode || "", p.image_start || "", p.image_end || "", kfs, aud, cont].join("\x1f");
  }
  function stacks(v) {
    const m = new Map();
    for (const i of v) { const k = stackKey(i); if (!m.has(k)) m.set(k, []); m.get(k).push(i); }
    return [...m.entries()].map(([key, items]) => ({ key, items }));
  }
  // Continue chains: a "cont" video points to its source (cont.source_id); its file holds all parts joined.
  // the parts up to `id`, first part first; `missing`: the first part was removed from the library
  function ancestry(id, by) {
    const map = by || new Map(lib.map(i => [i.id, i])), parts = [], seen = new Set();
    for (let it = map.get(id); it && !seen.has(it.id); it = it.cont ? map.get(it.cont.source_id) : null) { seen.add(it.id); parts.unshift(it); }
    return { parts, missing: !!(parts[0] && parts[0].cont), self: map.get(id) };
  }
  function chain(id, by) {
    return { ...ancestry(id, by), children: lib.filter(i => i.cont && i.cont.source_id === id) };
  }
  const partNo = (i, by) => { const a = ancestry(i.id, by); return a.parts.length + (a.missing ? 1 : 0); };      // with a missing first part: at least
  let shown = [], shownFlat = [];        // stacks / items as rendered (also the order for keyboard navigation)
  /** the highlighted row: the video shown in the studio, or the one marked while editing */
  const curId = () => (EdSide.editing() ? EdSide.markedVideo() : selId);
  const rowAttrs = () => ` data-asset="video" tabindex="0"${EdSide.editing() ? ' draggable="true"' : ""}`;
  const rowHtml = (i, sub, by) => `<div class="li${sub ? " sub" : ""}${i.id === curId() ? " on" : ""}${i.rating === -1 ? " rej" : ""}" data-id="${i.id}"${rowAttrs()}>
      <div class="th" style="${i.thumb ? `background-image:url(/thumb/${i.id}.jpg)` : ""}">${i.rating === 1 ? `<em class="rt">★</em>` : ""}${i.cont ? `<em class="pt" title="${esc(t("lib.part_tip"))}">⛓${partNo(i, by)}</em>` : ""}<em>${fmt(i.sec, 1)}s</em></div>
      <div title="${esc(i.title || "")}">${sub ? `<small>${i.mode === "upload" || i.mode === "edit" ? "" : "#" + esc(i.seed) + " · "}${i.w}×${i.h} · ${fmt(i.sec, 1)} s</small>` : `<b>${esc(i.title) || t("lib.untitled")}</b><small>${i.w}×${i.h} · ${i.fps} fps · ${MODE[i.mode]}</small>`}<small>${ago(i.created)}${i.mode === "upload" ? " · " + fmt(i.sec, 1) + " s" : " · " + t("lib.runtime", { s: fmt(i.wall_s, 0) })}</small></div>${EdSide.acts()}</div>`;
  function stackHtml(s, gi, by) {
    const its = s.items, rep = its.find(i => i.rating === 1) || its[0], open = libOpen.has(s.key), has = its.some(i => i.id === curId());
    const fav = its.filter(i => i.rating === 1).length, rej = its.filter(i => i.rating === -1).length;
    return `<div class="lg${open ? " open" : ""}${has && !open ? " on" : ""}" data-g="${gi}" data-rep="${rep.id}"${rowAttrs()}>
      <div class="th" style="${rep.thumb ? `background-image:url(/thumb/${rep.id}.jpg)` : ""}"><em class="cnt">×${its.length}</em></div>
      <div title="${esc(rep.title || "")}"><b>${esc(rep.title) || t("lib.untitled")}</b><small>${t("lib.takes", { n: its.length })}${fav ? ` · <span class="fv">★ ${fav}</span>` : ""}${rej ? ` · ✕ ${rej}` : ""}</small><small>${ago(its[0].created)} · ${MODE[rep.mode]}</small></div>${EdSide.acts()}</div>`
      + (open ? `<div class="lgk">${its.map(i => rowHtml(i, true, by)).join("")}</div>` : "");
  }
  function resetLibFilters() {
    libFilter = "all"; libOrient = "all"; libRate = "all"; libQuery = "";
    $("q").value = ""; $("side_q").value = ""; if ($("q_clr")) $("q_clr").hidden = true;
    document.querySelectorAll("#libchips .chip").forEach(x => x.classList.toggle("on", x.dataset.f === "all"));
    document.querySelectorAll("#libchips2 .chip").forEach(x => x.classList.toggle("on", x.dataset.o === "all"));
    document.querySelectorAll("#libchips3 .chip").forEach(x => x.classList.toggle("on", x.dataset.r === "all"));
    renderLib();
  }
  function renderLib() {
    EdSide.syncChrome();
    if (EdSide.editing() && EdSide.type() !== "video") { EdSide.render(); return; }
    const v = visibleLib(); $("libcount").textContent = v.length + (v.length !== lib.length ? " / " + lib.length : "");
    shown = stacks(v); shownFlat = v;
    $("libstack").classList.toggle("on", libStack);
    const by = new Map(lib.map(i => [i.id, i]));
    $("lib").innerHTML = v.length ? (libStack ? shown.map((s, gi) => s.items.length > 1 ? stackHtml(s, gi, by) : rowHtml(s.items[0], false, by)) : v.map(i => rowHtml(i, false, by))).join("")
      : (lib.length ? `<div class="empty">${t("lib.nothing_found")}<div style="margin-top:8px"><button class="btn sm ghost" id="lib_reset_f">${t("lib.reset_filters")}</button></div></div>` : `<div class="empty">${t("lib.empty")}</div>`);
    if ($("lib_reset_f")) $("lib_reset_f").onclick = resetLibFilters;
    // while editing a click never leaves the editor (EdSide marks the row); elsewhere it opens the video in the studio
    $("lib").querySelectorAll(".li").forEach(el => el.onclick = e => { if (e.target.closest(".li-acts") || EdSide.editing()) return; select(el.dataset.id); setTab("create"); });
    $("lib").querySelectorAll(".lg").forEach(el => el.onclick = e => {
      if (e.target.closest(".li-acts")) return;
      const s = shown[+el.dataset.g];
      if (libOpen.has(s.key)) { libOpen.delete(s.key); renderLib(); return; }
      libOpen.add(s.key);
      if (EdSide.editing()) { renderLib(); return; }
      if (s.items.some(i => i.id === selId)) renderLib(); else select((s.items.find(i => i.rating === 1) || s.items[0]).id);
      setTab("create");
    });
    $("lib").querySelectorAll(".li, .lg").forEach(el => {
      el.onmouseenter = () => hoverPreview(el, el.dataset.id || el.dataset.rep);
      el.onmouseleave = hidePv;
    });
  }
  /* ---- hover preview: a larger muted, looping player next to the library row or media library card */
  let hvTimer = null, hvEl = null;
  function hoverPreview(el, id, card) { clearTimeout(hvTimer); hvEl = el; hvTimer = setTimeout(() => showPv(el, id, card), 350); }
  /** the hovered element was rendered away: no mouseleave will come */
  function dropPreview() { if (hvEl && !hvEl.isConnected) hidePv(); }
  const videoUrl = it => "/out/" + it.file.split("/").map(encodeURIComponent).join("/");
  function showPv(el, id, card) {
    if (Menu.isOpen()) return;
    const it = lib.find(i => i.id === id); if (!it || !el.isConnected) return;
    let box = $("hoverpv");
    if (!box) { box = document.createElement("div"); box.id = "hoverpv"; box.innerHTML = `<video muted loop playsinline autoplay></video><div class="kv"></div>`; document.body.appendChild(box); }
    let w = it.h > it.w ? (card ? 320 : 210) : (card ? 540 : 340), h = Math.round(w * it.h / it.w);
    const maxH = window.innerHeight - 110; if (h > maxH) { h = maxH; w = Math.round(h * it.w / it.h); }
    // next to the sidebar for its rows; beside a card on whichever side has room
    const r = (card || el).getBoundingClientRect();
    let left = card ? r.right + 10 : $("lib").getBoundingClientRect().right + 10;
    if (card && left + w > window.innerWidth - 8) left = Math.max(8, r.left - w - 10);
    Object.assign(box.style, { left: left + "px", top: Math.max(60, Math.min(window.innerHeight - h - 40, r.top)) + "px", width: w + "px" });
    const v = box.querySelector("video"); v.style.height = h + "px";
    if (v.dataset.id !== it.id) { v.dataset.id = it.id; v.src = videoUrl(it); }
    v.play().catch(() => { });
    box.querySelector(".kv").textContent = `${it.w}×${it.h} · ${fmt(it.sec, 1)} s` + (it.seed !== "" && it.mode !== "upload" && it.mode !== "edit" ? " · #" + it.seed : "");
    box.hidden = false;
  }
  function hidePv() {
    clearTimeout(hvTimer); const box = $("hoverpv"); if (!box || box.hidden) return;
    box.hidden = true; const v = box.querySelector("video"); v.pause(); v.removeAttribute("src"); v.dataset.id = ""; v.load();
  }
  function select(id, scroll, keepWide) {
    selId = id;
    const it = lib.find(i => i.id === id); if (it && libStack) libOpen.add(stackKey(it));
    renderLib(); Create.select(id);
    if (!keepWide) Layout.wide(false);    // the detail opens in the center, which wide mode hides (callers switch to Create)
    if (scroll) { const el = $("lib").querySelector(`.li[data-id="${id}"]`); if (el) el.scrollIntoView({ block: "nearest" }); }
  }
  // Neighbours of a library item: the takes of its stack (same prompt) and the whole visible list, in display order.
  // An item hidden by the filters (e.g. just rejected under "hide rejected") is navigated in the unfiltered library.
  function nav(id) {
    if (!id) {
      const flat = libStack ? shown.flatMap(s => s.items) : shownFlat;
      return { stack: [], flat, si: -1, fi: -1 };
    }
    let sts = shown, v = shownFlat; if (!v.some(i => i.id === id)) { v = lib; sts = stacks(lib); }
    const flat = libStack ? sts.flatMap(s => s.items) : v, s = sts.find(x => x.items.some(i => i.id === id)), stack = s ? s.items : [];
    return { stack, flat, si: stack.findIndex(i => i.id === id), fi: flat.findIndex(i => i.id === id) };
  }
  async function rate(id, r) {
    const it = lib.find(i => i.id === id); if (!it) return;
    const old = it.rating; if (r) it.rating = r; else delete it.rating;
    const show = () => { renderLib(); Create.rated(id); Compare.rated(); if (typeof MediaLib !== "undefined") MediaLib.render(); };
    show();
    try { await post("/api/library/rate", { id, rating: r }); } catch (e) { if (old) it.rating = old; else delete it.rating; show(); toast(e.message, true); }
  }
  async function removeMany(ids) {
    if (ids.includes(selId)) selId = null;
    try { await post("/api/library/delete", { ids }); } catch (e) { toast(e.message, true); }
    loadLib();
  }

  async function setPref(k, v) {
    prefs[k] = v;
    try { prefs = await post("/api/prefs", { [k]: v }); } catch (e) { }
  }

  let keysPinned = (() => { try { return localStorage.getItem("vs_keys_pinned") === "1"; } catch { return false; } })();

  function currentKeyCtx() {
    if ($("m_pose") && !$("m_pose").hidden) return "pose";
    if ($("m_cmp") && !$("m_cmp").hidden) return "compare";
    if (tab === "editor" && $("ed_gridv") && !$("ed_gridv").hidden) return "grid";
    if (tab === "editor" && $("ed_curves") && !$("ed_curves").hidden) return "curves";
    if (tab === "editor") return "editor";
    if (tab === "images") return "images";
    if (tab === "media") return "media";
    if (tab === "tester") return "tester";
    if (tab === "settings") return "settings";
    return "video";
  }

  function keySections(ctx) {
    if (ctx === "pose") {
      return [{
        title: t("keys.sec_mouse"),
        items: [
          [t("keys.pose_drag_joint"), t("keys.pose_move_limb")],
          ["Shift+" + t("keys.drag"), t("keys.pose_rotate")],
          ["Alt+" + t("keys.drag"), t("keys.pose_single_pt")],
          [t("keys.right_click"), t("keys.pose_hide")],
          [t("keys.pose_drag_bone"), t("keys.pose_move_fig")],
          [t("keys.wheel"), t("keys.ed_zoom")],
          [t("keys.ctrl_wheel"), t("keys.pose_fig_size")],
          [t("keys.dbl_click"), t("keys.pose_new_fig")],
        ]
      }, {
        title: t("keys.sec_actions"),
        items: [
          ["M", t("pose.mirror")],
          ["K", t("keys.pose_keyframe")],
          ["F / Shift+F", t("keys.pose_fit")],
          ["P / " + t("keys.space"), t("keys.pose_play")],
          [", / .", t("keys.cmp_step")],
          ["← / → / ↑ / ↓", t("keys.pose_nudge")],
          [t("keys.del") + " / " + t("keys.shift_del"), t("keys.pose_del")],
          [t("keys.ctrl_z"), t("keys.ed_undo")],
          [t("keys.ctrl_enter"), t("pose.apply")],
          ["Esc", t("keys.close_modal")],
        ]
      }];
    }
    if (ctx === "grid") {
      return [{
        title: t("keys.sec_nav"),
        items: [
          [t("keys.space"), t("keys.play")],
          ["[ / ]", t("keys.gv_jump")],
          ["+ / -", t("keys.ed_zoom")],
          ["0", t("keys.gv_fit")],
          ["G / Esc", t("gv.close")],
        ]
      }, {
        title: t("keys.sec_actions"),
        items: [
          ["T", t("gv.tap")],
          ["M", t("gv.metro")],
          ["L", t("keys.gv_lock")],
          ["← / →", t("keys.gv_nudge")],
          [t("keys.del"), t("gv.del_anchor")],
          [t("keys.ctrl_z"), t("keys.ed_undo")],
        ]
      }, {
        title: t("keys.sec_mouse"),
        items: [
          [t("keys.drag"), t("keys.gv_drag")],
          ["Alt+" + t("keys.drag"), t("keys.gv_drag_free")],
          [t("keys.dbl_click"), t("keys.gv_add")],
          [t("keys.right_click"), t("keys.ed_menu")],
        ]
      }];
    }
    if (ctx === "curves") {
      return [{
        title: t("keys.sec_actions"),
        items: [
          [t("keys.space"), t("keys.play")],
          ["← / → / ↑ / ↓", t("keys.cv_nudge")],
          [t("keys.del"), t("ed.cv_del_key")],
          ["K / Esc", t("ed.cv_close")],
        ]
      }, {
        title: t("keys.sec_mouse"),
        items: [
          [t("keys.drag"), t("keys.cv_drag")],
          [t("keys.dbl_click"), t("keys.cv_add")],
          [t("keys.right_click"), t("keys.ed_menu")],
          [t("keys.wheel"), t("keys.ed_zoom")],
        ]
      }];
    }
    if (ctx === "compare") {
      return [{
        title: t("keys.sec_compare"),
        items: [
          [t("keys.space"), t("keys.cmp_play")],
          ["← / →", t("keys.cmp_step")],
          [", / .", t("keys.cmp_step")],
          ["Home", t("keys.cmp_home")],
          ["Esc", t("keys.close_modal")],
        ]
      }];
    }
    if (ctx === "editor") {
      return [{
        title: t("keys.sec_nav"),
        items: [
          [t("keys.space"), t("keys.play")],
          ["← / →", t("keys.ed_step")],
          ["↑ / ↓", t("keys.ed_jump")],
          ["Shift+↑ / Shift+↓", t("keys.ed_marker_jump")],
          ["Home / End", t("keys.ed_ends")],
          ["+ / -", t("keys.ed_zoom")],
          ["Z", t("keys.ed_zoom_sel")],
          ["\\", t("keys.ed_fit")],
          ["/", t("keys.search")],
        ]
      }, {
        title: t("keys.sec_actions"),
        items: [
          ["S", t("ed.split")],
          ["[ / ]", t("keys.ed_trim_head")],
          [t("keys.del"), t("keys.ed_del")],
          [t("keys.shift_del"), t("keys.ed_ripple")],
          [t("keys.ctrl_c"), t("keys.ed_clip")],
          [t("keys.ctrl_d"), t("ed.duplicate_clips")],
          [t("keys.ctrl_z"), t("keys.ed_undo")],
          [t("keys.ctrl_l"), t("keys.ed_link")],
          ["T", t("ed.xf_menu")],
          ["M", t("keys.ed_marker")],
          ["K", t("keys.ed_curves")],
          ["I / O / X", t("keys.ed_range")],
          [t("keys.shift_io"), t("keys.ed_export_range")],
          ["Q", t("keys.ed_quantize")],
          [", / .", t("keys.ed_step_beat")],
          ["Alt+← / Alt+→", t("keys.ed_nudge")],
          ["G", t("keys.ed_grid")],
          ["C", t("keys.ed_crop")],
          ["L", t("keys.ed_loop")],
          ["F", t("keys.ed_follow")],
          ["R", t("ed.preview_range")],
          ["N / B", t("keys.ed_snap")],
        ]
      }, {
        title: t("keys.sec_mouse"),
        items: [
          [t("keys.right_click"), t("keys.ed_menu")],
          [t("keys.dbl_click"), t("keys.ed_add")],
          [t("keys.drag"), t("keys.ed_place")],
          [t("keys.box_drag"), t("keys.ed_box_sel")],
          [t("keys.shift_drag"), t("keys.ed_nosnap")],
          [t("keys.alt_corner"), t("keys.ed_center")],
          [t("keys.alt_drag"), t("keys.ed_slip")],
          [t("keys.alt_click"), t("keys.ed_keydel")],
          [t("keys.ctrl_wheel"), t("keys.ed_zoom")],
          ["Esc", t("keys.ed_deselect")],
        ]
      }];
    }
    if (ctx === "images") {
      return [{
        title: t("nav.images"),
        items: [
          ["/", t("keys.search")],
          [t("keys.ctrl_enter"), t("keys.generate")],
          ["Esc", t("keys.close_modal")],
        ]
      }];
    }
    if (ctx === "media") {
      return [{
        title: t("nav.media"),
        items: [
          ["/", t("keys.search")],
          ["Esc", t("keys.close_modal")],
        ]
      }];
    }
    if (ctx === "tester" || ctx === "settings") {
      return [{
        title: t(ctx === "tester" ? "nav.tester" : "nav.settings"),
        items: [
          ["/", t("keys.search")],
          ["?", t("keys.shortcuts")],
          ["Alt+1..6", t("keys.switch_tab")],
          ["Esc", t("keys.close_modal")],
        ]
      }];
    }
    return [
      {
        title: t("keys.sec_nav"),
        items: [
          ["← / →", t("keys.takes")],
          ["↑ / ↓", t("keys.list")],
          ["/", t("keys.search")],
          ["?", t("keys.shortcuts")],
          ["Alt+1..6", t("keys.switch_tab")],
        ]
      },
      {
        title: t("keys.sec_actions"),
        items: [
          ["1", t("keys.keep")],
          ["0 / X", t("keys.reject")],
          ["C", t("keys.compare")],
          ["F", t("keys.frame_start")],
          [t("keys.space"), t("keys.play")],
          [t("keys.del"), t("keys.remove")],
          [t("keys.ctrl_enter"), t("keys.generate")],
          ["Esc", t("keys.close_modal")],
        ]
      }
    ];
  }

  function renderKeysHtml(ctx) {
    const kbd = k => (k === "+" ? [k] : k.split("+")).map(p => `<kbd>${esc(p)}</kbd>`).join(`<span class="kplus">+</span>`);
    const renderKeyCombo = combo => combo.includes(" / ") ? combo.split(" / ").map(part => kbd(part)).join(`<span class="ksep">/</span>`) : kbd(combo);
    return keySections(ctx).map(s => `
      <div class="keys-sec">
        <div class="lbl">${esc(s.title)}</div>
        <div class="keys-grid">${s.items.map(([k, desc]) => `
          <div class="keys-row"><span class="keys-combo">${renderKeyCombo(k)}</span><span class="keys-desc">${esc(desc)}</span></div>
        `).join("")}</div>
      </div>`).join("");
  }

  function syncPinBtn() {
    const btn = $("m_keys_pin");
    if (btn) {
      btn.innerHTML = Icon("pin") + " " + esc(t(keysPinned ? "keys.unpin" : "keys.pin"));
      btn.classList.toggle("on", keysPinned);
    }
    if ($("top_keys")) $("top_keys").classList.toggle("on", keysPinned);
  }

  let keysMin = (() => { try { return localStorage.getItem("vs_keys_min") === "1"; } catch { return false; } })();
  let keysPos = (() => { try { const p = JSON.parse(localStorage.getItem("vs_keys_pos") || "null"); return p && Number.isFinite(p.x) && Number.isFinite(p.y) ? p : null; } catch { return null; } })();

  function keyCtxLabel(ctx) {
    return ({
      pose: t("pose.editor"),
      compare: t("cmp.title"),
      grid: t("ed.grid_edit"),
      curves: t("ed.curves"),
      editor: t("nav.editor"),
      images: t("nav.images"),
      media: t("nav.media"),
      tester: t("nav.tester"),
      settings: t("nav.settings"),
      video: t("nav.create"),
    })[ctx] || "";
  }

  function applyKeysPos(box) {
    if (!keysPos) { box.style.left = ""; box.style.top = ""; box.style.right = ""; box.style.bottom = ""; return; }
    const w = box.offsetWidth || 310, h = box.offsetHeight || 40;
    const x = Math.max(8, Math.min(window.innerWidth - w - 8, keysPos.x));
    const y = Math.max(8, Math.min(window.innerHeight - h - 8, keysPos.y));
    box.style.left = x + "px"; box.style.top = y + "px"; box.style.right = "auto"; box.style.bottom = "auto";
  }

  function refreshPinnedKeys() {
    const box = $("keys_pinned");
    if (!box) return;
    syncPinBtn();
    if (!keysPinned) { box.hidden = true; box.innerHTML = ""; return; }
    const ctx = currentKeyCtx(), lbl = keyCtxLabel(ctx);
    box.classList.toggle("min", keysMin);
    box.innerHTML = `<div class="keys-pinned-head" id="kp_head" title="${esc(t("keys.drag_tip"))}"><span>⌨ ${esc(t("keys.title"))}${lbl ? ` <small class="kp-ctx">· ${esc(lbl)}</small>` : ""}</span><span class="grow"></span><button type="button" class="icon sm" id="kp_min" title="${esc(t(keysMin ? "keys.expand" : "keys.collapse"))}">${keysMin ? "▴" : "▾"}</button><button type="button" class="icon sm" id="kp_unpin" title="${esc(t("keys.unpin"))}">✕</button></div><div class="keys-pinned-body"${keysMin ? " hidden" : ""}>${renderKeysHtml(ctx)}</div>`;
    box.hidden = false;
    applyKeysPos(box);
    $("kp_unpin").onclick = () => setKeysPinned(false);
    $("kp_min").onclick = () => { keysMin = !keysMin; try { localStorage.setItem("vs_keys_min", keysMin ? "1" : "0"); } catch { } refreshPinnedKeys(); };
    const head = $("kp_head");
    head.ondblclick = e => {
      if (e.target.closest("button")) return;
      keysPos = null; try { localStorage.removeItem("vs_keys_pos"); } catch { }
      applyKeysPos(box);
    };
    head.onpointerdown = e => {
      if (e.button !== 0 || e.target.closest("button")) return;
      e.preventDefault();
      head.setPointerCapture(e.pointerId);
      const r = box.getBoundingClientRect(), dx = e.clientX - r.left, dy = e.clientY - r.top;
      const mv = ev => {
        keysPos = { x: Math.round(ev.clientX - dx), y: Math.round(ev.clientY - dy) };
        applyKeysPos(box);
      };
      const up = () => {
        head.removeEventListener("pointermove", mv); head.removeEventListener("pointerup", up); head.removeEventListener("pointercancel", up);
        if (keysPos) try { localStorage.setItem("vs_keys_pos", JSON.stringify(keysPos)); } catch { }
      };
      head.addEventListener("pointermove", mv); head.addEventListener("pointerup", up); head.addEventListener("pointercancel", up);
    };
  }

  function setKeysPinned(on) {
    keysPinned = !!on;
    try { localStorage.setItem("vs_keys_pinned", keysPinned ? "1" : "0"); } catch { }
    if (keysPinned && $("m_keys")) $("m_keys").hidden = true;
    refreshPinnedKeys();
  }

  function showKeys(ctx) {
    const c = ctx || currentKeyCtx();
    $("m_keys_body").innerHTML = `<div class="keys-modal">${renderKeysHtml(c)}</div>`;
    syncPinBtn();
    $("m_keys").hidden = false;
  }

  async function boot() {
    await I18N.init();
    try { prefs = await get("/api/prefs"); } catch (e) { }
    const sel = $("lang"); sel.innerHTML = I18N.langs().map(l => `<option value="${l.code}">${esc(l.name)}</option>`).join(""); sel.value = I18N.lang();
    sel.onchange = () => I18N.set(sel.value);
    window.addEventListener("vs:lang", () => { renderStatus(); renderLib(); refreshPinnedKeys(); });
    document.querySelectorAll("#libchips .chip").forEach(c => c.onclick = () => {
      libFilter = c.dataset.f; document.querySelectorAll("#libchips .chip").forEach(x => x.classList.toggle("on", x === c)); renderLib();
    });
    document.querySelectorAll("#libchips2 .chip").forEach(c => c.onclick = () => {
      libOrient = c.dataset.o; document.querySelectorAll("#libchips2 .chip").forEach(x => x.classList.toggle("on", x === c)); renderLib();
    });
    document.querySelectorAll("#libchips3 .chip").forEach(c => c.onclick = () => {
      libRate = c.dataset.r; document.querySelectorAll("#libchips3 .chip").forEach(x => x.classList.toggle("on", x === c)); renderLib();
    });
    $("libstack").onclick = () => { libStack = !libStack; try { localStorage.setItem("vs_lib_stack", libStack ? "1" : "0"); } catch (e) { } renderLib(); };
    $("q").oninput = e => setQuery(e.target.value);
    $("q").addEventListener("keydown", e => {
      if (e.key !== "Escape") return;
      e.preventDefault(); e.stopPropagation();
      if ($("q").value) setQuery(""); else $("q").blur();
    });
    if ($("q_clr")) $("q_clr").onclick = () => { setQuery(""); $("q").focus(); };
    // when each dialog was opened, so Esc closes the one on top (dialogs added later by scripts included)
    const modalOpened = new WeakMap(); let modalSeq = 0;
    new MutationObserver(recs => {
      for (const r of recs) if (r.target.classList && r.target.classList.contains("modal") && !r.target.hidden) modalOpened.set(r.target, ++modalSeq);
    }).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["hidden"] });
    document.addEventListener("keydown", e => {
      if (e.defaultPrevented) return;
      const openModals = [...document.querySelectorAll(".modal:not([hidden])")];
      if (e.key === "Escape" && openModals.length) {
        // a question always sits on top and answers Esc itself
        if (openModals.some(m => m.id === "m_confirm" || m.id === "m_prompt")) return;
        // the dialog opened last is on top (DOM order is not: the pose editor is appended after the static dialogs);
        // the pose editor closes itself, since it may ask before discarding
        const top = openModals.reduce((a, m) => ((modalOpened.get(m) || 0) >= (modalOpened.get(a) || 0) ? m : a));
        if (top.id !== "m_pose") {
          e.preventDefault(); e.stopPropagation();
          top.hidden = true;
        }
        return;
      }
      if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && /^[1-6]$/.test(e.key) && !openModals.length) {
        const targetTab = ["create", "images", "media", "editor", "tester", "settings"][+e.key - 1];
        if (targetTab && $("tab-" + targetTab)) { e.preventDefault(); setTab(targetTab); }
        return;
      }
      if (e.key === "F1") {
        e.preventDefault();
        const mm = $("m_manual");
        if (mm && !mm.hidden) mm.hidden = true;
        else if (!openModals.length && typeof Manual !== "undefined") Manual.open();
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
      if (e.key === "?") {
        if ($("m_keys") && !$("m_keys").hidden) { e.preventDefault(); $("m_keys").hidden = true; return; }
        if (!openModals.length) { e.preventDefault(); showKeys(); }
        return;
      }
      if (e.key !== "/" || openModals.length) return;
      e.preventDefault();
      const target = tab === "images" && $("img_q") ? $("img_q") : tab === "media" && $("ml_q") ? $("ml_q") : tab === "editor" ? $("side_q") : $("q");
      if (target) { target.focus(); target.select(); }
    });
    document.addEventListener("scroll", e => { if (hvEl && e.target.contains(hvEl)) hidePv(); }, true);
    document.addEventListener("click", hidePv, true); document.addEventListener("contextmenu", hidePv, true);
    $("srvbtn").onclick = srvToggle;
    if ($("srvfree")) $("srvfree").onclick = srvFree;
    if ($("errbtn")) $("errbtn").onclick = openErrors;
    if ($("m_err_clear")) $("m_err_clear").onclick = async () => { await post("/api/errors/clear").catch(() => { }); openErrors(); };
    document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => { $(b.dataset.close).hidden = true; });
    document.querySelectorAll(".modal").forEach(m => m.addEventListener("mousedown", e => { if (e.target === m) m.hidden = true; }));
    if ($("top_keys")) $("top_keys").onclick = () => showKeys();
    if ($("top_manual")) $("top_manual").onclick = () => { if (typeof Manual !== "undefined") Manual.open(); };
    if ($("m_keys_pin")) $("m_keys_pin").onclick = () => setKeysPinned(!keysPinned);
    ["m_cmp", "ed_gridv", "ed_curves"].forEach(id => {
      if ($(id)) new MutationObserver(() => refreshPinnedKeys()).observe($(id), { attributes: true, attributeFilter: ["hidden"] });
    });
    await Create.init(); await Images.init(); if (typeof AudioLib !== "undefined") AudioLib.init(); MusicImport.init(); if (typeof VideoUp !== "undefined") VideoUp.init(); if (typeof MediaLib !== "undefined") MediaLib.init(); Compare.init(); Tester.init(); if (typeof Editor !== "undefined") try { Editor.init(); } catch (e) { console.error("editor init", e); }
    Build.init(); Update.init();
    if (typeof Lineage !== "undefined") Lineage.init();
    if (typeof Manual !== "undefined") Manual.init();
    // the tab of the last visit; a stored name the page no longer has falls back to Create
    let last = "create"; try { last = localStorage.getItem("vs_tab") || "create"; } catch (e) { }
    pollStatus(); setTab($("tab-" + last) ? last : "create"); refreshPinnedKeys();
    // tabs become clickable only now: a click during start-up would activate a half-initialised tab and be overridden
    document.querySelectorAll(".navi").forEach(b => b.onclick = () => setTab(b.dataset.tab));
    loadLib().then(() => { if (typeof Editor !== "undefined") Editor.preload(); });
    window.addEventListener("resize", () => (tab === "tester" ? Tester.redraw() : Create.redraw()));
  }

  function confirmDialog(msg, title, okText, noText) {
    return new Promise(resolve => {
      const m = $("m_confirm"), yes = $("m_conf_yes"), no = $("m_conf_no");
      $("m_conf_title").textContent = title || t("c.confirm_title");
      $("m_conf_msg").textContent = msg;
      yes.textContent = okText || t("c.replace");
      no.textContent = noText || t("common.cancel");
      m.hidden = false;
      const done = val => {
        m.hidden = true;
        no.textContent = t("common.cancel");
        yes.onclick = null; no.onclick = null;
        mo.disconnect(); document.removeEventListener("keydown", onKey);
        resolve(val);
      };
      const onKey = e => { if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); done(noText ? null : false); } };
      const mo = new MutationObserver(() => { if (m.hidden) done(noText ? null : false); });
      mo.observe(m, { attributes: true, attributeFilter: ["hidden"] });
      document.addEventListener("keydown", onKey);
      yes.onclick = () => done(true);
      no.onclick = () => done(false);
      yes.focus();
    });
  }

  /** one-line text question in the app's own dialog -> the trimmed-as-typed string, or null when cancelled */
  function ask(question, value, okText) {
    return new Promise(resolve => {
      const m = $("m_prompt"), input = $("m_prompt_in"), form = $("m_prompt_form"), no = $("m_prompt_no"), back = document.activeElement;
      if (!m.hidden) return resolve(null);
      $("m_prompt_title").textContent = question;
      $("m_prompt_yes").textContent = okText || t("common.ok");
      input.value = value == null ? "" : value;
      m.hidden = false;
      const done = val => {
        if (!form.onsubmit) return;
        form.onsubmit = null; no.onclick = null; mo.disconnect(); document.removeEventListener("keydown", onKey, true);
        m.hidden = true;
        if (back && back.focus && back.isConnected) back.focus({ preventScroll: true });
        resolve(val);
      };
      const onKey = e => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(null); } };
      const mo = new MutationObserver(() => { if (m.hidden) done(null); });
      mo.observe(m, { attributes: true, attributeFilter: ["hidden"] });
      document.addEventListener("keydown", onKey, true);
      form.onsubmit = e => { e.preventDefault(); done(input.value); };
      no.onclick = () => done(null);
      input.focus(); input.select();
    });
  }

  function setQuery(q) {
    libQuery = q;
    for (const id of ["q", "side_q"]) if ($(id).value !== q) $(id).value = q;
    if ($("q_clr")) $("q_clr").hidden = !q;
    renderLib();
  }
  /** images / audio changed: the sidebar and the timeline may show them */
  function libsChanged() {
    if (typeof EdSide === "undefined") return;
    if (EdSide.editing() && EdSide.type() !== "video") renderLib();
    if (typeof Editor !== "undefined") Editor.libChanged();
  }

  /** "" when file `f` fits the server's upload limit for `kind` ("audio" / "video"), else the message to show.
      Checked before sending: past the limit the server closes without reading the body, the browser then only sees
      a broken connection instead of this message. Unknown limit (status not loaded yet): the server decides. */
  function uploadTooBig(f, kind) {
    const max = status && status.upload_max && status.upload_max[kind];
    if (!max || !f || !(f.size > max)) return "";
    return t(kind === "video" ? "err.vu_size" : "err.audio_lib_size", { mb: Math.floor(max / 2 ** 20) });
  }
  return { $, get, post, toast, esc, fmt, ago, drawChart, boot, select, getLib: () => lib, getStatus: () => status, online: () => online, uploadTooBig, MODE, css, setTab, reloadLib: loadLib,
    renderLib, setQuery, query: () => libQuery, libsChanged, hidePreview: hidePv, hoverPreview, dropPreview, filtersActive: () => libFilter !== "all" || libOrient !== "all" || libRate !== "all",
    sel: () => selId, tab: () => tab, setTab, orient, imgUrl, words, prefs: () => prefs, setPref, nav, rate, removeMany, chain, videoUrl, showKeys, refreshKeys: refreshPinnedKeys, confirm: confirmDialog, ask };
})();
