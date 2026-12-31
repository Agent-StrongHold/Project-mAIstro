"""Operator YAML can arm strike tracking now that admin recovery exists."""

from __future__ import annotations

from pathlib import Path

import pytest

from maistro.config import settings as settings_module
from maistro.config.loader import load_yaml_config
from maistro_server.main import _security_config

ROOT = Path(__file__).resolve().parents[3]


def test_shipped_yaml_keeps_strike_tracking_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_module, "_yaml_config", None)
    load_yaml_config(ROOT / "config" / "maistro.yaml")
    assert _security_config().strike_tracking_enabled is False


def test_yaml_strike_tracking_reaches_the_server_security_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "maistro.yaml"
    config_path.write_text("security:\n  strike_tracking_enabled: true\n", encoding="utf-8")
    monkeypatch.setattr(settings_module, "_yaml_config", None)
    load_yaml_config(config_path)
    assert _security_config().strike_tracking_enabled is True
