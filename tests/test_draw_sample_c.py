import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("draw_sample_c", ROOT / "research/draw_sample_c.py")
sample_c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sample_c)


def flag(repo: str, name: str = "t", level: str = "medium", server: str = "s") -> dict:
    return {
        "repo_url": f"https://github.com/{repo}", "commit": "c", "path": "a.py", "line": 1,
        "name": name, "level": level, "description": "", "params": [], "findings": [],
        "server_name": server,
    }  # fmt: skip


def test_frame_holds_distinct_counted_flags_outside_the_reviewed_repositories():
    rows = [
        flag("new/one", server="s1"), flag("new/one", server="s2"), flag("new/one", "u", "high"),
        flag("new/watch", level="watch"), flag("Read/Before"),
    ]  # fmt: skip
    found = sample_c.frame(rows, {"https://github.com/read/before"})
    assert {k: [t["name"] for t in v] for k, v in found.items()} == {
        "https://github.com/new/one": ["t", "u"]
    }


def test_draw_is_repeatable_and_takes_one_tool_per_repository():
    rows = [flag(f"o/r{i}", name) for i in range(80) for name in ("a", "b")]
    one = sample_c.draw(sample_c.frame(rows, set()))
    assert one == sample_c.draw(sample_c.frame(reversed(rows), set()))
    assert len(one) == len({t["repo_url"] for t in one}) == sample_c.MAX_REPOS


def test_every_earlier_review_is_excluded():
    excluded = sample_c.excluded_repos(ROOT / "datasets")
    assert len(excluded) > 156
    assert all(url == sample_c.repo_id(url) for url in excluded)


def test_count_only_reports_the_frame_and_never_draws(tmp_path, monkeypatch, capsys):
    import gzip
    import json

    flagged = tmp_path / "flagged.jsonl.gz"
    rows = [flag(f"o/r{i}") for i in range(40)] + [flag("o/r0", "u", "high")]
    with gzip.open(flagged, "wt", encoding="utf-8") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in rows)
    out = tmp_path / "sample_c.json"
    argv = ["draw", "--flagged", str(flagged), "--datasets", str(ROOT / "datasets")]
    monkeypatch.setattr("sys.argv", [*argv, "--out", str(out), "--count-only"])
    sample_c.main()
    assert capsys.readouterr().out == "40 repositories with 41 counted flags, 30 needed\n"
    assert not out.exists()
