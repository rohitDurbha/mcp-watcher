"""Tool lists shipped as JSON manifests, such as a ``tools.json`` that answers tools/list.

Some servers keep their tool definitions in a JSON file and only read it at runtime, so
the source code declares nothing. The manifest is parsed with ``json`` and never run.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..models import ParamText
from .found import Found

LANGUAGE = "json"
SUFFIX = "tools.json"
MAX_MANIFESTS = 20


# Eval mocks and examples often hold tool lists of other services, so they are not read.
SKIP_DIRS = {"mocks", "evals", "fixtures", "examples", "samples"}


def is_manifest(name: str) -> bool:
    """``tools.json`` and names such as ``mcp-tools.json``, but not a bare ``_tools.json``."""
    stem = name.removesuffix(SUFFIX)
    if stem == name:
        return False
    return stem == "" or (len(stem) > 1 and stem[-1] in "-_" and stem[0].isalnum())


def iter_manifests(root: Path, skip_dirs: set[str], max_bytes: int) -> Iterator[Path]:
    count = 0
    skip = skip_dirs | SKIP_DIRS
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if not is_manifest(filename) or path.is_symlink():
                continue
            try:
                if path.stat().st_size > max_bytes:
                    continue
            except OSError:
                continue
            yield path
            count += 1
            if count >= MAX_MANIFESTS:
                return


def _tool_list(data: Any) -> list[dict] | None:
    items = data.get("tools") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        return None
    for item in items:
        if not (
            isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("description"), str)
            and isinstance(item.get("inputSchema", item.get("input_schema")), dict)
        ):
            return None  # only a list made entirely of tool definitions counts
    return items


def _params(schema: Any, parent: str | None = None) -> list[ParamText]:
    out: list[ParamText] = []
    if not isinstance(schema, dict):
        return out
    props = schema.get("properties")
    if isinstance(props, dict):
        for key, value in props.items():
            if not isinstance(value, dict):
                continue
            if isinstance(value.get("description"), str):
                out.append(ParamText(key, value["description"]))
            out.extend(_params(value, key))
            out.extend(_params(value.get("items"), key))
    return out


def extract(source: bytes) -> list[Found]:
    try:
        text = source.decode("utf-8-sig")
        items = _tool_list(json.loads(text))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return []
    if items is None:
        return []
    found = []
    offset = 0
    for item in items:
        name = item["name"]
        # json gives no positions, so find the name in order to point at the right line.
        quoted = json.dumps(name, ensure_ascii=False)
        key = re.compile(r'"name"\s*:\s*' + re.escape(quoted))
        hit = key.search(text, offset) or key.search(text)
        line = text.count("\n", 0, hit.start()) + 1 if hit else 1
        offset = hit.end() if hit else offset
        schema = item.get("inputSchema", item.get("input_schema"))
        found.append(Found(line, "json.manifest", name, item["description"], True, _params(schema)))
    return found
