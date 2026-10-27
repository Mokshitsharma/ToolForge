"""Offline tests for the LLM providers (fake SDK clients), the Groq tester's agent loop
(fake model + fake MCP session), the validator's failure paths, the sandbox launcher's
probe, and the CLI. Nothing here touches the network or a real API key."""

import json
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from typer.testing import CliRunner

from toolforge import _sandbox_launch, cli, designer, mcp_client, tester, validator
from toolforge.codegen import write_package, write_server
from toolforge.designer import ClaudeDesigner, GeminiDesigner, GroqDesigner, HeuristicDesigner, make_designer
from toolforge.models import ToolPlan
from toolforge.spec_loader import load_spec

PETSTORE = str(Path(__file__).parent / "fixtures" / "petstore.yaml")
API = load_spec(PETSTORE)
PLAN = HeuristicDesigner().design(API, 3, [])
PLAN_JSON = PLAN.model_dump_json()


def _bare(cls, **attrs):
    obj = cls.__new__(cls)
    obj.usage = designer.Usage()
    obj.model = "fake-model"
    for k, v in attrs.items():
        setattr(obj, k, v)
    return obj


# --------------------------------------------------------------- designers


def test_groq_designer_parses_plan_and_counts_tokens():
    seen = {}

    def create(**kw):
        seen.update(kw)
        return NS(choices=[NS(message=NS(content=PLAN_JSON))], usage=NS(prompt_tokens=120, completion_tokens=30))

    d = _bare(GroqDesigner, client=NS(chat=NS(completions=NS(create=create))))
    assert d.design(API, 3, ["fix it"]).tools == PLAN.tools
    assert d.usage.as_dict() == {"calls": 1, "input_tokens": 120, "output_tokens": 30}
    assert seen["response_format"]["json_schema"]["strict"] is True
    assert "fix it" in seen["messages"][1]["content"]


def test_groq_designer_bad_json_raises_value_error():
    create = lambda **kw: NS(choices=[NS(message=NS(content="not json"))], usage=None)  # noqa: E731
    d = _bare(GroqDesigner, client=NS(chat=NS(completions=NS(create=create))))
    with pytest.raises(ValueError):
        d.design(API, 3, [])


@pytest.mark.parametrize("parsed", [PLAN, None])
def test_gemini_designer_uses_parsed_or_text(parsed):
    pytest.importorskip("google.genai")
    meta = NS(prompt_token_count=200, candidates_token_count=40, thoughts_token_count=10)
    resp = NS(parsed=parsed, text=PLAN_JSON, usage_metadata=meta)
    d = _bare(GeminiDesigner, client=NS(models=NS(generate_content=lambda **kw: resp)))
    assert d.design(API, 3, []).tools == PLAN.tools
    assert d.usage.as_dict() == {"calls": 1, "input_tokens": 200, "output_tokens": 50}


@pytest.mark.parametrize(
    "stop,parsed,error",
    [("end_turn", PLAN, None), ("refusal", None, "declined"), ("max_tokens", None, "cut off")],
)
def test_claude_designer_outcomes(stop, parsed, error):
    resp = NS(stop_reason=stop, parsed_output=parsed, usage=NS(input_tokens=5, output_tokens=6))
    d = _bare(ClaudeDesigner, client=NS(beta=NS(messages=NS(parse=lambda **kw: resp))))
    if error:
        with pytest.raises(RuntimeError, match=error):
            d.design(API, 3, [])
    else:
        assert d.design(API, 3, []) == PLAN
    assert d.usage.input_tokens == 5


def test_make_designer_rejects_unknown():
    assert isinstance(make_designer("heuristic"), HeuristicDesigner)
    with pytest.raises(ValueError):
        make_designer("nope")
    with pytest.raises(ValueError):
        tester.make_tester("nope")
    assert tester.make_tester("none") is None


# --------------------------------------------------------------- Groq tester agent loop


class FakeSession:
    pass


def _tc(i, name, args):
    return NS(id=f"c{i}", function=NS(name=name, arguments=args))


def test_groq_tester_explores_nudges_and_reviews(monkeypatch):
    tools = [
        {"name": "list_pets", "description": "", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}},
        {"name": "show_pet_by_id", "description": "", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}},
        {"name": "delete_pet", "description": "", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": False}},
    ]

    @asynccontextmanager
    async def connect(target):
        yield FakeSession()

    async def list_tools(session):
        return tools

    async def call_tool(session, name, args):
        return (name == "list_pets", json.dumps({"id": 1}) if name == "list_pets" else '{"error": "HTTP 404"}')

    monkeypatch.setattr(mcp_client, "connect", connect)
    monkeypatch.setattr(mcp_client, "list_tools", list_tools)
    monkeypatch.setattr(mcp_client, "call_tool", call_tool)

    script = iter(
        [
            NS(choices=[NS(message=NS(content="", tool_calls=[_tc(1, "list_pets", "{}"), _tc(2, "list_pets", "[1]")]))]),
            NS(choices=[NS(message=NS(content="done", tool_calls=None))]),  # stops early -> nudged
            NS(choices=[NS(message=NS(content="", tool_calls=[_tc(3, "show_pet_by_id", '{"pet_id": 1}')]))]),
            NS(choices=[NS(message=NS(content="all done", tool_calls=None))]),
        ]
    )
    review = {"verdicts": [{"tool": "show_pet_by_id", "usable": False, "problem": "needs the id param"}]}

    def create(**kw):
        if "response_format" in kw:
            return NS(choices=[NS(message=NS(content=json.dumps(review)))])
        return next(script)

    t = tester.GroqTester.__new__(tester.GroqTester)
    t.client, t.model, t.max_steps = NS(chat=NS(completions=NS(create=create))), "fake", 10
    report = t.test("server.py", allow_writes=False)
    assert report.passed == ["list_pets"] and report.failed == ["show_pet_by_id"]
    assert report.skipped == ["delete_pet"]
    assert report.design_issues == ["tool 'show_pet_by_id': needs the id param"]


def test_groq_review_failure_is_reported_not_raised():
    def create(**kw):
        raise RuntimeError("rate limited")

    t = tester.GroqTester.__new__(tester.GroqTester)
    t.client, t.model = NS(chat=NS(completions=NS(create=create))), "fake"
    issues = t._review([{"name": "x"}], tester.TestReport())
    assert issues and "automatic review failed" in issues[0]


def test_shrink_old_results_keeps_recent_ones():
    msgs = [{"role": "tool", "content": "y" * 500} for _ in range(6)]
    tester._shrink_old_results(msgs)
    assert msgs[0]["content"].endswith("[trimmed]") and len(msgs[-1]["content"]) == 500


# --------------------------------------------------------------- validator failure paths


def _fake_probe(monkeypatch, **proc):
    monkeypatch.setattr(validator.sandbox, "run_probe", lambda path, timeout=60: NS(**proc))


def test_validator_reports_syntax_error(tmp_path):
    p = tmp_path / "server.py"
    p.write_text("def (", encoding="utf-8")
    assert "syntax error" in validator.validate_server(p, PLAN, API).errors[0]


def test_validator_reports_timeout_crash_garbage_and_mismatches(tmp_path, monkeypatch):
    p = tmp_path / "server.py"
    p.write_text("x = 1\n", encoding="utf-8")

    def slow(path, timeout=60):
        raise subprocess.TimeoutExpired("python", timeout)

    monkeypatch.setattr(validator.sandbox, "run_probe", slow)
    assert "60s" in validator.validate_server(p, PLAN, API).errors[0]
    _fake_probe(monkeypatch, returncode=1, stdout="", stderr="boom")
    assert "failed to load" in validator.validate_server(p, PLAN, API).errors[0]
    _fake_probe(monkeypatch, returncode=0, stdout="garbage", stderr="")
    assert "no readable tool list" in validator.validate_server(p, PLAN, API).errors[0]
    first = PLAN.tools[0].name
    wire = [{"name": first, "required": ["a", "b", "c"], "read_only": False}, {"name": "extra", "required": [], "read_only": True}]
    _fake_probe(monkeypatch, returncode=0, stdout=json.dumps(wire), stderr="")
    errors = " | ".join(validator.validate_server(p, PLAN, API).errors)
    assert "missing from the server" in errors and "required args" in errors
    assert "readOnlyHint" in errors and "unplanned tools" in errors


# --------------------------------------------------------------- sandbox launcher (in-process parts)


def test_launcher_probe_prints_tool_list(tmp_path, capsys, monkeypatch):
    out = tmp_path / "srv"
    write_server(PLAN, API, out)
    applied = []
    # Never apply real limits to the pytest process itself (a Windows job object would
    # stop it from starting any further child processes).
    monkeypatch.setattr(_sandbox_launch, "apply_limits", lambda mem, cpu: applied.append((mem, cpu)))
    _sandbox_launch.main(["--probe", "--mem-mb", "1024", "--cpu-s", "60", str(out / "server.py")])
    assert applied == [(1024, 60)]
    tools = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert {t["name"] for t in tools} == {t.name for t in PLAN.tools}


def test_launcher_posix_limits_are_best_effort(monkeypatch):
    calls = []
    fake = NS(RLIM_INFINITY=-1, RLIMIT_AS=1, RLIMIT_CPU=2, RLIMIT_NOFILE=3, RLIMIT_FSIZE=4, RLIMIT_CORE=5,
              getrlimit=lambda r: (-1, 100 if r == 2 else -1), setrlimit=lambda r, v: calls.append((r, v)))
    monkeypatch.setitem(sys.modules, "resource", fake)
    _sandbox_launch._limit_posix(64, 500)
    assert (2, (100, 100)) in calls  # CPU capped at the hard limit
    assert (1, (64 * 1024 * 1024, -1)) in calls


# --------------------------------------------------------------- CLI

runner = CliRunner()


def test_pick_designer_and_tester(monkeypatch):
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert cli.pick_designer("auto") == "heuristic" and cli.pick_tester("auto") == "heuristic"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert cli.pick_designer("auto") == "claude"
    monkeypatch.setenv("GOOGLE_API_KEY", "x")
    assert cli.pick_designer("auto") == "gemini"
    monkeypatch.setenv("GROQ_API_KEY", "x")
    assert cli.pick_designer("auto") == "groq" and cli.pick_tester("auto") == "groq"
    assert cli.pick_designer("heuristic") == "heuristic"


def test_cli_build_heuristic_offline(tmp_path):
    result = runner.invoke(
        cli.app,
        ["build", PETSTORE, "--out", str(tmp_path), "--designer", "heuristic", "--tester", "none", "--yes", "--max-tools", "3"],
    )
    assert result.exit_code == 0, result.output
    assert "Done." in result.output and (tmp_path / "SCORECARD.md").exists()


def test_cli_build_review_reject_and_failure(tmp_path, monkeypatch):
    result = runner.invoke(
        cli.app, ["build", PETSTORE, "--out", str(tmp_path), "--designer", "heuristic", "--tester", "none"], input="x\n"
    )
    assert result.exit_code == 0 and "rejected" in result.output
    result = runner.invoke(cli.app, ["build", str(tmp_path / "missing.yaml"), "--designer", "heuristic"])
    assert result.exit_code == 1 and "Build stopped" in result.output


def test_cli_review_prompt_choices(monkeypatch):
    answers = iter(["r", "add a search tool"])
    monkeypatch.setattr(cli.typer, "prompt", lambda *a, **k: next(answers))
    assert cli._ask_review(PLAN.model_dump()) == {"action": "revise", "feedback": "add a search tool"}
    monkeypatch.setattr(cli.typer, "prompt", lambda *a, **k: "a")
    assert cli._ask_review(PLAN.model_dump()) == {"action": "approve"}


def test_cli_build_failed_status_lists_errors(tmp_path, monkeypatch):
    class Bad:
        usage = designer.Usage()

        def design(self, api, max_tools, feedback):
            return ToolPlan(server_name="Bad Name", summary="s", tools=[])

    monkeypatch.setattr(cli, "make_designer", lambda kind, model=None: Bad())
    result = runner.invoke(cli.app, ["build", PETSTORE, "--designer", "heuristic", "--tester", "none", "--yes"])
    assert result.exit_code == 1 and "Build failed" in result.output and "snake_case" in result.output


def test_cli_audit_and_package(tmp_path, monkeypatch):
    out = tmp_path / "srv"
    write_server(PLAN, API, out)
    from toolforge import auditor

    monkeypatch.setattr(auditor, "_fetch_tools", None)
    fake_tools = [{"name": t.name, "description": t.description, "annotations": {"readOnlyHint": True}} for t in PLAN.tools]

    def fake_run(coro):
        return fake_tools

    monkeypatch.setattr(auditor.asyncio, "run", fake_run)
    monkeypatch.setattr(auditor, "_fetch_tools", lambda target: None)
    monkeypatch.setenv("TOOLFORGE_BANDIT", "0")
    result = runner.invoke(cli.app, ["audit", str(out / "server.py"), "--fail-under", "101"])
    assert result.exit_code == 1 and "Security score" in result.output
    result = runner.invoke(cli.app, ["package", str(out)])
    assert result.exit_code == 0 and (out / "Dockerfile").exists()
    assert "USER 10001" in (out / "Dockerfile").read_text(encoding="utf-8")
    assert runner.invoke(cli.app, ["package", str(tmp_path / "nope")]).exit_code == 1


def test_write_package_requires_server(tmp_path):
    with pytest.raises(FileNotFoundError):
        write_package(tmp_path)
