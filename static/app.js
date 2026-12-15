// Digger front end
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmtT = s => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const store = {
  get(k, d) { try { const v = localStorage.getItem("digger." + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("digger." + k, JSON.stringify(v)); } catch {} },
};
async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const j = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
let toastT;
function toast(msg, ms = 1800) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), ms); }

const IOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const isPhone = () => matchMedia("(max-width: 760px)").matches;
function openDeck(on = true) { document.body.classList.toggle("deck-open", on); }

// ------------------------------------------------------------ state
const S = {
  mode: store.get("mode", "local"),
  f: Object.assign({ styles: [], nostyles: [], style_mode: "any", year_from: "", year_to: "", label: "", artist: "", q: "",
    status: "all", dl: "", order: "shuffle", source: "", format: "Vinyl", live_sort: "", genre: "", country: "", hide: "", bc_sort: "top", bc_format: "", ia_coll: "", ia_sort: "downloads" }, store.get("filters", {})),
  seed: store.get("seed", Math.floor(Math.random() * 1e9)),
  items: [], total: 0, offset: 0, page: 1, pages: 1, loading: false, done: false,
  sel: -1,           // selected row in list
  playIdx: -1,       // row of the record that is playing
  rel: null,         // release detail being played
  vidx: -1,          // video index within rel.videos
  shown: null,       // release detail shown in the deck (may differ from playing)
  skim: store.get("skim", false),
  opts: Object.assign({ seek: 10, seekBig: 30, skimStart: 40, skimLen: 40, skimTimed: true, skimAcross: true, preferFile: true, autoNext: true, autoGain: true, target: -20, ytLevel: 100, ytAuto: true }, store.get("opts", {})),
  similarStack: null,
  shuffle: store.get("shuffle", "off"), likedOnly: store.get("likedOnly", false), shuffleSeen: new Set(), shuffleHist: [],
};
// YouTube levelling (added later): older saved settings had -14 as the target, which leaves no room to turn
// quiet videos up; move them to -20 once
if (S.opts.ytAuto === undefined || store.get("opts", {}).ytAuto === undefined) {
  if (S.opts.target === -14) S.opts.target = -20;
  S.opts.ytAuto = true; S.opts.ytLevel = 100; store.set("opts", S.opts);
}

// ------------------------------------------------------------ player (YouTube or local file)
const P = {
  yt: null, ytReady: false, kind: null, playing: false, cur: null,
  startedAt: 0, loggedPlay: false, skimArmed: false, skimEnd: 0, pendingSeek: null,
  au: $("#au"),
  time() { return this.kind === "file" ? this.au.currentTime : (this.yt && this.yt.getCurrentTime ? this.yt.getCurrentTime() : 0); },
  dur() { return this.kind === "file" ? (this.au.duration || 0) : (this.yt && this.yt.getDuration ? this.yt.getDuration() : 0); },
  seek(t) {
    t = Math.max(0, Math.min(t, (this.dur() || 1e9) - 1));
    if (this.kind === "file") this.au.currentTime = t; else if (this.yt) this.yt.seekTo(t, true);
  },
  play() { if (this.kind === "file") this.au.play(); else if (this.yt) this.yt.playVideo(); },
  pause() { if (this.kind === "file") this.au.pause(); else if (this.yt) this.yt.pauseVideo(); },
  toggle() { this.playing ? this.pause() : this.play(); },
  load(rel, v) {
    setTimeout(playerExtras, 0);
    this.cur = { rel, v }; this.loggedPlay = false; this.skimArmed = S.skim; this.skimEnd = 0; this.lastT = 0;
    const force = this.force || null, start = this.startAt || 0; this.force = null; this.startAt = 0;   // set by the downloads panel's compare
    this.cmp = force ? { id: force.job || force.jid, file: !!force.job } : null;
    const useFile = v.file && (v.prefer ? v.prefer === "file" : S.opts.preferFile) && !force;
    $("#screen-empty").classList.add("hidden");
    $("#local-badge").classList.toggle("hidden", !useFile && !v.stream && !(force && force.job));
    this.streaming = false;
    if (force && force.job) {                    // a downloaded (or held) file, to check against the original
      applyGain(null);
      $("#local-badge").textContent = "▶ the downloaded file · click the cover for the original";
      if (this.yt && this.yt.stopVideo) this.yt.stopVideo();
      cancelPreload();
      this.kind = "file";
      this.au.src = `/media/q/${force.job}`;
      if (start) this.au.addEventListener("loadedmetadata", () => { this.au.currentTime = start; }, { once: true });
      this.au.play().catch(() => {});
    } else if (!useFile && v.stream) {
      applyGain(null);
      if (S.opts.autoGain && /^(bc:\d+|ia:[0-9a-f]{12})$/.test(v.id || "")) {   // level Bandcamp streams too (measured once, then remembered)
        const sid = v.id;
        const set = lu => { if (P.cur && P.cur.v && P.cur.v.id === sid && AG.gain) AG.gain.gain.setTargetAtTime(Math.pow(10, Math.max(-12, Math.min(6, S.opts.target - lu)) / 20), AG.ctx.currentTime, 0.05); };
        if (YTLU[sid] != null) set(YTLU[sid]);
        else api("/api/yt_loudness?id=" + encodeURIComponent(sid)).then(j => { if (j && j.lufs != null) { YTLU[sid] = j.lufs; set(j.lufs); } }).catch(() => {});
      }
      $("#local-badge").textContent = /^ia:/.test(v.id || "") ? "▶ Internet Archive" : "▶ Bandcamp stream (128 kbps preview quality)";
      if (this.yt && this.yt.stopVideo) this.yt.stopVideo();
      cancelPreload();
      this.kind = "file"; this.streaming = true;
      this.au.src = v.stream;
      // a stream that hasn't started after 10 s won't: treat it like a failed one (looks on YouTube)
      clearTimeout(P.stallT);
      const sv = v;
      P.stallT = setTimeout(() => { if (P.cur && P.cur.v === sv && P.streaming && P.au.readyState < 2) P.au.dispatchEvent(new Event("error")); }, 10000);
      if (start) this.au.addEventListener("loadedmetadata", () => { this.au.currentTime = start; }, { once: true });
      this.au.play().catch(() => {});
    } else if (useFile) {
      const db = applyGain(v);
      $("#local-badge").textContent = "▶ playing your file" + (S.opts.autoGain && v.file.lufs != null ? ` · auto gain ${db >= 0 ? "+" : ""}${db.toFixed(1)} dB` +
        (v.file.peak != null && db < S.opts.target - v.file.lufs - 0.05 && db >= 0 ? " (held back so it won't clip)" : "") : "");
      if (this.yt && this.yt.stopVideo) this.yt.stopVideo();
      cancelPreload();
      this.kind = "file";
      this.au.src = `/media/${rel.id}/${v.id}`;
      this.au.play().catch(() => {});
    } else {
      this.au.pause(); this.au.removeAttribute("src");
      this.kind = "yt";
      const yid = v.alt || v.id;                 // another upload, when the record's own video is gone
      if (!v.alt && !isYtId(v.id)) v.bc_yt = true;   // never hand YouTube an id that isn't one (a Bandcamp or DJ web track)
      if (v.bc_yt && !v.alt && !v.alt_searched) {   // a Bandcamp track: find it on YouTube first, then play
        $("#local-badge").classList.remove("hidden"); $("#local-badge").textContent = "Finding this Bandcamp track on YouTube…";
        const cur = this.cur;
        findOtherUpload(rel, v, "").then(ok => {
          if (this.cur !== cur) return;
          $("#local-badge").classList.add("hidden");
          if (ok || v.alt_searched) return this.load(rel, v);               // found, or YouTube really has nothing
          if ((v._waits = (v._waits || 0) + 1) > 3) { toast("YouTube isn't answering: moving on (this track is tried again next time)", 4000); return nextTrack(true); }
          toast("YouTube isn't answering — trying this track again in a moment…", 4000);
          setTimeout(() => { if (this.cur === cur) this.load(rel, v); }, 6000);
        });
        return;
      }
      if ((v.dead || !isYtId(v.id)) && !v.alt) { cancelPreload(); if (this.yt && this.yt.stopVideo) this.yt.stopVideo(); return onUnplayable(this.cur, "skipped before"); }
      if (!this.ytReady) { this.pendingLoad = yid; return; }
      if (!start && PRE.ready && PRE.vid === yid && PRE.player) return swapToStandby();
      cancelPreload();
      this.yt.loadVideoById(start ? { videoId: yid, startSeconds: start } : { videoId: yid });
      levelYouTube(this.yt, yid);
    }
  },
};
// The YouTube API calls this when it's loaded. After a reload it can already be cached and ready before
// this file runs, so also start the player ourselves if YT is there (and never build it twice).
window.onYouTubeIframeAPIReady = () => {
  if (P.yt) return;
  const vars = { autoplay: 1, playsinline: 1, rel: 0, modestbranding: 1, iv_load_policy: 3, origin: location.origin };
  const reasons = { 2: "bad id", 5: "html5 error", 100: "removed or private", 101: "embedding blocked", 150: "embedding blocked" };
  let readyN = 0;
  const make = (el, slot) => {
    const pl = new YT.Player(el, {
      width: "100%", height: "100%", playerVars: vars,
      events: {
        onReady: () => {
          try { pl.setVolume(ytVolume(null)); } catch {}
          if (++readyN === 2) { P.ytReady = true; if (P.pendingLoad) { P.yt.loadVideoById({ videoId: P.pendingLoad }); P.pendingLoad = null; } }
        },
        onStateChange: e => {
          if (pl !== P.yt) return preloadState(pl, e.data);           // the standby player
          if (P.kind !== "yt") return;
          if (e.data === YT.PlayerState.PLAYING) { P.playing = true; S.recHeard = true; silent.play(); schedulePreload(); }
          else if (e.data === YT.PlayerState.PAUSED || e.data === YT.PlayerState.CUED) P.playing = false;
          else if (e.data === YT.PlayerState.ENDED) { P.playing = false; nextTrack(true); }
          updatePlayBtn();
        },
        onError: e => {
          const why = reasons[e.data] || String(e.data);
          if (pl !== P.yt) {                                            // next track failed while preloading
            const pv = PRE.v, prel = PRE.rel;
            cancelPreload();
            noteFail();
            if (pv && !playerTrouble()) findOtherUpload(prel, pv, why).then(ok => { if (!ok && pv.alt_searched) { pv.dead = 1; if (S.shown && S.shown.id === prel.id) renderDeck(); } });
            return;
          }
          if (P.cur) { noteFail(P.cur); onUnplayable(Object.assign({}, P.cur, { player: true }), why); }
        },
      },
    });
    pl._slot = slot;
    return pl;
  };
  P.yt = make("yt", $("#slotA"));
  P.yt2 = make("yt2", $("#slotB"));
  PLAYERS.push(P.yt, P.yt2);
};

// several different videos failing within a minute or two means the problem is the player or the browser
// (an ad blocker, YouTube having a moment), not the videos: don't mark anything as skipped then
const FAILS = [], MARKED = [];             // recent failures; videos recently marked skipped [time, rel, v]
function playerTrouble() {
  const t = Date.now();
  while (FAILS.length && t - FAILS[0] > 120000) FAILS.shift();
  return FAILS.length >= 3;
}
const FAILED = [];                       // [time, rel, v] of recent failures, to double-check with YouTube
function noteFail(c) { FAILS.push(Date.now()); if (c) FAILED.push([Date.now(), c.rel, c.v, c.v.alt || c.v.id]); while (FAILED.length > 8) FAILED.shift(); }
let troubleToastAt = 0;
// several videos refused in a row and YouTube says (some of) them are fine: the player is the problem
function playerStopped(st) {
  let kept = 0;
  for (const [t, rel, v] of MARKED.splice(0)) if (Date.now() - t < 180000) {
    if (st[v.id] === "gone" || st[v.id] === "no_embed") { kept++; continue; }      // confirmed dead: stays skipped
    v.dead = 0; v.alt_searched = false;
    api("/api/interact", { type: "undead", album_id: rel.id, video_id: v.id }).catch(() => {});
  }
  FAILS.length = 0; FAILED.length = 0;
  toast(`Stopped: the YouTube player refused several videos in a row, but YouTube says they exist and can be embedded, so the player is the problem (reload Digger and press play). ${kept ? kept + " that YouTube confirms are gone were added to Skipped; the rest weren't." : "None were added to Skipped."}`, 12000);
  renderDeck(); refreshSkipped();
  P.playing = false; updatePlayBtn();
}
function onUnplayable(c, why) {
  if (c.rel.yt) { c.v.dead = 1; c.v.alt_searched = true; renderDeck(); return setTimeout(() => nextTrack(true), 400); }
  if (c.player && playerTrouble() && !c.checked) {
    // several in a row: ask YouTube itself whether these videos really are gone (not the player playing up)
    const recent = FAILED.filter(f => Date.now() - f[0] < 120000 && /^[\w-]{6,20}$/.test(String(f[3])));
    api("/api/yt_check?ids=" + recent.map(f => f[3]).join(",")).then(st => {
      const vals = recent.map(f => st[f[3]]);
      if (vals.length && vals.every(x => x === "gone" || x === "no_embed")) {
        // YouTube confirms they're all unplayable: genuinely dead videos, carry on as normal
        FAILS.length = 0;
        for (const [, rel, v, id] of recent) if (v !== c.v && !v.dead && id === v.id) {
          v.dead = 1; v.alt_searched = false;
          api("/api/interact", { type: "dead", album_id: rel.id, video_id: v.id, reason: st[v.id] === "gone" ? "removed from YouTube" : "embedding turned off" }).catch(() => {});
        }
        refreshSkipped();
        return onUnplayable(Object.assign({}, c, { checked: true, player: false }), why);
      }
      playerStopped(st);
    }).catch(() => playerStopped({}));
    return;
  }
  const v = c.v, rel = c.rel;
  toast(v.alt ? "That upload won't play either — trying another…" : `Video unavailable (${why}) — looking for another upload…`);
  findOtherUpload(rel, v, why).then(ok => {
    if (!P.cur || P.cur.v !== v) return;                       // you've moved on meanwhile
    if (ok) { toast(`Playing another upload: ${v.alt_title}`); renderDeck(); P.load(rel, v); return; }
    if (!v.alt_searched && (v._waits = (v._waits || 0) + 1) <= 3) {   // YouTube didn't answer: stay here and try again
      toast("YouTube isn't answering — trying this track again in a moment…", 4000);
      return setTimeout(() => { if (P.cur && P.cur.v === v) P.load(rel, v); }, 6000);
    }
    v.dead = 1; toast(`Skipped: ${why} — no other upload found`); renderDeck(); refreshSkipped();
    setTimeout(() => nextTrack(true), 400);
  });
}
// keep the "Has skipped videos (N)" count in the status menu up to date
let skipT = null;
function refreshSkipped() {
  clearTimeout(skipT);
  skipT = setTimeout(async () => {
    try {
      const f = await api("/api/skipped_count");
      Object.assign(FAC, f);
      const so = $('#status option[value="skipped"]');
      if (so) { so.textContent = `Has skipped videos (${f.skipped_records})`; so.title = `${f.skipped} videos couldn't be played and have no other upload; ${f.replaced} are playing another upload`; }
    } catch {}
  }, 1500);
}
// skipped before, but nobody has looked for another upload yet: still worth a go
// "liked tracks only" (Library): a record with tracks you like shows and plays just those
function likedOnlyOn(rel) { return !!(S.likedOnly && S.mode === "local" && rel && rel.videos && rel.videos.some(x => x.liked)); }
function isYtId(id) { return /^[\w-]{11}$/.test(String(id || "")); }
function canPlay(v, rel) {
  if ((v.dead || (!isYtId(v.id) && !v.stream && !v.file)) && v.alt_searched && !v.alt) return false;
  return !(likedOnlyOn(rel || S.rel) && !v.liked);
}
// a record's video won't play (or it's a Bandcamp / DJ web track, which always plays from YouTube): ask Digger for
// another upload of the same track. Returns true when one was found. Only a real answer from YouTube ("searched,
// nothing matches") marks the track as searched; YouTube not answering leaves it to be tried again, so a hiccup
// never turns a playable track into a skipped one. One search per track at a time.
async function findOtherUpload(rel, v, why) {
  if (v._finding) return v._finding;
  v._finding = (async () => {
    v.altTried = v.altTried || [];
    if (v.alt) v.altTried.push(v.alt);
    else if (!v.dead && !v.bc_yt) {
      MARKED.push([Date.now(), rel, v]);
      api("/api/interact", { type: "dead", album_id: rel.id, video_id: v.id, reason: why }).catch(() => {});
    }
    if (v.altTried.length >= 4) { v.alt = null; v.alt_searched = true; return false; }
    for (let attempt = 0; attempt < 3; attempt++) {
      let j;
      try { j = await api("/api/alt_video", { album_id: rel.id, video_id: v.id, exclude: v.altTried }); }
      catch (e) { j = { alt: null, retry: true }; }
      if (j.alt) {
        v.alt = j.alt; v.alt_title = j.title; v.dead = 0; v.alt_searched = true; refreshSkipped();
        const i = S.items.findIndex(r => r.id === rel.id);
        if (i >= 0 && S.items[i].novideos) { S.items[i].novideos = false; renderRow(i); }
        return true;
      }
      if (!j.retry) { v.alt = null; v.alt_searched = true; return false; }     // YouTube answered: nothing matches
      await new Promise(r => setTimeout(r, 2500 * (attempt + 1)));
    }
    v.alt = null; return false;                     // YouTube never answered: not marked, so it's tried again later
  })();
  try { return await v._finding; } finally { v._finding = null; }
}

// ------------------------------------------------------------ preloading the next track
// While a track plays, work out what comes next and start it, muted and paused, in the hidden player
// (already at the skim point when skimming). Skipping then just swaps players.
const PRE = { player: null, rel: null, v: null, vid: null, ready: false, armed: false, token: 0, idx: null, relCache: {} };
let preT;
function schedulePreload() { clearTimeout(preT); preT = setTimeout(prepareNext, 1200); }
function findOther() { return PLAYERS.find(x => x !== P.yt); }
const PLAYERS = [];
async function prepareNext() {
  if (!S.rel || !P.ytReady) return;
  const token = ++PRE.token;
  let rel = S.rel, k = -1, idx = null;
  if (S.shuffle !== "track") for (let x = S.vidx + 1; x < rel.videos.length; x++) if (canPlay(rel.videos[x], rel)) { k = x; break; }
  if (k < 0) {
    if (PRE.idx == null) { try { PRE.idx = await nextRecordIndex(true); } catch { return; } }
    idx = PRE.idx;
    if (token !== PRE.token) return;
    if (!(await ensureItems(idx))) return;
    const row = S.items[idx]; if (!row) return;
    try { rel = PRE.relCache[row.id] || (PRE.relCache[row.id] = await getRelease(row.id)); } catch { return; }
    if (token !== PRE.token) return;
    const playable = rel.videos.map((v, x) => (canPlay(v, rel) ? x : -1)).filter(x => x >= 0);
    if (!playable.length) return;
    if (PRE.pickRel !== rel.id) { PRE.pickRel = rel.id; PRE.pickK = S.shuffle === "track" ? playable[Math.floor(Math.random() * playable.length)] : playable[0]; }
    k = PRE.pickK;
  }
  const v = rel.videos[k];
  if (!v || (v.file && S.opts.preferFile) || v.stream) return;        // your own files and Bandcamp streams start instantly anyway
  const pl = findOther(); if (!pl) return;
  if ((v.dead || !isYtId(v.id)) && !v.alt) { if (!v.alt_searched) findOtherUpload(rel, v, ""); return; }   // look ahead for another upload
  const yid = v.alt || v.id;
  if (PRE.vid === yid && PRE.player === pl) return;
  PRE.player = pl; PRE.rel = rel; PRE.v = v; PRE.vid = yid; PRE.ready = false; PRE.armed = true;
  if (S.opts.autoGain && S.opts.ytAuto && YTLU[yid] == null)       // measure the next video's loudness in advance
    api("/api/yt_loudness?id=" + encodeURIComponent(yid)).then(j => { if (j.lufs != null) YTLU[yid] = j.lufs; }).catch(() => {});
  try { pl.mute(); pl.loadVideoById({ videoId: yid }); } catch {}
}
function preloadState(pl, st) {
  if (pl !== PRE.player || !PRE.armed) { if (st === YT.PlayerState.PLAYING) try { pl.pauseVideo(); } catch {} return; }
  if (st === YT.PlayerState.PLAYING && !PRE.ready) {
    const d = pl.getDuration() || 0;
    if (S.skim && d) pl.seekTo((S.opts.skimStart / 100) * d, true);
    pl.pauseVideo();
    PRE.ready = true;
  }
}
function cancelPreload() {
  PRE.token++;
  if (PRE.player) { try { PRE.player.stopVideo(); } catch {} }
  Object.assign(PRE, { player: null, rel: null, v: null, vid: null, ready: false, armed: false });
}
function swapToStandby() {
  S.recHeard = true;                          // the next track was already loaded and playable
  const next = PRE.player, old = P.yt, nid = PRE.vid;
  PRE.armed = false; PRE.ready = false; PRE.player = null; PRE.vid = null;
  try { old.stopVideo(); } catch {}
  old._slot.classList.add("standby"); next._slot.classList.remove("standby");
  P.yt = next;
  try { next.unMute(); levelYouTube(next, nid); if (!S.skim) next.seekTo(0, true); next.playVideo(); } catch {}
}
P.au.addEventListener("playing", () => { clearTimeout(P.stallT); S.recHeard = true; });
P.au.addEventListener("play", () => { P.playing = true; updatePlayBtn(); silent.play(); schedulePreload(); });
P.au.addEventListener("pause", () => { P.playing = false; updatePlayBtn(); });
P.au.addEventListener("ended", () => { P.playing = false; nextTrack(true); });
P.au.addEventListener("error", () => {
  if (P.kind === "file" && P.cur && P.streaming) {        // Bandcamp wouldn't stream it: try YouTube for the same track
    clearTimeout(P.stallT); P.au.removeAttribute("src"); P.au.load();
    toast(/^ia:/.test(P.cur.v.id || "") ? "The Archive wouldn't play this file — looking on YouTube" : "Bandcamp wouldn't stream this one — looking on YouTube"); P.cur.v.stream = null; P.cur.v.dead = 1; P.load(P.cur.rel, P.cur.v); return;
  }
  if (P.kind === "file" && P.cur && P.cmp && P.cmp.file) { toast("Couldn't play the downloaded file (moved or deleted?)"); P.playing = false; updatePlayBtn(); return; }
  if (P.kind === "file" && P.cur) { toast("File missing — playing YouTube"); P.cur.v.file = null; P.load(P.cur.rel, P.cur.v); } });

// auto gain for your own files: Web Audio gain to the target loudness, then a limiter so boosts can't clip
const AG = { ctx: null, gain: null };
function ensureGraph() {
  if (IOS) return;              // on iPhone, routing through Web Audio would stop playback when the screen locks
  if (AG.ctx) { if (AG.ctx.state === "suspended") AG.ctx.resume(); return; }
  try {
    AG.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = AG.ctx.createMediaElementSource(P.au);
    AG.gain = AG.ctx.createGain();
    const lim = AG.ctx.createDynamicsCompressor();
    lim.threshold.value = -1.5; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.002; lim.release.value = 0.12;
    src.connect(AG.gain).connect(lim).connect(AG.ctx.destination);
  } catch (e) { console.log("auto gain unavailable", e); AG.ctx = null; }
}
// YouTube can't be boosted past 100%, so to level it, everything plays below full: a video as loud as the
// target plays at full volume, louder ones are turned down (YouTube itself already turns very loud uploads
// down to about -14 LUFS). At the default target of -20, a typical loud video sits at 50% and quieter
// ones get up to 6 dB of headroom.
const YTLU = {};
function ytVolume(id) {
  if (!S.opts.autoGain || !S.opts.ytAuto) return S.opts.ytLevel;
  const lu = YTLU[id];
  const eff = lu == null ? -14 : Math.min(lu, -14);
  return Math.round(Math.max(5, Math.min(S.opts.ytLevel, 100 * Math.pow(10, (S.opts.target - eff) / 20))));
}
function levelYouTube(pl, id) {
  try { pl.setVolume(ytVolume(id)); } catch {}
  if (!S.opts.autoGain || !S.opts.ytAuto || YTLU[id] != null || !id || /^(bc|ia):/.test(id)) return;
  api("/api/yt_loudness?id=" + encodeURIComponent(id)).then(j => {
    if (j.lufs == null) return;
    YTLU[id] = j.lufs;
    try { if (pl.getVideoData && pl.getVideoData().video_id === id) pl.setVolume(ytVolume(id)); } catch {}
  }).catch(() => {});
}
function applyGain(v) {
  ensureGraph();
  let db = 0;
  if (S.opts.autoGain && v && v.file && v.file.lufs != null) {
    db = Math.max(-12, Math.min(12, S.opts.target - v.file.lufs));
    // never boost a track past -1 dB true peak: Digger knows each file's peak, so it can't clip
    if (v.file.peak != null && db > 0) db = Math.max(0, Math.min(db, -1 - v.file.peak));
  }
  if (AG.gain) AG.gain.gain.setTargetAtTime(Math.pow(10, db / 20), AG.ctx.currentTime, 0.02);
  return db;
}

// a silent looping clip keeps this page as the Mac's "now playing" app, so media keys reach us
const silent = (() => {
  const sr = 8000, n = sr, buf = new ArrayBuffer(44 + n * 2), d = new DataView(buf);
  const w = (o, s) => [...s].forEach((ch, i) => d.setUint8(o + i, ch.charCodeAt(0)));
  w(0, "RIFF"); d.setUint32(4, 36 + n * 2, true); w(8, "WAVEfmt "); d.setUint32(16, 16, true); d.setUint16(20, 1, true);
  d.setUint16(22, 1, true); d.setUint32(24, sr, true); d.setUint32(28, sr * 2, true); d.setUint16(32, 2, true);
  d.setUint16(34, 16, true); w(36, "data"); d.setUint32(40, n * 2, true);
  const a = new Audio(URL.createObjectURL(new Blob([buf], { type: "audio/wav" })));
  a.loop = true; a.volume = 0.0001;
  return { play() { if (!IOS) a.play().catch(() => {}); } };
})();
// media keys, the Mac's Now Playing controls and Digger.app all come through here. The same key press can
// arrive twice (from the page and from the app) almost at once, so a repeat within 150 ms is ignored.
// Pressing next twice quickly skips to the next record.
const REMOTE = {};
const REMOTE_DOUBLE_MS = 1500;    // media keys: the second press reaches the page late while the next track loads
function diggerRemote(what) {
  const t = Date.now(), gap = t - (REMOTE[what] || 0);
  if (gap < 150) return;
  REMOTE[what] = t;
  if (what === "next" && gap < REMOTE_DOUBLE_MS) { REMOTE.next = 0; return nextRecord(); }
  if (what === "prev" && gap < REMOTE_DOUBLE_MS) { REMOTE.prev = 0; return $("#b-prevrel").click(); }
  if (what === "toggle") { if (!P.cur) return nextTrack(); P.playing ? P.pause() : P.play(); }
  else if (what === "play") { if (!P.cur) return nextTrack(); P.play(); }
  else if (what === "pause") P.pause();
  else if (what === "next") nextTrack();
  else if (what === "prev") prevTrack();
}
window.diggerRemote = diggerRemote;
// tell Digger.app what's playing, for the Mac's Now Playing (and so media keys come to it)
function tellApp() {
  const h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.digger; if (!h) return;
  const v = S.rel && S.rel.videos[S.vidx];
  try { h.postMessage({ title: v ? v.title : "", artist: v ? v.artist : "", album: S.rel ? S.rel.title : "", playing: !!P.playing,
    duration: P.dur() || 0, position: P.time() || 0, cover: S.rel && S.rel.cover || "" }); } catch {}
}
if ("mediaSession" in navigator) {
  const ms = navigator.mediaSession;
  // The silent clip keeps playing while you're paused (so the keys keep coming to Digger), which makes the
  // browser think we're still playing and send "pause" again for the next key press. So treat both as a
  // toggle based on what the player is really doing, and tell the browser the real state.
  ms.setActionHandler("play", () => diggerRemote("toggle"));
  ms.setActionHandler("pause", () => diggerRemote("toggle"));
  ms.setActionHandler("nexttrack", () => diggerRemote("next"));
  ms.setActionHandler("previoustrack", () => diggerRemote("prev"));
  try { ms.setActionHandler("seekforward", () => P.seek(P.time() + 10)); } catch {}
  try { ms.setActionHandler("seekbackward", () => P.seek(P.time() - 10)); } catch {}
  try { ms.setActionHandler("seekto", e => P.seek(e.seekTime)); } catch {}
}
function updateMediaSession() {
  tellApp();
  if (!("mediaSession" in navigator) || !S.rel) return;
  const v = S.rel.videos[S.vidx];
  navigator.mediaSession.metadata = new MediaMetadata({
    title: v ? v.title : S.rel.title, artist: v ? v.artist : S.rel.artist, album: `${S.rel.title}${S.rel.label ? " · " + S.rel.label : ""}`,
    artwork: S.rel.cover ? [{ src: S.rel.cover, sizes: "600x600" }] : [],
  });
}

// tick: progress bar, skim, play logging
setInterval(() => {
  const t = P.time(), d = P.dur();
  $("#t-cur").textContent = fmtT(t); $("#t-dur").textContent = fmtT(d);
  const pct = d ? (t / d) * 100 : 0;
  $("#fill").style.width = pct + "%"; $("#knob").style.left = pct + "%";
  if (d && "mediaSession" in navigator && navigator.mediaSession.setPositionState) {
    try { navigator.mediaSession.setPositionState({ duration: d, position: Math.min(t, d), playbackRate: 1 }); } catch {}
  }
  if (!P.cur || !P.playing) return;
  if (S.skim && d > 0) {
    const z = $("#skim-zone"), st = (S.opts.skimStart / 100) * d;
    const len = S.opts.skimTimed === false ? d - st : S.opts.skimLen;    // no time limit: from the start point to the end
    z.hidden = S.opts.skimTimed === false;                               // nothing to mark when it just plays on
    z.style.left = (st / d) * 100 + "%"; z.style.width = Math.min(100, (len / d) * 100) + "%";
    if (P.skimArmed) {
      P.skimArmed = false;
      if (t < st - 2) P.seek(st);
      P.skimEnd = S.opts.skimTimed === false ? 0 : Date.now() + S.opts.skimLen * 1000;
    } else if (P.skimEnd && t < 3 && P.lastT >= 5) {
      P.skimEnd = 0; toast("Back to the start — playing this one in full");   // you rewound to the top: don't skim it away
    } else if (P.skimEnd && Date.now() > P.skimEnd) { P.skimEnd = 0; nextTrack(true); }
  }
  P.lastT = t;
  if (!P.loggedPlay) {
    P.startedAt = P.startedAt || Date.now();
    if (t > 0) {
      P.playSecs = (P.playSecs || 0) + 0.25;
      if (P.playSecs >= 8) {
        P.loggedPlay = true; P.playSecs = 0;
        const { rel, v } = P.cur;
        if (!v.played && !rel.yt) { v.played = true; api("/api/interact", { type: "played", album_id: rel.id, video_id: v.id }).catch(() => {}); }
        const row = S.items[S.playIdx]; if (row && row.id === rel.id && !row.played) { row.played = 1; renderRow(S.playIdx); }
      }
    }
  }
}, 250);

// ------------------------------------------------------------ list
function query() {
  const f = S.f, p = new URLSearchParams();
  f.styles.forEach(s => p.append("style", s));
  if (S.mode !== "bc") (f.nostyles || []).forEach(s => p.append("nostyle", s));
  if (S.mode === "ia") { if (f.hide) p.set("hide", f.hide); p.set("ia_coll", f.ia_coll || ""); p.set("ia_sort", f.ia_sort || "downloads"); p.set("page", S.page); p.delete("style_mode"); p.delete("country"); p.delete("label"); p.delete("genre"); return p; }
  p.set("style_mode", f.style_mode);
  for (const k of ["genre", "country", "year_from", "year_to", "label", "artist", "q"]) if (f[k]) p.set(k, f[k]);
  if (S.mode === "live" && f.hide) p.set("hide", f.hide);
  if (S.mode === "local") {
    p.set("status", f.status); p.set("order", f.order); p.set("seed", S.seed);
    if (f.source) p.set("source", f.source);
    if (f.dl) p.set("dl", f.dl);
    p.set("offset", S.offset); p.set("limit", 60);
  } else if (S.mode === "bc") {
    p.delete("style_mode");
    p.set("bc_sort", f.bc_sort || "top"); p.set("bc_format", f.bc_format || ""); p.set("cursor", S.bcCursor || "*");
  } else {
    p.set("format", f.format); p.set("page", S.page);
    if (f.artist_id) p.set("artist_id", f.artist_id); else if (f.label_id) p.set("label_id", f.label_id);
    if (f.live_sort === "shuffle") p.set("page", S.pageOrder ? S.pageOrder[S.pageIdx] : 1);
    else if (f.live_sort) { const [a, b] = f.live_sort.split(":"); p.set("sort", a); p.set("sort_order", b); }
  }
  return p;
}
async function load(reset = true) {
  if (S.similarStack && reset) { S.similarStack = null; S.similarOf = null; $("#similar-crumb").classList.add("hidden"); }
  if (reset) refreshFacetMenus();
  if (reset) { PRE.idx = null; cancelPreload(); S.shuffleSeen.clear(); S.shuffleHist = []; S.items = []; S.offset = 0; S.page = 1; S.pageOrder = null; S.pageIdx = 0; S.bcCursor = null; S.done = false; S.sel = -1; S.playIdx = -1; $("#list").innerHTML = ""; $("#list-wrap").scrollTop = 0; }
  if (S.loading || S.done) return;
  if (S.similarOf && S.similarStack && !reset) return loadMoreSimilar();
  S.loading = true;
  if (reset) S.stopped = false;
  if (!(S.mode === "live" && !reset && S.liveScanning))
    $("#list-more").textContent = S.mode === "live" ? "Searching Discogs…" : S.mode === "bc" ? "Searching Bandcamp…" : S.mode === "ia" ? "Searching the Internet Archive…" : "Loading…";
  S.liveScanning = false;
  try {
    const j = await api((S.mode === "local" ? "/api/browse?" : S.mode === "bc" ? "/api/bandcamp?" : S.mode === "ia" ? "/api/archive?" : "/api/live?") + query());
    const liveShuffle = S.mode === "live" && S.f.live_sort === "shuffle";
    if (liveShuffle) {
      // Discogs can't shuffle, so we do: visit the result pages in random order and shuffle each page
      if (!S.pageOrder) {
        const n = Math.min(j.pages || 1, 200);            // Discogs serves at most 200 pages of 50
        S.pageOrder = shuffled([...Array(n)].map((_, k) => k + 1), S.seed); S.pageIdx = 0;
        if (n > 1 && S.pageOrder[0] !== 1) { S.total = j.total; S.loading = false; return load(false); }
      }
      j.items = shuffled(j.items, S.seed + (S.pageOrder ? S.pageOrder[S.pageIdx] || 0 : 0));
    }
    const start = S.items.length;
    const have = new Set(S.items.map(x => x.id));
    S.items.push(...j.items.filter(x => !have.has(x.id)));
    S.total = j.total;
    if (S.mode === "local") { S.offset += j.items.length; S.done = j.items.length < 60; }
    else if (S.mode === "bc") { S.done = !j.cursor || j.cursor === S.bcCursor; S.bcCursor = j.cursor; }
    else if (liveShuffle) { S.pages = j.pages || 1; S.pageIdx++; S.done = S.pageIdx >= S.pageOrder.length; }
    else { S.pages = j.pages || 1; const cur = j.page || S.page; S.done = cur >= S.pages; S.page = cur + 1; }
    appendRows(start);
    // Discogs can only search one style at a time: with "all of these", its total is the rarest style's, not the match
    $("#count").textContent = S.mode === "live" && j.lead ? (S.done ? `${S.items.length.toLocaleString()} found · checked all ${S.total.toLocaleString()} ${j.lead} records on Discogs`
        : `${S.items.length.toLocaleString()} found so far · checking ${S.total.toLocaleString()} ${j.lead} records for the other styles`)
      : `${S.total.toLocaleString()} records` + (S.mode === "live" && S.total >= 10000 ? " (Discogs shows the first 10,000 — narrow the years)" : "");
    $("#list-more").textContent = S.done ? (S.items.length ? "" :
      (S.mode === "local" && FAC.albums === 0 ? "Your library is empty: switch to Discogs mode (top left) to search all of Discogs. Everything you open, like or download is kept here." : "Nothing matches.")) : "";
    S.liveRun = start === 0 ? 0 : (S.liveRun || 0);
    if (S.mode === "live" && j.lead) S.liveRun += j.items.length;
    if ((S.mode === "live" || S.mode === "ia" || S.mode === "bc") && !S.done && (j.items.length === 0 || (S.mode === "live" && j.lead))) {   // "all of these": go through every page Discogs has (Stop to end it)
      S.loading = false;
      if (S.stopped) { S.done = true; $("#list-more").textContent = `Stopped after page ${j.page || S.page - 1} of ${S.pages} · ${S.items.length} found.`; return; }
      liveProgress(j);
      return load(false);
    }
    if (reset) rememberSearch();
  } catch (e) {
    // Digger restarting (or a blip): wait and carry on from the same page instead of stopping with an error
    if (/Failed to fetch|NetworkError|Load failed/i.test(e.message) && (S.netTries = (S.netTries || 0) + 1) <= 10) {
      $("#list-more").textContent = "Digger is restarting… carrying on in a moment";
      S.loading = false; setTimeout(() => load(false), 3000); return;
    }
    $("#list-more").textContent = "Error: " + e.message;
  }
  S.netTries = 0;
  S.loading = false;
}
// Shown while Digger pages through Discogs for records matching every chosen style
function liveProgress(j) {
  S.liveScanning = true;
  const el = $("#list-more");
  el.innerHTML = `Searching ${S.mode === "ia" ? "the Internet Archive" : S.mode === "bc" ? "Bandcamp" : "Discogs"}… page ${j.page || S.page - 1} of ${S.pages}` +
    (j.lead ? ` (searching ${esc(j.lead)}, checking the other styles)` : "") +
    ` · ${S.items.length} found <a href="#" id="live-stop">Stop</a>`;
  $("#live-stop").onclick = e => { e.preventDefault(); S.stopped = true; el.textContent = "Stopping…"; };
}
function rowHtml(r, i) {
  const flags = [];
  if (r.liked) flags.push(`<span class="l" title="liked tracks">♥${r.liked > 1 ? r.liked : ""}</span>`);
  if (r.files) flags.push(`<span class="d" title="downloaded">⤓${r.files}</span>`);
  if (r.played) flags.push(`<span class="p" title="played">●</span>`);
  if (r.nvideos) flags.push(`<span title="videos">${r.nvideos}▶</span>`);
  if (r.bc_formats && r.bc_formats.length) flags.push(`<span title="physical formats on Bandcamp">${esc(r.bc_formats.join("/"))}</span>`);
  const img = r.cover ? `<img loading="lazy" src="${esc(r.cover)}" alt="" onerror="this.style.visibility='hidden'">` : `<div class="noimg"></div>`;
  const cls = ["rec", i === S.sel ? "sel" : "", i === S.playIdx ? "playing" : "", r.novideos ? "novid" : ""].join(" ");
  return `<div class="${cls}" data-i="${i}">${img}<div style="min-width:0"><div class="rt">${esc(r.artist)} — ${esc(r.title)}</div>
    <div class="rs">${esc(r.label || "")}${r.catno ? " · " + esc(r.catno) : ""}${r.year ? " · " + r.year : ""}${r.country ? " · " + esc(r.country) : ""}</div>
    <div class="rstyles">${esc((r.styles || []).join(", "))}</div></div><div class="rflags">${flags.join("")}</div></div>`;
}
function appendRows(start) {
  const html = S.items.slice(start).map((r, k) => rowHtml(r, start + k)).join("");
  $("#list").insertAdjacentHTML("beforeend", html);
}
function renderRow(i) {
  const el = $(`#list .rec[data-i="${i}"]`); if (!el || !S.items[i]) return;
  el.outerHTML = rowHtml(S.items[i], i);
}
function select(i, scroll = true) {
  const old = S.sel; S.sel = i; renderRow(old); renderRow(i);
  if (scroll) { const el = $(`#list .rec[data-i="${i}"]`); if (el) el.scrollIntoView({ block: "nearest" }); }
}
$("#list").addEventListener("click", e => {
  const el = e.target.closest(".rec"); if (!el) return;
  const i = +el.dataset.i; select(i, false); playRecord(i);
  if (isPhone()) openDeck(true);
});
$("#list-wrap").addEventListener("scroll", () => {
  const w = $("#list-wrap");
  if (S.quietScroll && Date.now() < S.quietScroll) return;
  if (w.scrollTop + w.clientHeight > w.scrollHeight - 600) load(false);
});

// ------------------------------------------------------------ playback flow
// An artist's or label's releases: in Discogs mode (all formats, oldest first) so it's the whole
// discography, not just what's in your library
async function discography(kind, name) {
  name = (name || "").replace(/\s*\(\d+\)$/, "").replace(/\*$/, "").trim();
  if (!name || /^(various|various artists|not on label.*)$/i.test(name)) return toast(`No ${kind} page for "${name}"`);
  let id = null;
  const rel = S.shown || S.rel;
  if (FAC.token && rel && !/^(bc|ia):/.test(String(rel.id))) {
    try { id = (await api(`/api/entity?${new URLSearchParams({ release: rel.id, kind, name })}`)).id; } catch {}
  }
  if (FAC.token) S.mode = "live";
  else if (S.mode === "bc" || S.mode === "ia") S.mode = "local";
  S.f = Object.assign(S.f, { styles: [], genre: "", country: "", label: kind === "label" ? name : "", artist: kind === "artist" ? name : "",
    q: "", year_from: "", year_to: "", status: "all", source: "", format: "", live_sort: "year:asc" });
  delete S.f.artist_id; delete S.f.label_id;
  if (id) S.f[kind + "_id"] = id;
  syncFilters(); load();
  toast(`${kind === "label" ? "Label" : "Artist"}: ${name}${S.mode === "live" ? (id ? " · every release, oldest first" : " · name search, all formats") : ""}`);
}
async function getRelease(id) { return api(`/api/release/${id}`); }
async function ensureItems(i) { while (i >= S.items.length && !S.done) { await load(false); if (S.loading) break; } return i < S.items.length; }

async function playRecord(i, fromEnd = false, auto = false) {
  if (!(await ensureItems(i))) { toast("End of the list"); return; }
  const row = S.items[i];
  PRE.idx = null;                              // any "next record" worked out earlier is now out of date
  const old = S.playIdx; S.playIdx = i; renderRow(old); select(i);
  S.recManual = !auto; S.recHeard = false;      // picked by you, and nothing heard from it yet
  $("#np-title").textContent = `${row.artist} — ${row.title}`; $("#np-sub").textContent = "Loading…";
  let rel;
  try { rel = PRE.relCache[row.id] || await getRelease(row.id); } catch (e) { toast(e.message); return; }
  delete PRE.relCache[row.id];
  if (S.playIdx !== i) return;               // user moved on while loading
  // Discogs didn't answer (usually its 60-requests-a-minute limit): the record may well have videos,
  // so wait and ask again instead of treating it as having none
  for (let tries = 0; rel.error && !rel.videos.length && tries < 3; tries++) {
    toast(`${String(row.id).startsWith("bc:") ? "Bandcamp" : String(row.id).startsWith("ia:") ? "The Internet Archive" : "Discogs"} is busy — waiting to load ${row.artist} — ${row.title}…`, 4000);
    await new Promise(r => setTimeout(r, 5000 * (tries + 1)));
    if (S.playIdx !== i) return;
    try { rel = await getRelease(row.id); } catch (e) {}
  }
  if (rel.error && !rel.videos.length) { toast(`Couldn't load this record from ${String(row.id).startsWith("bc:") ? "Bandcamp" : String(row.id).startsWith("ia:") ? "the Internet Archive" : "Discogs"}: ${rel.error}`, 5000); return; }
  const playable = rel.videos.map((v, k) => (canPlay(v, rel) ? k : -1)).filter(k => k >= 0);
  row.nvideos = rel.videos.length;
  if (!rel.videos.length && !rel.error && !rel.videos_searched) {
    // no videos on Discogs: look for the tracks on YouTube by artist and title
    toast(`No videos on Discogs for ${row.title} — searching YouTube for its tracks…`, 6000);
    try {
      const f = await api("/api/find_videos", { album_id: row.id });
      if (S.playIdx !== i) return;
      if (f.found) { rel = await getRelease(row.id); toast(`Found ${f.found} track${f.found > 1 ? "s" : ""} on YouTube`); }
    } catch (e) { console.log("find videos", e); }
    if (S.playIdx !== i) return;
  }
  let playable2 = rel.videos.map((v, k) => (canPlay(v, rel) ? k : -1)).filter(k => k >= 0);
  if (!playable2.length) {
    // every track was marked "looked, nothing there" at some point: look once more now before giving up on the
    // record (a search can come back short, and new uploads appear). One fresh look per record per session.
    const stale = rel.videos.filter(v => !v.file && !v.stream && !v._fresh && !v.alt);
    if (stale.length) { stale.forEach(v => { v._fresh = true; v.alt_searched = false; }); playable2 = rel.videos.map((v, k) => (canPlay(v, rel) ? k : -1)).filter(k => k >= 0); }
  }
  playable.splice(0, playable.length, ...playable2);
  if (!playable.length) {
    row.novideos = true; renderRow(i); S.shuffleSeen.add(row.id);
    if (auto) { setTimeout(async () => playRecord(await nextRecordIndex(), false, true), 150); }   // playing through: skip it
    else { S.shown = rel; renderDeck(); toast("Nothing on this record will play, but here's its info"); }  // you picked it: show it
    return;
  }
  S.rel = rel; S.shown = rel;
  if (row.novideos) { row.novideos = false; renderRow(i); }      // something plays now (another upload was found)
  if (S.shuffle !== "off") { S.shuffleSeen.add(row.id); S.shuffleHist.push(i); }
  const preK = PRE.pickRel === rel.id ? PRE.pickK : null; PRE.pickRel = null;
  playVideo(fromEnd ? playable[playable.length - 1] :
    preK != null && playable.includes(preK) ? preK :
    S.shuffle === "track" ? playable[Math.floor(Math.random() * playable.length)] : playable[0]);
  if (S.mode === "live") {
    const ids = S.items.slice(i + 1, i + 3).map(r => r.id);
    if (ids.length) api("/api/prefetch", { ids }).catch(() => {});
  }
}
function playVideo(k) {
  const rel = S.rel, v = rel.videos[k]; if (!v) return;
  S.vidx = k; P.playSecs = 0;
  P.load(rel, v);
  $("#np-cover").src = rel.cover || ""; $("#np-cover").style.visibility = rel.cover ? "visible" : "hidden";
  $("#np-title").textContent = `${v.artist} — ${v.title}`;
  $("#np-sub").textContent = `${rel.title}${rel.label ? " · " + rel.label : ""}${rel.year ? " · " + rel.year : ""}`;
  $("#b-like").classList.toggle("on", !!v.liked); $("#b-like").textContent = v.liked ? "♥" : "♡";
  updateMediaSession();
  if (S.shown && S.shown.id === rel.id) { renderDeck(); keepTrackInView(); }
}
// keep the playing track visible in the deck (the video stays pinned at the top), unless you've just
// been scrolling it yourself
let deckTouched = 0;
["wheel", "touchmove"].forEach(ev => $("#deck").addEventListener(ev, () => { deckTouched = Date.now(); }, { passive: true }));
let deckRelId = null;
function keepTrackInView() {
  const newRel = S.rel && S.rel.id !== deckRelId; deckRelId = S.rel && S.rel.id;
  if (newRel) {                                    // a new record: back to the top, so you see what it is
    const deck = $("#deck");
    const el = $("#rel .vid.on");
    requestAnimationFrame(() => {
      deck.scrollTo({ top: 0, behavior: "smooth" });
      const first = S.rel.videos.findIndex(v => canPlay(v));
      if (el && S.vidx > first) setTimeout(() => { deckTouched = 0; keepTrackInViewNow(); }, 450);   // started mid-record
    });
    return;
  }
  if (Date.now() - deckTouched < 8000) return;
  keepTrackInViewNow();
}
function keepTrackInViewNow() {
  requestAnimationFrame(() => {
    const deck = $("#deck"), el = $("#rel .vid.on"); if (!el) return;
    const d = deck.getBoundingClientRect(), r = el.getBoundingClientRect();
    const pinned = getComputedStyle($("#screen")).position === "sticky" ? $("#screen").getBoundingClientRect().bottom : d.top;
    const room = d.bottom - pinned;
    if (r.top >= pinned + 8 && r.bottom <= d.bottom - 8) return;            // already visible
    deck.scrollBy({ top: r.top - pinned - room / 3, behavior: "smooth" });   // a third of the way down the space
  });
}
// shuffle: off | rec (random record, its tracks in order) | track (one random track from a random record)
function addItem(it) {
  const k = S.items.findIndex(x => x.id === it.id);
  if (k >= 0) return k;
  S.items.push(it); appendRows(S.items.length - 1);
  S.quietScroll = Date.now() + 1500;          // jumping to it scrolls to the bottom: don't load more pages for that
  return S.items.length - 1;
}
function filterForServer() {
  const f = S.f, filter = { status: f.status, style_mode: f.style_mode, style: f.styles, nostyle: f.nostyles || [] };
  for (const k of ["genre", "country", "year_from", "year_to", "label", "artist", "q", "source", "dl"]) if (f[k]) filter[k] = f[k];
  // "liked tracks only": shuffle only lands on records with tracks you've liked
  if (S.likedOnly && S.mode === "local" && (!f.status || f.status === "all")) filter.status = "liked";
  return filter;
}
function pickLoaded() {
  const lo = S.likedOnly && S.mode === "local" && S.items.some(r => r.liked);
  const left = S.items.map((r, i) => i).filter(i => !S.shuffleSeen.has(S.items[i].id) && !S.items[i].novideos && (!lo || S.items[i].liked));
  if (!left.length) { S.shuffleSeen.clear(); toast("Played everything here — reshuffling"); return S.items.length ? Math.floor(Math.random() * S.items.length) : 0; }
  return left[Math.floor(Math.random() * left.length)];
}
// shuffle picks from the whole search, not just the pages already loaded
async function nextRecordIndex(forPreload = false) {
  if (!forPreload && PRE.idx != null) { const i = PRE.idx; PRE.idx = null; return i; }   // the one already preloaded
  if (S.shuffle === "off") {
    // "liked tracks only": carry on to the next record that has some
    if (S.likedOnly && S.mode === "local") for (let i = S.playIdx + 1; i < S.items.length; i++) if (S.items[i].liked) return i;
    return S.playIdx + 1;
  }
  try {
    if (S.similarStack) {                                     // "more like this" list: shuffle what's there, topping it up
      if (S.similarOf && !S.done && S.items.filter(r => !S.shuffleSeen.has(r.id)).length < 10) await load(false);
      return pickLoaded();
    }
    if (S.mode === "local") {
      const j = await api("/api/random", { filter: filterForServer(), exclude: [...S.shuffleSeen] });
      if (j.item) return addItem(j.item);
      if (j.total === 0 && S.shuffleSeen.size) { S.shuffleSeen.clear(); toast("Played everything here — reshuffling"); return nextRecordIndex(); }
      return pickLoaded();
    }
    // Discogs: jump to a random page of the results, then a random record on it
    const pages = Math.min(S.pages || 1, 200);
    for (let tries = 0; tries < 4; tries++) {
      const q = query(); q.set("page", 1 + Math.floor(Math.random() * pages));
      const j = await api("/api/live?" + q);
      const fresh = j.items.filter(it => !S.shuffleSeen.has(it.id) && !it.novideos);
      if (fresh.length) return addItem(fresh[Math.floor(Math.random() * fresh.length)]);
    }
  } catch (e) { console.log("shuffle", e); }
  return pickLoaded();
}
function prevRecordIndex() {
  if (S.shuffle === "off") return S.playIdx - 1;
  S.shuffleHist.pop();                       // the one playing now
  return S.shuffleHist.length ? S.shuffleHist.pop() : -1;
}
async function nextRecord() { playRecord(await nextRecordIndex()); }   // you moved there: it stays, even if nothing plays
function prevRecord() { const i = prevRecordIndex(); if (i >= 0) playRecord(i); }
function nextTrack(auto = false) {
  if (!S.rel) { if (S.items.length) { if (S.shuffle !== "off") nextRecord(); else playRecord(Math.max(0, S.sel)); } return; }
  const vs = S.rel.videos;
  if (S.shuffle !== "track") for (let k = S.vidx + 1; k < vs.length; k++) if (canPlay(vs[k])) return playVideo(k);
  // a record you went to yourself where nothing would play: stay on it so you can read it
  if (auto && S.recManual && !S.recHeard) { S.shown = S.rel; renderDeck(); return toast("Nothing on this record will play, but here's its info", 3500); }
  nextRecordIndex().then(i => playRecord(i, false, true));      // always carry on: the next track, then the next record
}
function prevTrack() {
  if (!S.rel) return;
  if (P.time() > 5 && !S.skim) return P.seek(0);
  const vs = S.rel.videos;
  if (S.shuffle !== "track") for (let k = S.vidx - 1; k >= 0; k--) if (canPlay(vs[k])) return playVideo(k);
  if (S.shuffle !== "off") return prevRecord();
  if (S.playIdx > 0) playRecord(S.playIdx - 1, true);
}
function setShuffle(m) {
  S.shuffle = m; store.set("shuffle", m);
  if (typeof PRE !== "undefined") { PRE.idx = null; cancelPreload(); schedulePreload(); }
  const b = $("#b-shuffle");
  b.classList.toggle("on", m !== "off");
  b.textContent = m === "track" ? "⤮ TRK" : "⤮";
  b.title = { off: "Shuffle: off (X)", rec: "Shuffle: records — random record, tracks in order (X)", track: "Shuffle: tracks — one random track from each random record (X)" }[m];
}
// only one Digger window or tab plays at a time: starting playback here pauses any other one (it notices
// within a few seconds), so media keys and the Now Playing controls never drive two players
const PAGE_ID = Math.random().toString(36).slice(2, 10);
let claimed = false;
function otherPlayer(owner) {
  if (owner && owner !== PAGE_ID && P.playing) {
    P.pause(); claimed = false;
    toast("Paused here: Digger started playing in another window or tab", 6000);
  }
}
function updatePlayBtn() {
  if (P.playing && !claimed) { claimed = true; api("/api/claim", { id: PAGE_ID }).catch(() => { claimed = false; }); }
  if (!P.playing) claimed = false;
  $("#b-play").textContent = P.playing ? "❚❚" : "▶";
  tellApp();
  if ("mediaSession" in navigator) try { navigator.mediaSession.playbackState = P.playing ? "playing" : "paused"; } catch {}
}

// ------------------------------------------------------------ phone remote
// Digger on the phone can drive this page: the page waits on the server for commands (the request is held
// open until one comes) and tells it what's playing, so the phone can show it and its tracks.
const RM = { seq: -1, sig: "", sent: 0 };
async function remoteLoop() {
  for (;;) {
    try {
      const j = await api(`/api/remote_cmds?id=${PAGE_ID}&after=${RM.seq}`);
      RM.seq = j.seq;
      for (const c of j.cmds) await remoteDo(c);
    } catch { await new Promise(r => setTimeout(r, 5000)); }
  }
}
async function remoteDo(c) {
  try {
    if (c.cmd === "toggle" || c.cmd === "play" || c.cmd === "pause") diggerRemote(c.cmd);
    else if (c.cmd === "next") nextTrack();
    else if (c.cmd === "prev") prevTrack();
    else if (c.cmd === "nextrec") await nextRecord();
    else if (c.cmd === "prevrec") $("#b-prevrel").click();
    else if (c.cmd === "like") { if (S.rel && S.rel.videos[S.vidx]) await toggleLike(S.rel, S.rel.videos[S.vidx]); }
    else if (c.cmd === "seek") { if (P.cur) P.seek(Math.max(0, +c.t || 0)); }
    else if (c.cmd === "track") {
      let rel = S.rel && String(S.rel.id) === String(c.album_id) ? S.rel : await getRelease(c.album_id);
      let k = rel.videos.findIndex(v => v.id === c.video_id); if (k < 0) k = 0;
      if (!rel.videos[k]) return toast("Nothing to play on that record");
      S.rel = rel; S.shown = rel; P.startAt = 0; playVideo(k); renderDeck();
      toast(`From your phone: ${rel.videos[k].artist || rel.artist} — ${rel.videos[k].title}`, 3000);
    }
  } catch (e) { console.log("remote", e); }
  setTimeout(() => remoteTell(true), 400);
}
function remoteTell(force) {
  if (!P.cur || !S.rel) return;
  const rel = S.rel, v = rel.videos[S.vidx] || {};
  const state = { album_id: rel.id, video_id: v.id, title: v.title || "", artist: v.artist || rel.artist || "", release: rel.title || "",
    cover: rel.cover || "", liked: !!v.liked, playing: !!P.playing, file: P.kind === "file",
    tracks: rel.videos.map(x => ({ id: x.id, title: x.title || x.yt_title || "", pos: x.position || "", liked: !!x.liked, ok: canPlay(x, rel) })) };
  const sig = JSON.stringify(state);
  if (!force && sig === RM.sig && Date.now() - RM.sent < (P.playing ? 5000 : 30000)) return;
  RM.sig = sig; RM.sent = Date.now();
  state.t = P.time() || 0; state.d = P.dur() || 0;
  api("/api/remote_now", { id: PAGE_ID, state }).catch(() => {});
}
setInterval(() => remoteTell(false), 1500);
remoteLoop();

// ------------------------------------------------------------ deck (release panel)
// File / YouTube for a track you've downloaded: which one plays (this track only; the default is in Settings)
function srcSwitch(v, k) {
  const online = /^bc:/.test(v.id || "") ? "Bandcamp" : /^ia:/.test(v.id || "") ? "Archive" : "YouTube";
  if (/^(bc|ia):/.test(v.id || "") && !v.stream) return "";
  const file = v.prefer ? v.prefer === "file" : S.opts.preferFile;
  return `<span class="srcsw" role="group" aria-label="Play from"><button type="button" data-src="${k}" data-to="file" class="${file ? "on" : ""}" title="Play your downloaded file">File</button><button type="button" data-src="${k}" data-to="online" class="${file ? "" : "on"}" title="Play the ${online} version">${online}</button></span>`;
}
function setSource(v, to) {
  v.prefer = to;
  if (P.cur && P.cur.v === v) { P.startAt = P.time(); P.load(P.cur.rel, v); }   // carry on from the same point
  renderDeck(); playerExtras();
}
// a delete button needs a second press within 4 s: -> true on that second press
function armDelete(b, reset) {
  if (b.classList.contains("sure")) { clearTimeout(b._t); return true; }
  b.classList.add("sure"); b._html = b.innerHTML; b.innerHTML = "Delete?";
  clearTimeout(b._t); b._t = setTimeout(() => { b.classList.remove("sure"); b.innerHTML = b._html; if (reset) reset(); }, 4000);
  return false;
}
async function deleteDownload(rel, v) {
  const r = await api("/api/delete_download", { album_id: rel.id, video_id: v.id });
  if (r.error) return toast(r.error, 5000);
  const playing = P.cur && P.cur.v === v && P.kind === "file";
  v.file = null; v.prefer = null;
  if (playing) { P.startAt = P.time(); P.load(P.cur.rel, v); }
  toast("Download moved to the Trash", 2500);
  renderDeck(); playerExtras();
}
// the player bar's File/online switch and delete button, for the track that's playing
function playerExtras() {
  const v = P.cur && P.cur.v, has = !!(v && v.file && !P.cmp);
  const online = v && /^bc:/.test(v.id || "") ? "BANDCAMP" : v && /^ia:/.test(v.id || "") ? "ARCHIVE" : "YOUTUBE";
  const canOnline = has && !(/^(bc|ia):/.test(v.id || "") && !v.stream);
  $("#b-src").hidden = !canOnline; $("#b-del").hidden = !has;
  if (has) {
    const file = v.prefer ? v.prefer === "file" : S.opts.preferFile;
    $("#b-src").textContent = file ? "FILE" : online;
    $("#b-src").classList.toggle("on", file);
    $("#b-src").title = file ? `Playing your downloaded file - click for the ${online.toLowerCase()} version` : "Playing online - click for your downloaded file";
    const d = $("#b-del"); if (d.classList.contains("sure")) { d.classList.remove("sure"); d.innerHTML = d._html || d.innerHTML; }
  }
}
$("#b-src").onclick = () => { const v = P.cur && P.cur.v; if (!v) return; const file = v.prefer ? v.prefer === "file" : S.opts.preferFile; setSource(v, file ? "online" : "file"); };
$("#b-del").onclick = () => { const v = P.cur && P.cur.v; if (!v || !armDelete($("#b-del"))) return; deleteDownload(P.cur.rel, v); };
function renderDeck() {
  const r = S.shown; if (!r) { $("#rel").innerHTML = ""; return; }
  if (r.yt) return renderYtDeck(r);
  const isPlaying = S.rel && S.rel.id === r.id;
  const lo = likedOnlyOn(r), hiddenN = lo ? r.videos.filter(v => !v.liked).length : 0;
  const vids = r.videos.map((v, k) => lo && !v.liked ? "" : `
    <div class="vid ${isPlaying && k === S.vidx ? "on" : ""} ${v.dead && v.alt_searched ? "dead" : ""}" data-k="${k}">
      <span class="pos">${esc(v.position || "")}</span>
      <div style="min-width:0"><div class="vt">${esc(v.title)}${v.whole ? ` <span class="wholetag" title="${esc("Looks like the whole record: " + v.whole + ". Downloading it gets the whole release, split into its tracks")}">whole release</span>` : ""}</div><div class="va">${esc(v.artist)}${v.found ? ` · <i title="Not on Discogs: found by searching YouTube for this track">🔎 ${esc(v.yt_title || "found on YouTube")}</i>` : v.alt ? ` · <i title="The record's own video is gone; this is another upload">↻ ${esc(v.alt_title || "other upload")}</i>` : v.yt_title && v.yt_title !== v.title ? " · <i>" + esc(v.yt_title) + "</i>" : ""}</div></div>
      <div class="vb">${v.file ? srcSwitch(v, k) : ""}${v.file ? `<span class="file" title="${esc(v.file.path)}">⤓ ${esc(v.file.format || "")}${verMark(v.file.verified)}</span>` : jobBadge(v.job)}${v.seconds ? fmtT(v.seconds) : ""}
        ${v.file ? `<button class="vdel" data-del="${k}" title="Delete this download (it goes to the Trash)" aria-label="Delete download"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg></button>` : ""}
        ${v.file ? "" : `<button class="grab" data-grab="${k}" title="Download this track">⤓</button>`}
        <button class="vweb" data-web="${k}" title="Who plays this track (DJ web)" aria-label="Who plays this track"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="5" cy="6" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="12" cy="19" r="2"/><circle cx="12" cy="11" r="2"/><path d="M7 7l3.5 3M17 7l-3.5 3M12 13v4"/></svg></button>
        <button class="heart ${v.liked ? "on" : ""}" data-like="${k}" title="Like">${v.liked ? "♥" : "♡"}</button></div>
    </div>`).join("");
  const byRole = {};
  (r.credits || []).forEach(c => { (byRole[c.role] = byRole[c.role] || new Set()).add(c.name); });
  const credits = Object.entries(byRole).slice(0, 14).map(([role, ns]) =>
    `${esc(role)}: ${[...ns].map(n => `<b data-credit="${esc(n)}">${esc(n)}</b>`).join(", ")}`).join("<br>");
  $("#rel").innerHTML = `
    <div class="rh">${r.cover ? `<img src="${esc(r.cover)}" alt="" onerror="this.style.visibility='hidden'">` : `<div class="noimg"></div>`}
      <div><div class="a"><span class="alink" data-artist="${esc(r.artist || "")}" title="All releases by this artist">${esc(r.artist)}</span></div><h2>${esc(r.title)}</h2>
      <div class="meta"><span class="tag" data-label="${esc(r.label || "")}" title="All releases on this label">${esc(r.label || "—")}</span> ${esc(r.catno || "")} · ${r.year || "?"} · ${esc(r.country || "")}<br>
        ${esc(r.format || "")}<br>
        ${r.have ? `${r.have} have · ${r.want} want · ` : ""}${r.archive ? `<a href="${esc(r.archive)}" target="_blank">Internet Archive ↗</a>` : r.bandcamp ? `<a href="${esc(r.bandcamp)}" target="_blank">Bandcamp ↗</a>` : r.found_on ? foundOn(r) : `<a href="${r.discogs}" target="_blank">Discogs ↗</a>`}
        ${(r.sources || []).map(s => ` · from ${esc(s.name)}`).join("")}</div>
      <div class="tags">${(r.styles || []).map(s => `<span class="tag" data-style="${esc(s)}">${esc(s)}</span>`).join("")}</div></div></div>
    <div class="relgrab"><button class="tiny" id="grab-release">⤓ Download whole release (Shift+G)</button>${jobBadge(r.release_job)}
      ${r.videos.some(v => v.file) ? `<button class="tiny" id="tidy-release" title="Rewrite tags for Rekordbox, rename the files and add the cover">Fix tags, names &amp; artwork</button>` : ""}</div>
    <div class="buy">Buy: ${buyLinks(r)}</div>
    ${isPlaying && P.cur && P.cur.rel === r && !r.bandcamp && !r.archive ? `<p><button class="tiny" id="yt-context" title="Carry on with the YouTube playlist this video is in, or else the uploader's other videos">▶ Play on from this video's YouTube playlist / channel</button></p>` : ""}
    ${r.error ? `<p class="muted">Couldn't refresh from ${r.archive ? "the Internet Archive" : r.bandcamp ? "Bandcamp" : "Discogs"}: ${esc(r.error)}</p>` : ""}
    <h4>${r.bandcamp || r.archive ? "Tracks" : "Videos"}${S.mode === "local" ? ` <button class="tiny${S.likedOnly ? " on" : ""}" id="liked-only" title="Show and play only the tracks you've liked, on records that have any">♥ Liked tracks only</button>${hiddenN ? ` <span class="muted lkhidden">${hiddenN} other track${hiddenN === 1 ? "" : "s"} hidden</span>` : ""}` : ""}</h4><div class="vids">${vids || `<p class="muted">${r.archive ? "No audio files the Archive will play." : r.bandcamp ? "No tracks Bandcamp will stream." : "No videos on Discogs for this record."}</p>`}</div>
    ${r.tracks.length ? `<h4>Tracklist</h4><div class="tl">${r.tracks.map(t => `<div>${esc(t.position)} ${esc(t.artist ? t.artist + " – " : "")}${esc(t.title)} ${t.duration ? `<span class="muted">${esc(t.duration)}</span>` : ""}</div>`).join("")}</div>` : ""}
    ${credits ? `<h4>Credits</h4><div class="credits">${credits}</div>` : ""}
    <h4>More like this <button class="tiny" id="sim-all">open as list (M)</button> ${r.bandcamp || r.archive ? "" : `<button class="tiny" id="owners-all" title="Records from the collections of Discogs members who own this one">owners' collections (O)</button>`}</h4><div class="sim" id="sim"><span class="muted">…</span></div>`;
  loadSimilarStrip(r.id);
}
let simFor = null;
const SIM = { id: null, n: 0, busy: false, done: false, seen: new Set() };
function simCard(s) {
  return `<div class="simc${s.novideos ? " novid" : ""}" data-id="${s.id}" title="${esc(s.artist)} — ${esc(s.title)}">
      ${s.cover ? `<img loading="lazy" src="${esc(s.cover)}" alt="" onerror="this.style.visibility='hidden'">` : `<div class="noimg"></div>`}
      <div>${esc(s.title)}</div><div class="muted">${esc(s.artist)}</div></div>`;
}
async function loadSimilarStrip(id) {
  if (simFor === id && $("#sim").dataset.ok) return;
  if (simFor === id && SIM.html) {                 // the panel was redrawn (a like, a download): keep what was loaded
    $("#sim").innerHTML = SIM.html; $("#sim").dataset.ok = 1;
    if (SIM.done) $("#sim").insertAdjacentHTML("afterend", `<p class="muted small simend">That's everything close in your library.</p>`);
    return;
  }
  simFor = id; Object.assign(SIM, { id, n: 0, busy: false, done: false, seen: new Set(), html: "" });
  try {
    const items = await api(`/api/similar/${id}?limit=12`);
    if (simFor !== id) return;
    $("#sim").dataset.ok = 1;
    items.forEach(s => SIM.seen.add(s.id)); SIM.n = items.length; SIM.done = items.length < 12;
    $("#sim").innerHTML = items.map(simCard).join("") || '<span class="muted">Nothing close in your database yet.</span>';
    SIM.html = $("#sim").innerHTML;
    simMore();
  } catch { $("#sim").innerHTML = ""; }
}
// scrolling the panel down adds more, closest first, until nothing close is left
async function simMore() {
  const deck = $("#deck"), sim = $("#sim");
  if (!sim || SIM.busy || SIM.done || !SIM.id || !sim.dataset.ok) return;
  if (deck.scrollTop + deck.clientHeight < deck.scrollHeight - 500) return;
  SIM.busy = true; const id = SIM.id;
  try {
    const items = await api(`/api/similar/${id}?limit=24&offset=${SIM.n}`);
    if (SIM.id !== id) return;
    SIM.n += items.length; if (items.length < 24) SIM.done = true;
    const fresh = items.filter(s => !SIM.seen.has(s.id)); fresh.forEach(s => SIM.seen.add(s.id));
    sim.insertAdjacentHTML("beforeend", fresh.map(simCard).join("")); SIM.html = sim.innerHTML;
    if (SIM.done) sim.insertAdjacentHTML("afterend", `<p class="muted small simend">That's everything close in your library.</p>`);
  } catch {} finally { SIM.busy = false; }
  if (!SIM.done) setTimeout(simMore, 50);
}
$("#deck").addEventListener("scroll", () => simMore(), { passive: true });
function verMark(v) { return v === 1 ? ' <span class="ver1" title="matches the YouTube audio">✓</span>' : v === 0 ? ' <span class="ver0" title="unsure match">?</span>' : v === -1 ? ' <span class="ver-1" title="does not match the YouTube audio">✗</span>' : ""; }
function jobBadge(j) {
  if (!j) return "";
  const label = { queued: "queued", waiting: "waiting", searching: "searching", downloading: j.progress ? `${Math.round(j.progress)}%` : "downloading",
    verifying: "checking", done: "done", notfound: "not found", failed: "failed", check: "check", choose: "pick a file", split: "searching per track", wrong: "wrong track" }[j.status] || j.status;
  const bar = j.status === "downloading" ? `<span class="vbar"><i style="width:${Math.max(2, j.progress || 0)}%"></i></span>` : "";
  return j.id ? `<button type="button" class="st ${j.status} vjob" data-job="${j.id}" title="${esc((j.error ? j.error + " · " : "") + "Show this in Downloads")}">${esc(label)}</button>${bar}`
    : `<span class="st ${j.status} vjob${j.cleared ? " cleared" : ""}" title="${esc((j.error || "") + (j.cleared ? " (taken off the Downloads list)" : ""))}">${esc(label)}</span>${bar}`;
}
// a DJ web record: where its details came from (Discogs, else Bandcamp, Deezer, Apple Music, MusicBrainz)
function foundOn(r) {
  const f = r.found_on;
  if (f.looking) { if (foundOn.poll !== r.id) { foundOn.poll = r.id; setTimeout(() => webInfoAgain(r.id), 4000); } return `<span class="muted">Looking it up on Discogs, Bandcamp, Deezer, Apple Music and MusicBrainz…</span>`; }
  if (f.none) return `<span class="muted">Not on Discogs, Bandcamp, Deezer, Apple Music or MusicBrainz</span>`;
  return `<a href="${esc(f.url || "#")}" target="_blank">${esc(f.src)} ↗</a>${f.release ? ` <span class="muted">· from ${esc(f.release)}</span>` : ""}`;
}
async function webInfoAgain(id, n = 0) {
  if (!S.shown || S.shown.id !== id) return;
  let rel; try { rel = await api(`/api/release/${id}?fetch=0`); } catch { return; }
  if (!S.shown || S.shown.id !== id) return;
  if (rel.found_on && rel.found_on.looking) { if (n < 8) setTimeout(() => webInfoAgain(id, n + 1), 4000); else foundOn.poll = null; return; }
  foundOn.poll = null;
  for (const k of ["found_on", "cover", "year", "label", "catno", "country", "styles", "discogs"]) S.shown[k] = rel[k];
  if (S.rel && S.rel.id === id) Object.assign(S.rel, { cover: rel.cover, year: rel.year, label: rel.label, styles: rel.styles, found_on: rel.found_on, discogs: rel.discogs });
  renderDeck();
  if (P.cur && P.cur.rel && P.cur.rel.id === id && rel.cover) { $("#np-cover").src = rel.cover; $("#np-cover").style.visibility = "visible"; }
}
function buyLinks(r) {
  const q = encodeURIComponent(`${r.artist} ${r.title}`.replace(/\s*\(\d+\)/g, ""));
  if (String(r.id).startsWith("web:")) return [["Bandcamp", `https://bandcamp.com/search?q=${q}`], ["Beatport", `https://www.beatport.com/search?q=${q}`],
    ["Traxsource", `https://www.traxsource.com/search?term=${q}`], ["Juno (vinyl)", `https://www.juno.co.uk/search/?q%5Ball%5D%5B%5D=${q}`],
    ["Discogs", r.discogs ? r.discogs.replace("/release/", "/sell/release/") : `https://www.discogs.com/search/?q=${q}&type=all`]].map(([n, u]) => `<a href="${esc(u)}" target="_blank">${n}</a>`).join("");
  if (r.archive) return [["Internet Archive", r.archive], ["Discogs", `https://www.discogs.com/search/?q=${q}&type=all`], ["Bandcamp", `https://bandcamp.com/search?q=${q}`]]
    .map(([n, u]) => `<a href="${esc(u)}" target="_blank">${n}</a>`).join("");
  if (r.bandcamp) return [["Bandcamp", r.bandcamp], ["Discogs", `https://www.discogs.com/search/?q=${q}&type=all`], ["Beatport", `https://www.beatport.com/search?q=${q}`],
    ["Traxsource", `https://www.traxsource.com/search?term=${q}`], ["Juno (vinyl)", `https://www.juno.co.uk/search/?q%5Ball%5D%5B%5D=${q}`]].map(([n, u]) => `<a href="${esc(u)}" target="_blank">${n}</a>`).join("");
  return [["Bandcamp", `https://bandcamp.com/search?q=${q}`], ["Beatport", `https://www.beatport.com/search?q=${q}`],
    ["Traxsource", `https://www.traxsource.com/search?term=${q}`], ["Juno (vinyl)", `https://www.juno.co.uk/search/?q%5Ball%5D%5B%5D=${q}`], ["Discogs market", `https://www.discogs.com/sell/release/${r.id}`]]
    .map(([n, u]) => `<a href="${u}" target="_blank">${n}</a>`).join("");
}
// ------------------------------------------------------------ playing on from a YouTube playlist / channel
// The playing video's uploader: the playlist of theirs it's in (else all their uploads) becomes a temporary
// tracklist in the deck. Next/previous work through it; "Back to Digger" returns to your records.
function renderYtDeck(r) {
  const isPlaying = S.rel === r;
  $("#rel").innerHTML = `
    <p><button class="tiny" id="yt-back">← Back to Digger</button></p>
    <div class="a muted">${r.kind === "playlist" ? "YouTube playlist" : "YouTube channel"} · ${esc(r.artist)}</div>
    <h2>${esc(r.title)}</h2>
    <p class="muted">${r.videos.length} videos · <a href="${esc(r.url)}" target="_blank">open on YouTube ↗</a>${r.kind === "channel" ? " · this video isn't in any of the uploader's playlists, so these are their uploads" : ""}</p>
    <div class="vids">${r.videos.map((v, k) => `
      <div class="vid ${isPlaying && k === S.vidx ? "on" : ""} ${v.dead ? "dead" : ""}" data-k="${k}">
        <span class="pos">${k + 1}</span>
        <div style="min-width:0"><div class="vt">${esc(v.title)}</div></div>
        <div class="vb">${v.seconds ? fmtT(v.seconds) : ""}<button class="grab" data-grab="${k}" title="Add to downloads">${v.grabbed ? "✓" : "⤓"}</button></div>
      </div>`).join("")}</div>`;
}
let ytBack = null;
async function playYtContext() {
  const c = P.cur; if (!c || c.rel.yt) return;
  const vid = c.v.alt || c.v.id;
  toast("Looking for this video's playlist on YouTube…", 8000);
  let j;
  try { j = await api("/api/yt_context", { video_id: vid }); } catch (e) { return toast(e.message); }
  if (j.error) return toast(j.error, 5000);
  if (!P.cur || P.cur.v !== c.v) return;                 // moved on meanwhile
  enterYtList(j);
}
function enterYtList(j) {
  if (!ytBack || !(S.rel && S.rel.yt)) ytBack = { rel: S.rel && S.rel.yt ? null : S.rel, vidx: S.vidx, shown: S.shown && S.shown.yt ? null : S.shown };
  const pseudo = { id: "yt:" + j.url, yt: true, kind: j.kind, title: j.title, artist: j.channel, url: j.url,
                   videos: j.entries.map(e => ({ id: e.id, title: e.title, artist: j.channel, channel: e.channel || j.channel, seconds: e.duration, yt_title: e.title, alt_searched: true })) };
  S.rel = S.shown = pseudo;
  if (j.index >= 0 && P.cur) { S.vidx = j.index; P.cur = { rel: pseudo, v: pseudo.videos[j.index] }; cancelPreload(); schedulePreload && schedulePreload(); }
  else playVideo(0);
  toast(`${j.kind === "playlist" ? "Playlist" : "Channel"}: ${j.title} — ${j.entries.length} videos`);
  renderDeck(); keepTrackInView();
}
function leaveYtContext() {
  if (!ytBack) return;
  S.rel = ytBack.rel; S.vidx = ytBack.vidx; S.shown = ytBack.shown || ytBack.rel; ytBack = null;
  renderDeck();
}

// ------------------------------------------------------------ paste a link (sellers, lists, labels, YouTube…)
const KIND_URL = { seller: r => `https://www.discogs.com/seller/${r}/profile`, list: r => `https://www.discogs.com/lists/x/${r}`,
  collection: r => `https://www.discogs.com/user/${r}/collection`, wantlist: r => `https://www.discogs.com/wantlist?user=${r}`,
  label: r => `https://www.discogs.com/label/${r}`, artist: r => `https://www.discogs.com/artist/${r}`,
  master: r => `https://www.discogs.com/master/${r}`, release: r => `https://www.discogs.com/release/${r}`,
  spotify: r => `https://open.spotify.com/${r.replace(":", "/")}`,
  yt_playlist: r => `https://www.youtube.com/playlist?list=${r}` };
let importPoll = null;
async function renderSources() {
  let list = [];
  try { list = await api("/api/sources"); } catch { return; }
  $("#source").innerHTML = `<option value="">All sources</option>` + list.map(s => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
  $("#source").value = S.f.source || "";
  $("#import-list").innerHTML = list.length ? list.map(s => `<div class="srcrow" data-id="${s.id}">
      <div><b>${esc(s.name)}</b><div class="muted">${esc(s.kind)} · ${s.status === "running" || s.running ? `importing… ${s.done.toLocaleString()}${s.total ? " of " + s.total.toLocaleString() : ""}` :
        s.status === "error" ? "problem: " + esc(s.error || "") : `${s.done.toLocaleString()} records`}</div></div>
      <div class="row"><button class="tiny" data-src-show="${s.id}">Show</button><button class="tiny" data-src-update="${s.id}" data-kind="${esc(s.kind)}" data-ref="${esc(s.ref)}">Update</button><button class="tiny ghost" data-src-rm="${s.id}">Remove</button></div>
    </div>`).join("") : '<p class="muted">None yet.</p>';
  const busy = list.some(s => s.running || s.status === "running" || s.status === "queued");
  clearTimeout(importPoll);
  if (busy) importPoll = setTimeout(renderSources, 2000);
  else if (renderSources.wasBusy && S.mode === "local" && S.f.source) load();
  renderSources.wasBusy = busy;
}
function openImport() { $("#import-msg").textContent = ""; $("#import-dlg").showModal(); $("#import-url").focus(); renderSources(); }
$("#btn-import").onclick = openImport;
async function importUrl(url) {
  $("#import-msg").textContent = "Working…";
  let j;
  try { j = await api("/api/import", { url }); } catch (e) { $("#import-msg").textContent = e.message; return; }
  if (j.error) { $("#import-msg").textContent = j.error; return; }
  if (j.youtube) {
    $("#import-dlg").close();
    enterYtList(j);
    return;
  }
  if (j.spotify) {
    $("#import-msg").textContent = `Added ${j.n} tracks as “${j.name}”${j.capped ? " (Spotify only shows the first 100 of a playlist this way)" : ""}. Each plays from YouTube; open one to see its release.`;
    $("#import-url").value = ""; renderSources();
    return;
  }
  $("#import-msg").textContent = "Importing in the background — you can close this; it'll appear under Sources in the Local filters.";
  $("#import-url").value = "";
  renderSources();
}
$("#import-form").onsubmit = e => { e.preventDefault(); const u = $("#import-url").value.trim(); if (u) importUrl(u); };
$("#import-list").addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.srcShow) {
    // show the whole source: clear the other filters so nothing hides it
    S.mode = "local";
    Object.assign(S.f, { source: b.dataset.srcShow, styles: [], nostyles: [], genre: "", country: "", year_from: "", year_to: "", label: "", artist: "", q: "", status: "all" });
    syncFilters(); $("#import-dlg").close(); return load();
  }
  if (b.dataset.srcUpdate) {                       // a kind Digger can't re-read (a DJ web run, say) says so instead of breaking
    const f = KIND_URL[b.dataset.kind];
    return f ? importUrl(f(b.dataset.ref)) : toast("This source can't be updated from here", 2500);
  }
  if (b.dataset.srcRm) {
    if (!confirm("Remove this source? The records stay in your library; they just won't be grouped under it.")) return;
    await api("/api/source_remove", { id: +b.dataset.srcRm });
    if (S.f.source === b.dataset.srcRm) { S.f.source = ""; syncFilters(); load(); }
    renderSources();
  }
});
$("#rel").addEventListener("click", async e => {
  if (e.target.id === "yt-context") return playYtContext();
  if (e.target.id === "owners-all") return openOwners();
  if (e.target.id === "yt-back") return leaveYtContext();
  if (e.target.id === "liked-only") {
    S.likedOnly = !S.likedOnly; store.set("likedOnly", S.likedOnly);
    PRE.idx = null;                                   // the record lined up next may not have likes
    toast(S.likedOnly ? "Showing only the tracks you've liked (on records that have any)" : "Showing every track", 2500);
    return renderDeck();
  }
  const gb = e.target.closest("[data-grab]");
  if (gb) { e.stopPropagation(); return grab(S.shown, S.shown.videos[+gb.dataset.grab], "track"); }
  const sw = e.target.closest("[data-src]");
  if (sw) { e.stopPropagation(); return setSource(S.shown.videos[+sw.dataset.src], sw.dataset.to); }
  const del = e.target.closest("[data-del]");
  if (del) {
    e.stopPropagation();
    if (!armDelete(del, () => renderDeck())) return;
    return deleteDownload(S.shown, S.shown.videos[+del.dataset.del]);
  }
  if (e.target.id === "grab-release") return grab(S.shown, null, "release");
  if (e.target.id === "tidy-release") return runTidy(S.shown.id, true);
  const like = e.target.closest("[data-like]");
  if (like) { e.stopPropagation(); return toggleLike(S.shown, S.shown.videos[+like.dataset.like]); }
  const wb = e.target.closest("[data-web]");
  if (wb) { e.stopPropagation(); const v = S.shown.videos[+wb.dataset.web]; return webFromTrack(v.artist || S.shown.artist, v.title); }
  const vid = e.target.closest(".vid");
  if (vid) {
    if (!S.rel || S.rel.id !== S.shown.id) {
      S.rel = S.shown;
      const i = S.items.findIndex(x => x.id === S.shown.id);
      if (i >= 0) { const old = S.playIdx; S.playIdx = i; renderRow(old); renderRow(i); }
    }
    return playVideo(+vid.dataset.k);
  }
  const st = e.target.closest("[data-style]");
  if (st) { S.f.styles = [st.dataset.style]; syncFilters(); return load(); }
  const lb = e.target.closest("[data-label]");
  if (lb && lb.dataset.label) return discography("label", lb.dataset.label);
  const ar = e.target.closest("[data-artist]");
  if (ar && ar.dataset.artist) return discography("artist", ar.dataset.artist);
  const cr = e.target.closest("[data-credit]");
  if (cr) return discography("artist", cr.dataset.credit);
  const sc = e.target.closest(".simc");
  if (sc) { const rel = await getRelease(sc.dataset.id); S.shown = rel; renderDeck(); $("#deck").scrollTop = 0; return; }
  if (e.target.id === "sim-all") openSimilar();
});

async function openSimilar() {
  const base = S.shown || S.rel; if (!base) return;
  const items = await api(`/api/similar/${base.id}?unplayed=0&limit=${SIM_PAGE}`);
  if (!items.length) return toast("Nothing similar yet");
  if (!S.similarStack) S.similarStack = { items: S.items, total: S.total, sel: S.sel, playIdx: S.playIdx, done: S.done, offset: S.offset, page: S.page };
  // the list keeps going as you scroll or play through it: closest first, then wider and wider
  S.similarOf = base.id;
  S.items = items; S.total = items.length; S.done = items.length < SIM_PAGE; S.sel = -1; S.playIdx = -1;
  $("#list").innerHTML = ""; appendRows(0); $("#list-wrap").scrollTop = 0;
  $("#count").textContent = S.done ? `${items.length} similar records` : "Similar records, closest first";
  $("#similar-of").textContent = `${base.artist} — ${base.title}`;
  $("#similar-kind").textContent = "More like";
  $("#similar-crumb").classList.remove("hidden");
}
const SIM_PAGE = 40;
async function loadMoreSimilar() {
  const id = S.similarOf; S.loading = true; $("#list-more").textContent = "Loading…";
  try {
    const items = await api(`/api/similar/${id}?unplayed=0&limit=${SIM_PAGE}&offset=${S.items.length}`);
    if (S.similarOf !== id) return;
    const start = S.items.length, seen = new Set(S.items.map(r => r.id));
    S.items.push(...items.filter(r => !seen.has(r.id))); S.total = S.items.length;
    S.done = items.length < SIM_PAGE;
    appendRows(start);
    if (S.done) $("#count").textContent = `${S.items.length} similar records`;
  } catch (e) { toast(e.message); }
  finally { S.loading = false; $("#list-more").textContent = S.done ? "" : ""; }
}
// records from the collections of people who own this one (Discogs "members have this")
async function openOwners() {
  const base = S.shown || S.rel; if (!base || base.yt) return;
  if (base.archive) return toast("Owners' collections are a Discogs thing — not available for Internet Archive items");
  if (base.bandcamp) return toast("Owners' collections are a Discogs thing — not available for Bandcamp records");
  toast("Reading who owns this on Discogs and looking through their collections…", 15000);
  let j;
  try { j = await api(`/api/owners/${base.id}`); } catch (e) { return toast(e.message); }
  if (j.error) return toast(j.error, 6000);
  const items = j.items;
  S.similarOf = null;
  if (!S.similarStack) S.similarStack = { items: S.items, total: S.total, sel: S.sel, playIdx: S.playIdx, done: S.done, offset: S.offset, page: S.page };
  S.items = items; S.total = items.length; S.done = true; S.sel = -1; S.playIdx = -1;
  $("#list").innerHTML = ""; appendRows(0); $("#list-wrap").scrollTop = 0;
  const shared = items.filter(x => x.owners > 1).length;
  $("#count").textContent = `${items.length} records from ${j.owners.length} owners' collections` + (shared ? ` · first ${shared} are owned by more than one of them` : "");
  $("#similar-kind").textContent = "Owners of";
  $("#similar-of").textContent = `${base.artist} — ${base.title}`;
  $("#similar-crumb").classList.remove("hidden");
  toast(`From ${j.owners.length} of the ${j.of} owners Discogs lists (the rest keep their collections private)`, 4000);
}
$("#similar-back").onclick = () => {
  const s = S.similarStack; if (!s) return;
  Object.assign(S, { items: s.items, total: s.total, sel: s.sel, playIdx: -1, done: s.done, offset: s.offset, page: s.page });
  S.similarStack = null; S.similarOf = null; $("#similar-crumb").classList.add("hidden");
  $("#list").innerHTML = ""; appendRows(0);
  $("#count").textContent = `${S.total.toLocaleString()} records`;
  if (S.sel >= 0) select(S.sel);
};

async function toggleLike(rel, v) {
  if (!rel || !v) return;
  if (rel.yt) return toast("Likes and downloads are for Discogs records — go back to Digger's list to use them");
  v.liked = !v.liked;
  try { await api("/api/interact", { type: "liked", album_id: rel.id, video_id: v.id, on: v.liked }); }
  catch (e) { v.liked = !v.liked; return toast(e.message); }
  toast(v.liked ? `♥ ${v.title}` : "Unliked");
  const i = S.items.findIndex(x => x.id === rel.id);
  if (i >= 0) { S.items[i].liked = Math.max(0, (S.items[i].liked || 0) + (v.liked ? 1 : -1)); renderRow(i); }
  if (S.rel && S.rel.videos[S.vidx] === v) { $("#b-like").classList.toggle("on", v.liked); $("#b-like").textContent = v.liked ? "♥" : "♡"; }
  renderDeck();
}

// ------------------------------------------------------------ seek bar
(function () {
  const ticks = $("#ticks");
  for (let k = 1; k <= 9; k++) ticks.insertAdjacentHTML("beforeend", `<span style="left:${k * 10}%"><i>${k}</i></span>`);
  const tr = $("#track"); let drag = false;
  const at = e => { const r = tr.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)); };
  tr.addEventListener("pointerdown", e => { drag = true; tr.setPointerCapture(e.pointerId); P.seek(at(e) * P.dur()); });
  tr.addEventListener("pointermove", e => { if (drag) P.seek(at(e) * P.dur()); });
  tr.addEventListener("pointerup", () => { drag = false; });
  tr.addEventListener("pointercancel", () => { drag = false; });
  tr.style.touchAction = "none";
})();

// ------------------------------------------------------------ controls
$("#b-play").onclick = () => { if (!P.cur) return nextTrack(); P.toggle(); };
// one tap: next / previous track; two quick taps (button, ↓ ↑ J K): next / previous record
// next / previous track; with Shift, the next / previous record (pressing twice quickly is just two tracks)
function tap(dir, record) {
  if (dir === "next") record ? nextRecord() : nextTrack();
  else record ? $("#b-prevrel").click() : prevTrack();
}
$("#b-next").onclick = e => tap("next", e.shiftKey);
$("#b-prev").onclick = e => tap("prev", e.shiftKey);
$("#b-nextrel").onclick = () => nextRecord();
$("#b-prevrel").onclick = () => S.shuffle !== "off" ? prevRecord() : (S.playIdx > 0 && playRecord(S.playIdx - 1));
$("#b-shuffle").onclick = () => { setShuffle({ off: "rec", rec: "track", track: "off" }[S.shuffle]); toast({ off: "Shuffle off", rec: "Shuffle records", track: "Shuffle tracks" }[S.shuffle]); };
$("#b-like").onclick = () => S.rel && toggleLike(S.rel, S.rel.videos[S.vidx]);
$("#b-grab").onclick = () => grab();
$("#b-skim").onclick = () => setSkim(!S.skim);
$("#b-similar").onclick = () => openSimilar();
async function grab(rel, v, kind) {
  rel = rel || S.rel; if (!rel) return;
  if (v === undefined) v = S.rel === rel ? rel.videos[S.vidx] : null;
  if (rel.yt) {             // a video from a pasted YouTube playlist/channel: no Discogs record, name it from the title
    if (!v || kind === "release") return toast("Pick a video — whole YouTube lists can't be downloaded as a release");
    try {
      const j = await api("/api/grab_yt", { video_id: v.id, title: v.yt_title || v.title, channel: v.channel || rel.artist, seconds: v.seconds });
      if (j.error) return toast(j.error);
      v.grabbed = true; if (S.shown === rel) renderDeck();
      toast(j.already ? "Already downloaded" : `⤓ Queued: ${j.artist ? j.artist + " – " : ""}${j.title}`);
      refreshJobs(true);
    } catch (e) { toast(e.message); }
    return;
  }
  try {
    const j = await api("/api/grab", { album_id: rel.id, video_id: v ? v.id : null, kind });
    toast(j.already ? "Already downloaded" : (kind === "release" || !v ? `⤓ Queued release: ${rel.title}` : `⤓ ♥ Queued: ${v.title}`));
    // downloading a track likes it - fill the heart in now rather than when the download finishes
    if (v && kind !== "release" && !v.liked) {
      await api("/api/interact", { type: "liked", album_id: rel.id, video_id: v.id, on: true });
      markLiked(rel.id, v.id);
    }
    refreshJobs(true);
  } catch (e) { toast(e.message); }
}
function skimOff() {        // ignore skim for the rest of this play (no auto skip)
  if (!S.skim || !P.cur) return;
  P.skimArmed = false; if (P.skimEnd) toast("Skim paused for this track");
  P.skimEnd = 0;
}
function setSkim(on) {
  S.skim = on; store.set("skim", on);
  if (typeof PRE !== "undefined") { cancelPreload(); schedulePreload(); }
  document.body.classList.toggle("skim", on); $("#b-skim").classList.toggle("on", on);
  if (on && P.cur) { P.skimArmed = true; }
  else P.skimEnd = 0;
  toast(on ? (S.opts.skimTimed === false ? `Skim: from ${S.opts.skimStart}% to the end` : `Skim: ${S.opts.skimLen}s from ${S.opts.skimStart}%`) : "Skim off");
}

document.addEventListener("click", e => { const b = e.target.closest("button"); if (b && e.detail) b.blur(); }, true);
addEventListener("keyup", e => { if (e.key === " " && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) e.preventDefault(); });
addEventListener("keydown", e => {
  const typing = /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
  if (e.key === "Escape") { document.activeElement.blur(); return; }
  if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
  if (document.querySelector("dialog[open]")) return;
  const k = e.key;
  if (k === " ") { e.preventDefault(); if (!P.cur) nextTrack(); else P.toggle(); }
  else if (/^[0-9]$/.test(k)) { P.seek((+k / 10) * P.dur()); skimOff(); }    // you picked a spot: play this one in full
  else if (k === "ArrowRight") { e.preventDefault(); P.seek(P.time() + (e.shiftKey ? S.opts.seekBig || 30 : S.opts.seek || 10)); }
  else if (k === "ArrowLeft") { e.preventDefault(); P.seek(P.time() - (e.shiftKey ? S.opts.seekBig || 30 : S.opts.seek || 10)); }
  else if ((k === "ArrowDown" && e.shiftKey) || k === "n" || k === "N") { e.preventDefault(); nextRecord(); }
  else if ((k === "ArrowUp" && e.shiftKey) || k === "p" || k === "P") { e.preventDefault(); $("#b-prevrel").click(); }
  else if (k === "ArrowDown" || k === "j") { e.preventDefault(); e.repeat ? nextTrack() : tap("next"); }
  else if (k === "ArrowUp" || k === "k") { e.preventDefault(); e.repeat ? prevTrack() : tap("prev"); }
  else if (k === "l" || k === "L") $("#b-like").click();
  else if (k === "f" || k === "F") { if (!$("#b-src").hidden) $("#b-src").click(); }      // your file / online version
  else if (k === "Backspace" || k === "Delete") {                                        // delete this download (press twice)
    if ($("#b-del").hidden) return;
    e.preventDefault(); $("#b-del").click();
    if ($("#b-del").classList.contains("sure")) toast("Press again to move this file to the Trash", 2500);
  }
  else if (k === "g") grab();
  else if (k === "G") grab(S.shown || S.rel, null, "release");
  else if (k === "s" || k === "S") setSkim(!S.skim);
  else if (k === "m" || k === "M") openSimilar();
  else if (k === "o" || k === "O") openOwners();
  else if (k === "i" || k === "I") { e.preventDefault(); openImport(); }
  else if (k === "d" || k === "D") { const r = S.shown || S.rel; if (r) open(r.discogs || r.bandcamp || r.archive, "_blank"); }
  else if (k === "/") { e.preventDefault(); $("#q").focus(); }
  else if (k === "h" || k === "H") { e.preventDefault(); toggleHist(); }
  else if (k === "Enter") { if (!P.cur) playRecord(Math.max(0, S.sel)); else if (e.shiftKey) grab(S.shown || S.rel, null, "release"); else grab(); }   // records play as you pick them, so Enter downloads (like G)
  else if (k === "?") $("#help").showModal();
  else if ((k === "c" || k === "C") && P.cmp) { const x = DL.items.find(i => i.id === P.cmp.id); if (x) playJob(x, !P.cmp.file); }
  else if ((k === "y" || k === "Y" || k === "w" || k === "W") && P.cmp) judgeJob(k.toLowerCase() === "y");
});
// checking downloads from the keyboard: Y = it's right, W = wrong (try another), then on to the next one to check
async function judgeJob(right) {
  const x = DL.items.find(i => i.id === P.cmp.id); if (!x) return;
  if (right && (x.status === "check" || x.status === "done")) await api(`/api/queue/${x.id}/right`, {});
  else if (!right && x.status === "check") await api(`/api/queue/${x.id}/reject`, {});
  else if (!right && x.status === "done") { if (!confirm(`Delete ${(x.path || "").split("/").pop()} and look for another file?`)) return; await api(`/api/queue/${x.id}/reject`, {}); }
  toast(right ? "Confirmed — off the list" : "Rejected: looking for another file");
  await refreshJobs(true);
  const next = DL.items.find(i => i.status === "check" && i.id !== x.id);
  if (next) playJob(next, false); else toast("Nothing else to check");
}

// ------------------------------------------------------------ filters
const fids = ["genre", "country", "hide", "year_from", "year_to", "label", "artist", "q", "status", "dl", "order", "source", "format", "live_sort", "bc_sort", "bc_format", "ia_coll", "ia_sort"];
function syncFilters() {
  for (const id of fids) { const el = $("#" + id); if (el) el.value = S.f[id] ?? ""; }
  $("#style-chips").innerHTML = S.f.styles.map(s => `<span class="chip">${esc(s)}<button data-rm="${esc(s)}">×</button></span>`).join("");
  $("#style-mode").textContent = S.f.style_mode;
  S.f.nostyles = S.f.nostyles || [];
  $("#nostyle-chips").innerHTML = S.f.nostyles.map(s => `<span class="chip no">not ${esc(s)}<button data-rm="${esc(s)}">×</button></span>`).join("");
  document.body.classList.toggle("live", S.mode === "live");
  document.body.classList.toggle("bc", S.mode === "bc");
  document.body.classList.toggle("ia", S.mode === "ia");
  $("#style-in").placeholder = S.mode === "bc" ? "+ Bandcamp tag" : S.mode === "ia" ? "+ subject tag" : "+ style";
  document.querySelectorAll("#mode button").forEach(b => b.classList.toggle("on", b.dataset.mode === S.mode));
  store.set("filters", S.f); store.set("mode", S.mode);
  filterMarks();
  if (typeof renderFilterBar === "function") renderFilterBar();
}
function filterMarks() {
  const active = ["genre", "country", "year_from", "year_to", "label", "artist", "hide"].filter(k => S.f[k]).length
    + (S.f.styles || []).length + (S.f.nostyles || []).length + (S.f.status && S.f.status !== "all" ? 1 : 0) + (S.f.dl ? 1 : 0);
  $("#f-clear").hidden = !active;
  $("#f-clear").textContent = `Clear ${active} filter${active === 1 ? "" : "s"}`;
  document.querySelectorAll("#filters select").forEach(el => el.classList.toggle("set", !!el.value && !["all", "shuffle", ""].includes(el.value) && !["order", "live_sort", "bc_sort", "ia_sort", "format"].includes(el.id)));
}
$("#f-clear").onclick = () => {
  Object.assign(S.f, { styles: [], nostyles: [], genre: "", country: "", year_from: "", year_to: "", label: "", artist: "", hide: "", status: "all", dl: "" });
  delete S.f.artist_id; delete S.f.label_id;
  syncFilters(); load();
};

// ------------------------------------------------------------ filter bar (Bandcamp-style genre tabs and style pills,
// Splice-style dropdown buttons, a row of what you're looking at). The original controls stay the source of truth:
// they're moved into the dropdowns, and the new pieces set them and fire their usual events.
const FB = { styles: [], genres: [], open: null };
function fbSet(id, v) { const el = $("#" + id); if (!el) return; el.value = v; el.dispatchEvent(new Event(el.tagName === "SELECT" ? "change" : "input")); }
const DROPS = [
  ["year", "Year", ["year_from"], () => S.f.year_from || S.f.year_to ? `${S.f.year_from || "…"}–${S.f.year_to || "…"}` : ""],
  ["country", "Country", ["country"], () => S.f.country || ""],
  ["label", "Label", ["label"], () => S.f.label || ""],
  ["artist", "Artist", ["artist"], () => S.f.artist || ""],
  ["played", "Played", ["status"], () => S.f.status && S.f.status !== "all" ? $("#status").selectedOptions[0]?.textContent || "" : ""],
  ["dl", "Download", ["dl"], () => S.f.dl ? $("#dl").selectedOptions[0]?.textContent || "" : ""],
  ["liked", "Liked", ["hide"], () => S.f.hide ? $("#hide").selectedOptions[0]?.textContent || "" : ""],
  ["source", "Source", ["source"], () => S.f.source ? $("#source").selectedOptions[0]?.textContent || "" : ""],
  ["format", "Format", ["format"], () => S.mode === "live" && S.f.format ? S.f.format : ""],
];
// One summary line (what's set, as chips you can remove, plus sort and count) over a drawer of labelled rows.
// The original controls stay the source of truth: they're moved into the rows and keep their own events.
DROPS.push(["bcformat", "Format", ["bc_format"], () => S.mode === "bc" && S.f.bc_format ? $("#bc_format").selectedOptions[0]?.textContent || "" : ""]);
(function buildFilterBar() {
  const F = $("#filters");
  const fOf = id => $("#" + id) && $("#" + id).closest(".f");
  const top = document.createElement("div"); top.id = "fb";
  top.innerHTML = `<div id="fbl">
      <button type="button" id="fb-toggle" aria-expanded="false" aria-controls="fbd"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M4 6h16M7 12h10M10 18h4"/></svg>Filters<b id="fb-n"></b></button>
      <div id="fb-chips"></div>
      <div id="fb-sortbox"></div>
      <div id="fb-meta"><span class="fbcount2 muted num"></span></div>
    </div>
    <div id="fbd" hidden></div>`;
  F.prepend(top);
  const D = $("#fbd");
  const row = (key, label) => { const r = document.createElement("div"); r.className = "fbr"; r.dataset.row = key;
    r.innerHTML = `<span class="fbrl">${label}</span><div class="fbrc"></div>`; D.appendChild(r); return r.querySelector(".fbrc"); };
  // GENRE
  row("genre", "Genre").innerHTML = `<nav id="fb-genres" aria-label="Genre"></nav>`;
  // STYLE: picked + suggested pills, type-in, any/all, excludes
  const st = row("style", "Style");
  st.innerHTML = `<span id="fb-pills"></span><select id="fb-style-add" aria-label="Add a style"><option value="">+ Add style</option></select>`;
  const ex = document.createElement("span"); ex.className = "fbex"; ex.hidden = true; ex.append($("#style-in"), $("#nostyle-chips"), $("#nostyle-in")); st.append(ex);
  // the dropdown lists what the type-in box offered (Discogs styles with counts, Bandcamp's related tags)
  const fillAdd = () => {
    const sel = $("#fb-style-add"), have = new Set([...(S.f.styles || []), ...(S.f.nostyles || [])]);
    sel.innerHTML = `<option value="">+ Add style</option>` + [...$("#style-list").options].filter(o => !have.has(o.value))
      .map(o => `<option value="${esc(o.value)}">${esc(o.value)}${o.label && o.label !== o.value ? ` (${esc(o.label)})` : ""}</option>`).join("");
  };
  new MutationObserver(fillAdd).observe($("#style-list"), { childList: true });
  $("#fb-style-add").addEventListener("focus", fillAdd);
  $("#fb-style-add").addEventListener("change", e => {
    const v = e.target.value; e.target.value = ""; if (!v) return;
    S.f.nostyles = (S.f.nostyles || []).filter(x => x !== v);
    if (!S.f.styles.includes(v)) S.f.styles.push(v);
    delete S.f.artist_id; delete S.f.label_id; syncFilters(); load();
  });
  // SEARCH: artist, label (the main search box stays at the top)
  const se = row("search", "Name"); for (const id of ["artist", "label"]) { const f = fOf(id); if (f) se.append(f); }
  // YEARS + decades
  const yr = row("year", "Years"); yr.append(fOf("year_from"));
  yr.insertAdjacentHTML("beforeend", `<span class="fbdec not-bc">${["1970", "1980", "1990", "2000", "2010", "2020"].map(d => `<button type="button" data-dec="${d}">${d.slice(2)}s</button>`).join("")}</span>`);
  // WHERE / WHAT: country, format
  const wh = row("where", "Release"); for (const id of ["country", "format"]) { const f = fOf(id); if (f) wh.append(f); }
  const bcf = $("#bc_format"); if (bcf) { const w = document.createElement("div"); w.className = "f bc-only"; w.append(bcf); wh.append(w); }
  // SHOW: what you've done with them, and where they came from
  const sh = row("show", "Show"); for (const id of ["status", "dl", "hide", "source"]) { const f = fOf(id); if (f) sh.append(f); }
  // the summary line: sort (per mode), count, save, clear, batch
  const sb = $("#fb-sortbox"); for (const id of ["order", "live_sort", "bc_sort"]) { const f = fOf(id); if (f) sb.append(f); }
  const meta = $("#fb-meta");
  meta.insertAdjacentHTML("beforeend", `<button type="button" class="ghost fbsave" title="Keep this dig in your search history">Save</button>`);
  meta.append(fOf("f-clear") || $("#f-clear"), $("#filters .batch"));
  $("#fb-toggle").onclick = () => fbDrawer(D.hidden);
  if (store.get("fbOpen", false)) fbDrawer(true);
  F.classList.add("fbon", "fb2");
  $("#count").hidden = true;
})();
function fbDrawer(open) {
  $("#fbd").hidden = !open; $("#fb-toggle").setAttribute("aria-expanded", String(open)); $("#fb-toggle").classList.toggle("on", open);
  store.set("fbOpen", open);
}
function renderFilterBar() {
  if (!$("#fb")) return;
  const showG = S.mode === "local" || S.mode === "live";
  if (!FB.gorder && (FB.genres || []).length) FB.gorder = FB.genres.slice().sort((a, b) => (b.n || 0) - (a.n || 0)).map(g => g.name);
  const have = new Set((FB.genres || []).map(g => g.name));
  const gs = (FB.gorder || []).filter(g => have.has(g) || g === S.f.genre).slice(0, 14);
  if (S.f.genre && !gs.includes(S.f.genre)) gs.unshift(S.f.genre);
  $('#fbd [data-row="genre"]').hidden = !showG;
  $("#fb-genres").innerHTML = ["", ...gs].map(g => `<button type="button" data-genre="${esc(g)}" class="${(S.f.genre || "") === g ? "on" : ""}">${esc(g || "All")}</button>`).join("");
  const picked = S.f.styles || [];
  const n = name => ((FB.styles || []).find(s => s.name === name) || {}).n;
  const cyc = (name, neg) => `<button type="button" class="pill ${neg ? "neg" : "on"}" data-cyc="${esc(name)}" title="${neg ? `Leaving out ${esc(name)}: click to remove` : `Click to leave out ${esc(name)} instead`}">${neg ? "not " : ""}${esc(name)}${!neg && n(name) ? ` <span>${n(name).toLocaleString()}</span>` : ""}</button>`;
  $("#fb-pills").innerHTML = picked.map(x => cyc(x, false)).join("") + (S.mode !== "bc" ? (S.f.nostyles || []).map(x => cyc(x, true)).join("") : "")
    + (picked.length > 1 && S.mode !== "bc" ? `<button type="button" class="pill mode" id="fb-anyall" title="Records with any of these styles, or all of them">${S.f.style_mode === "all" ? "all of these" : "any of these"}</button>` : "");
  // chips: everything that's set, each removable
  const x = `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>`;
  const chip = (k, text, cls = "") => `<span class="fbchip ${cls}">${esc(text)}<button type="button" data-rmk="${esc(k)}" aria-label="Remove ${esc(text)}">${x}</button></span>`;
  const chips = [];
  if (S.f.genre && showG) chips.push(chip("genre", S.f.genre));
  for (const s of picked) chips.push(`<button type="button" class="fbchip cyc" data-cyc="${esc(s)}" title="Click to leave out ${esc(s)} instead">${esc(s)}</button>`);
  if (picked.length > 1 && S.mode !== "bc") chips.push(`<button type="button" class="fbchip mode" id="fb-anyall">${S.f.style_mode === "all" ? "all of these" : "any of these"}</button>`);
  if (S.mode !== "bc") for (const s of S.f.nostyles || []) chips.push(`<button type="button" class="fbchip cyc neg" data-cyc="${esc(s)}" title="Leaving out ${esc(s)}: click to remove">not ${esc(s)}</button>`);
  for (const d of DROPS) { if (S.mode === "bc" && ["year", "label", "artist", "country"].includes(d[0])) continue; const v = d[3](); if (v) chips.push(chip("drop:" + d[0], v)); }
  $("#fb-chips").innerHTML = chips.join("") || `<span class="muted fbnone">No filters</span>`;
  const nset = chips.filter(c => c.includes("data-rmk") || c.includes("data-cyc")).length;
  $("#fb-n").textContent = nset ? String(nset) : "";
  // rows with nothing to show in this mode stay out of the way
  document.querySelectorAll("#fbd .fbr").forEach(r => { if (r.dataset.row === "genre") return;
    r.hidden = ![...r.querySelector(".fbrc").children].some(el => getComputedStyle(el).display !== "none"); });
  $("#fb-meta .fbsave").hidden = !nset;
  $("#fb-meta .fbcount2").textContent = ($("#count").textContent || "").replace(/ \(.*/, "");
}
$("#filters").addEventListener("click", e => {
  const cy = e.target.closest("[data-cyc]");
  if (cy) {
    const v = cy.dataset.cyc;
    if (S.f.styles.includes(v)) { S.f.styles = S.f.styles.filter(x => x !== v); if (S.mode !== "bc") S.f.nostyles = [...(S.f.nostyles || []), v]; }
    else S.f.nostyles = (S.f.nostyles || []).filter(x => x !== v);
    delete S.f.artist_id; delete S.f.label_id; syncFilters(); return load();
  }
  const g = e.target.closest("[data-genre]");
  if (g) return fbSet("genre", g.dataset.genre);
  const p = e.target.closest("[data-style]");
  if (p) {
    const s = p.dataset.style;
    if (S.f.styles.includes(s)) S.f.styles = S.f.styles.filter(x => x !== s); else S.f.styles.push(s);
    delete S.f.artist_id; delete S.f.label_id; syncFilters(); return load();
  }
  if (e.target.closest("#fb-anyall")) return $("#style-mode").click();
  const o = e.target.closest("[data-ord]");
  if (o) return fbSet("order", o.dataset.ord);
  const rm = e.target.closest("[data-rmk]");
  if (rm) {
    const k = rm.dataset.rmk;
    if (k === "genre") return fbSet("genre", "");
    if (k.startsWith("style:")) { S.f.styles = S.f.styles.filter(x => x !== k.slice(6)); syncFilters(); return load(); }
    if (k.startsWith("nostyle:")) { S.f.nostyles = S.f.nostyles.filter(x => x !== k.slice(8)); syncFilters(); return load(); }
    const key = k.slice(5);
    if (key === "year") { S.f.year_from = S.f.year_to = ""; $("#year_from").value = $("#year_to").value = ""; syncFilters(); return load(); }
    const id = DROPS.find(d => d[0] === key)[2][0];
    return fbSet(id, id === "status" ? "all" : id === "format" ? "" : "");
  }
  if (e.target.closest(".fbsave")) return $("#hist-save").click();
  const dec = e.target.closest("[data-dec]");
  if (dec) { const y = +dec.dataset.dec; $("#year_from").value = y; $("#year_to").value = y + 9; S.f.year_from = String(y); S.f.year_to = String(y + 9); syncFilters(); return load(); }
  const any = e.target.closest(".fbany");
  if (any) {
    const w = any.closest(".fbd"), key = w.dataset.key;
    if (key === "year") { S.f.year_from = S.f.year_to = ""; $("#year_from").value = $("#year_to").value = ""; syncFilters(); load(); }
    else { const id = DROPS.find(d => d[0] === key)[2][0]; fbSet(id, id === "status" ? "all" : ""); }
    return fbClose();
  }
  if (e.target.closest(".fbdone")) return fbClose();
  const b = e.target.closest(".fbb");
  if (b) { const w = b.closest(".fbd"); return FB.open === w ? fbClose() : fbOpen(w); }
});
function fbOpen(w) {
  fbClose(); FB.open = w; w.classList.add("open"); w.querySelector(".fbb").setAttribute("aria-expanded", "true");
  const p = w.querySelector(".fbp"); p.hidden = false;
  const r = w.getBoundingClientRect();
  p.style.top = (r.bottom + 6) + "px"; p.style.left = Math.max(8, Math.min(r.left, innerWidth - 8 - p.offsetWidth)) + "px";
  const f = p.querySelector("input, select"); if (f) f.focus();
}
function fbClose() {
  if (!FB.open) return;
  FB.open.classList.remove("open"); FB.open.querySelector(".fbb").setAttribute("aria-expanded", "false");
  FB.open.querySelector(".fbp").hidden = true; FB.open = null;
}
document.addEventListener("click", e => { if (FB.open && !FB.open.contains(e.target)) fbClose(); });
new MutationObserver(() => { const c = $("#fb-meta .fbcount2"); if (c) c.textContent = ($("#count").textContent || "").replace(/ \(.*/, ""); })
  .observe($("#count"), { childList: true, characterData: true, subtree: true });
document.addEventListener("keydown", e => { if (e.key === "Escape" && FB.open) { fbClose(); e.stopPropagation(); } }, true);

let deb;
for (const id of fids) {
  const el = $("#" + id); if (!el) continue;
  el.addEventListener(el.tagName === "SELECT" ? "change" : "input", () => {
    S.f[id] = el.value.trim();
    if (id === "artist" || id === "label" || id === "q") { delete S.f.artist_id; delete S.f.label_id; }   // typed: back to a name search
    store.set("filters", S.f);
    filterMarks(); renderFilterBar();
    if ((id === "order" && S.f.order === "shuffle") || (id === "live_sort" && S.f.live_sort === "shuffle")) newSeed();        // picking Shuffle always deals a fresh batch
    clearTimeout(deb); deb = setTimeout(() => load(), el.tagName === "SELECT" ? 0 : (S.mode === "live" ? 700 : 300));
  });
}
$("#style-in").addEventListener("change", e => {
  const v = e.target.value.trim(); e.target.value = "";
  if (v && !S.f.styles.includes(v)) { S.f.styles.push(v); delete S.f.artist_id; delete S.f.label_id; syncFilters(); load(); }
});
$("#style-in").addEventListener("keydown", e => { if (e.key === "Enter") e.target.dispatchEvent(new Event("change")); });
$("#style-chips").addEventListener("click", e => {
  const rm = e.target.dataset.rm; if (!rm) return;
  S.f.styles = S.f.styles.filter(s => s !== rm); syncFilters(); load();
});
$("#nostyle-in").addEventListener("change", e => {
  const v = e.target.value.trim().replace(/^[-−]\s*/, ""); e.target.value = "";
  S.f.nostyles = S.f.nostyles || [];
  if (v && !S.f.nostyles.includes(v)) { S.f.nostyles.push(v); S.f.styles = S.f.styles.filter(s => s !== v); syncFilters(); load(); }
});
$("#nostyle-in").addEventListener("keydown", e => { if (e.key === "Enter") e.target.dispatchEvent(new Event("change")); });
$("#nostyle-chips").addEventListener("click", e => {
  const rm = e.target.dataset.rm; if (!rm) return;
  S.f.nostyles = (S.f.nostyles || []).filter(s => s !== rm); syncFilters(); load();
});
$("#style-mode").onclick = () => { S.f.style_mode = S.f.style_mode === "any" ? "all" : "any"; syncFilters(); if (S.f.styles.length > 1) load(); };
function newSeed() { S.seed = Math.floor(Math.random() * 1e9); store.set("seed", S.seed); }
$("#reshuffle").onclick = () => { newSeed(); S.f.order = "shuffle"; syncFilters(); load(); };
document.querySelectorAll("#mode button").forEach(b => b.onclick = async () => {
  if (S.mode === b.dataset.mode) return;
  if (b.dataset.mode === "live" && !FAC.token) { toast("Add your Discogs token in Settings first"); return $("#btn-settings").click(); }
  S.mode = b.dataset.mode; syncFilters(); load();
});

// ------------------------------------------------------------ settings / help
$("#btn-help").onclick = () => $("#help").showModal();
$("#btn-settings").onclick = () => {
  $("#s-skim-start").value = S.opts.skimStart; $("#s-skim-len").value = S.opts.skimLen; $("#s-skim-timed").checked = S.opts.skimTimed !== false;
  $("#s-seek").value = S.opts.seek || 10; $("#s-seek-big").value = S.opts.seekBig || 30;
  $("#s-prefer-file").checked = S.opts.preferFile;
  $("#s-autogain").checked = S.opts.autoGain; $("#s-target").value = S.opts.target; $("#s-ytlevel").value = S.opts.ytLevel;
  $("#s-ytauto").checked = S.opts.ytAuto;
  $("#s-token").value = "";
  $("#s-token-state").textContent = FAC.token ? `Token saved${FAC.user ? " for " + FAC.user : ""}.` : "No token yet.";
  loadDS().catch(() => {});
  loadPhoneBox(); loadYT();
  if (settingsAsPage()) {                       // desktop: its own page beside the menu, player still below
    if (DL.open) $("#btn-dl").click();
    document.body.classList.add("settings-page");
    barHeight();
    if (!$("#settings").open) $("#settings").show();
    $("#settings").scrollTop = 0;
    railMark();
  } else $("#settings").showModal();
};
function barHeight() { document.documentElement.style.setProperty("--barh", ($("#bar").offsetHeight || 64) + "px"); }
window.addEventListener("resize", barHeight); setTimeout(barHeight, 500);
function settingsAsPage() { return window.matchMedia("(min-width: 761px)").matches && !document.body.classList.contains("mini"); }
$("#settings").addEventListener("close", async () => {
  document.body.classList.remove("settings-page");
  railMark();
  if ($("#settings").returnValue !== "save") return;
  S.opts = { seek: Math.max(1, Math.min(120, +$("#s-seek").value || 10)), seekBig: Math.max(1, Math.min(600, +$("#s-seek-big").value || 30)),
    skimStart: +$("#s-skim-start").value || 40, skimLen: +$("#s-skim-len").value || 40, skimTimed: $("#s-skim-timed").checked,
    preferFile: $("#s-prefer-file").checked,
    autoGain: $("#s-autogain").checked, ytAuto: $("#s-ytauto").checked, target: Math.max(-30, Math.min(-5, +$("#s-target").value || -14)),
    ytLevel: Math.max(5, Math.min(100, +$("#s-ytlevel").value || 100)) };
  try { if (P.yt && P.cur) levelYouTube(P.yt, P.cur.v.alt || P.cur.v.id); } catch {}
  if (P.cur && P.kind === "file") applyGain(P.cur.v);
  store.set("opts", S.opts);
  const tok = $("#s-token").value.trim();
  if (tok) { await api("/api/settings", { discogs_token: tok }); FAC.token = true; }
  if (DS) await api("/api/dlsettings", readDS());
  toast("Saved");
});

// ------------------------------------------------------------ style & genre menus
// Local mode: only the styles and genres found in the records your other filters leave, with counts.
// Discogs mode: every style and genre Discogs has.
// Discogs' most common release countries, for Discogs mode (Local mode lists the ones in your library)
const DISCOGS_COUNTRIES = ["UK", "US", "Germany", "Italy", "France", "Netherlands", "Belgium", "Spain", "Europe", "Japan",
  "Canada", "Sweden", "Australia", "Switzerland", "Austria", "Denmark", "Norway", "Finland", "Greece", "Portugal",
  "Ireland", "Brazil", "Argentina", "Mexico", "South Africa", "Russia", "Poland", "Israel", "New Zealand", "UK & Europe",
  "USA & Canada", "Worldwide", "Unknown"];
function fillCountries(list, counts) {
  const sel = $("#country"); if (!sel) return;
  const cur = S.f.country || "";
  list = list.slice();
  if (cur && !list.some(c => c.name === cur)) list.unshift({ name: cur, n: 0 });
  sel.innerHTML = `<option value="">Any country</option>` +
    list.map(c => `<option value="${esc(c.name)}">${esc(c.name)}${counts && c.n ? ` (${c.n.toLocaleString()})` : ""}</option>`).join("");
  sel.value = cur;
}
function fillFacetMenus(styles, genres, counts) {
  if (styles) FB.styles = counts ? styles : styles.map(x => ({ name: x.name }));
  if (genres) FB.genres = genres;
  setTimeout(renderFilterBar, 0);
  const gsel = $("#genre");
  if (gsel && genres) {
    const cur = S.f.genre || "";
    const list = genres.slice();
    if (cur && !list.some(g => g.name === cur)) list.unshift({ name: cur, n: 0 });
    gsel.innerHTML = `<option value="">Any genre</option>` +
      list.map(g => `<option value="${esc(g.name)}">${esc(g.name)}${counts ? ` (${g.n.toLocaleString()})` : ""}</option>`).join("");
    gsel.value = cur;
  }
  if (styles) $("#style-list").innerHTML = styles.filter(s => !S.f.styles.includes(s.name))
    .slice().sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }))
    .map(s => `<option value="${esc(s.name)}">${counts ? s.n.toLocaleString() : ""}</option>`).join("");
}
let facetReq = 0;
async function refreshFacetMenus() {
  if (!FAC.styles) return;
  if (S.mode === "bc" && S.f.styles.length) {       // Bandcamp's related tags first, then the Discogs styles
    const my = ++facetReq;
    api("/api/bc_tags?" + new URLSearchParams(S.f.styles.map(s => ["style", s]))).then(t => {
      if (my !== facetReq || !t.length) return;
      const seen = new Set(t.map(x => x.toLowerCase()));
      $("#style-list").innerHTML = t.filter(n => !S.f.styles.includes(n)).map(n => `<option value="${esc(n)}">related on Bandcamp</option>`).join("")
        + FAC.styles.filter(s => !seen.has(s.name.toLowerCase()) && !S.f.styles.includes(s.name)).slice().sort((a, b) => a.name.localeCompare(b.name)).map(s => `<option value="${esc(s.name)}"></option>`).join("");
    }).catch(() => {});
  }
  if (S.mode !== "local") { fillCountries(DISCOGS_COUNTRIES.map(n => ({ name: n })), false); return fillFacetMenus(FAC.styles, FAC.genres, false); }
  const my = ++facetReq;
  try {
    const q = query(); q.delete("offset"); q.delete("limit"); q.delete("order"); q.delete("seed");
    const f = await api("/api/local_facets?" + q);
    if (my === facetReq) { fillFacetMenus(f.styles, f.genres, true); fillCountries(f.countries || [], true); }
  } catch (e) { console.log("facets", e); }
}

// ------------------------------------------------------------ start
let FAC = {};
(async function init() {
  FAC = await api("/api/facets");
  const so = $('#status option[value="skipped"]');
  if (so) { so.textContent = `Has skipped videos (${FAC.skipped_records || 0})`; so.title = `${FAC.skipped || 0} videos couldn't be played and have no other upload yet; ${FAC.replaced || 0} are playing another upload`; }
  fillFacetMenus(FAC.styles, FAC.genres, false);
  $("#source").innerHTML = `<option value="">All sources</option>` + FAC.sources.map(s => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
  if (S.mode === "live" && !FAC.token) S.mode = "local";
  if (S.mode === "ia") S.mode = "local";                         // Archive mode is parked for now
  if (FAC.albums === 0 && FAC.token) S.mode = "live";          // empty library: start in Discogs mode
  syncFilters();
  setSkim(S.skim); setShuffle(S.shuffle); $("#toast").classList.remove("show");
  load();
  maybeWelcome();
})();

// ------------------------------------------------------------ first-run setup
async function maybeWelcome(force) {
  let st;
  try { st = await api("/api/setup"); } catch { return; }
  if (!force && ((st.discogs && st.soulseek) || store.get("welcomed", false))) return;
  $("#w-token-state").textContent = st.discogs ? `✓ Connected as ${st.discogs_user || "you"}` : "";
  $("#w-slsk-state").textContent = st.soulseek ? `✓ Using Soulseek account ${st.soulseek_user}` : "";
  $("#w-dir").value = st.root || "";
  wStep(1);
  $("#welcome").showModal();
}
let WSTEP = 1;
function wStep(n) {
  WSTEP = n;
  document.querySelectorAll("#welcome .wstep").forEach(x => { x.hidden = +x.dataset.step !== n; });
  document.querySelectorAll("#welcome .wsteps li").forEach(x => { x.className = +x.dataset.s < n ? "done" : +x.dataset.s === n ? "now" : ""; });
  $("#w-back").style.visibility = n > 1 ? "visible" : "hidden";
  $("#w-next").hidden = n === 3; $("#w-save").hidden = n !== 3;
}
$("#w-back").onclick = () => wStep(Math.max(1, WSTEP - 1));
$("#w-next").onclick = () => wStep(Math.min(3, WSTEP + 1));
$("#welcome").addEventListener("keydown", e => {        // Enter moves on (never "Skip")
  if (e.key !== "Enter" || e.target.tagName === "TEXTAREA") return;
  e.preventDefault(); e.stopPropagation();
  if (WSTEP < 3) wStep(WSTEP + 1); else $("#welcome").close("save");
});
$("#welcome").addEventListener("close", async () => {
  store.set("welcomed", true);
  if ($("#welcome").returnValue !== "save") return;
  const body = { discogs_token: $("#w-token").value.trim(), slsk_user: $("#w-user").value.trim(),
    slsk_pass: $("#w-pass").value, download_dir: $("#w-dir").value.trim() };
  try {
    const r = await api("/api/setup", body);
    if (r.discogs_error) { toast(r.discogs_error); store.set("welcomed", false); return maybeWelcome(true); }
    FAC.token = r.discogs;
    const share = $("#w-share").value.split("\n").map(x => x.trim()).filter(Boolean);
    if (share.length) await api("/api/dlsettings", { share_extra: share.join("\n"), share: true });
    toast("All set" + (r.discogs_user ? ` — hi ${r.discogs_user}` : ""));
    if (r.albums === 0 && r.discogs) { S.mode = "live"; syncFilters(); load(); }
  } catch (e) { toast(e.message); }
});


// ------------------------------------------------------------ downloads panel
let DL = { open: false, items: [], counts: {}, expanded: new Set(), sig: "", limit: 100, sel: null, focus: false, ticked: new Set(), tagf: null, group: store.get("dlGroup", "") };
const DL_PAGE = 100;
const ACTIVE = ["queued", "searching", "downloading", "verifying"];
async function refreshJobs(force) {
  try {
    const j = await api("/api/queue" + (DL.qsig && !force ? "?sig=" + encodeURIComponent(DL.qsig) : ""));
    otherPlayer(j.player);
    if (j.same) return;
    DL.qsig = j.sig;
    // a track that just finished downloading is liked by the server: show that everywhere
    const before = DL.status || {};
    DL.status = {};
    for (const x of j.items) {
      DL.status[x.id] = x.status;
      if (x.kind === "track" && x.status === "done" && before[x.id] && before[x.id] !== "done") markLiked(x.album_id, x.video_id);
    }
    DL.items = j.items; DL.counts = j.counts; DL.asked = j.asked || []; DL.clearedLocked = j.cleared_locked || []; DL.paused = j.paused; DL.root = j.root; DL.appOpen = !!j.app_open; DL.slskOff = !!j.slsk_off; DL.slskUp = !!j.slsk_up; DL.shareBlock = !!j.share_block; DL.avoid = j.avoid || null; DL.shareText = (j.share || {}).text || "";
    shareIcon(j.share); msgBadge(j.msg_unread || 0); msgAsks(j.msg_asks);
    const active = ACTIVE.reduce((n, k) => n + (j.counts[k] || 0), 0);
    const attention = (j.counts.check || 0) + (j.counts.choose || 0);
    $("#dl-count").textContent = active ? `${active}` : (attention ? `${attention}!` : (j.counts.done || 0));
    // (no header strip: each row has its own progress bar)
    $("#btn-dl").classList.toggle("busy", active > 0 || attention > 0);
    if (DL.open) renderDL();
    // update the release on screen if it has jobs
    // update the release on screen when one of its jobs changed state (not on every poll)
    if (S.shown && (force || DL.items.some(x => x.album_id === S.shown.id && before[x.id] !== x.status))) {
      const fresh = await api(`/api/release/${S.shown.id}?fetch=0`);
      if (S.shown && fresh.id === S.shown.id) {
        const sig = r => JSON.stringify([r.videos.map(v => [v.job, v.file, v.liked]), r.release_job]);
        if (sig(fresh) !== sig(S.shown)) {
          fresh.videos.forEach((v, k) => { const o = S.shown.videos[k]; if (o) { o.job = v.job; o.file = v.file; o.liked = v.liked; } });
          S.shown.release_job = fresh.release_job;
          renderDeck();
        }
      }
    }
  } catch {}
}
// the tabs over the Downloads list: which jobs to show
// four lanes (where a download is), then views that cut across them
const DL_TABS = [["working", "Active", ["downloading", "searching", "verifying", "queued", "waiting"]], ["done", "Done", ["done"]],
                 ["needs", "Check", "needs"], ["notfound", "Not found", ["notfound", "failed"]],
                 ["all", "All", null], ["quality", "Library check", "quality"], ["locked", "Locked", "locked"], ["unliked", "Not liked", "unliked"]];
const HIDDEN_TABS = ["quality", "locked", "unliked"];      // reached from Needs you and the Library check page, not the strip
const DL_LANES = 4;
const OLD_TAB = { active: "working", check: "needs", failed: "notfound", offline: "notfound" };
const needsYou = x => x.status === "check" || x.status === "choose" || (x.status === "done" && (x.quality || []).length > 0);
// Locked: the people who have tracks you're still after, locked to friends - one row each, with a message drafted
const LOCK_WANTED = ["queued", "waiting", "searching", "check", "choose", "notfound", "failed"];
function askedMap() {
  const m = new Map();
  for (const k of DL.asked || []) { const [u, a, v, t] = k.split("|"); m.set(`${u}|${a}|${v}`, +t); }
  return m;
}
function lockOwners(withAsked) {
  const by = new Map(), done = askedMap();
  const gone = (DL.clearedLocked || []).map(g => ({ id: `${g.album_id}|${g.video_id}`, album_id: g.album_id, video_id: g.video_id,
                                                     status: "notfound", locked: g.locked, name: g.name }));
  for (const x of (DL.items || []).concat(gone)) {
    const better = x.status === "done" && (x.locked_better || []).length;     // you have an MP3; they have it lossless
    const list = better ? x.locked_better : x.locked;
    if (!(better || LOCK_WANTED.includes(x.status)) || !(list || []).length) continue;
    for (const g of lockedByUser(list)) {
      if (!by.has(g.user)) by.set(g.user, { user: g.user, jobs: [], banned: false, warned: false });
      const o = by.get(g.user); o.banned = o.banned || g.banned; o.warned = o.warned || g.warned;
      const name = x.name || `${x.artist} - ${x.title || x.release}`;
      const at = done.get(`${g.user}|${x.album_id}|${x.video_id}`);
      if (at) { o.asked = Math.max(o.asked || 0, at); if (!withAsked) continue; }
      if (!o.jobs.some(j => j.id === x.id || j.name === name)) o.jobs.push({ id: x.id, name, file: (g.files[0].path || "").split(/[\\/]/).pop(),
                                                                             better: !!better, ext: (g.files[0].ext || "").toUpperCase() });
      if (typeof x.id === "number") o.newest = Math.max(o.newest || 0, x.id);
    }
  }
  return [...by.values()].filter(o => o.jobs.length).sort((a, b) => a.banned - b.banned || b.jobs.length - a.jobs.length || a.user.localeCompare(b.user));
}
function lockDraft(o) {
  const list = o.jobs.slice(0, 12).map(j => `- ${j.name}${j.better && !o.jobs.every(k => k.better) ? ` (I only have an MP3 - your ${j.ext || "lossless"} would be great)` : ""}`).join("\n") + (o.jobs.length > 12 ? `\n…and ${o.jobs.length - 12} more` : "");
  if (o.jobs.every(j => j.better)) {
    const j = o.jobs[0];
    return o.jobs.length === 1
      ? `Hi! I've only managed to find ${j.name} as an MP3, and I see you've got it as ${j.ext || "lossless"} ("${j.file}"), but it's locked. Would you be up for unlocking it for me or sending it over? Happy to return the favour from my shares. Thanks!`
      : `Hi! I've only managed to find these as MP3s, and I see you've got them lossless, but they're locked:\n${list}\nWould you be up for unlocking them for me or sending them over? Happy to return the favour from my shares. Thanks!`;
  }
  return o.jobs.length === 1
    ? `Hi! I'm looking for ${o.jobs[0].name} and found it in your share ("${o.jobs[0].file}"), but it's locked. Would you be up for unlocking it for me or sending it over? Happy to return the favour from my shares. Thanks!`
    : `Hi! I found a few tracks I've been looking for in your share, but they're locked:\n${list}\nWould you be up for unlocking them for me or sending them over? Happy to return the favour from my shares. Thanks!`;
}
// who's said what to you: for the Locked list's tags (fetched when the tab is open, at most every 30 s)
async function lockConvs() {
  if (DL.convsAt && Date.now() - DL.convsAt < 30000) return;
  DL.convsAt = Date.now();
  try { const j = await api("/api/messages"); DL.convs = new Map((j.convs || []).map(v => [v.user, v])); DL.sig = ""; if (DL.tab === "locked") renderDL(); } catch {}
}
function lockTags(o) {
  const v = (DL.convs && DL.convs.get(o.user)) || {};
  const kind = v.banned ? v.banned.kind : o.banned ? "banned" : o.warned ? "warned" : "";
  const t = [];
  if (kind === "banned") t.push('<span class="bn">banned you</span>');
  else if (kind === "warned") t.push('<span class="wn">warned you</span>');
  if (v.n_in) t.push(`<span class="lkmsg" data-note data-user="${esc(o.user)}" title="${esc(v.last_in ? "Last: " + (v.last || "") : "You wrote last")}">messaged you${v.n_in > 1 ? " ×" + v.n_in : ""}${v.unread ? ` · ${v.unread} unread` : ""}</span>`);
  else if (v.n) t.push(`<span class="muted lkmsg" data-note data-user="${esc(o.user)}">you wrote · no reply</span>`);
  return t.join(" ");
}
// downloads of tracks you don't like (any more): pick and move to the Trash in one go
async function loadUnliked() {
  if (DL.unlikedAt && Date.now() - DL.unlikedAt < 15000) return;
  DL.unlikedAt = Date.now();
  const j = await api("/api/unliked_files");
  DL.unliked = j.items || []; DL.sig = "";
  if (!DL.unPick) DL.unPick = new Set(DL.unliked.filter(x => x.why === "unliked").map(x => x.album_id + "|" + x.video_id));
  dlTabs(); if (DL.tab === "unliked") renderDL();
}
function renderUnliked() {
  loadUnliked();
  if (!DL.unliked) return '<p class="muted" style="padding:14px">Looking…</p>';
  const q = dlWords();
  const groups = [["unliked", "You took the like off"], ["alone", "Not liked: the only file from its release (probably a like you took off before Digger kept track)"],
                  ["release", "Not liked: came with a whole-release download"]];
  const pick = DL.unPick;
  const rows = x => `<label class="unrow${x.exists ? "" : " gone"}"><input type="checkbox" data-unpick="${esc(x.album_id + "|" + x.video_id)}" ${pick.has(x.album_id + "|" + x.video_id) ? "checked" : ""}>
      <span style="min-width:0"><span class="jt">${esc(x.name)}</span><span class="js" title="${esc(x.path || "")}">${esc(x.format || "")} · ${esc((x.path || "").split("/").slice(-2).join("/"))}${x.exists ? "" : " · file already gone (removing it just tidies Digger's list)"}</span></span>
      ${x.exists ? `<button type="button" class="jb icon" data-avplay="${esc(x.album_id + "|" + x.video_id)}" title="Play the file">▶</button>` : ""}
      ${x.at ? `<span class="muted lkwhen">unliked ${new Date(x.at * 1000).toLocaleDateString([], { day: "numeric", month: "short" })}</span>` : ""}</label>`;
  let html = "";
  for (const [why, head] of groups) {
    let xs = DL.unliked.filter(x => x.why === why);
    if (q.length) xs = xs.filter(x => { const t = fold(x.name + " " + x.path); return q.every(w => t.includes(w)); });
    if (!xs.length) continue;
    html += `<div class="unhead"><b>${esc(head)}</b> <span class="muted num">${xs.length}</span>
      <button type="button" class="tiny ghost" data-unall="${why}">select all</button><button type="button" class="tiny ghost" data-unnone="${why}">none</button></div>` + xs.map(rows).join("");
  }
  if (!html) return '<p class="muted" style="padding:14px">Every track you\'ve downloaded is one you like.</p>';
  const n = pick.size;
  return `<div class="unbar"><span class="muted">Picked files go to your Mac's Trash (you can put them back from there) and come out of Digger's rekordbox library.</span>
    <button type="button" class="danger" id="un-del" ${n ? "" : "disabled"}>Move ${n} to the Trash</button></div>` + html;
}
function renderLocked() {
  lockConvs();
  const cvOf = u => (DL.convs && DL.convs.get(u)) || {};
  const replied = lockOwners(true).filter(o => o.asked && cvOf(o.user).last_in && (cvOf(o.user).last_at || 0) > o.asked && !o.banned);
  const repliedSet = new Set(replied.map(o => o.user));
  let owners = lockOwners(DL.showAsked).filter(o => !repliedSet.has(o.user));
  const open = new Set(lockOwners().map(o => o.user));
  const askedN = lockOwners(true).filter(o => o.asked && !open.has(o.user)).length;
  const q = dlWords();
  if (q.length) owners = owners.filter(o => { const t = fold(o.user + " " + o.jobs.map(j => j.name + " " + j.file).join(" ")); return q.every(w => t.includes(w)); });
  const foot = askedN || DL.showAsked ? `<p class="muted lkhint"><button type="button" class="tiny ghost" data-lkshow>${DL.showAsked ? "Hide people you've asked" : `Show ${askedN} ${askedN === 1 ? "person" : "people"} you've already asked`}</button></p>` : "";
  if (!owners.length && !replied.length) return `<p class="muted" style="padding:14px">${q.length ? "Nobody matches that." : askedN ? "You've asked everyone who has a track you're after locked." : "No one has a track you're after locked right now."}</p>` + foot;
  const cv = u => (DL.convs && DL.convs.get(u)) || {};
  const by = {
    tracks: (a, b) => b.jobs.length - a.jobs.length,
    name: (a, b) => a.user.localeCompare(b.user, undefined, { sensitivity: "base" }),
    newest: (a, b) => (b.newest || 0) - (a.newest || 0),
    replied: (a, b) => (cv(b.user).n_in || 0) - (cv(a.user).n_in || 0) || (cv(b.user).unread || 0) - (cv(a.user).unread || 0),
    fresh: (a, b) => (!!(cv(a.user).n || cv(a.user).n_in) - !!(cv(b.user).n || cv(b.user).n_in)),
    asked: (a, b) => (b.asked || 0) - (a.asked || 0),
  }[DL.lkSort || "tracks"] || (() => 0);
  owners = owners.slice().sort((a, b) => a.banned - b.banned || by(a, b) || b.jobs.length - a.jobs.length || a.user.localeCompare(b.user));
  const opt = (v, t) => `<option value="${v}"${(DL.lkSort || "tracks") === v ? " selected" : ""}>${t}</option>`;
  const row = o => `<div class="lkrow${o.banned ? " lkban" : ""}">
      <div style="min-width:0"><div class="jt">${esc(o.user)} ${lkState(o, repliedSet)} <span class="muted num">· ${o.jobs.length} track${o.jobs.length === 1 ? "" : "s"}${o.jobs.some(j => j.better) && !o.jobs.every(j => j.better) ? ` · ${o.jobs.filter(j => j.better).length} lossless to replace your MP3s` : ""}</span>
        ${lockTags(o)}</div>
        <div class="js">${o.jobs.slice(0, 4).map(j => esc(j.name)).join(" · ")}${o.jobs.length > 4 ? ` · +${o.jobs.length - 4} more` : ""}</div>
        ${repliedSet.has(o.user) ? lkThread(o.user, cvOf(o.user)) : ""}
        ${DL.lkEdit === o.user ? `<div class="lkedit"><textarea id="lk-text" rows="4" aria-label="Message to ${esc(o.user)}">${esc(DL.lkText ?? "")}</textarea>
          <div><button type="button" class="jb ok" data-lksend="${esc(o.user)}">Send</button> <button type="button" class="jb" data-lkcancel>Cancel</button></div></div>` : ""}</div>
      <div class="ja">${o.asked ? `<span class="muted lkwhen">asked ${new Date(o.asked * 1000).toLocaleDateString([], { day: "numeric", month: "short" })}</span>` : ""}${o.banned || (DL.convs && (DL.convs.get(o.user) || {}).banned && DL.convs.get(o.user).banned.kind === "banned") ? "" : `${o.jobs.some(j => !j.better && typeof j.id === "number") ? `<button class="jb" data-lkdel="${esc(o.user)}" title="Stop looking for ${o.jobs.length === 1 ? "this track" : `these ${o.jobs.length} tracks`} and take ${o.jobs.length === 1 ? "it" : "them"} off the list">Delete</button>` : ""}<button class="jb" data-lkfriend="${esc(o.user)}" title="They've added you as a friend: get their copies of these tracks now">They added me</button><button class="jb" data-lkdraft="${esc(o.user)}" title="Edit the message here before sending">${repliedSet.has(o.user) ? "Reply" : o.asked ? "Nudge" : "Edit"}</button><span class="lksend"><button class="jb ok" data-lksend="${esc(o.user)}"><svg class="ic" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 6h16v10H8l-4 4z"/></svg> Send</button><span class="lkprev" role="tooltip"><b>To ${esc(o.user)}</b>${esc(lockDraft(o))}</span></span>`}</div></div>`;
  const want = owners.filter(o => !o.jobs.every(j => j.better)), up = owners.filter(o => o.jobs.every(j => j.better));
  const head = (t, n, note) => `<div class="unhead"><b>${t}</b> <span class="muted num">${n}</span> <span class="muted">${note}</span></div>`;
  const repHead = replied.length ? `<div class="unhead"><b>Replied</b> <span class="muted num">${replied.length}</span> <span class="muted">they wrote back after you asked</span></div>` + replied.map(row).join("") : "";
  return repHead + `<div class="lkhint lkbar"><span class="muted">Locked to their friends. Hover Send to read the message; once you've asked someone they leave the list.</span>
    <select id="lk-sort" title="Order of the list">${opt("tracks", "Sort: most tracks first")}${opt("newest", "Sort: newest first")}${opt("name", "Sort: name A-Z")}${opt("replied", "Sort: messaged you first")}${opt("fresh", "Sort: never messaged first")}${DL.showAsked ? opt("asked", "Sort: asked most recently") : ""}</select></div>` +
    (want.length ? (up.length ? head("Tracks you haven't got", want.length, "") : "") + want.map(row).join("") : "") +
    (up.length ? head("Lossless copies of tracks you have as MP3s", up.length, "if they add you, it replaces your MP3") + up.map(row).join("") : "") + foot;
}
function dlTabs() {
  const c = DL.counts || {}, n = t => t[2] === "unliked" ? (DL.unliked ? DL.unliked.filter(x => x.why !== "release").length : 0) : t[2] === "locked" ? lockOwners().filter(o => !o.banned).length : t[2] === "quality" ? (DL.qN ?? "") : t[2] === "needs" ? (DL.items || []).filter(needsYou).length : t[2] ? t[2].reduce((a, k) => a + (c[k] || 0), 0) : Object.values(c).reduce((a, b) => a + b, 0) - (c.cancelled || 0) - (c.split || 0);
  if (!DL.tab) DL.tab = store.get("dlTab", "needs");
  DL.tab = OLD_TAB[DL.tab] || DL.tab;
  if (!DL_TABS.some(t => t[0] === DL.tab)) DL.tab = "needs";
  $("#dl-tabs").innerHTML = DL_TABS.filter(t => !HIDDEN_TABS.includes(t[0]) || t[0] === DL.tab).map((t, i) => (i === DL_LANES ? '<span class="lanesep" aria-hidden="true"></span>' : "") + `<button type="button" role="tab" aria-selected="${DL.tab === t[0]}" data-dltab="${t[0]}" class="${DL.tab === t[0] ? "on" : ""}">${t[1]} <span class="num">${n(t)}</span></button>`).join("");
}
$("#dl-tabs").addEventListener("click", e => {
  const b = e.target.closest("[data-dltab]"); if (!b) return;
  DL.tab = b.dataset.dltab; store.set("dlTab", DL.tab); DL.sig = ""; DL.limit = DL_PAGE; DL.sel = null; refreshJobs(true);
});
function dlSorted() {
  const tab = DL_TABS.find(t => t[0] === (DL.tab || "all"));
  if (tab && (tab[2] === "locked" || tab[2] === "unliked" || tab[2] === "quality")) return [];
  let items = tab && tab[2] === "needs" ? DL.items.filter(needsYou)
            : tab && tab[2] ? DL.items.filter(x => tab[2].includes(x.status)) : DL.items;
  const q = dlWords();
  if (q.length) items = items.filter(x => { const t = dlText(x); return q.every(w => t.includes(w)); });
  DL.tagCounts = {};
  for (const x of items) for (const t of jobTags(x)) DL.tagCounts[t] = (DL.tagCounts[t] || 0) + 1;
  if (DL.tagf && DL.tagCounts[DL.tagf]) items = items.filter(x => jobTags(x).includes(DL.tagf)); else DL.tagf = null;
  items = dlSort(items);
  if (DL.tab === "needs") items = items.filter(x => x.status !== "done").concat(items.filter(x => x.status === "done"));   // sort inside Decide and Could be better
  if (DL.group) {                                  // groups in the chosen order; rows keep the row sort inside each group
    const key = x => DL.group === "person" ? (x.user || "~") : String(x.album_id);
    const label = x => DL.group === "person" ? (x.user || "~") : `${x.artist || ""} ${x.release || x.title || ""}`;
    const n = new Map(); for (const x of items) n.set(key(x), (n.get(key(x)) || 0) + 1);
    const gs = DL.gsort || "count";
    items = items.slice().sort((a, b) => ((key(a) === "~") - (key(b) === "~"))      // "No one yet" last
      || (gs === "count" ? n.get(key(b)) - n.get(key(a)) : 0)
      || fold(label(a)).localeCompare(fold(label(b))) || key(a).localeCompare(key(b)));
  }
  return items;
}
// the sort menu fits what you're looking at: group order when grouped, and only the row orders that mean something in this lane
function sortOptions() {
  const sel = $("#dl-sort"); if (!sel) return;
  const opts = [];
  if (DL.group) {
    const g = DL.group === "person" ? "people" : "records";
    opts.push(["g:count", `Sort: ${g} with most first`], ["g:name", `Sort: ${g} A–Z`]);
  } else {
    opts.push(["", "Sort: by status"]);
    if (["needs", "done", "all"].includes(DL.tab)) opts.push(["cert_low", "Sort: least sure first"], ["cert_high", "Sort: most sure first"]);
    if (["needs", "done", "all"].includes(DL.tab)) opts.push(["low_khz", "Sort: needs upscaling first"]);
    if (DL.tab === "notfound") opts.push(["tries", "Sort: most tries first"]);
    opts.push(["newest", "Sort: newest first"]);
  }
  const cur = DL.group ? "g:" + (DL.gsort || "count") : (opts.some(o => o[0] === DL.sort) ? DL.sort : "");
  const html = opts.map(([v, t]) => `<option value="${v}"${v === cur ? " selected" : ""}>${t}</option>`).join("");
  if (sel.dataset.sig !== html) { sel.innerHTML = html; sel.dataset.sig = html; }
}
const fold = t => String(t || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
function dlWords() { return fold($("#dl-q").value).split(/\s+/).filter(Boolean); }
function dlText(x) { return fold([x.artist, x.title, x.release, x.label, x.catno, x.origin, x.user, x.file, x.status].join(" ")); }
function dlSort(items) {
  const how = DL.sort || "";
  if (!how) return items;
  if (how === "newest") return items.slice().sort((a, b) => (b.updated || 0) - (a.updated || 0) || b.id - a.id);
  if (how === "tries") return items.slice().sort((a, b) => (b.attempts || 0) - (a.attempts || 0));
  if (how === "low_khz") {
    const low = items.filter(x => x.khz && x.khz < 19).sort((a, b) => a.khz - b.khz);
    return low.concat(items.filter(x => !(x.khz && x.khz < 19)));
  }
  const has = items.filter(x => x.certainty != null), rest = items.filter(x => x.certainty == null);
  has.sort((a, b) => how === "cert_low" ? a.certainty - b.certainty : b.certainty - a.certainty);
  return has.concat(rest);
}
// Each download row: play/show icons, then the one or two things you'd normally do, then ⋯ for the rest
const ACT = {
  right: ["✓ Yes", "It's the track: mark it confirmed and take it off the list (Y)"],
  reject: ["✗ No", "Not the track: delete this file, never use it again, and look for another (X)"],
  retry: ["↻ Retry", "Search again now instead of waiting (nothing is deleted or banned)"],
  pick: ["Pick file", "Choose which of the found files to download"],
  replace: ["↻ Replace", "Look for another copy, never this one again. Yours stays until one arrives that is surer to be the track, or as sure and better quality (R)"],
  better: ["↻ Find better", "Look for a better copy: this file stays until one arrives and checks out (never this same file again)"],
  upscale: ["↑ Upscale", "Rebuild the missing top end with Apollo and file it as a WAV, '… [Apollo]' (2-3× the track's length). The original goes to _Kept"],
  cancel: ["Stop", "Stop this download"],
  searchnow: ["Search now", "Don't wait for the next try: search now"],
  startnow: ["Start now", "Don't wait its turn: start it next"],
};
const MORE = {
  reject_done: ["Wrong file: delete it and look for another", "reject"],
  keep_retry: ["Keep but look again", "keep_retry"],
  keep_stop: ["Keep and stop looking", "keep_stop"],
  by_sound: ["Find it inside its release, by sound", "by_sound"],
  yt_upscale: ["Use the cleanest YouTube upload (upscaled if it needs it)", "yt_upscale"],
  retry: ["Search again now", "retry"],
  cancel: ["Stop trying", "cancel"],
  delete: ["Delete: to the Trash and off the list (no new search)", "delete"],
  msg: ["Message the person it came from", "msg"],
  clear: ["Remove from the list (files stay)", "clear"],
  right_keep: ["Yes, it's right (take it off the list as it is)", "right"],
  upscale: ["Upscale it with Apollo instead (rebuilds the missing top end)", "upscale"],
  buy: ["Find where to buy it", "buy"],
  again6: ["Search again", "retry"],
  better6: ["Find better", "better"],
};
const SIX = ["again6", "keep_retry", "keep_stop", "buy"];       // Find better is a row button when it applies; Delete has its own button
function sixOff(x, k) {           // the same six on every row; one that can't apply says why instead of vanishing
  const busy = ["searching", "downloading", "verifying"].includes(x.status);
  if (k === "again6" && busy) return "it's searching now";
  if (k === "better6" && !(x.status === "done" && x.path && !x.missing)) return "only for a finished file";
  if (k === "msg" && !x.user) return "no one yet";
  if ((k === "keep_retry" || k === "keep_stop") && !(x.kind === "track" && x.path && !x.missing && ["check", "done"].includes(x.status) && !/^kept:/.test(String(x.album_id)))) return "only for a downloaded file";
  if (k === "clear" && (busy || x.status === "queued")) return "stop it first";
  return "";
}
// "1.2 MB/s · 40 s left" on a downloading row ("stalled" when nothing has moved for 30 s)
function rateText(x) {
  if (!x.bps) return "stalled";
  const sp = x.bps >= 1048576 ? (x.bps / 1048576).toFixed(1) + " MB/s" : Math.max(1, Math.round(x.bps / 1024)) + " KB/s";
  const e = x.eta, left = e == null ? "" : e < 60 ? `${Math.max(1, Math.round(e))} s left` : e < 3600 ? `${Math.round(e / 60)} min left` : `${(e / 3600).toFixed(1)} h left`;
  return sp + (left ? " · " + left : "");
}
function jobActions(x) {
  if (x.missing) return `<button class="jb" data-act="retry" data-id="${x.id}" title="The file isn't there any more (moved or deleted outside Digger): look for it again">↻ Search again</button>` +
    `<button class="jb del" data-act="delete" data-id="${x.id}" title="Take it off the list (the file is already gone)">Delete</button>` +
    `<button class="jb icon" data-more="${SIX.join(",")}" data-id="${x.id}" title="More: Search again, Where to buy">⋯</button>`;
  const st = x.status, track = x.kind === "track", file = !!x.path;
  const yt = track && x.video_id && !/^(pos|bc|ia):/.test(String(x.video_id));
  const main = [], more = [];
  const low = st === "done" && x.khz && x.khz < 19, bad = st === "done" && (x.quality || []).length;
  if (st === "done") {
    if (track && file) main.push("right", "replace");      // Yes, or Replace (wrong track or poor quality: yours stays until a surer or better copy arrives)
    if (low && track && file) more.push("upscale");
    if (file && track) more.push("reject_done", "keep_retry", "keep_stop");
    if (bad) more.push("buy");
  }
  else if (st === "check") { main.push("right", file && track ? "replace" : "reject"); if (track) more.push("by_sound"); if (file && track) more.push("keep_retry", "keep_stop"); if (yt) more.push("yt_upscale"); }
  else if (st === "notfound" || st === "failed") { main.push("retry"); if (track) more.push("by_sound"); if (yt) more.push("yt_upscale"); more.push("buy", "cancel"); }
  else if (st === "waiting") { main.push("searchnow"); if (yt) more.push("yt_upscale"); more.push("buy", "cancel"); }
  else if (st === "choose") { main.push("pick"); more.push("buy", "cancel"); }
  else if (st === "cancelled" || st === "split") { more.push("retry", "buy"); }
  else { if (st === "queued") main.push("startnow"); main.push("cancel"); }      // queued, searching, downloading, verifying
  const kept = /^kept:/.test(String(x.album_id));
  const acBtn = /AcoustID (knows this as|hears)/.test((x.error || "") + " " + (x.certainty_why || "") + " " + (x.quality || []).join(" "))
    ? `<button class="jb" data-acname="${x.id}" title="It's the right track, AcoustID just names it differently: file it (or rename it) under AcoustID's name">Use AcoustID's name</button>` : "";
  const icons = (file && !x.missing && kept ? `<button class="jb" data-act="playfile" data-id="${x.id}" title="Play the file (it was kept, so there's no original to compare with)">Play</button>`
    : file && !x.missing ? `<button class="jb" data-act="ab" data-id="${x.id}" title="A/B: plays your file; press again to flip to the original (YouTube or Bandcamp) at the same point (A)">A/B</button>`
    : `<button class="jb" data-act="playorig" data-id="${x.id}" title="Play the original (YouTube or Bandcamp)">Play</button>`) +
    (file && !x.missing ? `<button class="jb" data-act="reveal" data-id="${x.id}" title="Show the file in Finder">Finder</button>` : "");
  const btns = main.map(a => `<button class="jb${a === "right" ? " ok" : ""}" data-act="${a}" data-id="${x.id}" title="${esc(ACT[a][1])}">${ACT[a][0]}</button>`).join("");
  DL.rare = DL.rare || {}; const shown = new Set([...SIX.map(k => MORE[k][1]), ...main]);
  DL.rare[x.id] = [...new Set(more)].filter(k => !shown.has(MORE[k][1]) && !(k === "reject_done" && main.includes("replace")));
  const dots = `<button class="jb icon" data-more="${SIX.filter(k => !sixOff(x, k) && !main.includes(MORE[k][1]) && !(st === "check" && (k === "again6" || k === "buy"))).concat(DL.rare[x.id]).join(",")}" data-id="${x.id}" title="More things to do with this one">⋯</button>`;
  const del = `<button class="jb del" data-act="delete" data-id="${x.id}" title="Delete: the file goes to the Trash and the track comes off the list (no new search). Undo brings it back">Delete</button>`;
  const active = ["queued", "waiting", "searching", "downloading", "verifying"].includes(st);     // Active: no ⋯
  return icons + acBtn + btns + del + (active ? "" : dots);
}
function jobMenu(btn) {
  let m = $("#job-menu");
  if (!m) { m = document.createElement("div"); m.id = "job-menu"; document.body.appendChild(m); }
  if (m.dataset.for === btn.dataset.id && !m.hidden) { m.hidden = true; return; }
  const jx = DL.items.find(i => i.id === +btn.dataset.id);
  m.innerHTML = btn.dataset.more.split(",").map(k => { const no = jx && SIX.includes(k) && sixOff(jx, k);
    return `<button data-act="${MORE[k][1]}" data-id="${btn.dataset.id}"${no ? ` disabled title="${esc(no)}"` : ""}>${MORE[k][0]}${no ? ` <span class="muted">· ${esc(no)}</span>` : ""}</button>`; }).join("");
  m.dataset.for = btn.dataset.id; m.hidden = false;
  const r = btn.getBoundingClientRect();
  m.style.top = Math.min(r.bottom + 4, innerHeight - m.offsetHeight - 8) + "px";
  m.style.left = Math.max(8, r.right - m.offsetWidth) + "px";
}
document.addEventListener("click", e => {
  const m = $("#job-menu");
  if (!m || m.hidden) return;
  if (e.target.closest("#job-menu")) { const b = e.target.closest("[data-act]"); m.hidden = true; if (b) jobAct(b); return; }
  if (!e.target.closest("[data-more]")) m.hidden = true;
});
// right-click a download: message the person it came from
document.addEventListener("contextmenu", e => {
  const row = e.target.closest("#dl-list .job");
  const x = row && DL.items.find(i => i.id === +row.dataset.id);
  if (!x || !x.user) return;
  e.preventDefault();
  let m = $("#job-menu");
  if (!m) { m = document.createElement("div"); m.id = "job-menu"; document.body.appendChild(m); }
  m.innerHTML = `<button data-msguser="${esc(x.user)}">Message ${esc(x.user)}</button>`;
  m.dataset.for = ""; m.hidden = false;
  m.style.top = Math.min(e.clientY + 2, innerHeight - m.offsetHeight - 8) + "px";
  m.style.left = Math.min(e.clientX + 2, innerWidth - m.offsetWidth - 8) + "px";
});
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-msguser]"); if (!b) return;
  $("#job-menu").hidden = true;
  msgMode(true); await openThread(b.dataset.msguser);
  const t = $("#msg-text"); if (t) t.focus();
});
function renderDL() {
  const sig = JSON.stringify([[...(DL.openSec || [])], DL.unliked && DL.unliked.length, DL.convs && DL.convs.size, [...DL.ticked], DL.tagf, DL.group, DL.lkEdit, DL.limit, DL.sel, DL.items, DL.counts, DL.paused, DL.sort, DL.appOpen, DL.slskOff, DL.slskUp, DL.shareBlock, DL.avoid, DL.asked, DL.clearedLocked]);
  if (sig === DL.sig) return;
  DL.sig = sig;
  $("#dl-sort").hidden = ["locked", "unliked", "quality"].includes(DL.tab);      // those tabs have their own order
  sortOptions();
  $("#dl-delall").hidden = true;            // tick + Select all + Delete / Off the list do this now
  $("#dl-clear").hidden = true;
  const c = DL.counts;
  $("#dl-sum").textContent = ["downloading", "searching", "queued", "waiting", "check", "choose", "notfound", "failed", "done"]
    .filter(k => c[k]).map(k => `${c[k]} ${k === "notfound" ? "not found" : k}`).join(" · ");
  $("#dl-sum").title = $("#dl-sum").textContent;
  $("#dl-pause").textContent = DL.paused ? "Resume" : "Pause";
  const sb = $("#dl-slsk");
  sb.innerHTML = DL.slskOff ? '<span class="dot off"></span> Connect to Soulseek'
    : DL.appOpen ? '<span class="dot wait"></span> Soulseek app has it'
    : `<span class="dot ${DL.slskUp ? "on" : "wait"}"></span> ${DL.slskUp ? "Connected" : "Connecting…"} · Disconnect`;
  $("#dl-root").textContent = DL.shareBlock ? "Soulseek downloads are waiting until your sharing is confirmed (" + DL.shareText + "). Settings → Soulseek → Sharing."
    : DL.slskOff ? "Disconnected from Soulseek: Soulseek downloads wait until you press Connect (Archive downloads carry on)."
    : DL.appOpen ? "Paused: the Soulseek app is open, so Digger has logged out. It carries on when you close the app."
    : "";
  $("#dl-root").hidden = !$("#dl-root").textContent;
  renderNotes();
  dlTabs();
  $("#dl-sound").hidden = !((DL.counts || {}).notfound > 0);
  $("#dl-sound-check").hidden = !((DL.counts || {}).check > 0);
  $("#dl-root").classList.toggle("warn", !!(DL.appOpen || DL.slskOff || DL.shareBlock));
  if (DL.tab === "locked") { $("#dl-list").innerHTML = renderLocked(); return; }
  if (DL.tab === "unliked") { $("#dl-list").innerHTML = renderUnliked(); return; }
  if (DL.tab === "quality") { renderQuality(); return; }
  const all = dlSorted();
  if (DL.goto) { const i = all.findIndex(x => x.id === DL.goto); if (i >= (DL.limit || DL_PAGE)) DL.limit = Math.ceil((i + 1) / DL_PAGE) * DL_PAGE; }
  const shown = all.slice(0, DL.limit || DL_PAGE);
  DL.shownIds = all.map(x => x.id);
  for (const id of [...DL.ticked]) if (!DL.items.some(x => x.id === id)) DL.ticked.delete(id);
  renderDlBar(all.length);
  let lastGroup = null;
  $("#dl-list").innerHTML = shown.map(x => {
    const grp = DL.group === "person" ? (x.user || "No one yet") : DL.group === "record" ? `${x.artist || ""} — ${x.release || x.title || ""}`
      : DL.tab === "needs" ? (x.status === "done" ? "Could be better" : "Decide") : null;
    const gcount = DL.group === "person" ? all.filter(y => (y.user || "No one yet") === grp).length : DL.group === "record" ? all.filter(y => y.album_id === x.album_id).length
      : all.filter(y => (y.status === "done") === (grp !== "Decide")).length;
    const head = grp && grp !== lastGroup ? `<div class="dlgroup">${esc(grp)} <span class="num">${gcount}</span>${DL.group === "person" && x.user ? ` <button type="button" class="tiny ghost" data-msguser="${esc(x.user)}">Message</button>` : ""}</div>` : "";
    lastGroup = grp;
    const acts = jobActions(x);
    const wu = (x.wait_users || []).length ? ` · <span class="wuser" title="Only they had it and they went offline. Digger checks every 10 minutes and asks them for the file when they're back">waiting for ${esc(x.wait_users.join(", "))}</span>` : "";
    const when = wu ? wu : (x.status === "notfound" || x.status === "waiting") && x.not_before ? ` · next try ${new Date(x.not_before * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}` : "";
    const khz = x.khz ? ` · <span class="cert ${x.khz < 19 ? "clo" : "chi"}" title="How high the sound really reaches. A true 320 kbps MP3 reaches about 20 kHz; 16 kHz means it was a 128 kbps file at some point">${x.khz} kHz</span>` : "";
    const sc = x.certainty != null ? ` · <span class="cert c${x.certainty >= 85 ? "hi" : x.certainty >= 50 ? "mid" : "lo"}" title="${esc(x.certainty_why || "")}${x.verify_score != null ? " (match " + x.verify_score.toFixed(3) + ")" : ""}"><span class="sure" aria-hidden="true"><i style="width:${x.certainty}%"></i></span>${x.certainty}% sure</span>`
      : x.verify_score != null ? ` · match ${x.verify_score.toFixed(3)}` : "";
    return head + `<div class="job tickable${DL.expanded.has(x.id) ? " open" : ""}${DL.sel === x.id ? " sel" : ""}${DL.ticked.has(x.id) ? " ticked" : ""}${P.cur && P.cur.v.id === x.video_id ? " playing" : ""}" data-id="${x.id}"><input type="checkbox" class="jtick" data-tick="${x.id}" aria-label="Select ${esc(x.title || x.release || "")}"${DL.ticked.has(x.id) ? " checked" : ""}>${x.cover ? `<img class="jcover" src="${esc(x.cover)}" alt="" onerror="this.style.visibility='hidden'">` : `<div class="noimg jcover"></div>`}
      <div style="min-width:0"><div class="jt">${esc(x.artist)} — ${esc(x.title || x.release)}</div>
        <div class="js"><span class="st ${x.status}">${esc(x.status === "downloading" && x.progress ? Math.round(x.progress) + "%" : x.status)}</span>
          ${x.status === "downloading" && x.bps != null ? `<span class="rate">${rateText(x)}</span> · ` : ""}${x.kind === "release" ? "whole release · " : ""}${esc(x.origin)}${x.step ? " · search step " + x.step : ""}${(x.attempts || 0) > 1 ? ` · <span class="tries" title="How many times Digger has had a go at this one, by any route: automatic retries, Search again, someone coming back online or unlocking">tried ${x.attempts}×</span>` : ""}${sc}${khz}${when}</div>
        ${stepBar(x)}
        ${(x.status === "done" ? x.quality || [] : []).map(t => `<div class="js qbad">${esc(t)}</div>`).join("")}
        ${x.error ? `<div class="js" title="${esc(x.error)}">${esc(x.error)}</div>` : ""}
        ${x.locked && x.locked.length ? `<div class="js lockd"><svg class="ic" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg> ${new Set(x.locked.map(l => l.user)).size} user${new Set(x.locked.map(l => l.user)).size === 1 ? " has" : "s have"} it locked (friends only) — click to see who</div>
          <div class="jl lockl">${lockedByUser(x.locked).map(g => `<div class="lk"><span><b>${esc(g.user)}</b> · ${g.files.length} file${g.files.length === 1 ? "" : "s"}: ${g.files.slice(0, 2).map(l => esc((l.path || "").split(/[\\/]/).pop()) + (l.bitrate ? " (" + l.bitrate + " kbps)" : l.ext ? " (" + esc(l.ext) + ")" : "")).join(" · ")}${g.files.length > 2 ? " …" : ""}</span>${g.banned
            ? '<span class="bn">banned you</span>'
            : `${g.warned ? '<span class="wn">warned you</span> ' : ""}<button class="jb" data-ask="${esc(g.user)}" data-id="${x.id}" title="Message ${esc(g.user)} to ask for this track"><svg class="ic" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 6h16v10H8l-4 4z"/></svg> Ask</button>`}</div>`).join("")}</div>` : ""}
        ${(x.locked_better || []).length ? `<div class="js lockd">${lockedByUser(x.locked_better).filter(g => !g.banned).map(g => `<span>${esc(g.user)} has it as ${esc((g.files[0].ext || "").toUpperCase())}, locked <button class="jb" data-askbetter="${esc(g.user)}" data-id="${x.id}" title="Message ${esc(g.user)} to ask for their lossless copy. If they add you, press They added me in the Locked tab and it replaces this MP3">Ask for it</button></span>`).join(" · ")}</div>` : ""}
        ${x.user ? `<div class="js" title="${esc(x.file)}">${esc(x.user)}: ${esc((x.file || "").split(/[\\/]/).pop())}</div>` : ""}
        ${x.status === "downloading" ? `<div class="bar2"><i style="width:${x.progress || 0}%"></i></div>` : ["searching", "verifying"].includes(x.status) ? '<div class="bar2 ind"><i></i></div>' : ["queued", "waiting"].includes(x.status) ? '<div class="bar2"><i style="width:0"></i></div>' : ""}
        ${["searching", "queued", "waiting", "downloading", "verifying"].includes(x.status) ? searchWhere(x) : ""}
        ${x.status === "notfound" || x.status === "failed" ? nfWhy(x) : ""}
        ${x.missing ? `<div class="js qbad">The file isn't there any more (moved or deleted outside Digger)</div>` : ""}
        ${DL.expanded.has(x.id) ? infoBlock(x) : ""}
        ${x.certainty_why ? `<div class="jl">How sure: ${esc(x.certainty_why)}${x.verify_score != null ? " (sound match " + x.verify_score.toFixed(3) + ")" : ""}</div>` : ""}
        <div class="jl">${esc((x.log || []).join("\n"))}</div></div>
      <div class="ja">${acts}</div></div>`;
  }).join("") + (all.length > shown.length ? `<div class="dlmore-rows" id="dl-morerows">Showing ${shown.length} of ${all.length} · <button type="button" class="jb" id="dl-showmore">Show more</button></div>` : "")
    + (DL.tab === "needs" && all.length <= shown.length ? needsExtra() : "") || (dlWords().length ? `<p class="muted" style="padding:14px">Nothing in ${DL.tab && DL.tab !== "all" ? "this tab" : "your downloads"} matches “${esc($("#dl-q").value.trim())}”.${DL.tab && DL.tab !== "all" ? ' <button type="button" class="tiny ghost" data-dltab="all">Search all</button>' : ""}</p>` : '<p class="muted" style="padding:14px">Nothing yet. Press G on a track, or ⤓ next to it.</p>');
}
$("#btn-dl").onclick = () => { if (DL.open && MSG.open) { msgMode(false); railMark(); return; } if (!DL.open) msgMode(false); DL.open = !DL.open; DL.sig = ""; $("#dlpanel").classList.toggle("hidden", !DL.open); if (DL.open) refreshJobs(true); railMark(); };
$("#dl-q").addEventListener("input", () => { DL.sig = ""; renderDL(); });
$("#dl-q").addEventListener("keydown", e => { if (e.key === "Escape" && e.target.value) { e.target.value = ""; renderDL(); e.stopPropagation(); } });
$("#dl-list").addEventListener("click", e => { const b = e.target.closest("[data-dltab]"); if (b) { DL.tab = "all"; store.set("dlTab", "all"); DL.sig = ""; renderDL(); } });
$("#dl-close").onclick = () => $("#btn-dl").click();
$("#dl-clear").onchange = async e => {
  const what = e.target.value; e.target.value = ""; if (!what) return;
  const label = { done: "finished downloads", failed: "not-found and failed downloads (they stop being retried)",
    cancelled: "cancelled downloads", all: "everything that isn't downloading or queued",
    everything: "EVERYTHING, including queued downloads and the one in progress (it will be stopped)" }[what];
  if (!confirm(`Clear ${label} from the list? Your downloaded files stay where they are.`)) return;
  const j = await api("/api/queue_clear", { what });
  toast(`Cleared ${j.cleared}`); refreshJobs(true);
};
try { DL.sort = localStorage.getItem("dlSort") || ""; } catch { DL.sort = ""; }
$("#dl-sort").value = DL.sort;
try { DL.lkSort = localStorage.getItem("lkSort") || ""; } catch { DL.lkSort = ""; }
document.addEventListener("change", e => {
  if (e.target.id !== "lk-sort") return;
  DL.lkSort = e.target.value; try { localStorage.setItem("lkSort", DL.lkSort); } catch {}
  DL.sig = ""; renderDL();
});
$("#dl-sort").onchange = e => {
  const v = e.target.value;
  if (v.startsWith("g:")) { DL.gsort = v.slice(2); store.set("dlGsort", DL.gsort); }
  else { DL.sort = v; try { localStorage.setItem("dlSort", DL.sort); } catch {} }
  DL.sig = ""; renderDL();
};
DL.gsort = store.get("dlGsort", "count");
$("#dl-retry").onclick = async () => {
  const j = await api("/api/queue_retry", {});
  toast(j.retried ? `Trying ${j.retried} again` : "Nothing failed or not found to retry"); refreshJobs(true);
};
$("#dl-sound").onclick = () => bySoundAll("notfound");
$("#dl-sound-check").onclick = () => bySoundAll("check");
async function bySoundAll(which) {
  const j = await api("/api/queue_by_sound", { which });
  if (j.error) return toast(j.error, 3000);
  const extra = [j.same_release ? `${j.same_release} more on the same releases get filed from those` : "",
                 j.too_big ? `${j.too_big} skipped: releases with more than ${j.limit} tracks` : "",
                 j.tried ? `${j.tried} already tried by sound` : ""].filter(Boolean).join(" · ");
  toast(j.started ? `Fetching ${j.started} release${j.started === 1 ? "" : "s"} to find tracks by sound` + (extra ? ". " + extra : "") : "Nothing to do" + (extra ? ": " + extra : ""), 5000);
  refreshJobs(true);
}
document.addEventListener("click", e => { if (e.target.closest("#note-gone")) document.querySelector('.rnav[data-go="lib"]').click(); });
$("#dl-libcheck").onclick = () => { $("#dl-more-menu").hidden = true; document.querySelector('.rnav[data-go="lib"]').click(); };
$("#dl-more").onclick = e => { e.stopPropagation(); $("#dl-more-menu").hidden = !$("#dl-more-menu").hidden; };
document.addEventListener("click", e => { if (!e.target.closest("#dl-more")) $("#dl-more-menu").hidden = true; });
$("#dl-pause").onclick = async () => { await api("/api/queue_pause", { paused: !DL.paused }); refreshJobs(true); };
$("#dl-list").addEventListener("click", async e => {
  const up = e.target.closest("[data-unpick]");
  if (up) { up.checked ? DL.unPick.add(up.dataset.unpick) : DL.unPick.delete(up.dataset.unpick); DL.sig = ""; return renderDL(); }
  const ua = e.target.closest("[data-unall],[data-unnone]");
  if (ua) {
    const why = ua.dataset.unall || ua.dataset.unnone;
    for (const x of DL.unliked.filter(x => x.why === why)) ua.dataset.unall ? DL.unPick.add(x.album_id + "|" + x.video_id) : DL.unPick.delete(x.album_id + "|" + x.video_id);
    DL.sig = ""; return renderDL();
  }
  const ud = e.target.closest("#un-del");
  if (ud) {
    if (!armDelete(ud)) return;
    const items = [...DL.unPick].map(k => { const [album_id, video_id] = k.split("|"); return { album_id, video_id }; });
    ud.disabled = true;
    const r = await api("/api/delete_downloads", { items });
    toast(`Moved ${r.deleted} file${r.deleted === 1 ? "" : "s"} to the Trash` + (r.errors && r.errors.length ? ` · ${r.errors.length} couldn't be moved: ${r.errors[0]}` : ""), 5000);
    DL.unPick = new Set(); DL.unlikedAt = 0; DL.unliked = null; return loadUnliked();
  }
  if (e.target.closest("[data-lkshow]")) { DL.showAsked = !DL.showAsked; DL.sig = ""; return renderDL(); }
  const lk = e.target.closest("[data-lkdraft]");
  if (lk) {
    const o = lockOwners(true).find(x => x.user === lk.dataset.lkdraft); if (!o) return;
    const cvx = (DL.convs && DL.convs.get(o.user)) || {};
    const replied = o.asked && cvx.last_in && (cvx.last_at || 0) > o.asked;
    DL.lkEdit = o.user;
    DL.lkText = replied ? "" : o.asked ? `Hi again! Just checking you saw my message about ${o.jobs.length === 1 ? o.jobs[0].name : "those tracks"}. No worries if not. Thanks!` : lockDraft(o);
    DL.sig = ""; renderDL();
    const t = $("#lk-text"); if (t) { t.focus(); t.setSelectionRange(t.value.length, t.value.length); }
    return;
  }
  if (e.target.closest("[data-lkcancel]")) { DL.lkEdit = null; DL.sig = ""; return renderDL(); }
  const th = e.target.closest("[data-lkthread]");
  if (th) { msgMode(true); return openThread(th.dataset.lkthread); }
  const lf = e.target.closest("[data-lkfriend]");
  if (lf) {
    lf.disabled = true;
    const r = await api("/api/unlocked_by", { user: lf.dataset.lkfriend });
    if (r.error) { lf.disabled = false; return toast(r.error, 5000); }
    toast((r.queued ? `Getting ${r.queued} track${r.queued === 1 ? "" : "s"} from ${lf.dataset.lkfriend}` : `Nothing to get from ${lf.dataset.lkfriend}`)
      + (r.held ? ` · ${r.held} waiting for you to check first` : ""), 5000);
    DL.sig = ""; return refreshJobs(true);
  }
  const ls = e.target.closest("[data-lksend]");
  if (ls) {
    const o = lockOwners(true).find(x => x.user === ls.dataset.lksend); if (!o) return;
    const typed = DL.lkEdit === o.user && $("#lk-text") ? $("#lk-text").value.trim() : null;
    if (typed === "") return toast("Write something first");
    ls.disabled = true;
    const r = await api("/api/message", { user: o.user, text: typed ?? lockDraft(o), ask: o.jobs.map(j => j.id) });
    if (!r.error) { DL.lkEdit = null; DL.lkText = ""; }
    if (r.error) { ls.disabled = false; toast(r.error, 5000); if (r.duplicate) { DL.sig = ""; refreshJobs(true); } return; }
    toast(`Sent to ${o.user}`, 1500); DL.sig = ""; return refreshJobs(true);
  }
  const ab = e.target.closest("[data-askbetter]");
  if (ab) {
    const x = DL.items.find(i => i.id === +ab.dataset.id); const l = x && (x.locked_better || []).find(k => k.user === ab.dataset.askbetter); if (!l) return;
    return askFor(l.user, lockDraft({ jobs: [{ name: `${x.artist} - ${x.title || x.release}`, file: (l.path || "").split(/[\\/]/).pop(), better: true, ext: (l.ext || "").toUpperCase() }] }));
  }
  const ask = e.target.closest("[data-ask]");
  if (ask) return openPerson(ask.dataset.ask);      // see everything they have first, then ask once
  const more = e.target.closest("[data-more]");
  if (more) return jobMenu(more);
  // the title or the cover: open the record in Dig (the rest of the row opens Info)
  const tc = !e.target.closest("[data-act],button,input,a") && e.target.closest("#dl-list .job .jt, #dl-list .job .jcover");
  if (tc) {
    const x = DL.items.find(i => i.id === +tc.closest(".job").dataset.id); if (!x) return;
    if (/^kept:/.test(String(x.album_id))) return toast("A kept file has no record to open", 2000);
    let rel; try { rel = await getRelease(x.album_id); } catch { return toast("Couldn't open that record"); }
    document.querySelector('.rnav[data-go="dig"]').click();
    S.shown = rel; renderDeck(); $("#deck").scrollTop = 0; return;
  }
  const b = e.target.closest("[data-act]");
  if (!b) {
    if (!e.target.closest("#dl-list .job .js")) return;        // only the text lines open Info, not the row's background
    const j = e.target.closest(".job"); if (!j) return;
    const id = +j.dataset.id;
    if (DL.expanded.has(id)) DL.expanded.delete(id); else DL.expanded.add(id);
    j.classList.toggle("open", DL.expanded.has(id));
    return;
  }
  return jobAct(b);
});
// Where to buy a track Soulseek doesn't have: pages found on Bandcamp / iTunes, then searches on the other stores
async function openBuy(x, refresh) {
  const d = $("#buy");
  $("#buy-for").textContent = "Looking…"; $("#buy-list").innerHTML = "";
  if (!d.open) d.showModal();
  const j = await api(`/api/buy?job=${x.id}` + (refresh ? "&refresh=1" : ""));
  if (j.error) { $("#buy-for").textContent = j.error; return; }
  $("#buy-for").textContent = j.looked_for;
  const link = (u, t) => `<a href="${esc(u)}" target="_blank" rel="noopener">${t}</a>`;
  $("#buy-list").innerHTML =
    (j.found.length ? `<h4>Found</h4><ul class="buyl">${j.found.map(f => `<li><span class="bst">${esc(f.store)}</span>${link(f.url, esc(f.name))}
        <span class="muted">${f.what === "release" ? "the release" : ""}${f.album ? esc(f.album) : ""}${f.price ? " · " + esc(f.price) : ""}</span></li>`).join("")}</ul>`
      : `<p class="muted">${j.errors.length === 2 ? "Couldn't reach Bandcamp or iTunes just now - try Look again." : `Not on ${j.errors.length ? (j.errors[0] === "iTunes" ? "Bandcamp" : "iTunes") + ` (couldn't reach ${esc(j.errors[0])} just now)` : "Bandcamp or iTunes"}.`}</p>`) +
    `<h4>Search the stores</h4><p class="buys">${j.searches.map(f => link(f.url, esc(f.store)) + (f.note ? ` <span class="muted">(${esc(f.note)})</span>` : "")).join(" · ")}</p>`;
  $("#buy-again").onclick = () => openBuy(x, true);
}
async function jobAct(b) {
  const x = DL.items.find(i => i.id === +b.dataset.id); if (!x) return;
  const act = b.dataset.act;
  if (act === "playorig" || act === "playfile") return playJob(x, act === "playfile");
  if (act === "ab") return playJob(x, !(P.cmp && P.cmp.id === x.id && P.cmp.file));
  if (act === "info") { DL.expanded.has(x.id) ? DL.expanded.delete(x.id) : DL.expanded.add(x.id); DL.sel = x.id; DL.sig = ""; return renderDL(); }
  if (act === "reveal") return api("/api/reveal", { path: x.path });
  if (act === "pick") return openChoose(x);
  if (act === "buy") return openBuy(x);
  if (act === "msg") { $("#job-menu").hidden = true; msgMode(true); await openThread(x.user); const t = $("#msg-text"); if (t) t.focus(); return; }
  // no "are you sure?": Delete and No can be undone for 10 seconds
  const res = await api(`/api/queue/${x.id}/${act === "startnow" || act === "searchnow" ? "retry" : act}`, {});
  if (res && res.undo) { undoOffer(res.undo, `${{ right: "Confirmed", reject: "Turned down", replace: "Looking for another copy of", delete: "Deleted", clear: "Took off the list", keep_retry: "Kept", keep_stop: "Kept" }[act] || "Done"} ${x.title || x.release || ""}`); refreshJobs(true); return; }
  if (res && res.error) toast(res.error);
  else if (res && res.already) toast(`That exact file is already in _Kept (${res.already}) - not kept twice`);
  else if (act === "keep_retry") toast("Kept (it's in Kept) - looking for the track again", 3000);
  else if (act === "keep_stop") toast("Kept (it's in Kept) - stopped looking for this one", 3000);
  else if (act === "by_sound") toast("Fetching the release to find the track by its sound");
  else if (act === "yt_upscale") toast("Comparing YouTube uploads, then getting the cleanest (upscaled if it needs it) - a few minutes");
  else if (act === "right") toast("Confirmed — off the list", 1200);
  else if (act === "delete") toast(res && res.binned ? "In the Trash and off the list" : "Off the list", 1500);
  else if (act === "replace") toast("Looking for another copy - yours stays until a surer or better one arrives", 3000);
  else if (act === "better") toast("Looking for a better copy - this one stays until one turns up");
  else if (act === "upscale") toast("Upscaling with Apollo - a few minutes. The original goes to _Kept");
  refreshJobs(true);
}
// drag the Downloads panel's left edge to make it wider or narrower (remembered)
(() => {
  const panel = $("#dlpanel"), grip = document.createElement("div");
  grip.id = "dl-grip"; grip.title = "Drag to resize"; panel.appendChild(grip);
  const setW = w => { panel.style.width = Math.max(420, Math.min(innerWidth - 80, w)) + "px"; };
  const saved = +store.get("dlWidth", 0); if (saved && innerWidth > 700) setW(saved);
  grip.addEventListener("pointerdown", e => {
    e.preventDefault(); grip.setPointerCapture(e.pointerId);
    const move = ev => setW(innerWidth - ev.clientX);
    const up = () => { grip.removeEventListener("pointermove", move); store.set("dlWidth", panel.offsetWidth); };
    grip.addEventListener("pointermove", move); grip.addEventListener("pointerup", up, { once: true });
  });
})();
// Play a download's original (the video/stream it was matched to) or the downloaded file, carrying on from
// the same point when you switch between the two, so you can check it's the right track
async function playJob(x, file) {
  let rel;
  if (/^kept:/.test(String(x.album_id))) {          // a file you kept: there's no record or original, only the file
    rel = { id: x.album_id, title: x.release || "Kept", artist: x.artist || "", cover: "", videos: [{ id: "kept:" + x.id, title: x.title || "", artist: x.artist || "", dead: 1 }],
            tracks: [], styles: [], credits: [], sources: [], found_on: [] };
    file = true;
  } else
  try { rel = await getRelease(x.album_id); } catch (e) { return toast("Couldn't open that record"); }
  let k = rel.videos.findIndex(v => v.id === x.video_id); if (k < 0) k = 0;
  const v = rel.videos[k]; if (!v) return toast("Nothing to play for this record");
  const same = P.cur && P.cur.v.id === v.id;
  P.startAt = same ? P.time() : 0;
  P.force = file ? { job: x.id } : { orig: true, jid: x.id };
  S.rel = rel; S.vidx = k; P.playSecs = 0;
  P.load(rel, v);
  $("#np-cover").src = rel.cover || ""; $("#np-cover").style.visibility = rel.cover ? "visible" : "hidden";
  $("#np-title").textContent = `${v.artist} — ${v.title}`;
  $("#np-sub").textContent = (file ? "Downloaded file · " : "Original · ") + rel.title;
  S.shown = rel; renderDeck();
  if (!file && !v.dead) toast("Original playing. ▶ file plays the download from the same point");
  DL.sig = ""; refreshJobs(true);
}

function openChoose(x) {
  $("#choose-for").innerHTML = `<b>${esc(x.artist)} — ${esc(x.title || x.release)}</b><span class="muted"> · searched “${esc(x.query || "")}” · ${(x.results || []).length} copies, best first</span>`;
  const mb = b => b ? (b / 1048576).toFixed(1) + " MB" : "";
  const quality = r => r.bitrate ? `${r.bitrate} kbps` : r.bitdepth ? `${r.bitdepth}-bit${r.samplerate ? " · " + Math.round(r.samplerate / 100) / 10 + " kHz" : ""}` : (r.samplerate ? Math.round(r.samplerate / 100) / 10 + " kHz" : "");
  const speed = r => [r.free === true || r.free === "true" ? "Free" : r.queue ? `Queue ${r.queue}` : "", r.speed ? (r.speed > 1048576 ? (r.speed / 1048576).toFixed(1) + " MB/s" : Math.round(r.speed / 1024) + " KB/s") : ""].filter(Boolean).join(" · ");
  const name = p => (p || "").split(/[\\/]/).pop();
  $("#choose-list").innerHTML = `<table class="ctab"><thead><tr><th scope="col" style="width:13%">Person</th><th scope="col" style="width:34%">File</th>
    <th scope="col" style="width:7%">Type</th><th scope="col" style="width:14%">Quality</th><th scope="col" style="width:9%">Length</th>
    <th scope="col" style="width:13%">Speed</th><th scope="col" style="width:10%" class="r"><br></th></tr></thead><tbody>` +
    (x.results || []).map((r, k) => `<tr data-k="${k}"><th scope="row">${esc(r.user)}${k === 0 ? ' <span class="tag ok">Best match</span>' : ""}</th>
      <td title="${esc(r.path)}"><div class="ell">${esc(name(r.path))}</div><div class="muted ell small">${esc((r.path || "").replace(/[\\/][^\\/]*$/, ""))}</div></td>
      <td>${esc((r.ext || "").toUpperCase())}</td><td class="num">${esc(quality(r))}</td>
      <td class="num">${r.length ? fmtT(r.length) : ""}<div class="muted small">${mb(r.size)}</div></td>
      <td>${esc(speed(r))}</td><td class="r"><button type="button" class="jb${k === 0 ? " ok" : ""}" data-k="${k}">Get</button></td></tr>`).join("") + "</tbody></table>";
  $("#choose-list").onclick = async e => {
    const btn = e.target.closest("button[data-k]"); if (!btn) return;
    await api(`/api/queue/${x.id}/choose`, { index: +btn.dataset.k });
    $("#choose").close(); toast("Downloading your pick"); refreshJobs(true);
  };
  $("#choose").showModal();
}
// every 3 s while the Downloads panel is open, every 10 s otherwise (enough for the badge and liked marks)
let jobTick = 0;
setInterval(() => { if (document.hidden) return; if (DL.open || ++jobTick % 3 === 0) refreshJobs(); }, 3000);   // a hidden tab doesn't poll
refreshJobs();

// batch grabs
async function grabView(scope) {
  const f = S.f, filter = { status: f.status, order: f.order, seed: S.seed, style_mode: f.style_mode, style: f.styles, nostyle: f.nostyles || [] };
  for (const k of ["genre", "country", "year_from", "year_to", "label", "artist", "q", "source", "dl"]) if (f[k]) filter[k] = f[k];
  if (scope === "liked") filter.status = f.status === "all" || f.status === "unplayed" ? "liked" : f.status;
  const what = scope === "liked" ? "every liked track in this view" : `all ${S.total.toLocaleString()} releases in this view`;
  if (!confirm(`Queue downloads for ${what}?`)) return;
  const j = await api("/api/grab_batch", { filter, scope });
  toast(`Queued ${j.queued}`); refreshJobs();
}
$("#grab-liked").onclick = () => grabView("liked");
$("#grab-all").onclick = () => grabView("all");

// download settings
const DKEYS = ["acoustid_key", "official_lengths", "preset", "max_step", "what", "release_max_tracks", "quality", "formats", "length_tol", "strict_mix", "handpick", "auto_on_like", "like_delay_min",
  "keep_looking", "retry_hours", "verify", "user_daily_cap", "concurrent", "compilations", "numbering", "file_name", "comment_url", "root", "config", "listen_port", "like_on_download", "lossless_to", "keep_original", "rb_xml", "rb_cues", "rb_liked_only", "rb_path", "want_on_notfound", "parallel", "normalise", "normalise_db", "app_pause", "app_dirs", "share", "share_extra", "require_sharing"];
let DS = null;
// ------------------------------------------------------------ Settings → Soulseek: shared folders
let SF = [];
async function loadShareFolders() {
  let j; try { j = await api("/api/share_folders"); } catch { return; }
  SF = j.folders || [];
  renderShareFolders();
}
function shareExtra() { return $("#d-share_extra").value.split("\n").map(x => x.trim()).filter(Boolean); }
function renderShareFolders() {
  const extra = shareExtra(), have = new Map(SF.map(f => [f.path, f]));
  const rows = [SF.find(f => f.downloads) || { path: DS && DS.root || "", name: "Digger downloads", drive: "", present: true, downloads: true }]
    .concat(extra.filter((p, i, a) => { const n = p.replace(/\/+$/, ""); return n !== (SF.find(f => f.downloads) || {}).path && n !== (DS && DS.root) && a.indexOf(p) === i; }).map(p => have.get(p.replace(/\/+$/, "")) || { path: p, name: p.split("/").filter(Boolean).pop(), drive: p.startsWith("/Volumes/") ? p.split("/")[2] : "This Mac", present: null, files: null, pending: true }));
  const total = SF.reduce((a, f) => a + (f.present && f.files ? f.files : 0), 0);
  $("#sf-total").textContent = total ? `${total.toLocaleString()} files shared now` : "";
  $("#sf-rows").innerHTML = rows.map(f => `<tr>
      <th scope="row"><div class="sfn">${esc(f.name)}</div><div class="muted sfp">${esc(f.path)}</div></th>
      <td>${esc(f.drive || "")}</td>
      <td>${f.pending ? '<span class="muted">Added: being shared</span>' : f.present ? '<span class="dot on"></span> Plugged in' : '<span class="dot off"></span> Unplugged: skipped until it\'s back'}</td>
      <td class="r num">${f.files != null && f.present ? f.files.toLocaleString() : f.downloads && !$("#d-share").checked ? "off" : "—"}</td>
      <td class="r">${f.downloads ? "" : `<button type="button" class="tiny ghost" data-sf-rm="${esc(f.path)}">Remove</button>`}</td></tr>`).join("");
}
// adding or removing a shared folder takes effect straight away (no Save needed: it was easy to miss)
async function saveShares(msg) {
  try { await api("/api/dlsettings", { share_extra: shareExtra().join("\n") }); toast(msg, 2500); }
  catch (e) { toast("Couldn't save: " + e.message, 4000); }
  setTimeout(loadShareFolders, 1500);
}
$("#sf-rows").addEventListener("click", e => {
  const p = e.target.dataset.sfRm; if (!p) return;
  $("#d-share_extra").value = shareExtra().filter(x => x !== p).join("\n");
  renderShareFolders(); saveShares("Removed - Soulseek stops sharing it in a minute");
});
$("#sf-add").onclick = () => { $("#sf-addrow").hidden = false; $("#sf-path").focus(); };
$("#sf-cancel").onclick = () => { $("#sf-addrow").hidden = true; $("#sf-path").value = ""; };
$("#sf-ok").onclick = () => {
  const p = $("#sf-path").value.trim().replace(/^["']|["']$/g, "");
  if (!p.startsWith("/") && !p.startsWith("~")) return toast("Paste the folder's full path, starting with /", 2500);
  if (!shareExtra().includes(p)) $("#d-share_extra").value = shareExtra().concat(p).join("\n");
  $("#sf-cancel").click(); renderShareFolders(); saveShares("Added - Soulseek starts sharing it in a minute");
};
$("#sf-path").addEventListener("keydown", e => { e.stopPropagation(); if (e.key === "Enter") { e.preventDefault(); $("#sf-ok").click(); } });
$("#d-share").addEventListener("change", renderShareFolders);

async function loadDS() {
  const j = await api("/api/dlsettings"); DS = j;
  for (const k of DKEYS) {
    const el = $("#d-" + k); if (!el) continue;
    const v = j.settings[k];
    if (el.type === "checkbox") el.checked = !!v; else el.value = Array.isArray(v) ? v.join(", ") : (v ?? "");
  }
  const sf = Object.keys(j.shops_failing || {});
  $("#shops-state").textContent = sf.length ? `· last time ${sf.join(", ")} didn't answer` : "";
  $("#shops-state").title = sf.map(k => `${k}: ${j.shops_failing[k]}`).join("\n");
  loadRB(); loadWant(); loadDP(); loadShareFolders();
  const ss = j.soulseek || {}, sl = j.slskd || {};
  $("#d-backend-state").textContent = (ss.text || "") + (sl.version ? ` (slskd ${sl.version})` : "");
  const ap = j.app || {};
  $("#app-dirs-now").textContent = (ap.dirs && ap.dirs.length ? "Looking in: " + ap.dirs.join(" · ") : "Couldn't find the app's download folder - add it above") +
    (ap.open ? " · the app is open now, so Digger is logged out" : "") +
    (ap.scan && ap.scan.at ? ` · last checked ${new Date(ap.scan.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}${ap.scan.running ? " (checking…)" : `, ${ap.scan.found} found`}` : "");
  $("#d-root-now").textContent = `Now saving to: ${j.root}` + (j.config_found ? "" : "  ·  login file not found");
}
function readDS() {
  const out = {};
  for (const k of DKEYS) {
    const el = $("#d-" + k); if (!el) continue;
    out[k] = el.type === "checkbox" ? el.checked : (el.type === "number" || k === "max_step") ? +el.value : k === "formats" ? el.value.split(/[ ,]+/).filter(Boolean).map(x => x.toLowerCase()) : el.value.trim();
  }
  return out;
}
$("#d-preset").addEventListener("change", () => {
  const p = DS && DS.presets[$("#d-preset").value]; if (!p) return;
  for (const [k, v] of Object.entries(p)) { const el = $("#d-" + k); if (el) { if (el.type === "checkbox") el.checked = !!v; else el.value = v; } }
});
for (const k of DKEYS) { const el = $("#d-" + k); if (el && k !== "preset" && !k.startsWith("rb_") && !["parallel", "normalise", "normalise_db", "acoustid_key", "official_lengths"].includes(k)) el.addEventListener("change", () => { $("#d-preset").value = "custom"; }); }
$("#d-test").onclick = async () => {
  const t0 = Date.now();
  const tick = setInterval(() => { $("#d-test-out").textContent = `Logging in and searching… ${Math.round((Date.now() - t0) / 1000)}s`; }, 1000);
  $("#d-test-out").textContent = "Logging in and searching…";
  try {
    await api("/api/dlsettings", readDS());
    const j = await api("/api/dltest", {});
    $("#d-test-out").textContent = j.problem ? j.problem : j.parsed ? `OK — ${j.parsed} files found${j.locked ? ` (+${j.locked} locked)` : ""}. First: ${j.first[0].user}: ${j.first[0].path.split(/[\\/]/).pop()}` : `No results read. exit ${j.exit}. ${(j.stderr_tail || j.stdout_head || "").slice(-300)}`;
    console.log("sockseek test", j);
  } catch (e) { $("#d-test-out").textContent = e.message; }
  clearInterval(tick);
};

// Discogs wantlist for releases not on Soulseek
async function loadWant() {
  try {
    const w = await api("/api/wantlist");
    $("#want-state").textContent = !w.token ? "(needs your Discogs token, below)" : w.error ? `· ${w.error}` :
      w.total ? `· ${w.added_total} added so far` + (w.total > w.added_total ? `, ${w.total - w.added_total} were already on it` : "") : "";
  } catch (e) { /* ignore */ }
}

// likes made in the Discogs Player app
async function loadDP() {
  try {
    const d = await api("/api/dp_import");
    if (!d.found) { $("#dp-import").closest("p").style.display = "none"; return; }
    $("#dp-state").textContent = d.running ? "Importing…" : d.error ? d.error : d.last ? `Last: ${d.added} likes, ${d.albums} new records (${d.last}). Runs each time Digger starts.` : "";
  } catch (e) { /* ignore */ }
}
$("#dp-import").onclick = async () => {
  $("#dp-state").textContent = "Importing…";
  const d = await api("/api/dp_import", {});
  toast(d.error ? d.error : `${d.added} new likes from Discogs Player` + (d.albums ? `, ${d.albums} records added` : ""));
  loadDP(); if (d.added) load();
};

// rekordbox library
async function loadRB() {
  try {
    const r = await api("/api/rekordbox");
    $("#rb-state").textContent = r.error ? `Problem: ${r.error}` :
      `${r.path}` + (r.last ? ` · ${r.tracks} tracks, ${r.playlists} style playlists · updated ${r.last}` : " · not written yet") +
      (r.files > r.analysed ? ` · finding cues: ${r.analysed}/${r.files} done` : "");
  } catch (e) { $("#rb-state").textContent = e.message; }
}
$("#rb-write").onclick = async () => {
  $("#rb-state").textContent = "Writing…";
  await api("/api/dlsettings", readDS());
  const r = await api("/api/rekordbox", {});
  toast(r.error ? "Rekordbox: " + r.error : `Rekordbox library updated: ${r.tracks} tracks`);
  loadRB();
};

// fix tags / names / artwork, link earlier downloads
async function runTidy(albumId, move) {
  const j = await api("/api/tidy", { album_id: albumId || null, move });
  if (j.error) return toast(j.error);
  toast(albumId ? "Fixing this release's files…" : "Fixing all downloads…");
  const poll = setInterval(async () => {
    const t = await api("/api/tidy_status");
    const msg = `${t.done}/${t.total} files · ${t.moved} renamed/moved · ${t.art} with artwork` + (t.converted ? ` · ${t.converted} converted` : "") + (t.missing ? ` · ${t.missing} missing` : "") + (t.errors.length ? ` · ${t.errors.length} problems` : "");
    if ($("#d-tidy-out")) $("#d-tidy-out").textContent = msg;
    if (!t.running) {
      clearInterval(poll); toast("Done: " + msg);
      if (t.errors.length) console.log("tidy problems", t.errors);
      refreshJobs(true);
    }
  }, 800);
}
$("#d-tidy").onclick = async () => {
  if (!confirm("Rewrite tags, rename and add artwork to every downloaded file" + ($("#d-tidy-move").checked ? ", moving them into Artist/Release folders" : "") + "?")) return;
  await api("/api/dlsettings", readDS());
  runTidy(null, $("#d-tidy-move").checked);
};
$("#d-norm-all").onclick = async () => {
  if (!confirm("Peak-normalise every file you've downloaded? WAV/AIFF/FLAC are rewritten at the same quality; MP3s are adjusted losslessly in 1.5 dB steps (no re-encoding). Re-analyse them in Rekordbox afterwards.")) return;
  await api("/api/dlsettings", readDS());
  await api("/api/normalise_all", {});
  const poll = setInterval(async () => {
    const n = await api("/api/normalise_status");
    $("#d-tidy-out").textContent = `Normalising: ${n.done}/${n.total} files · ${n.changed} changed` + (n.errors.length ? ` · ${n.errors.length} problems (see console)` : "");
    if (!n.running) { clearInterval(poll); toast(`Normalised ${n.changed} files`); if (n.errors.length) console.log("normalise problems", n.errors); }
  }, 1000);
};
$("#d-link").onclick = async () => {
  $("#d-tidy-out").textContent = "Reading sockseek's download lists…";
  try {
    const j = await api("/api/link_existing", {});
    $("#d-tidy-out").textContent = j.error ? j.error :
      `Linked ${j.tracks} tracks and ${j.release_files} files from ${j.releases} releases.` + (j.unmatched.length ? ` ${j.unmatched.length} couldn't be matched (see console).` : "");
    if (j.unmatched && j.unmatched.length) console.log("unmatched", j.unmatched);
    refreshJobs(true);
  } catch (e) { $("#d-tidy-out").textContent = e.message; }
};

// ------------------------------------------------------------ search history
const HKEYS = ["genre", "country", "hide", "styles", "nostyles", "style_mode", "year_from", "year_to", "label", "artist", "artist_id", "label_id", "q", "status", "dl", "order", "source", "format", "live_sort"];
function searchState() {
  const f = {};
  for (const k of HKEYS) {
    const v = S.f[k];
    if (Array.isArray(v) ? v.length : (v !== "" && v != null)) f[k] = v;
  }
  if (f.style_mode === "any") delete f.style_mode;
  if (f.status === "all") delete f.status;
  if (f.order === "shuffle") delete f.order;
  if (S.mode !== "bc") { delete f.bc_sort; delete f.bc_format; }
  if (S.mode !== "ia") { delete f.ia_coll; delete f.ia_sort; } else if (f.ia_sort === "downloads") delete f.ia_sort;
  if (S.mode !== "live" && S.mode !== "ia") delete f.hide;
  if (S.mode === "ia") { for (const k of ["format", "live_sort", "status", "dl", "order", "source", "label", "style_mode", "country", "genre"]) delete f[k]; }
  else if (S.mode === "bc") { for (const k of ["format", "live_sort", "status", "dl", "order", "source", "year_from", "year_to", "label", "artist", "q", "style_mode", "country", "nostyles"]) delete f[k]; if (f.bc_sort === "top") delete f.bc_sort; }
  else if (S.mode === "local") { delete f.format; delete f.live_sort; } else { delete f.status; delete f.order; delete f.source; if (f.format === "Vinyl") delete f.format; }
  return f;
}
function hasCriteria(f) { return Object.keys(f).some(k => ["styles", "nostyles", "year_from", "year_to", "label", "artist", "q", "source", "status", "dl", "genre", "country", "bc_sort", "bc_format", "ia_coll", "ia_sort"].includes(k)); }
let histT;
function rememberSearch() {
  const f = searchState(); if (!hasCriteria(f)) return;
  const mode = S.mode, total = S.total;
  clearTimeout(histT);
  // only keep a search you stayed on for a moment, not every keystroke
  histT = setTimeout(() => {
    if (JSON.stringify(searchState()) !== JSON.stringify(f) || S.mode !== mode) return;
    api("/api/history", { mode, filters: f, total }).catch(() => {});
  }, 2500);
}
function histLabel(h) {
  const f = h.filters, bits = [];
  if (f.q) bits.push(`“${f.q}”`);
  if (f.styles) bits.push(f.styles.join(f.style_mode === "all" ? " + " : " / "));
  if (f.nostyles) bits.push("not " + f.nostyles.join(", "));
  if (f.year_from || f.year_to) bits.push(f.year_from === f.year_to ? f.year_from : `${f.year_from || "…"}–${f.year_to || "…"}`);
  if (f.label) bits.push(`label: ${f.label}`);
  if (f.artist) bits.push(`artist: ${f.artist}`);
  if (f.status) bits.push(f.status.replace(/_/g, " "));
  if (f.source) { const so = (FAC.sources || []).find(x => String(x.id) === String(f.source)); bits.push("from " + (so ? so.name : f.source)); }
  if (f.format) bits.push(f.format);
  if (f.country) bits.push(f.country);
  if (f.hide) bits.push(f.hide === "seen" ? "hiding liked & played" : "hiding liked");
  if (f.bc_format) bits.push(f.bc_format);
  if (f.ia_coll) bits.push("in " + f.ia_coll);
  if (f.ia_sort) bits.push({ new: "newly added", old: "oldest first", newest: "newest first" }[f.ia_sort] || f.ia_sort);
  if (f.bc_sort) bits.push({ new: "new arrivals", rand: "surprise me" }[f.bc_sort] || f.bc_sort);
  return bits.join(" · ") || "everything";
}
async function toggleHist(show) {
  const el = $("#hist");
  const open = show ?? el.classList.contains("hidden");
  el.classList.toggle("hidden", !open);
  if (!open) return;
  const items = await api("/api/history");
  const nSaved = items.filter(h => h.saved).length;
  $("#hist-list").innerHTML = items.map((h, i) => `${i === 0 && nSaved ? '<div class="hsec">Saved</div>' : ""}${i === nSaved && nSaved ? '<div class="hsec">Recent</div>' : ""}<div class="hi ${h.saved ? "saved" : ""}" data-id="${h.id}">
      <span class="hl"><button class="star" data-star="${h.id}" title="${h.saved ? "Unsave" : "Save this search"}">${h.saved ? "★" : "☆"}</button><span class="mode">${h.mode === "live" ? "DISCOGS" : h.mode === "bc" ? "BANDCAMP" : h.mode === "ia" ? "ARCHIVE" : "LOCAL"}</span>${h.name ? `<b>${esc(h.name)}</b> <span class="muted">${esc(histLabel(h))}</span>` : esc(histLabel(h))}</span>
      <span class="hm">${h.total != null ? h.total.toLocaleString() + " · " : ""}${new Date(h.used_at.replace(" ", "T") + "Z").toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</span>
      <button data-del="${h.id}" title="Remove">×</button></div>`).join("") || '<p class="muted" style="padding:12px">No searches yet.</p>';
  $("#hist-list").onclick = async e => {
    const del = e.target.closest("[data-del]");
    if (del) { e.stopPropagation(); await api("/api/history", { delete: del.dataset.del }); return toggleHist(true); }
    const star = e.target.closest("[data-star]");
    if (star) {
      e.stopPropagation();
      const h = items.find(x => x.id === +star.dataset.star); if (!h) return;
      const name = h.saved ? null : prompt("Name this search (optional):", h.name || "");
      if (!h.saved && name === null) return;
      await api("/api/history", { save: h.id, on: !h.saved, name });
      return toggleHist(true);
    }
    const row = e.target.closest(".hi"); if (!row) return;
    const h = items.find(x => x.id === +row.dataset.id); if (!h) return;
    if (h.mode === "live" && !FAC.token) return toast("Add your Discogs token first");
    if (h.mode === "ia") return toast("Archive searches are switched off for now");
    S.mode = h.mode;
    S.f = Object.assign({ styles: [], nostyles: [], style_mode: "any", year_from: "", year_to: "", label: "", artist: "", q: "",
      status: "all", dl: "", order: "shuffle", source: "", format: "Vinyl", live_sort: "", genre: "", country: "", hide: "", bc_sort: "top", bc_format: "", ia_coll: "", ia_sort: "downloads" }, h.filters);
    syncFilters(); toggleHist(false); load();
  };
}
$("#btn-hist").onclick = e => { e.stopPropagation(); toggleHist(); };
$("#hist-save").onclick = async e => {
  e.stopPropagation();
  const f = searchState(); if (!hasCriteria(f)) return toast("Set some filters first");
  const name = prompt("Name this search (optional):", ""); if (name === null) return;
  await api("/api/history", { mode: S.mode, filters: f, total: S.total, saved: true, name });
  toast("★ Saved"); toggleHist(true);
};
$("#hist-clear").onclick = async e => { e.stopPropagation(); if (confirm("Clear recent searches? Saved ones stay.")) { await api("/api/history", { delete: "all" }); toggleHist(true); } };
document.addEventListener("click", e => { if (!e.target.closest("#qwrap")) $("#hist").classList.add("hidden"); });

function markLiked(albumId, videoId) {
  for (const rel of [S.rel, S.shown]) {
    if (!rel || rel.id !== albumId) continue;
    const v = rel.videos.find(x => x.id === videoId);
    if (v && !v.liked) {
      v.liked = true;
      const i = S.items.findIndex(x => x.id === albumId);
      if (i >= 0) { S.items[i].liked = (S.items[i].liked || 0) + 1; renderRow(i); }
    }
  }
  const i = S.items.findIndex(x => x.id === albumId);
  if (i >= 0 && !S.items[i].liked) { S.items[i].liked = 1; renderRow(i); }
  if (S.rel && S.rel.id === albumId && S.rel.videos[S.vidx] && S.rel.videos[S.vidx].id === videoId) {
    $("#b-like").classList.add("on"); $("#b-like").textContent = "♥";
  }
  if (S.shown && S.shown.id === albumId) renderDeck();
}

if (window.YT && window.YT.Player && !P.yt) window.onYouTubeIframeAPIReady();
// if the API didn't come up at all (network hiccup), load it again
setTimeout(() => {
  if (P.yt) return;
  const sc = document.createElement("script");
  sc.src = "https://www.youtube.com/iframe_api?r=" + Date.now();
  document.body.appendChild(sc);
}, 6000);

// shuffle with a fixed seed: the same seed always gives the same order, so reloading the page keeps your
// list as it was; only the shuffle buttons (or picking Shuffle) deal a new one
function seededRandom(seed) {
  let t = (seed >>> 0) || 1;
  return () => { t += 0x6D2B79F5; let r = Math.imul(t ^ (t >>> 15), 1 | t); r ^= r + Math.imul(r ^ (r >>> 7), 61 | r); return ((r ^ (r >>> 14)) >>> 0) / 4294967296; };
}
function shuffled(a, seed) {
  const rnd = seed == null ? Math.random : seededRandom(seed);
  a = a.slice(); for (let i = a.length - 1; i > 0; i--) { const k = Math.floor(rnd() * (i + 1)); [a[i], a[k]] = [a[k], a[i]]; } return a;
}
$("#live-reshuffle").onclick = () => { newSeed(); S.f.live_sort = "shuffle"; syncFilters(); load(); };

// ------------------------------------------------------------ phone layout
$("#np").addEventListener("click", () => { if (isPhone() && (S.rel || S.shown)) openDeck(!document.body.classList.contains("deck-open")); });
$("#deck-close").onclick = () => openDeck(false);
$("#btn-filters").onclick = () => document.body.classList.toggle("filters-open");
$("#jumppad").addEventListener("click", e => {
  const b = e.target.closest("[data-jump]"); if (!b) return;
  const j = b.dataset.jump;
  if (j === "-10") P.seek(P.time() - 10); else if (j === "+10") P.seek(P.time() + 10);
  else { P.seek(+j * P.dur()); skimOff(); }
});
function sizeBar() { document.documentElement.style.setProperty("--barh", $("#bar").offsetHeight + "px"); }
addEventListener("resize", sizeBar); setTimeout(sizeBar, 300);

// settings: connect a phone (QR code + links)
async function loadPhoneBox() {
  const box = $("#phone-box");
  try {
    const j = await api("/api/phone");
    const best = j.urls[0];
    box.innerHTML = `<p class="muted">Scan with the iPhone camera, open the link in Safari, then Share → Add to Home Screen.
        ${j.tailscale ? "" : "<br>To use it away from home, install Tailscale on this Mac and the iPhone (same account), then reopen Settings."}</p>
      <div class="qr" id="phone-qr"></div>
      <div class="urls">${j.urls.map(u => `<div><b>${esc(u.label)}:</b> <a href="${esc(u.url)}" target="_blank">${esc(u.url.replace(/\?key=.*/, ""))}</a></div>`).join("")}</div>
      <p class="row"><button type="button" class="tiny" id="copy-link">Copy link for another Mac</button> <span class="muted" id="copy-link-out">The full link, key included: paste it into the other Mac's Settings → Devices to open this Digger there.</span></p>`;
    const local = j.urls.find(u => /\.local:/.test(u.url)) || best;
    $("#copy-link").onclick = async () => {
      try { await navigator.clipboard.writeText(local.url); $("#copy-link-out").textContent = "Copied. Paste it on the laptop (AirDrop, Notes or Messages to get it across)."; }
      catch { $("#copy-link-out").textContent = local.url; }
    };
    if (!best) return;
    const draw = () => new QRCode($("#phone-qr"), { text: best.url, width: 180, height: 180, correctLevel: QRCode.CorrectLevel.M });
    if (window.QRCode) draw();
    else {
      const sc = document.createElement("script");
      sc.src = "https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js";
      sc.onload = draw; sc.onerror = () => { $("#phone-qr").outerHTML = `<p>Couldn't draw the QR code — type this into Safari on the phone:<br><b>${esc(best.url)}</b></p>`; };
      document.head.appendChild(sc);
    }
  } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
}

// ------------------------------------------------------------ YouTube likes
async function loadYT() {
  const box = $("#yt-box");
  let j;
  try { j = await api("/api/yt"); } catch (e) { box.innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
  const local = ["localhost", "127.0.0.1"].includes(location.hostname);
  if (!j.connected) {
    box.innerHTML = `
      <p class="muted">Likes in Digger can be mirrored to your YouTube likes. This needs a free Google API key, set up once:</p>
      <ol class="muted yt-steps">
        <li>At <a href="https://console.cloud.google.com/" target="_blank">console.cloud.google.com</a> create a project and enable <b>YouTube Data API v3</b>.</li>
        <li>OAuth consent screen: External, add yourself as a test user, then <b>Publish app</b> (otherwise Google signs you out every 7 days).</li>
        <li>Credentials → Create OAuth client ID → <b>Desktop app</b>. Paste the ID and secret here.</li>
      </ol>
      <label>Client ID <input id="yt-id" style="width:100%" placeholder="….apps.googleusercontent.com"></label>
      <label>Client secret <input id="yt-secret" type="password" style="width:100%" placeholder="${j.has_client ? "saved — leave blank to keep" : ""}"></label>
      <p><button type="button" id="yt-connect">Connect YouTube</button> <span class="muted" id="yt-msg">${esc(j.error || "")}</span></p>
      ${local ? "" : '<p class="muted">Do this on the Mac: Google sends you back to this Mac’s own address.</p>'}`;
    $("#yt-connect").onclick = async () => {
      const id = $("#yt-id").value.trim(), sec = $("#yt-secret").value.trim();
      const r = await api("/api/yt", { client_id: id, client_secret: sec });
      if (!r.link) { $("#yt-msg").textContent = "Paste the client ID and secret first"; return; }
      if (!local) { $("#yt-msg").textContent = "Open Settings on the Mac to finish connecting"; return; }
      open(r.link, "_blank");
      $("#yt-msg").textContent = "Sign in in the new tab, then reopen Settings";
    };
    return;
  }
  const paused = j.paused_until ? ` · paused until ${new Date(j.paused_until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} (daily limit)` : "";
  box.innerHTML = `
    <p>✓ Connected. ${j.synced} liked on YouTube${j.pending ? `, ${j.pending} waiting` : ""}${paused}.</p>
    ${j.error && !paused ? `<p class="muted">Last problem: ${esc(j.error)}</p>` : ""}
    <label><input type="checkbox" id="yt-sync" ${j.enabled ? "checked" : ""}> Like on YouTube when I like a track in Digger (and unlike when I unlike)</label>
    <label><input type="checkbox" id="yt-backfill" ${j.backfill ? "checked" : ""}> Also add the tracks I liked before connecting <span class="muted">(about 200 a day — YouTube's limit)</span></label>
    <p><button type="button" class="ghost" id="yt-disconnect">Disconnect</button></p>`;
  $("#yt-sync").onchange = e => api("/api/yt", { sync: e.target.checked });
  $("#yt-backfill").onchange = e => api("/api/yt", { backfill: e.target.checked }).then(loadYT);
  $("#yt-disconnect").onclick = async () => { if (confirm("Stop mirroring likes to YouTube?")) { await api("/api/yt", { disconnect: true }); loadYT(); } };
}
$("#btn-rewelcome").onclick = () => { $("#settings").close(); maybeWelcome(true); };

// paste a YouTube playlist or channel link anywhere (or into the search box) to play it
document.addEventListener("paste", e => {
  const t = (e.clipboardData && e.clipboardData.getData("text") || "").trim();
  if (!/^(https?:\/\/)?(www\.|m\.|music\.)?(youtube\.com|youtu\.be)\/\S*$/i.test(t)) return;
  if (!/[?&]list=|\/(@|channel\/|c\/|user\/)/.test(t)) return;          // single videos: leave the paste alone
  if (document.activeElement && document.activeElement.id === "import-url") return;
  e.preventDefault();
  toast("Loading the YouTube list…", 8000);
  api("/api/import", { url: t }).then(j => {
    if (j.error) return toast(j.error, 5000);
    if (j.youtube) { if ($("#import-dlg").open) $("#import-dlg").close(); enterYtList(j); }
    else if (j.spotify) toast(`Added ${j.n} tracks as “${j.name}”: Dig → Source to see them`, 4000);
  }).catch(err => toast(err.message));
});

// Shortcuts should work the moment you switch to Digger. Clicking the YouTube or Bandcamp player puts
// the keyboard inside it (another website's page), where Digger can't hear keys - and switching back
// to the window returns there. So take the keyboard back straight away; the player's own buttons still work.
function reclaimKeys(take) {
  const a = document.activeElement;
  if (a && a.tagName === "IFRAME") { a.blur(); if (take) window.focus(); }   // blur never pulls Digger to the front
}
addEventListener("blur", () => setTimeout(() => reclaimKeys(document.hasFocus()), 0));
addEventListener("focus", () => reclaimKeys(true));
document.addEventListener("visibilitychange", () => { if (!document.hidden) reclaimKeys(false); });
setInterval(() => reclaimKeys(false), 1000);

// ------------------------------------------------------------ mini player
// Shrinks Digger to the transport bar. In its own app window it also shrinks the window, and restores it after.
function toggleMini(on = !document.body.classList.contains("mini")) {
  const was = document.body.classList.contains("mini");
  if (on === was) return;
  if (on) store.set("miniSize", [window.outerWidth, window.outerHeight]);
  document.body.classList.toggle("mini", on);
  store.set("mini", on);
  try {
    if (on) {
      const chrome = window.outerHeight - window.innerHeight;
      window.resizeTo(Math.min(window.outerWidth, 1100), $("#bar").offsetHeight + chrome);
    } else {
      const [w, h] = store.get("miniSize", [1400, 900]);
      window.resizeTo(w, Math.max(h, 600));
    }
  } catch {}
  toast(on ? "Mini player · Z or ▁ to bring Digger back" : "Full Digger", 2000);
}
// the mini player is gone: anyone left in it comes back to the full page
if (store.get("mini", false)) { document.body.classList.add("mini"); toggleMini(false); }   // back to full size, window too

// ------------------------------------------------------------ another Mac: open this main Mac's Digger instead
$("#use-main").onclick = async () => {
  const link = $("#main-link").value.trim();
  if (!link) return toast("Paste the main Mac's link first", 2500);
  const j = await api("/api/use_main_mac", { link });
  $("#use-main-state").textContent = j.error ? j.error : "Done. Quit Digger (⌘Q) and open it again: it opens the main Mac's Digger.";
};

// ------------------------------------------------------------ settings tabs
function settingsTab(t) {
  document.querySelectorAll("#settings .stabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
  document.querySelectorAll("#settings .stab").forEach(d => { d.hidden = d.dataset.tab !== t; });
  store.set("settingsTab", t);
}
document.querySelectorAll("#settings .stabs button").forEach(b => { b.onclick = () => settingsTab(b.dataset.tab); });
settingsTab(store.get("settingsTab", "play"));

$("#app-scan").onclick = async () => {
  await api("/api/app_scan", {});
  $("#app-scan-out").textContent = "Checking… tracks it finds move to done in Downloads";
  setTimeout(loadDS, 15000);
};

$("#dl-slsk").onclick = async () => {
  const j = await api("/api/slsk_connect", { on: DL.slskOff });
  toast(j.off ? "Disconnected from Soulseek" : j.app_open ? "Will connect when the Soulseek app is closed" : "Connecting to Soulseek…", 1800);
  refreshJobs(true);
};

// ------------------------------------------------------------ sharing icon
function shareIcon(sh) {
  if (!sh) return;
  railShare(sh);
  const b = $("#share-pill");
  const pct = sh.progress == null ? null : sh.progress;
  const lab = { on: "Sharing", none: "Not sharing", off: "Not sharing", app: "Soulseek app",
                scanning: pct != null ? `Scanning ${pct}%` : "Checking sharing…" }[sh.state] || "Sharing?";
  $("#share-txt").textContent = lab;
  let bar = b.querySelector(".scanbar");
  if (!bar) { bar = document.createElement("span"); bar.className = "scanbar"; bar.innerHTML = "<i></i>"; b.appendChild(bar); }
  bar.hidden = pct == null;                                   // slskd reading your shared folders: how far through
  bar.firstChild.style.width = (pct || 0) + "%";
  b.querySelector(".dot").className = "dot " + ({ on: "on", app: "wait", scanning: "wait" }[sh.state] || "off");
  b.title = sh.text + "\nClick for sharing settings";
}
// ------------------------------------------------------------ left rail
function railShare(sh) {
  const lab = { on: "Sharing", none: "Not sharing", off: "Not sharing", app: "Soulseek app open",
                scanning: sh.progress != null ? `Reading folders ${sh.progress}%` : "Checking sharing" }[sh.state] || "Sharing?";
  $("#rail-share-t").textContent = lab;
  $("#rail-share .dot").className = "dot " + ({ on: "on", app: "wait", scanning: "wait" }[sh.state] || "off");
  $("#rail-share-s").textContent = (sh.files ? `${sh.files.toLocaleString()} files${sh.folders ? " · " + sh.folders.toLocaleString() + " folders" : ""}` : (sh.text || ""))
    + (sh.fallback ? " · only while Digger's open" : "");
  const bar = $("#rail-share .rbar");
  bar.hidden = sh.progress == null;
  bar.firstChild.style.width = (sh.progress || 0) + "%";
  $("#rail-share").title = sh.text + "\nClick for sharing settings";
}
function railMark() {
  const page = window.matchMedia("(min-width: 761px)").matches && !document.body.classList.contains("mini");
  document.body.classList.toggle("dl-page", page && DL.open && !MSG.open);
  document.body.classList.toggle("sl-page", page && DL.open && MSG.open);
  const go = document.body.classList.contains("settings-page") ? "set" : document.body.classList.contains("web-page") ? "web" : DL.open ? (MSG.open ? "sl" : "dl") : "dig";
  $("#panel-title").textContent = DL.open && !MSG.open && DL.tab === "quality" ? "Library check" : $("#panel-title").textContent === "Library check" ? "Downloads" : $("#panel-title").textContent;
  $("#rail-lib").textContent = LIB.n ? LIB.n : "";
  document.querySelectorAll(".rnav").forEach(b => b.classList.toggle("on", b.dataset.go === go));
  const dc = $("#dl-count").textContent.trim();
  $("#rail-dl").textContent = dc === "0" ? "" : dc.replace(/!$/, "");
  $("#rail-dl").title = dc.endsWith("!") ? "Some downloads need you (check or pick)" : "";
  document.querySelector('.rnav[data-go="dl"]').classList.toggle("alert", dc.endsWith("!"));
  $("#rail-msg").textContent = MSG.unread || "";
}
document.querySelectorAll(".rnav").forEach(b => b.onclick = () => {
  const go = b.dataset.go;
  if (go !== "web" && typeof webPage === "function") webPage(false);
  if (go === "web") { if (DL.open) $("#btn-dl").click(); if (document.body.classList.contains("settings-page")) $("#settings").close("save"); webPage(true); return railMark(); }
  if (go === "set") { if (!document.body.classList.contains("settings-page")) $("#btn-settings").click(); return; }
  if (document.body.classList.contains("settings-page")) $("#settings").close("save");   // leaving the page keeps your changes
  if (go === "dig") { if (DL.open) $("#btn-dl").click(); }
  else if (go === "dl") { if (!DL.open) $("#btn-dl").click(); msgMode(false); if (DL.tab === "quality") { DL.tab = store.get("dlLaneLast", "needs"); DL.sig = ""; renderDL(); } }
  else if (go === "lib") { if (!DL.open) $("#btn-dl").click(); msgMode(false); if (DL.tab !== "quality") store.set("dlLaneLast", DL.tab); DL.tab = "quality"; DL.sig = ""; refreshJobs(true); }
  else if (go === "sl") { $("#btn-msg").click(); }
  railMark();
});
$("#rail-share").onclick = () => $("#share-pill").click();
setInterval(railMark, 1000);
$("#share-pill").onclick = () => { $("#btn-settings").click(); setTimeout(() => settingsTab("slsk"), 50); };

// ------------------------------------------------------------ Soulseek messages (in the Downloads panel)
const MSG = { open: false, user: null, unread: 0 };
function msgBadge(n) {
  MSG.unread = n; try { renderNotes(); } catch {}
  $("#btn-msg").classList.remove("hidden");                  // always there, so Messages is always reachable
  $("#msg-count").textContent = n || "";

  if (MSG.open && !MSG.user) loadConvs();
}
function msgMode(on) {
  MSG.open = on;
  if ($("#dl-bar")) { $("#dl-bar").innerHTML = ""; DL.sig = ""; if (!on) setTimeout(() => { if (DL.open && !MSG.open) renderDL(); }, 0); }
  if (typeof railMark === "function") railMark();
  $("#dlpanel").classList.toggle("msgmode", on);
  $("#panel-title").textContent = on ? (document.body.classList.contains("sl-page") ? "Soulseek" : "Messages") : "Downloads";
  $("#tab-dl").hidden = !on; $("#tab-msg2").hidden = on;
  $("#dl-list").hidden = on; $("#msg-view").hidden = !on;
  if (on) { MSG.user = null; MSG.listSig = null; if (!$("#msg-list").innerHTML) $("#msg-list").innerHTML = '<p class="muted pad">Loading conversations…</p>'; loadConvs(); }
}
$("#tab-dl").onclick = () => msgMode(false);
$("#btn-msg").onclick = () => { if (!DL.open) $("#btn-dl").click(); msgMode(true); };
function ago(t) {
  if (!t) return "";
  const m = Math.round((Date.now() / 1000 - t) / 60);
  return m < 1 ? "now" : m < 60 ? `${m} min` : m < 1440 ? `${Math.round(m / 60)} h` : new Date(t * 1000).toLocaleDateString([], { day: "numeric", month: "short" });
}
// a job's steps (find, fetch, check, file) as a bar: done green, now amber, needs you red
const STEPS = ["Find", "Fetch", "Check", "File"];
function stepBar(x) {
  const at = { queued: [0, ""], waiting: [0, ""], searching: [0, "now"], choose: [1, "you"], downloading: [1, "now"],
               verifying: [2, "now"], check: [3, "you"], done: [4, ""], notfound: [0, "you"], failed: [1, "you"], cancelled: [0, ""] }[x.status] || [0, ""];
  if (x.kind !== "track" && x.kind !== "release") return "";
  return `<div class="steps" title="${STEPS.map((t, i) => t + (i < at[0] ? " ✓" : i === at[0] && at[1] === "now" ? " (now)" : i === at[0] && at[1] === "you" ? " (stopped here)" : "")).join(" · ")}">${
    STEPS.map((t, i) => `<i class="${i < at[0] ? "ok" : i === at[0] ? at[1] : ""}"></i>`).join("")}</div>`;
}

// the Soulseek page's left column: what you share
async function loadSlShare() {
  let j; try { j = await api("/api/share_folders"); } catch { j = null; }
  $("#msg-view").classList.toggle("noshare", !j || j.error || !j.folders);     // older engine: no column, not a blank one
  if (!j || j.error || !j.folders) return;
  const st = j.status || {}, f = j.folders || [];
  const pct = st.progress;
  $("#sl-share").innerHTML = `<h3>Sharing</h3>
    <div class="slbig"><b class="num">${st.files ? st.files.toLocaleString() : "—"}</b> <span class="muted">${st.files ? "files" + (st.folders ? ` in ${st.folders.toLocaleString()} folders` : "") : esc(st.text || "")}</span></div>
    ${pct != null ? `<div class="slprog"><div class="muted"><span>Reading your folders</span><span class="num">${pct}%</span></div><div class="rbar"><i style="width:${pct}%"></i></div><div class="muted">You stay shared while it checks.</div></div>` : ""}
    <div class="slf">${f.map(x => `<div><div class="ell">${esc(x.name)}</div><div class="muted">${esc(x.drive)}${x.present ? "" : " · unplugged"}</div><span class="num muted">${x.present && x.files != null ? x.files.toLocaleString() : "—"}</span></div>`).join("")}</div>
    <button type="button" class="jb" id="sl-change">Change shared folders</button>
    <p class="muted small">${esc(st.text || "")}</p>`;
  $("#sl-change").onclick = () => { $("#btn-settings").click(); setTimeout(() => settingsTab("slsk"), 60); };
}
function slPage() { return document.body.classList.contains("sl-page"); }
async function loadConvs() {
  const v = $("#msg-list");
  if (MSG.view === "people") return loadPeople();
  let j;
  try { j = await api("/api/messages"); } catch (e) { v.innerHTML = `<p class="muted pad">${esc(e.message)}</p>`; return; }
  if (MSG.user && !slPage()) return;
  $("#msg-view").classList.toggle("threadopen", !!MSG.user);
  if (slPage()) loadSlShare();
  if (!j.store) { v.innerHTML = '<p class="muted pad">No messages yet. Messages people send you while Digger is logged in to Soulseek show up here.</p>'; return; }
  const how = store.get("msgSort", "new");
  const by = {
    new: (a, b) => (b.last_at || 0) - (a.last_at || 0),
    old: (a, b) => (a.last_at || 0) - (b.last_at || 0),
    reply: (a, b) => (b.last_in - a.last_in) || ((b.last_at || 0) - (a.last_at || 0)),
    unread: (a, b) => (b.unread - a.unread) || ((b.last_at || 0) - (a.last_at || 0)),
    tried: (a, b) => (b.tried - a.tried) || ((b.last_at || 0) - (a.last_at || 0)),
    name: (a, b) => a.user.localeCompare(b.user, undefined, { sensitivity: "base" }),
    banned: (a, b) => (rankBan(b) - rankBan(a)) || ((b.last_at || 0) - (a.last_at || 0)),
    asks: (a, b) => (!!b.ask - !!a.ask) || ((b.last_at || 0) - (a.last_at || 0)),
    warned: (a, b) => ((b.banned && b.banned.kind === "warned") - (a.banned && a.banned.kind === "warned")) || ((b.last_at || 0) - (a.last_at || 0)),
  };
  const convs = j.convs.slice().sort(by[how] || by.new);
  const sig = JSON.stringify([convs.map(c => [c.user, c.n, c.unread, c.last_at, !!c.banned]), how]);
  if (sig === MSG.listSig && v.querySelector(".conv")) return;          // nothing new: leave the list (and scroll) alone
  MSG.listSig = sig;
  MSG.order = convs.map(c => c.user);                                 // for Previous / Next chat, in this order
  const top = MSG.restore != null ? MSG.restore : v.scrollTop;
  MSG.restore = null;
  v.innerHTML = viewSwitch() + `<div class="msort"><select id="msg-sort">
      <option value="new">Newest first</option><option value="old">Oldest first</option>
      <option value="reply">Not replied first</option><option value="unread">Unread first</option>
      <option value="tried">Most downloads from them first</option><option value="name">Name A–Z</option><option value="banned">Banned first (then warned)</option><option value="warned">Warned first</option><option value="asks">Asking you to type a word first</option></select>
      <button class="jb" id="msg-readall" title="Mark every conversation as read">Mark all read</button>
      <span class="muted">${j.convs.length} conversations · ${j.convs.filter(c => c.last_in).length} not replied · <span class="bn">${j.convs.filter(c => c.banned && c.banned.kind === "banned").length} banned you</span> · <span class="wn">${j.convs.filter(c => c.banned && c.banned.kind === "warned").length} warned you</span></span></div>` +
    convs.map(c => `<div class="conv${c.unread ? " unread" : ""}${c.user === MSG.user ? " sel" : ""}" data-user="${esc(c.user)}">
      <div><b>${esc(c.user)}</b>${c.unread ? ` <span class="ub">${c.unread}</span>` : ""}${c.tried ? ` <span class="muted">· tried ${c.tried}</span>` : ""}${c.ask ? ` <span class="ask">asks you to type “${esc(c.ask)}”</span>` : ""}${c.banned ? (c.banned.kind === "banned" ? ' <span class="bn">banned you</span>' : ' <span class="wn">warned you</span>') : ""}${c.last_in ? ' <span class="nr">not replied</span>' : ' <span class="rp">replied</span>'}
        <div class="muted ellip">${c.last_in ? "" : "You: "}${esc(c.last)}</div></div>
      <span class="muted">${ago(c.last_at)}</span></div>`).join("");
  $("#msg-sort").value = how;
  v.scrollTop = top;
}
$("#msg-view").addEventListener("change", e => {
  if (e.target.id === "msg-sort") { store.set("msgSort", e.target.value); MSG.listSig = null; loadConvs(); }
});
$("#msg-view").addEventListener("click", async e => {
  if (e.target.closest("#msg-readall")) {
    const r = await api("/api/messages_read_all", {}); toast(`Marked ${r.n} conversations read`, 1500);
    MSG.listSig = null; MSG.restore = $("#msg-list").scrollTop; loadConvs(); refreshJobs(true); return;
  }
  const c = e.target.closest(".conv"); if (c) { MSG.listTop = $("#msg-list").scrollTop; return c.classList.contains("person") ? openPerson(c.dataset.user) : openThread(c.dataset.user); }
  if (e.target.closest("#msg-back")) { MSG.user = null; MSG.listSig = null; MSG.restore = MSG.listTop || 0; $("#msg-thread").innerHTML = ""; loadConvs(); }
});
async function showUserInfo(user) {
  const box = $("#msg-uinfo"); if (!box) return;
  if (!box.hidden && box.dataset.user === user) { box.hidden = true; return; }
  box.hidden = false; box.dataset.user = user; box.innerHTML = `<span class="muted">Asking ${esc(user)} for their info…</span>`;
  const j = await api("/api/userinfo?user=" + encodeURIComponent(user));
  if (MSG.user !== user) return;
  if (j.error) { box.innerHTML = `<span class="muted">${esc(j.error)}</span>`; return; }
  const need = j.need ? ` · <b class="wn">wants you sharing at least ${[j.need.files ? j.need.files.toLocaleString() + " files" : "", j.need.folders ? j.need.folders.toLocaleString() + " folders" : ""].filter(Boolean).join(" in ")}</b>` : "";
  box.innerHTML = `<div class="uih"><b>${esc(user)}'s info</b><span class="muted">${j.slots != null ? `${j.slots} upload slot${j.slots === 1 ? "" : "s"}` : ""}${j.queue != null ? ` · ${j.queue} queued` : ""}${j.free ? " · free slot now" : ""}</span>${need}</div>
    <div class="uid">${j.description ? esc(j.description) : '<span class="muted">They haven\'t written anything.</span>'}</div>`;
}
// ------------------------------------------------------------ Soulseek friends
const FR = { list: null };
async function friends(force) {
  if (!FR.list || force) { try { FR.list = (await api("/api/friends")).friends; } catch { FR.list = FR.list || []; } }
  return FR.list;
}
const isFriend = u => (FR.list || []).some(x => x.toLowerCase() === String(u).toLowerCase());
async function setFriend(user, on) {
  const r = await api("/api/friends", { user, on });
  if (r.error) { toast(r.error, 4000); return false; }
  FR.list = r.friends; paintFriends();
  toast(on ? `${user} added as a friend: first in your upload queue` : `${user} is no longer a friend`, 2500);
  return true;
}
function paintFriends() {
  const box = $("#fr-list"); if (!box) return;
  box.innerHTML = (FR.list || []).map(u => `<span class="fr-chip">${esc(u)}<button type="button" data-unfriend="${esc(u)}" aria-label="Remove ${esc(u)}" title="Remove">×</button></span>`).join("")
    || `<span class="muted">No friends yet. You can also add someone from a message thread.</span>`;
}
$("#ac-test").onclick = async () => {
  $("#ac-out").textContent = "Testing… (the first time also fetches fpcalc)";
  const r = await api("/api/acoustid", { action: "test", key: $("#d-acoustid_key").value.trim() }).catch(e => ({ error: e.message }));
  $("#ac-out").textContent = r.error || "Works. Save to switch it on.";
};
$("#fr-ok").onclick = async () => { const u = $("#fr-in").value.trim(); if (!u) return; if (await setFriend(u, true)) $("#fr-in").value = ""; };
$("#fr-in").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); $("#fr-ok").click(); } });
$("#fr-list").onclick = e => { const b = e.target.closest("[data-unfriend]"); if (b) setFriend(b.dataset.unfriend, false); };
friends().then(paintFriends);

async function openThread(user, keep) {
  MSG.user = user;
  const v = $("#msg-thread");
  $("#msg-view").classList.add("threadopen");
  document.querySelectorAll("#msg-list .conv").forEach(x => x.classList.toggle("sel", x.dataset.user === user));
  const [j] = await Promise.all([api("/api/messages?user=" + encodeURIComponent(user)), friends()]);
  if (keep && MSG.user !== user) return;
  const draft = keep && $("#msg-text") ? $("#msg-text").value : "";
  MSG.count = j.messages.length;
  const dls = j.downloads.length ? `<div class="mdl"><b>What you got or tried from ${esc(user)}</b>${j.downloads.map(d =>
      `<button type="button" class="mdl-row" data-job="${d.id}" title="Show this in Downloads"><span class="st ${d.status}">${esc(d.status === "notfound" ? "not found" : d.status)}</span> ${esc(d.artist || "")} — ${esc(d.title || "")}
        <div class="muted ellip">${d.files.map(esc).join(" · ")}${d.rejected ? " · you rejected a file" : ""}</div></button>`).join("")}</div>`
    : `<div class="mdl muted">Nothing in your Downloads list came from ${esc(user)} (it may have been cleared from the list).</div>`;
  const bn = j.banned ? `<div class="mban ${j.banned.kind}"><div><b>${j.banned.kind === "banned" ? "Has banned you" : "Warned you about sharing"}</b> — ${esc(j.banned.why)}<br>
      <span class="muted">Digger won't download from ${esc(user)} until you mark this sorted.${j.banned.messaged ? " You've messaged them since." : " Message them first (below)."}</span></div>
      <button class="jb ok" id="ban-ok">Sorted — OK to download from them</button></div>`
    : (MSG.cleared === user ? `<div class="mban"><span class="muted">Marked sorted: Digger can download from ${esc(user)} again.</span> <button class="jb" id="ban-undo">Undo</button></div>` : "");
  const ord = MSG.order || [], at = ord.indexOf(user);
  const prev = at > 0 ? ord[at - 1] : null, next = at >= 0 && at < ord.length - 1 ? ord[at + 1] : null;
  v.innerHTML = `<div class="mhead"><button class="jb" id="msg-back">← All</button> <b>${esc(user)}</b> <button class="jb" id="msg-info" title="Their user info: what they've written about themselves and their rules">Their info</button> <button class="jb${isFriend(user) ? " on" : ""}" id="msg-friend" title="${isFriend(user) ? "Your friend: first in your upload queue. Click to remove" : "Add as a friend: they go to the front of your upload queue"}">${isFriend(user) ? "✓ Friend" : "+ Add friend"}</button>
      <span class="mnav"><span class="muted mpos">${at >= 0 ? `${at + 1} of ${ord.length}` : ""}</span><button class="jb" id="msg-prev" ${prev ? "" : "disabled"} title="${prev ? esc(prev) : ""}">‹ Previous</button>
      <button class="jb" id="msg-next" ${next ? "" : "disabled"} title="${next ? esc(next) : ""}">Next chat ›</button></span></div><div id="msg-uinfo" hidden></div>${bn}${dls}
    <div class="mthread">${j.messages.map(m => `<div class="mb ${m.in ? "in" : "out"}"><div>${esc(m.text)}</div>${m.ask && j.asks.some(a => a.word === m.ask && a.at === m.at) ? `<button class="jb ok sendword" data-word="${esc(m.ask)}">Send “${esc(m.ask)}”</button>` : ""}<span class="muted">${ago(m.at)}${m.via === "app" ? " · in the Soulseek app" : ""}</span></div>`).join("")}</div>
    <div class="mreply"><textarea id="msg-text" rows="2" placeholder="Reply to ${esc(user)} (Enter sends, Shift+Enter for a new line)"></textarea><button class="jb ok" id="msg-send">Send</button></div>`;
  const t = v.querySelector(".mthread"); t.scrollTop = t.scrollHeight;
  if (draft) $("#msg-text").value = draft;
  $("#msg-info").onclick = () => showUserInfo(user);
  $("#msg-friend").onclick = async () => { if (await setFriend(user, !isFriend(user))) openThread(user, true); };
  // they asked you to read it: open it straight away
  const lastIn = [...j.messages].reverse().find(m => m.in);
  if (lastIn && /\b(user ?info|my info|my profile|my description|read my (info|profile|bio))\b/i.test(lastIn.text || "")) showUserInfo(user);
  if (prev) $("#msg-prev").onclick = () => openThread(prev);
  if (next) $("#msg-next").onclick = () => openThread(next);
  v.querySelectorAll(".sendword").forEach(b => b.onclick = async () => {
    const r = await api("/api/message", { user, text: b.dataset.word });
    if (r.error) return toast(r.error, 5000);
    toast(`Sent “${b.dataset.word}” to ${user}`, 1500); setTimeout(() => openThread(user, true), 1500);
  });
  if ($("#ban-ok")) $("#ban-ok").onclick = async () => { await api("/api/unbanned", { user, on: true }); MSG.cleared = user; toast(`OK to download from ${user} again`); openThread(user); };
  if ($("#ban-undo")) $("#ban-undo").onclick = async () => { await api("/api/unbanned", { user, on: false }); MSG.cleared = null; openThread(user); };
  $("#msg-send").onclick = async () => {
    const text = $("#msg-text").value.trim(); if (!text) return;
    const ask = MSG.ask && MSG.ask.user === user ? MSG.ask.ids : undefined;
    const r = await api("/api/message", { user, text, ask });
    if (!r.error && ask) MSG.ask = null;
    if (r.error) return toast(r.error, 5000);
    $("#msg-text").value = ""; toast("Sent", 1000); setTimeout(() => openThread(user), 1500);
  };
  $("#msg-text").addEventListener("keydown", e => { e.stopPropagation(); if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#msg-send").click(); } });
  refreshJobs(true);
}

$("#s-restart").onclick = async () => {
  let was = null; try { was = (await api("/api/status_lite")).boot; } catch {}
  try { await api("/api/restart", {}); } catch {}
  toast("Restarting Digger… the page reloads in a few seconds", 6000);
  // reload only once the new Digger answers (an old one still shutting down would hand back the old page)
  const back = async () => { try { const j = await api("/api/status_lite"); if (was && j.boot === was) throw 0; location.reload(); } catch { setTimeout(back, 1500); } };
  setTimeout(back, 3000);
};

// open a conversation with someone with a message ready to send (you can edit it first)
async function askFor(user, text) {
  msgMode(true);
  await openThread(user);
  const t = $("#msg-text"); if (t) { t.value = text; t.style.height = "auto"; t.style.height = Math.min(260, t.scrollHeight + 4) + "px"; t.focus(); t.setSelectionRange(0, 0); t.scrollTop = 0; }
}

function lockedByUser(list) {
  const by = new Map();
  for (const l of list) {
    if (!by.has(l.user)) by.set(l.user, { user: l.user, files: [], banned: false });
    const g = by.get(l.user); g.files.push(l); g.banned = g.banned || !!l.banned; g.warned = g.warned || !!l.warned;
  }
  return [...by.values()];
}

function rankBan(c) { return c.banned ? (c.banned.kind === "banned" ? 2 : 1) : 0; }
document.addEventListener("click", e => {
  const n = e.target.closest("[data-note]");
  if (n) { if (n.dataset.sort) store.set("msgSort", n.dataset.sort); msgMode(true); if (n.dataset.user) openThread(n.dataset.user); }
});

// keep Messages up to date while it's open: the list, and the conversation you're reading
setInterval(async () => {
  if (!MSG.open || !DL.open) return;
  if (!MSG.user) return loadConvs();
  const typing = document.activeElement && document.activeElement.id === "msg-text";
  try {
    const j = await api("/api/messages?user=" + encodeURIComponent(MSG.user));
    if (j.messages.length !== MSG.count) openThread(MSG.user, true).then(() => { if (typing) $("#msg-text").focus(); });
  } catch {}
}, 8000);

// someone's asked you to type a word (bot checks, whitelists): say so once, and badge the ✉ button
function msgAsks(asks) {
  if (!asks) return;
  MSG.asks = asks; renderNotes();
  const seen = store.get("askSeen", {});
  const fresh = Object.entries(asks).filter(([u, w]) => seen[u] !== w);
  $("#btn-msg").classList.toggle("asks", Object.keys(asks).length > 0);
  if (Object.keys(asks).length) $("#btn-msg").classList.remove("hidden");
  $("#btn-msg").title = Object.keys(asks).length ? `Soulseek messages · ${Object.keys(asks).length} asking you to type a word` : "Soulseek messages";
  if (fresh.length) {
    const [u, w] = fresh[0];
    toast(`${u} asks you to type “${w}”${fresh.length > 1 ? ` (and ${fresh.length - 1} more)` : ""} - open Messages`, 7000);
    for (const [u2, w2] of fresh) seen[u2] = w2;
    store.set("askSeen", seen);
  }
}

// the few things worth knowing, at the top of Downloads (each opens Messages where it helps)
function renderNotes() {
  const notes = [];
  const asks = Object.entries(MSG.asks || {});
  if (asks.length) notes.push(`<div class="note ask"><span><b>${asks.length === 1 ? esc(asks[0][0]) + " asks" : asks.length + " people ask"}</b> you to type a word to be whitelisted: ${asks.slice(0, 3).map(([u, w]) => `${esc(u)} “${esc(w)}”`).join(", ")}${asks.length > 3 ? "…" : ""}</span><button class="jb" data-note="1" ${asks.length === 1 ? `data-user="${esc(asks[0][0])}"` : 'data-sort="asks"'}>Open</button></div>`);
  if (LIB && LIB.n && DL.tab !== "quality") notes.push(`<div class="note"><span><b>${LIB.n} file${LIB.n === 1 ? "" : "s"} gone from the drive</b> (moved or deleted outside Digger)</span><button class="jb" id="note-gone">Show</button></div>`);
  // bans, warnings and unread messages live on the Soulseek page (its list header and the rail badge)
  $("#dl-notes").innerHTML = notes.join("");
}

$("#tab-msg2").onclick = () => msgMode(true);


// ------------------------------------------------------------ Settings: tracks you've got rid of in Finder or rekordbox
const GONE = { items: [], pick: new Set(), src: "" };
function renderGone() {
  const box = $("#gone-out");
  if (!GONE.src) { box.innerHTML = ""; return; }
  if (!GONE.items.length) {
    box.innerHTML = `<p class="muted">${GONE.src === "finder" ? "Every download Digger knows about is still on your drive." : "rekordbox has every download Digger knows about."}</p>`;
    return;
  }
  const n = GONE.pick.size, finder = GONE.src === "finder";
  box.innerHTML = `<div class="gonebar"><b>${GONE.items.length} ${finder ? "deleted in Finder" : "not in your rekordbox collection"}</b>
      <button type="button" class="tiny ghost" data-gall>select all</button><button type="button" class="tiny ghost" data-gnone>none</button>
      <span style="flex:1"></span>
      <button type="button" id="gone-unlike" ${n ? "" : "disabled"} title="${finder ? "Unlike them and take them off Digger's list" : "Unlike them and take them off Digger's list; the files stay on your drive"}">Unlike ${n}</button>
      ${finder ? "" : `<button type="button" class="danger" id="gone-trash" ${n ? "" : "disabled"} title="Unlike them and move the files to the Trash">Unlike &amp; move ${n} to the Trash</button>`}</div>
    <div class="gonelist">${GONE.items.map(x => { const k = x.album_id + "|" + x.video_id; return `<label class="unrow"><input type="checkbox" data-gpick="${esc(k)}" ${GONE.pick.has(k) ? "checked" : ""}>
      <span style="min-width:0"><span class="jt">${esc(x.name)}${x.liked ? ' <span class="muted">♥ liked</span>' : ""}</span><span class="js" title="${esc(x.path || "")}">${esc(x.format || "")} · ${esc((x.path || "").split("/").slice(-2).join("/"))}</span></span></label>`; }).join("")}</div>`;
}
function goneLoaded(items, src) {
  GONE.items = items || []; GONE.src = src;
  GONE.pick = new Set(GONE.items.map(x => x.album_id + "|" + x.video_id));
  renderGone();
}
$("#gone-finder").onclick = async () => {
  $("#gone-out").innerHTML = '<p class="muted">Checking your downloads…</p>';
  const j = await api("/api/gone_finder");
  if (j.error) return ($("#gone-out").innerHTML = `<p class="muted">${esc(j.error)}</p>`);
  goneLoaded(j.items, "finder");
};
$("#gone-rb").onclick = () => { $("#gone-rb-help").hidden = false; $("#gone-rb-file").click(); };
$("#gone-rb-file").onchange = async e => {
  const f = e.target.files[0]; e.target.value = "";
  if (!f) return;
  $("#gone-out").innerHTML = '<p class="muted">Reading your rekordbox collection…</p>';
  const text = await f.text();
  // every track's file, from <TRACK ... Location="file://localhost/...">
  const paths = [];
  for (const m of text.matchAll(/Location="file:\/\/localhost([^"]+)"/g)) {
    try { paths.push(decodeURIComponent(m[1].replace(/&amp;/g, "&").replace(/&apos;/g, "'").replace(/&quot;/g, '"'))); } catch {}
  }
  const j = await api("/api/gone_rekordbox", { paths });
  if (j.error) return ($("#gone-out").innerHTML = `<p class="muted">${esc(j.error)}</p>`);
  goneLoaded(j.items, "rekordbox");
};
$("#gone-out").addEventListener("click", async e => {
  const p = e.target.closest("[data-gpick]");
  if (p) { p.checked ? GONE.pick.add(p.dataset.gpick) : GONE.pick.delete(p.dataset.gpick); return renderGone(); }
  if (e.target.closest("[data-gall]")) { GONE.items.forEach(x => GONE.pick.add(x.album_id + "|" + x.video_id)); return renderGone(); }
  if (e.target.closest("[data-gnone]")) { GONE.pick.clear(); return renderGone(); }
  const b = e.target.closest("#gone-unlike, #gone-trash");
  if (!b) return;
  const trash = b.id === "gone-trash";
  if (trash && !armDelete(b)) return;
  const items = [...GONE.pick].map(k => { const [album_id, video_id] = k.split("|"); return { album_id, video_id }; });
  b.disabled = true;
  const r = await api("/api/forget_files", { items, unlike: true, trash });
  if (r.error) { b.disabled = false; return toast(r.error, 5000); }
  toast(`${trash ? "Unliked and moved to the Trash" : "Unliked and taken off Digger's list"}: ${r.done}`, 4000);
  GONE.items = GONE.items.filter(x => !GONE.pick.has(x.album_id + "|" + x.video_id)); GONE.pick.clear(); renderGone();
});


// ------------------------------------------------------------ Downloads → Quality: what the checks found, downloads and any folder
const QS = { t: null };
function qualityPanel() {
  return `<div id="q-panel"><div id="lib-gone"></div><div class="qbar">
    <input id="q-root" type="search" list="q-roots" placeholder="Everything checked - or type a folder to check" value="${esc(store.get("qRoot", ""))}"><datalist id="q-roots"></datalist>
    <label title="Also compare each track with Bandcamp's copy (else YouTube's) for speed, version, mastering and quality, and with its listed length. About 10 seconds a track; needs the internet"><input type="checkbox" id="q-deep" ${store.get("qDeep", false) ? "checked" : ""}> compare with another copy</label>
    <button type="button" id="q-scan">Check folder</button><button type="button" id="q-ac" class="ghost" title="Name every file in the folder (blank: your downloads) from its sound with AcoustID, and flag the ones whose names disagree. Needs an AcoustID key (Settings → Finding tracks)">Check names (AcoustID)</button><button type="button" id="q-stop" class="ghost" hidden>Stop</button></div>
    <p class="muted" id="q-state"></p><div id="q-out"></div></div>`;
}
function bindQuality() {
  $("#q-ac").onclick = async () => {
    const root = $("#q-root").value.trim();
    const r = await api("/api/acoustid", { action: "scan", root });
    if (r.error) return toast(r.error, 5000);
    toast("Checking names with AcoustID: about 3 files a second", 2500);
    setTimeout(qualityPoll, 500);
  };
  $("#q-scan").onclick = async () => {
    const root = $("#q-root").value.trim();
    if (!root) return toast("Type or pick the folder to check", 2500);
    store.set("qRoot", root); store.set("qDeep", $("#q-deep").checked);
    const r = await api("/api/quality_scan", { root, deep: $("#q-deep").checked });
    if (r.error) return toast(r.error, 4000);
    setTimeout(qualityPoll, 500);
  };
  $("#q-stop").onclick = async () => { await api("/api/quality_scan", { stop: true }); setTimeout(qualityPoll, 800); };
  $("#q-root").addEventListener("change", () => { store.set("qRoot", $("#q-root").value.trim()); qualityPoll(); });
  $("#q-out").addEventListener("click", e => {
    const b = e.target.closest("[data-reveal]"); if (b) return api("/api/reveal", { path: b.dataset.reveal });
    const f = e.target.closest("[data-qfix]"); if (f) return qualityFix(f, [f.dataset.qfix]);
    const a = e.target.closest("#q-all"); if (a) qualityFix(a, [...$("#q-out").querySelectorAll("[data-qfix][data-bad]")].map(x => x.dataset.qfix));
  });
  api("/api/share_folders").then(j => { $("#q-roots").innerHTML = (j.folders || j.items || []).map(f => `<option value="${esc(f.path || f)}">`).join(""); }).catch(() => {});
}
function renderQuality() {
  if (!$("#q-panel")) { $("#dl-list").innerHTML = qualityPanel(); bindQuality(); }
  qualityPoll(); libGone();
}
// how many have problems, for the tab
async function qualityCount() {
  try { const j = await api("/api/quality"); DL.qN = (j.low || []).filter(x => x.bad).length; dlTabs(); } catch {}
}
setTimeout(qualityCount, 3000); setInterval(qualityCount, 120000);
async function qualityPoll() {
  if (!$("#q-panel")) return;
  const root = $("#q-root").value.trim();
  const j = await api("/api/quality" + (root ? "?root=" + encodeURIComponent(root) : ""));
  const sc = j.scan || {};
  $("#q-scan").hidden = !!sc.running; $("#q-stop").hidden = !sc.running;
  $("#q-state").textContent = sc.running
    ? `${sc.only_ac ? "Naming with AcoustID" : sc.deep ? "Checking and comparing" : "Checking"} ${sc.done.toLocaleString()} of ${sc.total ? sc.total.toLocaleString() : "…"}${sc.current ? " · " + sc.current : ""}`
    : sc.error ? `Stopped: ${sc.error}` : j.measured ? `${j.measured.toLocaleString()} files checked${root ? " in this folder" : ""}${j.unreadable ? ` (${j.unreadable} couldn't be read)` : ""}` : "";
  const low = j.low || [];
  const nbad = low.filter(x => x.bad).length;
  $("#q-out").innerHTML = !j.measured ? "" : !low.length ? `<p class="muted">Nothing wrong with any file checked here${j.compared ? ` (${j.compared} compared with another copy)` : ""}.</p>`
    : `<div class="gonebar"><b>${nbad} file${nbad === 1 ? "" : "s"} with problems</b>
        <span class="muted">${low.length - nbad ? `· ${low.length - nbad} with things worth knowing` : ""}${j.compared ? ` · ${j.compared} compared with another copy` : ""}</span>
        ${nbad ? `<button type="button" class="tiny danger" id="q-all" title="Move every file with a problem to the Trash. For the ones Digger downloaded, it looks for a better copy (never the same file again).">${low.some(x => x.bad && x.digger) ? "Delete all with problems &amp; find better" : "Delete all with problems"}</button>` : ""}</div>
       <div class="gonelist">${low.map(x => `<div class="unrow qrow${x.bad ? "" : " qnote"}"><span class="qk num ${x.bad ? "bad" : ""}">${x.khz ? (x.why === "fake" ? "stops " : "") + x.khz.toFixed(1) + " kHz" : ""}</span>
         <span style="min-width:0;flex:1"><span class="jt">${esc(x.path.split("/").pop())}</span>
         <span class="js" title="${esc(x.path)}">${esc(x.path.split("/").slice(-3, -1).join("/"))}</span>
         <ul class="qf">${x.findings.map(f => `<li class="${f.bad ? "bad" : f.ok ? "ok" : f.info ? "inf" : ""}">${esc(f.t)}</li>`).join("")}</ul></span>
         ${x.findings.some(f => f.named) ? `<button type="button" class="tiny" data-acok="${esc(x.path)}" title="It's the right track: AcoustID (or the file) just names it differently. Takes the flag off">Name's fine</button>` : ""}
         ${x.album_id ? `<button type="button" class="tiny ghost" data-avplay="${esc(x.album_id + "|" + x.video_id)}" title="Play the file">▶</button>` : ""}
         <button type="button" class="tiny ghost" data-reveal="${esc(x.path)}">Show in Finder</button>
         <button type="button" class="tiny ghost" data-qdel="${esc(x.path)}" title="Move it to the Trash and don't look for another copy">Delete</button>
         <button type="button" class="tiny danger" data-qfix="${esc(x.path)}" ${x.bad ? "data-bad" : ""} title="${x.digger ? "Move it to the Trash and look for a better copy (never this same file again)" : "Move it to the Trash. Digger didn't download it, so it doesn't know what to look for."}">${x.digger ? "Delete &amp; find better" : "Delete"}</button></div>`).join("")}</div>`;
  clearTimeout(QS.t);
  DL.qN = low.filter(x => x.bad).length; dlTabs();
  if (sc.running && DL.tab === "quality" && !$("#dlpanel").classList.contains("hidden")) QS.t = setTimeout(qualityPoll, 2000);
}
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-acok]"); if (!b) return;
  const r = await api("/api/acoustid", { action: "ok", path: b.dataset.acok });
  if (r.error) return toast(r.error, 4000);
  toast("Flag taken off", 1200); qualityPoll();
});
document.addEventListener("click", async e => {
  const pb = e.target.closest("[data-avplay]");
  if (pb) { e.preventDefault(); const [album_id, video_id] = pb.dataset.avplay.split("|"); return playJob({ album_id, video_id }, true); }
  const qd = e.target.closest("[data-qdel]");
  if (qd) {
    if (!armDelete(qd)) return;
    const r = await api("/api/quality_replace", { paths: [qd.dataset.qdel], search: false });
    if (r.error) return toast(r.error, 4000);
    toast("Moved to the Trash", 1500); return qualityPoll();
  }
  const ld = e.target.closest("[data-lkdel]");
  if (ld) {
    const o = lockOwners(DL.showAsked).find(x => x.user === ld.dataset.lkdel); if (!o) return;
    const ids = o.jobs.filter(j => !j.better && typeof j.id === "number").map(j => j.id);
    if (!armDelete(ld)) return;
    const r = await api("/api/delete_jobs", { ids });
    if (r.error) return toast(r.error, 4000);
    toast(`Stopped looking for ${r.deleted} track${r.deleted === 1 ? "" : "s"}`, 2000); return refreshJobs(true);
  }
});
$("#dl-delall").onclick = async () => {
  const xs = DL.tab === "locked" ? lockOwners(DL.showAsked).flatMap(o => o.jobs.filter(j => !j.better && typeof j.id === "number").map(j => DL.items.find(i => i.id === j.id)).filter(Boolean)) : dlSorted();
  const ids = [...new Set(xs.map(x => x.id))];
  if (!ids.length) return toast("Nothing shown to delete");
  const files = xs.filter(x => x.path).length;
  if (!confirm(`Delete ${ids.length} from this list?${files ? ` ${files} file${files === 1 ? "" : "s"} will go to the Trash.` : ""} Anything running stops.`)) return;
  const r = await api("/api/delete_jobs", { ids });
  if (r.error) return toast(r.error, 4000);
  toast(`Deleted ${r.deleted}${r.binned ? ` · ${r.binned} file${r.binned === 1 ? "" : "s"} in the Trash` : ""}${r.errors && r.errors.length ? ` · ${r.errors[0]}` : ""}`, 4000);
  refreshJobs(true);
};
async function qualityFix(b, paths) {
  if (!armDelete(b)) return;
  b.disabled = true;
  const r = await api("/api/quality_replace", { paths });
  if (r.error) { b.disabled = false; return toast(r.error, 5000); }
  toast(`Moved to the Trash: ${r.trashed}` + (r.searching ? ` · looking for better copies of ${r.searching} (see Downloads)` : "") +
        (r.errors && r.errors.length ? ` · ${r.errors[0]}` : ""), 5000);
  qualityPoll();
}


// ------------------------------------------------------------ a track into DJ web, and hiding the video
function webFromTrack(artist, title) {
  artist = String(artist || "").replace(/\s*\(\d+\)$/, "").replace(/\*/g, "");
  if (!title) return toast("No track to look up");
  if (DL.open) $("#btn-dl").click();
  if (document.body.classList.contains("settings-page")) $("#settings").close("save");
  webPage(true); railMark();
  WEB.trail = []; trailPush({ kind: "rec", t: { artist, title } });
}
$("#b-web").onclick = () => { const c = P.cur; if (!c) return toast("Play something first"); webFromTrack(c.v.artist || c.rel.artist, c.v.title); };
function setVideo(hide) {
  document.body.classList.toggle("novideo", hide); store.set("novideo", hide);
  $("#b-video").classList.toggle("on", hide); $("#b-video").setAttribute("aria-pressed", String(hide));
  $("#b-video").title = hide ? "Show the video (V)" : "Hide the video (V)";
}
$("#b-video").onclick = () => setVideo(!document.body.classList.contains("novideo"));
setVideo(store.get("novideo", false));
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName) || e.target.isContentEditable) return;
  if (e.key === "v" || e.key === "V") { e.preventDefault(); $("#b-video").click(); }
  if ((e.key === "w" || e.key === "W") && !P.cmp) { e.preventDefault(); $("#b-web").click(); }
});

// a download in a conversation's "What you got or tried" list: open it in Downloads
$("#msg-thread").addEventListener("click", e => { const b = e.target.closest("[data-job]"); if (b) showJob(+b.dataset.job); });
$("#rel").addEventListener("click", e => { const b = e.target.closest("[data-job]"); if (b) { e.stopPropagation(); showJob(+b.dataset.job); } }, true);
function showJob(id) {
  if (document.body.classList.contains("web-page")) { webPage(false); }
  if (!DL.open) $("#btn-dl").click();
  msgMode(false);
  // open the lane the download is in (Not found, Needs you...), with no search or tag filter hiding it
  const x = (DL.items || []).find(i => i.id === id);
  const lane = !x ? "all" : needsYou(x) ? "needs" : (DL_TABS.find(t => Array.isArray(t[2]) && t[2].includes(x.status)) || ["all"])[0];
  DL.tab = lane; store.set("dlTab", lane); $("#dl-q").value = ""; DL.tagf = null; DL.sel = id; DL.goto = id;
  DL.expanded.add(id); DL.sig = "";
  dlTabs(); refreshJobs(true);
  let tries = 0;
  const find = () => {
    const el = document.querySelector(`#dl-list .job[data-id="${id}"]`);
    if (el) { DL.goto = null; el.scrollIntoView({ block: "center" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1600); }
    else if (++tries < 20) setTimeout(find, 150);
    else { DL.goto = null; toast("That download isn't in the list any more"); }
  };
  setTimeout(find, 100);
  railMark();
}

// one way to shuffle: the list's own Shuffle sort. The player just plays the list in order.
setShuffle("off");

// ------------------------------------------------------------ updates (from github.com/abeshshuk/Digger)
const UPD = { info: null };
async function checkUpdate(force) {
  try { UPD.info = await api("/api/update" + (force ? "?force=1" : "")); } catch { return null; }
  const i = UPD.info;
  $("#rail-update").hidden = !i.newer; $("#rail-update-v").textContent = i.newer ? i.latest : "";
  if ($("#s-ver")) $("#s-ver").textContent = `Version ${i.current}`;
  return i;
}
function openUpdate() {
  const i = UPD.info || {};
  $("#upd-v").textContent = i.newer ? `${i.current} → ${i.latest}${i.date ? " · " + i.date : ""}` : `You have the latest version (${i.current}).`;
  $("#upd-notes").innerHTML = (i.newer ? i.notes : []).map(n => `<li>${esc(n)}</li>`).join("");
  $("#upd-go").hidden = !i.newer; $("#upd-go").disabled = false; $("#upd-msg").textContent = i.error || "";
  $("#upd-dlg").showModal();
}
$("#rail-update").onclick = openUpdate;
$("#s-upd").onclick = async () => { $("#s-upd").textContent = "Checking…"; await checkUpdate(true); $("#s-upd").textContent = "Check for updates"; openUpdate(); };
$("#upd-go").onclick = async () => {
  $("#upd-go").disabled = true; $("#upd-msg").textContent = "Downloading and installing…";
  let j; try { j = await api("/api/update", {}); } catch (e) { j = { error: e.message }; }
  if (j.error) { $("#upd-msg").textContent = j.error; $("#upd-go").disabled = false; return; }
  if (!j.can_restart) { $("#upd-msg").textContent = `Updated to ${j.version}. Close the Terminal window and open Digger again to finish.`; return; }
  $("#upd-msg").textContent = `Updated to ${j.version}. Restarting…`;
  const back = async () => { try { await api("/api/status_lite"); location.reload(); } catch { setTimeout(back, 1500); } };
  setTimeout(back, 4000);
};
setTimeout(() => checkUpdate(false), 6000);
setInterval(() => checkUpdate(false), 6 * 3600 * 1000);

// ---- Downloads: pages of 100 as you scroll, and keys while the list has focus (the player keeps its own keys)
function dlMore() { DL.limit = (DL.limit || DL_PAGE) + DL_PAGE; DL.sig = ""; renderDL(); }
document.addEventListener("click", e => { if (e.target.closest("#dl-showmore")) dlMore(); });
const dlMoreIO = new IntersectionObserver(es => { if (es.some(x => x.isIntersecting)) dlMore(); }, { rootMargin: "300px" });
new MutationObserver(() => { const m = $("#dl-morerows"); if (m && !m.dataset.watched) { m.dataset.watched = 1; dlMoreIO.observe(m); } })
  .observe($("#dl-list"), { childList: true });
document.addEventListener("pointerdown", e => {
  const row = e.target.closest("#dl-list .job");
  DL.focus = !!e.target.closest("#dl-list");
  if (row && !e.target.closest("button, a, input, select")) {     // mark it without redrawing, so the click itself still lands
    DL.sel = +row.dataset.id;
    document.querySelectorAll("#dl-list .job.sel").forEach(r => r.classList.remove("sel")); row.classList.add("sel");
  }
}, true);
function dlRows() { return [...document.querySelectorAll("#dl-list .job")].map(r => +r.dataset.id); }
function dlSelect(id) {
  DL.sel = id; DL.sig = ""; renderDL();
  const r = document.querySelector(`#dl-list .job[data-id="${id}"]`); if (r) r.scrollIntoView({ block: "nearest" });
}
addEventListener("keydown", async e => {
  if (!DL.open || !DL.focus || (typeof MSG !== "undefined" && MSG.open) || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
  if (document.querySelector("dialog[open]")) return;
  const ids = dlRows(); if (!ids.length) return;
  const k = e.key, i = ids.indexOf(DL.sel), x = DL.items.find(j => j.id === DL.sel);
  const take = () => { e.preventDefault(); e.stopImmediatePropagation(); };
  if (k === "ArrowDown" || k === "ArrowUp") { take(); dlSelect(ids[Math.max(0, Math.min(ids.length - 1, i < 0 ? 0 : i + (k === "ArrowDown" ? 1 : -1)))]); return; }
  if (k === "Escape") { DL.focus = false; DL.sel = null; DL.sig = ""; renderDL(); return; }
  if (!x) return;
  const next = ids[i + 1] ?? ids[i - 1];
  const fire = act => { const b = document.createElement("button"); b.dataset.act = act; b.dataset.id = x.id; return jobAct(b); };
  if ((k === "y" || k === "Y") && x.path && (x.status === "check" || x.status === "done")) { take(); await fire("right"); if (next) dlSelect(next); }
  else if ((k === "r" || k === "R" || k === "x" || k === "X") && x.path && ["done", "check"].includes(x.status) && x.kind === "track") { take(); await fire("replace"); if (next) dlSelect(next); }
  else if ((k === "a" || k === "A") && x.path) { take(); playJob(x, !(P.cmp && P.cmp.id === x.id && P.cmp.file)); }
  else if (k === "Enter") { take(); DL.expanded.has(x.id) ? DL.expanded.delete(x.id) : DL.expanded.add(x.id); DL.sig = ""; renderDL(); }
}, true);

// Digger restarted (an update, or from another device): offer a reload instead of running old code
(() => {
  let boot = null, told = false;
  const look = async () => {
    try {
      const j = await api("/api/status_lite");
      if (boot && j.boot && j.boot !== boot && !told) {
        told = true;
        const b = document.createElement("div"); b.id = "reload-bar";
        b.innerHTML = 'Digger has been updated. <button type="button" class="jb ok">Reload</button>';
        b.querySelector("button").onclick = () => location.reload();
        document.body.appendChild(b);
      }
      boot = boot || j.boot;
    } catch {}
  };
  look(); setInterval(look, 30000);
})();

// ---- Undo for Yes / No: a bar for 10 seconds, or U while the list has focus
let UNDO = null;
function undoOffer(id, text) {
  UNDO = { id, until: Date.now() + 10000 };
  let b = $("#undo-bar");
  if (!b) { b = document.createElement("div"); b.id = "undo-bar"; document.body.appendChild(b); }
  b.innerHTML = `<span></span><button type="button" class="jb">Undo <kbd>U</kbd></button>`;
  b.querySelector("span").textContent = text;
  b.querySelector("button").onclick = doUndo;
  b.hidden = false;
  clearTimeout(undoOffer.t); undoOffer.t = setTimeout(() => { b.hidden = true; UNDO = null; }, 10000);
}
async function doUndo() {
  if (!UNDO || Date.now() > UNDO.until) return;
  const u = UNDO; UNDO = null; const b = $("#undo-bar"); if (b) b.hidden = true;
  let r = null;
  for (const id of [].concat(u.id).reverse()) r = await api("/api/undo", { undo: id });
  if (r && r.error) return toast(r.error);
  toast("Undone", 1200); await refreshJobs(true); if (r && r.id) dlSelect(r.id);
}
addEventListener("keydown", e => {
  if ((e.key === "u" || e.key === "U") && UNDO && DL.open && DL.focus && !e.metaKey && !e.ctrlKey
      && !(e.target.closest && e.target.closest("input, textarea, select, [contenteditable]"))) { e.preventDefault(); e.stopImmediatePropagation(); doUndo(); }
}, true);
// ---- Not found: why, in a word, and the one thing most likely to get it
function nfReason(x) {
  const yt = x.kind === "track" && x.video_id && !/^(pos|bc|ia):/.test(String(x.video_id));
  const log = (x.log || []).join("\n"), err = x.error || "";
  let why, btn;
  if ((x.wait_users || []).length) { why = "Only someone offline has it"; btn = x.user ? ["msg", "Message them"] : null; }
  else if ((x.locked || []).length) { const u = x.locked[0].user; why = "Only locked copies"; btn = ["ask:" + u, "Ask " + u]; }
  else if (/you stopped|stopped looking/i.test(err + log)) { why = "You stopped it"; btn = ["retry", "Look again"]; }
  else if (/whole release/i.test(err)) { why = "Not in its release either"; btn = yt ? ["yt_upscale", "Use YouTube"] : ["buy", "Buy it"]; }
  else if (/rejected /.test(log)) { why = "You turned down what was found"; btn = x.kind === "track" ? ["by_sound", "Find by sound"] : ["retry", "Search again"]; }
  else { why = "Nobody shares it"; btn = x.kind === "track" ? ["by_sound", "Find by sound"] : ["retry", "Search again"]; }
  return [why, btn];
}
function nfWhy(x) {
  const [why, btn] = nfReason(x);
  const b = !btn ? "" : btn[0].startsWith("ask:")
    ? `<button class="jb" data-ask="${esc(btn[0].slice(4))}" data-id="${x.id}">${esc(btn[1])}</button>`
    : `<button class="jb" data-act="${btn[0]}" data-id="${x.id}">${esc(btn[1])}</button>`;
  const again = btn && btn[0] === "retry" ? "" : ` <button class="jb" data-act="retry" data-id="${x.id}">Search again</button>`;
  return `<div class="js nfwhy"><span class="why">${esc(why)}</span>${b.replace('class="jb"', 'class="jb best"')}${again}${btn && btn[0] !== "buy" ? ` <button class="jb" data-act="buy" data-id="${x.id}">Buy it</button>` : ""}</div>`;
}

document.addEventListener("input", e => { if (e.target.id === "lk-text") DL.lkText = e.target.value; });
document.addEventListener("keydown", e => {
  if (e.target.id !== "lk-text") return;
  e.stopPropagation();
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); const b = document.querySelector(".lkedit [data-lksend]"); if (b) b.click(); }
  if (e.key === "Escape") { DL.lkEdit = null; DL.sig = ""; renderDL(); }
}, true);

// ---- problems as tags, tick boxes, Select all and the bar that acts on what's ticked
function jobTags(x) {
  const t = [];
  const q = (x.quality || []).join(" ");
  if ((x.khz && x.khz < 19) || /kHz|fake lossless|low-bitrate/i.test(q)) t.push("Low quality");
  if (/names disagree|AcoustID/i.test(q + " " + (x.error || "")) || /AcoustID hears/.test(x.certainty_why || "")) t.push("Names disagree");
  if (x.certainty != null && x.certainty < 50) t.push("Unsure");
  if ((x.locked || []).length && !["notfound", "failed"].includes(x.status)) t.push("Locked");   // Not found says "Only locked copies" instead
  if ((x.wait_users || []).length) t.push("Waiting for someone");
  if (x.status === "choose") t.push("Pick a file");
  if (x.missing) t.push("File's gone");
  if (x.status === "notfound" || x.status === "failed") t.push(nfReason(x)[0]);
  if (/added you as a friend/.test((x.log || []).join(" ")) && !["done", "check"].includes(x.status)) t.push("Unlocked");
  const lg = (x.log || []).join(" ");
  if (/named as AcoustID knows it|renamed as AcoustID knows it/.test(lg)) t.push("Renamed by AcoustID");
  if (/^kept:/.test(String(x.album_id))) t.push("Kept");
  if ((x.attempts || 0) >= 5) t.push("Tried 5+ times");
  if (x.status === "notfound" && !(x.not_before > Date.now() / 1000)) t.push("Given up");
  return t;
}
function renderDlBar(n) {
  const bar = $("#dl-bar"); if (!bar) return;
  if (["locked", "unliked", "quality"].includes(DL.tab) || (typeof MSG !== "undefined" && MSG.open)) { bar.innerHTML = ""; return; }
  const k = DL.ticked.size, allOn = n && DL.shownIds.every(id => DL.ticked.has(id));
  const tags = Object.entries(DL.tagCounts || {}).sort((a, b) => b[1] - a[1]);
  bar.innerHTML = `<label class="selall"><input type="checkbox" id="dl-selall"${allOn ? " checked" : ""}> Select all <span class="muted">${n}</span></label>` +
    (k ? `<span class="selbar"><b>${k} ticked</b>
      <button type="button" class="jb" data-bulk="retry">Search again</button>
      <button type="button" class="jb" data-bulk="better">Find better</button>
      <button type="button" class="jb danger" data-bulk="delete">Delete</button>
      <button type="button" class="tiny ghost" data-bulk="none">Untick</button></span>`
      : tags.map(([t, c]) => `<button type="button" class="tagchip${DL.tagf === t ? " on" : ""}" data-tagf="${esc(t)}">${esc(t)} <span class="num">${c}</span></button>`).join(""));
}
document.addEventListener("change", e => {
  const t = e.target.closest("[data-tick]");
  if (t) { const id = +t.dataset.tick; t.checked ? DL.ticked.add(id) : DL.ticked.delete(id); DL.sig = ""; return renderDL(); }
  if (e.target.id === "dl-selall") { if (e.target.checked) DL.shownIds.forEach(id => DL.ticked.add(id)); else DL.ticked.clear(); DL.sig = ""; return renderDL(); }
  if (e.target.id === "dl-group") { DL.group = e.target.value; store.set("dlGroup", DL.group); DL.sig = ""; return renderDL(); }
});
document.addEventListener("click", async e => {
  const tf = e.target.closest("[data-tagf]");
  if (tf) { DL.tagf = DL.tagf === tf.dataset.tagf ? null : tf.dataset.tagf; DL.sig = ""; return renderDL(); }
  const bk = e.target.closest("[data-bulk]"); if (!bk) return;
  const act = bk.dataset.bulk, ids = [...DL.ticked];
  if (act === "none") { DL.ticked.clear(); DL.sig = ""; return renderDL(); }
  const jobs = ids.map(id => DL.items.find(x => x.id === id)).filter(Boolean);
  if (act === "delete") {
    const undos = [];
    for (const x of jobs) { const r = await api(`/api/queue/${x.id}/delete`, {}); if (r && r.undo) undos.push(r.undo); }
    undoOffer(undos, `Deleted ${undos.length} download${undos.length === 1 ? "" : "s"}`);
  } else {
    const ok = { retry: x => !["searching", "downloading", "verifying"].includes(x.status), better: x => x.status === "done" && x.path,
                 clear: x => !["queued", "searching", "downloading", "verifying"].includes(x.status) }[act];
    const todo = jobs.filter(ok); let n = 0;
    for (const x of todo) { const r = await api(`/api/queue/${x.id}/${act}`, {}); if (!(r && r.error)) n++; }
    toast(`${{ retry: "Searching again for", better: "Looking for better copies of", clear: "Took off the list" }[act]} ${n}${todo.length < jobs.length ? ` (${jobs.length - todo.length} skipped: not right for that)` : ""}`, 2500);
  }
  DL.ticked.clear(); DL.sig = ""; refreshJobs(true);
});

(() => { const g = $("#dl-group"); if (g) g.value = DL.group || ""; })();

// ---- Info: everything about one track, opened from i or Enter
function infoBlock(x) {
  const who = [];
  if (x.user) who.push(`<b>${esc(x.user)}</b> (it came from them)`);
  for (const g of lockedByUser(x.locked || [])) who.push(`<b>${esc(g.user)}</b> (friends only)`);
  const cv = x.user && DL.convs && DL.convs.get(x.user);
  return `<div class="jinfo">
    ${who.length ? `<div><span class="ih">Who has it</span> ${who.slice(0, 6).join(" · ")}${who.length > 6 ? ` · +${who.length - 6} more` : ""}</div>` : ""}
    ${cv && cv.last ? `<div><span class="ih">Messages</span> ${cv.last_in ? esc(x.user) + ": " : "You: "}${esc(cv.last.slice(0, 160))} <button type="button" class="tiny ghost" data-msguser="${esc(x.user)}">Open</button></div>` : ""}
    ${(x.attempts || 0) > 1 ? `<div><span class="ih">Tries</span> ${x.attempts}</div>` : ""}
  </div>`;
}
// ---- Working: which search it's on, what it searched, how many copies it turned down
function searchWhere(x) {
  const max = (S.dlset && S.dlset.max_step) || 6;
  const down = (x.log || []).filter(l => /^rejected |didn't match|wrong length|doesn't sound/i.test(l)).length;
  const bits = [];
  if (x.step) bits.push(`search ${x.step} of ${max}`);
  if (x.query) bits.push(`“${esc(x.query)}”`);
  if (down) bits.push(`turned down ${down}`);
  if ((x.attempts || 0) > 1) bits.push(`try ${x.attempts}`);
  return bits.length ? `<div class="js swhere">${bits.join(" · ")}</div>` : "";
}
// ---- Needs you, after Could be better: Locked (one row per person) and Not liked, opened when you want them
function needsExtra() {
  DL.openSec = DL.openSec || new Set();
  const nl = lockOwners().filter(o => !o.banned).length, nu = DL.unliked ? DL.unliked.filter(x => x.why !== "release").length : 0;
  const sec = (k, t, n, body) => `<div class="dlgroup dlsec" data-sec="${k}" role="button" tabindex="0">${DL.openSec.has(k) ? "▾" : "▸"} ${t} <span class="num">${n}</span></div>` + (DL.openSec.has(k) ? `<div class="secbody">${body()}</div>` : "");
  if (!DL.unliked) loadUnliked();
  return `<div class="dlgroup dlsec" data-openpeople role="button" tabindex="0">▸ People to ask <span class="num">${nl}</span> <span class="muted" style="text-transform:none;letter-spacing:0;font-weight:400">· on the Soulseek page</span></div>` + sec("unliked", "Not liked", nu, renderUnliked);
}
document.addEventListener("click", e => {
  const s2 = e.target.closest("[data-sec]"); if (!s2) return;
  DL.openSec = DL.openSec || new Set();
  DL.openSec.has(s2.dataset.sec) ? DL.openSec.delete(s2.dataset.sec) : DL.openSec.add(s2.dataset.sec);
  DL.sig = ""; renderDL();
});

// ---- Locked people: where things stand with each, and the conversation on their row
function lkState(o, repliedSet) {
  if (!DL.unlockedBy || DL.unlockedBy.items !== DL.items) {          // once per refresh, not once per person
    const set = new Set();
    for (const x of DL.items || []) for (const l of x.log || []) { const m = /^(.+?) added you as a friend/.exec(l); if (m) set.add(m[1]); }
    DL.unlockedBy = { items: DL.items, set };
  }
  const unlocked = DL.unlockedBy.set.has(o.user);
  const [t, c] = unlocked ? ["Unlocked", "ok"] : repliedSet.has(o.user) ? ["Replied", "rep"] : o.asked ? ["Asked", "ask"] : ["Not asked", ""];
  return `<span class="lkst ${c}">${t}</span>`;
}
function lkThread(user, cv) {
  DL.threads = DL.threads || {};
  const th = DL.threads[user];
  if (!th) {
    DL.threads[user] = { loading: true, msgs: [] };
    api("/api/messages?user=" + encodeURIComponent(user)).then(j => { DL.threads[user] = { msgs: j.msgs || j.messages || [] }; DL.sig = ""; renderDL(); }).catch(() => {});
  }
  const msgs = (th && th.msgs && th.msgs.length ? th.msgs : [{ in: true, text: cv.last || "" }]).slice(-4);
  return `<div class="lkthr">${msgs.map(m => `<div class="lkmsg ${m.in ? "in" : "out"}"><b>${m.in ? esc(user) : "You"}:</b> ${esc(m.text || "")}</div>`).join("")}
    <button type="button" class="tiny ghost" data-lkthread="${esc(user)}">Whole conversation</button></div>`;
}

// ---- Library check: files gone from the drive, and the nightly check
var LIB = { n: 0 };      // var: renderNotes can run before this line
async function libGone() {
  let j; try { j = await api("/api/library_gone"); } catch { return; }
  if (!DL.settings) { try { const d = await api("/api/dlsettings"); DL.settings = d.settings || d; } catch {} }
  LIB.n = (j.gone || []).length; LIB.items = j.gone || []; railMark(); try { renderNotes(); } catch {}
  const box = $("#lib-gone"); if (!box) return;
  const night = !!(DL.settings ? DL.settings.library_nightly !== false : true);
  box.innerHTML = `<div class="libhead"><label><input type="checkbox" id="lib-night"${night ? " checked" : ""}> Check the whole library every night (about 4 am)</label>
      <button type="button" class="tiny" id="lib-acsure" title="Wherever AcoustID is sure a file is named wrong (and, for files waiting to be checked, it sounds like the original): use AcoustID's name">Use AcoustID's name where it's sure</button>
      <span class="muted">${j.last ? "Last nightly check " + new Date(j.last * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "No nightly check yet"}${(j.away || []).length ? ` · ${esc(j.away.join(", "))} not plugged in (skipped)` : ""}</span></div>
    ${LIB.n ? `<div class="gonebar"><b>${LIB.n} file${LIB.n === 1 ? "" : "s"} gone from the drive</b> <span class="muted">moved or deleted outside Digger</span>
        <button type="button" class="tiny" data-libgone="again" data-all>Download them all again</button> <button type="button" class="tiny ghost" data-libgone="forget" data-all>Forget them all</button></div>
      <div class="gonelist">${LIB.items.slice(0, 200).map(g => `<div class="unrow"><span style="min-width:0;flex:1"><span class="jt">${esc(g.artist ? g.artist + " - " : "")}${esc(g.title)}</span>
        <span class="js" title="${esc(g.path)}">${esc(g.path.split("/").slice(-3).join("/"))}${g.held ? " · was waiting to be checked" : ""}</span></span>
        <button type="button" class="tiny" data-libgone="again" data-key="${esc(g.album_id + "|" + (g.video_id || ""))}">Download again</button>
        <button type="button" class="tiny ghost" data-libgone="forget" data-key="${esc(g.album_id + "|" + (g.video_id || ""))}">Forget it</button></div>`).join("")}</div>`
      : `<p class="muted" style="margin:6px 0 12px">Every file Digger downloaded is still where it left it.</p>`}`;
}
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-libgone]"); if (!b) return;
  const keys = b.hasAttribute("data-all") ? (LIB.items || []).map(g => g.album_id + "|" + (g.video_id || "")) : [b.dataset.key];
  if (b.hasAttribute("data-all") && b.dataset.libgone === "forget" && !confirm(`Forget ${keys.length} files? They come off Digger's list.`)) return;
  const r = await api("/api/library_gone", { action: b.dataset.libgone, keys });
  toast(r.error || (b.dataset.libgone === "again" ? `Looking for ${r.n} again` : `Forgot ${r.n}`), 2000);
  libGone(); refreshJobs(true);
});
document.addEventListener("change", async e => {
  if (e.target.id !== "lib-night") return;
  await api("/api/dlsettings", { library_nightly: e.target.checked }).catch(() => {});
  DL.settings = Object.assign(DL.settings || {}, { library_nightly: e.target.checked });
  toast(e.target.checked ? "Checks every night" : "Nightly check off", 1500);
});
setTimeout(libGone, 4000); setInterval(libGone, 300000);

document.addEventListener("click", async e => {
  const b = e.target.closest("[data-acname]");
  if (b) {
    const x = DL.items.find(i => i.id === +b.dataset.acname); if (!x) return;
    const r = x.status === "check" ? await api(`/api/queue/${x.id}/accept`, { acname: true }) : await api("/api/acoustid", { action: "rename", path: x.path });
    toast(r.error || "Now named as AcoustID knows it", 2500); return refreshJobs(true);
  }
  if (e.target.closest("#lib-acsure")) {
    const r = await api("/api/acoustid", { action: "rename_sure" });
    toast(r.error || `Renamed ${r.renamed} file${r.renamed === 1 ? "" : "s"}`, 3000); refreshJobs(true); qualityPoll();
  }
});

// ---- People: everyone you've tried to get tracks from, so one message can ask for everything they have
MSG.view = store.get("msgView", "convs");
function viewSwitch() {
  return `<div class="seg mview" role="tablist"><button type="button" data-mview="convs" class="${MSG.view !== "people" ? "on" : ""}">Conversations</button><button type="button" data-mview="people" class="${MSG.view === "people" ? "on" : ""}">People</button></div>`;
}
async function loadPeople() {
  const v = $("#msg-list");
  let j; try { j = await api("/api/people"); } catch (e) { v.innerHTML = viewSwitch() + `<p class="muted pad">${esc(e.message)}</p>`; return; }
  if (slPage()) loadSlShare();
  const how = store.get("peopleSort", "want");
  const by = {
    want: (a, b) => b.want_n - a.want_n,
    ready: (a, b) => (b.ready - a.ready) || (b.want_n - a.want_n),
    never: (a, b) => (!!a.asked - !!b.asked) || (!!a.messaged - !!b.messaged) || (b.want_n - a.want_n),
    replied: (a, b) => (b.replied - a.replied) || (b.unread - a.unread) || (b.want_n - a.want_n),
    got: (a, b) => b.got - a.got,
    name: (a, b) => a.user.localeCompare(b.user, undefined, { sensitivity: "base" }),
  };
  let ps = j.people.filter(p => p.banned !== "banned");
  if (store.get("peopleHideAsked", false)) ps = ps.filter(p => !p.asked || p.replied);
  ps.sort(by[how] || by.want);
  MSG.people = new Map(j.people.map(p => [p.user, p]));
  const sig = JSON.stringify([ps.map(p => [p.user, p.want_n, p.busy, p.asked, p.replied, p.unread]), how]);
  if (sig === MSG.peopleSig && v.querySelector(".person")) return;
  MSG.peopleSig = sig;
  const opt = (k, t) => `<option value="${k}"${how === k ? " selected" : ""}>${t}</option>`;
  const ready = ps.filter(p => p.ready && !p.asked).length;
  v.innerHTML = viewSwitch() + `<div class="msort"><select id="people-sort">${opt("want", "Most tracks you want first")}${opt("ready", "Ready to ask first")}${opt("never", "Never messaged first")}${opt("replied", "Replied first")}${opt("got", "Most downloads from them first")}${opt("name", "Name A–Z")}</select>
      <label class="muted"><input type="checkbox" id="people-hideasked"${store.get("peopleHideAsked", false) ? " checked" : ""}> Hide people I've asked</label>
      <span class="muted">${ps.length} people · ${ready} ready to ask</span></div>` +
    ps.map(p => `<div class="conv person${p.user === MSG.user ? " sel" : ""}" data-user="${esc(p.user)}">
      <div style="min-width:0"><b>${esc(p.user)}</b> ${p.replied ? '<span class="lkst rep">Replied</span>' : p.asked ? `<span class="lkst ask">Asked ${new Date(p.asked * 1000).toLocaleDateString([], { day: "numeric", month: "short" })}</span>` : ""}
        ${p.want_n ? (p.ready ? '<span class="lkst ok">Ready to ask</span>' : `<span class="lkst" title="Digger is still trying ${p.busy} of these: wait, so one message can cover everything">Still trying ${p.busy}</span>`) : ""}
        ${p.unread ? ` <span class="ub">${p.unread}</span>` : ""}
        <div class="muted ellip">${p.want_n ? `${p.want_n} track${p.want_n === 1 ? "" : "s"} you want${p.locked_n ? ` (${p.locked_n} locked)` : ""}: ${p.want.slice(0, 3).map(w => esc(w.name)).join(" · ")}${p.want_n > 3 ? " …" : ""}` : "nothing you still want"}${p.got ? ` · ${p.got} got from them` : ""}</div></div>
      ${p.want_n ? `<button type="button" class="jb ok" data-askall="${esc(p.user)}" title="Open the chat with one message asking for all ${p.want_n} tracks of yours they have">Ask for all</button>` : ""}</div>`).join("");
}
document.addEventListener("click", async e => {
  const mv = e.target.closest("[data-mview]");
  if (mv) { MSG.view = mv.dataset.mview; store.set("msgView", MSG.view); MSG.listSig = MSG.peopleSig = null; return loadConvs(); }
  const aa = e.target.closest("[data-askall]");
  if (aa) {
    e.stopPropagation();
    const p = MSG.people && MSG.people.get(aa.dataset.askall); if (!p) return;
    const jobs = p.want.map(w => ({ id: w.id, name: w.name, file: w.file, better: false, ext: (w.ext || "").toUpperCase() }));
    MSG.ask = { user: p.user, ids: jobs.map(j => j.id) };
    const text = lockDraft({ jobs }).replace("found a few tracks I've been looking for in your share, but they're locked:",
      p.locked_n === p.want_n ? "found a few tracks I've been looking for in your share, but they're locked:" : "found a few tracks I've been looking for in your share, but couldn't get them:");
    return askFor(p.user, text);
  }
}, true);
document.addEventListener("change", e => {
  if (e.target.id === "people-sort") { store.set("peopleSort", e.target.value); MSG.peopleSig = null; loadPeople(); }
  if (e.target.id === "people-hideasked") { store.set("peopleHideAsked", e.target.checked); MSG.peopleSig = null; loadPeople(); }
});

// ---- one person: what they have that you want (play any of it), then Ask for all / They added me, then the chat
async function openPerson(user) {
  if (!MSG.open || MSG.view !== "people") { MSG.view = "people"; store.set("msgView", "people"); MSG.peopleSig = null; msgMode(true); }
  if (!MSG.people || !MSG.people.has(user)) await loadPeople();
  await openThread(user);
  const p = MSG.people && MSG.people.get(user);
  const th = $("#msg-thread"); if (!p || !th || MSG.user !== user) return;
  const why = { locked: ["locked", "Friends only"], failed: ["failed", "Download failed"], better: ["better", "Lossless for your MP3"] };
  const box = document.createElement("div"); box.className = "ppanel";
  if (!store.get("ppOpen", true)) box.classList.add("folded");
  box.innerHTML = p.want_n ? `<div class="pphead"><button type="button" class="ppfold" data-ppfold title="Show or hide the tracks (remembered)" aria-expanded="${store.get("ppOpen", true)}"><span class="ppcaret">▾</span> <b>${p.want_n} track${p.want_n === 1 ? "" : "s"} of yours they have</b></button>
      ${p.ready ? '<span class="lkst ok">Ready to ask</span>' : `<span class="lkst">Still trying ${p.busy}</span>`}
      ${p.got ? `<span class="muted">· ${p.got} got from them</span>` : ""}
      <span class="sp"></span>${p.banned === "banned" ? '<span class="muted">They banned you</span>' : `<button type="button" class="jb ok" data-askall="${esc(user)}">Ask for all</button>`}
      <button type="button" class="jb" data-lkfriend="${esc(user)}" title="They've added you as a friend: get their copies now">They added me</button></div>
    <div class="pplist">${p.want.map((w, k) => `<div class="pprow"><button type="button" class="jb" data-pplay="${k}" title="Play it (the original, from your library)">Play</button>
      <span class="ellip"><b>${esc(w.name)}</b> <span class="muted">${esc(w.file || "")}</span></span><span class="lkst ${why[w.why][0] === "better" ? "rep" : ""}">${why[w.why][1]}${w.ext ? " · " + esc(String(w.ext).toUpperCase()) : ""}</span></div>`).join("")}
      ${p.want_n > p.want.length ? `<div class="muted">…and ${p.want_n - p.want.length} more</div>` : ""}</div>`
    : `<div class="muted">Nothing of yours that you still want. ${p.got ? `You've got ${p.got} from them.` : ""}</div>`;
  const head = th.querySelector(".mhead"); head ? head.after(box) : th.prepend(box);
  box.addEventListener("click", ev => {
    if (ev.target.closest("[data-ppfold]")) {
      const open = box.classList.toggle("folded") === false; store.set("ppOpen", open);
      box.querySelector("[data-ppfold]").setAttribute("aria-expanded", open); return;
    }
    const pl = ev.target.closest("[data-pplay]"); if (!pl) return;
    const w = p.want[+pl.dataset.pplay]; if (!w) return;
    playJob({ id: typeof w.id === "number" ? w.id : -1, album_id: w.album_id, video_id: w.video_id, title: w.name }, false);
  });
}
// how many people are ready to ask, on the sidebar
async function peopleCount() {
  try { const j = await api("/api/people"); MSG.people = new Map(j.people.map(p => [p.user, p]));
        const n = j.people.filter(p => p.ready && !p.asked && p.banned !== "banned").length;
        const b = $("#rail-ready"); if (b) { b.textContent = n ? n + " to ask" : ""; b.hidden = !n; } } catch {}
}
setTimeout(peopleCount, 5000); setInterval(peopleCount, 300000);
document.addEventListener("click", e => { if (e.target.closest("[data-openpeople]")) { e.preventDefault(); msgMode(true); MSG.view = "people"; store.set("msgView", "people"); MSG.peopleSig = null; loadConvs(); } });

document.addEventListener("click", async e => {
  const lf = e.target.closest(".ppanel [data-lkfriend]"); if (!lf) return;
  lf.disabled = true;
  const r = await api("/api/unlocked_by", { user: lf.dataset.lkfriend });
  toast(r.error || `Getting ${r.queued || r.got || 0} of their copies`, 2500); refreshJobs(true); peopleCount();
});
