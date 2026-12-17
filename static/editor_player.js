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
  // what is heard now left the AudioContext this long ago: the picture follows the ear, not the audio clock
  const latency = () => Math.max(0, Math.min(0.5, (ac.outputLatency || 0) + (ac.baseLatency || 0)));
  const elapsed = () => Math.max(0, ac.currentTime - latency() - ac0) * fps();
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
  /** while playing, compare every frame the browser puts on screen with the frame that belongs to the sound heard at
      that moment; paint() steers the playback rate by it. Without requestVideoFrameCallback currentTime is used. */
  function watchFrames(v, c) {
    v._clip = c;
    if (v._watching || !v.requestVideoFrameCallback) return;
    v._watching = true;
    const cb = (_, md) => {
      if (!playing || !v._clip) { v._watching = false; return; }
      const c2 = v._clip, F = fps();
      const fAt = now() + (md.expectedDisplayTime - performance.now()) / 1000 * F;   // heard frame when it shows
      v._lag = md.mediaTime - wantAt(c2, fAt, v); v._lagAt = performance.now(); v._lagClip = c2.id;
      v.requestVideoFrameCallback(cb);
    };
    v.requestVideoFrameCallback(cb);
  }
  const fails = new Map();       // url -> failed loads
  const dead = v => !!v.dataset.dead && performance.now() > +v.dataset.dead;
  /** back on screen (browser tab or studio tab): drop videos that came up empty, paint the others again */
  function revive(back) {
    if (playing || !canvas || !canvas.offsetParent) return;
    fails.clear();
    for (const map of [vids, spares]) for (const [id, v] of map) {
      if (v.error || v.networkState === 3 || (back && v.readyState === 0)) { unload(v); map.delete(id); }
      else if (back && !v.seeking) v.currentTime = v.currentTime;
    }
    draw();
  }
  function makeVideo(url) {
    const v = document.createElement("video");
    v.muted = true; v.preload = "auto"; v.playsInline = true; v.crossOrigin = "anonymous";
    v.dataset.url = url; v.src = url;
    v.addEventListener("seeked", () => { if (!playing) draw(); });
    v.addEventListener("loadeddata", () => { if (!playing) draw(); });
    v.addEventListener("error", () => {                           // replaced by a fresh element a moment later, a few times
      const n = fails.get(url) || 0;
      if (!v.getAttribute("src") || n >= 3) return;
      fails.set(url, n + 1); v.dataset.dead = performance.now() + 700;
      setTimeout(() => { if (!playing) draw(); }, 750);
    });
    return v;
  }
  const unload = v => { v.pause(); v.removeAttribute("src"); v.load(); };
  function vidFor(c, url) {
    let v = vids.get(c.id);
    if (!v || dead(v) || v.networkState === 3 || (v.dataset.url !== url && !playing)) {            // a proxy that finishes during playback waits for the next pause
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
      if (!v || dead(v) || v.dataset.url !== url) { if (v) unload(v); v = makeVideo(url); spares.set(c.id, v); }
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
    /** draw clip c as it looks at timeline frame fr (fr may lie in a transition handle: clamp to the source).
        fx: {type, q} of an in/out effect that runs inside a tile */
    const paint = (c, dx, dy, into, fx, grab) => {
      const m = media(c.asset);
      const url = c.asset.type === "title" ? titleUrl(c) : m && (m.viewUrl || m.url);
      if (!url) return;
      const k = fr - c.start, val = name => M.valueAt(c, "video", name, k), g = into || bg;
      /** draw a source with the clip's fit, transform and opacity: the fitted frame is scaled about the centre, then moved */
      const put = (src, sw, sh) => {
        if (M.tiled(c)) { tile(g, c, k, src, sw, sh, dx, dy, fx, grab); return; }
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
      const nowMs = performance.now(), lastSeek = +v.dataset.seekAt || 0;
      if (playing) watchFrames(v, c);
      if (playing) {
        if (!v.seeking) {
          if (v.paused || v.ended) {
            // a jump plus play() takes about a tenth of a second: land that far ahead, so the first frames are not late
            const lead = Math.min(want + 0.1, isFinite(v.duration) ? v.duration - 0.5 / F : Infinity);
            if ((Math.abs(v.currentTime - want) > 0.08 || v.ended) && nowMs - lastSeek > 180) {
              v.dataset.seekAt = nowMs;
              v.currentTime = Math.max(want, lead);
            }
            if (!v._playP) v._playP = v.play().catch(() => { }).finally(() => { v._playP = null; });
          } else if (Math.abs(v.currentTime - want) > 0.25 && nowMs - lastSeek > 350) {
            v.dataset.seekAt = nowMs;
            v.playbackRate = 1;
            v.currentTime = want;
          } else {
            // small drift (a late start after play(), a slow decoder): run a little faster or slower until it is gone,
            // a seek would cost more than it saves. Measured on the frames really shown where the browser tells them
            // (currentTime runs ahead of the picture on screen by a frame or two).
            const shown = v._lagAt && nowMs - v._lagAt < 250 && v._lagClip === c.id ? v._lag : null;
            const d = shown != null ? shown : v.currentTime - want;
            const rate = Math.abs(d) > 0.4 / F ? Math.max(0.8, Math.min(1.25, 1 - d * 2.5)) : 1;
            if (Math.abs(v.playbackRate - rate) > 0.01) v.playbackRate = rate;
          }
        }
      } else {
        if (!v.paused) v.pause();
        if (v.playbackRate !== 1) v.playbackRate = 1;
        if (Math.abs(v.currentTime - want) > 0.5 / F && !v.seeking) v.currentTime = want;
      }
      const ready = v.readyState >= 2 && v.videoWidth > 0 && v.videoHeight > 0;
      if (ready) {
        delete v.dataset.stuckAt;
        put(v, v.videoWidth, v.videoHeight);
      } else if (!v.error) {
        if (!v.dataset.stuckAt) v.dataset.stuckAt = nowMs;
        else if (nowMs - +v.dataset.stuckAt > 2500) v.dataset.dead = nowMs - 1;
      }
      if ((!ready || v.seeking) && !v.error) stale = true;
    };
    for (const tr of vts) {
      const w = M.at(p, tr.id, fr);
      if (!w) continue;
      if (w.clip) { paint(w.clip, 0, 0); continue; }
      const one = w.a && !w.b ? w.a : w.b && !w.a ? w.b : null, q = Math.max(0, Math.min(1, w.prog));
      // effects of a tile run inside it - except a dip to black / white on the base track, which covers the picture
      const dip = tr === vts[0] && (w.x.type === "fadeblack" || w.x.type === "fadewhite");
      if (one && M.tiled(one) && !dip) { paint(one, 0, 0, null, { type: w.x.type, q, out: one === w.a }); continue; }
      if (w.a && w.b && M.sameTile(w.a, w.b, sizeOf(w.a), sizeOf(w.b))) {      // two clips of one tile: the transition stays in it
        const A = grabCv(0), B = grabCv(1);
        A.meta = B.meta = null;
        paint(w.a, 0, 0, null, null, A); paint(w.b, 0, 0, null, null, B);
        if (A.meta && B.meta) {
          const pic = grabCv(2);
          pic.width = B.width; pic.height = B.height;
          const eg = pic.getContext("2d");
          eg.clearRect(0, 0, pic.width, pic.height);
          EdXfade.draw(eg, w.x.type, q, (ctx, ox, oy) => ctx.drawImage(A, ox, oy), (ctx, ox, oy) => ctx.drawImage(B, ox, oy), pic.width, pic.height, tr !== vts[0], playing);
          place(bg, w.b, B.meta, pic, 0, 0);
          continue;
        }
      }
      transition(bg, w, paint, W, H, tr !== vts[0]);
    }
    // while playing, keep the last picture while a video is still seeking instead of flashing the background
    if (!stale) staleSince = 0; else if (!staleSince) staleSince = performance.now();
    if (!(playing && stale && performance.now() - staleSince < 1500)) ctx2d.drawImage(back, 0, 0);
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

  let tileCv = null, fxCv = null;
  const grabs = [];
  const grabCv = i => grabs[i] || (grabs[i] = document.createElement("canvas"));
  const sizeOf = c => { const m = media(c.asset); return m && m.w ? { sw: m.w, sh: m.h } : null; };
  /** a tile, drawn like the export (editor_export._tile): the picture cut to its region (in frame pixels: the whole
      picture while the crop is animated, else just the visible part), crop masks, the in/out effect inside the region,
      then turned about the visible centre, scaled and moved */
  function tile(g, c, k, src, sw, sh, dx, dy, fx, grab) {
    const p = P(), pw = p.settings.w, ph = p.settings.h, W = g.canvas.width, px = W / pw;
    const inner = c.asset.type === "title" && window.EdStage && EdStage.innerOf ? EdStage.innerOf(c) : null;
    const geo = { sw, sh, inner }, Pr = M.innerRect(c, geo, pw, ph), cr = M.cropAt(c, k);
    const anim = ["l", "r", "t", "b"].some(e => M.keysOf(c, "crop_" + e).length);
    const R = anim ? Pr : M.cutRect(Pr, cr), V = M.cutRect(Pr, cr);
    let w = Math.max(1, Math.round(R[2] * px)), h = Math.max(1, Math.round(R[3] * px));
    if (!tileCv) tileCv = document.createElement("canvas");
    if (tileCv.width !== w || tileCv.height !== h) { tileCv.width = w; tileCv.height = h; }
    const og = tileCv.getContext("2d");
    og.setTransform(1, 0, 0, 1, 0, 0); og.clearRect(0, 0, w, h);
    const F = M.fitRect(c.fit, sw, sh, pw, ph);
    og.setTransform(px, 0, 0, px, -R[0] * px, -R[1] * px);
    og.drawImage(src, F[0], F[1], F[2], F[3]);
    og.setTransform(1, 0, 0, 1, 0, 0);
    if (anim) {
      og.clearRect(0, 0, cr.l * w, h); og.clearRect(w - cr.r * w, 0, cr.r * w + 1, h);
      og.clearRect(0, 0, w, cr.t * h); og.clearRect(0, h - cr.b * h, w, cr.b * h + 1);
    }
    const meta = { k, R, V };
    let cut = tileCv;
    const d = M.lookOf(c);
    if (d) ({ cut, w, h, R: meta.R } = look(og, c, d, w, h, R, px));
    if (grab) {                                          // just the cut picture, for a transition inside one tile
      grab.width = w; grab.height = h;
      const gg = grab.getContext("2d"); gg.clearRect(0, 0, w, h); gg.drawImage(cut, 0, 0);
      grab.meta = meta;
      return;
    }
    let pic = cut;
    if (fx) {
      if (!fxCv) fxCv = document.createElement("canvas");
      if (fxCv.width !== w || fxCv.height !== h) { fxCv.width = w; fxCv.height = h; }
      const eg = fxCv.getContext("2d");
      eg.setTransform(1, 0, 0, 1, 0, 0); eg.clearRect(0, 0, w, h);
      const side = (ctx, ox, oy) => ctx.drawImage(cut, ox, oy);
      EdXfade.draw(eg, fx.type, fx.q, fx.out ? side : null, fx.out ? null : side, w, h, true, playing);
      pic = fxCv;
    }
    place(g, c, meta, pic, dx, dy);
  }
  let lookCv = null;
  const FAR = 100000;
  /** corners, border and shadow of a cut tile (og: its w x h canvas, R: its rect in frame pixels), like
      editor_export._look: alpha cut to the rounded rect, the border ring over it, the whole on its shadow with a margin
      on every side (the centre stays). -> {cut, w, h, R} of the bigger picture */
  function look(og, c, d, w, h, R, px) {
    const g = M.lookGeometry(c, d, R[2], R[3]), r = g.r * px, b = g.b * px;
    if (r > 0) {
      og.globalCompositeOperation = "destination-in";
      og.beginPath(); og.roundRect(0, 0, w, h, r); og.fill();
      og.globalCompositeOperation = "source-over";
    }
    if (b > 0) {
      og.fillStyle = d.border_color;
      og.beginPath(); og.roundRect(0, 0, w, h, r); og.roundRect(b, b, w - 2 * b, h - 2 * b, Math.max(0, r - b)); og.fill("evenodd");
    }
    if (!g.m) return { cut: og.canvas, w, h, R };
    const m = Math.ceil(g.m * px), W2 = w + 2 * m, H2 = h + 2 * m;
    if (!lookCv) lookCv = document.createElement("canvas");
    if (lookCv.width !== W2 || lookCv.height !== H2) { lookCv.width = W2; lookCv.height = H2; }
    const lg = lookCv.getContext("2d");
    lg.setTransform(1, 0, 0, 1, 0, 0); lg.clearRect(0, 0, W2, H2);
    lg.save();                                           // only the shadow of the shape lands on the canvas: the shape itself is far off
    lg.shadowColor = "rgba(0,0,0," + d.shadow + ")"; lg.shadowBlur = 2 * g.sig * px;
    lg.shadowOffsetX = g.ox * px + FAR; lg.shadowOffsetY = g.oy * px;
    lg.fillStyle = "#000"; lg.beginPath(); lg.roundRect(m - FAR, m, w, h, r); lg.fill();
    lg.restore();
    lg.drawImage(og.canvas, m, m);
    const e = m / px;
    return { cut: lookCv, w: W2, h: H2, R: [R[0] - e, R[1] - e, R[2] + 2 * e, R[3] + 2 * e] };
  }
  /** a cut tile picture onto the frame: turned about the visible centre, scaled and moved (meta: {k, R, V}) */
  function place(g, c, meta, pic, dx, dy) {
    const p = P(), pw = p.settings.w, ph = p.settings.h, px = g.canvas.width / pw, { k, R, V } = meta;
    const t = M.transformAt(c, k), s = t.scale;
    const S = (x, y) => [pw / 2 + t.x + s * (x - pw / 2), ph / 2 + t.y + s * (y - ph / 2)];
    const rc = S(R[0] + R[2] / 2, R[1] + R[3] / 2), vc = S(V[0] + V[2] / 2, V[1] + V[3] / 2);
    g.save();
    g.globalAlpha *= Math.max(0, Math.min(1, M.valueAt(c, "video", "opacity", k)));
    g.translate(dx + vc[0] * px, dy + vc[1] * px);
    g.rotate((t.rot || 0) * Math.PI / 180);
    g.translate(-vc[0] * px, -vc[1] * px);
    g.drawImage(pic, (rc[0] - R[2] * s / 2) * px, (rc[1] - R[3] * s / 2) * px, R[2] * s * px, R[3] * s * px);
    g.restore();
  }

  /** an xfade transition of the timeline, drawn like the export (EdXfade) */
  function transition(g, w, painter, W, H, upper) {
    const side = c => (c ? (ctx, dx, dy) => painter(c, dx, dy, ctx) : null);
    EdXfade.draw(g, w.x.type, Math.max(0, Math.min(1, w.prog)), side(w.a), side(w.b), W, H, upper, playing);
  }

  /** peak levels 0..1 of the master (for the meter) */
  function levels() {
    if (!ac || !playing) return [0, 0];
    const buf = new Float32Array(meterL.fftSize);
    return [meterL, meterR].map(a => { a.getFloatTimeDomainData(buf); let m = 0; for (const x of buf) m = Math.max(m, Math.abs(x)); return m; });
  }

  function resize(w, h) {
    if (canvas.width === w && canvas.height === h) return;
    canvas.width = w; canvas.height = h;
    staleSince = 0;
    draw(playing ? now() : undefined);
  }
  function release() {
    pause();
    for (const v of vids.values()) unload(v);
    vids.clear(); dropSpares();
  }

  return { init, play, pause, toggle, seek, refresh, setLoop, draw, revive, prefetch, levels, resize, release,
    time: () => (playing ? now() : t), isPlaying: () => playing, isLoading: () => loading,
    /** the preview's audio context and its master bus (metronome clicks go through it, so meters and mute apply) */
    audio: () => { ensureAc(); return { ac, out: master, latency: latency() }; } };   // time() is the heard time: schedule `latency` earlier
})();
