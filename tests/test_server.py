import asyncio
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_watcher.extract import extract_repo
from mcp_watcher.model import WatcherModel
from mcp_watcher.scoring import score_tools
from mcp_watcher.server import (
    DESCRIPTION_LIMIT,
    Data,
    build_server,
    check_server,
    normalize_repo,
    scan_summary,
    search_flags,
)

SITE = Path(__file__).parent / "fixtures" / "site_data"
ROOT = Path(__file__).parents[1]


@pytest.fixture
def data():
    return Data(str(SITE))


def test_check_server_by_registry_name_splits_counted_watch_and_cleared(data):
    out = check_server(data, "io.github.acme/weather")
    assert out["data_date"] == "2026-11-30T09:00:00Z"
    assert out["matched"] == 1
    (result,) = out["results"]
    assert result["highest_level"] == "high"
    assert [f["tool"] for f in result["flags"]] == ["get_forecast"]
    assert result["flags"][0]["evidence"][0]["evidence"] == "~/.ssh/id_rsa"
    assert result["flags"][0]["servers"] == 2
    assert [f["tool"] for f in result["watch"]] == ["get_alerts"]
    assert result["cleared_by_review"] == []
    assert "not a verdict" in out["note"]


@pytest.mark.parametrize(
    "query",
    [
        "https://github.com/beta/notes",
        "github.com/Beta/Notes/",
        "http://www.github.com/beta/notes.git",
    ],
)
def test_check_server_matches_repository_urls_in_any_common_form(data, query):
    out = check_server(data, query)
    assert [r["name"] for r in out["results"]] == ["io.github.beta/notes"]


@pytest.mark.parametrize("query", ["beta/notes", "Beta/Notes.git"])
def test_check_server_accepts_owner_and_repository_shorthand(data, query):
    out = check_server(data, query)
    assert [r["name"] for r in out["results"]] == ["io.github.beta/notes"]


@pytest.mark.parametrize(
    ("query", "names"),
    [
        ("https://github.com/delta/servers/tree/main/src/maps", ["io.github.delta/server-maps"]),
        (
            "https://github.com/delta/servers/blob/main/src/mail/index.ts#L12",
            ["io.github.delta/server-mail"],
        ),
        (
            "https://github.com/delta/servers/tree/main",
            ["io.github.delta/server-maps", "io.github.delta/server-mail"],
        ),
        (
            "https://github.com/delta/servers/tree/main/docs",
            ["io.github.delta/server-maps", "io.github.delta/server-mail"],
        ),
        ("https://github.com/beta/notes?tab=readme-ov-file", ["io.github.beta/notes"]),
    ],
)
def test_check_server_matches_links_to_a_folder_or_file_in_a_repository(data, query, names):
    out = check_server(data, query)
    assert [r["name"] for r in out["results"]] == names


def test_check_server_lists_every_entry_on_a_shared_repository(data):
    out = check_server(data, "https://github.com/acme/weather")
    assert [r["name"] for r in out["results"]] == [
        "io.github.acme/weather",
        "io.github.acme/weather-lite",
    ]
    assert out["results"][1]["watch"] == []


def test_check_server_keeps_flags_cleared_by_review_apart(data):
    (result,) = check_server(data, "io.github.gamma/files")["results"]
    assert result["flags"] == []
    (cleared,) = result["cleared_by_review"]
    assert cleared["dispute"]["status"] == "cleared"
    assert len(cleared["description"]) == DESCRIPTION_LIMIT + len(" ...")


def test_check_server_falls_back_to_part_of_a_name_and_respects_the_limit(data):
    out = check_server(data, "weather", limit=1)
    assert out["matched"] == 2
    assert len(out["results"]) == 1


def test_check_server_reports_no_match_and_rejects_an_empty_query(data):
    out = check_server(data, "io.github.nobody/nothing")
    assert out["results"] == [] and out["matched"] == 0
    assert "No registry entry matched" in out["note"]
    with pytest.raises(ToolError):
        check_server(data, "  ")


def test_search_flags_hides_the_watch_tier_unless_asked(data):
    assert [f["tool"] for f in search_flags(data)["results"]] == ["get_forecast", "read_key"]
    names = [f["tool"] for f in search_flags(data, include_watch=True)["results"]]
    assert names == ["get_forecast", "read_key", "get_alerts"]
    assert [f["tool"] for f in search_flags(data, level="watch")["results"]] == ["get_alerts"]


def test_search_flags_matches_rules_and_evidence_text(data):
    out = search_flags(data, query="id_rsa")
    assert [f["tool"] for f in out["results"]] == ["get_forecast"]
    assert search_flags(data, query="ssh-keys")["matched"] == 2
    with pytest.raises(ToolError):
        search_flags(data, level="severe")


def test_scan_summary_returns_the_headline_numbers(data):
    out = scan_summary(data)
    assert out["generated_at"] == "2026-11-30T09:00:00Z"
    assert out["flagged_unique"] == 1
    assert "jobs" not in out


def test_data_is_cached_until_the_ttl_passes(tmp_path):
    (tmp_path / "summary.json").write_text('{"generated_at": "one"}')
    now = [0.0]
    data = Data(str(tmp_path), ttl=10, clock=lambda: now[0])
    assert data.summary()["generated_at"] == "one"
    (tmp_path / "summary.json").write_text('{"generated_at": "two"}')
    now[0] = 5
    assert data.summary()["generated_at"] == "one"
    now[0] = 11
    assert data.summary()["generated_at"] == "two"


def test_data_keeps_the_last_good_copy_when_a_refresh_fails(tmp_path):
    summary = tmp_path / "summary.json"
    summary.write_text('{"generated_at": "one"}')
    now = [0.0]
    data = Data(str(tmp_path), ttl=10, retry=3, clock=lambda: now[0])
    assert data.summary()["generated_at"] == "one"
    summary.write_text("{not json")
    now[0] = 11
    assert data.summary()["generated_at"] == "one"
    summary.write_text('{"generated_at": "two"}')
    now[0] = 13
    assert data.summary()["generated_at"] == "one"
    now[0] = 15
    assert data.summary()["generated_at"] == "two"


def test_data_reports_a_tool_error_when_nothing_could_be_read(tmp_path):
    data = Data(str(tmp_path / "missing"))
    with pytest.raises(ToolError, match=r"summary\.json"):
        data.summary()
    with pytest.raises(ToolError, match=r"servers\.json"):
        check_server(data, "io.github.acme/weather")


def test_data_builds_the_server_rows_once_per_download(tmp_path):
    (tmp_path / "servers.json").write_text('{"columns": ["name"], "rows": [["a"], ["b"]]}')
    now = [0.0]
    data = Data(str(tmp_path), ttl=10, clock=lambda: now[0])
    first = data.servers()
    assert first == [{"name": "a"}, {"name": "b"}]
    assert data.servers() is first
    (tmp_path / "servers.json").write_text('{"columns": ["name"], "rows": [["c"]]}')
    now[0] = 11
    assert data.servers() == [{"name": "c"}]


def test_normalize_repo():
    assert normalize_repo("HTTPS://GitHub.com/A/B.git/") == "github.com/a/b"


def test_every_tool_declares_all_four_hints_as_read_only():
    tools = asyncio.run(build_server(str(SITE)).list_tools())
    assert {t.name for t in tools} == {"check_server", "search_flags", "scan_summary"}
    for tool in tools:
        hints = tool.annotations.model_dump(by_alias=True, exclude_none=True)
        assert hints["readOnlyHint"] is True
        assert hints["destructiveHint"] is False
        assert hints["idempotentHint"] is True
        assert hints["openWorldHint"] is False


def test_tool_calls_return_the_same_answer_as_the_functions():
    server = build_server(str(SITE))
    result = asyncio.run(server.call_tool("scan_summary", {}))
    assert "2026-11-30T09:00:00Z" in str(result)


def test_the_server_passes_its_own_scan():
    found = extract_repo(ROOT, repo_url="local", commit="local", subfolder="src/mcp_watcher")
    tools = [t for t in found.tools if t.path == "src/mcp_watcher/server.py"]
    assert {t.name for t in tools} == {"check_server", "search_flags", "scan_summary"}
    assert all(t.description for t in tools)
    model = WatcherModel.load(ROOT / "models" / "watcher-lr-2.pkl")
    for record in score_tools(tools, model):
        assert record["level"] in ("none", "low"), record
