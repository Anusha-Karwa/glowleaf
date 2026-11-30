"""HTTP interface: upload page, pre-flight preview, run dashboard, JSON API, and (sandbox mode
only) a mailbox + clock the simulator and eval harness drive from outside.

Run:  uvicorn app.api:app --reload
"""
from __future__ import annotations

import html
import json
import logging
import threading
import time
from contextlib import asynccontextmanager
from typing import Optional

import os

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel

from .clock import ManualClock, ScaledClock
from .config import Settings
from .db import DB
from .email_provider import SandboxEmailProvider, make_provider
from .engine import Engine
from .interpreter import make_interpreter
from .oneshot import process as process_oneshot

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ON_VERCEL = bool(os.environ.get("VERCEL"))

log = logging.getLogger("glowleaf")



class InboundIn(BaseModel):
    sender: str
    subject: str
    body: str
    in_reply_to: Optional[str] = None
    auto_submitted: bool = False


class Advance(BaseModel):
    minutes: float = 0
    tick: bool = True


class Faults(BaseModel):
    bounce: list[str] = []
    transient_failures: dict[str, int] = {}
    inbox_mode: Optional[str] = None


def build_engine(settings: Optional[Settings] = None) -> Engine:
    s = settings or Settings.from_env()
    if ON_VERCEL:
        # serverless: no background thread and only /tmp is writable. Timers advance on each request.
        s.WORKER_ENABLED = False
        if s.DATABASE_PATH.startswith("./") or s.DATABASE_PATH == "glowleaf.db":
            s.DATABASE_PATH = "/tmp/glowleaf.db"
    db = DB(s.DATABASE_PATH)
    clock = ManualClock() if s.CLOCK == "manual" else ScaledClock(s.TIME_SCALE)
    return Engine(s, db, make_provider(s, db), make_interpreter(s), clock)


def create_app(engine: Optional[Engine] = None) -> FastAPI:
    eng = engine or build_engine()
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            try:
                eng.tick()
            except Exception:  # the worker must never die silently
                log.exception("worker tick failed")
            stop.wait(eng.s.POLL_SECONDS)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        t = None
        if eng.s.WORKER_ENABLED:
            t = threading.Thread(target=worker, name="glowleaf-worker", daemon=True)
            t.start()
        yield
        stop.set()
        if t:
            t.join(timeout=5)

    app = FastAPI(title="Glowleaf Creator Outreach", lifespan=lifespan)
    app.state.engine = eng
    last_tick = {"t": 0.0}

    # ------------------------------------------------------------------ errors never crash the app
    def _err(status: int, message: str, detail=None) -> JSONResponse:
        body = {"ok": False, "error": message}
        if detail is not None:
            body["detail"] = detail
        return JSONResponse(body, status_code=status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        missing = [".".join(str(x) for x in e.get("loc", [])[1:]) for e in exc.errors()]
        return _err(400, "Invalid or missing input: " + ", ".join(m or "body" for m in missing)
                    + ". Send the roster as multipart form field 'file' (.xlsx).", exc.errors())

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404 and not request.url.path.startswith(("/api", "/sandbox")):
            return _page("Not found", "<h1>Page not found</h1><p><a href='/'>Go to the upload page</a></p>", status=404)
        return _err(exc.status_code, str(exc.detail))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        log.exception("unhandled error")
        return _err(500, f"Something went wrong while processing the request ({type(exc).__name__}). "
                         "Nothing was sent. Please check the input and try again.")

    @app.middleware("http")
    async def lazy_tick(request: Request, call_next):
        # Without a background worker (Vercel), timers advance whenever the app is used.
        if not eng.s.WORKER_ENABLED and eng.s.CLOCK != "manual" and time.monotonic() - last_tick["t"] > 1:
            last_tick["t"] = time.monotonic()
            try:
                eng.tick()
            except Exception:
                log.exception("lazy tick failed")
        return await call_next(request)

    async def _read_upload(file: Optional[UploadFile]) -> tuple[bytes, str]:
        if file is None or not getattr(file, "filename", None):
            raise HTTPException(400, "No file uploaded. Send the roster as multipart form field 'file' (.xlsx).")
        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"File too large (limit {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
        if not content:
            raise HTTPException(400, "The uploaded file is empty.")
        return content, file.filename or "roster.xlsx"

    def _parse_replies(raw: Optional[str]) -> dict:
        if raw is None or not str(raw).strip():
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(400, f"'replies' is not valid JSON ({exc.msg}). Expected "
                                     '{"INV-001": ["first reply", "second reply"]}.')
        if not isinstance(data, dict) or not all(isinstance(v, (list, str)) for v in data.values()):
            raise HTTPException(400, '\'replies\' must be an object like {"INV-001": ["first reply", "second reply"]}.')
        return data

    # ------------------------------------------------------------------ pages
    @app.get("/", response_class=HTMLResponse)
    def home():
        runs = eng.db.q("SELECT run_id, filename, status, uploaded_at FROM runs ORDER BY uploaded_at DESC LIMIT 20")
        rows = "".join(f"<tr><td><a href='/runs/{r['run_id']}'>{r['run_id']}</a></td><td>{html.escape(r['filename'] or '')}</td>"
                       f"<td><span class='st st-{r['status']}'>{r['status']}</span></td><td>{_t(r['uploaded_at'])}</td></tr>"
                       for r in runs) or "<tr><td colspan=4>No uploads yet.</td></tr>"
        body = f"""
<h1>Glowleaf creator outreach</h1>
<p class=muted>Upload the campaign roster. The file is checked first; nothing goes to creators until you confirm.</p>
<form class=card action="/upload" method="post" enctype="multipart/form-data">
  <label>Roster (.xlsx)<input type="file" name="file" accept=".xlsx" required></label>
  <label>Your email (for problems with the file)<input type="email" name="uploader_email" required placeholder="manager@glowleaf.in"></label>
  <button type="submit">Check roster</button>
</form>
<h2>Or: process instantly (compressed 2-hour run, simulated replies)</h2>
<form class=card action="/process" method="post" enctype="multipart/form-data">
  <label>Roster (.xlsx)<input type="file" name="file" accept=".xlsx" required></label>
  <label>Creator replies, optional (JSON)<textarea name="replies" rows="4" placeholder='{{"INV-001": ["I would do it for 12k"]}}'></textarea></label>
  <button type="submit">Process now</button>
  <p class=muted>Runs the whole campaign in one go: invites, replies, reminders, timeouts, escalations and the summary.
  Invitations without replies time out as NO_RESPONSE. Same as <code>POST /api/process</code>.</p>
</form>
<h2>Recent runs</h2>
<table><tr><th>Run</th><th>File</th><th>Status</th><th>Uploaded</th></tr>{rows}</table>
<p class=muted>Mode: {eng.s.MODE} · email: {eng.s.EMAIL_PROVIDER} · interpreter: {getattr(eng.interpreter, 'name', '?')} ·
clock: {eng.s.CLOCK}{'' if eng.s.CLOCK == 'manual' else f' ×{eng.s.TIME_SCALE:g}'}</p>"""
        return _page("Glowleaf outreach", body)

    @app.post("/upload", response_class=HTMLResponse)
    async def upload_form(file: Optional[UploadFile] = File(None), uploader_email: str = Form("")):
        try:
            content, name = await _read_upload(file)
        except HTTPException as exc:
            return _page("Upload problem", f"<p class=err>{html.escape(str(exc.detail))}</p><p><a href='/'>Back</a></p>", status=exc.status_code)
        out = eng.upload(content, name, uploader_email)
        return RedirectResponse(f"/runs/{out['run_id']}", status_code=303)

    @app.post("/process", response_class=HTMLResponse)
    async def process_form(file: Optional[UploadFile] = File(None), replies: str = Form(""), uploader_email: str = Form("")):
        try:
            content, name = await _read_upload(file)
            res = process_oneshot(content, name, uploader_email, _parse_replies(replies), eng.s)
        except HTTPException as exc:
            return _page("Input problem", f"<p class=err>{html.escape(str(exc.detail))}</p><p><a href='/'>Back</a></p>", status=exc.status_code)
        return _page("Result", _oneshot_html(res))

    @app.post("/runs/{run_id}/start")
    def start_form(run_id: str):
        eng.start(run_id)
        return RedirectResponse(f"/runs/{run_id}", status_code=303)

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def run_page(run_id: str):
        v = eng.run_view(run_id)
        if v is None:
            raise HTTPException(404)
        return _page(f"Run {run_id}", _run_html(eng, v), refresh=v["run"]["status"] in ("RUNNING", "PAUSED"))

    # ------------------------------------------------------------------ JSON API
    @app.post("/api/upload")
    async def api_upload(file: Optional[UploadFile] = File(None), uploader_email: str = Form(""), confirm: bool = Query(False)):
        content, name = await _read_upload(file)
        return eng.upload(content, name, uploader_email, confirm=confirm)

    @app.post("/api/process")
    async def api_process(file: Optional[UploadFile] = File(None), replies: str = Form(""), uploader_email: str = Form("")):
        """Roster (+ optional scripted replies) in, complete outcome out, in one request."""
        content, name = await _read_upload(file)
        return process_oneshot(content, name, uploader_email, _parse_replies(replies), eng.s)

    @app.get("/api/health")
    def health():
        return {"ok": True, "interpreter": getattr(eng.interpreter, "name", "?"), "mode": eng.s.MODE,
                "vercel": ON_VERCEL}

    @app.post("/api/runs/{run_id}/start")
    def api_start(run_id: str):
        try:
            return eng.start(run_id)
        except KeyError:
            raise HTTPException(404)

    @app.get("/api/runs")
    def api_runs():
        return [dict(r) for r in eng.db.q("SELECT run_id, filename, status, uploaded_at, started_at, completed_at "
                                         "FROM runs ORDER BY uploaded_at DESC")]

    @app.get("/api/runs/{run_id}")
    def api_run(run_id: str):
        v = eng.run_view(run_id)
        if v is None:
            raise HTTPException(404)
        return JSONResponse(json.loads(json.dumps(v, default=str)))

    @app.post("/api/tick")
    def api_tick():
        eng.tick()
        return {"ok": True, "now": eng.clock.now().isoformat()}

    # ------------------------------------------------------------------ sandbox-only
    def _sandbox() -> SandboxEmailProvider:
        if eng.s.MODE != "sandbox" or not isinstance(eng.provider, SandboxEmailProvider):
            raise HTTPException(404, "sandbox endpoints are only available in MODE=sandbox")
        return eng.provider


    @app.post("/sandbox/inbound")
    def sandbox_inbound(m: InboundIn):
        p = _sandbox()
        mid = p.deliver_inbound(sender=m.sender, subject=m.subject, body=m.body, now=eng.clock.now(),
                                in_reply_to=m.in_reply_to, auto_submitted=m.auto_submitted)
        return {"message_id": mid}

    @app.get("/sandbox/mailbox")
    def sandbox_mailbox(address: Optional[str] = None, direction: str = "out"):
        return _sandbox().mailbox(address, direction)


    @app.post("/sandbox/clock/advance")
    def sandbox_advance(a: Advance):
        _sandbox()
        if not isinstance(eng.clock, ManualClock):
            raise HTTPException(400, "clock is not manual (set CLOCK=manual)")
        eng.clock.advance(minutes=a.minutes)
        if a.tick:
            eng.tick()
        return {"now": eng.clock.now().isoformat()}


    @app.post("/sandbox/faults")
    def sandbox_faults(f: Faults):
        p = _sandbox()
        p.bounce |= {b.lower() for b in f.bounce}
        for k, v in f.transient_failures.items():
            p.transient_failures[k.lower()] = v
        if f.inbox_mode:
            p.inbox_mode = f.inbox_mode
        return {"ok": True}

    @app.get("/sandbox/suppression")
    def sandbox_suppression():
        _sandbox()
        return [dict(r) for r in eng.db.q("SELECT * FROM suppression")]

    return app


# ---------------------------------------------------------------------- HTML helpers
CSS = """
:root{--bg:#fbfaf7;--fg:#1f2421;--muted:#6b716d;--card:#fff;--line:#e6e2da;--accent:#2f6f4f;
--ok:#2f6f4f;--warn:#a86b00;--bad:#b3261e;--info:#3a5a8c}
@media (prefers-color-scheme:dark){:root{--bg:#141614;--fg:#e9ece8;--muted:#9aa39c;--card:#1d201d;--line:#2d322d;
--accent:#7cc59b;--ok:#7cc59b;--warn:#e0a83a;--bad:#ef7b70;--info:#8fb0e4}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 8px}
a{color:var(--accent)}.muted{color:var(--muted)}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:12px 0}
form.card label{display:block;margin:0 0 12px;font-weight:600}form.card textarea,form.card input{display:block;margin-top:4px;width:100%;max-width:420px;padding:8px;
border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
button{background:var(--accent);color:#fff;border:0;border-radius:8px;padding:9px 16px;font-weight:600;cursor:pointer}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:14px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--muted);font-weight:600}
.wrap{overflow-x:auto}.st{font-weight:700;font-size:12px;letter-spacing:.02em}
.st-CONFIRMED,.st-COMPLETE{color:var(--ok)}.st-DECLINED,.st-REJECTED{color:var(--bad)}.st-ESCALATED,.st-PAUSED{color:var(--warn)}
.st-NO_RESPONSE{color:var(--muted)}.st-RUNNING,.st-AWAITING_REPLY,.st-NEGOTIATING,.st-AWAITING_CLARIFICATION,.st-INVITED,.st-PREFLIGHT{color:var(--info)}
pre{white-space:pre-wrap;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px;font-size:13px;margin:6px 0}
.err{color:var(--bad)}.warn{color:var(--warn)}.kpis{display:flex;flex-wrap:wrap;gap:8px}.kpi{background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:8px 12px;min-width:110px}.kpi b{display:block;font-size:20px}details{margin:4px 0}summary{cursor:pointer}
"""


def _t(iso: str) -> str:
    return (iso or "")[:16].replace("T", " ")


def _oneshot_html(res: dict) -> str:
    e = html.escape
    parts = ["<p><a href='/'>← back</a></p><h1>Result</h1>"]
    if res["status"] == "REJECTED":
        parts.append("<div class=card><h2 class=err>Roster rejected: nothing was sent to creators</h2><ol>"
                     + "".join(f"<li>{e(p['text'])}</li>" for p in res["errors"]) + "</ol></div>")
    if res.get("warnings"):
        parts.append("<details class=card><summary class=warn>Warnings ({})</summary><ul>".format(len(res["warnings"]))
                     + "".join(f"<li>{e(p['text'])}</li>" for p in res["warnings"]) + "</ul></details>")
    if res.get("summary_lines"):
        parts.append("<h2>Creator outreach summary</h2><pre>" + e("\n".join(res["summary_lines"])) + "</pre>")
    for x in res.get("escalations", []):
        parts.append(f"<details class=card><summary><b>{e(x['subject'])}</b></summary><pre>{e(x['body'])}</pre></details>")
    items = "".join(f"<details><summary>{e(m['at'][11:16])} · <b>{e(m['kind'])}</b> → {e(m['to'])} · {e(m['subject'])}</summary>"
                    f"<pre>{e(m['body'])}</pre></details>" for m in res.get("emails", []))
    parts.append(f"<h2>All emails ({len(res.get('emails', []))})</h2><div class=card>{items}</div>")
    return "".join(parts)


def _page(title: str, body: str, refresh: bool = False, status: int = 200) -> HTMLResponse:
    meta = '<meta http-equiv="refresh" content="3">' if refresh else ""
    return HTMLResponse(status_code=status, content=f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">{meta}<title>{html.escape(title)}</title>
<style>{CSS}</style></head><body><main>{body}</main></body></html>""")


def _run_html(eng: Engine, v: dict) -> str:
    run, e = v["run"], html.escape
    rep = run["report"]
    parts = [f"<p><a href='/'>← all runs</a></p><h1>Run {e(run['run_id'])}</h1>",
             f"<p>File <b>{e(run['filename'] or '')}</b> · status <span class='st st-{run['status']}'>{run['status']}</span>"
             f"{' · started ' + _t(run['started_at']) if run['started_at'] else ''}"
             f"{' · deadline ' + _t(run['hard_deadline_at']) if run['hard_deadline_at'] else ''} · now {_t(v['now'])}</p>"]
    if run["status"] == "PAUSED":
        parts.append(f"<p class=warn><b>Paused:</b> {e(run['paused_reason'] or '')}</p>")
    if rep.get("errors"):
        parts.append("<div class=card><h2 class=err>Roster rejected: nothing was sent to creators</h2><ol>"
                     + "".join(f"<li>{e(p['text'])}</li>" for p in rep["errors"]) + "</ol></div>")
    if rep.get("warnings"):
        parts.append("<details class=card><summary class=warn>Warnings ({})</summary><ul>".format(len(rep["warnings"]))
                     + "".join(f"<li>{e(p['text'])}</li>" for p in rep["warnings"]) + "</ul></details>")
    if run["status"] == "PREFLIGHT":
        p = eng.preview(run["run_id"])
        fe = p["first_email"]
        parts.append(f"""<div class=card><h2>Pre-flight check passed</h2>
<p>{p['invitations']} invitations · {p['will_contact']} creators will be emailed
{('· skipped (asked not to be emailed): ' + ', '.join(p['skipped_suppressed'])) if p['skipped_suppressed'] else ''}<br>
Budget if everyone accepts: ₹{p['budget_min']:,} (all at standard fee) to ₹{p['budget_max']:,} (all at approved max)<br>
Summary goes to: {e(', '.join(p['managers']))}</p>
{f"<p class=muted>First email, to {e(fe['to'])}:</p><pre><b>{e(fe['subject'])}</b>\n\n{e(fe['body'])}</pre>" if fe else ''}
<form method=post action='/runs/{run['run_id']}/start'><button>Start outreach</button></form>
<p class=muted>The 2-hour clock starts when you click.</p></div>""")
    if v["counts"]:
        parts.append("<div class=kpis>" + "".join(f"<div class=kpi><span class='st st-{k}'>{k}</span><b>{n}</b></div>"
                                                  for k, n in sorted(v["counts"].items())) + "</div>")
    if v["summary_lines"]:
        parts.append("<h2>Summary</h2><pre>" + e("\n".join(v["summary_lines"])) + "</pre>")
    if v["invitations"]:
        rows = ""
        for s in v["invitations"]:
            why = s.get("escalation_reason") or s.get("decline_reason") or ""
            nxt = f"{s['next_timer'][0]} at {s['next_timer'][1][11:19]}" if s.get("next_timer") else ""
            rows += (f"<tr><td>{e(s['invite_id'])}</td><td>{e(s['creator_name'])}<br><span class=muted>{e(s['creator_id'])}</span></td>"
                     f"<td><span class='st st-{s['status']}'>{s['status']}</span><br><span class=muted>{e(why)}</span></td>"
                     f"<td>₹{s['standard_fee']:,} / ₹{s['max_fee']:,}</td><td>{('₹' + format(s['current_offer'], ',')) if s['current_offer'] else '-'}</td>"
                     f"<td>{('₹' + format(s['final_fee'], ',')) if s['final_fee'] else '-'}</td>"
                     f"<td>{s['outbound_count']}</td><td>{'✓' if s['counter_used'] else ''}{'C' if s['clarification_used'] else ''}"
                     f"{'R' if s['reminder_sent'] else ''}</td><td class=muted>{nxt}</td></tr>")
        parts.append("<h2>Invitations</h2><div class=wrap><table><tr><th>Invite</th><th>Creator</th><th>Status</th><th>Std / max</th>"
                     "<th>On table</th><th>Final</th><th>Emails</th><th>Used</th><th>Next</th></tr>" + rows + "</table></div>"
                     "<p class=muted>Used: ✓ counter-offer · C clarification · R reminder</p>")
    if v["outbox"]:
        items = "".join(f"<details><summary>{o['created_at'][11:19]} · <b>{e(o['kind'])}</b> → {e(o['recipient'])} · "
                        f"{e(o['subject'])} · <span class=muted>{o['status']}</span></summary><pre>{e(o['body'])}</pre></details>"
                        for o in v["outbox"])
        parts.append(f"<h2>Emails ({len(v['outbox'])})</h2><div class=card>{items}</div>")
    ev = "".join(f"<tr><td>{x['at'][11:19]}</td><td>{e(x['invite_id'] or '')}</td><td>{e(x['type'])}</td>"
                 f"<td class=muted>{e((x['detail_json'] or '')[:220])}</td></tr>" for x in v["events"][-60:])
    parts.append(f"<h2>Timeline</h2><div class=wrap><table><tr><th>Time</th><th>Invite</th><th>Event</th><th>Detail</th></tr>{ev}</table></div>")
    return "".join(parts)


app = create_app() if __name__ != "__main__" and not __import__("os").environ.get("GLOWLEAF_NO_APP") else None
