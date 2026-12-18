"""Pricing service: evidence validation, freshness, cache, stale fallback."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from puspa.pricing.service import (
    PricingError,
    PricingService,
    classify_freshness,
    make_evidence,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


class _Clock:
    def __init__(self):
        self.moment = NOW

    def __call__(self):
        return self.moment

    def advance(self, **kwargs):
        self.moment += timedelta(**kwargs)


def _evidence(price, *, source="Tokopedia", observed_at=NOW, shipping=None):
    return make_evidence(
        source=source,
        source_url=f"https://example.com/{source.lower()}",
        price=price,
        observed_at=observed_at,
        excerpt=f"harga {price}",
        shipping=shipping,
        now=NOW,
    )


def test_evidence_validation_and_id():
    item = _evidence("1500000", shipping=10000)
    assert item.price == Decimal(1500000)
    assert item.total == Decimal(1510000)
    assert item.evidence_id.startswith("price-")
    assert _evidence("1500000", shipping=10000).evidence_id == item.evidence_id
    for kwargs in (
        {"price": 0},
        {"price": -5},
        {"price": "bukan angka"},
        {"price": 100, "currency": "RUPIAH"},
        {"price": 100, "source_url": "javascript:alert(1)"},
        {"price": 100, "source": " "},
        {"price": 100, "observed_at": NOW + timedelta(hours=1)},
        {"price": 100, "shipping": -1},
    ):
        base = {"source": "Toko", "source_url": "https://example.com/x", "now": NOW}
        with pytest.raises(PricingError):
            make_evidence(**{**base, **kwargs})


def test_freshness_classification():
    assert classify_freshness(NOW, now=NOW)[0] == "fresh"
    assert classify_freshness(NOW - timedelta(minutes=31), now=NOW)[0] == "stale"
    assert classify_freshness(NOW - timedelta(hours=7), now=NOW)[0] == "expired"
    label, age = classify_freshness(NOW - timedelta(minutes=10), now=NOW)
    assert label == "fresh" and age == 600


def test_cache_hit_skips_fetcher_and_sorts_cheapest_first():
    clock = _Clock()
    service = PricingService(clock=clock)
    calls = []

    def fetcher(query):
        calls.append(query)
        return [_evidence(200), _evidence(100, source="Shopee", shipping=50)]

    quote = service.get_prices("  HP   Baru ", fetcher)
    assert quote.query == "hp baru"  # normalized cache key
    assert quote.best.source == "Shopee"  # total 150 < 200
    assert quote.freshness == "fresh" and quote.from_cache is False
    again = service.get_prices("hp baru", fetcher)
    assert again.from_cache is True
    assert calls == ["hp baru"]  # fetcher ran once
    assert service.stats()["hits"] == 1


def test_expired_cache_refetches_and_force_refresh_bypasses():
    clock = _Clock()
    service = PricingService(clock=clock, ttl_seconds=60)
    prices = iter([100, 90, 80])
    fetcher = lambda query: [_evidence(next(prices), observed_at=clock())]  # noqa: E731
    assert service.get_prices("hp", fetcher).best.price == Decimal(100)
    clock.advance(seconds=61)
    refreshed = service.get_prices("hp", fetcher)
    assert refreshed.best.price == Decimal(90) and refreshed.from_cache is False
    forced = service.get_prices("hp", fetcher, force_refresh=True)
    assert forced.best.price == Decimal(80)


def test_stale_fallback_on_fetch_failure_then_expired_raises():
    clock = _Clock()
    service = PricingService(clock=clock, ttl_seconds=60, stale_seconds=3600)
    service.get_prices("hp", lambda query: [_evidence(100, observed_at=clock())])
    clock.advance(seconds=120)  # stale, inside stale window

    def broken(query):
        raise RuntimeError("marketplace down")

    quote = service.get_prices("hp", broken)
    assert quote.freshness == "stale" and quote.from_cache is True
    assert quote.age_seconds == 120
    assert service.stats()["stale_served"] == 1
    clock.advance(hours=2)  # beyond stale window
    with pytest.raises(PricingError):
        service.get_prices("hp", broken)


def test_no_cache_and_failure_or_empty_raises():
    service = PricingService(clock=_Clock())
    with pytest.raises(PricingError):
        service.get_prices("hp", lambda query: [])
    with pytest.raises(PricingError):
        service.get_prices("  ", lambda query: [_evidence(1)])


def test_mixed_currencies_rejected_and_invalidate():
    service = PricingService(clock=_Clock())
    usd = make_evidence(
        source="Toko",
        source_url="https://example.com/usd",
        price=10,
        currency="USD",
        observed_at=NOW,
        now=NOW,
    )
    with pytest.raises(PricingError):
        service.get_prices("hp", lambda query: [_evidence(100), usd])
    service.get_prices("hp", lambda query: [_evidence(100)])
    assert service.invalidate("HP") == 1
    assert service.invalidate("hp") == 0
    service.get_prices("hp", lambda query: [_evidence(100)])
    assert service.invalidate() == 1
