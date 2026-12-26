/* Audio Library: items, waveform peaks, one shared <audio> player, detail modal, raw uploads, imports. */
const AudioLib = (() => {
  const { $, get, post, toast, esc, fmt } = App;
  const EXT_RE = /\.(wav|mp3|flac|ogg|m4a|aac|opus)$/i;
  const SRC_KEY = { upload: "ml.src_up", generated: "ml.src_gen", extracted: "ml.src_extracted", loop: "ml.src_loop", draft_import: "ml.src_draft" };
  const PEAK_N = 2000;
  let lib = [], libRev = -1, loading = null;
  const peakCache = new Map();          // "id|file" -> Promise<Int8Array>
  const queue = []; let running = 0;
  let player = null, holder = null, playingId = null, detailId = null, raf = 0;

  const byId = id => lib.find(x => x.id === id);
  const fileUrl = it => "/audlib/" + encodeURIComponent(it.file);
  const isAudioFile = f => /^audio\//i.test(f.type || "") || EXT_RE.test(f.name || "");
  const srcLabel = s => t(SRC_KEY[s] || "ml.src_up");
  const catColor = it => {
    const c = (typeof Images !== "undefined" && Images.getCats ? Images.getCats() : []).find(x => x.id === it.category);
    return (c && c.color) || App.css("--acc") || "#f59e3d";
  };
  const durTxt = s => { s = Math.max(0, +s || 0); const m = Math.floor(s / 60); return m ? `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}` : `${fmt(s, 1)} s`; };

  async function loadLib() {
    if (loading) return loading;
    loading = (async () => {
      try {
        const j = await get("/api/audio_lib/library");
        lib = j.items || []; libRev = j.rev;
        if (typeof MediaLib !== "undefined") MediaLib.render();
        App.libsChanged();
        if (typeof Lineage !== "undefined") Lineage.invalidate();
      } catch (e) { } finally { loading = null; }
    })();
    return loading;
  }

  /* ------------------------------------------------ peaks (binary int8 min/max pairs, limited concurrency) */
  function pump() {
    while (running < 3 && queue.length) {
      const job = queue.shift(); running++;
      fetch(`/api/audio/peaks?id=${encodeURIComponent(job.id)}&n=${PEAK_N}${job.kind ? "&kind=" + job.kind : ""}`)
        .then(r => r.ok ? r.arrayBuffer() : r.json().then(j => { throw new Error(I18N.msg({ key: j.key, params: j.params, error: j.error || "HTTP " + r.status })); }))
        .then(b => job.res(new Int8Array(b)), job.rej)
        .finally(() => { running--; pump(); });
    }
  }
  function peaksFor(id, kind) {
    const it = kind ? null : byId(id);
    const key = `${kind || "a"}|${id}|${it ? it.file : ""}`;
    if (!peakCache.has(key)) {
      const p = new Promise((res, rej) => { queue.push({ id, kind, res, rej }); pump(); });
      p.catch(() => peakCache.delete(key));
      peakCache.set(key, p);
    }
    return peakCache.get(key);
  }

  function drawWave(cv, pk, color, progress) {
    if (!cv || !cv.isConnected) return;
    const dpr = window.devicePixelRatio || 1, w = Math.max(10, cv.clientWidth), h = Math.max(10, cv.clientHeight);
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
    const g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const n = pk ? pk.length >> 1 : 0, mid = h / 2;
    g.fillStyle = "rgba(255,255,255,.08)"; g.fillRect(0, mid, w, 1);
    if (!n) return;
    const px = progress >= 0 ? progress * w : -1;
    for (let x = 0; x < w; x++) {
      const a = Math.floor(x / w * n), b = Math.max(a + 1, Math.floor((x + 1) / w * n));
      let lo = 127, hi = -127;
      for (let i = a; i < b && i < n; i++) { if (pk[2 * i] < lo) lo = pk[2 * i]; if (pk[2 * i + 1] > hi) hi = pk[2 * i + 1]; }
      const y0 = mid - (hi / 127) * mid * 0.95, y1 = mid - (lo / 127) * mid * 0.95;
      g.fillStyle = px >= 0 && x <= px ? "#fff" : color;
      g.fillRect(x, y0, 1, Math.max(1, y1 - y0));
    }
    if (px >= 0) { g.fillStyle = "#fff"; g.fillRect(px, 0, 1, h); }
  }

  function paint(root, kind) {
    (root || document).querySelectorAll("canvas.aud-wave[data-id]").forEach(cv => {
      const id = cv.dataset.id, it = kind ? null : byId(id);
      if (!kind && !it) return;
      const color = kind ? App.css("--acc") || "#f59e3d" : catColor(it);
      peaksFor(id, kind).then(pk => { cv._pk = pk; drawWave(cv, pk, color, id === playingId && player ? progressOf() : -1); }).catch(() => { cv.classList.add("err"); });
    });
  }

  /* ------------------------------------------------ shared player */
  function ensurePlayer() {
    if (player) return player;
    holder = document.createElement("div"); holder.hidden = true; document.body.appendChild(holder);
    player = document.createElement("audio"); player.preload = "metadata"; holder.appendChild(player);
    const sync = () => {
      document.querySelectorAll(".ml_play[data-id], .li-play[data-id]").forEach(b => {
        const on = b.dataset.id === playingId && !player.paused;
        b.textContent = on ? "⏸" : "▶"; b.classList.toggle("on", on);
        b.title = t(on ? "aud.pause" : "aud.play");
      });
      if (!player.paused && !raf) tick();
    };
    ["play", "pause", "ended", "emptied"].forEach(ev => player.addEventListener(ev, sync));
    player.addEventListener("seeked", redrawProgress);
    return player;
  }
  const progressOf = () => player && player.duration ? player.currentTime / player.duration : 0;
  function redrawProgress() {
    document.querySelectorAll("canvas.aud-wave[data-id]").forEach(cv => {
      if (!cv._pk || cv.dataset.kind) return;
      const it = byId(cv.dataset.id); if (!it) return;
      drawWave(cv, cv._pk, catColor(it), cv.dataset.id === playingId ? progressOf() : -1);
    });
  }
  function tick() {
    raf = 0;
    if (!player || player.paused) { redrawProgress(); return; }
    redrawProgress();
    raf = requestAnimationFrame(() => setTimeout(tick, 60));
  }
  function load(id) {
    const it = byId(id); if (!it) return null;
    const p = ensurePlayer();
    if (playingId !== id) { p.src = fileUrl(it); playingId = id; }
    return p;
  }
  function toggle(id) {
    const p = load(id); if (!p) return;
    if (p.paused) p.play().catch(e => toast(e.message, true)); else p.pause();
  }
  function seek(id, frac) {
    const p = load(id); if (!p) return;
    const go = () => { if (p.duration) p.currentTime = Math.max(0, Math.min(1, frac)) * p.duration; p.play().catch(() => { }); };
    if (p.readyState >= 1) go(); else p.addEventListener("loadedmetadata", go, { once: true });
  }
  function stop() { if (player) { player.pause(); } }

  /* ------------------------------------------------ detail modal */
  function openDetail(id) {
    const it = byId(id); if (!it) return;
    detailId = id;
    const m = $("m_aud_detail"), body = $("amd_body");
    $("amd_title").textContent = it.name || it.file;
    const cs = typeof Images !== "undefined" && Images.getCats ? Images.getCats() : [];
    const catOpts = `<option value="">${esc(t("ml.cat_none"))}</option>`
      + cs.map(c => `<option value="${esc(c.id)}" ${it.category === c.id ? "selected" : ""}>${esc(Images.catName(c))}</option>`).join("");
    const vid = it.origin && it.origin.video_id ? (App.getLib() || []).find(v => v.id === it.origin.video_id) : null;
    body.innerHTML = `<div class="aud-detail">
      <div class="aud-bigwave"><canvas class="aud-wave" data-id="${esc(it.id)}" title="${esc(t("aud.seek_tip"))}"></canvas></div>
      <div id="amd_player" class="aud-player-slot"></div>
      <div class="imddetails">
        <div style="display:flex;flex-direction:column;gap:8px">
          <label class="f">${esc(t("img.name_lbl"))}</label>
          <input type="text" id="amd_name" title="${esc(t("meta.name_tip"))}" value="${esc(it.name || "")}">
          <div class="r2">
            <div><label class="f">${esc(t("img.category_lbl"))}</label><select id="amd_cat" title="${esc(t("meta.cat_tip"))}">${catOpts}</select></div>
            <div><label class="f">${esc(t("img.tags_lbl"))}</label><input type="text" id="amd_tags" title="${esc(t("meta.tags_tip"))}" value="${esc((it.tags || []).join(", "))}" placeholder="tag1, tag2"></div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap">
            <button class="btn sm pri" id="amd_save" title="${esc(t("meta.save_tip"))}">${esc(t("img.save_meta"))}</button>
            <button class="btn sm rk${it.rating === 1 ? " on" : ""}" id="amd_fav" title="${esc(t("tip.detail.keep"))}">★ ${esc(t("detail.keep"))}</button>
            <button class="btn sm" id="amd_bpm" title="${esc(t("act.analyze_tip"))}">${esc(t("aud.analyze"))}</button>
            <a class="btn sm" href="${fileUrl(it)}" download="${esc((it.name || "audio") + it.file.slice(it.file.lastIndexOf(".")))}" title="${esc(t("meta.download_tip"))}">${esc(t("detail.download"))}</a>
            <button class="btn sm ghost danger" id="amd_del" title="${esc(t("tip.detail.remove"))}" style="color:var(--err)">${esc(t("detail.remove"))}</button>
          </div>
        </div>
        <dl class="props">
          <dt>${esc(t("aud.lbl_length"))}</dt><dd>${durTxt(it.duration)} · ${fmt(it.duration, 2)} s</dd>
          <dt>BPM</dt><dd id="amd_bpm_v">${esc(bpmSummary(it))}</dd>
          <dt>${esc(t("aud.lbl_format"))}</dt><dd>${esc((it.codec || "").toUpperCase())} · ${fmt((it.sample_rate || 0) / 1000, 1)}&nbsp;kHz · ${it.channels === 1 ? "Mono" : it.channels === 2 ? "Stereo" : (it.channels || "?") + " ch"}${it.size ? ` · ${fmt(it.size / 1048576, 1)}&nbsp;MB` : ""}</dd>
          <dt>${esc(t("ml.lbl_src"))}</dt><dd>${esc(srcLabel(it.source))}${vid ? ` · <a href="#" id="amd_vid">${esc(t("aud.from_video", { title: vid.title || vid.id }))}</a>` : ""}</dd>
        </dl>
      </div>
    </div>
    <div class="lin-card" data-lin-card="audio:${esc(it.id)}" data-lin-reveal="1"></div>`;
    m.dataset.item = "audio:" + it.id;
    m.hidden = false;
    Lineage.fill(body);
    const p = ensurePlayer();
    if (playingId !== id) { p.pause(); load(id); }
    p.controls = true;
    $("amd_player").appendChild(p);
    const cv = body.querySelector("canvas.aud-wave");
    paint(body);
    cv.onclick = e => { const r = cv.getBoundingClientRect(); seek(id, (e.clientX - r.left) / r.width); };

    $("amd_save").onclick = async () => {
      try {
        await post("/api/audio_lib/update", { id, name: $("amd_name").value.trim(), category: $("amd_cat").value, tags: $("amd_tags").value });
        await loadLib(); toast(t("aud.saved")); m.hidden = true;
      } catch (e) { toast(e.message, true); }
    };
    $("amd_fav").onclick = async () => { await setFav(id); openDetail(id); };
    $("amd_bpm").onclick = async () => {
      const b = $("amd_bpm"); b.disabled = true; b.textContent = t("aud.analyzing");
      try {
        const r = await post("/api/audio_lib/analyze", { id, force: true });
        await loadLib();
        if (detailId === id && !m.hidden) $("amd_bpm_v").textContent = bpmSummary(r.item);
      } catch (e) { toast(e.message, true); }
      finally { if (b.isConnected) { b.disabled = false; b.textContent = t("aud.analyze"); } }
    };
    $("amd_del").onclick = async () => {
      if (!(await App.confirm(t("aud.confirm_delete") + await Lineage.usedNote(["audio:" + id]), t("detail.remove"), t("detail.remove")))) return;
      try { await removeMany([id]); m.hidden = true; } catch (e) { toast(e.message, true); }
    };
    const vl = $("amd_vid");
    if (vl) vl.onclick = e => { e.preventDefault(); m.hidden = true; if (typeof MediaLib !== "undefined") MediaLib.openVideoDetail(vid.id); };
  }
  function bpmSummary(it) {
    if (!it || !it.bpm) return "-";
    const parts = [fmt(it.bpm, 1)];
    if (it.grid && it.grid.anchors && it.grid.anchors.length) {
      const n = it.grid.anchors.length;
      parts.push(n <= 2 ? t("gv.const") : t("gv.var_anchors", { n }));
    } else if (it.beats) parts.push(`${it.beats} ${t("aud.beats")}`);
    return parts.join(" · ");
  }
  function closeDetail() {
    detailId = null;
    if (!player) return;
    player.pause(); player.controls = false; holder.appendChild(player);
  }

  /* ------------------------------------------------ actions */
  async function setFav(id) {
    const it = byId(id); if (!it) return;
    try { await post("/api/audio_lib/update", { id, rating: it.rating === 1 ? 0 : 1 }); await loadLib(); } catch (e) { toast(e.message, true); }
  }
  async function removeMany(ids) {
    if (!ids.length) return;
    if (playingId && ids.includes(playingId) && player) { player.pause(); player.removeAttribute("src"); player.load(); playingId = null; }
    await post("/api/audio_lib/bulk", { action: "delete", ids });
    await loadLib();
  }
  async function reanalyzeMany(ids, onProgress) {
    const list = (ids || []).filter(id => byId(id));
    if (!list.length) return { ok: 0, failed: 0 };
    let ok = 0, failed = 0;
    for (let i = 0; i < list.length; i++) {
      if (onProgress) onProgress(i + 1, list.length);
      try {
        await post("/api/audio_lib/analyze", { id: list[i], force: true });
        ok++;
      } catch (e) { failed++; }
    }
    await loadLib();
    return { ok, failed };
  }
  async function uploadFiles(files, category) {
    const arr = Array.from(files || []).filter(isAudioFile);
    let ok = 0;
    for (const f of arr) {
      try {
        const big = App.uploadTooBig(f, "audio"); if (big) throw new Error(big);
        const r = await fetch(`/api/audio_lib/upload?name=${encodeURIComponent(f.name)}${category ? "&category=" + encodeURIComponent(category) : ""}`,
          { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(I18N.msg({ key: j.key, params: j.params, error: j.error || "HTTP " + r.status }));
        ok++;
      } catch (e) { toast(t("c.upload_failed", { m: `${f.name}: ${e.message}` }), true); }
    }
    if (ok) { await loadLib(); toast(t("aud.uploaded_n", { n: ok })); }
    return ok;
  }
  async function importDrafts() {
    try {
      const r = await post("/api/audio_lib/import_drafts", {});
      await loadLib();
      toast(t("aud.import_done", { added: r.added, skipped: r.skipped }) + (r.failed ? ` · ⚠ ${r.failed}` : ""), !!r.failed);
    } catch (e) { toast(e.message, true); }
  }
  async function extractFromVideo(videoId) {
    try {
      const r = await post("/api/audio_lib/extract", { video_id: videoId });
      await loadLib(); toast(t("aud.extracted", { name: r.item.name }));
      return r.item;
    } catch (e) { toast(e.message, true); return null; }
  }
  async function saveLoop(file, start, length, bpm, name) {
    try {
      const r = await post("/api/audio_lib/save_loop", { file, start, length, bpm: bpm || null, name: name || "" });
      await loadLib(); toast(t("a2v.loop_saved", { name: r.item.name }));
      return r.item;
    } catch (e) { toast(e.message, true); return null; }
  }

  function init() {
    const m = $("m_aud_detail");
    if (m) new MutationObserver(() => { if (m.hidden) closeDetail(); }).observe(m, { attributes: true, attributeFilter: ["hidden"] });
    window.addEventListener("resize", () => { clearTimeout(init._rt); init._rt = setTimeout(redrawProgress, 150); });
  }

  return {
    init, reloadLib: loadLib, checkRev: r => { if (r != null && r !== libRev) loadLib(); }, getLib: () => lib, byId,
    fileUrl, isAudioFile, srcLabel, durTxt, paint, toggle, stop, openDetail, setFav, removeMany, reanalyzeMany, uploadFiles,
    importDrafts, extractFromVideo, saveLoop, playingId: () => (player && !player.paused ? playingId : null),
  };
})();
