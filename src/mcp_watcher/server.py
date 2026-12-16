"""MCP server that answers questions from the published MCP Watcher results.

It only reads the JSON files the public site already serves, so it never clones, runs or
contacts the servers it reports on. Every tool is read-only and returns the same answer for
the same published snapshot.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

DEFAULT_DATA = "https://rohitdurbha.github.io/mcp-watcher/data"
CACHE_SECONDS = 3600
RETRY_SECONDS = 300
LEVELS = ("none", "low", "watch", "medium", "high")
COUNTED = ("medium", "high")
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
DESCRIPTION_LIMIT = 600
NOTE = (
    "Levels are automated risk signals from reading tool descriptions. They are not a "
    "verdict about a server or its author. Each flag lists the exact text that raised it and "
    "a link to the source line, and authors can dispute a result on the project's issue tracker."
)


class Data:
    """The site's JSON files, from a URL or a local folder, cached for an hour.

    When a refresh fails, the last copy that was read keeps answering and the next attempt
    waits for `retry` seconds, so a short outage of the site does not break every lookup.
    """

    def __init__(
        self,
        source: str,
        *,
        ttl: float = CACHE_SECONDS,
        retry: float = RETRY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.source = source.rstrip("/")
        self.ttl = ttl
        self.retry = retry
        self.clock = clock
        self._cache: dict[str, tuple[float, Any]] = {}
        self._servers: tuple[Any, list[dict]] | None = None

    def _read(self, name: str) -> Any:
        if self.source.startswith(("http://", "https://")):
            response = httpx.get(f"{self.source}/{name}.json", timeout=30, follow_redirects=True)
            response.raise_for_status()
            return response.json()
        return json.loads((Path(self.source) / f"{name}.json").read_text())

    def get(self, name: str) -> Any:
        now = self.clock()
        hit = self._cache.get(name)
        if hit is not None and now <= hit[0]:
            return hit[1]
        try:
            value = self._read(name)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            if hit is None:
                raise ToolError(
                    f"The published scan data could not be read ({name}.json): {exc}"
                ) from exc
            self._cache[name] = (now + self.retry, hit[1])
            return hit[1]
        self._cache[name] = (now + self.ttl, value)
        return value

    def servers(self) -> list[dict]:
        table = self.get("servers")
        if self._servers is None or self._servers[0] is not table:
            rows = [dict(zip(table["columns"], row, strict=True)) for row in table["rows"]]
            self._servers = (table, rows)
        return self._servers[1]

    def flags(self) -> list[dict]:
        return self.get("flags")

    def summary(self) -> dict:
        return self.get("summary")


def normalize_repo(url: str) -> str:
    url = url.strip().lower().removesuffix("/").removesuffix(".git")
    for prefix in ("https://", "http://", "www."):
        url = url.removeprefix(prefix)
    return url


def repo_and_path(query: str) -> tuple[str, str]:
    """Split a repository link into the normalized repository and a folder inside it.

    Accepts links to a folder or file such as github.com/o/r/tree/main/src/x, strips query
    strings and line anchors, and reads a bare owner/repo as a GitHub repository.
    """
    url = normalize_repo(query.split("#", 1)[0].split("?", 1)[0])
    parts = url.split("/")
    for i in range(3, len(parts) - 1):
        if parts[i] in ("tree", "blob"):
            return "/".join(parts[:i]), "/".join(parts[i + 2 :])
    if len(parts) == 2 and "." not in parts[0] and all(parts):
        return f"github.com/{url}", ""
    return url, ""


def _in_folder(path: str, subfolder: str) -> bool:
    folder = subfolder.strip("/").lower()
    return path == folder or path.startswith(f"{folder}/")


def _match_repo(servers: list[dict], query: str) -> list[dict]:
    repo, path = repo_and_path(query)
    matches = [s for s in servers if s["repo_url"] and normalize_repo(s["repo_url"]) == repo]
    inside = [s for s in matches if s["subfolder"] and _in_folder(path, s["subfolder"])]
    if inside:
        deepest = max(len(s["subfolder"].strip("/")) for s in inside)
        return [s for s in inside if len(s["subfolder"].strip("/")) == deepest]
    return matches


def _cleared(flag: dict) -> bool:
    return flag.get("dispute", {}).get("status") == "cleared"


def flag_view(flag: dict) -> dict:
    """The parts of a flag a person needs to judge it, with long text shortened."""
    description = flag.get("description") or ""
    if len(description) > DESCRIPTION_LIMIT:
        description = description[:DESCRIPTION_LIMIT] + " ..."
    view = {
        "id": flag["id"],
        "tool": flag["name"],
        "level": flag["level"],
        "repo_url": flag["repo_url"],
        "source_url": flag["source_url"],
        "description": description,
        "evidence": [
            {
                k: f.get(k)
                for k in ("rule", "signal", "severity", "message", "detail", "evidence", "field")
            }
            for f in sorted(
                flag.get("findings", []), key=lambda f: SEVERITY_ORDER.get(f.get("severity"), 3)
            )
        ],
        "model_score": (flag.get("model") or {}).get("score"),
        "second_stage_agrees": (flag.get("second_stage") or {}).get("agrees"),
        "servers": len(flag.get("servers", [])),
    }
    if flag.get("dispute"):
        view["dispute"] = flag["dispute"]
    return view


def _rank(flag: dict) -> tuple:
    return (-LEVELS.index(flag["level"]), flag["repo_url"], flag["name"])


def check_server(data: Data, query: str, limit: int = 5) -> dict:
    query = query.strip()
    if not query:
        raise ToolError("query must name a registry entry or a repository URL")
    servers = data.servers()
    wanted = query.lower()
    matches = [s for s in servers if s["name"].lower() == wanted]
    if not matches:
        matches = _match_repo(servers, query)
    if not matches:
        matches = [
            s for s in servers if wanted in s["name"].lower() or wanted in s["title"].lower()
        ]
    total = len(matches)
    matches = matches[: max(1, min(limit, 20))]

    names = {s["name"] for s in matches}
    by_server: dict[str, list[dict]] = {name: [] for name in names}
    for flag in data.flags():
        for name in names.intersection(flag.get("servers", [])):
            by_server[name].append(flag)

    results = []
    for s in matches:
        flags = sorted(by_server[s["name"]], key=_rank)
        results.append(
            {
                "name": s["name"],
                "title": s["title"],
                "repo_url": s["repo_url"],
                "subfolder": s["subfolder"],
                "scan_status": s["status"],
                "tools_scanned": s["tools"],
                "flag_count": s["flags"],
                "highest_level": s["level"],
                "flags": [flag_view(f) for f in flags if f["level"] in COUNTED and not _cleared(f)],
                "watch": [flag_view(f) for f in flags if f["level"] == "watch"],
                "cleared_by_review": [flag_view(f) for f in flags if _cleared(f)],
            }
        )
    return {
        "data_date": data.summary().get("generated_at"),
        "matched": total,
        "results": results,
        "note": NOTE if results else "No registry entry matched that name or repository.",
    }


def search_flags(
    data: Data,
    query: str = "",
    level: str | None = None,
    include_watch: bool = False,
    limit: int = 20,
) -> dict:
    if level is not None and level not in LEVELS:
        raise ToolError(f"level must be one of {', '.join(LEVELS)}")
    wanted = query.strip().lower()
    hits = []
    for flag in data.flags():
        if level is not None and flag["level"] != level:
            continue
        if level is None and flag["level"] == "watch" and not include_watch:
            continue
        if wanted:
            text = " ".join(
                [flag["name"], flag["repo_url"], flag.get("description") or ""]
                + [f.get("rule") or "" for f in flag.get("findings", [])]
                + [f.get("evidence") or "" for f in flag.get("findings", [])]
            ).lower()
            if wanted not in text:
                continue
        hits.append(flag)
    hits.sort(key=_rank)
    return {
        "data_date": data.summary().get("generated_at"),
        "matched": len(hits),
        "results": [flag_view(f) for f in hits[: max(1, min(limit, 100))]],
        "note": NOTE,
    }


def scan_summary(data: Data) -> dict:
    summary = data.summary()
    keys = (
        "generated_at",
        "servers",
        "servers_with_repo",
        "repos_checked",
        "tools",
        "tools_unique",
        "flagged_unique",
        "levels",
        "new_flags",
        "cleared_flags",
        "model_version",
        "second_stage_version",
        "extractor_version",
    )
    return {k: summary.get(k) for k in keys} | {"note": NOTE}


def build_server(source: str | None = None) -> MCPServer:
    data = Data(source or os.environ.get("MCP_WATCHER_DATA", DEFAULT_DATA))
    mcp = MCPServer(
        "mcp-watcher",
        title="MCP Watcher",
        instructions=(
            "Look up the daily MCP Watcher scan of the official MCP registry before installing "
            "or trusting a server. Start with check_server for a specific server."
        ),
        website_url="https://rohitdurbha.github.io/mcp-watcher/",
    )

    @mcp.tool(
        name="check_server",
        title="Check an MCP server",
        annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
        ),
    )
    def check_server_tool(query: str, limit: int = 5) -> dict:
        """Look up a server from the official MCP registry in the latest MCP Watcher scan.

        Args:
            query: Registry name such as io.github.owner/server, a repository URL or
                owner/repo, a link to a folder or file in a repository, or part of a name
                or title.
            limit: Most registry entries to return, from 1 to 20.

        Returns the scan status, how many tools were read, and each risk flag with the
        exact text that raised it and a link to the source line.
        """
        return check_server(data, query, limit)

    @mcp.tool(
        name="search_flags",
        title="Search risk flags",
        annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
        ),
    )
    def search_flags_tool(
        query: str = "", level: str | None = None, include_watch: bool = False, limit: int = 20
    ) -> dict:
        """Search flagged tools in the latest MCP Watcher scan.

        Args:
            query: Words to find in the tool name, repository, description, rule or evidence.
            level: Only return flags at this level, one of high, medium or watch.
            include_watch: Also return watch tier flags, which are listed for review and
                not counted.
            limit: Most flags to return, from 1 to 100.
        """
        return search_flags(data, query, level, include_watch, limit)

    @mcp.tool(
        name="scan_summary",
        title="Latest scan summary",
        annotations=ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
        ),
    )
    def scan_summary_tool() -> dict:
        """Totals from the latest MCP Watcher scan, with the date the data was produced."""
        return scan_summary(data)

    return mcp


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
