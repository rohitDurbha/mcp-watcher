"""Safe, shallow clones of untrusted repositories.

Clones never run hooks, never prompt for credentials, skip LFS downloads and check
symlinks out as plain files. Nothing cloned here is ever executed.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import urlsplit

ALLOWED_HOSTS = {"github.com", "gitlab.com", "codeberg.org", "bitbucket.org"}
_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")
CLONE_TIMEOUT = 180
LS_REMOTE_TIMEOUT = 30  # a healthy commit check takes under a second
BLOB_LIMIT = 512 * 1024  # at least the largest source file that the extractors read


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


def _git(
    *args: str, cwd: Path | None = None, timeout: float = CLONE_TIMEOUT, stdin: str | None = None
) -> str:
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
        input=stdin,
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


def _left_out(dest: Path, patterns: Sequence[str]) -> list[str]:
    """Paths matching ``patterns`` whose blob the partial clone did not fetch.

    Such a blob is larger than ``BLOB_LIMIT``, so the extractors would skip the file anyway.
    Listing them reads only local objects. Any surprise returns an empty list, and the
    checkout then fetches those files as before.
    """
    try:
        objects = _git("rev-list", "--objects", "--missing=print", "HEAD", cwd=dest)
        missing = {line[1:] for line in objects.splitlines() if line.startswith("?")}
        if not missing:
            return []
        tree = _git("ls-tree", "-r", "-z", "HEAD", cwd=dest)
    except (FetchError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return []
    paths = []
    for entry in tree.split("\0"):
        meta, _, path = entry.partition("\t")
        if not path or "\n" in path or meta.rsplit(" ", 1)[-1] not in missing:
            continue
        name = path.rsplit("/", 1)[-1]
        if any(fnmatchcase(name, p) for p in patterns):
            paths.append(path)
    return sorted(paths)


def _exclude(path: str) -> str:
    """A sparse checkout pattern that removes exactly this one path."""
    escaped = re.sub(r"([\\*?\[])", r"\\\1", path)
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return "!/" + escaped


def sparse_checkout(dest: Path, patterns: Sequence[str]) -> None:
    """Check out only the files that match ``patterns`` in a clone made with --no-checkout.

    Files whose blob the partial clone left out are removed from the checkout, because
    every such file is larger than the extractors read. Fetching them on demand once took
    longer than the clone timeout for a repository full of large bundles. Every file
    that an extractor can read is still checked out whole.
    """
    lines = [*patterns, *(_exclude(p) for p in _left_out(dest, patterns))]
    _git("sparse-checkout", "set", "--no-cone", "--stdin", cwd=dest, stdin="\n".join(lines) + "\n")
    _git("read-tree", "-mu", "HEAD", cwd=dest)


def clone(url: str, cache_dir: Path, patterns: Sequence[str] | None = None) -> tuple[Path, str]:
    """Shallow-clone ``url`` into the cache (reusing an existing clone). Returns (path, commit).

    With ``patterns`` the clone fetches no blob above ``BLOB_LIMIT`` and checks out only
    the matching files that fit under it. Images, datasets and build output then never
    leave the forge.
    """
    if normalize_repo_url(url) is None:
        raise FetchError(f"refusing to clone {url!r}")
    dest = Path(cache_dir) / hashlib.sha1(url.encode()).hexdigest()[:16]
    if not (dest / ".git").is_dir():
        shutil.rmtree(dest, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        args = ["clone", "--depth", "1", "--single-branch", "--no-tags", "--quiet"]
        if patterns:
            args += [f"--filter=blob:limit={BLOB_LIMIT}", "--no-checkout"]
        try:
            _git(*args, url, str(dest))
            if patterns:
                sparse_checkout(dest, patterns)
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
