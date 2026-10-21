"""End-to-end tests of the forge graph, using the offline designer or a scripted fake."""

import json
import uuid
from pathlib import Path

from langgraph.types import Command

from toolforge.codegen import render_server
from toolforge.designer import HeuristicDesigner, check_plan, strict_schema
from toolforge.graph import build_graph
from toolforge.models import ToolDesign, ToolPlan
from toolforge.spec_loader import load_spec

PETSTORE = str(Path(__file__).parent / "fixtures" / "petstore.yaml")


def _run(designer, tmp_path, **inputs):
    graph = build_graph(designer)
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    graph.invoke({"source": PETSTORE, "out_dir": str(tmp_path), **inputs}, config)
    return graph, config


def test_heuristic_build_produces_a_valid_server(tmp_path):
    graph, config = _run(HeuristicDesigner(), tmp_path, auto_approve=True)
    state = graph.get_state(config).values
    assert state["status"] == "built", state.get("report")
    assert set(state["report"]["tools_found"]) == {
        "list_pets", "create_pet", "show_pet_by_id", "delete_pet", "put_pets_bulk_tags",
    }
    assert (tmp_path / "README.md").exists()


def test_generated_code_handles_keywords_and_escapes_strings():
    api = load_spec(PETSTORE)
    plan = HeuristicDesigner().design(api, 12, [])
    plan.tools[0].description = 'Evil """ docstring\n__import__("os").system("x")'
    code = render_server(plan, api)
    compile(code, "server.py", "exec")
    assert "from_: str | None = None" in code  # `from` is a Python keyword
    assert "x_request_id" in code  # header name made into an identifier
    assert "'/pets/' + _q(pet_id)" in code


def test_whole_number_floats_go_into_paths_as_integers():
    api = load_spec(PETSTORE)
    namespace: dict = {}
    exec(render_server(HeuristicDesigner().design(api, 12, []), api), namespace)
    assert namespace["_q"](614.0) == "614"
    assert namespace["_q"](1.5) == "1.5"
    assert namespace["_q"]("a/b") == "a%2Fb"


class ScriptedDesigner:
    """Returns a broken plan first, then a good one: exercises the retry loop."""

    def __init__(self):
        self.calls, self.feedback_seen = 0, []

    def design(self, api, max_tools, feedback):
        self.calls += 1
        self.feedback_seen.append(list(feedback))
        tools = [ToolDesign(name="get_pet", op_key="showPetById", description="Get one pet.", params=["petId"])]
        if self.calls == 1:
            tools.append(ToolDesign(name="fly", op_key="launchPet", description="No such op.", params=[]))
        return ToolPlan(server_name="petstore", summary="Pets.", tools=tools)


def test_bad_plan_is_sent_back_with_feedback(tmp_path):
    designer = ScriptedDesigner()
    graph, config = _run(designer, tmp_path, auto_approve=True)
    assert graph.get_state(config).values["status"] == "built"
    assert designer.calls == 2
    assert any("launchPet" in f for f in designer.feedback_seen[1])


def test_gives_up_after_max_attempts(tmp_path):
    class AlwaysBad:
        def design(self, api, max_tools, feedback):
            return ToolPlan(server_name="Bad Name", summary="", tools=[])

    graph, config = _run(AlwaysBad(), tmp_path, auto_approve=True, max_attempts=2)
    state = graph.get_state(config).values
    assert state["status"] == "failed" and state["attempts"] == 2
    assert not (tmp_path / "server.py").exists()


def test_human_review_pauses_and_can_revise_then_approve(tmp_path):
    designer = ScriptedDesigner()
    designer.calls = 1  # skip the broken first plan
    graph, config = _run(designer, tmp_path)

    snapshot = graph.get_state(config)
    assert snapshot.next == ("review",)  # paused, nothing written yet
    assert not (tmp_path / "server.py").exists()

    graph.invoke(Command(resume={"action": "revise", "feedback": "rename get_pet"}), config)
    assert designer.feedback_seen[-1] == ["Reviewer request: rename get_pet"]
    graph.invoke(Command(resume={"action": "approve"}), config)
    assert graph.get_state(config).values["status"] == "built"


def test_reject_writes_nothing(tmp_path):
    graph, config = _run(HeuristicDesigner(), tmp_path)
    graph.invoke(Command(resume={"action": "reject"}), config)
    assert graph.get_state(config).values["status"] == "rejected"
    assert not (tmp_path / "server.py").exists()


def test_malformed_model_output_is_retried_with_feedback(tmp_path):
    class GarbageThenGood(ScriptedDesigner):
        def design(self, api, max_tools, feedback):
            if self.calls == 0:
                self.calls += 1
                self.feedback_seen.append(list(feedback))
                return ToolPlan.model_validate_json('{"server_name": "x"')  # truncated JSON
            return super().design(api, max_tools, feedback)

    designer = GarbageThenGood()
    designer.calls = 0
    graph, config = _run(designer, tmp_path, auto_approve=True)
    assert graph.get_state(config).values["status"] == "built"
    assert "not a valid tool plan" in designer.feedback_seen[1][0]


def test_strict_schema_is_self_contained_and_closed():
    schema = strict_schema(ToolPlan)
    text = json.dumps(schema)
    assert "$ref" not in text and "$defs" not in text
    item = schema["properties"]["tools"]["items"]
    assert schema["additionalProperties"] is False and item["additionalProperties"] is False
    assert set(item["required"]) == {"name", "op_key", "description", "params"}


def test_catalogue_shrinks_to_fit_budget():
    from toolforge.designer import _catalogue

    api = load_spec(PETSTORE)
    full = _catalogue(api)
    assert "(query, integer, optional)" in full
    compact = _catalogue(api, budget=len(full) - 1)
    assert "params: limit?, from?, X-Request-Id?" in compact and len(compact) < len(full)
    tiny = _catalogue(api, budget=450)
    assert len(tiny) <= 450 and "more endpoints omitted" in tiny


def test_check_plan_catches_missing_required_param():
    api = load_spec(PETSTORE)
    plan = ToolPlan(
        server_name="petstore",
        summary="x",
        tools=[ToolDesign(name="delete_pet", op_key="deletePet", description="d", params=[])],
    )
    assert any("required param 'petId'" in e for e in check_plan(plan, api, 12))
