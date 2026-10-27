"""Golden-file tests: the generated server, README and plan for every fixture spec must
match the files checked in under tests/golden/<fixture>/ byte for byte.

A deliberate codegen change regenerates them with:
    UPDATE_GOLDEN=1 pytest tests/test_golden.py
and the diff is reviewed like any other code change.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

from toolforge.auditor import audit_source
from toolforge.codegen import render_readme, render_server
from toolforge.designer import HeuristicDesigner, check_plan
from toolforge.spec_loader import load_spec

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = Path(__file__).parent / "golden"
SPECS = sorted(p for p in FIXTURES.iterdir() if p.suffix in {".yaml", ".json"})


def _outputs(spec: Path) -> dict[str, str]:
    api = load_spec(str(spec))
    plan = HeuristicDesigner().design(api, 12, [])
    assert check_plan(plan, api, 12) == []
    return {
        "server.py": render_server(plan, api),
        "README.md": render_readme(plan, api),
        "toolplan.json": plan.model_dump_json(indent=2) + "\n",
    }


@pytest.mark.parametrize("spec", SPECS, ids=[p.stem for p in SPECS])
def test_generated_files_match_golden(spec):
    out_dir = GOLDEN / spec.stem
    for name, text in _outputs(spec).items():
        path = out_dir / name
        if os.environ.get("UPDATE_GOLDEN") == "1":
            out_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        assert path.exists(), f"missing golden file {path}; run with UPDATE_GOLDEN=1"
        assert text == path.read_text(encoding="utf-8"), f"{path} differs from the generated output"


@pytest.mark.parametrize("spec", SPECS, ids=[p.stem for p in SPECS])
def test_golden_servers_are_inert_and_clean(spec):
    """Every golden server parses, has no dangerous calls, and every spec string sits
    inside a literal (no names beyond the template's own)."""
    source = (GOLDEN / spec.stem / "server.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert audit_source(source) == []
    calls = {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not calls & {"eval", "exec", "compile", "__import__", "open"}


def test_bandit_finds_nothing_in_golden_servers():
    pytest.importorskip("bandit")
    servers = [str(p) for p in GOLDEN.glob("*/server.py")]
    assert len(servers) == len(SPECS)
    proc = subprocess.run(
        [sys.executable, "-m", "bandit", "-q", "-ll", *servers], capture_output=True, text=True, timeout=300
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
