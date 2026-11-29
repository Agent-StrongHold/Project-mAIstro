"""Publication proofs for the root-admission identity vocabulary (#1859).

``maistro.runs`` is the published surface of the canonical execution model
(``Goal -> Graph -> Run -> NodeRun -> Attempt``). The root-admission identity
vocabulary of #1851 is published from it, so a downstream product imports the
identity types from the package instead of reaching into the submodule.

These tests pin two properties of that publication:

- the published names are the module's own objects (a re-export, not a copy
  or a shadowing definition), and they are declared in the package's
  ``__all__``;
- the leaf's consumer set is exactly the reviewed one. Every production edge
  into the vocabulary is enumerated below and must stay on that list. Stage 1
  of the M1-B1 coordination contract (``docs/coordination/41-draft.md``)
  grew the first runtime consumer: the live claim loop's read side
  (``tasks/idempotency.py``) decodes existing rows into the published record
  shapes and consults the #1852 classifier through them, deferring every
  verdict the classifier does not govern to the live assessment. The codec
  (#1893) and the classifier remain read-only leaves; no writer, SQL path or
  HTTP surface consumes the vocabulary yet.

Nothing here grants authority: constructing a DTO is not admission, and these
tests assert no admission decision.
"""

from __future__ import annotations

import ast
from pathlib import Path

import maistro.runs as runs_package
import maistro.runs.admission_identity as admission_identity
from maistro.runs import (
    AdmissionAssessment,
    AdmissionBinding,
    AdmissionRecordV2,
    CanonicalJsonObject,
    LegacyAdmissionRecord,
    RootAdmissionEnvelope,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
PACKAGE_INIT = REPO_ROOT / "packages" / "maistro-core" / "src" / "maistro" / "runs" / "__init__.py"

PUBLISHED_NAMES = (
    "AdmissionAssessment",
    "AdmissionBinding",
    "AdmissionRecordV2",
    "CanonicalJsonObject",
    "LegacyAdmissionRecord",
    "RootAdmissionEnvelope",
)


def _imports_admission_identity(tree: ast.AST) -> bool:
    """True when the module imports the admission identity leaf — either the
    submodule itself or the published vocabulary names from ``maistro.runs``."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == "maistro.runs.admission_identity":
                return True
            if node.module == "maistro.runs" and any(
                alias.name == "admission_identity" for alias in node.names
            ):
                return True
            if node.module == "maistro.runs" and any(
                alias.name in PUBLISHED_NAMES for alias in node.names
            ):
                return True
        elif isinstance(node, ast.Import):
            if any(alias.name == "maistro.runs.admission_identity" for alias in node.names):
                return True
    return False


def _production_importers() -> list[Path]:
    """Every production module that imports the admission identity leaf."""
    importers: list[Path] = []
    for src_root in sorted(REPO_ROOT.glob("packages/*/src")):
        for path in sorted(src_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            if _imports_admission_identity(tree):
                importers.append(path)
    return importers


def test_runs_package_publishes_the_admission_identity_names() -> None:
    """The identity vocabulary is importable from the package surface."""
    for name in PUBLISHED_NAMES:
        published = getattr(runs_package, name)
        assert published is getattr(admission_identity, name), (
            f"maistro.runs.{name} must be the module's own object, not a copy"
        )
        assert name in runs_package.__all__, f"maistro.runs.__all__ must declare {name}"


def test_published_names_are_importable_with_a_from_import() -> None:
    """A downstream product can `from maistro.runs import ...` the vocabulary."""
    imported = {
        "AdmissionAssessment": AdmissionAssessment,
        "AdmissionBinding": AdmissionBinding,
        "AdmissionRecordV2": AdmissionRecordV2,
        "CanonicalJsonObject": CanonicalJsonObject,
        "LegacyAdmissionRecord": LegacyAdmissionRecord,
        "RootAdmissionEnvelope": RootAdmissionEnvelope,
    }
    for name, value in imported.items():
        assert value is getattr(admission_identity, name)
        assert value is getattr(runs_package, name)


def test_the_reviewed_consumer_set_is_exactly_these_edges() -> None:
    """The vocabulary's production edges are exactly the reviewed consumers.

    Stage 1 of the M1-B1 coordination contract enumerated them; a new edge
    beyond this list — above all a writer, a store backend or an HTTP surface
    reading admission identity — means the #1845 integration grew another
    consumer and must revisit this contract at this test, not grow silently.

    The sanctioned edges, in dependency order:

    - the package publication itself (``maistro/runs/__init__.py``);
    - the #1852 replay-generation classifier
      (``tasks/admission_generation.py``), the vocabulary's first reader;
    - the #1893 row codec (``tasks/admission_codec.py``), which decodes
      stored rows into these DTOs and is consumed by nobody in turn;
    - the stage-1 read-side consumer (``tasks/idempotency.py``): the live
      claim loop decodes existing rows into the published record shapes and
      consults the classifier through them, deferring every verdict the
      classifier does not govern to the live assessment (the fence repair
      owns the write side);
    - ``_vulture_whitelist.py``, scanner input that never executes and ships
      in no wheel — enumerated so it cannot hide a future real edge.
    """
    package_src = REPO_ROOT / "packages" / "maistro-core" / "src" / "maistro"
    sanctioned = [
        PACKAGE_INIT,
        package_src / "tasks" / "admission_generation.py",
        package_src / "tasks" / "admission_codec.py",
        package_src / "tasks" / "idempotency.py",
        REPO_ROOT / "packages" / "maistro-core" / "src" / "_vulture_whitelist.py",
    ]
    importers = _production_importers()
    assert sorted(importers) == sorted(sanctioned), (
        "the admission identity vocabulary must keep exactly its reviewed "
        "production edges — the publication, the #1852 classifier, the #1893 "
        "codec, the stage-1 read-side consumer in tasks/idempotency.py, and "
        "the never-executed vulture whitelist; got "
        + ", ".join(str(path.relative_to(REPO_ROOT)) for path in importers)
    )
