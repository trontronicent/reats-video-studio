/* The big overview: a project down to its tracks, clips, their material and everything that material was made from -
   or the same tree starting at any single item, upwards ("made from") or downwards ("used in"). Built on lineage.js;
   branches are only expanded when asked for. */
const LineageTree = (() => {
  const { $, get, toast, esc, fmt } = App;
  const MAX_ROWS = 1500, MAX_DEPTH = 14;

  let el = null, st = null, rows = [], seq = 0;
  const docs = new Map();                              // other (not open) projects, fetched on demand
  const type = key => key.slice(0, key.indexOf(":"));
  const idOf = key => key.slice(key.indexOf(":") + 1);
  const isOpen = () => !!el && !el.hidden;
  const live = pid => { const p = typeof Editor !== "undefined" ? Editor.api.proj() : null; return p && p.id === pid ? p : null; };
  const project = pid => live(pid) || docs.get(pid) || null;

  /* ---------------------------------------------------------------- the tree as data */
  function itemRow(path, key, over, anc) {
    const cycle = anc.includes(key);
    const list = st.dir === "down" ? Lineage.children(key) : Lineage.parents(key), side = st.dir === "down" ? "c" : "p";
    const n = Lineage.node(key);
    return {
      path, key, gone: !n || n.missing, cycle,
      title: Lineage.name(key), sub: Lineage.kindName(key), ...over,
      count: cycle || anc.length >= MAX_DEPTH ? 0 : type(key) === "project" && st.dir === "up" ? 1 : list.length,
      kids: () => {
        const a = [...anc, key];
        if (type(key) === "project" && st.dir === "up") return trackRows(path, idOf(key), a);
        return list.map((e, i) => itemRow(`${path}/${i}.${e.role}`, e[side], { role: Lineage.role(e), sub: [Lineage.kindName(e[side]), Lineage.detail(e)].filter(Boolean).join(" · "), edge: e }, a));
      },
      text: () => { const x = Lineage.node(key) || {}; return `${Lineage.name(key)} ${x.prompt || ""} ${x.mode || ""} ${x.source || ""}`; },
    };
  }
  function trackRows(path, pid, anc) {
    const p = project(pid);
    if (!p) {
      if (!docs.has(pid)) {
        docs.set(pid, null);
        get("/api/editor/project?id=" + encodeURIComponent(pid)).then(d => { docs.set(pid, d); render(); }, () => docs.delete(pid));
      }
      return [{ path: path + "/load", title: t("lin.loading"), count: 0, text: () => "" }];
    }
    const F = p.settings.fps;
    return p.tracks.map(tr => {
      const clips = EdModel.clipsOn(p, tr.id);
      return {
        path: `${path}/t.${tr.id}`, title: tr.name, sub: t("lin.clips_n", { n: clips.length }), icon: tr.kind === "audio" ? "♪" : "▦", count: clips.length, isTrack: true,
        text: () => tr.name,
        kids: () => clips.map(c => clipRow(`${path}/t.${tr.id}/${c.id}`, p, c, F, anc)),
      };
    });
  }
  function clipRow(path, p, c, F, anc) {
    const a = c.asset, at = `${EdTimeline.tc(c.start, F, true)} - ${EdTimeline.tc(EdModel.end(c), F, true)}`;
    const clip = { pid: p.id, id: c.id, start: c.start };
    if (a.type === "title") return { path, title: (c.title && c.title.text) || c.name || t("lin.title_clip"), sub: `${t("lin.title_clip")} · ${at}`, icon: "T", count: 0, clip, text: () => (c.title && c.title.text) || "" };
    const key = `${a.type === "video_audio" ? "video" : a.type}:${a.id}`;
    return itemRow(path, key, { role: at, sub: [a.type === "video_audio" ? t("lin.sound_of_video") : Lineage.kindName(key)].join(""), clip }, anc);
  }
  function rootRow() {
    const key = st.root;
    if (type(key) === "project" && st.dir === "up") {
      const p = project(idOf(key));
      return { path: "r", key, title: p ? p.name : Lineage.name(key), sub: t("lin.k_project"), count: 1, kids: () => trackRows("r", idOf(key), [key]), text: () => (p ? p.name : "") };
    }
    return itemRow("r", key, {}, []);
  }

  /* ---------------------------------------------------------------- which rows are visible */
  function visible() {
    const out = [], q = st.query.trim().toLowerCase(), memo = new Map();
    let budget = 20000;
    /** does the row or anything below it contain the words? (remembered per item: shared material is walked once) */
    function holds(row, depth) {
      if ((row.text && row.text().toLowerCase().includes(q))) return true;
      if (!row.count || depth >= MAX_DEPTH || --budget < 0) return false;
      const k = row.key && !row.clip ? row.key : "";
      if (k && memo.has(k)) return memo.get(k);
      if (k) memo.set(k, false);                       // also ends loops
      const r = row.kids().some(x => holds(x, depth + 1));
      if (k) memo.set(k, r);
      return r;
    }
    function walk(row, depth) {
      if (out.length >= MAX_ROWS) return;
      const self = q && row.text && row.text().toLowerCase().includes(q);
      const open = !!row.count && (st.open.has(row.path) || (!!q && row.kids().some(x => holds(x, depth + 1))));
      out.push({ ...row, depth, open, hit: self });
      if (!open) return;
      for (const k of row.kids()) if (!q || st.open.has(row.path) || holds(k, depth + 1)) walk(k, depth + 1);
    }
    const root = rootRow();
    if (!q || holds(root, 0)) walk(root, 0);
    return out;
  }

  /* ---------------------------------------------------------------- drawing */
  function build() {
    el = document.createElement("div");
    el.className = "modal lin-tree-modal"; el.id = "m_lin_tree"; el.hidden = true;
    el.innerHTML = `<div class="mbox lin-tbox">
      <div class="mhead"><b id="lt_title"></b><span class="grow"></span><button type="button" class="icon" id="lt_close">✕</button></div>
      <div class="lin-tbar">
        <input type="search" id="lt_q">
        <div class="chips" id="lt_dir"><button type="button" class="chip" data-d="up"></button><button type="button" class="chip" data-d="down"></button></div>
        <button type="button" class="btn sm" id="lt_all"></button><button type="button" class="btn sm ghost" id="lt_none"></button>
        <button type="button" class="btn sm ghost" id="lt_proj" hidden></button>
        <span class="grow"></span><small id="lt_count" class="hint"></small>
      </div>
      <div class="lin-tmain"><div class="lin-tlist" id="lt_list" tabindex="0" role="tree"></div><div class="lin-tside" id="lt_side"></div></div>
    </div>`;
    document.body.appendChild(el);
    el.addEventListener("mousedown", e => { if (e.target === el) close(); });
    $("lt_close").onclick = close;
    $("lt_q").oninput = e => { st.query = e.target.value; render(); };
    el.querySelectorAll("#lt_dir .chip").forEach(b => b.onclick = () => { st.dir = b.dataset.d; st.open = new Set(["r"]); st.sel = "r"; render(); });
    $("lt_all").onclick = expandAll;
    $("lt_none").onclick = () => { st.open = new Set(["r"]); st.sel = "r"; render(); };
    $("lt_proj").onclick = () => { const p = Editor.api.proj(); if (p) show("project:" + p.id); };
    $("lt_list").onkeydown = onKey;
    new MutationObserver(() => { if (el.hidden) stopMedia(); }).observe(el, { attributes: true, attributeFilter: ["hidden"] });
  }
  function words() {
    $("lt_q").placeholder = t("lin.search_ph"); $("lt_q").title = t("lin.search_tip");
    $("lt_close").title = t("lin.close_tip");
    const [u, d] = el.querySelectorAll("#lt_dir .chip");
    u.textContent = t("lin.made_from"); u.title = t("lin.dir_up_tip");
    d.textContent = t("lin.used_in"); d.title = t("lin.dir_down_tip");
    u.classList.toggle("on", st.dir === "up"); d.classList.toggle("on", st.dir === "down");
    $("lt_all").textContent = t("lin.expand_all"); $("lt_all").title = t("lin.expand_all_tip");
    $("lt_none").textContent = t("lin.collapse_all"); $("lt_none").title = t("lin.collapse_all_tip");
    $("lt_proj").textContent = t("lin.whole_project"); $("lt_proj").title = t("lin.whole_project_tip");
    const p = typeof Editor !== "undefined" ? Editor.api.proj() : null;
    $("lt_proj").hidden = !p || st.root === "project:" + p.id;
    $("lt_title").textContent = `${t("lin.tree")} · ${rootRow().title}`;
  }
  function render() {
    if (!isOpen() || !st) return;
    words();
    const list = $("lt_list"), top = list.scrollTop;
    if (!Lineage.ready()) { list.innerHTML = `<div class="hint">${esc(t("lin.loading"))}</div>`; return; }
    rows = visible();
    if (!rows.some(r => r.path === st.sel)) st.sel = rows.length ? rows[0].path : "";
    list.innerHTML = rows.map((r, i) => `<div class="lin-node${r.path === st.sel ? " on" : ""}${r.gone ? " gone" : ""}${r.hit ? " hit" : ""}${r.isTrack ? " track" : ""}" data-i="${i}" role="treeitem" aria-level="${r.depth + 1}"${r.count ? ` aria-expanded="${r.open}"` : ""} style="--d:${r.depth}">
      <span class="lin-tw">${r.count ? (r.open ? "▾" : "▸") : ""}</span>
      ${r.key ? Lineage.thumbHtml(r.key, "lin-th") : `<span class="lin-th lin-ic">${esc(r.icon || "·")}</span>`}
      <span class="lin-txt"><b>${r.role ? `<em>${esc(r.role)}</em> ` : ""}${esc(r.title)}</b><small>${esc(r.sub || "")}${r.cycle ? " · " + esc(t("lin.cycle")) : ""}</small></span>
    </div>`).join("") || `<div class="hint">${esc(t("lin.no_hit"))}</div>`;
    list.scrollTop = top;
    $("lt_count").textContent = rows.length >= MAX_ROWS ? t("lin.rows_cut", { n: MAX_ROWS }) : t("lin.rows_n", { n: rows.length });
    list.querySelectorAll(".lin-node").forEach(d => {
      const r = rows[+d.dataset.i];
      d.onclick = e => { if (e.target.closest(".lin-tw") && r.count) toggle(r); else pick(r); };
      d.ondblclick = () => { if (r.count) toggle(r); else if (r.key) Lineage.open(r.key); };
      Menu.bind(d, ev => { pick(r); return menuOf(r); });
    });
    side();
  }
  function toggle(r) {
    st.sel = r.path;
    if (r.open) st.open.delete(r.path); else st.open.add(r.path);
    if (r.open && st.query) { st.query = ""; $("lt_q").value = ""; }          // a match keeps its branch open otherwise
    render();
  }
  function pick(r) {
    st.sel = r.path;
    $("lt_list").querySelectorAll(".lin-node").forEach(d => d.classList.toggle("on", rows[+d.dataset.i].path === r.path));
    side();
  }
  function expandAll() {
    let n = 0;
    const walk = (row, depth) => {
      if (!row.count || depth > 5 || n > 600) return;
      st.open.add(row.path);
      for (const k of row.kids()) { n++; walk(k, depth + 1); }
    };
    walk(rootRow(), 0);
    render();
  }

  const clipJump = r => ({ label: t("lin.show_clip"), icon: "✂", title: t("lin.show_clip_tip"), run: () => showClip(r.clip) });
  async function showClip(c) {
    await Lineage.openProject(c.pid);
    Editor.reveal({ ids: [c.id], start: c.start });
  }
  function menuOf(r) {
    const extra = [
      r.count && { label: t(r.open ? "lin.collapse" : "lin.expand"), icon: r.open ? "▾" : "▸", run: () => toggle(r) },
      r.clip && clipJump(r),
      r.key && r.path !== "r" && { label: t("lin.from_here"), icon: "◎", run: () => show(r.key) },
    ];
    return r.key ? Lineage.menuFor(r.key, extra) : { items: extra.filter(Boolean) };
  }

  let sideSig = "";
  function stopMedia() {
    sideSig = "";
    const s = $("lt_side");
    if (s) s.querySelectorAll("video, audio").forEach(m => { m.pause(); m.removeAttribute("src"); m.load(); });
  }
  /** preview of the selected row; players only ever start when the user presses play */
  function side() {
    const r = rows.find(x => x.path === st.sel), box = $("lt_side");
    const sig = r ? JSON.stringify([r.path, r.key, r.sub, r.role, I18N.lang(), r.key && Lineage.node(r.key), r.key && Lineage.parents(r.key).length, r.key && Lineage.children(r.key).length]) : "";
    if (sig === sideSig) return;
    stopMedia(); sideSig = sig;
    if (!r) { box.innerHTML = ""; return; }
    const n = r.key ? Lineage.node(r.key) : null, kind = r.key ? type(r.key) : "";
    let media = "";
    if (n && !n.missing && n.url) {
      if (kind === "video") media = `<video controls preload="metadata" playsinline${n.thumb ? ` poster="${esc(n.thumb)}"` : ""} src="${esc(n.url)}"></video>`;
      else if (kind === "image" || kind === "upload") media = `<img src="${esc(n.url)}" alt="">`;
      else media = `<audio controls preload="none" src="${esc(n.url)}"></audio>`;
    }
    const facts = [r.role, r.sub,
      n && n.w ? `${n.w}×${n.h}` : "", n && n.sec ? `${fmt(n.sec, 2)} s` : "", n && n.seed != null && n.seed !== "" && n.prompt ? "#" + n.seed : "",
      n && n.created ? I18N.date(n.created) : ""].filter(Boolean);
    const btn = (id, label, tip, cls = "") => `<button type="button" class="btn sm ${cls}" data-b="${id}" title="${esc(tip || label)}">${esc(label)}</button>`;
    const src = r.key ? Lineage.sourceVideo(r.key) : null;
    const img = kind === "image" ? Images.getLib().find(i => i.id === idOf(r.key)) : null;
    const buttons = [];
    if (r.clip) buttons.push(btn("clip", t("lin.show_clip"), t("lin.show_clip_tip"), "pri"));
    if (n && !n.missing) {
      if (kind === "project") buttons.push(btn("open", t("lin.open_project"), "", r.clip ? "" : "pri"));
      else if (kind !== "sound") buttons.push(btn("open", t("lin.open_item"), t("lin.open_item_tip"), r.clip ? "" : "pri"));
      if (kind === "video" || kind === "image" || kind === "audio") buttons.push(btn("media", t("lin.in_media")));
      if (img && (img.source === "generated" || img.source === "faceswap")) buttons.push(btn("studio", t("lin.in_images"), t("lin.in_images_tip")));
      if (src) buttons.push(btn("src", t("lin.source_video"), Lineage.name(src.p)));
      if (r.path !== "r") buttons.push(btn("root", t("lin.from_here"), t("lin.from_here_tip"), "ghost"));
    }
    if (r.key) buttons.push(btn("more", "⋯", t("act.menu"), "ghost"));
    box.innerHTML = `${media ? `<div class="lin-prev">${media}</div>` : ""}
      <h3>${esc(r.title)}</h3><div class="hint">${esc(facts.join(" · "))}</div>
      ${r.gone ? `<div class="hint warn">${esc(t("lin.gone_toast"))}</div>` : ""}
      <div class="lin-btns">${buttons.join("")}</div>
      ${n && n.prompt ? `<div class="lbl">${esc(t("detail.prompt"))}</div><div class="ptext">${esc(n.prompt)}</div>` : ""}`;
    const act = {
      clip: () => showClip(r.clip), open: () => Lineage.open(r.key), media: () => Lineage.revealMedia(r.key),
      studio: () => Lineage.revealImages(r.key), src: () => Lineage.open(src.p), root: () => show(r.key),
      more: b => { const m = Lineage.menuFor(r.key); if (m) Menu.at(b, m.items, { title: m.title }); },
    };
    box.querySelectorAll("[data-b]").forEach(b => b.onclick = () => act[b.dataset.b](b));
  }

  function onKey(e) {
    const i = rows.findIndex(r => r.path === st.sel), r = rows[i];
    if (!r) return;
    const go = j => { const x = rows[Math.max(0, Math.min(rows.length - 1, j))]; pick(x); const d = $("lt_list").querySelector(".lin-node.on"); if (d) d.scrollIntoView({ block: "nearest" }); };
    if (e.key === "ArrowDown") go(i + 1);
    else if (e.key === "ArrowUp") go(i - 1);
    else if (e.key === "ArrowRight") { if (r.count && !r.open) toggle(r); else go(i + 1); }
    else if (e.key === "ArrowLeft") { if (r.open) toggle(r); else { const up = rows.slice(0, i).reverse().find(x => x.depth < r.depth); if (up) go(rows.indexOf(up)); } }
    else if (e.key === "Enter") { if (r.clip) showClip(r.clip); else if (r.key) Lineage.open(r.key); else if (r.count) toggle(r); }
    else return;
    e.preventDefault(); e.stopPropagation();
  }

  /* ---------------------------------------------------------------- open / close */
  const fresh = root => {
    const s = { root, dir: "up", open: new Set(["r"]), sel: "r", query: "" };
    const p = type(root) === "project" ? project(idOf(root)) : null;
    if (p) for (const tr of p.tracks) if (p.clips.some(c => c.track === tr.id)) s.open.add(`r/t.${tr.id}`);
    return s;
  };
  function present() {
    if (!el) build();
    document.body.appendChild(el);                      // last dialog in the page = first one Esc closes
    document.querySelectorAll("#detail video, #vmd_body video, #amd_body audio").forEach(m => m.pause());
    if (typeof EdPlayer !== "undefined") try { EdPlayer.pause(); } catch (e) { }
    el.hidden = false;
    $("lt_q").value = st.query;
    sideSig = "";
    render();
    $("lt_list").focus({ preventScroll: true });
  }
  function show(root) {
    if (isOpen()) Lineage.remember();
    st = fresh(root);
    docs.clear();
    present();
    if (!Lineage.ready()) Lineage.load();
  }
  /** the overview of the project open in the editor */
  async function showProject() {
    const p = Editor.api.proj();
    if (!p) { toast(t("lin.no_project"), true); return; }
    show("project:" + p.id);
    Lineage.invalidate();
  }
  function close() { if (el) el.hidden = true; }
  const snapshot = () => (isOpen() ? { ...st, open: [...st.open] } : null);
  function restore(s) { st = { ...s, open: new Set(s.open) }; present(); }

  Lineage.onChange(() => render());
  window.addEventListener("vs:lang", () => { sideSig = ""; render(); });

  return { show, showProject, close, snapshot, restore, isOpen, render };
})();
