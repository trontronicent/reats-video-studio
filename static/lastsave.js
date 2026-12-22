/* The last save of a closing window. A beacon carries at most 64 KB, so what does not fit waits in this browser and is
   handed to the studio when the draft or project is opened again. Every save names its window and a running number
   (`by`): the studio then knows a window's own follow-up save from one that overwrites somebody else's work. */
const LastSave = (() => {
  const id = Math.random().toString(36).slice(2, 12), key = name => "rescue_" + name;      // (not vs_: never mirrored)
  let seq = 0;
  const by = () => [id, ++seq];

  /** keep a save that could not be sent; false when the browser has no room for it */
  function keep(name, body) {
    try { localStorage.setItem(key(name), JSON.stringify({ ...body, by: by() })); return true; } catch (e) { return false; }
  }
  function forget(name) { try { localStorage.removeItem(key(name)); } catch (e) { } }

  /** in beforeunload: send, else keep, else let the browser ask whether to leave */
  function leave(ev, name, url, body) {
    try { if (navigator.sendBeacon(url, new Blob([JSON.stringify({ ...body, by: by() })], { type: "application/json" }))) return; } catch (e) { }
    if (keep(name, body)) return;
    ev.preventDefault(); ev.returnValue = "";
  }

  /** hand a kept save to the studio; its answer, or null when there was none (or the studio is away: it stays kept) */
  async function restore(name, url) {
    let body = null;
    try { body = localStorage.getItem(key(name)); } catch (e) { }
    if (!body) return null;
    try {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body });
      if (!r.ok) return null;
      const j = await r.json();
      forget(name);
      return j;
    } catch (e) { return null; }
  }
  return { by, keep, forget, leave, restore };
})();
