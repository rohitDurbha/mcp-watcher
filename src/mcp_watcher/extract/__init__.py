"""Walk a checked-out repository and extract every MCP tool definition statically.

Nothing in the repository is executed or imported. Files are parsed with ``ast`` or
tree-sitter, constants are resolved across files of the same language, and every
tool comes back with its file, line and the pattern that matched.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ..models import Tool
from . import golang, manifest, python, rust, typescript
from .common import Scope, register
from .found import Found

SKIP_DIRS = {
    ".git", "node_modules", "dist", "build", "out", "vendor", "target", "coverage",
    "__pycache__", ".venv", "venv", "site-packages", ".next",
    "test", "tests", "__tests__", "spec", "testdata", "__mocks__", "e2e",
}  # fmt: skip
SKIP_SUFFIXES = (
    ".d.ts", ".min.js", ".test.ts", ".spec.ts", ".test.js", ".spec.js", "_test.go", "_test.rs",
    "_tests.rs",
)  # fmt: skip
MAX_FILE_BYTES = 512_000
MAX_FILES = 5_000

_LANGS = (python, typescript, golang, rust)
# These readers see only some of the shapes that their language allows, so a manifest
# beside such code often lists tools that they miss.
_PARTIAL_PATTERNS = {
    "python.dict",
    "python.json",
    "python.table",
    "python.collected",
    "python.bound",
    "rust.rmcp.tool",
    "rust.json",
    "rust.Tool",
}
# Every file that an extractor can read matches one of these, so a clone needs nothing else.
CHECKOUT_PATTERNS = (
    *(f"*{suffix}" for lang in _LANGS for suffix in lang.SUFFIXES),
    f"*{manifest.SUFFIX}",
)


def _language(path: Path) -> Any | None:
    name = path.name
    if name.endswith(SKIP_SUFFIXES) or (name.startswith("test_") and name.endswith(".py")):
        return None
    return next((lang for lang in _LANGS if name.endswith(lang.SUFFIXES)), None)


def _budget(lang: Any) -> str:
    # Rust has its own file limit, so a large crate never pushes out the files that the
    # older extractors read in a repository that mixes languages.
    return "rust" if lang is rust else "shared"


def iter_source_files(root: Path) -> Iterator[tuple[Path, Any]]:
    """Yield (path, language module) in a stable order, skipping vendored and test code."""
    counts = dict.fromkeys(map(_budget, _LANGS), 0)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            lang = _language(path)
            if lang is None or counts[_budget(lang)] >= MAX_FILES or path.is_symlink():
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield path, lang
            counts[_budget(lang)] += 1
            if all(n >= MAX_FILES for n in counts.values()):
                return


@dataclass
class Extraction:
    tools: list[Tool] = field(default_factory=list)
    files_scanned: int = 0
    languages: Counter = field(default_factory=Counter)


def _parse(lang: Any, path: Path, source: bytes) -> Any:
    if lang is typescript:
        return typescript.parse(source, path.suffix)
    return lang.parse(source)


def _valid(text: str | None) -> str | None:
    """Join escaped surrogate pairs and replace lone halves, so the text encodes as UTF-8."""
    if text is None:
        return None
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def extract_repo(
    repo_root: Path,
    *,
    repo_url: str,
    commit: str,
    subfolder: str | None = None,
    server_name: str | None = None,
) -> Extraction:
    """Extract tools under ``repo_root/subfolder``. Paths are relative to ``repo_root``."""
    repo_root = Path(repo_root)
    scan_root = (repo_root / subfolder) if subfolder else repo_root
    result = Extraction()
    if not scan_root.is_dir():
        return result

    # The first pass keeps each file's source and constants but not its syntax tree, and the
    # second pass parses the file again. Holding every tree of a 5,000 file repository at once
    # took about 2.4 GB, and parsing twice costs almost nothing next to the clone.
    units: list[tuple[Path, Any, bytes, Scope]] = []
    tables: dict[Any, dict] = {lang: {} for lang in _LANGS}
    for path, lang in iter_source_files(scan_root):
        try:
            source = path.read_bytes()
        except OSError:
            continue
        tree = _parse(lang, path, source)
        if tree is None:
            continue
        scope = Scope(lang.constants(tree), tables[lang])
        register(tables[lang], scope)
        units.append((path, lang, source, scope))
        result.files_scanned += 1
        result.languages[lang.LANGUAGE] += 1
        del tree

    def make(f: Found, rel: str, language: str) -> Tool:
        return Tool(
            repo_url=repo_url,
            commit=commit,
            path=rel,
            line=f.line,
            language=language,
            pattern=f.pattern,
            name=_valid(f.name),
            description=_valid(f.description),
            description_resolved=f.description_resolved,
            params=[replace(p, name=_valid(p.name), text=_valid(p.text)) for p in f.params],
            server_name=server_name,
        )

    tools = result.tools
    for path, lang, source, scope in units:
        wanted = getattr(lang, "wanted", None)
        if wanted is not None and not wanted(source):
            continue  # a large Rust crate spends most of its time in files with no tools
        rel = path.relative_to(repo_root).as_posix()
        tree = _parse(lang, path, source)
        tools.extend(make(f, rel, lang.LANGUAGE) for f in lang.extract(tree, scope))
    if all(t.pattern in _PARTIAL_PATTERNS for t in tools):
        # A tools.json manifest only counts when the code declares nothing, because servers
        # that declare tools in code often ship a generated copy of the same list. Tools from
        # the partial readers do not count here, and a manifest tool with a name that the
        # code already declares is left out.
        known = {t.name for t in tools}
        for path in manifest.iter_manifests(scan_root, SKIP_DIRS, MAX_FILE_BYTES):
            try:
                found = manifest.extract(path.read_bytes())
            except OSError:
                continue
            found = [f for f in found if f.name not in known]
            if not found:
                continue
            result.files_scanned += 1
            result.languages[manifest.LANGUAGE] += 1
            rel = path.relative_to(repo_root).as_posix()
            tools.extend(make(f, rel, manifest.LANGUAGE) for f in found)
    tools.sort(key=Tool.sort_key)
    return result
