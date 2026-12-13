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
