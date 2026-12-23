"""The LLM designer benchmark stops on the first quota error, keeps what it has and resumes."""

import json
from types import SimpleNamespace as NS

import pytest

from scripts import benchmark_specs as bench

SPEC = {"openapi": "3.0.0", "paths": {"/a": {"get": {"operationId": "a"}}, "/b": {"get": {"operationId": "b"}}}}


class QuotaError(Exception):
    status_code = 429


class FakeDesigner:
    def __init__(self, answers):
        self.answers, self.calls = answers, 0
        self.client = NS(max_retries=8)

    def design(self, api, max_tools, feedback):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return NS(tools=[NS(op_key=k) for k in answer])


@pytest.fixture
def run(tmp_path, monkeypatch):
    for name in ("one", "two"):
        (tmp_path / f"{name}.spec").write_text(json.dumps(SPEC), encoding="utf-8")
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"max_tools": 2, "labels": {"one": ["a", "b"], "two": ["a"]}}), encoding="utf-8")
    monkeypatch.setattr(bench, "LLM_CACHE", tmp_path / "answers.json")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setenv("TOOLFORGE_MODEL", "fake")

    def go(answers):
        designer = FakeDesigner(answers)
        monkeypatch.setattr("toolforge.designer.make_designer", lambda *a: designer)
        return *bench.evaluate_tool_selection(tmp_path, labels, "llm", pace=0), designer

    return go


def test_quota_error_stops_and_a_second_run_resumes(run, monkeypatch):
    items, meta, designer = run([["a", "b"], ["a"], ValueError("bad json"), ["a"], QuotaError()])
    assert designer.calls == 5 and designer.client.max_retries == 0
    assert "quota" in meta["reason"]
    assert [i["spec"] for i in items] == ["one"]  # "two" is incomplete, so it is not scored
    assert items[0]["invalid_plans"] == 1
    assert items[0]["f1"] == round((1 + 2 / 3 + 0) / 3, 3)

    items, meta, designer = run([["a"], ["b"]])
    assert designer.calls == 2 and meta["reason"] is None
    assert [i["spec"] for i in items] == ["one", "two"]

    monkeypatch.delenv("GROQ_API_KEY")  # saved answers can be scored without a key
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    items, _, designer = run([])
    assert designer.calls == 0 and len(items) == 2
