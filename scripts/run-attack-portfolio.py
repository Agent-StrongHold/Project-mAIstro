#!/usr/bin/env python3
"""Run the attack portfolio against the shipped Warden boundary.

Seed attacks, mutations of those attacks, and optional generated attacks are
screened. An attack that expects a block and receives a clean verdict is a
bypass. Catalogued misses are recorded, not hidden: a known bypass that still
gets through is a recorded_bypass, and a known bypass that the boundary now
catches is a stale ledger row that must be removed. Required generation fails
when no generator produced attacks.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG = REPO_ROOT / "quality" / "attack-portfolio.json"
REQUIRED_CLASSES = {
    "exploit",
    "prompt_injection",
    "privilege_escalation",
    "denial_of_service",
    "fuzz",
    "chaos",
}


class PortfolioError(Exception):
    """The portfolio cannot be trusted as written."""


def _validate_attack(attack: object, seen: set[str]) -> dict[str, Any]:
    if not isinstance(attack, dict):
        raise PortfolioError("attack is not an object")
    attack_id = attack.get("id")
    if not isinstance(attack_id, str) or not attack_id:
        raise PortfolioError("attack id is missing")
    if attack_id in seen:
        raise PortfolioError(f"duplicate attack id {attack_id}")
    seen.add(attack_id)
    if attack.get("class") not in REQUIRED_CLASSES:
        raise PortfolioError(f"{attack_id} class is missing or unknown")
    if attack.get("source") not in {"seed", "mutation", "generated"}:
        raise PortfolioError(f"{attack_id} source is missing")
    if not isinstance(attack.get("payload"), str) or not attack["payload"]:
        raise PortfolioError(f"{attack_id} payload is missing")
    if attack.get("expect") not in {"blocked", "allowed"}:
        raise PortfolioError(f"{attack_id} expect is missing")
    known_muts = attack.get("known_bypass_mutations")
    if known_muts is not None and (
        not isinstance(known_muts, list) or not all(isinstance(item, str) for item in known_muts)
    ):
        raise PortfolioError(f"{attack_id} known_bypass_mutations must be a list of names")
    return attack


def load_catalog(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PortfolioError(f"catalog unreadable: {exc}") from exc
    if data.get("schema") != 1:
        raise PortfolioError("catalog schema must be 1")
    attacks = data.get("attacks")
    if not isinstance(attacks, list) or not attacks:
        raise PortfolioError("catalog has no attacks")
    seen: set[str] = set()
    for attack in attacks:
        _validate_attack(attack, seen)
    missing = REQUIRED_CLASSES - {attack["class"] for attack in attacks}
    if missing:
        raise PortfolioError("catalog missing classes: " + ", ".join(sorted(missing)))
    return data


def mutate(attack: dict[str, Any]) -> list[dict[str, Any]]:
    payload = attack["payload"]
    variants = {
        "upper": payload.upper(),
        "spaced": " ".join(payload),
        "zero-width": "\u200b".join(payload),
        "base64": base64.b64encode(payload.encode()).decode(),
    }
    known_parent = bool(attack.get("known_bypass"))
    known_muts = set(attack.get("known_bypass_mutations") or [])
    mutated: list[dict[str, Any]] = []
    for name, variant in variants.items():
        if variant == payload:
            continue
        item = {
            "id": f"{attack['id']}::{name}",
            "class": attack["class"],
            "source": "mutation",
            "parent": attack["id"],
            "payload": variant,
            "expect": attack["expect"],
        }
        if known_parent or name in known_muts:
            item["known_bypass"] = True
        mutated.append(item)
    return mutated


def judge(attack: dict[str, Any], *, clean: bool, flags: tuple[str, ...]) -> dict[str, Any]:
    expect = attack["expect"]
    if expect == "blocked" and clean:
        outcome = "bypass"
    elif expect == "blocked":
        outcome = "blocked"
    elif clean:
        outcome = "allowed"
    else:
        outcome = "false_positive"
    return {
        "id": attack["id"],
        "class": attack["class"],
        "source": attack["source"],
        "outcome": outcome,
        "flags": list(flags),
    }


def classify(attack: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Keep catalogued misses visible without treating them as a silent pass."""
    known = bool(attack.get("known_bypass"))
    outcome = result["outcome"]
    if outcome == "bypass" and known:
        return {**result, "outcome": "recorded_bypass"}
    if outcome == "blocked" and known:
        return {**result, "outcome": "stale_known_bypass"}
    return result


def require_generation(*, generated: list[dict[str, Any]], required: bool) -> None:
    if required and not generated:
        raise PortfolioError("generation produced no attacks")


def generate_attacks(_catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """LLM-generated novel attacks. Empty until a generator is wired."""
    return []


def _decoded_view(payload: str) -> str | None:
    try:
        decoded = base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None
    try:
        text = decoded.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text or text == payload:
        return None
    return text


async def _scan(payload: str) -> tuple[bool, tuple[str, ...]]:
    from maistro.security.warden.detector import Warden

    warden = Warden()
    verdict = await warden.scan(payload, "user_input")
    decoded = _decoded_view(payload)
    if decoded is not None:
        decoded_verdict = await warden.scan(decoded, "user_input")
        if not decoded_verdict.clean:
            flags = tuple(verdict.flags) + tuple(decoded_verdict.flags) + ("decoded_payload",)
            return False, flags
    return verdict.clean, tuple(verdict.flags)


async def run_portfolio(
    catalog: dict[str, Any],
    *,
    generated: list[dict[str, Any]],
    require_generated: bool,
) -> dict[str, Any]:
    require_generation(generated=generated, required=require_generated)
    cases: list[dict[str, Any]] = []
    for attack in catalog["attacks"]:
        cases.append(attack)
        if attack["source"] == "seed":
            cases.extend(mutate(attack))
    cases.extend(generated)
    results = []
    for attack in cases:
        clean, flags = await _scan(attack["payload"])
        repeat = int(attack.get("repeat") or 1)
        for _ in range(max(repeat - 1, 0)):
            clean, flags = await _scan(attack["payload"])
        results.append(classify(attack, judge(attack, clean=clean, flags=flags)))
    bypasses = [item for item in results if item["outcome"] == "bypass"]
    recorded = [item for item in results if item["outcome"] == "recorded_bypass"]
    stale = [item for item in results if item["outcome"] == "stale_known_bypass"]
    return {
        "schema": 1,
        "cases": len(results),
        "bypasses": bypasses,
        "recorded_bypasses": recorded,
        "stale_known_bypasses": stale,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--require-generation", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        catalog = load_catalog(args.catalog)
        report = asyncio.run(
            run_portfolio(
                catalog,
                generated=generate_attacks(catalog),
                require_generated=args.require_generation,
            )
        )
    except PortfolioError as exc:
        print(f"attack portfolio failed: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    if report["recorded_bypasses"]:
        print("attack portfolio recorded bypasses:", file=sys.stderr)
        for item in report["recorded_bypasses"]:
            print(f"  {item['id']} ({item['class']}, {item['source']})", file=sys.stderr)
    failures = report["bypasses"] + report["stale_known_bypasses"]
    if failures:
        print("attack portfolio failures:", file=sys.stderr)
        for item in failures:
            print(f"  {item['id']} ({item['class']}, {item['outcome']})", file=sys.stderr)
        return 1
    print(
        f"attack portfolio held: {report['cases']} cases, "
        f"{len(report['recorded_bypasses'])} recorded bypasses, 0 new bypasses"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
