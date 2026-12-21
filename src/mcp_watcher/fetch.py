"""Safe, shallow clones of untrusted repositories.

Clones never run hooks, never prompt for credentials, skip LFS downloads and check
symlinks out as plain files. Nothing cloned here is ever executed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

ALLOWED_HOSTS = {"github.com", "gitlab.com", "codeberg.org", "bitbucket.org"}
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")
CLONE_TIMEOUT = 180
LS_REMOTE_TIMEOUT = 30  # a healthy commit check takes under a second
GITHUB_GRAPHQL = "https://api.github.com/graphql"
HEADS_PER_QUERY = 100  # one query point covers up to a hundred repository lookups
GRAPHQL_TIMEOUT = 60
GRAPHQL_WORKERS = 2  # GitHub limits API CPU time per minute, so few requests run at once


class FetchError(RuntimeError):
    pass


def normalize_repo_url(raw: str) -> tuple[str, str | None] | None:
    """Return (canonical https URL, subfolder) for a known forge, or None if unsafe."""
    try:
        parts = urlsplit(raw.strip())
    except ValueError:
        return None
    host = (parts.hostname or "").lower().removeprefix("www.")
    if parts.scheme not in ("http", "https") or host not in ALLOWED_HOSTS:
        return None
    segments = [s for s in parts.path.split("/") if s]
    if any(s in (".", "..") or not _SEGMENT.match(s) for s in segments):
        return None

    if host == "gitlab.com":
        cut = segments.index("-") if "-" in segments else len(segments)
        repo, rest = segments[:cut], segments[cut + 1 :]
        if len(repo) < 2:
            return None
        sub = rest[2:] if len(rest) > 2 and rest[0] in ("tree", "blob") else []
    else:
        if len(segments) < 2:
            return None
        repo, rest = segments[:2], segments[2:]
        sub = rest[2:] if len(rest) > 2 and rest[0] in ("tree", "blob", "src") else []

    repo[-1] = repo[-1].removesuffix(".git")
    url = f"https://{host}/" + "/".join(s.lower() for s in repo)
    return url, ("/".join(sub) or None)


def _git(*args: str, cwd: Path | None = None, timeout: float = CLONE_TIMEOUT) -> str:
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
        "GIT_ASKPASS": "echo",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    safe = ["-c", "core.hooksPath=/dev/null", "-c", "core.symlinks=false"]
    safe += ["-c", "protocol.file.allow=never", "-c", "protocol.ext.allow=never"]
    result = subprocess.run(
        ["git", *safe, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise FetchError(
            result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "git failed"
        )
    return result.stdout.strip()


def clone(url: str, cache_dir: Path) -> tuple[Path, str]:
    """Shallow-clone ``url`` into the cache (reusing an existing clone). Returns (path, commit)."""
    if normalize_repo_url(url) is None:
        raise FetchError(f"refusing to clone {url!r}")
    dest = Path(cache_dir) / hashlib.sha1(url.encode()).hexdigest()[:16]
    if not (dest / ".git").is_dir():
        shutil.rmtree(dest, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            _git("clone", "--depth", "1", "--single-branch", "--no-tags", "--quiet", url, str(dest))
        except (FetchError, subprocess.TimeoutExpired) as exc:
            shutil.rmtree(dest, ignore_errors=True)
            raise FetchError(str(exc)) from exc
    return dest, _git("rev-parse", "HEAD", cwd=dest)


def remote_head(url: str) -> str:
    """Commit SHA of the remote default branch, without cloning anything."""
    if normalize_repo_url(url) is None:
        raise FetchError(f"refusing to contact {url!r}")
    try:
        out = _git("ls-remote", url, "HEAD", timeout=LS_REMOTE_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise FetchError("ls-remote timed out") from exc
    sha = out.split()[0] if out else ""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise FetchError("no HEAD on remote")
    return sha


def _post_graphql(body: bytes, token: str) -> bytes:
    request = urllib.request.Request(
        GITHUB_GRAPHQL,
        data=body,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "mcp-watcher",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=GRAPHQL_TIMEOUT) as response:
        return response.read()


def _heads_query(names: list[tuple[str, str]]) -> str:
    parts = [
        f"r{i}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) "
        "{ defaultBranchRef { target { oid } } }"
        for i, (owner, name) in enumerate(names)
    ]
    return "query { " + " ".join(parts) + " }"


def github_heads(
    urls: list[str],
    token: str,
    *,
    post: Callable[[bytes, str], bytes] = _post_graphql,
    workers: int = GRAPHQL_WORKERS,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] | None = None,
) -> dict[str, str]:
    """Default-branch commits of GitHub repositories, a hundred per API request.

    One request replaces a hundred ``git ls-remote`` calls. The result holds only the
    repositories that the API answered for, so a renamed, missing or empty repository, a
    failed request or a rate limit leaves its URLs out and the caller checks them with git.
    A rate limit answer waits as long as the API asks, up to two minutes, and tries once more.
    The outcome of every request is counted and logged, so a short batch shows its cause.
    """
    names: list[tuple[str, tuple[str, str]]] = []
    for url in urls:
        normal = normalize_repo_url(url)
        if normal is None or normal != (url, None) or not url.startswith("https://github.com/"):
            continue
        owner, name = url.removeprefix("https://github.com/").split("/")
        names.append((url, (owner, name)))
    chunks = [names[i : i + HEADS_PER_QUERY] for i in range(0, len(names), HEADS_PER_QUERY)]
    outcomes: Counter[str] = Counter()
    lock = threading.Lock()
    limited = threading.Event()

    def note(outcome: str) -> None:
        with lock:
            outcomes[outcome] += 1

    def ask(chunk: list[tuple[str, tuple[str, str]]]) -> dict[str, str]:
        if limited.is_set():
            note("skipped after a rate limit")
            return {}
        body = json.dumps({"query": _heads_query([n for _, n in chunk])}).encode()
        reply, waited = None, False
        for _attempt in range(3):
            try:
                reply = json.loads(post(body, token))
                break
            except urllib.error.HTTPError as exc:
                note(f"HTTP {exc.code}")
                if exc.code in (401, 403, 429):
                    if waited:
                        limited.set()
                        return {}
                    retry_after = (exc.headers or {}).get("Retry-After", "")
                    sleep(min(int(retry_after) if retry_after.isdigit() else 60, 120))
                    waited = True
            except (OSError, ValueError) as exc:
                note(type(exc).__name__)
        if not isinstance(reply, dict):
            note("chunk given up")
            return {}
        errors = [e for e in reply.get("errors") or [] if isinstance(e, dict)]
        for kind in sorted({str(e.get("type", "untyped")) for e in errors}):
            note(f"error {kind}")
        if any(e.get("type") == "RATE_LIMITED" for e in errors):
            limited.set()
        data = reply.get("data") or {}
        found: dict[str, str] = {}
        for i, (url, _) in enumerate(chunk):
            node = data.get(f"r{i}") or {}
            oid = ((node.get("defaultBranchRef") or {}).get("target") or {}).get("oid")
            if isinstance(oid, str) and re.fullmatch(r"[0-9a-f]{40}", oid):
                found[url] = oid
        note("answered")
        return found

    started = time.monotonic()
    heads: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for found in pool.map(ask, chunks):
            heads.update(found)
    if log is not None:
        counts = ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items()))
        log(
            f"batch lookups found {len(heads)} of {len(names)} GitHub commits in "
            f"{len(chunks)} requests and {time.monotonic() - started:.0f}s ({counts})"
        )
    return heads
