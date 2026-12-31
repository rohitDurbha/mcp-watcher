"""The daily run: discover, check commits, extract what changed, score, publish.

A repository is cloned only when its default-branch commit differs from the previous run
or the extractor itself has changed. Everything the next run needs lives in the output
directory, which the workflow stores on the ``data`` branch.
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.metadata
import json
import multiprocessing
import pickle
import shutil
import sys
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import fetch
from .extract import CHECKOUT_PATTERNS, extract_repo
from .fetch import FetchError
from .models import ParamText, Server, Tool
from .redact import redact
from .scoring import score_tools, tool_from_row
from .second_stage import SecondStage, apply_second_stage

# Bump whenever a change to extraction could change its output, so cached repos rescan.
EXTRACTOR_VERSION = "13"
FLAGGED = ("medium", "high")
PUBLISHED = ("watch", *FLAGGED)  # the watch tier is shown for review but never counted
PROGRESS_EVERY = 100
LARGEST_REPOS = 25
SLOW_REPO_SECONDS = 60
MAX_HEAD_FAILURES = 0.5  # a normal day sees about one repository in six unreachable
# A normal day sees a handful of failed clones. On December 26, 2026 the forge refused most
# clones of a full extraction after about 11,000, and the run published that loss.
MAX_CLONE_FAILURES = 0.5
MIN_CLONES_CHECKED = 200  # small runs and limited test runs never trip the check
# Seconds to hold every new clone after the forge refuses one, growing with each refusal in
# a row. A refused repository is tried once more after each pause.
CLONE_PAUSES = (30, 120, 300)
_THROTTLED = (
    "expected flush after ref listing",
    "rpc failed",
    "early eof",
    "unexpected disconnect",
    "error: 429",
    "too many requests",
    "rate limit",
    "error: 502",
    "error: 503",
)
# Below this much free disk a clone waits until the others finish. A shallow clone of a large
# monorepo takes over 2 GB, and sixteen at once could fill the runner's disk.
MIN_FREE_DISK = 6 * 2**30
# Each folder is parsed in its own short-lived process, which hands its memory back on exit and
# can be killed if it never finishes. The slowest folder on a live run took under five minutes.
EXTRACT_TIMEOUT = 600
# A repository that cannot be reached keeps its last good tools for this long, so a short outage
# changes nothing. After that it counts as gone, because most such repositories were deleted.
STALE_DAYS = 14


def _clone_sources(url: str, cache: Path) -> tuple[Path, str]:
    """Clone only the files that an extractor can read, so large assets never download."""
    return fetch.clone(url, cache, patterns=CHECKOUT_PATTERNS)


@dataclass(frozen=True)
class Sources:
    remote_head: Callable[[str], str] = fetch.remote_head
    clone: Callable[[str, Path], tuple[Path, str]] = _clone_sources
    disk_free: Callable[[Path], int] = lambda path: shutil.disk_usage(path).free


@dataclass(frozen=True)
class Job:
    key: str
    server_name: str
    repo_url: str | None
    subfolder: str | None


class ParseFailed(RuntimeError):
    """Parsing one folder failed inside its child process."""


def _parse_child(conn: Any, target: Callable[..., Any], args: tuple, kwargs: dict) -> None:
    try:
        conn.send(("ok", target(*args, **kwargs)))
    except BaseException as exc:  # reported to the parent, which marks the folder failed
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def parse_in_child(
    target: Callable[..., Any], *args: Any, timeout: float = EXTRACT_TIMEOUT, **kwargs: Any
) -> Any:
    """Run ``target`` in a fresh process and kill it after ``timeout`` seconds.

    A shared ProcessPoolExecutor that recycled its workers deadlocked on Python 3.12 and held
    the December 2, 2026 run until the job limit. A process per folder cannot deadlock that
    way, returns all of its memory on exit, and stops a parse that never ends.
    """
    ctx = multiprocessing.get_context("forkserver")
    receive, send = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_parse_child, args=(send, target, args, kwargs), daemon=True)
    child.start()
    send.close()
    try:
        if not receive.poll(timeout):
            raise ParseFailed(f"parsing took longer than {timeout:.0f}s")
        kind, value = receive.recv()
    except EOFError:
        child.join(5)
        raise ParseFailed(f"parser process exited with code {child.exitcode}") from None
    finally:
        receive.close()
        if child.is_alive():
            child.kill()
        child.join()
    if kind == "error":
        raise ParseFailed(value)
    return value


# Files


def write_gz_jsonl(path: Path, records: Iterable[dict]) -> None:
    """Gzip with a fixed timestamp and no file name so identical data gives identical bytes.

    Records stream straight to disk, because the per-server files run to millions of rows.
    """
    with open(path, "wb") as fh, gzip.GzipFile(filename="", fileobj=fh, mode="wb", mtime=0) as gz:
        for record in records:
            line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
            gz.write(line.encode("utf-8"))


def read_gz_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def _log(message: str) -> None:
    """Progress goes to stderr so long runs show where they are in the Actions log."""
    print(message, file=sys.stderr, flush=True)


def _memory_available() -> float | None:
    """Memory the system can still hand out, in GB, where Linux reports it."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 2**20
    except OSError:
        pass
    return None


def _room(disk_free: int) -> str:
    """Free memory and disk for the progress log, so a lost runner leaves a trail."""
    memory = _memory_available()
    shown = f"{memory:.1f} GB" if memory is not None else "unknown"
    return f"memory available {shown}, disk free {disk_free / 2**30:.1f} GB"


# Steps


def _jobs(servers: list[Server]) -> list[Job]:
    return sorted(
        (Job(s.name, s.name, s.repo_url, s.subfolder) for s in servers), key=lambda j: j.key
    )


def _redacted(tool: Tool) -> Tool:
    params = [ParamText(p.name, redact(p.text)) for p in tool.params]
    return replace(tool, description=redact(tool.description), params=params)


def _flag_id(record: dict) -> str:
    return f"{record['server_name']}|{record['path']}|{record['name']}"


def _flag_ids(findings: Iterable[dict]) -> set[str]:
    return {_flag_id(r) for r in findings if r["level"] in FLAGGED}


def _flagged(tools: Iterable[Tool], findings: Iterable[dict]) -> Iterable[dict]:
    """Flagged findings with the text they were found in, small enough to publish."""
    for tool, record in zip(tools, findings, strict=True):
        if record["level"] in PUBLISHED:
            text = {"description": tool.description, "params": tool.to_dict()["params"]}
            yield record | text


CACHE_FORMAT = 2


# Modules whose code decides a tool's record. A change to any of them scores every tool again.
SCORING_MODULES = ("models.py", "signals.py", "scoring.py", "model.py")
SCORING_LIBRARIES = ("numpy", "scipy", "scikit-learn")


def scoring_fingerprint(model: Any) -> str:
    """A hash of everything that decides a tool's record apart from the tool itself.

    It covers the scoring code, the Python version behind the regular expressions, the model
    and the libraries that run it. Any change scores every tool again, which is always safe.
    """
    digest = hashlib.sha256()
    here = Path(__file__).parent
    for name in SCORING_MODULES:
        digest.update((here / name).read_bytes())
    digest.update(f"python {sys.version_info.major}.{sys.version_info.minor}".encode())
    if model is not None:
        digest.update(pickle.dumps(model, protocol=5))
        for lib in SCORING_LIBRARIES:
            try:
                digest.update(f"{lib} {importlib.metadata.version(lib)}".encode())
            except importlib.metadata.PackageNotFoundError:
                digest.update(f"{lib} missing".encode())
    return digest.hexdigest()


def _score_key(tool: Tool) -> bytes:
    """The same tool text the cache writer keys its rows on, hashed to keep memory small."""
    text = json.dumps(tool.to_dict() | {"server_name": None}, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).digest()


def _previous_scores(prev_dir: Path, fingerprint: str) -> dict[bytes, str]:
    """Records from the previous run by tool, when that run scored with the same code and model.

    The two cache files list the same distinct tools in the same order, so line by line they
    pair each tool with its record. Anything unexpected means no reuse, never a wrong score.
    """
    tools_path, findings_path = prev_dir / "tools.jsonl.gz", prev_dir / "findings.jsonl.gz"
    if not (tools_path.exists() and findings_path.exists()):
        return {}
    header = _cache_header(findings_path)
    if header is None or header.get("scoring") != fingerprint:
        return {}
    _, tool_rows = _compact_rows(tools_path)
    _, record_rows = _compact_rows(findings_path)
    found: dict[bytes, str] = {}
    for tool_row, record in zip(tool_rows, record_rows, strict=True):
        tool = tool_from_row({k: v for k, v in tool_row.items() if k != "groups"})
        if (record["repo_url"], record["path"], record["line"], record["name"]) != (
            tool.repo_url, tool.path, tool.line, tool.name
        ):  # fmt: skip
            return {}
        del record["groups"]
        found[_score_key(tool)] = json.dumps(record, ensure_ascii=False)
    return found


def _score_with_reuse(tools: list[Tool], model: Any, previous: dict[bytes, str]) -> list[dict]:
    """Score only tools the previous run did not score, and reuse the rest."""
    keys = [_score_key(t) for t in tools]
    missing = [i for i, key in enumerate(keys) if key not in previous]
    _log(f"kept {len(tools) - len(missing)} scores from the previous run, scoring {len(missing)}")
    fresh = iter(score_tools([tools[i] for i in missing], model))
    missing_at = set(missing)
    results = []
    for i, (tool, key) in enumerate(zip(tools, keys, strict=True)):
        if i in missing_at:
            results.append(next(fresh))
        else:
            results.append(json.loads(previous[key]) | {"server_name": tool.server_name})
    return results


def _cache_header(path: Path) -> dict | None:
    """The header of a compact cache file, or None for the old per-server layout."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        first = fh.readline()
    row = json.loads(first) if first.strip() else {}
    return row if row.get("format") == CACHE_FORMAT else None


def _compact_rows(path: Path) -> tuple[list[list[str]], Iterable[dict]]:
    """Server groups from the header, and a stream of the distinct rows after it."""
    header = _cache_header(path)
    assert header is not None

    def body() -> Iterable[dict]:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            fh.readline()
            for line in fh:
                if line.strip():
                    yield json.loads(line)

    return header["groups"], body()


def _previous_flag_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    if _cache_header(path) is not None:
        groups, body = _compact_rows(path)
        ids = set()
        for row in body:
            if row["level"] in FLAGGED:
                for g in row["groups"]:
                    ids.update(_flag_id(row | {"server_name": s}) for s in groups[g])
        return ids
    # The per-server layout written until December 2026, streamed because it ran to tens of
    # millions of rows. It is read once, and the next run writes the compact layout.
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return _flag_ids(json.loads(line) for line in fh if line.strip())


def _previous_tool_groups(path: Path) -> tuple[list[list[Tool]], dict[str, int]]:
    """Previous tools, kept once per distinct tool list rather than once per server."""
    if not path.exists():
        return [], {}
    if _cache_header(path) is None:
        return _previous_tool_groups_per_server(path)
    names, body = _compact_rows(path)
    groups: list[list[Tool]] = [[] for _ in names]
    for row in body:
        tool = tool_from_row({k: v for k, v in row.items() if k != "groups"})
        for g in row["groups"]:
            groups[g].append(tool)
    by_server = {server: g for g, servers in enumerate(names) for server in servers}
    return groups, by_server


def _previous_tool_groups_per_server(path: Path) -> tuple[list[list[Tool]], dict[str, int]]:
    """Read the per-server layout, where rows are grouped by server.

    Servers built from the same repo folder at the same commit carry identical rows apart
    from the server name, so they share one list.
    """
    groups: list[list[Tool]] = []
    by_server: dict[str, int] = {}
    seen: dict[bytes, int] = {}

    def close(server: str | None, block: list[str]) -> None:
        if server is None:
            return
        if server in by_server:
            raise ValueError(f"tools for {server} are not contiguous in {path}")
        digest = hashlib.sha256("\n".join(block).encode("utf-8")).digest()
        if digest not in seen:
            seen[digest] = len(groups)
            groups.append([tool_from_row(json.loads(line)) for line in block])
        by_server[server] = seen[digest]

    current: str | None = None
    block: list[str] = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            server = row.pop("server_name")
            if server != current:
                close(current, block)
                current, block = server, []
            block.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
    close(current, block)
    return groups, by_server


def _write_cache(
    out: Path,
    entries: list[tuple[str, int]],
    used: list[int],
    groups: list[list[Tool]],
    records: dict[int, list[dict]],
    fingerprint: str | None = None,
) -> None:
    """Write the tools and findings for the next run, one row per distinct tool.

    A header lists the servers behind each tool list, and every row names the lists it is
    on. Lists with the same tools are merged, so the output does not depend on how the
    lists were built, and identical input gives identical bytes.
    """
    rows: dict[str, list[str]] = {}  # tool row text, finding row text per tool list
    canon: dict[tuple[str, ...], int] = {}
    final: dict[int, int] = {}
    names: list[list[str]] = []
    for name, gid in entries:
        if gid not in final:
            texts = []
            for t, r in zip(groups[gid], records[gid], strict=True):
                tool = json.dumps(t.to_dict() | {"server_name": None}, sort_keys=True)
                record = json.dumps(r | {"server_name": None}, sort_keys=True)
                rows.setdefault(tool, [record])
                texts.append(tool)
            key = tuple(texts)
            if key not in canon:
                canon[key] = len(names)
                names.append([])
            final[gid] = canon[key]
        names[final[gid]].append(name)
    member: dict[str, list[int]] = defaultdict(list)
    for key, g in canon.items():
        for tool in key:  # a tool listed twice on one list is kept twice
            member[tool].append(g)
    order = sorted(rows, key=lambda text: (Tool.sort_key(tool_from_row(json.loads(text))), text))
    header = {"format": CACHE_FORMAT, "groups": names, "scoring": fingerprint}

    def body(index: int) -> Iterable[dict]:
        yield header
        for text in order:
            row = json.loads(text if index == 0 else rows[text][0])
            del row["server_name"]
            yield row | {"groups": member[text]}

    write_gz_jsonl(out / "tools.jsonl.gz", body(0))
    write_gz_jsonl(out / "findings.jsonl.gz", body(1))


def _keeps_stale_tools(prev: dict | None, now: str) -> bool:
    """Whether an unreachable job may still show the tools of its last good scan.

    A stale entry from before ``stale_since`` existed starts its clock on this run.
    """
    if not prev or prev.get("status") not in ("ok", "stale"):
        return False
    since = prev.get("stale_since") if prev["status"] == "stale" else None
    if not since:
        return True
    return _when(now) - _when(since) <= timedelta(days=STALE_DAYS)


def _when(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def run_pipeline(
    servers: list[Server],
    *,
    previous: Path | None,
    out: Path,
    cache: Path,
    now: str,
    model: Any = None,
    second_stage: SecondStage | None = None,
    sources: Sources | None = None,
    workers: int = 8,
    procs: int = 0,
    budget_seconds: float | None = None,
    extract_timeout: float = EXTRACT_TIMEOUT,
) -> dict:
    """Run one snapshot.

    ``procs`` moves parsing into up to that many child processes at once, because parsing is
    CPU bound and threads share one core. A child is killed after ``extract_timeout`` seconds.
    After ``budget_seconds`` no new repo is started, and the jobs left over are published as
    ``pending`` so the run still finishes and the next one picks them up.
    """
    sources = sources or Sources()
    # Taken before scoring, because the word vectorizer stores a process-specific id once it
    # runs. Every daily run loads the model afresh, so the fingerprint is stable between runs.
    fingerprint = scoring_fingerprint(model)
    deadline = None if budget_seconds is None else time.monotonic() + budget_seconds
    prev_dir = previous if previous is not None and Path(previous).is_dir() else None
    prev_state = _read_json(prev_dir / "state.json") if prev_dir else {}
    prev_jobs = prev_state.get("jobs", {})
    # Reuse needs the previous tools, which live in the run cache and not on the public branch.
    same_extractor = (
        prev_state.get("extractor_version") == EXTRACTOR_VERSION
        and (prev_dir / "tools.jsonl.gz").exists()
    )
    # Servers that share a repo folder share one tool list, so a repo listed under hundreds of
    # registry entries costs memory and scoring time once instead of once per entry.
    groups, prev_group = (
        _previous_tool_groups(prev_dir / "tools.jsonl.gz") if prev_dir else ([], {})
    )

    jobs = _jobs(servers)
    urls = sorted({j.repo_url for j in jobs if j.repo_url})

    def head(url: str) -> tuple[str, str | None, str | None]:
        try:
            return url, sources.remote_head(url), None
        except FetchError as exc:
            return url, None, str(exc)

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        heads = {url: (sha, err) for url, sha, err in pool.map(head, urls)}
    failed = sum(1 for sha, _ in heads.values() if not sha)
    if urls and failed / len(urls) > MAX_HEAD_FAILURES:
        raise RuntimeError(
            f"{failed} of {len(urls)} commit checks failed, so the last data is kept"
        )
    stuck = sum(1 for _, err in heads.values() if err and "timed out" in err)
    took = time.monotonic() - started
    Path(cache).mkdir(parents=True, exist_ok=True)
    room = _room(sources.disk_free(cache))
    _log(f"heads checked for {len(urls)} repos in {took:.0f}s, {stuck} timed out, {room}")

    def reusable(job: Job) -> bool:
        prev = prev_jobs.get(job.key)
        sha = heads.get(job.repo_url, (None, None))[0]
        return bool(
            same_extractor
            and prev
            and prev.get("status") in ("ok", "no_supported_source")
            and prev.get("commit") == sha
            and prev.get("subfolder") == job.subfolder
            and prev.get("repo_url") == job.repo_url
        )

    to_extract: dict[str, list[Job]] = defaultdict(list)
    for job in jobs:
        if job.repo_url and heads[job.repo_url][0] and not reusable(job):
            to_extract[job.repo_url].append(job)

    if procs > 0:
        multiprocessing.get_context("forkserver").set_forkserver_preload(["mcp_watcher.extract"])
    parsers = threading.BoundedSemaphore(procs) if procs > 0 else None
    cloning = 0
    disk = threading.Condition()
    held_until = 0.0  # no new clone starts before this monotonic time
    refusals = 0  # refusals in a row, which set the length of the next pause

    def start_clone() -> None:
        """Wait for disk space, unless no other clone is running to free some."""
        nonlocal cloning
        with disk:
            while time.monotonic() < held_until:
                disk.wait(timeout=held_until - time.monotonic())
            while cloning and sources.disk_free(cache) < MIN_FREE_DISK:
                disk.wait(timeout=5)
            cloning += 1

    def refused(url: str, error: str) -> bool:
        """Hold new clones after the forge refuses one. True when the clone may be tried again."""
        nonlocal held_until, refusals
        if not any(sign in error.lower() for sign in _THROTTLED):
            return False
        with disk:
            pause = CLONE_PAUSES[min(refusals, len(CLONE_PAUSES) - 1)]
            refusals += 1
            held_until = max(held_until, time.monotonic() + pause)
        _log(f"forge refused {url}, holding new clones for {pause}s")
        return True

    def accepted() -> None:
        nonlocal refusals
        with disk:
            refusals = 0

    def end_clone() -> None:
        nonlocal cloning
        with disk:
            cloning -= 1
            disk.notify_all()

    def extract(path: Path, url: str, commit: str, subfolder: str | None) -> Any:
        if parsers is None:
            return extract_repo(path, repo_url=url, commit=commit, subfolder=subfolder)
        with parsers:
            return parse_in_child(
                extract_repo,
                path,
                repo_url=url,
                commit=commit,
                subfolder=subfolder,
                timeout=extract_timeout,
            )

    def work(url: str) -> tuple[list[tuple[Job, dict, list[Tool]]], float] | None:
        started = time.monotonic()
        if deadline is not None and started >= deadline:
            return None
        start_clone()
        try:
            return _work(url, started)
        finally:
            end_clone()

    def _work(url: str, started: float) -> tuple[list[tuple[Job, dict, list[Tool]]], float]:
        for attempt in range(len(CLONE_PAUSES) + 1):
            try:
                path, commit = sources.clone(url, cache)
                accepted()
                break
            except FetchError as exc:
                if attempt == len(CLONE_PAUSES) or not refused(url, str(exc)):
                    failed = {"status": "clone_failed", "error": str(exc)}
                    return [(j, failed, []) for j in to_extract[url]], time.monotonic() - started
                end_clone()  # let the pause pass with no slot held, then queue again
                start_clone()
        results = []
        by_folder: dict[str | None, Any] = {}  # many registry entries can share one folder
        try:
            for j in to_extract[url]:
                if j.subfolder not in by_folder:
                    try:
                        by_folder[j.subfolder] = extract(path, url, commit, j.subfolder)
                    except ParseFailed as exc:  # the child already named the error type
                        by_folder[j.subfolder] = str(exc)
                        _log(f"extract failed for {url}: {by_folder[j.subfolder]}")
                    except Exception as exc:  # one odd repo must not sink the whole run
                        by_folder[j.subfolder] = f"{type(exc).__name__}: {exc}"
                        _log(f"extract failed for {url}: {by_folder[j.subfolder]}")
                ex = by_folder[j.subfolder]
                if isinstance(ex, str):
                    failed = {"status": "extract_failed", "commit": commit, "error": ex}
                    results.append((j, failed, []))
                    continue
                status = "ok" if ex.files_scanned else "no_supported_source"
                info = {"status": status, "commit": commit, "files_scanned": ex.files_scanned}
                results.append((j, info, ex.tools))  # the same list for every job on the folder
        finally:
            if Path(path).resolve().is_relative_to(Path(cache).resolve()):
                shutil.rmtree(path, ignore_errors=True)  # keep runner disk usage flat
        return results, time.monotonic() - started

    batches = []
    skipped = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, url): url for url in sorted(to_extract)}
        for done, future in enumerate(as_completed(futures), 1):
            outcome = future.result()
            if outcome is None:
                skipped += 1
            else:
                batch, seconds = outcome
                batches.append(batch)
                if seconds >= SLOW_REPO_SECONDS:
                    _log(f"slow repo {futures[future]} took {seconds:.0f}s")
            if done % PROGRESS_EVERY == 0 or done == len(futures):
                room = _room(sources.disk_free(cache))
                _log(f"extracted {done - skipped}/{len(futures)} repos, {room}")
    if skipped:
        _log(f"time budget reached, {skipped} repos left pending for the next run")
    tried = [b for b in batches if b]
    lost = sum(1 for b in tried if b[0][1]["status"] == "clone_failed")
    if len(tried) >= MIN_CLONES_CHECKED and lost / len(tried) > MAX_CLONE_FAILURES:
        raise RuntimeError(f"{lost} of {len(tried)} clones failed, so the last data is kept")
    fresh: dict[str, tuple[dict, int | None]] = {}
    fresh_group: dict[tuple[str, str | None], int] = {}
    for batch in batches:
        for j, info, tools in batch:
            folder = (j.repo_url, j.subfolder)
            if tools and folder not in fresh_group:
                fresh_group[folder] = len(groups)
                groups.append([_redacted(t) for t in tools])
            fresh[j.key] = (info, fresh_group.get(folder) if tools else None)

    state_jobs: dict[str, dict] = {}
    entries: list[tuple[str, int]] = []  # (server name, tool group) in output order
    reused = 0
    for job in jobs:
        base = {"repo_url": job.repo_url, "subfolder": job.subfolder}
        if job.repo_url is None:
            state_jobs[job.key] = {**base, "status": "no_repo", "tools": 0}
            continue
        sha, err = heads[job.repo_url]
        if job.key in fresh:
            info, gid = fresh[job.key]
            prev = prev_jobs.get(job.key)
            kept = prev_group.get(job.key)
            # A failed clone hides nothing that the last good scan showed.
            if (
                info["status"] == "clone_failed"
                and kept is not None
                and _keeps_stale_tools(prev, now)
            ):
                since = prev.get("stale_since") if prev["status"] == "stale" else None
                info = {
                    "status": "stale",
                    "commit": prev.get("commit"),
                    "error": info["error"],
                    "stale_since": since or now,
                }
                gid = kept
        elif sha and reusable(job):
            reused += 1
            kept = ("status", "commit", "files_scanned")
            info = {k: v for k, v in prev_jobs[job.key].items() if k in kept}
            gid = prev_group.get(job.key)
        elif job.repo_url in to_extract:  # ran out of time before this repo started
            prev = prev_jobs.get(job.key, {})
            info = {"status": "pending", "commit": prev.get("commit")}
            gid = prev_group.get(job.key)
        elif _keeps_stale_tools(prev_jobs.get(job.key), now):
            prev = prev_jobs[job.key]
            since = prev.get("stale_since") if prev["status"] == "stale" else None
            info = {
                "status": "stale",
                "commit": prev.get("commit"),
                "error": err,
                "stale_since": since or now,
            }
            gid = prev_group.get(job.key)
        else:
            info, gid = {"status": "unreachable", "error": err}, None
        count = len(groups[gid]) if gid is not None else 0
        state_jobs[job.key] = {**base, **info, "tools": count}
        if count:
            entries.append((job.key, gid))

    # Score each distinct tool list once, then hand the records to every server that uses it.
    used = sorted({gid for _, gid in entries})
    for gid in used:
        groups[gid].sort(key=Tool.sort_key)
    unique_tools = [t for gid in used for t in groups[gid]]
    total = sum(len(groups[gid]) for _, gid in entries)
    try:
        previous_scores = _previous_scores(prev_dir, fingerprint) if prev_dir else {}
    except (OSError, ValueError, KeyError, TypeError) as exc:  # a damaged cache only costs time
        _log(f"previous scores unreadable, scoring every tool: {exc}")
        previous_scores = {}
    _log(f"scoring {len(unique_tools)} distinct tools behind {total} server tools")
    scored = _score_with_reuse(unique_tools, model, previous_scores)
    del previous_scores
    # Verdicts are stored with each record, so only new or changed medium flags are read.
    read, problem = apply_second_stage(unique_tools, scored, second_stage)
    if problem:
        _log(f"second stage unavailable, every medium flag stays counted: {problem}")
    elif second_stage is not None:
        _log(f"second stage read {read} medium flags")
    records: dict[int, list[dict]] = {}
    begin = 0
    for gid in used:
        records[gid] = scored[begin : begin + len(groups[gid])]
        begin += len(groups[gid])
    flagged_at = {
        gid: [i for i, r in enumerate(records[gid]) if r["level"] in PUBLISHED] for gid in used
    }

    def flagged_out() -> Iterable[dict]:
        """Flagged rows in the per-server order the public file has always used."""
        for name, gid in entries:
            at = flagged_at[gid]
            named = (records[gid][i] | {"server_name": name} for i in at)
            yield from _flagged((groups[gid][i] for i in at), named)

    _log("writing outputs")
    then_flags = _previous_flag_ids(prev_dir / "findings.jsonl.gz") if prev_dir else set()

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    write_gz_jsonl(
        out / "servers.jsonl.gz", (s.to_dict() for s in sorted(servers, key=lambda s: s.name))
    )
    _write_cache(out, entries, used, groups, records, fingerprint)
    write_gz_jsonl(out / "flagged.jsonl.gz", flagged_out())
    write_json(out / "state.json", {"extractor_version": EXTRACTOR_VERSION, "jobs": state_jobs})

    # Every server on a tool list sees the same records, so each list is counted once and
    # weighted by its servers. Walking every server and tool took tens of millions of steps.
    servers_on: Counter[int] = Counter(gid for _, gid in entries)
    last_seen = {gid: n for n, (_, gid) in enumerate(entries)}
    levels: Counter[str] = Counter()
    now_flags: set[str] = set()
    distinct: dict[tuple, str] = {}
    resolved = 0
    per_repo: dict[str, dict] = defaultdict(lambda: {"servers": set(), "tools": set()})
    repos_of: dict[int, set[str]] = {}
    for gid in sorted(used, key=last_seen.__getitem__):  # later servers win, as before
        weight = servers_on[gid]
        repos_of[gid] = set()
        for r, t in zip(records[gid], groups[gid], strict=True):
            levels[r["level"]] += weight
            distinct[(r["repo_url"], r["path"], r["line"], r["name"])] = r["level"]
            resolved += t.description_resolved * weight
            per_repo[t.repo_url]["tools"].add((t.path, t.line, t.name))
            repos_of[gid].add(t.repo_url)
    for name, gid in entries:
        for url in repos_of[gid]:
            per_repo[url]["servers"].add(name)
        for i in flagged_at[gid]:
            if records[gid][i]["level"] in FLAGGED:
                now_flags.add(_flag_id(records[gid][i] | {"server_name": name}))
    unique_levels = Counter(distinct.values())
    largest = sorted(
        (
            {"repo_url": url, "servers": len(v["servers"]), "tools": len(v["tools"])}
            for url, v in per_repo.items()
        ),
        key=lambda r: (-r["tools"], r["repo_url"]),
    )[:LARGEST_REPOS]
    summary = {
        "generated_at": now,
        "extractor_version": EXTRACTOR_VERSION,
        "model_version": getattr(model, "version", None),
        "second_stage_version": getattr(second_stage, "version", None),
        "servers": len(servers),
        "servers_with_repo": sum(1 for s in servers if s.repo_url),
        "jobs": dict(sorted(Counter(j["status"] for j in state_jobs.values()).items())),
        "repos_checked": len(urls),
        "repos_cloned": len(to_extract),
        "jobs_reused": reused,
        "tools": total,
        "tools_unique": sum(len(v["tools"]) for v in per_repo.values()),
        "resolved_share": round(resolved / total, 4) if total else None,
        "levels": {k: levels[k] for k in ("high", "medium", "watch", "low", "none")},
        "flagged_unique": {k: unique_levels[k] for k in ("high", "medium", "watch")},
        "new_flags": sorted(now_flags - then_flags) if prev_dir else [],
        "cleared_flags": sorted(then_flags - now_flags) if prev_dir else [],
        "largest_repos": largest,
    }
    write_json(out / "summary.json", summary)

    history_file = prev_dir / "history.jsonl" if prev_dir else None
    history = (
        history_file.read_text().splitlines() if history_file and history_file.exists() else []
    )
    skip = ("new_flags", "cleared_flags", "largest_repos")
    entry = {k: v for k, v in summary.items() if k not in skip}
    entry |= {
        "new_flags": len(summary["new_flags"]),
        "cleared_flags": len(summary["cleared_flags"]),
    }
    history.append(json.dumps(entry, sort_keys=True))
    (out / "history.jsonl").write_text("\n".join(history) + "\n")
    return summary
