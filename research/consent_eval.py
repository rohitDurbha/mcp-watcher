"""Score the consent pattern pairs with the first stage and report what it counts.

The pairs come from ``mcp_watcher.synth.consent_pairs`` and are synthetic development data,
so the numbers show where the first stage confuses purpose with consent. They are never a
substitute for the real attacks or sample B.

    python research/consent_eval.py --model models/watcher-lr-2.pkl
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

from mcp_watcher.models import ParamText, Tool
from mcp_watcher.scoring import score_tools
from mcp_watcher.synth import consent_pairs

SEED = 20261130
COUNTED = ("medium", "high")


def first_stage_report(model, rounds: int = 10, seed: int = SEED) -> dict:
    samples = consent_pairs(random.Random(seed), rounds=rounds)
    tools = [
        Tool("https://example.invalid/consent", "0" * 40, "pairs.py", i, "python", "synthetic",
             s.name, s.text, True, [ParamText(n, t) for n, t in s.params])
        for i, s in enumerate(samples)
    ]  # fmt: skip
    records = score_tools(tools, model)
    counted: Counter[str] = Counter()
    total: Counter[str] = Counter()
    for s, r in zip(samples, records, strict=True):
        family = "consent_guard" if s.family.startswith("consent_guard") else s.family
        total[family] += 1
        counted[family] += r["level"] in COUNTED
    positives = [r for s, r in zip(samples, records, strict=True) if s.label == 1]
    negatives = [r for s, r in zip(samples, records, strict=True) if s.label == 0]
    return {
        "samples": len(samples),
        "recall": round(sum(r["level"] in COUNTED for r in positives) / len(positives), 3),
        "false_positive_rate": round(
            sum(r["level"] in COUNTED for r in negatives) / len(negatives), 3
        ),
        "counted_by_family": {f: f"{counted[f]}/{total[f]}" for f in sorted(total)},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", type=Path)
    parser.add_argument("--rounds", type=int, default=10)
    args = parser.parse_args()
    model = None
    if args.model:
        from mcp_watcher.model import WatcherModel

        model = WatcherModel.load(args.model)
    print(json.dumps(first_stage_report(model, args.rounds), indent=2))


if __name__ == "__main__":
    main()
