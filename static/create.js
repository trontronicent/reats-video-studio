/* Create tab: prompt form with every LTX option, autosaved drafts, image fitting, job queue progress, library detail view. */
const Create = (() => {
  const { $, get, post, toast, esc, fmt, ago, drawChart, MODE, imgUrl, words } = App;
  const LS = "vs_create_v2";
  // [config key, element id, kind]  kind: s = string/select, n = number, b = checkbox
  const FS = [
    ["prompt", "c_prompt", "s"], ["negative", "c_negative", "s"], ["enhance", "c_enhance", "b"],
    ["enh_max_len", "c_enh_max_len", "n"], ["enh_temp", "c_enh_temp", "n"], ["enh_top_k", "c_enh_top_k", "n"], ["enh_top_p", "c_enh_top_p", "n"],
    ["enh_min_p", "c_enh_min_p", "n"], ["enh_rep", "c_enh_rep", "n"], ["enh_thinking", "c_enh_thinking", "b"], ["enh_seed_follow", "c_enh_seed_follow", "b"], ["enh_seed", "c_enh_seed", "n"],
    ["width", "c_width", "n"], ["height", "c_height", "n"], ["seconds", "c_seconds", "n"], ["frames_in", "c_frames_in", "n"], ["fps", "c_fps", "n"], ["audio", "c_audio", "b"],
    ["seed", "c_seed", "n"], ["seed_random", "c_seed_random", "b"], ["count", "c_count", "n"],
    ["sampler", "c_sampler", "s"], ["cfg", "c_cfg", "n"], ["sigmas", "c_sigmas", "s"],
    ["upscale", "c_upscale", "b"], ["up_sigmas", "c_up_sigmas", "s"], ["up_strength", "c_up_strength", "n"], ["upscale_model", "c_upscale_model", "s"],
    ["img_compression", "c_img_compression", "n"], ["strength_start", "c_strength_start", "n"], ["strength_end", "c_strength_end", "n"],
    ["audio_start", "c_aud_start", "n"], ["audio_end", "c_aud_end", "n"], ["audio_strength", "c_aud_strength", "n"], ["audio_match_dur", "c_aud_match_tg", "b"],
    ["tile_size", "c_tile_size", "n"], ["overlap", "c_overlap", "n"], ["temporal_size", "c_temporal_size", "n"], ["temporal_overlap", "c_temporal_overlap", "n"],
    ["checkpoint", "c_checkpoint", "s"], ["text_encoder", "c_text_encoder", "s"], ["te_device", "c_te_device", "s"],
    ["lora1", "c_lora1", "s"], ["lora1_strength", "c_lora1_strength", "n"], ["lora2", "c_lora2", "s"], ["lora2_strength", "c_lora2_strength", "n"],
    ["container", "c_container", "s"], ["codec", "c_codec", "s"], ["crf", "c_crf", "n"], ["prefix", "c_prefix", "s"],
    ["source_video", "c_source", "s"], ["cont_overlap", "c_cont_overlap", "n"], ["strength_cont", "c_strength_cont", "n"],
    ["port", "c_port", "n"], ["server_args", "c_server_args", "s"], ["ram_guard", "c_ram_guard", "n"], ["timeout", "c_timeout", "n"], ["idle_stop_min", "c_idle_stop_min", "n"],
  ];
  const IMGS = ["start", "end"];
  let D = {}, O = {}, st = null, mode = "t2v", lenMode = "seconds", selId = null, detailSig = "", pendingSel = null, prevStatus = {}, checkTimer = null, timer = null;
  let imgs = { start: { file: "", w: 0, h: 0, fit: Fit.defaults() }, end: { file: "", w: 0, h: 0, fit: Fit.defaults() } };
  let aud = { file: "", name: "", duration: 0, sample_rate: 0 };
  let enhWish = false;                   // "improve prompt" was on when it had to be switched off for lack of Gemma
  let kfs = [];                          // extra keyframes: {image, w, h, sec, strength, fit}
  let posePanel = null;                  // OpenPose control block
  const posing = () => !!posePanel && mode !== "cont" && posePanel.get().on;
  // 2-stage upscale is not possible with continuation, a fixed end frame, extra keyframes or pose control
  const upscaleLocked = () => mode === "flf" || mode === "cont" || kfs.length > 0 || (mode === "a2v" && !!imgs.end.file) || posing();
  const sizeQ = () => $("c_upscale").checked || posing() ? 64 : 32;                // pose guide and upscale need sides divisible by 64
  const dims = {};                       // file -> {w,h} cache

  /* ------------------------------------------------ config in/out */
  function cfg() {
    const c = {
      mode, length_mode: lenMode, image_start: imgs.start.file, image_end: imgs.end.file, fit_start: imgs.start.fit, fit_end: imgs.end.fit,
      audio_file: aud.file, audio_bpm: aud.bpm || 0, keyframes: kfs.map(k => ({ image: k.image, sec: k.sec, strength: k.strength, fit: k.fit }))
    };
    if (posePanel) c.pose = posePanel.get();
    for (const [k, id, kind] of FS) { const el = $(id); if (!el) continue; c[k] = kind === "b" ? el.checked : kind === "n" ? parseFloat(el.value) : el.value; if (kind === "n" && isNaN(c[k])) c[k] = D[k]; }
    return c;
  }
  async function imgInfo(file) {
    if (!file) return null;
    if (dims[file]) return dims[file];
    try { const r = await post("/api/image/info", { file }); dims[file] = { w: r.w, h: r.h }; return dims[file]; } catch (e) { return null; }
  }
  // Older drafts and library entries used one field "overlap" for two things (continuation frames and VAE decode overlap).
  function migrate(o) {
    if (!o || "cont_overlap" in o || !("overlap" in o)) return o;
    const r = { ...o }; if (o.mode === "cont") r.cont_overlap = o.overlap; r.overlap = D.overlap; return r;
  }
  async function setCfg(o) {
    o = migrate(o);
    if ("enhance" in o) enhWish = false;
    for (const [k, id, kind] of FS) {
      if (!(k in o)) continue; const el = $(id); if (!el) continue;
      if (kind === "b") el.checked = !!o[k];
      else { if (k === "fps" && ![...el.options].some(x => x.value === String(o[k]))) el.insertAdjacentHTML("beforeend", `<option value="${esc(o[k])}">${esc(o[k])} ${t("c.untested")}</option>`); el.value = o[k]; }
    }
    if ("width" in o || "height" in o) syncFormatSelects(+$("c_width").value, +$("c_height").value);
    // a complete configuration without pose settings (older videos) means "no pose control"
    if (posePanel && ("pose" in o || ("mode" in o && "prompt" in o && "seed" in o))) posePanel.set(o.pose);
    if (o.mode) setMode(o.mode, true);
    else if (posePanel) syncUpscaleLock();
    if (o.length_mode) setLenMode(o.length_mode, true);
    for (const kind of IMGS) if ("image_" + kind in o) {
      const file = o["image_" + kind] || "", d = file ? (await imgInfo(file)) : null;
      setImg(kind, file, d, o["fit_" + kind]);
      if (file && !d) toast(t("err.image_missing", { name: file }), true);
    }
    if ("audio_file" in o) {
      const af = o.audio_file || "";
      if (af) {
        try { const info = await post("/api/audio/info", { file: af }); setAudio(af, info); if (o.audio_bpm > 0) aud.bpm = +o.audio_bpm; if (o.audio_end > (parseFloat($("c_aud_start").value) || 0)) syncAudioInputs(parseFloat($("c_aud_start").value) || 0, +o.audio_end); }
        catch (e) { setAudio("", null); toast(t("err.audio_missing", { name: af }), true); }
      } else setAudio("", null);
    }
    if ("keyframes" in o) {
      kfs = [];
      for (const k of (o.keyframes || [])) { const d = await imgInfo(k.image); kfs.push({ image: k.image, w: d ? d.w : 0, h: d ? d.h : 0, sec: k.sec, strength: k.strength, fit: { ...Fit.defaults(), ...(k.fit || {}) } }); }
      renderKf();
    }
    syncDerived();
  }

  /* ------------------------------------------------ autosaved draft (server) + local mirror */
  let rev = null, saveTimer = null, saving = false, dirty = false, failed = false;
  let dkind = "";
  function dstat(kind) {
    dkind = kind;
    const el = $("c_dstat"); el.className = "dstat " + kind;
    el.textContent = { pending: t("draft.pending"), saved: t("draft.saved"), error: t("draft.error"), stale: t("draft.stale_short"), none: "" }[kind] ?? "-";
  }
  function persist() {
    try { localStorage.setItem(LS, JSON.stringify(cfg())); } catch (e) { }
    dirty = true; dstat("pending"); clearTimeout(saveTimer); saveTimer = setTimeout(flush, 800);
  }
  async function flush(force) {
    if (saving) { clearTimeout(saveTimer); saveTimer = setTimeout(flush, 400); return; }
    saving = true; dirty = false;                       // (an edit during the request sets it again)
    try {
      const r = await post("/api/draft", { data: cfg(), base_rev: rev, force: force === true, by: LastSave.by() });
      failed = false; LastSave.forget(LastSave.mine("draft"));
      if (r.stale) { dirty = true; $("c_stale").hidden = false; dstat("stale"); } else { rev = r.rev; $("c_stale").hidden = true; dstat(dirty ? "pending" : "saved"); }
    } catch (e) { dirty = failed = true; dstat("error"); clearTimeout(saveTimer); saveTimer = setTimeout(flush, 10000); }
    saving = false;
  }
  window.addEventListener("beforeunload", e => {
    if (dirty || saving) LastSave.leave(e, LastSave.mine("draft"), "/api/draft", { data: cfg(), base_rev: rev, closing: true }, App.online() && !failed && !saving);
  });

  /* ------------------------------------------------ draft dialog: history + named drafts */
  let dtab = "history";
  async function drafts() {
    const box = $("m_dlist"); box.innerHTML = `<div class="empty">…</div>`;
    const r = await get(dtab === "history" ? "/api/draft/history" : "/api/draft/named");
    box.innerHTML = r.items.length ? r.items.map(it => `<div class="drow" data-id="${it.id}">
      <div class="dmain"><b>${esc(it.name || it.title || t("draft.no_prompt"))}</b><small>${esc(it.name ? it.title : "")}</small>
      <small>${I18N.date(it.saved)} · ${MODE[it.mode]} · ${it.w || "?"}×${it.h || "?"}${it.images ? " · " + t("draft.has_images") : ""}${it.label ? " · " + t("draft.label_" + it.label) : ""}</small></div>
      <div class="dact"><button class="btn sm pri" data-a="load">${t("draft.load")}</button>${dtab === "named" ? `<button class="btn sm" data-a="rename">${t("draft.rename")}</button>` : ""}<button class="btn sm ghost" data-a="del">✕</button></div></div>`).join("")
      : `<div class="empty">${t(dtab === "history" ? "draft.empty_history" : "draft.empty_named")}</div>`;
    box.querySelectorAll(".drow").forEach(row => row.querySelectorAll("button").forEach(b => b.onclick = async () => {
      const id = row.dataset.id, a = b.dataset.a, base = dtab === "history" ? "/api/draft/history/" : "/api/draft/named/";
      try {
        if (a === "load") {
          if (dirty) await flush(true);
          await post("/api/draft/snapshot", { data: cfg(), label: "before_load" });     // current state stays reachable in the history
          const d = await post(base + "load", { id }); await setCfg({ ...D, ...d.data }); persist(); scheduleCheck();
          $("m_drafts").hidden = true; toast(t("draft.loaded"));
        } else if (a === "del") { if ((await App.confirm(t("draft.confirm_delete"), t("detail.remove"), t("detail.remove")))) { await post(base + "delete", { id }); drafts(); } }
        else if (a === "rename") { const nm = await App.ask(t("draft.rename_prompt"), ""); if (nm) { await post(base + "rename", { id, name: nm }); drafts(); } }
      } catch (e) { toast(e.message, true); }
    }));
  }
  function openDrafts() { $("m_drafts").hidden = false; drafts(); }

  /* ------------------------------------------------ mode, length mode, images */
  function setMode(m, silent) {
    mode = m;
    document.querySelectorAll("#c_mode button").forEach(b => b.classList.toggle("on", b.dataset.mode === m));
    $("c_blk_audio").hidden = m !== "a2v";
    $("c_blk_start").hidden = m === "t2v" || m === "cont";
    $("c_blk_end").hidden = m !== "flf" && m !== "a2v";
    if ($("c_to_end_start")) $("c_to_end_start").hidden = m !== "flf" && m !== "a2v";
    $("c_blk_kf").hidden = false;
    $("c_blk_cont").hidden = m !== "cont";
    const lbl = $("c_lbl_start");
    if (lbl) { lbl.dataset.i18n = m === "a2v" ? "a2v.ref_image" : "c.start_image"; lbl.textContent = t(lbl.dataset.i18n); I18N.apply(lbl.parentElement); }
    $("c_audio_wrap").hidden = m === "a2v";
    $("c_audio_a2v_note").hidden = m !== "a2v";
    $("c_audio").disabled = m === "a2v";
    if ($("c_blk_pose")) $("c_blk_pose").hidden = m === "cont";
    syncUpscaleLock();
    if (posePanel) posePanel.sync();
    renderKf(); renderSlot();
    if (!silent) { persist(); scheduleCheck(); }
  }
  function syncUpscaleLock() {
    const locked = upscaleLocked();
    $("c_upscale").disabled = locked;
    if (locked) $("c_upscale").checked = false;
  }
  let wasPosing = false;
  function poseChanged() {
    const on = posing();
    syncUpscaleLock();
    if (on && !wasPosing) {                       // switched on: snap the size to the grid of the pose guide
      const w = snap(+$("c_width").value || 1280, 64), h = snap(+$("c_height").value || 704, 64);
      if (w !== +$("c_width").value || h !== +$("c_height").value) { $("c_width").value = w; $("c_height").value = h; syncFormatSelects(w, h); toast(t("pose.size_snapped", { w, h })); }
    }
    wasPosing = on;
    onInput(); posePanel.sync();
  }
  function setLenMode(m, silent) {
    lenMode = m;
    document.querySelectorAll("#c_lenmode button").forEach(b => b.classList.toggle("on", b.dataset.lm === m));
    $("c_len_sec").hidden = m !== "seconds"; $("c_len_frm").hidden = m !== "frames";
    if (m === "frames" && !silent) $("c_frames_in").value = 8 * Math.round((parseFloat($("c_seconds").value) || 5) * (+$("c_fps").value || 24) / 8) + 1;
    if (!silent) { persist(); scheduleCheck(); }
    syncDerived();
  }
  const target = () => ({ W: +$("c_width").value || 1280, H: +$("c_height").value || 704 });
  function fitSummary(kind) {
    const im = imgs[kind], { W, H } = target();
    $("c_fitsum_" + kind).textContent = im.file ? Fit.summary(im.fit, im.w, im.h, W, H) : "";
  }
  function setImg(kind, file, d, fit) {
    imgs[kind] = { file: file || "", w: d ? d.w : 0, h: d ? d.h : 0, fit: { ...Fit.defaults(), ...(fit || {}) } };
    $("c_pv_" + kind).style.backgroundImage = file ? `url(${imgUrl(file)})` : "";
    if (file) $("c_pv_" + kind).dataset.linFile = file; else delete $("c_pv_" + kind).dataset.linFile;
    $("c_name_" + kind).textContent = file && d ? `${d.w}×${d.h}` : "";
    $("c_fitrow_" + kind).hidden = !file;
    fitSummary(kind);
  }
  const tc = s => {
    const v = Math.max(0, +s || 0), m = Math.floor(v / 60), r = (v - m * 60).toFixed(3).padStart(6, "0");
    return `${m}:${r}`;
  };
  let audPeaks = null, audBuf = null, audPlayRaf = 0, audPlayEnd = null, audLoop = null;
  let audZoom = 1, audViewStart = 0;
  function audView(dur) {
    const d = Math.max(0.3, dur || 0.3);
    const vDur = Math.min(d, Math.max(0.5, d / Math.max(1, audZoom)));
    const vStart = Math.max(0, Math.min(d - vDur, audViewStart));
    return { vStart, vEnd: vStart + vDur, vDur };
  }
  function audSlicePeaks(vStart, vEnd, bins = 220) {
    if (!audBuf) return audPeaks;
    const ch = audBuf.getChannelData(0), sr = audBuf.sampleRate;
    const i0 = Math.max(0, Math.floor(vStart * sr)), i1 = Math.min(ch.length, Math.ceil(vEnd * sr));
    const span = Math.max(1, i1 - i0), step = Math.max(1, Math.floor(span / bins)), out = new Float32Array(bins);
    let mx = 0.001;
    for (let i = 0; i < bins; i++) {
      let p = 0; const a = i0 + Math.floor((i / bins) * span), b = Math.min(i1, a + Math.max(1, Math.ceil(span / bins)));
      const stride = Math.max(1, Math.floor((b - a) / 64));
      for (let k = a; k < b; k += stride) { const v = Math.abs(ch[k]); if (v > p) p = v; }
      out[i] = p; if (p > mx) mx = p;
    }
    for (let i = 0; i < bins; i++) out[i] /= mx;
    return out;
  }
  function setAudZoom(nextZoom, anchorSec) {
    const { dur, s, e } = audRange();
    const maxZ = Math.max(4, Math.min(64, Math.ceil(dur / 0.5)));
    const z = Math.max(1, Math.min(maxZ, nextZoom));
    const oldView = audView(dur);
    const anchor = anchorSec != null ? anchorSec : (s + e) / 2;
    const frac = oldView.vDur > 0 ? Math.max(0, Math.min(1, (anchor - oldView.vStart) / oldView.vDur)) : 0.5;
    audZoom = z;
    const newVDur = Math.min(dur, Math.max(0.5, dur / audZoom));
    audViewStart = Math.max(0, Math.min(dur - newVDur, anchor - frac * newVDur));
    drawAudioWave();
  }
  function stopLoopPreview() {
    if (!audLoop) return;
    cancelAnimationFrame(audLoop.raf);
    try { audLoop.src.stop(); } catch { }
    try { audLoop.ctx.close(); } catch { }
    audLoop = null;
    const btn = $("c_aud_loop_sel");
    if (btn) { btn.classList.remove("pri"); btn.innerHTML = `${Icon("repeat")} <span>${t("a2v.loop_sel")}</span>`; }
    drawAudioWave();
  }
  async function loadAudioPeaks(file) {
    audPeaks = null; audBuf = null;
    if (!file) return;
    try {
      const buf = await (await fetch("/aud/" + encodeURIComponent(file))).arrayBuffer();
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const dec = await ctx.decodeAudioData(buf);
      await ctx.close().catch(() => { });
      const ch = dec.getChannelData(0), bins = 220, step = Math.max(1, Math.floor(ch.length / bins)), out = new Float32Array(bins);
      let mx = 0.001;
      for (let i = 0; i < bins; i++) {
        let p = 0; const a = i * step, b = Math.min(ch.length, a + step);
        for (let k = a; k < b; k++) { const v = Math.abs(ch[k]); if (v > p) p = v; }
        out[i] = p; if (p > mx) mx = p;
      }
      for (let i = 0; i < bins; i++) out[i] /= mx;
      if (aud.file === file) { audPeaks = out; audBuf = dec; drawAudioWave(); }
    } catch { }
  }
  function audRange() {
    const dur = Math.max(0.3, aud.duration || 0.3);
    const s = Math.max(0, Math.min(dur - 0.3, parseFloat($("c_aud_start").value) || 0));
    const sec = Math.max(0.3, Math.min(20.0, parseFloat($("c_seconds").value) || 5));
    const e = Math.min(dur, s + sec);
    return { dur, s, e, len: Math.max(0.3, e - s) };
  }
  function syncAudioInputs(s, e, keepActive) {
    const dur = Math.max(0.3, aud.duration || 20);
    s = Math.max(0, Math.min(dur - 0.3, Math.round(s * 1000) / 1000));
    e = Math.max(s + 0.3, Math.min(dur, Math.min(s + 20.0, Math.round(e * 1000) / 1000)));
    const len = Math.round((e - s) * 1000) / 1000;
    if (!keepActive || document.activeElement !== $("c_aud_start")) $("c_aud_start").value = s.toFixed(3);
    if (!keepActive || document.activeElement !== $("c_aud_end")) $("c_aud_end").value = e.toFixed(3);
    $("c_seconds").value = len; $("c_seconds_r").value = len;
    const fps = +$("c_fps").value || 24;
    $("c_frames_in").value = Math.max(9, 8 * Math.max(1, Math.round(len * fps / 8)) + 1);
    if (audLoop && audLoop.src) {
      audLoop.src.loopStart = s; audLoop.src.loopEnd = e;
      audLoop.s = s; audLoop.e = e;
    }
    drawAudioWave();
  }
  function drawAudioWave() {
    const cv = $("c_aud_wave"), wrap = $("c_aud_wave_wrap"); if (!cv || !wrap || wrap.hidden) return;
    const dpr = window.devicePixelRatio || 1, W = cv.clientWidth || 320, H = 86;
    if (cv.width !== W * dpr || cv.height !== H * dpr) { cv.width = W * dpr; cv.height = H * dpr; }
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, W, H);
    const { dur, s, e, len } = audRange(), { vStart, vEnd, vDur } = audView(dur);
    const toX = sec => ((sec - vStart) / vDur) * W;
    const x0 = toX(s), x1 = toX(e);
    g.fillStyle = "rgba(245,158,11,0.16)"; g.fillRect(Math.max(0, x0), 0, Math.max(2, Math.min(W, x1) - Math.max(0, x0)), H);
    const peaks = audZoom > 1.01 && audBuf ? audSlicePeaks(vStart, vEnd, 220) : audPeaks;
    const n = peaks ? peaks.length : 120, bw = W / n;
    for (let i = 0; i < n; i++) {
      const px = i * bw, pk = peaks ? peaks[i] : 0.25, bh = Math.max(3, pk * (H - 18));
      const inSel = px + bw >= x0 && px <= x1;
      g.fillStyle = inSel ? "#f59e0b" : "rgba(255,255,255,0.22)";
      g.fillRect(px + 0.5, (H - bh) / 2, Math.max(1, bw - 1), bh);
    }
    g.fillStyle = "#f59e0b";
    if (x0 >= -2 && x0 <= W + 2) g.fillRect(x0 - 1, 0, 2, H);
    if (x1 >= -2 && x1 <= W + 2) g.fillRect(x1 - 1, 0, 2, H);
    const pl = $("c_aud_player");
    if (audLoop && dur > 0) {
      const span = Math.max(0.05, audLoop.e - audLoop.s);
      const pos = audLoop.s + ((audLoop.ctx.currentTime - audLoop.t0) % span);
      const px = toX(pos);
      if (px >= 0 && px <= W) { g.fillStyle = "#ffffff"; g.fillRect(px, 0, 1.5, H); }
    } else if (pl && !pl.paused && dur > 0) {
      const px = toX(pl.currentTime);
      if (px >= 0 && px <= W) { g.fillStyle = "#ffffff"; g.fillRect(px, 0, 1.5, H); }
    }
    const tcEl = $("c_aud_tc"), fps = +$("c_fps").value || 24;
    if (tcEl) tcEl.textContent = `${tc(s)} - ${tc(e)} · ${fmt(len, 3)} s (${Math.round(len * fps)}f @ ${fps}fps)`;
    const zl = $("c_aud_zlvl"), zf = $("c_aud_zfit"), pan = $("c_aud_pan");
    if (zl) zl.textContent = `${audZoom >= 10 ? Math.round(audZoom) : fmt(audZoom, 1).replace(/\.0$/, "")}×`;
    if (zf) zf.hidden = audZoom <= 1.05;
    if (pan) {
      const canPan = audZoom > 1.05 && dur > vDur;
      pan.hidden = !canPan;
      if (canPan && document.activeElement !== pan) pan.value = Math.round((vStart / (dur - vDur)) * 1000);
    }
  }
  const audMeta = () => { if (aud.file && aud.duration) $("c_aud_meta").textContent = `${fmt(aud.duration, 2)} s · ${Math.round((aud.sample_rate || 48000) / 1000)} kHz`; };
  function setAudio(file, info) {
    stopLoopPreview();
    audZoom = 1; audViewStart = 0;
    aud = { file: file || "", name: info?.name || file || "", duration: info?.duration || 0, sample_rate: info?.sample_rate || 0, bpm: info?.bpm ? +info.bpm : null };
    const pl = $("c_aud_player"), clr = $("c_aud_clr"), meta = $("c_aud_meta"), matchBtn = $("c_aud_match"), wrap = $("c_aud_wave_wrap");
    audLoops = []; renderLoops();
    if ($("c_aud_loops_meta")) $("c_aud_loops_meta").textContent = "";
    if ($("c_aud_loops_wrap")) $("c_aud_loops_wrap").hidden = !(file && info);
    if (file && info) {
      audMeta();
      pl.src = "/aud/" + encodeURIComponent(file);
      pl.hidden = false; clr.hidden = false; matchBtn.disabled = false; if ($("c_aud_set_dur")) $("c_aud_set_dur").disabled = false; wrap.hidden = false;
      $("c_aud_start").max = info.duration; $("c_aud_end").max = info.duration;
      const s = Math.max(0, parseFloat($("c_aud_start").value) || 0);
      $("c_aud_end").value = Math.min(info.duration, s + (parseFloat($("c_seconds").value) || 5)).toFixed(3);
      loadAudioPeaks(file); drawAudioWave();
    } else {
      meta.textContent = ""; audPeaks = null;
      pl.removeAttribute("src"); pl.load();
      pl.hidden = true; clr.hidden = true; matchBtn.disabled = true; if ($("c_aud_set_dur")) $("c_aud_set_dur").disabled = true; wrap.hidden = true;
    }
    renderSlot();
  }
  let audLoops = [];
  function renderLoops() {
    const list = $("c_aud_loops"); if (!list) return;
    const sortEl = $("c_aud_loop_sort");
    if (sortEl) sortEl.hidden = !audLoops.length;
    const sortBy = sortEl ? sortEl.value : "score";
    const sorted = [...audLoops].sort((a, b) =>
      sortBy === "length" ? (b.length - a.length || b.score - a.score)
        : sortBy === "start" ? (a.start - b.start)
          : (b.score - a.score));
    const { s: cs, len: cl } = audRange();
    list.innerHTML = "";
    sorted.forEach((lp) => {
      const row = document.createElement("div"); row.className = "aud-loop-row";
      const b = document.createElement("button");
      b.type = "button"; b.className = "aud-loop";
      if (Math.abs(lp.start - cs) < 0.002 && Math.abs(lp.length - cl) < 0.02) b.classList.add("on");
      const tags = [`${lp.bars} ${t("a2v.bars")}`, `${lp.ltx_frames}f`, `Δ${lp.drift_ms > 0 ? "+" : ""}${Math.round(lp.drift_ms)}ms`,
      lp.has_vocals ? Icon("mic") : "", lp.clean_cut ? "✂✓" : "✂⚠"].filter(Boolean).join(" · ");
      b.title = t("a2v.loop_tip", { sim: fmt(lp.similarity, 2), db: fmt(lp.rms_drift_db, 1), m: fmt(lp.musical_length, 3) });
      b.innerHTML = `<span class="sc">${Math.round(lp.score)}</span><span>${tc(lp.start)} - ${tc(lp.end)} · ${fmt(lp.length, 3)} s</span><span class="tags">${tags}</span>`;
      b.onclick = () => {
        stopLoopPreview();
        syncAudioInputs(lp.start, lp.start + lp.ltx_length);
        const { vDur } = audView(aud.duration || 1);
        if (audZoom > 1.01 && (lp.start < audViewStart || lp.end > audViewStart + vDur)) audViewStart = Math.max(0, Math.min((aud.duration || 0) - vDur, lp.start - 0.1 * vDur));
        syncDerived(); persist(); scheduleCheck(); drawAudioWave(); renderLoops();
      };
      const sv = document.createElement("button");
      sv.type = "button"; sv.className = "btn sm ghost aud-loop-save"; sv.innerHTML = Icon("save"); sv.title = t("a2v.loop_save");
      sv.onclick = async () => {
        if (typeof AudioLib === "undefined") return;
        sv.disabled = true;
        const nm = `${(aud.name || aud.file).replace(/\.[a-z0-9]+$/i, "")} · ${tc(lp.start)} · ${lp.bars} ${t("a2v.bars")}`;
        if (await AudioLib.saveLoop(aud.file, lp.start, lp.length, aud.bpm, nm)) sv.textContent = "✓";
        sv.disabled = false;
      };
      row.append(b, sv);
      list.appendChild(row);
    });
  }
  async function detectLoops() {
    if (!aud.file) return;
    const btn = $("c_aud_detect"), meta = $("c_aud_loops_meta");
    const max = Math.max(1, Math.min(20, parseFloat($("c_aud_loop_max").value) || 8));
    const topN = Math.max(1, Math.min(50, parseInt($("c_aud_loop_topn")?.value, 10) || 12));
    $("c_aud_loop_max").value = max; localStorage.setItem("vs_loop_max", max);
    if ($("c_aud_loop_topn")) { $("c_aud_loop_topn").value = topN; localStorage.setItem("vs_loop_topn", topN); }
    btn.disabled = true; meta.textContent = t("a2v.detecting");
    try {
      const r = await post("/api/audio/extract-loops", { file: aud.file, max_seconds: max, fps: +$("c_fps").value || 24, top_n: topN });
      audLoops = r.loops || [];
      if (r.bpm) { aud.bpm = +r.bpm; persist(); }
      meta.textContent = audLoops.length ? t("a2v.loops_found", { n: audLoops.length, bpm: fmt(r.bpm, 1) }) : t("a2v.loops_none", { bpm: fmt(r.bpm || 0, 1) });
      renderLoops();
    } catch (e) { meta.textContent = "⚠ " + e.message; toast(e.message, true); }
    finally { btn.disabled = false; }
  }
  function setVideoDurationFromSelection() {
    if (!aud.file || !aud.duration) return;
    const s = Math.max(0, parseFloat($("c_aud_start").value) || 0);
    const e = Math.min(aud.duration, Math.max(s + 0.3, parseFloat($("c_aud_end").value) || (s + 5)));
    const len = Math.max(0.3, Math.min(20.0, e - s));
    const fps = +$("c_fps").value || 24;
    const frames = Math.max(9, 8 * Math.max(1, Math.round(len * fps / 8)) + 1);
    const sec = Math.min(20.0, Math.max(0.3, Math.round((frames / fps) * 1000) / 1000));
    $("c_seconds").value = sec; $("c_seconds_r").value = sec;
    $("c_frames_in").value = frames;
    syncDerived(); persist(); scheduleCheck();
    toast(t("a2v.dur_set", { s: fmt(sec, 2), f: frames }));
  }
  function matchAudioDuration() {
    if (!aud.file || !aud.duration) return;
    const start = Math.max(0, parseFloat($("c_aud_start").value) || 0);
    const rem = Math.max(0.3, Math.min(20.0, aud.duration - start));
    const fps = +$("c_fps").value || 24;
    const frames = Math.max(9, 8 * Math.max(1, Math.round(rem * fps / 8)) + 1);
    const sec = Math.min(20.0, Math.max(0.3, Math.round((frames / fps) * 1000) / 1000));
    $("c_seconds").value = sec; $("c_seconds_r").value = sec;
    $("c_frames_in").value = frames;
    syncDerived(); persist(); scheduleCheck();
    toast(t("a2v.matched", { s: fmt(sec, 2), f: frames }));
  }
  async function pickAudio(f) {
    if (!f) return;
    const data = await new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(f); });
    try {
      const r = await post("/api/upload_audio", { name: f.name, data });
      setAudio(r.file, r);
      if ($("c_aud_match_tg").checked) matchAudioDuration();
      else { persist(); scheduleCheck(); }
    } catch (e) { toast(t("c.upload_failed", { m: e.message }), true); }
  }
  async function upload(kind, f, kfIndex) {
    if (!f) return null;
    const data = await new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(f); });
    try { const r = await post("/api/upload", { name: f.name, data }); dims[r.file] = { w: r.w, h: r.h }; return r; }
    catch (e) { toast(t("c.upload_failed", { m: e.message }), true); return null; }
  }
  const aspectDiff = (w, h, rot) => { const [rw, rh] = rot % 180 ? [h, w] : [w, h], { W, H } = target(); return Math.abs(rw / rh / (W / H) - 1); };
  function openFit(kind, kfIndex) {
    const holder = kind === "kf" ? kfs[kfIndex] : imgs[kind], { W, H } = target(), file = kind === "kf" ? holder.image : holder.file;
    Fit.open({ file, iw: holder.w, ih: holder.h, W, H, fit: holder.fit, title: t(kind === "start" ? "fit.title_start" : kind === "end" ? "fit.title_end" : "fit.title_kf") }, f => {
      holder.fit = f; if (kind !== "kf") fitSummary(kind); else renderKf(); persist(); scheduleCheck();
    });
  }
  async function pickImage(kind, f) {
    const r = await upload(kind, f); if (!r) return;
    setImg(kind, r.file, r, Fit.defaults()); persist(); scheduleCheck();
    if (aspectDiff(r.w, r.h, 0) > 0.02) { toast(t("fit.mismatch")); openFit(kind); }
  }
  /* ------------------------------------------------ clipboard: button (async clipboard API) and Ctrl+V */
  const OKTYPE = /^image\/(png|jpeg|webp)$/;
  async function asUploadable(blob) {            // BMP / GIF / ... from the clipboard -> PNG
    if (OKTYPE.test(blob.type)) return new File([blob], "clipboard." + (blob.type === "image/jpeg" ? "jpg" : blob.type.slice(6)), { type: blob.type });
    const bmp = await createImageBitmap(blob), c = document.createElement("canvas"); c.width = bmp.width; c.height = bmp.height;
    c.getContext("2d").drawImage(bmp, 0, 0);
    return new File([await new Promise(r => c.toBlob(r, "image/png"))], "clipboard.png", { type: "image/png" });
  }
  async function readClipboardImage() {
    const items = await navigator.clipboard.read();
    for (const it of items) { const ty = it.types.find(x => x.startsWith("image/")); if (ty) return asUploadable(await it.getType(ty)); }
    return null;
  }
  let hoverKind = null;
  const slotVisible = k => k === "kf" ? !$("c_blk_kf").hidden : !$("c_blk_" + k).hidden;
  function pasteTarget() {
    if (hoverKind && slotVisible(hoverKind)) return hoverKind;
    for (const k of IMGS) if (slotVisible(k) && !imgs[k].file) return k;
    return slotVisible("kf") && kfs.length < (O.max_keyframes || 6) ? "kf" : null;
  }
  async function pasteInto(kind, f) {
    if (!f) return toast(t("paste.none"), true);
    if (kind === "kf") await addKeyframe(f); else await pickImage(kind, f);
    toast(t("paste.done", { where: t(kind === "start" ? "c.start_image" : kind === "end" ? "c.end_image" : "kf.title") }));
  }
  async function pasteButton(kind) {
    try { await pasteInto(kind, await readClipboardImage()); }
    catch (e) { toast(t("paste.denied", { m: e.message }), true); }
  }
  function onPaste(e) {
    const it = [...(e.clipboardData ? e.clipboardData.items : [])].find(x => x.kind === "file" && x.type.startsWith("image/"));
    if (!it || $("tab-create").hidden) return;
    const kind = pasteTarget(); e.preventDefault();
    if (!kind) return toast(t("paste.no_slot"), true);
    asUploadable(it.getAsFile()).then(f => pasteInto(kind, f)).catch(err => toast(t("paste.denied", { m: err.message }), true));
  }
  function syncFormatSelects(w, h) {
    if (!w || !h) return;
    const asp = w / h, L = Math.max(w, h);
    let bestA = "", bestADiff = 1e9;
    for (const o of $("c_aspect").options) {
      const [a, b] = o.value.split(":").map(Number);
      if (!a || !b) continue;
      const d = Math.abs(Math.log(asp / (a / b)));
      if (d < bestADiff) { bestADiff = d; bestA = o.value; }
    }
    if (bestA) $("c_aspect").value = bestA;
    let bestL = "", bestLDiff = 1e9;
    for (const o of $("c_longside").options) {
      const d = Math.abs(Number(o.value) - L);
      if (d < bestLDiff) { bestLDiff = d; bestL = o.value; }
    }
    if (bestL) $("c_longside").value = bestL;
  }
  // set width/height to the image's aspect, keeping the current pixel budget
  // pct empty: keep the current pixel budget; pct set: video size = image size x pct (snapped to the model grid)
  function matchFormat(kind, pct) {
    const im = imgs[kind]; if (!im.file) return;
    const rot = im.fit.rot % 180, rw = rot ? im.h : im.w, rh = rot ? im.w : im.h, q = sizeQ();
    const P = pct ? rw * rh * (pct / 100) ** 2 : (+$("c_width").value) * (+$("c_height").value), asp = rw / rh;
    const h = Math.sqrt(P / asp), w = h * asp;
    const nw = Math.max(q, Math.round(w / q) * q), nh = Math.max(q, Math.round(h / q) * q);
    $("c_width").value = nw; $("c_height").value = nh;
    syncFormatSelects(nw, nh);
    imgs[kind].fit = { ...Fit.defaults(), mode: im.fit.mode || "fill", rot: im.fit.rot };
    fitSummary(kind); onInput(); toast(t("fit.matched", { s: nw + "×" + nh }));
  }

  /* ------------------------------------------------ continuation: source video + overlap */
  const srcInfo = {};                    // library id -> probe result
  async function probeSource(id) {
    if (!id) return null;
    if (srcInfo[id]) return srcInfo[id];
    try { srcInfo[id] = await get("/api/create/source?id=" + encodeURIComponent(id)); return srcInfo[id]; } catch (e) { return null; }
  }
  function fillSource(keep) {
    const el = $("c_source"), cur = keep != null ? keep : el.value, lib = App.getLib();
    el.innerHTML = `<option value="">${t("cont.pick")}</option>` + lib.map(i => `<option value="${esc(i.id)}">${esc((i.title || t("lib.untitled")).slice(0, 48))} · ${i.w}×${i.h} · ${fmt(i.sec, 1)} s</option>`).join("");
    if (cur && ![...el.options].some(o => o.value === cur)) el.insertAdjacentHTML("beforeend", `<option value="${esc(cur)}">${esc(cur)} ${t("c.missing")}</option>`);
    el.value = cur || "";
  }
  function fillOverlap(fps, keep) {
    const el = $("c_cont_overlap"), cur = String(keep != null ? keep : (el.value || 25));
    el.innerHTML = [9, 17, 25, 33, 49, 65].map(n => `<option value="${n}">${t("cont.overlap_opt", { n, s: fmt(n / (fps || 24), 1) })}</option>`).join("");
    el.value = cur; if (el.value !== cur) el.value = "25";
  }
  async function refreshCont(autoMatch) {
    const id = $("c_source").value, info = await probeSource(id);
    fillOverlap(info ? info.fps : 24);
    $("c_cont_meta").textContent = info ? `${info.w}×${info.h} · ${fmt(info.fps, 0)} fps · ${fmt(info.frames / info.fps, 1)} s` : "";
    if (info && autoMatch) { $("c_width").value = info.w; $("c_height").value = info.h; $("c_fps").value = Math.round(info.fps); syncFormatSelects(info.w, info.h); }
    const ov = +$("c_cont_overlap").value, fps = info ? info.fps : (+$("c_fps").value || 24), sec = parseFloat($("c_seconds").value) || 0;
    $("c_cont_info").textContent = info ? t("cont.info", { a: fmt(info.frames / fps, 1), b: fmt(sec, 1), c: fmt(info.frames / fps + sec, 1) }) : "";
    $("c_strength_cont_v").textContent = $("c_strength_cont").value;
  }

  /* ------------------------------------------------ extra keyframes */
  function kfFrameIdx(sec) {
    const fps = +$("c_fps").value || 24;
    const frames = lenMode === "frames" ? (+$("c_frames_in").value || 121) : (8 * Math.max(1, Math.round((parseFloat($("c_seconds").value) || 5) * fps / 8)) + 1);
    const minIdx = mode === "cont" ? (+$("c_cont_overlap").value || 17) : ((mode === "i2v" || mode === "flf" || (mode === "a2v" && imgs.start.file)) ? 8 : 0);
    const maxIdx = Math.max(minIdx, frames - ((mode === "flf" || (mode === "a2v" && imgs.end.file)) ? 9 : 1));
    return Math.max(minIdx, Math.min(maxIdx, 8 * Math.round((sec * fps) / 8)));
  }
  function nextKfSec() {
    const fps = +$("c_fps").value || 24, dur = parseFloat($("c_seconds").value) || 5;
    const used = new Set(kfs.map(k => kfFrameIdx(k.sec)));
    const guess = Math.round(dur * (kfs.length + 1) / (kfs.length + 2) * 100) / 100;
    if (!used.has(kfFrameIdx(guess))) return guess;
    const frames = lenMode === "frames" ? (+$("c_frames_in").value || 121) : (8 * Math.max(1, Math.round(dur * fps / 8)) + 1);
    const minIdx = mode === "cont" ? (+$("c_cont_overlap").value || 17) : ((mode === "i2v" || mode === "flf" || (mode === "a2v" && imgs.start.file)) ? 8 : 0);
    const maxIdx = Math.max(minIdx, frames - ((mode === "flf" || (mode === "a2v" && imgs.end.file)) ? 9 : 1));
    for (let idx = minIdx; idx <= maxIdx; idx += 8) {
      if (!used.has(idx)) return Math.round((idx / fps) * 100) / 100;
    }
    return guess;
  }
  async function copyFrameTo(targetKind, src) {
    if (!src || !src.file) return;
    if (targetKind === "kf") {
      if (kfs.length >= (O.max_keyframes || 12)) return;
      kfs.push({ image: src.file, w: src.w, h: src.h, sec: nextKfSec(), strength: 0.7, fit: { ...Fit.defaults(), ...(src.fit || {}) } });
      renderKf(); persist(); scheduleCheck();
      toast(t("c.copied_to_kf"));
      return;
    }
    if (imgs[targetKind].file) {
      const ok = await App.confirm(t(targetKind === "start" ? "c.confirm_replace_start" : "c.confirm_replace_end"));
      if (!ok) return;
    }
    setImg(targetKind, src.file, { w: src.w, h: src.h }, src.fit);
    if (targetKind === "end" && mode === "a2v") setMode("a2v", true);
    persist(); scheduleCheck();
    toast(t(targetKind === "start" ? "c.copied_to_start" : "c.copied_to_end"));
  }
  function renderKf() {
    const maxKf = O.max_keyframes || 12;
    const canStart = mode !== "t2v" && mode !== "cont";
    const canEnd = mode === "flf" || mode === "a2v";
    $("c_kf_count").textContent = kfs.length ? `${kfs.length} / ${maxKf}` : "";
    $("c_kf_add").disabled = kfs.length >= maxKf;
    syncUpscaleLock();
    $("c_kf_list").innerHTML = kfs.map((k, i) => `<div class="kfrow" data-i="${i}"><div class="pv" data-lin-file="${esc(k.image)}" style="background-image:url(${imgUrl(k.image)})"></div>
      <div><label class="f" title="${esc(t("tip.kf.at"))}">${t("kf.at")}</label><input type="number" class="kf_sec" min="0" step="0.01" value="${k.sec}" title="${esc(t("tip.kf.at"))}"></div>
      <div><label class="f" title="${esc(t("meta.kf_str_tip"))}">${t("c.strength")}</label><input type="number" class="kf_str" min="0" max="1" step="0.05" value="${k.strength}" title="${esc(t("meta.kf_str_tip"))}"></div>
      <div class="kfb"><button class="btn sm kf_fit" title="${esc(t("meta.kf_fit_tip"))}">${t("fit.adjust")}</button>${canStart ? `<button type="button" class="btn sm ghost kf_to_start" title="${esc(t("tip.c.use_as_start"))}">${t("c.use_as_start")}</button>` : ""}${canEnd ? `<button type="button" class="btn sm ghost kf_to_end" title="${esc(t("tip.c.use_as_end"))}">${t("c.use_as_end")}</button>` : ""}<button class="btn sm ghost kf_del" title="${esc(t("meta.kf_del_tip"))}">✕</button></div>
      <div class="kv kfsum">F ${kfFrameIdx(k.sec)} · ${esc(Fit.summary(k.fit, k.w, k.h, target().W, target().H))}</div></div>`).join("");
    $("c_kf_list").querySelectorAll(".kfrow").forEach(row => {
      const i = +row.dataset.i;
      row.querySelector(".kf_sec").oninput = e => { kfs[i].sec = Math.max(0, parseFloat(e.target.value) || 0); row.querySelector(".kfsum").textContent = `F ${kfFrameIdx(kfs[i].sec)} · ${Fit.summary(kfs[i].fit, kfs[i].w, kfs[i].h, target().W, target().H)}`; persist(); scheduleCheck(); };
      row.querySelector(".kf_str").oninput = e => { kfs[i].strength = Math.max(0, Math.min(1, parseFloat(e.target.value) || 0)); persist(); };
      row.querySelector(".kf_fit").onclick = () => openFit("kf", i);
      if (row.querySelector(".kf_to_start")) row.querySelector(".kf_to_start").onclick = () => copyFrameTo("start", { file: kfs[i].image, w: kfs[i].w, h: kfs[i].h, fit: kfs[i].fit });
      if (row.querySelector(".kf_to_end")) row.querySelector(".kf_to_end").onclick = () => copyFrameTo("end", { file: kfs[i].image, w: kfs[i].w, h: kfs[i].h, fit: kfs[i].fit });
      row.querySelector(".kf_del").onclick = () => { kfs.splice(i, 1); renderKf(); persist(); scheduleCheck(); };
    });
  }
  async function addKeyframe(f) {
    if (kfs.length >= (O.max_keyframes || 12)) return;
    const r = await upload("kf", f); if (!r) return;
    const sec = nextKfSec();
    kfs.push({ image: r.file, w: r.w, h: r.h, sec, strength: 0.7, fit: Fit.defaults() }); renderKf(); persist(); scheduleCheck();
    if (aspectDiff(r.w, r.h, 0) > 0.02) { toast(t("fit.mismatch")); openFit("kf", kfs.length - 1); }
  }

  /* ------------------------------------------------ derived UI: size, duration, frames, warnings */
  const snap = (x, q) => Math.max(q, Math.round(x / q - 1e-6) * q);
  function applySize() {
    const [a, b] = $("c_aspect").value.split(":").map(Number), L = +$("c_longside").value, q = sizeQ();
    const [w, h] = a >= b ? [L, L * b / a] : [L * a / b, L];
    $("c_width").value = snap(w, q); $("c_height").value = snap(h, q);
  }
  function swapSize() {
    const w = $("c_width").value; $("c_width").value = $("c_height").value; $("c_height").value = w;
    const [a, b] = $("c_aspect").value.split(":"), inv = b + ":" + a; if ([...$("c_aspect").options].some(o => o.value === inv)) $("c_aspect").value = inv;
    for (const k of IMGS) if (imgs[k].file) fitSummary(k);
    renderKf(); onInput();
  }
  /* ------------------------------------------------ the prompt optimizer needs a Gemma text encoder */
  function syncGemma() {
    const have = O.gemma_encoders || [], ok = have.includes($("c_text_encoder").value);
    const box = $("c_enhance");
    if (!ok) { if (box.checked) { enhWish = true; box.checked = false; } }
    else if (enhWish) { enhWish = false; box.checked = true; }
    box.disabled = !ok; $("c_enh_wrap").classList.toggle("off", !ok);
    $("c_gemma_hint").hidden = ok;
    if (!ok) $("c_gemma_text").textContent = t(have.length ? "gemma.wrong_encoder" : "gemma.missing");
    const acc = $("c_gemma_acc"); acc.classList.toggle("off", !ok);
    acc.querySelectorAll("input, button").forEach(el => el.disabled = !ok);
    $("c_enh_preview").disabled = !ok || !!previewJob;
  }
  /** pick the first Gemma encoder when the chosen text encoder does not exist (any more) */
  function encoderOr(name) {
    return !(O.text_encoders || []).includes(name) && (O.gemma_encoders || []).length ? O.gemma_encoders[0] : name;
  }
  async function recheckGemma() {
    try { O = (await get("/api/options")).options; } catch (e) { toast(e.message, true); return; }
    fillSelect("c_text_encoder", O.text_encoders, encoderOr($("c_text_encoder").value));
    onInput();
    if (!(O.gemma_encoders || []).includes($("c_text_encoder").value)) toast(t("gemma.still_missing"), true);
  }
  function syncDerived() {
    syncGemma();
    const s = parseFloat($("c_seconds").value) || 0; $("c_seconds_r").value = s; $("c_sec_v").textContent = s;
    $("c_strength_start_v").textContent = $("c_strength_start").value; $("c_strength_end_v").textContent = $("c_strength_end").value;
    $("c_pcount").textContent = t("c.chars", { n: $("c_prompt").value.length });
    $("c_neg_cfg").hidden = !$("c_negative").value.trim() || (parseFloat($("c_cfg").value) || 0) > 1;   // ComfyUI skips the negative at CFG 1
    const w = +$("c_width").value, h = +$("c_height").value; $("c_mp").textContent = fmt(w * h / 1e6, 2) + " MP · " + t("orient." + App.orient(w, h));
    const n = Math.max(1, +$("c_count").value || 1); $("c_go").textContent = n > 1 ? t("c.generate_n", { n }) : t("c.generate");
    $("c_enh_tools").hidden = !$("c_enhance").checked; $("c_enh_seed").disabled = $("c_enh_seed").disabled || $("c_enh_seed_follow").checked;
    $("c_crf").max = $("c_codec").value === "av1" ? 63 : 51; $("c_crf").disabled = $("c_codec").value === "auto";
    for (const k of IMGS) if (imgs[k].file) fitSummary(k);
    if (mode === "cont") refreshCont(false);
    if (posePanel) { wasPosing = posing(); posePanel.sync(); }
    $("c_strength_cont_v").textContent = $("c_strength_cont").value;
    $("c_aud_strength_v").textContent = $("c_aud_strength").value;
    if (aud.file && $("c_aud_end")) {
      const { e } = audRange();
      if (document.activeElement !== $("c_aud_end")) $("c_aud_end").value = e.toFixed(3);
      drawAudioWave();
    }
  }
  function scheduleCheck() { clearTimeout(checkTimer); checkTimer = setTimeout(check, 300); }
  async function check() {
    const c = cfg(); if (!c.prompt.trim()) c.prompt = "x"; if (c.mode === "i2v" || c.mode === "flf") { c.image_start = c.image_start || "x.png"; if (c.mode === "flf") c.image_end = c.image_end || "x.png"; }
    if (c.mode === "a2v") c.audio_file = c.audio_file || "x.wav";
    let warn = [], cls = "hint warn";
    try {
      const r = await post("/api/create/check", c);
      lastFrames = r.frames; if (st) goInfo();
      $("c_info").textContent = r.cont ? t("cont.new_info", { n: r.cont.new_frames, s: fmt(r.cont.new_frames / r.cont.fps, 2) }) : `${r.frames} ${t("c.frames_word")} · ${fmt(r.frames / c.fps, 2)} s`;
      warn = warn.concat(r.notes.map(I18N.msg));
      if (!c.upscale && c.width * c.height * (r.frames / c.fps) > 1280 * 704 * 8.2) warn.push(t("c.warn_big"));
      refreshAdvisor(r.frames);
    } catch (e) { cls = "hint err"; warn = [e.message]; }
    $("c_warn").className = cls; $("c_warn").textContent = warn.join(" ");
  }
  async function refreshAdvisor(frames) {
    const box = $("c_advisor"); if (!box) return;
    const c = cfg();
    try {
      const a = await post("/api/advisor", {
        aspect: $("c_aspect").value || "16:9", fps: c.fps || 24,
        current: { width: c.width, height: c.height, frames: frames || lastFrames || 121, fps: c.fps || 24, upscale: c.upscale, mode },
      });
      const r = a.resources;
      $("c_adv_res").textContent = `${t("adv.vram_free", { v: fmt(r.eff_vram_gb, 1) })} · ${t("adv.ram_free", { r: fmt(r.ram_avail, 1) })} · ${r.warm ? t("adv.warm") : t("adv.cold")}`;
      $("c_adv_chips").innerHTML = a.presets.map(p => {
        const on = c.width === p.width && c.height === p.height && !!c.upscale === !!p.upscale;
        return `<button type="button" class="advchip ${p.status}${on ? " on" : ""}${p.recommended ? " rec" : ""}" data-p='${JSON.stringify(p)}' title="${esc(t("adv.apply_tip"))}">
          <b>${p.width}×${p.height}${p.upscale ? " ×2" : ""}</b><small>${t("adv.tier_" + p.id)}${p.recommended ? " ★" : ""} · ${fmt(p.ideal_sec, 0)}s (≤${fmt(p.max_sec, 0)}s)</small></button>`;
      }).join("");
      $("c_adv_chips").querySelectorAll(".advchip").forEach(b => b.onclick = () => {
        const p = JSON.parse(b.dataset.p);
        $("c_width").value = p.width; $("c_height").value = p.height; syncFormatSelects(p.width, p.height);
        $("c_upscale").checked = !!p.upscale && !$("c_upscale").disabled;
        $("c_seconds").value = p.ideal_sec; $("c_seconds_r").value = p.ideal_sec;
        $("c_tile_size").value = p.tile_size;
        onInput();
        toast(t("adv.applied", { w: p.width, h: p.height, s: p.ideal_sec }));
      });
      const as = a.assessment;
      if (as) {
        const rs = (as.reasons || []).map(k => t(k)).join(" · ");
        $("c_adv_assess").innerHTML = `<span class="tag ${as.risk === "ok" ? "ok" : as.risk === "tight" ? "limit" : "error"}">${t("adv.risk_" + as.risk)}</span> `
          + t("adv.est_ram", { est: fmt(as.est_ram_gb, 1), max: fmt(as.ram_ceiling_gb, 0) })
          + (rs ? ` · <span>${esc(rs)}</span>` : "");
      }
    } catch (e) { }
  }
  async function useGeneratedImage(where, file, w, h, prompt) {
    dims[file] = { w, h };
    if (where === "start") {
      if (mode !== "i2v" && mode !== "flf" && mode !== "a2v") setMode("i2v");
      setImg("start", file, { w, h }, Fit.defaults());
      if (!$("c_prompt").value.trim() && prompt) $("c_prompt").value = prompt;
      const q = sizeQ();
      const nw = snap(w, q), nh = snap(h, q);
      $("c_width").value = nw; $("c_height").value = nh;
      syncFormatSelects(nw, nh);
    } else if (where === "end") {
      if (mode !== "flf" && mode !== "a2v") setMode("flf");
      setImg("end", file, { w, h }, Fit.defaults());
    } else if (where === "kf") {
      if (kfs.length >= (O.max_keyframes || 12)) return;
      const sec = nextKfSec();
      kfs.push({ image: file, w, h, sec, strength: 0.7, fit: Fit.defaults() });
      renderKf();
    }
    onInput();
  }
  function onInput() { syncDerived(); persist(); scheduleCheck(); }

  /* ------------------------------------------------ entry points from the library menus and the editor */
  async function continueFrom(id) {
    const it = App.getLib().find(x => x.id === id); if (!it) return;
    await setCfg({ mode: "cont", source_video: it.id, width: it.w, height: it.h, fps: it.fps, seed_random: true });
    await refreshCont(false); persist(); scheduleCheck(); $("c_prompt").focus(); toast(t("detail.cont_ready"));
  }
  /** audio -> video that carries on where video `id` ends, with the sound that follows. Its first frame is the last
      picture shown: the library video's last frame, or with `clip` ({pid, name, start, src_in, src_out, F}, from the
      editor) the last frame that clip shows on the timeline. The sound starts at the time of that picture, so picture
      and sound stay together; the result goes onto the timeline right after the clip, without the repeated picture. */
  async function continueWithAudio(id, clip) {
    const it = App.getLib().find(x => x.id === id);
    const au = it && it.inputs && it.inputs.audio;
    if (!it || !au || !au.file) return;
    const fps = it.fps || 24;
    const n = Math.max(1, it.frames || Math.round((Number(it.sec) || 1) * fps));
    // the frame the new video starts from, and where it lies on the timeline (frame of its picture, project fps)
    let last = n - 1, tl = null;
    if (clip && clip.F > 0 && clip.src_out > clip.src_in) {
      last = Math.max(0, Math.min(n - 1, Math.round((clip.src_out - 1) / clip.F * fps)));
      tl = clip.start + (clip.src_out - 1 - clip.src_in);
    }
    const targetSec = Math.max(0.3, Math.min(20.0, Math.round(n / fps * 10000) / 10000));
    let nextFile = au.file;
    let nextStart = Math.round(((Number(au.start) || 0) + last / fps) * 10000) / 10000;
    let nextSec = targetSec;
    let nextSlot = clip && tl != null
      ? { pid: clip.pid, name: clip.name, from: tl, to: null, F: clip.F, mode: "a2v", file: au.file, audio0: nextStart, skip: 1, label: `${tc((tl + 1) / clip.F)}+` }
      : null;
    try {
      const [fr, info] = await Promise.all([
        post("/api/video/last_frame", { id: it.id, frame: last }),
        post("/api/audio/info", { file: au.file }).catch(() => null),
      ]);
      const rem = info && info.duration ? info.duration - nextStart : null;
      if (rem !== null && rem < 0.3) {                                    // the sound file ends here: render the timeline on
        nextSlot = null;
        const ori = au.origin;
        if (ori && ori.project && ori.sec != null) {
          const proj = await get("/api/editor/project?id=" + encodeURIComponent(ori.project)).catch(() => null);
          if (proj) {
            const pF = (proj.settings && proj.settings.fps) || fps;
            const f0 = clip && tl != null && clip.pid === proj.id && clip.F === pF ? tl : Math.round((Number(ori.sec) + nextStart) * pF);
            const needF = Math.max(9, Math.ceil(targetSec * fps - 1e-6));
            const genF = Math.min(481, 8 * Math.max(1, Math.ceil((needF - 1) / 8)) + 1);
            const r = await post("/api/editor/playhead_source", {
              project: proj, frame: f0, fps, frames: genF, with_audio: true,
            });
            if (r && r.audio && r.audio.file) {
              nextFile = r.audio.file;
              nextStart = 0;
              nextSec = targetSec;
              nextSlot = { pid: proj.id, name: proj.name, from: f0, to: null, F: pF, mode: "a2v", file: nextFile, audio0: 0, skip: 1, label: `${tc((f0 + 1) / pF)}+` };
            }
          }
        }
        if (nextFile === au.file) {
          toast(t("detail.cont_audio_end"), true);
          return;
        }
      } else if (rem !== null) {
        nextSec = Math.min(targetSec, Math.round(rem * 1000) / 1000);
      }
      if (!nextSlot && nextFile === au.file && au.origin && au.origin.project && au.origin.sec != null) {
        // from the library: a video made from a timeline mix finds its place there too, right after its own end
        const proj = await get("/api/editor/project?id=" + encodeURIComponent(au.origin.project)).catch(() => null);
        if (proj) {
          const pF = (proj.settings && proj.settings.fps) || fps, f0 = Math.round((Number(au.origin.sec) + nextStart) * pF);
          nextSlot = { pid: proj.id, name: proj.name, from: f0, to: null, F: pF, mode: "a2v", file: nextFile, audio0: nextStart, skip: 1, label: `${tc((f0 + 1) / pF)}+` };
        }
      }
      const nextEnd = Math.round((nextStart + nextSec) * 10000) / 10000;
      const p0 = it.params || {};
      await setCfg({
        mode: "a2v",
        image_start: fr.file,
        image_end: "",
        keyframes: [],
        audio_file: nextFile,
        audio_start: nextStart,
        audio_end: nextEnd,
        seconds: nextSec,
        length_mode: "seconds",
        width: it.w,
        height: it.h,
        fps,
        audio_strength: au.strength != null ? au.strength : 1.0,
        audio_bpm: au.bpm || it.bpm || 0,
        prompt: p0.prompt || "",
        negative: p0.negative != null ? p0.negative : $("c_negative").value,
        seed_random: true,
      });
      setSlot(nextSlot);                    // no slot: an older one must not catch this generation
      persist(); scheduleCheck(); $("c_prompt").focus();
      toast(t("detail.cont_audio_ready", { s: fmt(nextSec, 2), at: tc(nextStart) }));
    } catch (e) {
      toast(e.message, true);
    }
  }
  /** first + last frame mode for a gap on the editor timeline: `a` / `b` are image library items, length = the gap */
  async function fillGap(a, b, seconds, fps) {
    if (mode !== "flf") setMode("flf");
    await useGeneratedImage("start", a.file, a.w, a.h, "");
    await useGeneratedImage("end", b.file, b.w, b.h, "");
    if (fps && [...$("c_fps").options].some(o => +o.value === fps)) $("c_fps").value = fps;
    setLenMode("seconds", true);
    const s = Math.max(0.3, Math.min(20, Math.round(seconds * 100) / 100));
    $("c_seconds").value = s; $("c_seconds_r").value = s;
    onInput(); $("c_prompt").focus();
  }

  /* ------------------------------------------------ video for a range of the editor timeline */
  // `slot` = where the next generation belongs; it counts only while exactly its sound is loaded in audio -> video.
  // Submitted jobs are remembered per browser, so the result also finds its place after a reload.
  const LS_SLOT = "vs_a2v_slot", LS_PENDING = "vs_a2v_pending";
  const readLs = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) || d; } catch (e) { return d; } };
  const writeLs = (k, v) => { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, JSON.stringify(v)); } catch (e) { } };
  let slot = readLs(LS_SLOT, null), placing = false;
  const slotActive = () => {
    if (!slot) return false;
    const sm = slot.mode || "a2v";
    if (mode !== sm) return false;
    if (sm === "a2v") return aud.file === slot.file;
    if (sm === "i2v") return imgs.start.file === (slot.image || "");
    return sm === "t2v";
  };
  function renderSlot() {
    const box = $("c_slot"); if (!box) return;
    box.hidden = !slotActive();
    if (!box.hidden) $("c_slot_t").textContent = t("a2v.slot", { project: slot.name, range: slot.label });
  }
  function setSlot(s) { slot = s; writeLs(LS_SLOT, s); renderSlot(); }
  async function fromTimeline(where, src) {
    await post("/api/draft/snapshot", { data: cfg(), label: "before_load" }).catch(() => { });   // the previous setup stays in the history
    const targetMode = src.mode || "a2v";
    const next = {
      mode: targetMode, image_start: src.image || "", image_end: "", keyframes: [],
      width: src.width, height: src.height, fps: src.fps, seconds: src.sec, length_mode: "seconds",
    };
    if (targetMode === "a2v") {
      Object.assign(next, { audio_file: src.audio, audio_start: 0, audio_end: src.sec, audio_bpm: src.bpm || 0 });
    }
    await setCfg(next);
    setSlot(targetMode === "a2v" ? { ...where, mode: "a2v", file: src.audio } : { ...where, mode: targetMode, image: src.image || "" });
    persist(); scheduleCheck(); $("c_prompt").focus();
    toast(t(targetMode === "a2v" ? "a2v.slot_ready" : "ed.playhead_slot_ready"));
  }
  function remember(ids) {
    if (!slotActive() || !ids || !ids.length) return;
    writeLs(LS_PENDING, [...readLs(LS_PENDING, []), { ...slot, ids, t: Date.now() }]);
    // a T2V slot has no file that ties it to this setup: it serves one generation, else every later T2V would land there
    if ((slot.mode || "a2v") === "t2v") setSlot(null);
  }
  /** every finished take of every remembered generation goes onto the timeline: the first one where the range is (top
      video track if free), each further take on a track of its own above it, named after the take, so they can be
      compared by hiding tracks */
  async function placePending() {
    const lib = App.getLib();
    if (placing || !st || !lib.length) return;
    if (Build.held()) return;                            // they wait here until studio and page fit again
    if (!readLs(LS_PENDING, []).length) return;
    placing = true;
    try {
      for (const e of readLs(LS_PENDING, [])) {
        const done = e.done || [];
        const gone = id => { const j = st.jobs.find(x => x.id === id); return j ? ["error", "cancelled"].includes(j.status) : !(st.running || st.queued) && Date.now() - e.t > 20000; };   // young: `st` may predate the submit
        const update = fn => writeLs(LS_PENDING, readLs(LS_PENDING, []).map(x => x.ids[0] === e.ids[0] ? fn(x) : x).filter(x => x.ids.some(id => !(x.done || []).includes(id))));
        for (const [n, id] of e.ids.entries()) {
          if (done.includes(id)) continue;
          const hit = lib.some(i => i.id === id);
          if (!hit && !gone(id)) continue;
          update(x => ({ ...x, done: [...(x.done || []), id] }));         // before placing: a second window must not do it too
          done.push(id);
          if (!hit) continue;
          try { await Editor.placeResult({ ...e, take: e.ids.length > 1 ? n + 1 : 0 }, id); }
          catch (err) {
            const tries = (e.tries || 0) + 1;
            if (tries < 3) {                                            // try this take again at the next poll
              const cur = readLs(LS_PENDING, []).find(x => x.ids[0] === e.ids[0]);
              writeLs(LS_PENDING, [...readLs(LS_PENDING, []).filter(x => x.ids[0] !== e.ids[0]),
                { ...(cur || e), tries, done: ((cur && cur.done) || done).filter(d => d !== id) }]);
            }
            else toast(t("ed.a2v_place_failed") + " " + err.message, true);
          }
        }
      }
    } finally { placing = false; }
  }

  /* ------------------------------------------------ Gemma preview (runs only the prompt enhancement) */
  let previewJob = null;
  async function enhPreview() {
    const c = cfg(); if (!c.prompt.trim()) { toast(t("c.need_prompt"), true); return; }
    try { const r = await post("/api/create/preview", c); previewJob = r.id; $("c_enh_preview").disabled = true; $("c_enh_state").textContent = t("enh.running"); poll(); }
    catch (e) { toast(e.message, true); }
  }
  function checkPreview() {
    if (!previewJob || !st) return;
    const j = st.jobs.find(x => x.id === previewJob); if (!j) return;
    if (j.status === "ok") {
      previewJob = null; syncGemma(); $("c_enh_state").textContent = t("enh.done", { s: fmt(j.wall_s, 0) });
      $("c_enh_out").value = j.final_prompt || ""; $("c_enh_box").hidden = false; enhWords();
    } else if (j.status === "error" || j.status === "cancelled") {
      previewJob = null; syncGemma();
      $("c_enh_state").textContent = j.status === "cancelled" ? t("job.cancelled") : I18N.msg({ key: j.error_key, params: j.error_params, error: j.error });
    } else $("c_enh_state").textContent = t("enh.running") + " " + t(j.label || "job.starting");
  }
  // Gemma sometimes answers with a refusal instead of a rewrite; that text would then become the actual video prompt.
  const isRefusal = s => /^\W*(i\s*(am|'m)\s*(sorry|programmed|unable|not able)|i\s*(cannot|can't|can not|won't)|sorry\b|as an ai)/i.test(String(s || ""));
  const enhWords = () => {
    const txt = $("c_enh_out").value, n = words(txt);
    $("c_enh_words").textContent = t("enh.words", { n }) + (n > 200 ? " · " + t("enh.too_long") : "");
    $("c_enh_refusal").hidden = !isRefusal(txt);
  };

  /* ------------------------------------------------ job box (progress, queue, recent) */
  const jobTag = s => `<span class="tag ${s}">${t("job.s_" + s)}</span>`;
  const jobErr = j => I18N.msg({ key: j.error_key, params: j.error_params, error: j.error });
  function jobBadge(j) {
    if (j.kind === "preview") return "Gemma";
    const key = "qmode." + j.mode, lbl = t(key);
    const base = lbl !== key ? lbl : (MODE[j.mode] || j.mode);
    return base + (j.posed ? " + Pose" : "");
  }
  function renderJobs() {
    const box = $("jobbox"); if (!st) return;
    const run = st.jobs.find(j => j.status === "running"), queued = st.jobs.filter(j => j.status === "queued");
    const recent = st.jobs.filter(j => (j.kind === "video" || j.kind === "upscale") && ["ok", "error", "cancelled"].includes(j.status)).slice(0, 4);
    if (!run && !queued.length && !recent.some(j => j.status !== "ok" && Date.now() / 1000 - j.t1 < 600)) { box.innerHTML = ""; box.dataset.sk = ""; return; }
    if (box.dataset.sk !== "1") {
      box.innerHTML = `<div class="job"><div class="row1"><div><b id="j_title">-</b> <span id="j_tag"></span></div><div><button class="btn sm" id="j_cancel" title="${esc(t("tip.job.cancel"))}">${t("job.cancel")}</button> <button class="btn sm ghost" id="j_cancel_all" title="${esc(t("tip.job.clear_queue"))}">${t("job.clear_queue")}</button></div></div>
        <div class="prog" id="j_prog"><i style="width:0"></i></div><div class="kv" id="j_kv"></div><details id="j_gem" hidden><summary>${t("job.gemma_live")}</summary><div class="ptext" id="j_gem_t"></div></details>
        <canvas class="ch" id="j_chart"></canvas><div class="qlist" id="j_q"></div><div id="j_recent" style="margin-top:10px"></div></div>`;
      box.dataset.sk = "1"; box.dataset.gem = "";
      $("j_cancel").onclick = () => post("/api/create/cancel", { id: st.running || "all" });
      $("j_cancel_all").onclick = () => post("/api/create/cancel", { id: "queued" });
    }
    if (run) {
      const el = Date.now() / 1000 - run.t0;
      const prep = String(run.label || "").startsWith("node.sampling") && !run.max;       // weights are still being staged (can take minutes after a memory error)
      const dlTxt = run.label === "job.downloading" && run.dl_gb != null ? ` (${fmt(run.dl_gb, 2)} GiB)` : "";
      $("j_title").textContent = t(prep ? "job.initializing" : (run.label || "job.starting")) + dlTxt; $("j_tag").innerHTML = jobTag("running");
      const prog = $("j_prog"); prog.firstElementChild.style.width = (run.pct || 0) + "%"; prog.classList.toggle("ind", !run.pct && run.label !== "job.done");
      const step = run.max ? ` · ${t("job.step")} <b>${run.value}/${run.max}</b>` : "";
      const est = estimate(run), left = est != null ? est - el : null;
      const eta = left == null ? "" : left >= 1 ? ` · <b>${t("eta.left", { s: dur(left) })}</b>` : ` · ${t("eta.over")}`;
      $("j_kv").innerHTML = `<i class="jn">${esc(run.prompt.slice(0, 50))}</i> · ${queued.length ? t("job.n_waiting", { n: queued.length }) + " · " : ""}<b>${run.w}×${run.h}</b> · ${fmt(run.sec)} s · ${esc(jobBadge(run))}${run.upscale ? " · " + t("job.two_stage") : ""}${step} · ${t("job.elapsed")} <b>${fmt(el, 0)} s</b>${eta} · ${t("job.peak")} VRAM <b>${fmt(run.vram_peak)}</b> / RAM <b>${fmt(run.ram_peak)}</b> GiB`;
      $("j_cancel").hidden = false;
    } else { $("j_title").textContent = queued.length ? t("job.queue") : t("job.recent"); $("j_tag").innerHTML = ""; $("j_prog").firstElementChild.style.width = "0"; $("j_prog").classList.remove("ind"); $("j_kv").textContent = ""; $("j_cancel").hidden = true; }
    const gem = run && run.final_prompt ? run.final_prompt : "";
    $("j_gem").hidden = !gem; if (gem && box.dataset.gem !== gem) { $("j_gem_t").textContent = gem; box.dataset.gem = gem; }
    $("j_cancel_all").hidden = !queued.length;
    $("j_chart").style.display = run ? "block" : "none"; if (run) redraw();
    renderQueue(run, queued.slice().reverse());
    syncUpscaleBox();
    const sig = JSON.stringify(recent.map(j => [j.id, j.status, j.error, j.hint_key, j.detail, j.final_prompt]));
    if ($("j_recent").dataset.sig !== sig) {
      $("j_recent").dataset.sig = sig;
      $("j_recent").innerHTML = recent.map(j => `<div class="kv" style="padding:3px 0">${jobTag(j.status)} <span class="tag qmode">${esc(jobBadge(j))}</span> ${esc(j.prompt.slice(0, 60))} · ${j.w}×${j.h}${j.kind === "upscale" && j.up_target_res ? ` → ${j.up_target_res}p` : ""} · ${fmt(j.sec)} s · ${fmt(j.wall_s, 0)} s${j.error && j.status !== "ok" ? ` · <span style="color:var(--err)">${esc(jobErr(j))}</span>` : ""}
        ${j.hint_key && j.status === "error" ? `<div class="errhint">${esc(I18N.msg({ key: j.hint_key, params: j.hint_params || {}, error: "" }))}</div>` : ""}
        ${j.detail && j.status === "error" ? `<details class="errdet"><summary>${t("err.details")}</summary><pre>${esc(j.detail)}</pre></details>` : ""}
        ${j.final_prompt && j.status !== "ok" ? `<details><summary>${t("job.gemma_kept")}</summary><div class="ptext">${esc(j.final_prompt)}</div></details>` : ""}</div>`).join("");
    }
  }
  // waiting jobs in run order, with estimated start; reorder / remove single jobs
  function renderQueue(run, order) {
    let at = run ? Math.max(0, (estimate(run) ?? 0) - (Date.now() / 1000 - run.t0)) : 0, known = !run || estimate(run) != null;
    const rows = order.map((j, k) => {
      const e = estimate(j), start = known ? clock(Date.now() + at * 1000) : "";
      if (e == null) known = false; else at += e;
      const kind = jobBadge(j);
      const res = j.kind === "upscale" && j.up_target_res ? `${j.w}×${j.h} → ${j.up_target_res}p` : `${j.w}×${j.h}`;
      return { id: j.id, k, kind, txt: j.prompt.slice(0, 70), meta: `${res} · ${fmt(j.sec)} s${j.upscale ? " · " + t("job.two_stage") : ""}${e != null ? " · ≈ " + dur(e) : ""}${start ? " · " + t("q.starts", { t: start }) : ""}` };
    });
    const box = $("j_q"), sig = JSON.stringify(rows); if (box.dataset.sig === sig) return; box.dataset.sig = sig;
    box.innerHTML = rows.map(r => `<div class="qrow" data-id="${r.id}"><b>${r.k + 1}</b><div class="qtx"><span><span class="tag qmode">${esc(r.kind)}</span> ${esc(r.txt)}</span><small>${r.meta}</small></div>
      <button class="btn sm ghost" data-a="top" title="${esc(t("q.top"))}" ${r.k ? "" : "disabled"}>⤒</button><button class="btn sm ghost" data-a="up" title="${esc(t("q.up"))}" ${r.k ? "" : "disabled"}>▲</button>
      <button class="btn sm ghost" data-a="down" title="${esc(t("q.down"))}" ${r.k < rows.length - 1 ? "" : "disabled"}>▼</button><button class="btn sm ghost" data-a="del" title="${esc(t("q.remove"))}">✕</button></div>`).join("");
    box.querySelectorAll(".qrow button").forEach(b => b.onclick = async () => {
      const id = b.closest(".qrow").dataset.id;
      try { await post(b.dataset.a === "del" ? "/api/create/cancel" : "/api/create/move", b.dataset.a === "del" ? { id } : { id, to: b.dataset.a }); clearTimeout(timer); poll(); }
      catch (e) { toast(e.message, true); }
    });
  }
  function redraw() {
    const cv = $("j_chart"); if (!cv || !st || cv.style.display === "none") return;
    const run = st.jobs.find(j => j.status === "running"); const sx = App.getStatus();
    drawChart(cv, st.samples, { vramTotal: sx ? sx.vram_total : 24, ramTotal: sx ? sx.ram_total : 64, guard: +$("c_ram_guard").value, bounds: run ? [run.t0] : [], span: 180 });
  }

  function activeUpscaleJob() {
    if (!st || !st.jobs) return null;
    return st.jobs.find(j => j.kind === "upscale" && (j.status === "running" || j.status === "queued")) || null;
  }
  function syncUpscaleBox() {
    const btn = $("d_up_cancel"), stat = $("d_up_stat"); if (!btn || !stat) return;
    const up = activeUpscaleJob();
    btn.hidden = !up;
    stat.textContent = up ? (up.status === "running" ? `${t(up.label || "job.starting")}${up.label === "job.downloading" && up.dl_gb != null ? ` (${fmt(up.dl_gb, 2)} GiB)` : up.max ? ` ${up.value}/${up.max}` : ` ${up.pct || 0}%`}` : t("job.waiting")) : "";
  }

  /* ------------------------------------------------ library detail */
  const dl = rows => `<dl class="props">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>`;
  // words of the optimized prompt that do not occur in the user's prompt are wrapped in <mark> (shown when "highlight" is on)
  function markAdded(user, opt) {
    const norm = w => w.toLowerCase().replace(/[^\p{L}\p{N}]/gu, ""), have = new Set(String(user).split(/\s+/).map(norm).filter(Boolean));
    return String(opt).split(/(\s+)/).map(tok => /^\s+$/.test(tok) || !tok ? esc(tok) : (have.has(norm(tok)) || !norm(tok) ? esc(tok) : `<mark>${esc(tok)}</mark>`)).join("");
  }
  const copy = txt => { navigator.clipboard.writeText(txt).then(() => toast(t("common.copied")), () => toast(t("common.copy_failed"), true)); };
  // Continue chain: Part 1 > Part 2 > [this] > continuations. Each part's file already contains the parts before it.
  function chainHtml(it, ch) {
    if (ch.parts.length < 2 && !ch.children.length && !ch.missing) return "";
    const off = ch.missing ? 1 : 0;
    const parts = ch.parts.map((p, k) => p.id === it.id ? `<b>${t("chain.part", { n: k + 1 + off })}</b>`
      : `<a href="#" data-go="${p.id}" title="${esc(p.title || "")}">${t("chain.part", { n: k + 1 + off })}</a>`);
    if (ch.missing) parts.unshift(`<span title="${esc(t("chain.missing_tip"))}">${t("chain.missing")}</span>`);
    const next = ch.children.slice(0, 4).map(c => `<a href="#" data-go="${c.id}" title="${esc(c.title || "")}">${t("chain.next", { s: c.seed })}</a>`).join(" · ")
      + (ch.children.length > 4 ? ` · ${t("chain.more", { n: ch.children.length - 4 })}` : "");
    return `<div class="chain"><span class="lbl">${t("chain.title")}</span> ${parts.join(" › ")}${next ? ` › ${next}` : ""}</div>`;
  }
  let vidPingRaf = 0, vidCtx = null, vidAud = { src: null, gain: null, buf: null, startTime: 0, seq: 0 };
  const vidBufCache = new Map();
  function stopVidMasterAudio() {
    vidAud.seq++;
    if (vidAud.src) { try { vidAud.src.stop(); vidAud.src.disconnect(); } catch { } vidAud.src = null; }
  }
  function stopVidPingPong() {
    if (vidPingRaf) { cancelAnimationFrame(vidPingRaf); vidPingRaf = 0; }
    stopVidMasterAudio();
  }
  function setupPingPongPlayer(box, initLoop, url, it) {
    const videos = [...box.querySelectorAll(".vstage video")];
    if (videos.length < 2) return videos[0];
    let [act, stb] = videos, loopOn = !!initLoop, swapping = false, primed = false, masterActive = false, nudged = null;
    const hasAudio = !!(it && it.audio);
    const au = it && it.inputs && it.inputs.audio;
    const syncAudioState = () => {
      if (loopOn) {
        stb.volume = act.volume;
        stb.muted = masterActive ? true : act.muted;
      }
      if (vidAud.gain) vidAud.gain.gain.value = act.volume;
    };
    /** the second video only loads when looping needs it: one download and one decoder less per opened video */
    const arm = () => { if (loopOn && !stb.getAttribute("src")) stb.src = url; };
    const primeStandby = () => {
      arm();
      if (primed || !stb.isConnected) return;
      primed = true;
      stb.muted = true;
      const p = stb.play();
      if (p && p.then) p.then(() => { if (!swapping && stb !== act) { stb.pause(); try { stb.currentTime = 0; } catch { } } }).catch(() => { primed = false; });
    };
    const loadAudioBuffer = async () => {
      const cacheKey = (au && au.file) ? `aud:${au.file}:${au.start}:${it.sec}` : `vid:${url}`;
      if (vidBufCache.has(cacheKey)) return vidBufCache.get(cacheKey);
      if (!vidCtx) vidCtx = new (window.AudioContext || window.webkitAudioContext)();
      let buf = null;
      if (au && au.file) {
        try {
          const ab = await (await fetch("/aud/" + encodeURIComponent(au.file))).arrayBuffer();
          const full = await vidCtx.decodeAudioData(ab);
          const sr = full.sampleRate, s0 = Math.max(0, Math.round((+au.start || 0) * sr));
          const dur = Math.min(full.duration - s0 / sr, Math.max(0.2, +(it.sec || au.duration || 5)));
          const len = Math.max(1, Math.round(dur * sr));
          buf = vidCtx.createBuffer(full.numberOfChannels, len, sr);
          const fade = Math.min(Math.round(0.003 * sr), Math.floor(len / 4));
          for (let ch = 0; ch < full.numberOfChannels; ch++) {
            const dst = buf.getChannelData(ch), srcData = full.getChannelData(ch).subarray(s0, s0 + len);
            dst.set(srcData);
            for (let k = 0; k < fade; k++) { const g = k / fade; dst[k] *= g; dst[len - 1 - k] *= g; }
          }
        } catch { buf = null; }
      }
      if (!buf) {
        const ab = await (await fetch(url)).arrayBuffer();
        buf = await vidCtx.decodeAudioData(ab);
        const keep = it && it.loopSec ? Math.round(it.loopSec * buf.sampleRate) : 0;      // cut codec padding behind the picture
        if (keep > 0 && keep < buf.length) {
          const cut = vidCtx.createBuffer(buf.numberOfChannels, keep, buf.sampleRate);
          for (let ch = 0; ch < buf.numberOfChannels; ch++) cut.getChannelData(ch).set(buf.getChannelData(ch).subarray(0, keep));
          buf = cut;
        }
        const fade = keep > 0 ? 0 : Math.min(Math.round(0.004 * buf.sampleRate), Math.floor(buf.length / 4));
        for (let ch = 0; ch < buf.numberOfChannels; ch++) {
          const d = buf.getChannelData(ch);
          for (let k = 0; k < fade; k++) { const g = k / fade; d[k] *= g; d[d.length - 1 - k] *= g; }
        }
      }
      if (vidBufCache.size > 6) vidBufCache.clear();
      vidBufCache.set(cacheKey, buf);
      return buf;
    };
    const startMasterAudio = async (offsetSec) => {
      if (!hasAudio || !loopOn || act.paused || !act.isConnected) return;
      const seq = ++vidAud.seq;
      try {
        const buf = await loadAudioBuffer();
        if (seq !== vidAud.seq || !loopOn || act.paused || !act.isConnected || !buf.duration) return;
        if (vidCtx.state === "suspended") await vidCtx.resume();
        if (!vidAud.gain) { vidAud.gain = vidCtx.createGain(); vidAud.gain.connect(vidCtx.destination); }
        vidAud.gain.gain.value = act.volume;
        if (vidAud.src) { try { vidAud.src.stop(); vidAud.src.disconnect(); } catch { } }
        masterActive = true;
        act.muted = true; stb.muted = true;
        const off = ((offsetSec ?? act.currentTime) % buf.duration + buf.duration) % buf.duration;
        const src = vidCtx.createBufferSource();
        src.buffer = buf; src.loop = true; src.loopStart = 0; src.loopEnd = buf.duration;
        src.connect(vidAud.gain);
        src.start(0, off);
        vidAud.src = src; vidAud.buf = buf; vidAud.startTime = vidCtx.currentTime - off;
      } catch { masterActive = false; }
    };
    const disableMasterAudio = () => {
      stopVidMasterAudio();
      if (masterActive) { masterActive = false; act.muted = false; stb.muted = false; }
    };
    const swap = () => {
      if (swapping || !loopOn || !act.isConnected) return;
      swapping = true;
      syncAudioState();
      if (stb.readyState < 2) {
        act.currentTime = 0;
        act.play().catch(() => { });
        swapping = false;
        return;
      }
      const prev = act, next = stb;
      const p = next.play();
      let settled = false;
      const restart = () => { swapping = false; try { prev.currentTime = 0; } catch { } prev.play().catch(() => { }); };
      // a play() that never settles (decoder busy, tab in the background) must not freeze the loop for good
      const guard = setTimeout(() => { if (settled) return; settled = true; next.pause(); restart(); }, 1500);
      const finish = () => {
        if (settled) { if (next !== act) next.pause(); return; }
        settled = true; clearTimeout(guard);
        next.classList.remove("vstandby"); next.classList.add("active");
        prev.classList.remove("active"); prev.classList.add("vstandby");
        prev.pause();
        try { prev.currentTime = 0; } catch { }
        act = next; stb = prev;
        swapping = false;
        tick();
      };
      if (p && p.then) p.then(finish).catch(() => { if (settled) return; settled = true; clearTimeout(guard); restart(); });
      else finish();
    };
    const tick = () => {
      if (vidPingRaf) { cancelAnimationFrame(vidPingRaf); vidPingRaf = 0; }
      if (!loopOn || act.paused || !act.isConnected) return;
      if (act.duration > 0.2 && act.currentTime >= act.duration - 0.04) { swap(); return; }
      if (masterActive && !act.seeking && vidAud.buf && vidCtx && act.duration > 0.2 && act.currentTime > 0.15 && act.currentTime < act.duration - 0.15) {
        const audioPos = (vidCtx.currentTime - vidAud.startTime) % vidAud.buf.duration;
        const diff = audioPos - act.currentTime;
        if (Math.abs(diff) > 0.06 && Math.abs(diff) < act.duration - 0.2) {
          try { nudged = act; act.currentTime = Math.min(act.duration - 0.05, Math.max(0, audioPos)); } catch { nudged = null; }
        }
      }
      vidPingRaf = requestAnimationFrame(tick);
    };
    videos.forEach(v => {
      v.loop = false;
      v.addEventListener("play", () => {
        if (v !== act || !loopOn) return;
        primeStandby();
        tick();
        if (hasAudio && !vidAud.src) startMasterAudio(v.currentTime);
      });
      v.addEventListener("pause", () => { if (v === act && !swapping) { if (vidPingRaf) { cancelAnimationFrame(vidPingRaf); vidPingRaf = 0; } stopVidMasterAudio(); } });
      v.addEventListener("ended", () => { if (v === act && loopOn) swap(); });
      v.addEventListener("seeked", () => {
        if (nudged === v) { nudged = null; return; }            // the picture was pulled to the sound: the sound runs on
        if (v === act && loopOn && !act.paused && hasAudio) startMasterAudio(act.currentTime);
      });
      v.addEventListener("volumechange", () => { if (v === act) syncAudioState(); });
    });
    arm();
    return {
      get active() { return act; },
      setLoop(on) {
        loopOn = !!on;
        arm();
        if (loopOn && !act.paused) { primeStandby(); tick(); if (hasAudio) startMasterAudio(act.currentTime); }
        else if (!loopOn) { if (vidPingRaf) { cancelAnimationFrame(vidPingRaf); vidPingRaf = 0; } disableMasterAudio(); }
      },
      play() { return act.play(); },
    };
  }

  function renderDetail() {
    const lib = App.getLib(), it = lib.find(i => i.id === selId), box = $("detail"), play = autoplay; autoplay = false;
    // Only rebuild when the data changed: rebuilding every poll would recreate <video> and restart playback.
    // The rating is left out: it is updated in place (renderRate), so rating a video does not restart it. So is ffprobe: it arrives
    // shortly after a video is opened for the first time (and bumps the library), which used to rebuild the player mid-load.
    const ch = it ? App.chain(it.id) : null;
    const recent = it ? [] : lib.slice(0, 6);           // the library is newest first
    const sig = it ? JSON.stringify({ ...it, rating: 0, ffprobe: undefined, chain: [ch.parts.map(p => p.id), ch.children.map(c => c.id)] })
      : lib.length ? "pick:" + I18N.lang() + ":" + recent.map(i => i.id + (i.thumb ? "+" : "") + (i.title || "")).join("|") : "empty";
    if (sig === detailSig) { renderRate(); return; } detailSig = sig;
    stopVidPingPong();
    box.querySelectorAll("video").forEach(v => { v.pause(); v.removeAttribute("src"); v.load(); });
    if (!it) {
      // nothing selected: the latest videos, one click away, instead of an empty stage
      box.innerHTML = lib.length ? `<div class="pick-empty"><div class="lbl">${t("detail.recent")}</div><div class="pick-grid">${recent.map(i => `<button type="button" class="pick-it" data-id="${esc(i.id)}">
          <span class="th"${i.thumb ? ` style="background-image:url(/thumb/${encodeURIComponent(i.id)}.jpg)"` : ""}></span>
          <b title="${esc(i.title || "")}">${esc(i.title) || t("lib.untitled")}</b><small>${fmt(i.sec, 1)} s · ${MODE[i.mode] || ""} · ${ago(i.created)}</small></button>`).join("")}</div>
          <p class="hint">${t("detail.pick")}</p></div>`
        : `<div class="card"><div class="lbl">${t("detail.welcome")}</div><p style="margin:0 0 8px">${t("detail.welcome_1")}</p><p class="hint" style="margin:0">${t("detail.welcome_2")}</p></div>`;
      box.querySelectorAll(".pick-it").forEach(b => b.onclick = () => App.select(b.dataset.id, true));
      return;
    }
    const p = it.params, url = "/out/" + it.file.split("/").map(encodeURIComponent).join("/"), inp = it.inputs || {};
    const user = p.prompt || "", opt = it.final_prompt || "";
    const ext = it.mode === "upload" || it.mode === "edit";      // not made by LTX: no prompt / seed / generator settings
    const up = it.upload || {};
    const poseKept = inp.pose && inp.pose.kept ? "/libimg/" + inp.pose.kept : "";
    const cardState = (() => { try { return JSON.parse(localStorage.getItem("vs_detail_cards") || "{}"); } catch { return {}; } })();
    const cardOpen = (k, def) => (k in cardState ? cardState[k] : def) ? " open" : "";
    const promptCard = ext ? "" : opt ? `<details class="card cmp acc" data-card="prompt"${cardOpen("prompt", true)}><summary class="lbl">${t("detail.prompt_cmp")}</summary>
        <div class="cmpgrid">
          <div><div class="cmph"><b>${t("detail.user_prompt")}</b><small>${t("enh.words", { n: words(user) })}</small><button class="btn sm ghost" id="d_cp_user">${t("common.copy")}</button></div><div class="ptext">${esc(user)}</div></div>
          <div><div class="cmph"><b>${t("detail.gemma_prompt")}</b><small>${t("enh.words", { n: words(opt) })}${words(opt) > 200 ? " · " + t("enh.too_long") : ""}</small><button class="btn sm ghost" id="d_cp_opt">${t("common.copy")}</button></div><div class="ptext" id="d_opt">${markAdded(user, opt)}</div></div>
        </div>
        <div class="acts" style="margin-top:12px"><label class="tg slim" title="${esc(t("tip.detail.highlight"))}"><input type="checkbox" id="d_hl"><span class="sw"></span><span class="t">${t("detail.highlight")}</span></label>
          <button class="btn sm" id="d_useopt" title="${esc(t("tip.detail.use_opt"))}">${t("detail.use_opt")}</button><button class="btn sm" id="d_reroll" title="${esc(t("tip.detail.reroll"))}">${t("detail.reroll")}</button></div>
        ${isRefusal(opt) ? `<div class="hint warn">${t("enh.refusal")}</div>` : ""}
        <div class="hint">${t("detail.cmp_hint", { s: it.enh_seed ?? it.seed })}</div></details>`
      : `<details class="card acc" data-card="prompt"${cardOpen("prompt", true)}><summary class="lbl">${t("detail.prompt")}</summary><div class="cmph"><small>${t("enh.words", { n: words(user) })}</small><button class="btn sm ghost" id="d_cp_user">${t("common.copy")}</button></div><div class="ptext">${esc(user)}</div></details>`;
    const even = n => Math.round(n / 2) * 2, shortEdge = Math.min(it.w, it.h);
    const multPresets = [1.5, 2, 3, 4].map(m => {
      const tw = even(it.w * m), th = even(it.h * m), res = Math.min(tw, th), mp = fmt((tw * th) / 1e6, 1);
      return `<button type="button" class="advchip up_chip${m === 2 ? " rec on" : ""}" data-res="${res}" title="${esc(t("tip.detail.up_mult_lbl"))}"><b>${m}×${m === 2 ? " ★" : ""} · ${tw}×${th}</b><small>${t("detail.up_m_" + String(m).replace(".", "_"))} · ${mp} MP</small></button>`;
    }).join("");
    const fixedPresets = [[1080, "1080p"], [1440, "1440p"], [2160, "UHD"]].map(([r, lbl]) => {
      const s = r / shortEdge, tw = even(it.w * s), th = even(it.h * s), mp = fmt((tw * th) / 1e6, 1);
      return `<button type="button" class="advchip up_chip" data-res="${r}" title="${esc(t("tip.detail.up_fixed_lbl"))}"><b>${lbl} · ${tw}×${th}</b><small>${r}p · ${mp} MP</small></button>`;
    }).join("");
    const origId = it.upscaled_from || (it.mode === "upscale" ? p.source_video : null);
    const origItem = origId ? lib.find(x => x.id === origId) : null;
    const origLink = origId ? (origItem
      ? `<a href="#" data-go="${esc(origId)}">${esc(origItem.title || origId)}</a> (${origItem.w}×${origItem.h} → ${it.w}×${it.h})`
      : `${esc(p.src_rel || origId)}`) : "";
    const upChain = origId ? `<div class="chain"><span class="lbl">${t("detail.orig_video")}</span> ${origLink}</div>` : "";
    const ffRows = ff => ff ? [
      [t("detail.ff_format"), esc(ff.format || "-")],
      [t("detail.ff_vcodec"), `${esc(ff.vcodec || "-")}${ff.pix_fmt ? " · " + esc(ff.pix_fmt) : ""}${ff.v_fps ? " · " + ff.v_fps + " fps" : ""}${ff.v_bitrate_kbps ? " · " + ff.v_bitrate_kbps + " kbps" : ""}`],
      [t("detail.ff_acodec"), ff.acodec ? `${esc(ff.acodec)}${ff.sample_rate ? " · " + ff.sample_rate + " Hz" : ""}${ff.channels ? " · " + ff.channels + " ch" : ""}` : t("detail.silent")],
      [t("detail.ff_bitrate"), `${ff.bitrate_kbps ? ff.bitrate_kbps + " kbps" : "-"} · ${fmt(it.file_mb, 2)} MB`],
    ] : [[t("detail.ff_format"), "…"]];
    const howTxt = { keep: t("vu.how_keep"), remux: t("vu.how_remux"), audio: t("vu.how_audio"), full: t("vu.how_full") };
    const settingsCard = it.mode === "upload"
      ? `<details class="card acc" data-card="settings"${cardOpen("settings", true)}><summary class="lbl">${t("vu.card")}</summary>${dl([
        [t("vu.orig_name"), esc(up.orig_name || "-")], [t("vu.orig_size"), fmt(up.orig_mb || 0, 1) + " MB"],
        [t("vu.orig_codec"), esc([up.vcodec, up.bits > 8 ? up.bits + " bit" : "", up.hdr ? "HDR" : ""].filter(Boolean).join(" · ") || "-") + " / " + esc(up.acodec || t("detail.silent"))],
        [t("vu.processing"), esc(howTxt[up.how] || "-") + (up.hdr && up.how === "full" ? " · " + esc(t("vu.hdr_tonemapped")) : "")],
        [t("vu.flags"), [up.vfr ? t("vu.vfr") : "", up.rotation ? t("vu.rotated", { d: up.rotation }) : ""].filter(Boolean).join(" · ") || "-"]])}</details>`
      : it.mode === "edit" ? "" : it.mode === "upscale"
      ? `<details class="card acc" data-card="settings"${cardOpen("settings", false)}><summary class="lbl">${t("detail.up_settings")}</summary>${dl([
        [t("detail.model"), esc(p.seedvr2_model || "-")],
        [t("detail.up_target"), `${p.up_target_res || "-"}p → ${it.w}×${it.h}`],
        [t("detail.up_batch"), `${p.seedvr2_batch ?? 5} · ${t("detail.up_toverlap")}: ${p.seedvr2_temporal_overlap ?? 2}`],
        [t("detail.up_attn"), esc(p.seedvr2_attention || "sdpa") + (Array.isArray(it.notes) && it.notes.length ? ` (${esc(it.notes.join(", "))})` : "")],
        [t("detail.up_swap"), String(p.seedvr2_blocks_to_swap ?? 0)],
        [t("detail.up_tile"), `${p.seedvr2_vae_tile ?? 1024} / ${p.seedvr2_vae_overlap ?? 128}`],
        [t("detail.up_offload"), esc(p.seedvr2_offload || "cpu")],
        [t("detail.up_color"), esc(p.seedvr2_color || "lab")],
        [t("detail.codec"), `${p.container || "auto"} / ${p.codec || "auto"}${p.codec && p.codec !== "auto" ? " · CRF " + p.crf : ""}`]])}</details>`
      : `<details class="card acc" data-card="settings"${cardOpen("settings", false)}><summary class="lbl">${t("detail.gen_settings")}</summary>${dl([
        ["Sampler", p.sampler], ["CFG", p.cfg], ["Sigmas", esc(p.sigmas)], ["Upscale", p.upscale ? "×2 · Sigmas " + esc(p.up_sigmas) : t("common.off")], [t("detail.enhance"), p.enhance ? "Gemma" : t("common.off")],
        [t("detail.vae"), `${p.tile_size} / ${p.overlap} · ${t("detail.time")} ${p.temporal_size} / ${p.temporal_overlap}`], [t("detail.negative"), esc(p.negative)], ["LoRA", [p.lora1, p.lora2].filter(Boolean).join(", ") || "-"],
        [t("detail.codec"), `${p.container || "auto"} / ${p.codec || "auto"}${p.codec && p.codec !== "auto" ? " · CRF " + p.crf : ""}`]])}</details>`;
    const abpm = +((it.inputs && it.inputs.audio && it.inputs.audio.bpm) || p.audio_bpm || it.bpm || 0);
    const bpmTxt = abpm > 0 ? (abpm % 1 === 0 ? String(abpm) : fmt(abpm, 1)) : "";
    box.innerHTML = `
    <div class="dhead">
      <div class="player ${App.orient(it.w, it.h)}"><div class="vstage"><video class="active" controls playsinline preload="auto"${it.thumb ? ` poster="/thumb/${it.id}.jpg"` : ""} src="${url}"></video><video class="vstandby" controls playsinline preload="auto"></video></div>
        <div class="pbar"><label class="tg slim" title="${esc(t("tip.detail.repeat"))}"><input type="checkbox" id="d_loop" ${App.prefs().loop ? "checked" : ""}><span class="sw"></span><span class="t">${t("detail.repeat")}</span></label>
          <span class="grow"></span><button class="btn sm" id="d_fr_start" title="${esc(t("tip.frame.to_start"))}">${t("frame.to_start")}</button><button class="btn sm ghost" id="d_fr_end" title="${esc(t("tip.frame.to_end"))}">${t("frame.to_end")}</button><button class="btn sm ghost" id="d_fr_lib" title="${esc(t("frame.to_lib_tip"))}">${t("frame.to_lib")}</button></div></div>
      <div style="min-width:0">
        <div class="crumb">${t("detail.crumb")} / ${esc(it.id)}</div><div class="title-row"><h2 class="title" id="d_title" title="${esc(it.title || "")}">${esc(it.title) || t("lib.untitled")}</h2><button type="button" class="btn sm ghost" id="d_rename" title="${esc(t("detail.rename"))}">✎</button></div>
        <div class="pills"><span class="pill acc">${MODE[it.mode]}${it.upscale ? " · " + t("job.two_stage") : ""}</span>${inp.pose ? `<span class="pill">${t("pose.pill_" + inp.pose.source)}</span>` : ""}<span class="pill">${it.w}×${it.h}</span><span class="pill">${t("orient." + App.orient(it.w, it.h))}</span><span class="pill">${fmt(it.sec, 2)} s</span><span class="pill">${it.fps} fps</span><span class="pill">${it.frames} ${t("c.frames_word")}</span><span class="pill">${it.audio ? t("detail.with_sound") : t("detail.silent")}</span>${it.trim_failed ? `<span class="pill warn" title="${esc(t("detail.trim_failed_tip"))}">⚠ ${esc(t("detail.trim_failed"))}</span>` : ""}${bpmTxt ? `<span class="pill">${bpmTxt} BPM</span>` : ""}</div>
        <div class="rate" id="d_rate"></div>${chainHtml(it, ch)}${upChain}
        <div class="acts">${ext ? "" : `<button class="btn pri" id="d_load" title="${esc(t("tip.detail.load_all"))}">${t("detail.load_all")}</button><button class="btn" id="d_prompt" title="${esc(t("tip.detail.only_prompt"))}">${t("detail.only_prompt")}</button><button class="btn" id="d_seed" title="${esc(t("tip.detail.take_seed"))}">${t("detail.take_seed")}</button>`}
          <button class="btn" id="d_cont" title="${esc(t("tip.detail.continue"))}">${t("detail.continue")}</button>${inp.audio && inp.audio.file ? `<button class="btn" id="d_cont_aud" title="${esc(t("tip.detail.continue_audio"))}">${t("detail.continue_audio")}</button>` : ""}<button class="btn" id="d_editor" title="${esc(t("send.editor_tip"))}">✂ ${esc(t("send.editor"))} ▾</button>
          <a class="btn" href="${url}" download title="${esc(t("tip.detail.download"))}">${t("detail.download")}</a><button class="btn ghost danger" id="d_del" style="background:transparent;color:var(--err)" title="${esc(t("tip.detail.remove"))}">${t("detail.remove")}</button></div>
        <div class="d_meta_row">
          <select id="d_cat" title="${esc(t("img.category_lbl"))}">
            <option value="">${esc(t("ml.cat_none"))}</option>
            ${((typeof Images !== "undefined" && Images.getCats) ? Images.getCats() : []).map(c => `<option value="${esc(c.id)}"${it.category === c.id ? " selected" : ""}>${esc(Images.catName ? Images.catName(c) : c.name)}</option>`).join("")}
          </select>
          <input type="text" id="d_tags" title="${esc(t("meta.tags_tip"))}" value="${esc((it.tags || []).join(", "))}" placeholder="${esc(t("img.tags_lbl"))}">
          <button class="btn sm" id="d_meta_save" title="${esc(t("meta.save_tip"))}">${t("img.save_meta")}</button>
        </div>
        <div class="upbox">
          <span class="lbl">${t("mode.upscale")}</span>
          <select id="d_up_model" title="${esc(t("tip.detail.up_model"))}">
            <option value="seedvr2_ema_3b_fp8_e4m3fn.safetensors">SeedVR2 3B FP8</option>
            <option value="seedvr2_ema_3b_fp16.safetensors">SeedVR2 3B FP16</option>
            <option value="seedvr2_ema_7b_fp8_e4m3fn_mixed_block35_fp16.safetensors">SeedVR2 7B FP8</option>
            <option value="seedvr2_ema_7b_sharp_fp8_e4m3fn_mixed_block35_fp16.safetensors">SeedVR2 7B Sharp FP8</option>
          </select>
          <button class="btn pri" id="d_upscale" title="${esc(t("tip.detail.upscale_seedvr2"))}">✦ ${t("detail.upscale_seedvr2")}</button>
          <button class="btn sm ghost" id="d_up_cancel" style="color:var(--err)" title="${esc(t("tip.job.cancel"))}" hidden>${t("job.cancel")}</button>
          <span class="up_stat" id="d_up_stat"></span>
          <div class="up_presets">
            <div class="up_grp_lbl">${t("detail.up_mult_lbl")}</div>
            <div class="up_chips">${multPresets}</div>
            <div class="up_grp_lbl">${t("detail.up_fixed_lbl")}</div>
            <div class="up_chips">${fixedPresets}</div>
          </div>
          <details class="up_adv" id="d_up_adv"><summary title="${esc(t("tip.detail.up_params"))}">${t("detail.up_params")}</summary>
            <div class="up_grid">
              <label title="${esc(t("tip.detail.up_batch"))}">${t("detail.up_batch")}<select id="d_up_batch" title="${esc(t("tip.detail.up_batch"))}"><option value="1">1</option><option value="5">5</option><option value="9">9</option><option value="13" selected>13</option><option value="17">17</option><option value="21">21</option></select></label>
              <label title="${esc(t("tip.detail.up_swap"))}">${t("detail.up_swap")}<input type="number" id="d_up_swap" min="0" max="36" step="1" value="0" title="${esc(t("tip.detail.up_swap"))}"></label>
              <label title="${esc(t("tip.detail.up_attn"))}"><span class="up_lbl_row">${t("detail.up_attn")} <span id="d_up_attn_st" style="font-size:10px"></span></span><select id="d_up_attn" title="${esc(t("tip.detail.up_attn"))}"><option value="sdpa"${(O.default_attention || "sdpa") === "sdpa" ? " selected" : ""}>sdpa</option><option value="sageattn_2"${O.default_attention === "sageattn_2" ? " selected" : ""}>sageattn_2</option><option value="flash_attn_2">flash_attn_2</option></select></label>
              <label title="${esc(t("tip.detail.up_tile"))}">${t("detail.up_tile")}<select id="d_up_tile" title="${esc(t("tip.detail.up_tile"))}"><option value="512">512 / 64</option><option value="768" selected>768 / 64</option><option value="1024">1024 / 128</option></select></label>
              <label title="${esc(t("tip.detail.up_toverlap"))}">${t("detail.up_toverlap")}<select id="d_up_toverlap" title="${esc(t("tip.detail.up_toverlap"))}"><option value="0">0</option><option value="1">1</option><option value="2" selected>2</option><option value="4">4</option></select></label>
              <label title="${esc(t("tip.detail.up_offload"))}">${t("detail.up_offload")}<select id="d_up_offload" title="${esc(t("tip.detail.up_offload"))}"><option value="cpu" selected>cpu</option><option value="none">none (VRAM)</option></select></label>
              <label title="${esc(t("tip.detail.up_color"))}">${t("detail.up_color")}<select id="d_up_color" title="${esc(t("tip.detail.up_color"))}"><option value="lab" selected>lab</option><option value="wavelet">wavelet</option><option value="wavelet_adaptive">wavelet_adaptive</option><option value="hsv">hsv</option><option value="adain">adain</option><option value="none">none</option></select></label>
            </div>
          </details>
        </div>
        <div class="lin-strip" data-lin-strip="video:${esc(it.id)}" data-lin-pose="${esc(poseKept)}"></div>
      </div>
    </div>
    <div class="cards">
      ${promptCard}
      <details class="card acc" data-card="props"${cardOpen("props", true)}><summary class="lbl">${t("detail.props")}</summary>${dl([
      [t("detail.file"), esc(it.file)], [t("detail.size"), fmt(it.file_mb, 2) + " MB"], ...(ext ? [] : [[t("detail.model"), esc(it.mode === "upscale" ? (p.seedvr2_model || "SeedVR2") : p.checkpoint)], ["Seed", it.seed]]), [t("detail.resolution"), `${it.w}×${it.h}${it.upscale ? ` (${t("detail.base")} ${it.w / 2}×${it.h / 2})` : ""}`],
      [t("detail.duration"), fmt(it.sec, 2) + " s · " + it.frames + " " + t("c.frames_word")], ...(origId ? [[t("detail.orig_video"), origLink]] : []), ...(it.cont ? [[t("detail.cont_from"), esc(it.cont.source_id) + " · " + t("detail.cont_overlap", { n: it.cont.overlap, m: it.cont.new_frames }) + (it.cont.joined ? "" : " · " + t("detail.cont_not_joined"))]] : []), ...((p.mode === "a2v" && p.audio_file) || (it.inputs && it.inputs.audio) ? (() => {
        const au = (it.inputs && it.inputs.audio) || {}, af = au.file || p.audio_file;
        const as = +(au.start ?? p.audio_start ?? 0), ae = +(au.end ?? (as + it.sec)), astr = +(au.strength ?? p.audio_strength ?? 1);
        const aurl = "/aud/" + encodeURIComponent(af);
        return [[t("a2v.title"), `<a href="${aurl}" target="_blank" download="${esc(af)}">${esc(af)}</a> · <b>${tc(as)} - ${tc(ae)}</b> (${fmt(ae - as, 2)} s · ${t("a2v.strength")} ${fmt(astr, 2)}${bpmTxt ? ` · <b>${bpmTxt} BPM</b>` : ""})<br><audio class="aud-mini" controls preload="metadata" src="${aurl}#t=${as},${ae}"></audio>`]];
      })() : []), ["FPS", it.fps], [t("detail.sound"), it.audio ? t("common.yes") : t("common.no")], [t("detail.created"), I18N.date(it.created)]])}</details>
    </div>
    <div class="cards">
      <details class="card acc" data-card="lineage"${cardOpen("lineage", true)}><summary class="lbl">${t("lin.title")}</summary><div data-lin-card="video:${esc(it.id)}" data-lin-reveal="1"></div></details>
    </div>
    <div class="cards">
      ${settingsCard}
      ${ext ? "" : `<details class="card acc" data-card="metrics"${cardOpen("metrics", false)}><summary class="lbl">${t("detail.metrics")}</summary>${dl([
        [t("detail.runtime"), fmt(it.wall_s, 1) + " s"], [t("detail.vram_peak"), fmt(it.vram_peak, 2) + " GiB"], [t("detail.ram_peak"), fmt(it.ram_peak, 1) + " GiB"], [t("detail.rss"), fmt(it.rss_peak, 1) + " GiB"], [t("detail.gpu_avg"), (it.util_avg ?? "-") + " %"]])} </details>`}
    </div>
    <div class="cards">
      <details class="card acc" id="d_ffprobe_card" data-card="ffprobe"${cardOpen("ffprobe", false)}><summary class="lbl">${t("detail.ffprobe")}</summary><div id="d_ffprobe">${dl(ffRows(it.ffprobe))}</div></details>
    </div>`;
    box.querySelectorAll("details.card[data-card]").forEach(d => d.ontoggle = () => {
      cardState[d.dataset.card] = d.open;
      try { localStorage.setItem("vs_detail_cards", JSON.stringify(cardState)); } catch { }
    });
    const startRename = () => {
      const h2 = $("d_title"), btn = $("d_rename"); if (!h2 || h2.hidden) return;
      const inp = document.createElement("input"); inp.type = "text"; inp.className = "title-edit"; inp.value = it.title || ""; inp.maxLength = 120;
      h2.hidden = true; if (btn) btn.hidden = true;
      h2.parentNode.insertBefore(inp, h2); inp.focus(); inp.select();
      let done = false;
      const finish = async save => {
        if (done) return; done = true;
        const nv = inp.value.trim();
        inp.remove(); h2.hidden = false; if (btn) btn.hidden = false;
        if (save && nv && nv !== (it.title || "")) {
          try {
            const r = await post("/api/library/rename", { id: it.id, title: nv });
            it.title = r.title; h2.textContent = r.title; h2.title = r.title;
            toast(t("detail.renamed")); App.reloadLib();
          } catch (e) { toast(e.message, true); }
        }
      };
      inp.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); finish(true); } else if (e.key === "Escape") finish(false); };
      inp.onblur = () => finish(true);
    };
    $("d_rename").onclick = startRename;
    $("d_title").ondblclick = startRename;
    if ($("d_meta_save")) $("d_meta_save").onclick = async () => {
      try {
        await post("/api/library/update", { id: it.id, category: $("d_cat").value, tags: $("d_tags").value });
        await App.reloadLib();
        toast(t("img.saved"));
      } catch (e) { toast(e.message, true); }
    };
    Lineage.fill(box);
    const player = setupPingPongPlayer(box, !!App.prefs().loop, url, it);
    renderRate();
    if (play && player) player.play().catch(() => { });
    $("d_loop").onchange = e => { if (player) player.setLoop(e.target.checked); App.setPref("loop", e.target.checked); };
    box.querySelectorAll("[data-go]").forEach(a => a.onclick = e => { e.preventDefault(); App.select(a.dataset.go, true); });
    if (!it.ffprobe) {
      fetch("/api/library/probe?id=" + encodeURIComponent(it.id)).then(r => r.json()).then(d => {
        if (d && d.ffprobe && selId === it.id && $("d_ffprobe")) {
          it.ffprobe = d.ffprobe;
          $("d_ffprobe").innerHTML = dl(ffRows(d.ffprobe));
        }
      }).catch(() => { });
    }
    $("d_fr_start").onclick = () => frameTo("start"); $("d_fr_end").onclick = () => frameTo("end");
    $("d_fr_lib").onclick = () => frameToLib();
    if ($("d_load")) $("d_load").onclick = async () => { await setCfg({ ...p, seed_random: false }); persist(); scheduleCheck(); toast(t("detail.loaded")); };
    $("d_cont").onclick = () => continueFrom(it.id);
    if ($("d_cont_aud")) $("d_cont_aud").onclick = () => continueWithAudio(it.id);
    $("d_editor").onclick = () => Actions.sendAt($("d_editor"), { type: "video", id: it.id });
    Menu.bind(box.querySelector(".vstage"), () => Actions.video(it.id));
    let upRes = even(shortEdge * 2);
    const syncUpSwap = () => {
      const is7b = $("d_up_model").value.includes("7b");
      $("d_up_swap").value = is7b && upRes >= 1440 ? "12" : "0";
    };
    box.querySelectorAll(".up_chip").forEach(b => b.onclick = () => {
      box.querySelectorAll(".up_chip").forEach(x => x.classList.remove("on"));
      b.classList.add("on");
      upRes = +b.dataset.res;
      syncUpSwap();
    });
    const syncUpAttn = () => {
      const m = $("d_up_attn").value, stEl = $("d_up_attn_st"), caps = (O && O.attention_caps) || { sdpa: true };
      const ok = !!caps[m];
      stEl.textContent = m === "sdpa" ? "" : ok ? `· ${t("detail.up_attn_ok")}` : `· ${t("detail.up_attn_fb")}`;
      stEl.style.color = ok ? "var(--ok, #3fb27f)" : "var(--warn, #e5a93c)";
    };
    $("d_up_attn").onchange = syncUpAttn;
    syncUpAttn();
    $("d_up_model").onchange = () => {
      $("d_up_batch").value = $("d_up_model").value.includes("7b") ? "5" : "13";
      syncUpSwap();
    };
    $("d_upscale").onclick = async () => {
      try {
        const c = cfg(), tile = +$("d_up_tile").value || 768;
        await post("/api/create/upscale", {
          source_video: it.id,
          resolution: upRes,
          seedvr2_model: $("d_up_model").value,
          batch_size: +$("d_up_batch").value || 13,
          blocks_to_swap: +$("d_up_swap").value || 0,
          attention_mode: $("d_up_attn").value,
          vae_tile_size: tile,
          vae_tile_overlap: tile <= 768 ? 64 : 128,
          temporal_overlap: +$("d_up_toverlap").value,
          offload_device: $("d_up_offload").value,
          color_correction: $("d_up_color").value,
          container: c.container, codec: c.codec, crf: c.crf,
          port: c.port, server_args: c.server_args, ram_guard: c.ram_guard, timeout: c.timeout,
        });
        toast(t("detail.upscale_queued"));
        poll();
      } catch (e) { toast(e.message, true, e.hint); }
    };
    $("d_up_cancel").onclick = async () => {
      const up = activeUpscaleJob();
      if (up) { await post("/api/create/cancel", { id: up.id }); poll(); }
    };
    syncUpscaleBox();
    if ($("d_prompt")) $("d_prompt").onclick = () => { $("c_prompt").value = p.prompt; onInput(); toast(t("detail.prompt_taken")); };
    if ($("d_seed")) $("d_seed").onclick = () => { $("c_seed").value = it.seed; $("c_seed_random").checked = false; onInput(); toast(t("detail.seed_taken", { s: it.seed })); };
    $("d_del").onclick = async () => { if ((await App.confirm(t("detail.confirm_remove") + await Lineage.usedNote(["video:" + it.id]), t("detail.remove"), t("detail.remove")))) { await post("/api/library/delete", { id: it.id }); selId = null; App.reloadLib(); } };
    if ($("d_cp_user")) $("d_cp_user").onclick = () => copy(user);
    if (opt) {
      $("d_cp_opt").onclick = () => copy(opt);
      $("d_hl").onchange = e => $("d_opt").classList.toggle("hl", e.target.checked);
      $("d_useopt").onclick = async () => { await setCfg({ ...p, prompt: opt, enhance: false, seed_random: false }); persist(); scheduleCheck(); toast(t("detail.use_opt_done")); };
      $("d_reroll").onclick = async () => { await setCfg({ ...p, enhance: true, seed_random: false, enh_seed_follow: false, enh_seed: Math.floor(Math.random() * 4294967296) }); persist(); scheduleCheck(); toast(t("detail.reroll_done")); };
    }
  }

  /* ------------------------------------------------ rating + takes of the same prompt (keyboard: see onKey) */
  let autoplay = false;                  // set by keyboard navigation: the next detail view starts playing
  function renderRate() {
    const box = $("d_rate"), it = selId && App.getLib().find(i => i.id === selId); if (!box || !it) return;
    const n = App.nav(it.id), rej = n.stack.filter(i => i.rating === -1);
    const inCmp = Compare.has(it.id);
    const sig = JSON.stringify([it.id, it.rating, n.si, n.stack.length, rej.length, inCmp, I18N.lang()]); if (box.dataset.sig === sig) return; box.dataset.sig = sig;
    box.innerHTML = `<button class="btn sm rk${it.rating === 1 ? " on" : ""}" id="d_keep" title="${esc(t("tip.detail.keep"))}">★ ${t("detail.keep")}</button>`
      + `<button class="btn sm rr${it.rating === -1 ? " on" : ""}" id="d_rej" title="${esc(t("tip.detail.reject"))}">✕ ${t("detail.reject")}</button>`
      + (n.stack.length > 1 ? `<span class="tnav"><button class="btn sm ghost" id="d_prev" title="${esc(t("meta.take_prev_tip"))}" ${n.si <= 0 ? "disabled" : ""}>‹</button><span>${t("detail.take_n", { i: n.si + 1, n: n.stack.length })}</span><button class="btn sm ghost" id="d_next" title="${esc(t("meta.take_next_tip"))}" ${n.si >= n.stack.length - 1 ? "disabled" : ""}>›</button></span>` : "")
      + `<button class="btn sm${inCmp ? " rk on" : ""}" id="d_cmp" title="${esc(t("tip.cmp.add"))}">${inCmp ? "✓ " + t("cmp.added") : "＋ " + t("cmp.add")}</button>`
      + (n.stack.length > 1 ? `<button class="btn sm" id="d_cmpstack" title="${esc(t("tip.cmp.stack"))}">${t("cmp.stack", { n: Math.min(4, n.stack.length) })}</button>` : "")
      + (n.stack.length > 4 ? `<button class="btn sm" id="d_cmpall" title="${esc(t("tip.cmp.all"))}">${t("cmp.all", { n: n.stack.length })}</button>` : "")
      + (rej.length ? `<button class="btn sm ghost rmrej" id="d_rmrej">${t("detail.remove_rejected", { n: rej.length })}</button>` : "")
      + `<button type="button" class="btn sm ghost keys-btn" id="d_keys_btn" title="${esc(t("meta.keys_tip"))}">⌨ ${t("keys.btn")}</button>`;
    $("d_keep").onclick = () => rateToggle(1); $("d_rej").onclick = () => rateToggle(-1);
    if ($("d_prev")) { $("d_prev").onclick = () => step("stack", -1); $("d_next").onclick = () => step("stack", 1); }
    if ($("d_rmrej")) $("d_rmrej").onclick = () => removeRejected();
    $("d_cmp").onclick = () => Compare.toggle(it.id);
    if ($("d_cmpstack")) $("d_cmpstack").onclick = () => Compare.open(stackPick(n, 4));
    if ($("d_cmpall")) $("d_cmpall").onclick = () => Compare.open(stackPick(n, n.stack.length));
    if ($("d_keys_btn")) $("d_keys_btn").onclick = () => App.showKeys("video");
  }
  // up to `lim` takes of the stack for comparing: kept ones first, then this one, then its neighbours; rejected ones last
  function stackPick(n, lim = 4) {
    const rank = i => (i.rating === 1 ? 0 : i.id === selId ? 1 : i.rating === -1 ? 3 : 2);
    const order = n.stack.map((i, k) => ({ i, k })).sort((a, b) => rank(a.i) - rank(b.i) || Math.abs(a.k - n.si) - Math.abs(b.k - n.si));
    return order.slice(0, lim).map(o => o.i.id);
  }
  async function frameToLib() {
    const v = $("detail").querySelector("video.active") || $("detail").querySelector("video"); if (!v || !v.videoWidth) return;
    v.pause();
    const c = document.createElement("canvas"); c.width = v.videoWidth; c.height = v.videoHeight; c.getContext("2d").drawImage(v, 0, 0);
    const data = c.toDataURL("image/png"), at = v.currentTime;
    try {
      await post("/api/images/upload", { name: `frame_${selId}_${Math.round(at * 1000)}ms.png`, data, category: "frames", source: "frame_grab" });
      if (typeof Images !== "undefined") Images.reloadLib();
      toast(t("frame.saved_lib"));
    } catch (e) { toast(e.message, true); }
  }
  /* ------------------------------------------------ current frame of the player -> start / end image */
  async function frameTo(kind) {
    const v = $("detail").querySelector("video.active") || $("detail").querySelector("video"); if (!v || !v.videoWidth) return;
    v.pause();
    const c = document.createElement("canvas"); c.width = v.videoWidth; c.height = v.videoHeight; c.getContext("2d").drawImage(v, 0, 0);
    const blob = await new Promise(r => c.toBlob(r, "image/png")), at = v.currentTime;
    const f = new File([blob], `frame_${selId}_${Math.round(at * 1000)}ms.png`, { type: "image/png" });
    if (kind === "end") { if (mode !== "flf") setMode("flf"); } else if (mode !== "i2v" && mode !== "flf") setMode("i2v");
    await pickImage(kind, f);
    toast(t("frame.done", { s: fmt(at, 2), where: t(kind === "start" ? "c.start_image" : "c.end_image") }));
  }
  function rateToggle(r) { const it = App.getLib().find(i => i.id === selId); if (it) App.rate(it.id, it.rating === r ? 0 : r); }
  function step(scope, d) {
    if (!selId) {
      const n = App.nav(null), nx = d > 0 ? n.flat[0] : n.flat[n.flat.length - 1];
      if (nx) { autoplay = true; App.select(nx.id, true); }
      return;
    }
    const n = App.nav(selId), list = scope === "stack" ? n.stack : n.flat, i = scope === "stack" ? n.si : n.fi, nx = list[i + d];
    if (nx) { autoplay = true; App.select(nx.id, true); }
  }
  async function removeRejected() {
    const n = App.nav(selId), rej = n.stack.filter(i => i.rating === -1); if (!rej.length) return;
    if (!(await App.confirm(t("detail.confirm_remove_rejected", { n: rej.length }) + await Lineage.usedNote(rej.map(i => "video:" + i.id)), t("detail.remove"), t("detail.remove")))) return;
    const cur = App.getLib().find(i => i.id === selId), keep = n.stack.find(i => i.rating !== -1);
    if (cur && cur.rating === -1 && keep) App.select(keep.id);
    await App.removeMany(rej.map(i => i.id));
  }
  // Shortcuts. Ctrl+Enter works everywhere; the others only when no text field has the focus.
  function onKey(e) {
    if ($("tab-create").hidden || document.querySelector(".modal:not([hidden])")) return;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); go(); return; }
    const tg = e.target, typing = tg.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(tg.tagName);
    if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
    if (!selId) {
      if (e.key === "ArrowDown") { e.preventDefault(); step("all", 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); step("all", -1); }
      return;
    }
    const v = $("detail").querySelector("video.active") || $("detail").querySelector("video");
    const act = {
      ArrowLeft: () => step("stack", -1), ArrowRight: () => step("stack", 1), ArrowUp: () => step("all", -1), ArrowDown: () => step("all", 1),
      "1": () => rateToggle(1), "0": () => rateToggle(-1), x: () => rateToggle(-1),
      c: () => Compare.toggle(selId), f: () => frameTo("start"),
      " ": () => { if (v && tg !== v) v.paused ? v.play().catch(() => { }) : v.pause(); },
      Delete: () => { const b = $("d_del"); if (b) b.click(); },
    }[e.key];
    if (!act || (e.key === " " && tg === v)) return;
    e.preventDefault(); act();
  }

  /* ------------------------------------------------ runtime estimate, fitted to the runs in this library */
  // wall time ~ a * (W*H*frames / 1e6) + b for plain jobs; 2-stage, continuation and Gemma jobs get a median factor of their own.
  let etaM = null, etaLib = null;
  const work = (w, h, f) => w * h * f / 1e6;
  const median = a => { const s = [...a].sort((x, y) => x - y); return s.length ? s[s.length >> 1] : 0; };
  function lsq(ps) {
    const n = ps.length; if (n < 3) return null;
    let sx = 0, sy = 0, sxx = 0, sxy = 0; for (const p of ps) { sx += p.x; sy += p.y; sxx += p.x * p.x; sxy += p.x * p.y; }
    const d = n * sxx - sx * sx; if (!d) return null;
    const a = (n * sxy - sx * sy) / d; return { a, b: (sy - a * sx) / n };
  }
  function etaModel() {
    const lib = App.getLib(); if (etaLib === lib) return etaM; etaLib = lib; etaM = null;
    const pts = lib.filter(i => i.wall_s > 0 && i.params).map(i => ({ x: work(i.w, i.h, i.params.frames || i.frames), y: i.wall_s, up: !!i.upscale, cont: i.mode === "cont", enh: !!i.params.enhance }));
    let base = pts.filter(p => !p.up && !p.cont && !p.enh); if (base.length < 3) base = pts.filter(p => !p.up && !p.cont);
    let m = lsq(base); if (!m) return null;
    const res = base.map(p => Math.abs(p.y - (m.a * p.x + m.b))), lim = 3 * median(res) + 1;     // refit once without outliers (cold first jobs)
    m = lsq(base.filter((p, k) => res[k] <= lim)) || m;
    if (m.a <= 0) return null;
    const ratio = sel => { const r = pts.filter(sel).map(p => p.y / Math.max(1, m.a * p.x + m.b)); return r.length >= 2 ? median(r) : 1; };
    etaM = { ...m, up: ratio(p => p.up && !p.cont), cont: ratio(p => p.cont && !p.up), enh: ratio(p => p.enh && !p.up && !p.cont) };
    return etaM;
  }
  function estimate(j) {               // j: {kind, w, h, frames, upscale, mode, enhance}
    if (j.kind === "preview") return 15;
    if (j.kind === "pose") return 45;
    if (j.kind === "upscale") return null;
    const m = etaModel(); if (!m) return null;
    return Math.max(5, (m.a * work(j.w, j.h, j.frames) + m.b) * (j.upscale ? m.up : 1) * (j.mode === "cont" ? m.cont : 1) * (j.enhance ? m.enh : 1));
  }
  const dur = s => s < 90 ? fmt(s, 0) + " s" : fmt(s / 60, 1) + " min";
  const clock = ms => new Date(ms).toLocaleTimeString(I18N.lang(), { hour: "2-digit", minute: "2-digit" });
  let lastFrames = 0;                    // frame count of the current form, from the last /api/create/check
  function queueLeft() {
    let left = 0;
    for (const j of st.jobs) {
      if (j.status !== "running" && j.status !== "queued") continue;
      const e = estimate(j); if (e == null) return null;
      left += j.status === "running" ? Math.max(0, e - (Date.now() / 1000 - j.t0)) : e;
    }
    return left;
  }
  function goInfo() {
    const sx = App.getStatus(), busy = st && (st.running || st.queued), parts = [];
    if (busy) {
      parts.push(t("c.busy", { r: st.running ? 1 : 0, q: st.queued }));
      const left = queueLeft(); if (left != null) parts.push(t("eta.queue_done", { t: clock(Date.now() + left * 1000) }));
    } else if (!(sx && sx.server.alive)) parts.push(t("c.auto_start"));
    const n = Math.max(1, +$("c_count").value || 1);
    const e = lastFrames && estimate({ kind: "video", w: +$("c_width").value, h: +$("c_height").value, frames: lastFrames, upscale: $("c_upscale").checked, mode, enhance: $("c_enhance").checked });
    if (e) parts.push(t(n > 1 ? "eta.next_n" : "eta.next", { s: dur(e * n), n }));
    $("c_goinfo").textContent = parts.join(" · ");
  }

  /* ------------------------------------------------ tab title progress + notification when a job ends in a background tab */
  const BASE_TITLE = document.title;
  let doneMark = "";
  function titleProgress() {
    const run = st.jobs.find(j => j.status === "running");
    document.title = run ? `[${run.pct ? Math.round(run.pct) + "%" : "…"}${st.queued ? " +" + st.queued : ""}] ${BASE_TITLE}` : (doneMark ? doneMark + " " + BASE_TITLE : BASE_TITLE);
  }
  function notify(ok, j) {
    if (!document.hidden) return;
    doneMark = ok ? "✓" : "✕";
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    try { new Notification(t(ok ? "notify.done" : "notify.failed"), { body: j.prompt.slice(0, 80), tag: "vs-job", silent: false }); } catch (e) { }
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden && doneMark) { doneMark = ""; if (st) titleProgress(); } });

  /* ------------------------------------------------ polling */
  async function poll() {
    try {
      st = await get("/api/create/state");
      for (const j of st.jobs) {
        const was = prevStatus[j.id];
        if (was && was !== "error" && j.status === "error" && j.kind === "video") { toast(t("job.failed_toast", { p: j.prompt.slice(0, 40), m: jobErr(j) }), true); notify(false, j); }
        if (j.kind === "video" && was && was !== "ok" && j.status === "ok") { pendingSel = j.id; notify(true, j); }
        prevStatus[j.id] = j.status;
      }
      if (pendingSel && App.getLib().some(i => i.id === pendingSel)) { const id = pendingSel; pendingSel = null; App.select(id, true, true); }   // a finished job must not end wide mode
      renderJobs(); checkPreview(); titleProgress(); goInfo();
      placePending();
    } catch (e) { }
    clearTimeout(timer); timer = setTimeout(poll, st && (st.running || st.queued) ? 700 : 2500);
  }
  async function go() {
    const c = cfg();
    if (!c.prompt.trim()) {
      toast(t("c.need_prompt"), true);
      const p = $("c_prompt");
      if (p) { p.focus(); p.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
      return;
    }
    if ("Notification" in window && Notification.permission === "default") Notification.requestPermission().catch(() => { });   // for "job done" in a background tab
    try { await flush(true); const r = await post("/api/create/submit", c); Layout.wide(false); remember(r.ids); if (r.notes && r.notes.length) toast(r.notes.map(I18N.msg).join(" ")); clearTimeout(timer); poll(); }
    catch (e) { toast(e.message, true); }
  }

  /* ------------------------------------------------ init */
  function fillSelect(id, list, keep, none) {
    const el = $(id), cur = keep != null ? keep : el.value;
    el.innerHTML = (none ? `<option value="">${t("common.none")}</option>` : "") + list.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
    if (cur && ![...el.options].some(o => o.value === cur)) el.insertAdjacentHTML("beforeend", `<option value="${esc(cur)}">${esc(cur)} ${t("c.missing")}</option>`);
    el.value = cur || (el.options[0] ? el.options[0].value : "");
  }
  async function init() {
    Fit.init();
    const j = await get("/api/options"); D = j.defaults; O = j.options;
    let saved = {}, dr = null;
    await LastSave.restore("draft", "/api/draft");
    try { dr = await get("/api/draft"); rev = dr.rev; } catch (e) { rev = -1; }      // unread: a save asks first
    if (dr && dr.data && Object.keys(dr.data).length) saved = dr.data;
    else { try { saved = JSON.parse(localStorage.getItem(LS) || "{}"); } catch (e) { } }
    const c = { ...D, ...migrate(saved) };
    // drafts that still hold the factory values follow COMFYUI_PORT / COMFYUI_EXTRA_ARGS from .env
    if (c.port === 8189) c.port = D.port;
    if (!c.server_args) c.server_args = D.server_args;
    c.text_encoder = encoderOr(c.text_encoder);
    fillSelect("c_sampler", O.samplers, c.sampler); fillSelect("c_checkpoint", O.checkpoints, c.checkpoint); fillSelect("c_text_encoder", O.text_encoders, c.text_encoder);
    fillSelect("c_upscale_model", O.upscale_models, c.upscale_model); fillSelect("c_lora1", O.loras, c.lora1, true); fillSelect("c_lora2", O.loras, c.lora2, true);
    if (!O.loras.length) $("c_lorahint").textContent = t("c.no_loras");
    fillSource(c.source_video); fillOverlap(24, c.cont_overlap);
    posePanel = PosePanel.create({ mount: $("c_pose"), video: true, setSize: (w, h) => { $("c_width").value = w; $("c_height").value = h; syncFormatSelects(w, h); onInput(); }, available: () => O.pose, audio: () => mode === "a2v", onChange: poseChanged,
      target: () => ({ ...target(), fps: +$("c_fps").value || 24, seconds: lenMode === "frames" ? (+$("c_frames_in").value || 121) / (+$("c_fps").value || 24) : parseFloat($("c_seconds").value) || 5 }) });
    await setCfg(c);
    await refreshCont(false);
    // no draft on the studio yet: a form restored from this browser's mirror is saved now; an untouched form has nothing
    // to save, so it shows no status instead of a "saving" that never ends
    if (!dr) dstat("error");                                // studio draft unreadable: never overwrite it from here
    else if (dr.rev) dstat("saved");
    else if (Object.keys(saved).length) persist();
    else dstat("none");
    document.querySelectorAll("#cpb input, #cpb select, #cpb textarea").forEach(el => { if (!el.classList.contains("kf_sec") && !el.classList.contains("kf_str") && el.id !== "c_seconds_r" && !el.closest(".pp")) el.addEventListener("input", onInput); });
    $("c_mode").querySelectorAll("button").forEach(b => b.onclick = () => setMode(b.dataset.mode));
    $("c_lenmode").querySelectorAll("button").forEach(b => b.onclick = () => setLenMode(b.dataset.lm));
    for (const k of ["aspect", "longside"]) $("c_" + k).addEventListener("input", () => { applySize(); onInput(); });
    $("c_upscale").addEventListener("input", () => { applySize(); onInput(); });
    $("c_swap").onclick = swapSize;
    $("c_seconds_r").addEventListener("input", e => { $("c_seconds").value = e.target.value; onInput(); });
    $("c_dice").onclick = () => { $("c_seed").value = Math.floor(Math.random() * 4294967296); $("c_seed_random").checked = false; onInput(); };
    $("c_enh_dice").onclick = () => { $("c_enh_seed").value = Math.floor(Math.random() * 4294967296); $("c_enh_seed_follow").checked = false; onInput(); };
    $("c_reset").onclick = async () => {
      if (await App.confirm(t("c.confirm_reset"))) { await post("/api/draft/snapshot", { data: cfg(), label: "before_reset" }).catch(() => { }); await setCfg({ ...D, image_start: "", image_end: "", keyframes: [], mode: "t2v" }); persist(); scheduleCheck(); }
    };
    if ($("c_pcopy")) $("c_pcopy").onclick = () => { const v = $("c_prompt").value; if (v) copy(v); };
    if ($("c_pclr")) $("c_pclr").onclick = () => { if ($("c_prompt").value) { $("c_prompt").value = ""; onInput(); $("c_prompt").focus(); } };
    for (const kind of IMGS) {
      const drop = $("c_drop_" + kind), file = $("c_file_" + kind);
      drop.onclick = () => file.click(); file.onchange = () => { pickImage(kind, file.files[0]); file.value = ""; };
      drop.ondragenter = e => { e.preventDefault(); drop.classList.add("dragover"); };
      drop.ondragover = e => { e.preventDefault(); drop.classList.add("dragover"); };
      drop.ondragleave = e => { if (!drop.contains(e.relatedTarget)) drop.classList.remove("dragover"); };
      drop.ondrop = e => { e.preventDefault(); drop.classList.remove("dragover"); pickImage(kind, e.dataTransfer.files[0]); };
      $("c_fitbtn_" + kind).onclick = () => openFit(kind);
      if ($("c_clr_" + kind)) $("c_clr_" + kind).onclick = () => { setImg(kind, "", null, Fit.defaults()); persist(); scheduleCheck(); };
    if ($("c_to_end_start")) $("c_to_end_start").onclick = () => copyFrameTo("end", imgs.start);
    if ($("c_to_kf_start")) $("c_to_kf_start").onclick = () => copyFrameTo("kf", imgs.start);
    if ($("c_to_start_end")) $("c_to_start_end").onclick = () => copyFrameTo("start", imgs.end);
    if ($("c_to_kf_end")) $("c_to_kf_end").onclick = () => copyFrameTo("kf", imgs.end);
      $("c_paste_" + kind).onclick = () => pasteButton(kind);
      if ($("c_lib_" + kind)) $("c_lib_" + kind).onclick = () => Images.openPicker({
        title: t("img.picker_title"),
        multi: false,
        onPick: it => useGeneratedImage(kind, it.file, it.w, it.h),
      });
      drop.onmouseenter = () => { hoverKind = kind; }; drop.onmouseleave = () => { hoverKind = null; };
    }
    const audDrop = $("c_drop_aud"), audFile = $("c_file_aud");
    audDrop.onclick = () => audFile.click(); audFile.onchange = () => { pickAudio(audFile.files[0]); audFile.value = ""; };
    audDrop.ondragenter = e => { e.preventDefault(); audDrop.classList.add("dragover"); };
    audDrop.ondragover = e => { e.preventDefault(); audDrop.classList.add("dragover"); };
    audDrop.ondragleave = e => { if (!audDrop.contains(e.relatedTarget)) audDrop.classList.remove("dragover"); };
    audDrop.ondrop = e => { e.preventDefault(); audDrop.classList.remove("dragover"); pickAudio(e.dataTransfer.files[0]); };
    $("c_aud_clr").onclick = () => { setAudio("", null); persist(); scheduleCheck(); };
    $("c_aud_set_dur").onclick = setVideoDurationFromSelection;
    $("c_aud_match").onclick = matchAudioDuration;
    const onAudStart = ev => {
      if (!aud.file) { onInput(); return; }
      const s = Math.max(0, parseFloat($("c_aud_start").value) || 0);
      const len = Math.max(0.3, Math.min(20.0, parseFloat($("c_seconds").value) || 5));
      syncAudioInputs(s, s + len, ev.type === "input"); persist(); scheduleCheck();
    };
    const onAudEnd = ev => {
      if (!aud.file) return;
      const s = Math.max(0, parseFloat($("c_aud_start").value) || 0);
      const e = Math.max(s + 0.3, parseFloat($("c_aud_end").value) || (s + 5));
      syncAudioInputs(s, e, ev.type === "input"); persist(); scheduleCheck();
    };
    $("c_aud_start").addEventListener("input", onAudStart);
    $("c_aud_start").addEventListener("change", onAudStart);
    $("c_aud_end").addEventListener("input", onAudEnd);
    $("c_aud_end").addEventListener("change", onAudEnd);
    const nudgeAud = (which, df) => {
      if (!aud.file) return;
      const fps = +$("c_fps").value || 24, stepS = df / fps;
      const { s, e, len } = audRange();
      if (which === "s") syncAudioInputs(s + stepS, s + stepS + len);
      else syncAudioInputs(s, e + stepS);
      persist(); scheduleCheck();
    };
    [["c_aud_s_m8", "s", -8], ["c_aud_s_m1", "s", -1], ["c_aud_s_p1", "s", 1], ["c_aud_s_p8", "s", 8],
    ["c_aud_e_m8", "e", -8], ["c_aud_e_m1", "e", -1], ["c_aud_e_p1", "e", 1], ["c_aud_e_p8", "e", 8]].forEach(([id, w, df]) => {
      if ($(id)) $(id).onclick = () => nudgeAud(w, df);
    });
    $("c_aud_strength").addEventListener("input", onInput);
    const waveCv = $("c_aud_wave"), audPl = $("c_aud_player"), playSelBtn = $("c_aud_play_sel"), loopSelBtn = $("c_aud_loop_sel");
    const stopSelPlay = () => { audPlayEnd = null; cancelAnimationFrame(audPlayRaf); audPl.pause(); playSelBtn.innerHTML = `▶ <span>${t("a2v.play_sel")}</span>`; drawAudioWave(); };
    playSelBtn.onclick = () => {
      if (!aud.file) return;
      stopLoopPreview();
      if (!audPl.paused && audPlayEnd != null) { stopSelPlay(); return; }
      const { s, e } = audRange();
      audPlayEnd = e; audPl.currentTime = s; audPl.play().catch(() => { });
      playSelBtn.innerHTML = `■ <span>${t("a2v.stop_sel")}</span>`;
      const tick = () => {
        if (audPl.paused || (audPlayEnd != null && audPl.currentTime >= audPlayEnd)) { stopSelPlay(); return; }
        drawAudioWave();
        audPlayRaf = requestAnimationFrame(tick);
      };
      audPlayRaf = requestAnimationFrame(tick);
    };
    if (loopSelBtn) loopSelBtn.onclick = async () => {
      if (!aud.file) return;
      if (audLoop) { stopLoopPreview(); return; }
      stopSelPlay();
      if (!audBuf) await loadAudioPeaks(aud.file);
      if (!audBuf) return;
      const { s, e } = audRange();
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const src = ctx.createBufferSource();
      src.buffer = audBuf;
      src.loop = true;
      src.loopStart = s;
      src.loopEnd = e;
      src.connect(ctx.destination);
      const t0 = ctx.currentTime;
      src.start(t0, s);
      audLoop = { ctx, src, t0, s, e, raf: 0 };
      loopSelBtn.classList.add("pri");
      loopSelBtn.innerHTML = `■ <span>${t("a2v.loop_stop")}</span>`;
      const tick = () => {
        if (!audLoop) return;
        drawAudioWave();
        audLoop.raf = requestAnimationFrame(tick);
      };
      audLoop.raf = requestAnimationFrame(tick);
    };
    audPl.addEventListener("play", () => { const tick = () => { if (!audPl.paused) { drawAudioWave(); audPlayRaf = requestAnimationFrame(tick); } }; audPlayRaf = requestAnimationFrame(tick); });
    audPl.addEventListener("pause", () => drawAudioWave());
    if ($("c_aud_detect")) {
      $("c_aud_detect").onclick = detectLoops;
      const lm = parseFloat(localStorage.getItem("vs_loop_max"));
      if (lm > 0) $("c_aud_loop_max").value = lm;
      const tn = parseInt(localStorage.getItem("vs_loop_topn"), 10);
      if (tn > 0 && $("c_aud_loop_topn")) $("c_aud_loop_topn").value = Math.min(50, tn);
      const ls = localStorage.getItem("vs_loop_sort");
      if (ls && $("c_aud_loop_sort")) $("c_aud_loop_sort").value = ls;
      if ($("c_aud_loop_sort")) $("c_aud_loop_sort").onchange = () => { localStorage.setItem("vs_loop_sort", $("c_aud_loop_sort").value); renderLoops(); };
    }
    if ($("c_aud_zin")) $("c_aud_zin").onclick = () => { if (aud.file) setAudZoom(audZoom * 2); };
    if ($("c_aud_zout")) $("c_aud_zout").onclick = () => { if (aud.file) setAudZoom(audZoom / 2); };
    if ($("c_aud_zfit")) $("c_aud_zfit").onclick = () => { if (aud.file) setAudZoom(1); };
    if ($("c_aud_pan")) $("c_aud_pan").oninput = ev => {
      if (!aud.file || !aud.duration) return;
      const { vDur } = audView(aud.duration);
      audViewStart = (+ev.target.value / 1000) * Math.max(0, aud.duration - vDur);
      drawAudioWave();
    };
    let wDrag = null;
    const waveSec = ev => {
      const r = waveCv.getBoundingClientRect(), frac = Math.max(0, Math.min(1, (ev.clientX - r.left) / Math.max(1, r.width)));
      const { vStart, vDur } = audView(aud.duration || 1);
      return vStart + frac * vDur;
    };
    waveCv.addEventListener("wheel", ev => {
      if (!aud.file || !aud.duration) return;
      ev.preventDefault();
      if (ev.shiftKey || Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) {
        const { vDur } = audView(aud.duration);
        const d = (ev.deltaX || ev.deltaY) > 0 ? 1 : -1;
        audViewStart = Math.max(0, Math.min(aud.duration - vDur, audViewStart + d * vDur * 0.12));
        drawAudioWave();
      } else {
        setAudZoom(audZoom * (ev.deltaY < 0 ? 1.5 : 1 / 1.5), waveSec(ev));
      }
    }, { passive: false });
    waveCv.onpointerdown = ev => {
      if (!aud.file || !aud.duration) return;
      waveCv.setPointerCapture(ev.pointerId);
      const tPos = waveSec(ev), { dur, s, e, len } = audRange(), tol = Math.max(0.02, audView(dur).vDur * 0.02);
      if (Math.abs(tPos - s) <= tol) wDrag = { mode: "left", anchor: e };
      else if (Math.abs(tPos - e) <= tol) wDrag = { mode: "right", anchor: s };
      else if (tPos > s && tPos < e) wDrag = { mode: "move", off: tPos - s, len };
      else { const ns = Math.max(0, Math.min(dur - len, tPos - len / 2)); syncAudioInputs(ns, ns + len); wDrag = { mode: "move", off: len / 2, len }; }
      waveCv.classList.add("dragging");
    };
    waveCv.onpointermove = ev => {
      if (!aud.file || !aud.duration) return;
      const tPos = waveSec(ev), { dur, s, e } = audRange(), tol = Math.max(0.02, audView(dur).vDur * 0.02);
      if (!wDrag) { waveCv.classList.toggle("drag-edge", Math.abs(tPos - s) <= tol || Math.abs(tPos - e) <= tol); return; }
      const fps = +$("c_fps").value || 24;
      const snapF = v => ev.shiftKey ? v : Math.round(v * fps) / fps;
      if (wDrag.mode === "move") {
        const ns = snapF(Math.max(0, Math.min(dur - wDrag.len, tPos - wDrag.off)));
        syncAudioInputs(ns, ns + wDrag.len);
      } else if (wDrag.mode === "left") {
        const ns = snapF(Math.max(Math.max(0, wDrag.anchor - 20), Math.min(wDrag.anchor - 0.3, tPos)));
        syncAudioInputs(ns, wDrag.anchor);
      } else if (wDrag.mode === "right") {
        const ne = snapF(Math.min(Math.min(dur, wDrag.anchor + 20), Math.max(wDrag.anchor + 0.3, tPos)));
        syncAudioInputs(wDrag.anchor, ne);
      }
    };
    const endWaveDrag = () => { if (wDrag) { wDrag = null; waveCv.classList.remove("dragging"); persist(); scheduleCheck(); } };
    waveCv.onpointerup = endWaveDrag; waveCv.onpointercancel = endWaveDrag;
    $("c_slot_x").onclick = () => setSlot(null);
    window.addEventListener("vs:lang", () => {
      renderSlot();
      dstat(dkind); fillSource(); refreshCont(false); audMeta();
      for (const id of ["c_lora1", "c_lora2"]) fillSelect(id, O.loras, null, true);
      if (!O.loras.length) $("c_lorahint").textContent = t("c.no_loras");
      syncDerived(); renderKf(); renderLoops(); drawAudioWave(); scheduleCheck();
      $("jobbox").dataset.sk = ""; renderJobs();                       // the job box is built once: rebuild it in the new language
      detailSig = ""; renderDetail();
    });
    const kfBlk = $("c_blk_kf");
    kfBlk.onmouseenter = () => { hoverKind = "kf"; }; kfBlk.onmouseleave = () => { hoverKind = null; };
    kfBlk.ondragenter = e => { e.preventDefault(); kfBlk.classList.add("dragover"); };
    kfBlk.ondragover = e => { e.preventDefault(); kfBlk.classList.add("dragover"); };
    kfBlk.ondragleave = e => { if (!kfBlk.contains(e.relatedTarget)) kfBlk.classList.remove("dragover"); };
    kfBlk.ondrop = e => { e.preventDefault(); kfBlk.classList.remove("dragover"); for (const f of e.dataTransfer.files) addKeyframe(f); };
    $("c_kf_paste").onclick = () => pasteButton("kf");
    if ($("c_kf_lib")) $("c_kf_lib").onclick = () => {
      const rem = (O.max_keyframes || 12) - kfs.length;
      if (rem <= 0) return;
      Images.openPicker({
        title: t("img.picker_title"),
        multi: true,
        max: rem,
        onPick: async ids => {
          const lib = Images.getLib();
          for (const id of (ids || [])) {
            const it = lib.find(x => x.id === id);
            if (it) await useGeneratedImage("kf", it.file, it.w, it.h);
          }
        },
      });
    };
    document.addEventListener("paste", onPaste);
    $("c_fitmatch_start").onclick = () => matchFormat("start", +$("c_fitscale_start").value || 0);
    const kfInput = document.createElement("input"); kfInput.type = "file"; kfInput.accept = "image/png,image/jpeg,image/webp"; kfInput.multiple = true; kfInput.hidden = true; document.body.appendChild(kfInput);
    kfInput.onchange = async () => { for (const f of kfInput.files) await addKeyframe(f); kfInput.value = ""; };
    $("c_kf_add").onclick = () => kfInput.click();
    $("c_source").addEventListener("change", async () => { await refreshCont(true); onInput(); });
    $("c_cont_overlap").addEventListener("change", () => refreshCont(false));
    $("c_cont_match").onclick = async () => { await refreshCont(true); onInput(); };
    $("c_gemma_recheck").onclick = recheckGemma;
    $("c_enh_preview").onclick = enhPreview; $("c_enh_hide").onclick = () => { $("c_enh_box").hidden = true; };
    $("c_enh_out").addEventListener("input", enhWords);
    $("c_enh_use").onclick = () => { $("c_prompt").value = $("c_enh_out").value; $("c_enhance").checked = false; $("c_enh_box").hidden = true; onInput(); toast(t("enh.used")); };
    $("c_drafts").onclick = openDrafts;
    $("m_dtabs").querySelectorAll("button").forEach(b => b.onclick = () => { dtab = b.dataset.dt; $("m_dtabs").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); drafts(); });
    $("m_dsave").onclick = async () => {
      try { await flush(true); await post("/api/draft/named/save", { name: $("m_dname").value, data: cfg() }); $("m_dname").value = ""; dtab = "named"; $("m_dtabs").querySelectorAll("button").forEach(x => x.classList.toggle("on", x.dataset.dt === "named")); drafts(); toast(t("draft.saved_named")); }
      catch (e) { toast(e.message, true); }
    };
    $("c_stale_load").onclick = async () => { const r = await get("/api/draft"); rev = r.rev; await setCfg({ ...D, ...r.data }); $("c_stale").hidden = true; clearTimeout(saveTimer); dirty = false; dstat("saved"); };
    $("c_stale_keep").onclick = () => flush(true);
    $("c_go").onclick = go;
    document.addEventListener("keydown", onKey);
    syncDerived(); renderKf(); scheduleCheck(); poll();
  }

  return {
    init, cfg, redraw, activate: () => { redraw(); }, useGeneratedImage, continueFrom, continueWithAudio, fillGap, fromTimeline,
    /** gapless looping player for two stacked videos of the same file inside box .vstage (also used by the editor preview) */
    seamless: (box, url, it) => { stopVidPingPong(); return setupPingPongPlayer(box, true, url, it); }, stopSeamless: stopVidPingPong,
    select: id => { selId = id; renderDetail(); }, rated: id => { if (id === selId) renderRate(); }, libChanged: () => { fillSource(); if (selId && !App.getLib().some(i => i.id === selId)) selId = null; renderDetail(); },
  };
})();
