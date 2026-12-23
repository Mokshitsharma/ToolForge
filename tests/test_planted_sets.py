"""The planted benchmark sets: no false alarm on any clean server, and the disguised flaws
that constant folding and alias tracking were built for stay caught."""

from pathlib import Path

import pytest

from scripts.benchmark_specs import evaluate_planted_flaws

BENCH = Path(__file__).parents[1] / "benchmarks"


@pytest.mark.parametrize("folder,clean", [("planted_flaws", 12), ("disguised_flaws", 18)])
def test_no_false_alarms_on_clean_servers(folder, clean):
    items = [i for i in evaluate_planted_flaws(BENCH / folder) if i["is_clean"]]
    assert len(items) == clean
    assert {i["file"]: i["fired_rules"] for i in items if i["fired_rules"]} == {}


def test_development_set_disguises_stay_caught():
    items = {i["file"]: i["detected"] for i in evaluate_planted_flaws(BENCH / "planted_flaws")}
    for name in ("eval_indirect", "exec_globals", "http_concat", "invisible_param", "secret_base64", "secret_concat"):
        assert items[f"flaw_{name}.py"], name
