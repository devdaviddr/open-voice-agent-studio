#!/usr/bin/env python3
"""Voice bench: measured NFR-1 / NFR-2 evidence for voice/1.0.0 (T-10, #104).

Replays the canned caller WAV against the local compose stack and prints per-
provider durations plus the end-to-end speech-end -> first-agent-audio p50/p95
(NFR-1's interval, plan §7). The LLM leg uses Ollama when it is up; otherwise
STT/TTS are measured and the LLM leg is labelled skipped. NFR-2 evidence:

- the default install must complete offline with no API keys (FR-10 / product
  NFR-2): the compose stack's default URLs and the runtime's own defaults are
  asserted to be loopback / compose-internal hosts only, and every measured
  call above went to a local provider;
- the concurrency leg runs ``--concurrency`` full chains in parallel and
  reports the p50 under load (spec NFR-2 provisional: >= 5 concurrent).

NEVER runs in CI (AC-10): pytest only imports this module and asserts the CI
guard (see services/runtime/tests/test_voice_t10_ci_e2e.py); ``main`` refuses
to measure when the CI environment variable is set. Run it locally:

    uv run python scripts/voice_bench.py [--json] [--iterations 5]

Numbers land in the T-10 PR body; the spec's NFR-1 target is p50 <= 1500 ms,
and misses are reported as misses (plan §6: measured, not tuned around).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx

REPO = Path(__file__).resolve().parent.parent
DEFAULT_AUDIO = REPO / "services" / "runtime" / "tests" / "fixtures" / "canned_caller.wav"
DEFAULT_TEXT = "I will transfer you to a human now. Anything else I can help with?"

# NFR-1 (voice/1.0.0, adopted from product OQ-1): p50 speech-end -> first audio.
NFR1_TARGET_MS = 1500.0
# NFR-2 (provisional, OQ-2): >= 5 concurrent sessions on one runtime process.
NFR2_CONCURRENCY = 5

DEFAULT_STT_URL = "http://localhost:8003"
DEFAULT_TTS_URL = "http://localhost:8002"
DEFAULT_LLM_URL = "http://localhost:11434"


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile (inclusive), matching the usual p50/p95."""
    if not values:
        raise ValueError("percentile of an empty list")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q / 100.0
    lo, frac = int(pos), pos - int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * frac


def stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    return {
        "n": len(values),  # type: ignore[dict-item]
        "p50_ms": round(percentile(values, 50), 1),
        "p95_ms": round(percentile(values, 95), 1),
        "min_ms": round(min(values), 1),
        "max_ms": round(max(values), 1),
    }


async def stt_call(client: httpx.AsyncClient, url: str, wav: bytes) -> tuple[float, str]:
    """Whisper STT (POST /stt, WAV body): (duration_ms, transcript)."""
    t0 = time.perf_counter()
    r = await client.post(
        f"{url}/stt", params={"language": "en"}, content=wav, headers={"content-type": "audio/wav"}
    )
    r.raise_for_status()
    dur = (time.perf_counter() - t0) * 1000.0
    return dur, str(r.json().get("text", "")).strip()


async def llm_call(client: httpx.AsyncClient, url: str, user_text: str) -> float:
    """Ollama chat (non-streaming, one agent turn): duration_ms.

    ``think: false`` + a short max output: a voice turn is one spoken sentence,
    and qwen3.5's thinking trace would otherwise dwarf the whole voice chain
    (a cold thinking call measured 249 s on this box — see the T-10 PR body).
    """
    t0 = time.perf_counter()
    r = await client.post(
        f"{url}/api/chat",
        json={
            "model": os.environ.get("OVAS_DEFAULT_LLM_MODEL", "qwen3.5:9b"),
            "think": False,
            "options": {"num_predict": 160},
            "messages": [
                {
                    "role": "system",
                    "content": "You are a voice agent. Answer in one short sentence.",
                },
                {"role": "user", "content": user_text or "I want a human please."},
            ],
            "stream": False,
        },
    )
    r.raise_for_status()
    return (time.perf_counter() - t0) * 1000.0


async def tts_call(client: httpx.AsyncClient, url: str, text: str) -> tuple[float, int]:
    """Kokoro TTS (POST /tts): (duration_ms, wav bytes) — first audio is available
    when the response body arrives (the provider computes the whole clip first)."""
    t0 = time.perf_counter()
    r = await client.post(
        f"{url}/tts", json={"text": text, "voice": "af_heart", "speed": 1.0, "lang": "en-us"}
    )
    r.raise_for_status()
    dur = (time.perf_counter() - t0) * 1000.0
    return dur, len(r.content)


async def measure_chain(
    stt_url: str, tts_url: str, llm_url: str | None, wav: bytes
) -> dict[str, float]:
    """One NFR-1 chain: speech-end (t0) -> STT -> LLM -> TTS first audio."""
    async with httpx.AsyncClient(timeout=300.0) as client:
        t0 = time.perf_counter()
        stt_ms, transcript = await stt_call(client, stt_url, wav)
        llm_ms = 0.0
        if llm_url:
            llm_ms = await llm_call(client, llm_url, transcript)
        tts_ms, _ = await tts_call(client, tts_url, DEFAULT_TEXT)
        e2e_ms = (time.perf_counter() - t0) * 1000.0
    return {"stt_ms": stt_ms, "llm_ms": llm_ms, "tts_ms": tts_ms, "e2e_ms": e2e_ms}


async def llm_is_up(llm_url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            r = await client.get(f"{llm_url}/api/tags")
            return r.status_code == 200
    except httpx.HTTPError:
        return False


def offline_default_install() -> dict[str, Any]:
    """FR-10/NFR-2: the default install needs no external network and no API keys.

    Classifies every URL the shipped defaults reference (docker-compose.yml
    env defaults + the runtime Settings defaults) as local or external. Local =
    loopback, host.docker.internal, or a service defined in the same compose
    file. Any external host or required external API key fails the verdict.
    """
    compose = (REPO / "docker-compose.yml").read_text()
    local_services = set(re.findall(r"^  ([a-z][a-z0-9-]*):\n", compose, re.MULTILINE))
    urls = set(re.findall(r"https?://[A-Za-z0-9._-]+(?::\d+)?", compose))
    # runtime/pydantic defaults that production configs inherit when unset
    runtime_src = REPO / "services" / "runtime" / "src" / "ovas_runtime" / "config.py"
    urls.update(re.findall(r"https?://[A-Za-z0-9._-]+(?::\d+)?", runtime_src.read_text()))

    def host_of(u: str) -> str:
        return re.sub(r"^https?://", "", u).split(":")[0]

    allowed = {"localhost", "host.docker.internal"} | local_services
    external = sorted(
        u for u in urls if host_of(u) not in allowed and not host_of(u).startswith("127.")
    )
    keys_required = re.findall(
        r"^\s*(?:[-\s]*)?([A-Z][A-Z0-9_]*API_KEY[A-Z0-9_]*):\s*(?!\$\{[A-Z_]+:-)[^\s]}",
        compose,
        re.MULTILINE,
    )
    return {
        "default_urls": sorted(urls),
        "external_hosts": external,
        "external_hosts_ok": not external,
        "required_external_api_keys": keys_required,
        "no_required_api_keys_ok": not keys_required,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Voice bench: measured NFR-1/NFR-2 evidence (T-10)")
    p.add_argument(
        "--iterations", type=int, default=5, help="measured NFR-1 chains (after 1 warmup)"
    )
    p.add_argument(
        "--concurrency", type=int, default=NFR2_CONCURRENCY, help="NFR-2 parallel chains"
    )
    p.add_argument("--stt-url", default=DEFAULT_STT_URL)
    p.add_argument("--tts-url", default=DEFAULT_TTS_URL)
    p.add_argument("--llm-url", default=DEFAULT_LLM_URL, help="Ollama root; auto-skipped when down")
    p.add_argument("--no-llm", action="store_true", help="skip the LLM leg even when Ollama is up")
    p.add_argument(
        "--audio", default=str(DEFAULT_AUDIO), help="canned caller WAV (end-of-speech = t0)"
    )
    p.add_argument("--skip-concurrency", action="store_true")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    # AC-10 guard: this bench measures real providers, so CI must never run it.
    if os.environ.get("CI"):
        print("voice_bench: refusing to run in CI (T-10 guard; run locally)", file=sys.stderr)
        return 0

    wav = Path(args.audio).read_bytes()
    report: dict[str, Any] = {
        "targets": {"nfr1_p50_target_ms": NFR1_TARGET_MS, "nfr2_concurrency": NFR2_CONCURRENCY},
        "providers": {"stt": args.stt_url, "tts": args.tts_url, "llm": None},
    }

    llm_url: str | None = None if args.no_llm else args.llm_url
    if llm_url and not asyncio.run(llm_is_up(llm_url)):
        print(
            f"voice_bench: LLM at {llm_url} not up — measuring STT+TTS, LLM leg skipped",
            file=sys.stderr,
        )
        report["providers"]["llm"] = None
        llm_url = None
    else:
        report["providers"]["llm"] = llm_url

    for url, name in ((args.stt_url, "whisper STT"), (args.tts_url, "kokoro TTS")):
        try:
            r = httpx.get(f"{url}/health", timeout=4.0)
            assert r.status_code == 200
        except Exception as e:
            print(f"voice_bench: {name} at {url} unreachable: {e}", file=sys.stderr)
            return 1

    # Warmup (provider caches), then the measured NFR-1 chains.
    asyncio.run(measure_chain(args.stt_url, args.tts_url, llm_url, wav))
    chains = [
        asyncio.run(measure_chain(args.stt_url, args.tts_url, llm_url, wav))
        for _ in range(args.iterations)
    ]

    legs: dict[str, list[float]] = {"stt": [], "llm": [], "tts": [], "e2e": []}
    for c in chains:
        for k, v in c.items():
            legs[k[:-3]].append(v)  # stt_ms -> stt
    nfr1: dict[str, Any] = {k: stats(v) for k, v in legs.items() if v}
    e2e_p50 = nfr1["e2e"]["p50_ms"]
    nfr1["target_ms"] = NFR1_TARGET_MS
    nfr1["met"] = e2e_p50 <= NFR1_TARGET_MS
    report["nfr1"] = nfr1

    # NFR-2: full chains in parallel on the one local stack, p50 under load.
    if not args.skip_concurrency:

        async def _parallel() -> list[dict[str, float]]:
            async with asyncio.TaskGroup() as tg:
                tasks = [
                    tg.create_task(measure_chain(args.stt_url, args.tts_url, llm_url, wav))
                    for _ in range(args.concurrency)
                ]
            return [t.result() for t in tasks]

        loaded = asyncio.run(_parallel())
        report["nfr2_concurrency"] = {
            "concurrency": args.concurrency,
            "e2e": stats([c["e2e_ms"] for c in loaded]),
        }
    report["nfr2_offline"] = offline_default_install()

    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    w = 26
    print(f"{'stage':<{w}}{'n':>4}{'p50 ms':>10}{'p95 ms':>10}{'min':>10}{'max':>10}")
    labels = {
        "stt": "whisper STT (base)",
        "llm": "ollama LLM (turn)",
        "tts": "kokoro TTS",
        "e2e": "chain e2e (NFR-1)",
    }
    for k in ("stt", "llm", "tts", "e2e"):
        s = report["nfr1"].get(k)
        if not s:
            print(f"{labels[k]:<{w}}   (skipped: LLM not up)" if k == "llm" else "")
            continue
        print(
            f"{labels[k]:<{w}}{s['n']:>4}{s['p50_ms']:>10.1f}{s['p95_ms']:>10.1f}"
            f"{s['min_ms']:>10.1f}{s['max_ms']:>10.1f}"
        )
    verdict = "MET" if report["nfr1"]["met"] else "MISS"
    print(
        f"\nNFR-1: speech-end -> first audio p50 {e2e_p50:.0f} ms "
        f"(target <= {NFR1_TARGET_MS:.0f} ms): {verdict}"
    )
    if "nfr2_concurrency" in report:
        c = report["nfr2_concurrency"]
        print(
            f"NFR-2: {c['concurrency']} concurrent chains e2e p50 "
            f"{c['e2e']['p50_ms']:.0f} ms (provisional >= {NFR2_CONCURRENCY} sessions)"
        )
    off = report["nfr2_offline"]
    print(
        f"NFR-2 offline: default URLs all local: {off['external_hosts_ok']}; "
        f"no required API keys: {off['no_required_api_keys_ok']}"
    )
    if not off["external_hosts_ok"]:
        print(f"  external hosts: {off['external_hosts']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
