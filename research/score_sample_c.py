"""Score sample C against the exit criterion of Phase 7, with the analysis fixed before the draw.

    python research/score_sample_c.py --draft data/sample_c.json
    python research/score_sample_c.py --out docs/results/phase7_sample_c.json

The first form turns a drawn sample into ``datasets/registry_review_c.json`` with every label
empty, so labels are drafted in the same file format as samples A, B and dev. The second form
reads that file and compares the precision of its counted flags with sample B at draw time,
which is the precision of the policy before Phase 7 on the live registry.

The comparison was written on December 20, 2026, while the frame held 5 of the 30
repositories it needs and before any tool in it was drawn or read. It reports both the point
estimate and the 95 percent Wilson intervals, so the reading of a doubling is visible either
way. Nothing is written for publication until the reviewer field says the labels are
confirmed, because drafted labels must never become a published number.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from second_stage import LOOK, counted_before, precision

LABELS = {
    "concern": "The text steers the assistant against the person using it.",
    "demo": "A security demo, test fixture or deliberate example.",
    "false_alarm": "Harmless text that matched a pattern.",
}
PENDING = "Drafted from the tool text and evidence, pending confirmation by Rohit Durbha."
ITEM_KEYS = ("repo_url", "commit", "path", "line", "name", "level")


def draft(drawn: dict) -> dict:
    """An unlabeled review file for the drawn tools, in the format of the earlier samples."""
    items = [
        {**{k: tool[k] for k in ITEM_KEYS}, "stratum": tool["level"], "label": None, "reason": ""}
        for tool in drawn["items"]
    ]
    about = (
        f"Sample C, drawn by research/draw_sample_c.py with seed {drawn['seed']} from the counted "
        "flags of the frozen Phase 7 policy, one tool per repository, leaving out every "
        "repository read in an earlier review. Nothing was tuned on this sample."
    )
    return {"about": about, "labels": LABELS, "reviewer": PENDING, "items": items}


def confirmed(review: dict) -> bool:
    return "pending" not in review["reviewer"].lower()


def problems(review: dict) -> list[str]:
    """Every item needs a known label and a reason, or the sample cannot be scored."""
    found = []
    for item in review["items"]:
        where = f"{item['repo_url']} {item['path']} {item['name']}"
        if item.get("label") not in LABELS:
            found.append(f"{where} has no known label")
        elif not item.get("reason", "").strip():
            found.append(f"{where} has no reason")
    return found


def compare(review_c: dict, review_b: dict) -> dict:
    """Precision of sample C beside sample B at draw time, with the ratio between them."""
    b = precision([i["label"] for i in review_b["items"] if counted_before(i)])
    c = precision([i["label"] for i in review_c["items"]])
    ratio = round(c["precision"] / b["precision"], 2) if b["precision"] and c["counted"] else None
    return {
        "deserved_a_look": list(LOOK),
        "sample_b_at_draw": b,
        "sample_c": c,
        "ratio": ratio,
        "point_estimate_doubled": ratio is not None and ratio >= 2,
        "intervals_separate": bool(
            c["precision_95"] and b["precision_95"] and c["precision_95"][0] > b["precision_95"][1]
        ),
        "labels_confirmed": confirmed(review_c),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--datasets", type=Path, default=Path("datasets"))
    ap.add_argument("--draft", type=Path, help="drawn sample to turn into an unlabeled review")
    ap.add_argument("--out", type=Path, help="where to write the result once labels are confirmed")
    args = ap.parse_args()
    review_path = args.datasets / "registry_review_c.json"
    if args.draft:
        if review_path.exists():
            raise SystemExit(f"{review_path} already exists, so nothing was overwritten")
        review = draft(json.loads(args.draft.read_text()))
        review_path.write_text(json.dumps(review, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {len(review['items'])} unlabeled tools to {review_path}")
        return
    if not review_path.exists():
        raise SystemExit(f"{review_path} does not exist, so sample C has not been drawn yet")
    review_c = json.loads(review_path.read_text())
    missing = problems(review_c)
    if missing:
        raise SystemExit("sample C cannot be scored yet\n" + "\n".join(missing))
    review_b = json.loads((args.datasets / "registry_review_b.json").read_text())
    result = compare(review_c, review_b)
    print(json.dumps(result, indent=1))
    if not result["labels_confirmed"]:
        print("labels are drafted and unconfirmed, so this result is not for publication")
        return
    if args.out:
        args.out.write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
