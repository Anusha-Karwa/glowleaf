"""Deploy the committed code to Vercel through the REST API (no CLI login needed).

Uploads exactly the files git tracks (minus .vercelignore), so the deployment runs the same
code as the repository. Normally you'd link the Vercel project to the GitHub repo instead and
let every push deploy; this script is the fallback.

    python scripts/deploy_vercel.py --team <team_id> [--project glowleaf-outreach] [--prod]
Needs VERCEL_TOKEN in the environment (or a proxy that injects it).
"""
from __future__ import annotations

import argparse
import base64
import fnmatch
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.vercel.com"


def call(method: str, path: str, body=None) -> dict:
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {os.environ.get('VERCEL_TOKEN', 'proxy-injected')}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} -> {e.code}: {e.read().decode()[:800]}")


def files() -> list[dict]:
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    ignore = [l.strip() for l in (ROOT / ".vercelignore").read_text().splitlines() if l.strip() and not l.startswith("#")]
    out = []
    for f in tracked:
        if any(f == p or f.startswith(p.rstrip("/") + "/") or fnmatch.fnmatch(f, p) for p in ignore):
            continue
        out.append({"file": f, "data": base64.b64encode((ROOT / f).read_bytes()).decode(), "encoding": "base64"})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", required=True)
    ap.add_argument("--project", default="glowleaf-outreach")
    ap.add_argument("--prod", action="store_true")
    a = ap.parse_args()
    fs = files()
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    print(f"uploading {len(fs)} files from commit {sha[:8]}")
    body = {"name": a.project, "files": fs, "projectSettings": {"framework": None},
            "meta": {"gitCommitSha": sha}}
    if a.prod:
        body["target"] = "production"
    d = call("POST", f"/v13/deployments?teamId={a.team}&skipAutoDetectionConfirmation=1", body)
    print("deployment", d["id"], d.get("url"))
    for _ in range(120):
        s = call("GET", f"/v13/deployments/{d['id']}?teamId={a.team}")
        state = s.get("readyState")
        if state in ("READY", "ERROR", "CANCELED"):
            break
        time.sleep(5)
    print("state:", state)
    print("aliases:", s.get("alias"))
    if state != "READY":
        ev = call("GET", f"/v3/deployments/{d['id']}/events?teamId={a.team}&limit=60")
        for e in ev if isinstance(ev, list) else []:
            txt = (e.get("payload") or {}).get("text") or e.get("text")
            if txt:
                print("  ", txt[:200])


if __name__ == "__main__":
    main()
