"""Typed settings. Every knob from the build spec §14 that the core system uses.

Values come from environment variables (and an optional `.env` file). Tests build a
`Settings(...)` directly, so nothing here touches global state.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path


def _load_dotenv(path: str = ".env") -> None:
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split(" #")[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _cast(raw: str, typ):
    if typ is bool:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    if typ is int:
        return int(raw)
    if typ is float:
        return float(raw)
    return raw


@dataclass
class Settings:
    MODE: str = "sandbox"                 # sandbox | live
    CLOCK: str = "real"                   # real | manual (manual: time moves only via /sandbox/clock)
    TIME_SCALE: float = 60.0              # 60 = 1 real second is 1 business minute
    T_REMIND_MINUTES: float = 40
    T_GIVEUP_MINUTES: float = 35
    T_HARD_MINUTES: float = 110
    OUTREACH_WINDOW_MINUTES: float = 120
    REMINDER_MIN_LEAD_MINUTES: float = 10  # D23: no reminder if T_HARD is closer than this
    POLL_SECONDS: float = 2.0             # real seconds between worker ticks
    WORKER_ENABLED: bool = True
    PAUSE_ALL_SENDS: bool = False
    MAX_OUTBOUND_PER_INVITE: int = 5
    MAX_LLM_CALLS_PER_INVITE: int = 8
    MAX_EMAILS_PER_RUN: int = 300
    HOLDING_NOTE_ON_ESCALATION: bool = True
    LATE_REPLY_FORWARD: bool = True
    SUMMARY_NOTES_BLOCK: bool = False
    BELOW_STANDARD_CONFIRM_AT: str = "standard"   # D2: standard | asked
    FALLBACK_MANAGER_EMAIL: str = ""
    SEND_RETRY_DELAYS: str = "1,2,4"      # seconds between the 4 tries (L8)

    EMAIL_PROVIDER: str = "sandbox"       # sandbox | smtp_imap
    EMAIL_FROM_ADDRESS: str = "partnerships@glowleaf.example"
    EMAIL_FROM_NAME: str = "Glowleaf Partnerships"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    IMAP_HOST: str = ""
    IMAP_USER: str = ""
    IMAP_PASSWORD: str = ""

    INTERPRETER: str = "auto"             # auto | rules | gemini | claude
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.8-flash"
    GEMINI_FALLBACK_MODEL: str = "gemini-flash-latest"
    PROCESS_AI_BUDGET_SECONDS: float = 25.0   # /api/process: AI reading time per request, then rule reader
    ANTHROPIC_API_KEY: str = ""
    INTERPRETER_MODEL: str = "claude-opus-5-5"
    INTERPRETER_FALLBACK_MODEL: str = "claude-sonnet-5-5"

    DATABASE_PATH: str = "./glowleaf.db"

    @classmethod
    def from_env(cls, dotenv: str = ".env") -> "Settings":
        _load_dotenv(dotenv)
        kwargs = {}
        for f in fields(cls):
            if f.name in os.environ and os.environ[f.name] != "":
                kwargs[f.name] = _cast(os.environ[f.name], type(f.default))
        return cls(**kwargs)

    @property
    def retry_delays(self) -> list[float]:
        return [float(x) for x in self.SEND_RETRY_DELAYS.split(",") if x.strip()]

    @property
    def live_email(self) -> bool:
        """Real emails go out (and replies are read) only when a mailbox is configured."""
        return self.EMAIL_PROVIDER == "smtp_imap" and bool(self.SMTP_USER and self.SMTP_PASSWORD)

    @property
    def sender_address(self) -> str:
        # Gmail only sends as the account (or a verified alias): default to the mailbox itself
        if self.EMAIL_FROM_ADDRESS and not self.EMAIL_FROM_ADDRESS.endswith(".example"):
            return self.EMAIL_FROM_ADDRESS
        return self.SMTP_USER or self.EMAIL_FROM_ADDRESS

    @property
    def use_ai(self) -> bool:
        return self.INTERPRETER in ("gemini", "claude") or (self.INTERPRETER == "auto" and bool(self.GEMINI_API_KEY or self.ANTHROPIC_API_KEY))

    @property
    def use_claude(self) -> bool:
        if self.INTERPRETER == "claude":
            return True
        if self.INTERPRETER == "rules":
            return False
        return bool(self.ANTHROPIC_API_KEY)
