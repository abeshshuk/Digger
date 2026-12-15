"use strict";
// Digger on the phone: Dig, Likes, Downloads and Messages, with one player that stays put. Same API as the Mac.
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const store = {
  get(k, d) { try { const v = localStorage.getItem("dgp_" + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("dgp_" + k, JSON.stringify(v)); } catch {} },
};
async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  const j = await r.json().catch(() => ({ error: r.statusText }));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
let toastT;
function toast(msg, ms = 2000) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), ms); }
const icon = (name, cls = "ic") => `<svg class="${cls}"><use href="#i-${name}"/></svg>`;
const mmss = s => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const ago = t => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 1 ? "now" : m < 60 ? `${m} min` : m < 1440 ? `${Math.round(m / 60)} h` : new Date(t * 1000).toLocaleDateString([], { day: "numeric", month: "short" }); };

// ================================================================ tabs and pages
const UI = { tab: store.get("tab", "dig"), pages: [] };
function go(tab) {
  UI.tab = tab; store.set("tab", tab);
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.go === tab));
  document.querySelectorAll(".tab").forEach(s => { s.hidden = s.dataset.tab !== tab; });
  closePages();
  if (tab === "likes") loadLikes();
  if (tab === "dl") loadDL(true);
  if (tab === "msg") loadMsgs();
  if (tab === "web") loadWeb();
  if (tab === "dig" && !DIG.items.length) loadDig(true);
  scrollTo(0, 0);
}
document.querySelectorAll("#tabs button").forEach(b => b.onclick = () => (b.dataset.go === UI.tab && !UI.pages.length) ? scrollTo({ top: 0, behavior: "smooth" }) : go(b.dataset.go));
// a pushed page (a record, a list of downloads, a conversation): Back pops it
function openPage(title, render, extra) {
  UI.pages.push(Object.assign({ title, render, y: scrollY }, extra || {}));
  showPage();
}
function showPage() {
  const p = UI.pages[UI.pages.length - 1];
  $("#page").hidden = !p;
  document.body.classList.toggle("paged", !!p);
  document.body.classList.toggle("in-thread", !!(p && p.thread));
  if (!p) return;
  $("#page-title").textContent = p.title;
  $("#page-body").innerHTML = "";
  $("#page").scrollTop = 0;
  p.render($("#page-body"));
}
function closePages() { UI.pages = []; $("#page").hidden = true; document.body.classList.remove("paged", "in-thread"); }
$("#page-back").onclick = () => { UI.pages.pop(); showPage(); };
function refreshPage() { const p = UI.pages[UI.pages.length - 1]; if (p) { const y = $("#page").scrollTop; $("#page-body").innerHTML = ""; p.render($("#page-body")); $("#page").scrollTop = y; } }

// bottom sheet
function sheet(html, bind) {
  $("#sheet-body").innerHTML = html;
  $("#sheet").hidden = false; $("#scrim").hidden = false;
  if (bind) bind($("#sheet-body"));
}
function closeSheet() { $("#sheet").hidden = true; $("#scrim").hidden = true; }
$("#scrim").onclick = closeSheet;
let sheetY = null;
$("#sheet").addEventListener("touchstart", e => { sheetY = $("#sheet").scrollTop <= 0 ? e.touches[0].clientY : null; }, { passive: true });
$("#sheet").addEventListener("touchend", e => { if (sheetY != null && e.changedTouches[0].clientY - sheetY > 90) closeSheet(); sheetY = null; });
// a button that needs a second tap to do something it can't undo
function armed(b, label = "Tap again") {
  if (b.classList.contains("sure")) return true;
  b.classList.add("sure"); const old = b.innerHTML; b.innerHTML = label;
  setTimeout(() => { b.classList.remove("sure"); b.innerHTML = old; }, 3500);
  return false;
}

// ================================================================ releases
const REL = new Map();
async function release(id, fetch = true) {
  if (REL.has(id) && (REL.get(id).videos || []).length) return REL.get(id);
  const r = await api(`/api/release/${encodeURIComponent(id)}${fetch ? "" : "?fetch=0"}`);
  REL.set(id, r);
  return r;
}
function trackName(v) { return v.title || v.yt_title || "Untitled"; }
function jobBadge(v) {
  if (v.file) return `<span class="st ok">${icon("check")}${esc((v.file.format || "file").toUpperCase())}</span>`;
  const j = v.job;
  if (!j) return "";
  if (["queued", "waiting", "searching", "downloading", "verifying"].includes(j.status)) return `<span class="st">${icon("down")}${j.status === "downloading" && j.progress ? Math.round(j.progress) + "%" : "queued"}</span>`;
  if (j.status === "notfound" || j.status === "failed") return `<span class="st bad">not found</span>`;
  if (j.status === "check") return `<span class="st warn">to check</span>`;
  return "";
}
function openRelease(id, from) {
  openPage(from || "Record", async body => {
    body.innerHTML = '<p class="empty">Loading…</p>';
    let r;
    try { r = await release(id); } catch (e) { body.innerHTML = `<p class="empty">Couldn't open this record: ${esc(e.message)}</p>`; return; }
    const vids = r.videos || [];
    const nliked = vids.filter(v => v.liked).length;
    const facts = [r.label, r.catno, r.year, r.country].filter(Boolean).map(esc).join(" · ");
    body.innerHTML = `<div class="rel-head">
        <img src="${esc(r.cover || "")}" alt="" onerror="this.style.visibility='hidden'">
        <h2>${esc(r.title)}</h2><div class="by">${esc(r.artist)}</div>
        <div class="facts">${facts}${(r.styles || []).length ? "<br>" + r.styles.slice(0, 4).map(esc).join(", ") : ""}</div>
      </div>
      <div class="rel-actions">
        <button class="primary" data-playall ${vids.length ? "" : "disabled"}>${icon("play")}Play</button>
        ${nliked && nliked < vids.length ? `<button class="secondary" data-playliked>${icon("heart")}Liked only</button>` : ""}
        ${/^(bc|ia):/.test(String(r.id)) ? "" : `<button class="secondary" data-simlist>${icon("dig")}More like this</button>`}
      </div>
      ${r.found_on ? `<p class="relinfo" id="rel-found">${foundOn(r)}</p>` : ""}
      ${vids.length ? "" : `<p class="empty">No videos or streams for this record yet.</p>`}
      <div>${vids.map((v, i) => `<div class="trk${v.dead && !v.alt ? " dead" : ""}${isPlaying(r.id, v.id) ? " playing" : ""}" data-i="${i}">
          <span class="pos">${esc(v.position || i + 1)}</span>
          <span class="txt"><span class="t">${esc(trackName(v))}</span><span class="s">${v.seconds ? mmss(v.seconds) : ""} ${jobBadge(v)}</span></span>
          <button class="iconbtn${v.liked ? " liked" : ""}" data-like="${i}" aria-label="${v.liked ? "Unlike" : "Like"}">${icon("heart")}</button>
          <button class="iconbtn" data-trkmore="${i}" aria-label="More">${icon("more")}</button>
        </div>`).join("")}</div>
      <h2 class="sect">Buy it</h2><div class="buy">${buyLinks(r)}</div>
      ${/^(bc|ia):/.test(String(r.id)) ? "" : `<h2 class="sect">More like this</h2><div class="simgrid" id="sim"></div><p class="more" id="sim-more"></p>`}`;
    if (r.found_on && r.found_on.looking) webInfoAgain(r.id);
    if (!/^(bc|ia):/.test(String(r.id))) simLoad(r.id, body);
    body.onclick = async e => {
      const sc = e.target.closest("[data-sim]"); if (sc) return openRelease(sc.dataset.sim, "More like this");
      if (e.target.closest("#sim-more button")) return simLoad(r.id, body, true);
      if (e.target.closest("[data-simlist]")) return openSimilarList(r);
      const lk = e.target.closest("[data-like]");
      if (lk) { e.stopPropagation(); await toggleLike(r, vids[+lk.dataset.like]); lk.classList.toggle("liked", !!vids[+lk.dataset.like].liked); return; }
      const mo = e.target.closest("[data-trkmore]");
      if (mo) { e.stopPropagation(); return trackMenu(r, vids[+mo.dataset.trkmore]); }
      if (e.target.closest("[data-playall]")) return playList(vids.map(v => ({ rel: r, v })), 0);
      if (e.target.closest("[data-playliked]")) return playList(vids.filter(v => v.liked).map(v => ({ rel: r, v })), 0);
      const t = e.target.closest(".trk");
      if (t) playList(vids.map(v => ({ rel: r, v })), +t.dataset.i);
    };
  }, { rel: id });
}
// "More like this" as a list: closest records in your library first, then wider; plays straight through, record by
// record, and keeps loading more as you scroll or as it plays
function openSimilarList(r) {
  const st = { n: 0, items: [], done: false, busy: false };
  const fetchMore = async () => {
    if (st.busy || st.done) return [];
    st.busy = true;
    try {
      const items = await api(`/api/similar/${encodeURIComponent(r.id)}?limit=40&offset=${st.n}`);
      st.n += items.length; st.done = items.length < 40;
      const fresh = items.filter(x => !st.items.some(y => y.id === x.id)); st.items.push(...fresh);
      return fresh;
    } catch { return []; } finally { st.busy = false; }
  };
  const entry = x => ({ rec: x.id, title: x.title, artist: x.artist, cover: x.thumb || x.cover });
  const queueMore = async () => { const f = await fetchMore(); if (f.length) { PL.q.push(...f.map(entry)); paintQueue(); } };
  openPage("More like this", async body => {
    body.innerHTML = `<div class="whead"><h2 style="margin:0">${esc(r.title || "")}</h2><p class="s">${esc(r.artist || "")} · closest first, then wider</p></div>
      <div class="wacts"><button class="primary" data-sp="play">${icon("play")}Play</button><button data-sp="shuf">${icon("shuffle")}Shuffle</button></div>
      <ul class="list" id="sl"></ul><p class="more" id="sl-more">Loading…</p>`;
    const draw = items => { body.querySelector("#sl").insertAdjacentHTML("beforeend", items.map(digRow).join("")); body.querySelector("#sl-more").innerHTML = st.done ? (st.items.length ? "That's everything." : "Nothing close in your library yet.") : `<button class="secondary">Show more</button>`; };
    if (st.items.length) draw(st.items); else draw(await fetchMore());
    body.onclick = async e => {
      const sp = e.target.closest("[data-sp]");
      if (sp) {
        if (!st.items.length) return;
        const list = st.items.map(entry);
        if (sp.dataset.sp === "shuf") for (let k = list.length - 1; k > 0; k--) { const j = Math.floor(Math.random() * (k + 1)); [list[k], list[j]] = [list[j], list[k]]; }
        const sh = PL.shuffle; PL.shuffle = false; playList(list, 0, sp.dataset.sp === "shuf" ? null : queueMore); PL.shuffle = sh;
        return;
      }
      if (e.target.closest("#sl-more button")) return draw(await fetchMore());
      const row = e.target.closest("[data-rel]"); if (row) openRelease(row.dataset.rel, "More like this");
    };
    const pg = $("#page");
    pg.onscroll = async () => { if (UI.pages[UI.pages.length - 1] && UI.pages[UI.pages.length - 1].title === "More like this" && !st.done && !st.busy && pg.scrollTop + pg.clientHeight > pg.scrollHeight - 700) draw(await fetchMore()); };
  });
}

// where a DJ web record was found (Discogs, Bandcamp, Deezer, Apple Music, MusicBrainz), looked up in the background
function foundOn(r) {
  const f = r.found_on;
  if (f.looking) return "Looking it up on Discogs, Bandcamp, Deezer, Apple Music and MusicBrainz…";
  if (f.none) return "Not on Discogs, Bandcamp, Deezer, Apple Music or MusicBrainz";
  return `Found on <a href="${esc(f.url || "#")}" target="_blank" rel="noopener">${esc(f.src)}</a>${f.release ? ` · from ${esc(f.release)}` : ""}`;
}
async function webInfoAgain(id, n = 0) {
  await new Promise(res => setTimeout(res, 4000));
  let rel; try { rel = await api(`/api/release/${encodeURIComponent(id)}?fetch=0`); } catch { return; }
  if (rel.found_on && rel.found_on.looking) { if (n < 8) webInfoAgain(id, n + 1); return; }
  const old = REL.get(id); if (old) for (const k of ["found_on", "cover", "year", "label", "catno", "country", "styles", "discogs"]) old[k] = rel[k];
  const p = UI.pages[UI.pages.length - 1];
  if (p && p.rel === id) refreshPage();
}
function buyLinks(r) {
  const q = encodeURIComponent(`${r.artist} ${r.title}`.replace(/\s*\(\d+\)/g, ""));
  const bc = ["Bandcamp", r.bandcamp || `https://bandcamp.com/search?q=${q}`], bp = ["Beatport", `https://www.beatport.com/search?q=${q}`],
    tx = ["Traxsource", `https://www.traxsource.com/search?term=${q}`], juno = ["Juno (vinyl)", `https://www.juno.co.uk/search/?q%5Ball%5D%5B%5D=${q}`];
  const dc = /^\d+$/.test(String(r.id)) ? ["Discogs market", `https://www.discogs.com/sell/release/${r.id}`]
    : ["Discogs", r.discogs ? r.discogs.replace("/release/", "/sell/release/") : `https://www.discogs.com/search/?q=${q}&type=all`];
  const list = r.archive ? [["Internet Archive", r.archive], dc, bc] : [bc, bp, tx, juno, dc];
  return list.map(([n, u]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${n}</a>`).join("");
}
// more like this: closest records in your library first, more as you ask
const SIMP = { id: null, n: 0 };
async function simLoad(id, body, more) {
  if (!more) Object.assign(SIMP, { id, n: 0 });
  const box = body.querySelector("#sim"), foot = body.querySelector("#sim-more"); if (!box) return;
  foot.innerHTML = "Loading…";
  let items; try { items = await api(`/api/similar/${encodeURIComponent(id)}?limit=${more ? 24 : 12}&offset=${SIMP.n}`); } catch { foot.innerHTML = ""; return; }
  if (SIMP.id !== id || !body.isConnected) return;
  SIMP.n += items.length;
  box.insertAdjacentHTML("beforeend", items.map(x => `<button class="sc${x.novideos ? " novid" : ""}" data-sim="${esc(x.id)}">${x.cover ? `<img loading="lazy" src="${esc(x.cover)}" alt="" onerror="this.style.visibility='hidden'">` : `<div class="noimg"></div>`}<div class="t">${esc(x.title)}</div><div class="s">${esc(x.artist)}</div></button>`).join(""));
  foot.innerHTML = items.length < (more ? 24 : 12) ? (SIMP.n ? "That's everything close in your library." : "Nothing close in your library yet.") : `<button class="secondary">Show more</button>`;
}
async function toggleLike(rel, v) {
  if (!v) return;
  v.liked = !v.liked;
  try { await api("/api/interact", { type: "liked", album_id: rel.id, video_id: v.id, on: v.liked }); }
  catch (e) { v.liked = !v.liked; toast("Couldn't save the like: " + e.message); return; }
  toast(v.liked ? "Liked" : "Like removed", 1200);
  LIKES.stale = true;
  paintPlayer();
}
function trackMenu(rel, v) {
  const items = [];
  items.push(`<li><button data-a="next">${icon("next")}<span>Play next</span></button></li>`);
  if (!v.file && !(v.job && ["queued", "waiting", "searching", "downloading", "verifying"].includes(v.job.status))) items.push(`<li><button data-a="grab">${icon("down")}<span>Download<small>Find it on Soulseek</small></span></button></li>`);
  if (v.file) items.push(`<li><button data-a="del" class="danger">${icon("trash")}<span>Delete the download<small>Moves the file to the Trash</small></span></button></li>`);
  sheet(`<h2>${esc(trackName(v))}</h2><p class="hint">${esc(rel.artist)} · ${esc(rel.title)}</p><ul class="menu">${items.join("")}</ul>`, b => b.onclick = async e => {
    const a = e.target.closest("[data-a]"); if (!a) return;
    if (a.dataset.a === "next") { queueNext({ rel, v }); closeSheet(); toast("Plays next", 1200); }
    if (a.dataset.a === "grab") { closeSheet(); grab(rel, v); }
    if (a.dataset.a === "del") { if (!armed(a, "Tap again to delete")) return; closeSheet(); deleteFile(rel, v); }
  });
}
async function grab(rel, v) {
  try { const r = await api("/api/grab", { album_id: rel.id, video_id: v.id, kind: "track" }); toast(r.already ? "You already have it" : "Added to Downloads", 1500); v.job = { status: "queued" }; refreshPage(); }
  catch (e) { toast(e.message, 4000); }
}
async function deleteFile(rel, v) {
  try { await api("/api/delete_download", { album_id: rel.id, video_id: v.id }); v.file = null; toast("Moved to the Trash", 1500); refreshPage(); paintPlayer(); }
  catch (e) { toast(e.message, 4000); }
}

// ================================================================ Dig
const DIG = { src: store.get("src", "local") === "ia" ? "local" : store.get("src", "local"), f: Object.assign({ q: "", styles: [], nostyles: [], source: "", status: "all", order: "shuffle", year_from: "", year_to: "", country: "", bc_sort: "top" }, store.get("f", {})),
  items: [], offset: 0, page: 1, cursor: "*", done: false, loading: false, total: 0, seed: Math.floor(Math.random() * 1e9), facets: null };
function digQuery() {
  const f = DIG.f, p = new URLSearchParams();
  f.styles.forEach(s => p.append("style", s));
  if (f.q) p.set("q", f.q);
  if (DIG.src === "local") {
    p.set("style_mode", "any"); p.set("status", f.status); p.set("order", f.order); p.set("seed", DIG.seed);
    p.set("offset", DIG.offset); p.set("limit", 40);
    (f.nostyles || []).forEach(s => p.append("nostyle", s));
    if (f.source) p.set("source", f.source);
    for (const k of ["year_from", "year_to", "country"]) if (f[k]) p.set(k, f[k]);
  } else if (DIG.src === "live") {
    p.set("style_mode", "any"); p.set("format", "Vinyl"); p.set("page", DIG.page);
    for (const k of ["year_from", "year_to", "country"]) if (f[k]) p.set(k, f[k]);
  } else if (DIG.src === "bc") {
    p.set("bc_sort", f.bc_sort || "top"); p.set("bc_format", ""); p.set("cursor", DIG.cursor || "*");
  } else {
    p.set("ia_coll", ""); p.set("ia_sort", "downloads"); p.set("page", DIG.page);
  }
  return p;
}
async function loadDig(reset) {
  if (DIG.loading || (!reset && DIG.done)) return;
  if (reset) { DIG.items = []; DIG.offset = 0; DIG.page = 1; DIG.cursor = "*"; DIG.done = false; $("#dig-list").innerHTML = ""; }
  DIG.loading = true; $("#dig-more").textContent = "Loading…";
  const path = { local: "/api/browse?", live: "/api/live?", bc: "/api/bandcamp?", ia: "/api/archive?" }[DIG.src];
  try {
    if (DIG.src === "bc" && !DIG.f.styles.length) throw new Error("Pick a style or tag in Filters to dig Bandcamp");
    const j = await api(path + digQuery());
    const items = j.items || [];
    DIG.items.push(...items); DIG.total = j.total || DIG.items.length;
    if (DIG.src === "local") { DIG.offset += items.length; DIG.done = items.length < 40; }
    else if (DIG.src === "bc") { DIG.cursor = j.cursor; DIG.done = !j.cursor || !items.length; }
    else { DIG.page += 1; DIG.done = !items.length || (j.pages && DIG.page > j.pages); }
    $("#dig-list").insertAdjacentHTML("beforeend", items.map(digRow).join(""));
    const srcName = DIG.src === "local" && DIG.f.source && (DIG.sources || []).find(x => String(x.id) === String(DIG.f.source));
    $("#dig-count").textContent = DIG.items.length ? `${DIG.total.toLocaleString()} records${srcName ? " · " + srcName.name : ""}` : "";
    $("#dig-more").textContent = DIG.done ? (DIG.items.length ? "" : "") : "";
    if (!DIG.items.length) $("#dig-list").innerHTML = `<li class="empty">Nothing matches.${activeFilters() ? " Try fewer filters." : ""}</li>`;
  } catch (e) {
    $("#dig-more").textContent = "";
    if (!DIG.items.length) $("#dig-list").innerHTML = `<li class="empty">${esc(e.message)}</li>`;
    DIG.done = true;
  }
  DIG.loading = false;
}
function digRow(r) {
  const sub = [r.label, r.year, r.country].filter(Boolean).map(esc).join(" · ");
  return `<li><div class="row" data-rel="${esc(r.id)}">
    <img class="cov" loading="lazy" src="${esc(r.thumb || r.cover || "")}" alt="" onerror="this.style.visibility='hidden'">
    <span class="txt"><span class="t">${esc(r.title)}</span><span class="s">${esc(r.artist)}</span><span class="s">${sub}</span></span>
    <span class="meta">${r.liked ? `<span class="lk">${icon("heart")}</span>` : ""}${r.files ? icon("check") : ""}</span>
  </div></li>`;
}
$("#dig-list").onclick = e => { const r = e.target.closest("[data-rel]"); if (r) openRelease(r.dataset.rel, "Dig"); };
document.querySelectorAll("#src button").forEach(b => b.onclick = () => { DIG.src = b.dataset.src; store.set("src", DIG.src); paintSrc(); loadDig(true); });
function paintSrc() {
  document.querySelectorAll("#src button").forEach(b => { b.classList.toggle("on", b.dataset.src === DIG.src); b.setAttribute("aria-selected", b.dataset.src === DIG.src); });
  const n = activeFilters(); $("#fcount").hidden = !n; $("#fcount").textContent = n;
}
let qT;
$("#q").value = DIG.f.q || "";
$("#q").addEventListener("input", () => { clearTimeout(qT); qT = setTimeout(() => { DIG.f.q = $("#q").value.trim(); store.set("f", DIG.f); loadDig(true); }, 450); });
$("#q").addEventListener("keydown", e => { if (e.key === "Enter") { e.target.blur(); clearTimeout(qT); DIG.f.q = $("#q").value.trim(); store.set("f", DIG.f); loadDig(true); } });
addEventListener("scroll", () => {
  if (UI.tab === "dig" && !UI.pages.length && innerHeight + scrollY > document.body.scrollHeight - 900) loadDig(false);
}, { passive: true });
function activeFilters() {
  const f = DIG.f;
  return f.styles.length + (DIG.src === "local" ? (f.nostyles || []).length + (f.source ? 1 : 0) : 0) + (DIG.src === "local" && f.status !== "all" ? 1 : 0) + (f.year_from || f.year_to ? 1 : 0) + (f.country ? 1 : 0);
}
async function openFilters() {
  if (!DIG.facets && DIG.src === "local") { try { DIG.facets = await api("/api/local_facets?status=all&style_mode=any"); } catch { DIG.facets = { styles: [] }; } }
  if (DIG.src === "local") { try { DIG.sources = await api("/api/sources"); } catch { DIG.sources = DIG.sources || []; } }
  const f = Object.assign({}, DIG.f, { styles: [...DIG.f.styles], nostyles: [...(DIG.f.nostyles || [])] });
  const statuses = [["all", "Everything"], ["liked", "Liked"], ["unplayed", "Not played"], ["played", "Played"]];
  const orders = [["shuffle", "Shuffle"], ["added", "Newest added"], ["year", "Year"]];
  const styleNames = DIG.src === "local" ? (DIG.facets.styles || []).map(s => [s.name, s.n])
    : ["House", "Deep House", "Progressive House", "Techno", "Tech House", "Trance", "Progressive Trance", "Disco", "Italo-Disco", "Electro", "Breakbeat", "Garage House", "Acid House", "Ambient", "Downtempo", "Euro House", "Hard Trance", "Minimal", "Balearic", "Boogie"].map(n => [n, null]);
  const draw = () => {
    const q = ($("#sf-q") && $("#sf-q").value || "").toLowerCase();
    $("#sf-styles").innerHTML = styleNames.filter(([n]) => !q || n.toLowerCase().includes(q) || f.styles.includes(n) || f.nostyles.includes(n)).slice(0, 80)
      .map(([n, c]) => `<button class="opt${f.styles.includes(n) ? " on" : f.nostyles.includes(n) ? " neg" : ""}" data-style="${esc(n)}">${esc(n)}${c ? `<small>${c.toLocaleString()}</small>` : ""}</button>`).join("");
  };
  sheet(`<h2>Filters</h2>
    ${DIG.src === "local" ? `<h3>Show</h3><div class="opts">${statuses.map(([v, t]) => `<button class="opt${f.status === v ? " on" : ""}" data-status="${v}">${t}</button>`).join("")}</div>
      <h3>Order</h3><div class="opts">${orders.map(([v, t]) => `<button class="opt${f.order === v ? " on" : ""}" data-order="${v}">${t}</button>`).join("")}</div>` : ""}
    ${DIG.src === "bc" ? `<h3>Order</h3><div class="opts">${[["top", "Best selling"], ["new", "New"], ["rec", "Recommended"]].map(([v, t]) => `<button class="opt${f.bc_sort === v ? " on" : ""}" data-bcsort="${v}">${t}</button>`).join("")}</div>` : ""}
    ${DIG.src === "local" && (DIG.sources || []).length ? `<h3>Source</h3><div class="opts">${[{ id: "", name: "Everything" }, ...DIG.sources].map(x => `<button class="opt${String(f.source || "") === String(x.id) ? " on" : ""}" data-source="${esc(x.id)}">${esc(x.name)}</button>`).join("")}</div>` : ""}
    <h3>${DIG.src === "bc" ? "Tags" : "Styles"}</h3>${DIG.src === "local" ? `<p class="hint">Tap once to keep only that style, again to leave it out, a third time to clear it.</p>` : ""}
    <div class="field"><input type="text" id="sf-q" placeholder="Find a style" autocomplete="off"></div>
    <div class="opts stylelist" id="sf-styles" style="margin-top:10px"></div>
    ${DIG.src !== "bc" && DIG.src !== "ia" ? `<h3>Years</h3><div class="field"><input type="number" inputmode="numeric" id="sf-yf" placeholder="From" value="${esc(f.year_from)}"><input type="number" inputmode="numeric" id="sf-yt" placeholder="To" value="${esc(f.year_to)}"></div>
      <h3>Country</h3><div class="field"><input type="text" id="sf-c" placeholder="e.g. UK, Germany, Italy" value="${esc(f.country)}" autocomplete="off"></div>` : ""}
    <div class="sheet-foot"><button class="secondary" id="sf-clear">Clear</button><button class="primary" id="sf-go">Show records</button></div>`, b => {
    draw();
    $("#sf-q").addEventListener("input", draw);
    b.onclick = e => {
      const t = e.target.closest("button"); if (!t) return;
      if (t.dataset.style) {
        const n = t.dataset.style;
        if (f.styles.includes(n)) { f.styles = f.styles.filter(x => x !== n); if (DIG.src === "local") f.nostyles.push(n); }
        else if (f.nostyles.includes(n)) f.nostyles = f.nostyles.filter(x => x !== n);
        else f.styles.push(n);
        draw(); return;
      }
      if (t.dataset.source != null) { f.source = t.dataset.source; b.querySelectorAll("[data-source]").forEach(x => x.classList.toggle("on", x === t)); return; }
      if (t.dataset.status) { f.status = t.dataset.status; b.querySelectorAll("[data-status]").forEach(x => x.classList.toggle("on", x === t)); return; }
      if (t.dataset.order) { f.order = t.dataset.order; b.querySelectorAll("[data-order]").forEach(x => x.classList.toggle("on", x === t)); return; }
      if (t.dataset.bcsort) { f.bc_sort = t.dataset.bcsort; b.querySelectorAll("[data-bcsort]").forEach(x => x.classList.toggle("on", x === t)); return; }
      if (t.id === "sf-clear") { Object.assign(f, { styles: [], nostyles: [], source: "", status: "all", year_from: "", year_to: "", country: "" }); b.querySelectorAll("input").forEach(i => i.value = ""); b.querySelectorAll("[data-status]").forEach(x => x.classList.toggle("on", x.dataset.status === "all")); draw(); return; }
      if (t.id === "sf-go") {
        if ($("#sf-yf")) { f.year_from = $("#sf-yf").value.trim(); f.year_to = $("#sf-yt").value.trim(); f.country = $("#sf-c").value.trim(); }
        DIG.f = Object.assign(DIG.f, f); store.set("f", DIG.f); closeSheet(); paintSrc(); loadDig(true);
      }
    };
  });
}
$("#open-filters").onclick = openFilters;

// ================================================================ Likes
const LIKES = { items: null, stale: true };
async function loadLikes() {
  if (LIKES.stale || !LIKES.items) {
    $("#likes-count").textContent = "Loading…";
    try { LIKES.items = await api("/api/likes"); LIKES.stale = false; } catch (e) { $("#likes-list").innerHTML = `<li class="empty">${esc(e.message)}</li>`; return; }
  }
  paintLikes();
}
function likesShown() {
  const q = $("#lq").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  let xs = LIKES.items || [];
  if ($("#likes-files").checked) xs = xs.filter(x => x.file);
  if (q.length) xs = xs.filter(x => { const t = `${x.artist} ${x.title} ${x.release} ${x.label}`.toLowerCase(); return q.every(w => t.includes(w)); });
  return xs;
}
function paintLikes() {
  const xs = likesShown();
  $("#likes-count").textContent = `${xs.length.toLocaleString()} track${xs.length === 1 ? "" : "s"}${$("#likes-files").checked ? " downloaded" : ""}`;
  $("#likes-list").innerHTML = xs.slice(0, 400).map((x, i) => `<li><div class="row${isPlaying(x.album_id, x.video_id) ? " playing" : ""}" data-i="${i}">
      <img class="cov" loading="lazy" src="${esc(x.cover || "")}" alt="" onerror="this.style.visibility='hidden'">
      <span class="txt"><span class="t">${esc(x.title || "Untitled")}</span><span class="s">${esc(x.artist)}${x.release ? " · " + esc(x.release) : ""}</span></span>
      <span class="meta">${x.file ? icon("check") : ""}</span></div></li>`).join("")
    + (xs.length > 400 ? `<li class="more">Showing 400 of ${xs.length.toLocaleString()} - search to narrow it</li>` : "")
    || `<li class="empty">${(LIKES.items || []).length ? "No likes match." : "Tracks you like show up here."}</li>`;
}
const likeEntry = x => ({ aid: x.album_id, vid: x.video_id, title: x.title, artist: x.artist, cover: x.cover });
$("#likes-list").onclick = e => { const r = e.target.closest("[data-i]"); if (r) playList(likesShown().map(likeEntry), +r.dataset.i); };
$("#likes-play").onclick = () => { const xs = likesShown(); if (xs.length) playList(xs.map(likeEntry), 0); };
$("#likes-shuffle").onclick = () => { const xs = likesShown().map(likeEntry); for (let i = xs.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [xs[i], xs[j]] = [xs[j], xs[i]]; } if (xs.length) playList(xs, 0); };
$("#lq").addEventListener("input", paintLikes);
$("#likes-files").checked = store.get("likesFiles", false);
$("#likes-files").onchange = () => { store.set("likesFiles", $("#likes-files").checked); paintLikes(); };

// ================================================================ player
// One queue of tracks. A track is {rel, v} when its record is loaded, or {aid, vid, title, artist, cover} until it plays.
const PL = { q: [], i: -1, kind: null, playing: false, yt: null, ytReady: false, pendingYT: null, shuffle: store.get("shuffle", false), skim: store.get("skim", false),
  prefer: {}, loggedPlay: false, skimT: null, failN: 0 };
const au = $("#au");
function cur() { return PL.q[PL.i]; }
function isPlaying(aid, vid) { if (PL.mac) return !!MAC.s.album_id && MAC.s.album_id == aid && MAC.s.video_id == vid; const c = cur(); return !!c && (c.rel ? c.rel.id : c.aid) == aid && (c.v ? c.v.id : c.vid) == vid; }
function playList(list, i, more) {
  PL.more = PL.mac ? null : more || null;
  if (PL.mac) {
    const t = list[i]; if (!t) return;
    if (t.web) { api("/api/web/album", t.web).then(j => macCmd("track", { album_id: j.id, video_id: "" })).catch(e => toast(e.message)); return; }
    if (t.rec) return macCmd("track", { album_id: t.rec, video_id: "" });
    macCmd("track", { album_id: t.rel ? t.rel.id : t.aid, video_id: t.v ? t.v.id : t.vid }); return;
  }
  PL.q = list.slice(); PL.i = -1;
  if (PL.shuffle) { const first = PL.q.splice(i, 1)[0]; for (let k = PL.q.length - 1; k > 0; k--) { const j = Math.floor(Math.random() * (k + 1)); [PL.q[k], PL.q[j]] = [PL.q[j], PL.q[k]]; } PL.q.unshift(first); i = 0; }
  playAt(i);
}
function queueNext(t) { if (PL.i < 0) return playList([t], 0); PL.q.splice(PL.i + 1, 0, t); paintQueue(); }
async function playAt(i) {
  if (i < 0 || i >= PL.q.length) { stop(); return; }
  PL.i = i; PL.loggedPlay = false; clearTimeout(PL.skimT);
  let t = PL.q[i];
  if (t.web) {                                      // a DJ web record: made into a Digger record, matched on YouTube
    try { const j = await api("/api/web/album", t.web); t = PL.q[i] = { aid: j.id, vid: null, title: t.web.title, artist: t.web.artist }; }
    catch { if (PL.i === i) next(true); return; }
    if (PL.i !== i) return;
  }
  if (t.rec) {                                      // a whole record: its playable tracks take its place in the list
    let tr = [];
    try { const rel = await release(t.rec, false); tr = (rel.videos || []).filter(v => v.file || v.stream || v.bc_yt || !v.dead || v.alt).map(v => ({ rel, v })); } catch {}
    if (PL.i !== i) return;
    if (!tr.length) { PL.q.splice(i, 1); if (PL.more && PL.q.length - i < 3) await PL.more(); return i < PL.q.length ? playAt(i) : stop(); }
    PL.q.splice(i, 1, ...tr); t = PL.q[i];
  }
  if (PL.more && PL.q.length - i < 6) PL.more();     // "more like this": keep the list topped up
  if (!t.rel) {                                     // a like: load its record to know how it can play
    try {
      const rel = await release(t.aid, false);
      const v = t.vid ? (rel.videos || []).find(x => x.id === t.vid) : (rel.videos || [])[0];
      if (!v) throw new Error("gone");
      t = PL.q[i] = { rel, v };
    } catch { if (PL.i === i) next(true); return; }
    if (PL.i !== i) return;
  }
  const { rel, v } = t;
  const pref = PL.prefer[v.id] || (v.file ? "file" : null);
  if (v.file && pref === "file") startAudio(`/media/${encodeURIComponent(rel.id)}/${encodeURIComponent(v.id)}`, "file");
  else if (v.stream) startAudio(v.stream, "stream");
  else if (v.bc_yt && !v.alt && !v.alt_searched) {      // Bandcamp track: find it on YouTube, then play
    v.alt_searched = true;
    $("#p-src").textContent = "Finding on YouTube…";
    const c0 = cur();
    const ask = () => api("/api/alt_video", { album_id: c0.rel.id, video_id: v.id, exclude: [] });
    ask().then(j => j.alt || !j.retry ? j : new Promise(r => setTimeout(r, 2500)).then(ask)).then(j => { if (j.alt) { v.alt = j.alt; v.dead = 0; } })
      .catch(() => {}).then(() => { if (cur() === c0) playAt(PL.i); });
    return;
  }
  else if (v.dead && !v.alt) { PL.failN++; return PL.failN > 8 ? stop("Nothing in this list will play") : next(true); }
  else startYT(v.alt || v.id);
  paintPlayer(); paintQueue(); markPlaying();
  mediaSession();
}
function startAudio(src, kind) {
  if (PL.yt && PL.ytReady) try { PL.yt.stopVideo(); } catch {}
  PL.kind = kind; document.body.classList.add("yt-hidden");
  au.src = src; au.play().catch(() => {});
}
function startYT(id) {
  au.pause(); au.removeAttribute("src");
  PL.kind = "yt"; document.body.classList.toggle("yt-hidden", $("#player").hidden);
  if (!PL.ytReady) { PL.pendingYT = id; loadYTApi(); return; }
  PL.yt.loadVideoById(id);
}
function stop(msg) { au.pause(); if (PL.yt && PL.ytReady) try { PL.yt.stopVideo(); } catch {} PL.playing = false; paintPlayer(); if (msg) toast(msg, 3000); }
function next(auto) { if (PL.mac) return macCmd("next"); if (PL.i + 1 < PL.q.length) playAt(PL.i + 1); else { PL.playing = false; paintPlayer(); if (!auto) toast("End of the list", 1200); } }
function prev() { if (PL.mac) return macCmd("prev"); if (time() > 4 || PL.i <= 0) seek(0); else playAt(PL.i - 1); }
function time() { return PL.kind === "yt" ? (PL.yt && PL.ytReady && PL.yt.getCurrentTime ? PL.yt.getCurrentTime() : 0) : au.currentTime; }
function dur() { return PL.kind === "yt" ? (PL.yt && PL.ytReady && PL.yt.getDuration ? PL.yt.getDuration() : 0) : (au.duration || 0); }
function seek(s) { if (PL.kind === "yt") { if (PL.yt && PL.ytReady) PL.yt.seekTo(s, true); } else au.currentTime = s; }
function togglePlay() {
  if (PL.mac) { MAC.s.playing = !MAC.s.playing; paintPlayer(); return macCmd("toggle"); }
  if (PL.i < 0) return;
  if (PL.kind === "yt") { if (!PL.ytReady) return; PL.playing ? PL.yt.pauseVideo() : PL.yt.playVideo(); }
  else PL.playing ? au.pause() : au.play().catch(() => {});
}
function onStarted() {
  PL.playing = true; PL.failN = 0; paintPlayer();
  const c = cur();
  if (PL.skim && !PL.skimDone) {                    // skim: from a third of the way in, 40 seconds, then on
    PL.skimDone = true;
    const d = dur(); if (d > 90) seek(d * 0.33);
    clearTimeout(PL.skimT); PL.skimT = setTimeout(() => next(true), 40000);
  }
  if (c && c.rel && !PL.loggedPlay) { PL.loggedPlay = true; setTimeout(() => { if (cur() === c && PL.playing) api("/api/interact", { type: "played", album_id: c.rel.id, video_id: c.v.id }).catch(() => {}); }, 10000); }
}
au.addEventListener("playing", onStarted);
au.addEventListener("pause", () => { PL.playing = false; paintPlayer(); });
au.addEventListener("ended", () => next(true));
au.addEventListener("error", () => { if (!au.getAttribute("src")) return; const c = cur(); if (c && c.v && PL.kind === "stream" && !c.v.dead) { startYT(c.v.alt || c.v.id); return; } next(true); });
au.addEventListener("loadstart", () => { PL.skimDone = false; });
// YouTube, only when a track needs it
function loadYTApi() {
  if (window.YT && YT.Player) return window.onYouTubeIframeAPIReady();
  if ($("#yt-api")) return;
  const s = document.createElement("script"); s.id = "yt-api"; s.src = "https://www.youtube.com/iframe_api"; document.head.appendChild(s);
}
window.onYouTubeIframeAPIReady = () => {
  if (PL.yt) return;
  PL.yt = new YT.Player("yt", { width: "100%", height: "100%", playerVars: { autoplay: 1, playsinline: 1, rel: 0, modestbranding: 1, iv_load_policy: 3, origin: location.origin },
    events: {
      onReady: () => { PL.ytReady = true; if (PL.pendingYT) { PL.yt.loadVideoById(PL.pendingYT); PL.pendingYT = null; } },
      onStateChange: e => {
        if (PL.kind !== "yt") return;
        if (e.data === YT.PlayerState.PLAYING) { PL.skimDone = PL.skimDone && PL.lastYT === PL.yt.getVideoData().video_id; PL.lastYT = PL.yt.getVideoData().video_id; onStarted(); }
        else if (e.data === YT.PlayerState.PAUSED) { PL.playing = false; paintPlayer(); }
        else if (e.data === YT.PlayerState.ENDED) { PL.playing = false; next(true); }
      },
      onError: () => {
        const c = cur(); if (!c || PL.kind !== "yt") return;
        if (c.v) { c.v.dead = 1; api("/api/interact", { type: "dead", album_id: c.rel.id, video_id: c.v.id, reason: "wouldn't play on the phone" }).catch(() => {}); }
        PL.failN++; if (PL.failN > 8) return stop("These won't play");
        next(true);
      },
    } });
};
function paintPlayer() {
  if (PL.mac) return paintMac();
  const c = cur();
  document.body.classList.toggle("has-mini", !!c);
  $("#mini").hidden = !c;
  if (!c) return;
  const v = c.v || {}, rel = c.rel || {};
  const title = c.v ? trackName(v) : c.title, artist = c.rel ? (v.artist || rel.artist) : c.artist, cover = c.rel ? rel.cover : c.cover;
  $("#mini-cover").src = cover || ""; $("#p-cover").src = cover || "";
  $("#mini-title").textContent = title || ""; $("#mini-artist").textContent = artist || "";
  $("#p-title").textContent = title || ""; $("#p-artist").textContent = [artist, rel.title].filter(Boolean).join(" · ");
  const play = PL.playing ? "pause" : "play";
  $("#mini-play").innerHTML = icon(play); $("#p-play").innerHTML = icon(play);
  $("#mini-play").setAttribute("aria-label", PL.playing ? "Pause" : "Play"); $("#p-play").setAttribute("aria-label", PL.playing ? "Pause" : "Play");
  for (const b of [$("#mini-like"), $("#p-like")]) { b.classList.toggle("liked", !!v.liked); b.setAttribute("aria-label", v.liked ? "Unlike" : "Like"); }
  $("#p-shuffle").classList.toggle("on", PL.shuffle); $("#p-skim").classList.toggle("on", PL.skim);
  $("#p-src").textContent = { file: "Your download", stream: /^ia:/.test(v.id || "") ? "Internet Archive" : "Bandcamp stream", yt: "YouTube" }[PL.kind] || "";
  $("#ytwrap").hidden = PL.kind !== "yt";
  $("#p-cover").hidden = PL.kind === "yt";
  // the tools that belong to this track
  const tools = [];
  if (v.file && (v.stream || !v.dead || v.alt)) tools.push(`<button data-t="src">${icon(PL.kind === "file" ? "yt" : "file")}${PL.kind === "file" ? "Play the original" : "Play your file"}</button>`);
  if (!v.file && c.rel && !(v.job && ["queued", "waiting", "searching", "downloading", "verifying"].includes(v.job.status))) tools.push(`<button data-t="grab">${icon("down")}Download</button>`);
  if (v.job && !v.file && ["queued", "waiting", "searching", "downloading", "verifying"].includes(v.job.status)) tools.push(`<button disabled>${icon("down")}${v.job.status === "downloading" && v.job.progress ? Math.round(v.job.progress) + "%" : "In Downloads"}</button>`);
  if (v.file) tools.push(`<button class="danger" data-t="del">${icon("trash")}Delete file</button>`);
  if (c.rel) tools.push(`<button data-t="rel">${icon("dig")}The record</button>`);
  if (c.rel && !/^(bc|ia):/.test(String(c.rel.id))) tools.push(`<button data-t="sim">${icon("dig")}More like this</button>`);
  $("#p-tools").innerHTML = tools.join("");
}
function paintQueue() {
  if (PL.mac) return paintMacQueue();
  document.querySelector("#player .upnext").textContent = "Up next";
  const up = PL.q.slice(PL.i + 1, PL.i + 31);
  $("#p-queue").innerHTML = up.map((t, k) => {
    const title = t.v ? trackName(t.v) : t.title, artist = t.rel ? (t.v.artist || t.rel.artist) : t.artist, cover = t.rel ? t.rel.cover : t.cover;
    return `<li><div class="row" data-qi="${PL.i + 1 + k}"><img class="cov" loading="lazy" src="${esc(cover || "")}" alt="" onerror="this.style.visibility='hidden'"><span class="txt"><span class="t">${esc(title)}</span><span class="s">${esc(artist)}</span></span></div></li>`;
  }).join("") || `<li class="more">Nothing after this one</li>`;
}
function markPlaying() { if (UI.tab === "likes" && !UI.pages.length) paintLikes(); if (UI.pages.length) document.querySelectorAll("#page .trk").forEach(t => t.classList.remove("playing")); }
setInterval(() => {
  if (PL.mac) return macProgress();
  if (PL.i < 0) return;
  const t = time(), d = dur();
  $("#mini-prog").style.width = d ? (t / d * 100) + "%" : "0";
  if (!$("#player").hidden && !PL.dragging) { $("#p-seek").value = d ? Math.round(t / d * 1000) : 0; $("#p-t").textContent = mmss(t); $("#p-d").textContent = d ? "-" + mmss(d - t) : ""; }
}, 500);
$("#p-seek").addEventListener("input", () => { PL.dragging = true; const d = PL.mac ? MAC.s.d || 0 : dur(); $("#p-t").textContent = mmss($("#p-seek").value / 1000 * d); });
$("#p-seek").addEventListener("change", () => { PL.dragging = false; if (PL.mac) { const t = $("#p-seek").value / 1000 * (MAC.s.d || 0); MAC.s.t = t; MAC.got = Date.now(); return macCmd("seek", { t }); } seek($("#p-seek").value / 1000 * dur()); });
$("#mini-play").onclick = togglePlay; $("#p-play").onclick = togglePlay;
$("#mini-next").onclick = () => next(); $("#p-next").onclick = () => next(); $("#p-prev").onclick = prev;
$("#mini-like").onclick = () => { if (PL.mac) { MAC.s.liked = !MAC.s.liked; paintPlayer(); return macCmd("like"); } const c = cur(); if (c && c.rel) toggleLike(c.rel, c.v); };
$("#p-like").onclick = $("#mini-like").onclick;
$("#p-shuffle").onclick = () => {
  PL.shuffle = !PL.shuffle; store.set("shuffle", PL.shuffle);
  if (PL.shuffle && PL.i >= 0) { const rest = PL.q.splice(PL.i + 1); for (let k = rest.length - 1; k > 0; k--) { const j = Math.floor(Math.random() * (k + 1)); [rest[k], rest[j]] = [rest[j], rest[k]]; } PL.q.push(...rest); paintQueue(); }
  paintPlayer(); toast(PL.shuffle ? "Shuffle on" : "Shuffle off", 1000);
};
$("#p-skim").onclick = () => { PL.skim = !PL.skim; store.set("skim", PL.skim); if (!PL.skim) clearTimeout(PL.skimT); paintPlayer(); toast(PL.skim ? "Skim: 40 seconds of each track" : "Skim off", 1500); };
function openPlayer() { if (PL.mac) { $("#player").hidden = false; document.body.classList.add("yt-hidden"); paintPlayer(); paintQueue(); return; } $("#player").hidden = false; document.body.classList.remove("yt-hidden"); if (PL.kind !== "yt") document.body.classList.add("yt-hidden"); paintPlayer(); paintQueue(); }
function closePlayer() { $("#player").hidden = true; if (PL.kind === "yt") document.body.classList.add("yt-hidden"); }
$("#mini-open").onclick = openPlayer;
$("#p-close").onclick = closePlayer;
$("#p-rel").onclick = () => { if (PL.mac) { if (MAC.s.album_id) { closePlayer(); openRelease(MAC.s.album_id, "On the Mac"); } return; } const c = cur(); if (c && c.rel) { closePlayer(); openRelease(c.rel.id, "Now playing"); } };
let pY = null;
$("#player").addEventListener("touchstart", e => { pY = $("#player").scrollTop <= 0 && !e.target.closest("input") ? e.touches[0].clientY : null; }, { passive: true });
$("#player").addEventListener("touchend", e => { if (pY != null && e.changedTouches[0].clientY - pY > 110) closePlayer(); pY = null; });
$("#p-queue").onclick = e => { if (PL.mac) { const m = e.target.closest("[data-mv]"); if (m) macCmd("track", { album_id: MAC.s.album_id, video_id: m.dataset.mv }); return; } const r = e.target.closest("[data-qi]"); if (r) playAt(+r.dataset.qi); };
$("#p-tools").onclick = e => {
  const b = e.target.closest("[data-t]"); if (!b) return;
  if (PL.mac) {
    if (b.dataset.t === "rel") $("#p-rel").onclick();
    else if (b.dataset.t === "sim") { if (MAC.s.album_id) { closePlayer(); openSimilarList({ id: MAC.s.album_id, title: MAC.s.release, artist: MAC.s.artist }); } }
    else macCmd(b.dataset.t);
    return;
  }
  const c = cur(); if (!c || !c.rel) return;
  const t = b.dataset.t, pos = time();
  if (t === "src") { PL.prefer[c.v.id] = PL.kind === "file" ? "yt" : "file"; playAt(PL.i).then(() => setTimeout(() => seek(pos), 900)); }
  if (t === "grab") grab(c.rel, c.v).then(paintPlayer);
  if (t === "del") { if (!armed(b, "Tap again to delete")) return; deleteFile(c.rel, c.v); }
  if (t === "rel") { closePlayer(); openRelease(c.rel.id, "Now playing"); }
  if (t === "sim") { closePlayer(); openSimilarList(c.rel); }
};
function mediaSession() {
  if (!("mediaSession" in navigator)) return;
  const c = cur(); if (!c || !c.rel) return;
  navigator.mediaSession.metadata = new MediaMetadata({ title: trackName(c.v), artist: c.v.artist || c.rel.artist, album: c.rel.title, artwork: c.rel.cover ? [{ src: c.rel.cover, sizes: "600x600" }] : [] });
  navigator.mediaSession.setActionHandler("nexttrack", () => next());
  navigator.mediaSession.setActionHandler("previoustrack", prev);
  navigator.mediaSession.setActionHandler("play", togglePlay);
  navigator.mediaSession.setActionHandler("pause", togglePlay);
}

// ================================================================ remote: play on the Mac
// "Playing on: Mac" turns the phone into a remote for Digger open on the Mac: taps on tracks play them there,
// and the player shows and controls what the Mac is playing.
const MAC = { s: {}, got: 0, on: false, timer: null };
PL.mac = store.get("mac", false);
async function macCmd(cmd, extra) {
  try {
    const j = await api("/api/remote_cmd", Object.assign({ cmd }, extra || {}));
    if (j.ok === false) return toast(j.error || "The Mac didn't answer", 4000);
    if (cmd === "track") toast("Playing on the Mac", 1200);
    setTimeout(macPoll, 700); setTimeout(macPoll, 1800);
  } catch (e) { toast(e.message, 3000); }
}
async function macPoll() {
  if (!PL.mac || document.hidden) return;
  try {
    const j = await api("/api/remote_now");
    MAC.on = j.mac; MAC.s = j.state || {}; MAC.got = Date.now();
    if (MAC.s.playing && MAC.s.t != null) MAC.s.t += Math.min(j.age || 0, 6);   // the Mac said this a moment ago
  } catch { MAC.on = false; }
  paintPlayer(); if (!$("#player").hidden) paintQueue();
}
function setWhere(mac) {
  PL.mac = mac; store.set("mac", mac);
  document.body.classList.toggle("mac", mac);
  $("#where-t").textContent = mac ? "Mac" : "Phone";
  clearInterval(MAC.timer);
  if (mac) { if (PL.playing) stop(); MAC.timer = setInterval(macPoll, 2500); macPoll(); }
  else { MAC.s = {}; paintPlayer(); paintQueue(); }
}
$("#where").onclick = () => { setWhere(!PL.mac); toast(PL.mac ? "Playing on the Mac: your phone is the remote" : "Playing on this phone", 2000); };
document.addEventListener("visibilitychange", () => { if (!document.hidden) macPoll(); });
function paintMac() {
  const s = MAC.s, has = !!s.album_id;
  document.body.classList.toggle("has-mini", has);
  $("#mini").hidden = !has;
  if (!has) { if (MAC.on === false && PL.mac) $("#where-t").textContent = "Mac (closed)"; return; }
  $("#where-t").textContent = "Mac";
  $("#mini-cover").src = s.cover || ""; $("#p-cover").src = s.cover || ""; $("#p-cover").hidden = false; $("#ytwrap").hidden = true;
  $("#mini-title").textContent = s.title; $("#mini-artist").textContent = s.artist;
  $("#p-title").textContent = s.title; $("#p-artist").textContent = [s.artist, s.release].filter(Boolean).join(" · ");
  const play = s.playing ? "pause" : "play";
  $("#mini-play").innerHTML = icon(play); $("#p-play").innerHTML = icon(play);
  for (const b of [$("#mini-like"), $("#p-like")]) { b.classList.toggle("liked", !!s.liked); b.setAttribute("aria-label", s.liked ? "Unlike" : "Like"); }
  $("#p-src").textContent = "On the Mac" + (s.file ? " · your download" : "");
  $("#p-tools").innerHTML = `<button data-t="prevrec">${icon("prev")}Last record</button><button data-t="nextrec">Next record${icon("next")}</button><button data-t="rel">${icon("dig")}The record</button><button data-t="sim">${icon("dig")}More like this</button>`;
}
function paintMacQueue() {
  const s = MAC.s;
  $("#p-queue").innerHTML = (s.tracks || []).map(t => `<li><div class="row${t.ok ? "" : " off"}${t.id === s.video_id ? " now" : ""}" data-mv="${esc(t.id)}"><span class="txt"><span class="t">${esc((t.pos ? t.pos + "  " : "") + (t.title || "Untitled"))}</span></span>${t.liked ? icon("heart") : ""}</div></li>`).join("") || `<li class="more">Nothing playing on the Mac</li>`;
  document.querySelector("#player .upnext").textContent = s.tracks ? "On this record" : "Up next";
}
function macProgress() {
  const s = MAC.s; if (!s.album_id) return;
  const t = Math.min(s.d || 0, (s.t || 0) + (s.playing ? (Date.now() - MAC.got) / 1000 : 0)), d = s.d || 0;
  $("#mini-prog").style.width = d ? (t / d * 100) + "%" : "0";
  if (!$("#player").hidden && !PL.dragging) { $("#p-seek").value = d ? Math.round(t / d * 1000) : 0; $("#p-t").textContent = mmss(t); $("#p-d").textContent = d ? "-" + mmss(d - t) : ""; }
}
if (PL.mac) setWhere(true);

// ================================================================ settings
// The handful of settings you'd change away from the Mac: Soulseek, sharing, when to download, updates, restart.
function openSettings() {
  openPage("Settings", async body => {
    body.innerHTML = '<p class="empty">Loading…</p>';
    let d, q, u;
    try { [d, q] = await Promise.all([api("/api/dlsettings"), api("/api/queue")]); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    const st = d.settings, sh = q.share || {};
    const on = q.slsk_up && !q.slsk_off && !q.app_open;
    const folders = [d.root, ...String(st.share_extra || "").split("\n").map(x => x.trim()).filter(Boolean)].filter(Boolean);
    const sw = (k, v) => `<label class="sw"><input type="checkbox" data-set="${k}" ${v ? "checked" : ""}><i></i></label>`;
    body.innerHTML = `<div class="set">
      <h3>Soulseek</h3>
      <div class="line"><span class="lbl">${q.slsk_off ? "Disconnected" : q.app_open ? "The Soulseek app has the login" : on ? "Connected" : "Connecting…"}<small>${esc((q.slsk && q.slsk.text) || "")}</small></span>
        <button class="pill2" data-act="conn">${q.slsk_off ? "Connect" : "Disconnect"}</button></div>
      <div class="line"><span class="lbl">Share my music<small>${sh.files ? `${sh.files.toLocaleString()} files in ${(sh.folders || 0).toLocaleString()} folders` : "Nothing shared right now"}${sh.fallback ? " · only while Digger's open" : ""}</small></span>${sw("share", st.share)}</div>
      <div class="folders">${folders.map(esc).join("<br>") || "No folders"}<br><span style="color:var(--t3)">Change the folders on the Mac (Soulseek page).</span></div>
      <h3>Friends</h3>
      <p class="hint" style="margin:0 0 6px">People you add go to the front of your upload queue, with their own slots.</p>
      <div class="line"><input id="fr-in" type="text" placeholder="Soulseek username" autocomplete="off" autocapitalize="off" spellcheck="false" style="flex:1;min-width:0;background:var(--s2);border:0;border-radius:8px;padding:10px"><button class="pill2" data-act="fradd">Add</button></div>
      <div class="seeds" id="fr-list"></div>
      <h3>Downloads</h3>
      <div class="line"><span class="lbl">Download when I like a track<small>After a delay, so an accidental like can be undone</small></span>${sw("auto_on_like", st.auto_on_like)}</div>
      <div class="line"><span class="lbl">Wait before downloading a like</span><input type="number" min="0" max="1440" inputmode="numeric" data-num="like_delay_min" value="${esc(st.like_delay_min)}"> min</div>
      <div class="line"><span class="lbl">Keep looking for tracks not found<small>Search again later</small></span>${sw("keep_looking", st.keep_looking)}</div>
      <div class="line"><span class="lbl">Search again every</span><input type="number" min="1" max="720" inputmode="numeric" data-num="retry_hours" value="${esc(st.retry_hours)}"> h</div>
      <div class="line"><span class="lbl">Downloads<small>${q.paused ? "Paused" : "Running"}</small></span><button class="pill2" data-act="pause">${q.paused ? "Resume" : "Pause"}</button></div>
      <h3>Digger</h3>
      <div class="line"><span class="lbl" id="s-ver">Version…<small></small></span><button class="pill2" data-act="upd">Check for updates</button></div>
      <div class="line"><span class="lbl">Restart Digger on the Mac<small>Back in about 10 seconds. Soulseek stays logged in.</small></span><button class="pill2 danger" data-act="restart">Restart</button></div>
    </div>`;
    const paintFr = list => { body.querySelector("#fr-list").innerHTML = list.map(u => `<span class="seed">${esc(u)}<button data-unfriend="${esc(u)}" aria-label="Remove ${esc(u)}">${icon("close")}</button></span>`).join("") || `<span class="hint">No friends yet. You can also add someone from a message.</span>`; };
    api("/api/friends").then(x => paintFr(x.friends)).catch(() => {});
    const ver = (i, note) => { $("#s-ver").innerHTML = `Version ${esc(i.current)}<small>${esc(note || (i.newer ? `${i.latest} is out` : "Up to date"))}</small>`; };
    api("/api/update").then(i => { u = i; ver(i); if (i.newer) body.querySelector('[data-act="upd"]').textContent = "Install " + i.latest; }).catch(() => {});
    const save = async patch => { try { await api("/api/dlsettings", patch); toast("Saved", 900); } catch (e) { toast(e.message, 3000); } };
    body.onchange = e => {
      const c = e.target.closest("[data-set]"); if (c) return save({ [c.dataset.set]: c.checked });
      const n = e.target.closest("[data-num]"); if (n && n.value !== "") return save({ [n.dataset.num]: Math.max(0, +n.value) });
    };
    body.onclick = async e => {
      const uf = e.target.closest("[data-unfriend]");
      if (uf) { const r = await api("/api/friends", { user: uf.dataset.unfriend, on: false }).catch(() => null); if (r && r.friends) paintFr(r.friends); return; }
      const b = e.target.closest("[data-act]"); if (!b) return;
      const a = b.dataset.act;
      if (a === "fradd") {
        const inp = body.querySelector("#fr-in"), u = inp.value.trim(); if (!u) return;
        const r = await api("/api/friends", { user: u, on: true }).catch(err => ({ error: err.message }));
        if (r.error) return toast(r.error, 3000);
        inp.value = ""; paintFr(r.friends); return toast(`${u} added`, 1200);
      }
      if (a === "conn") { b.disabled = true; await api("/api/slsk_connect", { on: !!q.slsk_off }).catch(err => toast(err.message)); setTimeout(refreshPage, 1500); }
      if (a === "pause") { await api("/api/queue_pause", { paused: !q.paused }).catch(() => {}); refreshPage(); }
      if (a === "restart") {
        if (!armed(b, "Tap again to restart")) return;
        await api("/api/restart", {}).catch(() => {});
        toast("Restarting Digger on the Mac…", 4000); setTimeout(() => location.reload(), 12000);
      }
      if (a === "upd") {
        if (u && u.newer) {
          if (!armed(b, "Tap again to install")) return;
          b.disabled = true; b.textContent = "Installing…";
          const r = await api("/api/update", {}).catch(err => ({ error: err.message }));
          if (r.error) { b.disabled = false; b.textContent = "Install " + u.latest; return toast(r.error, 4000); }
          toast(`Updated to ${r.version}. Digger is restarting…`, 5000); setTimeout(() => location.reload(), 12000);
        } else {
          b.textContent = "Checking…";
          try { u = await api("/api/update?force=1"); ver(u, u.error); b.textContent = u.newer ? "Install " + u.latest : "Check for updates"; } catch { b.textContent = "Check for updates"; }
        }
      }
    };
  });
}

// ================================================================ DJ web
// Seeds (DJs you trust) -> a run reads their sets -> ranked DJs and records. From any record: who else plays it;
// from any DJ: what they play. Each step is a page, so Back walks the trail.
const WEB = { seeds: store.get("wseeds", []), runs: [], blocked: [], tab: "records" };
const wsave = () => store.set("wseeds", WEB.seeds);
function webSeeds() {
  $("#w-seeds").innerHTML = WEB.seeds.map(n => `<span class="seed">${esc(n)}<button data-unseed="${esc(n)}" aria-label="Remove ${esc(n)}">${icon("close")}</button></span>`).join("");
  $("#w-run").disabled = !WEB.seeds.length;
}
function addSeed(n, quiet) {
  n = String(n || "").trim(); if (!n) return;
  if (!WEB.seeds.some(x => x.toLowerCase() === n.toLowerCase())) { WEB.seeds.push(n); wsave(); webSeeds(); }
  if (!quiet) toast(`${n} added to the next run`, 1500);
}
let wT;
$("#w-in").addEventListener("input", () => {
  clearTimeout(wT); const q = $("#w-in").value.trim(); if (q.length < 2) return;
  wT = setTimeout(async () => { try { const j = await api("/api/web/djs?q=" + encodeURIComponent(q)); $("#w-djs").innerHTML = j.names.map(n => `<option value="${esc(n)}">`).join(""); } catch {} }, 250);
});
$("#w-in").addEventListener("keydown", e => { if (e.key === "Enter") { addSeed($("#w-in").value, true); $("#w-in").value = ""; } });
$("#w-in").addEventListener("change", () => { const v = $("#w-in").value.trim(); if (v && [...$("#w-djs").options].some(o => o.value === v)) { addSeed(v, true); $("#w-in").value = ""; } });
$("#w-seeds").onclick = e => { const b = e.target.closest("[data-unseed]"); if (b) { WEB.seeds = WEB.seeds.filter(x => x !== b.dataset.unseed); wsave(); webSeeds(); } };
$("#w-run").onclick = async () => {
  const v = $("#w-in").value.trim(); if (v) { addSeed(v, true); $("#w-in").value = ""; }
  if (!WEB.seeds.length) return toast("Add a DJ first");
  try { const j = await api("/api/web/run", { seeds: WEB.seeds }); if (j.error) return toast(j.error, 3000); await loadWeb(); openRun(j.id); }
  catch (e) { toast(e.message, 3000); }
};
async function loadWeb() {
  webSeeds();
  let j; try { j = await api("/api/web/runs"); } catch (e) { $("#w-runs").innerHTML = `<li class="empty">${esc(e.message)}</li>`; return; }
  WEB.runs = j.runs || []; WEB.blocked = j.blocked || [];
  $("#w-runs").innerHTML = WEB.runs.map(r => `<li><div class="row" data-run="${r.id}"><span class="txt"><span class="t">${esc(r.name)}</span>
      <span class="s">${esc(r.status === "running" ? r.progress || "Working…" : [r.progress, (r.seeds || []).join(", ")].filter(Boolean).join(" · "))}</span></span>${icon("chev")}</div></li>`).join("")
    || `<li class="empty">No runs yet. Add a DJ or two above and tap Run.</li>`;
  $("#w-blocked-h").hidden = !WEB.blocked.length;
  $("#w-blocked").innerHTML = WEB.blocked.map(n => `<span class="seed neg">${esc(n)}<button data-unblock="${esc(n)}" aria-label="Unblock ${esc(n)}">${icon("close")}</button></span>`).join("");
}
$("#w-runs").onclick = e => { const r = e.target.closest("[data-run]"); if (r) openRun(+r.dataset.run); };
$("#w-blocked").onclick = async e => { const b = e.target.closest("[data-unblock]"); if (!b) return; await api("/api/web/block", { name: b.dataset.unblock, on: false }).catch(() => {}); loadWeb(); };
const webEntry = t => ({ web: { artist: t.artist, title: t.title, label: t.label || "", version: t.version || "", key: t.key || "" }, title: t.title, artist: t.artist });
function wRec(t, i, sub) {
  return `<div class="wrow" data-k="${i}"><button class="playi" data-wplay="${i}" aria-label="Play">${icon("play")}</button>
    <span class="txt"><span class="t">${esc(t.title)}</span><span class="s">${esc(t.artist)}${sub ? " · " + sub : ""}</span></span>
    <button class="iconbtn" data-who="${i}" aria-label="Who else plays this">${icon("who")}</button></div>`;
}
function wDj(d, i, max, sub) {
  const blocked = WEB.blocked.includes(d.name);
  return `<div class="wrow" data-dj="${esc(d.name)}">${i != null ? `<span class="rank">${i + 1}</span>` : ""}
    <span class="txt" data-opendj="${esc(d.name)}"><span class="t">${esc(d.name)}</span><span class="s">${sub}</span>${max ? `<span class="wbar"><i style="width:${Math.max(4, Math.round(100 * d.score / max))}%"></i></span>` : ""}</span>
    <button class="iconbtn" data-seed="${esc(d.name)}" aria-label="Add to the next run">${icon("plus")}</button>
    <button class="iconbtn${blocked ? " on" : ""}" data-block="${esc(d.name)}" aria-label="${blocked ? "Unblock" : "Leave out of every run"}">${icon("block")}</button></div>`;
}
// one handler for every DJ web page: play, who plays it, open a DJ, seed, block
async function webClick(e, recs, onChange) {
  const b = e.target.closest("[data-wplay],[data-who],[data-opendj],[data-seed],[data-block]"); if (!b) return false;
  const d = b.dataset;
  if (d.wplay != null) { playList(recs.map(webEntry), +d.wplay); return true; }
  if (d.who != null) { openWebRecord(recs[+d.who]); return true; }
  if (d.opendj) { openWebDj(d.opendj); return true; }
  if (d.seed) { addSeed(d.seed); return true; }
  if (d.block) {
    const on = !WEB.blocked.includes(d.block);
    try { const j = await api("/api/web/block", { name: d.block, on }); WEB.blocked = j.blocked || WEB.blocked; } catch (err) { toast(err.message); return true; }
    toast(on ? `${d.block} left out of runs` : `${d.block} back in`, 1500);
    if (onChange) onChange();
    return true;
  }
  return false;
}
function openRun(id) {
  let poll = null;
  const page = { title: "Run", run: id, render: async body => {
    clearTimeout(poll);
    let r; try { r = await api("/api/web/run/" + id); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (UI.pages[UI.pages.length - 1] !== page) return;
    $("#page-title").textContent = r.name;
    const busy = r.status === "running" || r.status === "updating";
    const many = (r.seeds || []).length > 1;
    const recSub = t => t.plays != null ? [many ? (t.seeds > 1 ? `${t.seeds} of the seeds` : esc(t.players[0] || "")) : "", t.plays > 1 ? `played ${t.plays}×` : ""].filter(Boolean).join(" · ")
      : `${t.players.length} DJs`;
    const max = r.djs.length ? r.djs[0].score : 1;
    body.innerHTML = `<div class="whead"><h2 style="margin:0">${esc(r.name)}</h2><p class="s">From ${esc(r.seeds.join(", "))}</p></div>
      <div class="wacts">${r.status === "running" ? "" : `<button class="primary" data-act="dig" ${r.records.length ? "" : "disabled"}>${icon("dig")}Dig these ${r.records.length}</button>
        <button data-act="more" ${busy ? "disabled" : ""}>${icon("who")}Find more DJs</button>`}
        <button data-act="reseed">${icon("plus")}Use these seeds</button><button data-act="del">${icon("trash")}Delete</button></div>
      ${busy ? `<div class="wprog"><span class="dot"></span>${esc(r.progress || "Working…")}</div>` : (r.missing && r.missing.length ? `<p class="relinfo">No sets found for ${esc(r.missing.join(", "))}: check the spelling (MixesDB's name for them).</p>` : "")}
      ${r.status === "running" ? "" : `<div class="seg wseg"><button class="${WEB.tab === "records" ? "on" : ""}" data-wtab="records">Records ${r.records.length}</button><button class="${WEB.tab === "djs" ? "on" : ""}" data-wtab="djs">DJs ${r.djs.length}</button></div>
      <div id="wlist">${WEB.tab === "djs"
        ? (r.djs.map((d, i) => wDj(d, i, max, `${d.shared} of their ${d.total} records are in the web`)).join("") || `<p class="empty">No other DJs yet. Use Who plays it on a record, or Find more DJs.</p>`)
        : (r.records.slice(0, 400).map((t, i) => wRec(t, i, recSub(t))).join("") || `<p class="empty">No records yet.</p>`)}</div>`}`;
    body.onclick = async e => {
      if (await webClick(e, r.records, () => refreshPage())) return;
      const t = e.target.closest("[data-wtab],[data-act]"); if (!t) return;
      if (t.dataset.wtab) { WEB.tab = t.dataset.wtab; return refreshPage(); }
      const a = t.dataset.act;
      if (a === "more") { t.disabled = true; const j = await api("/api/web/more", { id }).catch(err => ({ error: err.message })); if (j.error) { t.disabled = false; return toast(j.error, 3000); } WEB.tab = "djs"; return refreshPage(); }
      if (a === "reseed") { WEB.seeds = r.seeds.slice(); wsave(); webSeeds(); return toast("Seeds copied to the DJ web tab: add or remove, then Run", 2500); }
      if (a === "del") { if (!armed(t, "Tap again to delete")) return; await api("/api/web/delete", { id }).catch(() => {}); UI.pages.pop(); showPage(); return loadWeb(); }
      if (a === "dig") {
        t.disabled = true;
        try {
          const j = await api("/api/web/source", { id });
          DIG.src = "local"; store.set("src", "local"); DIG.f.source = String(j.source); store.set("f", DIG.f);
          try { DIG.sources = await api("/api/sources"); } catch {}
          paintSrc(); go("dig"); loadDig(true);
          toast(`${j.n} records in Dig`, 2000);
        } catch (err) { toast(err.message); t.disabled = false; }
      }
    };
    if (busy) poll = setTimeout(() => { if (UI.pages[UI.pages.length - 1] === page) refreshPage(); }, 3000);
  } };
  UI.pages.push(page); showPage();
}
function openWebDj(name) {
  openPage(name, async body => {
    body.innerHTML = `<div class="wprog"><span class="dot"></span>Reading ${esc(name)}'s sets on MixesDB… a few seconds the first time.</div>`;
    let d; try { d = await api("/api/web/dj?name=" + encodeURIComponent(name)); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (d.error) { body.innerHTML = `<p class="empty">${esc(d.error)}</p>`; return; }
    const blocked = WEB.blocked.includes(d.name);
    body.innerHTML = `<div class="whead"><h2 style="margin:0">${esc(d.name)}</h2><p class="s">${d.mixes.length} sets · ${d.records.length} records${d.records.length ? " · most played first" : ""}</p></div>
      <div class="wacts">${d.records.length ? `<button class="primary" data-wplay="0">${icon("play")}Play them</button>` : ""}<button data-seed="${esc(d.name)}">${icon("plus")}Seed</button>
        <button data-block="${esc(d.name)}">${icon("block")}${blocked ? "Blocked" : "Block"}</button></div>
      ${d.records.slice(0, 300).map((t, i) => wRec(t, i, `${t.plays > 1 ? `played ${t.plays}× · ` : ""}${t.others ? `${t.others} other DJ${t.others > 1 ? "s" : ""}` : "only them so far"}`)).join("") || `<p class="empty">No sets with tracklists found for this name.</p>`}
      ${d.mixes.length ? `<h2 class="sect">Sets</h2>${d.mixes.slice(0, 60).map(m => `<a class="wmix" href="${esc(m.url)}" target="_blank" rel="noopener">${icon("link")}<span>${esc(m.title)}</span><small>${esc(m.source)}</small></a>`).join("")}` : ""}`;
    body.onclick = e => webClick(e, d.records, () => refreshPage());
  });
}
function openWebRecord(t) {
  openPage(t.title, async body => {
    body.innerHTML = `<div class="wprog"><span class="dot"></span>Looking on MixesDB for sets with this record…</div>`;
    let d; try { d = await api("/api/web/record?" + new URLSearchParams({ artist: t.artist, title: t.title })); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    if (d.error) { body.innerHTML = `<p class="empty">${esc(d.error)}</p>`; return; }
    const open = d.djs.filter(x => !x.blocked);
    body.innerHTML = `<div class="whead"><h2 style="margin:0">${esc(d.record.title)}</h2><p class="s">${esc(d.record.artist)} · ${d.djs.length} DJs in ${d.mixes.length} sets</p></div>
      <div class="wacts"><button class="primary" data-wplay="0">${icon("play")}Play</button>
        ${open.length ? `<button data-act="seedall">${icon("plus")}Seed all ${open.length}</button><button data-act="runfrom">${icon("who")}Run from these DJs</button>` : ""}</div>
      ${d.djs.map(x => wDj(x, null, 0, `${x.sets} set${x.sets > 1 ? "s" : ""}${x.blocked ? " · blocked" : ""}`)).join("") || `<p class="empty">Nobody else found yet.</p>`}
      ${d.mixes.length ? `<h2 class="sect">Sets</h2>${d.mixes.slice(0, 60).map(m => `<a class="wmix" href="${esc(m.url)}" target="_blank" rel="noopener">${icon("link")}<span>${esc(m.title)}</span><small>${esc((m.djs || []).join(", "))}</small></a>`).join("")}` : ""}`;
    body.onclick = async e => {
      if (await webClick(e, [d.record], () => refreshPage())) return;
      const a = e.target.closest("[data-act]"); if (!a) return;
      if (a.dataset.act === "seedall") { open.forEach(x => addSeed(x.name, true)); return toast(`${open.length} DJs added to the next run`, 1800); }
      if (a.dataset.act === "runfrom") {
        try { const j = await api("/api/web/run", { seeds: open.map(x => x.name), name: `Who plays ${d.record.title}` }); await loadWeb(); openRun(j.id); }
        catch (err) { toast(err.message); }
      }
    };
  });
}

// ================================================================ Downloads
const DL = { j: null, sig: "", quality: null };
const WANTED = ["queued", "waiting", "searching", "check", "choose", "notfound", "failed"];
const GROUPS = [
  ["check", "To check", "Downloaded, but Digger isn't sure it's the right track", ["check", "choose"], "warn"],
  ["notfound", "Not found", "Not on Soulseek yet, or nothing matched", ["notfound", "failed"], "bad"],
  ["quality", "Quality problems", "Low bitrate, fake lossless and the rest", null, "bad"],
  ["locked", "People to ask", "They have tracks you're after, locked to friends", null, "acc"],
  ["offline", "Waiting for someone", "Only one person had it and they went offline. Digger asks them when they're back", null, "acc"],
  ["active", "In progress", "Searching, downloading and waiting their turn", ["downloading", "searching", "verifying", "queued", "waiting"], "ok"],
  ["done", "Done", "Downloaded and filed", ["done"], ""],
];
async function loadDL(force) {
  try {
    const j = await api("/api/queue" + (DL.sig && !force ? "?sig=" + encodeURIComponent(DL.sig) : ""));
    if (!j.same) { DL.j = j; DL.sig = j.sig || ""; }
  } catch (e) { if (UI.tab === "dl") $("#dl-body").innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
  if (force || DL.quality == null) api("/api/quality").then(q => { DL.quality = q.low || []; badges(); if (UI.tab === "dl" && !UI.pages.length) paintDL(); }).catch(() => {});
  badges();
  if (UI.tab === "dl") { if (UI.pages.length && UI.pages[UI.pages.length - 1].dl) refreshPage(); else if (!UI.pages.length) paintDL(); }
}
function groupItems(key) {
  const items = (DL.j && DL.j.items) || [];
  if (key === "locked") return lockOwners();
  if (key === "quality") return (DL.quality || []).filter(x => x.bad);
  if (key === "offline") return items.filter(x => (x.wait_users || []).length);
  const g = GROUPS.find(x => x[0] === key);
  return items.filter(x => g[3].includes(x.status) && !(key === "done" && false));
}
function lockOwners() {
  const by = new Map();
  for (const x of (DL.j && DL.j.items) || []) {
    const better = x.status === "done" && (x.locked_better || []).length;
    const list = better ? x.locked_better : (WANTED.includes(x.status) ? x.locked : null);
    for (const l of list || []) {
      if (l.banned) continue;
      if (!by.has(l.user)) by.set(l.user, { user: l.user, jobs: [], warned: false });
      const o = by.get(l.user); o.warned = o.warned || !!l.warned;
      if (!o.jobs.some(j => j.id === x.id)) o.jobs.push({ id: x.id, name: `${x.artist} - ${x.title || x.release}`, file: (l.path || "").split(/[\\/]/).pop(), better: !!better, ext: (l.ext || "").toUpperCase() });
    }
  }
  const asked = new Set((DL.j && DL.j.asked || []).map(k => k.split("|")[0]));
  return [...by.values()].filter(o => !asked.has(o.user)).sort((a, b) => b.jobs.length - a.jobs.length);
}
function lockDraft(o) {
  const lines = o.jobs.slice(0, 12).map(j => `- ${j.name}${j.better ? ` (I only have an MP3 - your ${j.ext || "lossless copy"} would be great)` : ""}`).join("\n");
  return o.jobs.length === 1
    ? `Hi! I'm looking for ${o.jobs[0].name}${o.jobs[0].better ? ` in ${o.jobs[0].ext || "lossless"}` : ""} and found it in your share ("${o.jobs[0].file}"), but it's locked. Would you be up for unlocking it for me or sending it over? Happy to return the favour from my shares. Thanks!`
    : `Hi! I found a few tracks I've been looking for in your share, but they're locked:\n${lines}\nWould you be up for unlocking them for me or sending them over? Happy to return the favour from my shares. Thanks!`;
}
function badges() {
  const n = ["check", "notfound", "quality"].reduce((a, k) => a + groupItems(k).length, 0);
  $("#b-dl").hidden = !n; $("#b-dl").textContent = n > 99 ? "99+" : n;
}
function paintDL() {
  const j = DL.j; if (!j) return;
  const sh = j.share || {};
  const on = j.slsk_up && !j.slsk_off && !j.app_open;
  $("#dl-status").textContent = "";
  const act = (j.items || []).find(x => x.status === "downloading") || (j.items || []).find(x => x.status === "searching" || x.status === "verifying");
  $("#dl-body").innerHTML = `
    <div class="status-line"><span class="sl"><i class="${on ? "" : j.slsk_off ? "off" : "wait"}"></i>${j.slsk_off ? "Disconnected from Soulseek" : j.app_open ? "The Soulseek app has the login" : on ? `Connected${sh.files ? ` · sharing ${sh.files.toLocaleString()} files` : ""}${sh.fallback ? " (only while Digger's open)" : ""}` : "Connecting to Soulseek…"}</span>
      <button class="pill" id="dl-pause">${j.paused ? "Paused · Resume" : "Pause"}</button></div>
    ${act ? `<div class="now"><b>${esc(act.artist)} - ${esc(act.title || act.release)}</b><span>${esc(act.status === "downloading" ? `Downloading${act.user ? " from " + act.user : ""}` : act.status === "searching" ? "Searching Soulseek" : "Checking it against the original")}</span>${act.status === "downloading" ? `<div class="pbar2"><i style="width:${Math.round(act.progress || 0)}%"></i></div>` : ""}</div>` : ""}
    <div class="seg lanes" role="tablist">${LANES.map(([k, t]) => `<button role="tab" data-lane="${k}" class="${DL.lane === k ? "on" : ""}">${t} <span class="ln">${laneItems(k).length}</span></button>`).join("")}</div>
    <div class="lanetools"><select id="lane-group" aria-label="Group"><option value="">Group: none</option><option value="person"${DL.group === "person" ? " selected" : ""}>Group: person</option><option value="record"${DL.group === "record" ? " selected" : ""}>Group: record</option></select>
      <button class="pill" id="lane-select">${DL.picking ? "Done" : "Select"}</button></div>
    <div class="tagrow">${laneTags()}</div>
    <div id="lane-body">${laneHTML()}</div>
    ${DL.picking ? pickBar() : ""}
    <h3 class="more-h">More</h3>
    <ul class="groups">${GROUPS.filter(g => ["quality", "locked", "offline"].includes(g[0])).map(([k, t, s, , tone]) => { const n = groupItems(k).length; return `<li><button class="grp" data-grp="${k}"><i class="dot ${n && tone ? tone : ""}"></i><span class="lbl">${t}<small>${s}</small></span><span class="n">${n.toLocaleString()}</span>${icon("chev")}</button></li>`; }).join("")}</ul>
    <ul class="groups"><li><button class="grp" id="open-settings"><i class="dot"></i><span class="lbl">Settings<small>Soulseek, sharing, download rules, updates, restart</small></span>${icon("chev")}</button></li></ul>
    <p class="more"><a href="/?desktop=1" style="color:var(--t2)">Open the full version</a></p>`;
}
$("#dl-body").onclick = async e => {
  const ln = e.target.closest("[data-lane]");
  if (ln) { DL.lane = ln.dataset.lane; DL.limit = 60; localStorage.setItem("dlLane", DL.lane); return paintDL(); }
  const yn = e.target.closest("[data-yn]");
  if (yn) return quickAnswer(+yn.dataset.id, yn.dataset.yn);
  const nx = e.target.closest("[data-next]");
  if (nx) return laneAct(+nx.dataset.id, nx.dataset.next);
  if (e.target.closest("#lane-more")) { DL.limit = (DL.limit || 60) + 60; return paintDL(); }
  const tg = e.target.closest("[data-tagf]");
  if (tg) { DL.tagf = DL.tagf === tg.dataset.tagf ? null : tg.dataset.tagf; return paintDL(); }
  if (e.target.closest("#lane-select")) { DL.picking = !DL.picking; DL.picked = new Set(); return paintDL(); }
  const pk = e.target.closest("[data-pick]");
  if (pk) { const id = +pk.dataset.pick; DL.picked.has(id) ? DL.picked.delete(id) : DL.picked.add(id); return paintDL(); }
  const pb = e.target.closest("[data-pbulk]");
  if (pb) return pickBulk(pb.dataset.pbulk, pb);
  if (DL.picking) { const r0 = e.target.closest("[data-job]"); if (r0) { const id = +r0.dataset.job; DL.picked.has(id) ? DL.picked.delete(id) : DL.picked.add(id); return paintDL(); } }
  const jr = e.target.closest("[data-job]");
  if (jr) return jobMenu(+jr.dataset.job);
  const g = e.target.closest("[data-grp]");
  if (g) return openGroup(g.dataset.grp);
  if (e.target.closest("#open-settings")) return openSettings();
  if (e.target.closest("#dl-pause")) { await api("/api/queue_pause", { paused: !DL.j.paused }).catch(() => {}); loadDL(true); }
};
function jobRow(x) {
  const q = (x.quality || []);
  const status = { queued: "Waiting its turn", waiting: x.not_before ? "Next try " + new Date(x.not_before * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "Waiting", searching: "Searching", downloading: `Downloading ${Math.round(x.progress || 0)}%${x.bps != null ? " · " + rateText(x) : ""}`, verifying: "Checking", check: "To check", choose: "Pick a copy", notfound: "Not found", failed: "Failed", done: "Done" }[x.status] || x.status;
  const tone = ["notfound", "failed"].includes(x.status) || q.length ? "bad" : x.status === "check" ? "warn" : "";
  return `<li><div class="row" data-job="${x.id}"><img class="cov" loading="lazy" src="${esc(x.cover || "")}" alt="" onerror="this.style.visibility='hidden'">
    <span class="txt"><span class="t">${esc(x.title || x.release)}</span><span class="s">${esc(x.artist)}</span>
      <span class="s ${tone}">${esc(q.length && x.status === "done" ? q[0] : x.error || status)}</span></span>
    <span class="meta">${icon("more")}</span></div></li>`;
}
function openGroup(key) {
  const g = GROUPS.find(x => x[0] === key);
  const p = { title: g[1], dl: true, render: body => {
    if (key === "locked") return renderLocked(body);
    if (key === "quality") return renderQuality(body);
    const xs = groupItems(key);
    const bulk = key === "notfound" && xs.length ? `<div class="rel-actions"><button class="secondary" data-bulk="retry">Retry all</button><button class="secondary" data-bulk="sound">Find by sound</button></div>` : "";
    body.innerHTML = bulk + (xs.length ? `<ul class="list">${xs.slice(0, 300).map(jobRow).join("")}</ul>` : `<p class="empty">Nothing here.</p>`);
    body.onclick = async e => {
      const r = e.target.closest("[data-job]"); if (r) return jobMenu(+r.dataset.job);
      const b = e.target.closest("[data-bulk]");
      if (b && b.dataset.bulk === "retry") { await api("/api/queue_retry", {}).catch(err => toast(err.message)); toast("Searching again", 1500); loadDL(true); }
      if (b && b.dataset.bulk === "sound") { const r2 = await api("/api/queue_by_sound", { which: "notfound" }).catch(err => ({ error: err.message })); toast(r2.error || `Looking inside ${r2.queued || 0} releases`, 2500); loadDL(true); }
    };
  } };
  UI.pages.push(p); showPage();
}
function rateText(x) {          // "1.2 MB/s · 40 s left"
  if (!x.bps) return "stalled";
  const sp = x.bps >= 1048576 ? (x.bps / 1048576).toFixed(1) + " MB/s" : Math.max(1, Math.round(x.bps / 1024)) + " KB/s";
  const e = x.eta, left = e == null ? "" : e < 60 ? `${Math.max(1, Math.round(e))} s left` : e < 3600 ? `${Math.round(e / 60)} min left` : `${(e / 3600).toFixed(1)} h left`;
  return sp + (left ? " · " + left : "");
}
function jobMenu(id) {
  const x = ((DL.j && DL.j.items) || []).find(i => i.id === id); if (!x) return;
  const acts = [];
  const add = (a, t, s, cls = "") => acts.push(`<li><button data-act="${a}" class="${cls}"><span>${t}${s ? `<small>${s}</small>` : ""}</span></button></li>`);
  if (x.path && ["done", "check"].includes(x.status)) add("playfile", "Play the file", "Hear what was downloaded");
  if (x.status === "check") { add("right", "It's right", "Keep it and file it"); add(x.kind === "track" ? "replace" : "reject", x.kind === "track" ? "Replace" : "It's wrong", x.kind === "track" ? "Look for a surer copy; this one waits until one arrives" : "Delete it, never take it again, look for another", "danger"); }
  if (x.status === "done" && (x.quality || []).length) add("right", "Yes, it's right", "Take it off the list as it is");
  if (x.status === "done" && x.path && x.kind === "track") add("replace", "Replace", "Look for a surer or better copy; yours stays until one arrives");
  if (["notfound", "failed", "waiting", "cancelled"].includes(x.status)) add("retry", "Search again now");
  if (["notfound", "failed", "check"].includes(x.status) && x.kind === "track") add("by_sound", "Find it inside its release, by sound");
  if (["notfound", "failed", "cancelled", "check", "waiting", "choose"].includes(x.status) || (x.status === "done" && (x.quality || []).length)) add("buy", "Where to buy it");
  if (["queued", "waiting", "searching", "downloading", "verifying", "notfound", "failed"].includes(x.status)) add("cancel", "Stop trying", "", "danger");
  add("delete", "Delete", x.path ? "The file goes to the Trash, and it comes off the list" : "Stops it and takes it off the list", "danger");
  const info = `${x.path ? `<h3>The file</h3><p class="hint">${esc((x.path || "").split("/").pop())}${x.user ? " · from " + esc(x.user) : ""}${x.khz ? " · reaches " + x.khz + " kHz" : ""}</p>` : ""}
    ${x.user || (x.locked || []).length ? `<h3>Who has it</h3><p class="hint">${[x.user ? esc(x.user) + " (it came from them)" : "", ...[...new Set((x.locked || []).map(l => l.user))].slice(0, 5).map(u => esc(u) + " (friends only)")].filter(Boolean).join(" · ")}</p>` : ""}
    ${(x.attempts || 0) > 1 ? `<h3>Tries</h3><p class="hint">${x.attempts}</p>` : ""}
    ${x.certainty != null ? `<h3>How sure</h3><p class="hint">${x.certainty}% · ${esc(x.certainty_why || "")}</p>` : ""}
    ${(x.log || []).length ? `<h3>What happened</h3><p class="hint log">${(x.log || []).slice(-6).map(esc).join("<br>")}</p>` : ""}`;
  sheet(`<h2>${esc(x.title || x.release)}</h2><p class="hint">${esc(x.artist)}${x.error ? " · " + esc(x.error) : ""}</p>${info}<ul class="menu">${acts.join("")}</ul>`, b => b.onclick = async e => {
    const a = e.target.closest("[data-act]"); if (!a) return;
    const act = a.dataset.act;
    // Delete can be undone for 10 seconds: no second tap
    closeSheet();
    if (act === "playfile") { const rel = { id: x.album_id, title: x.release, artist: x.artist, cover: x.cover }; PL.q = [{ rel, v: { id: x.video_id, title: x.title, file: {} } }]; PL.i = 0; startAudio(`/media/q/${x.id}`, "file"); paintPlayer(); paintQueue(); return; }
    if (act === "msg") return openThread(x.user);
    if (act === "buy") return buyPages(x);
    try { const r = await api(`/api/queue/${x.id}/${act}`, {}); if (r && r.error) throw new Error(r.error); if (r && r.undo) { undoBar(r.undo, { right: "Confirmed", reject: "Turned down", replace: "Looking for another copy", delete: "Deleted", clear: "Took off the list" }[act] || "Done"); loadDL(true); return; } toast({ clear: "Off the list", right: "Kept", reject: "Deleted - looking for another", retry: "Searching again", by_sound: "Fetching the release to find it by sound", better: "Looking for a better copy", cancel: "Stopped", delete: "Deleted" }[act] || "Done", 1800); }
    catch (err) { toast(err.message, 4000); }
    loadDL(true);
  });
}
async function buyPages(x) {
  sheet(`<h2>Where to buy it</h2><p class="hint">Looking…</p>`);
  try {
    const j = await api(`/api/buy?job=${x.id}`);
    sheet(`<h2>Where to buy it</h2><p class="hint">${esc(j.looked_for)}</p>
      ${j.found.length ? `<ul class="menu">${j.found.map(f => `<li><button data-url="${esc(f.url)}"><span>${esc(f.store)}: ${esc(f.name)}<small>${f.what === "release" ? "the release" : esc(f.album || "")}${f.price ? " · " + esc(f.price) : ""}</small></span></button></li>`).join("")}</ul>` : `<p class="hint">Not on ${j.errors.length ? "the stores Digger could reach" : "Bandcamp or iTunes"}.</p>`}
      <h3>Search the stores</h3><div class="opts">${j.searches.map(f => `<button class="opt" data-url="${esc(f.url)}">${esc(f.store)}</button>`).join("")}</div>`,
      b => b.onclick = e => { const u = e.target.closest("[data-url]"); if (u) window.open(u.dataset.url, "_blank", "noopener"); });
  } catch (e) { sheet(`<h2>Where to buy it</h2><p class="hint">${esc(e.message)}</p>`); }
}
function renderLocked(body) {
  const owners = lockOwners();
  body.innerHTML = owners.length ? `<p class="info">They only share these with friends. Ask them; if they add you, tap "They added me" and Digger gets their copies.</p><ul class="list">${owners.map(o => `<li><div class="row" data-owner="${esc(o.user)}">
      <span class="txt"><span class="t">${esc(o.user)}${o.warned ? '<span class="tag warn">warned you</span>' : ""}</span><span class="s">${o.jobs.length} track${o.jobs.length === 1 ? "" : "s"}${o.jobs.some(j => j.better) ? " · lossless copies of your MP3s" : ""}</span><span class="s">${o.jobs.slice(0, 3).map(j => esc(j.name)).join(" · ")}</span></span>
      <span class="meta">${icon("chev")}</span></div></li>`).join("")}</ul>` : `<p class="empty">Nobody has a track you're after locked right now, or you've asked them all.</p>`;
  body.onclick = e => {
    const r = e.target.closest("[data-owner]"); if (!r) return;
    const o = owners.find(x => x.user === r.dataset.owner);
    sheet(`<h2>${esc(o.user)}</h2><p class="hint">${o.jobs.length} track${o.jobs.length === 1 ? "" : "s"} locked to friends</p>
      <h3>Message</h3><div class="field"><textarea id="lk-text" rows="7" style="flex:1;background:var(--s2);border:0;border-radius:10px;padding:11px 12px;font-size:15px;outline:none;color:var(--t1)">${esc(lockDraft(o))}</textarea></div>
      <div class="sheet-foot"><button class="secondary" id="lk-added">They added me</button><button class="primary" id="lk-send">${icon("send")}Send</button></div>`, b => {
      $("#lk-send").onclick = async () => {
        $("#lk-send").disabled = true;
        const r2 = await api("/api/message", { user: o.user, text: $("#lk-text").value, ask: o.jobs.map(j => j.id) }).catch(err => ({ error: err.message }));
        if (r2.error) { $("#lk-send").disabled = false; return toast(r2.error, 4000); }
        closeSheet(); toast(`Sent to ${o.user}`, 1500); loadDL(true);
      };
      $("#lk-added").onclick = async () => {
        const r2 = await api("/api/unlocked_by", { user: o.user }).catch(err => ({ error: err.message }));
        closeSheet(); toast(r2.error || `Getting ${r2.queued || 0} of their copies`, 2500); loadDL(true);
      };
    });
  };
}
function renderQuality(body) {
  const xs = (DL.quality || []).filter(x => x.bad);
  body.innerHTML = xs.length ? `<p class="info">Files that aren't what they say. Downloads Digger made can be swapped for a better copy.</p><ul class="list">${xs.map((x, i) => `<li><div class="row" data-q="${i}">
      <span class="txt"><span class="t">${esc(x.path.split("/").pop())}</span>${x.findings.filter(f => f.bad).map(f => `<span class="s bad">${esc(f.t)}</span>`).join("")}</span>
      <span class="meta">${icon("more")}</span></div></li>`).join("")}</ul>` : `<p class="empty">No quality problems in anything checked.</p>`;
  body.onclick = e => {
    const r = e.target.closest("[data-q]"); if (!r) return;
    const x = xs[+r.dataset.q];
    sheet(`<h2>${esc(x.path.split("/").pop())}</h2><p class="hint">${x.findings.map(f => esc(f.t)).join("<br>")}</p><ul class="menu">
        ${x.findings.some(f => f.named) ? `<li><button data-qact="acok">${icon("check")}<span>The name's fine<small>It's the right track, just named differently: takes the flag off</small></span></button></li>` : ""}
        ${x.album_id ? `<li><button data-qact="play">${icon("play")}<span>Play the file</span></button></li>` : ""}
        <li><button class="danger" data-qact="del">${icon("trash")}<span>Delete<small>To the Trash, no new search</small></span></button></li>
        <li><button class="danger" data-qact="fix">${icon("trash")}<span>${x.digger ? "Delete and find a better copy" : "Move it to the Trash"}<small>${x.digger ? "Never this same file again" : "Digger didn't download it, so it can't look for another"}</small></span></button></li></ul>`, b => b.onclick = async e2 => {
      const a = e2.target.closest("[data-qact]"); if (!a) return;
      if (a.dataset.qact === "play") { closeSheet(); const rel = { id: x.album_id, title: "", artist: "" }; PL.q = [{ rel, v: { id: x.video_id, title: x.path.split("/").pop(), file: {} } }]; PL.i = 0; startAudio(`/media/${encodeURIComponent(x.album_id)}/${encodeURIComponent(x.video_id)}`, "file"); paintPlayer(); paintQueue(); return; }
      if (a.dataset.qact === "del") { if (!armed(a, "Tap again: delete")) return; closeSheet(); const r3 = await api("/api/quality_replace", { paths: [x.path], search: false }).catch(err => ({ error: err.message })); toast(r3.error || "Moved to the Trash", 2000); DL.quality = null; return loadDL(true); }
      if (a.dataset.qact === "acok") { closeSheet(); await api("/api/acoustid", { action: "ok", path: x.path }).catch(() => {}); toast("Flag taken off", 1200); DL.quality = null; return loadDL(true); }
      if (!armed(a, "Tap again")) return;
      closeSheet();
      const r2 = await api("/api/quality_replace", { paths: [x.path] }).catch(err => ({ error: err.message }));
      toast(r2.error || (r2.searching ? "In the Trash - looking for a better copy" : "Moved to the Trash"), 2500);
      DL.quality = null; loadDL(true);
    });
  };
}
setInterval(() => { if (!document.hidden) loadDL(false); }, 8000);

// ================================================================ Messages
const MSG = { convs: [], view: localStorage.getItem("msgView") || "convs", people: [] };
function paintSeg() { document.querySelectorAll("#msg-seg [data-mview]").forEach(b => b.classList.toggle("on", b.dataset.mview === MSG.view)); }
$("#msg-seg").onclick = e => { const b = e.target.closest("[data-mview]"); if (!b) return; MSG.view = b.dataset.mview; localStorage.setItem("msgView", MSG.view); paintSeg(); loadMsgs(); };
// People: everyone who has tracks you want (locked, failed, or lossless for your MP3), most first
async function loadPeople() {
  let j; try { j = await api("/api/people"); } catch (e) { $("#msg-list").innerHTML = `<li class="empty">${esc(e.message)}</li>`; return; }
  MSG.people = (j.people || []).filter(p => p.banned !== "banned" && p.want_n).sort((a, b) => b.want_n - a.want_n);
  const ready = MSG.people.filter(p => p.ready && !p.asked).length;
  $("#msg-status").textContent = `${MSG.people.length} people · ${ready} ready to ask`;
  if (UI.pages.length) return;
  $("#msg-list").innerHTML = MSG.people.map(p => `<li><div class="row" data-person="${esc(p.user)}">
      <span class="txt"><span class="t">${esc(p.user)}${p.replied ? '<span class="tag acc">replied</span>' : p.asked ? '<span class="tag">asked</span>' : p.ready ? '<span class="tag good">ready to ask</span>' : `<span class="tag">still trying ${p.busy}</span>`}</span>
      <span class="s">${p.want_n} track${p.want_n === 1 ? "" : "s"} you want${p.locked_n ? ` (${p.locked_n} locked)` : ""}: ${p.want.slice(0, 2).map(w => esc(w.name)).join(" · ")}${p.want_n > 2 ? " …" : ""}</span></span>
      <span class="meta">${icon("chev")}</span></div></li>`).join("") || `<li class="empty">Nobody has anything you're still after.</li>`;
}
function openPerson(user) {
  const p = MSG.people.find(x => x.user === user); if (!p) return;
  const why = { locked: "Friends only", failed: "Download failed", better: "Lossless for your MP3" };
  openPage(user, body => {
    body.innerHTML = `<div class="wacts"><button class="primary" id="pp-ask">${icon("send")}Ask for all</button><button id="pp-added">They added me</button><button id="pp-chat">Chat</button></div>
      <p class="info">${p.want_n} track${p.want_n === 1 ? "" : "s"} of yours they have${p.got ? ` · ${p.got} got from them` : ""}</p>
      <ul class="list">${p.want.map((w, k) => `<li><div class="row" data-pplay="${k}"><span class="txt"><span class="t">${esc(w.name)}</span>
        <span class="s">${why[w.why] || ""}${w.ext ? " · " + esc(String(w.ext).toUpperCase()) : ""}</span></span><span class="meta">${icon("play")}</span></div></li>`).join("")}</ul>
      ${p.want_n > p.want.length ? `<p class="hint">…and ${p.want_n - p.want.length} more</p>` : ""}`;
    body.onclick = async e => {
      const pl = e.target.closest("[data-pplay]");
      if (pl) { const w = p.want[+pl.dataset.pplay]; return playList([{ aid: w.album_id, vid: w.video_id, title: w.name }], 0); }
      if (e.target.closest("#pp-chat")) return openThread(user);
      if (e.target.closest("#pp-added")) {
        const r = await api("/api/unlocked_by", { user }).catch(err => ({ error: err.message }));
        return toast(r.error || `Getting ${r.queued || 0} of their copies`, 2500);
      }
      if (e.target.closest("#pp-ask")) {
        const o = { user, jobs: p.want.map(w => ({ id: w.id, name: w.name, file: w.file, better: w.why === "better", ext: (w.ext || "").toUpperCase() })) };
        let text = lockDraft(o);
        if (p.locked_n !== p.want_n) text = text.replace("but they're locked:", "but couldn't get them:");
        sheet(`<h2>Ask ${esc(user)}</h2><h3>Message</h3><div class="field"><textarea id="pp-text" rows="8" style="flex:1;background:var(--s2);border:0;border-radius:10px;padding:11px 12px;font-size:15px;outline:none;color:var(--t1)">${esc(text)}</textarea></div>
          <div class="sheet-foot"><button class="primary" id="pp-send">${icon("send")}Send</button></div>`, () => {
          $("#pp-send").onclick = async () => {
            $("#pp-send").disabled = true;
            const r = await api("/api/message", { user, text: $("#pp-text").value, ask: o.jobs.map(j => j.id).filter(id => typeof id === "number") }).catch(err => ({ error: err.message }));
            if (r.error) { $("#pp-send").disabled = false; return toast(r.error, 4000); }
            closeSheet(); toast(`Sent to ${user}`, 1500); loadMsgs();
          };
        });
      }
    };
  });
}
async function loadMsgs() {
  paintSeg();
  if (MSG.view === "people" && UI.tab === "msg") { loadPeople(); }
  try { const j = await api("/api/messages"); MSG.convs = j.convs || []; } catch (e) { $("#msg-list").innerHTML = `<li class="empty">${esc(e.message)}</li>`; return; }
  const unread = MSG.convs.reduce((a, v) => a + (v.unread || 0), 0);
  $("#b-msg").hidden = !unread; $("#b-msg").textContent = unread;
  if (UI.tab !== "msg" || MSG.view === "people") return;
  $("#msg-status").textContent = MSG.convs.length ? `${MSG.convs.length} conversation${MSG.convs.length === 1 ? "" : "s"}${unread ? ` · ${unread} unread` : ""}` : "";
  if (UI.pages.length) return;
  $("#msg-list").innerHTML = MSG.convs.map(v => `<li><div class="row" data-user="${esc(v.user)}">
      <span class="txt"><span class="t">${esc(v.user)}${v.banned ? `<span class="tag ${v.banned.kind === "banned" ? "bad" : "warn"}">${v.banned.kind === "banned" ? "banned you" : "warned you"}</span>` : ""}${v.unread ? `<span class="tag acc">${v.unread} new</span>` : ""}</span>
      <span class="s">${v.last_in ? "" : "You: "}${esc(v.last || "")}</span></span>
      <span class="meta">${v.last_at ? ago(v.last_at) : ""}</span></div></li>`).join("") || `<li class="empty">No Soulseek messages yet.</li>`;
}
$("#msg-list").onclick = e => { const r = e.target.closest("[data-user]"); if (r) return openThread(r.dataset.user); const q = e.target.closest("[data-person]"); if (q) openPerson(q.dataset.person); };
function openThread(user) {
  openPage(user, async body => {
    body.innerHTML = '<p class="empty">Loading…</p>';
    let j;
    let fr = [];
    try { [j, fr] = await Promise.all([api("/api/messages?user=" + encodeURIComponent(user)), api("/api/friends").then(x => x.friends).catch(() => [])]); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    const friend = fr.some(x => x.toLowerCase() === user.toLowerCase());
    const got = (j.downloads || []).slice(0, 3);
    body.innerHTML = `<div class="wacts"><button data-friend="${friend ? 0 : 1}"${friend ? ' class="primary"' : ""}>${icon(friend ? "check" : "plus")}${friend ? "Friend" : "Add friend"}</button></div>${got.length ? `<p class="info">From them: ${got.map(d => esc(`${d.artist} - ${d.title}`)).join(" · ")}${(j.downloads || []).length > 3 ? ` and ${(j.downloads || []).length - 3} more` : ""}</p>` : ""}
      <div class="thread">${(j.messages || []).map(m => `<div class="bub ${m.in ? "in" : "out"}">${esc(m.text)}<time>${new Date(m.at * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</time></div>`).join("") || '<p class="empty">No messages yet.</p>'}</div>
      <div class="compose"><textarea id="m-text" rows="1" placeholder="Message ${esc(user)}"></textarea><button class="send" id="m-send" aria-label="Send" disabled>${icon("send")}</button></div>`;
    body.querySelector("[data-friend]").onclick = async e => {
      const on = e.currentTarget.dataset.friend === "1";
      if (!on && !armed(e.currentTarget, "Tap again to remove")) return;
      const r = await api("/api/friends", { user, on }).catch(err => ({ error: err.message }));
      if (r.error) return toast(r.error, 3000);
      toast(on ? `${user} added: first in your upload queue` : `${user} removed from friends`, 2000); refreshPage();
    };
    const ta = $("#m-text");
    ta.addEventListener("input", () => { ta.style.height = "auto"; ta.style.height = Math.min(140, ta.scrollHeight) + "px"; $("#m-send").disabled = !ta.value.trim(); });
    $("#m-send").onclick = async () => {
      const text = ta.value.trim(); if (!text) return;
      $("#m-send").disabled = true;
      const r = await api("/api/message", { user, text }).catch(err => ({ error: err.message }));
      if (r.error) { $("#m-send").disabled = false; return toast(r.error, 4000); }
      toast("Sent", 1000); setTimeout(refreshPage, 1200); loadMsgs();
    };
    setTimeout(() => { const pg = $("#page"); pg.scrollTop = pg.scrollHeight; }, 0);
  }, { thread: true });
}
setInterval(() => { if (!document.hidden) loadMsgs(); }, 30000);

// ================================================================ start
paintSrc();
go(UI.tab);
if (UI.tab !== "dig") loadDig(true);
loadDL(true); loadMsgs();

// Digger restarted (an update, or from another device): offer a reload instead of running old code
(() => {
  let boot = null, told = false;
  const look = async () => {
    try {
      const j = await api("/api/status_lite");
      if (boot && j.boot && j.boot !== boot && !told) {
        told = true;
        const b = document.createElement("div"); b.id = "reload-bar";
        b.innerHTML = 'Digger has been updated. <button type="button">Reload</button>';
        b.querySelector("button").onclick = () => location.reload();
        document.body.appendChild(b);
      }
      boot = boot || j.boot;
    } catch {}
  };
  look(); setInterval(look, 30000);
})();

// ---- the four lanes, as on the Mac
const LANES = [["working", "Active"], ["done", "Done"], ["needs", "Check"], ["notfound", "Not found"]];
DL.lane = localStorage.getItem("dlLane") || "needs"; DL.limit = 60;
const needsYou = x => x.status === "check" || x.status === "choose" || (x.status === "done" && (x.quality || []).length > 0);
function laneItems(k) {
  const xs = (DL.j && DL.j.items) || [];
  if (k === "needs") return xs.filter(needsYou).sort((a, b) => (a.status === "done") - (b.status === "done"));
  if (k === "working") return xs.filter(x => ["downloading", "searching", "verifying", "queued", "waiting"].includes(x.status));
  if (k === "notfound") return xs.filter(x => ["notfound", "failed"].includes(x.status));
  return xs.filter(x => x.status === "done");          // low-quality ones stay here too, tagged
}
function sureBar(x) {
  if (x.certainty == null) return "";
  const t = x.certainty >= 85 ? "ok" : x.certainty >= 50 ? "warn" : "bad";
  return `<span class="sure ${t}"><i style="width:${x.certainty}%"></i></span><span class="s ${t}">${x.certainty}% sure</span>`;
}
function nfReason(x) {
  const log = (x.log || []).join("\n"), err = x.error || "";
  const yt = x.kind === "track" && x.video_id && !/^(pos|bc|ia):/.test(String(x.video_id));
  if ((x.wait_users || []).length) return ["Only someone offline has it", null];
  if ((x.locked || []).length) return ["Only locked copies", ["ask", "Ask"]];
  if (/you stopped|stopped looking/i.test(err + log)) return ["You stopped it", ["retry", "Look again"]];
  if (/whole release/i.test(err)) return ["Not in its release either", yt ? ["yt_upscale", "Use YouTube"] : ["buy", "Buy it"]];
  if (/rejected /.test(log)) return ["You turned down what was found", ["by_sound", "Find by sound"]];
  return ["Nobody shares it", x.kind === "track" ? ["by_sound", "Find by sound"] : ["retry", "Search again"]];
}
function laneRow(x, k) {
  const working = ["downloading", "searching", "verifying", "queued", "waiting"].includes(x.status);
  const bar = working ? `<span class="pbar2${x.status === "downloading" ? "" : " ind"}"><i style="width:${x.status === "downloading" ? Math.round(x.progress || 0) : 30}%"></i></span>` : "";
  const state = { queued: "Waiting its turn", waiting: "Waiting", searching: "Searching", downloading: `Downloading ${Math.round(x.progress || 0)}%${x.bps != null ? " · " + rateText(x) : ""}`, verifying: "Checking it", check: "To check", choose: "Pick a copy" }[x.status] || "";
  let extra = "";
  if (x.missing) extra = `<span class="why">File's gone</span><button class="again" data-next="retry" data-id="${x.id}">Search again</button>`;
  else if (x.status === "check" && x.path) extra = `<span class="yn"><button class="yes" data-yn="right" data-id="${x.id}">✓ Yes</button><button class="no" data-yn="reject" data-id="${x.id}">✗ No</button></span>`;
  if (k === "notfound") { const [why, b] = nfReason(x); extra = `<span class="why">${esc(why)}</span>${b ? `<button class="best" data-next="${b[0]}" data-id="${x.id}">${esc(b[1])}</button>` : ""}<button class="again" data-next="retry" data-id="${x.id}">Search again</button>`; }
  const q = x.status === "done" ? (x.quality || [])[0] : null;
  return `<li><div class="lrow${DL.picking && DL.picked.has(x.id) ? " picked" : ""}"><div class="row" data-job="${x.id}">${DL.picking ? `<span class="pick" aria-hidden="true">${DL.picked.has(x.id) ? "✓" : ""}</span>` : ""}<img class="cov" loading="lazy" src="${esc(x.cover || "")}" alt="" onerror="this.style.visibility='hidden'">
    <span class="txt"><span class="t">${esc(x.title || x.release)}</span><span class="s">${esc(x.artist)}${state ? " · " + esc(state) : ""}${(x.attempts || 0) > 1 ? ` · tried ${x.attempts}×` : ""}</span>
      ${q ? `<span class="s bad">${esc(q)}</span>` : ""}${sureBar(x)}${bar}</span><span class="meta">${icon("more")}</span></div>
    ${extra ? `<div class="lacts">${extra}</div>` : ""}</div></li>`;
}
function laneHTML() {
  const k = DL.lane;
  let xs = laneItems(k);
  if (DL.tagf) xs = xs.filter(x => jobTags(x).includes(DL.tagf));
  if (DL.group === "person") xs = xs.slice().sort((a, b) => (a.user || "~").localeCompare(b.user || "~"));
  if (DL.group === "record") xs = xs.slice().sort((a, b) => String(a.album_id).localeCompare(String(b.album_id)));
  if (!xs.length) return `<p class="empty">${{ needs: "Nothing needs you.", working: "Nothing running.", notfound: "Nothing missing.", done: "Nothing yet." }[k]}</p>`;
  let html = "", last = null;
  for (const x of xs.slice(0, DL.limit || 60)) {
    const g = DL.group === "person" ? (x.user || "No one yet") : DL.group === "record" ? `${x.artist || ""} — ${x.release || x.title || ""}` : k === "needs" ? (x.status === "done" ? "Could be better" : "Decide") : null;
    const gn = DL.group === "person" ? xs.filter(y => (y.user || "No one yet") === g).length : DL.group === "record" ? xs.filter(y => y.album_id === x.album_id).length : xs.filter(y => (y.status === "done") === (g !== "Decide")).length;
    if (g && g !== last) { html += `${last ? "</ul>" : ""}<h3 class="lane-h">${esc(g)} <span>${gn}</span></h3><ul class="list">`; last = g; }
    else if (!last && !html) html += `<ul class="list">`;
    html += laneRow(x, k);
  }
  html += "</ul>";
  if (k === "needs") html += `<ul class="groups">${GROUPS.filter(g => ["locked", "offline"].includes(g[0])).map(([gk, t, sub]) => `<li><button class="grp" data-grp="${gk}"><i class="dot"></i><span class="lbl">${t}<small>${sub}</small></span><span class="n">${groupItems(gk).length}</span>${icon("chev")}</button></li>`).join("")}</ul>`;
  if (xs.length > (DL.limit || 60)) html += `<button class="secondary wide" id="lane-more">Show more (${xs.length - DL.limit} left)</button>`;
  return html;
}
async function quickAnswer(id, act) {
  const x = ((DL.j && DL.j.items) || []).find(i => i.id === id); if (!x) return;
  try { const r = await api(`/api/queue/${id}/${act}`, {}); if (r && r.error) throw new Error(r.error); if (r && r.undo) undoBar(r.undo, `${act === "right" ? "Confirmed" : "Turned down"} ${x.title || ""}`); }
  catch (err) { toast(err.message, 4000); }
  loadDL(true);
}
async function laneAct(id, act) {
  const x = ((DL.j && DL.j.items) || []).find(i => i.id === id); if (!x) return;
  if (act === "buy") return buyPages(x);
  if (act === "ask") { const o = lockOwners().find(o => o.jobs.some(j => j.id === id)); if (o) return openGroup("locked"); }
  try { const r = await api(`/api/queue/${id}/${act}`, {}); if (r && r.error) throw new Error(r.error); toast({ retry: "Searching again", by_sound: "Fetching the release to find it by sound", yt_upscale: "Getting the cleanest YouTube upload" }[act] || "Done", 1800); }
  catch (err) { toast(err.message, 4000); }
  loadDL(true);
}
function undoBar(id, text) {
  let b = $("#undo-bar");
  if (!b) { b = document.createElement("div"); b.id = "undo-bar"; document.body.appendChild(b); }
  b.innerHTML = `<span></span><button type="button">Undo</button>`;
  b.querySelector("span").textContent = text;
  b.hidden = false;
  b.querySelector("button").onclick = async () => {
    b.hidden = true;
    const r = await api("/api/undo", { undo: id }).catch(e => ({ error: e.message }));
    toast(r.error || "Undone", 1500); loadDL(true);
  };
  clearTimeout(undoBar.t); undoBar.t = setTimeout(() => { b.hidden = true; }, 10000);
}

// ---- tags, ticks, swipe
DL.group = localStorage.getItem("dlGroup") || ""; DL.picked = new Set();
function jobTags(x) {
  const t = [], q = (x.quality || []).join(" ");
  if ((x.khz && x.khz < 19) || /kHz|fake lossless|low-bitrate/i.test(q)) t.push("Low quality");
  if (/names disagree|AcoustID/i.test(q + " " + (x.error || "")) || /AcoustID hears/.test(x.certainty_why || "")) t.push("Names disagree");
  if (x.certainty != null && x.certainty < 50) t.push("Unsure");
  if ((x.locked || []).length && !["notfound", "failed"].includes(x.status)) t.push("Locked");   // Not found says "Only locked copies" instead
  if ((x.wait_users || []).length) t.push("Waiting for someone");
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
function laneTags() {
  const n = {};
  for (const x of laneItems(DL.lane)) for (const t of jobTags(x)) n[t] = (n[t] || 0) + 1;
  if (DL.tagf && !n[DL.tagf]) DL.tagf = null;
  return Object.entries(n).sort((a, b) => b[1] - a[1]).map(([t, c]) => `<button class="tagc${DL.tagf === t ? " on" : ""}" data-tagf="${esc(t)}">${esc(t)} ${c}</button>`).join("");
}
function pickBar() {
  const k = DL.picked.size;
  return `<div class="pickbar"><span>${k} ticked</span><button data-pbulk="all">All</button><button data-pbulk="retry">Search again</button><button data-pbulk="better">Find better</button><button data-pbulk="delete" class="danger">Delete</button></div>`;
}
async function pickBulk(act, b) {
  if (act === "all") { laneItems(DL.lane).filter(x => !DL.tagf || jobTags(x).includes(DL.tagf)).forEach(x => DL.picked.add(x.id)); return paintDL(); }
  const ids = [...DL.picked]; if (!ids.length) return toast("Tick some first");
  if (act === "delete") {
    if (!armed(b, "Tap again: delete " + ids.length)) return;
    const r = await api("/api/delete_jobs", { ids }).catch(e => ({ error: e.message }));
    toast(r.error || `Deleted ${r.deleted || 0}`, 2000);
  } else {
    let n = 0;
    for (const id of ids) { const r = await api(`/api/queue/${id}/${act}`, {}).catch(() => ({ error: 1 })); if (!(r && r.error)) n++; }
    toast(`${{ retry: "Searching again for", better: "Looking for better copies of", clear: "Took off the list" }[act]} ${n}`, 2000);
  }
  DL.picking = false; DL.picked = new Set(); loadDL(true);
}
document.addEventListener("change", e => { if (e.target.id === "lane-group") { DL.group = e.target.value; localStorage.setItem("dlGroup", DL.group); paintDL(); } });
// swipe a row left for its menu
(() => {
  let x0 = null, y0 = null, row = null;
  document.addEventListener("touchstart", e => { row = e.target.closest("#dl-body [data-job]"); if (row) { x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; } }, { passive: true });
  document.addEventListener("touchend", e => {
    if (!row || x0 == null) return;
    const dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0;
    if (dx < -60 && Math.abs(dy) < 40 && !DL.picking) jobMenu(+row.dataset.job);
    row = null; x0 = null;
  }, { passive: true });
})();
