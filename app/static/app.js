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
let STORAGE = "browser";             // "database" when the server has Neon configured (see /api/config)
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
function stopAuto() { if (ui.auto) { clearInterval(ui.auto); ui.auto = null; } }

// ------------------------------------------------------------------ router
function route() {
  stopAuto(); closeDrawer();
  document.getElementById("toast").classList.remove("show");
  const h = location.hash || "#/";
  const m = h.match(/^#\/c\/([\w-]+)/);
  if (m) { setNav(""); ui.tab = "overview"; ui.filter = "all"; ui.q = ""; return renderCampaign(m[1]); }
  if (h.startsWith("#/new")) { setNav("new"); return renderNew(); }
  if (h.startsWith("#/how")) { setNav("how"); return renderHow(); }
  setNav("home"); renderHome();
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------------ home
const LEAF_ART = `<svg class="hero-art" viewBox="0 0 200 200" aria-hidden="true"><circle cx="100" cy="100" r="92" fill="currentColor" opacity=".07"/><path d="M100 178c-6-40 6-80 46-120 9-9 21-16 30-19 3 35-8 72-33 97-13 14-28 22-43 26Z" fill="currentColor" opacity=".85"/><path d="M98 178c-33-8-61-37-68-77-2-14-2-28 0-42 28 10 51 29 63 55 9 18 11 40 5 64Z" fill="currentColor" opacity=".45"/><path d="M99 178c2-32 16-65 44-96" stroke="#fff" stroke-width="3" fill="none" stroke-linecap="round" opacity=".8"/></svg>`;

async function renderHome() {
  let list = [];
  try { list = await listCampaigns(); } catch (e) { toast(e.message); }
  const cards = list.map(c => {
    const g = c.groups || {}; const t = g.total || 1;
    const seg = (n, cls) => n ? `<span class="${cls}" style="width:${(n / t) * 100}%"></span>` : "";
    const tone = { COMPLETE: "good", RUNNING: "info", PREFLIGHT: "neutral", REJECTED: "bad", PAUSED: "warn" }[c.status] || "neutral";
    return `<a class="card camp-card" href="#/c/${esc(c.id)}">
      <div class="row"><span class="camp-title">${esc(c.title)}</span><span class="spacer"></span>${pill(c.status_label, tone)}</div>
      <div class="muted small">${esc(c.file || "")} · updated ${esc(fmtDate(c.updated))}</div>
      ${c.status === "REJECTED" ? `<div class="small" style="color:var(--bad)">File had problems; nothing was sent.</div>` : `
      <div class="mini-bar">${seg(g.confirmed, "b-good")}${seg(g.in_progress, "b-info")}${seg(g.needs_you, "b-warn")}${seg(g.declined, "b-bad")}${seg(g.no_response, "b-muted")}</div>
      <div class="row small"><span><b>${g.confirmed || 0}</b> confirmed</span><span><b>${g.needs_you || 0}</b> need you</span><span><b>${g.total || 0}</b> creators</span><span class="spacer"></span><span>${inr(c.committed)} committed</span></div>`}
    </a>`;
  }).join("");
  $app.innerHTML = `
  <section class="hero">
    <div>
      <div class="eyebrow">Glowleaf · Creator collaborations</div>
      <h1>Lock a whole campaign's creators in one afternoon, not nine days.</h1>
      <p>Upload the campaign roster. Glowleaf invites every creator at their standard fee, reads their replies, agrees fees only inside the band you approved, and sends you the few that need your judgement. When everyone is accounted for, you get one summary.</p>
      <div class="row"><a class="btn btn-primary btn-lg" href="#/new">Start a new campaign</a><button class="btn btn-ghost btn-lg" id="try-sample">Try it with a sample roster</button></div>
    </div>
    ${LEAF_ART}
  </section>
  <section class="section">
    <div class="steps">
      <div class="card step"><h3>Upload the roster</h3><p>The Excel file with your creators and this campaign's invitations.</p></div>
      <div class="card step"><h3>We check it first</h3><p>Any problem in the file is listed for you, and no creator is emailed until it's fixed.</p></div>
      <div class="card step"><h3>Launch outreach</h3><p>Invites go out at the standard fee. Replies are read and answered within your approved fees.</p></div>
      <div class="card step"><h3>Hear back once</h3><p>Decisions only you can make come to you. Everything else ends in one summary within 2 hours.</p></div>
    </div>
  </section>
  <section class="section">
    <div class="section-head"><h2>Your campaigns</h2>${list.length ? `<a class="btn btn-ghost btn-sm" href="#/new">+ New campaign</a>` : ""}</div>
    ${list.length ? `<div class="grid g3">${cards}</div>` :
      `<div class="card empty"><h3>No campaigns yet</h3><p>Start one with your roster, or try the 20-creator sample to see every kind of reply.</p><a class="btn btn-primary" href="#/new">Start a new campaign</a></div>`}
    <p class="muted small" style="margin-top:12px">${STORAGE === "database" ? "Campaigns are saved in the Glowleaf database, so they're available on any device." : "Campaigns are kept in this browser."}</p>
  </section>`;
  document.getElementById("try-sample").onclick = () => checkSample("demo_roster_20.xlsx");
}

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
  $app.innerHTML = `<div class="card empty"><span class="spinner"></span> Loading campaign…</div>`;
  const c = await loadCampaign(id);
  if (!c) { $app.innerHTML = `<div class="card empty"><h2>Campaign not found</h2><p>${STORAGE === "database" ? "It may have been deleted." : "Campaigns are kept in the browser where they were created."}</p><a class="btn btn-primary" href="#/new">Start a new campaign</a></div>`; return; }
  current = { id, ...c };
  draw();
}

async function act(path, data, okMsg, replaces) {
  if (ui.busy) return;
  ui.busy = true; document.body.classList.add("busy");
  try {
    const r = await post(path, { ...(STORAGE === "database" ? { id: current.id } : { snapshot: current.snapshot }), ...data });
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
  if (v.status === "REJECTED") return drawRejected(v);
  if (v.status === "PREFLIGHT") return drawReview(v);
  drawDashboard(v);
  if (ui.open) openCreator(ui.open, true);
}

function drawRejected(v) {
  const mail = v.inbox[0];
  $app.innerHTML = `
  <p><a href="#/">← Campaigns</a></p>
  <h1>We found problems in the file</h1>
  <p class="muted">${esc(v.filename)}</p>
  ${stepper(2)}
  <div class="callout bad"><b>Nothing was sent to any creator.</b> Fix the ${v.errors.length} problem${v.errors.length === 1 ? "" : "s"} below and upload the file again. All of them are listed at once so you can fix the file in one go.</div>
  <div class="table-wrap section"><table><thead><tr><th>#</th><th>Where</th><th>Problem</th><th>How to fix</th></tr></thead><tbody>
  ${v.errors.map((p, i) => `<tr><td>${i + 1}</td><td class="num">${esc(p.sheet || "File")}${p.row ? `, row ${p.row}` : ""}${p.column ? `<span class="sub">${esc(p.column)}</span>` : ""}</td><td>${esc(p.message)}</td><td class="muted">${esc(p.fix)}</td></tr>`).join("")}
  </tbody></table></div>
  ${v.warnings.length ? `<details class="card section"><summary><b>${v.warnings.length} warning${v.warnings.length === 1 ? "" : "s"}</b> (these alone would not block the upload)</summary><ul>${v.warnings.map(w => `<li>${esc(w.text)}</li>`).join("")}</ul></details>` : ""}
  ${mail ? `<div class="section"><h2>Email sent to ${esc(mail.to)}</h2><p class="muted small">The brand manager is told clearly what's wrong.</p>${emailCard(mail)}</div>` :
           `<div class="callout warn section">No valid manager or uploader email was found, so the problems are shown here only.</div>`}
  ${partialCard(v)}
  <div class="row section"><a class="btn btn-primary" href="#/new">Upload a corrected file</a><button class="btn btn-ghost" id="del">Discard this upload</button></div>`;
  document.getElementById("del").onclick = async () => {
    if (!confirm("Discard this rejected upload? It will be removed from your campaigns list. Nothing was sent to anyone.")) return;
    await deleteCampaign(current.id); toast("Upload discarded."); location.hash = "#/";
  };
  const go = document.getElementById("proceed");
  if (go) go.onclick = () => act("/api/campaign/proceed", {}, "Continuing with the complete invitations only.", true);
}

function partialCard(v) {
  const p = v.partial;
  if (!p) return "";
  if (!p.possible) return `<div class="card section"><h2>Can I continue without the incomplete rows?</h2><p class="muted" style="margin-top:6px">${esc(p.why_not || "Not with this file.")} Please fix the file and upload it again.</p></div>`;
  const rows = Object.entries(p.skipped);
  return `<div class="card section" style="border-left:4px solid var(--leaf)">
    <h2>Or continue with the ${p.clean.length} complete invitation${p.clean.length === 1 ? "" : "s"}</h2>
    <p style="margin-top:6px">${p.clean.length} of ${p.clean.length + rows.length} invitations have everything they need (<b>${esc(p.clean.join(", "))}</b>). You can go ahead with those now. The ${rows.length} with problems will <b>not be contacted</b>; they'll be listed as <b>Missing data: not contacted</b> and appear in your summary as ESCALATED, so every invitation is still accounted for. You can fix them and run them in a new upload later.</p>
    <div class="table-wrap" style="margin-top:12px"><table><thead><tr><th>Will be skipped</th><th>Why</th></tr></thead><tbody>
    ${rows.map(([inv, why]) => `<tr><td class="num"><b>${esc(inv)}</b></td><td class="small">${why.map(esc).join("<br>")}</td></tr>`).join("")}
    </tbody></table></div>
    <div class="row" style="margin-top:14px"><button class="btn btn-primary" id="proceed">Continue with ${p.clean.length} complete invitation${p.clean.length === 1 ? "" : "s"}</button><span class="muted small">Nothing is sent yet: you'll review them before launching.</span></div>
  </div>`;
}

function drawReview(v) {
  const p = v.preview;
  $app.innerHTML = `
  <p><a href="#/">← Campaigns</a></p>
  <div class="row"><h1>${esc(v.title)}</h1></div>
  <p class="muted">${esc(v.filename)} · checked ${esc(fmtDate(v.uploaded_at))}</p>
  ${stepper(2)}
  ${p.skipped_missing_data && p.skipped_missing_data.length
    ? `<div class="callout good"><b>${p.will_contact} complete invitation${p.will_contact === 1 ? " is" : "s are"} ready.</b> The ${p.skipped_missing_data.length} with missing data ${p.skipped_missing_data.length === 1 ? "is" : "are"} skipped and won't be contacted. Nothing has been sent yet. Review, then launch.</div>`
    : `<div class="callout good"><b>The roster passed every check.</b> Nothing has been sent yet. Review the creators, the budget and the first email, then launch.</div>`}
  <div class="grid g5 section">
    ${kpi("Invitations", p.invitations, "rows in this campaign", "var(--leaf)")}
    ${kpi("Will be emailed", p.will_contact, p.skipped_suppressed.length ? `${p.skipped_suppressed.length} skipped: asked not to be emailed` : "everyone on the list", "var(--info)")}
    ${kpi("Budget at standard", inr(p.budget_min), "if every creator accepts the standard fee", "var(--good)")}
    ${kpi("Budget ceiling", inr(p.budget_max), "the most possible: every creator at their approved max", "var(--warn)")}
  </div>
  ${p.skipped_missing_data && p.skipped_missing_data.length ? `<div class="callout warn section"><b>${p.skipped_missing_data.length} invitation${p.skipped_missing_data.length === 1 ? "" : "s"} skipped because of missing data</b> and won't be contacted: ${esc(p.skipped_missing_data.map(x => x.invite_id).join(", "))}. They'll appear in your summary as ESCALATED.<ul style="margin:8px 0 0">${p.skipped_missing_data.map(x => `<li class="small"><b>${esc(x.invite_id)}</b>: ${esc(x.why.replace("Not contacted because the roster has missing or invalid data: ", ""))}</li>`).join("")}</ul></div>` : ""}
  ${v.warnings.length ? `<details class="card section"><summary><b>${v.warnings.length} warning${v.warnings.length === 1 ? "" : "s"}</b> to look at (they don't block the launch)</summary><ul>${v.warnings.map(w => `<li>${esc(w.text)}</li>`).join("")}</ul></details>` : ""}
  <div class="section-head section"><h2>Creators in this campaign</h2><span class="muted small">Summary and escalations go to: ${esc(p.managers.join(", "))}</span></div>
  <div class="table-wrap"><table><thead><tr><th>Invite</th><th>Creator</th><th>Brief</th><th>Deadline</th><th>Standard fee</th><th>Approved max</th></tr></thead><tbody>
  ${v.creators.filter(c => c.status !== "ESCALATED").map(c => `<tr><td class="num">${esc(c.invite_id)}</td><td>${esc(c.name)}<span class="sub">${esc(c.email)} · ${esc(c.niche || "")}</span>${c.opted_out ? `<span class="sub" style="color:var(--bad)">Asked not to be emailed: won't be contacted</span>` : ""}</td><td>${esc(c.deliverables)}<span class="sub">${esc(c.campaign)}</span></td><td class="num">${esc(deadline(c.deadline))}</td><td class="num">${inr(c.standard_fee)}</td><td class="num">${inr(c.max_fee)}</td></tr>`).join("")}
  </tbody></table></div>
  ${p.first_email ? `<div class="section"><h2>The first email each creator receives</h2><p class="muted small">Shown for ${esc(p.first_email.to)}. Every creator gets the same email with their own fee; the fee always comes from the roster, never from the AI.</p>${emailCard({ to: p.first_email.to, subject: p.first_email.subject, body: p.first_email.body, label: "Invitation" })}</div>` : ""}
  <div class="card section">
    <h2>Ready to launch?</h2>
    <p class="muted" style="margin-top:6px">When you launch, invitations go out and the 2-hour clock starts. Creators who don't reply get one reminder at 40 minutes. Everyone is accounted for by minute 110, and you get one summary email.</p>
    <div class="row"><button class="btn btn-primary btn-lg" id="launch">Launch outreach</button><a class="btn btn-ghost" href="#/new">Upload a different file</a></div>
  </div>`;
  document.getElementById("launch").onclick = () => act("/api/campaign/start", {}, "Outreach launched: invitations sent.");
}

function kpi(label, value, note, color) {
  return `<div class="card kpi"><div class="eyebrow"><span class="dot" style="background:${color}"></span>${esc(label)}</div><div class="value">${value}</div><p>${esc(note)}</p></div>`;
}

function clockPanel(v) {
  const t = v.timeline, m = Math.max(0, Math.min(v.minute || 0, t.window)), pct = x => (x / t.window) * 100;
  const done = v.status === "COMPLETE";
  return `<div class="card clock">
    <div class="clock-top">
      <div><div class="eyebrow">Outreach clock</div><div class="clock-min">${done ? "Complete" : `Minute ${Math.floor(m)} of ${t.window}`}</div></div>
      <span class="spacer"></span>
      ${done ? `<span class="muted small">Finished at minute ${Math.round(v.minute)}${v.summary ? "; summary sent" : ""}</span>` : `
      <div class="row">
        <button class="btn btn-ghost btn-sm" data-adv="5">+5 min</button>
        <button class="btn btn-ghost btn-sm" data-adv="15">+15 min</button>
        <button class="btn btn-ghost btn-sm" id="auto">${ui.auto ? "Pause" : "▶ Play (1 min/sec)"}</button>
        <button class="btn btn-primary btn-sm" id="toend">Run to the end</button>
      </div>`}
    </div>
    <div class="track"><div class="track-fill" style="width:${pct(m)}%"></div>
      <div class="marker" style="left:${pct(t.remind)}%">Reminders<br>${t.remind} min</div>
      <div class="marker below" style="left:${pct(t.remind + t.giveup)}%">No response<br>${t.remind + t.giveup} min</div>
      <div class="marker" style="left:${pct(t.hard_stop)}%">All final<br>${t.hard_stop} min</div>
    </div>
    ${done ? "" : `<p class="muted small" style="margin:0">Sandbox: no real email is sent and time is simulated. Move the clock forward with these buttons, and reply as any creator from their row below. In live use, creators reply by email and the clock is real.</p>`}
  </div>`;
}

function drawDashboard(v) {
  const g = v.groups, b = v.budget;
  const tabs = [["overview", "Overview", 0], ["creators", "Creators", g.total], ["decisions", "Needs your decision", g.needs_you], ["inbox", "Your inbox", v.inbox.length], ["activity", "Activity", v.activity.length]];
  $app.innerHTML = `
  <p><a href="#/">← Campaigns</a></p>
  <div class="row"><h1>${esc(v.title)}</h1><span class="spacer"></span>${pill(v.status_label, v.status === "COMPLETE" ? "good" : v.status === "PAUSED" ? "warn" : "info")}</div>
  <p class="muted">${esc(v.filename)} · launched ${esc(fmtDate(v.started_at))} · reports to ${esc(v.managers.join(", "))}</p>
  ${stepper(3)}
  ${clockPanel(v)}
  <div class="tabs" role="tablist">${tabs.map(([k, l, n]) => `<button role="tab" class="${ui.tab === k ? "on" : ""}" data-tab="${k}">${l}${n ? `<span class="count ${k === "decisions" ? "hot" : ""}">${n}</span>` : ""}</button>`).join("")}</div>
  <div id="tab"></div>`;
  const tab = document.getElementById("tab");
  tab.innerHTML = { overview: overviewTab, creators: creatorsTab, decisions: decisionsTab, inbox: inboxTab, activity: activityTab }[ui.tab](v);
  document.querySelectorAll("[data-tab]").forEach(x => x.onclick = () => { ui.tab = x.dataset.tab; drawDashboard(v); });
  document.querySelectorAll("[data-adv]").forEach(x => x.onclick = () => act("/api/campaign/advance", { minutes: +x.dataset.adv }));
  const toend = document.getElementById("toend");
  if (toend) toend.onclick = () => { stopAuto(); act("/api/campaign/advance", { to_end: true }, "Ran to the end of the outreach window."); };
  const auto = document.getElementById("auto");
  if (auto) auto.onclick = () => {
    if (ui.auto) { stopAuto(); drawDashboard(current.view); return; }
    ui.auto = setInterval(() => { if (current.view.status === "COMPLETE") { stopAuto(); drawDashboard(current.view); return; } act("/api/campaign/advance", { minutes: 1 }); }, 1000);
    drawDashboard(v);
  };
  bindCreatorLinks();
  const chips = document.querySelectorAll("[data-filter]");
  chips.forEach(x => x.onclick = () => { ui.filter = x.dataset.filter; drawDashboard(current.view); });
  const s = document.getElementById("search");
  if (s) { s.oninput = () => { ui.q = s.value; const pos = s.selectionStart; drawDashboard(current.view); const n = document.getElementById("search"); n.focus(); n.setSelectionRange(pos, pos); }; }
}

function bindCreatorLinks() {
  document.querySelectorAll("[data-open]").forEach(x => x.onclick = e => { e.preventDefault(); openCreator(x.dataset.open); });
}

function overviewTab(v) {
  const g = v.groups, b = v.budget, total = g.total || 1;
  const seg = (n, cls) => n ? `<span class="${cls}" style="width:${(n / total) * 100}%"></span>` : "";
  const avg = g.confirmed ? Math.round(b.committed / g.confirmed) : null;
  return `
  <div class="grid g5">
    ${kpi("Confirmed", g.confirmed, "deals agreed and confirmed in writing", "var(--good)")}
    ${kpi("In conversation", g.in_progress, "waiting on the creator", "var(--info)")}
    ${kpi("Needs your decision", g.needs_you, "asked for something only you can decide", "var(--warn)")}
    ${kpi("Declined", g.declined, "said no, opted out or stayed unclear", "var(--bad)")}
    ${kpi("No response", g.no_response, "silent after one reminder", "var(--neutral)")}
  </div>
  <div class="card section"><div class="row"><b>${g.total - g.in_progress} of ${g.total} accounted for</b><span class="spacer"></span><span class="muted small">${g.in_progress ? `${g.in_progress} still in conversation` : "everyone has a final status"}</span></div>
    <div class="mini-bar" style="height:12px;margin-top:10px">${seg(g.confirmed, "b-good")}${seg(g.in_progress, "b-info")}${seg(g.needs_you, "b-warn")}${seg(g.declined, "b-bad")}${seg(g.no_response, "b-muted")}</div></div>
  <div class="grid g2 section">
    <div class="card">
      <div class="eyebrow">Budget</div>
      <div class="row" style="align-items:baseline;margin-top:6px"><span class="big">${inr(b.committed)}</span><span class="muted">committed across ${g.confirmed} confirmed deal${g.confirmed === 1 ? "" : "s"}</span></div>
      <dl class="kv" style="margin-top:12px">
        <dt>Same creators at standard fee</dt><dd class="num">${inr(b.confirmed_at_standard)}</dd>
        <dt>Same creators at approved max</dt><dd class="num">${inr(b.confirmed_at_max)}</dd>
        <dt>Saved vs. approved max</dt><dd class="num">${inr(b.confirmed_at_max - b.committed)}</dd>
        <dt>Average confirmed fee</dt><dd class="num">${inr(avg)}</dd>
        <dt>Whole roster range</dt><dd class="num">${inr(b.all_at_standard)} – ${inr(b.all_at_max)}</dd>
      </dl>
      <div class="callout ${b.above_max ? "bad" : "good"}" style="margin-top:14px"><b>${b.above_max} deal${b.above_max === 1 ? "" : "s"} above the approved maximum.</b> Fees are decided by fixed rules, never by the AI, and every email is checked before it's sent.</div>
    </div>
    <div class="card">
      <div class="eyebrow">Your summary email</div>
      ${v.summary ? `<p class="muted small" style="margin-top:6px">Sent to ${esc(v.summary.to)} once every invitation was final.</p><div class="email"><div class="email-head"><b>${esc(v.summary.subject)}</b>To: ${esc(v.summary.to)}</div><div class="email-body mono">${esc(v.summary.body)}</div></div><button class="btn btn-ghost btn-sm" id="copy" style="margin-top:10px">Copy summary</button>` :
        `<p style="margin-top:8px">Not sent yet. You'll get exactly one summary when every invitation has a final status: <b>confirmed</b>, <b>declined</b>, <b>no response</b> or <b>escalated</b> to you.</p><p class="muted small">Preview of the lines so far:</p><div class="email-body mono" style="border:1px solid var(--line);border-radius:10px">${esc(v.creators.map(c => c.is_final ? c.summary_line : `${c.invite_id} | … in progress`).join("\n"))}</div>`}
    </div>
  </div>
  ${v.decisions.length ? `<div class="section">${decisionsTab(v, true)}</div>` : ""}
  <div class="section"><div class="section-head"><h2>Creators</h2><button class="btn btn-ghost btn-sm" onclick="ui.tab='creators';drawDashboard(current.view)">See all with filters</button></div>${creatorTable(v.creators)}</div>`;
}

function creatorTable(list) {
  if (!list.length) return `<div class="card empty">No creators match.</div>`;
  return `<div class="table-wrap"><table><thead><tr><th>Invite</th><th>Creator</th><th>Status</th><th>Standard / max</th><th>They asked</th><th>Agreed fee</th><th>Emails</th><th>Next</th><th></th></tr></thead><tbody>
  ${list.map(c => `<tr class="clickable" data-open="${esc(c.invite_id)}">
    <td class="num">${esc(c.invite_id)}</td>
    <td>${esc(c.name)}<span class="sub">${esc(c.niche || "")} · ${esc(c.deliverables)}</span></td>
    <td>${pill(c.status_label, c.tone)}${c.reason ? `<span class="sub">${esc(c.reason)}</span>` : ""}</td>
    <td class="num">${c.max_fee ? `${inr(c.standard_fee)} / ${inr(c.max_fee)}` : "–"}</td>
    <td class="num">${c.asked ? inr(c.asked) : "–"}</td>
    <td class="num"><b>${c.final_fee ? inr(c.final_fee) : "–"}</b></td>
    <td class="num">${c.emails_sent}</td>
    <td class="small muted">${esc(c.next_step || (c.is_final ? "Done" : ""))}</td>
    <td><a href="#" data-open="${esc(c.invite_id)}" class="small">Open ›</a></td></tr>`).join("")}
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

function decisionsTab(v, compact) {
  if (!v.decisions.length) return `<div class="card empty"><h3>Nothing needs you right now</h3><p>When a creator asks for something the brief doesn't cover (exclusivity, using their content in ads, different deliverables, deadline or payment terms), it comes here. The system never agrees or refuses on your behalf.</p></div>`;
  return `${compact ? `<div class="section-head"><h2>Needs your decision</h2></div>` : `<p class="muted">These creators asked for something outside the brief, or something went wrong that a person should look at. The system has stopped replying to them. You'll find the full details in the email sent to you.</p>`}
  <div class="grid g2">${v.decisions.map(d => `<div class="card decision">
    <div class="row"><h3>${esc(d.name)}</h3><span class="muted small">${esc(d.invite_id)}</span><span class="spacer"></span>${pill("Needs your decision", "warn")}</div>
    <p class="small" style="margin-top:6px"><b>Why:</b> ${esc(d.reason)}</p>
    ${d.quote ? `<div class="quote">“${esc(d.quote.trim())}”</div>` : ""}
    ${d.missing_data ? `<p class="small"><b>What to fix:</b> ${esc((d.detail || "").replace("Not contacted because the roster has missing or invalid data: ", ""))}</p><p class="small muted">Fix the row and include it in a new upload; this creator was never emailed.</p>` :
    `<dl class="kv small"><dt>Standard / max</dt><dd>${inr(d.standard_fee)} / ${inr(d.max_fee)}</dd><dt>They asked</dt><dd>${d.asked ? inr(d.asked) : "–"}</dd></dl>`}
    <div class="row" style="margin-top:12px"><a href="#" class="btn btn-ghost btn-sm" data-open="${esc(d.invite_id)}">Open conversation</a></div>
    ${d.email ? `<details style="margin-top:10px"><summary class="small"><b>Email sent to you:</b> ${esc(d.email.subject)}</summary>${emailCard({ to: d.email.recipient, subject: d.email.subject, body: d.email.body })}</details>` : ""}
  </div>`).join("")}</div>`;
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
  const canReply = current.view.status === "RUNNING" || current.view.status === "PAUSED";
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
      <h3 style="margin-top:20px">Fee band</h3>
      ${feeBand(c)}
      <h3>Conversation</h3>
      <p class="muted small">Our emails on the right, the creator's replies on the left, and each decision in between with the reason.</p>
      <div class="convo">${thread || `<p class="muted">Nothing yet.</p>`}</div>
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
  <h1>How Glowleaf Creator Studio works</h1>
  <p class="muted" style="max-width:760px;margin-top:8px">Glowleaf runs about four influencer campaigns a month with 12–15 creators each. Negotiating by hand took about nine days per campaign, and about one deal in four closed above the approved rate. This tool closes deals within two hours, never above the approved maximum, and the brand manager hears back once.</p>
  <div class="section"><div class="steps">
    <div class="card step"><h3>1. Upload</h3><p>The roster: creators with standard and maximum fees, and this campaign's invitations.</p></div>
    <div class="card step"><h3>2. Check & review</h3><p>Every problem in the file is listed. If there are any, nothing is sent and the manager is emailed the list.</p></div>
    <div class="card step"><h3>3. Launch</h3><p>Each creator is invited at their standard fee. Replies are read and answered by the rules below.</p></div>
    <div class="card step"><h3>4. One summary</h3><p>When all are final (by minute 110), you get "Creator outreach summary" with one line per invitation.</p></div>
  </div></div>
  <div class="section"><h2>How each reply is handled</h2>
  <div class="table-wrap" style="margin-top:12px"><table class="rules"><thead><tr><th>When the creator…</th><th>What happens</th><th>Status</th></tr></thead><tbody>
  ${rules.map(r => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td><td>${esc(r[2])}</td></tr>`).join("")}</tbody></table></div></div>
  <div class="grid g2 section">
    <div class="card"><h2>The AI reads; fixed rules decide</h2><p style="margin-top:8px">The only job the AI does is <b>read</b> a reply: is it a yes, a fee, a no, a question, a request to stop, or something outside the brief? It must quote the creator's exact words as evidence, and the code checks those words are really in the email.</p><p>Every decision (fees, statuses, whether an email goes out) is made by fixed, tested rules. The AI never sees the approved maximum and never writes an email; every email is a fixed template with the fee filled in by code.</p></div>
    <div class="card"><h2>Safety checks on every email</h2><ul style="margin:8px 0 0;padding-left:18px"><li>The fee in the email must be exactly the approved one, and never above the max.</li><li>Only to the creator's email on file; never to someone who opted out.</li><li>Subjects start with the invite ID, e.g. <code>[INV-001]</code>, so threads are easy to find.</li><li>At most 5 emails per creator, one counter-offer, one clarification, one reminder.</li><li>If a file has problems, no creator is contacted at all.</li></ul></div>
  </div>
  <div class="grid g2 section">
    <div class="card"><h2>What you receive</h2><p style="margin-top:8px"><b>ESCALATION [INV-004]</b>: one email per invitation that needs your decision, with the creator's exact words, the fee situation and your options.</p><p><b>Creator outreach summary</b>: once, at the end:</p><div class="email-body mono" style="border:1px solid var(--line);border-radius:10px">INV-001 | CONFIRMED | 12000\nINV-002 | DECLINED | -\nINV-003 | NO_RESPONSE | -\nINV-004 | ESCALATED | -</div><p class="muted small" style="margin-top:8px">If the file is rejected: <b>Roster upload rejected: n problems found</b>, with each problem and how to fix it.</p></div>
    <div class="card"><h2>About this sandbox</h2><p style="margin-top:8px">No real emails are sent. Every email appears in the dashboard instead, and you play the creators by replying from their conversation. Time is simulated: move the clock forward or press Play. Real use connects a mailbox and runs on the real clock.</p><h3 style="margin-top:14px">For automated testing</h3><p class="small"><code>POST /api/process</code> with form field <code>file</code> (the .xlsx) and optional <code>replies</code> (JSON like <code>{"INV-001": ["I'd do it for 12k"]}</code>) runs a whole campaign in one request and returns the summary, every email and each invitation's status as JSON.</p></div>
  </div></div>`;
}

(async () => {
  try { STORAGE = (await api("/api/config")).storage || "browser"; } catch { STORAGE = "browser"; }
  route();
})();
