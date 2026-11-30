"""Replay a daily run offline against a saved snapshot and report its time and memory.

Every repository is treated as unchanged at the commit the snapshot recorded, so nothing
is cloned and the run exercises loading the previous output, scoring and writing. This
is the shape of a quiet day on the live registry, and it is how the cache layout change
of December 2026 was measured on real data.

    python research/replay_snapshot.py --previous out --out replay --model models/watcher-lr-2.pkl
"""

from __future__ import annotations

import argparse
import gzip
import json
import resource
import sys
import time
from pathlib import Path

from mcp_watcher.fetch import FetchError
from mcp_watcher.models import Server
from mcp_watcher.pipeline import Sources, run_pipeline


def load_servers(path: Path) -> list[Server]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    return [Server(**{**r, "package_types": tuple(r.get("package_types") or ())}) for r in rows]


def recorded_heads(state: dict) -> dict[str, str]:
    heads: dict[str, str] = {}
    for job in state["jobs"].values():
        if job.get("repo_url") and job.get("commit"):
            heads.setdefault(job["repo_url"], job["commit"])
    return heads


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--now", default="2026-12-01T00:00:00Z")
    args = parser.parse_args(argv)

    servers = load_servers(args.previous / "servers.jsonl.gz")
    heads = recorded_heads(json.loads((args.previous / "state.json").read_text()))

    def remote_head(url: str) -> str:
        if url not in heads:
            raise FetchError("no commit recorded in the snapshot")
        return heads[url]

    def clone(url: str, cache: Path) -> tuple[Path, str]:
        raise FetchError("replay never clones")

    model = None
    if args.model:
        from mcp_watcher.model import WatcherModel

        model = WatcherModel.load(args.model)
    started = time.monotonic()
    summary = run_pipeline(
        servers,
        previous=args.previous,
        out=args.out,
        cache=args.out / ".cache",
        now=args.now,
        model=model,
        sources=Sources(remote_head=remote_head, clone=clone),
        workers=4,
    )
    report = {
        "seconds": round(time.monotonic() - started, 1),
        "peak_rss_gb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2),
        "servers": len(servers),
        "tools": summary["tools"],
        "tools_unique": summary["tools_unique"],
        "jobs_reused": summary["jobs_reused"],
        "cache_mb": {
            name: round((args.out / name).stat().st_size / 2**20, 1)
            for name in ("tools.jsonl.gz", "findings.jsonl.gz")
        },
    }
    print(json.dumps(report, indent=2), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
