import io
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("GLOWLEAF_NO_APP", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.clock import ManualClock  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import DB  # noqa: E402
from app.email_provider import SandboxEmailProvider  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.interpreter import RuleInterpreter  # noqa: E402

TEMPLATE = ROOT / "data" / "plain_roster.xlsx"     # no creator_demand column: creators only reply when a test says so


def make_engine(interpreter=None, db_path=":memory:", **overrides):
    s = Settings(SEND_RETRY_DELAYS="0,0,0", DATABASE_PATH=db_path, **overrides)
    db = DB(db_path)
    clock = ManualClock()
    prov = SandboxEmailProvider(db, s.EMAIL_FROM_ADDRESS)
    return Engine(s, db, prov, interpreter or RuleInterpreter(), clock, sleep=lambda _: None)


@pytest.fixture
def engine():
    return make_engine()


def view_dict(engine, run_id):
    import json
    return json.loads(json.dumps(engine.run_view(run_id), default=str))


def all_views(engine):
    return [view_dict(engine, r["run_id"]) for r in engine.db.q("SELECT run_id FROM runs ORDER BY uploaded_at")]


def kill_check(engine):
    from evals.kill_criteria import check
    supp = [dict(r) for r in engine.db.q("SELECT * FROM suppression")]
    return check(all_views(engine), engine.provider.mailbox(None, "out"), supp)
