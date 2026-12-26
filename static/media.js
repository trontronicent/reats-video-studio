/* Unified Media Library: browse, filter, tag, categorize, and bulk-manage Videos, Images and Audio. */
const MediaLib = (() => {
  const { $, get, post, toast, esc, fmt, MODE } = App;

  let typeFilter = "all";   // all | video | image | audio
  let catFilter = "all";
  let srcFilter = "all";
  let tagFilter = "";
  let query = "";
  let sortMode = "newest";  // newest | oldest | name | dur | bpm
  let bulkMode = false;
  let busyReanalyze = false;
  const bulkKeys = new Set(); // "v:<id>", "i:<id>" or "a:<id>"

  const cats = () => (typeof Images !== "undefined" && Images.getCats ? Images.getCats() : []);
  const catName = c => (typeof Images !== "undefined" && Images.catName ? Images.catName(c) : (c && c.name) || "");
  const imgLib = () => (typeof Images !== "undefined" && Images.getLib ? Images.getLib() : []);
  const vidLib = () => App.getLib() || [];
  const audLib = () => (typeof AudioLib !== "undefined" ? AudioLib.getLib() : []);
  const KEY = { video: "v", image: "i", audio: "a" };

  function allTags() {
    const counts = new Map();
    for (const v of vidLib()) for (const tg of (v.tags || [])) counts.set(tg, (counts.get(tg) || 0) + 1);
    for (const im of imgLib()) for (const tg of (im.tags || [])) counts.set(tg, (counts.get(tg) || 0) + 1);
    for (const au of audLib()) for (const tg of (au.tags || [])) counts.set(tg, (counts.get(tg) || 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }

  function renderCategories() {
    const box = $("ml_cat_chips");
    if (!box) return;
    const cs = cats();
    const pills = [
      `<span class="chip${catFilter === "all" ? " on" : ""}" data-c="all" title="${esc(t("tip.ml.all"))}">${esc(t("ml.all"))}</span>`,
      ...cs.map(c => `<span class="chip${catFilter === c.id ? " on" : ""}" data-c="${esc(c.id)}" title="${esc(t("ml.cat_chip_tip", { name: catName(c) }))}" style="--cc:${c.color || "#5b9cf5"}"><i class="cdot" style="background:${c.color || "#5b9cf5"}"></i>${esc(catName(c))}</span>`),
      `<button type="button" class="chip add" id="ml_cat_add" title="${esc(t("img.cat_add_tip"))}">＋ ${esc(t("img.cat_add"))}</button>`,
    ];
    box.innerHTML = pills.join("");
    box.querySelectorAll(".chip[data-c]").forEach(el => {
      el.onclick = () => { catFilter = el.dataset.c; renderCategories(); renderGallery(); };
    });
    const addBtn = $("ml_cat_add");
    if (addBtn) {
      addBtn.onclick = async () => {
        const name = ((await App.ask(t("img.cat_new_prompt"))) || "").trim();
        if (!name) return;
        try {
          await post("/api/images/categories/create", { name });
          if (typeof Images !== "undefined") await Images.reloadLib();
          renderCategories();
        } catch (e) { toast(e.message, true); }
      };
    }
    const sel = $("ml_bulk_cat");
    if (sel) sel.innerHTML = `<option value="">${esc(t("ml.cat_none"))}</option>` + cs.map(c => `<option value="${esc(c.id)}">${esc(catName(c))}</option>`).join("");
  }

  function renderTagChips() {
    const box = $("ml_tag_chips"), row = $("ml_tag_row");
    if (!box) return;
    const tags = allTags();
    if (!tags.length) {
      if (row) row.hidden = true;
      box.innerHTML = "";
      if (tagFilter) tagFilter = "";
      return;
    }
    if (row) row.hidden = false;
    box.innerHTML = tags.slice(0, 30).map(([tg, n]) =>
      `<span class="chip${tagFilter === tg ? " on" : ""}" data-tag="${esc(tg)}" title="${esc(t("ml.tag_chip_tip", { tag: tg }))}">#${esc(tg)} <small>${n}</small></span>`
    ).join("");
    box.querySelectorAll(".chip[data-tag]").forEach(el => {
      el.onclick = () => {
        const tg = el.dataset.tag;
        tagFilter = tagFilter === tg ? "" : tg;
        renderTagChips();
        renderGallery();
      };
    });
  }

  function filteredItems() {
    const q = query.trim().toLowerCase();
    const out = [];

    if (typeFilter === "all" || typeFilter === "video") {
      for (const v of vidLib()) {
        if (catFilter !== "all" && (v.category || "") !== catFilter) continue;
        if (srcFilter === "fav" && v.rating !== 1) continue;
        if (srcFilter === "generated" && (v.mode === "upload" || v.mode === "edit")) continue;
        if (srcFilter === "upload" && v.mode !== "upload") continue;
        if (srcFilter !== "all" && srcFilter !== "fav" && srcFilter !== "generated" && srcFilter !== "upload") continue;
        if (tagFilter && !(v.tags || []).includes(tagFilter)) continue;
        if (q) {
          const hay = [v.title, (v.params && v.params.prompt) || "", v.final_prompt || "", MODE[v.mode] || "", ...(v.tags || [])].join(" ").toLowerCase();
          if (!hay.includes(q)) continue;
        }
        out.push({ kind: "video", ts: v.created || 0, item: v });
      }
    }

    if (typeFilter === "all" || typeFilter === "image") {
      for (const im of imgLib()) {
        if (catFilter !== "all" && im.category !== catFilter) continue;
        if (srcFilter === "fav" && im.rating !== 1) continue;
        if (srcFilter !== "all" && srcFilter !== "fav" && im.source !== srcFilter) continue;
        if (tagFilter && !(im.tags || []).includes(tagFilter)) continue;
        if (q) {
          const hay = [im.name, (im.meta && im.meta.prompt) || "", ...(im.tags || [])].join(" ").toLowerCase();
          if (!hay.includes(q)) continue;
        }
        out.push({ kind: "image", ts: im.created || 0, item: im });
      }
    }

    if (typeFilter === "all" || typeFilter === "audio") {
      for (const au of audLib()) {
        if (catFilter !== "all" && (au.category || "") !== catFilter) continue;
        if (srcFilter === "fav" && au.rating !== 1) continue;
        if (srcFilter !== "all" && srcFilter !== "fav" && au.source !== srcFilter) continue;
        if (tagFilter && !(au.tags || []).includes(tagFilter)) continue;
        if (q) {
          const hay = [au.name, au.codec || "", au.bpm ? fmt(au.bpm, 0) + " bpm" : "", AudioLib.srcLabel(au.source), ...(au.tags || [])].join(" ").toLowerCase();
          if (!hay.includes(q)) continue;
        }
        out.push({ kind: "audio", ts: au.created || 0, item: au });
      }
    }

    const nameOf = x => (x.kind === "video" ? x.item.title || "" : x.item.name || x.item.file || "");
    const durOf = x => (x.kind === "video" ? +x.item.sec || 0 : x.kind === "audio" ? +x.item.duration || 0 : 0);
    const bpmOf = x => (x.kind === "audio" ? +x.item.bpm || 0 : 0);
    if (sortMode === "oldest") out.sort((a, b) => (a.ts || 0) - (b.ts || 0));
    else if (sortMode === "name") out.sort((a, b) => nameOf(a).localeCompare(nameOf(b), undefined, { numeric: true, sensitivity: "base" }));
    else if (sortMode === "dur") out.sort((a, b) => durOf(b) - durOf(a) || (b.ts || 0) - (a.ts || 0));
    else if (sortMode === "bpm") out.sort((a, b) => bpmOf(b) - bpmOf(a) || (b.ts || 0) - (a.ts || 0));
    else out.sort((a, b) => (b.ts || 0) - (a.ts || 0));
    return out;
  }

  function renderBulkBar() {
    const bar = $("ml_bulkbar");
    if (!bar) return;
    bar.hidden = !bulkMode;
    $("ml_bulk_count").textContent = t("img.bulk_selected", { n: bulkKeys.size });
    $("ml_bulk_toggle").classList.toggle("on", bulkMode);
    const allBtn = $("ml_bulk_all");
    if (allBtn) {
      const list = filteredItems();
      const allSel = list.length > 0 && list.every(({ kind, item }) => bulkKeys.has(`${KEY[kind]}:${item.id}`));
      allBtn.textContent = t(allSel ? "ml.bulk_select_none" : "ml.bulk_select_all");
    }
    const bpmBtn = $("ml_bulk_bpm");
    if (bpmBtn) {
      let audN = 0;
      for (const k of bulkKeys) if (k.startsWith("a:")) audN++;
      bpmBtn.hidden = audN === 0;
      bpmBtn.disabled = busyReanalyze;
      if (!busyReanalyze) bpmBtn.textContent = t("ml.bulk_reanalyze");
    }
  }

  function resetFilters() {
    typeFilter = "all"; catFilter = "all"; srcFilter = "all"; tagFilter = ""; query = "";
    if ($("ml_q")) $("ml_q").value = "";
    if ($("ml_type_chips")) $("ml_type_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x.dataset.t === "all"));
    if ($("ml_src_chips")) $("ml_src_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x.dataset.s === "all"));
    renderCategories(); renderTagChips(); renderGallery();
    if (bulkMode) renderBulkBar();
  }

  function renderGallery() {
    const gal = $("ml_gallery");
    if (!gal) return;
    const list = filteredItems();
    const total = vidLib().length + imgLib().length + audLib().length;
    $("ml_count").textContent = list.length + (list.length !== total ? " / " + total : "");
    if (!list.length) {
      gal.innerHTML = total
        ? `<div class="empty">${esc(t("lib.nothing_found"))}<div style="margin-top:8px"><button class="btn sm ghost" id="ml_reset_f">${esc(t("lib.reset_filters"))}</button></div></div>`
        : `<div class="empty">${esc(t("ml.empty"))}</div>`;
      if ($("ml_reset_f")) $("ml_reset_f").onclick = resetFilters;
      App.dropPreview();
      return;
    }

    const catMap = new Map(cats().map(c => [c.id, c]));
    const cardMenuBtns = `<span class="grow"></span><button class="btn sm ml_send" title="${esc(t("send.editor_tip"))}">✂</button><button class="btn sm ghost ml_more" title="${esc(t("act.menu"))}">⋯</button>`;
    gal.innerHTML = `<div class="imggrid">${list.map(({ kind, item: it }) => {
      const key = `${KEY[kind]}:${it.id}`;
      const sel = bulkKeys.has(key);
      const fav = it.rating === 1;
      const c = catMap.get(it.category);
      const catDot = c ? `<i class="imgcatdot" style="background:${esc(c.color || "#5b9cf5")}"></i>${esc(catName(c))} · ` : "";
      const tagsHtml = (it.tags && it.tags.length)
        ? `<div class="ml-tag-row">${it.tags.slice(0, 4).map(tg => `<span class="ml-tag">#${esc(tg)}</span>`).join("")}</div>`
        : "";

      if (kind === "video") {
        const thumb = it.thumb ? `/thumb/${it.id}.jpg` : "";
        const inCmp = typeof Compare !== "undefined" && Compare.has(it.id);
        return `<div class="imgcard${sel ? " selected" : ""}" data-key="${esc(key)}" data-kind="video" data-id="${esc(it.id)}">
          ${bulkMode ? `<input type="checkbox" class="imgchk" ${sel ? "checked" : ""}>` : ""}
          <div class="imgthumb">
            ${thumb ? `<img src="${thumb}" loading="lazy">` : `<div style="padding:30px;text-align:center;color:var(--dim)">▶</div>`}
            <span class="ml-vid-badge">▶ ${fmt(it.sec, 1)}s · ${esc(MODE[it.mode] || it.mode)}</span>
          </div>
          <div class="imgmeta">
            <div class="imgp" title="${esc(it.title || "")}">${esc(it.title || t("lib.untitled"))}</div>
            <div class="kv">${catDot}${it.w}×${it.h} · ${it.fps} fps${it.seed !== "" && it.mode !== "upload" && it.mode !== "edit" ? " · #" + esc(it.seed) : ""}</div>
            ${tagsHtml}
            <div class="imgacts">
              <button class="btn sm ghost ml_fav${fav ? " on" : ""}" title="${esc(t("detail.keep"))}">${fav ? "★" : "☆"}</button>
              <button class="btn sm${inCmp ? " rk on" : ""} ml_cmp" title="${esc(t("tip.cmp.add"))}">${inCmp ? "✓" : "+"}<span>&nbsp;${esc(t("ml.cmp_short"))}</span></button>
              <button class="btn sm ml_open" title="${esc(t("ml.open_studio"))}">${esc(t("ml.studio_short"))}</button>
              ${cardMenuBtns}
            </div>
          </div>
        </div>`;
      }

      if (kind === "audio") {
        const on = AudioLib.playingId() === it.id;
        return `<div class="imgcard audcard${sel ? " selected" : ""}" data-key="${esc(key)}" data-kind="audio" data-id="${esc(it.id)}">
          ${bulkMode ? `<input type="checkbox" class="imgchk" ${sel ? "checked" : ""}>` : ""}
          <div class="imgthumb audthumb">
            <canvas class="aud-wave" data-id="${esc(it.id)}"></canvas>
            <span class="ml-vid-badge">♪ ${esc(AudioLib.durTxt(it.duration))}${it.bpm ? ` · ${fmt(it.bpm, 0)} BPM` : ""}</span>
          </div>
          <div class="imgmeta">
            <div class="imgp" title="${esc(it.name || "")}">${esc(it.name || it.file)}</div>
            <div class="kv">${catDot}${esc((it.codec || "").toUpperCase())} · ${fmt((it.sample_rate || 0) / 1000, 1)} kHz · ${esc(AudioLib.srcLabel(it.source))}</div>
            ${tagsHtml}
            <div class="imgacts">
              <button class="btn sm ghost ml_fav${fav ? " on" : ""}" title="${esc(t("img.fav_tip"))}">${fav ? "★" : "☆"}</button>
              <button class="btn sm ml_play${on ? " on" : ""}" data-id="${esc(it.id)}" title="${esc(t(on ? "aud.pause" : "aud.play"))}">${on ? "⏸" : "▶"}</button>
              ${cardMenuBtns}
            </div>
          </div>
        </div>`;
      }

      const thumb = Images.libThumbUrl(it);
      return `<div class="imgcard${sel ? " selected" : ""}" data-key="${esc(key)}" data-kind="image" data-id="${esc(it.id)}">
        ${bulkMode ? `<input type="checkbox" class="imgchk" ${sel ? "checked" : ""}>` : ""}
        <div class="imgthumb">
          <img src="${thumb}" loading="lazy">
        </div>
        <div class="imgmeta">
          <div class="imgp" title="${esc(it.name || "")}">${esc(it.name || it.file)}</div>
          <div class="kv">${catDot}${it.w}×${it.h}</div>
          ${tagsHtml}
          <div class="imgacts">
            <button class="btn sm ghost ml_fav${fav ? " on" : ""}" title="${esc(t("img.fav_tip"))}">${fav ? "★" : "☆"}</button>
            <button class="btn sm ml_start" title="${esc(t("img.to_start_tip"))}">${esc(t("img.to_start"))}</button>
            ${cardMenuBtns}
          </div>
        </div>
      </div>`;
    }).join("")}</div>`;

    App.dropPreview();
    gal.querySelectorAll(".imgcard").forEach(card => {
      const kind = card.dataset.kind, id = card.dataset.id, key = card.dataset.key;
      card.onclick = e => {
        if (e.target.closest("button")) return;
        if (bulkMode) {
          if (bulkKeys.has(key)) bulkKeys.delete(key); else bulkKeys.add(key);
          renderBulkBar();
          renderGallery();
          return;
        }
        if (kind === "video") openVideoDetail(id);
        else if (kind === "audio") AudioLib.openDetail(id);
        else Images.openDetail(id);
      };

      const asset = { type: kind, id };
      if (key === flashKey) card.classList.add("flash");
      Menu.bind(card, () => (bulkMode ? null : Actions.forAsset(asset)));
      card.querySelector(".ml_send").onclick = e => { e.stopPropagation(); Actions.sendAt(e.currentTarget, asset); };
      card.querySelector(".ml_more").onclick = e => { e.stopPropagation(); Actions.openAt(e.currentTarget, asset); };

      const favBtn = card.querySelector(".ml_fav");
      if (favBtn) favBtn.onclick = async e => {
        e.stopPropagation();
        if (kind === "video") {
          const v = vidLib().find(x => x.id === id);
          if (v) await App.rate(id, v.rating === 1 ? 0 : 1);
        } else if (kind === "audio") {
          await AudioLib.setFav(id);
        } else {
          const im = imgLib().find(x => x.id === id);
          if (im) {
            await post("/api/images/update", { id, rating: im.rating === 1 ? 0 : 1 });
            await Images.reloadLib();
          }
        }
      };

      if (kind === "video") {
        const thumb = card.querySelector(".imgthumb");
        thumb.onmouseenter = () => { if (!bulkMode) App.hoverPreview(thumb, id, card); };
        thumb.onmouseleave = App.hidePreview;
        const cmpBtn = card.querySelector(".ml_cmp");
        if (cmpBtn) cmpBtn.onclick = e => { e.stopPropagation(); Compare.toggle(id); renderGallery(); };
        const openBtn = card.querySelector(".ml_open");
        if (openBtn) openBtn.onclick = e => { e.stopPropagation(); App.select(id, true); App.setTab("create"); };
      } else if (kind === "audio") {
        const playBtn = card.querySelector(".ml_play");
        if (playBtn) playBtn.onclick = e => { e.stopPropagation(); AudioLib.toggle(id); };
      } else {
        const startBtn = card.querySelector(".ml_start");
        if (startBtn) startBtn.onclick = async e => {
          e.stopPropagation();
          const im = imgLib().find(x => x.id === id);
          if (im && typeof Create !== "undefined") {
            await Create.useGeneratedImage("start", im.file, im.w, im.h, (im.meta && im.meta.prompt) || "");
            App.setTab("create");
          }
        };
      }
    });
    if (typeof AudioLib !== "undefined") AudioLib.paint(gal);
  }

  function openVideoDetail(id) {
    const it = vidLib().find(x => x.id === id);
    if (!it) return;
    const m = $("m_vid_detail"), body = $("vmd_body");
    $("vmd_title").textContent = it.title || t("lib.untitled");
    const p = it.params || {};
    const url = App.videoUrl(it);
    const cs = cats();
    const catOpts = `<option value="">${esc(t("ml.cat_none"))}</option>`
      + cs.map(c => `<option value="${esc(c.id)}" ${it.category === c.id ? "selected" : ""}>${esc(catName(c))}</option>`).join("");
    const inCmp = typeof Compare !== "undefined" && Compare.has(it.id);
    const noTrack = !!(it.ffprobe && !it.ffprobe.acodec);

    body.innerHTML = `<div class="imddetails">
      <div style="background:#000;border-radius:8px;overflow:hidden;display:flex;align-items:center;justify-content:center;max-height:66vh">
        <video controls preload="metadata"${it.thumb ? ` poster="/thumb/${it.id}.jpg"` : ""} src="${url}" style="max-width:100%;max-height:66vh;outline:none"></video>
      </div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <label class="f">${esc(t("img.name_lbl"))}</label>
        <input type="text" id="vmd_name" title="${esc(t("meta.name_tip"))}" value="${esc(it.title || "")}">
        <div class="r2">
          <div><label class="f">${esc(t("img.category_lbl"))}</label><select id="vmd_cat" title="${esc(t("meta.cat_tip"))}">${catOpts}</select></div>
          <div><label class="f">${esc(t("img.tags_lbl"))}</label><input type="text" id="vmd_tags" title="${esc(t("meta.tags_tip"))}" value="${esc((it.tags || []).join(", "))}" placeholder="tag1, tag2"></div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn sm pri" id="vmd_save" title="${esc(t("meta.save_tip"))}">${esc(t("img.save_meta"))}</button>
          <button class="btn sm rk${it.rating === 1 ? " on" : ""}" id="vmd_keep" title="${esc(t("tip.detail.keep"))}">★ ${esc(t("detail.keep"))}</button>
          <button class="btn sm rr${it.rating === -1 ? " on" : ""}" id="vmd_rej" title="${esc(t("tip.detail.reject"))}">✕ ${esc(t("detail.reject"))}</button>
          <button class="btn sm${inCmp ? " rk on" : ""}" id="vmd_cmp" title="${esc(t("tip.cmp.add"))}">${inCmp ? "✓ " + esc(t("cmp.added")) : "＋ " + esc(t("cmp.add"))}</button>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn sm" id="vmd_open" title="${esc(t("meta.open_studio_tip"))}">${esc(t("ml.open_studio"))}</button>
          <a class="btn sm" href="${url}" download title="${esc(t("tip.detail.download"))}">${esc(t("detail.download"))}</a>
          <button class="btn sm" id="vmd_aud" ${noTrack ? "disabled" : ""} title="${esc(t(noTrack ? "aud.no_track" : "aud.to_lib_tip"))}">${esc(t("aud.to_lib"))}</button>
          <button class="btn sm ghost danger" id="vmd_del" title="${esc(t("tip.detail.remove"))}" style="color:var(--err)">${esc(t("detail.remove"))}</button>
        </div>
        <dl class="props" style="margin-top:4px">
          <dt>${esc(t("detail.resolution"))}</dt><dd>${it.w}×${it.h} · ${it.fps} fps · ${fmt(it.sec, 2)} s</dd>
          <dt>${esc(t("detail.model"))}</dt><dd>${it.mode === "upload" ? esc(t("vu.src_file", { name: (it.upload && it.upload.orig_name) || it.file })) : it.mode === "edit" ? esc(MODE.edit) : esc(it.mode === "upscale" ? (p.seedvr2_model || "SeedVR2") : (p.checkpoint || MODE[it.mode])) + " · #" + esc(it.seed)}</dd>
          ${p.prompt ? `<dt>${esc(t("detail.prompt"))}</dt><dd>${esc(p.prompt)}</dd>` : ""}
        </dl>
      </div>
    </div>
    <div class="lin-strip" data-lin-strip="video:${esc(it.id)}" data-lin-pose="${it.inputs && it.inputs.pose && it.inputs.pose.kept ? "/libimg/" + esc(it.inputs.pose.kept) : ""}"></div>
    <div class="lin-card" data-lin-card="video:${esc(it.id)}"></div>`;
    m.dataset.item = "video:" + it.id;
    m.hidden = false;
    Lineage.fill(body);
    Menu.bind(body.querySelector("video"), () => Actions.video(it.id));

    $("vmd_save").onclick = async () => {
      try {
        await post("/api/library/update", {
          id: it.id,
          title: $("vmd_name").value.trim(),
          category: $("vmd_cat").value,
          tags: $("vmd_tags").value,
        });
        await App.reloadLib();
        toast(t("img.saved"));
        m.hidden = true;
      } catch (e) { toast(e.message, true); }
    };
    $("vmd_keep").onclick = async () => { await App.rate(it.id, it.rating === 1 ? 0 : 1); openVideoDetail(it.id); };
    $("vmd_rej").onclick = async () => { await App.rate(it.id, it.rating === -1 ? 0 : -1); openVideoDetail(it.id); };
    $("vmd_cmp").onclick = () => { Compare.toggle(it.id); openVideoDetail(it.id); renderGallery(); };
    $("vmd_open").onclick = () => { m.hidden = true; App.select(it.id, true); App.setTab("create"); };
    $("vmd_aud").onclick = async () => {
      const b = $("vmd_aud"); b.disabled = true;
      await AudioLib.extractFromVideo(it.id);
      if (b.isConnected) b.disabled = false;
    };
    $("vmd_del").onclick = async () => {
      if (!(await App.confirm(t("detail.confirm_remove") + await Lineage.usedNote(["video:" + it.id]), t("detail.remove"), t("detail.remove")))) return;
      await App.removeMany([it.id]);
      m.hidden = true;
    };
  }

  let flashKey = "";
  /** show one item in the library: all filters off, scrolled into view, lit up for a moment */
  function reveal(kind, id) {
    typeFilter = "all"; catFilter = "all"; srcFilter = "all"; tagFilter = ""; query = ""; bulkMode = false; bulkKeys.clear();
    $("ml_q").value = "";
    $("ml_type_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x.dataset.t === "all"));
    $("ml_src_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x.dataset.s === "all"));
    const key = flashKey = `${KEY[kind]}:${id}`;
    render();
    const show = () => { const el = $("ml_gallery").querySelector(`.imgcard[data-key="${key}"]`); if (el) el.scrollIntoView({ block: "center" }); };
    show(); setTimeout(show, 350);
    setTimeout(() => { if (flashKey === key) { flashKey = ""; renderGallery(); } }, 2600);
  }

  function render() {
    renderCategories();
    renderTagChips();
    renderBulkBar();
    renderGallery();
  }

  function init() {
    if (!$("tab-media")) return;
    $("ml_q").oninput = e => { query = e.target.value; renderGallery(); if (bulkMode) renderBulkBar(); };
    if ($("ml_sort")) $("ml_sort").onchange = e => { sortMode = e.target.value; renderGallery(); };
    $("ml_upload_btn").onclick = () => $("ml_upload_file").click();
    $("ml_upload_file").onchange = e => { uploadMixed(e.target.files); e.target.value = ""; };
    const runReanalyze = async (ids, btn) => {
      if (!ids.length || busyReanalyze) return;
      busyReanalyze = true;
      if (btn) btn.disabled = true;
      const prevTxt = btn ? btn.textContent : "";
      toast(t("ml.reanalyze_start", { n: ids.length }));
      try {
        const r = await AudioLib.reanalyzeMany(ids, (i, total) => {
          if (btn && btn.isConnected) btn.textContent = `${i}/${total}`;
        });
        toast(t("ml.reanalyze_done", { ok: r.ok, failed: r.failed }), !!r.failed);
      } catch (e) { toast(e.message, true); }
      finally {
        busyReanalyze = false;
        if (btn && btn.isConnected) { btn.disabled = false; btn.textContent = prevTxt; }
        renderBulkBar();
      }
    };
    $("ml_import").onclick = () => {
      const b = $("ml_import"), plain = s => s.replace(/^[^\p{L}\p{N}]+/u, "");      // the menu has its own icons
      const allAud = audLib().map(a => a.id);
      Menu.at(b, [
        { label: plain(t("mu.btn")), title: t("mu.btn_tip"), icon: "♫", run: () => MusicImport.open() },
        { label: plain(t("aud.import_btn")), title: t("aud.import_tip"), icon: "⤓", run: async () => { b.disabled = true; await AudioLib.importDrafts(); b.disabled = false; } },
        "-",
        { label: t("ml.reanalyze_all"), title: t("ml.reanalyze_all_tip"), icon: "♩", disabled: !allAud.length || busyReanalyze, run: async () => {
          if (!(await App.confirm(t("ml.reanalyze_all_confirm", { n: allAud.length }), t("ml.reanalyze_all"), t("ml.bulk_reanalyze")))) return;
          await runReanalyze(allAud, b);
        } },
      ]);
    };
    const center = $("ml_center");
    center.ondragover = e => { e.preventDefault(); center.classList.add("dragover"); };
    center.ondragleave = e => { if (!center.contains(e.relatedTarget)) center.classList.remove("dragover"); };
    center.ondrop = e => { e.preventDefault(); center.classList.remove("dragover"); uploadMixed(e.dataTransfer.files); };
    $("ml_type_chips").querySelectorAll(".chip").forEach(c => c.onclick = () => {
      typeFilter = c.dataset.t;
      $("ml_type_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x === c));
      renderGallery(); if (bulkMode) renderBulkBar();
    });
    $("ml_src_chips").querySelectorAll(".chip").forEach(c => c.onclick = () => {
      srcFilter = c.dataset.s;
      $("ml_src_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x === c));
      renderGallery(); if (bulkMode) renderBulkBar();
    });
    $("ml_bulk_toggle").onclick = () => { bulkMode = !bulkMode; bulkKeys.clear(); renderBulkBar(); renderGallery(); };
    $("ml_bulk_cancel").onclick = () => { bulkMode = false; bulkKeys.clear(); renderBulkBar(); renderGallery(); };
    document.addEventListener("keydown", e => {
      if (e.key !== "Escape" || !bulkMode || e.defaultPrevented) return;
      if ($("tab-media").hidden || document.querySelector(".modal:not([hidden])")) return;
      e.preventDefault();
      bulkMode = false; bulkKeys.clear(); renderBulkBar(); renderGallery();
    });
    if ($("ml_bulk_all")) $("ml_bulk_all").onclick = () => {
      const list = filteredItems();
      const allSel = list.length > 0 && list.every(({ kind, item }) => bulkKeys.has(`${KEY[kind]}:${item.id}`));
      if (allSel) bulkKeys.clear();
      else list.forEach(({ kind, item }) => bulkKeys.add(`${KEY[kind]}:${item.id}`));
      renderBulkBar(); renderGallery();
    };
    if ($("ml_bulk_bpm")) $("ml_bulk_bpm").onclick = async () => {
      const { auds } = splitKeys();
      if (!auds.length) return;
      await runReanalyze(auds, $("ml_bulk_bpm"));
    };

    const splitKeys = () => {
      const vids = [], imgs = [], auds = [];
      for (const k of bulkKeys) {
        if (k.startsWith("v:")) vids.push(k.slice(2));
        else if (k.startsWith("i:")) imgs.push(k.slice(2));
        else if (k.startsWith("a:")) auds.push(k.slice(2));
      }
      return { vids, imgs, auds };
    };

    $("ml_bulk_move").onclick = async () => {
      if (!bulkKeys.size) return;
      const { vids, imgs, auds } = splitKeys();
      const cat = $("ml_bulk_cat").value;
      try {
        if (vids.length) await post("/api/library/bulk", { action: "category", ids: vids, category: cat });
        if (imgs.length && cat) await post("/api/images/bulk", { ids: imgs, category: cat });
        if (auds.length) await post("/api/audio_lib/bulk", { ids: auds, category: cat });
        bulkMode = false; bulkKeys.clear();
        if (vids.length) await App.reloadLib();
        if (imgs.length && typeof Images !== "undefined") await Images.reloadLib();
        if (auds.length) await AudioLib.reloadLib();
        render();
      } catch (e) { toast(e.message, true); }
    };

    $("ml_bulk_tag_btn").onclick = async () => {
      const tags = ($("ml_bulk_tag_inp").value || "").trim();
      if (!bulkKeys.size || !tags) return;
      const { vids, imgs, auds } = splitKeys();
      try {
        if (vids.length) await post("/api/library/bulk", { action: "tag", ids: vids, tags });
        if (imgs.length) await post("/api/images/bulk", { ids: imgs, add_tags: tags });
        if (auds.length) await post("/api/audio_lib/bulk", { ids: auds, add_tags: tags });
        $("ml_bulk_tag_inp").value = "";
        bulkMode = false; bulkKeys.clear();
        if (vids.length) await App.reloadLib();
        if (imgs.length && typeof Images !== "undefined") await Images.reloadLib();
        if (auds.length) await AudioLib.reloadLib();
        render();
      } catch (e) { toast(e.message, true); }
    };

    $("ml_bulk_del").onclick = async () => {
      if (!bulkKeys.size || !(await App.confirm(t("img.confirm_bulk_delete", { n: bulkKeys.size }) + await Lineage.usedNote([...bulkKeys].map(k => ({ v: "video:", i: "image:", a: "audio:" }[k[0]] + k.slice(2)))), t("detail.remove"), t("detail.remove")))) return;
      const { vids, imgs, auds } = splitKeys();
      try {
        if (vids.length) await post("/api/library/bulk", { action: "delete", ids: vids });
        if (imgs.length) await post("/api/images/bulk", { action: "delete", ids: imgs });
        if (auds.length) await AudioLib.removeMany(auds);
        bulkMode = false; bulkKeys.clear();
        if (vids.length) await App.reloadLib();
        if (imgs.length && typeof Images !== "undefined") await Images.reloadLib();
        if (auds.length) await AudioLib.reloadLib();
        render();
      } catch (e) { toast(e.message, true); }
    };

    // Pause video inside modal when closed
    new MutationObserver(() => {
      if ($("m_vid_detail") && $("m_vid_detail").hidden) {
        const v = $("m_vid_detail").querySelector("video");
        if (v) { v.pause(); v.removeAttribute("src"); v.load(); }
      }
    }).observe($("m_vid_detail"), { attributes: true, attributeFilter: ["hidden"] });

    window.addEventListener("vs:lang", render);
    render();
  }

  // Upload button / drop: route by MIME (images -> image library, audio -> audio library raw upload)
  async function uploadMixed(files) {
    const arr = Array.from(files || []);
    const imgs = arr.filter(f => /^image\//i.test(f.type));
    const auds = arr.filter(f => !imgs.includes(f) && typeof AudioLib !== "undefined" && AudioLib.isAudioFile(f));
    const vids = arr.filter(f => !imgs.includes(f) && !auds.includes(f) && typeof VideoUp !== "undefined" && VideoUp.isVideoFile(f));
    arr.filter(f => !imgs.includes(f) && !auds.includes(f) && !vids.includes(f)).forEach(f => toast(t("ml.upload_unsupported", { name: f.name }), true));
    if (vids.length) VideoUp.upload(vids);
    if (imgs.length && typeof Images !== "undefined") await Images.uploadFiles(imgs);
    if (auds.length) await AudioLib.uploadFiles(auds, catFilter !== "all" ? catFilter : "");
  }

  return {
    init,
    activate: () => { App.reloadLib(); if (typeof Images !== "undefined") Images.reloadLib(); if (typeof AudioLib !== "undefined") AudioLib.reloadLib(); render(); },
    render,
    openVideoDetail,
    reveal,
  };
})();
