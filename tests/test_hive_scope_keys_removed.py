"""Hive shared-key trust is gone from core, server, and deployment config (#3343)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_KEYS = ("WORKSPACE_SCOPE_KEY", "TASK_DELEGATION_KEY")
_ROOTS = (
    ROOT / "packages" / "maistro-core" / "src",
    ROOT / "packages" / "maistro-server" / "src",
    ROOT / "docker-compose.yml",
    ROOT / "deploy",
    ROOT / "install.sh",
    ROOT / ".env.example",
)


def _files() -> list[Path]:
    found: list[Path] = []
    for root in _ROOTS:
        if root.is_file():
            found.append(root)
            continue
        found.extend(
            path
            for path in root.rglob("*")
            if path.is_file()
            and (
                path.suffix in {".py", ".yml", ".yaml", ".sh", ".md", ".env", ".example"}
                or path.name.endswith(".env.example")
            )
        )
    return found


def test_workspace_scope_and_task_delegation_keys_are_gone() -> None:
    hits: list[str] = []
    for path in _files():
        text = path.read_text(encoding="utf-8")
        for key in _KEYS:
            if key in text:
                hits.append(f"{path.relative_to(ROOT)}: {key}")
    assert hits == []
