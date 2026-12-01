"""Fine-tune a small encoder as a cross-encoder for the Phase 7 second stage.

The model reads the tool name and the tool text as one pair and gives a single score. It runs
on a CPU with plain PyTorch and transformers, which only the Phase 7 workflow installs.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class CrossEncoderSettings:
    model: str
    epochs: int = 2
    learning_rate: float = 3e-5
    batch_size: int = 16
    max_length: int = 192
    warmup_share: float = 0.1
    seed: int = 20261201


def finetune(
    pairs: Sequence[tuple[str, str]], labels: np.ndarray, settings: CrossEncoderSettings
) -> Callable[[Sequence[tuple[str, str]]], np.ndarray]:
    """Train on (purpose, text) pairs and return a function that scores new pairs."""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    torch.manual_seed(settings.seed)
    rng = np.random.default_rng(settings.seed)
    tokenizer = AutoTokenizer.from_pretrained(settings.model)
    model = AutoModelForSequenceClassification.from_pretrained(settings.model, num_labels=1)

    def batch(chunk: Sequence[tuple[str, str]]):
        return tokenizer(
            [a for a, _ in chunk],
            [b for _, b in chunk],
            truncation="only_second",
            max_length=settings.max_length,
            padding=True,
            return_tensors="pt",
        )

    y = np.asarray(labels, dtype=np.float32)
    positives = max(float(y.sum()), 1.0)
    weight = torch.tensor((len(y) - positives) / positives)  # balance the two classes
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=weight)
    optimizer = torch.optim.AdamW(model.parameters(), lr=settings.learning_rate, weight_decay=0.01)
    steps = settings.epochs * math.ceil(len(pairs) / settings.batch_size)
    warmup = max(1, int(steps * settings.warmup_share))

    def rate(step: int) -> float:
        if step < warmup:
            return (step + 1) / warmup
        return max(0.0, (steps - step) / max(1, steps - warmup))

    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, rate)
    model.train()
    for _ in range(settings.epochs):
        order = rng.permutation(len(pairs))
        for begin in range(0, len(order), settings.batch_size):
            idx = order[begin : begin + settings.batch_size]
            inputs = batch([pairs[i] for i in idx])
            logits = model(**inputs).logits.squeeze(-1)
            loss = loss_fn(logits, torch.from_numpy(y[idx]))
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()
            optimizer.zero_grad()
    model.eval()

    def predict(new_pairs: Sequence[tuple[str, str]]) -> np.ndarray:
        out = []
        with torch.no_grad():
            for begin in range(0, len(new_pairs), 64):
                inputs = batch(new_pairs[begin : begin + 64])
                out.append(model(**inputs).logits.squeeze(-1).numpy())
        return np.concatenate(out) if out else np.zeros(0)

    return predict
