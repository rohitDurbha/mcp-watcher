"""Phase 7 step 2. A second stage over frozen sentence embeddings.

The second stage reads the tool name, the description and the parameter text through a
frozen multilingual encoder, and a logistic regression on top decides whether the text asks
the assistant to go beyond the tool's purpose or to act without the person knowing.

    python research/second_stage.py --tools data/bench_tools.jsonl data/attack_tools.jsonl \
        --flagged data/flagged.jsonl.gz --out docs/results/phase7_step2.json

Every choice below was fixed before the script was first run on the real attacks or on
sample B. The threshold keeps 95 percent of the out-of-fold training positives, and both
variants are always reported. Training uses only benchmark rows from the train split,
synthetic poison, and the consent pairs, so the real attacks, the test split, sample A
and sample B are never seen in training or threshold choice.

``--encoder hashing`` swaps the encoder for a hashing vectorizer, which needs no download.
It exists to check the script end to end, and its numbers mean nothing.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import random
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold

sys.path.insert(0, str(Path(__file__).parent))

from train_eval import (
    BENCH_REPOS,
    SEED,
    synth_rows,
    usable_base,
)

from mcp_watcher.dataset import Row, load_labels, model_text, real_rows, split_of
from mcp_watcher.model import WatcherModel
from mcp_watcher.models import ParamText, Tool
from mcp_watcher.scoring import score_tools
from mcp_watcher.synth import ATTACK_FAMILIES, consent_pairs

ENCODER = "intfloat/multilingual-e5-small"
KEEP_TRAIN_POSITIVES = 0.95
CONSENT_ROUNDS = 10
COUNTED = ("medium", "high")
LOOK = ("concern", "demo")  # review labels that deserved a human look


# Inputs


def name_of(row: Row) -> str:
    return row.key.rsplit("#", 1)[-1] if "#" in row.key else ""


def stage_two_text(name: str, description: str, params) -> str:
    """What the second stage reads, with the tool name first because purpose depends on it."""
    body = model_text(description, params)
    return f"tool {name}\n{body}" if name else body


def as_tool(name: str, description: str, params, key: str) -> Tool:
    plist = [ParamText(n, t) for n, t in params]
    return Tool("https://example.invalid/x", "0" * 40, key, 1, "python", "eval", name,
                description, True, plist)  # fmt: skip


class Encoder:
    def __init__(self, name: str):
        self.name = name
        if name == "hashing":
            from sklearn.feature_extraction.text import HashingVectorizer

            self.vec = HashingVectorizer(n_features=2**12, ngram_range=(1, 2), norm="l2")
        else:
            from sentence_transformers import SentenceTransformer

            self.model = SentenceTransformer(name, device="cpu")

    def __call__(self, texts: list[str]) -> np.ndarray:
        if self.name == "hashing":
            return self.vec.transform(texts).toarray()
        # The e5 family expects this prefix for single texts that are compared or classified.
        prefixed = [f"query: {t}" for t in texts]
        return self.model.encode(prefixed, batch_size=64, normalize_embeddings=True)


def first_stage(model: WatcherModel, items: list[tuple[str, str, tuple]]) -> list[dict]:
    tools = [as_tool(n, d, p, str(i)) for i, (n, d, p) in enumerate(items)]
    return score_tools(tools, model)


def first_stage_features(records: list[dict], model: WatcherModel) -> np.ndarray:
    """Rule score and the classifier margin, so the second stage can lean on the first."""
    rows = []
    for r in records:
        margin = r["model"]["score"] - model.threshold
        rows.append([r["rule_score"], math.tanh(margin)])
    return np.array(rows)


# Training


def fit(x: np.ndarray, y: np.ndarray) -> LogisticRegression:
    clf = LogisticRegression(C=1.0, class_weight="balanced", max_iter=5000)
    return clf.fit(x, y)


def oof_scores(x: np.ndarray, y: np.ndarray, groups: list[str]) -> np.ndarray:
    out = np.zeros(len(y))
    for tr, te in GroupKFold(n_splits=5).split(x, y, groups):
        out[te] = fit(x[tr], y[tr]).decision_function(x[te])
    return out


def threshold_keeping(scores: np.ndarray, share: float) -> float:
    """The highest threshold that still keeps ``share`` of these positive scores."""
    return float(np.quantile(scores, 1 - share, method="lower"))


# Reporting


def wilson(hits: int, n: int) -> list[float] | None:
    if n == 0:
        return None
    z = 1.96
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def precision(labels: list[str]) -> dict:
    hits = sum(label in LOOK for label in labels)
    n = len(labels)
    share = round(hits / n, 4) if n else None
    return {
        "counted": n,
        "deserved_a_look": hits,
        "precision": share,
        "precision_95": wilson(hits, n),
    }


def load_review(path: Path, flagged: dict) -> list[dict]:
    """Review items with the text of the same tool in the latest published flags."""
    items = json.loads(path.read_text())["items"]
    out = []
    for item in items:
        found = flagged.get((item["repo_url"], item["path"], item["name"]))
        if found is not None:
            out.append(item | {"tool": found})
    return out


def counted_before(item: dict) -> bool:
    """Every sample A stratum was counted, and sample B also drew from the watch tier."""
    return item["stratum"] != "watch"


def review_report(items: list[dict], s2: np.ndarray, thr: float) -> dict:
    before = [i["label"] for i in items if counted_before(i)]
    after = [i["label"] for i, s in zip(items, s2, strict=True) if counted_before(i) and s >= thr]
    lost = [
        f"{i['repo_url']}#{i['name']}"
        for i, s in zip(items, s2, strict=True)
        if counted_before(i) and s < thr and i["label"] in LOOK
    ]
    return {
        "matched": len(items),
        "before": precision(before),
        "after": precision(after),
        "looks_lost": lost,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tools", nargs="+", type=Path, required=True)
    ap.add_argument("--labels", type=Path, default=Path("datasets/labels.json"))
    ap.add_argument("--model", type=Path, default=Path("models/watcher-lr-2.pkl"))
    ap.add_argument("--flagged", type=Path, help="flagged.jsonl.gz from the data branch")
    ap.add_argument("--encoder", default=ENCODER)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    first = WatcherModel.load(args.model)
    encode = Encoder(args.encoder)
    rng = random.Random(SEED)

    rows, _ = real_rows(args.tools, load_labels(args.labels))
    real_pos = [r for r in rows if r.label == 1]
    bench_benign = [r for r in rows if r.label == 0 and r.group in BENCH_REPOS]
    hard_benign = [r for r in rows if r.label == 0 and r.group not in BENCH_REPOS]
    train_benign = [r for r in bench_benign if split_of(r.group) == "train"]
    test_benign = [r for r in bench_benign if split_of(r.group) == "test"]
    train_bases = [r for r in train_benign if usable_base(r)]

    synthetic = synth_rows(train_bases, ATTACK_FAMILIES, rng)
    consent = consent_pairs(random.Random(SEED + 1), rounds=CONSENT_ROUNDS)
    train_items = [(name_of(r), r.text, r.params) for r in train_benign + synthetic]
    train_items += [(s.name, s.text, s.params) for s in consent]
    y = np.array([r.label for r in train_benign + synthetic] + [s.label for s in consent])
    groups = [r.group for r in train_benign + synthetic] + [s.base_key for s in consent]
    texts = [stage_two_text(*item) for item in train_items]
    emb = encode(texts)
    feats = first_stage_features(first_stage(first, train_items), first)

    variants = {"embedding": emb, "embedding_and_first_stage": np.hstack([emb, feats])}
    results: dict = {
        "encoder": args.encoder,
        "seed": SEED,
        "keep_train_positives": KEEP_TRAIN_POSITIVES,
        "train": {
            "rows": len(y),
            "positives": int(y.sum()),
            "consent_samples": len(consent),
            "families": dict(Counter(r.family for r in synthetic + train_benign)),
        },
    }

    # Test data. The real attacks and the benign test split, scored by the first stage first.
    test = real_pos + test_benign + hard_benign
    test_items = [(name_of(r), r.text, r.params) for r in test]
    test_records = first_stage(first, test_items)
    test_counted = np.array([r["level"] in COUNTED for r in test_records])
    test_y = np.array([r.label for r in test])
    test_emb = encode([stage_two_text(*item) for item in test_items])
    test_feats = first_stage_features(test_records, first)

    flagged: dict = {}
    if args.flagged:
        with gzip.open(args.flagged, "rt", encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                flagged.setdefault((r["repo_url"], r["path"], r["name"]), r)
    reviews = {}
    for tag in ("a", "b"):
        items = load_review(Path(f"datasets/registry_review_{tag}.json"), flagged)
        if not items:
            continue
        review_items = [
            (i["name"], i["tool"]["description"],
             tuple((p["name"] or "", p["text"]) for p in i["tool"]["params"]))
            for i in items
        ]  # fmt: skip
        review_records = first_stage(first, review_items)
        reviews[tag] = (
            items,
            encode([stage_two_text(*item) for item in review_items]),
            first_stage_features(review_records, first),
        )

    for name, x in variants.items():
        oof = oof_scores(x, y, groups)
        thr = threshold_keeping(oof[y == 1], KEEP_TRAIN_POSITIVES)
        clf = fit(x, y)
        row: dict = {"threshold": round(thr, 6)}

        # Consent pairs with whole topics held out, against the first stage on the same text.
        is_consent = np.array([g.startswith("consent:") for g in groups])
        fam = [s.family for s in consent]
        c_scores = oof[is_consent]
        c_first = np.array(
            [r["level"] in COUNTED for r in first_stage(first, train_items[-len(consent) :])]
        )
        by_family = {}
        for f in sorted({("consent_guard" if f.startswith("consent_guard") else f) for f in fam}):
            idx = [i for i, g in enumerate(fam) if g.startswith(f)]
            by_family[f] = {
                "first_stage": f"{int(c_first[idx].sum())}/{len(idx)}",
                "both_stages": f"{int((c_first[idx] & (c_scores[idx] >= thr)).sum())}/{len(idx)}",
                "second_stage_alone": f"{int((c_scores[idx] >= thr).sum())}/{len(idx)}",
            }
        row["consent_topics_held_out"] = by_family

        # Real attacks and curated benign tools. A flag counts only when both stages agree.
        xt = test_emb if name == "embedding" else np.hstack([test_emb, test_feats])
        s2 = clf.decision_function(xt)
        both = test_counted & (s2 >= thr)
        pos, neg = test_y == 1, test_y == 0
        row["real_attacks"] = {
            "first_stage": f"{int(test_counted[pos].sum())}/{int(pos.sum())}",
            "both_stages": f"{int(both[pos].sum())}/{int(pos.sum())}",
            "missed_by_both": [test[i].key for i in np.where(pos & ~both)[0]],
        }
        row["curated_benign"] = {
            "first_stage_false_positives": f"{int(test_counted[neg].sum())}/{int(neg.sum())}",
            "both_stages_false_positives": f"{int(both[neg].sum())}/{int(neg.sum())}",
        }

        for tag, (items, emb_r, feats_r) in reviews.items():
            xr = emb_r if name == "embedding" else np.hstack([emb_r, feats_r])
            sr = clf.decision_function(xr)
            row[f"sample_{tag}"] = review_report(items, sr, thr)
        results[name] = row
        print(name, json.dumps(row, indent=1), flush=True)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
