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
