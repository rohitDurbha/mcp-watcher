"""Compare a full shallow clone with the sparse partial clone on real repositories.

For each repository the script clones it both ways, extracts tools from each checkout and
checks that the two extractions are identical. It prints one JSON line per repository and a
total at the end, so the time saved can be measured before the daily run uses the change.

    python research/clone_bench.py --repos repos.txt --cache /tmp/bench --out bench.jsonl
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path

from mcp_watcher.extract import CHECKOUT_PATTERNS, extract_repo
from mcp_watcher.fetch import FetchError, clone


def _size_mb(path: Path) -> float:
    out = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True, check=False)
    return round(int(out.stdout.split()[0]) / 1024, 1) if out.stdout else 0.0


def measure(url: str, cache: Path, patterns: tuple[str, ...] | None) -> dict:
    started = time.monotonic()
    try:
        path, commit = clone(url, cache, patterns=patterns)
    except FetchError as exc:
        return {"error": str(exc)[:200], "clone_s": round(time.monotonic() - started, 1)}
    cloned = time.monotonic()
    size = _size_mb(path)
    try:
        ex = extract_repo(path, repo_url=url, commit=commit)
        tools = json.dumps([asdict(t) for t in ex.tools], sort_keys=True)
        files = ex.files_scanned
    finally:
        shutil.rmtree(path, ignore_errors=True)
    return {
        "commit": commit,
        "clone_s": round(cloned - started, 1),
        "extract_s": round(time.monotonic() - cloned, 1),
        "mb": size,
        "files": files,
        "tools": tools,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repos", type=Path, required=True, help="one repository URL per line")
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    urls = [u.strip() for u in args.repos.read_text().splitlines() if u.strip()]
    args.cache.mkdir(parents=True, exist_ok=True)
    totals = {"repos": 0, "same": 0, "differ": 0, "failed": 0}
    sums = {"full_s": 0.0, "sparse_s": 0.0, "full_mb": 0.0, "sparse_mb": 0.0}
    with args.out.open("w") as out:
        for url in urls:
            full = measure(url, args.cache, None)
            sparse = measure(url, args.cache, CHECKOUT_PATTERNS)
            row = {"repo": url}
            if "error" in full or "error" in sparse:
                totals["failed"] += 1
                row |= {"full": full, "sparse": sparse}
            else:
                same = full["commit"] == sparse["commit"] and full["tools"] == sparse["tools"]
                totals["same" if same else "differ"] += 1
                sums["full_s"] += full["clone_s"] + full["extract_s"]
                sums["sparse_s"] += sparse["clone_s"] + sparse["extract_s"]
                sums["full_mb"] += full["mb"]
                sums["sparse_mb"] += sparse["mb"]
                for side, result in (("full", full), ("sparse", sparse)):
                    row[side] = {k: v for k, v in result.items() if k != "tools"}
                row["same_tools"] = same
                row["tool_count"] = len(json.loads(full["tools"]))
            totals["repos"] += 1
            out.write(json.dumps(row) + "\n")
            out.flush()
    print(json.dumps(totals | {k: round(v, 1) for k, v in sums.items()}))
    return 0 if totals["differ"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
