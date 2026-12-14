/* i18n: one JSON file per language in /static/i18n/<code>.json, list in languages.json.
   Add a language = add a file + one line in languages.json. English is the base: missing keys fall back to it, then to the key itself.
   Markup: data-i18n (text), data-i18n-ph (placeholder), data-i18n-title (title), data-i18n-html (trusted markup with <b>/<code>).
   Placeholders in texts: {name}. */
const I18N = (() => {
  let lang = "en", dict = {}, base = {}, langs = [{ code: "en", name: "English" }];
  // placeholders every text may use, filled from /api/platform: {launcher} is install.bat or install.sh
  const globals = { launcher: "install.bat" };
  const t = (k, p) => {
    let s = dict[k] ?? base[k];
    if (s == null) return k;
    const q = p ? { ...globals, ...p } : globals;
    return s.replace(/\{(\w+)\}/g, (m, n) => (n in q ? q[n] : m));
  };
  // Server messages arrive as {key, params, error}: translate when the key is known, otherwise show the English text.
  const msg = e => {
    if (!e) return "";
    const key = e.key || e.error_key, params = e.params || e.error_params || {};
    if (key && (key in dict || key in base)) return t(key, params);
    return e.text || e.error || e.message || String(e);
  };
  async function fetchJson(u) { const r = await fetch(u, { cache: "no-store" }); if (!r.ok) throw new Error(u); return r.json(); }
  async function loadDict(code) {
    if (!Object.keys(base).length) { try { base = await fetchJson("/static/i18n/en.json"); } catch (e) { } }
    if (code !== "en") { try { dict = await fetchJson("/static/i18n/" + code + ".json"); } catch (e) { dict = {}; } } else dict = base;
  }
  async function init() {
    try { langs = await fetchJson("/static/i18n/languages.json"); } catch (e) { }
    try { const pf = await fetchJson("/api/platform"); if (pf.launcher) globals.launcher = pf.launcher; } catch (e) { }
    let want = "en";
    try { want = localStorage.getItem("vs_lang") || "en"; } catch (e) { }
    try { const pr = await fetchJson("/api/prefs"); if (pr.lang) want = pr.lang; } catch (e) { }
    if (!langs.some(l => l.code === want)) want = "en";
    lang = want;
    await loadDict(lang);
    document.documentElement.lang = lang;
    apply(document);
  }
  function apply(root) {
    root.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = t(el.dataset.i18n); });
    root.querySelectorAll("[data-i18n-html]").forEach(el => { el.innerHTML = t(el.dataset.i18nHtml); });
    root.querySelectorAll("[data-i18n-ph]").forEach(el => { el.placeholder = t(el.dataset.i18nPh); });
    root.querySelectorAll("[data-i18n-title]").forEach(el => { el.title = t(el.dataset.i18nTitle); });
    tips(root);
  }

  // Tooltips for laypeople: every element with data-i18n="x" automatically gets the text "tip.x" when it exists.
  // Interactive elements (buttons, chips, toggles, inputs/labels, hints) get a native title directly;
  // only section headings & accordion summaries (H3, SUMMARY, .lbl) get a small "?" bubble.
  const INSIDE = new Set(["H3", "SUMMARY"]);
  const qm = key => `<span class="qm" tabindex="0" data-t="${t("tip." + key).replace(/"/g, "&quot;")}">?</span>`;
  // A title set from "tip.x" remembers its key, so that a language switch replaces it (titles set elsewhere stay).
  function tipTitle(el, k) {
    if (el.title && el.dataset.tipk !== k) return;
    el.title = t(k); el.dataset.tipk = k;
  }
  function tips(root) {
    root.querySelectorAll("[data-i18n]").forEach(el => {
      const k = "tip." + el.dataset.i18n, after = el.nextElementSibling;
      if (after && after.classList.contains("qm") && after.dataset.k && after.dataset.k !== k) after.remove();     // the element got another key
      if (!(k in dict) && !(k in base)) return;
      const txt = t(k);
      if (el.tagName === "BUTTON" || el.tagName === "OPTION" || el.tagName === "A" || el.classList.contains("chip")) {
        tipTitle(el, k);
        return;
      }
      const act = el.closest("button, a, .chip, .drop, .tg");
      if (act) { tipTitle(act, k); return; }
      if (el.classList.contains("hint") || el.tagName === "SMALL") { tipTitle(el, k); return; }
      const lbl = el.tagName === "LABEL" ? el : el.closest("label");
      if (lbl) {
        if (lbl.control && (!lbl.control.title || lbl.control.dataset.tipk === k)) tipTitle(lbl.control, k);
        else if (lbl.parentElement) lbl.parentElement.querySelectorAll(":scope > input, :scope > select, :scope > textarea").forEach(c => tipTitle(c, k));
        tipTitle(lbl, k);
        return;
      }
      const host = INSIDE.has(el.tagName) || el.classList.contains("lbl") ? el : el.parentElement;
      if (!host) return;
      const next = el.nextElementSibling;
      const old = host.querySelector(":scope > .qm[data-k='" + k + "']") || (next && next.dataset && next.dataset.k === k ? next : null);
      if (old) { old.dataset.t = txt; return; }
      const q = document.createElement("span");
      q.className = "qm"; q.tabIndex = 0; q.dataset.t = txt; q.dataset.k = k; q.textContent = "?";
      if (INSIDE.has(el.tagName) || el.classList.contains("lbl")) el.appendChild(q); else el.insertAdjacentElement("afterend", q);
    });
  }
  // one shared bubble, positioned next to the "?" and kept inside the window
  let bubble = null;
  function showTip(q) {
    if (!bubble) { bubble = document.createElement("div"); bubble.id = "tipbox"; document.body.appendChild(bubble); }
    bubble.textContent = q.dataset.t; bubble.style.display = "block";
    const r = q.getBoundingClientRect(), bw = bubble.offsetWidth, bh = bubble.offsetHeight;
    let x = Math.min(Math.max(8, r.left + r.width / 2 - bw / 2), window.innerWidth - bw - 8);
    let y = r.bottom + 8; if (y + bh > window.innerHeight - 8) y = Math.max(8, r.top - bh - 8);
    bubble.style.left = x + "px"; bubble.style.top = y + "px";
  }
  const hideTip = () => { if (bubble) bubble.style.display = "none"; };
  document.addEventListener("mouseover", e => { const q = e.target.closest && e.target.closest(".qm"); if (q) showTip(q); });
  document.addEventListener("mouseout", e => { if (e.target.closest && e.target.closest(".qm")) hideTip(); });
  document.addEventListener("focusin", e => { const q = e.target.closest && e.target.closest(".qm"); if (q) showTip(q); });
  document.addEventListener("focusout", hideTip);
  document.addEventListener("click", e => {          // a "?" inside a label/summary must not toggle its checkbox or section
    const q = e.target.closest && e.target.closest(".qm"); if (!q) return;
    e.preventDefault(); e.stopPropagation(); showTip(q);
  }, true);
  async function set(code) {
    if (!langs.some(l => l.code === code)) code = "en";
    lang = code;
    try { localStorage.setItem("vs_lang", code); } catch (e) { }
    try { await fetch("/api/prefs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lang: code }) }); } catch (e) { }
    await loadDict(code);
    document.documentElement.lang = lang;
    apply(document);
    window.dispatchEvent(new CustomEvent("vs:lang", { detail: { lang } }));
  }
  // Locale-aware number / date formatting (decimal comma in German, ...).
  const num = (v, d = 1) => (v == null || isNaN(v)) ? "-" : new Intl.NumberFormat(lang, { minimumFractionDigits: d, maximumFractionDigits: d }).format(v);
  const date = ts => new Date(ts * 1000).toLocaleString(lang);
  return { init, t, msg, apply, set, num, date, qm, langs: () => langs, lang: () => lang };
})();
const t = I18N.t;
