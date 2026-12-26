/* Image Studio tab: unified categorized Image Library, multi-reference [1]..[4] FLUX.2 Klein
   prompting, standalone & inline Roop-equivalent Face Swap, and 1-click Create Tab integration. */
const Images = (() => {
  const { $, get, post, toast, esc, fmt, ago, imgUrl } = App;

  const LS = "vs_images_v1";
  let opts = null, st = null, lib = [], cats = [], libRev = -1, timer = null, advData = null, prevStatus = {};
  let activeCat = "all", activeSrc = "all", query = "", bulkMode = false;
  const bulkIds = new Set();
  let refIds = [];       // ordered library item IDs -> [1], [2], [3], [4]
  let fsSourceIds = [];  // ordered library item IDs for inline Face Swap source
  let posePanel = null;  // OpenPose control block

  const libImgUrl = it => "/imglib/" + encodeURIComponent(it.file);
  const libThumbUrl = it => it.thumb ? "/imgthumb/" + encodeURIComponent(it.thumb) : libImgUrl(it);
  const byId = id => lib.find(x => x.id === id);

  /** number in a field; the default only when it is empty (0 is a value: seed, LoRA strength) */
  const num = (id, def) => { const v = parseFloat($(id) ? $(id).value : ""); return Number.isFinite(v) ? v : def; };
  function saveDraft() {
    try {
      localStorage.setItem(LS, JSON.stringify({
        prompt: $("img_prompt")?.value || "",
        model: $("img_model")?.value || "klein-4b",
        diffusion_model: $("img_dm")?.value || "",
        text_encoder: $("img_te")?.value || "",
        vae: $("img_vae")?.value || "",
        aspect: $("img_aspect")?.value || "16:9",
        width: +($("img_width")?.value || 960),
        height: +($("img_height")?.value || 544),
        count: +($("img_count")?.value || 2),
        steps: +($("img_steps")?.value || 4),
        guidance: parseFloat($("img_guidance")?.value || 3.5),
        seed: +($("img_seed")?.value || 42),
        seed_random: !!$("img_seed_random")?.checked,
        sigmas: $("img_sigmas")?.value || "",
        lora1: $("img_lora1")?.value || "",
        lora1_strength: parseFloat($("img_lora1_str")?.value || 1),
        lora2: $("img_lora2")?.value || "",
        lora2_strength: parseFloat($("img_lora2_str")?.value || 1),
        refIds, fsSourceIds,
        pose: posePanel ? posePanel.get() : loadDraft().pose,
        fs_on: !!$("img_fs_on")?.checked,
        fs_idx: $("img_fs_idx")?.value || "0",
        fs_order: $("img_fs_order")?.value || "largest",
        fs_rest: +($("img_fs_rest")?.value ?? 70),
        fs_cfw: parseFloat($("img_fs_cfw")?.value ?? 0.5),
        fs_ups: parseFloat($("img_fs_ups")?.value ?? 1),
        fs_upv: +($("img_fs_upv")?.value ?? 50),
        fs_color: $("img_fs_color")?.checked !== false,
        fs_keep_orig: $("img_fs_keep_orig")?.checked !== false,
        fs_swap_src: !!$("img_fs_swap_src")?.checked,
        fs_swap_gen: $("img_fs_swap_gen")?.checked !== false,
      }));
    } catch (e) { }
  }
  function loadDraft() {
    try { return JSON.parse(localStorage.getItem(LS) || "null") || {}; } catch (e) { return {}; }
  }

  function renderModels() {
    if (!opts) return;
    const sel = $("img_model"), cur = sel.value || "klein-4b";
    sel.innerHTML = opts.models.map(m =>
      `<option value="${esc(m.key)}" ${!m.cached ? "disabled" : ""}>${esc(m.label)}${m.cached ? "" : " (" + t(m.pending ? "img.pending" : "img.not_cached") + ")"}</option>`
    ).join("");
    if ([...sel.options].some(o => o.value === cur && !o.disabled)) sel.value = cur;
    else { const ok = [...sel.options].find(o => !o.disabled); if (ok) sel.value = ok.value; }
    updateModelHint();
    renderComponents();
    renderLoras();
    renderFsStatus();
  }

  function renderComponents() {
    const specs = [
      ["img_dm_wrap", "img_dm", (opts && opts.diffusion_models) || []],
      ["img_te_wrap", "img_te", (opts && opts.text_encoders) || []],
      ["img_vae_wrap", "img_vae", (opts && opts.vaes) || []],
    ];
    for (const [wrapId, selId, items] of specs) {
      const wrap = $(wrapId), el = $(selId);
      if (!wrap || !el) continue;
      const cur = el.value || "";
      el.innerHTML = `<option value="">${t("img.comp_default")}</option>` +
        items.map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
      if (items.includes(cur)) el.value = cur;
      wrap.hidden = items.length < 2;
    }
  }

  function renderLoras() {
    const loras = (opts && opts.loras) || [];
    const html = `<option value="">${t("common.none")}</option>` + loras.map(l => `<option value="${esc(l)}">${esc(l)}</option>`).join("");
    for (const id of ["img_lora1", "img_lora2"]) {
      const el = $(id); if (!el) continue;
      const cur = el.value || "";
      el.innerHTML = html;
      if (loras.includes(cur)) el.value = cur;
    }
    const hint = $("img_lorahint");
    if (hint) hint.hidden = loras.length > 0;
  }

  function updateModelHint() {
    if (!opts) return;
    const el = $("img_model_hint");
    if (!opts.available) {
      el.className = "hint err"; el.textContent = t("err.flux_venv_missing"); $("img_go").disabled = true; return;
    }
    const m = opts.models.find(x => x.key === $("img_model").value);
    if (!m || !m.cached) {
      el.className = "hint err"; el.textContent = t("err.flux_model_missing", { model: m ? m.label : "Klein 4B", files: m && m.missing ? m.missing.join(", ") : "" }); $("img_go").disabled = true; return;
    }
    $("img_go").disabled = false;
    if (m.low_ram) { el.className = "hint warn"; el.textContent = t("img.low_ram_warn", { req: m.min_ram_gb }); }
    else { el.className = "hint"; el.textContent = t("img.cache_reused"); }
  }

  const optName = v => v === "None" ? t("fs.none") : v;
  function renderFsStatus() {
    const el = $("img_fs_status"); if (!el) return;
    const fs = opts && opts.faceswap;
    if (!fs || !fs.available) {
      el.className = "hint warn"; el.textContent = t("fs.models_missing");
    } else if (!fs.gfpgan_available && !fs.codeformer_available) {
      el.className = "hint"; el.textContent = t("fs.ready_no_gfpgan");
    } else {
      el.className = "hint"; el.textContent = t("fs.ready");
    }
    const restorers = (fs && fs.restorers) || ["GFPGAN", "None"];
    const upscalers = (fs && fs.upscalers) || ["None"];
    const swappers = (fs && fs.swappers) || ["inswapper_128.onnx"];
    const keep = ["img_fs_restorer", "img_fs_upscaler", "img_fs_model"].map(id => [$(id), $(id) && $(id).value]);   // re-filled on a language switch
    if ($("img_fs_restorer")) {
      $("img_fs_restorer").innerHTML = restorers.map(r => `<option value="${esc(r)}">${esc(optName(r))}</option>`).join("");
      if (restorers.includes("GFPGAN")) $("img_fs_restorer").value = "GFPGAN";
    }
    if ($("img_fs_upscaler")) $("img_fs_upscaler").innerHTML = upscalers.map(u => `<option value="${esc(u)}">${esc(optName(u))}</option>`).join("");
    if ($("img_fs_model")) $("img_fs_model").innerHTML = swappers.map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
    for (const [el, v] of keep) if (el && v && [...el.options].some(o => o.value === v)) el.value = v;
    if ($("img_fs_cf_wrap") && $("img_fs_restorer")) {
      $("img_fs_cf_wrap").hidden = $("img_fs_restorer").value !== "CodeFormer";
    }
  }

  async function refreshAdvisor() {
    try {
      const asp = $("img_aspect").value || "16:9";
      advData = await get("/api/advisor?aspect=" + encodeURIComponent(asp) + "&fps=24");
      renderAdvChips();
    } catch (e) { }
  }

  function renderAdvChips() {
    const box = $("img_adv_chips"); if (!box || !advData) return;
    const cw = +$("img_width").value, ch = +$("img_height").value;
    box.innerHTML = advData.presets.map(p => {
      const on = cw === p.width && ch === p.height;
      return `<button type="button" class="advchip ${p.status}${on ? " on" : ""}${p.recommended ? " rec" : ""}" data-w="${p.width}" data-h="${p.height}" title="${esc(t("adv.tier_" + p.id))}">
        <b>${p.width}×${p.height}</b><small>${t("adv.tier_" + p.id)}${p.recommended ? " ★" : ""}</small></button>`;
    }).join("");
    box.querySelectorAll(".advchip").forEach(b => b.onclick = () => {
      $("img_width").value = b.dataset.w; $("img_height").value = b.dataset.h; syncInfo(); renderAdvChips(); saveDraft();
    });
  }

  function syncInfo() {
    const w = +$("img_width").value || 960, h = +$("img_height").value || 544;
    $("img_mp").textContent = fmt(w * h / 1e6, 2) + " MP · " + t("orient." + App.orient(w, h));
    const n = Math.max(1, +$("img_count").value || 1);
    $("img_go").textContent = n > 1 ? t("img.generate_n", { n }) : t("img.generate");
    $("img_pcount").textContent = t("c.chars", { n: $("img_prompt").value.length });
    validatePromptRefs();
    if (posePanel) posePanel.sync();
  }

  /* ------------------------------------------------ Reference Tray [1]..[4] */
  function toggleRef(id) {
    const idx = refIds.indexOf(id);
    if (idx >= 0) refIds.splice(idx, 1);
    else {
      if (refIds.length >= 4) { toast(t("img.ref_max"), true); return; }
      refIds.push(id);
    }
    renderRefs();
    renderGallery();
    saveDraft();
  }

  function moveRef(idx, dir) {
    const nx = idx + dir;
    if (nx < 0 || nx >= refIds.length) return;
    const tmp = refIds[idx]; refIds[idx] = refIds[nx]; refIds[nx] = tmp;
    renderRefs();
    renderGallery();
    saveDraft();
  }

  function insertAtCursor(ta, text) {
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    const padL = before && !/\s$/.test(before) ? " " : "";
    const padR = after && !/^\s/.test(after) ? " " : "";
    ta.value = before + padL + text + padR + after;
    const pos = (before + padL + text).length;
    ta.focus();
    ta.setSelectionRange(pos, pos);
    syncInfo();
  }

  function validatePromptRefs() {
    const el = $("img_ref_status"); if (!el) return;
    const txt = $("img_prompt").value || "";
    const mentioned = new Set([...txt.matchAll(/\[(?:image\s*)?(\d+)\]/gi)].map(m => parseInt(m[1], 10)));
    if (!refIds.length && !mentioned.size) { el.textContent = ""; el.className = "hint"; return; }
    const bad = [...mentioned].filter(n => n < 1 || n > refIds.length);
    if (bad.length) {
      el.className = "hint warn";
      el.textContent = t("img.ref_invalid", { idx: bad.map(n => `[${n}]`).join(", ") });
      return;
    }
    if (refIds.length) {
      const parts = refIds.map((_, i) => `[${i + 1}] ${mentioned.has(i + 1) ? "✓" : "○"}`);
      el.className = "hint";
      el.textContent = t("img.ref_active_list", { list: parts.join("  ") });
    } else {
      el.textContent = "";
    }
  }

  function renderRefs() {
    refIds = refIds.filter(id => !!byId(id));
    $("img_ref_count").textContent = refIds.length ? `${refIds.length} / 4` : "";
    $("img_ref_clear_all").hidden = !refIds.length;
    const slots = $("img_ref_slots");
    if (!refIds.length) {
      slots.innerHTML = `<div class="kv" style="padding:4px 0">${t("img.ref_empty")}</div>`;
    } else {
      slots.innerHTML = refIds.map((id, i) => {
        const it = byId(id); if (!it) return "";
        return `<div class="refslot" data-i="${i}">
          <span class="refbadge">[${i + 1}]</span>
          <img src="${libThumbUrl(it)}" alt="${esc(it.name)}">
          <div class="refslot-bar">
            <button class="btn sm ghost" data-a="l" ${i === 0 ? "disabled" : ""}>←</button>
            <button class="btn sm ghost" data-a="r" ${i === refIds.length - 1 ? "disabled" : ""}>→</button>
            <button class="btn sm ghost" data-a="x">✕</button>
          </div>
        </div>`;
      }).join("");
      slots.querySelectorAll(".refslot").forEach(s => {
        const i = +s.dataset.i;
        s.querySelector('[data-a="l"]').onclick = () => moveRef(i, -1);
        s.querySelector('[data-a="r"]').onclick = () => moveRef(i, 1);
        s.querySelector('[data-a="x"]').onclick = () => { refIds.splice(i, 1); renderRefs(); renderGallery(); };
      });
    }
    const chips = $("img_prompt_chips");
    chips.innerHTML = refIds.map((id, i) => {
      const it = byId(id); if (!it) return "";
      return `<button type="button" class="refchip" data-idx="${i + 1}" title="${esc(it.name)}"><img src="${libThumbUrl(it)}">[${i + 1}]</button>`;
    }).join("");
    chips.querySelectorAll(".refchip").forEach(b => b.onclick = () => insertAtCursor($("img_prompt"), `[${b.dataset.idx}]`));
    validatePromptRefs();
  }

  /* ------------------------------------------------ Inline Face Swap Sources */
  function renderFsSources() {
    fsSourceIds = fsSourceIds.filter(id => !!byId(id));
    const box = $("img_fs_sources"); if (!box) return;
    if (!fsSourceIds.length) {
      box.innerHTML = `<span class="kv">${t("fs.no_source_picked")}</span>`;
      return;
    }
    box.innerHTML = fsSourceIds.map((id, i) => {
      const it = byId(id); if (!it) return "";
      return `<div class="fspreview-item" title="${esc(it.name)}"><img src="${libThumbUrl(it)}"><button type="button" data-i="${i}" title="${esc(t("meta.fs_drop_tip"))}">✕</button></div>`;
    }).join("");
    box.querySelectorAll("button").forEach(b => b.onclick = () => { fsSourceIds.splice(+b.dataset.i, 1); renderFsSources(); });
  }

  /* ------------------------------------------------ Categories & Filtering */
  function catName(c) {
    if (!c) return "";
    return c.builtin ? t("img.cat_" + c.id) : c.name;
  }

  function renderCategories() {
    const box = $("img_cat_chips"); if (!box) return;
    const counts = { all: lib.length };
    for (const it of lib) counts[it.category] = (counts[it.category] || 0) + 1;
    let html = `<span class="chip${activeCat === "all" ? " on" : ""}" data-c="all" title="${esc(t("tip.ml.all"))}">${t("lib.f_all")} (${counts.all || 0})</span>`;
    for (const c of cats) {
      const n = counts[c.id] || 0;
      const del = c.builtin ? "" : `<button type="button" class="chip-del" data-del="${esc(c.id)}" title="${esc(t("img.cat_del_tip"))}">×</button>`;
      html += `<span class="chip${activeCat === c.id ? " on" : ""}" data-c="${esc(c.id)}" title="${esc(t("ml.cat_chip_tip", { name: catName(c) }))}"><i class="imgcatdot" style="background:${esc(c.color)}"></i>${esc(catName(c))} (${n})${del}</span>`;
    }
    html += `<button class="btn sm ghost" id="img_cat_add" title="${esc(t("img.cat_add_tip"))}">+ ${t("img.cat_add")}</button>`;
    box.innerHTML = html;
    box.querySelectorAll(".chip[data-c]").forEach(ch => ch.onclick = e => {
      if (e.target.closest(".chip-del")) return;
      activeCat = ch.dataset.c; renderCategories(); renderGallery();
    });
    box.querySelectorAll(".chip-del").forEach(btn => btn.onclick = async e => {
      e.stopPropagation();
      const cid = btn.dataset.del, cat = cats.find(x => x.id === cid);
      if (!(await App.confirm(t("img.cat_del_confirm", { name: cat ? cat.name : cid }), t("detail.remove"), t("detail.remove")))) return;
      try {
        await post("/api/images/categories/delete", { id: cid });
        if (activeCat === cid) activeCat = "all";
        await loadLib();
      } catch (err) { toast(err.message, true); }
    });
    const addBtn = $("img_cat_add");
    if (addBtn) addBtn.onclick = async () => {
      const name = await App.ask(t("img.cat_new_prompt"));
      if (!name || !name.trim()) return;
      try {
        await post("/api/images/categories/create", { name: name.trim() });
        await loadLib();
      } catch (e) { toast(e.message, true); }
    };
    const bsel = $("img_bulk_cat");
    if (bsel) bsel.innerHTML = cats.map(c => `<option value="${esc(c.id)}">${esc(catName(c))}</option>`).join("");
  }

  function filteredItems() {
    const q = query.trim().toLowerCase();
    return lib.filter(it => {
      if (activeCat !== "all" && it.category !== activeCat) return false;
      if (activeSrc === "fav" && it.rating !== 1) return false;
      else if (activeSrc !== "all" && activeSrc !== "fav" && it.source !== activeSrc) return false;
      if (q) {
        const hay = [it.name, (it.meta && it.meta.prompt) || "", ...(it.tags || [])].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  /* ------------------------------------------------ Gallery & Bulk */
  let flashId = "";
  /** show one picture in the gallery: filters off, scrolled into view, lit up for a moment */
  function reveal(id) {
    activeCat = "all"; activeSrc = "all"; query = ""; $("img_q").value = "";
    $("img_src_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x.dataset.s === "all"));
    flashId = id; renderCategories(); renderGallery();
    const show = () => { const el = $("img_gallery").querySelector(`.imgcard[data-id="${id}"]`); if (el) el.scrollIntoView({ block: "center" }); };
    show(); setTimeout(show, 350);
    setTimeout(() => { if (flashId === id) { flashId = ""; renderGallery(); } }, 2600);
  }
  function renderBulkBar() {
    const bar = $("img_bulkbar"); if (!bar) return;
    bar.hidden = !bulkMode;
    $("img_bulk_toggle").classList.toggle("pri", bulkMode);
    $("img_bulk_count").textContent = t("img.bulk_selected", { n: bulkIds.size });
  }

  function renderGallery() {
    const box = $("img_gallery"); if (!box) return;
    const shown = filteredItems();
    $("img_gal_count").textContent = shown.length === lib.length ? String(lib.length) : `${shown.length} / ${lib.length}`;
    if (!lib.length) {
      box.innerHTML = `<div class="card"><div class="lbl">${t("img.welcome_title")}</div><p style="margin:0 0 8px">${t("img.welcome_1")}</p><p class="hint" style="margin:0">${t("img.welcome_2")}</p></div>`;
      return;
    }
    if (!shown.length) {
      box.innerHTML = `<div class="card" style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap"><p class="hint" style="margin:0">${t("img.no_matches")}</p><button class="btn sm ghost" id="img_reset_f">${t("lib.reset_filters")}</button></div>`;
      if ($("img_reset_f")) $("img_reset_f").onclick = () => {
        activeCat = "all"; activeSrc = "all"; query = ""; $("img_q").value = "";
        $("img_src_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x.dataset.s === "all"));
        renderCategories(); renderGallery();
      };
      return;
    }
    const catMap = Object.fromEntries(cats.map(c => [c.id, c]));
    box.innerHTML = `<div class="imggrid">${shown.map(it => {
      const refIdx = refIds.indexOf(it.id);
      const cat = catMap[it.category];
      const chk = bulkIds.has(it.id);
      return `<div class="imgcard${refIdx >= 0 || chk ? " selected" : ""}" data-id="${it.id}">
        ${bulkMode ? `<input type="checkbox" class="imgchk" ${chk ? "checked" : ""}>` : ""}
        <div class="imgthumb" data-a="detail">
          <img src="${libThumbUrl(it)}" loading="lazy" alt="${esc(it.name)}">
          ${refIdx >= 0 ? `<span class="refbadge">[${refIdx + 1}]</span>` : ""}
        </div>
        <div class="imgmeta">
          <div class="imgp" title="${esc(it.name)}">${esc(it.name || it.file)}</div>
          <div class="kv">${cat ? `<i class="imgcatdot" style="background:${esc(cat.color)}"></i>${esc(catName(cat))} · ` : ""}${it.w}×${it.h} · ${ago(it.created)}</div>
          <div class="imgacts">
            <button class="btn sm${refIdx >= 0 ? " pri" : ""}" data-a="ref" title="${esc(t("img.ref_btn_tip"))}">${refIdx >= 0 ? `[${refIdx + 1}] ✓` : "+ Ref"}</button>
            <button class="btn sm" data-a="fs" title="${esc(t("fs.btn_tip"))}">${t("fs.btn")}</button>
            <button class="btn sm" data-a="start" title="${esc(t("img.to_start_tip"))}">${t("img.to_start")}</button>
            <button class="btn sm ghost" data-a="fav" title="${esc(t("detail.keep"))}">${it.rating === 1 ? "★" : "☆"}</button>
            <button class="btn sm ghost" data-a="del" title="${esc(t("detail.remove"))}">✕</button>
            <button class="btn sm ghost" data-a="more" title="${esc(t("act.menu"))}">⋯</button>
          </div>
        </div>
      </div>`;
    }).join("")}</div>`;

    box.querySelectorAll(".imgcard").forEach(card => {
      const it = byId(card.dataset.id); if (!it) return;
      const chkEl = card.querySelector(".imgchk");
      if (chkEl) chkEl.onchange = () => {
        if (chkEl.checked) bulkIds.add(it.id); else bulkIds.delete(it.id);
        card.classList.toggle("selected", chkEl.checked);
        renderBulkBar();
      };
      card.querySelector(".imgthumb").onclick = () => {
        if (bulkMode && chkEl) { chkEl.checked = !chkEl.checked; chkEl.onchange(); return; }
        openDetail(it.id);
      };
      Menu.bind(card, () => (bulkMode ? null : Actions.image(it.id)));
      if (it.id === flashId) card.classList.add("flash");
      card.querySelectorAll("button").forEach(b => b.onclick = async () => {
        if (b.dataset.a === "more") { Actions.openAt(b, { type: "image", id: it.id }); return; }
        const a = b.dataset.a;
        if (a === "ref") toggleRef(it.id);
        else if (a === "fs") openFaceSwapModal(it.id);
        else if (a === "start") {
          await Create.useGeneratedImage("start", it.file, it.w, it.h, (it.meta && it.meta.prompt) || "");
          App.setTab("create");
          toast(t("img.sent_to_create", { where: t("c.start_image") }));
        } else if (a === "fav") {
          try { await post("/api/images/update", { id: it.id, rating: it.rating === 1 ? 0 : 1 }); loadLib(); } catch (e) { toast(e.message, true); }
        } else if (a === "del") {
          if ((await App.confirm(t("img.confirm_delete") + await Lineage.usedNote(["image:" + it.id]), t("detail.remove"), t("detail.remove")))) {
            try { await post("/api/images/delete", { id: it.id }); loadLib(); } catch (e) { toast(e.message, true); }
          }
        }
      });
    });
  }

  /* ------------------------------------------------ Upload / Paste */
  async function uploadFiles(files, categoryOverride) {
    const arr = Array.from(files || []).filter(f => /^image\/(png|jpeg|webp)$/i.test(f.type));
    if (!arr.length) return;
    const targetCat = categoryOverride || (activeCat !== "all" ? activeCat : "characters");
    for (const f of arr) {
      const data = await new Promise(r => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(f); });
      try {
        await post("/api/images/upload", { name: f.name, data, category: targetCat });
      } catch (e) { toast(t("c.upload_failed", { m: e.message }), true); }
    }
    await loadLib();
    toast(t("img.uploaded_n", { n: arr.length }));
  }

  /* ------------------------------------------------ Lightbox Detail Modal */
  function openDetail(id) {
    const it = byId(id); if (!it) return;
    const m = $("m_img_detail"), body = $("imd_body");
    $("imd_title").textContent = it.name || it.file;
    const meta = it.meta || {};
    const catOpts = cats.map(c => `<option value="${esc(c.id)}" ${it.category === c.id ? "selected" : ""}>${esc(catName(c))}</option>`).join("");
    body.innerHTML = `<div class="imddetails">
      <div style="background:#000;border-radius:8px;overflow:hidden;display:flex;align-items:center;justify-content:center;max-height:66vh">
        <img class="imd-main" src="${libImgUrl(it)}" style="max-width:100%;max-height:66vh;object-fit:contain;cursor:zoom-in" title="${esc(it.name || it.file)}">
      </div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <label class="f">${t("img.name_lbl")}</label>
        <input type="text" id="imd_name" title="${esc(t("meta.name_tip"))}" value="${esc(it.name || "")}">
        <div class="r2">
          <div><label class="f">${t("img.category_lbl")}</label><select id="imd_cat" title="${esc(t("meta.cat_tip"))}">${catOpts}</select></div>
          <div><label class="f">${t("img.tags_lbl")}</label><input type="text" id="imd_tags" title="${esc(t("meta.tags_tip"))}" value="${esc((it.tags || []).join(", "))}" placeholder="tag1, tag2"></div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn sm pri" id="imd_save" title="${esc(t("meta.save_tip"))}">${t("img.save_meta")}</button>
          <button class="btn sm" id="imd_ref" title="${esc(t("img.ref_btn_tip"))}">${refIds.includes(it.id) ? t("img.ref_remove") : "+ Ref"}</button>
          <button class="btn sm" id="imd_fs" title="${esc(t("fs.btn_tip"))}">${t("fs.btn")}</button>
          <button class="btn sm" id="imd_fssrc" title="${esc(t("meta.fssrc_tip"))}">${t("fs.use_as_source")}</button>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">
          <button class="btn sm" id="imd_start" title="${esc(t("img.to_start_tip"))}">${t("img.to_start")}</button>
          <button class="btn sm" id="imd_end" title="${esc(t("meta.to_end_tip"))}">${t("img.to_end")}</button>
          <button class="btn sm" id="imd_kf" title="${esc(t("meta.to_kf_tip"))}">${t("img.to_kf")}</button>
          <a class="btn sm" href="${libImgUrl(it)}" download="${esc(it.file)}" title="${esc(t("meta.download_tip"))}">${t("detail.download")}</a>
          ${meta.prompt ? `<button class="btn sm ghost" id="imd_cp_prompt" title="${esc(t("meta.copy_prompt_tip"))}">${t("common.copy")}</button>` : ""}
          ${meta.prompt ? `<button class="btn sm ghost" id="imd_reuse" title="${esc(t("meta.reuse_tip"))}">↺ ${t("img.reuse_tip")}</button>` : ""}
        </div>
        <dl class="props" style="margin-top:4px">
          <dt>${t("img.size_lbl")}</dt><dd>${it.w}×${it.h} · ${esc(it.source)}</dd>
          ${meta.model ? `<dt>${t("img.model")}</dt><dd>${esc(meta.model)}${meta.seed != null ? " · #" + meta.seed : ""}</dd>` : ""}
          ${meta.pose ? `<dt>${t("pose.title")}</dt><dd>${meta.pose.image ? `<img class="imd-pose" src="${imgUrl(meta.pose.image)}" alt="">` : `<canvas class="imd-pose" id="imd_pose"></canvas>`}</dd>` : ""}
          ${meta.prompt ? `<dt>${t("img.prompt")}</dt><dd style="word-break:break-word">${esc(meta.prompt)}</dd>` : ""}
          ${meta.refs && meta.refs.length ? `<dt>${t("img.refs_used")}</dt><dd><div class="imd-refs">${meta.refs.map(r => {
            const refIt = byId(r.id);
            const thumb = refIt ? libThumbUrl(refIt) : "/imglib/" + encodeURIComponent(r.file);
            const full = refIt ? libImgUrl(refIt) : "/imglib/" + encodeURIComponent(r.file);
            const lbl = `[${r.index}] ${r.name || r.file}`;
            return `<button type="button" class="imd-ref" data-full="${esc(full)}" data-lbl="${esc(lbl)}" title="${esc(lbl)}"><img src="${thumb}" loading="lazy"><span class="imd-ref-idx">[${r.index}]</span></button>`;
          }).join("")}</div></dd>` : ""}
        </dl>
      </div>
    </div>`;
    body.insertAdjacentHTML("beforeend", `<div class="lin-card" data-lin-card="image:${esc(it.id)}" data-lin-reveal="1"></div>`);
    m.dataset.item = "image:" + it.id;
    m.hidden = false;
    Lineage.fill(body);

    if ($("imd_pose")) {
      const c = $("imd_pose"), p = meta.pose, s = 160 / Math.max(p.w, p.h), g = c.getContext("2d");
      c.width = Math.round(p.w * s); c.height = Math.round(p.h * s);
      g.fillStyle = "#000"; g.fillRect(0, 0, c.width, c.height);
      PoseModel.draw(g, p.people.map(PoseModel.normPerson), p.w, p.h, 0, 0, s, { hands: true, face: true });
    }

    const openZoom = (src, lbl) => {
      const ov = document.createElement("div");
      ov.className = "imd-zoom";
      ov.innerHTML = `<img src="${src}"><div class="kv">${esc(lbl || "")}</div>`;
      const closeZoom = () => { ov.remove(); document.removeEventListener("keydown", onEsc, true); };
      const onEsc = e => { if (e.key === "Escape") { e.stopImmediatePropagation(); closeZoom(); } };
      ov.onclick = closeZoom;
      document.addEventListener("keydown", onEsc, true);
      document.body.appendChild(ov);
    };
    const mainImg = body.querySelector(".imd-main");
    if (mainImg) mainImg.onclick = () => openZoom(libImgUrl(it), it.name || it.file);
    body.querySelectorAll(".imd-ref").forEach(btn => btn.onclick = () => openZoom(btn.dataset.full, btn.dataset.lbl));

    $("imd_save").onclick = async () => {
      try {
        await post("/api/images/update", { id: it.id, name: $("imd_name").value, category: $("imd_cat").value, tags: $("imd_tags").value });
        await loadLib();
        toast(t("img.saved"));
      } catch (e) { toast(e.message, true); }
    };
    $("imd_ref").onclick = () => { toggleRef(it.id); m.hidden = true; };
    $("imd_fs").onclick = () => { m.hidden = true; openFaceSwapModal(it.id); };
    $("imd_fssrc").onclick = () => {
      if (!fsSourceIds.includes(it.id)) fsSourceIds.push(it.id);
      renderFsSources();
      $("img_fs_on").checked = true;
      $("img_fs_acc").open = true;
      m.hidden = true;
      toast(t("fs.source_added"));
    };
    for (const [btnId, where, lblKey] of [["imd_start", "start", "c.start_image"], ["imd_end", "end", "c.end_image"], ["imd_kf", "kf", "kf.title"]]) {
      $(btnId).onclick = async () => {
        await Create.useGeneratedImage(where, it.file, it.w, it.h, meta.prompt || "");
        m.hidden = true; App.setTab("create");
        toast(t("img.sent_to_create", { where: t(lblKey) }));
      };
    }
    if ($("imd_cp_prompt")) $("imd_cp_prompt").onclick = () => {
      navigator.clipboard.writeText(meta.prompt || "").then(() => toast(t("common.copied")), () => toast(t("common.copy_failed"), true));
    };
    if ($("imd_reuse")) $("imd_reuse").onclick = () => {
      $("img_prompt").value = meta.prompt || "";
      $("img_width").value = it.w; $("img_height").value = it.h;
      if (meta.seed != null) { $("img_seed").value = meta.seed; $("img_seed_random").checked = false; }
      if (meta.model && [...$("img_model").options].some(o => o.value === meta.model && !o.disabled)) $("img_model").value = meta.model;
      for (const [id, k] of [["img_dm", "diffusion_model"], ["img_te", "text_encoder"], ["img_vae", "vae"]]) {
        const el = $(id);
        if (el) el.value = (meta[k] && [...el.options].some(o => o.value === meta[k])) ? meta[k] : "";
      }
      const mp = meta.pose;
      posePanel.set(!mp ? { ...posePanel.get(), on: false } : mp.image ? { on: true, source: "image", image: mp.image }
        : { on: true, source: "editor", doc: { w: mp.w, h: mp.h, keys: [{ sec: 0, people: mp.people }] } });
      syncInfo(); renderAdvChips(); saveDraft(); m.hidden = true; toast(t("detail.loaded"));
    };
  }

  /* ------------------------------------------------ Standalone Face Swap Modal */
  async function openFaceSwapModal(targetId) {
    const tgt = byId(targetId); if (!tgt) return;
    const m = $("m_faceswap"), body = $("mfs_body");
    let selectedFaces = new Set([0]);
    let srcIds = [...fsSourceIds];
    let resultItem = null;
    let showBefore = false;

    const fsOpts = (opts && opts.faceswap) || {};
    const restorers = fsOpts.restorers || ["GFPGAN", "None"];
    const upscalers = fsOpts.upscalers || ["None"];
    const swappers = fsOpts.swappers || ["inswapper_128.onnx"];

    body.innerHTML = `<div class="imddetails">
      <div>
        <div class="fsstage" id="mfs_stage"><img id="mfs_img" src="${libImgUrl(tgt)}"></div>
        <div class="hint" id="mfs_detect_hint" style="margin-top:6px">${t("fs.detecting")}</div>
        <div id="mfs_cmp_bar" hidden style="margin-top:8px;display:flex;gap:8px">
          <button class="btn sm" id="mfs_toggle_cmp" title="${esc(t("meta.fs_before_tip"))}">${t("fs.show_before")}</button>
          <button class="btn sm pri" id="mfs_open_res" title="${esc(t("meta.fs_open_tip"))}">${t("fs.open_result")}</button>
        </div>
      </div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <div>
          <div class="lbl">${t("fs.source_face")} <button class="btn sm" id="mfs_pick_src" title="${esc(t("meta.fs_pick_tip"))}">${t("fs.pick_source")}</button></div>
          <div class="fspreview" id="mfs_src_list"></div>
        </div>
        <div class="r2">
          <div><label class="f">${t("fs.face_order")}</label><select id="mfs_order" title="${esc(t("meta.fs_order_tip"))}"><option value="largest">${t("fs.order_largest")}</option><option value="left_to_right">${t("fs.order_ltr")}</option></select></div>
          <div><label class="f">${t("fs.model")}</label><select id="mfs_model" title="${esc(t("meta.fs_model_tip"))}">${swappers.map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join("")}</select></div>
        </div>
        <div class="r2">
          <div><label class="f">${t("fs.restorer")}</label><select id="mfs_restorer" title="${esc(t("meta.fs_restorer_tip"))}">${restorers.map(r => `<option value="${esc(r)}" ${r === "GFPGAN" ? "selected" : ""}>${esc(optName(r))}</option>`).join("")}</select></div>
          <div><label class="f"><span>${t("fs.restore")}</span> (<span id="mfs_rest_v">70</span>%)</label><input type="range" id="mfs_rest" title="${esc(t("meta.fs_rest_tip"))}" min="0" max="100" step="5" value="70"></div>
        </div>
        <div id="mfs_cf_wrap" hidden>
          <label class="f"><span>${t("fs.cf_weight")}</span> (<span id="mfs_cfw_v">0.5</span>)</label>
          <input type="range" id="mfs_cfw" title="${esc(t("meta.fs_cfw_tip"))}" min="0" max="1" step="0.05" value="0.5">
        </div>
        <div><label class="f">${t("fs.upscaler")}</label><select id="mfs_upscaler" title="${esc(t("meta.fs_upscaler_tip"))}">${upscalers.map(u => `<option value="${esc(u)}">${esc(optName(u))}</option>`).join("")}</select></div>
        <div class="r2">
          <div><label class="f"><span>${t("fs.up_scale")}</span> (<span id="mfs_ups_v">1</span>×)</label><input type="range" id="mfs_ups" title="${esc(t("meta.fs_ups_tip"))}" min="1" max="4" step="0.5" value="1"></div>
          <div><label class="f"><span>${t("fs.up_vis")}</span> (<span id="mfs_upv_v">50</span>%)</label><input type="range" id="mfs_upv" title="${esc(t("meta.fs_upv_tip"))}" min="0" max="100" step="5" value="50"></div>
        </div>
        <label class="f"><span>${t("fs.blend")}</span> (<span id="mfs_blend_v">100</span>%)</label>
        <input type="range" id="mfs_blend" title="${esc(t("meta.fs_blend_tip"))}" min="10" max="100" step="5" value="100">
        <label class="tg" title="${esc(t("meta.fs_color_tip"))}"><input type="checkbox" id="mfs_color" checked><span class="sw"></span><span class="t">${t("fs.color_match")}</span></label>
        <button class="btn pri big" id="mfs_run" title="${esc(t("meta.fs_run_tip"))}">${t("fs.run_btn")}</button>
        <div class="hint" id="mfs_status"></div>
      </div>
    </div>`;
    m.hidden = false;

    const renderSrc = () => {
      const box = $("mfs_src_list");
      box.innerHTML = srcIds.length ? srcIds.map((id, i) => {
        const it = byId(id); if (!it) return "";
        return `<div class="fspreview-item"><img src="${libThumbUrl(it)}"><button type="button" data-i="${i}" title="${esc(t("meta.fs_drop_tip"))}">✕</button></div>`;
      }).join("") : `<span class="kv">${t("fs.no_source_picked")}</span>`;
      box.querySelectorAll("button").forEach(b => b.onclick = () => { srcIds.splice(+b.dataset.i, 1); renderSrc(); });
    };
    renderSrc();

    $("mfs_rest").oninput = e => $("mfs_rest_v").textContent = e.target.value;
    $("mfs_cfw").oninput = e => $("mfs_cfw_v").textContent = e.target.value;
    $("mfs_ups").oninput = e => $("mfs_ups_v").textContent = e.target.value;
    $("mfs_upv").oninput = e => $("mfs_upv_v").textContent = e.target.value;
    $("mfs_blend").oninput = e => $("mfs_blend_v").textContent = e.target.value;
    $("mfs_restorer").onchange = () => { $("mfs_cf_wrap").hidden = $("mfs_restorer").value !== "CodeFormer"; };
    $("mfs_pick_src").onclick = () => openPicker({
      title: t("fs.pick_source"),
      multi: true,
      max: 4,
      defaultCategory: "characters",
      selected: srcIds,
      onPick: ids => { srcIds = ids; renderSrc(); },
    });

    const runDetect = async () => {
      try {
        const det = await post("/api/faceswap/detect", { id: tgt.id, face_order: $("mfs_order").value });
        const faces = det.faces || [];
        const stage = $("mfs_stage");
        stage.querySelectorAll(".fsbox").forEach(x => x.remove());
        if (!faces.length) {
          $("mfs_detect_hint").textContent = t("fs.no_faces_detected");
        } else {
          selectedFaces = new Set([0]);
          $("mfs_detect_hint").textContent = t("fs.faces_detected_n", { n: faces.length });
          const iw = det.w || tgt.w, ih = det.h || tgt.h;
          for (const f of faces) {
            const [x1, y1, x2, y2] = f.bbox;
            const el = document.createElement("div");
            el.className = "fsbox" + (selectedFaces.has(f.index) ? " on" : "");
            el.style.left = (x1 / iw * 100) + "%";
            el.style.top = (y1 / ih * 100) + "%";
            el.style.width = ((x2 - x1) / iw * 100) + "%";
            el.style.height = ((y2 - y1) / ih * 100) + "%";
            el.innerHTML = `<span>#${f.index}</span>`;
            el.onclick = () => {
              if (selectedFaces.has(f.index)) selectedFaces.delete(f.index); else selectedFaces.add(f.index);
              el.classList.toggle("on", selectedFaces.has(f.index));
            };
            stage.appendChild(el);
          }
        }
      } catch (e) { $("mfs_detect_hint").textContent = e.message; }
    };
    $("mfs_order").onchange = runDetect;
    await runDetect();

    $("mfs_run").onclick = async () => {
      if (!srcIds.length) { toast(t("err.faceswap_no_source"), true); return; }
      const btn = $("mfs_run"); btn.disabled = true; $("mfs_status").textContent = t("fs.running");
      try {
        const res = await post("/api/faceswap/run", {
          target_id: tgt.id,
          source_ids: srcIds,
          faces_index: selectedFaces.size ? [...selectedFaces] : [0],
          face_order: $("mfs_order").value,
          model_name: $("mfs_model").value,
          face_restorer: $("mfs_restorer").value,
          restore_visibility: +$("mfs_rest").value / 100,
          codeformer_weight: parseFloat($("mfs_cfw").value),
          upscaler: $("mfs_upscaler").value,
          upscale_scale: parseFloat($("mfs_ups").value),
          upscale_visibility: +$("mfs_upv").value / 100,
          blend_visibility: +$("mfs_blend").value / 100,
          color_match: $("mfs_color").checked,
        });
        resultItem = res.item;
        showBefore = false;
        $("mfs_img").src = libImgUrl(resultItem);
        $("mfs_stage").querySelectorAll(".fsbox").forEach(x => x.hidden = true);
        $("mfs_cmp_bar").hidden = false;
        $("mfs_status").textContent = t("fs.done");
        await loadLib();
      } catch (e) {
        $("mfs_status").textContent = e.message;
        toast(e.message, true);
      } finally { btn.disabled = false; }
    };
    $("mfs_toggle_cmp").onclick = () => {
      if (!resultItem) return;
      showBefore = !showBefore;
      $("mfs_img").src = showBefore ? libImgUrl(tgt) : libImgUrl(resultItem);
      $("mfs_toggle_cmp").textContent = showBefore ? t("fs.show_after") : t("fs.show_before");
    };
    $("mfs_open_res").onclick = () => { if (resultItem) { m.hidden = true; openDetail(resultItem.id); } };
  }

  /* ------------------------------------------------ Shared Library Picker Modal */
  async function openPicker(cfg) {
    await loadLib();
    const m = $("m_img_pick"), body = $("imp_body");
    $("imp_title").textContent = cfg.title || t("img.picker_title");
    let pCat = cfg.defaultCategory || "all", pQuery = "";
    if (pCat !== "all" && !lib.some(it => it.category === pCat)) pCat = "all";
    const picked = new Set(cfg.selected || []);

    body.innerHTML = `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px">
      <input id="imp_q" type="search" title="${esc(t("meta.imp_q_tip"))}" value="" placeholder="${esc(t("img.search_ph"))}" style="max-width:220px;height:var(--ctl);padding:0 10px;font-size:12px">
      <div class="chips" id="imp_cats" style="padding:0">
        <span class="chip${pCat === "all" ? " on" : ""}" data-c="all" title="${esc(t("tip.ml.all"))}">${t("lib.f_all")}</span>
        ${cats.map(c => `<span class="chip${pCat === c.id ? " on" : ""}" data-c="${esc(c.id)}" title="${esc(t("ml.cat_chip_tip", { name: catName(c) }))}">${esc(catName(c))}</span>`).join("")}
      </div>
      ${cfg.multi ? `<button class="btn sm pri" id="imp_ok" style="margin-left:auto" title="${esc(t("meta.imp_ok_tip"))}">${t("img.pick_done", { n: picked.size })}</button>` : ""}
    </div>
    <div class="imggrid" id="imp_grid" style="max-height:55vh;overflow:auto"></div>`;

    const drawGrid = () => {
      const items = lib.filter(it => (pCat === "all" || it.category === pCat) &&
        (!pQuery || (it.name + " " + (it.tags || []).join(" ")).toLowerCase().includes(pQuery)));
      body.querySelectorAll("#imp_cats .chip[data-c]").forEach(ch => ch.classList.toggle("on", ch.dataset.c === pCat));
      if ($("imp_ok")) $("imp_ok").textContent = t("img.pick_done", { n: picked.size });
      const grid = $("imp_grid");
      grid.innerHTML = items.map(it => {
        const on = picked.has(it.id);
        return `<div class="imgcard${on ? " selected" : ""}" data-id="${it.id}" style="cursor:pointer">
          <div class="imgthumb"><img src="${libThumbUrl(it)}" loading="lazy"></div>
          <div class="imgmeta"><div class="imgp">${esc(it.name || it.file)}</div><div class="kv">${it.w}×${it.h}</div></div>
        </div>`;
      }).join("") || `<div class="kv">${t("img.no_matches")}</div>`;
      grid.querySelectorAll(".imgcard").forEach(c => c.onclick = () => {
        const it = byId(c.dataset.id); if (!it) return;
        if (cfg.multi) {
          if (picked.has(it.id)) picked.delete(it.id);
          else if (!cfg.max || picked.size < cfg.max) picked.add(it.id);
          drawGrid();
        } else {
          m.hidden = true;
          cfg.onPick && cfg.onPick(it);
        }
      });
    };
    body.querySelector("#imp_q").oninput = e => { pQuery = e.target.value.toLowerCase(); drawGrid(); };
    body.querySelectorAll("#imp_cats .chip[data-c]").forEach(ch => ch.onclick = () => { pCat = ch.dataset.c; drawGrid(); });
    if ($("imp_ok")) $("imp_ok").onclick = () => { m.hidden = true; cfg.onPick && cfg.onPick([...picked]); };
    m.hidden = false;
    drawGrid();
    body.querySelector("#imp_q").focus();
  }

  /* ------------------------------------------------ Jobs & Library Sync */
  function jobErrHtml(j) {
    const msg = I18N.msg({ key: j.error_key, params: j.error_params, error: j.error });
    const hint = j.hint_key ? `<div class="errhint">${esc(I18N.msg({ key: j.hint_key, params: {}, error: "" }))}</div>` : "";
    const det = j.detail ? `<details class="errdet"><summary>${t("err.details")}</summary><pre>${esc(j.detail)}</pre></details>` : "";
    return `<div class="errbox"><span style="color:var(--err)">${esc(msg)}</span>${hint}${det}</div>`;
  }

  function renderJobBox() {
    const box = $("img_jobbox"); if (!box || !st) return;
    const run = st.jobs.find(j => j.status === "running");
    const queued = st.jobs.filter(j => j.status === "queued");
    const recentErr = st.jobs.find(j => j.status === "error" && j.t1 && Date.now() / 1000 - j.t1 < 600);
    if (!run && !queued.length && !recentErr) { box.innerHTML = ""; box.dataset.sk = ""; return; }
    if (box.dataset.sk !== "1") {
      box.innerHTML = `<div class="job"><div class="row1"><div><b id="img_j_title">-</b> <span id="img_j_tag"></span></div>
        <div><button class="btn sm" id="img_cancel">${t("job.cancel")}</button> <button class="btn sm ghost" id="img_cancel_all">${t("job.clear_queue")}</button></div></div>
        <div class="prog" id="img_j_prog"><i style="width:0"></i></div><div class="kv" id="img_j_kv"></div><div class="qlist" id="img_j_q"></div><div id="img_j_err"></div></div>`;
      box.dataset.sk = "1";
      $("img_cancel").onclick = () => { const r = st && st.jobs.find(j => j.status === "running"); if (r) post("/api/images/cancel", { id: r.id }).catch(e => toast(e.message, true)); };
      $("img_cancel_all").onclick = () => post("/api/images/cancel", { id: "queued" }).catch(e => toast(e.message, true));
    }
    if (run) {
      const el = Math.max(0, Date.now() / 1000 - (run.t0 || Date.now() / 1000));
      const sub = run.img_idx ? ` · ${t("img.progress_sub", { i: run.img_idx, n: run.count, s: run.step, st: run.steps })}` : "";
      $("img_j_title").textContent = t(run.label || "img.phase_loading");
      $("img_j_tag").innerHTML = `<span class="tag running">${t("job.s_running")}</span>`;
      const prog = $("img_j_prog"); prog.hidden = false; prog.firstElementChild.style.width = `${Math.min(100, run.pct || 0)}%`; prog.classList.toggle("ind", (run.pct || 0) < 8);
      $("img_j_kv").innerHTML = `<b>${esc(run.model)}</b> · ${run.w}×${run.h}${sub}${queued.length ? " · " + t("job.n_waiting", { n: queued.length }) : ""} · ${t("job.elapsed")} <b>${fmt(el, 0)} s</b> · ${t("job.peak")} VRAM <b>${fmt(run.vram_peak)}</b> / RAM <b>${fmt(run.ram_peak)}</b> GiB`;
      $("img_cancel").hidden = false;
      $("img_j_err").innerHTML = "";
    } else if (queued.length) {
      $("img_j_title").textContent = t("img.queued_title", { n: queued.length });
      $("img_j_tag").innerHTML = `<span class="tag queued">${t("job.s_queued")}</span>`;
      $("img_j_prog").hidden = true;
      $("img_j_kv").textContent = t("img.waiting_gpu");
      $("img_cancel").hidden = true;
      $("img_j_err").innerHTML = "";
    } else if (recentErr) {
      $("img_j_title").textContent = recentErr.prompt.slice(0, 60);
      $("img_j_tag").innerHTML = `<span class="tag error">${t("job.s_error")}</span>`;
      $("img_j_prog").hidden = true;
      $("img_j_kv").textContent = `${recentErr.w}×${recentErr.h} · ${fmt(recentErr.wall_s, 0)} s`;
      $("img_cancel").hidden = true;
      $("img_j_err").innerHTML = jobErrHtml(recentErr);
    }
    $("img_cancel_all").hidden = !queued.length;
    const qbox = $("img_j_q");
    const order = queued.slice().reverse();
    const qsig = JSON.stringify(order.map(j => [j.id, j.model, j.w, j.h, j.count, j.prompt]));
    if (qbox.dataset.sig !== qsig) {
      qbox.dataset.sig = qsig;
      qbox.innerHTML = order.map((j, k) => `<div class="qrow" data-id="${j.id}"><b>${k + 1}</b><div class="qtx"><span><span class="tag qmode">${esc(j.model)}</span> ${esc(j.prompt.slice(0, 70))}</span><small>${j.w}×${j.h} · ${j.count}×</small></div>
        <button class="btn sm ghost" data-a="del" title="${esc(t("q.remove"))}">✕</button></div>`).join("");
      qbox.querySelectorAll(".qrow button").forEach(b => b.onclick = async () => {
        try { await post("/api/images/cancel", { id: b.closest(".qrow").dataset.id }); clearTimeout(timer); poll(); }
        catch (e) { toast(e.message, true); }
      });
    }
  }

  async function loadLib() {
    try {
      const j = await get("/api/images/library");
      cats = j.categories || [];
      lib = j.items || [];
      libRev = j.rev;
      renderCategories();
      renderRefs();
      renderFsSources();
      renderGallery();
      renderBulkBar();
      if (typeof MediaLib !== "undefined") MediaLib.render();
      App.libsChanged();
      if (typeof Lineage !== "undefined") Lineage.invalidate();
    } catch (e) { }
  }

  async function poll() {
    try {
      st = await get("/api/images/state");
      for (const j of st.jobs) {
        const was = prevStatus[j.id];
        if (was && was !== "ok" && j.status === "ok") toast(t("img.batch_done", { n: (j.items || []).length }));
        else if (was && was !== "error" && j.status === "error") {
          const msg = I18N.msg({ key: j.error_key, params: j.error_params, error: j.error });
          toast(msg, true, j.hint_key ? I18N.msg({ key: j.hint_key, params: {}, error: "" }) : "");
        }
        prevStatus[j.id] = j.status;
      }
      if (st.lib_rev !== libRev) loadLib();
      renderJobBox();
    } catch (e) { }
    clearTimeout(timer);
    timer = setTimeout(poll, st && (st.running || st.queued) ? 700 : 3000);
  }

  async function go() {
    const prompt = $("img_prompt").value.trim();
    if (!prompt) {
      toast(t("c.need_prompt"), true);
      const p = $("img_prompt");
      if (p) { p.focus(); p.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
      return;
    }
    const fsOn = $("img_fs_on").checked;
    if (fsOn && !fsSourceIds.length) { toast(t("err.faceswap_no_source"), true); return; }
    const payload = {
      prompt,
      model: $("img_model").value || "klein-4b",
      diffusion_model: ($("img_dm") ? $("img_dm").value : ""),
      text_encoder: ($("img_te") ? $("img_te").value : ""),
      vae: ($("img_vae") ? $("img_vae").value : ""),
      width: +$("img_width").value || 960,
      height: +$("img_height").value || 544,
      count: +$("img_count").value || 2,
      steps: +$("img_steps").value || 4,
      guidance: num("img_guidance", 3.5),
      seed: num("img_seed", 42),
      seed_random: $("img_seed_random").checked,
      sigmas: ($("img_sigmas") ? $("img_sigmas").value.trim() : ""),
      lora1: ($("img_lora1") ? $("img_lora1").value : ""),
      lora1_strength: num("img_lora1_str", 1),
      lora2: ($("img_lora2") ? $("img_lora2").value : ""),
      lora2_strength: num("img_lora2_str", 1),
      ref_ids: [...refIds],
      pose: posePanel ? posePanel.get() : null,
      faceswap: {
        enabled: fsOn,
        source_ids: [...fsSourceIds],
        faces_index: $("img_fs_idx").value || "0",
        face_order: $("img_fs_order") ? $("img_fs_order").value : "largest",
        model_name: $("img_fs_model") ? $("img_fs_model").value : "inswapper_128.onnx",
        face_restorer: $("img_fs_restorer") ? $("img_fs_restorer").value : "GFPGAN",
        restore_visibility: +$("img_fs_rest").value / 100,
        codeformer_weight: $("img_fs_cfw") ? parseFloat($("img_fs_cfw").value) : 0.5,
        upscaler: $("img_fs_upscaler") ? $("img_fs_upscaler").value : "None",
        upscale_scale: $("img_fs_ups") ? parseFloat($("img_fs_ups").value) : 1.0,
        upscale_visibility: $("img_fs_upv") ? (+$("img_fs_upv").value / 100) : 0.5,
        color_match: $("img_fs_color").checked,
        keep_original: $("img_fs_keep_orig").checked,
        swap_in_source: $("img_fs_swap_src") ? $("img_fs_swap_src").checked : false,
        swap_in_generated: $("img_fs_swap_gen") ? $("img_fs_swap_gen").checked : true,
      },
    };
    try {
      const wasBusy = !!(st && (st.running || st.queued));
      await post("/api/images/submit", payload);
      Layout.wide(false);                 // the job box and the gallery live in the center
      clearTimeout(timer);
      await poll();
      if (wasBusy || (st && st.queued > 0)) toast(t("img.queued_toast", { n: (st && st.queued) || 1 }));
      $("img_jobbox")?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    } catch (e) {
      toast(e.message, true, e.hint || "");
    }
  }

  async function init() {
    try { opts = await get("/api/images/options"); } catch (e) { opts = { available: false, models: [], defaults: {}, faceswap: {} }; }
    const d = { ...(opts.defaults || {}), ...loadDraft() };
    if (d.prompt) $("img_prompt").value = d.prompt;
    if (d.aspect && [...$("img_aspect").options].some(o => o.value === d.aspect)) $("img_aspect").value = d.aspect;
    $("img_width").value = d.width || 960; $("img_height").value = d.height || 544;
    $("img_count").value = d.count || 2; $("img_steps").value = d.steps || 4;
    $("img_guidance").value = d.guidance ?? 3.5; $("img_seed").value = d.seed ?? 42;
    $("img_seed_random").checked = d.seed_random !== false;
    if ($("img_sigmas") && d.sigmas) $("img_sigmas").value = d.sigmas;
    if (Array.isArray(d.refIds)) refIds = d.refIds;
    if (Array.isArray(d.fsSourceIds)) fsSourceIds = d.fsSourceIds;
    posePanel = PosePanel.create({ mount: $("img_pose"), video: false, setSize: (w, h) => { $("img_width").value = w; $("img_height").value = h; syncInfo(); renderAdvChips(); saveDraft(); }, available: () => opts && opts.pose, onChange: saveDraft,
      target: () => ({ W: +$("img_width").value || 960, H: +$("img_height").value || 544, seconds: 0, fps: 24 }) });
    posePanel.set(d.pose);
    window.addEventListener("vs:lang", () => { renderCategories(); renderRefs(); renderGallery(); renderModels(); renderFsSources(); renderBulkBar(); renderAdvChips(); syncInfo(); });
    renderModels();
    if (d.model && [...$("img_model").options].some(o => o.value === d.model && !o.disabled)) { $("img_model").value = d.model; updateModelHint(); }
    if (d.diffusion_model && $("img_dm") && [...$("img_dm").options].some(o => o.value === d.diffusion_model)) $("img_dm").value = d.diffusion_model;
    if (d.text_encoder && $("img_te") && [...$("img_te").options].some(o => o.value === d.text_encoder)) $("img_te").value = d.text_encoder;
    if (d.vae && $("img_vae") && [...$("img_vae").options].some(o => o.value === d.vae)) $("img_vae").value = d.vae;
    if (d.lora1 && $("img_lora1") && [...$("img_lora1").options].some(o => o.value === d.lora1)) $("img_lora1").value = d.lora1;
    if (d.lora2 && $("img_lora2") && [...$("img_lora2").options].some(o => o.value === d.lora2)) $("img_lora2").value = d.lora2;
    if (d.lora1_strength != null && $("img_lora1_str")) $("img_lora1_str").value = d.lora1_strength;
    if (d.lora2_strength != null && $("img_lora2_str")) $("img_lora2_str").value = d.lora2_strength;
    if (d.fs_on != null && $("img_fs_on")) $("img_fs_on").checked = !!d.fs_on;
    if (d.fs_idx != null && $("img_fs_idx")) $("img_fs_idx").value = d.fs_idx;
    if (d.fs_order && $("img_fs_order")) $("img_fs_order").value = d.fs_order;
    if (d.fs_rest != null && $("img_fs_rest")) { $("img_fs_rest").value = d.fs_rest; $("img_fs_rest_v").textContent = d.fs_rest; }
    if (d.fs_cfw != null && $("img_fs_cfw")) { $("img_fs_cfw").value = d.fs_cfw; $("img_fs_cfw_v").textContent = d.fs_cfw; }
    if (d.fs_ups != null && $("img_fs_ups")) { $("img_fs_ups").value = d.fs_ups; $("img_fs_ups_v").textContent = d.fs_ups; }
    if (d.fs_upv != null && $("img_fs_upv")) { $("img_fs_upv").value = d.fs_upv; $("img_fs_upv_v").textContent = d.fs_upv; }
    if (d.fs_color != null && $("img_fs_color")) $("img_fs_color").checked = !!d.fs_color;
    if (d.fs_keep_orig != null && $("img_fs_keep_orig")) $("img_fs_keep_orig").checked = !!d.fs_keep_orig;
    if (d.fs_swap_src != null && $("img_fs_swap_src")) $("img_fs_swap_src").checked = !!d.fs_swap_src;
    if (d.fs_swap_gen != null && $("img_fs_swap_gen")) $("img_fs_swap_gen").checked = !!d.fs_swap_gen;
    if ($("img_pcopy")) $("img_pcopy").onclick = () => { const v = $("img_prompt").value; if (v) navigator.clipboard.writeText(v).then(() => toast(t("common.copied")), () => toast(t("common.copy_failed"), true)); };
    if ($("img_pclr")) $("img_pclr").onclick = () => { if ($("img_prompt").value) { $("img_prompt").value = ""; syncInfo(); saveDraft(); $("img_prompt").focus(); } };
    document.querySelectorAll("#tab-images .cpanel input, #tab-images .cpanel select, #tab-images .cpanel textarea").forEach(el => {
      el.addEventListener("input", saveDraft);
      el.addEventListener("change", saveDraft);
    });
    $("img_model").onchange = updateModelHint;
    $("img_aspect").onchange = () => refreshAdvisor().then(() => {
      if (advData && advData.recommended) {
        $("img_width").value = advData.recommended.width; $("img_height").value = advData.recommended.height;
        syncInfo(); renderAdvChips();
      }
    });
    $("img_swap").onclick = () => {
      const w = $("img_width").value; $("img_width").value = $("img_height").value; $("img_height").value = w;
      const [a, b] = $("img_aspect").value.split(":"), inv = b + ":" + a;
      if ([...$("img_aspect").options].some(o => o.value === inv)) $("img_aspect").value = inv;
      syncInfo(); refreshAdvisor();
    };
    $("img_dice").onclick = () => { $("img_seed").value = Math.floor(Math.random() * 4294967296); $("img_seed_random").checked = false; };
    for (const id of ["img_prompt", "img_width", "img_height", "img_count"]) {
      $(id).addEventListener("input", () => { syncInfo(); renderAdvChips(); });
    }
    $("img_ref_clear_all").onclick = () => { refIds = []; renderRefs(); renderGallery(); };
    $("img_q").oninput = e => { query = e.target.value; renderGallery(); };
    $("img_src_chips").querySelectorAll(".chip").forEach(ch => ch.onclick = () => {
      activeSrc = ch.dataset.s;
      $("img_src_chips").querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x === ch));
      renderGallery();
    });
    $("img_upload_btn").onclick = () => $("img_upload_file").click();
    $("img_upload_file").onchange = e => { uploadFiles(e.target.files); e.target.value = ""; };
    const center = $("img_center");
    center.ondragenter = e => { e.preventDefault(); center.classList.add("dragover"); };
    center.ondragover = e => { e.preventDefault(); center.classList.add("dragover"); };
    center.ondragleave = e => { if (!center.contains(e.relatedTarget)) center.classList.remove("dragover"); };
    center.ondrop = e => { e.preventDefault(); center.classList.remove("dragover"); uploadFiles(e.dataTransfer.files); };
    document.addEventListener("keydown", e => {
      const open = [...document.querySelectorAll(".modal:not([hidden])")];
      const top = open[open.length - 1];
      if (top && top.id === "m_img_detail") {
        if (document.querySelector(".imd-zoom") || e.ctrlKey || e.metaKey || e.altKey) return;
        const tg = e.target;
        if (tg && (tg.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(tg.tagName))) return;
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          const list = filteredItems();
          const cur = (top.dataset.item || "").replace(/^image:/, "");
          const idx = list.findIndex(x => x.id === cur);
          if (idx >= 0 && list.length > 1) {
            e.preventDefault();
            const next = list[(idx + (e.key === "ArrowRight" ? 1 : -1) + list.length) % list.length];
            if (next) openDetail(next.id);
          }
        }
        return;
      }
      if ($("tab-images").hidden || open.length) return;
      if (e.key === "Escape" && bulkMode) { e.preventDefault(); bulkMode = false; bulkIds.clear(); renderBulkBar(); renderGallery(); return; }
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); go(); }
    });
    document.addEventListener("paste", e => {
      if ($("tab-images").hidden) return;
      const files = [...(e.clipboardData?.items || [])].filter(it => it.kind === "file" && it.type.startsWith("image/")).map(it => it.getAsFile()).filter(Boolean);
      if (files.length) { e.preventDefault(); uploadFiles(files); }
    });
    $("img_bulk_toggle").onclick = () => { bulkMode = !bulkMode; bulkIds.clear(); renderBulkBar(); renderGallery(); };
    $("img_bulk_cancel").onclick = () => { bulkMode = false; bulkIds.clear(); renderBulkBar(); renderGallery(); };
    $("img_bulk_move").onclick = async () => {
      if (!bulkIds.size) return;
      await post("/api/images/bulk", { ids: [...bulkIds], category: $("img_bulk_cat").value });
      bulkMode = false; bulkIds.clear(); await loadLib();
    };
    $("img_bulk_del").onclick = async () => {
      if (!bulkIds.size || !(await App.confirm(t("img.confirm_bulk_delete", { n: bulkIds.size }) + await Lineage.usedNote([...bulkIds].map(i => "image:" + i)), t("detail.remove"), t("detail.remove")))) return;
      await post("/api/images/bulk", { action: "delete", ids: [...bulkIds] });
      bulkMode = false; bulkIds.clear(); await loadLib();
    };
    $("img_fs_rest").oninput = e => $("img_fs_rest_v").textContent = e.target.value;
    if ($("img_fs_cfw")) $("img_fs_cfw").oninput = e => $("img_fs_cfw_v").textContent = e.target.value;
    if ($("img_fs_ups")) $("img_fs_ups").oninput = e => $("img_fs_ups_v").textContent = e.target.value;
    if ($("img_fs_upv")) $("img_fs_upv").oninput = e => $("img_fs_upv_v").textContent = e.target.value;
    if ($("img_fs_restorer")) $("img_fs_restorer").onchange = () => {
      if ($("img_fs_cf_wrap")) $("img_fs_cf_wrap").hidden = $("img_fs_restorer").value !== "CodeFormer";
    };
    $("img_fs_pick").onclick = () => openPicker({
      title: t("fs.pick_source"),
      multi: true,
      max: 4,
      defaultCategory: "characters",
      selected: fsSourceIds,
      onPick: ids => { fsSourceIds = ids; renderFsSources(); },
    });
    $("img_go").onclick = go;
    syncInfo();
    loadLib();
    refreshAdvisor();
    poll();
  }

  return {
    init,
    activate: () => { refreshAdvisor(); loadLib(); poll(); },
    checkRev: r => { if (r != null && r !== libRev) loadLib(); },
    openPicker,
    reloadLib: loadLib,
    getLib: () => lib,
    getCats: () => cats,
    catName,
    openDetail,
    reveal,
    libThumbUrl,
    libImgUrl,
    uploadFiles,
  };
})();
