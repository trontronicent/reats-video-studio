/* Compare: pick 2-4 library videos (tray above the detail view), play them side by side in sync, see which settings differ. */
const Compare = (() => {
  const { $, esc, fmt } = App;
  const MAX = 16;
  let ids = [], audioId = null, tick = null;
  // settings that never explain a visual difference (server, naming, form state)
  const SKIP = new Set(["port", "server_args", "ram_guard", "timeout", "idle_stop_min", "prefix", "seed_random", "count", "length_mode", "frames_in", "seconds", "proc",
    "enh_seed_follow", "container", "src_rel", "src_frames", "new_frames", "enh_seed_used", "te_device"]);
  const item = id => App.getLib().find(i => i.id === id);
  const has = id => ids.includes(id);

  function toggle(id) {
    if (has(id)) ids = ids.filter(x => x !== id);
    else if (ids.length >= MAX) { App.toast(t("cmp.max", { n: MAX }), true); return; }
    else ids.push(id);
    renderTray(); Create.rated(id);
  }
  function renderTray() {
    ids = ids.filter(item);                               // removed from the library meanwhile
    const box = $("cmptray"); if (!ids.length) { box.innerHTML = ""; return; }
    box.innerHTML = `<div class="vctray"><span class="lbl">${t("cmp.tray")}</span>${ids.map(id => { const i = item(id);
      return `<span class="vcchip" data-id="${id}"><i style="${i.thumb ? `background-image:url(/thumb/${id}.jpg)` : ""}"></i>#${esc(i.seed)}<button class="icon sm" data-x="${id}" title="${esc(t("meta.cmp_drop_tip"))}">✕</button></span>`; }).join("")}
      <span class="grow"></span><button class="btn sm ghost" id="vc_clear" title="${esc(t("meta.cmp_clear_tip"))}">${t("cmp.clear")}</button><button class="btn sm pri" id="vc_open" title="${esc(t("meta.cmp_open_tip"))}" ${ids.length < 2 ? "disabled" : ""}>${t("cmp.open", { n: ids.length })}</button></div>`;
    box.querySelectorAll(".vcchip").forEach(c => c.onclick = e => { if (e.target.dataset.x) { toggle(e.target.dataset.x); return; } App.select(c.dataset.id, true); });
    $("vc_clear").onclick = () => { const old = ids; ids = []; renderTray(); old.forEach(Create.rated); };
    $("vc_open").onclick = () => open();
  }

  /* ------------------------------------------------ modal: synced players + settings diff */
  // every cell holds two players of the same file: while one runs, the other waits on frame 0 and takes over at the loop point
  const vids = () => [...$("vc_grid").querySelectorAll("video.active")];
  const allVids = () => [...$("vc_grid").querySelectorAll("video")];
  const looping = () => $("vc_loop").checked;
  const lead = () => vids().reduce((a, v) => (!a || (v.duration || 0) > (a.duration || 0) ? v : a), null);   // the longest video is the timeline
  function open(list) {
    if (list) ids = list.slice(0, MAX);
    if (ids.length < 2) return;
    renderTray();
    const its = ids.map(item), portrait = its.every(i => i.h > i.w), n = its.length;
    const cols = portrait ? Math.min(n, 4) : Math.min(n, 3), rows = Math.ceil(n / cols);
    audioId = its.some(i => i.id === audioId) ? audioId : its[0].id;
    const grid = $("vc_grid");
    grid.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`; grid.style.setProperty("--vch", rows > 1 ? "30vh" : "56vh");
    grid.innerHTML = its.map((i, k) => `<div class="vccell" data-id="${i.id}">
      <div class="vcstage">${["active", "standby"].map(c => `<video class="${c}" playsinline preload="auto" muted src="/out/${i.file.split("/").map(encodeURIComponent).join("/")}"></video>`).join("")}</div>
      <div class="vcbar"><b>${String.fromCharCode(65 + k)}</b><span class="kv">#${esc(i.seed)} · ${fmt(i.sec, 1)} s · ${fmt(i.wall_s, 0)} s ${t("cmp.runtime")}</span><span class="grow"></span>
        <button class="btn sm ghost vc_snd" title="${esc(t("cmp.sound"))}">${Icon(i.id === audioId ? "sound" : "mute")}</button>
        <button class="btn sm rk vc_keep" title="${esc(t("meta.cmp_keep_tip"))}">★</button><button class="btn sm rr vc_rej" title="${esc(t("meta.cmp_rej_tip"))}">✕</button><button class="btn sm vc_go" title="${esc(t("meta.cmp_show_tip"))}">${t("cmp.show")}</button></div></div>`).join("");
    grid.querySelectorAll(".vccell").forEach(c => {
      const id = c.dataset.id;
      c.querySelector(".vc_snd").onclick = () => { audioId = id; grid.querySelectorAll(".vccell").forEach(x => x.querySelector(".vc_snd").innerHTML = Icon(x.dataset.id === id ? "sound" : "mute")); startSound(); };
      c.querySelector(".vc_keep").onclick = () => { const i = item(id); App.rate(id, i.rating === 1 ? 0 : 1); };
      c.querySelector(".vc_rej").onclick = () => { const i = item(id); App.rate(id, i.rating === -1 ? 0 : -1); };
      c.querySelector(".vc_go").onclick = () => { $("m_cmp").hidden = true; App.select(id, true); };
      c.querySelectorAll("video").forEach(v => { v.onclick = playPause; v.onended = onEnded; v.onloadedmetadata = syncUi; });
    });
    stopSound();
    rated(); renderDiff(its);
    $("m_cmp").hidden = false; syncUi();
    clearInterval(tick); tick = setInterval(follow, 200);
  }
  function close() { clearInterval(tick); tick = null; cancelAnimationFrame(raf); stopSound(); sounds.clear(); for (const v of allVids()) { v.pause(); v.removeAttribute("src"); v.load(); } $("vc_grid").innerHTML = ""; }
  const playing = () => vids().some(v => !v.paused && !v.ended);
  function playPause() {
    if (playing()) { vids().forEach(v => v.pause()); stopSound(); }
    else { const L = lead(); if (L && L.ended) seek(0); vids().forEach(v => { if (v.currentTime < (v.duration || 0) - 0.05) v.play().catch(() => { }); }); startSound(); watch(); }
    syncUi();
  }
  function seek(sec) { for (const v of vids()) v.currentTime = Math.min(sec, Math.max(0, (v.duration || 0) - 0.04)); if (playing()) startSound(); syncUi(); }
  function step(frames) {
    vids().forEach(v => v.pause()); stopSound();
    const L = lead(), fps = (item(ids[0]) || {}).fps || 24; if (L) seek(Math.max(0, L.currentTime + frames / fps));
  }
  function onEnded(e) {
    if (!e.target.classList.contains("active")) return;
    if (vids().some(v => !v.ended && !v.paused)) return;                 // a longer one is still running
    if (looping()) wrap(); else stopSound();
    syncUi();
  }
  /** loop point: the waiting players start, the finished ones go back to frame 0 and wait for the next pass */
  function wrap() {
    for (const stage of $("vc_grid").querySelectorAll(".vcstage")) {
      const a = stage.querySelector("video.active"), b = stage.querySelector("video.standby");
      if (b.readyState < 2 || b.seeking) { a.currentTime = 0; a.play().catch(() => { }); continue; }
      b.muted = a.muted; b.play().catch(() => { });
      a.className = "standby"; b.className = "active";
      a.muted = true; a.pause(); a.currentTime = 0;
    }
    watch();
  }
  let raf = 0;
  function watch() {
    cancelAnimationFrame(raf);
    const step = () => {
      const L = lead(); if (!L || $("m_cmp").hidden || !playing()) return;
      if (looping() && L.duration > 0.2 && L.currentTime >= L.duration - 0.04) { wrap(); return; }
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  }
  /* sound while looping: one WebAudio buffer as long as the longest video, looped without a break; the pictures follow it */
  const sounds = new Map();           // url -> Promise<AudioBuffer|null>
  let ac = null, src = null, srcAt = 0, srcLen = 0, ticket = 0;
  /** which element is audible when WebAudio is not in charge (loop off, or the file cannot be decoded) */
  function applyMute() {
    for (const c of $("vc_grid").querySelectorAll(".vccell")) { c.querySelector("video.active").muted = !!src || c.dataset.id !== audioId; c.querySelector("video.standby").muted = true; }
  }
  function stopSound() {
    ticket++;
    if (src) { try { src.stop(); src.disconnect(); } catch (e) { } src = null; }
    applyMute();
  }
  async function startSound() {
    stopSound();
    const mine = ticket, cell = $("vc_grid").querySelector(`.vccell[data-id="${audioId}"]`), L = lead();
    if (!cell || !L || !looping()) return;
    if (!ac) ac = new (window.AudioContext || window.webkitAudioContext)();
    const url = cell.querySelector("video").getAttribute("src");
    if (!sounds.has(url)) sounds.set(url, fetch(url).then(r => r.arrayBuffer()).then(b => ac.decodeAudioData(b)).catch(() => null));
    const b = await sounds.get(url);
    if (ac.state === "suspended") await ac.resume();
    const now = lead();
    if (mine !== ticket || !b || !now || !now.duration || !playing()) return;
    const len = Math.max(1, Math.round(now.duration * b.sampleRate)), buf = ac.createBuffer(b.numberOfChannels, len, b.sampleRate);
    for (let ch = 0; ch < b.numberOfChannels; ch++) buf.getChannelData(ch).set(b.getChannelData(ch).subarray(0, len));      // a shorter clip is followed by silence
    src = ac.createBufferSource(); src.buffer = buf; src.loop = true; src.connect(ac.destination);
    const off = now.currentTime % buf.duration;
    src.start(0, off); srcAt = ac.currentTime - off; srcLen = buf.duration;
    applyMute();
  }
  // keep the others on the timeline of the longest video (each element decodes on its own and drifts apart)
  function follow() {
    const L = lead(); if (!L) return;
    if (src && !L.paused && !L.seeking) {                              // pull the picture to the sound, never the other way round
      const at = (ac.currentTime - srcAt) % srcLen;
      if (at > 0.15 && at < srcLen - 0.15 && L.currentTime > 0.15 && L.currentTime < srcLen - 0.15 && Math.abs(at - L.currentTime) > 0.08) L.currentTime = at;
    }
    if (!L.paused) for (const v of vids()) if (v !== L && !v.paused && L.currentTime < (v.duration || 0) - 0.05 && Math.abs(v.currentTime - L.currentTime) > 0.08) v.currentTime = L.currentTime;
    syncUi();
  }
  function syncUi() {
    const L = lead(); if (!L) return;
    const d = L.duration || 0, s = $("vc_seek");
    if (document.activeElement !== s) s.value = d ? L.currentTime / d * 1000 : 0;
    $("vc_time").textContent = `${fmt(L.currentTime, 2)} / ${fmt(d, 2)} s`;
    $("vc_play").textContent = playing() ? "❚❚" : "▶";
  }
  function rated() {
    if ($("m_cmp").hidden && !$("vc_grid").children.length) return;
    $("vc_grid").querySelectorAll(".vccell").forEach(c => { const i = item(c.dataset.id) || {};
      c.querySelector(".vc_keep").classList.toggle("on", i.rating === 1); c.querySelector(".vc_rej").classList.toggle("on", i.rating === -1); c.classList.toggle("rej", i.rating === -1); });
  }
  function renderDiff(its) {
    const val = (i, k) => k === "enh_seed" ? (i.params.enhance ? i.enh_seed ?? "" : "") : i.params[k];
    const show = v => v === true ? t("common.yes") : v === false ? t("common.no") : v === "" || v == null ? "–" : typeof v === "object" ? JSON.stringify(v) : String(v);
    const keys = [...new Set(its.flatMap(i => Object.keys(i.params)).concat("enh_seed"))].filter(k => !SKIP.has(k));
    const rows = keys.filter(k => new Set(its.map(i => show(val(i, k)))).size > 1);
    rows.sort((a, b) => (a === "seed" ? -1 : b === "seed" ? 1 : 0));
    const head = `<tr><th></th>${its.map((_, k) => `<th>${String.fromCharCode(65 + k)}</th>`).join("")}</tr>`;
    const body = rows.map(k => `<tr><td>${esc(k)}</td>${its.map(i => `<td title="${esc(show(val(i, k)))}">${esc(show(val(i, k)).slice(0, 120))}</td>`).join("")}</tr>`).join("");
    $("vc_diff").innerHTML = `<div class="lbl">${t("cmp.diff")}</div>` + (rows.length ? `<div class="scroll"><table class="vctbl">${head}${body}</table></div>` : `<div class="hint">${t("cmp.no_diff")}</div>`)
      + (rows.length === 1 && rows[0] === "seed" ? `<div class="hint">${t("cmp.only_seed")}</div>` : "");
  }
  function onKey(e) {
    if ($("m_cmp").hidden || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && e.target.id !== "vc_seek") return false;
    const act = { " ": playPause, ",": () => step(-1), ".": () => step(1), ArrowLeft: () => step(-1), ArrowRight: () => step(1), Home: () => seek(0) }[e.key];
    if (!act) return false;
    e.preventDefault(); act(); return true;
  }

  function init() {
    $("vc_play").onclick = playPause;
    $("vc_loop").onchange = () => { if (playing()) { startSound(); watch(); } else stopSound(); };
    $("vc_seek").oninput = e => { const L = lead(); if (L && L.duration) seek(e.target.value / 1000 * L.duration); };
    $("vc_prev").onclick = () => step(-1); $("vc_next").onclick = () => step(1);
    if ($("vc_keys_btn")) $("vc_keys_btn").onclick = () => App.showKeys("compare");
    // the modal is closed by the shared close button / backdrop / Esc, which only set [hidden]: stop the players then
    new MutationObserver(() => { if ($("m_cmp").hidden && tick) close(); }).observe($("m_cmp"), { attributes: true, attributeFilter: ["hidden"] });
    document.addEventListener("keydown", e => { if (onKey(e)) e.stopImmediatePropagation(); }, true);
  }
  return { init, toggle, has, open, rated: () => { rated(); renderTray(); }, libChanged: renderTray, ids: () => ids.slice() };
})();
