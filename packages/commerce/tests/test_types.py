"""Tests for commerce types."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest

from commerce.types import (
    ArtifactRef,
    ArtifactType,
    CostBreakdown,
    CustomerRecord,
    FulfillmentProviderType,
    Money,
    OrderRecord,
    OrderStatus,
    PreflightIssue,
    PreflightResult,
    PreflightSeverity,
    ProductFormat,
    ShippingAddress,
    ShippingOption,
    validate_order_status_transition,
    validate_shipping_address,
)


class TestMoney:
    def test_from_dollars(self):
        money = Money.from_dollars(19.99)
        assert money.amount_cents == 1999
        assert money.currency == "USD"

    def test_from_dollars_custom_currency(self):
        money = Money.from_dollars(10.50, "EUR")
        assert money.amount_cents == 1050
        assert money.currency == "EUR"

    def test_amount_dollars(self):
        money = Money(1999)
        assert money.amount_dollars == 19.99

    def test_str_representation(self):
        money = Money(1999, "USD")
        assert str(money) == "USD 19.99"

    def test_arithmetic(self):
        m1 = Money(1000)
        m2 = Money(500)
        # Money is frozen, so we test via properties
        assert m1.amount_cents + m2.amount_cents == 1500


class TestProductFormat:
    def test_estimate_print_cost(self):
        fmt = ProductFormat(
            id="test.format",
            name="Test Format",
            trim_size_in=(8.5, 11.0),
            bleed_size_in=(8.75, 11.25),
            min_pages=32,
            max_pages=800,
            binding="perfect",
            paper="60# White",
            cover_finish="Matte",
            interior_color="Full Color",
            print_quality="Standard",
            base_price_cents=200,
            per_page_price_cents=10,
        )
        cost = fmt.estimate_print_cost(page_count=100, quantity=2)
        # base(200) + 100*10 = 1200 per unit * 2 = 2400 cents
        assert cost.amount_cents == 2400

    def test_validate_page_count_valid(self):
        fmt = ProductFormat(
            id="test.format",
            name="Test Format",
            trim_size_in=(8.5, 11.0),
            bleed_size_in=(8.75, 11.25),
            min_pages=32,
            max_pages=800,
            binding="perfect",
            paper="60# White",
            cover_finish="Matte",
            interior_color="Full Color",
            print_quality="Standard",
            base_price_cents=200,
            per_page_price_cents=10,
        )
        valid, errors = fmt.validate_page_count(100)
        assert valid is True
        assert errors == []

    def test_validate_page_count_too_low(self):
        fmt = ProductFormat(
            id="test.format",
            name="Test Format",
            trim_size_in=(8.5, 11.0),
            bleed_size_in=(8.75, 11.25),
            min_pages=32,
            max_pages=800,
            binding="perfect",
            paper="60# White",
            cover_finish="Matte",
            interior_color="Full Color",
            print_quality="Standard",
            base_price_cents=200,
            per_page_price_cents=10,
        )
        valid, errors = fmt.validate_page_count(20)
        assert valid is False
        assert any("below minimum" in e for e in errors)

    def test_validate_page_count_too_high(self):
        fmt = ProductFormat(
            id="test.format",
            name="Test Format",
            trim_size_in=(8.5, 11.0),
            bleed_size_in=(8.75, 11.25),
            min_pages=32,
            max_pages=800,
            binding="perfect",
            paper="60# White",
            cover_finish="Matte",
            interior_color="Full Color",
            print_quality="Standard",
            base_price_cents=200,
            per_page_price_cents=10,
        )
        valid, errors = fmt.validate_page_count(900)
        assert valid is False
        assert any("exceeds maximum" in e for e in errors)

    def test_validate_page_count_odd(self):
        fmt = ProductFormat(
            id="test.format",
            name="Test Format",
            trim_size_in=(8.5, 11.0),
            bleed_size_in=(8.75, 11.25),
            min_pages=32,
            max_pages=800,
            binding="perfect",
            paper="60# White",
            cover_finish="Matte",
            interior_color="Full Color",
            print_quality="Standard",
            base_price_cents=200,
            per_page_price_cents=10,
        )
        valid, errors = fmt.validate_page_count(33)
        assert valid is False
        assert any("must be even" in e for e in errors)


class TestShippingAddress:
    def test_to_dict(self):
        addr = ShippingAddress(
            name="John Doe",
            street1="123 Main St",
            street2="Apt 4B",
            city="San Francisco",
            state_code="CA",
            postcode="94102",
            country_code="US",
            phone_number="+15551234567",
        )
        d = addr.to_dict()
        assert d["name"] == "John Doe"
        assert d["street1"] == "123 Main St"
        assert d["street2"] == "Apt 4B"
        assert d["city"] == "San Francisco"
        assert d["state_code"] == "CA"
        assert d["postcode"] == "94102"
        assert d["country_code"] == "US"
        assert d["phone_number"] == "+15551234567"

    def test_from_dict(self):
        data = {
            "name": "Jane Doe",
            "street1": "456 Oak Ave",
            "street2": "",
            "city": "New York",
            "state_code": "NY",
            "postcode": "10001",
            "country_code": "US",
            "phone_number": "+15557654321",
        }
        addr = ShippingAddress.from_dict(data)
        assert addr.name == "Jane Doe"
        assert addr.street1 == "456 Oak Ave"
        assert addr.city == "New York"
        assert addr.state_code == "NY"
        assert addr.postcode == "10001"
        assert addr.country_code == "US"


class TestOrderRecord:
    def test_can_transition_to_valid(self):
        order = OrderRecord(status=OrderStatus.PENDING.value)
        assert order.can_transition_to(OrderStatus.CONFIRMED) is True
        assert order.can_transition_to(OrderStatus.CANCELLED) is True

    def test_can_transition_to_invalid(self):
        order = OrderRecord(status=OrderStatus.PENDING.value)
        assert order.can_transition_to(OrderStatus.SHIPPED) is False
        assert order.can_transition_to(OrderStatus.FULFILLED) is False

    def test_status_transition_flow(self):
        # Test the full flow
        order = OrderRecord(status=OrderStatus.PENDING.value)
        assert order.can_transition_to(OrderStatus.CONFIRMED)

        order.status = OrderStatus.CONFIRMED.value
        assert order.can_transition_to(OrderStatus.PREFLIGHTING)

        order.status = OrderStatus.PREFLIGHTING.value
        assert order.can_transition_to(OrderStatus.SUBMITTING)
        assert order.can_transition_to(OrderStatus.PREFLIGHT_FAILED)

        order.status = OrderStatus.SUBMITTING.value
        assert order.can_transition_to(OrderStatus.SUBMITTED)

        order.status = OrderStatus.SUBMITTED.value
        assert order.can_transition_to(OrderStatus.PRODUCING)

        order.status = OrderStatus.PRODUCING.value
        assert order.can_transition_to(OrderStatus.SHIPPED)

        order.status = OrderStatus.SHIPPED.value
        assert order.can_transition_to(OrderStatus.DELIVERED)

        order.status = OrderStatus.DELIVERED.value
        assert order.can_transition_to(OrderStatus.FULFILLED)

        # Terminal states
        order.status = OrderStatus.FULFILLED.value
        assert not order.can_transition_to(OrderStatus.CANCELLED)

        order.status = OrderStatus.CANCELLED.value
        assert not order.can_transition_to(OrderStatus.PENDING)

    def test_cost_properties(self):
        order = OrderRecord(
            price_paid_cents=2999,
            print_cost_cents=1500,
            shipping_cost_cents=499,
            tax_cost_cents=200,
        )
        assert order.price_paid.amount_cents == 2999
        assert order.print_cost.amount_cents == 1500
        assert order.shipping_cost.amount_cents == 499
        assert order.tax_cost.amount_cents == 200
        assert order.total_cost.amount_cents == 1500 + 499 + 200  # 2199


class TestPreflightResult:
    def test_errors_and_warnings_properties(self):
        result = PreflightResult(
            passed=False,
            issues=[
                PreflightIssue(severity=PreflightSeverity.ERROR, code="E1", message="Error 1"),
                PreflightIssue(severity=PreflightSeverity.WARNING, code="W1", message="Warning 1"),
                PreflightIssue(severity=PreflightSeverity.ERROR, code="E2", message="Error 2"),
            ],
        )
        assert len(result.errors) == 2
        assert len(result.warnings) == 1
        assert result.errors[0].code == "E1"
        assert result.warnings[0].code == "W1"


class TestCostBreakdown:
    def test_calculate(self):
        breakdown = CostBreakdown.calculate(
            print_cost=Money(1500),
            shipping_cost=Money(499),
            tax_cost=Money(200),
            discount=Money(100),
        )
        assert breakdown.print_cost.amount_cents == 1500
        assert breakdown.shipping_cost.amount_cents == 499
        assert breakdown.tax_cost.amount_cents == 200
        assert breakdown.discount.amount_cents == 100
        assert breakdown.total.amount_cents == 1500 + 499 + 200 - 100  # 2099


class TestValidateOrderStatusTransition:
    def test_valid_transitions(self):
        assert validate_order_status_transition("PENDING", "CONFIRMED") is True
        assert validate_order_status_transition("CONFIRMED", "PREFLIGHTING") is True
        assert validate_order_status_transition("PREFLIGHTING", "SUBMITTING") is True
        assert validate_order_status_transition("SUBMITTING", "SUBMITTED") is True
        assert validate_order_status_transition("SUBMITTED", "PRODUCING") is True
        assert validate_order_status_transition("PRODUCING", "SHIPPED") is True
        assert validate_order_status_transition("SHIPPED", "DELIVERED") is True
        assert validate_order_status_transition("DELIVERED", "FULFILLED") is True

    def test_invalid_transitions(self):
        assert validate_order_status_transition("PENDING", "SHIPPED") is False
        assert validate_order_status_transition("CONFIRMED", "FULFILLED") is False
        assert validate_order_status_transition("FULFILLED", "PENDING") is False
        assert validate_order_status_transition("CANCELLED", "CONFIRMED") is False

    def test_cancel_from_any_state(self):
        # Cancel should be valid from most states
        assert validate_order_status_transition("PENDING", "CANCELLED") is True
        assert validate_order_status_transition("CONFIRMED", "CANCELLED") is True
        assert validate_order_status_transition("PREFLIGHTING", "CANCELLED") is True
        assert validate_order_status_transition("SUBMITTING", "CANCELLED") is True
        assert validate_order_status_transition("SUBMITTED", "CANCELLED") is True
        assert validate_order_status_transition("PRODUCING", "CANCELLED") is True
        assert validate_order_status_transition("SHIPPED", "CANCELLED") is False  # Shipped can't be cancelled
        assert validate_order_status_transition("DELIVERED", "CANCELLED") is False


class TestValidateShippingAddress:
    def test_valid_address(self):
        addr = ShippingAddress(
            name="John Doe",
            street1="123 Main St",
            city="San Francisco",
            postcode="94102",
            country_code="US",
        )
        errors = validate_shipping_address(addr)
        assert errors == []

    def test_missing_name(self):
        addr = ShippingAddress(
            name="",
            street1="123 Main St",
            city="San Francisco",
            postcode="94102",
            country_code="US",
        )
        errors = validate_shipping_address(addr)
        assert "name is required" in errors

    def test_missing_street1(self):
        addr = ShippingAddress(
            name="John Doe",
            street1="",
            city="San Francisco",
            postcode="94102",
            country_code="US",
        )
        errors = validate_shipping_address(addr)
        assert "street1 is required" in errors

    def test_missing_city(self):
        addr = ShippingAddress(
            name="John Doe",
            street1="123 Main St",
            city="",
            postcode="94102",
            country_code="US",
        )
        errors = validate_shipping_address(addr)
        assert "city is required" in errors

    def test_missing_postcode(self):
        addr = ShippingAddress(
            name="John Doe",
            street1="123 Main St",
            city="San Francisco",
            postcode="",
            country_code="US",
        )
        errors = validate_shipping_address(addr)
        assert "postcode is required" in errors

    def test_missing_country_code(self):
        addr = ShippingAddress(
            name="John Doe",
            street1="123 Main St",
            city="San Francisco",
            postcode="94102",
            country_code="",
        )
        errors = validate_shipping_address(addr)
        assert "country_code is required" in errors


class TestEnums:
    def test_order_status_values(self):
        assert OrderStatus.PENDING.value == "PENDING"
        assert OrderStatus.CONFIRMED.value == "CONFIRMED"
        assert OrderStatus.FULFILLED.value == "FULFILLED"

    def test_fulfillment_provider_type(self):
        assert FulfillmentProviderType.LULU.value == "lulu"
        assert FulfillmentProviderType.CUSTOM.value == "custom"

    def test_preflight_severity(self):
        assert PreflightSeverity.ERROR.value == "error"
        assert PreflightSeverity.WARNING.value == "warning"

    def test_artifact_type(self):
        assert ArtifactType.INTERIOR_PDF.value == "interior_pdf"
        assert ArtifactType.COVER_PDF.value == "cover_pdf"
