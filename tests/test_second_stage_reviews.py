import gzip
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("second_stage", ROOT / "research/second_stage.py")
second_stage = importlib.util.module_from_spec(spec)
sys.modules["second_stage"] = second_stage  # dataclasses look their module up by name
spec.loader.exec_module(second_stage)


def tool(name: str, description: str) -> dict:
    return {
        "repo_url": "https://github.com/o/r",
        "path": "server.py",
        "line": 3,
        "name": name,
        "description": description,
        "params": [],
    }


def write_gz(path: Path, rows: list[dict]) -> Path:
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
    return path


def test_review_text_falls_back_to_the_full_cache_when_a_rule_clears_a_flag(tmp_path):
    flagged = write_gz(tmp_path / "flagged.jsonl.gz", [tool("still_flagged", "published text")])
    header = {"format": 2, "groups": [["io.github.o/r"]], "scoring": "x"}
    cache = write_gz(
        tmp_path / "tools.jsonl.gz",
        [
            header,
            tool("still_flagged", "cache text") | {"groups": [0]},
            tool("cleared", "text of a tool no rule flags any more") | {"groups": [0]},
        ],
    )
    review = tmp_path / "review.json"
    items = [
        {"repo_url": "https://github.com/o/r", "path": "server.py", "name": n, "label": "x"}
        for n in ("still_flagged", "cleared", "gone")
    ]
    review.write_text(json.dumps({"items": items}))

    wanted = {second_stage.review_key(i) for i in items}
    texts = second_stage.review_texts([flagged, cache], wanted)
    found, missing = second_stage.load_review(review, texts)

    assert [i["name"] for i in found] == ["still_flagged", "cleared"]
    assert found[0]["tool"]["description"] == "published text"
    assert found[1]["tool"]["description"] == "text of a tool no rule flags any more"
    assert missing == ["https://github.com/o/r#gone"]


def test_review_text_without_the_cache_reports_cleared_items_as_missing(tmp_path):
    flagged = write_gz(tmp_path / "flagged.jsonl.gz", [tool("still_flagged", "published text")])
    review = tmp_path / "review.json"
    items = [
        {"repo_url": "https://github.com/o/r", "path": "server.py", "name": n, "label": "x"}
        for n in ("still_flagged", "cleared")
    ]
    review.write_text(json.dumps({"items": items}))

    texts = second_stage.review_texts([flagged], {second_stage.review_key(i) for i in items})
    found, missing = second_stage.load_review(review, texts)

    assert [i["name"] for i in found] == ["still_flagged"]
    assert missing == ["https://github.com/o/r#cleared"]


class FixedStage:
    """Stands in for the deployed head, so the frozen check needs no encoder download."""

    threshold = 0.5

    def __init__(self, scores: dict[str, float]):
        self.scores = scores
        self.seen: list[str] = []

    def judge(self, tools):
        self.seen += [t.name for t in tools]
        return [{"score": self.scores[t.name], "agrees": self.scores[t.name] >= 0.5} for t in tools]


def test_the_frozen_head_scores_every_item_with_the_deployed_threshold():
    head = FixedStage({"keep": 0.9, "clear": -0.2})
    items = [("keep", "Reads a file.", ()), ("clear", "Lists files.", (("path", "Folder"),))]
    scores = second_stage.frozen_scores(head, items)
    assert scores.tolist() == [0.9, -0.2]
    assert head.seen == ["keep", "clear"]


def test_a_frozen_report_leaves_out_what_only_training_can_measure():
    import numpy as np

    rows = [second_stage.Row("t", (), y, "f", "g", "real", f"k{i}")
            for i, y in enumerate([1, 1, 0])]  # fmt: skip
    data = second_stage.Data(
        train_items=[], y=np.array([]), groups=[], consent_families=[],
        consent_first=np.array([]), test=rows, test_items=[], test_y=np.array([1, 1, 0]),
        test_counted=np.array([True, True, True]), test_high=np.array([True, False, False]),
        test_watch=np.array([False, False, False]), test_feats=np.zeros((3, 2)),
    )  # fmt: skip
    row = second_stage.report(data, None, 0.5, np.array([0.0, 0.9, 0.1]), {})
    assert "consent_topics_held_out" not in row
    assert row["real_attacks"]["option_one"] == "2/2"
    assert row["curated_benign"]["option_one_false_positives"] == "0/1"
