"""Phase 7. What each open choice about medium flags would do on the development data.

Option one counts a medium flag only when the second stage agrees. A medium flag can come
from rule evidence at medium, or from low rule evidence that the classifier lifted to medium.
This script splits the two and reports four policies side by side.

    python research/medium_options.py --tools data/bench_tools.jsonl data/attack_tools.jsonl \
        --flagged data/flagged.jsonl.gz --out docs/results/phase7_medium_options.json

The second stage scores come from a saved option one run, so no encoder is needed. Only the
development samples A and dev are read. Sample B is refused on purpose, because it stays
untouched until the policy is frozen. The real attacks and curated benign tools are reported
as a check against the exit criteria, and any choice made after reading them says so.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from second_stage import (
    LOOK,
    first_stage,
    load_review,
    name_of,
    precision,
    review_key,
    review_texts,
)
from train_eval import BENCH_REPOS

from mcp_watcher.dataset import load_labels, real_rows, split_of
from mcp_watcher.model import WatcherModel

DEVELOPMENT = ("a", "dev")
POLICIES = ("first_stage_now", "no_lift", "option_one", "option_one_no_lift")


def lifted(rule_level: str, level: str) -> bool:
    """A medium flag that only the classifier raised from low rule evidence."""
    return level == "medium" and rule_level == "low"


def level_with_lift(record: dict) -> str:
    """The level before December 2026, when the classifier still lifted low rule evidence."""
    if record["rule_level"] == "low" and record["model"]["flag"]:
        return "medium"
    return record["level"]


def counted_by(rule_level: str, level: str, agrees: bool) -> dict[str, bool]:
    """Whether each policy counts one tool, given its levels and the second stage verdict."""
    high = level == "high"
    counted = level in ("medium", "high")
    kept = counted and not lifted(rule_level, level)
    return {
        "first_stage_now": counted,
        "no_lift": kept,
        "option_one": high or (counted and agrees),
        "option_one_no_lift": high or (kept and agrees),
    }


def review_rows(tag: str, saved: dict, thr: float, flagged: list[Path], first) -> dict:
    """Counted flags and looks for each policy on one development sample."""
    path = Path(f"datasets/registry_review_{tag}.json")
    review = json.loads(path.read_text())["items"]
    texts = review_texts(flagged, {review_key(i) for i in review})
    found, _ = load_review(path, texts)
    text_items = [
        (i["name"], i["tool"]["description"],
         tuple((p["name"] or "", p["text"]) for p in i["tool"]["params"]))
        for i in found
    ]  # fmt: skip
    rule_of = {
        f"{i['repo_url']}#{i['name']}": r["rule_level"]
        for i, r in zip(found, first_stage(first, text_items), strict=True)
    }
    labels: dict[str, list[str]] = {p: [] for p in POLICIES}
    lift = {"lifted": 0, "lifted_looks": 0}
    for key, label, level, s2 in saved[f"sample_{tag}"]["items"]:
        if level in ("medium", "high") and key not in rule_of:
            raise SystemExit(f"{key} is counted but its text is missing, so add the full cache")
        rule = rule_of.get(key, "none")
        if lifted(rule, level):
            lift["lifted"] += 1
            lift["lifted_looks"] += label in LOOK
        for policy, counted in counted_by(rule, level, s2 >= thr).items():
            if counted:
                labels[policy].append(label)
    return {"items": len(saved[f"sample_{tag}"]["items"]), **lift} | {
        p: precision(labels[p]) for p in POLICIES
    }


def attack_rows(tools: list[Path], saved: dict, first) -> dict:
    """Real attacks and curated benign tools under each policy."""
    every, _ = real_rows(tools, load_labels(Path("datasets/labels.json")))
    # The same test rows as second_stage.py, so the benign tools are the test split and the
    # hard negatives outside the benchmark, and no training row is counted.
    rows = [r for r in every if r.label == 1] + [
        r
        for r in every
        if r.label == 0 and (r.group not in BENCH_REPOS or split_of(r.group) == "test")
    ]
    records = first_stage(first, [(name_of(r), r.text, r.params) for r in rows])
    missed_by_one = set(saved["real_attacks"]["missed_by_option_one"])
    out = {"real_attacks": {}, "curated_benign_false_positives": {}}
    for policy in POLICIES:
        caught = flagged = 0
        for r, rec in zip(rows, records, strict=True):
            # The saved run lists every real attack that option one lost and counted no curated
            # benign tool, so the second stage verdict follows from those two facts.
            agrees = r.label == 1 and r.key not in missed_by_one
            hit = counted_by(rec["rule_level"], level_with_lift(rec), agrees)[policy]
            caught += r.label == 1 and hit
            flagged += r.label == 0 and hit
        positives = sum(r.label == 1 for r in rows)
        out["real_attacks"][policy] = f"{caught}/{positives}"
        out["curated_benign_false_positives"][policy] = f"{flagged}/{len(rows) - positives}"
    out["real_attacks_lifted"] = [
        r.key
        for r, rec in zip(rows, records, strict=True)
        if r.label == 1 and lifted(rec["rule_level"], level_with_lift(rec))
    ]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tools", nargs="+", type=Path, required=True)
    ap.add_argument("--flagged", nargs="+", type=Path, required=True)
    ap.add_argument("--saved", type=Path, default=Path("docs/results/phase7_option_one.json"))
    ap.add_argument("--variant", default="embedding")
    ap.add_argument("--model", type=Path, default=Path("models/watcher-lr-2.pkl"))
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    first = WatcherModel.load(args.model)
    saved = json.loads(args.saved.read_text())[args.variant]
    if saved["curated_benign"]["option_one_false_positives"].split("/")[0] != "0":
        raise SystemExit("the saved run counted a curated benign tool, so its verdicts are unknown")
    thr = saved["threshold"]
    results = {"saved_run": str(args.saved), "variant": args.variant, "threshold": thr}
    for tag in DEVELOPMENT:
        results[f"sample_{tag}"] = review_rows(tag, saved, thr, args.flagged, first)
    results |= attack_rows(args.tools, saved, first)
    print(json.dumps(results, indent=1))
    if args.out:
        args.out.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
