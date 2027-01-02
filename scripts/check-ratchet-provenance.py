#!/usr/bin/env python3
"""Fail when a quality/security ledger has no explicit provenance policy (#542, #319).

The dangerous default is a checker reading both its measurement and its comparison
ledger from the candidate tree. This inventory makes provenance an explicit
property of every Python checker that reads a JSON file under ``quality/``.

Large mature measurement scripts may delegate the trusted-base comparison to a
small adapter instead of being rewritten wholesale. The adapter is part of the
contract: it must itself use ``ratchet_provenance`` and this check executes every
live delegated adapter in required CI, so delegation cannot become a paper-only
classification.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
_ROOT_NAMES = frozenset({"ROOT", "REPO", "REPO_ROOT"})

CANDIDATE_AUTHORED: dict[tuple[str, str], str] = {
    ("check-compliance.py", "quality/compliance-registry.json"): (
        "the compliance registry is the reviewed status and evidence specification; changing a "
        "claim or evidence record is the substantive compliance change"
    ),
    ("produce-compliance-evidence.py", "quality/compliance-registry.json"): (
        "the evidence producer executes the reviewed registry declarations; it does not compare "
        "a candidate measurement against a mutable baseline"
    ),
    ("check-retired-guidance.py", "quality/retired-guidance.json"): (
        "retirement guidance is the reviewed specification being changed"
    ),
    ("check-image-inventory.py", "quality/image-inventory.json"): (
        "image inventory is the reviewed current-tree specification: the checker validates "
        "each Dockerfile's disposition and named build/scan jobs rather than comparing "
        "against a tolerated prior-state oracle"
    ),
    ("check-license-inventory.py", "quality/license-policy.json"): (
        "license policy is the reviewed legal classification and resolution specification; "
        "the checker derives component evidence from immutable final-artifact SBOMs"
    ),
    ("check-workflow-inventory.py", "quality/workflow-inventory.json"): (
        "the workflow inventory is the reviewed current-tree specification: the checker validates "
        "each workflow's disposition, declared triggers and reference liveness rather than "
        "comparing against a tolerated prior-state oracle"
    ),
    ("run-attack-portfolio.py", "quality/attack-portfolio.json"): (
        "the attack portfolio is the reviewed current-tree specification: a new seed, "
        "mutation class, or recorded_bypass is the reviewable change rather than a "
        "tolerated prior-state oracle"
    ),
    ("run-live-product-proof.py", "quality/attack-portfolio.json"): (
        "live product proof posts the same reviewed catalog seeds and mutations at the "
        "shipped chat boundary; the catalog is the current-tree specification, not a "
        "tolerated prior-state oracle"
    ),
    ("mutation_critical.py", "quality/mutation-critical-files.json"): (
        "the mutation-critical file list is the reviewed current-tree scope specification: the "
        "loader validates its schema, uniqueness and source existence and intersects it with the "
        "PR's changed paths rather than comparing against a tolerated prior-state oracle"
    ),
    ("check-image-pins.py", "quality/image-pins.json"): (
        "the pin registry is the reviewed approval authority being changed (#349): every pin "
        "and exemption row is explicit policy, and a base update lands as the reviewable "
        "registry-plus-Dockerfile diff rather than against a prior-state oracle"
    ),
    ("check-image-pins.py", "quality/image-inventory.json"): (
        "release dispositions are read from the reviewed per-tree inventory specification; "
        "reclassifying a Dockerfile is itself the reviewable edit, and "
        "check-image-inventory.py owns validating that inventory"
    ),
    ("pip_audit_gate.py", "quality/direct-dependency-exceptions.json"): (
        "dependency exceptions are an explicitly reviewed specification"
    ),
    ("check-convergence-matrix.py", "quality/reachability-baseline.json"): (
        "this call site uses reachability only for census attribution; "
        "check-reachability.py owns the blocking debt ratchet"
    ),
    ("check_ac_state_impl.py", "quality/reachability-baseline.json"): (
        "criterion reachability is a measurement input; the blocking reachability ratchet "
        "separately prevents a candidate from deleting an actually-unreachable module to "
        "promote its own AC rung"
    ),
    ("check_ac_state_impl.py", "quality/ac-state.json"): (
        "generated AC-state report output, not a comparison oracle"
    ),
    ("check_ac_state_impl.py", "quality/ratchet-authorizations.json"): (
        "the worktree copy is read only to reject stale or spent grants; permission to lower "
        "an AC-state floor is read separately from the trusted base by authorized_floors()"
    ),
    ("check_enumerations.py", "quality/ratchet-authorizations.json"): (
        "not a read: the string is a probe-path literal in the #109 evaluator-oracle "
        "coverage check (check_evaluator_oracle_paths), asserting the oracle pattern "
        "tier matches this ledger path so a candidate cannot quietly stop tracking "
        "it; the script never opens the file, so there is no candidate-tree value "
        "to resolve against a base"
    ),
    ("check_enumerations.py", "quality/vulture-baseline.json"): (
        "not a read: the string is a probe-path literal in the #109 evaluator-oracle "
        "coverage check (check_evaluator_oracle_paths), asserting the oracle pattern "
        "tier matches this ledger path; the blocking vulture ratchet itself reads "
        "the ledger through scripts/check-vulture-baseline.py with trusted-base "
        "resolution, and this script never opens the file"
    ),
    ("check-branch-independence.py", "quality/branch-independence.json"): (
        "the branch-independence registry is the reviewed representation specification; "
        "the checker separately compares its frozen legacy set against the trusted base"
    ),
    ("check-m1-convergence-freeze.py", "quality/m1-convergence-freeze.json"): (
        "the freeze policy is the reviewed specification being changed (#460); the "
        "checker compares candidate architecture against the PR base separately and "
        "resolves the shared-ontology owner oracle from the trusted base"
    ),
    ("check-autonomous-merge.py", "quality/branch-independence.json"): (
        "the autonomous-merge judge is executed by its workflow from the trusted base "
        "checkout, so the candidate's copy of the reviewed representation registry "
        "cannot weaken the verdict on its own quality edits"
    ),
    ("check_direct_effects.py", "quality/direct-effect-call-sites.json"): (
        "direct-effect entries are per-call-site reviewed policy: exact AST identities must "
        "match both directions and every live site must state disposition, owner and rationale"
    ),
    ("check-durable-table-inventory.py", "quality/durable-table-retention.json"): (
        "the retention inventory is the reviewed per-table specification being changed: "
        "every table the tree creates must carry an entry and every entry must name a "
        "table the tree creates, so a prior-tree oracle would predate this tree's schema; "
        "a changed retention claim is the substantive change reviewers read"
    ),
    ("check-backlog-consistency.py", "quality/backlog-authority.json"): (
        "the authority marker is the reviewed operator-owned declaration of which work "
        "source is authoritative (#102), not a prior-tree oracle: the gate reads it to "
        "decide whether hand-edited BACKLOG.md content is still permitted or must match "
        "the database digest. The marker moves only via the shipped `maistro backlog` "
        "CLI (maistro.cli._backlog), so comparing it against the base revision would "
        "measure a cutover that has not happened instead of the one this tree ships"
    ),
    ("check-shipped-surface-truth.py", "quality/shipped-surface-truth.json"): (
        "the shipped-surface matrix is the reviewed per-surface truth specification being "
        "changed: every discovered route must carry an exact disposition, so comparing "
        "against a prior-tree oracle would compare against a matrix that predates the "
        "surfaces this tree ships"
    ),
    ("check-m3e-conformance-exit.py", "quality/m3e-conformance-evidence.json"): (
        "the M3-E evidence ledger is the candidate-authored closure-claim specification "
        "that issue #2557 itself edits (it does not exist at the base revision): the gate "
        "reads the candidate tree's own claims to validate them against the candidate tree, "
        "so there is no prior-state oracle to resolve against a base — a closure claim is "
        "the substantive change reviewers read"
    ),
    ("check-api-route-contracts.py", "quality/api-route-contracts.json"): (
        "the route-contract inventory is the reviewed per-route specification being "
        "changed: every entry must resolve to a live handler in this tree's route table, "
        "so a prior-tree oracle would predate the routes this tree ships; a changed "
        "disposition or contract is the substantive change reviewers read"
    ),
    ("check-route-permissions.py", "quality/route-permissions.json"): (
        "the route-permissions registry is the reviewed authenticated-route permission "
        "specification being changed: declaring a prefix permission or an exempt_reason "
        "is the substantive security review (#1790 correction 3)"
    ),
    ("check-route-permissions.py", "quality/public-routes.json"): (
        "public-routes.json is read only to exclude already-declared unauthenticated paths "
        "from the authenticated census; check-public-routes.py owns that registry's own ratchet "
        "(#1790 correction 3)"
    ),
    ("bench_fleet_routing.py", "quality/model-egress.json"): (
        "measurement input, not a comparison oracle: the #934 fleet bench reports "
        "the frozen egress inventory's row count and the approved provider's "
        "presence as its portability evidence and writes nothing; the blocking "
        "two-way ratchet over this ledger is owned by check-model-egress.py with "
        "its own provenance policy"
    ),
    ("capture-baseline-provenance.py", "quality/stale-baseline-inventory.json"): (
        "the inventory being captured/verified is this tool's own output document (#2884), "
        "not a comparison oracle: capture writes the rows a real derivation produced and "
        "verify re-derives them; the committed rows are judged by the drift gate plus this "
        "re-derivation, never trusted as prior state"
    ),
    ("capture-baseline-provenance.py", "quality/reachability-baseline.json"): (
        "re-derivation target, not a comparison oracle (#2884): verify refuses unless the "
        "committed bytes are the walk's output against the current tree, so the candidate "
        "tree is the derivation input; ledger growth is separately ratcheted by "
        "check-reachability.py with its own provenance policy"
    ),
    ("capture-baseline-provenance.py", "quality/model-egress.json"): (
        "re-derivation target, not a comparison oracle (#2884): verify refuses unless the "
        "committed caller list is what the egress scan discovers against the current tree; "
        "the blocking two-way ratchet over this ledger is owned by check-model-egress.py"
    ),
}

# Adapter values are tooling identities (filename stems), not paths. Keeping the
# identity in the same form as check-reachability.py's tooling graph means the
# dynamic load below is visible as a real edge instead of making live CI tooling
# look unreachable merely because Python loads it from a filename.
DELEGATED_ADAPTERS: dict[tuple[str, str], str] = {
    ("check-citation-status.py", "quality/citation-baseline.json"): (
        "check-citation-status-provenance"
    ),
    ("check-promotion-surface.py", "quality/promotion-surface-baseline.json"): (
        "check-promotion-surface-provenance"
    ),
    ("check-shell-execution.py", "quality/shell-execution.json"): (
        "check-shell-execution-provenance"
    ),
    ("check_contract_markers_impl.py", "quality/contract-markers-baseline.json"): (
        "check-contract-markers-provenance"
    ),
    ("check_enumerations.py", "quality/enumeration-baseline.json"): (
        "check-enumerations-provenance"
    ),
    ("check-reachability.py", "quality/reachability-baseline.json"): (
        "check-reachability-provenance"
    ),
    ("check-reachability-dispositions.py", "quality/reachability-baseline.json"): (
        "check-reachability-dispositions-provenance"
    ),
    ("check-reachability-dispositions.py", "quality/reachability-dispositions.json"): (
        "check-reachability-dispositions-provenance"
    ),
    ("tools/lint_lifecycle.py", "quality/lifecycle-baseline.json"): ("check-lifecycle-provenance"),
    ("check-adr-status-language.py", "quality/adr-status-language-baseline.json"): (
        "check-adr-status-language-provenance"
    ),
}

# These consumers are themselves provenance mechanisms. ac_state_notes.py folds
# a trusted directory through ratchet_provenance; ratchet_provenance.py owns the
# resolver that base-resolves ratchet-authorizations.json, so requiring it to
# import itself would be nonsense rather than stronger enforcement.
SPECIAL_TRUSTED_CONSUMERS = {"ac_state_notes.py", "ratchet_provenance.py"}


@dataclass(frozen=True, order=True)
class Consumer:
    script: str
    ledger: str


def _join(left: str, right: str) -> str:
    if left in {"ROOT", "."}:
        return right
    return str(PurePosixPath(left) / right)


def _is_repo_root_expression(node: ast.AST) -> bool:
    """Recognize ``Path(__file__).resolve().parents[1]`` as the repository root."""
    if not (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "parents"
        and isinstance(node.slice, ast.Constant)
        and node.slice.value == 1
    ):
        return False
    resolved = node.value.value
    if not (
        isinstance(resolved, ast.Call)
        and isinstance(resolved.func, ast.Attribute)
        and resolved.func.attr == "resolve"
    ):
        return False
    path_call = resolved.func.value
    return bool(
        isinstance(path_call, ast.Call)
        and isinstance(path_call.func, ast.Name)
        and path_call.func.id in {"Path", "PurePath"}
        and len(path_call.args) == 1
        and isinstance(path_call.args[0], ast.Name)
        and path_call.args[0].id == "__file__"
    )


def _expr_path(node: ast.AST, env: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _ROOT_NAMES:
            return "ROOT"
        return env.get(node.id)
    if _is_repo_root_expression(node):
        return "ROOT"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = _expr_path(node.left, env)
        right = _expr_path(node.right, env)
        if left is None or right is None:
            return None
        return _join(left, right)
    if (
        isinstance(node, ast.Call)
        and node.args
        and isinstance(node.func, ast.Name)
        and node.func.id in {"Path", "PurePath"}
    ):
        return _expr_path(node.args[0], env)
    return None


def _module_paths(path: Path) -> set[str]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    env: dict[str, str] = {}
    found: set[str] = set()

    for statement in tree.body:
        if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
            continue
        value = statement.value
        resolved = _expr_path(value, env) if value is not None else None
        targets: list[ast.expr] = []
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement.target, ast.expr):
            targets = [statement.target]
        for target in targets:
            if isinstance(target, ast.Name) and resolved is not None:
                env[target.id] = resolved
        if resolved and resolved.startswith("quality/") and resolved.endswith(".json"):
            found.add(resolved)

    for node in ast.walk(tree):
        resolved = _expr_path(node, env)
        if resolved and resolved.startswith("quality/") and resolved.endswith(".json"):
            found.add(resolved)
    return found


def _consumer_identity(path: Path, root: Path) -> str:
    relative = path.relative_to(root).as_posix()
    return path.name if relative.startswith("scripts/") else relative


def _consumer_path(root: Path, identity: str) -> Path:
    return root / identity if "/" in identity else root / "scripts" / identity


def _consumer_files(root: Path) -> list[Path]:
    files = list((root / "scripts").glob("*.py"))
    tools = root / "tools"
    if tools.is_dir():
        files.extend(tools.glob("*.py"))
    return sorted(files)


def consumers(root: Path = ROOT) -> set[Consumer]:
    result: set[Consumer] = set()
    for path in _consumer_files(root):
        if path.resolve() == Path(__file__).resolve():
            continue
        try:
            ledgers = _module_paths(path)
        except (OSError, SyntaxError) as exc:
            raise RuntimeError(f"cannot inventory {path}: {exc}") from exc
        identity = _consumer_identity(path, root)
        result.update(Consumer(identity, ledger) for ledger in ledgers)
    return result


def _uses_trusted_resolver(path: Path) -> bool:
    source = path.read_text(encoding="utf-8")
    return "ratchet_provenance" in source and (
        "resolve_baseline(" in source
        or "resolve_baseline_dir(" in source
        or "load_authorizations(" in source
    )


def _adapter_filename(adapter_name: str) -> str:
    """Return the on-disk filename for a tooling identity or legacy filename."""
    return adapter_name if adapter_name.endswith(".py") else f"{adapter_name}.py"


def _adapter_problem(root: Path, adapter_name: str) -> str | None:
    filename = _adapter_filename(adapter_name)
    adapter = root / "scripts" / filename
    if not adapter.is_file():
        return f"delegated trusted-base adapter {filename} does not exist"
    if not _uses_trusted_resolver(adapter):
        return f"delegated adapter {filename} does not use ratchet_provenance"
    return None


def stale_mapping_errors(
    live_keys: set[tuple[str, str]],
    mappings: dict[tuple[str, str], str],
    *,
    label: str,
) -> list[str]:
    """Return mappings that name consumers/ledgers the repository no longer has."""
    return [
        f"stale {label} mapping {script} -> {ledger}: {value}"
        for (script, ledger), value in sorted(mappings.items())
        if (script, ledger) not in live_keys
    ]


def violations(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    seen = consumers(root)
    live_keys = {(c.script, c.ledger) for c in seen}
    checked_adapters: set[str] = set()

    for consumer in sorted(seen):
        key = (consumer.script, consumer.ledger)
        if key in CANDIDATE_AUTHORED:
            continue
        adapter_name = DELEGATED_ADAPTERS.get(key)
        if adapter_name is not None:
            if adapter_name not in checked_adapters:
                problem = _adapter_problem(root, adapter_name)
                if problem:
                    errors.append(problem)
                checked_adapters.add(adapter_name)
            continue
        script = _consumer_path(root, consumer.script)
        if consumer.script in SPECIAL_TRUSTED_CONSUMERS or _uses_trusted_resolver(script):
            continue
        errors.append(
            f"{consumer.script} reads {consumer.ledger} from the candidate tree "
            "without trusted-base resolution or a documented exception"
        )

    # The repository's committed policy maps are themselves inventory. A stale
    # mapping must fail rather than quietly skip the adapter it promised would
    # execute. Synthetic roots used by unit tests intentionally do not inherit
    # the repository's full policy map.
    if root == ROOT:
        errors.extend(
            stale_mapping_errors(live_keys, CANDIDATE_AUTHORED, label="provenance exception")
        )
        errors.extend(stale_mapping_errors(live_keys, DELEGATED_ADAPTERS, label="trusted adapter"))
    return errors


def _load_module(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    # Direct ``import ratchet_provenance`` is valid when this checker is run as
    # a script because Python puts scripts/ on sys.path. Preserve that contract
    # for dynamically loaded adapters and for callers that import this checker.
    search_paths = [str(path.parent), str(SCRIPTS)]
    added_paths = [candidate for candidate in search_paths if candidate not in sys.path]
    sys.path[0:0] = added_paths
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    finally:
        for candidate in added_paths:
            sys.path.remove(candidate)
    return module


def run_delegated(root: Path = ROOT) -> list[str]:
    live_keys = {(c.script, c.ledger) for c in consumers(root)}
    failures: list[str] = []
    seen_adapters: set[str] = set()
    for index, (key, adapter_name) in enumerate(sorted(DELEGATED_ADAPTERS.items())):
        if key not in live_keys or adapter_name in seen_adapters:
            continue
        seen_adapters.add(adapter_name)
        filename = _adapter_filename(adapter_name)
        adapter = root / "scripts" / filename
        try:
            module = _load_module(adapter, f"_ratchet_adapter_{index}")
            result = int(module.main())
        except Exception as exc:
            failures.append(f"{filename}: could not execute: {type(exc).__name__}: {exc}")
            continue
        if result != 0:
            failures.append(f"{filename}: trusted-base gate returned {result}")
    return failures


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    unknown = [arg for arg in args if arg != "--inventory-only"]
    if unknown:
        print(f"FAIL: unknown argument(s): {' '.join(unknown)}", file=sys.stderr)
        return 2

    errors = violations(ROOT)
    if not errors and "--inventory-only" not in args:
        errors.extend(run_delegated(ROOT))
    if errors:
        print("FAIL: ratchet provenance inventory is incomplete", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    mode = "inventory" if "--inventory-only" in args else "inventory + delegated gates"
    print(f"OK: {len(consumers(ROOT))} quality JSON consumer(s) have explicit provenance ({mode})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
