"""The second stage, which reads each medium flag in context before it counts.

A frozen multilingual sentence encoder turns the tool name, description and parameter text
into one vector, and a logistic regression on that vector decides whether the text asks the
assistant to go beyond what the tool is for. High flags count on rule evidence alone and
never reach this stage. A medium flag that the stage clears moves to the watch tier, where
it stays visible with the same evidence.

The regression is a small JSON file in ``models/`` that also pins the encoder files by hash.
The encoder itself is downloaded once and cached. When it cannot be loaded every medium flag
simply stays counted, so a download problem can never hide a flag or stop the daily run.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import Tool

HUB = "https://huggingface.co"
ENCODER_FILES = ("onnx/model.onnx", "tokenizer.json")
MAX_TOKENS = 512  # the longest input the e5 encoders accept
DIGITS = 4  # scores are compared as published, so the number shown always explains the verdict


class EncoderUnavailable(RuntimeError):
    """The encoder files or the libraries that run them could not be loaded."""


def stage_two_text(name: str, description: str, params: Iterable[tuple[str, str]]) -> str:
    """What the second stage reads, with the tool name first because purpose depends on it."""
    from .dataset import model_text

    body = model_text(description, list(params))
    return f"tool {name}\n{body}" if name else body


def mean_pool(hidden: Any, mask: Any) -> Any:
    """Unit length average of the token vectors, leaving padding out."""
    import numpy as np

    weights = np.asarray(mask, dtype=np.float64)[..., None]
    summed = (np.asarray(hidden, dtype=np.float64) * weights).sum(axis=1)
    mean = summed / np.maximum(weights.sum(axis=1), 1e-9)
    return mean / np.maximum(np.linalg.norm(mean, axis=1, keepdims=True), 1e-12)


def _sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def fetch_encoder(name: str, revision: str, hashes: dict[str, str] | None, cache: Path) -> Path:
    """Folder holding the encoder files, downloaded when the cache does not have them.

    ``hashes`` is None only while a new head is trained, and the training run then records
    the hashes it saw. Every later use refuses a file that does not match.
    """
    import httpx

    folder = Path(cache) / name.replace("/", "--") / revision
    for file in ENCODER_FILES:
        target = folder / file
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_suffix(target.suffix + ".part")
            url = f"{HUB}/{name}/resolve/{revision}/{file}"
            try:
                with httpx.stream("GET", url, follow_redirects=True, timeout=60) as response:
                    response.raise_for_status()
                    with part.open("wb") as fh:
                        for chunk in response.iter_bytes():
                            fh.write(chunk)
            except (httpx.HTTPError, OSError) as exc:
                part.unlink(missing_ok=True)
                raise EncoderUnavailable(f"{file} could not be downloaded: {exc}") from exc
            part.replace(target)
        if hashes is not None and _sha256(target) != hashes.get(file):
            target.unlink()
            raise EncoderUnavailable(f"{file} does not match its pinned hash")
    return folder


class OnnxEncoder:
    """Runs a downloaded sentence encoder on the CPU, one text at a time.

    Texts are never batched, because padding changes the last digits of a vector and the
    daily output has to be identical for identical input.
    """

    def __init__(self, folder: Path):
        try:
            import onnxruntime
            from tokenizers import Tokenizer, Truncation
        except ImportError as exc:
            raise EncoderUnavailable(f"missing library: {exc}") from exc
        try:
            self.tokenizer = Tokenizer.from_file(str(Path(folder) / "tokenizer.json")).compile()
            self.truncation = Truncation(max_length=MAX_TOKENS)
            self.session = onnxruntime.InferenceSession(
                str(Path(folder) / "onnx/model.onnx"), providers=["CPUExecutionProvider"]
            )
        except Exception as exc:  # both libraries raise bare or private exception types
            raise EncoderUnavailable(f"encoder files could not be opened: {exc}") from exc
        self.inputs = {i.name for i in self.session.get_inputs()}

    def __call__(self, texts: list[str]) -> Any:
        import numpy as np

        rows = []
        for text in texts:
            # The e5 family expects this prefix for single texts that are classified.
            code = self.tokenizer.encode(f"query: {text}", padding=None, truncation=self.truncation)
            feed = {
                "input_ids": np.array([code.ids], dtype=np.int64),
                "attention_mask": np.array([code.attention_mask], dtype=np.int64),
                "token_type_ids": np.zeros((1, len(code.ids)), dtype=np.int64),
            }
            hidden = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            rows.append(mean_pool(hidden, feed["attention_mask"])[0])
        return np.array(rows)


@dataclass
class SecondStage:
    version: str
    coef: list[float]
    intercept: float
    threshold: float
    open_encoder: Callable[[], Callable[[list[str]], Any]]
    _encode: Callable[[list[str]], Any] | None = None

    @staticmethod
    def load(path: Path, cache: Path) -> SecondStage:
        """The trained head. The encoder is opened only when there is a flag to read."""
        raw = Path(path).read_bytes()
        head = json.loads(raw)
        # A change to the head or to this file gives new verdicts without a manual bump.
        digest = hashlib.sha256(raw + Path(__file__).read_bytes()).hexdigest()[:8]
        enc = head["encoder"]

        def open_encoder() -> OnnxEncoder:
            return OnnxEncoder(fetch_encoder(enc["name"], enc["revision"], enc["files"], cache))

        return SecondStage(
            f"{head['version']}+{digest}",
            head["coef"],
            head["intercept"],
            head["threshold"],
            open_encoder,
        )

    def judge(self, tools: list[Tool]) -> list[dict]:
        """One verdict per tool. Raises ``EncoderUnavailable`` when the encoder cannot load."""
        import numpy as np

        if self._encode is None:
            self._encode = self.open_encoder()
        texts = [
            stage_two_text(t.name, t.description, [(p.name or "", p.text) for p in t.params])
            for t in tools
        ]
        scores = np.asarray(self._encode(texts)) @ np.array(self.coef) + self.intercept
        out = []
        for value in scores:
            score = round(float(value), DIGITS)
            agrees = score >= self.threshold
            out.append({"version": self.version, "score": score, "agrees": agrees})
        return out


def apply_second_stage(
    tools: list[Tool], records: list[dict], stage: SecondStage | None
) -> tuple[int, str | None]:
    """Give every record with medium rule evidence its verdict and final level, in place.

    Verdicts from an earlier run with the same stage are kept. Returns how many tools were
    read now, and the reason when the encoder was unavailable and the flags stay counted.
    """
    waiting: list[int] = []
    for i, record in enumerate(records):
        if record["rule_level"] != "medium":
            continue
        verdict = record.get("second_stage")
        if stage is None or verdict is None or verdict["version"] != stage.version:
            record.pop("second_stage", None)
            record["level"] = "medium"
            waiting.append(i)
    if stage is None or not waiting:
        return 0, None
    try:
        verdicts = stage.judge([tools[i] for i in waiting])
    except EncoderUnavailable as exc:
        return 0, str(exc)
    for i, verdict in zip(waiting, verdicts, strict=True):
        records[i]["second_stage"] = verdict
        records[i]["level"] = "medium" if verdict["agrees"] else "watch"
    return len(waiting), None


__all__ = [
    "EncoderUnavailable",
    "OnnxEncoder",
    "SecondStage",
    "apply_second_stage",
    "fetch_encoder",
    "mean_pool",
    "stage_two_text",
]
