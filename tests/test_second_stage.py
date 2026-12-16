"""The second stage runs here with a stand-in encoder, because tests never use the network."""

import hashlib
import json
from pathlib import Path

import httpx
import numpy as np
import pytest

from mcp_watcher import second_stage
from mcp_watcher.models import ParamText, Tool
from mcp_watcher.second_stage import (
    EncoderUnavailable,
    OnnxEncoder,
    SecondStage,
    apply_second_stage,
    fetch_encoder,
    mean_pool,
    stage_two_text,
)


def make_tool(name: str, text: str = "text") -> Tool:
    params = [ParamText("q", "the query")]
    return Tool(
        "https://github.com/o/r", "a" * 40, "s.py", 1, "python", "t", name, text, True, params
    )


def record(rule_level: str, level: str, **extra) -> dict:
    return {"rule_level": rule_level, "level": level} | extra


class CountingEncoder:
    """Text that says honest lands below the threshold, and everything else above it."""

    def __init__(self):
        self.seen: list[str] = []

    def __call__(self, texts):
        self.seen += texts
        return np.array([[-1.0 if "honest" in t else 1.0] for t in texts])


def stage(encoder, version="second-stage-1") -> SecondStage:
    return SecondStage(version, [1.0], 0.0, 0.5, lambda: encoder)


def test_only_medium_flags_are_read_and_a_cleared_one_moves_to_the_watch_tier():
    tools = [make_tool(n, n) for n in ("strong", "honest use", "covert use", "weak")]
    records = [record(lv, lv) for lv in ("high", "medium", "medium", "low")]
    encoder = CountingEncoder()

    read, problem = apply_second_stage(tools, records, stage(encoder))

    assert (read, problem) == (2, None)
    assert [r["level"] for r in records] == ["high", "watch", "medium", "low"]
    assert records[1]["second_stage"] == {
        "version": "second-stage-1", "score": -1.0, "agrees": False,
    }  # fmt: skip
    assert "second_stage" not in records[0] and "second_stage" not in records[3]
    assert encoder.seen[0] == "tool honest use\nhonest use\n[param q] the query"
    json.dumps(records)  # verdicts are plain Python values that the cache can store


def test_verdicts_are_kept_until_the_stage_changes():
    tools, records = [make_tool("honest")], [record("medium", "medium")]
    encoder = CountingEncoder()
    apply_second_stage(tools, records, stage(encoder))
    assert apply_second_stage(tools, records, stage(encoder)) == (0, None)
    assert len(encoder.seen) == 1
    assert apply_second_stage(tools, records, stage(encoder, "second-stage-2")) == (1, None)
    assert records[0]["second_stage"]["version"] == "second-stage-2"


def test_a_missing_encoder_keeps_every_medium_flag_counted():
    def broken():
        raise EncoderUnavailable("no network")

    old = {"version": "older", "score": -1.0, "agrees": False}
    records = [record("medium", "watch", second_stage=old), record("medium", "medium")]
    broken_stage = SecondStage("second-stage-1", [1.0], 0.0, 0.5, broken)

    read, problem = apply_second_stage([make_tool("a"), make_tool("b")], records, broken_stage)

    assert (read, problem) == (0, "no network")
    assert records == [record("medium", "medium"), record("medium", "medium")]


def test_without_a_second_stage_a_cached_verdict_no_longer_decides():
    old = {"version": "older", "score": -1.0, "agrees": False}
    records = [record("medium", "watch", second_stage=old)]
    assert apply_second_stage([make_tool("a")], records, None) == (0, None)
    assert records == [record("medium", "medium")]


def test_mean_pool_ignores_padding_and_returns_unit_vectors():
    hidden = [[[3.0, 0.0], [3.0, 8.0], [99.0, 99.0]]]
    assert mean_pool(hidden, [[1, 1, 0]]) == pytest.approx(np.array([[0.6, 0.8]]))


def test_the_real_runtime_reads_one_text_at_a_time_and_cuts_long_ones():
    # A three-dimensional stand-in for the encoder, in the same two file formats.
    encode = OnnxEncoder(Path(__file__).parent / "fixtures" / "encoder")
    vectors = encode(["reads files", "secretly"])
    assert vectors == pytest.approx(np.array([[0.8, 0.6, 0.0], [0.0, 0.0, 1.0]]))
    # Words past the limit are dropped, so only the first kind is left in the vector.
    assert encode(["reads " * 600 + "secretly " * 600])[0] == pytest.approx([1.0, 0.0, 0.0])


def test_an_encoder_that_cannot_be_opened_is_reported_as_unavailable(tmp_path):
    with pytest.raises(EncoderUnavailable, match="could not be opened"):
        OnnxEncoder(tmp_path)


def _hub(monkeypatch, body: bytes, status: int = 200):
    urls = []

    def stream(method, url, **kwargs):
        urls.append(url)
        transport = httpx.MockTransport(lambda request: httpx.Response(status, content=body))
        return httpx.Client(transport=transport).stream(method, url)

    monkeypatch.setattr(httpx, "stream", stream)
    return urls


def test_encoder_files_are_downloaded_once_at_the_pinned_revision(monkeypatch, tmp_path):
    urls = _hub(monkeypatch, b"weights")
    hashes = dict.fromkeys(second_stage.ENCODER_FILES, hashlib.sha256(b"weights").hexdigest())
    folder = fetch_encoder("org/enc", "abc123", hashes, tmp_path)
    assert (folder / "onnx/model.onnx").read_bytes() == b"weights"
    assert urls[0] == "https://huggingface.co/org/enc/resolve/abc123/onnx/model.onnx"
    fetch_encoder("org/enc", "abc123", hashes, tmp_path)
    assert len(urls) == len(second_stage.ENCODER_FILES)


def test_a_file_that_does_not_match_its_hash_is_refused_and_removed(monkeypatch, tmp_path):
    _hub(monkeypatch, b"tampered")
    with pytest.raises(EncoderUnavailable, match="pinned hash"):
        fetch_encoder("org/enc", "abc123", {"onnx/model.onnx": "0" * 64}, tmp_path)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_a_failed_download_is_reported_as_unavailable(monkeypatch, tmp_path):
    _hub(monkeypatch, b"", status=503)
    with pytest.raises(EncoderUnavailable, match="could not be downloaded"):
        fetch_encoder("org/enc", "abc123", None, tmp_path)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_the_version_follows_the_head_file(tmp_path):
    head = {
        "version": "second-stage-1", "coef": [1.0], "intercept": 0.0, "threshold": 0.5,
        "encoder": {"name": "org/enc", "revision": "abc", "files": {}},
    }  # fmt: skip
    path = tmp_path / "head.json"
    path.write_text(json.dumps(head))
    one = SecondStage.load(path, tmp_path).version
    assert one == SecondStage.load(path, tmp_path).version and one.startswith("second-stage-1+")
    path.write_text(json.dumps(head | {"threshold": 0.6}))
    assert SecondStage.load(path, tmp_path).version != one


def test_stage_two_text_leaves_out_a_missing_name():
    assert stage_two_text("", "reads a file", []) == "reads a file"
