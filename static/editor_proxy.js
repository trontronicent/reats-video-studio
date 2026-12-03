/* Preview proxies: the monitor and the filmstrips may read small copies of the videos (built by the server, per browser
   setting "short side in pixels", 0 = originals). Export, frame grabs and sound always use the originals. */
const EdProxy = (() => {
  const { $, get, post, toast, fmt } = App;
  const LS = "vs_ed_proxy", SIZES = [360, 480, 720];
  let height = 0, states = {}, ids = [], sig = "", timer = 0, seq = 0, onChange = () => { }, cache = null;
  try { height = +localStorage.getItem(LS) || 0; } catch (e) { }

  function init(changed) {
    onChange = changed || onChange;
    const b = $("ed_proxy");
    if (b) b.onclick = async () => { await refreshInfo(); Menu.at(b, menu(), { title: t("ed.proxy_title") }); };
    window.addEventListener("vs:lang", render);
    render();
  }
  /** where the preview should read video `id` from, or null while there is no proxy */
  const url = id => (height && states[id] && states[id].status === "ready" ? states[id].url : null);

  /** the videos the open project shows; asks the server again when the set (or the size) changed */
  function sync(list) {
    ids = [...new Set(list)].sort();
    const next = height + "|" + ids.join(",");
    if (next === sig) return;
    sig = next;
    ask();
  }
  async function ask(retry) {
    clearTimeout(timer);
    const mine = ++seq;
    if (!height || !ids.length) { states = {}; render(); return; }
    try {
      const r = await post("/api/editor/proxy", { ids, h: height, retry: !!retry });
      if (mine !== seq) return;
      const before = ids.map(url).join("|");
      states = r.states;
      render();
      if (ids.map(url).join("|") !== before) onChange();
    } catch (e) { if (mine !== seq) return; sig = ""; render(); toast(e.message, true); return; }
    if (Object.values(states).some(s => s.status === "queued" || s.status === "running")) timer = setTimeout(ask, 1200);
  }
  function set(h) {
    height = h ? Math.max(144, Math.min(1440, Math.round(h / 2) * 2)) : 0;
    try { localStorage.setItem(LS, height); } catch (e) { }
    states = {}; sig = height + "|" + ids.join(",");
    ask(); onChange();
  }
  async function custom() {
    const v = await App.ask(t("ed.proxy_custom_prompt"), height || 540);
    if (v == null || !v.trim()) return;
    const n = parseInt(v, 10);
    if (!(n >= 144 && n <= 1440)) { toast(t("err.ed_proxy_size"), true); return; }
    set(n);
  }

  function summary() {
    const all = Object.values(states), busy = all.filter(s => s.status === "queued" || s.status === "running");
    const need = all.filter(s => s.status !== "small" && s.status !== "offline");
    return { busy: busy.length, need: need.length, ready: need.filter(s => s.status === "ready").length,
      pct: (busy.find(s => s.status === "running") || {}).pct || 0, failed: all.filter(s => s.status === "error") };
  }
  function render() {
    const b = $("ed_proxy");
    if (!b) return;
    const s = summary();
    b.textContent = !height ? t("ed.proxy_off") : s.busy ? `${height}p · ${s.ready}/${s.need} · ${fmt(s.pct, 0)}%` : s.failed.length ? `${height}p ⚠` : `${height}p`;
    b.classList.toggle("on", !!height);
    b.title = s.failed.length ? t("ed.proxy_failed", { n: s.failed.length }) + "\n" + (s.failed[0].error || "") : t("ed.proxy_tip");
  }
  async function refreshInfo() { try { cache = await get("/api/editor/proxy/info"); } catch (e) { cache = null; } }
  function menu() {
    const s = summary(), other = height && !SIZES.includes(height);
    return [
      { label: t("ed.proxy_original"), checked: !height, run: () => set(0) },
      ...SIZES.map(h => ({ label: t("ed.proxy_size", { h }), checked: height === h, run: () => set(h) })),
      { label: other ? t("ed.proxy_custom_now", { h: height }) : t("ed.proxy_custom"), checked: !!other, run: custom },
      "-",
      s.failed.length ? { label: t("ed.proxy_retry"), icon: "↻", run: () => ask(true) } : null,
      { label: t("ed.proxy_clear", { n: cache ? cache.count : 0, mb: fmt(cache ? cache.bytes / 1048576 : 0, 0) }), icon: "svg:trash",
        disabled: !cache || !cache.count, why: t("ed.proxy_empty"),
        run: async () => { try { await post("/api/editor/proxy/clear", {}); set(0); toast(t("ed.proxy_cleared")); } catch (e) { toast(e.message, true); } } },
    ];
  }

  return { init, sync, url, set, menu, refreshInfo, height: () => height };
})();
