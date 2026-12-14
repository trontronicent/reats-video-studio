// Checks that run inside the page (passed to page.evaluate). Each returns a list of findings; empty means fine.
// They are the scans of the manual UI pass of 2026-12-13, made repeatable.

/** raw i18n keys ("detail.recent") in visible text, titles and placeholders below `sel` */
export function rawKeys(sel) {
  const root = document.querySelector(sel);
  if (!root) return ["root not found: " + sel];
  const KEY = /^[a-z][a-z0-9_]*\.[a-z0-9_]+(\.[a-z0-9_]+)*$/;
  const FILE = /\.(mp4|mp3|wav|flac|ogg|m4a|png|jpe?g|webp|gif|json|safetensors|gguf|py|env|bat|exe|ckpt|pth|onnx|bin|mov|zip|txt|md|log|yaml|sh)$/i;
  const isKey = s => KEY.test(s) && !FILE.test(s) && !/^v\d/.test(s);
  const seen = (el) => el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
  const hits = new Set();
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n; (n = w.nextNode());) {
    const el = n.parentElement;
    if (!el || el.closest("script,style,textarea,pre,code") || !seen(el)) continue;
    for (const part of n.textContent.split(/[\s·,:;()]+/)) if (isKey(part)) hits.add(part);
  }
  for (const el of root.querySelectorAll("[title],[placeholder],[aria-label]")) {
    if (!seen(el)) continue;
    for (const a of ["title", "placeholder", "aria-label"]) {
      const v = (el.getAttribute(a) || "").trim();
      if (isKey(v)) hits.add(`${a}="${v}"`);
    }
  }
  return [...hits];
}

/** the page scrolls sideways, or a control sticks out of the window (outside any scrolling container) */
export function overflow() {
  const out = [];
  const dx = document.documentElement.scrollWidth - window.innerWidth;
  if (dx > 1) out.push(`page scrolls sideways by ${dx}px`);
  const scrolls = el => {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX;
      if (o === "auto" || o === "scroll" || o === "hidden" || o === "clip") return true;
    }
    return false;
  };
  for (const el of document.querySelectorAll("button, select, input:not([type=hidden]), .chip")) {
    if (!el.getClientRects().length) continue;
    const r = el.getBoundingClientRect();
    if (r.width && r.right > window.innerWidth + 1 && !scrolls(el)) out.push(`${el.id || el.className || el.tagName} ends at ${Math.round(r.right)}px`);
  }
  return out.slice(0, 12);
}

/** visible buttons that show no text and have no title or aria-label (nothing for a tooltip or a screen reader) */
export function unlabeled(sel) {
  const root = document.querySelector(sel) || document.body;
  return [...root.querySelectorAll("button")]
    .filter(b => b.getClientRects().length && !b.textContent.trim() && !b.title && !b.getAttribute("aria-label") && !b.querySelector("[title]"))
    .map(b => b.id || b.className || b.outerHTML.slice(0, 80)).slice(0, 12);
}

/**
 * English texts left on a German page: visible texts that equal an English value whose German value differs.
 * Strings that are also German values somewhere (names, "Guidance", "Editor") are not counted.
 */
export function englishLeaks([sel, en, de]) {
  const root = document.querySelector(sel) || document.body;
  const deVals = new Set(Object.values(de).map(v => String(v).trim()));
  const enOnly = new Map();
  for (const [k, v] of Object.entries(en)) {
    const s = String(v).trim();
    if (s.length > 3 && !/[{<]/.test(s) && de[k] !== undefined && de[k] !== v && !deVals.has(s)) enOnly.set(s, k);
  }
  const hits = {};
  const seen = el => el && el.getClientRects().length > 0;
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n; (n = w.nextNode());) {
    const s = n.textContent.trim();
    if (enOnly.has(s) && seen(n.parentElement)) hits[s] = enOnly.get(s);
  }
  for (const el of root.querySelectorAll("[title],[placeholder]")) {
    if (!seen(el)) continue;
    for (const a of ["title", "placeholder"]) {
      const s = (el.getAttribute(a) || "").trim();
      if (enOnly.has(s)) hits[`${a}: ${s.slice(0, 60)}`] = enOnly.get(s);
    }
  }
  return Object.entries(hits).map(([s, k]) => `${k}: ${s}`);
}
