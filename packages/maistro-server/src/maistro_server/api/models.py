"""GET /v1/models — list the deployment gateway's live model catalog.

Open WebUI reads this endpoint to populate its model selector. The list
comes from the approved gateway discovery seam. A missing gateway returns
an empty list. A failed catalog read returns 503 and does not include the
credential or the gateway URL.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from maistro.capabilities.providers.llm_gateway import GatewayEndpoint, discover_gateway_models
from maistro.config.gateway_key import effective_gateway_key
from maistro.config.settings import get_settings
from maistro_server.api.auth import RequireAuth

router = APIRouter(prefix="/v1", tags=["openai-compat"])


class ModelInfo(BaseModel):
    id: str
    object: str = "model"
    created: int = 0
    owned_by: str = "gateway"


class ModelList(BaseModel):
    object: str = "list"
    data: list[ModelInfo]


def _gateway_endpoint() -> GatewayEndpoint:
    settings = get_settings()
    key = (
        effective_gateway_key(
            maistro_key=os.getenv("MAISTRO_LLM_API_KEY"),
            litellm_key=os.getenv("LITELLM_API_KEY"),
            proxy_alias=os.getenv("LITELLM_PROXY_KEY"),
            master_alias=settings.litellm.master_key,
        )
        or ""
    )
    return GatewayEndpoint(base_url=settings.litellm.base_url, api_key=key)


@router.get("/models")
async def list_models(_auth: RequireAuth) -> ModelList:
    endpoint = _gateway_endpoint()
    if not endpoint.base_url.strip():
        return ModelList(data=[])
    found = await discover_gateway_models(endpoint)
    if found.error is not None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, found.error.message)
    return ModelList(data=[ModelInfo(id=model_id) for model_id in found.models])
