import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("score_sample_c", ROOT / "research/score_sample_c.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)


def tool(i: int, level: str = "medium") -> dict:
    return {
        "repo_url": f"https://github.com/o/r{i}", "commit": "c", "path": "a.py", "line": i,
        "name": f"t{i}", "level": level, "description": "text", "params": [], "findings": [],
    }  # fmt: skip


def review(labels: list[str], reviewer: str = score.PENDING, stratum: str = "medium") -> dict:
    items = [
        {**tool(i), "stratum": stratum, "label": label, "reason": "why"}
        for i, label in enumerate(labels)
    ]
    return {"about": "", "labels": score.LABELS, "reviewer": reviewer, "items": items}


def test_draft_keeps_every_drawn_tool_unlabeled_and_pending():
    drawn = {"seed": 1, "items": [tool(1), tool(2, "high")]}
    out = score.draft(drawn)
    assert [i["name"] for i in out["items"]] == ["t1", "t2"]
    assert all(i["label"] is None and i["reason"] == "" for i in out["items"])
    assert [i["stratum"] for i in out["items"]] == ["medium", "high"]
    assert not score.confirmed(out)
    missing = [f"https://github.com/o/r{i} a.py t{i} has no known label" for i in (1, 2)]
    assert score.problems(out) == missing


def test_an_empty_reason_blocks_scoring():
    out = review(["concern"])
    out["items"][0]["reason"] = " "
    assert score.problems(out) == ["https://github.com/o/r0 a.py t0 has no reason"]


def test_comparison_uses_only_counted_sample_b_tools_at_draw_time():
    b = review(["concern"] + ["false_alarm"] * 9)
    b["items"] += review(["demo"] * 5, stratum="watch")["items"]
    c = review(["concern", "demo"] + ["false_alarm"] * 3, reviewer="Confirmed by Rohit Durbha.")
    result = score.compare(c, b)
    assert result["sample_b_at_draw"]["counted"] == 10
    assert result["sample_b_at_draw"]["precision"] == 0.1
    assert result["sample_c"]["precision"] == 0.4
    assert result["ratio"] == 4.0
    assert result["point_estimate_doubled"]
    assert not result["intervals_separate"]
    assert result["labels_confirmed"]


def test_baseline_counts_every_sample_b_tool_that_was_counted_at_draw_time():
    b = json.loads((ROOT / "datasets/registry_review_b.json").read_text())
    base = score.compare(review(["concern"]), b)["sample_b_at_draw"]
    assert (base["deserved_a_look"], base["counted"]) == (4, 50)


def test_unconfirmed_labels_never_write_a_result(tmp_path, monkeypatch, capsys):
    data = tmp_path / "datasets"
    data.mkdir()
    (data / "registry_review_b.json").write_text(json.dumps(review(["concern", "false_alarm"])))
    (data / "registry_review_c.json").write_text(json.dumps(review(["concern"])))
    out = tmp_path / "result.json"
    argv = ["score", "--datasets", str(data), "--out", str(out)]
    monkeypatch.setattr(sys, "argv", argv)
    score.main()
    assert not out.exists()
    assert "not for publication" in capsys.readouterr().out


def test_draft_refuses_to_overwrite_a_review(tmp_path, monkeypatch):
    data = tmp_path / "datasets"
    data.mkdir()
    (data / "registry_review_c.json").write_text("{}")
    drawn = tmp_path / "drawn.json"
    drawn.write_text(json.dumps({"seed": 1, "items": [tool(1)]}))
    monkeypatch.setattr(sys, "argv", ["score", "--datasets", str(data), "--draft", str(drawn)])
    with pytest.raises(SystemExit):
        score.main()
    assert (data / "registry_review_c.json").read_text() == "{}"
