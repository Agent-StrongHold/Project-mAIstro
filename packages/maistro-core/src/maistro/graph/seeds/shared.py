"""Persist bundled DAG seeds as shared GraphTemplates (#3344).

A built-in seed is usable from every Workspace and stays read-only. A row
written before templates carried ``shared`` is promoted when its content
still matches the seed. A private template that reused the seed id with
different content stays private.
"""

from __future__ import annotations

from maistro.graph.dag_registry import DagRegistry
from maistro.graph.definitions import GraphTemplate
from maistro.graph.seeds.daily_status import daily_status_seed
from maistro.graph.seeds.fusion import fusion_seed
from maistro.graph.seeds.proactive_discovery import proactive_discovery_seed
from maistro.graph.template_adapter import descriptor_to_template
from maistro.graph.templates import GraphTemplateStore

_SEED_FACTORIES = (daily_status_seed, proactive_discovery_seed, fusion_seed)


def bundled_shared_template(template_id: str, workspace_id: str) -> GraphTemplate | None:
    """Return the shared template for a bundled seed id, or None."""
    for factory in _SEED_FACTORIES:
        dag = factory()
        if str(dag.get("id") or "") != template_id:
            continue
        descriptor = DagRegistry().register(dag)
        return descriptor_to_template(descriptor, workspace_id=workspace_id, shared=True)
    return None


async def ensure_bundled_seed(
    store: GraphTemplateStore,
    template_id: str,
    *,
    workspace_id: str,
    version: int | None = None,
) -> None:
    """Register or promote a bundled seed so every Workspace can fire it."""
    seed = bundled_shared_template(template_id, workspace_id)
    if seed is None:
        return
    existing = await store.get(template_id, version=version)
    if existing is None:
        if version is not None and version != seed.version:
            return
        await store.put(seed)
        return
    if existing.shared or existing.content_hash != seed.content_hash:
        return
    await store.mark_shared(existing.template_id, existing.version)
