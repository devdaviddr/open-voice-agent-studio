"""One version for the whole app: set it everywhere, or check that nothing has drifted.

    python3 scripts/version.py check            # every package agrees, CHANGELOG has the entry
    python3 scripts/version.py check --tag v0.8.1  # ...and the release tag matches
    python3 scripts/version.py set 0.8.1        # write it into every package, then `uv lock`
    python3 scripts/version.py set 1.0.0-rc.1   # a pre-release: alpha.N, beta.N or rc.N

The CHANGELOG, the tag and the web package use the semver form (`1.0.0-rc.1`); the Python
packages carry the same release in PEP 440 form (`1.0.0rc1`), which is what uv and pip expect.
`check` compares them after turning the Python form back into semver.

`make check` runs `check`; CI also runs it on `v*` tags with the tag name, so a release can
only be tagged at the version the packages carry. Kokoro and Whisper sat at 0.1.0 through
every release up to 0.8.0 because nothing compared them with the rest.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PYPROJECTS = [
    "packages/core/pyproject.toml",
    "services/api/pyproject.toml",
    "services/runtime/pyproject.toml",
    "providers/tts-kokoro/pyproject.toml",
    "providers/stt-whisper/pyproject.toml",
]
PACKAGE_JSONS = ["apps/web/package.json"]

PY_VERSION = re.compile(r'^version = "([^"]+)"$', re.MULTILINE)
JS_VERSION = re.compile(r'^(  "version": ")([^"]+)(",)$', re.MULTILINE)
SEMVER = re.compile(r"^(\d+\.\d+\.\d+)(?:-(alpha|beta|rc)\.(\d+))?$")
PEP440 = re.compile(r"^(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?$")
_TO_PEP440 = {"alpha": "a", "beta": "b", "rc": "rc"}
_TO_SEMVER = {v: k for k, v in _TO_PEP440.items()}


def to_pep440(version: str) -> str:
    """`1.0.0-rc.1` -> `1.0.0rc1`; a plain `X.Y.Z` is the same in both."""
    match = SEMVER.match(version)
    if not match:
        raise SystemExit(f"{version!r} is not X.Y.Z or X.Y.Z-(alpha|beta|rc).N")
    base, pre, n = match.groups()
    return base if pre is None else f"{base}{_TO_PEP440[pre]}{n}"


def to_semver(version: str) -> str:
    """`1.0.0rc1` -> `1.0.0-rc.1`; anything that isn't PEP 440 comes back as it was."""
    match = PEP440.match(version)
    if not match:
        return version
    base, pre, n = match.groups()
    return base if pre is None else f"{base}-{_TO_SEMVER[pre]}.{n}"


def read_versions(root: Path = ROOT) -> dict[str, str]:
    """The version each package declares, as written, by its path from the repo root."""
    found: dict[str, str] = {}
    for rel in PYPROJECTS:
        match = PY_VERSION.search((root / rel).read_text())
        if not match:
            raise SystemExit(f'{rel}: no `version = "..."` line')
        found[rel] = match.group(1)
    for rel in PACKAGE_JSONS:
        found[rel] = json.loads((root / rel).read_text())["version"]
    return found


def problems(root: Path = ROOT, tag: str | None = None) -> list[str]:
    """Everything that disagrees with the version the packages share; empty when all is well."""
    versions = read_versions(root)
    # A pyproject must hold the PEP 440 form; one in any other form counts as drift on its own.
    distinct = sorted(
        {
            v if rel not in PYPROJECTS else to_semver(v) if PEP440.match(v) else f"{rel}: {v}"
            for rel, v in versions.items()
        }
    )
    if len(distinct) > 1:
        lines = [f"  {rel}: {v}" for rel, v in versions.items()]
        return ["Packages disagree on the version:", *lines]
    version = distinct[0]
    found: list[str] = []
    if not re.search(rf"^## \[{re.escape(version)}\]", (root / "CHANGELOG.md").read_text(), re.M):
        found.append(f"CHANGELOG.md has no `## [{version}]` entry.")
    if tag is not None and tag != f"v{version}":
        found.append(
            f"Tag {tag} does not match the packages' version {version} (expected v{version})."
        )
    return found


def set_version(version: str, root: Path = ROOT) -> None:
    python_version = to_pep440(version)  # also rejects anything that isn't a release or candidate
    for rel in PYPROJECTS:
        path = root / rel
        text, n = PY_VERSION.subn(f'version = "{python_version}"', path.read_text(), count=1)
        if n != 1:
            raise SystemExit(f'{rel}: no `version = "..."` line')
        path.write_text(text)
    for rel in PACKAGE_JSONS:
        path = root / rel
        text, n = JS_VERSION.subn(rf"\g<1>{version}\g<3>", path.read_text(), count=1)
        if n != 1:
            raise SystemExit(f'{rel}: no top-level "version" field')
        path.write_text(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="fail if any package, the changelog or the tag disagrees")
    check.add_argument(
        "--tag", help="release tag to compare, e.g. v0.8.1 (default: the tag CI is building)"
    )
    setter = sub.add_parser("set", help="write X.Y.Z (or X.Y.Z-rc.N) into every package")
    setter.add_argument("version")
    args = parser.parse_args(argv)

    if args.command == "set":
        set_version(args.version)
        count = len(PYPROJECTS) + len(PACKAGE_JSONS)
        print(f"Set {args.version} in {count} packages. Now run `uv lock`.")
        return 0

    tag = args.tag
    if tag is None and os.environ.get("GITHUB_REF_TYPE") == "tag":
        tag = os.environ.get("GITHUB_REF_NAME")
    found = problems(tag=tag)
    if found:
        print("\n".join(found), file=sys.stderr)
        return 1
    shared = read_versions()[PACKAGE_JSONS[0]]
    print(f"Version {shared} everywhere" + (f", tag {tag}" if tag else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
