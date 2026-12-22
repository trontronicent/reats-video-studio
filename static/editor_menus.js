/* Context menus of the editor: clips, empty lanes and ruler, transitions, track headers, monitor and project. */
const EdMenus = (() => {
  const M = EdModel;
  const api = () => Editor.api;
  const tc = f => EdTimeline.tc(f, api().F(), true);
  const sep = "-";

  function timeline(h) {
    const p = api().proj();
    if (!p) return null;
    if (h.trans) return transition(h.trans.id);
    if (h.key && h.clip) {
      const c = h.clip, tr = M.trackOf(p, c.track), lock = !!tr.lock;
      const keys = M.keysOf(c, h.key.name), idx = keys.findIndex(k => k.t === h.key.t);
      const seg = idx >= 0 && keys.length > 1 ? keys[Math.min(idx, keys.length - 2)] : null;
      return { title: `${t("ed.p_" + h.key.name)} · ${tc(c.start + h.key.t)}`, items: [
        ...(seg ? M.EASES.map(x => ({ label: t("ed.ease_" + x), checked: seg.ease === x, disabled: lock, run: () => api().commit(q => M.setKey(M.clipOf(q, c.id), tr.kind, h.key.name, seg.t, seg.v, x)) })) : []),
        seg && sep,
        { label: t("edm.curves"), icon: "∿", run: () => EdCurves.open(c.id, h.key.name) },
        { label: t("ed.cv_del_key"), icon: "✕", danger: true, disabled: lock, run: () => api().commit(q => M.removeKey(M.clipOf(q, c.id), h.key.name, h.key.t)) },
      ] };
    }
    if (h.clip) return clip(h.clip.id, h.f);
    if (h.ruler) return { title: tc(h.f), items: timePoint(h.f) };
    return h.track ? lane(h.track.id, h.f) : { title: tc(h.f), items: timePoint(h.f) };
  }

  /** marker / range / playhead entries for a moment on the timeline */
  function timePoint(f) {
    const p = api().proj(), marked = (p.markers || []).find(m => Math.abs(m.t - f) <= Math.max(1, api().F() / 6));
    const a2v = api().a2vCheck(), phNoAud = api().playheadCheck(false), phAud = api().playheadCheck(true), phTc = tc(api().time());
    return [
      { label: t("edm.playhead_here"), icon: "▼", run: () => api().seek(f) },
      marked ? { label: t("edm.marker_remove"), icon: "◇", run: () => api().marker(marked.t) }
        : { label: t("edm.marker_add"), icon: "◆", kbd: "M", run: () => api().marker(f) },
      marked && { label: t("edm.marker_name"), icon: "✎", run: async () => {
        const n = await App.ask(t("edm.marker_name"), marked.label || "");
        if (n != null) api().commit(q => { q.markers.find(m => m.t === marked.t).label = n.trim().slice(0, 40); return true; });
      } },
      sep,
      { label: t("edm.set_in"), icon: "⇤", kbd: "I", run: () => api().setIn(f) },
      { label: t("edm.set_out"), icon: "⇥", kbd: "O", run: () => api().setOut(f) },
      p.range && { label: t("ed.range_clear"), icon: "✕", kbd: "X", run: () => api().setRange(null) },
      { label: t(p.range ? "ed.preview_range" : "ed.preview_all"), icon: "▶", kbd: "R", disabled: !p.clips.length, why: t("err.ed_empty"), run: () => api().previewRange() },
      { label: t("edm.a2v"), icon: "✦", title: t("edm.a2v_tip"), disabled: !a2v.ok, why: a2v.why, run: () => api().rangeToA2v() },
      { label: t("edm.gen_playhead", { tc: phTc }), icon: "▶", title: t("edm.gen_playhead_tip"), disabled: !phNoAud.ok, why: phNoAud.why, run: () => api().playheadToCreate(false) },
      { label: t("edm.gen_playhead_audio", { tc: phTc }), icon: "♫", title: t("edm.gen_playhead_audio_tip"), disabled: !phAud.ok, why: phAud.why, run: () => api().playheadToCreate(true) },
      sep,
      { label: t("edm.export_in"), icon: "⇤", kbd: "Shift+I", run: () => api().exportIn(f) },
      { label: t("edm.export_out"), icon: "⇥", kbd: "Shift+O", run: () => api().exportOut(f) },
      p.range && { label: t("edm.range_to_export"), icon: "⇆", run: () => api().rangeToExport() },
      p.export_range && { label: t("edm.export_clear"), icon: "✕", run: () => api().setExport(null) },
    ];
  }

  function lane(tid, f) {
    const p = api().proj(), tr = M.trackOf(p, tid), gap = M.gapAt(p, tid, f), cut = M.nearestCut(p, tid, f, Math.round(api().F() / 2));
    const around = gap && [M.clipsOn(p, tid).find(c => M.end(c) === gap.from), M.clipsOn(p, tid).find(c => c.start === gap.from + gap.len)];
    const fillable = around && around.every(c => c && c.asset.type === "video");
    return { title: `${tr.name} · ${tc(f)}`, items: [
      { label: t("edm.paste_here"), icon: "⎘", kbd: "Ctrl+V", disabled: !api().hasClipboard() || tr.lock, why: t("ed.clipboard_empty"), run: () => api().paste(f, tid) },
      cut && { label: t("edm.xf_here"), icon: "⧖", kbd: "T", run: () => api().transitionAt(tid, cut.t) },
      tr.kind === "video" && { label: t("edm.title_here"), icon: "T", run: () => Editor.addTitle(f, tid) },
      tr.kind === "audio" && { label: t("mu.btn").replace(/^[^\p{L}\p{N}]+/u, ""), icon: "♫", run: () => MusicImport.open() },
      gap && { label: t("edm.close_gap"), icon: "⇤", disabled: tr.lock, why: t("send.locked"), run: () => { if (!api().commit(q => M.closeGap(q, tid, f))) App.toast(t("edm.close_gap_failed"), true); } },
      gap && tr.kind === "video" && { label: t("edm.fill_gap"), icon: "✦", disabled: !fillable, why: t("ed.fill_needs"), run: () => api().fillGap(tid, f) },
      sep, ...timePoint(f),
      sep, { label: t("edm.track"), icon: "▤", items: () => track(tid) },
    ] };
  }

  /** menu of a clip; `f` = frame under the pointer (the playhead when opened from the inspector) */
  function clipItems(id, f) {
    const p = api().proj(), c = M.clipOf(p, id);
    if (!c) return [];
    const tr = M.trackOf(p, c.track), isA = tr.kind === "audio", lock = !!tr.lock, why = t("send.locked");
    const sel = api().selClips().length ? api().selection() : [id];
    const at = f == null ? api().time() : f, now = api().time();
    const splitAt = now > c.start && now < M.end(c) ? now : at;
    const upd = fn => api().commit(q => { const y = M.clipOf(q, id); if (!y) return false; fn(y, q); return true; });
    const F = api().F(), k = Math.max(0, Math.min(M.dur(c) - 1, at - c.start));
    const others = p.tracks.filter(x => x.kind === tr.kind && x.id !== c.track);
    const lib = c.asset.type === "video" || c.asset.type === "video_audio" ? "video" : c.asset.type;
    const audMatch = !isA && c.asset.type === "video" ? api().audioMatch(id) : null;
    const vidIt = lib === "video" ? (App.getLib() || []).find(x => x.id === c.asset.id) : null;
    const vidHasAudio = !!(vidIt && vidIt.inputs && vidIt.inputs.audio && vidIt.inputs.audio.file);
    return [
      { label: t("ed.split"), icon: "✂", kbd: "S", disabled: lock || !(splitAt > c.start && splitAt < M.end(c)), why: lock ? why : t("edm.split_why"), run: () => api().split(splitAt) },
      { label: t("ed.trim_in"), icon: "⇤", kbd: "[", disabled: lock || !(now > c.start && now < M.end(c)), why: lock ? why : t("edm.split_why"), run: () => api().trimToPlayhead("l", now) },
      { label: t("ed.trim_out"), icon: "⇥", kbd: "]", disabled: lock || !(now > c.start && now < M.end(c)), why: lock ? why : t("edm.split_why"), run: () => api().trimToPlayhead("r", now) },
      { label: t("edm.cut"), icon: "✁", kbd: "Ctrl+X", disabled: lock, why, run: () => api().cutSel() },
      { label: t("common.copy"), icon: "⎘", kbd: "Ctrl+C", run: () => api().copySel() },
      { label: t("edm.paste_here"), icon: "svg:paste", kbd: "Ctrl+V", disabled: !api().hasClipboard(), why: t("ed.clipboard_empty"), run: () => api().paste(at, c.track) },
      { label: t("ed.duplicate_clips"), icon: "⧉", kbd: "Ctrl+D", run: () => api().duplicate() },
      sep,
      { label: t("ed.delete"), icon: "svg:trash", kbd: t("edm.k_del"), disabled: lock, why, danger: true, run: () => api().del(false) },
      { label: t("edm.ripple_delete"), icon: "⇤", kbd: t("edm.k_sdel"), disabled: lock, why, danger: true, run: () => api().del(true) },
      sep,
      { label: t("edm.curves"), icon: "∿", kbd: "K", run: () => EdCurves.open(id) },
      api().beatsOn() && api().grid() && api().grid().clip !== id && { label: t("ed.quantize"), icon: "♩", kbd: "Q", disabled: lock, why, run: () => api().quantize() },
      isA && { label: t("ed.grid_edit"), icon: "⫼", kbd: "G", run: () => EdGridView.open(id) },
      isA && { label: t("edm.grid_follow"), icon: "♩", checked: api().gridClip() === id, run: () => api().followGrid(id) },
      c.link || sel.length === 2 ? { label: t(c.link ? "ed.unlink" : "ed.link"), icon: "svg:link", kbd: "Ctrl+L", run: () => api().toggleLink() } : null,
      { label: t("ed.xf_menu"), icon: "⧖", disabled: !!M.trackOf(p, c.track).lock, why: t("send.locked"), items: () => [
        { label: t("edm.xf_start"), icon: "⇤", run: () => api().effectOn(id, "in") },
        { label: t("edm.xf_end"), icon: "⇥", run: () => api().effectOn(id, "out") },
      ] },
      !isA && { label: t("ed.place"), icon: "✛", items: () => EdStage.menu(id) },
      !isA && { label: t("ed.cell"), icon: "▦", items: () => EdStage.cellMenu(id) },
      !isA && sel.length > 1 && { label: t("ed.align"), icon: "⫷", items: () => EdStage.alignMenu() },
      !isA && { label: t("ed.motion"), icon: "➚", items: () => EdStage.motionMenu(id) },
      !isA && c.asset.type !== "title" && { label: t("ed.fit"), icon: "⛶", disabled: lock, why, items: () => ["fit", "fill", "stretch"].map(v => ({ label: t("fit.m_" + v), checked: (c.fit || "fit") === v, run: () => upd(y => { y.fit = v; }) })) },
      audMatch && { label: t("edm.match_audio"), icon: "♫", disabled: lock, why, items: () => [
        { label: t("edm.match_start"), icon: "⇤", run: () => api().alignToAudio(id, "start") },
        { label: t("edm.match_end"), icon: "⇥", run: () => api().alignToAudio(id, "end") },
        { label: t("edm.match_both"), icon: "⇆", run: () => api().alignToAudio(id, "both") },
      ] },
      isA && { label: t("edm.fades"), icon: "◢", disabled: lock, why, items: () => [0.25, 0.5, 1, 2].flatMap(s => [
        { label: t("edm.fade_in_s", { s: App.fmt(s, 2) }), run: () => upd(y => { y.fade_in = Math.min(M.dur(y), Math.round(s * F)); }) },
        { label: t("edm.fade_out_s", { s: App.fmt(s, 2) }), run: () => upd(y => { y.fade_out = Math.min(M.dur(y), Math.round(s * F)); }) },
      ]).concat([sep, { label: t("edm.fades_off"), icon: "✕", run: () => upd(y => { y.fade_in = 0; y.fade_out = 0; }) }]) },
      { label: t("edm.add_key"), icon: "◆", disabled: lock, why, items: () => Object.keys(M.PARAMS[tr.kind]).map(name => ({
        label: t("ed.p_" + name), checked: M.keysOf(c, name).some(q => q.t === k), run: () => { upd(y => { M.setKey(y, tr.kind, name, k, M.valueAt(y, tr.kind, name, k)); }); api().seek(c.start + k); } })) },
      c.curves && { label: t("edm.clear_keys"), icon: "◇", disabled: lock, why, run: () => upd(y => { delete y.curves; }) },
      { label: t("edm.move_to"), icon: "↕", disabled: lock || !others.length, why: lock ? why : t("edm.no_other_track"), items: () => others.map(o => ({
        label: o.name, disabled: o.lock, why, run: () => { if (!api().commit(q => M.move(q, [id], 0, { [id]: o.id }))) App.toast(t("edm.move_busy", { track: o.name }), true); } })) },
      sep,
      c.asset.type !== "title" && { label: t("lin.title"), icon: "▤", items: () => Lineage.entries(`${lib}:${c.asset.id}`) },
      lib === "video" && !isA && { label: t("edm.frame_to_img"), icon: "▣", run: () => api().frameToImages(c) },
      lib === "video" && { label: t("edm.continue"), icon: "⛓", title: t("edm.continue_tip"), run: () => { App.select(c.asset.id, true); App.setTab("create"); Create.continueFrom(c.asset.id); } },
      lib === "video" && vidHasAudio && { label: t("edm.continue_audio"), icon: "♫", title: t("edm.continue_audio_tip"), run: () => { const pr = api().proj(); App.select(c.asset.id, true); App.setTab("create"); Create.continueWithAudio(c.asset.id, { pid: pr.id, name: pr.name, start: c.start, src_in: c.src_in, src_out: c.src_out, F: pr.settings.fps }); } },
      lib === "video" && { label: t("ml.open_studio"), icon: "✦", run: () => { App.select(c.asset.id, true); App.setTab("create"); } },
      lib === "image" && { label: t("act.details"), icon: "ℹ", run: () => Images.openDetail(c.asset.id) },
      lib === "audio" && { label: t("act.details"), icon: "ℹ", run: () => AudioLib.openDetail(c.asset.id) },
    ];
  }
  function clip(id, f) {
    const c = M.clipOf(api().proj(), id);
    if (!api().selection().includes(id)) api().setSel([id]);
    const n = api().selection().length;
    return { title: n > 1 ? t("ed.n_selected", { n }) : c.name || api().media(c.asset).name || "", items: clipItems(id, f) };
  }

  function transition(id) {
    const p = api().proj(), x = M.transOf(p, id), isV = M.trackOf(p, x.track).kind === "video", F = api().F();
    const one = !x.a || !x.b, lock = !!M.trackOf(p, x.track).lock, why = t("send.locked");
    return { title: t(!x.a ? "ed.fx_in" : !x.b ? "ed.fx_out" : "ed.transition"), items: [
      isV && { label: t("edm.xf_type"), icon: api().XF_GLYPH[x.type], disabled: lock, why, items: () => M.XF.map(k => ({ label: t("ed.xf_" + k), icon: api().XF_GLYPH[k], checked: k === x.type, run: () => { api().setLastXf(k); api().commit(q => M.setTransition(q, id, { type: k })); } })) },
      { label: t("ed.xf_dur"), icon: "↔", disabled: lock, why, items: () => [0.25, 0.5, 1, 1.5, 2].map(s => ({ label: App.fmt(s, 2) + " s", checked: x.dur === Math.round(s * F), run: () => api().commit(q => M.setTransition(q, id, { dur: Math.max(2, Math.round(s * F)) })) })) },
      sep,
      { label: t(one ? "ed.fx_remove" : "ed.xf_remove"), icon: "svg:trash", kbd: t("edm.k_del"), danger: true, disabled: lock, why, run: () => { api().selectTransition(id); api().del(false); } },
    ] };
  }

  function track(id) {
    const p = api().proj(), tr = M.trackOf(p, id);
    if (!tr) return [];
    const i = p.tracks.indexOf(tr), can = d => p.tracks[i + d] && p.tracks[i + d].kind === tr.kind;
    const toggle = k => () => api().commit(q => { const y = M.trackOf(q, id); y[k] = !y[k]; return true; });
    return [
      { label: t("edm.rename"), icon: "✎", run: () => api().renameTrack(id) },
      { label: t(tr.kind === "video" ? "ed.hide" : "ed.mute"), icon: tr.kind === "video" ? "svg:eye" : "M", checked: tr.mute, run: toggle("mute") },
      tr.kind === "audio" && { label: t("ed.solo"), icon: "S", checked: tr.solo, run: toggle("solo") },
      { label: t("ed.lock"), icon: "svg:lock", checked: tr.lock, run: toggle("lock") },
      sep,
      { label: t("edm.select_all"), icon: "▦", disabled: !M.clipsOn(p, id).length, why: t("edm.track_empty"), run: () => api().setSel(M.clipsOn(p, id).map(c => c.id)) },
      { label: t("edm.move_up"), icon: "↑", disabled: !can(-1), run: () => api().commit(q => M.moveTrack(q, id, -1)) },
      { label: t("edm.move_down"), icon: "↓", disabled: !can(1), run: () => api().commit(q => M.moveTrack(q, id, 1)) },
      { label: t("ed.add_vtrack"), icon: "＋", run: () => api().commit(q => !!M.addTrack(q, "video")) },
      { label: t("ed.add_atrack"), icon: "＋", run: () => api().commit(q => !!M.addTrack(q, "audio")) },
      sep,
      { label: t("ed.track_del"), icon: "svg:trash", danger: true, disabled: tr.lock || p.tracks.filter(x => x.kind === tr.kind).length < 2, why: t(tr.lock ? "send.locked" : "ed.track_last"), run: () => api().removeTrack(id) },
    ];
  }
  const tracks = () => [
    { label: t("ed.add_vtrack"), icon: "＋", run: () => api().commit(q => !!M.addTrack(q, "video")) },
    { label: t("ed.add_atrack"), icon: "＋", run: () => api().commit(q => !!M.addTrack(q, "audio")) },
  ];

  function monitor() {
    const p = api().proj();
    if (!p) return null;
    return [
      { label: t("edm.play"), icon: "▶", kbd: t("keys.space"), run: () => EdPlayer.toggle() },
      { label: t(p.range ? "ed.preview_range" : "ed.preview_all"), icon: "◉", kbd: "R", disabled: !p.clips.length, why: t("err.ed_empty"), run: () => api().previewRange() },
      sep,
      { label: t("ed.proxy_title"), icon: "▥", items: () => EdProxy.menu() },
      sep,
      { label: t("edm.monitor_to_img"), icon: "▣", disabled: !p.clips.length, why: t("err.ed_empty"), run: () => api().monitorToImages() },
    ];
  }

  const project = () => [
    { label: t("lin.overview"), icon: "▤", title: t("lin.overview_tip"), run: () => LineageTree.showProject() },
    "-",
    { label: t("ed.new").replace(/^[＋+]\s*/, ""), icon: "＋", run: () => api().createProject() },
    { label: t("ed.rename"), icon: "✎", run: () => api().renameProject() },
    { label: t("ed.duplicate"), icon: "⧉", run: () => api().duplicateProject() },
    sep,
    { label: t("ed.delete_project"), icon: "svg:trash", danger: true, run: () => api().deleteProject() },
  ];

  return { timeline, clip: id => clipItems(id), clipAt: id => clip(id), track, tracks, monitor, project };
})();
