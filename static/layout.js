/* Resizable / collapsible side panels (left = navigation + library, right = create panel).
   Widths live in the CSS variables --lw / --rw on <html>; the layout grids read them. State is per browser (localStorage). */
const Layout = (() => {
  const MIN_CENTER = 340;
  const S = {
    l: { v: "--lw", def: 272, min: 180, max: 560, w: 272, c: false, key: "vs_panel_l" },
    r: { v: "--rw", def: 430, min: 320, max: 760, w: 430, c: false, key: "vs_panel_r" },
  };
  const root = document.documentElement, $ = id => document.getElementById(id);
  const other = k => S[k === "l" ? "r" : "l"];
  const shown = k => (S[k].c ? 0 : S[k].w);

  function load() {
    for (const k in S) {
      try { const v = JSON.parse(localStorage.getItem(S[k].key) || "null"); if (v) { S[k].w = +v.w || S[k].def; S[k].c = !!v.c; } } catch (e) { }
    }
  }
  const save = k => { try { localStorage.setItem(S[k].key, JSON.stringify({ w: S[k].w, c: S[k].c })); } catch (e) { } };
  // the center column must keep a usable width: cap the dragged side by what the window leaves over
  const cap = k => Math.max(S[k].min, Math.min(S[k].max, window.innerWidth - shown(k === "l" ? "r" : "l") - MIN_CENTER));
  function apply() {
    for (const k in S) {
      const o = S[k];
      const eff = Math.max(o.min, Math.min(cap(k), o.w));
      root.style.setProperty(o.v, (o.c ? 0 : eff) + "px");
      root.classList.toggle(k + "c", o.c);
      const ids = k === "r" ? [["rz_r", "rzb_r"], ["rz_r_img", "rzb_r_img"]] : [["rz_l", "rzb_l"]];
      for (const [rzId, bId] of ids) {
        const rz = $(rzId), b = $(bId);
        if (!rz || !b) continue;
        rz.classList.toggle("col", o.c);
        b.textContent = (k === "l") === o.c ? "›" : "‹";      // arrow points where the panel will move
      }
    }
  }
  function toggle(k) {
    S[k].c = !S[k].c; save(k);
    root.classList.add("anim"); apply();
    setTimeout(() => root.classList.remove("anim"), 260);
  }
  function wire(k, rzId, bId) {
    const rz = $(rzId || ("rz_" + k)), b = $(bId || ("rzb_" + k));
    if (!rz || !b) return;
    b.onclick = e => { e.stopPropagation(); toggle(k); };
    rz.ondblclick = e => { if (e.target === b) return; S[k].w = S[k].def; S[k].c = false; save(k); apply(); };
    rz.onpointerdown = e => {
      if (e.target === b || e.button) return;
      e.preventDefault(); rz.setPointerCapture(e.pointerId); rz.classList.add("drag"); document.body.classList.add("resizing");
      const area = rz.parentElement.getBoundingClientRect();
      const move = ev => {
        const w = k === "l" ? ev.clientX - area.left : area.right - ev.clientX;
        if (w < S[k].min * 0.6) { if (!S[k].c) { S[k].c = true; apply(); } return; }     // dragged (almost) shut -> collapse
        S[k].c = false; S[k].w = w; apply();
      };
      const up = () => {
        rz.classList.remove("drag"); document.body.classList.remove("resizing");
        rz.removeEventListener("pointermove", move); rz.removeEventListener("pointerup", up); rz.removeEventListener("pointercancel", up);
        save(k);
      };
      rz.addEventListener("pointermove", move); rz.addEventListener("pointerup", up); rz.addEventListener("pointercancel", up);
    };
  }
  function init() { load(); wire("l", "rz_l", "rzb_l"); wire("r", "rz_r", "rzb_r"); wire("r", "rz_r_img", "rzb_r_img"); apply(); window.addEventListener("resize", apply); }
  return { init, toggle };
})();
