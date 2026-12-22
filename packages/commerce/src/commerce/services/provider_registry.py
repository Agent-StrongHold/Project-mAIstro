"""Fulfillment provider registry implementation."""

from __future__ import annotations

import logging

from commerce.protocols import FulfillmentProvider

logger = logging.getLogger("commerce.services.provider_registry")


class FulfillmentProviderRegistryImpl:
    """Registry of available fulfillment providers."""

    def __init__(self) -> None:
        self._providers: dict[str, FulfillmentProvider] = {}
        self._default_provider: str | None = None

    def register(self, provider: FulfillmentProvider) -> None:
        """Register a fulfillment provider."""
        self._providers[provider.provider_type] = provider
        if self._default_provider is None:
            self._default_provider = provider.provider_type
        logger.info("Registered fulfillment provider: %s", provider.provider_type)

    def get(self, provider_type: str) -> FulfillmentProvider | None:
        """Get a provider by type."""
        return self._providers.get(provider_type)

    def list_providers(self) -> list[FulfillmentProvider]:
        """List all registered providers."""
        return list(self._providers.values())

    def get_default(self) -> FulfillmentProvider | None:
        """Get the default provider."""
        if self._default_provider:
            return self._providers.get(self._default_provider)
        # Return first provider if no default set
        return next(iter(self._providers.values()), None)

    def set_default(self, provider_type: str) -> bool:
        """Set the default provider."""
        if provider_type in self._providers:
            self._default_provider = provider_type
            return True
        return False

    def unregister(self, provider_type: str) -> bool:
        """Unregister a provider."""
        if provider_type in self._providers:
            del self._providers[provider_type]
            if self._default_provider == provider_type:
                self._default_provider = next(iter(self._providers.keys()), None)
            return True
        return False
