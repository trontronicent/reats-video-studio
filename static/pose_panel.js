/* "Pose control" block of the video and image forms: source (editor / pose picture / motion of a video),
   thumbnail, strength. Holds the pose settings that are sent with a job. */
const PosePanel = (() => {
  const M = PoseModel;
  const DEF = () => ({ on: false, source: "editor", doc: {}, image: "", video: "", video_start: 0, strength: 1, hands: true, face: true, head: true, anchors: false, legs: true, tracks: false });

  /** opts: {mount, video, target() -> {W,H,seconds,fps}, available() -> {lora,detector,...}|null, audio() -> true when
      an audio track drives the video, onChange()} */
  function create(opts) {
    const { post, toast, esc, fmt, imgUrl } = App;
    let v = DEF(), videoSig = "";
    const box = opts.mount;
    box.classList.add("pp");
    box.innerHTML = `<label class="tg"><input type="checkbox" class="pp-on"><span class="sw"></span><span class="t"><span data-i18n="pose.control"></span><small class="pp-what"></small></span></label>
      <div class="hint warn pp-unavail" hidden></div>
      <div class="pp-body" hidden>
        <div class="seg pp-src">
          <button type="button" data-s="editor" data-i18n="pose.src_editor"></button>
          <button type="button" data-s="image" data-i18n="pose.src_image"></button>
          ${opts.video ? '<button type="button" data-s="video" data-i18n="pose.src_video"></button>' : ""}
        </div>
        <div class="pp-ed">
          <div class="drop pp-card" tabindex="0"><canvas class="pp-thumb" width="144" height="108"></canvas><div><b data-i18n="pose.open_editor"></b><small class="pp-sum"></small></div></div>
        </div>
        <div class="pp-img" hidden>
          <div class="drop pp-drop" tabindex="0"><div class="pv"></div><div><b data-i18n="pose.pick_picture"></b><small data-i18n="pose.picture_hint"></small></div></div>
          <input type="file" class="pp-file" accept="image/png,image/jpeg,image/webp" hidden>
          <div class="pp-row"><button type="button" class="btn sm ghost pp-lib" data-i18n="img.from_lib"></button><button type="button" class="btn sm pp-conv" data-i18n="pose.make_editable" hidden></button><button type="button" class="btn sm ghost pp-clr" data-i18n-title="pose.clear_pic_tip" hidden>✕</button></div>
        </div>
        ${opts.video ? `<div class="pp-vid" hidden>
          <label class="f" data-i18n="pose.source_video"></label><select class="pp-video"></select>
          <label class="f" data-i18n="pose.video_start"></label><input type="number" class="pp-start" min="0" step="0.1" value="0">
          <div class="hint" data-i18n="pose.video_hint"></div>
        </div>
        <div class="pp-guide">
          <label class="f" data-i18n="pose.guide"></label>
          <div class="seg pp-mode"><button type="button" data-g="full" data-i18n="pose.guide_full"></button><button type="button" data-g="keys" data-i18n="pose.guide_keys"></button><button type="button" data-g="tracks" data-i18n="pose.guide_tracks"></button></div>
          <div class="pp-keys"><div class="pp-row"><label class="tg slim"><input type="checkbox" class="pp-legs"><span class="sw"></span><span class="t" data-i18n="pose.show_legs"></span></label></div>
          <div class="hint" data-i18n="pose.guide_keys_note"></div></div>
          <div class="hint pp-tracks" data-i18n="pose.guide_tracks_note"></div>
        </div>
        <label class="f"><span data-i18n="pose.strength"></span> (<span class="pp-sv"></span>)</label>
        <input type="range" class="pp-strength" min="0.2" max="1.5" step="0.05">` : ""}
        <div class="pp-row pp-parts"><label class="tg slim"><input type="checkbox" class="pp-head"><span class="sw"></span><span class="t" data-i18n="pose.show_head"></span></label><label class="tg slim"><input type="checkbox" class="pp-hands"><span class="sw"></span><span class="t" data-i18n="pose.show_hands"></span></label><label class="tg slim"><input type="checkbox" class="pp-face"><span class="sw"></span><span class="t" data-i18n="pose.show_face"></span></label></div>
        <div class="hint pp-headnote"></div>
        <div class="hint warn pp-missing" hidden></div>
        <div class="hint pp-note"></div>
      </div>`;
    const q = s => box.querySelector(s);
    q(".pp-what").dataset.i18n = opts.video ? "pose.control_video" : "pose.control_image";
    I18N.apply(box);
    const changed = () => { render(); opts.onChange(); };
    const clone = o => JSON.parse(JSON.stringify(o));
    function ensureDoc() {
      if (M.docHasContent(v.doc)) return;
      const { W, H } = opts.target();
      v.doc = { w: W, h: H, keys: [{ sec: 0, people: [M.preset("stand", W, H)] }] };
    }

    function openEditor() {
      const { W, H, seconds, fps } = opts.target();
      PoseEditor.open({ doc: v.doc, W, H, seconds, fps, video: opts.video, available: opts.available, show: { hands: v.hands, face: v.face, head: v.head, legs: v.legs, anchors: !!opts.video && v.anchors }, onApply: (doc, show) => { if (opts.setSize && (doc.w !== W || doc.h !== H)) opts.setSize(doc.w, doc.h); v.doc = doc; v.hands = show.hands; v.face = show.face; v.head = show.head; v.legs = show.legs; v.source = "editor"; v.on = true; changed(); } });
    }
    function thumb() {
      const c = q(".pp-thumb"), g = c.getContext("2d"), { W, H } = opts.target();
      g.fillStyle = getComputedStyle(box).getPropertyValue("--panel2"); g.fillRect(0, 0, c.width, c.height);
      const s = Math.min(c.width / W, c.height / H), ox = (c.width - W * s) / 2, oy = (c.height - H * s) / 2;
      g.fillStyle = "#000"; g.fillRect(ox, oy, W * s, H * s);
      if (!M.docHasContent(v.doc)) return;
      const d = M.fitInto(v.doc, W, H);
      M.draw(g, d.keys[0].people, W, H, ox, oy, s, { hands: v.hands, face: v.face, head: v.head, legs: v.legs || !(opts.video && v.anchors) });
    }
    function videos() {
      if (!opts.video) return;
      const sel = q(".pp-video"), lib = App.getLib();
      const sig = lib.map(i => i.id + i.title).join("|") + I18N.lang() + v.video;
      if (sig === videoSig) return;
      videoSig = sig;
      sel.innerHTML = `<option value="">${esc(t("pose.choose_video"))}</option>` + lib.map(i => `<option value="${esc(i.id)}">${esc((i.title || i.file).slice(0, 55))} · ${i.w}×${i.h} · ${fmt(i.sec, 1)} s</option>`).join("");
      if (v.video && !lib.some(i => i.id === v.video)) sel.insertAdjacentHTML("beforeend", `<option value="${esc(v.video)}">${esc(v.video)} ${esc(t("c.missing"))}</option>`);
      sel.value = v.video;
    }
    function render() {
      const av = opts.available ? opts.available() : null;
      const hasLora = !av || !!av.lora, hasTrack = !av || !!av.track_lora, hasDet = !av || !!av.detector;
      const anyVideo = !opts.video || hasLora || hasTrack;
      const onEl = q(".pp-on"), unavail = q(".pp-unavail");
      onEl.disabled = !anyVideo;
      if (!anyVideo) {
        v.on = false;
        onEl.checked = false;
        q(".pp-body").hidden = true;
        unavail.hidden = false;
        unavail.textContent = t("pose.unavail_video", { m: av.lora_file });
        return;
      }
      unavail.hidden = true;
      onEl.checked = v.on; q(".pp-body").hidden = !v.on;
      if (!v.on) return;
      if (opts.video && av) {
        if (v.source === "image" && !hasLora) v.source = "editor";
        if (v.source === "video" && !(hasLora && hasDet)) v.source = "editor";
        if (v.source === "editor") {
          if (v.tracks && !hasTrack) v.tracks = false;
          if (!v.tracks && !hasLora) { v.tracks = true; v.anchors = false; }
        }
      }
      box.querySelectorAll(".pp-src button").forEach(b => {
        const s = b.dataset.s;
        const ok = !opts.video || !av || s === "editor" || (s === "image" ? hasLora : (hasLora && hasDet));
        b.disabled = !ok;
        b.title = ok ? "" : t("pose.need_model", { m: s === "video" && !hasDet ? av.detector_file : av.lora_file });
        b.classList.toggle("on", b.dataset.s === v.source);
      });
      q(".pp-ed").hidden = v.source !== "editor"; q(".pp-img").hidden = v.source !== "image";
      if (opts.video) {
        q(".pp-vid").hidden = v.source !== "video";
        q(".pp-guide").hidden = v.source !== "editor"; q(".pp-keys").hidden = !v.anchors; q(".pp-legs").checked = v.legs;
        q(".pp-tracks").hidden = !v.tracks;
        const guide = v.tracks ? "tracks" : v.anchors ? "keys" : "full";
        box.querySelectorAll(".pp-mode button").forEach(b => {
          const g = b.dataset.g;
          const ok = !av || (g === "tracks" ? hasTrack : hasLora);
          b.disabled = !ok;
          b.title = ok ? "" : t("pose.need_model", { m: g === "tracks" ? av.track_file : av.lora_file });
          b.classList.toggle("on", b.dataset.g === guide);
        });
        videos(); q(".pp-start").value = v.video_start; q(".pp-strength").value = v.strength; q(".pp-sv").textContent = fmt(v.strength, 2);
      }
      const tracked = !!opts.video && v.source === "editor" && v.tracks;     // wrists only: no skeleton parts to pick
      q(".pp-parts").hidden = v.source === "image" || tracked;
      q(".pp-hands").checked = v.hands; q(".pp-face").checked = v.face && v.head; q(".pp-head").checked = v.head;
      q(".pp-face").disabled = !v.head;
      // measured with speech: a pose that pins the head usually freezes the mouth
      const speak = !!(opts.audio && opts.audio()), hn = q(".pp-headnote");
      hn.hidden = !opts.video || v.source === "image" || tracked || (v.head && !speak);   // the text is about video and sound
      hn.className = "hint pp-headnote" + (v.head ? " warn" : "");
      hn.textContent = t(v.head ? "pose.head_audio_warn" : "pose.head_free");
      if (v.source === "editor") {
        thumb();
        const keys = M.docHasContent(v.doc) ? v.doc.keys : [], n = keys.length ? Math.max(...keys.map(k => k.people.length)) : 0;
        const { seconds } = opts.target();
        q(".pp-sum").textContent = !n ? t("pose.empty") : t("pose.summary", { p: n }) + (opts.video ? " · " + (keys.length > 1 ? t("pose.n_keys", { n: keys.length }) : t("pose.still")) : "")
          + (opts.video && keys.length > 1 && keys[keys.length - 1].sec > seconds + 0.05 ? " · " + t("pose.keys_late") : "");
      }
      if (v.source === "image") {
        q(".pp-drop .pv").style.backgroundImage = v.image ? `url(${imgUrl(v.image)})` : "";
        if (v.image) q(".pp-drop .pv").dataset.linFile = v.image; else delete q(".pp-drop .pv").dataset.linFile;
        q(".pp-conv").hidden = !v.image; q(".pp-clr").hidden = !v.image;
      }
      const missing = [];
      if (opts.video && av) {
        if (!hasLora) missing.push(t("pose.disabled_skeleton", { m: av.lora_file }));
        if (!hasTrack) missing.push(t("pose.disabled_tracks", { m: av.track_file }));
        if (!hasDet) missing.push(t("pose.disabled_video_motion", { m: av.detector_file }));
      }
      const missEl = q(".pp-missing");
      missEl.hidden = !missing.length;
      if (missing.length) missEl.textContent = missing.join(" ");
      const note = q(".pp-note");
      note.className = "hint pp-note";
      note.textContent = t(opts.video ? "pose.note_video" : "pose.note_image");
    }

    async function pickPicture(file) {
      if (!file) return;
      try {
        const data = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(file); });
        const u = await post("/api/upload", { name: file.name, data });
        v.image = u.file; changed();
      } catch (e) { toast(e.message, true); }
    }
    async function convert() {
      try {
        const r = await post("/api/pose/parse", { file: v.image }), { W, H } = opts.target();
        v.doc = M.fitInto({ w: r.w, h: r.h, keys: [{ sec: 0, people: r.people.map(M.normPerson) }] }, W, H); v.source = "editor"; changed();
        if (r.warnings.length) toast(r.warnings.map(k => t(k)).join(" "), true);
        openEditor();
      } catch (e) { toast(e.message, true, e.hint); }
    }

    q(".pp-on").onchange = e => { if (e.target.disabled) return; v.on = e.target.checked; if (v.on) ensureDoc(); changed(); };
    box.querySelectorAll(".pp-src button").forEach(b => b.onclick = () => { if (b.disabled) return; v.source = b.dataset.s; if (v.source === "editor") ensureDoc(); changed(); });
    const card = q(".pp-card"), drop = q(".pp-drop"), file = q(".pp-file");
    card.onclick = openEditor;
    drop.onclick = () => file.click();
    for (const el of [card, drop]) el.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); el.click(); } };
    file.onchange = () => { pickPicture(file.files[0]); file.value = ""; };
    drop.ondragover = e => { e.preventDefault(); drop.classList.add("dragover"); };
    drop.ondragleave = () => drop.classList.remove("dragover");
    drop.ondrop = e => { e.preventDefault(); e.stopPropagation(); drop.classList.remove("dragover"); pickPicture(e.dataTransfer.files[0]); };
    q(".pp-lib").onclick = () => Images.openPicker({ title: t("pose.pick_picture"), multi: false, onPick: it => { v.image = it.file; changed(); } });
    q(".pp-conv").onclick = convert;
    q(".pp-clr").onclick = () => { v.image = ""; changed(); };
    q(".pp-hands").onchange = e => { v.hands = e.target.checked; changed(); };
    q(".pp-face").onchange = e => { v.face = e.target.checked; changed(); };
    q(".pp-head").onchange = e => { v.head = e.target.checked; changed(); };
    if (opts.video) {
      box.querySelectorAll(".pp-mode button").forEach(b => b.onclick = () => {
        if (b.disabled) return;
        const keys = b.dataset.g === "keys";
        if (keys && !v.anchors) v.legs = false;      // free legs are what anchors are for
        v.anchors = keys; v.tracks = b.dataset.g === "tracks"; changed();
      });
      q(".pp-legs").onchange = e => { v.legs = e.target.checked; changed(); };
      q(".pp-video").onchange = e => { v.video = e.target.value; changed(); };
      q(".pp-start").oninput = e => { v.video_start = Math.max(0, parseFloat(e.target.value) || 0); opts.onChange(); };
      q(".pp-strength").oninput = e => { v.strength = +e.target.value; q(".pp-sv").textContent = fmt(v.strength, 2); opts.onChange(); };
    }
    // the form listens to input/change on all its fields: these ones report through onChange only
    for (const ev of ["input", "change"]) box.addEventListener(ev, e => e.stopPropagation());
    window.addEventListener("vs:lang", () => { videoSig = ""; render(); });

    return {
      get: () => clone(v),
      set(o) { v = { ...DEF(), ...clone(o || {}) }; v.doc = v.doc || {}; videoSig = ""; render(); },
      sync: render,
    };
  }
  return { create, DEF };
})();
