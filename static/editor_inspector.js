/* The editor's properties panel: project, clip (including title text and keyframe animation), transition, selection. */
const EdInspector = (() => {
  const { $, esc, fmt } = App;
  const M = EdModel;
  const PRESETS = [[1280, 704], [704, 1280], [768, 448], [960, 544], [1920, 1088], [1088, 1920], [1024, 1024]];
  const api = () => Editor.api;
  const sec = f => fmt(f / api().F(), 2);
  const signed = (v, d) => (v > 0 ? "+" : "") + fmt(v || 0, d);
  const digits = name => (name === "x" || name === "y" ? 0 : name === "volume" || name === "rot" || name.startsWith("crop_") ? 1 : 2);

  function render() {
    const box = $("ed_insp"), p = api().proj();
    if (!box) return;
    if (!p) { box.innerHTML = ""; return; }
    const ae = document.activeElement;                  // while a title is being typed the panel of that clip stays as it is
    if (ae && ae.id === "ed_t_text" && box.contains(ae) && api().selection().length === 1 && api().selection()[0] === ae.dataset.clip && M.clipOf(p, ae.dataset.clip)) return;
    const tx = api().selTrans() && M.transOf(p, api().selTrans());
    if (tx) return transition(box, p, tx);
    const cs = api().selClips();
    if (cs.length === 1) return clip(box, p, cs[0]);
    if (cs.length > 1) return many(box, cs);
    return project(box, p);
  }

  function head(title, extra) { return `<div class="ed-ih"><span class="lbl">${esc(title)}</span>${extra || ""}</div>`; }

  function project(box, p) {
    const s = p.settings, r = p.range, xr = p.export_range;
    box.innerHTML = `${head(t("ed.project"))}
      <label class="f">${esc(t("ed.format"))}</label>
      <div class="r2"><input type="number" id="ed_s_w" title="${esc(t("ed.s_w_tip"))}" min="64" max="3840" step="2" value="${s.w}"><input type="number" id="ed_s_h" title="${esc(t("ed.s_h_tip"))}" min="64" max="3840" step="2" value="${s.h}"></div>
      <div class="chips ed-presets">${PRESETS.map(([w, h]) => `<span class="chip${w === s.w && h === s.h ? " on" : ""}" data-w="${w}" data-h="${h}" title="${esc(t("ed.s_preset_tip", { w, h }))}">${w}×${h}</span>`).join("")}</div>
      <div class="r2"><div><label class="f">FPS</label><select id="ed_s_fps" title="${esc(t("ed.s_fps_tip"))}">${api().FPS.map(f => `<option value="${f}" ${f === s.fps ? "selected" : ""}>${f}</option>`).join("")}</select></div>
        <div><label class="f">${esc(t("ed.bg"))}</label><input type="color" id="ed_s_bg" title="${esc(t("ed.s_bg_tip"))}" value="${esc(s.bg || "#000000")}"></div></div>
      <label class="f">${esc(t("ed.gap"))}</label>
      <input type="number" id="ed_s_gap" title="${esc(t("ed.gap_tip"))}" min="0" max="200" step="1" value="${s.gap || 0}">
      <dl class="props"><dt>${esc(t("ed.duration"))}</dt><dd>${sec(M.projectEnd(p))} s · ${M.projectEnd(p)} ${esc(t("c.frames_word"))}</dd>
        <dt>${esc(t("ed.clips"))}</dt><dd>${p.clips.length}</dd>
        <dt>${esc(t("ed.range"))}</dt><dd>${r ? `${sec(r[0])} - ${sec(r[1])} s` : "-"}</dd>
        ${xr ? `<dt>${esc(t("ed.export"))}</dt><dd>${sec(xr[0])} - ${sec(xr[1])} s</dd>` : ""}
        <dt>${esc(t("ed.markers"))}</dt><dd>${(p.markers || []).length}</dd></dl>
      ${(p.markers || []).length ? `<div class="ed-markers">${[...(p.markers || [])].sort((a, b) => a.t - b.t).map(m => `<div class="ed-mrow"><button type="button" class="ed-mgo" data-t="${m.t}" title="${esc(t("ed.marker_jump_tip"))}">◆ <b>${esc(EdTimeline.tc(m.t, api().F(), true))}</b>${m.label ? ` <span>${esc(m.label)}</span>` : ""}</button><button type="button" class="icon sm ed-mdel" data-t="${m.t}" title="${esc(t("edm.marker_remove"))}">✕</button></div>`).join("")}</div>` : ""}
      ${r || xr ? `<div class="ed-ibtns">${r ? `<button class="btn sm" id="ed_s_rplay">▶ ${esc(t("ed.preview_range"))}</button><button class="btn sm ghost" id="ed_s_rclr">${esc(t("ed.range_clear"))}</button>` : ""}${xr ? `<button class="btn sm ghost" id="ed_s_xclr">${esc(t("edm.export_clear"))}</button>` : ""}</div>` : ""}`;
    const setWH = (w, h) => { api().commit(x => { x.settings.w = Math.max(64, Math.round(w / 2) * 2); x.settings.h = Math.max(64, Math.round(h / 2) * 2); return true; }); api().resizeScreen(); };
    $("ed_s_w").onchange = () => setWH(+$("ed_s_w").value, s.h);
    $("ed_s_h").onchange = () => setWH(s.w, +$("ed_s_h").value);
    box.querySelectorAll(".ed-presets .chip").forEach(c => c.onclick = () => setWH(+c.dataset.w, +c.dataset.h));
    $("ed_s_fps").onchange = () => api().setFps(+$("ed_s_fps").value);
    $("ed_s_bg").onchange = () => api().commit(x => { x.settings.bg = $("ed_s_bg").value; return true; });
    $("ed_s_gap").onchange = () => api().commit(x => { x.settings.gap = Math.max(0, Math.min(200, Math.round(+$("ed_s_gap").value) || 0)); return true; });
    box.querySelectorAll(".ed-mgo").forEach(b => b.onclick = () => { const f = +b.dataset.t; api().seek(f); api().reveal(f); });
    box.querySelectorAll(".ed-mdel").forEach(b => b.onclick = () => api().marker(+b.dataset.t));
    if (r) { $("ed_s_rplay").onclick = () => api().previewRange(); $("ed_s_rclr").onclick = () => api().setRange(null); }
    if (xr) { $("ed_s_xclr").onclick = () => api().setExport(null); }
  }

  function many(box, cs) {
    const p = api().proj();
    const canLink = cs.length === 2 && !cs[0].link && !cs[1].link && new Set(cs.map(c => M.trackOf(p, c.track).kind)).size === 2;
    const canQ = api().beatsOn() && !!api().grid();
    box.innerHTML = `${head(t("ed.n_selected", { n: cs.length }))}
      <div class="ed-ibtns">${canLink ? `<button class="btn sm" id="ed_i_link">${Icon("link")} ${esc(t("ed.link"))}</button>` : ""}
      ${cs.some(c => c.link) ? `<button class="btn sm" id="ed_i_unlink">${esc(t("ed.unlink"))}</button>` : ""}
      ${canQ ? `<button class="btn sm" id="ed_i_quant" title="${esc(t("keys.ed_quantize"))}">♩ ${esc(t("ed.quantize"))}</button>` : ""}
      ${cs.filter(c => M.trackOf(p, c.track).kind === "video").length > 1 ? `<button class="btn sm" id="ed_i_align">${esc(t("ed.align"))} ▾</button>` : ""}
      <button class="btn sm" id="ed_i_dup">${esc(t("ed.duplicate_clips"))}</button>
      <button class="btn sm danger" id="ed_i_del">${esc(t("ed.delete"))}</button></div>`;
    if ($("ed_i_link")) $("ed_i_link").onclick = () => api().toggleLink();
    if ($("ed_i_unlink")) $("ed_i_unlink").onclick = () => api().toggleLink();
    if ($("ed_i_quant")) $("ed_i_quant").onclick = () => api().quantize();
    if ($("ed_i_align")) $("ed_i_align").onclick = () => Menu.at($("ed_i_align"), EdStage.alignMenu());
    $("ed_i_dup").onclick = () => api().duplicate();
    $("ed_i_del").onclick = () => api().del(false);
  }

  function transition(box, p, x) {
    const tr = M.trackOf(p, x.track), isV = tr.kind === "video", G = api().XF_GLYPH;
    const frz = M.frozen(p, x, api().lenOf);
    const one = !x.a || !x.b, upper = isV && tr !== p.tracks.filter(o => o.kind === "video" && !o.mute).pop();
    const note = !one ? "" : !isV ? t(x.a ? "ed.fx_audio_out" : "ed.fx_audio_in") : t(upper ? "ed.fx_hint_upper" : "ed.fx_hint")
      + (upper && (x.type === "fadeblack" || x.type === "fadewhite") ? " " + t("ed.fx_nodip") : "");
    box.innerHTML = `${head(t(!x.a ? "ed.fx_in" : !x.b ? "ed.fx_out" : "ed.transition") + " · " + tr.name)}
      ${isV ? `<div class="ed-xfgrid">${M.XF.map(k => `<button class="ed-xf${k === x.type ? " on" : ""}" data-k="${k}" title="${esc(t("ed.xf_" + k))}"><i>${G[k]}</i><span>${esc(t("ed.xf_" + k))}</span></button>`).join("")}</div>`
        : one ? "" : `<p class="hint">${esc(t("ed.xf_audio_hint"))}</p>`}
      ${note ? `<p class="hint">${esc(note)}</p>` : ""}
      <label class="f">${esc(t("ed.xf_dur"))}</label>
      <input type="number" id="ed_x_dur" title="${esc(t("meta.xf_dur_tip"))}" min="0.1" step="0.05" value="${+(x.dur / api().F()).toFixed(2)}">
      ${frz ? `<p class="hint ed-warn">⚠ ${esc(t("ed.xf_frozen", { n: frz }))}</p>` : ""}
      ${isV && x.link ? `<label class="tg slim ed-tg" title="${esc(t("meta.xf_audio_tip"))}"><input type="checkbox" id="ed_x_aud" checked><span class="sw"></span><span class="t">${esc(t("ed.xf_with_audio"))}</span></label>` : ""}
      <div class="ed-ibtns"><button class="btn sm danger" id="ed_x_del" title="${esc(t("meta.xf_del_tip"))}">${esc(t(one ? "ed.fx_remove" : "ed.xf_remove"))}</button></div>`;
    EdXfade.hide();
    box.querySelectorAll(".ed-xf").forEach(b => { b.onmouseenter = () => EdXfade.hover(b, b.dataset.k, t("ed.xf_" + b.dataset.k)); b.onmouseleave = EdXfade.hide; });
    box.querySelectorAll(".ed-xf").forEach(b => b.onclick = () => { api().setLastXf(b.dataset.k); api().commit(q => M.setTransition(q, x.id, { type: b.dataset.k })); });
    $("ed_x_dur").onchange = () => api().commit(q => M.setTransition(q, x.id, { dur: Math.max(2, Math.round(+$("ed_x_dur").value * api().F())) }));
    if ($("ed_x_aud")) $("ed_x_aud").onchange = () => { if (!$("ed_x_aud").checked) api().commit(q => M.setTransition(q, x.id, { audio: false })); };
    $("ed_x_del").onclick = () => api().del(false);
  }

  // ---------------------------------------------------------------- one clip
  /** clip-relative playhead, clamped into the clip */
  const localTime = (c, f) => Math.max(0, Math.min(M.dur(c) - 1, (f == null ? api().time() : f) - c.start));

  function animRow(c, kind, name) {
    const P = M.PARAMS[kind][name], on = M.keysOf(c, name).length > 0;
    return `<div class="ed-curve${on ? " on" : ""}" data-p="${name}">
      <span class="ed-cl" title="${esc(t("ed.p_" + name) + " · " + t("ed.scrub_tip"))}">${esc(t("ed.p_" + name))}</span>
      <input type="number" min="${P.min}" max="${P.max}" step="${P.step}" aria-label="${esc(t("ed.p_" + name))}" title="${esc(t("meta.anim_tip", { name: t("ed.p_" + name) }))}">
      <button class="ed-kb" data-a="prev" title="${esc(t("ed.key_prev"))}" ${on ? "" : "disabled"}>‹</button>
      <button class="ed-kb key" data-a="key" title="${esc(t("ed.key_toggle"))}">◆</button>
      <button class="ed-kb" data-a="next" title="${esc(t("ed.key_next"))}" ${on ? "" : "disabled"}>›</button>
      <div class="ed-ease" hidden><select title="${esc(t("meta.ease_tip"))}">${M.EASES.map(e => `<option value="${e}">${esc(t("ed.ease_" + e))}</option>`).join("")}</select>
        <button class="ed-kb" data-a="curve" title="${esc(t("ed.cv_handles"))}">∿</button>
        <button class="ed-kb" data-a="clear" title="${esc(t("ed.key_clear"))}">✕</button></div></div>`;
  }
  function animRows(c, kind) {
    const names = Object.keys(M.PARAMS[kind]);
    const main = names.filter(n => !n.startsWith("crop_"));
    const crops = names.filter(n => n.startsWith("crop_"));
    const cropActive = crops.some(n => M.keysOf(c, n).length > 0 || (c[n] || 0) > 0);
    return `<div class="ed-anim">${head(t("ed.animation"), `<button class="btn sm ghost" id="ed_open_curves" title="${esc(t("ed.curves_tip"))}">∿ ${esc(t("ed.curves"))}</button>`)}
      ${main.map(n => animRow(c, kind, n)).join("")}
      ${crops.length ? `<details class="ed-crop-grp"${cropActive ? " open" : ""}><summary>${esc(t("ed.crop"))}${cropActive ? " <i>●</i>" : ""}</summary>${crops.map(n => animRow(c, kind, n)).join("")}</details>` : ""}</div>`;
  }

  function wireAnim(box, c, kind) {
    box.querySelectorAll(".ed-curve").forEach(row => {
      const name = row.dataset.p, input = row.querySelector("input"), ease = row.querySelector("select");
      const edit = fn => api().commit(p => { const x = M.clipOf(p, c.id); return x ? fn(x) : false; });
      const cur = () => M.clipOf(api().proj(), c.id);
      input.onchange = () => {
        if (input.value === "") return;
        const v = Math.max(M.PARAMS[kind][name].min, Math.min(M.PARAMS[kind][name].max, +input.value));
        edit(x => M.setParam(x, kind, name, localTime(x), v));
      };
      row.querySelectorAll("button").forEach(b => b.onclick = () => {
        const x = cur(), k = localTime(x), keys = M.keysOf(x, name), a = b.dataset.a;
        if (a === "key") edit(y => (keys.some(q => q.t === k) ? M.removeKey(y, name, k) : M.insertKey(y, kind, name, k)));
        else if (a === "clear") edit(y => M.clearCurve(y, name));
        else if (a === "curve") EdCurves.open(c.id, name);
        else {
          const list = keys.filter(q => q.t >= 0 && q.t < M.dur(x));
          const to = a === "next" ? list.find(q => q.t > k) : list.slice().reverse().find(q => q.t < k);
          if (to) api().seek(x.start + to.t);
        }
      });
      ease.onchange = () => edit(y => { const k = localTime(y), key = M.keysOf(y, name).find(q => q.t === k); return key ? M.setKey(y, kind, name, k, key.v, ease.value) : false; });
      // drag on the name changes the value (Shift fine, Ctrl coarse); double-click: the default
      const lbl = row.querySelector(".ed-cl"), P = M.PARAMS[kind][name];
      lbl.onpointerdown = e => {
        if (e.button !== 0) return;
        e.preventDefault();
        const x0 = e.clientX, c0 = cur(), v0 = M.valueAt(c0, kind, name, localTime(c0));
        let moved = false;
        lbl.setPointerCapture(e.pointerId);
        lbl.onpointermove = ev => {
          const d = ev.clientX - x0;
          if (!moved && Math.abs(d) < 3) return;
          if (!moved) { moved = true; api().base(); }
          const f = ev.shiftKey ? 0.1 : ev.ctrlKey ? 10 : 1, r = 10 ** digits(name);
          const v = Math.max(P.min, Math.min(P.max, Math.round((v0 + d * P.step * f) * r) / r));
          api().preview(q => { const x = M.clipOf(q, c.id); return !!x && M.setParam(x, kind, name, localTime(x), v); });
          tick(api().time());
        };
        const stop = keep => { lbl.onpointermove = lbl.onpointerup = lbl.onpointercancel = null; if (moved) api().endGesture(keep); };
        lbl.onpointerup = () => stop(true);
        lbl.onpointercancel = () => stop(false);
      };
      lbl.ondblclick = () => edit(x => M.setParam(x, kind, name, localTime(x), P.def));
    });
    const open = box.querySelector("#ed_open_curves");
    if (open) open.onclick = () => EdCurves.open(c.id);
    tick(api().time());
  }

  /** follow the playhead: values, key buttons and easing of the animation rows */
  function tick(f) {
    const box = $("ed_insp"), p = api().proj();
    if (!box || !p) return;
    const cs = api().selClips();
    if (cs.length !== 1) return;
    const c = cs[0], kind = M.trackOf(p, c.track).kind, k = localTime(c, f);
    box.querySelectorAll(".ed-curve").forEach(row => {
      const name = row.dataset.p, input = row.querySelector("input"), key = M.keysOf(c, name).find(q => q.t === k);
      if (document.activeElement !== input) input.value = String(+M.valueAt(c, kind, name, k).toFixed(digits(name)));
      row.querySelector(".key").classList.toggle("at", !!key);
      row.querySelector(".ed-ease").hidden = !key;
      if (key) row.querySelector("select").value = key.ease;
    });
  }

  function clip(box, p, c) {
    const tr = M.trackOf(p, c.track), m = api().media(c.asset), isA = tr.kind === "audio", isTitle = c.asset.type === "title";
    const typ = { video: t("ed.clip_video"), image: t("ed.clip_image"), audio: t("ml.type_audio"), video_audio: t("ed.video_sound"), title: t("ed.title") }[c.asset.type];
    const F = api().F(), x = c.title || {}, maxFade = +(M.dur(c) / F).toFixed(2);
    const cg = isA ? api().gridOf(c.asset) : null;
    const cgBpm = cg ? EdGrid.meanBpm(cg) : m.bpm;
    const cgAnc = cg ? EdGrid.anchors(cg).length : 0;
    const pg = api().beatsOn() && api().grid();
    const startBar = pg ? ` · ${t("ed.bar")} ${EdGrid.label(pg.g, c.start / F)}` : "";
    const durBeats = pg ? ` · ${fmt(EdGrid.beatOf(pg.g, M.end(c) / F) - EdGrid.beatOf(pg.g, c.start / F), 1)} ${t("aud.beats")}` : "";
    box.innerHTML = `${head(t("ed.clip") + " · " + typ, (m.offline ? `<span class="ed-off">${esc(t("ed.offline"))}</span>` : "") + `<button class="icon sm" id="ed_c_more" title="${esc(t("ed.clip_menu"))}">⋯</button>`)}
      <input type="text" id="ed_c_name" title="${esc(t("meta.clip_name_tip"))}" value="${esc(c.name || "")}" placeholder="${esc(m.name || "")}">
      ${isTitle ? `<label class="f">${esc(t("ed.title_text"))}</label><textarea id="ed_t_text" title="${esc(t("meta.title_text_tip"))}" rows="3" data-clip="${esc(c.id)}">${esc(x.text || "")}</textarea>
        <div class="ed-tsizes">${Object.entries(M.TITLE_SIZES).map(([k, v]) => `<button type="button" class="btn sm${x.size === v && (c.scale == null || c.scale === 1) ? " on" : ""}" data-size="${v}" title="${v} %">${k.toUpperCase()}</button>`).join("")}</div>
        <div class="r2"><div><label class="f">${esc(t("ed.title_size"))}</label><input type="number" id="ed_t_size" title="${esc(t("meta.title_size_tip"))}" min="${M.TITLE_SIZE[0]}" max="${M.TITLE_SIZE[1]}" step="0.1" value="${x.size || 12}"></div>
        <div><label class="f">${esc(t("ed.title_color"))}</label><input type="color" id="ed_t_color" title="${esc(t("meta.title_color_tip"))}" value="${esc(x.color || "#ffffff")}"></div></div>
        <label class="f">${esc(t("ed.title_pos"))}</label><select id="ed_t_pos" title="${esc(t("meta.title_pos_tip"))}">${["top", "center", "bottom"].map(v => `<option value="${v}" ${x.pos === v ? "selected" : ""}>${esc(t("ed.pos_" + v))}</option>`).join("")}</select>
        <label class="tg slim ed-tg" title="${esc(t("meta.title_box_tip"))}"><input type="checkbox" id="ed_t_box" ${x.box ? "checked" : ""}><span class="sw"></span><span class="t">${esc(t("ed.title_box"))}</span></label>
        ${p.clips.filter(o => o.title).length > 1 ? `<div class="ed-ibtns"><button type="button" class="btn sm" id="ed_t_all" title="${esc(t("ed.title_all_tip"))}">${esc(t("ed.title_all"))} ▾</button></div>` : ""}` : ""}
      <dl class="props"><dt>${esc(t("ed.start"))}</dt><dd>${sec(c.start)} s${esc(startBar)}</dd><dt>${esc(t("ed.length"))}</dt><dd>${sec(M.dur(c))} s · ${M.dur(c)} ${esc(t("c.frames_word"))}${esc(durBeats)}</dd>
        ${!M.isStill(c) ? `<dt>${esc(t("ed.source"))}</dt><dd>${sec(c.src_in)} - ${sec(c.src_out)} s</dd>` : ""}
        <dt>${esc(t("ed.track"))}</dt><dd>${esc(tr.name)}${c.link ? " · " + Icon("link") : ""}</dd>
        ${cgBpm ? `<dt>BPM</dt><dd>${fmt(cgBpm, 1)}${cgAnc ? ` · ${cgAnc <= 2 ? esc(t("gv.const")) : esc(t("gv.var_anchors", { n: cgAnc }))}` : ""}</dd>` : ""}</dl>
      ${isA ? `<div class="ed-ibtns"><button type="button" class="btn sm" id="ed_c_grid" title="${esc(t("ed.grid_edit_tip"))}">⫼ ${esc(t("ed.grid_edit"))}</button></div>` : ""}
      ${M.isStill(c) ? `<label class="f">${esc(t("ed.still_len"))}</label><input type="number" id="ed_c_len" title="${esc(t("meta.still_len_tip"))}" min="0.1" step="0.1" value="${+(M.dur(c) / F).toFixed(2)}">` : ""}
      ${!isA && !isTitle ? `<label class="f">${esc(t("ed.fit"))}</label><select id="ed_c_fit" title="${esc(t("meta.clip_fit_tip"))}">${["fit", "fill", "stretch"].map(f => `<option value="${f}" ${c.fit === f ? "selected" : ""}>${esc(t("fit.m_" + f))}</option>`).join("")}</select>` : ""}
      ${isA ? `<label class="f">${esc(t("ed.gain"))} <small id="ed_c_gv">${signed(c.gain_db, 1)} dB</small></label>
        <input type="range" id="ed_c_gain" title="${esc(t("meta.gain_tip"))}" min="-36" max="12" step="0.5" value="${c.gain_db || 0}">
        <div class="r2"><div><label class="f">${esc(t("ed.fade_in"))}</label><input type="number" id="ed_c_fi" title="${esc(t("meta.fade_in_tip"))}" min="0" max="${maxFade}" step="0.1" value="${+(c.fade_in / F).toFixed(2)}"></div>
        <div><label class="f">${esc(t("ed.fade_out"))}</label><input type="number" id="ed_c_fo" title="${esc(t("meta.fade_out_tip"))}" min="0" max="${maxFade}" step="0.1" value="${+(c.fade_out / F).toFixed(2)}"></div></div>` : ""}
      ${animRows(c, tr.kind)}
      ${isA ? "" : `<div class="ed-ibtns ed-place"><button class="btn sm" id="ed_c_place" title="${esc(t("meta.place_tip"))}">${esc(t("ed.place"))} ▾</button>
        <button class="btn sm" id="ed_c_cell" title="${esc(t("ed.cell_tip"))}">${esc(t("ed.cell"))} ▾</button>
        <button class="btn sm" id="ed_c_motion" title="${esc(t("ed.motion_tip"))}">${esc(t("ed.motion"))} ▾</button>
        <button class="btn sm ghost" id="ed_c_preset" title="${esc(t("meta.place_reset_tip"))}">↺ ${esc(t("ed.place_reset"))}</button></div>`}
      ${isA ? "" : lookRows(c)}
      <div class="ed-ibtns ed-danger-row">${c.link ? `<button class="btn sm" id="ed_c_unlink" title="${esc(t("meta.unlink_tip"))}">${esc(t("ed.unlink"))}</button>` : ""}
        <button class="btn sm danger" id="ed_c_del" title="${esc(t("meta.clip_del_tip"))}">${esc(t("ed.delete"))}</button></div>`;
    const upd = fn => api().commit(q => { const y = M.clipOf(q, c.id); if (!y) return false; fn(y, q); return true; });
    $("ed_c_name").onchange = () => upd(y => { y.name = $("ed_c_name").value.trim().slice(0, 80); });
    $("ed_c_more").onclick = () => Menu.at($("ed_c_more"), EdMenus.clip(c.id));
    if ($("ed_c_fit")) $("ed_c_fit").onchange = () => upd(y => { y.fit = $("ed_c_fit").value; });
    if ($("ed_c_len")) $("ed_c_len").onchange = () => {
      const want = Math.max(1, Math.round(+$("ed_c_len").value * F));
      api().commit(q => M.trim(q, c.id, "r", want - M.dur(M.clipOf(q, c.id)), api().lenOf) !== 0);
    };
    if (isTitle) {
      const set = (k, v) => upd(y => { y.title = { ...y.title, [k]: v }; });
      let timer = 0;
      $("ed_t_text").oninput = e => { clearTimeout(timer); const v = e.target.value; timer = setTimeout(() => set("text", v.slice(0, 500)), 350); };
      $("ed_t_text").onchange = e => { clearTimeout(timer); if (e.target.value !== (M.clipOf(api().proj(), c.id).title || {}).text) set("text", e.target.value.slice(0, 500)); };
      const resize = v => upd((y, q) => { M.bakeTitle(q, y); y.title = { ...y.title, size: Math.max(M.TITLE_SIZE[0], Math.min(M.TITLE_SIZE[1], v)) }; });
      $("ed_t_size").onchange = () => resize(+$("ed_t_size").value || M.TITLE_SIZES.l);
      box.querySelectorAll(".ed-tsizes [data-size]").forEach(b => b.onclick = () => resize(+b.dataset.size));
      if ($("ed_t_all")) $("ed_t_all").onclick = () => {
        const all = place => { let n = 0; api().commit(q => { n = M.styleTitles(q, c.id, place); return n > 0; }); App.toast(t(n ? "ed.title_all_done" : "ed.title_all_same", { n })); };
        Menu.at($("ed_t_all"), [{ label: t("ed.title_all_style"), icon: "A", run: () => all(false) }, { label: t("ed.title_all_place"), icon: "✛", run: () => all(true) }]);
      };
      $("ed_t_color").onchange = () => set("color", $("ed_t_color").value);
      $("ed_t_pos").onchange = () => set("pos", $("ed_t_pos").value);
      $("ed_t_box").onchange = () => set("box", $("ed_t_box").checked);
    }
    if (isA) {
      if ($("ed_c_grid")) $("ed_c_grid").onclick = () => EdGridView.open(c.id);
      const gainEl = $("ed_c_gain");
      let baseGain = null;
      gainEl.oninput = () => {
        const v = +gainEl.value, cur = M.clipOf(api().proj(), c.id);
        if (baseGain === null && cur) baseGain = cur.gain_db || 0;
        $("ed_c_gv").textContent = signed(v, 1) + " dB";
        if (cur) { cur.gain_db = v; EdPlayer.draw(); }
      };
      gainEl.onchange = () => {
        const v = +gainEl.value, prev = baseGain; baseGain = null;
        if (prev !== null) { const cur = M.clipOf(api().proj(), c.id); if (cur) cur.gain_db = prev; }
        upd(y => { y.gain_db = v; });
      };
      gainEl.ondblclick = () => {
        baseGain = null; gainEl.value = 0; $("ed_c_gv").textContent = signed(0, 1) + " dB";
        api().commit(q => { const y = M.clipOf(q, c.id); if (!y || (y.gain_db || 0) === 0) return false; y.gain_db = 0; return true; });
      };
      const fade = (id, k) => $(id).onchange = () => upd(y => { y[k] = Math.max(0, Math.min(M.dur(y), Math.round(+$(id).value * F))); });
      fade("ed_c_fi", "fade_in"); fade("ed_c_fo", "fade_out");
    }
    if ($("ed_c_unlink")) $("ed_c_unlink").onclick = () => api().commit(q => M.unlink(q, [c.id]));
    $("ed_c_del").onclick = () => api().del(false);
    if ($("ed_c_place")) {
      $("ed_c_place").onclick = () => Menu.at($("ed_c_place"), EdStage.menu(c.id));
      $("ed_c_cell").onclick = () => Menu.at($("ed_c_cell"), EdStage.cellMenu(c.id));
      $("ed_c_motion").onclick = () => Menu.at($("ed_c_motion"), EdStage.motionMenu(c.id));
      $("ed_c_preset").onclick = () => EdStage.arrange(c.id, "reset");
    }
    wireAnim(box, c, tr.kind);
    box.querySelectorAll("[data-look]").forEach(el => el.onchange = () => upd(y => M.setDecor(y, el.dataset.look, el.type === "color" ? el.value : +el.value)));
    if ($("ed_l_reset")) $("ed_l_reset").onclick = () => upd(y => { for (const k of [...Object.keys(M.DECOR), "border_color"]) delete y[k]; });
  }

  /** corners, border and shadow of a video clip (not animatable) */
  function lookRows(c) {
    const d = { ...Object.fromEntries(Object.entries(M.DECOR).map(([k, v]) => [k, c[k] == null ? v.def : c[k]])), border_color: c.border_color || M.BORDER_COLOR };
    const num = (k, label) => `<div><label class="f">${esc(t(label))}</label><input type="number" data-look="${k}" title="${esc(t(label + "_tip"))}"
      min="${M.DECOR[k].min}" max="${M.DECOR[k].max}" step="${M.DECOR[k].step}" value="${d[k]}"></div>`;
    const off = M.decorOf(c) && !M.lookOf(c);
    return `<label class="f ed-lookh">${esc(t("ed.look"))}</label>
      <div class="r2">${num("radius", "ed.radius")}${num("border_w", "ed.border_w")}</div>
      <div class="r2"><div><label class="f">${esc(t("ed.border_color"))}</label><input type="color" data-look="border_color" title="${esc(t("ed.border_color_tip"))}" value="${esc(d.border_color)}"></div>
        ${num("shadow", "ed.shadow")}</div>
      <div class="r3">${num("shadow_blur", "ed.shadow_blur")}${num("shadow_x", "ed.shadow_x")}${num("shadow_y", "ed.shadow_y")}</div>
      ${M.decorOf(c) ? `<div class="ed-ibtns"><button class="btn sm ghost" id="ed_l_reset" title="${esc(t("ed.look_reset_tip"))}">↺ ${esc(t("ed.look_reset"))}</button></div>` : ""}
      ${off ? `<p class="hint">${esc(t("ed.look_off"))}</p>` : ""}`;
  }

  return { render, tick };
})();
