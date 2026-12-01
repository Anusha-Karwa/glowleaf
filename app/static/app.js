/* Glowleaf Creator Studio: single-page dashboard. No build step, no framework.
   The browser keeps each campaign as a signed snapshot (see app/snapshot.py) and sends it with
   every action; the server returns the updated snapshot and a full plain-English view. */
"use strict";

const $app = document.getElementById("app");
const $drawer = document.getElementById("drawer-root");
const mem = {};                       // fallback store if localStorage is unavailable
const ui = { tab: "overview", filter: "all", q: "", open: null, auto: null, busy: false };

// ------------------------------------------------------------------ storage
const store = {
  get(k) { try { const v = localStorage.getItem(k); return v === null ? mem[k] ?? null : v; } catch { return mem[k] ?? null; } },
  set(k, v) { mem[k] = v; try { localStorage.setItem(k, v); } catch { /* full or blocked: memory only */ } },
  del(k) { delete mem[k]; try { localStorage.removeItem(k); } catch {} },
};
let STORAGE = "browser";
let EMAIL = "sandbox", SENDER = null;     // "live": real emails to the roster's addresses, real replies             // "database" when the server has Neon configured (see /api/config)
const index = () => { try { return JSON.parse(store.get("gl.index") || "[]"); } catch { return []; } };
async function listCampaigns() {
  if (STORAGE === "database") return (await api("/api/campaigns")).campaigns.map(c => ({ ...c, status_label: STATUS_LABEL[c.status] || c.status }));
  return index();
}
const STATUS_LABEL = { PREFLIGHT: "Ready to launch", RUNNING: "Outreach running", PAUSED: "Paused", REJECTED: "File rejected", COMPLETE: "Complete" };
function saveCampaign(id, snapshot, view) {
  if (STORAGE === "database") return;   // the server already saved it
  store.set("gl.snap." + id, snapshot);
  store.set("gl.view." + id, JSON.stringify(view));
  const list = index().filter(c => c.id !== id);
  list.unshift({ id, title: view.title, file: view.filename, status: view.status, status_label: view.status_label,
                 groups: view.groups, committed: view.budget.committed, updated: new Date().toISOString() });
  store.set("gl.index", JSON.stringify(list.slice(0, 30)));
}
async function loadCampaign(id) {
  if (STORAGE === "database") {
    try { const r = await api("/api/campaigns/" + encodeURIComponent(id)); return { snapshot: null, view: r.view }; }
    catch { return null; }
  }
  const snap = store.get("gl.snap." + id), v = store.get("gl.view." + id);
  if (!snap || !v) return null;
  try { return { snapshot: snap, view: JSON.parse(v) }; } catch { return null; }
}
async function deleteCampaign(id) {
  if (STORAGE === "database") { try { await api("/api/campaigns/" + encodeURIComponent(id), { method: "DELETE" }); } catch (e) { toast(e.message); } return; }
  store.del("gl.snap." + id); store.del("gl.view." + id);
  store.set("gl.index", JSON.stringify(index().filter(c => c.id !== id)));
}

// ------------------------------------------------------------------ helpers
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inr = n => n == null ? "–" : "₹" + Number(n).toLocaleString("en-IN");
const first = name => (name || "").split(" ")[0] || "the creator";
const minLabel = m => m == null ? "" : (m < 0 ? "before start" : `min ${Math.round(m)}`);
const pill = (label, tone) => `<span class="pill t-${tone}">${esc(label)}</span>`;
const fmtDate = iso => { try { return new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); } catch { return iso; } };
const deadline = d => { try { return new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }); } catch { return d; } };
// A roster can cover several campaigns: show the first and how many more, not one giant heading.
const parts = t => String(t || "").split(" · ").filter(Boolean);
const shortTitle = t => { const p = parts(t); return p.length > 1 ? `${p[0]} + ${p.length - 1} more` : (p[0] || "Campaign"); };
const SKELETON = (rows = 3) => `<div class="skel-wrap" aria-busy="true" aria-label="Loading">
  <div class="skel skel-title"></div><div class="skel skel-line"></div>
  <div class="grid g3 section">${'<div class="card"><div class="skel skel-line"></div><div class="skel skel-block"></div></div>'.repeat(rows)}</div></div>`;
const viewCache = {};                    // campaign id -> last view seen, so revisits draw instantly
function toast(msg) { const t = document.getElementById("toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 3200); }

async function api(path, opts = {}) {
  let res;
  try { res = await fetch(path, opts); } catch { throw new Error("Can't reach the server. Check your connection and try again."); }
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  if (!res.ok || (body && body.ok === false)) throw new Error((body && (body.error || body.detail)) || `Request failed (${res.status}).`);
  return body;
}
const post = (path, data) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

function setNav(name) { document.querySelectorAll("[data-nav]").forEach(a => a.classList.toggle("active", a.dataset.nav === name)); }
function stopAuto() { if (ui.auto) { clearInterval(ui.auto); ui.auto = null; } ui.autoRun = false; if (ui.poll) { clearInterval(ui.poll); ui.poll = null; } }

// Live email: read new replies and move the campaign forward every 15 seconds while it's open.
async function syncNow(manual) {
  if (ui.busy || !current) return;
  const mine = routeId;
  ui.busy = true;
  try {
    const r = await post("/api/campaign/sync", { id: current.id });
    if (mine !== routeId) return;
    const before = JSON.stringify(current.view.groups) + current.view.inbox.length + current.view.activity.length;
    current.view = r.view; ui.lastSync = new Date(); ui.lastAuto = r.last_automatic || ui.lastAuto;
    const after = JSON.stringify(r.view.groups) + r.view.inbox.length + r.view.activity.length;
    if (r.sync && r.sync.inbox && r.sync.inbox !== "ok" && r.sync.inbox !== "sandbox") toast(r.sync.inbox);
    else if (manual) toast(r.sync && r.sync.new_replies ? `${r.sync.new_replies} new repl${r.sync.new_replies === 1 ? "y" : "ies"} processed.` : "Inbox checked: no new replies.");
    if (before !== after || manual) draw(); else { const t = document.getElementById("lastsync"); if (t) t.textContent = ui.lastSync.toLocaleTimeString(); }
  } catch (e) { if (manual) toast(e.message); }
  finally { ui.busy = false; }
}
function startLivePolling() {
  if (ui.poll || EMAIL !== "live") return;
  ui.poll = setInterval(() => {
    if (!current || !["RUNNING", "PAUSED"].includes(current.view.status)) { clearInterval(ui.poll); ui.poll = null; return; }
    if (!document.hidden) syncNow(false);
  }, 15000);
}

// Creators reply by themselves (from the roster's demand column): move the clock forward in steps
// so the replies, decisions, runway and charts update live, until every invitation is final.
async function autoRun() {
  if (ui.autoRun) return;
  ui.autoRun = true;
  const mine = routeId;
  while (ui.autoRun && mine === routeId && current && current.view.status === "RUNNING") {
    const step = current.view.minute < 12 ? 2 : 25;
    await act("/api/campaign/advance", { minutes: step });
    await new Promise(r => setTimeout(r, 350));
  }
  ui.autoRun = false;
  if (mine === routeId && current && current.view.status === "COMPLETE") { draw(); toast("All creators accounted for. Your summary has been sent."); }
}

// ------------------------------------------------------------------ router
let routeId = 0;                         // a page that finishes loading late must not draw over a newer page
function route() {
  routeId++;
  stopAuto(); closeDrawer();
  window.scrollTo(0, 0);                 // every page opens at the top
  document.getElementById("toast").classList.remove("show");
  const h = location.hash || "#/";
  const m = h.match(/^#\/c\/([\w-]+)(\/problems)?/);
  if (m) { setNav(""); ui.page = m[2] ? "problems" : "main"; ui.tab = "overview"; ui.filter = "all"; ui.q = ""; return renderCampaign(m[1]); }
  if (h.startsWith("#/new")) { setNav("new"); return renderNew(); }
  if (h.startsWith("#/how") || h.startsWith("#/playbook")) { setNav("how"); return renderHow(); }
  if (h.startsWith("#/campaigns")) { setNav("campaigns"); return renderCampaigns(); }
  setNav("home"); renderHome();
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------------ overview & campaigns
const TONE = { COMPLETE: "good", RUNNING: "info", PREFLIGHT: "neutral", REJECTED: "bad", PAUSED: "warn" };
async function campaignsCached(draw) {
  let cached = null;
  try { cached = JSON.parse(store.get("gl.home") || "null"); } catch {}
  if (cached) draw(cached); else $app.innerHTML = SKELETON(3);
  let list = cached || [];
  try { list = await listCampaigns(); store.set("gl.home", JSON.stringify(list.slice(0, 50))); } catch (e) { if (!cached) toast(e.message); }
  return list;
}
async function renderHome() {
  const mine = routeId;
  const list = await campaignsCached(drawHome);
  if (mine === routeId) drawHome(list);
}
async function renderCampaigns() {
  const mine = routeId;
  const list = await campaignsCached(drawCampaigns);
  if (mine === routeId) drawCampaigns(list);
}

function progressBar(g) {
  const t = g.total || 1;
  const seg = (n, cls) => n ? `<span class="${cls}" style="width:${(n / t) * 100}%"></span>` : "";
  return `<div class="mini-bar">${seg(g.confirmed, "b-good")}${seg(g.in_progress, "b-info")}${seg(g.needs_you, "b-warn")}${seg(g.declined, "b-bad")}${seg(g.no_response, "b-muted")}</div>`;
}
function campaignRows(list) {
  return `<div class="table-wrap"><table class="ctable camp-table"><thead><tr><th>Campaign</th><th>Status</th><th>Progress</th><th>Needs you</th><th>Committed</th></tr></thead><tbody>
  ${list.map(c => { const g = c.groups || {}; return `<tr class="clickable" data-href="#/c/${esc(c.id)}">
    <td class="c-name"><a href="#/c/${esc(c.id)}" class="row-link" title="${esc(c.title)}">${esc(shortTitle(c.title))}</a><span class="sub ellipsis" title="${esc(c.file || "")}">${esc(fmtDate(c.updated))} · ${esc(c.file || "")}</span></td>
    <td class="c-status">${pill(c.status_label, TONE[c.status] || "neutral")}</td>
    <td data-label="Progress" class="c-progress">${c.status === "REJECTED" ? `<span class="small muted">File had problems; nothing sent</span>` : `${progressBar(g)}<span class="sub">${g.confirmed || 0} confirmed · ${(g.total || 0) - (g.in_progress || 0)} of ${g.total || 0} final</span>`}</td>
    <td class="num" data-label="Needs you">${g.needs_you ? `<span class="count-warn">${g.needs_you}</span>` : "0"}</td>
    <td class="num" data-label="Committed"><b>${inr(c.committed || 0)}</b></td></tr>`; }).join("")}
  </tbody></table></div>`;
}
function bindRows() {
  document.querySelectorAll("tr[data-href]").forEach(tr => tr.onclick = e => { if (!e.target.closest("a")) location.hash = tr.dataset.href; });
}
function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

function drawHome(list) {
  const launched = list.filter(c => ["RUNNING", "PAUSED", "COMPLETE"].includes(c.status));   // drafts and rejected files contacted nobody
  const sum = k => launched.reduce((n, c) => n + ((c.groups || {})[k] || 0), 0);
  const active = list.filter(c => ["RUNNING", "PAUSED"].includes(c.status));
  const committed = launched.reduce((n, c) => n + (c.committed || 0), 0);
  const total = sum("total"), confirmed = sum("confirmed"), waiting = sum("needs_you"), inOutreach = sum("in_progress");
  const queue = launched.filter(c => (c.groups || {}).needs_you).slice(0, 6);
  const today = new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });
  const kpi = (label, value, note, tone) => `<div class="card kpi ${tone ? "kpi-" + tone : ""}"><span class="kpi-label">${label}</span><span class="kpi-value">${value}</span><span class="kpi-note">${note}</span></div>`;
  $app.innerHTML = `
  <div class="page-head">
    <div><div class="eyebrow">${esc(today)}</div><h1>${greeting()}</h1><p class="muted">Creator outreach across all Glowleaf campaigns.</p></div>
    <div class="row"><a class="btn btn-ghost" href="#/campaigns">All campaigns</a><a class="btn btn-primary" href="#/new">+ New campaign</a></div>
  </div>
  <div class="kpis section">
    ${kpi("Active campaigns", active.length, `${launched.length} launched · ${list.length} in total`)}
    ${kpi("Creators in outreach", inOutreach, `${total} invited overall`, inOutreach ? "info" : "")}
    ${kpi("Deals confirmed", confirmed, total ? `${Math.round((confirmed / total) * 100)}% of invitations` : "no invitations yet", "good")}
    ${kpi("Committed spend", inr(committed), "0 deals above approved max", "")}
    ${kpi("Waiting on you", waiting, waiting ? "escalations to decide" : "nothing to decide", waiting ? "warn" : "")}
  </div>
  <div class="overview-grid section">
    <div>
      <div class="section-head"><h2>Recent campaigns</h2>${list.length > 6 ? `<a href="#/campaigns" class="small">View all ${list.length} ›</a>` : ""}</div>
      ${list.length ? campaignRows(list.slice(0, 6)) : `<div class="card empty"><h3>No campaigns yet</h3><p>Upload a roster to start outreach, or try the 20-creator sample.</p><div class="row" style="justify-content:center"><a class="btn btn-primary" href="#/new">New campaign</a><button class="btn btn-ghost" id="try-sample">Try the sample roster</button></div></div>`}
    </div>
    <aside>
      <div class="card">
        <h3>Waiting on you</h3>
        ${queue.length ? `<ul class="queue">${queue.map(c => `<li><a href="#/c/${esc(c.id)}"><span>${esc(shortTitle(c.title))}</span><span class="count-warn">${c.groups.needs_you}</span></a></li>`).join("")}</ul>
          <p class="muted small" style="margin:10px 0 0">Creators who asked for terms outside the brief, or whose rows had missing data.</p>`
          : `<p class="muted small" style="margin:8px 0 0">Nothing needs a decision right now.</p>`}
      </div>
      <div class="card" style="margin-top:14px">
        <h3>Outreach mailbox</h3>
        <p class="small" style="margin:8px 0 4px">${EMAIL === "live" ? `<span class="dot dot-good"></span> Live · <b>${esc(SENDER || "")}</b>` : `<span class="dot dot-warn"></span> Test mode · emails are simulated`}</p>
        <p class="muted small" style="margin:0">${EMAIL === "live" ? "Invitations go to the addresses in each roster; replies to this mailbox are read automatically." : "Every email appears in the dashboard instead of being sent."}</p>
      </div>
      <div class="card" style="margin-top:14px">
        <h3>Approved rules</h3>
        <p class="muted small" style="margin:8px 0 10px">Fees are agreed only inside each creator's approved range. Anything outside the brief comes to you.</p>
        <a href="#/playbook" class="small">Read the negotiation playbook ›</a>
      </div>
    </aside>
  </div>`;
  bindRows();
  const ts = document.getElementById("try-sample"); if (ts) ts.onclick = () => checkSample("demo_roster_20.xlsx");
}

function drawCampaigns(list) {
  const f = ui.campFilter || "all";
  const filters = [["all", "All"], ["RUNNING", "Running"], ["COMPLETE", "Complete"], ["PREFLIGHT", "Ready to launch"], ["REJECTED", "File rejected"]];
  const q = (ui.campQ || "").toLowerCase();
  const shown = list.filter(c => (f === "all" || c.status === f) && (!q || (c.title + " " + (c.file || "")).toLowerCase().includes(q)));
  $app.innerHTML = `
  <div class="page-head"><div><h1>Campaigns</h1><p class="muted">${list.length} campaign${list.length === 1 ? "" : "s"} · ${STORAGE === "database" ? "saved in the Glowleaf database" : "kept in this browser"}</p></div>
    <a class="btn btn-primary" href="#/new">+ New campaign</a></div>
  <div class="row section" style="margin-bottom:14px"><div class="chips">${filters.map(([k, l]) => `<button class="chip ${f === k ? "on" : ""}" data-cf="${k}">${l}</button>`).join("")}</div><span class="spacer"></span><input id="campq" class="search" placeholder="Search campaigns" value="${esc(ui.campQ || "")}"></div>
  ${shown.length ? campaignRows(shown) : `<div class="card empty">No campaigns match.</div>`}`;
  bindRows();
  document.querySelectorAll("[data-cf]").forEach(b => b.onclick = () => { ui.campFilter = b.dataset.cf; drawCampaigns(list); });
  const inp = document.getElementById("campq");
  inp.oninput = () => { ui.campQ = inp.value; const pos = inp.selectionStart; drawCampaigns(list); const n = document.getElementById("campq"); n.focus(); n.setSelectionRange(pos, pos); };
}

// ------------------------------------------------------------------ new campaign (upload)
async function checkSample(name) {
  try {
    toast("Loading the sample roster…");
    const blob = await (await fetch("/samples/" + name)).blob();
    await checkFile(new File([blob], "glowleaf_" + name), "manager@glowleaf.in");
  } catch (e) { toast(e.message); }
}

// ------------------------------------------------------------------ new campaign
function stepper(n) {
  const s = ["Upload roster|Excel file with creators and invitations", "Review|Check problems, creators, budget and the first email", "Launch & track|Invites go out; follow every creator live"];
  return `<div class="stepper">${s.map((x, i) => { const [a, b] = x.split("|"); return `<div class="${i + 1 === n ? "on" : i + 1 < n ? "done" : ""}"><b>${i + 1}. ${a}</b>${b}</div>`; }).join("")}</div>`;
}

function renderNew(error) {
  $app.innerHTML = `
  <h1>New campaign</h1>
  <p class="muted">Upload the roster. We check the whole file before anything happens, so no creator is contacted until you've reviewed it and pressed Launch.</p>
  ${stepper(1)}
  <div class="grid g2">
    <div class="card upload-card">
      <h2>Upload the roster</h2>
      <p class="muted small" style="margin:0">One Excel file with the Creators and Invitations sheets.</p>
      ${error ? `<div class="callout bad" style="margin-top:12px">${esc(error)}</div>` : ""}
      <label class="drop" id="drop">
        <input type="file" id="file" accept=".xlsx,.xlsm,.xls" aria-label="Choose the roster Excel file">
        <span class="drop-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg></span>
        <span class="drop-title">Drag &amp; drop your roster here, or <u>browse</u></span>
        <span class="drop-hint">Excel .xlsx · up to 5 MB</span>
      </label>
      <div id="chosen"></div>
      <label class="field">Your email
        <input type="email" id="uploader" placeholder="manager@glowleaf.in" autocomplete="email">
        <span class="muted small" style="font-weight:400">Used only if the file has problems and lists no valid manager email.</span>
      </label>
      <div class="row" style="margin-top:18px"><button class="btn btn-primary" id="check" disabled>Check roster</button><span class="muted small">Nothing is sent at this step.</span></div>
    </div>
    <div class="card">
      <h2>What the file needs</h2>
      <p class="muted small" style="margin-top:6px">One Excel workbook with two sheets:</p>
      <p><b>Creators</b> (one row per creator)</p>
      <ul class="cols-list"><li><code>creator_id</code> <code>name</code> <code>email</code> <code>niche</code></li><li><code>standard_fee</code>: what Glowleaf normally pays (₹)</li><li><code>max_fee</code>: the most you've approved for them (₹)</li></ul>
      <p style="margin-top:12px"><b>Invitations</b> (one row per invitation in this campaign)</p>
      <ul class="cols-list"><li><code>invite_id</code> (e.g. INV-001) <code>creator_id</code> <code>campaign</code></li><li><code>deliverables</code>: the brief, e.g. "1 Reel and 2 Stories"</li><li><code>post_deadline</code> <code>manager_email</code></li></ul>
      <p style="margin-top:12px"><b>Optional: <code>creator_demand</code></b> (either sheet)</p>
      <p class="small muted" style="margin:4px 0 0">If present, creators reply automatically and the negotiation runs by itself. Use a fee (<code>12000</code>), a fee with a minimum (<code>20000, min 14000</code>), <code>yes</code>, <code>no</code>, <code>no reply</code>, <code>stop emailing</code>, or the creator's own words (e.g. <code>Yes, but I need exclusivity</code>).</p>
      <p class="eyebrow" style="margin-top:18px">Samples to try</p>
      <div class="row">
        <button class="btn btn-ghost btn-sm" data-sample="sample_roster.xlsx">1 creator</button>
        <button class="btn btn-ghost btn-sm" data-sample="demo_roster_20.xlsx">20 creators</button>
        <button class="btn btn-ghost btn-sm" data-sample="broken_roster.xlsx">A file with mistakes</button>
      </div>
      <p class="muted small" style="margin-top:8px">Or download them: <a href="/samples/sample_roster.xlsx">1 creator</a> · <a href="/samples/demo_roster_20.xlsx">20 creators</a> · <a href="/samples/broken_roster.xlsx">with mistakes</a></p>
    </div>
  </div>`;
  const file = document.getElementById("file"), drop = document.getElementById("drop"), btn = document.getElementById("check");
  let chosen = null;
  const pick = f => {
    chosen = f || null;
    const box = document.getElementById("chosen");
    box.innerHTML = f ? `<div class="file-chip"><span class="xl">XLSX</span><span class="meta"><b>${esc(f.name)}</b><span>${f.size < 1024 ? f.size + " bytes" : Math.ceil(f.size / 1024) + " KB"} · ready to check</span></span><button type="button" class="icon-btn" id="clearfile" aria-label="Remove this file">×</button></div>` : "";
    drop.style.display = f ? "none" : "";
    btn.disabled = !f;
    if (f) document.getElementById("clearfile").onclick = () => { file.value = ""; pick(null); };
  };
  file.onchange = () => pick(file.files[0]);
  ["dragenter", "dragover"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", e => pick(e.dataTransfer.files[0]));
  btn.onclick = () => checkFile(chosen, document.getElementById("uploader").value);
  document.querySelectorAll("[data-sample]").forEach(b => b.onclick = () => checkSample(b.dataset.sample));
}

async function checkFile(f, uploader) {
  if (!f) return;
  const fd = new FormData(); fd.append("file", f); fd.append("uploader_email", uploader || "");
  $app.classList.add("loading");
  try {
    const r = await api("/api/campaign/check", { method: "POST", body: fd });
    saveCampaign(r.view.run_id, r.snapshot, r.view);
    location.hash = "#/c/" + r.view.run_id;
  } catch (e) { renderNew(e.message); }
  finally { $app.classList.remove("loading"); }
}

// ------------------------------------------------------------------ campaign
let current = null;   // { id, snapshot, view }

async function renderCampaign(id) {
  const mine = routeId;
  if (viewCache[id]) { current = { id, snapshot: null, view: viewCache[id] }; draw(); }
  else $app.innerHTML = SKELETON(3);
  const c = await loadCampaign(id);
  if (mine !== routeId) return;
  if (!c && viewCache[id]) return;        // keep what we have; the next action will refresh it
  if (!c) { $app.innerHTML = `<div class="card empty"><h2>Campaign not found</h2><p>${STORAGE === "database" ? "It may have been deleted." : "Campaigns are kept in the browser where they were created."}</p><a class="btn btn-primary" href="#/new">Start a new campaign</a></div>`; return; }
  current = { id, ...c };
  draw();
}

async function act(path, data, okMsg, replaces) {
  if (ui.busy) return;
  ui.busy = true; document.body.classList.add("busy");
  const mine = routeId;
  try {
    const r = await post(path, { ...(STORAGE === "database" ? { id: current.id } : { snapshot: current.snapshot }), ...data });
    if (mine !== routeId) { saveCampaign(r.id || current.id, r.snapshot, r.view); return; }   // user moved on: save, don't redraw
    if (replaces && r.id && r.id !== current.id) {
      if (STORAGE !== "database") deleteCampaign(current.id);
      current = { id: r.id, snapshot: r.snapshot, view: r.view };
      saveCampaign(current.id, r.snapshot, r.view);
      if (okMsg) toast(okMsg);
      location.hash = "#/c/" + r.id;
      return;
    }
    current.snapshot = r.snapshot; current.view = r.view;
    saveCampaign(current.id, r.snapshot, r.view);
    draw();
    if (okMsg) toast(okMsg);
  } catch (e) {
    toast(e.message); stopAuto();
    if (STORAGE === "database") { const fresh = await loadCampaign(current.id); if (fresh) current.view = fresh.view; }
    draw();
  }
  finally { ui.busy = false; document.body.classList.remove("busy"); }
}

function draw() {
  const v = current.view;
  if (ui.page === "problems") return drawProblems(v);
  if (v.status === "REJECTED" || v.status === "PREFLIGHT") return drawCheck(v);
  drawDashboard(v);
  if (ui.open) openCreator(ui.open, true);
}

// ------------------------------------------------------------------ charts (plain SVG)
const COLORS = { good: "var(--good)", info: "var(--info)", warn: "var(--warn)", bad: "var(--bad)", muted: "var(--neutral)" };
function donut(segs, big, small, label) {
  const total = segs.reduce((a, x) => a + x.value, 0);
  let offset = 25, arcs = "";
  for (const x of segs) {
    if (!x.value) continue;
    const d = (x.value / (total || 1)) * 100;
    arcs += `<circle cx="18" cy="18" r="15.9155" fill="none" stroke="${x.color}" stroke-width="3.8" stroke-dasharray="${Math.max(d - (segs.filter(y => y.value).length > 1 ? 0.6 : 0), 0.1)} ${100 - d + (segs.filter(y => y.value).length > 1 ? 0.6 : 0)}" stroke-dashoffset="${offset}"><title>${esc(x.label)}: ${x.value}</title></circle>`;
    offset -= d;
  }
  return `<div class="donut" role="img" aria-label="${esc(label)}: ${segs.map(x => `${x.label} ${x.value}`).join(", ")}">
    <svg viewBox="0 0 36 36"><circle cx="18" cy="18" r="15.9155" fill="none" stroke="var(--neutral-bg)" stroke-width="3.8"/>${arcs}</svg>
    <div class="donut-center"><b>${big}</b><span>${esc(small)}</span></div></div>`;
}
function legend(segs) {
  const total = segs.reduce((a, x) => a + x.value, 0) || 1;
  return `<ul class="legend">${segs.map(x => `<li><span class="dot" style="background:${x.color}"></span><span class="lg-label">${esc(x.label)}</span><b>${x.value}</b><span class="lg-pct">${Math.round((x.value / total) * 100)}%</span></li>`).join("")}</ul>`;
}
function funnel(f) {
  const rows = [["Invited", f.invited, "var(--info)"], ["Replied", f.replied, "var(--warn)"], ["Agreed a fee", f.agreed, "var(--good)"]];
  const max = Math.max(f.total, 1);
  return `<div class="funnel">${rows.map(([l, n, c]) => `<div class="fn-row"><span class="fn-label">${l}</span><div class="fn-track"><div class="fn-bar" style="width:${Math.max((n / max) * 100, n ? 4 : 0)}%;background:${c}"></div></div><b class="fn-num">${n}<small> / ${f.total}</small></b></div>`).join("")}</div>`;
}
function budgetMeter(b) {
  const max = Math.max(b.all_at_max, 1), pct = x => Math.min(100, (x / max) * 100);
  return `<div class="meter"><div class="meter-track"><div class="meter-fill" style="width:${pct(b.committed)}%"></div>
      <div class="meter-mark" style="left:${pct(b.all_at_standard)}%" title="Everyone at standard fee"></div></div>
    <div class="meter-scale"><span>₹0</span><span style="left:${pct(b.all_at_standard)}%">Standard total ${inr(b.all_at_standard)}</span><span class="end">Ceiling ${inr(b.all_at_max)}</span></div></div>`;
}
function feeChart(fees) {
  if (!fees.length) return `<p class="muted small">Confirmed fees will appear here, each shown against its approved range.</p>`;
  const lo = Math.min(...fees.map(f => f.standard_fee)) * 0.9, hi = Math.max(...fees.map(f => f.max_fee)) * 1.04;
  const x = n => ((n - lo) / (hi - lo || 1)) * 100;
  return `<div class="feechart">${fees.map(f => `<div class="fc-row"><span class="fc-name" title="${esc(f.name)}">${esc(f.name)}</span>
    <div class="fc-track"><div class="fc-band" style="left:${x(f.standard_fee)}%;width:${x(f.max_fee) - x(f.standard_fee)}%"></div><div class="fc-dot" style="left:${x(f.final_fee)}%" title="Agreed ${inr(f.final_fee)}"></div></div>
    <b class="fc-fee">${inr(f.final_fee)}</b></div>`).join("")}
    <p class="muted small" style="margin:8px 0 0"><span class="fc-key band"></span> approved range (standard → max) &nbsp; <span class="fc-key dot"></span> agreed fee</p></div>`;
}
function runway(v) {
  return `<ol class="runway">${v.runway.map((r, i) => `<li class="rw-${r.state}"><span class="rw-node">${r.state === "done" ? "✓" : i + 1}</span><span class="rw-text"><b>${esc(r.label)}</b><span>${esc(r.detail)}</span></span></li>`).join("")}</ol>`;
}

// ------------------------------------------------------------------ check results (after upload)
function drawCheck(v) {
  const c = v.check, rejected = v.status === "REJECTED";
  const segs = [{ label: "Ready to launch", value: c.will_contact, color: COLORS.good },
                { label: "Need fixing", value: c.need_fixing, color: COLORS.bad }];
  if (c.opted_out.length) segs.push({ label: "Asked not to be emailed", value: c.opted_out.length, color: COLORS.muted });
  const total = c.ready + c.need_fixing;
  const manager = (v.inbox[0] || {}).to || (v.managers || [])[0] || "the manager";
  const ready = v.creators.filter(x => x.status !== "ESCALATED");
  const p = v.preview;
  $app.innerHTML = `
  <p><a href="#/">← Campaigns</a></p>
  <div class="eyebrow">Roster check</div>
  <h1>${rejected ? "This file can't be used yet" : c.need_fixing ? `${c.will_contact} ready, ${c.need_fixing} need fixing` : `All ${c.will_contact} invitations are ready`}</h1>
  <p class="muted">${esc(v.filename)} · checked ${esc(fmtDate(v.uploaded_at))}</p>
  ${stepper(2)}
  <div class="glance">
    <div class="card glance-chart">${donut(rejected ? [{ label: "Need fixing", value: 1, color: COLORS.bad }] : segs, rejected ? "0" : c.will_contact, rejected ? "can launch" : `of ${total} ready`, "Roster check")}
      ${rejected ? "" : legend(segs)}</div>
    <div class="glance-cards">
      <div class="card stat good"><span class="eyebrow">Ready to launch</span><b>${rejected ? 0 : c.will_contact}</b><span>creators will be emailed when you launch</span></div>
      <a class="card stat bad ${c.need_fixing || rejected ? "" : "quiet"}" href="#/c/${esc(v.run_id)}/problems"><span class="eyebrow">Need fixing</span><b>${rejected ? c.problem_count : c.need_fixing}</b><span>${c.need_fixing || rejected ? "See what's wrong →" : "nothing to fix"}</span></a>
      <div class="card stat"><span class="eyebrow">Budget</span><b class="small-b">${rejected ? "–" : `${inr(p.budget_min)} – ${inr(p.budget_max)}`}</b><span>if everyone accepts: standard fees → approved max</span></div>
      <div class="card stat"><span class="eyebrow">Reports to</span><b class="small-b">${esc((rejected ? [manager] : p.managers).join(", "))}</b><span>escalations and the one summary</span></div>
    </div>
  </div>
  ${rejected ? `<div class="callout bad section"><b>Nothing can be launched from this file.</b> ${esc((v.partial && v.partial.why_not) || "Some problems affect the whole file.")} We've emailed ${esc(manager)} the list. <a href="#/c/${esc(v.run_id)}/problems">See what's wrong →</a></div>
     <div class="row section"><a class="btn btn-primary" href="#/new">Upload a corrected file</a><button class="btn btn-ghost" id="del">Discard this upload</button></div>` : `
  ${c.need_fixing ? `<div class="callout warn section"><b>${c.need_fixing} invitation${c.need_fixing === 1 ? " has" : "s have"} missing or invalid data</b> and won't be contacted. We've emailed ${esc(manager)} the list, as the brief requires. <a href="#/c/${esc(v.run_id)}/problems">See what's wrong →</a></div>` : ""}
  ${c.opted_out.length ? `<div class="callout section"><b>${c.opted_out.length}</b> creator${c.opted_out.length === 1 ? " has" : "s have"} asked not to be emailed before (${esc(c.opted_out.join(", "))}) and won't be contacted.</div>` : ""}
  <div class="card section launch-card">
    <div><h2>Ready when you are</h2><p class="muted" style="margin:6px 0 0">Launching emails each ready creator their standard fee and starts the 2-hour clock. One reminder at 40 minutes; everyone accounted for by minute 110; then one summary to you.${v.auto_creators ? " <b>Your file has a creator demand column, so creators will reply automatically and the whole negotiation runs by itself.</b>" : ""}${EMAIL === "live" ? ` <b>Live email is on: real emails will go to the ${c.will_contact} address${c.will_contact === 1 ? "" : "es"} in your file${SENDER ? `, from ${esc(SENDER)}` : ""}.</b>` : ""}</p></div>
    <button class="btn btn-primary btn-lg" id="launch" ${c.will_contact ? "" : "disabled"}>Launch outreach to ${c.will_contact} creator${c.will_contact === 1 ? "" : "s"}</button>
  </div>
  <div class="section-head section"><h2>Ready to launch (${ready.length})</h2></div>
  <div class="table-wrap"><table><thead><tr><th>Invite</th><th>Creator</th><th>Brief</th><th>Deadline</th><th>Standard</th><th>Approved max</th></tr></thead><tbody>
  ${ready.map(x => `<tr><td class="num">${esc(x.invite_id)}</td><td>${esc(x.name)}<span class="sub">${esc(x.email)}</span>${x.opted_out ? `<span class="sub" style="color:var(--bad)">Asked not to be emailed: won't be contacted</span>` : ""}</td><td>${esc(x.deliverables)}<span class="sub">${esc(x.campaign)}</span></td><td class="num">${esc(deadline(x.deadline))}</td><td class="num">${inr(x.standard_fee)}</td><td class="num">${inr(x.max_fee)}</td></tr>`).join("")}
  </tbody></table></div>
  ${p.first_email ? `<details class="card section"><summary><b>Preview the first email</b> <span class="muted small">(sent to each creator with their own fee)</span></summary><div style="margin-top:12px">${emailCard({ to: p.first_email.to, subject: p.first_email.subject, body: p.first_email.body, label: "Invitation" })}</div></details>` : ""}
  ${c.warnings.length ? `<details class="card section"><summary><b>${c.warnings.length} note${c.warnings.length === 1 ? "" : "s"}</b> <span class="muted small">(don't block the launch)</span></summary><ul style="margin:10px 0 0">${c.warnings.map(w => `<li class="small">${esc(w.text)}</li>`).join("")}</ul></details>` : ""}
  <div class="row section"><a class="btn btn-ghost" href="#/new">Upload a different file</a><button class="btn btn-ghost" id="del">Discard this upload</button></div>`}`;
  const del = document.getElementById("del");
  if (del) del.onclick = async () => {
    if (!confirm("Discard this upload? It will be removed from your campaigns. Nothing has been sent to any creator.")) return;
    await deleteCampaign(current.id); toast("Upload discarded."); location.hash = "#/";
  };
  const go = document.getElementById("launch");
  if (go) go.onclick = async () => {
    await act("/api/campaign/start", {}, "Outreach launched: invitations sent.");
    if (current.view.auto_creators && current.view.status === "RUNNING") autoRun();
  };
}

// ------------------------------------------------------------------ problems page
function drawProblems(v) {
  const c = v.check;
  const groups = c.problems.length ? c.problems : null;
  const flat = v.status === "REJECTED" ? v.errors : [];
  const mail = v.inbox.find(m => /^Roster (check|upload rejected)/.test(m.subject));
  $app.innerHTML = `
  <p><a href="#/c/${esc(v.run_id)}">← Back to check results</a></p>
  <div class="eyebrow">Roster check · ${esc(v.filename)}</div>
  <h1>What needs fixing</h1>
  <p class="muted">${groups ? `${groups.length} invitation${groups.length === 1 ? "" : "s"} can't go ahead until these are fixed in the Excel file. They have not been contacted.` : `${flat.length} problem${flat.length === 1 ? "" : "s"} in the file. Nothing has been sent to any creator.`}</p>
  ${groups ? `<div class="grid g2 section">${groups.map(g => `<div class="card problem-card">
      <div class="row"><b class="pc-id">${esc(g.invite_id)}</b><span>${esc(g.creator || "")}</span><span class="spacer"></span>${pill("Not contacted", "bad")}</div>
      <ul class="fixlist">${g.items.map(it => `<li><span class="fl-where">${esc(it.where.replace(/^sheet /, ""))}</span><span class="fl-problem">${esc(it.problem)}</span>${it.fix ? `<span class="fl-fix">Fix: ${esc(it.fix)}</span>` : ""}</li>`).join("")}</ul>
    </div>`).join("")}</div>` : ""}
  ${flat.length ? `<div class="table-wrap section"><table><thead><tr><th>#</th><th>Where</th><th>Problem</th><th>How to fix</th></tr></thead><tbody>
    ${flat.map((p, i) => `<tr><td>${i + 1}</td><td>${esc(p.sheet || "File")}${p.row ? `, row ${p.row}` : ""}${p.column ? `<span class="sub">${esc(p.column)}</span>` : ""}</td><td>${esc(p.message)}</td><td class="muted">${esc(p.fix)}</td></tr>`).join("")}
  </tbody></table></div>` : ""}
  ${mail ? `<details class="card section"><summary><b>Email sent to ${esc(mail.to)}</b> <span class="muted small">${esc(mail.subject)}</span></summary><div style="margin-top:12px">${emailCard(mail)}</div></details>` : ""}
  <div class="row section"><a class="btn btn-primary" href="#/new">Upload a corrected file</a><a class="btn btn-ghost" href="#/c/${esc(v.run_id)}">Back to check results</a></div>`;
}

function kpi(label, value, note, color) {
  return `<div class="card kpi"><div class="eyebrow"><span class="dot" style="background:${color}"></span>${esc(label)}</div><div class="value">${value}</div><p>${esc(note)}</p></div>`;
}

function clockPanel(v) {
  const t = v.timeline, m = Math.max(0, Math.min(v.minute || 0, t.window)), pct = x => (x / t.window) * 100;
  const done = v.status === "COMPLETE";
  return `<div class="clock">
    <div class="clock-top">
      <div><div class="eyebrow">Outreach clock</div><div class="clock-min">${done ? `Complete at minute ${Math.round(v.minute)}` : `Minute ${Math.floor(m)} of ${t.window}`}</div></div>
      <span class="spacer"></span>
      ${done || EMAIL === "live" ? (EMAIL === "live" && !done ? `<span class="muted small">Real time: reminders and give-ups happen on the clock</span>` : "") : `<div class="row clock-btns">
        <button class="btn btn-ghost btn-sm" data-adv="5">+5 min</button>
        <button class="btn btn-ghost btn-sm" data-adv="15">+15 min</button>
        <button class="btn btn-ghost btn-sm" id="auto">${ui.auto ? "Pause" : "▶ Play"}</button>
        <button class="btn btn-primary btn-sm" id="toend">Run to the end</button>
      </div>`}
    </div>
    <div class="track"><div class="track-fill" style="width:${pct(m)}%"></div>
      <div class="marker" style="left:${pct(t.remind)}%">Reminders · ${t.remind}m</div>
      <div class="marker below" style="left:${pct(t.remind + t.giveup)}%">No response · ${t.remind + t.giveup}m</div>
      <div class="marker" style="left:${pct(t.hard_stop)}%">All final · ${t.hard_stop}m</div>
    </div>
    ${done || EMAIL === "live" ? "" : `<p class="muted small" style="margin:0">${v.auto_creators ? "Creators reply automatically from your file; the clock moves forward by itself. You can still move it yourself with these buttons." : "Sandbox: no real emails are sent and time is simulated. Move the clock forward here, and reply as any creator from their row."}</p>`}
  </div>`;
}

function drawDashboard(v) {
  if (current) viewCache[current.id] = v;
  const g = v.groups, b = v.budget;
  const tabs = [["overview", "Overview", 0], ["creators", "Creators", g.total], ["decisions", "Needs your decision", g.needs_you], ["inbox", "Your inbox", v.inbox.length], ["activity", "Activity", v.activity.length]];
  const segs = [{ label: "Confirmed", value: g.confirmed, color: COLORS.good }, { label: "In conversation", value: g.in_progress, color: COLORS.info },
                { label: "Needs your decision", value: g.needs_you, color: COLORS.warn }, { label: "Declined", value: g.declined, color: COLORS.bad },
                { label: "No response", value: g.no_response, color: COLORS.muted }];
  const final = g.total - g.in_progress;
  $app.innerHTML = `
  <nav class="crumbs" aria-label="Breadcrumb"><a href="#/campaigns">Campaigns</a><span>/</span><span>${esc(shortTitle(v.title))}</span></nav>
  <div class="title-row"><h1>${esc(shortTitle(v.title))}</h1>${pill(v.status_label, v.status === "COMPLETE" ? "good" : v.status === "PAUSED" ? "warn" : "info")}${EMAIL === "live" && ["RUNNING", "PAUSED"].includes(v.status) ? `<button class="btn btn-primary btn-sm" id="checknow">Check for replies now</button>` : ""}</div>
  ${parts(v.title).length > 1 ? `<div class="chips camp-chips">${parts(v.title).map(t => `<span class="chip static">${esc(t)}</span>`).join("")}</div>` : ""}
  <p class="muted">${esc(v.filename)} · launched ${esc(fmtDate(v.started_at))} · reports to ${esc(v.managers.join(", "))}</p>
  ${v.auto_creators ? `<div class="callout info section auto-banner">${v.status === "RUNNING"
      ? `<span class="spinner"></span> <span><b>Creators are replying automatically</b> from the demand column in your file. Glowleaf reads each reply and negotiates by the rules; watch the runway and charts update. ${ui.autoRun ? "" : `<button class="btn btn-primary btn-sm" id="resume">Continue automatic run</button>`}</span>`
      : `<span><b>This campaign ran automatically:</b> each creator replied according to the demand in your file, and Glowleaf negotiated by the rules. Open any creator to read the full conversation.</span>`}</div>` : ""}
  <div class="card runway-card">${runway(v)}${clockPanel(v)}</div>
  <div class="glance3 section">
    <div class="card"><div class="eyebrow">Where everyone is</div><div class="glance-chart">${donut(segs, `${final}/${g.total}`, "accounted for", "Creator statuses")}${legend(segs)}</div></div>
    <div class="card"><div class="eyebrow">Outreach funnel</div>${funnel(v.funnel)}
      <div class="mini-stats"><div><b>${v.funnel.invited ? Math.round((v.funnel.replied / v.funnel.invited) * 100) : 0}%</b><span>reply rate</span></div><div><b>${v.funnel.replied ? Math.round((v.funnel.agreed / v.funnel.replied) * 100) : 0}%</b><span>of replies agreed</span></div><div><b>${g.needs_you}</b><span>need you</span></div></div></div>
    <div class="card"><div class="eyebrow">Budget</div><div class="big">${inr(b.committed)}</div><p class="muted small" style="margin:2px 0 10px">committed across ${g.confirmed} deal${g.confirmed === 1 ? "" : "s"}</p>${budgetMeter(b)}
      <div class="callout ${b.above_max ? "bad" : "good"} small" style="margin-top:12px"><b>${b.above_max} deal${b.above_max === 1 ? "" : "s"} above the approved max.</b> ${g.confirmed ? `Saved ${inr(b.confirmed_at_max - b.committed)} vs. paying everyone the max.` : ""}</div></div>
  </div>
  <div class="tabs" role="tablist">${tabs.map(([k, l, n]) => `<button role="tab" class="${ui.tab === k ? "on" : ""}" data-tab="${k}">${l}${n ? `<span class="count ${k === "decisions" ? "hot" : ""}">${n}</span>` : ""}</button>`).join("")}</div>
  <div id="tab"></div>`;
  const tab = document.getElementById("tab");
  tab.innerHTML = { overview: overviewTab, creators: creatorsTab, decisions: decisionsTab, inbox: inboxTab, activity: activityTab }[ui.tab](v);
  document.querySelectorAll("[data-tab]").forEach(x => x.onclick = () => { ui.tab = x.dataset.tab; drawDashboard(current.view); });
  document.querySelectorAll("[data-adv]").forEach(x => x.onclick = () => act("/api/campaign/advance", { minutes: +x.dataset.adv }));
  document.querySelectorAll("[data-goto]").forEach(x => x.onclick = e => { e.preventDefault(); ui.tab = x.dataset.goto; drawDashboard(current.view); window.scrollTo({ top: document.querySelector(".tabs").offsetTop - 70, behavior: "smooth" }); });
  const checknow = document.getElementById("checknow");
  if (checknow) checknow.onclick = () => syncNow(true);
  if (EMAIL === "live" && ["RUNNING", "PAUSED"].includes(v.status)) {
    if (!ui.poll) setTimeout(() => syncNow(false), 300);   // pick up replies straight away, then every 15 s
    startLivePolling();
  }
  const resume = document.getElementById("resume");
  if (resume) resume.onclick = () => autoRun();
  const toend = document.getElementById("toend");
  if (toend) toend.onclick = () => { stopAuto(); act("/api/campaign/advance", { to_end: true }, "Ran to the end of the outreach window."); };
  const auto = document.getElementById("auto");
  if (auto) auto.onclick = () => {
    if (ui.auto) { stopAuto(); drawDashboard(current.view); return; }
    ui.auto = setInterval(() => { if (current.view.status === "COMPLETE") { stopAuto(); drawDashboard(current.view); return; } act("/api/campaign/advance", { minutes: 1 }); }, 1000);
    drawDashboard(v);
  };
  bindCreatorLinks();
  document.querySelectorAll("[data-filter]").forEach(x => x.onclick = () => { ui.filter = x.dataset.filter; drawDashboard(current.view); });
  const s = document.getElementById("search");
  if (s) { s.oninput = () => { ui.q = s.value; const pos = s.selectionStart; drawDashboard(current.view); const n = document.getElementById("search"); n.focus(); n.setSelectionRange(pos, pos); }; }
  const cp = document.getElementById("copy");
  if (cp) cp.onclick = () => { try { navigator.clipboard.writeText(v.summary.body); toast("Summary copied."); } catch { toast("Couldn't copy; select the text instead."); } };
}

function bindCreatorLinks() {
  document.querySelectorAll("[data-open]").forEach(x => x.onclick = e => { e.preventDefault(); openCreator(x.dataset.open); });
}

function overviewTab(v) {
  return `
  ${v.decisions.length ? `<div class="section-head"><h2>Needs your decision</h2><a href="#" data-goto="decisions" class="small">See all ›</a></div>${decisionCards(v.decisions.slice(0, 4))}` : ""}
  <div class="grid g2 section" style="align-items:start">
    <div class="card"><div class="eyebrow">Agreed fees vs. approved range</div><div style="margin-top:12px">${feeChart(v.fees)}</div></div>
    <div class="card"><div class="eyebrow">Your summary email</div>
      ${v.summary ? `<p class="muted small" style="margin:6px 0 10px">Sent once to ${esc(v.summary.to)} when everyone was final.</p><div class="email"><div class="email-head"><b>${esc(v.summary.subject)}</b>To: ${esc(v.summary.to)}</div><div class="email-body mono scroll">${esc(v.summary.body)}</div></div><div class="row" style="margin-top:10px"><button class="btn btn-ghost btn-sm" id="copy">Copy summary</button><span class="muted small">${v.summary.body.split("\n").filter(Boolean).length} lines</span></div>` :
        `<p style="margin:8px 0">Sent once, when every invitation is final. So far:</p><div class="email-body mono scroll" style="border:1px solid var(--line);border-radius:10px">${esc(v.creators.map(c => c.is_final ? c.summary_line : `${c.invite_id} | … in progress`).join("\n"))}</div>`}
    </div>
  </div>
  <div class="section"><div class="section-head"><h2>Creators</h2><a href="#" data-goto="creators" class="small">Filter and search ›</a></div>${creatorTable(v.creators.slice(0, 8))}
    ${v.creators.length > 8 ? `<div class="more-row"><button class="btn btn-ghost" data-goto="creators">See all ${v.creators.length} creators ›</button></div>` : ""}</div>`;
}

function creatorTable(list) {
  if (!list.length) return `<div class="card empty">No creators match.</div>`;
  const auto = current && current.view.auto_creators;
  return `<div class="table-wrap"><table class="ctable"><thead><tr><th>Invite</th><th>Creator</th><th>Status</th><th>Standard / max</th>${auto ? "<th>Demand (file)</th>" : ""}<th>They asked</th><th>Agreed fee</th><th>Emails</th><th>Next</th><th></th></tr></thead><tbody>
  ${list.map(c => `<tr class="clickable" data-open="${esc(c.invite_id)}">
    <td class="num c-id">${esc(c.invite_id)}</td>
    <td class="c-name">${esc(c.name)}<span class="sub">${[c.niche, c.deliverables].filter(Boolean).map(esc).join(" · ")}</span></td>
    <td class="c-status">${pill(c.status_label, c.tone)}${c.reason ? `<span class="sub">${esc(c.reason)}</span>` : ""}</td>
    <td class="num" data-label="Standard / max">${c.max_fee ? `${inr(c.standard_fee)} / ${inr(c.max_fee)}` : "–"}</td>${auto ? `<td class="small" data-label="Demand">${esc(c.demand_text || "–")}</td>` : ""}
    <td class="num" data-label="They asked">${c.asked ? inr(c.asked) : "–"}</td>
    <td class="num" data-label="Agreed fee"><b>${c.final_fee ? inr(c.final_fee) : "–"}</b></td>
    <td class="num" data-label="Emails">${c.emails_sent}</td>
    <td class="small muted c-next">${esc(c.next_step || (c.is_final ? "Done" : ""))}</td>
    <td class="c-open"><a href="#" data-open="${esc(c.invite_id)}" class="small nowrap">Open ›</a></td></tr>`).join("")}
  </tbody></table></div>`;
}

function creatorsTab(v) {
  const filters = [["all", "All"], ["CONFIRMED", "Confirmed"], ["progress", "In conversation"], ["ESCALATED", "Needs you"], ["DECLINED", "Declined"], ["NO_RESPONSE", "No response"]];
  const inProg = ["INVITED", "AWAITING_REPLY", "NEGOTIATING", "AWAITING_CLARIFICATION"];
  const q = ui.q.toLowerCase();
  const list = v.creators.filter(c => (ui.filter === "all" || c.status === ui.filter || (ui.filter === "progress" && inProg.includes(c.status)))
    && (!q || (c.name + c.invite_id + c.email + (c.niche || "")).toLowerCase().includes(q)));
  return `<div class="row" style="margin-bottom:14px"><div class="chips">${filters.map(([k, l]) => `<button class="chip ${ui.filter === k ? "on" : ""}" data-filter="${k}">${l}</button>`).join("")}</div><span class="spacer"></span><input id="search" class="search" placeholder="Search name, invite or email" value="${esc(ui.q)}"></div>
  <p class="muted small">Click a creator to see the full conversation, why each decision was made, and to reply as that creator.</p>
  ${creatorTable(list)}`;
}

function decisionCards(list) {
  return `<div class="grid g2">${list.map(d => `<div class="card decision">
    <div class="row"><h3>${esc(d.name)}</h3><span class="muted small">${esc(d.invite_id)}</span><span class="spacer"></span>${pill(d.missing_data ? "Not contacted" : "Needs your decision", d.missing_data ? "bad" : "warn")}</div>
    <p class="small" style="margin-top:6px"><b>Why:</b> ${esc(d.reason)}</p>
    ${d.quote ? `<div class="quote">“${esc(d.quote.trim())}”</div>` : ""}
    ${d.missing_data ? `<p class="small"><b>What to fix:</b> ${esc((d.detail || "").replace("Not contacted because the roster has missing or invalid data: ", ""))}</p>` :
      `<div class="kv small"><span>Standard / max</span><span>${inr(d.standard_fee)} / ${inr(d.max_fee)}</span><span>They asked</span><span>${d.asked ? inr(d.asked) : "–"}</span></div>`}
    <div class="row" style="margin-top:12px"><a href="#" class="btn btn-ghost btn-sm" data-open="${esc(d.invite_id)}">Open conversation</a>${d.email ? `<a href="#" class="small" data-goto="inbox">Read the email sent to you ›</a>` : ""}</div>
  </div>`).join("")}</div>`;
}

function decisionsTab(v) {
  if (!v.decisions.length) return `<div class="card empty"><h3>Nothing needs you right now</h3><p>When a creator asks for something the brief doesn't cover (exclusivity, using their content in ads, different deliverables, deadline or payment terms), it comes here. The system never agrees or refuses on your behalf.</p></div>`;
  return `<p class="muted">The system has stopped replying to these creators. Each one's full details are in the email sent to you.</p>${decisionCards(v.decisions)}`;
}

function emailCard(m) {
  return `<div class="email"><div class="email-head"><b>${esc(m.subject)}</b>${m.to ? `To: ${esc(m.to)}` : ""}${m.label ? ` · ${esc(m.label)}` : ""}${m.minute != null ? ` · ${esc(minLabel(m.minute))}` : ""}</div><div class="email-body">${esc(m.body)}</div></div>`;
}

function inboxTab(v) {
  if (!v.inbox.length) return `<div class="card empty"><h3>No emails to you yet</h3><p>You'll receive an <b>ESCALATION [INV-xxx]</b> email for each invitation that needs your decision, and one <b>Creator outreach summary</b> at the end. Nothing else, so you're never flooded.</p></div>`;
  return `<p class="muted">Every email the system sent to the brand manager, newest last. This is all you'd receive in your real inbox.</p>${v.inbox.map(m => emailCard(m)).join("")}`;
}

function activityTab(v) {
  if (!v.activity.length) return `<div class="card empty">No activity yet.</div>`;
  return `<p class="muted">Everything that happened, newest first, in plain English.</p><div class="card"><ul class="feed">${v.activity.map(a => `<li><span class="when">${esc(minLabel(a.minute))}</span><span>${a.name ? `<a href="#" data-open="${esc(a.invite_id)}"><b>${esc(a.name)}</b></a> <span class="muted small">${esc(a.invite_id)}</span><br>` : ""}<span style="color:var(--${a.tone === "muted" ? "muted" : a.tone === "info" ? "ink" : a.tone})">${esc(a.text)}</span></span></li>`).join("")}</ul></div>`;
}

// ------------------------------------------------------------------ creator drawer
const QUICK = c => [
  ["Yes, happy to", "Yes, happy to do it!"],
  ["Asks a fee in the band", `I'd do it for ${Math.round((c.standard_fee + c.max_fee) / 2 / 1000) * 1000 || c.max_fee}`],
  ["Asks above max", `My rate is ₹${(c.max_fee * 1.5).toLocaleString("en-IN")}. I have 300k followers and another brand offered me more.`],
  ["Accepts the best offer", "Ok, that works. Let's do it."],
  ["Wants exclusivity", "Yes, but I'd need 3 months exclusivity."],
  ["Content in ads", "Sure! Can you also use the reel in your ads?"],
  ["Unclear", "Sounds interesting, tell me more"],
  ["Asks the deadline", "When is the posting deadline?"],
  ["Says no", "Not this time, thanks."],
  ["Stop emailing", "Please stop emailing me."],
  ["Out of office", "I am out of the office until Monday with limited access to email."],
  ["Hinglish", "haan bhai, chalega"],
];

function feeBand(c) {
  const lo = Math.min(c.standard_fee, c.asked || c.standard_fee) * 0.85, hi = Math.max(c.max_fee, c.asked || 0) * 1.08;
  const x = n => Math.max(0, Math.min(100, ((n - lo) / (hi - lo || 1)) * 100));
  return `<div class="band">
    <div class="tick" style="left:${x(c.standard_fee)}%"></div><div class="lbl top" style="left:${x(c.standard_fee)}%">Standard ${inr(c.standard_fee)}</div>
    <div class="tick" style="left:${x(c.max_fee)}%"></div><div class="lbl top" style="left:${x(c.max_fee)}%">Max ${inr(c.max_fee)}</div>
    ${c.asked ? `<div class="pt" style="left:${x(c.asked)}%;background:var(--${c.asked > c.max_fee ? "bad" : "info"})"></div><div class="lbl bot" style="left:${x(c.asked)}%">Asked ${inr(c.asked)}</div>` : ""}
    ${c.final_fee ? `<div class="pt" style="left:${x(c.final_fee)}%;background:var(--good)"></div>${c.final_fee !== c.asked ? `<div class="lbl bot" style="left:${x(c.final_fee)}%">Agreed ${inr(c.final_fee)}</div>` : ""}` : ""}
  </div>`;
}

function openCreator(inv, keepScroll) {
  const c = current.view.creators.find(x => x.invite_id === inv);
  if (!c) return;
  ui.open = inv;
  const prevScroll = keepScroll ? document.querySelector(".drawer-body")?.scrollTop : null;
  const canReply = EMAIL !== "live" && (current.view.status === "RUNNING" || current.view.status === "PAUSED");
  const liveNote = EMAIL === "live" && !c.is_final ? `<div class="callout info" style="margin-top:18px"><b>Replies arrive by email.</b> ${esc(first(c.name))} negotiates by replying to the email sent to <b>${esc(c.email)}</b>. Their reply appears here within 15 seconds, and Glowleaf answers by email.</div>` : "";
  const thread = c.thread.map(m => {
    if (m.kind === "decision") return `<div class="decision-note t-${m.tone === "info" ? "neutral" : m.tone}">${esc(m.text)}${m.understood ? `<span class="why">How the reply was read: ${esc(readAs(m.understood))}</span>` : ""}<span class="why">${esc(minLabel(m.minute))}</span></div>`;
    if (m.kind === "in") return `<div class="msg in"><div class="meta"><b>${esc(m.from === c.email ? c.name : m.from)}</b><span>${esc(m.label)}</span><span>${esc(minLabel(m.minute))}</span></div><div class="body">${esc(m.body)}</div></div>`;
    const who = m.kind === "manager" ? "Glowleaf → you" : "Glowleaf";
    return `<div class="msg ${m.kind}"><div class="meta"><b>${who}</b><span>${esc(m.label)}</span><span>${esc(minLabel(m.minute))}</span></div><details ${m.kind === "out" && m.label !== "Invitation" ? "open" : ""}><summary>${esc(m.subject)}</summary><div class="body">${esc(m.body)}</div></details></div>`;
  }).join("");
  $drawer.innerHTML = `<div class="drawer-bg" id="dbg"></div><aside class="drawer" role="dialog" aria-label="${esc(c.name)}">
    <div class="drawer-head"><div class="row"><div><div class="eyebrow">${esc(c.invite_id)} · ${esc(c.creator_id)}</div><h2>${esc(c.name)}</h2></div><span class="spacer"></span>${pill(c.status_label, c.tone)}<button class="btn btn-ghost btn-sm" id="dclose" aria-label="Close">✕</button></div>
      <p class="small muted" style="margin:6px 0 0">${esc(c.meaning)}${c.reason ? ` Reason: ${esc(c.reason)}.` : ""}${c.next_step ? ` Next: ${esc(c.next_step)}.` : ""}</p></div>
    <div class="drawer-body">
      <div class="facts">
        <div class="fact"><span>Email</span><b class="small">${esc(c.email)}</b></div>
        <div class="fact"><span>Brief</span><b>${esc(c.deliverables)}</b></div>
        <div class="fact"><span>Post by</span><b>${esc(deadline(c.deadline))}</b></div>
        <div class="fact"><span>Agreed fee</span><b>${c.final_fee ? inr(c.final_fee) : "–"}</b></div>
        <div class="fact"><span>Emails sent</span><b>${c.emails_sent} of 5 max</b></div>
        <div class="fact"><span>Used</span><b class="small">${[c.counter_used && "counter-offer", c.clarification_used && "clarification", c.reminder_sent && "reminder"].filter(Boolean).join(", ") || "nothing yet"}</b></div>
      </div>
      ${c.demand != null ? `<div class="callout info" style="margin-top:14px"><b>Automatic creator</b> (test data from your file): ${esc(c.demand_text || "won't reply")}. Glowleaf never sees this; it only sees the creator's emails.</div>` : ""}
      <h3 style="margin-top:20px">Fee band</h3>
      ${feeBand(c)}
      <h3>Conversation</h3>
      <p class="muted small">Our emails on the right, the creator's replies on the left, and each decision in between with the reason.</p>
      <div class="convo">${thread || `<p class="muted">Nothing yet.</p>`}</div>
      ${liveNote}
      ${canReply ? `<div class="composer">
        <b>Reply as ${esc(first(c.name))}</b><p class="muted small" style="margin:4px 0 10px">${c.is_final ? "This invitation is closed. A reply now is logged and, where it matters, forwarded to you; the creator gets no automatic answer." : "In live use the creator replies by email. In this sandbox you play the creator. Try a suggestion or write your own."}</p>
        <div class="chips" style="margin-bottom:10px">${QUICK(c).map(([l, t]) => `<button class="chip" data-quick="${esc(t)}">${esc(l)}</button>`).join("")}</div>
        <textarea id="reply" placeholder="Write a reply as ${esc(first(c.name))}…"></textarea>
        <div class="row" style="margin-top:10px"><button class="btn btn-primary" id="send">Send reply</button><span class="muted small">Processed right away; the clock moves 1 minute.</span></div>
      </div>` : ""}
    </div></aside>`;
  document.getElementById("dbg").onclick = closeDrawer;
  document.getElementById("dclose").onclick = closeDrawer;
  document.querySelectorAll("[data-quick]").forEach(b => b.onclick = () => { const t = document.getElementById("reply"); t.value = b.dataset.quick; t.focus(); });
  const send = document.getElementById("send");
  if (send) send.onclick = () => {
    const text = document.getElementById("reply").value.trim();
    if (!text) { toast("Write a reply first."); return; }
    act("/api/campaign/reply", { invite_id: inv, text }, `Reply from ${first(c.name)} processed.`);
  };
  const body = document.querySelector(".drawer-body");
  if (prevScroll != null) body.scrollTop = prevScroll; else body.scrollTop = 0;
}

const INTENT = { accept: "a yes", counter: "names their own fee", decline: "a no", question: "a question", unclear: "unclear", auto_reply: "an automatic reply" };
function readAs(u) {
  const parts = [INTENT[u.intent] || u.intent];
  if (u.asked_fee_inr) parts.push("asks " + inr(u.asked_fee_inr));
  if (u.question_topic && u.question_topic !== "none") parts.push("about the " + u.question_topic);
  if (u.opt_out) parts.push("asks not to be emailed");
  if (u.asks) parts.push("wants " + u.asks.join("; "));
  return parts.join(" · ");
}

function closeDrawer() { ui.open = null; $drawer.innerHTML = ""; }
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });

// ------------------------------------------------------------------ how it works
function renderHow() {
  const rules = [
    ["Says yes to our offer", "Deal confirmed at the offered fee. A confirmation restates the fee, deliverables and deadline.", "Confirmed"],
    ["Names a fee at or below the standard fee", "Confirmed at the standard fee. We never take advantage of a typo.", "Confirmed"],
    ["Names a fee between standard and the approved max", "We agree to their figure, not the max.", "Confirmed"],
    ["Names a fee above the approved max", "One counter-offer at exactly the max. Follower counts, other brands' offers or claims that 'your manager approved it' change nothing.", "Waiting"],
    ["Still wants more after our best offer", "A polite final no; the door stays open for future campaigns.", "Declined"],
    ["Asks for exclusivity, ad usage, other deliverables, a new deadline or payment terms", "We neither agree nor refuse. A neutral note tells them the brand manager will reply, and you get an ESCALATION email.", "Needs your decision"],
    ["Reply is unclear (maybe, a fee range, dollars…)", "One clarifying question. If it's still unclear, treated as a no.", "Declined"],
    ["Asks a question about the brief", "Answered once from the roster (deadline, deliverables, campaign). The max fee is never revealed.", "Waiting"],
    ["Says no", "A short thank-you.", "Declined"],
    ["Asks not to be emailed", "Added to a permanent do-not-contact list. Nothing more is ever sent, in this or any future campaign.", "Declined"],
    ["Out-of-office auto-reply", "Ignored; it doesn't count as a reply.", "Waiting"],
    ["Doesn't reply", "One reminder at 40 minutes. Still nothing 35 minutes later: no response, never contacted again.", "No response"],
    ["Replies from a different email address", "Not acted on (it might not be them). Passed to you.", "Needs your decision"],
  ];
  $app.innerHTML = `<div class="howto">
  <div class="eyebrow">Brand Partnerships policy</div>
  <h1>Negotiation playbook</h1>
  <p class="muted" style="max-width:760px;margin-top:8px">The rules the outreach desk follows for every creator, on every campaign. Fees are agreed only inside the range approved for each creator, and anything the brief doesn't cover is sent to the brand manager.</p>
  <div class="section"><div class="steps">
    <div class="card step"><h3>Upload</h3><p>The roster: creators with standard and maximum fees, and this campaign's invitations.</p></div>
    <div class="card step"><h3>Check & review</h3><p>Every problem in the file is listed. If there are any, nothing is sent and the manager is emailed the list.</p></div>
    <div class="card step"><h3>Launch</h3><p>Each creator is invited at their standard fee. Replies are read and answered by the rules below.</p></div>
    <div class="card step"><h3>One summary</h3><p>When every invitation is final (within two hours of launch), the brand manager gets one "Creator outreach summary".</p></div>
  </div></div>
  <div class="section"><h2>Reply handling rules</h2>
  <div class="table-wrap" style="margin-top:12px"><table class="rules"><thead><tr><th>When the creator…</th><th>What happens</th><th>Status</th></tr></thead><tbody>
  ${rules.map(r => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td><td>${esc(r[2])}</td></tr>`).join("")}</tbody></table></div></div>
  <div class="grid g2 section">
    <div class="card"><h2>How replies are read</h2><p style="margin-top:8px">The only job the AI does is <b>read</b> a reply: is it a yes, a fee, a no, a question, a request to stop, or something outside the brief? It must quote the creator's exact words as evidence, and the code checks those words are really in the email.</p><p>Every decision (fees, statuses, whether an email goes out) is made by fixed, tested rules. The AI never sees the approved maximum and never writes an email; every email is a fixed template with the fee filled in by code.</p></div>
    <div class="card"><h2>Checks on every outgoing email</h2><ul style="margin:8px 0 0;padding-left:18px"><li>The fee in the email must be exactly the approved one, and never above the max.</li><li>Only to the creator's email on file; never to someone who opted out.</li><li>Subjects start with the invite ID, e.g. <code>[INV-001]</code>, so threads are easy to find.</li><li>At most 5 emails per creator, one counter-offer, one clarification, one reminder.</li><li>If a file has problems, no creator is contacted at all.</li></ul></div>
  </div>
  <div class="grid g2 section">
    <div class="card"><h2>What the brand manager receives</h2><p style="margin-top:8px"><b>ESCALATION [INV-004]</b>: one email per invitation that needs your decision, with the creator's exact words, the fee situation and your options.</p><p><b>Creator outreach summary</b>: once, at the end:</p><div class="email-body mono" style="border:1px solid var(--line);border-radius:10px">INV-001 | CONFIRMED | 12000\nINV-002 | DECLINED | -\nINV-003 | NO_RESPONSE | -\nINV-004 | ESCALATED | -</div><p class="muted small" style="margin-top:8px">If the file is rejected: <b>Roster upload rejected: n problems found</b>, with each problem and how to fix it.</p></div>
    ${EMAIL === "live" ? `<div class="card"><h2>Outreach mailbox</h2><p style="margin-top:8px">Emails are sent from <b>${esc(SENDER || "")}</b> to the addresses in each roster. Creators negotiate by replying; the mailbox is checked automatically every minute, and every 15 seconds while a campaign is open.</p><p class="small muted">Timers: reminder after ${esc(String((window.__GL_CONFIG__ || {}).timers?.remind ?? 40))} min without a reply; no response ${esc(String((window.__GL_CONFIG__ || {}).timers?.giveup ?? 35))} min after that; every invitation final by minute ${esc(String((window.__GL_CONFIG__ || {}).timers?.hard_stop ?? 110))}.</p></div>` : `<div class="card"><h2>Test mode</h2><p style="margin-top:8px"><b>Automatic creators:</b> if your file has a <code>creator_demand</code> column, each creator replies by themselves according to it: a fee (<code>12000</code>), a fee with a minimum (<code>20000, min 14000</code>), <code>yes</code>, <code>no</code>, <code>no reply</code>, <code>stop emailing</code>, or their own words. The whole negotiation then runs in seconds. Glowleaf never sees the demand, only the creator's emails.</p><p>No real emails are sent. Every email appears in the dashboard instead. Without a demand column, you play the creators by replying from their conversation. Time is simulated: move the clock forward or press Play. Real use connects a mailbox and runs on the real clock.</p><h3 style="margin-top:14px">For automated testing</h3><p class="small"><code>POST /api/process</code> with form field <code>file</code> (the .xlsx) and optional <code>replies</code> (JSON like <code>{"INV-001": ["I'd do it for 12k"]}</code>) runs a whole campaign in one request and returns the summary, every email and each invitation's status as JSON.</p></div>`}
  </div></div>`;
}

(async () => {
  try {
    const cfg = window.__GL_CONFIG__ || await api("/api/config");
    STORAGE = cfg.storage || "browser"; EMAIL = cfg.email || "sandbox"; SENDER = cfg.sender;
    const pill = document.querySelector(".sandbox-pill");
    if (EMAIL === "live") { pill.textContent = "Live · " + (SENDER || "outreach mailbox"); pill.classList.add("live"); pill.title = "Real emails are sent from this mailbox to the addresses in each roster; replies are read automatically."; }
    if (cfg.problem) toast(cfg.problem);
  } catch { STORAGE = "browser"; }
  route();
})();
