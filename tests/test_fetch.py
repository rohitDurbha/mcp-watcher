import pytest

from mcp_watcher.fetch import normalize_repo_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://github.com/acme/weather", ("https://github.com/acme/weather", None)),
        ("https://github.com/acme/weather.git", ("https://github.com/acme/weather", None)),
        ("https://github.com/Acme/Weather/", ("https://github.com/acme/weather", None)),
        (
            "https://github.com/acme/mono/tree/main/servers/a",
            ("https://github.com/acme/mono", "servers/a"),
        ),
        ("http://github.com/acme/weather", ("https://github.com/acme/weather", None)),
        ("https://gitlab.com/group/sub/proj", ("https://gitlab.com/group/sub/proj", None)),
    ],
)
def test_normalize_accepts_known_hosts(raw, expected):
    assert normalize_repo_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "file:///etc/passwd",
        "git@github.com:acme/weather.git",
        "https://evil.example.com/acme/weather",
        "https://github.com/acme",
        "https://github.com/acme/weather/tree/main/../../etc",
        "",
    ],
)
def test_normalize_rejects_unsafe_or_unknown(raw):
    assert normalize_repo_url(raw) is None


class _Ran:
    def __init__(self, stdout="a" * 40 + "\tHEAD\n"):
        self.calls = []
        self.stdout = stdout

    def __call__(self, argv, **kwargs):
        import subprocess

        self.calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout=self.stdout, stderr="")


def test_commit_check_uses_a_short_timeout(monkeypatch):
    from mcp_watcher import fetch

    ran = _Ran()
    monkeypatch.setattr(fetch.subprocess, "run", ran)
    assert fetch.remote_head("https://github.com/acme/weather") == "a" * 40
    assert ran.calls[0][1]["timeout"] == fetch.LS_REMOTE_TIMEOUT < fetch.CLONE_TIMEOUT


def _oid(n: int) -> str:
    return f"{n:040x}"


class _GraphQL:
    """Answers batched commit queries from a fixed table, without any network."""

    def __init__(self, table, fail=0, status=None):
        self.table = table
        self.fail = fail
        self.status = status
        self.queries: list[str] = []

    def __call__(self, body: bytes, token: str) -> bytes:
        import json
        import re
        import urllib.error

        assert token == "t"
        query = json.loads(body)["query"]
        self.queries.append(query)
        if self.status:
            raise urllib.error.HTTPError("u", self.status, "limited", None, None)
        if self.fail:
            self.fail -= 1
            raise OSError("reset")
        data = {}
        for alias, owner, name in re.findall(
            r'(r\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\)', query
        ):
            oid = self.table.get(f"{owner}/{name}")
            data[alias] = (
                None if oid is None else {"defaultBranchRef": oid and {"target": {"oid": oid}}}
            )
        return json.dumps({"data": data}).encode()


def test_github_heads_batches_and_leaves_out_what_it_cannot_answer():
    from mcp_watcher import fetch

    table = {f"o/r{i}": _oid(i + 1) for i in range(150)}
    table["o/empty"] = ""  # an empty repository has no default branch
    api = _GraphQL(table)
    urls = [f"https://github.com/o/r{i}" for i in range(150)] + [
        "https://github.com/o/empty",
        "https://github.com/o/gone",
        "https://gitlab.com/g/p",
    ]
    heads = fetch.github_heads(urls, "t", post=api, workers=1)
    assert heads == {f"https://github.com/o/r{i}": _oid(i + 1) for i in range(150)}
    assert len(api.queries) == 2  # 152 GitHub repositories at a hundred per request
    assert all("gitlab" not in q for q in api.queries)


def test_github_heads_retries_once_then_gives_up_on_a_chunk():
    from mcp_watcher import fetch

    urls = ["https://github.com/o/a"]
    assert fetch.github_heads(urls, "t", post=_GraphQL({"o/a": _oid(1)}, fail=1)) == {
        urls[0]: _oid(1)
    }
    assert fetch.github_heads(urls, "t", post=_GraphQL({"o/a": _oid(1)}, fail=2)) == {}


def test_github_heads_stops_asking_after_a_rate_limit():
    from mcp_watcher import fetch

    api = _GraphQL({}, status=403)
    urls = [f"https://github.com/o/r{i}" for i in range(250)]
    assert fetch.github_heads(urls, "t", post=api, workers=1) == {}
    assert len(api.queries) == 1


def test_github_heads_escapes_names_in_the_query():
    from mcp_watcher import fetch

    query = fetch._heads_query([("acme", "weather.mcp")])
    assert 'repository(owner: "acme", name: "weather.mcp")' in query
