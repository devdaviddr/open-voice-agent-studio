"""DD-1: pipecat may only be imported inside ovas_runtime.pipeline (ADR-0004).

A mechanical boundary, not a comment: upgrades must touch one module, so any pipecat
import appearing elsewhere in the runtime is a CI failure.
"""

import pathlib
import re

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
PIPELINE_PKG = SRC / "ovas_runtime" / "pipeline"
IMPORT_RE = re.compile(r"^\s*(from|import)\s+pipecat\b")


def test_pipecat_imports_confined_to_pipeline_package() -> None:
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        if PIPELINE_PKG in path.parents:
            continue
        for lineno, line in enumerate(path.read_text().splitlines(), start=1):
            if IMPORT_RE.match(line):
                offenders.append(f"{path.relative_to(SRC)}:{lineno}: {line.strip()}")
    assert not offenders, "pipecat imports outside ovas_runtime.pipeline:\n" + "\n".join(offenders)
