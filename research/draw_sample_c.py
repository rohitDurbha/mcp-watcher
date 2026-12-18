"""Draw sample C, the one honest measure of the frozen Phase 7 policy.

    python research/draw_sample_c.py --flagged data/flagged.jsonl.gz --out data/sample_c.json

With --count-only the script prints the size of the frame and stops, so the daily run can
report how close the draw is without drawing early or showing a single flag.

The rules of the draw were fixed on December 16, 2026, the day the policy was frozen and
before any flag in the frame was read. The frame holds every counted flag from a repository
that no earlier review touched, with one tool per repository picked by a seeded shuffle. The
script refuses to draw fewer than 30 repositories, because the interval around a smaller
sample would be too wide to judge a doubling of precision. Nothing is labeled here.
"""

from __future__ import annotations

import argparse
import gzip
import json
import random
from collections.abc import Iterable
from pathlib import Path

SEED = 20261216
MIN_REPOS = 30
MAX_REPOS = 50
COUNTED = ("medium", "high")
KEPT = ("repo_url", "commit", "path", "line", "name", "level", "description", "params", "findings")


def repo_id(url: str) -> str:
    """The same repository under any spelling, so an exclusion cannot be missed by case."""
    return url.strip().lower().rstrip("/").removesuffix(".git")


def excluded_repos(datasets: Path) -> set[str]:
    """Repositories read while the rules were tuned, and those of samples A, B and dev."""
    lines = (datasets / "sample_c_exclude.txt").read_text().splitlines()
    found = {repo_id(line) for line in lines if line.strip() and not line.startswith("#")}
    for tag in ("a", "b", "dev"):
        items = json.loads((datasets / f"registry_review_{tag}.json").read_text())["items"]
        found |= {repo_id(i["repo_url"]) for i in items}
    return found


def frame(rows: Iterable[dict], excluded: set[str]) -> dict[str, list[dict]]:
    """Distinct counted tools by repository, leaving out every excluded repository."""
    tools: dict[tuple, dict] = {}
    for row in rows:
        if row["level"] in COUNTED and repo_id(row["repo_url"]) not in excluded:
            key = (repo_id(row["repo_url"]), row["path"], row["line"], row["name"])
            tools.setdefault(key, {k: row[k] for k in KEPT})
    by_repo: dict[str, list[dict]] = {}
    for key in sorted(tools):
        by_repo.setdefault(key[0], []).append(tools[key])
    return by_repo


def draw(by_repo: dict[str, list[dict]]) -> list[dict]:
    rng = random.Random(SEED)
    repos = rng.sample(sorted(by_repo), min(MAX_REPOS, len(by_repo)))
    return [rng.choice(by_repo[repo]) for repo in repos]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--flagged", type=Path, required=True)
    ap.add_argument("--datasets", type=Path, default=Path("datasets"))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--count-only", action="store_true", help="print the frame size, draw nothing")
    args = ap.parse_args()
    with gzip.open(args.flagged, "rt", encoding="utf-8") as fh:
        by_repo = frame((json.loads(line) for line in fh), excluded_repos(args.datasets))
    counted = sum(map(len, by_repo.values()))
    print(f"{len(by_repo)} repositories with {counted} counted flags, {MIN_REPOS} needed")
    if args.count_only:
        return
    if len(by_repo) < MIN_REPOS:
        raise SystemExit(f"sample C needs {MIN_REPOS} repositories, so nothing was drawn")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"seed": SEED, "items": draw(by_repo)}, indent=1) + "\n")


if __name__ == "__main__":
    main()
