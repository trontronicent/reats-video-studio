/* Where everything came from and where it is used: keyframe strip, "Origin" cards, menu entries on every picture, jumps
   with a way back. The graph is /api/lineage (see lineage.py); menus are built synchronously, so it is kept in memory
   and fetched again whenever a library or a project changes.
   Placeholders are filled from it - <div data-lin-strip="video:ID">, <div data-lin-card="image:ID"> - also after reloads. */
const Lineage = (() => {
  const { $, get, post, toast, esc, fmt } = App;

  let nodes = null, up = new Map(), down = new Map(), timer = 0, loading = false, again = false;
  const past = [];                       // places to go back to, newest last
  const listeners = [];

  /** a sentence for a delete dialog when editor projects, open or not, use any of these items ("video:ID", ...), else "" */
  async function usedNote(keys) {
    try { adopt(await get("/api/lineage")); } catch (e) { }                // offline: what is known so far
    const names = new Map();
    for (const k of keys) for (const e of children(k)) if (e.c.startsWith("project:")) names.set(e.c, name(e.c));
    const p = Editor.api.proj();                                           // the open one may have clips that are not saved yet
    if (p && p.clips.some(c => keys.includes(`${c.asset.type.replace("video_audio", "video")}:${c.asset.id}`))) names.set("project:" + p.id, p.name);
    const all = [...names.values()].map(n => (I18N.lang() === "de" ? `„${n}“` : `“${n}”`));
    if (!all.length) return "";
    return " " + t("act.used_in", { projects: all.slice(0, 4).join(", ") + (all.length > 4 ? ` +${all.length - 4}` : "") });
  }

  const ICON = { video: "▶", image: "▣", audio: "♪", project: "✂", upload: "▣", sound: "♪" };
  const ready = () => !!nodes;
  const node = key => (nodes && nodes[key]) || null;
  const parents = key => up.get(key) || [];
  const children = key => down.get(key) || [];

  function adopt(g) {
    nodes = g.nodes || {}; up = new Map(); down = new Map();
    for (const e of g.edges || []) {
      if (!up.has(e.c)) up.set(e.c, []);
      if (!down.has(e.p)) down.set(e.p, []);
      up.get(e.c).push(e); down.get(e.p).push(e);
    }
    const when = k => (node(k) && node(k).created) || 0;
    for (const l of down.values()) l.sort((a, b) => when(b.c) - when(a.c));
  }
  let failures = 0;
  async function load() {
    if (loading) { again = true; return; }
    loading = true;
    try {
      adopt(await get("/api/lineage")); failures = 0; fill(document); listeners.forEach(f => f());
    } catch (e) {
      // try again by itself (server busy or restarting), less often the longer it fails
      console.warn("lineage", e);
      failures++;
      if (!again) { clearTimeout(timer); timer = setTimeout(load, Math.min(60000, 2000 * 2 ** Math.min(failures - 1, 5))); }
    }
    loading = false;
    if (again) { again = false; load(); }
  }
  /** something changed (a library, a project): fetch the graph again, once the changes have settled */
  function invalidate() { clearTimeout(timer); timer = setTimeout(load, nodes ? 900 : 60); }

  /* ---------------------------------------------------------------- words */
  function name(key) {
    const n = node(key);
    if (!n) return key;
    if (n.missing) return t("lin.gone");
    if (n.type === "upload") return t("lin.upload_name");
    if (n.type === "sound") return t("lin.sound_name");
    return n.name || t("lib.untitled");
  }
  const kindName = key => t("lin.k_" + key.slice(0, key.indexOf(":")));
  function role(e) {
    return t("lin.r_" + e.role, { n: e.index == null ? "" : e.index, s: e.sec == null ? "?" : fmt(e.sec, 2) });
  }
  const span = e => (e.start == null ? "" : e.end == null ? `${fmt(+e.start, 2)} s` : `${fmt(+e.start, 2)}-${fmt(+e.end, 2)} s`);
  function detail(e) {
    const bits = [];
    if (e.role === "keyframe" && e.sec != null) bits.push(`${fmt(e.sec, 2)} s`);
    if (span(e)) bits.push(span(e));
    if (e.strength != null) bits.push(t("lin.strength", { v: fmt(+e.strength, 2) }));
    return bits.join(" · ");
  }
  function thumbHtml(key, cls) {
    const n = node(key);
    return n && n.thumb && !n.missing ? `<img class="${cls}" src="${esc(n.thumb)}" loading="lazy" alt="">`
      : `<span class="${cls} lin-ic">${n && n.missing ? "✕" : ICON[key.slice(0, key.indexOf(":"))] || "?"}</span>`;
  }

  /** the node a picture shown somewhere stands for, by its address: { key, used? } or null */
  function byUrl(src) {
    let path;
    try { path = decodeURIComponent(new URL(src, location.href).pathname); } catch (e) { return null; }
    const m = /^\/(thumb|imglib|imgthumb|img|input|libimg)\/(.+)$/.exec(path);
    if (!m) return null;
    const [, kind, file] = m, images = (typeof Images !== "undefined" && Images.getLib()) || [];
    if (kind === "thumb") return { key: "video:" + file.replace(/\.jpg$/i, "") };
    if (kind === "imglib" || kind === "imgthumb") {
      const it = images.find(i => (kind === "imglib" ? i.file : i.thumb) === file);
      return it ? { key: "image:" + it.id } : null;
    }
    if (kind === "libimg") {                                  // the copy exactly as it went into the model
      for (const [key, list] of up) {
        const e = list.find(x => x.used && decodeURIComponent(x.used) === path);
        if (e) return { key: e.p, used: path, of: key };
      }
      return null;
    }
    return { key: keyForFile(file) };
  }
  function keyForFile(file) {
    const it = ((typeof Images !== "undefined" && Images.getLib()) || []).find(i => i.file === file);
    if (it) return "image:" + it.id;
    if (node("upload:" + file)) return "upload:" + file;
    const h = /^u_([0-9a-f]{12})[0-9a-f]{4}\./.exec(file);     // an upload that was adopted into the image library
    const lib = h && ((Images.getLib() || []).find(i => i.file.startsWith("lib_" + h[1] + "_")));
    return lib ? "image:" + lib.id : "upload:" + file;
  }

  /* ---------------------------------------------------------------- places and jumps */
  const MODALS = ["m_vid_detail", "m_img_detail", "m_aud_detail", "m_faceswap"];
  const openModal = () => MODALS.map($).find(m => m && !m.hidden && m.dataset.item);
  function closeModals() {
    for (const id of MODALS) if ($(id)) $(id).hidden = true;
    if (typeof LineageTree !== "undefined") LineageTree.close();
    Menu.close();
  }
  function here() {
    const m = openModal(), tree = typeof LineageTree !== "undefined" ? LineageTree.snapshot() : null;
    const tab = App.tab(), video = App.sel();
    const key = m ? m.dataset.item : tab === "create" && video ? "video:" + video : "";
    return { tab, video, modal: m ? m.dataset.item : "", tree, label: tree ? t("lin.tree") : key && node(key) ? name(key) : t("nav." + tab) };
  }
  function remember() { past.push(here()); if (past.length > 30) past.shift(); renderBack(); }
  function renderBack() {
    let box = $("lin_back");
    if (!box) {
      box = document.createElement("div"); box.id = "lin_back"; document.body.appendChild(box);
      box.innerHTML = `<button type="button" class="btn sm pri" data-a="back"></button><button type="button" class="btn sm ghost" data-a="drop">✕</button>`;
      box.querySelector('[data-a="back"]').onclick = back;
      box.querySelector('[data-a="drop"]').onclick = () => { past.length = 0; renderBack(); };
    }
    box.hidden = !past.length;
    if (!past.length) return;
    const b = box.querySelector('[data-a="back"]'), label = past[past.length - 1].label;
    b.textContent = t("lin.back", { name: label.length > 34 ? label.slice(0, 33) + "…" : label });
    b.title = t("lin.back_tip");
    box.querySelector('[data-a="drop"]').title = t("lin.back_drop_tip");
  }
  function back() {
    const s = past.pop();
    renderBack();
    if (!s) return;
    closeModals();
    if (App.tab() !== s.tab) App.setTab(s.tab);
    if (s.tab === "create" && s.video && App.getLib().some(v => v.id === s.video)) App.select(s.video, true);
    if (s.modal) openDetailOf(s.modal);
    if (s.tree) LineageTree.restore(s.tree);
  }
  function openDetailOf(key) {
    const [type, id] = split(key);
    if (type === "video") MediaLib.openVideoDetail(id);
    else if (type === "image") Images.openDetail(id);
    else if (type === "audio") AudioLib.openDetail(id);
  }
  const split = key => { const i = key.indexOf(":"); return [key.slice(0, i), key.slice(i + 1)]; };
  function exists(key) {
    const n = node(key);
    if (n && !n.missing) return true;
    toast(t("lin.gone_toast"), true);
    return false;
  }

  /** show an item where it is at home; `at` = {x, y} for items that only have a menu */
  function open(key, at) {
    if (!exists(key)) return;
    const [type, id] = split(key), n = node(key);
    if (type === "upload") { zoom(n.url, name(key)); return; }
    if (type === "sound") { const m = menuFor(key); if (m && at) Menu.open(at.x, at.y, m.items, { title: m.title }); return; }
    if (type === "project") { openProject(id); return; }
    remember(); closeModals();
    if (type === "video") { App.setTab("create"); App.select(id, true); }
    else openDetailOf(key);
  }
  async function openProject(id) {
    remember(); closeModals();
    try { App.setTab("editor"); await Editor.openProject(id); } catch (e) { toast(e.message, true); }
  }
  function revealMedia(key) {
    if (!exists(key)) return;
    remember(); closeModals();
    App.setTab("media");
    MediaLib.reveal(...split(key));
  }
  function revealImages(key) {
    if (!exists(key)) return;
    remember(); closeModals();
    App.setTab("images");
    Images.reveal(split(key)[1]);
  }
  function zoom(src, label) {
    const ov = document.createElement("div");
    ov.className = "imd-zoom";
    ov.innerHTML = `<img src="${esc(src)}" alt=""><div class="kv">${esc(label || "")}</div>`;
    const shut = () => { ov.remove(); document.removeEventListener("keydown", onEsc, true); };
    const onEsc = e => { if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); shut(); } };
    ov.onclick = shut;
    document.addEventListener("keydown", onEsc, true);
    document.body.appendChild(ov);
  }

  /** a picture that only lives in the forms becomes a library picture (same bytes, so the graph links it up) */
  async function adoptUpload(key) {
    const n = node(key);
    if (!n || n.missing) return;
    try {
      const res = await fetch(n.url);
      if (!res.ok) throw new Error(res.status);
      const blob = await res.blob();
      const data = await new Promise((ok, fail) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = fail; r.readAsDataURL(blob); });
      const grabbed = parents(key).find(e => e.role === "frame" && e.sec != null);
      const file = grabbed ? `frame_${split(grabbed.p)[1]}_${Math.round(grabbed.sec * 1000)}ms.png` : n.id;
      const r = await post("/api/images/upload", { name: file, data, category: grabbed ? "frames" : "characters", source: grabbed ? "frame_grab" : "upload" });
      if (!grabbed) await post("/api/images/update", { id: r.item.id, name: `${t("lin.upload_name")} ${id6(n.id)}` });      // not the hash file name
      await Images.reloadLib(); App.libsChanged();
      toast(t("lin.adopted"));
    } catch (e) { toast(t("lin.adopt_failed", { m: e.message }), true); }
  }

  const id6 = file => file.replace(/^u_/, "").slice(0, 6);

  /* ---------------------------------------------------------------- menus */
  const SOURCE_ROLES = ["frame", "continued", "upscaled", "pose_video", "extracted"];
  /** the video something was taken from, if that was recorded (also one step further: upload grabbed from a video) */
  function sourceVideo(key, depth = 0) {
    const e = parents(key).find(x => SOURCE_ROLES.includes(x.role) && x.p.startsWith("video:"));
    if (e) return e;
    if (depth > 3) return null;
    for (const x of parents(key)) if (x.p.startsWith("sound:") || x.p.startsWith("upload:") || x.role === "loop") { const f = sourceVideo(x.p, depth + 1); if (f) return f; }
    return null;
  }
  function relItems(list, side) {
    const items = list.slice(0, 18).map(e => {
      const k = e[side], n = node(k);
      return { label: `${role(e)} · ${name(k)}`.slice(0, 64), icon: ICON[split(k)[0]], disabled: !n || n.missing, why: t("lin.gone_toast"),
        title: `${kindName(k)} · ${name(k)}${detail(e) ? " · " + detail(e) : ""}`, run: () => open(k, { x: innerWidth / 2 - 100, y: innerHeight / 3 }) };
    });
    return items;
  }
  /** the entries every library item carries in its menu */
  function entries(key) {
    const [type, id] = split(key), lib = ["video", "image", "audio"].includes(type);
    const wait = !ready(), n = node(key);
    const made = parents(key), used = children(key);
    const sub = (label, list, side, icon, none) => ({ label: t(label, { n: wait ? "…" : list.length }), icon, disabled: wait || !list.length, why: t(wait ? "lin.loading" : none),
      items: () => [...relItems(list, side), list.length > 18 && "-", list.length > 18 && { label: t("lin.all_in_tree", { n: list.length }), icon: "▤", run: () => tree(key) }] });
    const src = sourceVideo(key);
    const img = type === "image" ? ((typeof Images !== "undefined" && Images.getLib()) || []).find(i => i.id === id) : null;
    const studio = img && (img.source === "generated" || img.source === "faceswap");
    return [
      { head: t("lin.title") },
      lib && { label: t("lin.in_media"), icon: "▤", disabled: !!(n && n.missing), why: t("lin.gone_toast"), run: () => { if (ready()) revealMedia(key); else { remember(); App.setTab("media"); MediaLib.reveal(type, id); } } },
      type === "image" && { label: t("lin.in_images"), icon: "◈", disabled: wait || !studio, why: t(wait ? "lin.loading" : "lin.not_from_images"), title: t("lin.in_images_tip"), run: () => revealImages(key) },
      { label: t("lin.source_video"), icon: "⤴", disabled: wait || !src, why: t(wait ? "lin.loading" : "lin.no_source_video"), title: src ? name(src.p) : "", run: () => open(src.p) },
      sub("lin.made_from_n", made, "p", "←", "lin.nothing_made_from"),
      sub("lin.used_in_n", used, "c", "→", "lin.nothing_used_in"),
      { label: t("lin.as_tree"), icon: "svg:link", disabled: wait, why: t("lin.loading"), title: t("lin.as_tree_tip"), run: () => tree(key) },
    ];
  }
  function tree(key) { if (typeof LineageTree !== "undefined") LineageTree.show(key); }

  function download(url, file) {
    const a = document.createElement("a");
    a.href = url; a.download = file || ""; document.body.appendChild(a); a.click(); a.remove();
  }
  /** the menu of any node, whether it is in a library or not */
  function menuFor(key, extra) {
    const [type, id] = split(key);
    const front = (extra || []).filter(Boolean);
    const own = (type === "video" || type === "image" || type === "audio") ? Actions.forAsset({ type, id }) : null;
    if (own) return { title: own.title, items: front.length ? [...front, "-", ...own.items] : own.items };
    const n = node(key);
    if (!n) return front.length ? { items: front } : null;
    const here = !n.missing;
    const items = [
      ...front,
      "-",
      type === "project" && { label: t("lin.open_project"), icon: "✂", disabled: !here, why: t("lin.gone_toast"), run: () => openProject(id) },
      type === "upload" && { label: t("lin.view"), icon: "▣", disabled: !here, why: t("lin.gone_toast"), run: () => zoom(n.url, name(key)) },
      type === "upload" && { label: t("lin.adopt"), icon: "＋", title: t("lin.adopt_tip"), disabled: !here, why: t("lin.gone_toast"), run: () => adoptUpload(key) },
      (type === "upload" || type === "sound") && { label: t("detail.download"), icon: "↓", disabled: !here, why: t("lin.gone_toast"), run: () => download(n.url, n.id) },
      "-",
      ...entries(key),
    ];
    return { title: `${kindName(key)} · ${name(key)}`, items };
  }

  /* ---------------------------------------------------------------- keyframe strip of a video */
  const SLOT = { start: 0, keyframe: 1, end: 2, pose_image: 3, pose_video: 3, audio: 4 };
  function videoOf(el) {
    const box = el.closest("#detail, #vmd_body");
    return box ? box.querySelector("video.active") || box.querySelector("video") : null;
  }
  /** jump to a moment; always paused, so nothing starts to sound by itself */
  function seek(el, sec) {
    const v = videoOf(el);
    if (!v) return;
    v.pause();
    const go = () => { v.currentTime = Math.max(0, Math.min(v.duration ? v.duration - 0.01 : sec, sec)); };
    if (v.readyState >= 1) go(); else v.addEventListener("loadedmetadata", go, { once: true });
  }
  function openPoseDoc(key, fallbackUrl) {
    const id = String(key || "").startsWith("video:") ? key.slice(6) : "";
    const it = id && typeof App !== "undefined" && App.getLib ? App.getLib().find(x => x.id === id) : null;
    const pc = it && it.params && it.params.pose;
    if (pc && pc.doc && typeof PoseEditor !== "undefined" && PoseEditor.open) {
      PoseEditor.open({
        doc: pc.doc, W: it.w, H: it.h, video: true, seconds: it.sec || 5,
        show: { hands: pc.hands, face: pc.face, head: pc.head, legs: pc.legs, anchors: !!pc.anchors },
      });
      return;
    }
    if (fallbackUrl) zoom(fallbackUrl, t("lin.r_pose_editor"));
  }
  function strip(el) {
    const key = el.dataset.linStrip, pose = el.dataset.linPose || "";
    const list = parents(key).filter(e => e.role in SLOT);
    const timed = e => e.role === "start" || e.role === "keyframe" || e.role === "end";
    list.sort((a, b) => (timed(a) && timed(b) ? (a.sec || 0) - (b.sec || 0) || SLOT[a.role] - SLOT[b.role] : SLOT[a.role] - SLOT[b.role]));
    if (pose && !list.some(e => e.role.startsWith("pose"))) list.push({ role: "pose_doc", p: "", used: pose });
    if (!ready()) { el.innerHTML = `<span class="hint">${esc(t("lin.loading"))}</span>`; return; }
    el.hidden = !list.length;
    el.innerHTML = list.map((e, i) => {
      const n = e.p ? node(e.p) : null;
      const pic = e.role === "audio" ? `<span class="lin-ic">♪</span>`
        : n && n.thumb && !n.missing ? `<img src="${esc(n.thumb)}" alt="" loading="lazy">`
          : e.used ? `<img src="${esc(e.used)}" alt="" loading="lazy">` : `<span class="lin-ic">${n && n.missing ? "✕" : "▣"}</span>`;
      const inset = e.used && n && n.thumb && !n.missing && e.role !== "audio" ? `<img class="lin-used" src="${esc(e.used)}" alt="" data-used="1" title="${esc(t("lin.used_copy_tip"))}">` : "";
      const label = e.role === "pose_doc" ? t("lin.r_pose_editor") : role(e);
      const when = timed(e) && e.sec != null ? `${fmt(e.sec, 2)} s` : span(e);
      const tip = [label, e.p ? name(e.p) : "", detail(e), t(timed(e) ? "lin.tile_seek_tip" : "lin.tile_tip")].filter(Boolean).join("\n");
      return `<button type="button" class="lin-tile${n && n.missing ? " gone" : ""}" data-i="${i}" title="${esc(tip)}"><span class="lin-pic">${pic}</span>${inset}<b>${esc(label)}</b><small>${esc(when || " ")}${e.strength != null && e.role !== "audio" ? " · " + esc(fmt(+e.strength, 2)) : ""}</small></button>`;
    }).join("");
    el.querySelectorAll(".lin-tile").forEach(b => {
      const e = list[+b.dataset.i], n = e.p ? node(e.p) : null;
      b.onclick = ev => {
        if (ev.target.dataset.used) { zoom(e.used, t("lin.used_copy")); return; }
        if (timed(e) && e.sec != null) { el.querySelectorAll(".lin-tile").forEach(x => x.classList.toggle("on", x === b)); seek(el, e.sec); }
        else if (e.role === "pose_doc") openPoseDoc(key, e.used);
        else open(e.p, { x: ev.clientX, y: ev.clientY });
      };
      b.ondblclick = () => { if (e.p) open(e.p); };
      Menu.bind(b, () => {
        const extra = [
          timed(e) && e.sec != null && { label: t("lin.seek", { s: fmt(e.sec, 2) }), icon: "▼", run: () => seek(el, e.sec) },
          n && !n.missing && n.thumb && { label: t("lin.view"), icon: "▣", run: () => zoom(n.url && n.type !== "video" ? n.url : n.thumb, name(e.p)) },
          e.used && { label: t("lin.view_used"), icon: "⛶", title: t("lin.used_copy_tip"), run: () => zoom(e.used, t("lin.used_copy")) },
        ];
        return e.p ? menuFor(e.p, extra) : { items: extra.filter(Boolean) };
      });
    });
  }

  /* ---------------------------------------------------------------- the "Origin" card */
  const expanded = new Set();
  function column(key, list, side, empty) {
    const id = side + " " + key, all = expanded.has(id), shown = all ? list : list.slice(0, 8);
    return `<div class="lin-col"><div class="lin-head">${esc(t(side === "p" ? "lin.made_from" : "lin.used_in"))} <small>${list.length}</small></div>
      ${shown.map((e, i) => {
        const k = e[side], n = node(k);
        return `<button type="button" class="lin-row${!n || n.missing ? " gone" : ""}" data-side="${side}" data-i="${i}" title="${esc(`${kindName(k)} · ${name(k)}\n${t("lin.row_tip")}`)}">${thumbHtml(k, "lin-th")}<span class="lin-txt"><b>${esc(name(k))}</b><small>${esc([role(e), kindName(k), detail(e)].filter(Boolean).join(" · "))}</small></span></button>`;
      }).join("") || `<div class="hint">${esc(t(empty))}</div>`}
      ${list.length > shown.length ? `<button type="button" class="btn sm ghost" data-more="${side}">${esc(t("lin.more", { n: list.length - shown.length }))}</button>` : ""}</div>`;
  }
  function card(el) {
    const key = el.dataset.linCard;
    if (!ready()) { el.innerHTML = `<span class="hint">${esc(t("lin.loading"))}</span>`; return; }
    const made = parents(key), used = children(key);
    el.innerHTML = `<div class="lin-cols">${column(key, made, "p", "lin.nothing_made_from")}${column(key, used, "c", "lin.nothing_used_in")}</div>
      <div class="lin-foot"><button type="button" class="btn sm" data-tree="1" title="${esc(t("lin.as_tree_tip"))}">${esc(t("lin.as_tree"))}</button>
      ${el.dataset.linReveal ? `<button type="button" class="btn sm ghost" data-media="1" title="${esc(t("meta.in_media_tip"))}">${esc(t("lin.in_media"))}</button>` : ""}</div>`;
    el.querySelectorAll(".lin-row").forEach(b => {
      const side = b.dataset.side, e = (side === "p" ? made : used)[+b.dataset.i], k = e[side];
      b.onclick = ev => open(k, { x: ev.clientX, y: ev.clientY });
      Menu.bind(b, () => menuFor(k));
    });
    el.querySelectorAll("[data-more]").forEach(b => b.onclick = () => { expanded.add(b.dataset.more + " " + key); card(el); });
    el.querySelector("[data-tree]").onclick = () => tree(key);
    const media = el.querySelector("[data-media]");
    if (media) media.onclick = () => revealMedia(key);
  }
  function fill(root) {
    root.querySelectorAll("[data-lin-strip]").forEach(strip);
    root.querySelectorAll("[data-lin-card]").forEach(card);
  }

  /* ---------------------------------------------------------------- every other picture: right-click */
  function init() {
    Menu.bind(document.body, e => {
      const el = e.target.closest("img, [data-lin-file]");
      // not inside overlays a jump could not leave cleanly: the enlarged picture, pickers, the pose editor, compare
      if (!el || e.target.closest(".imd-zoom, #m_img_pick, .pe-modal, #m_cmp")) return null;
      const hit = el.dataset.linFile ? { key: keyForFile(el.dataset.linFile) } : byUrl(el.getAttribute("src") || "");
      if (!hit) return null;
      App.hidePreview();
      const src = el.getAttribute("src");
      return menuFor(hit.key, [src && { label: t("lin.view"), icon: "▣", run: () => zoom(hit.used || (node(hit.key) && node(hit.key).type === "image" ? node(hit.key).url : src), name(hit.key)) }]);
    });
    document.querySelectorAll(".navi").forEach(b => b.addEventListener("click", () => { past.length = 0; renderBack(); }));
    window.addEventListener("vs:lang", () => { fill(document); renderBack(); });
    invalidate();
  }

  return { init, invalidate, load, usedNote, ready, node, parents, children, name, kindName, role, detail, thumbHtml, menuFor, entries, open, openProject,
    revealMedia, revealImages, zoom, fill, keyForFile, sourceVideo, back, remember, closeModals, onChange: f => listeners.push(f), ICON };
})();
