"""The forge pipeline as a LangGraph state machine.

    read_spec -> (address) -> design -> check_plan --(errors, retries left)--> design
                                     \\--(errors, out of retries)--> give_up
                                      \\-> review --(revise)--> design
                                                 \\--(reject)--> END
                                                  \\-> generate -> validate --(broken)--> END
                                                                           \\-> test
    test --(design issues found, rounds left)--> design
        \\-> audit -> END

`address` runs only if the spec gives no API address, and asks for one (skipped with auto_approve).
`review` pauses the graph with interrupt() so a human approves, rejects or asks for
changes to the plan before any code is written. `test` runs a tester agent against the
live API; design problems it finds go back to the designer for another round. State is
checkpointed, so a paused run can be resumed with Command(resume=...).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .auditor import audit_server
from .cache import content_hash
from .codegen import write_server
from .designer import Designer, check_plan
from .models import ApiSpec, TestReport, ToolPlan
from .netsafe import UnsafeURLError, check_url
from .spec_loader import SpecError, has_address, load_document, parse_spec, with_address
from .tester import Tester
from .validator import validate_server


def root_error(exc: BaseException) -> str:
    """MCP's task groups wrap the real failure in ExceptionGroups; dig it out."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return f"{exc.__class__.__name__}: {str(exc)[:300]}"


class ForgeState(TypedDict, total=False):
    # inputs
    source: str
    spec_url: str  # optional: original URL of a locally cached spec
    out_dir: str
    base_url: str  # optional: the API's address, replaces the one in the spec
    max_tools: int
    max_attempts: int
    auto_approve: bool
    allow_writes: bool
    max_test_rounds: int
    # working state (plain dicts, so checkpoints serialize cleanly)
    api: dict[str, Any]
    plan: dict[str, Any] | None
    feedback: list[str]
    attempts: int  # design attempts in the current round
    total_attempts: int
    decision: str
    files: list[str]
    report: dict[str, Any]
    test_report: dict[str, Any]
    test_rounds: int
    redesign: bool
    audit: dict[str, Any]
    status: Literal["building", "built", "failed", "rejected"]


def build_graph(
    designer: Designer,
    tester: Tester | None = None,
    checkpointer: Any | None = None,
    spec_cache: Any | None = None,
    user: str = "",
):
    """`spec_cache` (a cache.TTLCache) memoizes parsing by (user, source, content hash)."""

    def read_spec(state: ForgeState) -> ForgeState:
        # `spec_url`: where a locally cached copy of the spec came from, so relative
        # server URLs ("/api/v3") resolve against the original host.
        origin = state.get("spec_url") or state["source"]
        if spec_cache is None:
            api = parse_spec(load_document(state["source"]), origin)
        else:
            doc = load_document(state["source"])
            key = (user, origin, content_hash(doc))
            api = spec_cache.get_or_compute(key, lambda: parse_spec(doc, origin))
        if state.get("base_url"):
            api = api.model_copy(update={"base_url": with_address(api.base_url, state["base_url"])})
        return {
            "api": api.model_dump(),
            "attempts": 0,
            "total_attempts": 0,
            "test_rounds": 0,
            "feedback": [],
            "status": "building",
        }

    def after_read(state: ForgeState) -> str:
        return "design" if state.get("auto_approve") or has_address(state["api"]["base_url"]) else "address"

    def address(state: ForgeState) -> ForgeState:
        api, error = state["api"], ""
        while True:  # an empty answer builds the server without an address
            answer = interrupt({"ask": "address", "api_title": api["title"], "path": api["base_url"], "error": error})
            given = str(answer.get("base_url") or "").strip()
            if not given:
                return {"api": api}
            try:
                return {"api": {**api, "base_url": with_address(api["base_url"], given)}}
            except SpecError as exc:
                error = str(exc)

    def design(state: ForgeState) -> ForgeState:
        api = ApiSpec.model_validate(state["api"])
        counts: ForgeState = {
            "attempts": state.get("attempts", 0) + 1,
            "total_attempts": state.get("total_attempts", 0) + 1,
        }
        try:
            plan = designer.design(api, state.get("max_tools", 12), state.get("feedback", []))
        except ValueError as exc:  # malformed JSON / schema mismatch from the model
            return {
                "plan": None,
                "feedback": [f"your output was not a valid tool plan: {str(exc)[:500]}"],
                **counts,
            }
        return {"plan": plan.model_dump(), **counts}

    def check(state: ForgeState) -> ForgeState:
        if state.get("plan") is None:
            return {"feedback": state["feedback"]}
        errors = check_plan(
            ToolPlan.model_validate(state["plan"]),
            ApiSpec.model_validate(state["api"]),
            state.get("max_tools", 12),
        )
        return {"feedback": errors}

    def after_check(state: ForgeState) -> str:
        if not state["feedback"]:
            return "review"
        if state["attempts"] < state.get("max_attempts", 3):
            return "design"
        return "give_up"

    def give_up(state: ForgeState) -> ForgeState:
        return {"status": "failed"}

    def review(state: ForgeState) -> ForgeState:
        if state.get("auto_approve"):
            return {"decision": "approve"}
        answer = interrupt({"plan": state["plan"], "api_title": state["api"]["title"]})
        action = answer.get("action", "reject")
        if action == "revise":
            # Human feedback gets a fresh retry budget.
            return {
                "decision": "revise",
                "feedback": [f"Reviewer request: {answer.get('feedback', '')}"],
                "attempts": 0,
            }
        return {"decision": action, "status": "rejected" if action != "approve" else "building"}

    def after_review(state: ForgeState) -> str:
        return {"approve": "generate", "revise": "design"}.get(state["decision"], END)

    def generate(state: ForgeState) -> ForgeState:
        plan = ToolPlan.model_validate(state["plan"])
        out = Path(state.get("out_dir") or Path("generated") / plan.server_name)
        files = write_server(plan, ApiSpec.model_validate(state["api"]), out)
        return {"files": [str(f) for f in files]}

    def validate(state: ForgeState) -> ForgeState:
        report = validate_server(
            Path(state["files"][0]),
            ToolPlan.model_validate(state["plan"]),
            ApiSpec.model_validate(state["api"]),
        )
        return {"report": report.model_dump(), "status": "built" if report.ok else "failed"}

    def after_validate(state: ForgeState) -> str:
        if state["status"] != "built":
            return END
        return "test" if tester is not None else "audit"

    def test(state: ForgeState) -> ForgeState:
        # The tester makes live calls from this machine: refuse private targets (cloud
        # metadata, localhost services) unless explicitly allowed.
        plan = ToolPlan.model_validate(state["plan"])
        base = os.environ.get(f"{plan.server_name.upper()}_BASE_URL") or state["api"].get("base_url", "")
        try:
            check_url(base)
        except UnsafeURLError as exc:
            report = TestReport(error=f"live test skipped: {exc}")
            return {"test_report": report.model_dump(), "test_rounds": state.get("test_rounds", 0) + 1, "redesign": False}
        try:
            report = tester.test(state["files"][0], state.get("allow_writes", False))  # type: ignore[union-attr]
        except Exception as exc:  # the server is built and valid; record why testing stopped
            report = TestReport(error=root_error(exc))
        rounds = state.get("test_rounds", 0) + 1
        redesign = bool(report.design_issues) and rounds < state.get("max_test_rounds", 2)
        update: ForgeState = {"test_report": report.model_dump(), "test_rounds": rounds, "redesign": redesign}
        if redesign:
            update["feedback"] = [
                "Live testing of your last plan found these problems:",
                *report.design_issues,
            ]
            update["attempts"] = 0
        return update

    def after_test(state: ForgeState) -> str:
        return "design" if state.get("redesign") else "audit"

    def audit(state: ForgeState) -> ForgeState:
        return {"audit": audit_server(state["files"][0]).model_dump()}

    g = StateGraph(ForgeState)
    for name, fn in [
        ("read_spec", read_spec),
        ("address", address),
        ("design", design),
        ("check_plan", check),
        ("give_up", give_up),
        ("review", review),
        ("generate", generate),
        ("validate", validate),
        ("test", test),
        ("audit", audit),
    ]:
        g.add_node(name, fn)

    g.add_edge(START, "read_spec")
    g.add_conditional_edges("read_spec", after_read, ["address", "design"])
    g.add_edge("address", "design")
    g.add_edge("design", "check_plan")
    g.add_conditional_edges("check_plan", after_check, ["review", "design", "give_up"])
    g.add_edge("give_up", END)
    g.add_conditional_edges("review", after_review, ["generate", "design", END])
    g.add_edge("generate", "validate")
    g.add_conditional_edges("validate", after_validate, ["test", "audit", END])
    g.add_conditional_edges("test", after_test, ["design", "audit"])
    g.add_edge("audit", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())
