/* Do this page and the running studio belong together? After an update the page comes fresh from disk while the studio
   still runs the old Python, or the studio was restarted and the page is the old one. An old studio drops project
   fields it does not know, so the editor must not save then (Build.held) and keeps its work in this browser. */
const Build = (() => {
  const SETTLE = 60000;                                    // ms after loading this page
  let first = null, state = "unknown", nested = null;      // nested: a newer studio in a subfolder, unpacked too deep
  const HIDE = "vs_nested_hidden", nestedId = () => nested ? nested.name + " " + nested.version : "";
  const nestedHidden = () => { try { return localStorage.getItem(HIDE) === nestedId(); } catch (e) { return false; } };
  /** f: the first status this page saw, s: the newest one */
  function decide(f, s) {
    if (f.build !== s.build) return "reload";              // the studio was restarted with other files
    if (f.stale && !s.stale) return "reload";              // the files are back to what runs, this page is not
    if (!f.build || f.stale) return "restart";             // the page is newer than the studio (before 0.9.4: no build)
    return s.stale ? "update" : "ok";                      // files changed while both were running: they still fit
  }
  const held = () => state !== "ok" && state !== "update";
  function render() {
    const bar = document.getElementById("build_bar");
    if (!bar) return;
    const deep = state === "ok" && nested && !nestedHidden(), on = deep || (state !== "ok" && state !== "unknown");
    bar.hidden = !on; document.body.classList.toggle("has-build-bar", on);
    if (!on) return;
    const text = deep ? t("build.nested", { v: nested.version, name: nested.name }) : { restart: t("build.restart"), update: t("build.update"), reload: t("build.reload") }[state];
    document.getElementById("build_text").textContent = text;
    document.getElementById("build_reload").hidden = state !== "reload";
    document.getElementById("build_hide").hidden = !deep;
  }
  function see(s) {
    if (!first) first = { build: s.build, stale: !!s.stale };
    // replacing the files takes a moment: a page loaded in the middle of it may already be the new one
    else if (s.stale && first.build === s.build && performance.now() < SETTLE) first.stale = true;
    const now = decide(first, s), was = nestedId();
    nested = s.nested || null;
    if (now === state) { if (nestedId() !== was) render(); return; }
    state = now; render();
    window.dispatchEvent(new Event("vs:build"));
  }
  /** resolves once the studio has answered (or could not be reached: then saving stays held) */
  async function known() {
    if (first) return;
    try { see(await App.get("/api/status")); } catch (e) { }
  }
  /** true (and a message) when an action has to wait for the restart */
  function blocked() {
    if (held()) App.toast(state === "unknown" ? t("err.studio_unreachable") : t("build.blocked"), true);
    return held();
  }
  function init() {
    document.getElementById("build_reload").onclick = () => location.reload();
    document.getElementById("build_hide").onclick = () => { try { localStorage.setItem(HIDE, nestedId()); } catch (e) { } nested = nestedHidden() ? nested : null; render(); };
    window.addEventListener("vs:lang", render);
  }
  return { init, see, known, held, blocked, decide, state: () => state };
})();
if (typeof module !== "undefined") module.exports = Build;
