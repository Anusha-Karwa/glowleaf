"""HTTP interface: upload page, pre-flight preview, run dashboard, JSON API, and (sandbox mode
only) a mailbox + clock the simulator and eval harness drive from outside.

Run:  uvicorn app.api:app --reload
"""
from __future__ import annotations

import html
import hashlib
import json
import logging
import threading
import time
from contextlib import asynccontextmanager
from typing import Optional

import os
import re
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel

from .clock import ManualClock, ScaledClock
from .config import Settings
from .db import DB
from .email_provider import SandboxEmailProvider, make_provider
from .engine import Engine
from .interpreter import make_interpreter
from . import snapshot
from .oneshot import process as process_oneshot
from .store import ConflictError, StoreError, make_store
from .views import campaign_view

STATIC = Path(__file__).resolve().parent / "static"
DATA = Path(__file__).resolve().parents[1] / "data"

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


_DEFAULT_STORE = object()


def create_app(engine: Optional[Engine] = None, store=_DEFAULT_STORE, mailbox=None) -> FastAPI:
    """`mailbox`: a live mailbox (send + read). Normally built from settings; tests pass a fake one."""
    eng = engine or build_engine()
    store = make_store() if store is _DEFAULT_STORE else store   # None = campaigns kept in the browser
    # Live email: real emails to the addresses in the roster, real replies read from the mailbox.
    # Needs a mailbox (EMAIL_PROVIDER=smtp_imap + credentials) and the database (campaigns must persist).
    live = (eng.s.live_email or mailbox is not None) and store is not None
    smtp = None
    if live:
        from .email_provider import SMTPIMAPProvider
        smtp = mailbox or SMTPIMAPProvider(eng.s)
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
            return HTMLResponse("<!doctype html><meta http-equiv='refresh' content='0;url=/'><a href='/'>Go to the dashboard</a>", status_code=404)
        return _err(exc.status_code, str(exc.detail))

    @app.exception_handler(ConflictError)
    async def _conflict(request: Request, exc: ConflictError):
        return _err(409, str(exc))

    @app.exception_handler(StoreError)
    async def _store_down(request: Request, exc: StoreError):
        return _err(503, str(exc))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        log.exception("unhandled error")
        return _err(500, f"Something went wrong while processing the request ({type(exc).__name__}). "
                         "Nothing was sent. Please check the input and try again.")

    @app.middleware("http")
    async def lazy_tick(request: Request, call_next):
        # Without a background worker (Vercel), timers advance whenever the app is used.
        # Only the legacy single-run endpoints use the shared engine; campaigns live in the database
        # and move forward through /api/campaign/* and /api/sync. Never touch a mailbox on every request.
        if (request.url.path.startswith(("/api/runs", "/api/sandbox")) and isinstance(eng.provider, SandboxEmailProvider)
                and not eng.s.WORKER_ENABLED and eng.s.CLOCK != "manual" and time.monotonic() - last_tick["t"] > 1):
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

    # ------------------------------------------------------------------ the dashboard (single page app)
    def _config() -> dict:
        return {"ok": True, "storage": "database" if store is not None else "browser",
                "email": "live" if live else "sandbox",
                "sender": eng.s.sender_address if live else None,
                "timers": {"remind": eng.s.T_REMIND_MINUTES, "giveup": eng.s.T_GIVEUP_MINUTES,
                           "hard_stop": eng.s.T_HARD_MINUTES, "window": eng.s.OUTREACH_WINDOW_MINUTES},
                "problem": ("Live email needs the database (Neon) to be connected." if eng.s.live_email and store is None else None)}

    asset_v = hashlib.sha1(b"".join((STATIC / n).read_bytes() for n in ("app.js", "styles.css"))).hexdigest()[:10]

    @app.get("/", response_class=HTMLResponse)
    def home():
        # config is built into the page (no extra request), assets are versioned so browsers and the CDN can cache them
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        html = html.replace("/static/styles.css", f"/static/styles.css?v={asset_v}").replace("/static/app.js", f"/static/app.js?v={asset_v}")
        cfg = json.dumps(_config()).replace("</", "<\\/")
        html = html.replace("<script src=", f"<script>window.__GL_CONFIG__={cfg};</script>\n<script src=", 1)
        return HTMLResponse(html, headers={"Cache-Control": "public, max-age=0, s-maxage=300, stale-while-revalidate=86400"})

    @app.get("/static/{name}")
    def static_file(name: str):
        f = STATIC / name
        if not re.fullmatch(r"[\w.-]+", name) or not f.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(f, media_type={"js": "application/javascript", "css": "text/css",
                                           "svg": "image/svg+xml"}.get(name.rsplit(".", 1)[-1]),
                            headers={"Cache-Control": "public, max-age=31536000, s-maxage=31536000, immutable"})

    @app.get("/samples/{name}")
    def sample(name: str):
        allowed = {"sample_roster.xlsx": "glowleaf_sample_roster.xlsx", "demo_roster_20.xlsx": "glowleaf_demo_roster_20.xlsx",
                   "broken_roster.xlsx": "glowleaf_broken_roster.xlsx"}
        if name not in allowed:
            raise HTTPException(404, "not found")
        return FileResponse(DATA / name, filename=allowed[name],
                            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    # ------------------------------------------------------------------ campaign API used by the dashboard
    # With a database (Neon), the request names the campaign by id and it is loaded and saved there.
    # Without one, each call carries a signed snapshot of the campaign and gets the updated one back.
    def _respond(engine, run_id: str, version=None, new: bool = False) -> dict:
        view = campaign_view(engine, run_id)
        if store is not None:
            store.save(run_id, snapshot.state_bytes(engine), view, None if new else version)
            # opt-outs from this campaign join the shared do-not-contact list (never emailed again, any campaign)
            store.add_do_not_contact([(r["email"], r["reason"]) for r in engine.db.q("SELECT email, reason FROM suppression")], run_id)
            return {"ok": True, "id": run_id, "storage": "database", "view": view}
        return {"ok": True, "id": run_id, "storage": "browser", "snapshot": snapshot.dump(engine), "view": view}

    def _load(body: dict):
        if store is not None:
            cid = str(body.get("id") or "")
            got = store.get(cid) if cid else None
            if got is None:
                raise HTTPException(404, "Campaign not found. It may have been deleted.")
            state, version, _ = got
            engine = snapshot.new_engine(eng.s, state, live=live, smtp=smtp)
            return engine, cid, version
        try:
            engine = snapshot.load(str(body.get("snapshot") or ""), eng.s)
        except snapshot.SnapshotError as exc:
            raise HTTPException(400, str(exc))
        run = engine.db.one("SELECT run_id FROM runs ORDER BY uploaded_at DESC LIMIT 1")
        if run is None:
            raise HTTPException(400, "This campaign has no roster. Please upload one again.")
        return engine, run["run_id"], None

    @app.get("/api/config")
    def config():
        return _config()

    def _sync(cid: Optional[str] = None, source: str = "dashboard") -> dict:
        from .live import sync_all
        result = sync_all(store, eng.s, smtp) if live else {"inbox": "sandbox"}
        if live and store is not None:
            try:
                store.log_sync(source, result)
            except Exception:
                log.exception("could not record the sync")
        if cid and store is not None:
            got = store.get(cid)
            if got is None:
                raise HTTPException(404, "Campaign not found.")
            auto = None
            try:
                auto = next((r for r in store.recent_syncs(10) if r["source"] not in ("dashboard", "browser")), None)
            except Exception:
                pass
            return {"ok": True, "id": cid, "storage": "database", "sync": result, "view": got[2], "last_automatic": auto}
        return {"ok": True, "sync": result}

    @app.post("/api/campaign/sync")
    async def campaign_sync(request: Request):
        """Live email: read new replies and move running campaigns forward (the dashboard calls this)."""
        body = await _json(request)
        return _sync(str(body.get("id") or "") or None)

    @app.get("/api/sync")
    def sync_get(request: Request):
        """For a scheduler (e.g. a free cron service every minute): keeps live campaigns moving."""
        ua = (request.headers.get("user-agent") or "").lower()
        source = ("cron-job.org" if "cron-job" in ua else "github-actions" if "curl" in ua else
                  "browser" if "mozilla" in ua else "scheduler")
        return _sync(source=source)

    @app.get("/api/sync/history")
    def sync_history():
        """The last inbox checks: when, who triggered them, and what they found."""
        if store is None:
            return {"ok": True, "runs": []}
        runs = store.recent_syncs(30)
        auto = [r for r in runs if r["source"] not in ("dashboard", "browser")]
        return {"ok": True, "last_automatic": auto[0] if auto else None, "runs": runs}

    @app.get("/api/campaigns")
    def campaigns_list():
        if store is None:
            return {"ok": True, "storage": "browser", "campaigns": []}
        return {"ok": True, "storage": "database", "campaigns": store.list()}

    @app.get("/api/campaigns/{cid}")
    def campaign_get(cid: str):
        if store is None:
            raise HTTPException(404, "Campaigns are kept in the browser (no database configured).")
        got = store.get(cid)
        if got is None:
            raise HTTPException(404, "Campaign not found.")
        return {"ok": True, "id": cid, "storage": "database", "view": got[2]}

    @app.delete("/api/campaigns/{cid}")
    def campaign_delete(cid: str):
        if store is None:
            raise HTTPException(404, "No database configured.")
        if not store.delete(cid):
            raise HTTPException(404, "Campaign not found.")
        return {"ok": True}

    async def _json(request: Request) -> dict:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(400, "Expected a JSON body.")
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object.")
        return body

    @app.post("/api/campaign/check")
    async def campaign_check(file: Optional[UploadFile] = File(None), uploader_email: str = Form("")):
        """Step 1: check the roster. Nothing is sent to creators here."""
        content, name = await _read_upload(file)
        engine = snapshot.new_engine(eng.s, live=live, smtp=smtp)
        if store is not None:
            now = engine.clock.now().isoformat()
            with engine.db.tx() as c:
                for email, reason in store.do_not_contact():
                    c.execute("INSERT OR IGNORE INTO suppression (email, reason, created_at) VALUES (?,?,?)", (email, reason, now))
        try:
            out = engine.upload(content, name, uploader_email, skip_incomplete=True)
        except ValueError:            # nobody to report to: fall back to the strict path
            out = engine.upload(content, name, uploader_email)
        if out["status"] == "REJECTED":
            # keep the file so the manager can choose to continue with the complete invitations
            import base64
            with engine.db.tx() as c:
                for k, v in (("roster_file", base64.b64encode(content).decode()), ("roster_name", name),
                             ("uploader", uploader_email or "")):
                    c.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
        return _respond(engine, out["run_id"], new=True)

    @app.post("/api/campaign/proceed")
    async def campaign_proceed(request: Request):
        """The manager's choice after a rejection: go ahead with the complete invitations only.
        The incomplete ones are never contacted and stay in the campaign as 'missing data'."""
        import base64
        body = await _json(request)
        old, old_id, _ = _load(body)
        if old.db.run(old_id)["status"] != "REJECTED":
            raise HTTPException(400, "This roster had no problems; there is nothing to skip.")
        row = {r["key"]: r["value"] for r in old.db.q("SELECT key, value FROM meta WHERE key IN ('roster_file','roster_name','uploader')")}
        if "roster_file" not in row:
            raise HTTPException(400, "The original file isn't available any more. Please upload it again.")
        plan = (json.loads(old.db.run(old_id)["report_json"] or "{}").get("partial") or {})
        if not plan.get("possible"):
            raise HTTPException(400, plan.get("why_not") or "This file can't be used with the incomplete rows skipped.")
        engine = snapshot.new_engine(eng.s)
        if store is not None:
            now = engine.clock.now().isoformat()
            with engine.db.tx() as c:
                for email, reason in store.do_not_contact():
                    c.execute("INSERT OR IGNORE INTO suppression (email, reason, created_at) VALUES (?,?,?)", (email, reason, now))
        try:
            out = engine.upload(base64.b64decode(row["roster_file"]), row.get("roster_name") or "roster.xlsx",
                                row.get("uploader") or "", skip_incomplete=True)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if store is not None:
            store.delete(old_id)          # the rejected upload is replaced by the new campaign
        return _respond(engine, out["run_id"], new=True)

    @app.post("/api/campaign/start")
    async def campaign_start(request: Request):
        engine, run_id, version = _load(await _json(request))
        if engine.db.run(run_id)["status"] != "PREFLIGHT":
            raise HTTPException(400, "This campaign has already started or was rejected.")
        engine.start(run_id)
        return _respond(engine, run_id, version)

    @app.post("/api/campaign/reply")
    async def campaign_reply(request: Request):
        """Sandbox: play a creator replying to the latest email they received."""
        if live:
            raise HTTPException(400, "Live email is on: creators reply by real email, to the address the invitation came from.")
        body = await _json(request)
        engine, run_id, version = _load(body)
        inv = str(body.get("invite_id") or "")
        text = str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "Write a reply first.")
        if len(text) > 5000:
            raise HTTPException(400, "That reply is too long (5,000 characters max).")
        st = engine.db.load_state(run_id, inv)
        if st is None:
            raise HTTPException(400, f"Unknown invitation {inv}.")
        if engine.db.run(run_id)["status"] not in ("RUNNING", "PAUSED", "COMPLETE"):
            raise HTTPException(400, "Start outreach before creators can reply.")
        sender = str(body.get("from") or st.creator_email).strip().lower()
        last = engine.db.one("SELECT subject, provider_message_id FROM outbox WHERE run_id=? AND invite_id=? AND kind='creator' "
                             "AND status='sent' ORDER BY created_at DESC, rowid DESC LIMIT 1", (run_id, inv))
        if last is None:
            raise HTTPException(400, "We haven't emailed this creator, so there is nothing to reply to.")
        engine.provider.deliver_inbound(sender=sender, subject="Re: " + last["subject"], body=text,
                                        now=engine.clock.now(), in_reply_to=last["provider_message_id"])
        engine.clock.advance(minutes=1)
        engine.tick()
        return _respond(engine, run_id, version)

    @app.post("/api/campaign/advance")
    async def campaign_advance(request: Request):
        """Sandbox: move the campaign clock forward (minutes), or to the end of the window."""
        if live:
            raise HTTPException(400, "Live email is on: the clock is real time, so it can't be moved forward.")
        body = await _json(request)
        engine, run_id, version = _load(body)
        run = engine.db.run(run_id)
        if run["status"] not in ("RUNNING", "PAUSED"):
            return _respond(engine, run_id, version)
        to_end = bool(body.get("to_end"))
        try:
            minutes = 999 if to_end else max(1, min(120, int(body.get("minutes") or 1)))
        except (TypeError, ValueError):
            raise HTTPException(400, "minutes must be a whole number.")
        for _ in range(minutes):
            engine.clock.advance(minutes=1)
            engine.tick()
            if engine.db.run(run_id)["status"] == "COMPLETE":
                break
        return _respond(engine, run_id, version)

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

    @app.get("/api/health/db")
    def health_db():
        """Where the database is and how long one round trip takes (for tuning; no secrets)."""
        if store is None:
            return {"ok": True, "storage": "browser"}
        import re as _re
        from urllib.parse import urlparse
        host = urlparse(store.url).hostname or ""
        region = (_re.search(r"\.([a-z]{2}-[a-z]+-\d)\.", host) or [None, "unknown"])[1]
        times = []
        for _ in range(3):
            t0 = time.perf_counter()
            with store._conn() as c:
                c.execute("SELECT 1")
            times.append(round((time.perf_counter() - t0) * 1000))
        return {"ok": True, "db_region": region, "function_region": os.environ.get("VERCEL_REGION"), "round_trip_ms": times}

    @app.get("/api/health")
    def health():
        return {"ok": True, "interpreter": getattr(eng.interpreter, "name", "?"), "mode": eng.s.MODE, "email": "live" if live else "sandbox", "storage": "database" if store is not None else "browser",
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


app = create_app() if __name__ != "__main__" and not __import__("os").environ.get("GLOWLEAF_NO_APP") else None
