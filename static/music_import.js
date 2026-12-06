/* "Import from music generators": songs of the ACE-Step Music Studio and ComfyUI, listen first, then copy into the audio
   library - and, from the editor, straight onto the timeline. The sources are only read. */
const MusicImport = (() => {
  const { $, get, post, toast, esc, fmt } = App;
  const PAGE = 40;
  let source = "all", items = [], total = 0, counts = {}, errors = {}, busy = false, seq = 0, timer = 0, player = null, playing = null;
  const picked = new Map();                       // key -> name, in the order picked

  function init() {
    const m = $("m_music");
    if (!m) return;
    $("mu_q").oninput = () => { clearTimeout(timer); timer = setTimeout(() => load(true), 250); };
    $("mu_src").onclick = e => { const c = e.target.closest("[data-s]"); if (c) { source = c.dataset.s; load(true); } };
    $("mu_more").onclick = () => load(false);
    $("mu_import").onclick = () => run(false);
    $("mu_insert").onclick = () => run(true);
    $("mu_list").addEventListener("click", e => {
      const row = e.target.closest(".mu-row");
      if (!row) return;
      if (e.target.closest(".mu-play")) { e.preventDefault(); listen(row.dataset.k); return; }
      if (e.target.tagName !== "INPUT") { const cb = row.querySelector("input"); cb.checked = !cb.checked; }
      toggle(row.dataset.k, row.querySelector("input").checked);
    });
    $("mu_list").addEventListener("keydown", e => {
      const row = e.target.closest(".mu-row");
      if (row && e.key === "Enter" && !e.target.closest("button")) { e.preventDefault(); const cb = row.querySelector("input"); cb.checked = !cb.checked; toggle(row.dataset.k, cb.checked); }
    });
    new MutationObserver(() => { if (m.hidden) silence(); }).observe(m, { attributes: true, attributeFilter: ["hidden"] });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && !m.hidden) { e.preventDefault(); m.hidden = true; } });
    window.addEventListener("vs:lang", () => { if (!m.hidden) render(); });
  }

  function open() {
    picked.clear();
    $("m_music").hidden = false;
    load(true, true);
    $("mu_q").focus();
  }

  async function load(fresh, force) {
    const mine = ++seq;
    if (fresh) { items = []; total = 0; }
    busy = true; render();
    try {
      const r = await get("/api/music/list?" + new URLSearchParams({ source, q: $("mu_q").value, offset: items.length, limit: PAGE, force: force ? "1" : "" }));
      if (mine !== seq) return;
      items = fresh ? r.items : items.concat(r.items);
      total = r.total; counts = r.counts; errors = r.errors; busy = false;
      render();
    } catch (e) { if (mine !== seq) return; busy = false; render(); toast(e.message, true); }
  }

  const srcName = s => t(s === "musicstudio" ? "mu.src_studio" : "mu.src_comfy");
  function render() {
    const all = (counts.musicstudio || 0) + (counts.comfy || 0);
    $("mu_src").innerHTML = [["all", t("ml.all"), all], ["musicstudio", srcName("musicstudio"), counts.musicstudio || 0], ["comfy", srcName("comfy"), counts.comfy || 0]]
      .map(([k, l, n]) => `<button type="button" class="chip ${source === k ? "on" : ""}" data-s="${k}" title="${esc(t("meta.mu_src_tip"))}">${esc(l)} <small>${n}</small></button>`).join("");
    const bad = Object.keys(errors).map(k => `<div class="note">${esc(t("mu.unreadable", { source: srcName(k), error: errors[k] }))}</div>`).join("");
    const rows = items.map(it => `<div class="mu-row" tabindex="0" data-k="${it.key}">
        <input type="checkbox" ${picked.has(it.key) ? "checked" : ""} aria-label="${esc(it.name)}" title="${esc(t("meta.mu_pick_tip"))}">
        <button type="button" class="icon sm mu-play" title="${esc(t(playing === it.key ? "aud.pause" : "mu.listen"))}">${playing === it.key ? "⏸" : "▶"}</button>
        <div class="mu-text"><b>${it.starred ? "★ " : ""}${esc(it.name)}</b><small title="${esc(it.caption)}">${esc(it.caption || srcName(it.source))}</small></div>
        <div class="mu-meta">${it.imported ? `<span class="tag ok">${esc(t("mu.imported"))}</span>` : ""}<span class="tag">${esc(it.source === "comfy" ? "ComfyUI" : srcName(it.source))}</span>
          <span>${it.duration == null ? "-" : AudioLib.durTxt(it.duration)}</span><span>${it.bpm ? Math.round(it.bpm) + " BPM" : ""}</span><span>${esc(I18N.date(it.created))}</span></div>
      </div>`).join("");
    $("mu_list").innerHTML = bad + (rows || `<div class="empty">${esc(t(busy ? "mu.loading" : "lib.nothing_found"))}</div>`);
    $("mu_more").hidden = busy || items.length >= total;
    $("mu_more").textContent = t("mu.more", { n: total - items.length });
    $("mu_count").textContent = t("mu.picked", { n: picked.size }) + " · " + t("mu.shown", { n: items.length, total });
    $("mu_insert").hidden = !Editor.isActive();
    $("mu_import").disabled = $("mu_insert").disabled = busy || !picked.size;
  }
  function toggle(key, on) {
    const it = items.find(x => x.key === key);
    if (on && it) picked.set(key, it.name); else picked.delete(key);
    render();
    const row = $("mu_list").querySelector(`[data-k="${key}"]`);
    if (row) row.focus({ preventScroll: true });
  }

  // ---------------------------------------------------------------- listening
  function silence() { if (player) { player.pause(); player.removeAttribute("src"); player.load(); } playing = null; }
  function listen(key) {
    if (playing === key) { silence(); render(); return; }
    if (!player) { player = new Audio(); player.onended = () => { playing = null; render(); }; }
    if (typeof AudioLib !== "undefined" && AudioLib.playingId()) AudioLib.toggle(AudioLib.playingId());
    playing = key;
    player.src = "/api/music/file?key=" + key;
    player.play().catch(e => { if (playing === key) { playing = null; render(); if (e.name !== "AbortError") toast(e.message, true); } });
    render();
  }

  // ---------------------------------------------------------------- import
  async function run(insert) {
    if (busy || !picked.size) return;
    busy = true; render();
    try {
      const r = await post("/api/music/import", { keys: [...picked.keys()] });
      await AudioLib.reloadLib(); App.libsChanged();
      if (r.errors.length) toast(t("mu.failed", { n: r.errors.length, name: r.errors[0].name, error: r.errors[0].error }), true);
      if (r.items.length) {
        $("m_music").hidden = true;
        if (insert) {                               // the first at the playhead, the others behind it
          let first = null;
          for (const it of r.items) { const res = await Editor.send({ type: "audio", id: it.id }, { mode: first ? "end" : "playhead" }); first = first || res; }
          if (first) Editor.reveal(first);                  // show where the songs begin, not where the last one landed
        } else toast(t("mu.done", { n: r.items.length }));
      }
    } catch (e) { toast(e.message, true); }
    busy = false; picked.clear();
    if (!$("m_music").hidden) load(true, true);
  }

  return { init, open };
})();
