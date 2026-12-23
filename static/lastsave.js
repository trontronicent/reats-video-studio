/* The last save of a closing window. A beacon carries at most 64 KB, so what does not fit waits in this browser and is
   handed to the studio when the draft or project is opened again. Every save names its window and a running number
   (`by`): the studio then knows a window's own follow-up save from one that overwrites somebody else's work. */
const LastSave = (() => {
  const id = Math.random().toString(36).slice(2, 12), key = name => "rescue_" + name;      // (not vs_: never mirrored)
  let seq = 0;
  const by = () => [id, ++seq];

  /** keep a save that could not be sent; false when the browser has no room for it */
  function keep(name, body, as) {
    try { localStorage.setItem(key(name), JSON.stringify({ ...body, by: as || by(), t: Date.now() })); return true; } catch (e) { return false; }
  }
  function forget(name) { try { localStorage.removeItem(key(name)); } catch (e) { } }

  /** the kept save itself, or null */
  function peek(name) { try { return JSON.parse(localStorage.getItem(key(name))); } catch (e) { return null; } }

  /* Every window keeps its own copy (project~window, draft~window), so two windows never replace each other's work. */
  const mine = pid => pid + "~" + id;
  /** forget a kept save that was handed over: `body` as read then. Its window may still be open and have kept newer work since */
  function done(name, body) { const now = peek(name); if (!now || String(now.by) === String(body && body.by)) forget(name); }
  /** names of the kept saves of a project, or of all projects without `pid`; oldest first */
  function names(pid) {
    const out = [];
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const m = /^rescue_((p_[0-9a-f]{12})(?:~\w+)?)$/.exec(localStorage.key(i));
        const body = m && (!pid || m[2] === pid) ? peek(m[1]) : null;
        const p = body && body.project;
        if (p && p.settings && Array.isArray(p.tracks) && Array.isArray(p.clips)) out.push([body.t || 0, m[1]]);
      }
    } catch (e) { }
    return out.sort((a, b) => a[0] - b[0]).map(x => x[1]);
  }

  /** in beforeunload: send and keep; when neither works let the browser ask whether to leave. A beacon counts as sent even
      when the studio is gone, so the same save (same `by`) is kept too: the studio knows when it has it already.
      `works`: the last save went through */
  function leave(ev, name, url, body, works) {
    const as = by(), kept = keep(name, body, as);
    try { if (works && navigator.sendBeacon(url, new Blob([JSON.stringify({ ...body, by: as })], { type: "application/json" }))) return; } catch (e) { }
    if (kept) return;
    ev.preventDefault(); ev.returnValue = "";
  }

  /** one window at a time, or two that open together would both hand over the same work */
  const alone = fn => (navigator.locks ? navigator.locks.request("studio_handover", fn) : fn());

  /** hand the kept drafts of all closed windows to the studio, the newest first: it becomes the draft, the studio puts the
      others into the history. When the studio is away they stay kept */
  const restore = (name, url) => alone(async () => {
    const all = [];
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i).slice(7);
        if (localStorage.key(i).startsWith("rescue_") && (k === name || k.startsWith(name + "~"))) all.push([(peek(k) || {}).t || 0, k]);
      }
    } catch (e) { }
    for (const [, k] of all.sort((a, b) => b[0] - a[0])) {
      try {
        const kept = peek(k);
        const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: localStorage.getItem(key(k)) });
        if (!r.ok) continue;
        await r.json(); done(k, kept);
      } catch (e) { return; }
    }
  });
  return { by, keep, peek, mine, names, forget, done, leave, restore, alone };
})();
