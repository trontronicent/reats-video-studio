/* GUI state that survives a restart: every vs_* layout value in localStorage (panel widths, open sections, last tab,
   editor toggles, ...) is mirrored to the studio (drafts/ui_state.json). A browser without them (another browser,
   another port, cleared data) takes the studio's copy before any other script reads localStorage, so this file loads
   first. The newer copy wins, by the time it was saved. Form contents are left out: they have their own drafts. */
const UiState = (() => {
  const SKIP = new Set(["vs_create_v2", "vs_images_v1", "vs_a2v_slot", "vs_a2v_pending", "vs_tester_v1", "vs_ui_ts"]);
  const TS = "vs_ui_ts", ACC = "vs_acc", MAX_VALUE = 20000;      // MAX_VALUE: drafts.UI_MAX_VALUE
  const mirrored = k => typeof k === "string" && /^vs_[a-z0-9_]{1,60}$/.test(k) && !SKIP.has(k);
  const P = Storage.prototype, rawSet = P.setItem, rawRemove = P.removeItem;
  let ls = null;
  try { ls = window.localStorage; } catch (e) { }
  let timer = null;

  function snapshot() {
    const values = {};
    for (let i = 0; i < ls.length; i++) {
      const k = ls.key(i);
      if (mirrored(k)) values[k] = ls.getItem(k);
    }
    return values;
  }
  function push(keepalive) {
    clearTimeout(timer); timer = null;
    const ts = Date.now();
    try { rawSet.call(ls, TS, String(ts)); } catch (e) { }
    fetch("/api/ui_state", { method: "POST", headers: { "Content-Type": "application/json" }, keepalive: !!keepalive,
      body: JSON.stringify({ ts, values: snapshot() }) })
      .then(r => { if (!r.ok) r.json().then(e => console.warn("ui state not saved:", e.error || r.status), () => console.warn("ui state not saved:", r.status)); })
      .catch(() => { });
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(push, 700); };

  // take the studio's copy when it is newer than this browser's (synchronous: later scripts read localStorage at load)
  function hydrate() {
    try {
      const x = new XMLHttpRequest();
      x.open("GET", "/api/ui_state", false);
      x.send();
      if (x.status !== 200) return;
      const d = JSON.parse(x.responseText), local = +ls.getItem(TS) || 0;
      if (!(d.ts > local)) {
        // this browser is newer, or the studio has nothing yet (first run with this feature): hand it over
        if (local > d.ts || (!d.ts && Object.keys(snapshot()).length)) setTimeout(push, 1500);
        return;
      }
      const vals = d.values || {};
      // the newer copy is complete: a value it lacks was removed there, so it goes here too. Except a value too long
      // for the studio to keep (drafts.UI_MAX_VALUE): it was never in the copy, so its absence says nothing
      for (const [k, v] of Object.entries(snapshot())) if (!(k in vals) && v.length <= MAX_VALUE) rawRemove.call(ls, k);
      for (const [k, v] of Object.entries(vals)) if (mirrored(k)) rawSet.call(ls, k, v);
      rawSet.call(ls, TS, String(d.ts));
    } catch (e) { }
  }
  function watch() {
    P.setItem = function (k, v) { rawSet.call(this, k, v); if (this === ls && mirrored(k)) schedule(); };
    P.removeItem = function (k) { rawRemove.call(this, k); if (this === ls && mirrored(k)) schedule(); };
    window.addEventListener("pagehide", () => { if (timer) push(true); });
  }

  /* open / closed sections: the static accordions of the page, by id or by tab + summary label */
  function accKey(d) {
    if (d.id) return d.id;
    const sum = d.querySelector(":scope > summary[data-i18n]"), tab = d.closest("section.tab");
    return sum && tab ? tab.id + ":" + sum.dataset.i18n : "";
  }
  const accRead = () => { try { return JSON.parse(ls.getItem(ACC) || "{}") || {}; } catch (e) { return {}; } };
  function accRestore() {
    const st = accRead();
    document.querySelectorAll("details.acc:not(.card)").forEach(d => {
      const k = accKey(d);
      if (k && k in st) d.open = !!st[k];
    });
  }
  function accWatch() {
    // toggle does not bubble, but a capturing listener on the document sees it
    document.addEventListener("toggle", e => {
      const d = e.target;
      if (!(d instanceof HTMLDetailsElement) || !d.matches("details.acc:not(.card)")) return;
      const k = accKey(d); if (!k) return;
      const st = accRead();
      if (st[k] === d.open) return;
      st[k] = d.open;
      try { ls.setItem(ACC, JSON.stringify(st)); } catch (e) { }
    }, true);
  }

  if (ls) {
    hydrate(); watch();
    const start = () => { accRestore(); accWatch(); };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  }
  return { push };
})();
