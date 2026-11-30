"""LangGraph wiring for one invitation (spec §7.1).

The graph processes ONE event (start / reply / timer) to completion:

    route ─┬─ start ─► send_invite ──────────────────────────────┐
           ├─ reply ─► clean_reply ─► interpret ─► decide ────────┤
           └─ timer ─► decide_timeout ────────────────────────────┴─► act ─► END

Waiting happens BETWEEN invocations: the engine persists the resulting `InvitationState`
(our checkpoint) and re-invokes the graph when the next reply or timer arrives. This keeps
every node a pure step over the shared state (L6), lets a run pause for hours, and survives
restarts because nothing lives in memory between events.

Only `interpret` touches a model. `decide` / `decide_timeout` are pure policy; `act` turns the
decision into a new state plus planned emails and runs the pre-send guard on each one.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from . import policy
from .cleaning import clean_reply
from .guard import GuardContext, OutgoingEmail, check
from .interpreter import Interpreter, InterpreterError, InterpretContext, PROMPT_VERSION, verify_quotes
from .models import Action, Interpretation, InvitationState, SendSpec
from .templates import render_creator, render_escalation


@dataclass
class PlannedEmail:
    key: str
    email: OutgoingEmail


class GraphState(TypedDict, total=False):
    inv: InvitationState
    event: dict
    cleaned: str
    interp: Optional[Interpretation]
    interp_error: Optional[str]
    llm_cap_hit: bool
    action: Action
    new_inv: InvitationState
    emails: list[PlannedEmail]
    guard_blocks: list[str]


@dataclass
class GraphDeps:
    interpreter: Interpreter
    cfg: policy.PolicyConfig
    max_llm_calls: int
    guard_ctx: Callable[[InvitationState], GuardContext]


def build_graph(deps: GraphDeps):
    def route(state: GraphState) -> dict:
        return {}

    def pick(state: GraphState) -> str:
        return state["event"]["type"]

    def send_invite(state: GraphState) -> dict:
        return {"action": policy.decide_start(state["inv"], state["event"].get("suppressed", False))}

    def clean(state: GraphState) -> dict:
        bodies = [clean_reply(b) for b in state["event"].get("bodies", [])]
        return {"cleaned": "\n\n".join(b for b in bodies if b)}

    def interpret(state: GraphState) -> dict:
        inv, ev = state["inv"], state["event"]
        if not ev.get("sender_ok", True):
            return {"interp": None, "interp_error": None}
        if inv.is_final:
            return {"interp": None, "interp_error": None}
        if inv.llm_calls >= deps.max_llm_calls:
            return {"interp": None, "llm_cap_hit": True}
        ctx = InterpretContext(inv.invite_id, inv.campaign, inv.deliverables, inv.post_deadline,
                               inv.current_offer, inv.counter_used)
        try:
            raw = deps.interpreter.interpret(state["cleaned"], ctx)
            return {"interp": verify_quotes(raw, state["cleaned"]), "interp_error": None}
        except InterpreterError as exc:
            return {"interp": None, "interp_error": str(exc)}
        except Exception as exc:   # any interpreter bug is an interpreter failure, never "unclear"
            return {"interp": None, "interp_error": f"{type(exc).__name__}: {exc}"}

    def decide(state: GraphState) -> dict:
        inv, ev = state["inv"], state["event"]
        if state.get("llm_cap_hit"):
            detail = f"reading cap ({deps.max_llm_calls} interpretations) reached"
            action = Action(rule="cap:llm", escalate="cap_reached", escalation_detail=detail,
                            updates={"status": "ESCALATED", "is_final": True, "escalation_reason": "cap_reached",
                                     "escalation_detail": detail})
        else:
            action = policy.decide_reply(inv, state.get("interp"), sender_ok=ev.get("sender_ok", True),
                                         interpreter_error=state.get("interp_error"), cfg=deps.cfg)
        return {"action": action}

    def decide_timeout(state: GraphState) -> dict:
        ev = state["event"]
        return {"action": policy.decide_timeout(state["inv"], ev["now"], ev["hard_deadline"], deps.cfg,
                                                pending_inbound=ev.get("pending_inbound", False),
                                                run_paused=ev.get("run_paused", False))}

    def act(state: GraphState) -> dict:
        inv, ev = state["inv"], state["event"]
        action = policy.apply_caps(inv, state["action"], deps.cfg)
        now: datetime = ev["now"]
        new = _apply(inv, action, ev, state)
        emails, blocks = _plan_emails(inv, new, action, ev, state, deps)
        if blocks and action.escalate != "guard_block":
            # a blocked email is never dropped silently: the invitation goes to the manager instead
            detail = "pre-send guard blocked: " + "; ".join(blocks)
            action = Action(rule=f"guard_block({action.rule})", escalate="guard_block", escalation_detail=detail,
                            updates={"status": "ESCALATED", "is_final": True, "escalation_reason": "guard_block",
                                     "escalation_detail": detail, "final_fee": None})
            new = _apply(inv, action, ev, state)
            emails, _ = _plan_emails(inv, new, action, ev, state, deps)
        return {"action": action, "new_inv": new, "emails": emails, "guard_blocks": blocks}

    g = StateGraph(GraphState)
    g.add_node("route", route)
    g.add_node("send_invite", send_invite)
    g.add_node("clean_reply", clean)
    g.add_node("interpret", interpret)
    g.add_node("decide", decide)
    g.add_node("decide_timeout", decide_timeout)
    g.add_node("act", act)
    g.add_edge(START, "route")
    g.add_conditional_edges("route", pick, {"start": "send_invite", "reply": "clean_reply", "timer": "decide_timeout"})
    g.add_edge("send_invite", "act")
    g.add_edge("clean_reply", "interpret")
    g.add_edge("interpret", "decide")
    g.add_edge("decide", "act")
    g.add_edge("decide_timeout", "act")
    g.add_edge("act", END)
    return g.compile()


def _apply(inv: InvitationState, action: Action, ev: dict, state: GraphState) -> InvitationState:
    upd = dict(action.updates)
    now = ev["now"]
    if ev["type"] == "reply":
        if state.get("interp") is not None or state.get("interp_error") or state.get("llm_cap_hit"):
            upd["llm_calls"] = inv.llm_calls + (0 if state.get("llm_cap_hit") else 1)
        upd["processed_inbound_ids"] = inv.processed_inbound_ids + list(ev.get("message_ids", []))
        is_auto = state.get("interp") is not None and state["interp"].intent == "auto_reply"
        if ev.get("sender_ok", True) and not is_auto:
            upd["creator_ever_replied"] = True
            upd["last_inbound_at"] = now
        interp = state.get("interp")
        if interp and interp.off_brief_requests:
            upd["off_brief_requests"] = inv.off_brief_requests + interp.off_brief_requests
    if action.sends:
        upd["outbound_count"] = inv.outbound_count + len(action.sends)
        upd["last_outbound_at"] = now
    return inv.model_copy(update=upd)


def _plan_emails(old: InvitationState, new: InvitationState, action: Action, ev: dict, state: GraphState,
                 deps: GraphDeps) -> tuple[list[PlannedEmail], list[str]]:
    emails: list[PlannedEmail] = []
    blocks: list[str] = []
    gctx = deps.guard_ctx(new)
    for i, spec in enumerate(action.sends):
        r = render_creator(spec.template, new, spec.amount, spec.topic)
        e = OutgoingEmail(kind="creator", template=spec.template, to=new.creator_email, subject=r.subject,
                          body=r.body, approved_amount=spec.amount, invite_id=new.invite_id)
        reason = check(e, gctx)
        if reason:
            blocks.append(f"{spec.template}: {reason}")
            continue
        seq = old.outbound_count + i + 1
        emails.append(PlannedEmail(f"{new.run_id}:{new.invite_id}:{spec.template}:{seq}", e))
    if action.escalate:
        r = render_escalation(new, action.escalate, action.escalation_detail or "",
                              state.get("cleaned") or "", ev.get("thread_excerpt", ""))
        e = OutgoingEmail(kind="manager", template="escalation", to=new.manager_email, subject=r.subject,
                          body=r.body, invite_id=new.invite_id)
        reason = check(e, gctx)
        if reason:
            blocks.append(f"escalation: {reason}")
        else:
            emails.append(PlannedEmail(f"{new.run_id}:{new.invite_id}:escalation", e))
    return emails, blocks
