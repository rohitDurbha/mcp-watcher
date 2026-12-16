"""The daily run installs exact library versions, so an upstream release cannot change results."""

import pickletools
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _pins() -> dict[str, str]:
    pins = {}
    for line in (ROOT / "constraints.txt").read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, sep, version = line.partition("==")
            assert sep, f"constraint is not an exact pin: {line}"
            pins[name.strip().lower().replace("_", "-")] = version.strip()
    return pins


def _pickled_sklearn_versions(path: Path) -> set[str]:
    """Every scikit-learn version string recorded inside a pickle, read without loading it."""
    versions, previous = set(), None
    for _op, arg, _pos in pickletools.genops(path.read_bytes()):
        if previous == "_sklearn_version" and isinstance(arg, str):
            versions.add(arg)
        if isinstance(arg, str):
            previous = arg
    return versions


def test_every_runtime_dependency_is_pinned():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    extras = project["optional-dependencies"]
    wanted = project["dependencies"] + extras["ml"] + extras["context"]
    names = {re.split(r"[<>=!~ \[]", req, maxsplit=1)[0].lower() for req in wanted}
    assert names - _pins().keys() == set()


def test_scikit_learn_pin_matches_the_deployed_model():
    versions = _pickled_sklearn_versions(ROOT / "models" / "watcher-lr-2.pkl")
    assert versions == {_pins()["scikit-learn"]}


def test_workflows_install_with_the_constraints():
    for name in ("daily.yml", "pages.yml", "ci.yml"):
        text = (ROOT / ".github" / "workflows" / name).read_text()
        installs = [line for line in text.splitlines() if "pip install -e" in line]
        assert installs, name
        assert all("-c constraints.txt" in line for line in installs), name


def test_daily_run_uses_a_complete_second_stage_head():
    import json

    daily = (ROOT / ".github" / "workflows" / "daily.yml").read_text()
    head = ROOT / re.search(r"--second-stage (\S+)", daily).group(1)
    data = json.loads(head.read_text())
    assert len(data["coef"]) == 384  # the vector size of multilingual-e5-small
    assert re.fullmatch(r"[0-9a-f]{40}", data["encoder"]["revision"])
    assert sorted(data["encoder"]["files"]) == ["onnx/model.onnx", "tokenizer.json"]
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in data["encoder"]["files"].values())
    assert str(head.relative_to(ROOT)) in daily.split("key: encoder-")[1].splitlines()[0]
