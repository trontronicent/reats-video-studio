/* A newer release: a dot at the version number in the sidebar, a dialog with the notes, and the switch in the settings.
   The studio asks GitHub (update_check.py), this page never does. */
const Update = (() => {
  const { $, get, post, toast } = App;
  let version = "", S = null;
  function see(s) {
    if (s.version) $("app_ver_t").textContent = "v" + s.version;
    if ((s.update || "") === version) return;
    version = s.update || ""; mark();
  }
  function mark() {
    const b = $("app_ver");
    b.classList.toggle("new", !!version); b.disabled = !version;
    b.title = version ? t("upd.tip", { v: version }) : "";
  }
  async function open() {
    try { S = await get("/api/update"); } catch (e) { toast(e.message, true); return; }
    show();
  }
  /** the notes without the commonest Markdown signs */
  const plain = s => s.replace(/\[([^\]\n]+)\]\([^)\s]+\)/g, "$1").replace(/^#+ +/gm, "").replace(/\*\*|`/g, "");
  function show() {
    if (!S || !S.version) return;
    $("upd_title").textContent = t("upd.title", { v: S.version });
    $("upd_notes").textContent = plain(S.notes);                         // plain text on purpose: it comes from the internet
    $("upd_steps").textContent = t(S.git ? "upd.steps_git" : "upd.steps_zip");
    $("m_update").hidden = false;
  }
  function renderSettings() {
    if (!S) return;
    $("upd_on").checked = S.enabled; $("upd_on").disabled = $("upd_now").disabled = !S.allowed;
    $("upd_state").textContent = S.version ? t("upd.title", { v: S.version }) : !S.checked ? "" : t(S.ok ? "upd.current" : "upd.failed");
  }
  async function loadSettings() {
    await Build.known();
    if (Build.held()) { $("upd_on").disabled = $("upd_now").disabled = true; return; }     // an older studio has no such route
    S = await get("/api/update"); renderSettings();
  }
  function init() {
    $("app_ver").onclick = open;
    $("upd_on").onchange = async () => { await App.setPref("update_check", $("upd_on").checked); await loadSettings().catch(e => toast(e.message, true)); };
    $("upd_now").onclick = async () => {
      $("upd_now").disabled = true;
      try { S = await post("/api/update/check"); show(); } catch (e) { toast(e.message, true); }
      $("upd_now").disabled = false; renderSettings();
    };
    window.addEventListener("vs:lang", () => { mark(); renderSettings(); });
  }
  return { init, see, open, loadSettings };
})();
