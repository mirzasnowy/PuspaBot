"""Pricing service: evidence + freshness + cache (ChatGPT Part 3-4).

Rules this layer enforces, above the marketplace readers:

- **No orphan numbers.** Every price that leaves this service is a
  :class:`PriceEvidence` — amount, currency, source name, source URL,
  when it was observed, a short excerpt, and a stable evidence id
  (hash of source + URL + amount + observation time). Invalid
  evidence (non-positive price, bad currency, non-http(s) URL,
  observation from the future) is rejected, never displayed.
- **Freshness is explicit.** Each quote is classified ``fresh``
  (within TTL), ``stale`` (past TTL but inside the stale window) or
  ``expired``; the age in seconds travels with the result so the UI
  can label it instead of implying "live".
- **Cache with honest fallback.** Fresh cache hits never call the
  fetcher. Past the TTL the fetcher runs again; if it fails, a
  still-stale-window entry is served *flagged stale* rather than
  failing the user, and with no usable cache the error propagates.
  ``force_refresh`` bypasses the fresh-cache path (verifier reads).
- Amounts are :class:`~decimal.Decimal` end to end; floats from a
  fetcher are converted through ``str`` so 0.1 stays 0.1.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

__all__ = [
    "DEFAULT_STALE_SECONDS",
    "DEFAULT_TTL_SECONDS",
    "PriceEvidence",
    "PriceQuote",
    "PricingError",
    "PricingService",
    "classify_freshness",
    "make_evidence",
]

DEFAULT_TTL_SECONDS = 30 * 60  # matches puspa.pricing.cache TTL
DEFAULT_STALE_SECONDS = 6 * 60 * 60
_FUTURE_SKEW = timedelta(minutes=5)
_EXCERPT_MAX = 200

Fetcher = Callable[[str], Iterable["PriceEvidence"]]


class PricingError(Exception):
    """No usable price evidence could be produced."""


@dataclass(frozen=True)
class PriceEvidence:
    """One observed price, with its provenance."""

    evidence_id: str
    source: str
    source_url: str
    price: Decimal
    currency: str
    observed_at: datetime
    excerpt: str = ""
    shipping: Decimal | None = None

    @property
    def total(self) -> Decimal:
        return self.price + (self.shipping or Decimal(0))

    def to_dict(self) -> dict:
        return {
            "evidence_id": self.evidence_id,
            "source": self.source,
            "source_url": self.source_url,
            "price": str(self.price),
            "shipping": str(self.shipping) if self.shipping is not None else None,
            "total": str(self.total),
            "currency": self.currency,
            "observed_at": self.observed_at.astimezone(UTC).isoformat(),
            "excerpt": self.excerpt,
        }


@dataclass(frozen=True)
class PriceQuote:
    """Evidence set for one query, cheapest first, freshness labelled."""

    query: str
    evidence: tuple[PriceEvidence, ...]
    freshness: str  # "fresh" | "stale" | "expired"
    from_cache: bool
    age_seconds: float
    fetched_at: datetime

    @property
    def best(self) -> PriceEvidence:
        return self.evidence[0]

    def to_dict(self) -> dict:
        return {
            "query": self.query,
            "freshness": self.freshness,
            "from_cache": self.from_cache,
            "age_seconds": round(self.age_seconds, 3),
            "fetched_at": self.fetched_at.astimezone(UTC).isoformat(),
            "best": self.best.to_dict(),
            "evidence": [item.to_dict() for item in self.evidence],
        }


def _decimal(value: object, field_name: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as err:
        raise PricingError(f"{field_name} is not a number: {value!r}") from err
    if not amount.is_finite():
        raise PricingError(f"{field_name} must be finite")
    return amount


def make_evidence(
    *,
    source: str,
    source_url: str,
    price: object,
    currency: str = "IDR",
    observed_at: datetime | None = None,
    excerpt: str = "",
    shipping: object = None,
    now: datetime | None = None,
) -> PriceEvidence:
    """Validate + build one evidence record (the only way in)."""
    source = (source or "").strip()
    if not source:
        raise PricingError("evidence source is required")
    parsed = urlparse(source_url or "")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PricingError("evidence source_url must be an http(s) URL")
    amount = _decimal(price, "price")
    if amount <= 0:
        raise PricingError("price must be positive")
    shipping_amount = None
    if shipping is not None:
        shipping_amount = _decimal(shipping, "shipping")
        if shipping_amount < 0:
            raise PricingError("shipping must not be negative")
    currency = (currency or "").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise PricingError("currency must be a 3-letter code")
    moment = now or datetime.now(UTC)
    observed = observed_at or moment
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=UTC)
    if observed > moment + _FUTURE_SKEW:
        raise PricingError("evidence observed_at is in the future")
    digest = hashlib.sha256(
        f"{source}\x00{source_url}\x00{amount}\x00{currency}\x00"
        f"{observed.astimezone(UTC).isoformat()}".encode()
    ).hexdigest()[:16]
    return PriceEvidence(
        evidence_id=f"price-{digest}",
        source=source,
        source_url=source_url,
        price=amount,
        currency=currency,
        observed_at=observed,
        excerpt=(excerpt or "").strip()[:_EXCERPT_MAX],
        shipping=shipping_amount,
    )


def classify_freshness(
    observed_at: datetime,
    *,
    now: datetime,
    ttl_seconds: float = DEFAULT_TTL_SECONDS,
    stale_seconds: float = DEFAULT_STALE_SECONDS,
) -> tuple[str, float]:
    """(label, age_seconds) for one observation time."""
    age = max(0.0, (now - observed_at).total_seconds())
    if age <= ttl_seconds:
        return "fresh", age
    if age <= stale_seconds:
        return "stale", age
    return "expired", age


@dataclass
class _CacheEntry:
    evidence: tuple[PriceEvidence, ...]
    fetched_at: datetime


@dataclass
class PricingService:
    """Cache + freshness wrapper around an injected price fetcher.

    The fetcher receives the normalized query and returns evidence
    built with :func:`make_evidence` (one item per source). Network
    access, ToS gates and reader choice stay with the caller.
    """

    ttl_seconds: float = DEFAULT_TTL_SECONDS
    stale_seconds: float = DEFAULT_STALE_SECONDS
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    _cache: dict[str, _CacheEntry] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _hits: int = field(default=0, repr=False)
    _misses: int = field(default=0, repr=False)
    _stale_served: int = field(default=0, repr=False)

    @staticmethod
    def _key(query: str) -> str:
        normalized = " ".join((query or "").strip().lower().split())
        if not normalized:
            raise PricingError("query must not be empty")
        return normalized

    def _quote(
        self, query: str, entry: _CacheEntry, *, from_cache: bool, now: datetime
    ) -> PriceQuote:
        # Freshness follows the *oldest* evidence shown, so a quote is
        # never labelled fresher than its weakest number.
        oldest = min(item.observed_at for item in entry.evidence)
        label, age = classify_freshness(
            oldest, now=now, ttl_seconds=self.ttl_seconds, stale_seconds=self.stale_seconds
        )
        return PriceQuote(
            query=query,
            evidence=entry.evidence,
            freshness=label,
            from_cache=from_cache,
            age_seconds=age,
            fetched_at=entry.fetched_at,
        )

    def get_prices(
        self, query: str, fetcher: Fetcher, *, force_refresh: bool = False
    ) -> PriceQuote:
        key = self._key(query)
        now = self.clock()
        with self._lock:
            entry = self._cache.get(key)
        if entry is not None and not force_refresh:
            quote = self._quote(key, entry, from_cache=True, now=now)
            if quote.freshness == "fresh":
                with self._lock:
                    self._hits += 1
                return quote
        with self._lock:
            self._misses += 1
        try:
            evidence = tuple(sorted(fetcher(key), key=lambda item: item.total))
        except Exception as err:  # fetcher/network/validation failure: stale fallback
            return self._stale_or_raise(key, entry, now, err)
        if not evidence:
            return self._stale_or_raise(
                key, entry, now, PricingError("fetcher returned no evidence")
            )
        currencies = {item.currency for item in evidence}
        if len(currencies) > 1:
            raise PricingError(f"mixed currencies in one quote: {sorted(currencies)}")
        fresh_entry = _CacheEntry(evidence=evidence, fetched_at=self.clock())
        with self._lock:
            self._cache[key] = fresh_entry
        return self._quote(key, fresh_entry, from_cache=False, now=self.clock())

    def _stale_or_raise(
        self,
        key: str,
        entry: _CacheEntry | None,
        now: datetime,
        error: Exception | None,
    ) -> PriceQuote:
        if entry is not None:
            quote = self._quote(key, entry, from_cache=True, now=now)
            if quote.freshness in {"fresh", "stale"}:
                with self._lock:
                    self._stale_served += 1
                return quote
        if error is not None:
            raise PricingError(f"price fetch failed and no usable cache: {error}") from error
        raise PricingError("price fetch failed and no usable cache")

    def invalidate(self, query: str | None = None) -> int:
        """Drop one cached query (or all). Returns entries removed."""
        with self._lock:
            if query is None:
                removed = len(self._cache)
                self._cache.clear()
                return removed
            return 1 if self._cache.pop(self._key(query), None) is not None else 0

    def stats(self) -> dict:
        with self._lock:
            return {
                "entries": len(self._cache),
                "hits": self._hits,
                "misses": self._misses,
                "stale_served": self._stale_served,
            }
