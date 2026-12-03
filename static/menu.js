/* One context menu for the whole studio: submenus, keyboard control, stays inside the window.
   Menu.open(x, y, items, {title}) - items: "-" or {label, icon, kbd, danger, checked, disabled, why, run, items: [...]}.
   Menu.bind(el, event => items|null) wires right-click (and the keyboard menu key) on an element or its descendants. */
const Menu = (() => {
  let stack = [], opener = null, hoverT = 0;      // stack of open panels, deepest last
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const isOpen = () => stack.length > 0;

  /** drop leading / trailing / doubled separators and empty entries */
  function tidy(items) {
    const out = [];
    for (const it of (items || []).filter(Boolean)) {
      if (it === "-" && (!out.length || out[out.length - 1] === "-")) continue;
      out.push(it);
    }
    if (out[out.length - 1] === "-") out.pop();
    return out;
  }

  function panel(items, title) {
    const el = document.createElement("div");
    el.className = "ctx"; el.setAttribute("role", "menu"); el.tabIndex = -1;
    el.innerHTML = (title ? `<div class="ctx-title">${esc(title)}</div>` : "") + items.map((it, i) => it === "-" ? `<hr>`
      : it.head ? `<div class="ctx-head">${esc(it.head)}</div>`
        : `<button type="button" role="menuitem" class="ctx-i${it.danger ? " danger" : ""}" data-i="${i}" ${it.disabled ? `aria-disabled="true"` : ""}${it.items ? ` aria-haspopup="true"` : ""} title="${esc(it.disabled ? it.why || "" : it.title || "")}">
          <span class="ctx-ic">${it.checked ? "✓" : String(it.icon || "").startsWith("svg:") ? Icon(it.icon.slice(4)) : esc(it.icon || "")}</span><span class="ctx-l">${esc(it.label)}</span>${it.kbd ? `<kbd>${esc(it.kbd)}</kbd>` : ""}<span class="ctx-sub">${it.items ? "›" : ""}</span></button>`).join("");
    el.addEventListener("contextmenu", e => e.preventDefault());
    el.querySelectorAll(".ctx-i").forEach(b => {
      const it = items[+b.dataset.i];
      b.onpointerenter = () => {
        b.focus({ preventScroll: true });
        clearTimeout(hoverT);
        hoverT = setTimeout(() => { closeBelow(el); if (it.items && !it.disabled) openSub(el, b, it, false); }, 140);
      };
      b.onclick = e => { e.stopPropagation(); choose(el, b, it, false); };
    });
    el._items = items;
    return el;
  }

  function choose(el, b, it, byKey) {
    if (it.disabled) return;
    if (it.items) { clearTimeout(hoverT); closeBelow(el); openSub(el, b, it, byKey); return; }
    close();
    if (it.run) it.run();
  }

  function place(el, x, y, flipX) {
    document.body.appendChild(el);
    const w = el.offsetWidth, h = el.offsetHeight, W = window.innerWidth, H = window.innerHeight, pad = 8;
    if (x + w > W - pad) x = flipX != null ? flipX - w : x - w;
    if (y + h > H - pad) y = H - pad - h;
    el.style.left = Math.max(pad, x) + "px"; el.style.top = Math.max(pad, y) + "px";
  }

  function openSub(parent, b, it, focusFirst) {
    const items = tidy(typeof it.items === "function" ? it.items() : it.items);
    if (!items.length) return;
    const el = panel(items);
    el._from = b; b.classList.add("open");
    stack.push(el);
    const r = b.getBoundingClientRect();
    place(el, r.right + 2, r.top - 5, r.left - 2);
    if (focusFirst) move(el, 0, 1);
  }

  function closeBelow(el) {
    while (stack.length && stack[stack.length - 1] !== el) {
      const x = stack.pop(); if (x._from) x._from.classList.remove("open"); x.remove();
    }
  }
  function close() {
    if (!stack.length) return;
    clearTimeout(hoverT);
    for (const x of stack) x.remove();
    stack = [];
    if (opener && opener.isConnected && opener.focus) opener.focus({ preventScroll: true });
    opener = null;
  }

  function open(x, y, items, o) {
    close();
    items = tidy(items);
    if (!items.length) return false;
    opener = document.activeElement;
    const el = panel(items, o && o.title);
    stack.push(el);
    place(el, x, y);
    el.focus({ preventScroll: true });
    return true;
  }

  const buttons = el => [...el.querySelectorAll(":scope > .ctx-i")];
  /** focus the entry `step` away from index `from` (disabled entries stay reachable so their reason can be read) */
  function move(el, from, step) {
    const bs = buttons(el);
    if (!bs.length) return;
    let i = from;
    if (i < 0) i = step > 0 ? 0 : bs.length - 1;
    bs[(i + bs.length) % bs.length].focus({ preventScroll: true });
  }

  function onKey(e) {
    if (!isOpen()) return;
    const el = stack[stack.length - 1], bs = buttons(el), i = bs.indexOf(document.activeElement);
    const it = i >= 0 ? el._items[+bs[i].dataset.i] : null;
    const k = e.key;
    if (k === "Escape") close();
    else if (k === "ArrowDown") move(el, i < 0 ? 0 : i + 1, 1);
    else if (k === "ArrowUp") move(el, i < 0 ? -1 : i - 1, -1);
    else if (k === "Home") move(el, 0, 1);
    else if (k === "End") move(el, -1, -1);
    else if (k === "ArrowRight") { if (it && it.items && !it.disabled) choose(el, bs[i], it, true); }
    else if (k === "ArrowLeft") { if (stack.length > 1) { const from = el._from; closeBelow(stack[stack.length - 2]); from.focus(); } }
    else if (k === "Enter" || k === " ") { if (it) choose(el, bs[i], it, true); }
    else if (k === "Tab") close();
    e.preventDefault(); e.stopImmediatePropagation();          // nothing behind the menu reacts to keys while it is open
  }

  const inside = t => stack.some(x => x.contains(t));
  window.addEventListener("keydown", onKey, true);
  window.addEventListener("pointerdown", e => { if (isOpen() && !inside(e.target)) close(); }, true);
  window.addEventListener("wheel", e => { if (isOpen() && !inside(e.target)) close(); }, { capture: true, passive: true });
  window.addEventListener("resize", close);
  window.addEventListener("blur", close);

  /** native menus stay where text is edited, and with Shift held (browser menu on demand) */
  const wantsNative = e => e.shiftKey && e.button === 2 || !!(e.target.closest && e.target.closest("input:not([type=checkbox]):not([type=range]), textarea, [contenteditable=true]"));

  function bind(el, build, o) {
    el.addEventListener("contextmenu", e => {
      if (wantsNative(e)) return;
      const r = build(e);
      if (!r) return;
      const items = Array.isArray(r) ? r : r.items;
      if (!tidy(items).length) return;
      e.preventDefault(); e.stopPropagation();
      let x = e.clientX, y = e.clientY;
      if (!x && !y) { const b = e.target.getBoundingClientRect(); x = b.left + 16; y = b.top + 16; }      // keyboard menu key
      open(x, y, items, { title: r.title || (o && o.title) });
    });
  }
  /** open below a button (for "…" and "▾" triggers) */
  function at(button, items, o) {
    const r = button.getBoundingClientRect();
    open(r.left, r.bottom + 4, items, o);
    if (stack[0]) move(stack[0], 0, 1);
  }

  return { open, close, bind, at, isOpen, tidy };
})();
