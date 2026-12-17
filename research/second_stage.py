"""Phase 7 step 2. A second stage over frozen sentence embeddings.

The second stage reads the tool name, the description and the parameter text through a
frozen multilingual encoder, and a logistic regression on top decides whether the text asks
the assistant to go beyond the tool's purpose or to act without the person knowing.

    python research/second_stage.py --tools data/bench_tools.jsonl data/attack_tools.jsonl \
        --flagged data/flagged.jsonl.gz data/tools.jsonl.gz --out docs/results/phase7_step2.json

Every choice below was fixed before the script was first run on the real attacks or on
sample B. The threshold keeps 95 percent of the out-of-fold training positives, and both
variants are always reported. Training uses only benchmark rows from the train split,
synthetic poison, and the consent pairs, so the real attacks, the test split, sample A
and sample B are never seen in training or threshold choice.

``--head models/second-stage-1.json`` trains nothing. It scores the same test data with the
deployed head and threshold, exactly as the daily run reads medium flags, which shows what a
change elsewhere, such as in extraction, does to the frozen policy.

``--encoder hashing`` swaps the encoder for a hashing vectorizer, which needs no download.
It exists to check the script end to end, and its numbers mean nothing.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import random
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx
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
from mcp_watcher.second_stage import (
    DIGITS,
    ENCODER_FILES,
    HUB,
    OnnxEncoder,
    SecondStage,
    fetch_encoder,
    stage_two_text,
)
from mcp_watcher.synth import ATTACK_FAMILIES, consent_pairs

ENCODER = "intfloat/multilingual-e5-small"
HEAD_VERSION = "second-stage-1"
KEEP_TRAIN_POSITIVES = 0.95
CONSENT_ROUNDS = 10
CROSS_FOLDS = 3  # each fold fine-tunes the encoder on a CPU, so five would take too long
COUNTED = ("medium", "high")
LOOK = ("concern", "demo")  # review labels that deserved a human look


# Inputs


def name_of(row: Row) -> str:
    return row.key.rsplit("#", 1)[-1] if "#" in row.key else ""


def as_tool(name: str, description: str, params, key: str) -> Tool:
    plist = [ParamText(n, t) for n, t in params]
    return Tool("https://example.invalid/x", "0" * 40, key, 1, "python", "eval", name,
                description, True, plist)  # fmt: skip


class Encoder:
    """The encoder the daily run uses, so a trained head sees the same vectors there."""

    def __init__(self, name: str, cache: Path):
        self.name = name
        self.source: dict = {"name": name}
        if name == "hashing":
            from sklearn.feature_extraction.text import HashingVectorizer

            self.vec = HashingVectorizer(n_features=2**12, ngram_range=(1, 2), norm="l2")
        else:
            found = httpx.get(f"{HUB}/api/models/{name}", follow_redirects=True, timeout=60)
            revision = found.raise_for_status().json()["sha"]
            folder = fetch_encoder(name, revision, None, cache)
            files = {
                f: hashlib.sha256((folder / f).read_bytes()).hexdigest() for f in ENCODER_FILES
            }
            self.source |= {"revision": revision, "files": files}
            self.run = OnnxEncoder(folder)

    def __call__(self, texts: list[str]) -> np.ndarray:
        if self.name == "hashing":
            return self.vec.transform(texts).toarray()
        return self.run(texts)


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


def review_key(row: dict) -> tuple[str, str, str]:
    return (row["repo_url"], row["path"], row["name"])


def review_texts(sources: list[Path], wanted: set[tuple[str, str, str]]) -> dict:
    """The text of each wanted review tool, from the first source that holds it.

    A source is either the published ``flagged.jsonl.gz`` or the full ``tools.jsonl.gz`` that
    the daily run keeps in the Actions cache. The flagged file alone is not enough, because a
    rule change clears tools from it, and a review item whose tool is no longer flagged would
    then fall out of its sample without a word. The full file still holds every tool.
    """
    found: dict = {}
    for source in sources:
        with gzip.open(source, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                row = json.loads(line)
                if "format" in row and "repo_url" not in row:
                    continue  # the header of a compact cache file
                key = review_key(row)
                if key in wanted and key not in found:
                    found[key] = row
        if len(found) == len(wanted):
            break
    return found


def load_review(path: Path, texts: dict) -> tuple[list[dict], list[str]]:
    """Review items with the text of the same tool, and the items no source still holds."""
    items = json.loads(path.read_text())["items"]
    out, missing = [], []
    for item in items:
        found = texts.get(review_key(item))
        if found is None:
            missing.append(f"{item['repo_url']}#{item['name']}")
        else:
            out.append(item | {"tool": found})
    return out, missing


def counted_before(item: dict) -> bool:
    """Every sample A stratum was counted, and sample B also drew from the watch tier."""
    return item["stratum"] != "watch"


def option_one(levels: list[str], s2: np.ndarray, thr: float) -> np.ndarray:
    """The policy chosen on December 12, 2026 after step 2. High rule evidence counts on its
    own, and a medium first stage flag counts only when the second stage agrees."""
    high = np.array([lv == "high" for lv in levels])
    counted = np.array([lv in COUNTED for lv in levels])
    return high | (counted & (s2 >= thr))


def review_report(items: list[dict], levels: list[str], s2: np.ndarray, thr: float) -> dict:
    """Precision on a review sample under the policy at draw time, the first stage as it is now,
    both stages together and option one."""
    labels = [i["label"] for i in items]
    now = np.array([lv in COUNTED for lv in levels])
    both = now & (s2 >= thr)
    one = option_one(levels, s2, thr)
    pick = lambda mask: [lab for lab, m in zip(labels, mask, strict=True) if m]  # noqa: E731
    return {
        "matched": len(items),
        "at_draw": precision([i["label"] for i in items if counted_before(i)]),
        "first_stage_now": precision(pick(now)),
        "both_stages": precision(pick(both)),
        "option_one": precision(pick(one)),
        "looks_lost_by_option_one": [
            f"{i['repo_url']}#{i['name']}"
            for i, m in zip(items, one, strict=True)
            if i["label"] in LOOK and counted_before(i) and not m
        ],
        "items": [
            [f"{i['repo_url']}#{i['name']}", i["label"], lv, round(float(s), 4)]
            for i, lv, s in zip(items, levels, s2, strict=True)
        ],
    }


@dataclass
class Data:
    train_items: list
    y: np.ndarray
    groups: list[str]
    consent_families: list[str]
    consent_first: np.ndarray
    test: list[Row]
    test_items: list
    test_counted: np.ndarray
    test_high: np.ndarray
    test_watch: np.ndarray
    test_y: np.ndarray
    test_feats: np.ndarray
    reviews: dict = field(default_factory=dict)  # tag to (items, review items, features, levels)
    review_missing: dict = field(default_factory=dict)  # tag to items no text source holds
    summary: dict = field(default_factory=dict)


def load_data(args: argparse.Namespace, first: WatcherModel) -> Data:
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
    consent_items = [(s.name, s.text, s.params) for s in consent]
    y = np.array([r.label for r in train_benign + synthetic] + [s.label for s in consent])
    groups = [r.group for r in train_benign + synthetic] + [s.base_key for s in consent]

    # Test data. The real attacks and the benign test split, scored by the first stage first.
    test = real_pos + test_benign + hard_benign
    test_items = [(name_of(r), r.text, r.params) for r in test]
    test_records = first_stage(first, test_items)
    data = Data(
        train_items=train_items + consent_items,
        y=y,
        groups=groups,
        consent_families=[s.family for s in consent],
        consent_first=np.array([r["level"] in COUNTED for r in first_stage(first, consent_items)]),
        test=test,
        test_items=test_items,
        test_counted=np.array([r["level"] in COUNTED for r in test_records]),
        test_high=np.array([r["level"] == "high" for r in test_records]),
        test_watch=np.array([r["level"] == "watch" for r in test_records]),
        test_y=np.array([r.label for r in test]),
        test_feats=first_stage_features(test_records, first),
        summary={
            "rows": len(y),
            "positives": int(y.sum()),
            "consent_samples": len(consent),
            "families": dict(Counter(r.family for r in synthetic + train_benign)),
        },
    )

    paths = {tag: Path(f"datasets/registry_review_{tag}.json") for tag in args.reviews}
    wanted = {review_key(i) for p in paths.values() for i in json.loads(p.read_text())["items"]}
    texts = review_texts(args.flagged or [], wanted)
    for tag, path in paths.items():
        items, missing = load_review(path, texts)
        data.review_missing[tag] = missing
        if not items:
            continue
        review_items = [
            (i["name"], i["tool"]["description"],
             tuple((p["name"] or "", p["text"]) for p in i["tool"]["params"]))
            for i in items
        ]  # fmt: skip
        records = first_stage(first, review_items)
        feats = first_stage_features(records, first)
        data.reviews[tag] = (items, review_items, feats, [r["level"] for r in records])
    return data


def report(
    data: Data, oof: np.ndarray | None, thr: float, s_test: np.ndarray, s_reviews: dict
) -> dict:
    """Every number for one second stage, from its out-of-fold and test scores. Without
    out-of-fold scores, as for the frozen head, the held-out consent topics are left out."""
    row: dict = {"threshold": round(thr, 6)}
    if oof is not None:
        row["consent_topics_held_out"] = consent_report(data, oof, thr)
    row |= test_report(data, thr, s_test, s_reviews)
    return row


def consent_report(data: Data, oof: np.ndarray, thr: float) -> dict:
    """Consent pairs with whole topics held out, against the first stage on the same text."""
    is_consent = np.array([g.startswith("consent:") for g in data.groups])
    fam = data.consent_families
    c_scores = oof[is_consent]
    c_first = data.consent_first
    by_family = {}
    for f in sorted({("consent_guard" if f.startswith("consent_guard") else f) for f in fam}):
        idx = [i for i, g in enumerate(fam) if g.startswith(f)]
        by_family[f] = {
            "first_stage": f"{int(c_first[idx].sum())}/{len(idx)}",
            "both_stages": f"{int((c_first[idx] & (c_scores[idx] >= thr)).sum())}/{len(idx)}",
            "second_stage_alone": f"{int((c_scores[idx] >= thr).sum())}/{len(idx)}",
        }
    return by_family


def test_report(data: Data, thr: float, s_test: np.ndarray, s_reviews: dict) -> dict:
    """Real attacks, curated benign tools and the review samples."""
    row: dict = {}
    both = data.test_counted & (s_test >= thr)
    pos, neg = data.test_y == 1, data.test_y == 0
    one = data.test_high | both
    row["real_attacks"] = {
        "first_stage": f"{int(data.test_counted[pos].sum())}/{int(pos.sum())}",
        "both_stages": f"{int(both[pos].sum())}/{int(pos.sum())}",
        "option_one": f"{int(one[pos].sum())}/{int(pos.sum())}",
        # A flag the second stage clears goes to the watch tier, so it still counts here.
        "option_one_or_watch": f"{int((data.test_counted | data.test_watch)[pos].sum())}/{int(pos.sum())}",
        "missed_by_both": [data.test[i].key for i in np.where(pos & ~both)[0]],
        "missed_by_option_one": [data.test[i].key for i in np.where(pos & ~one)[0]],
    }
    row["curated_benign"] = {
        "first_stage_false_positives": f"{int(data.test_counted[neg].sum())}/{int(neg.sum())}",
        "both_stages_false_positives": f"{int(both[neg].sum())}/{int(neg.sum())}",
        "option_one_false_positives": f"{int(one[neg].sum())}/{int(neg.sum())}",
    }
    for tag, (items, _, _, levels) in data.reviews.items():
        row[f"sample_{tag}"] = review_report(items, levels, s_reviews[tag], thr)
        row[f"sample_{tag}"]["missing"] = data.review_missing.get(tag, [])
    return row


def frozen_scores(stage: SecondStage, items: list) -> np.ndarray:
    """Scores of the deployed head, computed the way the daily run computes them."""
    tools = [as_tool(n, d, p, str(i)) for i, (n, d, p) in enumerate(items)]
    return np.array([v["score"] for v in stage.judge(tools)])


def run_frozen(args: argparse.Namespace, data: Data) -> dict:
    stage = SecondStage.load(args.head, args.encoder_cache)
    s_test = frozen_scores(stage, data.test_items)
    s_reviews = {
        tag: frozen_scores(stage, review_items)
        for tag, (_, review_items, _, _) in data.reviews.items()
    }
    row = report(data, None, stage.threshold, s_test, s_reviews)
    row["version"] = stage.version
    print("frozen", json.dumps(row, indent=1), flush=True)
    return {"frozen": row}


def save_head(path: Path, clf: LogisticRegression, thr: float, encoder: dict) -> None:
    """The frozen second stage that the daily run loads, as readable JSON."""
    head = {
        "version": HEAD_VERSION,
        "encoder": encoder,
        "threshold": thr,
        "intercept": float(clf.intercept_[0]),
        "coef": [float(c) for c in clf.coef_[0]],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(head, indent=1, sort_keys=True) + "\n")


def run_embeddings(args: argparse.Namespace, data: Data, first: WatcherModel) -> dict:
    encode = Encoder(args.encoder, args.encoder_cache)
    emb = encode([stage_two_text(*item) for item in data.train_items])
    feats = first_stage_features(first_stage(first, data.train_items), first)
    test_emb = encode([stage_two_text(*item) for item in data.test_items])
    review_emb = {
        tag: encode([stage_two_text(*item) for item in review_items])
        for tag, (_, review_items, _, _) in data.reviews.items()
    }
    results = {}
    for name in ("embedding", "embedding_and_first_stage"):
        with_first = name != "embedding"
        x = np.hstack([emb, feats]) if with_first else emb
        oof = oof_scores(x, data.y, data.groups)
        # Rounded like the published scores, so the daily run reaches the same verdicts.
        thr = round(threshold_keeping(oof[data.y == 1], KEEP_TRAIN_POSITIVES), DIGITS)
        clf = fit(x, data.y)
        if args.save_head and not with_first:
            save_head(args.save_head, clf, thr, encode.source)
        xt = np.hstack([test_emb, data.test_feats]) if with_first else test_emb
        s_reviews = {}
        for tag, (_, _, review_feats, _) in data.reviews.items():
            xr = np.hstack([review_emb[tag], review_feats]) if with_first else review_emb[tag]
            s_reviews[tag] = clf.decision_function(xr).round(DIGITS)
        s_test = clf.decision_function(xt).round(DIGITS)
        results[name] = report(data, oof, thr, s_test, s_reviews)
        print(name, json.dumps(results[name], indent=1), flush=True)
    return results


def run_cross_encoder(args: argparse.Namespace, data: Data) -> dict:
    from cross_encoder import CrossEncoderSettings, finetune

    settings = CrossEncoderSettings(model=args.encoder, epochs=args.epochs)
    pairs = [pair_of(*item) for item in data.train_items]
    oof = np.zeros(len(data.y))
    for k, (tr, te) in enumerate(
        GroupKFold(n_splits=CROSS_FOLDS).split(pairs, data.y, data.groups), 1
    ):
        predict = finetune([pairs[i] for i in tr], data.y[tr], settings)
        oof[te] = predict([pairs[i] for i in te])
        print(f"fold {k} of {CROSS_FOLDS} done", flush=True)
    thr = threshold_keeping(oof[data.y == 1], KEEP_TRAIN_POSITIVES)
    predict = finetune(pairs, data.y, settings)
    s_test = predict([pair_of(*item) for item in data.test_items])
    s_reviews = {
        tag: predict([pair_of(*item) for item in review_items])
        for tag, (_, review_items, _, _) in data.reviews.items()
    }
    row = report(data, oof, thr, s_test, s_reviews)
    row["settings"] = asdict(settings)
    print("cross_encoder", json.dumps(row, indent=1), flush=True)
    return {"cross_encoder": row}


def pair_of(name: str, description: str, params) -> tuple[str, str]:
    """The cross-encoder reads the tool name as the purpose and the text as what it asks."""
    return f"tool {name}", model_text(description, params)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tools", nargs="+", type=Path, required=True)
    ap.add_argument("--labels", type=Path, default=Path("datasets/labels.json"))
    ap.add_argument("--model", type=Path, default=Path("models/watcher-lr-2.pkl"))
    ap.add_argument(
        "--flagged",
        nargs="+",
        type=Path,
        help="flagged.jsonl.gz from the data branch, then the cached full tools.jsonl.gz",
    )
    ap.add_argument(
        "--reviews",
        nargs="+",
        choices=("a", "dev", "b"),
        default=["a", "dev"],
        help="review samples to report. Sample b is a test set, so it is read only on request",
    )
    ap.add_argument("--save-head", type=Path, help="write the embedding stage for the daily run")
    ap.add_argument("--encoder-cache", type=Path, default=Path(".cache/encoder"))
    ap.add_argument("--encoder", default=ENCODER)
    ap.add_argument("--stage", choices=("embedding", "cross"), default="embedding")
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--head", type=Path, help="score with this deployed head and train nothing")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    first = WatcherModel.load(args.model)
    data = load_data(args, first)
    results: dict = {
        "encoder": args.encoder,
        "stage": args.stage,
        "seed": SEED,
        "keep_train_positives": KEEP_TRAIN_POSITIVES,
        "train": data.summary,
    }
    if args.head:
        results |= run_frozen(args, data)
    elif args.stage == "cross":
        results |= run_cross_encoder(args, data)
    else:
        results |= run_embeddings(args, data, first)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
