/* Editor tab: projects (autosave with rev check), monitor + transport, timeline glue, undo/redo, clipboard, markers and
   range, "send to editor" from anywhere, shortcuts and export jobs. The timeline maths lives in EdModel, drawing/gestures
   in EdTimeline, preview in EdPlayer, the properties panel in EdInspector, context menus in EdMenus and the media list
   (inside the sidebar) in EdSide. */
const Editor = (() => {
  const { $, get, post, toast, esc, fmt } = App;
  const M = EdModel;
  const LS = "vs_editor_last", LS_BEATS = "vs_editor_beats";
  const LS_FOLLOW = "vs_ed_follow", LS_LOOP = "vs_ed_loop";
  const FPS = [12, 15, 16, 20, 23.976, 24, 25, 29.97, 30, 48, 50, 60];
  const XF_GLYPH = { fade: "◐", dissolve: "░", fadeblack: "■", fadewhite: "□", wipeleft: "⇤", wiperight: "⇥", wipeup: "⤒", wipedown: "⤓",
    slideleft: "⟵", slideright: "⟶", slideup: "↑", slidedown: "↓", circleopen: "◯", circleclose: "◉", radial: "◔", smoothleft: "≺",
    smoothright: "≻", pixelize: "▦", zoomin: "⊕", hblur: "≋" };

  let proj = null, rev = 0, list = [];
  let sel = [], undo = [], redo = [], gest = null, selTrans = null, lastXf = "fade", board = null;
  let saveT = 0, saving = false, saveAgain = false, dirty = false, retry = 0;            // retry: ms until the next try after a failed save
  let replaced = 0;                                                                      // how often a conflict replaced the page's version by the stored one
  /* Work kept in this browser (LastSave) while studio and page do not fit: noRoom: the browser had no space for it;
     carried: `proj` holds such work, never drop it; taken: [name, kept save] it came from; apart: see saveApart;
     keeping: about to be kept, not done yet */
  let noRoom = false, carried = false, taken = null, apart = "", keeping = false;
  let dragAsset = null, snap = true, beatsOn = false, beatCache = null, followOn = true, loopOn = false;
  let pollT = 0, active = false, meterRaf = 0, lastJob = null, readying = null;
  try { beatsOn = localStorage.getItem(LS_BEATS) === "1"; followOn = localStorage.getItem(LS_FOLLOW) !== "0"; loopOn = localStorage.getItem(LS_LOOP) === "1"; } catch (e) { }

  // ---------------------------------------------------------------- media lookup
  const vidLib = () => App.getLib() || [];
  const imgLib = () => (typeof Images !== "undefined" ? Images.getLib() || [] : []);
  const audLib = () => (typeof AudioLib !== "undefined" ? AudioLib.getLib() || [] : []);
  const hasSound = it => (it.ffprobe ? !!it.ffprobe.acodec : !!it.audio);
  function media(a) {
    if (a.type === "video" || a.type === "video_audio") {
      const it = vidLib().find(x => x.id === a.id);
      if (!it) return { offline: true };
      const url = App.videoUrl(it);
      return { url, viewUrl: (a.type === "video" && EdProxy.url(a.id)) || url, video: true, audioUrl: hasSound(it) ? url : null, thumbUrl: it.thumb ? `/thumb/${it.id}.jpg` : null, name: it.title || it.id,
        peaksUrl: hasSound(it) ? `/api/audio/peaks?id=${encodeURIComponent(it.id)}&kind=video&n=4000&fmt=json` : null,
        dur: (it.ffprobe && it.ffprobe.duration) || it.sec, w: it.w, h: it.h, fps: it.fps, sound: hasSound(it) };
    }
    if (a.type === "image") {
      const it = imgLib().find(x => x.id === a.id);
      if (!it) return { offline: true };
      return { url: Images.libImgUrl(it), thumbUrl: Images.libThumbUrl(it), name: it.name || it.file, w: it.w, h: it.h };
    }
    if (a.type === "audio") {
      const it = audLib().find(x => x.id === a.id);
      if (!it) return { offline: true };
      const url = AudioLib.fileUrl(it);
      return { url, audioUrl: url, name: it.name || it.file, dur: it.duration, bpm: it.bpm, beatOffset: it.beat_offset,
        peaksUrl: `/api/audio/peaks?id=${encodeURIComponent(it.id)}&n=4000&fmt=json` };
    }
    if (a.type === "title") return { name: t("ed.title") };
    return { offline: true };
  }
  /** the server draws the title; preview and export use the same picture */
  function titleUrl(c) {
    const x = c.title || {}, s = proj.settings;
    if (!(x.text || "").trim()) return null;
    return "/api/editor/title.png?" + new URLSearchParams({ text: x.text, size: x.size, color: x.color, pos: x.pos, box: x.box ? "1" : "0", wrap: x.wrap ? "1" : "0", w: s.w, h: s.h });
  }
  const F = () => proj.settings.fps;
  function lenOf(a) {
    if (a.type === "image" || a.type === "title") return Infinity;
    const m = media(a);
    return m.offline || !m.dur ? Infinity : Math.max(1, Math.floor(m.dur * F() + 1e-6));
  }
  // ---------------------------------------------------------------- beat grid (EdGrid)
  /** a song's own grid (seconds of the source): analysed grid, else the constant one from bpm / offset */
  function gridOf(a) {
    if (!a) return null;
    if (a.type === "audio") { const it = audLib().find(x => x.id === a.id); return it ? it.grid || EdGrid.legacy(it.bpm, it.beat_offset) : null; }
    if (a.type === "video_audio" || a.type === "video") { const it = vidLib().find(x => x.id === a.id); return it && it.grid ? it.grid : null; }
    return null;
  }
  const gridKind = a => (a.type === "audio" ? "audio" : "video");
  /** the project grid on the timeline (seconds of the timeline): {g, clip} following a song clip, {g, free: true} of its
      own, or null. "follow" without a chosen clip follows the earliest audio clip that has a grid. */
  function projGrid() {
    if (!proj) return null;
    if (beatCache && beatCache.rev === proj) return beatCache.v;
    const pg = proj.grid || {}, F0 = proj.settings.fps;
    let v = null;
    if (pg.mode === "free" && pg.anchors) v = { g: pg, free: true };
    else {
      const audio = proj.clips.filter(c => M.trackOf(proj, c.track).kind === "audio" && gridOf(c.asset)).sort((a, b) => a.start - b.start);
      const c = (pg.clip && audio.find(x => x.id === pg.clip)) || audio[0];
      if (c) v = { g: EdGrid.shift(gridOf(c.asset), (c.start - c.src_in) / F0), clip: c.id, asset: c.asset };
    }
    beatCache = { rev: proj, v };
    return v;
  }
  const gridDiv = () => (proj && proj.grid && proj.grid.snap) || "1/4";
  let snapCache = null;
  /** snap targets (frames) of the beat grid; none while the song that carries it is being moved */
  function beats(skip) {
    if (!beatsOn || !proj) return [];
    const pg = projGrid();
    if (!pg || (pg.clip && skip && skip.has(pg.clip))) return [];
    const end = M.projectEnd(proj) + 60 * F(), div = gridDiv();
    if (!(snapCache && snapCache.v === pg && snapCache.div === div && snapCache.end === end))   // pointer moves ask often
      snapCache = { v: pg, div, end, f: EdGrid.snapFrames(pg.g, F(), end, div) };
    return snapCache.f;
  }
  function setProjGrid(patch) {
    commit(p => { p.grid = { ...(p.grid || { mode: "follow", clip: null }), ...patch }; return true; });
  }

  // ---------------------------------------------------------------- state / undo
  const snapshot = () => M.clone(proj);
  function redraw() { EdTimeline.draw(); EdInspector.render(); EdCurves.draw(); EdGridView.draw(); renderTools(); EdStage.update(); }
  function changed(opts) {
    dirty = true; beatCache = null;
    EdTimeline.draw(); renderHeads(); EdInspector.render(); renderTime(); renderRange();
    if (active) { EdPlayer.prefetch(); syncProxies(); }
    EdPlayer.refresh();
    if (!(opts && opts.noSave)) scheduleSave();
    renderUndo(); renderTools(); EdStage.update();
  }
  /** buttons that need a selection or at least one clip are greyed out without it */
  function renderTools() {
    const none = !proj || !proj.clips.length, nosel = !sel.length && !selTrans;
    $("ed_delete").disabled = nosel; $("ed_ripple").disabled = !sel.length; $("ed_link").disabled = !sel.length;
    $("ed_split").disabled = $("ed_xf").disabled = none;
  }
  const syncProxies = () => { if (proj) EdProxy.sync(proj.clips.filter(c => c.asset.type === "video").map(c => c.asset.id)); };
  /** what lies on the tracks locked in `by`, as text: an edit must leave it as it is */
  const onLocked = (p, by) => {
    const ids = new Set(by.tracks.filter(x => x.lock).map(x => x.id));
    return ids.size ? JSON.stringify([p.clips.filter(c => ids.has(c.track)), (p.transitions || []).filter(x => ids.has(x.track))]) : "";
  };
  function refuse(back) { proj = back; redraw(); EdPlayer.refresh(); toast(t("send.locked"), true); }
  /** one edit = one undo step. Whatever starts it (menu, inspector, key), a locked track stays untouched; `whole`: a
      change of the whole project, which has to reach locked tracks too */
  function commit(fn, whole) {
    if (!proj) return null;
    const before = snapshot();
    const r = fn(proj);
    if (!whole && onLocked(proj, before) !== onLocked(before, before)) { refuse(before); return null; }
    if (!r || (Array.isArray(r) && !r.length)) return r;
    M.prune(proj);
    if (selTrans && !M.transOf(proj, selTrans)) selTrans = null;
    undo.push(before); if (undo.length > 200) undo.shift(); redo = [];
    changed();
    return r;
  }
  function restore(p) {
    proj = p;
    sel = sel.filter(id => M.clipOf(proj, id));
    if (selTrans && !M.transOf(proj, selTrans)) selTrans = null;
    changed();
  }
  function doUndo() { if (!undo.length) return; redo.push(snapshot()); restore(undo.pop()); }
  function doRedo() { if (!redo.length) return; undo.push(snapshot()); restore(redo.pop()); }
  function renderUndo() { $("ed_undo").disabled = !undo.length; $("ed_redo").disabled = !redo.length; }
  function setSel(ids) { sel = ids || []; selTrans = null; redraw(); }
  const selClips = () => (proj ? sel.map(id => M.clipOf(proj, id)).filter(Boolean) : []);

  // timeline gesture host
  const host = {
    project: () => proj, media, lenOf,
    selection: () => sel,
    select(ids, add) {
      if (add) for (const id of ids) { const i = sel.indexOf(id); if (i >= 0) sel.splice(i, 1); else sel.push(id); }
      else sel = ids.slice();
      selTrans = null;
      redraw();
    },
    selectTransition(id) { selTrans = id; sel = []; redraw(); },
    selTransition: () => selTrans,
    transLabel: x => t("ed.xf_" + x.type),
    seek(f) { EdPlayer.seek(f); },
    time: () => (proj ? EdPlayer.time() : 0),
    snap: () => snap,
    beats,
    grid: () => (beatsOn ? projGrid() : null),
    ruler: () => (beatsOn && proj && proj.grid && proj.grid.ruler === "bars" && projGrid() ? "bars" : "time"),
    base() { if (!gest) gest = snapshot(); return gest; },
    preview(fn) {
      const tmp = M.clone(host.base());
      if (fn(tmp)) { M.prune(tmp); proj = tmp; beatCache = null; EdTimeline.draw(); renderTime(); EdPlayer.draw(); if (selTrans) EdInspector.render(); EdStage.update(); }
    },
    endGesture(started) {
      const sig = p => JSON.stringify([p.clips, p.transitions, p.range || null, p.export_range || null, p.markers || null]);
      if (gest && started && onLocked(proj, gest) !== onLocked(gest, gest)) refuse(gest);
      else if (gest && started && sig(gest) !== sig(proj)) {
        undo.push(gest); redo = [];
        changed();
      } else if (gest) { proj = gest; EdTimeline.draw(); }
      gest = null;
    },
    dragAsset: () => dragAsset,
    dropAsset(a, track, f) {
      dragAsset = null;
      if (a.transition) applyTransition(a.transition, track, f);
      else if (a.type === "title") addTitle(f, track);
      else insert(a, f, track);
    },
    dropFiles(files, track, f) { importFiles(files, { f, track }); },
    menu: h => EdMenus.timeline(h),
    openCurves: (id, name) => EdCurves.open(id, name),
    addKey(id, name, k, v) {
      return commit(p => {
        const c = M.clipOf(p, id);
        if (!c) return false;
        const kind = M.trackOf(p, c.track).kind;
        return M.setKey(c, kind, name, k, v);
      });
    },
    removeKey(id, name, k) { commit(p => M.removeKey(M.clipOf(p, id), name, k)); },
    headsResized: () => { if (proj) renderHeads(); },
    keyTip: k => t("ed.key_tip", { name: t("ed.p_" + k.name), v: fmt(k.v, k.name === "x" || k.name === "y" ? 0 : 2) }),
  };

  // ---------------------------------------------------------------- transitions and effects
  /** apply a type (null: the last one used) at a clip edge: between two clips where they touch, else as an effect on the
      one clip. The edge is meant by `clipId` (dropped on the picture), else by frame f on `track` (dropped on the
      timeline), else by the selected clips, else by what lies at the playhead; of a clip, the nearer edge counts */
  function applyTransition(type, track, f, clipId) {
    if (!proj) return;
    const fr = f == null ? Math.round(EdPlayer.time()) : f, tol = Math.round(F());
    const open = tid => !M.trackOf(proj, tid).lock, video = e => M.trackOf(proj, e.clip.track).kind === "video";
    const nearer = c => { const side = fr - c.start < M.end(c) - fr ? "in" : "out"; return { clip: c, side, d: Math.abs(fr - (side === "in" ? c.start : M.end(c))) }; };
    const pick = list => (list.some(video) ? list.filter(video) : list).sort((a, b) => a.d - b.d)[0];
    let e = null;
    if (clipId) e = nearer(M.clipOf(proj, clipId));
    else if (track) e = M.edgeAt(proj, track, fr, tol);
    else e = pick(selClips().filter(c => open(c.track)).map(nearer)) || pick(proj.tracks.filter(x => open(x.id) && !x.mute).map(x => M.edgeAt(proj, x.id, fr, tol)).filter(Boolean));
    if (!e) toast(t("ed.no_cut"), true);
    else if (!open(e.clip.track)) toast(t("send.locked"), true);
    else effectOn(e.clip.id, e.side, type);
  }
  const xfLength = () => Math.max(2, Math.round(F() * 0.5));
  function added(id, type) {
    if (id) { if (type) lastXf = type; host.selectTransition(id); }
    else toast(t("ed.no_cut"), true);
  }
  const effectOn = (cid, side, type) => added(commit(p => M.addAtEdge(p, cid, side, type || lastXf, xfLength())), type);
  const transitionAt = (tid, cutFrame, type) => added(commit(p => M.addTransition(p, tid, cutFrame, type || lastXf, xfLength())), type);

  // ---------------------------------------------------------------- files from the explorer
  /** upload files into their libraries; with `at` ({f, track}) each clip lands on the timeline when ready, one after another */
  async function importFiles(files, at) {
    const arr = Array.from(files || []);
    const vids = arr.filter(f => VideoUp.isVideoFile(f));
    const auds = arr.filter(f => !vids.includes(f) && AudioLib.isAudioFile(f));
    const imgs = arr.filter(f => !vids.includes(f) && !auds.includes(f) && /^image\/(png|jpeg|webp)$/i.test(f.type));
    arr.filter(f => !vids.includes(f) && !auds.includes(f) && !imgs.includes(f)).forEach(f => toast(t("ml.upload_unsupported", { name: f.name }), true));
    let cursor = at ? at.f : null;
    const place = a => {
      if (!at || !proj) return;
      const ids = at.pos ? overlay(a, at.pos, cursor) : insert(a, cursor, at.track);
      const c = ids && M.clipOf(proj, ids[0]);
      if (c) cursor = M.end(c);
    };
    if (vids.length) {
      if (!at) EdSide.setType("video");
      VideoUp.upload(vids, id => { App.reloadLib().then(() => place({ type: "video", id })); });
    }
    for (const f of auds) {
      try {
        const big = App.uploadTooBig(f, "audio"); if (big) throw new Error(big);
        const r = await fetch("/api/audio_lib/upload?name=" + encodeURIComponent(f.name), { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(I18N.msg({ key: j.key, params: j.params, error: j.error || "HTTP " + r.status }));
        await AudioLib.reloadLib();
        if (!at) EdSide.setType("audio");
        App.libsChanged(); place({ type: "audio", id: j.item.id });
      } catch (e) { toast(t("c.upload_failed", { m: `${f.name}: ${e.message}` }), true); }
    }
    for (const f of imgs) {
      try {
        const data = await new Promise((res, rej) => { const fr = new FileReader(); fr.onload = () => res(fr.result); fr.onerror = rej; fr.readAsDataURL(f); });
        const r = await post("/api/images/upload", { name: f.name, data, category: "characters" });
        await Images.reloadLib();
        if (!at) EdSide.setType("image");
        App.libsChanged(); place({ type: "image", id: r.item.id });
      } catch (e) { toast(t("c.upload_failed", { m: `${f.name}: ${e.message}` }), true); }
    }
  }

  // ---------------------------------------------------------------- projects & saving
  const SAVE = "/api/editor/project/save", saveBody = () => ({ project: { ...proj, rev }, base_rev: rev });
  const held = () => Build.held() && !(proj && proj.id === apart && Build.state() === "reload");
  function scheduleSave() { clearTimeout(saveT); saveT = setTimeout(save, 600); keeping = true; renderSaveState(); }
  async function save() {
    if (!proj || EdTimeline.isDragging()) { if (proj) scheduleSave(); return; }
    if (saving) { saveAgain = true; return; }
    if (held()) { keepHere(); return; }
    const pid = proj.id;
    saving = true; dirty = false; renderSaveState();
    try {
      const r = await post(SAVE, { ...saveBody(), by: LastSave.by() });
      const own = r.conflict && carried ? await rescue(saveBody()) : null;      // fails: tried again below, the work stays kept
      retry = 0; carried = false; LastSave.forget(LastSave.mine(pid));
      if (taken) { LastSave.done(...taken); taken = null; }
      if (own) goOnAs(own);
      else if (r.conflict) {
        toast(t("ed.conflict"), true); replaced++;
        proj = r.project; rev = r.project.rev; undo = []; redo = []; sel = [];
        changed({ noSave: true }); dirty = false;
      } else rev = r.rev;
      if (typeof Lineage !== "undefined") Lineage.invalidate();
    } catch (e) {
      dirty = true;
      if (!retry) toast(e.message, true);                              // told once, then tried again until it works
      retry = Math.min(60000, retry * 2 || 5000);
      clearTimeout(saveT); saveT = setTimeout(save, retry);
    }
    saving = false;
    if (saveAgain) { saveAgain = false; save(); }
    renderSaveState();
  }
  /** keep `proj` in this browser. The kept save it came from is contained in it and goes. False: no room */
  function keepMine() {
    if (!LastSave.keep(LastSave.mine(proj.id), saveBody())) return false;
    if (taken) { LastSave.done(...taken); taken = null; }
    return true;
  }
  /** the studio and this page do not fit (Build): the work stays in this browser until the project is opened again */
  function keepHere() {
    const full = !keepMine();
    if (full && !noRoom) toast(t("build.full"), true);
    noRoom = full; carried = true; keeping = false; renderSaveState();
    if (full && Build.state() === "reload") saveApart();
  }
  /** no room in this browser, but the studio is running again: into a project of its own, the original stays as it is */
  async function saveApart() {
    saving = true; dirty = false; renderSaveState();
    try { const own = await rescue(saveBody()); apart = own.id; retry = 0; noRoom = carried = false; goOnAs(own); }
    catch (e) { dirty = true; retry = Math.min(60000, retry * 2 || 5000); clearTimeout(saveT); saveT = setTimeout(save, retry); }
    saving = false;
    if (saveAgain) { saveAgain = false; save(); }
    renderSaveState();
  }
  /** this window goes on in the project its work was rescued into (edits made meanwhile and undo included) */
  function goOnAs(own) {
    const as = p => ({ ...p, id: own.id, name: own.name });
    proj = as(proj); rev = own.rev; undo = undo.map(as); redo = redo.map(as); if (gest) gest = as(gest);
    try { localStorage.setItem(LS, own.id); } catch (e) { }
    renderProjSel();
  }
  /** work whose project was changed elsewhere in the meantime becomes a project of its own. Throws when that fails */
  async function rescue(body) {
    const name = t("ed.rescued_name", { name: String(body.project.name || "").slice(0, 60) });
    const p = await post("/api/editor/project/create", { name, settings: body.project.settings });
    let r;
    try { r = await post(SAVE, { project: { ...body.project, id: p.id, name: p.name }, base_rev: p.rev }); }
    catch (e) { await post("/api/editor/project/delete", { id: p.id }).catch(() => { }); throw e; }
    toast(t("ed.rescued", { name: p.name }), true);
    loadList().catch(() => { });
    return { id: p.id, name: p.name, rev: r.rev };
  }
  /** hand work kept in this browser to the studio */
  const handOver = name => LastSave.alone(() => handOverNow(name));
  async function handOverNow(name) {
    const kept = LastSave.peek(name);
    if (!kept || !kept.project) return;
    try {
      const r = await post(SAVE, kept);
      if (r.conflict) await rescue(kept);
      LastSave.done(name, kept);
    } catch (e) { toast(e.message, true); }                              // it stays kept: open() shows it
  }
  /** kept work whose project is gone: into a project of its own, nobody would ever open the old one again */
  async function rescueOrphans() {
    await Build.known();
    if (Build.held()) return;
    for (const name of LastSave.names()) {
      if (list.some(p => p.id === name.split("~")[0] && p.unreadable !== "damaged")) continue;
      await LastSave.alone(async () => {
        const kept = LastSave.peek(name);                                  // null: another window was faster
        if (kept) { await rescue(kept); LastSave.done(name, kept); }
      }).catch(() => { });                                                 // next time
    }
  }
  /** save now. True: the studio has what this page shows. False: saving failed or is paused, or the stored version was loaded instead */
  async function flush() {
    const before = replaced;
    do {                                                                 // (again for an edit made during the request)
      clearTimeout(saveT);
      if (dirty || saving) { await save(); while (saving) await new Promise(r => setTimeout(r, 50)); }
    } while (proj && dirty && !retry && !held() && !EdTimeline.isDragging());
    return !dirty && replaced === before;
  }
  /** for everything the studio does with the stored project: not with an older one than the page shows */
  async function flushed() {
    const ok = await flush();
    if (!ok) toast(t("ed.not_saved"), true);
    return ok;
  }
  function renderSaveState() { const el = $("ed_saved"); if (el) el.textContent = dirty && held() ? t(keeping ? "ed.saving" : noRoom ? "build.unsaved" : "build.paused") : retry && !saving ? t("draft.error") : saving || dirty ? t("ed.saving") : t("ed.saved"); }

  async function loadList() { list = (await get("/api/editor/projects")).items; renderProjSel(); if (typeof Lineage !== "undefined") Lineage.invalidate(); }
  /** switch to a project by id (the origin links lead here) */
  async function openProject(id) {
    await ready();
    if (proj.id === id) return;
    if (!list.some(p => p.id === id)) await loadList();
    await open(id);
  }
  function renderProjSel() {
    $("ed_proj").innerHTML = list.map(p => `<option value="${esc(p.id)}" ${proj && p.id === proj.id ? "selected" : ""}>${esc(p.unreadable ? t("ed.unreadable", { name: p.name }) : p.name)}</option>`).join("");
  }
  function adopt(p) {
    proj = p; rev = p.rev; undo = []; redo = []; sel = []; selTrans = null;
    renderProjSel();
  }
  async function open(id) {
    await Build.known();
    await flush();
    if (dirty && proj && !keepMine()) {      // not saved: handed over when it is opened again
      renderProjSel(); scheduleSave(); throw new Error(t("build.full"));
    }
    if (!Build.held()) for (const name of LastSave.names(id)) await handOver(name);
    const from = LastSave.names(id).pop() || "", waiting = from ? LastSave.peek(from) : null;       // the newest
    let p;
    try { p = await get("/api/editor/project?id=" + encodeURIComponent(id)); }
    catch (e) { renderProjSel(); if (dirty) scheduleSave(); throw e; }
    if (waiting) p = { ...waiting.project, id, rev: waiting.base_rev };  // the kept work, or the next change would replace it
    EdPlayer.release();
    adopt(p);
    clearTimeout(saveT); retry = 0;
    try { localStorage.setItem(LS, id); } catch (e) { }
    resizeScreen();
    EdPlayer.seek(0); EdTimeline.fit();
    changed({ noSave: true }); dirty = carried = !!waiting; taken = waiting && [from, waiting]; noRoom = false; renderSaveState();
    if (dirty) scheduleSave();
  }
  async function create() {
    if (Build.blocked()) return;
    const name = ((await App.ask(t("ed.new_prompt"), t("ed.new_default", { n: list.length + 1 }))) || "").trim();
    if (!name) return;
    await flush();
    const p = await post("/api/editor/project/create", { name, settings: proj ? proj.settings : null });
    await loadList(); await open(p.id);
  }
  const lastId = () => { let last = null; try { last = localStorage.getItem(LS); } catch (e) { } const fit = list.filter(p => !p.newer && !p.unreadable); return fit.some(p => p.id === last) ? last : fit.length ? fit[0].id : null; };
  /** make sure a project is loaded (creating the first one when there is none) - works while the tab is hidden */
  function ready() {
    if (proj) return Promise.resolve();
    if (!readying) readying = (async () => {
      await loadList();
      let last = null; try { last = localStorage.getItem(LS); } catch (e) { }
      const bad = list.find(p => p.id === last && p.unreadable);
      if (bad) toast(t("ed.unreadable_last", { name: bad.name }), true);      // another project opens instead: say why
      if (!lastId()) { await post("/api/editor/project/create", { name: t("ed.new_default", { n: 1 }) }); await loadList(); }
      await open(lastId());
    })().finally(() => { readying = null; });
    return readying;
  }
  /** at start-up: load the last project if there is one, so that menus can offer its tracks */
  async function preload() { try { await loadList(); if (list.length) await ready(); await rescueOrphans(); } catch (e) { } }
  const mediaLibs = () => Promise.all([typeof AudioLib !== "undefined" && AudioLib.reloadLib(), typeof Images !== "undefined" && Images.reloadLib()]).catch(() => { });

  // ---------------------------------------------------------------- insert assets
  function specOf(a, p) {
    const m = media(a);
    if (m.offline) return null;
    const f = p.settings.fps, still = a.type === "image" || a.type === "title";
    const len = still ? Math.round(3 * f) : Math.max(1, Math.floor((m.dur || 1) * f + 1e-6));
    return { type: a.type, id: a.id, len, name: a.type === "title" ? "" : m.name, audio: a.type === "video" && m.sound, text: a.type === "title" ? t("ed.title_default") : "" };
  }
  /** the first video of an empty project sets size and frame rate */
  function adoptFormat(p, a) {
    if (p.clips.length || a.type !== "video") return;
    const m = media(a);
    if (m.w && m.h) { p.settings.w = m.w; p.settings.h = m.h; }
    if (m.fps) p.settings.fps = FPS.reduce((b, x) => (Math.abs(x - m.fps) < Math.abs(b - m.fps) ? x : b), 24);
  }
  function insert(a, f, track) {
    if (!proj) return null;
    const at = f == null ? Math.round(EdPlayer.time()) : f;
    const ids = commit(p => {
      adoptFormat(p, a);
      const spec = specOf(a, p);
      return spec ? M.addAsset(p, spec, at, track) : null;
    });
    if (ids && ids.length) { resizeScreen(); setSel(ids); show(ids[0]); }
    return ids;
  }
  /** scroll the timeline so that a clip can be seen, in time and among the tracks */
  function show(id) {
    const c = M.clipOf(proj, id);
    if (c) { EdTimeline.showTrack(c.track); EdTimeline.reveal(c.start); }
  }
  /** titles belong above the picture: an upper video track that is free, else a new one */
  function addTitle(f, track) {
    if (!proj) return;
    const at = f == null ? Math.round(EdPlayer.time()) : f;
    const ids = commit(p => {
      const spec = specOf({ type: "title", id: "title" }, p);
      const vs = p.tracks.filter(x => x.kind === "video" && !x.lock);
      let tid = track && M.trackOf(p, track).kind === "video" ? track : null;
      if (!tid) { const up = vs.slice(0, -1).reverse().find(x => M.free(p, x.id, at, spec.len)); tid = up ? up.id : M.addTrack(p, "video"); }
      return M.addAsset(p, spec, at, tid);
    });
    if (ids) { setSel(ids); show(ids[0]); const el = $("ed_t_text"); if (el) { el.focus(); el.select(); } }
  }
  /** dropped onto the monitor: on top of what is there, centred on the drop point. pos: {x, y, scale} in project pixels */
  function overlay(a, pos, f) {
    if (!proj) return null;
    const at = f == null ? Math.round(EdPlayer.time()) : f;
    const ids = commit(p => {
      const first = !p.clips.length;
      adoptFormat(p, a);
      const spec = specOf(a, p);
      if (!spec) return null;
      const vs = p.tracks.filter(x => x.kind === "video");
      const base = first && a.type !== "title";                               // an empty project starts on the base track
      const tid = base ? vs[vs.length - 1].id : vs.length > 1 && !vs[0].lock && M.free(p, vs[0].id, at, spec.len) ? vs[0].id : M.addTrack(p, "video");
      const made = M.addAsset(p, spec, at, tid);
      if (!base && a.type !== "title") {
        const c = M.clipOf(p, made[0]);
        M.setTransform(c, 0, { scale: pos.scale, x: pos.x - p.settings.w / 2, y: pos.y - p.settings.h / 2 });
      }
      return made;
    });
    if (ids && ids.length) { resizeScreen(); setSel([ids[0]]); show(ids[0]); }
    return ids;
  }
  function dropOnMonitor(a, pos) {
    dragAsset = null;
    if (a.transition) applyTransition(a.transition, null, null, pos.clip);
    else if (a.type === "title") addTitle();
    else overlay(a, pos);
  }
  function audioMatchFor(clipId) {
    if (!proj) return null;
    const c = M.clipOf(proj, clipId);
    if (!c || !c.asset || c.asset.type !== "video") return null;
    const it = vidLib().find(x => x.id === c.asset.id);
    return M.findAudioMatch(proj, it, audLib(), c.start, c.id);
  }
  function alignClipToAudio(clipId, mode) {
    const match = audioMatchFor(clipId);
    if (!match) return false;
    const c0 = M.clipOf(proj, clipId);
    const srcLen = c0 ? lenOf(c0.asset) : 0;
    const ok = commit(q => M.alignToAudio(q, clipId, mode, match, srcLen));
    if (ok) { setSel([clipId]); show(clipId); }
    return !!ok;
  }
  /** If `a` is an a2v video whose source audio is already on the current timeline, ask whether to place it in sync.
      Returns `{ mode: "sync", frame }`, `{ mode: "normal" }`, or `null` (cancelled). */
  async function askAudioSync(a) {
    if (!proj || !a || a.type !== "video") return { mode: "normal" };
    const it = vidLib().find(x => x.id === a.id);
    const match = M.findAudioMatch(proj, it, audLib(), active ? Math.round(EdPlayer.time()) : undefined);
    if (!match) return { mode: "normal" };
    const ans = await App.confirm(
      t("send.sync_msg", { song: match.song, at: clock(Math.max(0, match.frame)) }),          // a head before 0 is cut off
      t("send.sync_title"),
      t("send.sync_ok"),
      t("send.sync_normal"),
    );
    if (ans === null) return null;
    return ans ? { mode: "sync", frame: match.frame } : { mode: "normal" };
  }
  /** double-click / ＋ in the sidebar */
  async function add(a) {
    if (a.transition) { applyTransition(a.transition); return; }
    if (a.type === "title") { addTitle(); return; }
    const choice = await askAudioSync(a);
    if (!choice) return;
    if (choice.mode === "sync") {
      let res = null;
      commit(p => {
        adoptFormat(p, a);
        const spec = specOf(a, p);
        res = spec ? M.placeResult(p, spec, choice.frame) : null;
        return res && res.ids;
      });
      if (res && res.ids && res.ids.length) { resizeScreen(); setSel(res.ids); show(res.ids[0]); }
      return;
    }
    insert(a);
  }
  const clock = f => EdTimeline.tc(f, F(), true);
  /** "send to editor" from any tab: target {mode: "end" | "playhead" | "new" | "track", track}. The user stays where they are. */
  async function send(a, target) {
    try {
      const wasLoaded = !!proj;
      await ready();
      if (!active) {
        await mediaLibs();
        if (wasLoaded && !dirty && !saving) {                    // somebody else may have saved in the meantime
          const cur = await get("/api/editor/project?id=" + encodeURIComponent(proj.id));
          if (cur.rev !== rev) adopt(cur);
        }
      }
      const choice = await askAudioSync(a);
      if (!choice) return null;
      const at = Math.round(EdPlayer.time());
      let res = null;
      commit(p => {
        adoptFormat(p, a);
        const spec = specOf(a, p);
        if (!spec) return null;
        if (choice.mode === "sync") {
          res = M.placeResult(p, spec, choice.frame);
        } else {
          const t0 = target.mode === "playhead" ? null : target;
          if (t0) res = M.placeAsset(p, spec, { ...t0, at });
          else { const ids = M.addAsset(p, spec, at); res = ids && { ids, track: M.clipOf(p, ids[0]).track, start: at }; }
        }
        return res && res.ids;
      });
      if (!res) { toast(t("send.failed"), true); return null; }
      sel = res.ids.slice(); selTrans = null; resizeScreen(); redraw();
      if (active) show(res.ids[0]);
      await flush();
      if (!M.clipOf(proj, res.ids[0])) return null;                // the stored version was loaded instead (told)
      const msg = t("send.done", { name: media(a).name || "", track: M.trackOf(proj, res.track).name, at: clock(res.start), project: proj.name });
      const goThere = async () => { App.setTab("editor"); await ready(); setTimeout(() => { EdPlayer.seek(res.start); if (M.clipOf(proj, res.ids[0])) { setSel(res.ids); show(res.ids[0]); } }, 150); };
      toast(msg, false, null, active ? null : { label: t("send.open"), run: goThere });
      return res;
    } catch (e) { toast(e.message, true); return null; }
  }

  // ---------------------------------------------------------------- clipboard
  function copySel() {
    const b = proj && M.copy(proj, sel);
    if (b) { board = b; toast(t("ed.copied", { n: b.clips.length })); }
    return !!b;
  }
  function cutSel() { if (copySel()) del(false); }
  function paste(f, track) {
    if (!board) { toast(t("ed.clipboard_empty"), true); return; }
    const at = f == null ? Math.round(EdPlayer.time()) : f;
    const ids = commit(p => M.paste(p, board, at, track || (selClips()[0] || {}).track));
    if (ids && ids.length) { setSel(ids); EdTimeline.reveal(at); }
  }
  function duplicate() {
    const ids = commit(p => M.duplicate(p, sel));
    if (ids && ids.length) { setSel(ids); EdTimeline.reveal(M.clipOf(proj, ids[0]).start); }
  }

  // ---------------------------------------------------------------- markers, range, navigation, beats
  const here = () => Math.round(EdPlayer.time());
  function marker(f) { commit(p => M.toggleMarker(p, f == null ? here() : f)); }
  function setRange(a, b) {
    commit(p => { if (a == null) { if (!p.range) return false; delete p.range; } else p.range = [a, b]; return true; });
  }
  /** export start / end: own markers, independent of the I/O range (a == null removes them) */
  function setExport(a, b) {
    commit(p => { if (a == null) { if (!p.export_range) return false; delete p.export_range; } else p.export_range = [Math.max(0, a), Math.max(a + 1, b)]; return true; });
  }
  function exportIn(f) {
    const a = f == null ? here() : f, r = proj.export_range;
    setExport(a, r && r[1] > a ? r[1] : Math.max(M.projectEnd(proj), a + 1));
  }
  function exportOut(f) {
    const b = f == null ? here() : f, r = proj.export_range;
    if (b < 1) return;
    setExport(r && r[0] < b ? r[0] : 0, b);
  }
  const rangeToExport = () => { if (proj && proj.range) setExport(proj.range[0], proj.range[1]); };
  /** "bar 5.1 - 37.1 · 1:04.0" (bars only with a grid) for the export button */
  function exportLabel() {
    const r = proj && proj.export_range;
    if (!r) return "";
    const pg = beatsOn && projGrid(), f = F();
    const bars = pg ? `${t("ed.bar")} ${EdGrid.label(pg.g, r[0] / f)} - ${EdGrid.label(pg.g, r[1] / f)} · ` : "";
    return bars + clock(r[1] - r[0]);
  }
  /** quantize: the starts of the selected clips (one per linked group) jump to the nearest grid point */
  function quantize() {
    const pg = beatsOn && projGrid();
    if (!pg) { toast(t("ed.q_no_grid"), true); return; }
    if (!sel.length) { toast(t("ed.q_no_sel"), true); return; }
    commit(p => {
      const seen = new Set();
      let any = false;
      for (const id of sel) {
        const c = M.clipOf(p, id);
        if (!c || seen.has(c.id) || c.id === pg.clip) continue;
        M.expand(p, [c.id]).forEach(x => seen.add(x.id));
        const d = EdGrid.nearest(pg.g, p.settings.fps, c.start, gridDiv()) - c.start;
        if (d && M.move(p, [c.id], d)) any = true;
      }
      return any;
    });
  }
  function setIn(f) {
    const a = f == null ? here() : f, r = proj.range, end = Math.max(M.projectEnd(proj), a + 1);
    setRange(a, r && r[1] > a ? r[1] : end);
  }
  function setOut(f) {
    const b = f == null ? here() : f, r = proj.range;
    if (b < 1) return;
    setRange(r && r[0] < b ? r[0] : 0, b);
  }
  function jump(dir) { const f = M.editPoint(proj, here(), dir); if (f != null) { EdPlayer.pause(); EdPlayer.seek(f); EdTimeline.reveal(f); } }
  function jumpMarker(dir) {
    const ms = (proj.markers || []).map(m => m.t).sort((a, b) => a - b);
    if (!ms.length) return;
    const cur = here();
    const f = dir > 0 ? ms.find(t => t > cur) : [...ms].reverse().find(t => t < cur);
    if (f != null) { EdPlayer.pause(); EdPlayer.seek(f); EdTimeline.reveal(f); }
  }
  function zoomToSel() {
    const cs = selClips();
    if (cs.length) EdTimeline.fitRange(Math.min(...cs.map(c => c.start)), Math.max(...cs.map(c => M.end(c))));
    else if (proj.range) EdTimeline.fitRange(proj.range[0], proj.range[1]);
    else EdTimeline.fit();
  }
  function renderRange() {
    const r = proj && proj.range;
    $("ed_range_play").disabled = !proj || !proj.clips.length;
    $("ed_range_play").title = t(r ? "ed.preview_range_tip" : "ed.preview_all_tip");
    const xl = exportLabel();
    $("ed_export").title = xl ? t("ed.export_range_tip", { range: xl }) : t("ed.export_all_tip");
    $("ed_export").classList.toggle("ranged", !!xl);
    $("ed_xrange").hidden = !xl; $("ed_xrange").textContent = xl;
    $("ed_xrange").title = t("ed.xrange_tip");
    renderGridBar();
  }
  /** snap resolution and ruler mode follow the project; only usable with the grid on */
  function renderGridBar() {
    const s = $("ed_snapdiv"), r = $("ed_ruler");
    if (!s) return;
    s.value = gridDiv(); s.disabled = !beatsOn || !proj;
    r.disabled = !beatsOn || !proj;
    r.classList.toggle("on", !!(proj && proj.grid && proj.grid.ruler === "bars"));
  }
  /** grids of the songs on the timeline that have none yet are analysed (audio items and videos with sound) */
  async function ensureGrids(force) {
    const want = new Map();
    for (const c of proj.clips) {
      if (M.trackOf(proj, c.track).kind !== "audio") continue;
      const it = c.asset.type === "audio" ? audLib().find(x => x.id === c.asset.id) : vidLib().find(x => x.id === c.asset.id);
      if (it && (force || !it.grid)) want.set(c.asset.id, c.asset);
    }
    if (!want.size) return 0;
    toast(t("ed.grid_analyzing", { n: want.size }));
    let bad = 0;
    for (const a of want.values()) {
      try { await post("/api/grid/analyze", { kind: gridKind(a), id: a.id }); }
      catch (e) { bad++; }
    }
    await Promise.all([mediaLibs(), App.reloadLib()]);
    beatCache = null; EdTimeline.draw(); EdInspector.render(); renderRange();
    return bad;
  }
  /** switching the beat grid on analyses the songs that have no grid yet */
  async function toggleBeats() {
    beatsOn = !beatsOn; beatCache = null;
    try { localStorage.setItem(LS_BEATS, beatsOn ? "1" : "0"); } catch (e) { }
    $("ed_beats").classList.toggle("on", beatsOn);
    EdTimeline.draw(); renderRange(); renderTime();
    if (!beatsOn || !proj) return;
    if (!proj.clips.some(c => M.trackOf(proj, c.track).kind === "audio") && !(proj.grid && proj.grid.mode === "free")) { toast(t("ed.beats_none"), true); return; }
    await ensureGrids(false);
    if (!projGrid()) toast(t("act.no_bpm"), true);
  }

  // ---------------------------------------------------------------- frames of the sources (LTX tie-ins)
  function sourceFrame(url, sec) {
    return new Promise((res, rej) => {
      const v = document.createElement("video");
      const fail = () => rej(new Error(t("ed.frame_failed")));
      const to = setTimeout(fail, 15000);
      v.muted = true; v.preload = "auto";
      v.onerror = fail;
      v.onloadeddata = () => { v.currentTime = Math.max(0, Math.min((v.duration || 0) - 0.02, sec)); };
      v.onseeked = () => {
        clearTimeout(to);
        const c = document.createElement("canvas"); c.width = v.videoWidth; c.height = v.videoHeight;
        c.getContext("2d").drawImage(v, 0, 0);
        res(c.toDataURL("image/png"));
        v.removeAttribute("src"); v.load();
      };
      v.src = url;
    });
  }
  /** save one source frame of a video clip into the image library; returns the new item */
  async function grabFrame(c, k) {
    const m = media(c.asset), sec = (c.src_in + k) / F() + 0.5 / F();
    const data = await sourceFrame(m.url, sec);
    const r = await post("/api/images/upload", { name: `frame_${c.asset.id}_${Math.round(sec * 1000)}ms.png`, data, category: "frames", source: "frame_grab" });
    await Images.reloadLib(); App.libsChanged();
    return r.item;
  }
  async function frameToImages(c) {
    try {
      const k = Math.max(0, Math.min(M.dur(c) - 1, here() - c.start));
      await grabFrame(c, k);
      toast(t("frame.saved_lib"));
    } catch (e) { toast(e.message, true); }
  }
  /** snapshot of the monitor (all tracks composited) */
  async function monitorToImages() {
    try {
      const data = $("ed_screen").toDataURL("image/png");
      await post("/api/images/upload", { name: `${proj.name}_${here()}.png`, data, category: "frames", source: "frame_grab" });
      await Images.reloadLib(); App.libsChanged(); toast(t("frame.saved_lib"));
    } catch (e) { toast(e.message, true); }
  }
  /** hand a gap between two clips to LTX: last frame before it -> start image, first frame after it -> end image */
  async function fillGap(tid, f) {
    const g = M.gapAt(proj, tid, f);
    if (!g) return;
    const a = M.clipsOn(proj, tid).find(c => M.end(c) === g.from), b = M.clipsOn(proj, tid).find(c => c.start === g.from + g.len);
    if (!a || !b || a.asset.type !== "video" || b.asset.type !== "video") { toast(t("ed.fill_needs"), true); return; }
    try {
      toast(t("ed.fill_busy"));
      const first = await grabFrame(a, M.dur(a) - 1), last = await grabFrame(b, 0);
      App.setTab("create");
      await Create.fillGap(first, last, g.len / F(), proj.settings.fps);
      toast(t("ed.fill_ready", { s: fmt(g.len / F(), 2) }));
    } catch (e) { toast(e.message, true); }
  }

  // ---------------------------------------------------------------- video for a range (LTX audio -> video)
  /** can the in/out range be handed to audio -> video? {ok, why, slot} */
  function a2vCheck() {
    const r = proj && proj.range;
    if (!r) return { ok: false, why: t("ed.a2v_norange") };
    const slot = M.ltxSlot(r[1] - r[0], F());
    if (!slot.ok) return { ok: false, why: t("ed.a2v_long", { s: fmt(slot.maxSec, 1) }), slot };
    if (!proj.clips.some(c => M.trackOf(proj, c.track).kind === "audio" && c.start < r[1] && M.end(c) > r[0])) return { ok: false, why: t("ed.a2v_nosound"), slot };
    return { ok: true, slot };
  }
  /** render the sound (and the first picture) of the range and set up Create with it; the result comes back by itself */
  async function rangeToA2v() {
    const chk = a2vCheck();
    if (!chk.ok) { toast(chk.why, true); return; }
    const [a, b] = proj.range, s = chk.slot;
    try {
      EdPlayer.pause(); toast(t("ed.a2v_busy"));
      const r = await post("/api/editor/a2v_source", { project: proj, range: [a, b], fps: s.fps, frames: s.frames });
      const tempo = proj.clips.filter(c => M.trackOf(proj, c.track).kind === "audio" && c.start < b && M.end(c) > a)
        .map(c => media(c.asset).bpm).find(v => v > 20);
      const [w, h] = M.ltxSize(proj.settings.w, proj.settings.h);
      App.setTab("create");
      await Create.fromTimeline({ pid: proj.id, name: proj.name, from: a, to: b, F: F(), label: `${clock(a)} - ${clock(b)}` },
        { audio: r.audio.file, image: r.image ? r.image.file : "", bpm: tempo || 0, fps: s.fps, sec: s.sec, width: w, height: h });
    } catch (e) { toast(e.message, true); }
  }
  function playheadCheck(withAudio) {
    if (!proj) return { ok: false, why: t("err.ed_empty") };
    const f = here(), slot = M.ltxSlot(Math.round(20 * F()), F());
    if (withAudio) {
      const endF = f + Math.round(slot.sec * F());
      if (!proj.clips.some(c => M.trackOf(proj, c.track).kind === "audio" && c.start < endF && M.end(c) > f)) {
        return { ok: false, why: t("ed.playhead_nosound"), slot, f };
      }
    }
    return { ok: true, slot, f };
  }
  async function playheadToCreate(withAudio) {
    const chk = playheadCheck(withAudio);
    if (!chk.ok) { toast(chk.why, true); return; }
    const f = chk.f, s = chk.slot, fpsProj = F();
    try {
      EdPlayer.pause(); toast(t(withAudio ? "ed.a2v_busy" : "ed.playhead_busy"));
      const r = await post("/api/editor/playhead_source", {
        project: proj, frame: f, fps: s.fps, frames: s.frames, with_audio: !!withAudio,
      });
      const endF = f + Math.round(s.sec * fpsProj);
      const audClips = proj.clips.filter(c => M.trackOf(proj, c.track).kind === "audio" && c.start < endF && M.end(c) > f);
      const tempo = audClips.map(c => media(c.asset).bpm).find(v => v > 20);
      const top = proj.tracks.find(tr => tr.kind === "video" && !tr.lock && !tr.mute);
      const nextVid = top ? M.clipsOn(proj, top.id).find(c => c.start > f) : null;
      let defSec = nextVid ? (nextVid.start - f) / fpsProj : 5;
      if (defSec < 0.3 || defSec > s.sec) defSec = 5;
      if (withAudio && audClips.length) {
        const firstAud = Math.min(...audClips.map(c => c.start));
        if (firstAud > f) {
          const need = (firstAud - f) / fpsProj + 2;
          if (need > defSec) defSec = Math.min(s.sec, Math.round(need * 10) / 10);
        }
      }
      defSec = Math.max(0.5, Math.min(s.sec, Math.round(defSec * 100) / 100));
      const [w, h] = M.ltxSize(proj.settings.w, proj.settings.h);
      const mode = withAudio ? "a2v" : (r.image ? "i2v" : "t2v");
      App.setTab("create");
      await Create.fromTimeline({ pid: proj.id, name: proj.name, from: f, to: null, F: fpsProj, label: `${clock(f)}+` },
        { mode, audio: r.audio ? r.audio.file : "", image: r.image ? r.image.file : "", bpm: tempo || 0, fps: s.fps, sec: defSec, width: w, height: h });
    } catch (e) { toast(e.message, true); }
  }
  /** a generated video (library id) for a remembered range `slot` = {pid, from, to, F, audio0, skip, take}: lay it over
      that range. `from` is the timeline frame of the video's frame 0 when its sound starts at second `audio0` of the
      loaded audio file (a moved audio start in Create moves the clip along); `skip` hides the first frames (a
      continuation repeats its predecessor's last picture there); `take` > 1 names the new track after the take.
      Returns false when the project is gone; throws when saving failed (worth another try). */
  async function placeResult(slot, id) {
    await ready(); await mediaLibs();
    const it = vidLib().find(x => x.id === id);
    if (!it) throw new Error(t("ed.a2v_place_failed"));
    let fps = slot.F;
    const apply = p => {
      fps = p.settings.fps;
      const k = p.settings.fps / slot.F;                                            // the project fps may have changed since
      const au = it.inputs && it.inputs.audio;
      const off = (slot.mode || "a2v") === "a2v"
        ? Math.round((((au && au.start) || 0) - (slot.audio0 || 0)) * p.settings.fps)
        : 0;
      const dur = Math.floor(it.frames / it.fps * p.settings.fps + 1e-6);
      const at = Math.round(slot.from * k) + off;
      const left = slot.to != null ? Math.round(slot.to * k) - at : 0;             // the range cuts the end of the take
      const len = left > 0 ? Math.min(left, dur) : dur;
      const take = slot.take >= 1 ? t("ed.take_track", { n: slot.take }) : "";             // names only a newly made track
      return M.placeResult(p, { type: "video", id, len, name: it.title || "" }, at, { skip: slot.skip || 0, trackName: take });
    };
    await loadList();
    if (!list.some(x => x.id === slot.pid)) { toast(t("ed.a2v_gone"), true); return false; }
    let res, name, track;
    if (proj && proj.id === slot.pid) {
      if (!active && !dirty && !saving) {                                            // somebody else may have saved in the meantime
        const cur = await get("/api/editor/project?id=" + encodeURIComponent(proj.id));
        if (cur.rev !== rev) adopt(cur);
      }
      res = commit(apply);
      if (!res) { toast(t("ed.a2v_place_failed"), true); return false; }
      name = proj.name; track = M.trackOf(proj, res.track).name;
      redraw(); await flush();
      if (!M.clipOf(proj, res.ids[0])) return false;                                 // the stored version was loaded instead (told)
    } else {
      if (Build.held()) throw new Error(t("build.blocked"));
      const other = await get("/api/editor/project?id=" + encodeURIComponent(slot.pid));
      res = apply(other);
      if (!res) { toast(t("ed.a2v_place_failed"), true); return false; }
      name = other.name; track = M.trackOf(other, res.track).name;
      const r = await post("/api/editor/project/save", { project: other, base_rev: other.rev });
      if (r.conflict) throw new Error(t("ed.conflict"));
    }
    const goThere = async () => {
      App.setTab("editor"); await ready();
      if (proj.id !== slot.pid) await open(slot.pid);
      setTimeout(() => { EdPlayer.seek(res.start); if (M.clipOf(proj, res.ids[0])) { setSel(res.ids.slice()); show(res.ids[0]); } }, 150);
    };
    toast(t("ed.a2v_placed", { project: name, track, at: EdTimeline.tc(res.start, fps, true) }), false, null, { label: t("send.open"), run: goThere });
    return true;
  }

  // ---------------------------------------------------------------- track headers
  const HEAD_FULL = 50;              // below this a head shows only its first row (an audio track hides the gain slider)
  function renderHeads() {
    const box = $("ed_heads");
    const solo = proj.tracks.some(x => x.solo);
    box.innerHTML = `<div class="ed-headtop" style="height:${EdTimeline.RULER}px"></div>` + proj.tracks.map(tr => `<div class="ed-head ${tr.kind}${EdTimeline.trackH(tr) < HEAD_FULL ? " short" : ""}" data-id="${esc(tr.id)}" style="height:${EdTimeline.trackH(tr)}px">
      <div class="ed-hrow"><b class="ed-hname" title="${esc(t("ed.track_rename"))}">${esc(tr.name)}</b>
        <button class="ed-tb${tr.mute ? " on" : ""}" data-a="mute" aria-pressed="${!!tr.mute}" title="${esc(t(tr.kind === "video" ? "ed.hide" : "ed.mute"))}">${tr.kind === "video" ? Icon("eye") : "M"}</button>
        ${tr.kind === "audio" ? `<button class="ed-tb${tr.solo ? " on solo" : ""}" data-a="solo" aria-pressed="${!!tr.solo}" title="${esc(t("ed.solo"))}">S</button>` : ""}
        <button class="ed-tb${tr.lock ? " on" : ""}" data-a="lock" aria-pressed="${!!tr.lock}" title="${esc(t("ed.lock"))}">${Icon("lock")}</button>
        <button class="ed-tb" data-a="more" title="${esc(t("ed.track_menu"))}">⋯</button></div>
      ${tr.kind === "audio" ? `<div class="ed-hrow gain"><input type="range" min="-24" max="12" step="0.5" value="${tr.gain_db || 0}" data-a="gain" title="${esc(t("ed.track_gain"))}"><small>${(tr.gain_db || 0) > 0 ? "+" : ""}${fmt(tr.gain_db || 0, 1)}</small></div>` : ""}
      ${solo && tr.kind === "audio" && !tr.solo ? `<i class="ed-dimmed"></i>` : ""}
      <i class="ed-hresize" title="${esc(t("ed.track_resize_tip"))}"></i></div>`).join("");
    box.querySelectorAll(".ed-head").forEach(h => {
      const id = h.dataset.id;
      h.querySelectorAll("button").forEach(b => b.onclick = () => {
        const a = b.dataset.a;
        if (a === "more") { Menu.at(b, EdMenus.track(id)); return; }
        commit(p => { const tr = M.trackOf(p, id); tr[a] = !tr[a]; return true; });
      });
      const rg = h.querySelector("input[type=range]");
      if (rg) {
        let baseGain = null;
        rg.oninput = () => {
          const v = +rg.value, tr = M.trackOf(proj, id);
          if (baseGain === null && tr) baseGain = tr.gain_db || 0;
          rg.nextElementSibling.textContent = (v > 0 ? "+" : "") + fmt(v, 1);
          if (tr) { tr.gain_db = v; EdPlayer.draw(); }
        };
        rg.onchange = () => {
          const v = +rg.value, prev = baseGain; baseGain = null;
          if (prev !== null) { const tr = M.trackOf(proj, id); if (tr) tr.gain_db = prev; }
          commit(p => { M.trackOf(p, id).gain_db = v; return true; });
        };
        rg.ondblclick = () => {
          baseGain = null; rg.value = 0; rg.nextElementSibling.textContent = fmt(0, 1);
          commit(p => { const tr = M.trackOf(p, id); if ((tr.gain_db || 0) === 0) return false; tr.gain_db = 0; return true; });
        };
      }
      h.querySelector(".ed-hname").ondblclick = () => renameTrack(id);
      const grip = h.querySelector(".ed-hresize");
      if (grip) {
        grip.addEventListener("pointerdown", e => {
          if (e.button !== 0) return;
          e.preventDefault(); e.stopPropagation();
          grip.setPointerCapture(e.pointerId);
          const y0 = e.clientY, h0 = h.getBoundingClientRect().height;
          const mv = ev => {
            const nh = EdTimeline.setTrackH(id, h0 + (ev.clientY - y0));
            h.style.height = nh + "px"; h.classList.toggle("short", nh < HEAD_FULL);
          };
          const up = () => { grip.removeEventListener("pointermove", mv); grip.removeEventListener("pointerup", up); grip.removeEventListener("pointercancel", up); };
          grip.addEventListener("pointermove", mv); grip.addEventListener("pointerup", up); grip.addEventListener("pointercancel", up);
        });
        grip.addEventListener("dblclick", e => {
          e.stopPropagation();
          EdTimeline.resetTrackH(id);
          const tr = M.trackOf(proj, id);
          if (tr) { const nh = EdTimeline.trackH(tr); h.style.height = nh + "px"; h.classList.toggle("short", nh < HEAD_FULL); }
        });
      }
    });
  }
  async function renameTrack(id) {
    const n = ((await App.ask(t("ed.rename_track"), M.trackOf(proj, id).name)) || "").trim().slice(0, 24);
    if (n) commit(p => { M.trackOf(p, id).name = n; return true; });
  }
  async function removeTrack(id) {
    if (M.trackOf(proj, id).lock) return toast(t("send.locked"), true);
    if (M.clipsOn(proj, id).length && !(await App.confirm(t("ed.track_del_confirm"), t("ed.track_del"), t("ed.track_del")))) return;
    if (!commit(p => M.removeTrack(p, id), true)) toast(t("ed.track_last"), true);
  }

  // ---------------------------------------------------------------- edit commands
  function del(ripple) {
    if (selTrans) { if (commit(p => M.removeTransition(p, selTrans))) { selTrans = null; redraw(); } return; }
    const r = sel.length && commit(p => M.remove(p, sel, ripple));
    if (r) { sel = []; redraw(); }
    if (r === "gap") toast(t("ed.ripple_kept"));
  }
  function split(f) {
    const at = f == null ? here() : f;
    const under = sel.filter(id => { const c = M.clipOf(proj, id); return c && c.start < at && M.end(c) > at; });
    const made = commit(p => M.split(p, under, at));                     // selection under the playhead, else everything there
    if (made && made.length) setSel(made);
  }
  /** trim start ("l") or end ("r") of selected clip(s) (or clips spanning the playhead) directly to the playhead */
  function trimToPlayhead(side, f) {
    const at = f == null ? here() : f;
    // only clips the playhead lies inside: a selected clip elsewhere would be stretched or cut toward the playhead
    const spans = c => !!c && !M.trackOf(proj, c.track).lock && c.start < at && M.end(c) > at;
    const targets = (sel.length ? sel.map(id => M.clipOf(proj, id)) : proj.clips).filter(spans).map(c => c.id);
    if (!targets.length) return;
    commit(p => {
      let any = false;
      for (const id of targets) {
        const c = M.clipOf(p, id);
        if (!c || M.trackOf(p, c.track).lock) continue;
        const d = side === "l" ? at - c.start : at - M.end(c);
        if (d && M.trim(p, id, side, d, lenOf) !== 0) any = true;
      }
      return any;
    });
  }
  function toggleLink() {
    if (selClips().some(c => c.link)) commit(p => M.unlink(p, sel)); else if (!commit(p => M.link(p, sel))) toast(t("ed.link_hint"), true);
  }
  function toggleSnap() { snap = !snap; $("ed_snap").classList.toggle("on", snap); }
  function renderPlayModes() {
    for (const [id, on] of [["ed_follow", followOn], ["ed_loop", loopOn]]) { $(id).classList.toggle("on", on); $(id).setAttribute("aria-pressed", on); }
  }
  /** whether the timeline scrolls along with the playhead during playback */
  function toggleFollow() {
    followOn = !followOn;
    try { localStorage.setItem(LS_FOLLOW, followOn ? "1" : "0"); } catch (e) { }
    renderPlayModes();
    if (followOn && EdPlayer.isPlaying()) { EdTimeline.follow(EdPlayer.time()); EdTimeline.draw(); }
  }
  function toggleLoop() {
    loopOn = !loopOn;
    try { localStorage.setItem(LS_LOOP, loopOn ? "1" : "0"); } catch (e) { }
    renderPlayModes();
    EdPlayer.setLoop(loopOn);
  }
  /** change project fps: every frame value is rescaled so clips keep their time */
  function setFps(nf) {
    const of = F();
    if (nf === of) return;
    commit(p => M.setFps(p, nf), true);
    EdPlayer.seek(Math.round(EdPlayer.time() * nf / of));
  }

  // ---------------------------------------------------------------- monitor / transport
  function resizeScreen() {
    if (!proj) return;
    const box = $("ed_screen_box"), cv = $("ed_screen");
    const bw = box.clientWidth - 16, bh = box.clientHeight - 16;
    if (bw <= 0 || bh <= 0) return;
    const k = Math.min(bw / proj.settings.w, bh / proj.settings.h);
    const w = Math.max(16, Math.floor(proj.settings.w * k)), h = Math.max(16, Math.floor(proj.settings.h * k));
    cv.style.width = w + "px"; cv.style.height = h + "px";
    const dpr = Math.min(2, window.devicePixelRatio || 1), cap = Math.min(1, proj.settings.w / (w * dpr));
    EdPlayer.resize(Math.round(w * dpr * cap), Math.round(h * dpr * cap));
    EdStage.update();
  }
  function renderTime(f) {
    if (!proj) return;
    const fr = f == null ? EdPlayer.time() : f, Fp = F();
    const tc = x => { const s = Math.floor(x / Fp), r = Math.floor(x - s * Fp); return `${String(Math.floor(s / 3600)).padStart(2, "0")}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}:${String(r).padStart(2, "0")}`; };
    $("ed_tc").textContent = tc(fr);
    $("ed_tc_total").textContent = tc(M.projectEnd(proj));
    const tb = $("ed_tc_bar");
    if (tb) {
      const pg = beatsOn && projGrid();
      if (pg) {
        const secT = fr / Fp, b = EdGrid.beatOf(pg.g, secT);
        const bpm = EdGrid.bpmAt(pg.g, b);
        tb.textContent = `${EdGrid.label(pg.g, secT)} · ${fmt(bpm, 1)} BPM`;
        tb.hidden = false;
      } else tb.hidden = true;
    }
    EdInspector.tick(Math.round(fr));
    EdCurves.draw();
    EdGridView.draw();
    EdStage.update();
  }
  function renderPlay() {
    $("ed_play").textContent = EdPlayer.isLoading() ? "…" : EdPlayer.isPlaying() ? "⏸" : "▶";
    cancelAnimationFrame(meterRaf);
    if (EdPlayer.isPlaying()) meterLoop(); else setMeter([0, 0]);
    EdStage.update();
  }
  function meterLoop() { setMeter(EdPlayer.levels()); meterRaf = requestAnimationFrame(meterLoop); }
  function setMeter(lv) {
    ["ed_ml", "ed_mr"].forEach((id, i) => {
      const db = lv[i] > 0 ? 20 * Math.log10(lv[i]) : -60;
      const el = $(id);
      el.style.width = Math.max(0, Math.min(100, (db + 60) / 60 * 100)) + "%";
      el.classList.toggle("hot", db > -1);
    });
  }
  const step = d => { EdPlayer.pause(); EdPlayer.seek(Math.max(0, here() + d)); };
  function stepBeat(dir, bar) {
    const pg = beatsOn && projGrid();
    if (!pg) { step(dir * (bar ? Math.round(F()) : 1)); return; }
    const f = EdGrid.stepPoint(pg.g, F(), here(), dir, bar ? "bar" : gridDiv());
    if (f != null) { EdPlayer.pause(); EdPlayer.seek(Math.max(0, f)); EdTimeline.reveal(f); }
  }
  function nudgeSel(dir, coarse) {
    if (!sel.length) return;
    let d = dir;
    if (coarse) {
      const pg = beatsOn && projGrid();
      if (pg) {
        const c0 = selClips()[0];
        const ref = c0 ? c0.start : here();
        const nxt = EdGrid.stepPoint(pg.g, F(), ref, dir, gridDiv());
        d = nxt != null ? nxt - ref : dir * Math.round(F() / 2);
      } else d = dir * 10;
    }
    if (d) commit(p => M.move(p, sel, d));
  }

  // ---------------------------------------------------------------- export
  async function submitExport(opts) {
    if (!proj || Build.blocked()) return;
    if (!proj.clips.length) { toast(t("err.ed_empty"), true); return; }
    if (M.overlapsAny(proj)) { toast(t("err.ed_overlap"), true); return; }
    if (!(await flushed())) return;
    try {
      const r = await post("/api/editor/export", { id: proj.id, opts: { crf: +$("ed_crf").value, preset: "medium", ...opts } });
      lastJob = r.id;
      pollExport();
    } catch (e) { toast(e.message, true); }
  }
  const exportNow = () => submitExport({ range: proj && proj.export_range ? proj.export_range : null });
  /** render the in/out range (or everything) exactly like the export, small and quick, and play it */
  const previewRange = () => { EdPlayer.pause(); submitExport({ range: proj && proj.range ? proj.range : null, preview: true }); };
  function showPreview(j) {
    const url = "/api/editor/export/preview?id=" + j.id, box = $("edp_box");
    closePreview();
    box.innerHTML = `<div class="vstage"><video class="active edp-video" controls playsinline preload="auto" src="${url}"></video><video class="vstandby edp-video" controls playsinline preload="auto" src="${url}"></video></div>`;
    $("edp_title").textContent = t("ed.preview_title", { name: j.name }) + (j.range ? ` · ${clock(j.range[0])} - ${clock(j.range[1])}` : "");
    $("m_ed_preview").hidden = false;
    // the rendered sound loops in WebAudio and a second video takes over at the seam: no pause between passes
    const frames = j.range ? j.range[1] - j.range[0] : M.projectEnd(proj);
    Create.seamless(box, url, { audio: true, loopSec: frames / F() }).play().catch(() => { });
  }
  function closePreview() {
    const box = $("edp_box");
    if (!box.firstChild) return;
    Create.stopSeamless();
    for (const v of box.querySelectorAll("video")) { v.pause(); v.removeAttribute("src"); v.load(); }
    box.innerHTML = "";
  }
  let dismissedExp = null;
  async function pollExport() {
    clearTimeout(pollT);
    let st;
    try { st = await get("/api/editor/export/state"); } catch (e) { pollT = setTimeout(pollExport, 3000); return; }
    const mine = st.jobs.filter(j => proj && j.project_id === proj.id);
    const j = mine.find(x => x.id === lastJob) || mine[0];
    const box = $("ed_exp");
    if (!j || (j.status !== "running" && j.status !== "queued" && j.id === dismissedExp)) { box.innerHTML = ""; $("ed_export").disabled = false; return; }
    const busy = j.status === "running" || j.status === "queued";
    const err = j.error ? I18N.t(j.error.key, j.error.params || {}) : "";
    box.innerHTML = busy
      ? `<div class="ed-prog"><i style="width:${Math.max(2, j.pct || 0)}%"></i></div><small>${esc(t(j.label))} · ${fmt(j.pct || 0, 0)}%</small><button class="icon sm" id="ed_exp_x" title="${esc(t("job.cancel"))}">✕</button>`
      : j.status === "ok" ? `<span class="tag ok">✓</span><small title="${esc(t(j.preview ? "ed.preview_done" : "ed.export_done", { s: fmt(j.wall_s || 0, 1) }))}">${esc(t(j.preview ? "ed.preview_done_short" : "ed.export_done_short", { s: fmt(j.wall_s || 0, 1) }))}</small><button class="btn sm ghost" id="ed_exp_show">${esc(t("ed.show_in_lib"))}</button><button class="icon sm" id="ed_exp_dismiss" title="${esc(t("lin.close_tip"))}">✕</button>`
        : `<span class="tag ${j.status === "error" ? "error" : ""}">${esc(t(j.label || "job.s_error"))}</span>${err ? `<small class="ed-err" title="${esc(err)}">${esc(err)}</small>` : ""}<button class="icon sm" id="ed_exp_dismiss" title="${esc(t("lin.close_tip"))}">✕</button>`;
    if ($("ed_exp_x")) $("ed_exp_x").onclick = () => post("/api/editor/export/cancel", { id: j.id }).then(pollExport);
    if ($("ed_exp_dismiss")) $("ed_exp_dismiss").onclick = () => { dismissedExp = j.id; box.innerHTML = ""; };
    if ($("ed_exp_show")) $("ed_exp_show").onclick = () => { if (j.preview) showPreview(j); else { App.select(j.out_id, true); App.setTab("create"); } };
    $("ed_export").disabled = busy;
    $("ed_range_play").disabled = busy;
    if (busy) { pollT = setTimeout(pollExport, 700); return; }
    if (j.status === "ok" && j.id === lastJob) {
      lastJob = null;
      if (j.preview) { if (active) showPreview(j); }
      else { App.reloadLib(); toast(t("ed.export_done", { s: fmt(j.wall_s || 0, 1) })); }
    }
  }

  // ---------------------------------------------------------------- keys
  function onKey(e) {
    if (!active || !proj || e.defaultPrevented) return;
    const tg = e.target;
    if (tg && tg.closest && (tg.closest("input:not([type=checkbox]), textarea, select") || tg.isContentEditable)) return;
    if (document.querySelector(".modal:not([hidden])")) return;
    // AltGr (German "[", "]", "\") arrives as Ctrl+Alt: a printed character, not a shortcut with modifiers
    const ag = (e.getModifierState && e.getModifierState("AltGraph")) || (e.ctrlKey && e.altKey && !e.metaKey && e.key.length === 1 && !/^[a-z0-9]$/i.test(e.key));
    const k = e.key, low = k.toLowerCase(), c = !ag && (e.ctrlKey || e.metaKey);
    // beat / bar steps by key position: on QWERTZ Shift+, is ";" and the "<" key sits elsewhere
    const beatDir = e.code === "Comma" || (!e.code && k === ",") ? -1 : e.code === "Period" || (!e.code && k === ".") ? 1 : 0;
    if (e.altKey && !ag) {
      if (!c && (k === "ArrowLeft" || k === "ArrowRight")) { nudgeSel(k === "ArrowLeft" ? -1 : 1, e.shiftKey); e.preventDefault(); }
      return;
    }
    let done = true;
    if (k === " ") EdPlayer.toggle();
    else if (c && low === "z") (e.shiftKey ? doRedo() : doUndo());
    else if (c && low === "y") doRedo();
    else if (c && low === "l") toggleLink();
    else if (c && low === "a") setSel(proj.clips.map(x => x.id));
    else if (c && low === "c") done = copySel();
    else if (c && low === "x") cutSel();
    else if (c && low === "v") paste();
    else if (c && low === "d") duplicate();
    else if (c) done = false;
    else if (low === "s") split();
    else if (k === "[") trimToPlayhead("l");
    else if (k === "]") trimToPlayhead("r");
    else if (low === "t") applyTransition(null);
    else if (low === "m") marker();
    else if (low === "i" && e.shiftKey) exportIn();
    else if (low === "o" && e.shiftKey) exportOut();
    else if (low === "i") setIn();
    else if (low === "o") setOut();
    else if (low === "q") quantize();
    else if (low === "g") EdGridView.toggle();
    else if (low === "x") setRange(null);
    else if (low === "r") previewRange();
    else if (low === "b") toggleBeats();
    else if (low === "l") toggleLoop();
    else if (low === "f") toggleFollow();
    else if (low === "n") toggleSnap();
    else if (low === "k") EdCurves.toggle();
    else if (k === "Delete" || k === "Backspace") del(e.shiftKey);
    else if (k === "ArrowLeft") step(e.shiftKey ? -Math.round(F()) : -1);
    else if (k === "ArrowRight") step(e.shiftKey ? Math.round(F()) : 1);
    else if (beatDir) stepBeat(beatDir, e.shiftKey);
    else if (k === "ArrowUp") (e.shiftKey ? jumpMarker(-1) : jump(-1));
    else if (k === "ArrowDown") (e.shiftKey ? jumpMarker(1) : jump(1));
    else if (low === "z") zoomToSel();
    else if (k === "Home") EdPlayer.seek(0);
    else if (k === "End") EdPlayer.seek(M.projectEnd(proj));
    else if (k === "+" || k === "=" || e.code === "NumpadAdd") EdTimeline.zoom(1.25);
    else if (k === "-" || k === "_" || e.code === "NumpadSubtract") EdTimeline.zoom(0.8);
    else if (k === "\\" || k === "0") EdTimeline.fit();
    else if (k === "Escape") setSel([]);
    else done = false;
    if (done) e.preventDefault();
  }

  // ---------------------------------------------------------------- init / activate
  function init() {
    if (!$("tab-editor")) return;
    EdPlayer.init($("ed_screen"), {
      project: () => proj, media, titleUrl,
      onTime: f => { renderTime(f); if (followOn && EdPlayer.isPlaying()) EdTimeline.follow(f); EdTimeline.draw(); },
      onState: renderPlay,
    });
    EdPlayer.setLoop(loopOn);
    $("ed_loop").onclick = toggleLoop; $("ed_follow").onclick = toggleFollow;
    $("ed_crop").onclick = () => EdStage.setCropMode(!EdStage.cropMode());
    renderPlayModes();
    EdTimeline.init($("ed_tl"), host);
    EdCurves.init();
    EdGridView.init();
    EdProxy.init(() => { EdTimeline.draw(); EdPlayer.draw(); });
    EdSide.init();
    Menu.bind($("ed_heads"), e => { const h = e.target.closest(".ed-head"); return h ? EdMenus.track(h.dataset.id) : EdMenus.tracks(); });
    EdStage.init($("ed_screen_box"), $("ed_screen"));
    Menu.bind($("ed_screen_box"), e => { const id = EdStage.hit(e.clientX, e.clientY); return id ? EdMenus.clipAt(id) : EdMenus.monitor(); });
    $("ed_proj").onchange = () => open($("ed_proj").value).catch(e => toast(e.message, true));
    $("ed_new").onclick = create;
    $("ed_more").onclick = () => Menu.at($("ed_more"), EdMenus.project());
    $("ed_undo").onclick = doUndo; $("ed_redo").onclick = doRedo;
    $("ed_play").onclick = () => EdPlayer.toggle();
    if ($("ed_tc_bar")) $("ed_tc_bar").onclick = () => EdGridView.toggle();
    $("ed_home").onclick = () => EdPlayer.seek(0);
    $("ed_end").onclick = () => EdPlayer.seek(M.projectEnd(proj));
    $("ed_prev").onclick = () => step(-1); $("ed_next").onclick = () => step(1);
    $("ed_in").onclick = () => setIn(); $("ed_out").onclick = () => setOut();
    $("ed_range_play").onclick = previewRange;
    $("ed_snapdiv").innerHTML = EdGrid.DIVS.map(d => `<option value="${d}">${esc(t("ed.div_" + d.replace("/", "_")))}</option>`).join("");
    $("ed_snapdiv").onchange = e => setProjGrid({ snap: e.target.value });
    $("ed_xrange").onclick = () => { const r = proj && proj.export_range; if (r) { EdPlayer.pause(); EdPlayer.seek(r[0]); EdTimeline.reveal(r[0]); } };
    $("ed_ruler").onclick = () => setProjGrid({ ruler: proj.grid && proj.grid.ruler === "bars" ? "time" : "bars" });
    window.addEventListener("vs:lang", () => { const v = gridDiv(); $("ed_snapdiv").innerHTML = EdGrid.DIVS.map(d => `<option value="${d}">${esc(t("ed.div_" + d.replace("/", "_")))}</option>`).join(""); $("ed_snapdiv").value = v; renderRange(); });
    $("ed_add_v").onclick = () => commit(p => !!M.addTrack(p, "video"));
    $("ed_add_a").onclick = () => commit(p => !!M.addTrack(p, "audio"));
    $("ed_split").onclick = () => split();
    $("ed_xf").onclick = () => applyTransition(null);
    $("ed_title").onclick = () => addTitle();
    $("ed_marker").onclick = () => marker();
    $("ed_delete").onclick = () => del(false);
    $("ed_ripple").onclick = () => del(true);
    $("ed_link").onclick = toggleLink;
    $("ed_snap").onclick = toggleSnap;
    $("ed_beats").onclick = toggleBeats;
    $("ed_beats").classList.toggle("on", beatsOn);
    $("ed_keys").onclick = () => App.showKeys("editor");
    $("ed_zin").onclick = () => EdTimeline.zoom(1.25);
    $("ed_zout").onclick = () => EdTimeline.zoom(0.8);
    $("ed_zfit").onclick = () => EdTimeline.fit();
    if ($("ed_th_dn")) $("ed_th_dn").onclick = () => EdTimeline.scaleTracks(-14);
    if ($("ed_th_up")) $("ed_th_up").onclick = () => EdTimeline.scaleTracks(14);
    $("ed_heads").addEventListener("wheel", e => { if (e.altKey) { e.preventDefault(); EdTimeline.scaleTracks(e.deltaY < 0 ? 12 : -12); } }, { passive: false });
    $("ed_export").onclick = exportNow;
    $("ed_overview").onclick = () => LineageTree.showProject();
    // toolbar buttons must not keep the focus: Space would "click" them again instead of playing. Not in the inspector,
    // where leaving a field on the way to a button is what commits its value.
    $("tab-editor").addEventListener("mousedown", e => { if (e.target.closest(".ed-top button, .ed-tlbar button, .ed-transport button")) e.preventDefault(); });
    new MutationObserver(() => { if ($("m_ed_preview").hidden) closePreview(); })
      .observe($("m_ed_preview"), { attributes: true, attributeFilter: ["hidden"] });
    new ResizeObserver(() => resizeScreen()).observe($("ed_screen_box"));
    initBarFit();
    initSplitter();
    document.addEventListener("keydown", onKey);
    window.addEventListener("beforeunload", e => {
      if (!(dirty || saving) || !proj) return;
      if (!held() && !carried) LastSave.leave(e, LastSave.mine(proj.id), SAVE, saveBody(), App.online() && !retry && !saving);
      else if (!keepMine()) { e.preventDefault(); e.returnValue = ""; }
    });
    window.addEventListener("vs:build", () => { if (proj && dirty) scheduleSave(); else renderSaveState(); });
    window.addEventListener("vs:lang", () => {
      if (!proj) return;
      if (document.activeElement && document.activeElement.id === "ed_t_text") document.activeElement.blur();
      renderHeads(); EdInspector.render(); renderRange(); renderSaveState(); EdTimeline.draw(); pollExport();
    });
  }
  /** the two toolbars drop their button labels when the full row does not fit. Measured instead of a fixed breakpoint,
      since the width they need depends on the language and on what the export status shows right now. */
  function initBarFit() {
    const bars = [...document.querySelectorAll("#tab-editor .ed-top, #tab-editor .ed-tlbar")];
    const fit = bar => {
      if (!bar.clientWidth) return;                     // tab hidden: measure again once it is shown
      bar.classList.remove("compact");
      if (bar.scrollWidth > bar.clientWidth + 1) bar.classList.add("compact");
    };
    let raf = 0;
    const fitAll = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => bars.forEach(fit)); };
    const ro = new ResizeObserver(fitAll), mo = new MutationObserver(fitAll);
    for (const b of bars) { ro.observe(b); mo.observe(b, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["hidden"] }); }
    window.addEventListener("vs:lang", fitAll);
  }
  /** drag the edge above the timeline toolbar to give the tracks more or less room (double-click: default) */
  function initSplitter() {
    const grip = $("ed_split_h"), tab = $("tab-editor"), KEY = "vs_ed_tlh";
    const set = h => { if (h) tab.style.setProperty("--ed-tlh", h + "px"); else tab.style.removeProperty("--ed-tlh"); };
    try { set(+localStorage.getItem(KEY) || 0); } catch (e) { }
    const store = h => { try { localStorage.setItem(KEY, h); } catch (e) { } };
    grip.addEventListener("pointerdown", e => {
      e.preventDefault(); grip.setPointerCapture(e.pointerId);
      const y0 = e.clientY, h0 = (tab.querySelector(".ed-tl").clientHeight || $("ed_curves").clientHeight), max = tab.clientHeight - 2 * 44 - 180;
      let h = h0;
      const move = ev => { h = Math.round(Math.max(120, Math.min(max, h0 + y0 - ev.clientY))); set(h); };
      const up = () => { grip.removeEventListener("pointermove", move); grip.removeEventListener("pointerup", up); grip.removeEventListener("pointercancel", up); store(h); };
      grip.addEventListener("pointermove", move); grip.addEventListener("pointerup", up); grip.addEventListener("pointercancel", up);
    });
    grip.ondblclick = () => { set(0); store(0); };
  }
  async function renameProject() {
    if (Build.blocked()) return;
    const n = ((await App.ask(t("ed.rename_prompt"), proj.name)) || "").trim();
    if (!n) return;
    if (!(await flushed())) return;
    const p = await post("/api/editor/project/rename", { id: proj.id, name: n });
    proj.name = p.name; rev = p.rev; await loadList();
  }
  async function duplicateProject() {
    if (Build.blocked()) return;
    if (!(await flushed())) return;
    const p = await post("/api/editor/project/duplicate", { id: proj.id }); await loadList(); await open(p.id);
  }
  async function deleteProject() {
    if (!(await App.confirm(t("ed.del_confirm", { name: proj.name }), t("ed.delete"), t("ed.delete")))) return;
    const id = proj.id;
    clearTimeout(saveT);
    try { await post("/api/editor/project/delete", { id }); }
    catch (e) { if (dirty) scheduleSave(); toast(e.message, true); return; }      // it still exists, and so does its unsaved work
    clearTimeout(saveT); dirty = carried = false; retry = 0; taken = null;
    for (const name of LastSave.names(id)) LastSave.forget(name);
    proj = null; await ready();
  }

  async function activate() {
    active = true;
    mediaLibs().then(() => { if (active && proj) { beatCache = null; App.libsChanged(); EdPlayer.refresh(); } });
    try {
      if (!proj) await ready();
      else {
        if (!dirty && !saving) { const cur = await get("/api/editor/project?id=" + encodeURIComponent(proj.id)).catch(() => null); if (cur && cur.rev !== rev) adopt(cur); }
        const unsaved = dirty;
        resizeScreen(); EdTimeline.size(); changed({ noSave: true }); dirty = unsaved; renderSaveState();
      }
      pollExport();
    } catch (e) { toast(e.message, true); }
  }
  function deactivate() { if (!active) return; active = false; EdPlayer.pause(); flush(); }

  return {
    init, activate, deactivate, preload, openProject, insert, add, send, addTitle, importFiles, placeResult,
    libChanged: () => { beatCache = null; if (proj) { EdTimeline.draw(); if (active) EdInspector.render(); } },
    isActive: () => active,
    tracks: kind => (proj ? proj.tracks.filter(x => x.kind === kind) : []),
    projectName: () => (proj ? proj.name : ""),
    /** how many clips of the open project show this library item */
    setDrag: a => { dragAsset = a; },
    /** select a placed clip ({ids, start} as returned by send) and bring it into view */
    reveal: r => { if (proj && M.clipOf(proj, r.ids[0])) { EdPlayer.pause(); EdPlayer.seek(r.start); setSel(r.ids.slice()); show(r.ids[0]); } },
    // used by the inspector and the context menus
    api: {
      proj: () => proj, F, media, lenOf, commit, redraw, setSel, selection: () => sel, selClips, selTrans: () => selTrans,
      selectTransition: id => host.selectTransition(id), time: () => here(), seek: f => { EdPlayer.pause(); EdPlayer.seek(f); }, reveal: f => EdTimeline.reveal(f),
      preview: fn => host.preview(fn), base: () => host.base(), endGesture: started => host.endGesture(started),
      applyTransition, transitionAt, effectOn, setLastXf: k => { lastXf = k; }, XF_GLYPH, FPS,
      del, split, trimToPlayhead, toggleLink, copySel, cutSel, paste, duplicate, hasClipboard: () => !!board,
      titleUrl, dragAsset: () => dragAsset, dropOnMonitor,
      marker, setIn, setOut, setRange, previewRange, setFps, resizeScreen, beats,
      exportIn, exportOut, setExport, rangeToExport, quantize,
      grid: () => projGrid(), gridOf, gridKind, gridDiv, ensureGrids, setProjGrid, beatsOn: () => beatsOn,
      gridClip: () => (proj && proj.grid && proj.grid.clip) || null,
      followGrid: id => setProjGrid({ mode: "follow", clip: id }),
      reloadGrids: async () => { await Promise.all([mediaLibs(), App.reloadLib()]); beatCache = null; EdTimeline.draw(); renderRange(); renderTime(); },
      toggleBeats, gridChanged: () => { beatCache = null; EdTimeline.draw(); renderRange(); renderTime(); },
      frameToImages, monitorToImages, fillGap, a2vCheck, rangeToA2v, playheadCheck, playheadToCreate, renameTrack, removeTrack,
      audioMatch: audioMatchFor, alignToAudio: alignClipToAudio,
      createProject: create, renameProject, duplicateProject, deleteProject,
    },
  };
})();
