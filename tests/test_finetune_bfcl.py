"""The before/after comparison for the benchmark, on made-up score files."""

from __future__ import annotations

import json

import pytest

from finetune import bench, bfcl


def test_paired_counts_and_exact_p_value():
    before = [True] * 50 + [False] * 10 + [True] * 2 + [False] * 38
    after = [True] * 50 + [True] * 10 + [False] * 2 + [False] * 38
    result = bfcl.paired(before, after)
    assert (result["before"], result["after"], result["change_points"]) == (52.0, 60.0, 8.0)
    assert (result["fixed"], result["broken"]) == (10, 2)
    assert result["mcnemar_p"] == pytest.approx(2 * (1 + 12 + 66) / 2**12, rel=0.02)
    assert result["ci95_points"][0] < 8 < result["ci95_points"][1]


def test_no_change():
    result = bfcl.paired([True, False], [True, False])
    assert result["mcnemar_p"] == 1.0 and result["ci95_points"] == [0.0, 0.0]


def _write(root, label, wrong, total=4, correct=None):
    for category in bfcl.CATEGORIES:
        ids = [f"{category}_{i}" for i in range(total)]
        bad = [i for i in ids if i in wrong]
        summary = {"correct_count": total - len(bad) if correct is None else correct, "total_count": total}
        for kind, rows in (("result", [{"id": i} for i in ids]), ("score", [summary] + [{"id": i} for i in bad])):
            folder = root / kind / label / "group"
            folder.mkdir(parents=True, exist_ok=True)
            text = "\n".join(json.dumps(r) for r in rows)
            (folder / f"BFCL_v4_{category}_{kind}.json").write_text(text, encoding="utf-8")


def test_compare_reads_each_category_from_its_own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(bfcl, "ROOT", tmp_path)
    _write(tmp_path, "base", {"multiple_0", "live_multiple_1", "live_multiple_2"})
    _write(tmp_path, "sft", {"parallel_multiple_3"})
    report = bfcl.compare("base", "sft")
    assert (report["multiple"]["fixed"], report["live_multiple"]["fixed"]) == (1, 2)
    assert report["parallel_multiple"]["broken"] == 1
    assert report["live calls (main metric)"]["questions"] == 16


def test_disagreement_with_the_official_count_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(bfcl, "ROOT", tmp_path)
    _write(tmp_path, "base", set(), correct=1)
    with pytest.raises(ValueError, match="do not match"):
        bfcl.outcomes("base")


def test_serving_summary():
    result = bench.summary([0.1] * 95 + [1.0] * 5, [10] * 100, wall=5.0)
    assert (result["p50_ms"], result["p95_ms"]) == (100, 1000)
    assert result["requests_per_second"] == 20 and result["output_tokens_per_second"] == 200
