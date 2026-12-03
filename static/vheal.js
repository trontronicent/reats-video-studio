/* Keeps <video> players alive. A browser may leave a video empty after a stay in another tab (loading is deferred there,
   decoders are given up) or after a failed load, and nothing retries on its own. Retried: errors, videos that are on screen
   and still have nothing after a while, and paused pictures when the page comes back. Never starts a paused video. */
const VHeal = (() => {
  const MAX = 2, tries = new WeakMap(), busy = new WeakMap();     // video -> {src, n} / time of the last progress event
  const src = v => v.getAttribute("src");
  const shown = v => v.isConnected && v.getClientRects().length > 0;
  const broken = v => !!v.error || v.networkState === 3;
  const stalled = v => v.readyState === 0 && performance.now() - (busy.get(v) || 0) > 4000;     // a slow download is left alone

  function reload(v) {
    if (!src(v) || !shown(v) || document.hidden) return;
    let t = tries.get(v);
    if (!t || t.src !== src(v)) tries.set(v, t = { src: src(v), n: 0 });
    if (t.n >= MAX) return;                                       // a file that is gone must not be asked for forever
    t.n++;
    const at = v.currentTime, run = v.autoplay || !v.paused;
    v.load();
    v.addEventListener("loadedmetadata", () => {
      if (at > 0) try { v.currentTime = at; } catch { }
      if (run) v.play().catch(() => { });
    }, { once: true });
  }
  /** look at every video on screen; back = the page was away, so paused pictures are painted again */
  function check(back) {
    if (document.hidden) return;
    document.querySelectorAll("video[src]").forEach(v => {
      if (!shown(v)) return;
      if (back) tries.delete(v);
      if (broken(v)) reload(v);
      else if (v.readyState === 0) { const was = src(v); setTimeout(() => { if (src(v) === was && stalled(v)) reload(v); }, 1500); }
      else if (back && v.paused && !v.ended && !v.seeking && !v.classList.contains("vstandby")) v.currentTime = v.currentTime;
    });
    if (typeof EdPlayer !== "undefined") EdPlayer.revive(back);
  }
  const isVideo = e => e.target instanceof HTMLVideoElement;
  document.addEventListener("progress", e => { if (isVideo(e)) busy.set(e.target, performance.now()); }, true);
  document.addEventListener("error", e => { if (isVideo(e)) { const v = e.target; setTimeout(() => { if (v.error) reload(v); }, 800); } }, true);
  document.addEventListener("loadstart", e => {
    if (!isVideo(e)) return;
    const v = e.target, was = src(v);
    setTimeout(() => { if (was && src(v) === was && stalled(v)) reload(v); }, 5000);
  }, true);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) check(true); });
  window.addEventListener("pageshow", e => { if (e.persisted) check(true); });

  return { check };
})();
