/* The sidebar library is the one media source. Everywhere: right-click / ⋯ on a row opens its menu. While the editor is
   open it also switches between videos, images, audio and effects; a click only marks a row, double-click / ＋ adds it at
   the playhead and rows can be dragged onto the timeline. */
const EdSide = (() => {
  const { $, esc, fmt } = App;
  const LS_TYPE = "vs_ed_side", LS_FILTERS = { std: "vs_lib_filters", ed: "vs_lib_filters_ed" };
  let type = "video", marked = null, editing = false;
  try { type = localStorage.getItem(LS_TYPE) || "video"; } catch (e) { }

  const imgLib = () => (typeof Images !== "undefined" ? Images.getLib() || [] : []);
  const audLib = () => (typeof AudioLib !== "undefined" ? AudioLib.getLib() || [] : []);
  const store = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { } };
  const read = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };

  /** hover buttons of a row */
  const acts = (play, id) => `<span class="li-acts">${play != null ? `<button type="button" class="li-btn li-play${play ? " on" : ""}" data-id="${esc(id || "")}" title="${esc(t(play ? "aud.pause" : "aud.play"))}">${play ? "⏸" : "▶"}</button>` : ""}
    <button type="button" class="li-btn li-add" title="${esc(t("ed.add_at_playhead"))}">＋</button><button type="button" class="li-btn li-more" title="${esc(t("act.menu"))}">⋯</button></span>`;

  const row = (asset, id, thumb, thumbInner, name, sub, sub2, extra) => `<div class="li${marked === asset + ":" + id ? " on" : ""}" tabindex="0" draggable="true" data-asset="${asset}" data-id="${esc(id)}">
    <div class="th${extra && extra.cls ? " " + extra.cls : ""}" style="${thumb ? `background-image:url(${esc(thumb)})` : ""}">${thumbInner || ""}</div>
    <div><b title="${esc(name)}">${esc(name)}</b><small>${esc(sub)}</small>${sub2 ? `<small>${esc(sub2)}</small>` : ""}</div>${acts(extra && extra.play, id)}</div>`;

  function matches(hay) { const q = App.query().trim().toLowerCase(); return !q || hay.join(" ").toLowerCase().includes(q); }

  /** images / audio / effects list into the sidebar; videos are drawn by the app's own library (stacks, filters) */
  function render() {
    const box = $("lib");
    let html = "", n = 0, total = 0;
    if (type === "image") {
      const all = imgLib(), v = all.filter(i => matches([i.name || i.file, ...(i.tags || [])]));
      n = v.length; total = all.length;
      html = v.map(i => row("image", i.id, Images.libThumbUrl(i), "", i.name || i.file, `${i.w}×${i.h}`, App.ago(i.created))).join("");
    } else if (type === "audio") {
      const all = audLib(), v = all.filter(i => matches([i.name || i.file, ...(i.tags || []), i.bpm ? Math.round(i.bpm) + "bpm" : ""]));
      n = v.length; total = all.length;
      html = v.map(i => row("audio", i.id, "", `<span class="th-glyph">♪</span><em>${esc(AudioLib.durTxt(i.duration))}</em>`, i.name || i.file,
        `${fmt(i.duration, 1)} s${i.bpm ? " · " + Math.round(i.bpm) + " BPM" : ""}`, AudioLib.srcLabel(i.source), { cls: "aud", play: AudioLib.playingId() === i.id })).join("");
    } else {
      const G = Editor.api.XF_GLYPH;
      const title = matches([t("ed.title")]) ? row("title", "title", "", `<span class="th-glyph">T</span>`, t("ed.title"), t("ed.title_sub"), "", { cls: "fx" }) : "";
      const xs = EdModel.XF.filter(k => matches([k, t("ed.xf_" + k)]));
      html = title + (xs.length ? `<div class="li-head lbl">${esc(t("ed.bin_xf"))}</div>` : "")
        + xs.map(k => row("xf", k, "", `<span class="th-glyph">${G[k]}</span>`, t("ed.xf_" + k), "", "", { cls: "fx" })).join("");
      n = total = xs.length + (title ? 1 : 0);
    }
    $("libcount").textContent = n + (n !== total ? " / " + total : "");
    const music = type === "audio" ? `<div class="li-top"><button type="button" class="btn sm ghost" id="side_music" title="${esc(t("mu.btn_tip"))}">${esc(t("mu.btn"))}</button></div>` : "";
    box.innerHTML = music + (html || `<div class="empty">${esc(t(total ? "lib.nothing_found" : "ed.bin_empty_" + type))}</div>`);
  }

  /** the asset a sidebar row stands for (a stack stands for its representative take) */
  function assetOf(el) {
    const a = el.dataset.asset, id = el.dataset.id || el.dataset.rep;
    if (a === "xf") return { transition: id };
    return { type: a, id };
  }
  function menuFor(el) {
    const a = assetOf(el);
    if (a.transition) return { title: t("ed.xf_" + a.transition), items: [{ label: t("ed.xf_apply"), icon: "⧖", kbd: "T", run: () => Editor.add(a) }] };
    if (a.type === "title") return { title: t("ed.title"), items: [{ label: t("send.playhead"), icon: "▼", run: () => Editor.add(a) }] };
    return Actions.forAsset(a);
  }

  function mark(el) {
    marked = el.dataset.asset + ":" + el.dataset.id;
    $("lib").querySelectorAll(".li.on").forEach(x => x.classList.remove("on"));
    el.classList.add("on");
  }
  const markedVideo = () => (marked && marked.startsWith("video:") ? marked.slice(6) : null);

  // ---------------------------------------------------------------- sidebar chrome
  // closed until opened once: three rows of chips would push the list down; the button's dot shows active filters
  function filtersOpen() { const v = read(LS_FILTERS[editing ? "ed" : "std"]); return v === "1"; }
  function syncChrome() {
    document.body.classList.toggle("in-editor", editing);
    const videos = !editing || type === "video";
    $("side_ed").hidden = !editing;
    $("libfilter").hidden = !videos;
    $("libstack").hidden = !videos;
    $("side_up").hidden = !editing;
    $("libfilters").hidden = !videos || !filtersOpen();
    $("libfilter").classList.toggle("on", videos && filtersOpen());
    $("libfilter").classList.toggle("dot", videos && App.filtersActive());
    $("side_types").querySelectorAll(".chip").forEach(c => c.classList.toggle("on", c.dataset.t === type));
  }
  /** called by the app when the tab changes */
  function setEditing(on) { editing = on; syncChrome(); }
  function setType(v) { type = v; store(LS_TYPE, v); syncChrome(); App.renderLib(); }

  function init() {
    const lib = $("lib");
    $("side_types").querySelectorAll(".chip").forEach(c => c.onclick = () => setType(c.dataset.t));
    $("libfilter").onclick = () => { store(LS_FILTERS[editing ? "ed" : "std"], filtersOpen() ? "0" : "1"); syncChrome(); };
    $("side_q").oninput = e => App.setQuery(e.target.value);
    $("side_up").onclick = () => $("side_file").click();
    $("side_file").onchange = e => { Editor.importFiles(e.target.files, null); e.target.value = ""; };
    const hasFiles = e => [...(e.dataTransfer.types || [])].includes("Files");
    const side = document.querySelector(".side");
    side.addEventListener("dragover", e => { if (!editing || !hasFiles(e)) return; e.preventDefault(); side.classList.add("dragover"); });
    side.addEventListener("dragleave", e => { if (!side.contains(e.relatedTarget)) side.classList.remove("dragover"); });
    side.addEventListener("drop", e => { side.classList.remove("dragover"); if (!editing || !hasFiles(e)) return; e.preventDefault(); Editor.importFiles(e.dataTransfer.files, null); });

    const rowOf = e => e.target.closest(".li[data-asset], .lg[data-asset]");
    Menu.bind(lib, e => { const el = rowOf(e); if (!el) return null; App.hidePreview(); return menuFor(el); });
    lib.addEventListener("click", e => {
      if (e.target.closest("#side_music")) { MusicImport.open(); return; }
      const el = rowOf(e);
      if (!el) return;
      const b = e.target.closest(".li-btn");
      if (b) {
        e.stopPropagation(); App.hidePreview();
        if (b.classList.contains("li-add")) Editor.add(assetOf(el));
        else if (b.classList.contains("li-play")) AudioLib.toggle(el.dataset.id);
        else { const m = menuFor(el); if (m) Menu.at(b, m.items, { title: m.title }); }
        return;
      }
      if (editing && el.classList.contains("li")) mark(el);
    });
    // resting on an effect shows what it does
    const xfRow = e => e.target.closest('.li[data-asset="xf"]');
    lib.addEventListener("mouseover", e => { const el = xfRow(e); if (el && !el.contains(e.relatedTarget)) EdXfade.hover(el, el.dataset.id, t("ed.xf_" + el.dataset.id)); });
    lib.addEventListener("mouseout", e => { const el = xfRow(e); if (el && !el.contains(e.relatedTarget)) EdXfade.hide(); });
    lib.addEventListener("dblclick", e => { const el = rowOf(e); if (editing && el && el.classList.contains("li") && !e.target.closest(".li-btn")) Editor.add(assetOf(el)); });
    lib.addEventListener("keydown", e => {
      const el = rowOf(e);
      if (!el || e.key !== "Enter" || e.target.closest(".li-btn")) return;
      e.preventDefault();
      if (editing) Editor.add(assetOf(el)); else el.click();
    });
    lib.addEventListener("dragstart", e => {
      const el = rowOf(e);
      if (!el || !editing) { e.preventDefault(); return; }
      App.hidePreview();
      const a = assetOf(el);
      Editor.setDrag(a);
      e.dataTransfer.setData("text/plain", JSON.stringify(a)); e.dataTransfer.effectAllowed = "copy";
    });
    lib.addEventListener("dragend", () => setTimeout(() => Editor.setDrag(null), 0));
    window.addEventListener("vs:lang", () => { if (editing) App.renderLib(); });
  }

  return { init, render, acts, setEditing, setType, syncChrome, type: () => type, editing: () => editing, markedVideo };
})();
