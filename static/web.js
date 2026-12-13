// ------------------------------------------------------------ DJ web page
// Seeds -> a run (ranked DJs and records, saved) -> walk the web: a record -> who plays it -> what they play -> ...
const WEB = { seeds: JSON.parse(localStorage.getItem("webSeeds") || "[]"), runs: [], run: null, tab: "records", trail: [], poll: null, blocked: [] };
const wsave = () => localStorage.setItem("webSeeds", JSON.stringify(WEB.seeds));
const IC = {
  play: '<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4l13 8-13 8z"/></svg>',
  who: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="9" cy="8" r="3"/><circle cx="17" cy="10" r="2.5"/><path d="M3 20c0-3.3 2.7-6 6-6s6 2.7 6 6M15 20c0-2.2 1-4 3-4s3 1.8 3 4"/></svg>',
  plus: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
  block: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M6.5 6.5l11 11"/></svg>',
  x: '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  back: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>',
  link: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6"/></svg>',
};

function webPage(on) {
  document.body.classList.toggle("web-page", on);
  $("#webpage").hidden = !on;
  if (on) { webPaintSeeds(); webLoadRuns(); }
  else clearTimeout(WEB.poll);
}
for (const id of ["btn-dl", "btn-settings", "btn-msg"]) { const b = $("#" + id); if (b) b.addEventListener("click", () => { if (document.body.classList.contains("web-page")) { webPage(false); railMark(); } }, true); }

// ---- seeds
function webPaintSeeds() {
  $("#wp-seeds").innerHTML = WEB.seeds.map(s => `<span class="wp-seed">${esc(s)}<button type="button" data-unseed="${esc(s)}" aria-label="Remove ${esc(s)}">${IC.x}</button></span>`).join("");
  $("#wp-go").disabled = !WEB.seeds.length;
  $("#wp-go").textContent = WEB.seeds.length ? `Run with ${WEB.seeds.length} DJ${WEB.seeds.length > 1 ? "s" : ""}` : "Run";
}
function addSeed(name, quiet) {
  name = (name || "").trim(); if (!name) return;
  if (!WEB.seeds.some(s => s.toLowerCase() === name.toLowerCase())) WEB.seeds.push(name);
  wsave(); webPaintSeeds(); if (!quiet) toast(`${name} added to the next run`);
}
$("#wp-seed-in").addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); addSeed(e.target.value, true); e.target.value = ""; }
});
$("#wp-seed-in").addEventListener("change", e => { if (e.target.value && [...$("#wp-dj-list").options].some(o => o.value === e.target.value)) { addSeed(e.target.value, true); e.target.value = ""; } });
let wdt;
$("#wp-seed-in").addEventListener("input", e => {
  clearTimeout(wdt); const q = e.target.value.trim(); if (q.length < 2) return;
  wdt = setTimeout(async () => { try { const j = await api("/api/web/djs?q=" + encodeURIComponent(q)); $("#wp-dj-list").innerHTML = j.names.map(n => `<option value="${esc(n)}">`).join(""); } catch {} }, 250);
});
$("#wp-seeds").addEventListener("click", e => { const b = e.target.closest("[data-unseed]"); if (!b) return; WEB.seeds = WEB.seeds.filter(s => s !== b.dataset.unseed); wsave(); webPaintSeeds(); });
$("#wp-clear").onclick = () => { WEB.seeds = []; wsave(); webPaintSeeds(); };
$("#wp-new").addEventListener("submit", async e => {
  e.preventDefault();
  const v = $("#wp-seed-in").value.trim(); if (v) { addSeed(v, true); $("#wp-seed-in").value = ""; }
  if (!WEB.seeds.length) return;
  try { const j = await api("/api/web/run", { seeds: WEB.seeds }); if (j.error) return toast(j.error); await webLoadRuns(); webOpenRun(j.id); }
  catch (err) { toast("Couldn't start: " + err.message); }
});

// ---- runs
async function webLoadRuns() {
  let j; try { j = await api("/api/web/runs"); } catch { return; }
  WEB.runs = j.runs; WEB.blocked = j.blocked || [];
  $("#wp-runs").innerHTML = WEB.runs.length ? WEB.runs.map(r => `<button type="button" class="wp-run ${WEB.run && WEB.run.id === r.id ? "on" : ""}" data-run="${r.id}">
      <b>${esc(r.name)}</b><span class="muted small">${r.status === "running" || r.status === "updating" ? `<span class="wp-dot"></span>${esc(r.progress || "")}` : esc(r.progress || "")}</span></button>`).join("")
    : `<p class="muted small">None yet.</p>`;
  $("#wp-blocked-n").textContent = WEB.blocked.length || "";
  $("#wp-blocked").innerHTML = WEB.blocked.length ? WEB.blocked.map(n => `<span class="wp-seed neg">${esc(n)}<button type="button" data-unblock="${esc(n)}" aria-label="Unblock ${esc(n)}">${IC.x}</button></span>`).join("")
    : `<p class="muted small">Block a DJ to leave them out of every run.</p>`;
  if (!WEB.run && WEB.runs.length && document.body.classList.contains("web-page")) webOpenRun(WEB.runs[0].id);
}
$("#wp-runs").addEventListener("click", e => { const b = e.target.closest("[data-run]"); if (b) webOpenRun(+b.dataset.run); });
$("#wp-blocked").addEventListener("click", async e => { const b = e.target.closest("[data-unblock]"); if (!b) return; await api("/api/web/block", { name: b.dataset.unblock, on: false }); webLoadRuns(); if (WEB.run) webOpenRun(WEB.run.id); });

async function webOpenRun(id, quiet) {
  clearTimeout(WEB.poll);
  let r; try { r = await api("/api/web/run/" + id); } catch (e) { return toast(e.message); }
  if (quiet && WEB.run && WEB.run.id === id && JSON.stringify([r.status, r.progress, r.records.length, r.djs.length]) === WEB.sig) { WEB.run = r; return webPollAgain(id); }
  WEB.sig = JSON.stringify([r.status, r.progress, (r.records || []).length, (r.djs || []).length]);
  if (quiet && r.status !== "running" && WEB.run && WEB.run.id === id) {          // keep the scroll and tab while it fills in
    WEB.run = r; const L = $("#wp-list"), top = L ? $("#wp-main").scrollTop : 0;
    webPaintRun(); $("#wp-main").scrollTop = top; return webPollAgain(id);
  }
  WEB.run = r;
  document.querySelectorAll(".wp-run").forEach(b => b.classList.toggle("on", +b.dataset.run === id));
  webPaintRun();
  if (r.status === "running" || r.status === "updating") WEB.poll = setTimeout(async () => { await webLoadRuns(); if (WEB.run && WEB.run.id === id) webOpenRun(id, true); }, 3000);
}
function webPollAgain(id) {
  clearTimeout(WEB.poll);
  if (WEB.run.status === "running" || WEB.run.status === "updating") WEB.poll = setTimeout(async () => { await webLoadRuns(); if (WEB.run && WEB.run.id === id) webOpenRun(id, true); }, 3000);
}
function webPaintRun() {
  const r = WEB.run, M = $("#wp-main");
  if (!r) { M.innerHTML = ""; return; }
  const running = r.status === "running";
  M.innerHTML = `<header class="wp-head">
      <div class="wp-title"><h2 id="wp-name" title="Click to rename" tabindex="0">${esc(r.name)}</h2>
        <div class="wp-seedline">${r.seeds.map(s => `<button type="button" class="wp-chip" data-dj="${esc(s)}">${esc(s)}</button>`).join("")}</div></div>
      <div class="wp-actions">
        ${running ? "" : `<button type="button" class="primary" id="wp-dig" ${r.records && r.records.length ? "" : "disabled"}>${IC.play} Dig these ${r.records ? r.records.length : 0} records</button>`}
        ${running ? "" : `<button type="button" id="wp-more" ${r.status === "updating" ? "disabled" : ""} title="Search MixesDB for the records the seeds share most, to find other DJs who play them">Find more DJs</button>`}
        <button type="button" id="wp-reseed">Use these seeds</button>
        <button type="button" class="ghost" id="wp-del" aria-label="Delete run">Delete</button>
      </div>
    </header>
    ${running || r.status === "updating" ? `<div class="wp-progress"><span class="wp-dot"></span>${esc(r.progress || "Working…")}</div>` : (r.missing && r.missing.length ? `<div class="wp-note muted small">No sets found for ${esc(r.missing.join(", "))}: check the spelling (MixesDB's name for them).</div>` : "")}
    ${running ? "" : `<div class="wp-tabs" role="tablist"><button type="button" role="tab" data-tab="djs" class="${WEB.tab === "djs" ? "on" : ""}">DJs <span class="muted">${r.djs.length}</span></button><button type="button" role="tab" data-tab="records" class="${WEB.tab === "records" ? "on" : ""}">Records <span class="muted">${r.records.length}</span></button></div>
    <div class="wp-list" id="wp-list"></div>`}`;
  if (!running) webPaintList();
}
function djRow(d, i, max) {
  const blocked = WEB.blocked.includes(d.name);
  return `<div class="wp-row" data-dj="${esc(d.name)}">
    <span class="wp-rank num">${i + 1}</span>
    <div class="wp-cell"><button type="button" class="wp-name" data-open-dj="${esc(d.name)}">${esc(d.name)}</button>
      <div class="muted small ell">${d.shared} of their ${d.total} records are in the web · ${esc((d.seeds || []).join(", "))}</div>
      ${d.top && d.top.length ? `<div class="muted small ell wp-top">${esc(d.top.slice(0, 3).join(" · "))}</div>` : ""}</div>
    <span class="wp-bar" title="Score ${d.score}"><i style="width:${Math.max(4, Math.round(100 * d.score / (max || 1)))}%"></i></span>
    <div class="wp-acts"><button type="button" class="wp-ib" data-seed="${esc(d.name)}" title="Add to the next run">${IC.plus}<span>Seed</span></button>
      <button type="button" class="wp-ib ${blocked ? "on" : ""}" data-block="${esc(d.name)}" title="${blocked ? "Unblock" : "Leave out of every run"}">${IC.block}</button></div></div>`;
}
function recRow(t, i, extra) {
  return `<div class="wp-row rec" data-k="${i}">
    <button type="button" class="wp-play" data-play="${i}" aria-label="Play ${esc(t.artist)} – ${esc(t.title)}">${IC.play}</button>
    <div class="wp-cell"><div class="ell"><b>${esc(t.artist)}</b> – ${esc(t.title)}</div>
      <div class="muted small ell">${esc(t.label || "")}${extra ? (t.label ? " · " : "") + extra : ""}</div></div>
    <div class="wp-acts"><button type="button" class="wp-ib" data-who="${i}" title="Who else plays this">${IC.who}<span>Who plays it</span></button></div></div>`;
}
function webPaintList() {
  const r = WEB.run, L = $("#wp-list"); if (!L) return;
  if (WEB.tab === "djs") {
    const max = r.djs.length ? r.djs[0].score : 1;
    L.innerHTML = r.djs.length ? r.djs.map((d, i) => djRow(d, i, max)).join("") : `<p class="muted pad">No other DJs yet. Use Who plays it on records you like, or Find more DJs for a broad sweep.</p>`;
  } else {
    WEB.list = r.records;
    const many = (r.seeds || []).length > 1;
    L.innerHTML = r.records.length ? r.records.map((t, i) => recRow(t, i, t.plays != null
      ? [many ? (t.seeds > 1 ? `${t.seeds} of the seeds` : esc(t.players[0] || "")) : "", t.plays > 1 ? `played ${t.plays}×` : ""].filter(Boolean).join(" · ")
      : `${t.players.length} DJs${t.seeds ? ` (${t.seeds} seed${t.seeds > 1 ? "s" : ""})` : ""}`)).join("") : `<p class="muted pad">No records yet.</p>`;
    L.querySelectorAll(".wp-row.rec").forEach(el => { const t = r.records[+el.dataset.k]; el.title = "Played by " + t.players.join(", "); });
  }
}

// ---- the trail: record -> who plays it -> what they play -> ...
async function trailPush(step) {
  WEB.trail.push(step); trailPaint(true);
  try {
    step.data = step.kind === "dj" ? await api("/api/web/dj?name=" + encodeURIComponent(step.name))
      : await api("/api/web/record?" + new URLSearchParams({ artist: step.t.artist, title: step.t.title }));
  } catch (e) { step.data = { error: e.message }; }
  if (WEB.trail[WEB.trail.length - 1] === step) trailPaint();
}
function trailPaint(loading) {
  const T = $("#wp-trail"), step = WEB.trail[WEB.trail.length - 1];
  T.hidden = !step; document.body.classList.toggle("web-trail", !!step);
  if (!step) return;
  const crumbs = WEB.trail.map((s, i) => `<button type="button" class="wp-crumb ${i === WEB.trail.length - 1 ? "on" : ""}" data-crumb="${i}">${esc(s.kind === "dj" ? s.name : s.t.title)}</button>`).join('<span class="muted">›</span>');
  let body = "";
  const d = step.data;
  if (!d) body = `<div class="wp-progress"><span class="wp-dot"></span>${step.kind === "dj" ? `Reading ${esc(step.name)}'s sets on MixesDB…` : "Looking on MixesDB for sets with this record…"}<div class="muted small">A few seconds the first time; remembered for a month after that.</div></div>`;
  else if (d.error) body = `<p class="muted pad">${esc(d.error)}</p>`;
  else if (step.kind === "dj") {
    WEB.tlist = d.records;
    const blocked = WEB.blocked.includes(d.name);
    body = `<div class="wp-th"><h3>${esc(d.name)}</h3><div class="row">
        <button type="button" class="wp-ib" data-seed="${esc(d.name)}">${IC.plus}<span>Seed</span></button>
        <button type="button" class="wp-ib ${blocked ? "on" : ""}" data-block="${esc(d.name)}">${IC.block}<span>${blocked ? "Blocked" : "Block"}</span></button></div>
        <p class="muted small">${d.mixes.length} sets · ${d.records.length} records${d.records.length ? " · most played first" : ""} · from MixesDB (a run also reads NTS and Mixcloud)</p></div>
      ${d.records.length ? d.records.slice(0, 300).map((t, i) => recRow(t, "t" + i, `${t.plays > 1 ? `played ${t.plays}× · ` : ""}${t.others ? `${t.others} other DJ${t.others > 1 ? "s" : ""}` : "only them so far"}`)).join("") : `<p class="muted pad">No sets with tracklists found for this name.</p>`}
      ${d.mixes.length ? `<h4>Sets</h4>${d.mixes.slice(0, 60).map(m => `<a class="wp-mix" href="${esc(m.url)}" target="_blank" rel="noopener">${IC.link}<span class="ell">${esc(m.title)}</span><span class="muted small">${esc(m.source)}</span></a>`).join("")}` : ""}`;
  } else {
    body = `<div class="wp-th"><h3>${esc(d.record.artist)} – ${esc(d.record.title)}</h3>
        <div class="row"><button type="button" class="primary wp-ib" data-play-rec="1">${IC.play}<span>Play</span></button>
          ${d.djs.filter(x => !x.blocked).length ? `<button type="button" class="wp-ib" data-seed-all="1" title="Add every DJ who plays this to the next run">${IC.plus}<span>Seed all ${d.djs.filter(x => !x.blocked).length}</span></button>
          <button type="button" class="wp-ib" data-run-from="1" title="Start a run from the DJs who play this">${IC.who}<span>Run from these DJs</span></button>` : ""}</div>
        <p class="muted small">${d.djs.length} DJs in ${d.mixes.length} sets</p></div>
      ${d.djs.map(x => `<div class="wp-row" data-dj="${esc(x.name)}"><div class="wp-cell"><button type="button" class="wp-name" data-open-dj="${esc(x.name)}">${esc(x.name)}</button>
          <div class="muted small">${x.sets} set${x.sets > 1 ? "s" : ""}${x.blocked ? " · blocked" : ""}</div></div>
          <div class="wp-acts"><button type="button" class="wp-ib" data-seed="${esc(x.name)}" title="Add to the next run">${IC.plus}<span>Seed</span></button></div></div>`).join("") || `<p class="muted pad">Nobody else found yet.</p>`}
      ${d.mixes.length ? `<h4>Sets</h4>${d.mixes.slice(0, 60).map(m => `<a class="wp-mix" href="${esc(m.url)}" target="_blank" rel="noopener">${IC.link}<span class="ell">${esc(m.title)}</span><span class="muted small">${esc((m.djs || []).join(", "))}</span></a>`).join("")}` : ""}`;
  }
  T.innerHTML = `<div class="wp-trail-top"><button type="button" class="ghost icon" id="wp-back" aria-label="Back">${IC.back}</button><nav class="wp-crumbs">${crumbs}</nav>
    <button type="button" class="ghost icon" id="wp-close" aria-label="Close">${IC.x}</button></div><div class="wp-trail-body">${body}</div>`;
}

// ---- playing a record (made into a one-track Digger record, matched on YouTube when it plays)
async function webPlay(t) {
  try {
    const j = await api("/api/web/album", t);
    const rel = await getRelease(j.id);
    const v = rel.videos[0]; if (!v) return toast("Nothing to play");
    S.rel = rel; S.vidx = 0; P.playSecs = 0; P.force = null;
    P.load(rel, v);
    $("#np-cover").style.visibility = "hidden";
    $("#np-title").textContent = `${t.artist} — ${t.title}`; $("#np-sub").textContent = t.label || "DJ web";
    S.shown = rel; renderDeck();
  } catch (e) { toast("Couldn't play: " + e.message); }
}

// ---- one click handler for the page
$("#webpage").addEventListener("click", async e => {
  const t = e.target.closest("button, a"); if (!t) return;
  const ds = t.dataset;
  const recOf = k => String(k).startsWith("t") ? WEB.tlist[+String(k).slice(1)] : WEB.run.records[+k];
  if (ds.tab) { WEB.tab = ds.tab; document.querySelectorAll(".wp-tabs button").forEach(b => b.classList.toggle("on", b === t)); return webPaintList(); }
  if (ds.openDj || (ds.dj && t.classList.contains("wp-chip"))) return trailPush({ kind: "dj", name: ds.openDj || ds.dj });
  if (ds.who != null) return trailPush({ kind: "rec", t: recOf(ds.who) });
  if (ds.play != null) return webPlay(recOf(ds.play));
  if (ds.playRec) { const s = WEB.trail[WEB.trail.length - 1]; return webPlay(s.data.record); }
  if (ds.seed) return addSeed(ds.seed);
  if (ds.seedAll || ds.runFrom) {
    const s = WEB.trail[WEB.trail.length - 1], names = s.data.djs.filter(x => !x.blocked).map(x => x.name);
    if (ds.seedAll) { names.forEach(n => addSeed(n, true)); return toast(`${names.length} DJs added to the next run`); }
    try { const j = await api("/api/web/run", { seeds: names, name: `Who plays ${s.data.record.title}` }); WEB.trail = []; trailPaint(); await webLoadRuns(); return webOpenRun(j.id); }
    catch (err) { return toast(err.message); }
  }
  if (ds.block) {
    const on = !WEB.blocked.includes(ds.block);
    const j = await api("/api/web/block", { name: ds.block, on }); WEB.blocked = j.blocked;
    toast(on ? `${ds.block} left out of runs` : `${ds.block} back in`);
    webLoadRuns(); if (WEB.run && WEB.run.status !== "running") { webPaintList(); } if (WEB.trail.length) trailPaint();
    return;
  }
  if (ds.crumb != null) { WEB.trail = WEB.trail.slice(0, +ds.crumb + 1); return trailPaint(); }
  if (t.id === "wp-back") { WEB.trail.pop(); return trailPaint(); }
  if (t.id === "wp-close") { WEB.trail = []; return trailPaint(); }
  if (t.id === "wp-more") { t.disabled = true; const j = await api("/api/web/more", { id: WEB.run.id }); if (j.error) { t.disabled = false; return toast(j.error); } WEB.tab = "djs"; return webOpenRun(WEB.run.id); }
  if (t.id === "wp-reseed") { WEB.seeds = WEB.run.seeds.slice(); wsave(); webPaintSeeds(); $("#wp-seed-in").focus(); return toast("Seeds copied: add or remove, then Run"); }
  if (t.id === "wp-del") { await api("/api/web/delete", { id: WEB.run.id }); WEB.run = null; $("#wp-main").innerHTML = ""; return webLoadRuns(); }
  if (t.id === "wp-dig") {
    t.disabled = true;
    try {
      const j = await api("/api/web/source", { id: WEB.run.id });
      const list = await api("/api/sources");
      $("#source").innerHTML = `<option value="">All sources</option>` + list.map(s => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
      if (FAC) FAC.sources = list;
      webPage(false);
      if (S.mode !== "local") { S.mode = "local"; }
      S.f.source = String(j.source); $("#source").value = String(j.source);
      syncFilters(); load(); railMark();
      toast(`${j.n} records in Dig: playing through them works like any list`);
    } catch (err) { toast(err.message); t.disabled = false; }
  }
});
$("#webpage").addEventListener("dblclick", e => { if (e.target.id !== "wp-name") return; });
$("#webpage").addEventListener("click", e => {
  if (e.target.id !== "wp-name") return;
  const h = e.target; h.contentEditable = "true"; h.focus();
  document.getSelection().selectAllChildren(h);
  const done = async () => { h.contentEditable = "false"; const n = h.textContent.trim(); if (n && n !== WEB.run.name) { await api("/api/web/rename", { id: WEB.run.id, name: n }); WEB.run.name = n; webLoadRuns(); } };
  h.addEventListener("blur", done, { once: true });
  h.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); h.blur(); } if (ev.key === "Escape") { h.textContent = WEB.run.name; h.blur(); } });
});
