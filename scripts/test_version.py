"""Tests for scripts/version.py: one version across every package (#139 follow-up)."""

import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("version_script", ROOT / "scripts" / "version.py")
assert _spec and _spec.loader
version = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(version)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for rel in [*version.PYPROJECTS, *version.PACKAGE_JSONS, "CHANGELOG.md"]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


def test_this_repo_agrees() -> None:
    assert version.problems() == []


def test_set_writes_every_package(repo: Path) -> None:
    version.set_version("9.9.9", repo)
    assert set(version.read_versions(repo).values()) == {"9.9.9"}
    # only the version line changes
    before = (ROOT / "apps/web/package.json").read_text().splitlines()
    after = (repo / "apps/web/package.json").read_text().splitlines()
    changed = [b for a, b in zip(before, after, strict=True) if a != b]
    assert changed == ['  "version": "9.9.9",']


def test_one_drifted_package_fails(repo: Path) -> None:
    path = repo / "providers/stt-whisper/pyproject.toml"
    path.write_text(version.PY_VERSION.sub('version = "0.1.0"', path.read_text(), count=1))
    found = version.problems(repo)
    assert found[0] == "Packages disagree on the version:"
    assert "  providers/stt-whisper/pyproject.toml: 0.1.0" in found


def test_missing_changelog_entry_fails(repo: Path) -> None:
    version.set_version("9.9.9", repo)
    assert version.problems(repo) == ["CHANGELOG.md has no `## [9.9.9]` entry."]


def test_tag_must_match(repo: Path) -> None:
    current = version.read_versions(repo)["packages/core/pyproject.toml"]
    assert version.problems(repo, tag=f"v{current}") == []
    assert version.problems(repo, tag="v0.0.1") == [
        f"Tag v0.0.1 does not match the packages' version {current} (expected v{current})."
    ]


def test_set_rejects_a_non_semver() -> None:
    with pytest.raises(SystemExit):
        version.set_version("0.8")
