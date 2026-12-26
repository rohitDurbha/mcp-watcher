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


def _git_plain(*args, cwd=None):
    import subprocess

    env_args = [
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "-c",
        "core.hooksPath=/dev/null",
    ]
    subprocess.run(["git", *env_args, *args], cwd=cwd, check=True, capture_output=True)


def _repo_with_assets(root):
    """A repository with code in three languages, manifests and files no extractor reads."""
    import shutil
    from pathlib import Path

    fixtures = Path(__file__).parent / "fixtures"
    src = root / "src"
    shutil.copytree(fixtures / "ts", src / "web")
    shutil.copytree(fixtures / "python3", src / "py")
    shutil.copytree(fixtures / "go", src / "go")
    shutil.copytree(fixtures / "manifest", src / "manifest")
    (src / "assets").mkdir()
    (src / "assets" / "logo.png").write_bytes(b"\x89PNG" + b"\0" * 4096)
    (src / "README.md").write_text("# demo\n")
    (src / "data.csv").write_text("a,b\n1,2\n")
    _git_plain("init", "-q", "-b", "main", str(src))
    _git_plain("add", "-A", cwd=src)
    _git_plain("commit", "-q", "-m", "init", cwd=src)
    return src


def test_checkout_patterns_cover_every_file_an_extractor_reads():
    from fnmatch import fnmatch

    from mcp_watcher.extract import _LANGS, CHECKOUT_PATTERNS, MAX_FILE_BYTES
    from mcp_watcher.extract.manifest import is_manifest
    from mcp_watcher.fetch import BLOB_LIMIT

    assert BLOB_LIMIT >= MAX_FILE_BYTES  # a file the extractor reads is never left behind

    names = [f"deep/dir/file{s}" for lang in _LANGS for s in lang.SUFFIXES]
    names += ["tools.json", "a/mcp-tools.json", "a/b/server_tools.json"]
    assert all(is_manifest(n.rsplit("/", 1)[-1]) for n in names[-3:])
    for name in names:
        assert any(fnmatch(name.rsplit("/", 1)[-1], p) for p in CHECKOUT_PATTERNS), name


def test_sparse_checkout_extracts_exactly_what_a_full_checkout_does(tmp_path):
    import subprocess

    from mcp_watcher.extract import CHECKOUT_PATTERNS, extract_repo
    from mcp_watcher.fetch import sparse_checkout

    src = _repo_with_assets(tmp_path)
    dest = tmp_path / "sparse"
    _git_plain("clone", "-q", "--no-checkout", str(src), str(dest))
    sparse_checkout(dest, CHECKOUT_PATTERNS)

    present = {
        p.relative_to(dest).as_posix()
        for p in dest.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
    assert "assets/logo.png" not in present
    assert "README.md" not in present and "data.csv" not in present
    assert {"web/server.ts", "py/fixture.py", "go/server.go", "manifest/tools.json"} <= present

    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=src, capture_output=True, text=True, check=True
    ).stdout.strip()
    full = extract_repo(src, repo_url="https://github.com/acme/demo", commit=commit)
    sparse = extract_repo(dest, repo_url="https://github.com/acme/demo", commit=commit)
    assert full.tools and sparse.tools == full.tools
    assert sparse.files_scanned == full.files_scanned
    for sub in ("manifest", "web"):
        a = extract_repo(src, repo_url="u", commit=commit, subfolder=sub)
        b = extract_repo(dest, repo_url="u", commit=commit, subfolder=sub)
        assert a.tools == b.tools


def test_sparse_checkout_never_fetches_a_blob_the_extractors_would_skip(tmp_path):
    """Seen on apomera/alloflow, where the checkout fetched 1,966 large bundles on demand.

    The promisor remote is a file URL here, which the safe git settings refuse. A checkout
    that tried to fetch a left out blob would therefore fail instead of finishing.
    """
    import subprocess

    from mcp_watcher.extract import CHECKOUT_PATTERNS, MAX_FILE_BYTES, extract_repo
    from mcp_watcher.fetch import BLOB_LIMIT, sparse_checkout

    src = _repo_with_assets(tmp_path)
    big = "// " + "x" * 80 + "\n"
    bundle = 'server.tool("bundled", "Never read because the file is too large.");\n'
    (src / "web" / "bundle.js").write_text(bundle + big * (BLOB_LIMIT // len(big) + 10))
    (src / "web" / "odd [name] *.js").write_text(big * (BLOB_LIMIT // len(big) + 10))
    (src / "web" / "small.js").write_text("// fits under the blob limit\n")
    assert (src / "web" / "bundle.js").stat().st_size > BLOB_LIMIT >= MAX_FILE_BYTES
    _git_plain("config", "uploadpack.allowFilter", "true", cwd=src)
    _git_plain("add", "-A", cwd=src)
    _git_plain("commit", "-q", "-m", "bundles", cwd=src)

    dest = tmp_path / "partial"
    _git_plain(
        "-c",
        "protocol.file.allow=always",
        "clone",
        "-q",
        "--no-checkout",
        f"--filter=blob:limit={BLOB_LIMIT}",
        f"file://{src}",
        str(dest),
    )
    sparse_checkout(dest, CHECKOUT_PATTERNS)

    assert (dest / "web" / "small.js").is_file()
    assert not (dest / "web" / "bundle.js").exists()
    assert not (dest / "web" / "odd [name] *.js").exists()
    missing = subprocess.run(
        ["git", "rev-list", "--objects", "--missing=print", "HEAD"],
        cwd=dest,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert sum(line.startswith("?") for line in missing.splitlines()) == 2

    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=src, capture_output=True, text=True, check=True
    ).stdout.strip()
    full = extract_repo(src, repo_url="https://github.com/acme/demo", commit=commit)
    sparse = extract_repo(dest, repo_url="https://github.com/acme/demo", commit=commit)
    assert full.tools and sparse.tools == full.tools
    assert sparse.files_scanned == full.files_scanned


def test_clone_with_patterns_asks_for_a_partial_sparse_clone(monkeypatch, tmp_path):
    from mcp_watcher import fetch

    ran = _Ran(stdout="c" * 40)
    monkeypatch.setattr(fetch.subprocess, "run", ran)
    fetch.clone("https://github.com/acme/weather", tmp_path, patterns=("*.py",))
    argv = [call[0] for call in ran.calls]
    assert f"--filter=blob:limit={fetch.BLOB_LIMIT}" in argv[0]
    assert "--no-checkout" in argv[0]
    assert argv[1][-4:] == ["rev-list", "--objects", "--missing=print", "HEAD"]
    assert argv[2][-3:] == ["set", "--no-cone", "--stdin"]
    assert ran.calls[2][1]["input"] == "*.py\n"
    assert argv[3][-3:] == ["read-tree", "-mu", "HEAD"]

    ran.calls.clear()
    fetch.clone("https://github.com/acme/other", tmp_path)
    assert not any("--filter" in a for a in ran.calls[0][0])
