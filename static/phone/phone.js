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
      </div>
      ${vids.length ? "" : `<p class="empty">No videos or streams for this record yet.</p>`}
      <div>${vids.map((v, i) => `<div class="trk${v.dead && !v.alt ? " dead" : ""}${isPlaying(r.id, v.id) ? " playing" : ""}" data-i="${i}">
          <span class="pos">${esc(v.position || i + 1)}</span>
          <span class="txt"><span class="t">${esc(trackName(v))}</span><span class="s">${v.seconds ? mmss(v.seconds) : ""} ${jobBadge(v)}</span></span>
          <button class="iconbtn${v.liked ? " liked" : ""}" data-like="${i}" aria-label="${v.liked ? "Unlike" : "Like"}">${icon("heart")}</button>
          <button class="iconbtn" data-trkmore="${i}" aria-label="More">${icon("more")}</button>
        </div>`).join("")}</div>`;
    body.onclick = async e => {
      const lk = e.target.closest("[data-like]");
      if (lk) { e.stopPropagation(); await toggleLike(r, vids[+lk.dataset.like]); lk.classList.toggle("liked", !!vids[+lk.dataset.like].liked); return; }
      const mo = e.target.closest("[data-trkmore]");
      if (mo) { e.stopPropagation(); return trackMenu(r, vids[+mo.dataset.trkmore]); }
      if (e.target.closest("[data-playall]")) return playList(vids.map(v => ({ rel: r, v })), 0);
      if (e.target.closest("[data-playliked]")) return playList(vids.filter(v => v.liked).map(v => ({ rel: r, v })), 0);
      const t = e.target.closest(".trk");
      if (t) playList(vids.map(v => ({ rel: r, v })), +t.dataset.i);
    };
  });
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
const DIG = { src: store.get("src", "local") === "ia" ? "local" : store.get("src", "local"), f: Object.assign({ q: "", styles: [], status: "all", order: "shuffle", year_from: "", year_to: "", country: "", bc_sort: "top" }, store.get("f", {})),
  items: [], offset: 0, page: 1, cursor: "*", done: false, loading: false, total: 0, seed: Math.floor(Math.random() * 1e9), facets: null };
function digQuery() {
  const f = DIG.f, p = new URLSearchParams();
  f.styles.forEach(s => p.append("style", s));
  if (f.q) p.set("q", f.q);
  if (DIG.src === "local") {
    p.set("style_mode", "any"); p.set("status", f.status); p.set("order", f.order); p.set("seed", DIG.seed);
    p.set("offset", DIG.offset); p.set("limit", 40);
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
    $("#dig-count").textContent = DIG.items.length ? `${DIG.total.toLocaleString()} records` : "";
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
  return f.styles.length + (DIG.src === "local" && f.status !== "all" ? 1 : 0) + (f.year_from || f.year_to ? 1 : 0) + (f.country ? 1 : 0);
}
async function openFilters() {
  if (!DIG.facets && DIG.src === "local") { try { DIG.facets = await api("/api/local_facets?status=all&style_mode=any"); } catch { DIG.facets = { styles: [] }; } }
  const f = Object.assign({}, DIG.f, { styles: [...DIG.f.styles] });
  const statuses = [["all", "Everything"], ["liked", "Liked"], ["unplayed", "Not played"], ["played", "Played"]];
  const orders = [["shuffle", "Shuffle"], ["added", "Newest added"], ["year", "Year"]];
  const styleNames = DIG.src === "local" ? (DIG.facets.styles || []).map(s => [s.name, s.n])
    : ["House", "Deep House", "Progressive House", "Techno", "Tech House", "Trance", "Progressive Trance", "Disco", "Italo-Disco", "Electro", "Breakbeat", "Garage House", "Acid House", "Ambient", "Downtempo", "Euro House", "Hard Trance", "Minimal", "Balearic", "Boogie"].map(n => [n, null]);
  const draw = () => {
    const q = ($("#sf-q") && $("#sf-q").value || "").toLowerCase();
    $("#sf-styles").innerHTML = styleNames.filter(([n]) => !q || n.toLowerCase().includes(q) || f.styles.includes(n)).slice(0, 80)
      .map(([n, c]) => `<button class="opt${f.styles.includes(n) ? " on" : ""}" data-style="${esc(n)}">${esc(n)}${c ? `<small>${c.toLocaleString()}</small>` : ""}</button>`).join("");
  };
  sheet(`<h2>Filters</h2>
    ${DIG.src === "local" ? `<h3>Show</h3><div class="opts">${statuses.map(([v, t]) => `<button class="opt${f.status === v ? " on" : ""}" data-status="${v}">${t}</button>`).join("")}</div>
      <h3>Order</h3><div class="opts">${orders.map(([v, t]) => `<button class="opt${f.order === v ? " on" : ""}" data-order="${v}">${t}</button>`).join("")}</div>` : ""}
    ${DIG.src === "bc" ? `<h3>Order</h3><div class="opts">${[["top", "Best selling"], ["new", "New"], ["rec", "Recommended"]].map(([v, t]) => `<button class="opt${f.bc_sort === v ? " on" : ""}" data-bcsort="${v}">${t}</button>`).join("")}</div>` : ""}
    <h3>${DIG.src === "bc" ? "Tags" : "Styles"}${f.styles.length ? ` · ${f.styles.length} picked` : ""}</h3>
    <div class="field"><input type="text" id="sf-q" placeholder="Find a style" autocomplete="off"></div>
    <div class="opts stylelist" id="sf-styles" style="margin-top:10px"></div>
    ${DIG.src !== "bc" && DIG.src !== "ia" ? `<h3>Years</h3><div class="field"><input type="number" inputmode="numeric" id="sf-yf" placeholder="From" value="${esc(f.year_from)}"><input type="number" inputmode="numeric" id="sf-yt" placeholder="To" value="${esc(f.year_to)}"></div>
      <h3>Country</h3><div class="field"><input type="text" id="sf-c" placeholder="e.g. UK, Germany, Italy" value="${esc(f.country)}" autocomplete="off"></div>` : ""}
    <div class="sheet-foot"><button class="secondary" id="sf-clear">Clear</button><button class="primary" id="sf-go">Show records</button></div>`, b => {
    draw();
    $("#sf-q").addEventListener("input", draw);
    b.onclick = e => {
      const t = e.target.closest("button"); if (!t) return;
      if (t.dataset.style) { const n = t.dataset.style; f.styles = f.styles.includes(n) ? f.styles.filter(x => x !== n) : [...f.styles, n]; draw(); b.querySelector("h3:nth-of-type(" + (DIG.src === "local" ? 3 : DIG.src === "bc" ? 2 : 1) + ")"); return; }
      if (t.dataset.status) { f.status = t.dataset.status; b.querySelectorAll("[data-status]").forEach(x => x.classList.toggle("on", x === t)); return; }
      if (t.dataset.order) { f.order = t.dataset.order; b.querySelectorAll("[data-order]").forEach(x => x.classList.toggle("on", x === t)); return; }
      if (t.dataset.bcsort) { f.bc_sort = t.dataset.bcsort; b.querySelectorAll("[data-bcsort]").forEach(x => x.classList.toggle("on", x === t)); return; }
      if (t.id === "sf-clear") { Object.assign(f, { styles: [], status: "all", year_from: "", year_to: "", country: "" }); b.querySelectorAll("input").forEach(i => i.value = ""); b.querySelectorAll("[data-status]").forEach(x => x.classList.toggle("on", x.dataset.status === "all")); draw(); return; }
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
function isPlaying(aid, vid) { const c = cur(); return !!c && (c.rel ? c.rel.id : c.aid) == aid && (c.v ? c.v.id : c.vid) == vid; }
function playList(list, i) {
  PL.q = list.slice(); PL.i = -1;
  if (PL.shuffle) { const first = PL.q.splice(i, 1)[0]; for (let k = PL.q.length - 1; k > 0; k--) { const j = Math.floor(Math.random() * (k + 1)); [PL.q[k], PL.q[j]] = [PL.q[j], PL.q[k]]; } PL.q.unshift(first); i = 0; }
  playAt(i);
}
function queueNext(t) { if (PL.i < 0) return playList([t], 0); PL.q.splice(PL.i + 1, 0, t); paintQueue(); }
async function playAt(i) {
  if (i < 0 || i >= PL.q.length) { stop(); return; }
  PL.i = i; PL.loggedPlay = false; clearTimeout(PL.skimT);
  let t = PL.q[i];
  if (!t.rel) {                                     // a like: load its record to know how it can play
    try {
      const rel = await release(t.aid, false);
      const v = (rel.videos || []).find(x => x.id === t.vid);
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
function next(auto) { if (PL.i + 1 < PL.q.length) playAt(PL.i + 1); else { PL.playing = false; paintPlayer(); if (!auto) toast("End of the list", 1200); } }
function prev() { if (time() > 4 || PL.i <= 0) seek(0); else playAt(PL.i - 1); }
function time() { return PL.kind === "yt" ? (PL.yt && PL.ytReady && PL.yt.getCurrentTime ? PL.yt.getCurrentTime() : 0) : au.currentTime; }
function dur() { return PL.kind === "yt" ? (PL.yt && PL.ytReady && PL.yt.getDuration ? PL.yt.getDuration() : 0) : (au.duration || 0); }
function seek(s) { if (PL.kind === "yt") { if (PL.yt && PL.ytReady) PL.yt.seekTo(s, true); } else au.currentTime = s; }
function togglePlay() {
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
  $("#p-tools").innerHTML = tools.join("");
}
function paintQueue() {
  const up = PL.q.slice(PL.i + 1, PL.i + 31);
  $("#p-queue").innerHTML = up.map((t, k) => {
    const title = t.v ? trackName(t.v) : t.title, artist = t.rel ? (t.v.artist || t.rel.artist) : t.artist, cover = t.rel ? t.rel.cover : t.cover;
    return `<li><div class="row" data-qi="${PL.i + 1 + k}"><img class="cov" loading="lazy" src="${esc(cover || "")}" alt="" onerror="this.style.visibility='hidden'"><span class="txt"><span class="t">${esc(title)}</span><span class="s">${esc(artist)}</span></span></div></li>`;
  }).join("") || `<li class="more">Nothing after this one</li>`;
}
function markPlaying() { if (UI.tab === "likes" && !UI.pages.length) paintLikes(); if (UI.pages.length) document.querySelectorAll("#page .trk").forEach(t => t.classList.remove("playing")); }
setInterval(() => {
  if (PL.i < 0) return;
  const t = time(), d = dur();
  $("#mini-prog").style.width = d ? (t / d * 100) + "%" : "0";
  if (!$("#player").hidden && !PL.dragging) { $("#p-seek").value = d ? Math.round(t / d * 1000) : 0; $("#p-t").textContent = mmss(t); $("#p-d").textContent = d ? "-" + mmss(d - t) : ""; }
}, 500);
$("#p-seek").addEventListener("input", () => { PL.dragging = true; const d = dur(); $("#p-t").textContent = mmss($("#p-seek").value / 1000 * d); });
$("#p-seek").addEventListener("change", () => { PL.dragging = false; seek($("#p-seek").value / 1000 * dur()); });
$("#mini-play").onclick = togglePlay; $("#p-play").onclick = togglePlay;
$("#mini-next").onclick = () => next(); $("#p-next").onclick = () => next(); $("#p-prev").onclick = prev;
$("#mini-like").onclick = () => { const c = cur(); if (c && c.rel) toggleLike(c.rel, c.v); };
$("#p-like").onclick = $("#mini-like").onclick;
$("#p-shuffle").onclick = () => {
  PL.shuffle = !PL.shuffle; store.set("shuffle", PL.shuffle);
  if (PL.shuffle && PL.i >= 0) { const rest = PL.q.splice(PL.i + 1); for (let k = rest.length - 1; k > 0; k--) { const j = Math.floor(Math.random() * (k + 1)); [rest[k], rest[j]] = [rest[j], rest[k]]; } PL.q.push(...rest); paintQueue(); }
  paintPlayer(); toast(PL.shuffle ? "Shuffle on" : "Shuffle off", 1000);
};
$("#p-skim").onclick = () => { PL.skim = !PL.skim; store.set("skim", PL.skim); if (!PL.skim) clearTimeout(PL.skimT); paintPlayer(); toast(PL.skim ? "Skim: 40 seconds of each track" : "Skim off", 1500); };
function openPlayer() { $("#player").hidden = false; document.body.classList.remove("yt-hidden"); if (PL.kind !== "yt") document.body.classList.add("yt-hidden"); paintPlayer(); paintQueue(); }
function closePlayer() { $("#player").hidden = true; if (PL.kind === "yt") document.body.classList.add("yt-hidden"); }
$("#mini-open").onclick = openPlayer;
$("#p-close").onclick = closePlayer;
$("#p-rel").onclick = () => { const c = cur(); if (c && c.rel) { closePlayer(); openRelease(c.rel.id, "Now playing"); } };
let pY = null;
$("#player").addEventListener("touchstart", e => { pY = $("#player").scrollTop <= 0 && !e.target.closest("input") ? e.touches[0].clientY : null; }, { passive: true });
$("#player").addEventListener("touchend", e => { if (pY != null && e.changedTouches[0].clientY - pY > 110) closePlayer(); pY = null; });
$("#p-queue").onclick = e => { const r = e.target.closest("[data-qi]"); if (r) playAt(+r.dataset.qi); };
$("#p-tools").onclick = e => {
  const b = e.target.closest("[data-t]"); if (!b) return;
  const c = cur(); if (!c || !c.rel) return;
  const t = b.dataset.t, pos = time();
  if (t === "src") { PL.prefer[c.v.id] = PL.kind === "file" ? "yt" : "file"; playAt(PL.i).then(() => setTimeout(() => seek(pos), 900)); }
  if (t === "grab") grab(c.rel, c.v).then(paintPlayer);
  if (t === "del") { if (!armed(b, "Tap again to delete")) return; deleteFile(c.rel, c.v); }
  if (t === "rel") { closePlayer(); openRelease(c.rel.id, "Now playing"); }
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

// ================================================================ Downloads
const DL = { j: null, sig: "", quality: null };
const WANTED = ["queued", "waiting", "searching", "check", "choose", "notfound", "failed"];
const GROUPS = [
  ["check", "To check", "Downloaded, but Digger isn't sure it's the right track", ["check", "choose"], "warn"],
  ["notfound", "Not found", "Not on Soulseek yet, or nothing matched", ["notfound", "failed"], "bad"],
  ["quality", "Quality problems", "Low bitrate, fake lossless and the rest", null, "bad"],
  ["locked", "Locked", "People who have them, but only for friends", null, "acc"],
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
    <ul class="groups">${GROUPS.map(([k, t, s, , tone]) => { const n = groupItems(k).length; return `<li><button class="grp" data-grp="${k}"><i class="dot ${n && tone ? tone : ""}"></i><span class="lbl">${t}<small>${s}</small></span><span class="n">${n.toLocaleString()}</span>${icon("chev")}</button></li>`; }).join("")}</ul>
    <p class="more"><a href="/?desktop=1" style="color:var(--t2)">Open the full version</a></p>`;
}
$("#dl-body").onclick = async e => {
  const g = e.target.closest("[data-grp]");
  if (g) return openGroup(g.dataset.grp);
  if (e.target.closest("#dl-pause")) { await api("/api/queue_pause", { paused: !DL.j.paused }).catch(() => {}); loadDL(true); }
};
function jobRow(x) {
  const q = (x.quality || []);
  const status = { queued: "Waiting its turn", waiting: x.not_before ? "Next try " + new Date(x.not_before * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "Waiting", searching: "Searching", downloading: `Downloading ${Math.round(x.progress || 0)}%`, verifying: "Checking", check: "To check", choose: "Pick a copy", notfound: "Not found", failed: "Failed", done: "Done" }[x.status] || x.status;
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
function jobMenu(id) {
  const x = ((DL.j && DL.j.items) || []).find(i => i.id === id); if (!x) return;
  const acts = [];
  const add = (a, t, s, cls = "") => acts.push(`<li><button data-act="${a}" class="${cls}"><span>${t}${s ? `<small>${s}</small>` : ""}</span></button></li>`);
  if (x.path && ["done", "check"].includes(x.status)) add("playfile", "Play the file", "Hear what was downloaded");
  if (x.status === "check") { add("right", "It's right", "Keep it and file it"); add("reject", "It's wrong", "Delete it, never take it again, look for another", "danger"); }
  if (x.status === "done" && (x.quality || []).length) { add("better", "Find a better copy", "This one stays until a better one arrives"); add("right", "It's fine as it is"); }
  if (["notfound", "failed", "waiting", "cancelled"].includes(x.status)) add("retry", "Search again now");
  if (["notfound", "failed", "check"].includes(x.status) && x.kind === "track") add("by_sound", "Find it inside its release, by sound");
  if (["notfound", "failed", "cancelled"].includes(x.status)) add("buy", "Where to buy it");
  if (x.user) add("msg", `Message ${esc(x.user)}`, "The person it came from");
  if (["queued", "waiting", "searching", "downloading", "verifying", "notfound", "failed"].includes(x.status)) add("cancel", "Stop trying", "", "danger");
  sheet(`<h2>${esc(x.title || x.release)}</h2><p class="hint">${esc(x.artist)}${x.error ? " · " + esc(x.error) : ""}</p><ul class="menu">${acts.join("")}</ul>`, b => b.onclick = async e => {
    const a = e.target.closest("[data-act]"); if (!a) return;
    const act = a.dataset.act;
    if (act === "reject" && !armed(a, "Tap again: delete it")) return;
    closeSheet();
    if (act === "playfile") { const rel = { id: x.album_id, title: x.release, artist: x.artist, cover: x.cover }; PL.q = [{ rel, v: { id: x.video_id, title: x.title, file: {} } }]; PL.i = 0; startAudio(`/media/q/${x.id}`, "file"); paintPlayer(); paintQueue(); return; }
    if (act === "msg") return openThread(x.user);
    if (act === "buy") return buyPages(x);
    try { const r = await api(`/api/queue/${x.id}/${act}`, {}); if (r && r.error) throw new Error(r.error); toast({ right: "Kept", reject: "Deleted - looking for another", retry: "Searching again", by_sound: "Fetching the release to find it by sound", better: "Looking for a better copy", cancel: "Stopped" }[act] || "Done", 1800); }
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
        <li><button class="danger" data-qact="fix">${icon("trash")}<span>${x.digger ? "Delete and find a better copy" : "Move it to the Trash"}<small>${x.digger ? "Never this same file again" : "Digger didn't download it, so it can't look for another"}</small></span></button></li></ul>`, b => b.onclick = async e2 => {
      const a = e2.target.closest("[data-qact]"); if (!a) return;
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
const MSG = { convs: [] };
async function loadMsgs() {
  try { const j = await api("/api/messages"); MSG.convs = j.convs || []; } catch (e) { $("#msg-list").innerHTML = `<li class="empty">${esc(e.message)}</li>`; return; }
  const unread = MSG.convs.reduce((a, v) => a + (v.unread || 0), 0);
  $("#b-msg").hidden = !unread; $("#b-msg").textContent = unread;
  if (UI.tab !== "msg") return;
  $("#msg-status").textContent = MSG.convs.length ? `${MSG.convs.length} conversation${MSG.convs.length === 1 ? "" : "s"}${unread ? ` · ${unread} unread` : ""}` : "";
  if (UI.pages.length) return;
  $("#msg-list").innerHTML = MSG.convs.map(v => `<li><div class="row" data-user="${esc(v.user)}">
      <span class="txt"><span class="t">${esc(v.user)}${v.banned ? `<span class="tag ${v.banned.kind === "banned" ? "bad" : "warn"}">${v.banned.kind === "banned" ? "banned you" : "warned you"}</span>` : ""}${v.unread ? `<span class="tag acc">${v.unread} new</span>` : ""}</span>
      <span class="s">${v.last_in ? "" : "You: "}${esc(v.last || "")}</span></span>
      <span class="meta">${v.last_at ? ago(v.last_at) : ""}</span></div></li>`).join("") || `<li class="empty">No Soulseek messages yet.</li>`;
}
$("#msg-list").onclick = e => { const r = e.target.closest("[data-user]"); if (r) openThread(r.dataset.user); };
function openThread(user) {
  openPage(user, async body => {
    body.innerHTML = '<p class="empty">Loading…</p>';
    let j;
    try { j = await api("/api/messages?user=" + encodeURIComponent(user)); } catch (e) { body.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    const got = (j.downloads || []).slice(0, 3);
    body.innerHTML = `${got.length ? `<p class="info">From them: ${got.map(d => esc(`${d.artist} - ${d.title}`)).join(" · ")}${(j.downloads || []).length > 3 ? ` and ${(j.downloads || []).length - 3} more` : ""}</p>` : ""}
      <div class="thread">${(j.messages || []).map(m => `<div class="bub ${m.in ? "in" : "out"}">${esc(m.text)}<time>${new Date(m.at * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</time></div>`).join("") || '<p class="empty">No messages yet.</p>'}</div>
      <div class="compose"><textarea id="m-text" rows="1" placeholder="Message ${esc(user)}"></textarea><button class="send" id="m-send" aria-label="Send" disabled>${icon("send")}</button></div>`;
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
