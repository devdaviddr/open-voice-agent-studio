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


def test_set_a_release_candidate_writes_each_ecosystems_form(repo: Path) -> None:
    version.set_version("1.0.0-rc.1", repo)
    found = version.read_versions(repo)
    assert found["apps/web/package.json"] == "1.0.0-rc.1"
    assert found["packages/core/pyproject.toml"] == "1.0.0rc1"


def test_a_release_candidate_checks_out_with_its_tag(repo: Path) -> None:
    version.set_version("1.0.0-rc.1", repo)
    changelog = repo / "CHANGELOG.md"
    changelog.write_text(
        changelog.read_text().replace("## [", "## [1.0.0-rc.1] - 2026-12-20\n\n## [", 1)
    )
    assert version.problems(repo, tag="v1.0.0-rc.1") == []
    assert version.problems(repo, tag="v1.0.0rc1") == [
        "Tag v1.0.0rc1 does not match the packages' version 1.0.0-rc.1 (expected v1.0.0-rc.1)."
    ]
    assert version.problems(repo, tag="v1.0.0") != []


def test_a_release_candidate_needs_its_changelog_entry(repo: Path) -> None:
    version.set_version("1.0.0-rc.1", repo)
    assert version.problems(repo) == ["CHANGELOG.md has no `## [1.0.0-rc.1]` entry."]


def test_python_and_web_forms_must_name_the_same_release(repo: Path) -> None:
    version.set_version("1.0.0-rc.1", repo)
    path = repo / "providers/tts-kokoro/pyproject.toml"
    path.write_text(version.PY_VERSION.sub('version = "1.0.0rc2"', path.read_text(), count=1))
    found = version.problems(repo)
    assert found[0] == "Packages disagree on the version:"
    assert "  providers/tts-kokoro/pyproject.toml: 1.0.0rc2" in found


@pytest.mark.parametrize(
    ("semver", "pep440"),
    [
        ("0.9.0", "0.9.0"),
        ("1.0.0-rc.1", "1.0.0rc1"),
        ("1.0.0-beta.2", "1.0.0b2"),
        ("1.0.0-alpha.3", "1.0.0a3"),
    ],
)
def test_forms_round_trip(semver: str, pep440: str) -> None:
    assert version.to_pep440(semver) == pep440
    assert version.to_semver(pep440) == semver


@pytest.mark.parametrize("bad", ["0.8", "1.0.0-rc", "1.0.0-rc1", "1.0.0rc1", "1.0.0-dev.1"])
def test_set_rejects_anything_but_semver_releases_and_candidates(bad: str) -> None:
    with pytest.raises(SystemExit):
        version.set_version(bad)


def test_a_pyproject_in_the_semver_form_is_drift(repo: Path) -> None:
    # 0.9.0 review: pyprojects must carry the PEP 440 form uv writes to the lock file.
    version.set_version("1.0.0-rc.1", repo)
    path = repo / "services/api/pyproject.toml"
    path.write_text(version.PY_VERSION.sub('version = "1.0.0-rc.1"', path.read_text(), count=1))
    found = version.problems(repo)
    assert found[0] == "Packages disagree on the version:"
    assert "  services/api/pyproject.toml: 1.0.0-rc.1" in found
