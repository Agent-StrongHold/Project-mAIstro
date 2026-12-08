"""Architecture fitness: the execution spine may not know what a trial or a reward is.

Epic #2704's closing criterion — "no commercial dependencies in graph runtime;
deploy external interaction capability independently" — is turned into a
boundary this file executes. The epic lane carries no decision record of its
own (D1-D4 are recorded under #2708/#2709/#2710/#2711, one record each); what
it does carry are the two constraints that hold regardless of how those
decisions are ratified. Both are structural:

1. **The execution spine names no commercial surface.** `maistro.graph` (the
   canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` runtime) together with
   `scheduling`, `runs`, `tasks` and `orchestrator` — the spine #2711's D4 record
   defines — must not import or reference the coin ledger protocol, and must not
   mint trial, referral, reward, subscription or entitlement identities of its
   own. Charging is the agent/ledger seam's job (`ADR-100826-c0e1`: the billable
   unit is the canonical Run, and `Agent._record_outcome` hands the ledger its
   idempotency key); nodes schedule work, they do not price it.
2. **No slice may bank a value that only an owner decision may set.** Trial
   terms, credit amounts and reward amounts are the open parameters of
   #2708/#2709/#2710/#2711. Production code that binds one to a literal has
   guessed on the owner's behalf, which is exactly what the epic forbids.

Why a token list and not a keyword scan. The graph runtime is already dense with
words that read as commercial but are execution vocabulary, and they were found
by AST-probing the shipped tree rather than assumed: ``settle_hitl_record``,
``HitlSettlementError`` and ``TERMINAL_SETTLE_QUIET_PERIOD``
(`graph/durable_runs/canonical_store.py`) settle *Runs*; ``WorkspaceMembershipCheck``
settles *tenancy*; ``PromotionScope`` / ``to_promotion_candidate``
(`graph/editing.py`) promote *learnings*; ``PlanOutput`` plans *work*. A keyword
scanner would fire on all of them, so the ratchet would be disabled inside a
week and the constraint would be prose again. The commercial tokens below were
each checked to have zero occurrences across the whole execution spine at the
time of writing, and `test_execution_vocabulary_is_not_commercial` pins that
separation against a planted module written in the honest execution voice.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[4]
_PACKAGES = _REPO_ROOT / "packages"
_CORE_SRC = _PACKAGES / "maistro-core" / "src" / "maistro"
_GRAPH_SRC = _CORE_SRC / "graph"

#: The execution spine: `maistro.graph` plus the packages that schedule, persist
#: and drive its Runs. Every package here was scanned at the time of writing and
#: carried zero commercial tokens, so widening the epic's "graph runtime" to the
#: spine #2711 names changed no verdict — it only closed the door on a commercial
#: read landing one package out. `maistro.agents` is deliberately absent: the
#: agent boundary is where the coin-ledger seam is *called*, which is allowed.
_EXECUTION_SPINE: tuple[str, ...] = ("graph", "scheduling", "runs", "tasks", "orchestrator")

#: Modules that are, or would be, a commercial charge/entitlement surface.
#: ``maistro.protocols.coins`` exists today (the #827 coin-ledger protocol); the
#: rest are the names an M7 implementation slice would naturally reach for, and
#: the D4 ownership record (#2711) says the state behind them lives in Stronghold,
#: so nothing in this repo may import them from the execution spine even after
#: they exist.
_COMMERCIAL_MODULES: frozenset[str] = frozenset(
    {
        "maistro.protocols.coins",
        "maistro.billing",
        "maistro.commercial",
        "maistro.entitlements",
        "maistro.referrals",
        "maistro.trials",
    }
)

#: Whole-word identifier tokens that denote the commercial surface. Deliberately
#: excludes the execution words enumerated in the module docstring.
_COMMERCIAL_TOKENS: frozenset[str] = frozenset(
    {
        "charge",
        "chargeback",
        "coin",
        "coins",
        "billing",
        "coupon",
        "credit",
        "credits",
        "currency",
        "entitlement",
        "entitlements",
        "invoice",
        "paid",
        "pricing",
        "promo",
        "referral",
        "referrals",
        "reward",
        "rewards",
        "subscription",
        "subscriptions",
        "trial",
        "trials",
    }
)

_WORD_SPLIT = re.compile(r"[_\-\.]+")
_CAMEL_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z]*|[a-z]+|\d+")


def _iter_python_files(root: Path) -> list[Path]:
    return [p for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts]


def _tokens(name: str) -> set[str]:
    """Commercial-word tokens carried by an identifier, in lower case."""
    lowered = name.lower()
    words = set(_WORD_SPLIT.split(lowered))
    words |= {w.lower() for w in _CAMEL_WORDS.findall(name) if not w.isdigit()}
    return {w for w in words if w}


def _declared_names(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, name) for every identifier the module *declares or references*.

    Docstrings and comments are excluded by construction: only AST nodes carry
    names here, so prose about the commercial ledger cannot trip the ratchet —
    and cannot hide behind it either, because an import or attribute access is
    always a node.
    """
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            found.append((node.lineno, node.name))
        elif isinstance(node, ast.Name):
            found.append((node.lineno, node.id))
        elif isinstance(node, ast.Attribute):
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.arg) or (isinstance(node, ast.keyword) and node.arg):
            found.append((node.lineno, node.arg))
        elif isinstance(node, ast.alias):
            found.append((node.lineno, node.asname or node.name))
    return found


def _imported_modules(tree: ast.AST, package: tuple[str, ...]) -> list[tuple[int, str]]:
    """(line, dotted module) for every import statement in ``tree``.

    ``from maistro.protocols import coins`` is reported as
    ``maistro.protocols.coins`` because that spelling reaches the same module at
    runtime; leaving it out would make the ratchet skippable by reformatting one
    line. Relative imports (``from ..protocols.coins import ...``) are resolved
    against ``package`` — the dotted path of the package containing the scanned
    file — so they reach the same absolute name; ``ast.ImportFrom.level`` alone
    would leave ``protocols.coins`` unrecognised.
    """
    imported: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            base = package[: max(len(package) - (node.level - 1), 0)] if node.level else ()
            module = ".".join([*base, *(node.module.split(".") if node.module else [])])
            for alias in node.names:
                imported.append((node.lineno, f"{module}.{alias.name}" if module else alias.name))
            if module:
                imported.append((node.lineno, module))
    return imported


def _package_of(path: Path, package_root: Path | None = None) -> tuple[str, ...]:
    """Dotted-package parts of ``path``'s containing package.

    Resolved against the production ``src`` roots by default; tests planting a
    synthetic package pass ``package_root`` explicitly.
    """
    roots = [package_root] if package_root is not None else _production_roots()
    for root in roots:
        try:
            rel = path.resolve().parent.relative_to(root.resolve())
        except ValueError:
            continue
        return rel.parts
    return ()


def _commercial_violations(path: Path, package_root: Path | None = None) -> list[str]:
    """Commercial imports or commercial identifiers ``path`` introduces."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    findings: list[str] = []
    for lineno, module in _imported_modules(tree, _package_of(path, package_root)):
        for commercial in sorted(_COMMERCIAL_MODULES):
            if module == commercial or module.startswith(f"{commercial}."):
                findings.append(f"{path.name}:{lineno}: imports commercial module {module}")
                break
    for lineno, name in _declared_names(tree):
        hit = sorted(_tokens(name) & _COMMERCIAL_TOKENS)
        if hit:
            findings.append(f"{path.name}:{lineno}: names commercial concept {name!r} ({hit[0]})")
    return findings


def _production_roots() -> list[Path]:
    """Every shipped Python root: library ``src`` trees plus the reference app.

    Tests, generated and vendored trees are excluded — the ratchet governs
    production behavior, and a test that names a referral to *refute* it must
    stay possible.
    """
    roots: list[Path] = []
    for package in sorted(_PACKAGES.iterdir()):
        if not package.is_dir():
            continue
        for candidate in (package / "src", package / "backend"):
            if candidate.is_dir():
                roots.append(candidate)
    return roots


def _iter_production_files() -> list[Path]:
    skip = {"__pycache__", "node_modules", "third_party", ".venv", "migrations", "alembic", "tests"}
    files: list[Path] = []
    for root in _production_roots():
        for path in root.rglob("*.py"):
            if skip & set(path.parts):
                continue
            files.append(path)
    return sorted(files)


#: Names that may only exist as owner-ratified policy values, never as a value
#: bound in code. A name is gated when the thing being *set* is a value: its
#: final word names the unit (``TRIAL_DAYS``, ``REFERRAL_REWARD_CREDITS``,
#: ``QUALIFYING_PAID_MONTHS``), or the name is the bare enable-flag itself
#: (``FREE_TRIAL``, ``COMPLIMENTARY_CREDITS``). Status and reason names describe
#: a state rather than set an amount or duration, so they are not gated — this
#: separation is what keeps the qualification vocabulary shipped by the referral
#: lanes (``REASON_FREE_TRIAL_ONLY``, ``TRIAL_STARTED``,
#: ``REASON_MONTH_NOT_COMPLETE``, measured on develop at ``82810ee544``) legal
#: while any banked term, amount or ceiling still fails. Deliberately narrow:
#: ``GAUNTLET_TRIAL_PURPOSE`` (memory/learnings/gauntlet.py) is a
#: learning-gauntlet marker, not a trial term, and ``TIER_*`` names memory
#: weights — both must keep compiling.
_DECISION_GATED_NAME = re.compile(
    r"(?:"
    r"(?:TRIAL|REFERRAL|REWARD|CREDIT|PROMO|COMPLIMENTARY|FREE|QUALIFYING)"
    r"(?:_[A-Z0-9]+)*"
    r"_(?:DAYS|TERM|DURATION|PERIOD|LENGTH|LIMITS?|ALLOWANCE|AMOUNTS?|VALUES?|CREDITS?|COINS?|CAPS?|CEILINGS?|MONTHS?)"
    r"$"
    r"|^(?:FREE|COMPLIMENTARY)_(?:TRIAL|CREDITS|COINS)$"
    r")"
)

#: A trial/referral *sentence* carrying a number: "14-day free trial",
#: "$25 referral credit". Branding copy is a decision, not a constant.
_DECISION_GATED_PHRASE = re.compile(
    r"(?i)(?:\b(?:trial|referral|reward)\b.{0,40}\d+\s*[-/]?\s*(?:day|days|credit|coins|usd|\$))"
    r"|(?:\d+\s*[-/]?\s*(?:day|days|credit|coins)s?.{0,40}\b(?:trial|referral|reward)\b)"
)

#: Provider-quota rate-window vocabulary (the #718 surface — ``RPM``, ``RPD``,
#: ``TPM``, ``TPD`` and kin, per ``quota/rate_profile.py``). A name carrying one
#: of these tokens caps the repo's own LLM-provider accounts against the
#: provider's published plan (``FREE_MODEL_RPD_WITH_CREDITS = 1000`` is
#: OpenRouter's free-tier daily cap, priced in *purchased provider credits*),
#: which is spend on infrastructure, never customer-facing commercial state —
#: the exact distinction the decision-gate map draws at ``quota/verify.py``.
#: Such a name is never a banked owner value, however commercial its other
#: words read, so the value gate skips it.
_PROVIDER_RATE_TOKEN = re.compile(r"(?:^|_)(?:RPM|RPD|RPH|TPM|TPD|TPH|ITPM|OTPM)(?:$|_)")


def _gated_value_violations(path: Path) -> list[str]:
    """Decision-gated constants bound to literals in ``path``."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    findings: list[str] = []
    for node in ast.walk(tree):
        targets: list[str] = []
        if isinstance(node, ast.Assign):
            # Cover both plain names and attribute assignments
            # (``self.trial_days = 14``): a class-based policy implementation
            # banks the same owner-set value either way.
            targets = [
                t.id if isinstance(t, ast.Name) else t.attr
                for t in node.targets
                if isinstance(t, (ast.Name, ast.Attribute))
            ]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, (ast.Name, ast.Attribute)):
            targets = [node.target.id if isinstance(node.target, ast.Name) else node.target.attr]
            value = node.value
        else:
            continue
        if not isinstance(value, ast.Constant):
            # A config/env read is the *required* shape (#2708): this
            # ratchet bans banked values, not parameter names.
            continue
        for name in targets:
            upper = name.upper()
            if _PROVIDER_RATE_TOKEN.search(upper):
                # Provider-quota rate plan (#718), not an owner-set value.
                continue
            if _DECISION_GATED_NAME.search(upper):
                findings.append(f"{path.name}:{node.lineno}: binds owner-set {name} to a literal")
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and _DECISION_GATED_PHRASE.search(node.value)
        ):
            findings.append(
                f"{path.name}:{node.lineno}: hard-codes a trial/reward figure in {node.value[:60]!r}"
            )
    return findings


def _spine_roots() -> list[Path]:
    roots: list[Path] = []
    for package in _EXECUTION_SPINE:
        root = _CORE_SRC / package
        assert root.is_dir(), f"missing execution-spine package at {root}"
        roots.append(root)
    return roots


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_graph_runtime_exists() -> None:
    """The guarded surface is really there, so the ratchet cannot pass vacuously."""
    for root in _spine_roots():
        modules = _iter_python_files(root)
        assert modules, f"{root.name} corpus is empty; the scan proves nothing"
    assert len(_iter_python_files(_GRAPH_SRC)) > 40, "graph runtime unexpectedly small; scope drift"
    assert (_GRAPH_SRC / "executor.py").is_file(), "graph executor is not where the record says"
    assert _production_roots(), "no production source roots discovered"


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_graph_runtime_has_no_commercial_dependency() -> None:
    """Epic #2704 AC7 / #2711: no commercial dependency in the execution spine."""
    violations = [
        f"{root.name}/{v}"
        for root in _spine_roots()
        for py in _iter_python_files(root)
        for v in _commercial_violations(py)
    ]
    assert not violations, "the execution spine must carry no commercial surface:\n" + "\n".join(
        sorted(violations)
    )


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_no_decision_gated_commercial_values_are_banked_in_production() -> None:
    """Slice 1 gate: no trial duration, credit amount or reward amount in shipped code.

    The value behind every finding here belongs to an owner decision record
    (#2708/#2709/#2710/#2711). Until that record is ratified the code must read
    it from configuration at the D4 boundary, which this check permits. Measured
    against every sibling M7 lane's tree at the time of writing (including the
    #2708 lane's ``maistro/policy/trial.py``): zero findings, so the ratchet
    gates the decisions without gating their configuration-driven delivery.
    Re-measured against the develop tip at ``82810ee544`` after the
    referral/adoption lanes landed (#2731/#2735/#2736): zero findings, with the
    one earlier false positive — ``REASON_FREE_TRIAL_ONLY``, a status name —
    removed by the value-name vs status-name split the companion test pins.
    Re-measured again against this tree's develop base ``eba7d05afd``, where
    #2732's attribution model had reached develop: first run returned one
    finding — ``DEFAULT_REFERRAL_EXPIRY_DAYS = 30``, an owner-set window
    banked as a literal — and the repair moved the value behind
    ``MAISTRO_REFERRAL_EXPIRY_DAYS`` configuration at the D4 boundary, the
    same shape ``MAISTRO_MAX_PROJECTS_PER_USER`` uses. Zero findings at this
    head.
    """
    files = _iter_production_files()
    assert len(files) > 500, f"production scan looks too small ({len(files)} files): scope drift"
    violations = [v for path in files for v in _gated_value_violations(path)]
    assert not violations, (
        "owner-decided commercial values must not be banked in code:\n"
        + "\n".join(sorted(violations))
    )


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_fitness_detector_catches_a_planted_commercial_dependency(tmp_path: Path) -> None:
    """The detector fails on the regression it names, in each spelling it must see."""
    planted = tmp_path / "maistro" / "graph"
    planted.mkdir(parents=True)
    (planted / "module_import.py").write_text(
        "from maistro.protocols.coins import CoinLedger\n\n"
        "def wire(ledger: CoinLedger) -> None:  # coin ledger inside a graph node\n"
        "    ledger.charge_usage(charge_key='run-1')\n",
        encoding="utf-8",
    )
    # Deliberately free of commercial-token identifiers: a node that only
    # *annotates* with the coin protocol reaches it at runtime, so import
    # resolution — not the token scan — is what must catch this spelling.
    (planted / "relative_import.py").write_text(
        "from ..protocols.coins import CoinLedger as Ledger\n\n"
        "def wire(ledger: Ledger) -> int:  # aliased relative import of the coin ledger\n"
        "    return 0\n",
        encoding="utf-8",
    )
    (planted / "attribute_import.py").write_text(
        "from maistro.protocols import coins\n\n"
        "def total(c: coins.CoinLedger) -> int:\n"
        "    return 0\n",
        encoding="utf-8",
    )
    (planted / "minted_state.py").write_text(
        "class ReferralAttribution:\n"
        "    def __init__(self, referral_id: str, reward_amount: int) -> None:\n"
        "        self.trial_days = 14\n"
        "        self.referral_id = referral_id\n",
        encoding="utf-8",
    )
    findings = [
        v for py in sorted(planted.rglob("*.py")) for v in _commercial_violations(py, tmp_path)
    ]
    assert any("imports commercial module maistro.protocols.coins" in v for v in findings), findings
    assert any("names commercial concept 'ReferralAttribution'" in v for v in findings), findings
    assert any("names commercial concept 'reward_amount'" in v for v in findings), findings
    assert any("names commercial concept 'trial_days'" in v for v in findings), findings


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_execution_vocabulary_is_not_commercial(tmp_path: Path) -> None:
    """Honest graph code must not trip the ratchet — otherwise the gate is prose.

    Every identifier here exists in the shipped graph runtime under a different
    meaning (Run settlement, Workspace membership, learning promotion, plan
    nodes), and the module docstring is deliberately full of commercial words to
    prove prose is not scanned.
    """
    planted = tmp_path / "graph"
    planted.mkdir()
    (planted / "innocent.py").write_text(
        '"""Settle the Run, promote a learning, and bill nothing.\n\n'
        "A referral, trial or reward must never be introduced here; this docstring\n"
        'names them on purpose to prove prose is not a finding.\n"""\n'
        "from maistro.graph.durable_runs import canonical_store\n\n"
        "class WorkspaceMembershipCheck:\n"
        "    pass\n\n"
        "class PlanOutput:\n"
        "    pass\n\n"
        "def to_promotion_candidate(node_run, plan: PlanOutput) -> object:\n"
        "    return canonical_store.settle_hitl_record(node_run)\n",
        encoding="utf-8",
    )
    findings = _commercial_violations(planted / "innocent.py")
    assert not findings, f"false positives on execution vocabulary: {findings}"


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_gated_value_detector_separates_literals_from_configuration(
    tmp_path: Path,
) -> None:
    """A banked literal fails; the same name read from config is the required shape."""
    offender = tmp_path / "offender.py"
    offender.write_text(
        "TRIAL_DAYS: int = 14\n"
        "FREE_TRIAL_DAYS: int = 14\n"
        "REFERRAL_REWARD_CREDITS = 2500\n"
        "class PolicyImpl:\n"
        "    def __init__(self) -> None:\n"
        "        self.trial_days = 14\n"
        "        self.referral_reward_credits: int = 2500\n"
        "        # Provider-quota rate plan (#718) on an attribute target: still\n"
        "        # infrastructure spend, never customer-facing commercial state.\n"
        "        self.free_model_rpm = 20\n"
        'COPY = "14-day free trial"\n',
        encoding="utf-8",
    )
    # The status/reason vocabulary the referral lanes shipped on develop
    # (maistro/referral/qualification.py at 82810ee544) must stay legal: these
    # names describe states, they do not set an owner-owned amount or duration.
    configured = tmp_path / "configured.py"
    configured.write_text(
        "from maistro.config import settings\n\n"
        "TRIAL_DAYS: int = settings.trial_days\n"
        "REASON_FREE_TRIAL_ONLY = 'free_trial_only'\n"
        "TRIAL_STARTED = 'trial_started'\n"
        "REASON_MONTH_NOT_COMPLETE = 'qualifying_month_not_complete'\n"
        # Provider-quota rate plan (#718): OpenRouter's published free-tier
        # caps, priced in purchased *provider* credits — not owner-set
        # commercial values, however commercial the words read.
        "FREE_MODEL_RPD_NO_CREDITS = 50\n"
        "FREE_MODEL_RPD_WITH_CREDITS = 1000\n"
        "FREE_MODEL_RPM = 20\n"
        "GAUNTLET_TRIAL_PURPOSE = 'learning-gauntlet-trial'\n"
        "TIER_WEIGHTS = {'core': 0.4, 'episodic': 0.3}\n"
        "HYPOTHESIS = 'a trial of three candidates, unrelated to billing'\n",
        encoding="utf-8",
    )
    findings = _gated_value_violations(offender)
    assert len(findings) == 6, findings
    assert _gated_value_violations(configured) == [], _gated_value_violations(configured)
