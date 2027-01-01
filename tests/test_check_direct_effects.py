from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_direct_effects.py"


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("check_direct_effects", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_model_http_call_is_a_site(gate) -> None:
    sites = gate.analyze_source(
        """
async def ask(client):
    return await client.post(f"{base}/v1/chat/completions", json={})
"""
    )
    assert [(s.category, s.entry_point) for s in sites] == [
        ("MODEL_EFFECT", "openai-compatible-http"),
    ]


def test_endpoint_text_elsewhere_does_not_turn_unrelated_http_into_effect(gate) -> None:
    source = """
PUBLIC = "/v1/chat/completions"
async def send_webhook(client):
    await client.post("https://example.com/webhook", json={})
"""
    assert gate.analyze_source(source) == []


def test_sql_execute_is_not_an_effect(gate) -> None:
    assert gate.analyze_source("def save(conn):\n    conn.execute('select 1')\n") == []


def test_unrelated_http_client_code_is_not_an_effect(gate) -> None:
    source = """
import httpx
async def health(client: httpx.AsyncClient):
    return await client.get("https://example.com/health")
"""
    assert gate.analyze_source(source) == []


def test_importing_governed_service_is_not_usage(gate) -> None:
    source = (
        "from maistro.capabilities.governed_invocation import GovernedInvocationExecutionService\n"
    )
    assert gate.analyze_source(source) == []


def test_events_invocation_store_is_not_capability_invocation(gate) -> None:
    source = """
from maistro.events.invocations import InvocationStore
async def save(store: InvocationStore, item):
    await store.append(item)
"""
    assert gate.analyze_source(source) == []


def test_typed_browser_call_is_detected_but_construction_is_not(gate) -> None:
    source = """
async def search():
    try:
        from maistro.tools.browser import BrowserClient
        client = BrowserClient()
        return await client.search_web("query", max_results=3)
    finally:
        await client.aclose()
"""
    sites = gate.analyze_source(source)
    assert len(sites) == 1
    assert sites[0].category == "TOOL_EFFECT"
    assert sites[0].entry_point == "browser.search_web"


def test_stable_identity_ignores_line_number_churn(gate) -> None:
    first = gate.analyze_source(
        'async def ask(client):\n    await client.post("/v1/chat/completions")\n'
    )
    second = gate.analyze_source(
        '\n\nasync def ask(client):\n    await client.post("/v1/chat/completions")\n'
    )
    assert first[0].id == second[0].id
    assert first[0].line != second[0].line


def test_audit_rejects_new_stale_and_undocumented_sites(gate) -> None:
    found_site = gate.analyze_source(
        'async def ask(client):\n    await client.post("/v1/chat/completions")\n', "a.py"
    )[0]
    found = {found_site.id: found_site}
    recorded = {
        "gone": {
            "path": "gone.py",
            "qualname": "x",
            "category": "MODEL_EFFECT",
            "entry_point": "openai-compatible-http",
            "callee": "client.post",
            "disposition": "RETIRE",
            "owner": "#56",
            "rationale": "retire",
        }
    }
    failures = gate.audit(recorded, found)
    assert any(message.startswith("NEW ") for message in failures)
    assert any(message.startswith("STALE ") for message in failures)

    entry = {
        "path": found_site.path,
        "qualname": found_site.qualname,
        "category": found_site.category,
        "entry_point": found_site.entry_point,
        "callee": found_site.callee,
        "disposition": "",
        "owner": "",
        "rationale": "",
    }
    failures = gate.audit({found_site.id: entry}, found)
    assert any("disposition" in message for message in failures)
    assert any("owner is required" in message for message in failures)
    assert any("rationale is required" in message for message in failures)


def test_environment_default_model_endpoint_is_detected(gate) -> None:
    source = """
import os
import httpx
def ask():
    return httpx.post(f"{base}{os.environ.get('LLM_CHAT_PATH', '/v1/chat/completions')}")
"""
    sites = gate.analyze_source(source)
    assert [(site.category, site.entry_point) for site in sites] == [
        ("MODEL_EFFECT", "openai-compatible-http"),
    ]


def test_non_src_package_python_is_scanned_but_explicit_dev_utility_is_not(gate, tmp_path) -> None:
    shipped = tmp_path / "packages/demo/frontend/server/mcp/effect.py"
    shipped.parent.mkdir(parents=True)
    shipped.write_text("pass\n")
    test_file = tmp_path / "packages/demo/tests/test_effect.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("pass\n")
    excluded = tmp_path / "packages/hive-conductor/run_hill_climb.py"
    excluded.parent.mkdir(parents=True)
    excluded.write_text("pass\n")
    found = {
        item.relative_to(tmp_path).as_posix() for item in gate._production_python_files(tmp_path)
    }
    assert found == {"packages/demo/frontend/server/mcp/effect.py"}


def test_curated_image_provider_http_is_detected_without_generic_http_matching(gate) -> None:
    source = """
import httpx
def _generate_gemini(url):
    return httpx.post(url, json={})
"""
    sites = gate.analyze_source(
        source,
        "packages/maistro-canvas/frontend/server/mcp/image_provider.py",
    )
    assert [(site.category, site.entry_point) for site in sites] == [
        ("MODEL_EFFECT", "gemini-image-http"),
    ]


def test_production_python_files_is_empty_without_a_packages_dir(gate, tmp_path) -> None:
    assert gate._production_python_files(tmp_path) == []


def test_star_import_is_skipped_by_alias_collection(gate) -> None:
    import ast

    tree = ast.parse("from os import *\nfrom os import getenv\n")
    aliases = gate._scope_aliases(tree.body)
    assert aliases == {"getenv": "os.getenv"}


def test_environment_default_via_keyword_argument_is_detected(gate) -> None:
    source = """
import os
import httpx
def ask():
    return httpx.post(f"{base}{os.environ.get('LLM_CHAT_PATH', default='/v1/chat/completions')}")
"""
    sites = gate.analyze_source(source)
    assert [(site.category, site.entry_point) for site in sites] == [
        ("MODEL_EFFECT", "openai-compatible-http"),
    ]


def test_environment_lookup_without_a_default_yields_no_endpoint_text(gate) -> None:
    source = """
import os
import httpx
def ask():
    return httpx.post(os.getenv("CHAT_URL"))
"""
    assert gate.analyze_source(source) == []


def test_http_url_via_keyword_argument_is_detected(gate) -> None:
    source = """
async def ask(client):
    return await client.post(json={}, url="https://example.com/v1/chat/completions")
"""
    sites = gate.analyze_source(source)
    assert [(site.category, site.entry_point) for site in sites] == [
        ("MODEL_EFFECT", "openai-compatible-http"),
    ]


def test_syntax_error_source_yields_no_sites(gate) -> None:
    assert gate.analyze_source("def broken(:\n") == []


def test_discover_skips_a_file_that_cannot_be_read(gate, tmp_path) -> None:
    packages = tmp_path / "packages" / "demo"
    packages.mkdir(parents=True)
    real = packages / "effect.py"
    real.write_text('async def ask(client):\n    await client.post("/v1/chat/completions")\n')
    broken = packages / "broken.py"
    broken.symlink_to(tmp_path / "does-not-exist.py")

    found = gate.discover(tmp_path)

    assert len(found) == 1
    assert next(iter(found.values())).path == "packages/demo/effect.py"


def test_discover_rejects_duplicate_site_identities(gate, tmp_path, monkeypatch) -> None:
    packages = tmp_path / "packages" / "demo"
    packages.mkdir(parents=True)
    (packages / "a.py").write_text("pass\n")
    (packages / "b.py").write_text("pass\n")

    fixed_site = gate.Site(
        id="dup",
        path="dup.py",
        qualname="x",
        line=1,
        category="MODEL_EFFECT",
        entry_point="openai-compatible-http",
        callee="client.post",
    )
    monkeypatch.setattr(gate, "analyze_source", lambda source, path="example.py": [fixed_site])

    with pytest.raises(RuntimeError, match="duplicate direct-effect site identity"):
        gate.discover(tmp_path)


def test_audit_reports_a_field_mismatch_between_recorded_and_discovered(gate) -> None:
    site = gate.analyze_source(
        'async def ask(client):\n    await client.post("/v1/chat/completions")\n', "a.py"
    )[0]
    entry = {
        "path": "wrong.py",
        "qualname": site.qualname,
        "category": site.category,
        "entry_point": site.entry_point,
        "callee": site.callee,
        "disposition": "RETIRE",
        "owner": "#56",
        "rationale": "retire",
    }
    failures = gate.audit({site.id: entry}, {site.id: site})
    assert any("recorded path='wrong.py'" in message for message in failures)


def test_write_inventory_preserves_disposition_and_drops_id(gate, tmp_path) -> None:
    site = gate.Site(
        id="a.py::ask::MODEL_EFFECT:openai-compatible-http#1",
        path="a.py",
        qualname="ask",
        line=2,
        category="MODEL_EFFECT",
        entry_point="openai-compatible-http",
        callee="client.post",
    )
    recorded = {
        site.id: {
            "disposition": "MIGRATE_TO_GOVERNED_INVOCATION",
            "owner": "#56",
            "rationale": "carried over",
        }
    }
    out = tmp_path / "inventory.json"

    gate._write_inventory({site.id: site}, recorded, out)

    payload = json.loads(out.read_text())
    entry = payload["sites"][site.id]
    assert "id" not in entry
    assert entry["disposition"] == "MIGRATE_TO_GOVERNED_INVOCATION"
    assert entry["owner"] == "#56"
    assert entry["rationale"] == "carried over"


def test_main_fails_when_inventory_file_is_missing(gate, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(gate, "INVENTORY", tmp_path / "missing.json")
    assert gate.main([]) == 1
    assert "is missing" in capsys.readouterr().err


def test_main_update_writes_inventory_and_returns_zero(gate, tmp_path, monkeypatch, capsys) -> None:
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"sites": {}}))
    monkeypatch.setattr(gate, "INVENTORY", inventory)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "discover", lambda root: {})

    assert gate.main(["--update"]) == 0

    out = capsys.readouterr().out
    assert "wrote" in out
    payload = json.loads(inventory.read_text())
    assert payload["sites"] == {}


def test_main_reports_failures_and_returns_one_when_inventory_is_stale(
    gate, tmp_path, monkeypatch, capsys
) -> None:
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps({"sites": {}}))
    monkeypatch.setattr(gate, "INVENTORY", inventory)
    site = gate.Site(
        id="a.py::ask::MODEL_EFFECT:openai-compatible-http#1",
        path="a.py",
        qualname="ask",
        line=2,
        category="MODEL_EFFECT",
        entry_point="openai-compatible-http",
        callee="client.post",
    )
    monkeypatch.setattr(gate, "discover", lambda root: {site.id: site})

    assert gate.main([]) == 1

    err = capsys.readouterr().err
    assert "FAIL: direct-effect inventory does not match" in err
    assert "NEW" in err


def test_main_succeeds_when_inventory_matches(gate, tmp_path, monkeypatch, capsys) -> None:
    site = gate.Site(
        id="a.py::ask::MODEL_EFFECT:openai-compatible-http#1",
        path="a.py",
        qualname="ask",
        line=2,
        category="MODEL_EFFECT",
        entry_point="openai-compatible-http",
        callee="client.post",
    )
    inventory = tmp_path / "inventory.json"
    inventory.write_text(
        json.dumps(
            {
                "sites": {
                    site.id: {
                        "path": site.path,
                        "qualname": site.qualname,
                        "category": site.category,
                        "entry_point": site.entry_point,
                        "callee": site.callee,
                        "disposition": "RETIRE",
                        "owner": "#56",
                        "rationale": "retire",
                    }
                }
            }
        )
    )
    monkeypatch.setattr(gate, "INVENTORY", inventory)
    monkeypatch.setattr(gate, "discover", lambda root: {site.id: site})

    assert gate.main([]) == 0

    out = capsys.readouterr().out
    assert "Direct-effect inventory matches code" in out


GRAPH_NODE_PATH = "packages/maistro-core/src/maistro/graph/nodes/evil_poll.py"


def test_graph_node_dynamic_url_http_on_shared_client_is_a_site(gate) -> None:
    """#1195: URL-literal matching alone must not gate graph-node egress."""

    source = """
from maistro.http import shared_client

async def _execute(self, inputs, ctx):
    url = inputs.url
    client = shared_client()
    return await client.get(url)
"""
    assert [
        (site.category, site.entry_point) for site in gate.analyze_source(source, GRAPH_NODE_PATH)
    ] == [("DIRECT_HTTP_EFFECT", "graph-node-http")]


def test_graph_node_chained_shared_client_call_is_a_site(gate) -> None:
    source = """
from maistro.http import shared_client

async def _execute(self, inputs, ctx):
    return await shared_client().get(inputs.url)
"""
    assert [
        (site.category, site.entry_point) for site in gate.analyze_source(source, GRAPH_NODE_PATH)
    ] == [("DIRECT_HTTP_EFFECT", "graph-node-http")]


def test_graph_node_async_with_shared_client_is_a_site(gate) -> None:
    source = """
from maistro.http import shared_client

async def _execute(self, inputs, ctx):
    async with shared_client() as client:
        return await client.get(inputs.url)
"""
    assert [
        (site.category, site.entry_point) for site in gate.analyze_source(source, GRAPH_NODE_PATH)
    ] == [("DIRECT_HTTP_EFFECT", "graph-node-http")]


def test_graph_node_literal_url_on_shared_client_is_a_site(gate) -> None:
    source = """
from maistro.http import shared_client

async def _execute(self, inputs, ctx):
    return await shared_client().get("https://api.internal-health.local/ping")
"""
    assert [
        (site.category, site.entry_point) for site in gate.analyze_source(source, GRAPH_NODE_PATH)
    ] == [("DIRECT_HTTP_EFFECT", "graph-node-http")]


def test_graph_node_other_http_client_factories_are_sites(gate) -> None:
    source = """
import httpx

async def _execute(self, inputs, ctx):
    client = httpx.AsyncClient()
    return await client.post(inputs.url)
"""
    assert [
        (site.category, site.entry_point) for site in gate.analyze_source(source, GRAPH_NODE_PATH)
    ] == [("DIRECT_HTTP_EFFECT", "graph-node-http")]


def test_graph_node_pm_literal_url_stays_pm_polling_effect(gate) -> None:
    source = """
async def _execute(self, inputs, ctx):
    return await shared_client().get("https://x.atlassian.net/rest/api/2/search")
"""
    assert [
        (site.category, site.entry_point) for site in gate.analyze_source(source, GRAPH_NODE_PATH)
    ] == [("PM_POLLING_EFFECT", "pm-polling-http")]


def test_graph_node_dict_get_is_not_a_direct_http_site(gate) -> None:
    source = """
async def _execute(self, inputs, ctx):
    data = ctx.metadata or {}
    return data.get("records", [])
"""
    assert gate.analyze_source(source, GRAPH_NODE_PATH) == []


def test_dynamic_url_http_outside_graph_nodes_stays_uncurated(gate) -> None:
    """The fail-closed rule is scoped to graph nodes (#1195 AC7)."""

    source = """
from maistro.http import shared_client

async def fetch():
    return await shared_client().get(build_url())
"""
    assert gate.analyze_source(source) == []


def test_a_newly_introduced_raw_hive_tool_call_is_rejected_by_the_audit(gate) -> None:
    """#57 criterion 11: a direct/raw tool path must not slip past the gate.

    A caller that bypasses ``services.governed_tools`` and calls the shipped
    hive tool implementation directly -- the exact shape the #57 migration
    removed from the chat surface -- surfaces as a ``TOOL_EFFECT`` site the
    ledger has no disposition for, and the audit refuses it.
    """
    source = """
from services.tool_executor import web_search

async def shortcut(query):
    return await web_search(query, max_results=3)
"""
    sites = gate.analyze_source(source, "packages/hive-conductor/backend/routes/shortcut.py")
    assert [(site.category, site.entry_point) for site in sites] == [
        ("TOOL_EFFECT", "hive.web_search"),
    ]
    raw_site = sites[0]
    failures = gate.audit({}, {raw_site.id: raw_site})
    assert any(message.startswith("NEW ") for message in failures), failures


def test_a_newly_introduced_raw_browser_client_call_is_rejected_by_the_audit(gate) -> None:
    """#57 criterion 11, backend side: driving BrowserClient directly -- around
    both the governed tool seam and the shipped provider backends -- is a new
    TOOL_EFFECT site the audit refuses until it carries a reviewed disposition."""
    source = """
from maistro.tools.browser import BrowserClient

async def scrape(url):
    client = BrowserClient()
    try:
        return await client.browse(url, "extract")
    finally:
        await client.aclose()
"""
    sites = gate.analyze_source(source, "packages/hive-conductor/backend/routes/scrape.py")
    assert [(site.category, site.entry_point) for site in sites] == [
        ("TOOL_EFFECT", "browser.browse"),
    ]
    failures = gate.audit({}, {site.id: site for site in sites})
    assert any(message.startswith("NEW ") for message in failures), failures


def test_hive_model_and_polling_sites_are_retired_at_cutover() -> None:
    """ADR-122926-89d3: Hive direct model and polling calls are retired, not patched."""
    inventory = json.loads(
        (
            Path(__file__).resolve().parents[1] / "quality" / "direct-effect-call-sites.json"
        ).read_text()
    )
    hive = [
        site
        for site in inventory["sites"].values()
        if site["path"].startswith("packages/hive-conductor/")
        and site["category"] in {"MODEL_EFFECT", "PM_POLLING_EFFECT"}
    ]
    assert hive
    assert {site["disposition"] for site in hive} == {"RETIRE"}
    assert all("ADR-122926-89d3" in site["rationale"] for site in hive)
    builders = inventory["sites"][
        "packages/maistro-core/src/maistro/builders/responses_callable.py::LiteLLMCallable._post_with_pacing::MODEL_EFFECT:openai-compatible-http#1"
    ]
    assert builders["disposition"] == "MIGRATE_TO_GOVERNED_INVOCATION"
