/* What can be done with a library item, as context-menu entries - the same lists in the sidebar, the media library, the
   image studio, the detail view and the editor. "Send to editor" works from every tab without leaving it. */
const Actions = (() => {
  const { $, post, toast } = App;
  const vid = id => (App.getLib() || []).find(x => x.id === id);
  const img = id => (typeof Images !== "undefined" ? Images.getLib() || [] : []).find(x => x.id === id);
  const aud = id => (typeof AudioLib !== "undefined" ? AudioLib.getLib() || [] : []).find(x => x.id === id);

  function download(url, name) {
    const a = document.createElement("a");
    a.href = url; a.download = name || ""; document.body.appendChild(a); a.click(); a.remove();
  }

  /** where an asset can go: end of timeline, playhead, one of the matching tracks, a new track */
  function trackItems(asset) {
    const kind = EdModel.kindOf(asset.type), ts = Editor.tracks(kind);
    return [
      { head: t("send.on_track") },
      ...ts.map(tr => ({ label: t("send.track", { name: tr.name }), icon: kind === "video" ? "▦" : "♪", disabled: tr.lock, why: t("send.locked"),
        title: t("send.track_tip"), run: () => Editor.send(asset, { mode: "track", track: tr.id }) })),
      { label: t(kind === "video" ? "send.new_vtrack" : "send.new_atrack"), icon: "＋", run: () => Editor.send(asset, { mode: "new" }) },
    ];
  }
  /** flat inside the editor; one "Send to editor" submenu everywhere else */
  function editorItems(asset) {
    const base = [
      { label: t("send.end"), icon: "⇥", run: () => Editor.send(asset, { mode: "end" }) },
      { label: t("send.playhead"), icon: "▼", title: t("send.playhead_tip"), run: () => Editor.send(asset, { mode: "playhead" }) },
    ];
    if (Editor.isActive()) return [base[1], base[0], { label: t("send.to_track"), icon: "▤", items: () => trackItems(asset) }];
    return [{ label: t("send.editor"), icon: "✂", items: () => [{ head: Editor.projectName() || t("send.new_project") }, ...base, ...trackItems(asset)] }];
  }

  /** a warning line when the open editor project uses the item: removing it would leave clips offline */
  function used(id) {
    const n = Editor.uses(id);
    return n ? " " + t("act.used_in", { n, project: Editor.projectName() }) : "";
  }
  async function removeVideo(it) {
    if (await App.confirm(t("act.confirm_remove", { name: it.title || it.id }) + used(it.id), t("detail.remove"), t("detail.remove"))) App.removeMany([it.id]);
  }

  function video(id) {
    const it = vid(id);
    if (!it) return null;
    const url = App.videoUrl(it), sound = it.ffprobe ? !!it.ffprobe.acodec : !!it.audio;
    const inCmp = typeof Compare !== "undefined" && Compare.has(id);
    const prompt = it.params && it.params.prompt;
    return { title: it.title || t("lib.untitled"), items: [
      ...editorItems({ type: "video", id }),
      sound && { label: t("send.sound_only"), icon: "♪", title: t("send.sound_only_tip"), run: () => Editor.send({ type: "video_audio", id }, { mode: "playhead" }) },
      "-",
      { label: t("ml.open_studio"), icon: "✦", run: () => { App.select(id, true); App.setTab("create"); } },
      { label: t("act.continue"), icon: "⛓", run: () => { App.select(id, true); App.setTab("create"); Create.continueFrom(id); } },
      it.inputs && it.inputs.audio && it.inputs.audio.file && { label: t("act.continue_audio"), icon: "♫", run: () => { App.select(id, true); App.setTab("create"); Create.continueWithAudio(id); } },
      "-",
      { label: t("detail.keep"), icon: "★", checked: it.rating === 1, run: () => App.rate(id, it.rating === 1 ? 0 : 1) },
      { label: t("detail.reject"), icon: "✕", checked: it.rating === -1, run: () => App.rate(id, it.rating === -1 ? 0 : -1) },
      { label: t(inCmp ? "cmp.added" : "cmp.add"), icon: "⧉", checked: inCmp, run: () => Compare.toggle(id) },
      "-",
      { label: t("aud.to_lib").replace(/^[^\p{L}\p{N}]+/u, ""), icon: "♫", disabled: !sound, why: t("aud.no_track"), run: () => AudioLib.extractFromVideo(id) },
      prompt && { label: t("act.copy_prompt"), icon: "⎘", run: () => navigator.clipboard.writeText(prompt).then(() => toast(t("act.copied"))) },
      { label: t("detail.download"), icon: "↓", run: () => download(url, (it.file || "").split("/").pop()) },
      "-",
      ...Lineage.entries("video:" + id),
      "-",
      { label: t("detail.remove"), icon: "svg:trash", danger: true, run: () => removeVideo(it) },
    ] };
  }

  function image(id) {
    const it = img(id);
    if (!it) return null;
    const use = async (where, key) => {
      App.setTab("create");
      await Create.useGeneratedImage(where, it.file, it.w, it.h, (it.meta && it.meta.prompt) || "");
      toast(t("img.sent_to_create", { where: t(key) }));
    };
    return { title: it.name || it.file, items: [
      ...editorItems({ type: "image", id }),
      "-",
      { label: t("img.to_start"), icon: "⇤", run: () => use("start", "c.start_image") },
      { label: t("img.to_end"), icon: "⇥", run: () => use("end", "c.end_image") },
      { label: t("img.to_kf"), icon: "◆", run: () => use("kf", "kf.title") },
      "-",
      { label: t("act.details"), icon: "ℹ", run: () => Images.openDetail(id) },
      { label: t("detail.keep"), icon: "★", checked: it.rating === 1, run: async () => { await post("/api/images/update", { id, rating: it.rating === 1 ? 0 : 1 }); Images.reloadLib(); } },
      { label: t("detail.download"), icon: "↓", run: () => download(Images.libImgUrl(it), it.file) },
      "-",
      ...Lineage.entries("image:" + id),
      "-",
      { label: t("detail.remove"), icon: "svg:trash", danger: true, run: async () => {
        if (!(await App.confirm(t("img.confirm_delete") + used(id), t("detail.remove"), t("detail.remove")))) return;
        try { await post("/api/images/delete", { id }); await Images.reloadLib(); App.libsChanged(); } catch (e) { toast(e.message, true); }
      } },
    ] };
  }

  function audio(id) {
    const it = aud(id);
    if (!it) return null;
    const playing = AudioLib.playingId() === id;
    return { title: it.name || it.file, items: [
      ...editorItems({ type: "audio", id }),
      "-",
      { label: t(playing ? "aud.pause" : "aud.play"), icon: playing ? "⏸" : "▶", run: () => AudioLib.toggle(id) },
      { label: t("aud.analyze"), icon: "♩", title: t("act.analyze_tip"), run: async () => {
        toast(t("aud.analyzing"));
        try {
          const r = await post("/api/audio_lib/analyze", { id, force: true });
          await AudioLib.reloadLib(); App.libsChanged();
          toast(r.item.bpm ? t("act.bpm", { bpm: Math.round(r.item.bpm) }) : t("act.no_bpm"), !r.item.bpm);
        } catch (e) { toast(e.message, true); }
      } },
      "-",
      { label: t("act.details"), icon: "ℹ", run: () => AudioLib.openDetail(id) },
      { label: t("detail.keep"), icon: "★", checked: it.rating === 1, run: async () => { await AudioLib.setFav(id); App.libsChanged(); } },
      { label: t("detail.download"), icon: "↓", run: () => download(AudioLib.fileUrl(it), (it.name || "audio") + it.file.slice(it.file.lastIndexOf("."))) },
      "-",
      ...Lineage.entries("audio:" + id),
      "-",
      { label: t("detail.remove"), icon: "svg:trash", danger: true, run: async () => {
        if (!(await App.confirm(t("aud.confirm_delete") + used(id), t("detail.remove"), t("detail.remove")))) return;
        try { await AudioLib.removeMany([id]); App.libsChanged(); } catch (e) { toast(e.message, true); }
      } },
    ] };
  }

  /** entries for any library asset {type: "video"|"image"|"audio", id} */
  const forAsset = a => (a.type === "video" ? video(a.id) : a.type === "image" ? image(a.id) : a.type === "audio" ? audio(a.id) : null);
  /** open the menu of an asset below a button */
  function openAt(button, asset) {
    const m = forAsset(asset);
    if (m) Menu.at(button, m.items, { title: m.title });
  }
  /** "send to editor" entries only, below a button */
  function sendAt(button, asset) {
    const items = Editor.isActive() ? editorItems(asset) : editorItems(asset)[0].items;
    Menu.at(button, typeof items === "function" ? items() : items);
  }

  return { video, image, audio, forAsset, openAt, sendAt, editorItems, trackItems };
})();
