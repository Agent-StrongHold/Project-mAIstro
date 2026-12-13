"""Pytest configuration for commerce tests."""

from __future__ import annotations

import pytest
from uuid import uuid4

from commerce.types import (
    CustomerRecord,
    OrderRecord,
    OrderStatus,
    ProductFormat,
    ShippingAddress,
    Money,
    UUID,
)


@pytest.fixture
def sample_customer() -> CustomerRecord:
    return CustomerRecord(
        id=uuid4(),
        email="test@example.com",
        name="Test Customer",
        phone="+15551234567",
    )


@pytest.fixture
def sample_product_format() -> ProductFormat:
    return ProductFormat(
        id="0750X0750.FC.STD.PB.060UW444.MXX",
        name="7.5x7.5 Small Square, standard color, perfect bind, matte",
        trim_size_in=(7.5, 7.5),
        bleed_size_in=(7.75, 7.75),
        min_pages=32,
        max_pages=800,
        binding="perfect",
        paper="60# Uncoated White",
        cover_finish="Matte",
        interior_color="Full Color",
        print_quality="Standard",
        base_price_cents=207,
        per_page_price_cents=5,
    )


@pytest.fixture
def sample_shipping_address() -> ShippingAddress:
    return ShippingAddress(
        name="Test Customer",
        street1="123 Main St",
        city="San Francisco",
        state_code="CA",
        postcode="94102",
        country_code="US",
    )


@pytest.fixture
def sample_order(sample_customer: CustomerRecord, sample_product_format: ProductFormat) -> OrderRecord:
    return OrderRecord(
        customer_id=sample_customer.id,
        workspace_id=uuid4(),
        product_format_id=sample_product_format.id,
        status=OrderStatus.PENDING.value,
        variables={"title": "Test Book"},
    )


@pytest.fixture
def sample_money() -> Money:
    return Money.from_dollars(19.99)


# Make uuid4 available as fixture
@pytest.fixture
def uuid_gen():
    return uuid4
