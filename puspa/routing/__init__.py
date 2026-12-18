"""Routing permintaan bebas user ke capability yang terdaftar."""

from puspa.routing.other_router import (
    Capability,
    CapabilityRegistry,
    RouteResult,
    default_registry,
    route_other,
)

__all__ = [
    "Capability",
    "CapabilityRegistry",
    "RouteResult",
    "default_registry",
    "route_other",
]
