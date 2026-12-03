/* Editor preview player. Audio: WebAudio, sample-accurate (clip gain/fades/pan -> track gain/pan -> master), the same maths
   as the export mix. Video: hidden <video>/<img> elements drawn onto a canvas bottom track to top; clock = AudioContext,
   videos are re-seeked when they drift. Multi-track video sync is approximate by nature - the export is exact. */
const EdPlayer = (() => {
  const M = EdModel;
  let canvas, ctx2d, getP, media, titleUrl, onTime, onState;
  let ac = null, master = null, meterL = null, meterR = null;
  const buffers = new Map();     // url -> Promise<AudioBuffer|null>
  const vids = new Map();        // clip id -> <video>
  const spares = new Map();      // clip id -> second <video>, parked on the loop start so the picture does not stall at the wrap
  const imgs = new Map();        // url -> <img>
  let playing = false, t = 0, t0 = 0, ac0 = 0, raf = 0, loading = false, cancelled = false;
  const live = new Set();        // scheduled sound: one {src, nodes} per clip and pass
  let looping = false, loop = null, passes = 0, wraps = 0, sched = null, pumpT = 0, staleSince = 0;
  let back = null;               // picture is composed here, so a frame can be held while a video is still seeking

  function init(cv, opts) {
    canvas = cv; ctx2d = cv.getContext("2d");
    getP = opts.project; media = opts.media; titleUrl = opts.titleUrl; onTime = opts.onTime || (() => { }); onState = opts.onState || (() => { });
  }
  const P = () => getP();
  const fps = () => P().settings.fps;

  function ensureAc() {
    if (ac) return;
    ac = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 48000 });
    master = ac.createGain();
    const sp = ac.createChannelSplitter(2);
    meterL = ac.createAnalyser(); meterR = ac.createAnalyser();
    meterL.fftSize = meterR.fftSize = 1024;
    master.connect(ac.destination);
    master.connect(sp); sp.connect(meterL, 0); sp.connect(meterR, 1);
  }

  function buffer(url) {
    if (!buffers.has(url)) {
      ensureAc();
      buffers.set(url, fetch(url).then(r => r.ok ? r.arrayBuffer() : null).then(b => b ? ac.decodeAudioData(b) : null).catch(() => null));
    }
    return buffers.get(url);
  }
  function audible(p) {
    const ats = p.tracks.filter(x => x.kind === "audio");
    const solo = ats.some(x => x.solo);
    return new Set(ats.filter(x => !x.mute && (!solo || x.solo)).map(x => x.id));
  }
  /** preload audio for every audio clip (call after project changes) */
  function prefetch() {
    const p = P();
    for (const c of p.clips) {
      const m = media(c.asset);
      if (m && m.audioUrl && M.trackOf(p, c.track).kind === "audio") buffer(m.audioUrl);
    }
  }

  function drop(g) { live.delete(g); for (const n of g.nodes) { try { n.disconnect(); } catch (e) { } } }
  function stopNodes() {
    clearInterval(pumpT); pumpT = 0; sched = null;
    for (const g of [...live]) { try { g.src.stop(); } catch (e) { } drop(g); }
  }
  /** schedule everything that sounds while the timeline plays [from, to), starting at AudioContext time `when` */
  function schedule(from, to, when) {
    const { p, F, todo, bufs, sps } = sched;
    todo.forEach((c, i) => {
      const b = bufs[i];
      if (!b) return;
      const tr = M.trackOf(p, c.track), sp = sps[c.id], s = M.segment(c, sp, from, to);
      if (!s) return;
      const { k0, k1 } = s;                                        // clip-relative frames (may lie in a handle)
      const w = when + s.at / F;
      let off = (c.src_in + k0) / F, lead = 0;
      if (off < 0) { lead = -off; off = 0; }                       // no source before 0: start later (silence, like the export)
      const len = (k1 - k0) / F - lead;
      if (len <= 0 || off >= b.duration) return;
      const src = ac.createBufferSource(); src.buffer = b;
      const g = ac.createGain();
      // envelope sampled once per frame and ramped linearly in between (the export evaluates it per sample)
      const tg = M.db2lin(tr.gain_db || 0), n = Math.max(2, Math.ceil(k1 - k0) + 1);
      const curve = new Float32Array(n);
      for (let j = 0; j < n; j++) curve[j] = M.envAt(c, Math.min(k1 - 1e-6, k0 + j), sp) * tg;
      g.gain.setValueCurveAtTime(curve, w, Math.max(0.001, (k1 - k0) / F));
      const [tl, trr] = M.panGains(tr.pan || 0);
      const spl = ac.createChannelSplitter(2), mg = ac.createChannelMerger(2), gl = ac.createGain(), gr = ac.createGain();
      if (M.keysOf(c, "pan").length) {                              // animated pan: one value per frame, like the volume curve
        const pl = new Float32Array(n), pr = new Float32Array(n);
        for (let j = 0; j < n; j++) { const g2 = M.panGains(M.valueAt(c, "audio", "pan", Math.min(k1, k0 + j))); pl[j] = g2[0] * tl; pr[j] = g2[1] * trr; }
        gl.gain.setValueCurveAtTime(pl, w, Math.max(0.001, (k1 - k0) / F));
        gr.gain.setValueCurveAtTime(pr, w, Math.max(0.001, (k1 - k0) / F));
      } else { const [cl, cr] = M.panGains(c.pan || 0); gl.gain.value = cl * tl; gr.gain.value = cr * trr; }
      src.connect(g); g.connect(spl);
      if (b.numberOfChannels === 1) { spl.connect(gl, 0); spl.connect(gr, 0); } else { spl.connect(gl, 0); spl.connect(gr, 1); }
      gl.connect(mg, 0, 0); gr.connect(mg, 0, 1); mg.connect(master);
      const item = { src, nodes: [src, g, spl, mg, gl, gr] };
      src.onended = () => drop(item);
      src.start(w + lead, off, Math.min(len, b.duration - off));
      live.add(item);
    });
  }
  /** keep the next passes of the loop scheduled. Every start is derived from ac0, so passes butt together without drift
      and without a fade; a timer (not the animation frame) so that a covered window keeps playing */
  function pump() {
    if (!sched || !loop) return;
    const F = sched.F, [a, b] = loop, len = (b - a) / F, horizon = ac.currentTime + Math.max(2.5, len);
    for (;;) {
      const when = ac0 + (b - t0 + passes * (b - a)) / F;
      if (when >= horizon) break;
      if (when + len > ac.currentTime) schedule(a, b, when);       // a pass that is already over (computer slept) is skipped
      passes++;
    }
  }

  const urlOf = c => { const m = media(c.asset); return m && m.audioUrl; };
  /** decoded sound of every audible clip; repeats when clips were added while it was loading */
  async function loadSound(stop) {
    const got = new Map();
    for (;;) {
      const heard = audible(P());
      const need = P().clips.filter(c => heard.has(c.track)).map(urlOf).filter(u => u && !got.has(u));
      if (!need.length || (stop && stop())) return got;
      await Promise.all(need.map(async u => got.set(u, await buffer(u))));
    }
  }
  const soon = () => Math.ceil((ac.currentTime + 0.06) * ac.sampleRate) / ac.sampleRate;
  /** schedule playback from frame `from` at AudioContext time `when`, with the project as it is now */
  function begin(from, when, got) {
    const p = P(), F = fps();
    const range = looping ? M.loopRange(p) : null;
    t0 = range && (from < range[0] || from >= range[1]) ? range[0] : from;
    const heard = audible(p), sps = M.spans(p);
    const todo = p.clips.filter(c => heard.has(c.track) && M.end(c) + sps[c.id].post > (range ? range[0] : t0));
    ac0 = when; loop = range; passes = 0; wraps = 0;
    sched = { p, F, todo, bufs: todo.map(c => got.get(urlOf(c)) || null), sps };
    schedule(t0, loop ? loop[1] : Infinity, ac0);
    if (loop) { pump(); pumpT = setInterval(pump, 200); }
    else dropSpares();
    playing = true; onState();
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(tick);
  }

  async function play() {
    if (loading) cancelled = false;
    if (playing || loading) return;
    ensureAc();
    loading = true; cancelled = false; onState();
    if (ac.state === "suspended") await ac.resume();
    // load first, decide afterwards: playhead, loop switch, range and clips may all change while sound is decoding
    const got = await loadSound(() => cancelled);
    loading = false;
    if (cancelled) { onState(); return; }
    const range = looping ? M.loopRange(P()) : null;
    if (!range && t >= M.projectEnd(P()) - 1) t = 0;
    stopNodes();
    begin(t, soon(), got);
    t = t0;
  }
  let handovers = 0;
  /** project or loop switch changed during playback: the old sound runs until the new one takes over, without a gap */
  async function handover() {
    const mine = ++handovers;
    const got = await loadSound();
    if (!playing || mine !== handovers) return;
    const when = soon(), was = sched.F;
    const el = Math.max(0, when - ac0) * was;
    const f = (loop ? M.loopPos(el, t0, loop[0], loop[1]).f : t0 + el) * fps() / was;
    clearInterval(pumpT); pumpT = 0;
    for (const g of live) { try { g.src.stop(when); } catch (e) { } }
    begin(f, when, got);
  }

  function pause() {
    if (loading) cancelled = true;                               // pressed again before the sound was ready
    if (!playing) return;
    t = Math.round(now());
    t = Math.min(t, loop ? loop[1] - 1 : Math.max(t0, M.projectEnd(P())));
    playing = false; stopNodes();
    for (const v of vids.values()) v.pause();
    for (const v of spares.values()) v.pause();
    cancelAnimationFrame(raf);
    draw(); onTime(t); onState();
  }
  const toggle = () => (playing || (loading && !cancelled) ? pause() : play());
  const elapsed = () => Math.max(0, ac.currentTime - ac0) * fps();
  const now = () => (!playing ? t : loop ? M.loopPos(elapsed(), t0, loop[0], loop[1]).f : t0 + elapsed());
  /** switch loop playback (in/out range, else everything) on or off; takes effect immediately */
  function setLoop(on) {
    if (looping === !!on) return;
    looping = !!on;
    if (playing) handover(); else if (!looping) dropSpares();
  }

  function tick() {
    if (!playing) return;
    let f;
    if (loop) {
      const at = M.loopPos(elapsed(), t0, loop[0], loop[1]);
      f = at.f;
      if (at.n !== wraps) { wraps = at.n; swapSpares(); }
      primeSpares();
    } else {
      f = now();
      if (f >= M.projectEnd(P())) { t = M.projectEnd(P()); pause(); return; }
    }
    draw(f); onTime(f);
    raf = requestAnimationFrame(tick);
  }

  /** jump to frame f (keeps playing if playing) */
  function seek(f) {
    const was = playing;
    if (was) { playing = false; stopNodes(); cancelAnimationFrame(raf); }
    t = Math.max(0, Math.round(f));
    draw(); onTime(t);
    if (was) play();
  }
  /** project changed while playing: reschedule audio */
  function refresh() {
    if (playing) handover(); else draw();
  }

  // ---------------------------------------------------------------- video
  function makeVideo(url) {
    const v = document.createElement("video");
    v.muted = true; v.preload = "auto"; v.playsInline = true; v.crossOrigin = "anonymous";
    v.dataset.url = url; v.src = url;
    v.addEventListener("seeked", () => { if (!playing) draw(); });
    v.addEventListener("loadeddata", () => { if (!playing) draw(); });
    return v;
  }
  const unload = v => { v.pause(); v.removeAttribute("src"); v.load(); };
  function vidFor(c, url) {
    let v = vids.get(c.id);
    if (!v || (v.dataset.url !== url && !playing)) {            // a proxy that finishes during playback waits for the next pause
      if (v) unload(v);
      v = makeVideo(url);
      vids.set(c.id, v);
    }
    return v;
  }
  const videoUrlOf = c => { const m = c.asset.type !== "image" && c.asset.type !== "title" && media(c.asset); return m ? m.viewUrl || m.url : null; };
  /** source position in seconds of clip c at timeline frame fr */
  const wantAt = (c, fr, v) => Math.max(0, Math.min((isFinite(v.duration) ? v.duration : Infinity) - 0.5 / fps(), (c.src_in + (fr - c.start)) / fps()));
  /** video clips on screen at timeline frame fr */
  function videoClipsAt(p, fr) {
    const out = [];
    for (const tr of p.tracks) {
      if (tr.kind !== "video" || tr.mute) continue;
      const w = M.at(p, tr.id, fr);
      if (w) for (const c of w.clip ? [w.clip] : [w.a, w.b]) if (c && videoUrlOf(c)) out.push(c);
    }
    return out;
  }
  function dropSpares() { for (const v of spares.values()) unload(v); spares.clear(); }
  function primeSpares() {
    for (const c of videoClipsAt(P(), loop[0])) {
      const url = videoUrlOf(c);
      let v = spares.get(c.id);
      if (!v || v.dataset.url !== url) { if (v) unload(v); v = makeVideo(url); spares.set(c.id, v); }
      const want = wantAt(c, loop[0], v);
      if (!v.seeking && Math.abs(v.currentTime - want) > 0.5 / fps()) v.currentTime = want;
    }
  }
  /** the loop wrapped: the parked videos take over, the ones that ran to the end are parked for the next pass */
  function swapSpares() {
    for (const c of videoClipsAt(P(), loop[0])) {
      const s = spares.get(c.id), v = vids.get(c.id);
      if (!s || !v || s.readyState < 2 || s.seeking) continue;
      v.pause(); vids.set(c.id, s); spares.set(c.id, v);
    }
  }
  function imgFor(url) {
    let im = imgs.get(url);
    if (!im) { im = new Image(); im.onload = () => { if (!playing) draw(); }; im.src = url; imgs.set(url, im); }
    return im;
  }

  function draw(f) {
    if (!canvas || !P() || !canvas.offsetParent) return;             // hidden tab: load and draw nothing
    const p = P(), F = fps(), fr = f == null ? t : f;
    const W = canvas.width, H = canvas.height;
    if (!back) back = document.createElement("canvas");
    if (back.width !== W || back.height !== H) { back.width = W; back.height = H; }
    const bg = back.getContext("2d");
    bg.fillStyle = p.settings.bg || "#000"; bg.fillRect(0, 0, W, H);
    const used = new Set();
    let stale = false;                                              // a video on screen has no frame yet
    const vts = p.tracks.filter(x => x.kind === "video" && !x.mute).reverse();
    /** draw clip c as it looks at timeline frame fr (fr may lie in a transition handle: clamp to the source) */
    const paint = (c, dx, dy) => {
      const m = media(c.asset);
      const url = c.asset.type === "title" ? titleUrl(c) : m && (m.viewUrl || m.url);
      if (!url) return;
      const k = fr - c.start, val = name => M.valueAt(c, "video", name, k), g = bg;
      /** draw a source with the clip's fit, transform and opacity: the fitted frame is scaled about the centre, then moved */
      const put = (src, sw, sh) => {
        const r = M.fitRect(c.fit, sw, sh, W, H), sc = val("scale"), px = W / p.settings.w;
        g.save();
        g.globalAlpha *= Math.max(0, Math.min(1, val("opacity")));
        g.translate(dx + W / 2 + val("x") * px, dy + H / 2 + val("y") * px);
        g.scale(sc, sc);
        g.translate(-W / 2, -H / 2);
        if (c.fit === "fill") { g.beginPath(); g.rect(0, 0, W, H); g.clip(); }
        g.drawImage(src, r[0], r[1], r[2], r[3]);
        g.restore();
      };
      if (c.asset.type === "image" || c.asset.type === "title") {
        const im = imgFor(url);
        if (im.complete && im.naturalWidth) put(im, im.naturalWidth, im.naturalHeight);
        return;
      }
      const v = vidFor(c, url);
      used.add(c.id);
      const want = wantAt(c, fr, v);
      if (playing) {
        if (v.paused) { if (Math.abs(v.currentTime - want) > 0.08) v.currentTime = want; v.play().catch(() => { }); }
        else if (Math.abs(v.currentTime - want) > 0.12) v.currentTime = want;
      } else {
        if (!v.paused) v.pause();
        if (Math.abs(v.currentTime - want) > 0.5 / F && !v.seeking) v.currentTime = want;
      }
      if (v.readyState >= 2) put(v, v.videoWidth, v.videoHeight);
      if ((v.readyState < 2 || v.seeking) && !v.error) stale = true;
    };
    for (const tr of vts) {
      const w = M.at(p, tr.id, fr);
      if (!w) continue;
      if (w.clip) { paint(w.clip, 0, 0); continue; }
      transition(bg, w, paint, W, H, tr !== vts[0]);
    }
    // while playing, keep the last picture for a moment instead of flashing the background
    if (!stale) staleSince = 0; else if (!staleSince) staleSince = performance.now();
    if (!(playing && stale && performance.now() - staleSince < 500)) ctx2d.drawImage(back, 0, 0);
    for (const [id, v] of vids) {
      if (used.has(id)) continue;
      const c = M.clipOf(p, id);
      if (!c) { unload(v); vids.delete(id); continue; }
      if (!v.paused) v.pause();
      if (playing && loop && !v.seeking) {                          // park it where the loop will need it next
        const entry = Math.max(loop[0], c.start - 1);
        if (entry < loop[1] && entry < M.end(c)) { const want = wantAt(c, Math.max(entry, c.start), v); if (Math.abs(v.currentTime - want) > 0.5 / F) v.currentTime = want; }
      }
    }
    for (const [id, v] of spares) if (!M.clipOf(p, id)) { unload(v); spares.delete(id); }
  }

  /** preview of an xfade transition; types without a cheap canvas equivalent are shown as a dissolve. For an effect on
      one clip a or b is null: that side shows what lies underneath (upper: not the base track) */
  function transition(g, w, painter, W, H, upper) {
    const { x, a, b } = w, q = Math.max(0, Math.min(1, w.prog));
    const paint = (c, dx, dy) => { if (c) painter(c, dx, dy); };
    /** `front` shows inside the shape, `back` everywhere - or only outside it when there is no front clip */
    const reveal = (back, front, shape) => {
      g.save();
      if (!front) { g.beginPath(); g.rect(0, 0, W, H); shape(); g.clip("evenodd"); }
      paint(back, 0, 0);
      g.restore();
      g.save(); g.beginPath(); shape(); g.clip(); paint(front, 0, 0); g.restore();
    };
    const rect = (rx, ry, rw, rh) => () => g.rect(rx, ry, rw, rh);
    const circle = r => () => { r = Math.max(0.1, r); g.moveTo(W / 2 + r, H / 2); g.arc(W / 2, H / 2, r, 0, Math.PI * 2); };
    const dip = x.type === "fadeblack" || x.type === "fadewhite";
    switch (dip && upper && !(a && b) ? "fade" : x.type) {                 // a colour dip would hide the tracks underneath
      case "fadeblack": case "fadewhite": {
        const col = x.type === "fadeblack" ? "#000" : "#fff";
        if (q < 0.5) { paint(a, 0, 0); g.globalAlpha = q * 2; } else { paint(b, 0, 0); g.globalAlpha = (1 - q) * 2; }
        g.fillStyle = col; g.fillRect(0, 0, W, H); g.globalAlpha = 1; return;
      }
      case "wipeleft": reveal(a, b, rect(W * (1 - q), 0, W * q, H)); return;
      case "wiperight": reveal(a, b, rect(0, 0, W * q, H)); return;
      case "wipeup": reveal(a, b, rect(0, H * (1 - q), W, H * q)); return;
      case "wipedown": reveal(a, b, rect(0, 0, W, H * q)); return;
      case "slideleft": paint(a, -W * q, 0); paint(b, W * (1 - q), 0); return;
      case "slideright": paint(a, W * q, 0); paint(b, -W * (1 - q), 0); return;
      case "slideup": paint(a, 0, -H * q); paint(b, 0, H * (1 - q)); return;
      case "slidedown": paint(a, 0, H * q); paint(b, 0, -H * (1 - q)); return;
      case "circleopen": reveal(a, b, circle(Math.hypot(W, H) / 2 * q)); return;
      case "circleclose": reveal(b, a, circle(Math.hypot(W, H) / 2 * (1 - q))); return;
      default: g.globalAlpha = b ? 1 : 1 - q; paint(a, 0, 0); g.globalAlpha = q; paint(b, 0, 0); g.globalAlpha = 1;
    }
  }

  /** peak levels 0..1 of the master (for the meter) */
  function levels() {
    if (!ac || !playing) return [0, 0];
    const buf = new Float32Array(meterL.fftSize);
    return [meterL, meterR].map(a => { a.getFloatTimeDomainData(buf); let m = 0; for (const x of buf) m = Math.max(m, Math.abs(x)); return m; });
  }

  function resize(w, h) { canvas.width = w; canvas.height = h; draw(); }
  function release() {
    pause();
    for (const v of vids.values()) unload(v);
    vids.clear(); dropSpares();
  }

  return { init, play, pause, toggle, seek, refresh, setLoop, draw, prefetch, levels, resize, release,
    time: () => (playing ? now() : t), isPlaying: () => playing, isLoading: () => loading };
})();
