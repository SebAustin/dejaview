"""Chaos incident scenario generators (FR-10) — at least 5 realistic incident classes.

Each scenario is a deterministic generator: given a `random.Random` seeded the same way, it
always produces the same sequence of incidents — reproducible demo runs (PLAN.md R5's
"deterministic seed data... so recall is stable offline" applied to the chaos side too).
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ChaosIncident:
    """A generated incident payload, shaped exactly like `api.schemas.IncidentCreateRequest`."""

    service: str
    severity: str
    title: str
    description: str
    metadata: dict[str, Any] = field(default_factory=dict)


ScenarioFn = Callable[[random.Random], ChaosIncident]


def _db_connection_exhaustion(rng: random.Random) -> ChaosIncident:
    service = rng.choice(["checkout-api", "orders-api", "billing-api"])
    limit = rng.choice([100, 150, 200])
    severity = rng.choice(["sev1", "sev2"])
    return ChaosIncident(
        service=service,
        severity=severity,
        title=f"{service} database connection pool exhausted",
        description=(
            f"Database connection pool exhausted on {service}: max_connections limit of "
            f"{limit} reached, requests timing out, latency spiking. p99 latency up 8x in "
            "the last 10 minutes."
        ),
        metadata={"scenario": "db_connection_exhaustion"},
    )


def _memory_leak(rng: random.Random) -> ChaosIncident:
    service = rng.choice(["payment-service", "inventory-service", "recommendation-service"])
    hours = rng.choice([2, 3, 4, 6])
    severity = rng.choice(["sev2", "sev3"])
    return ChaosIncident(
        service=service,
        severity=severity,
        title=f"{service} memory leak causing periodic OOM kills",
        description=(
            f"{service} heap usage climbing steadily for the last {hours} hours, OOM-killed "
            "and restarted twice by the container orchestrator. No corresponding traffic "
            "increase to explain it."
        ),
        metadata={"scenario": "memory_leak"},
    )


def _cert_expiry(rng: random.Random) -> ChaosIncident:
    service = rng.choice(["payments-gateway", "partner-api", "webhook-relay"])
    severity = rng.choice(["sev1", "sev2"])
    return ChaosIncident(
        service=service,
        severity=severity,
        title=f"TLS certificate expired on {service}",
        description=(
            f"TLS certificate expired on {service}; downstream clients are failing the TLS "
            "handshake with a certificate-expired error. All outbound calls through this "
            "service are failing."
        ),
        metadata={"scenario": "cert_expiry"},
    )


def _disk_space_exhaustion(rng: random.Random) -> ChaosIncident:
    service = rng.choice(["logging-service", "analytics-pipeline", "search-indexer"])
    pct = rng.choice([92, 95, 97, 99])
    severity = rng.choice(["sev2", "sev3"])
    return ChaosIncident(
        service=service,
        severity=severity,
        title=f"{service} disk usage critical",
        description=(
            f"{service} root volume at {pct}% disk usage, write errors appearing in logs, "
            "risk of complete service failure if it fills before the next rotation."
        ),
        metadata={"scenario": "disk_space_exhaustion"},
    )


def _api_latency_spike(rng: random.Random) -> ChaosIncident:
    service = rng.choice(["search-api", "catalog-api", "pricing-api"])
    multiplier = rng.choice([4, 6, 8, 10])
    severity = rng.choice(["sev2", "sev3"])
    return ChaosIncident(
        service=service,
        severity=severity,
        title=f"{service} p99 latency spike",
        description=(
            f"{service} p99 latency up {multiplier}x over baseline for the last 15 minutes, "
            "no deploys in the window, no obvious upstream cause identified yet."
        ),
        metadata={"scenario": "api_latency_spike"},
    )


def _dependency_outage(rng: random.Random) -> ChaosIncident:
    service = rng.choice(["notifications-service", "fraud-check-service", "shipping-service"])
    provider = rng.choice(
        ["a third-party SMS provider", "an upstream fraud-check API", "a carrier API"]
    )
    severity = rng.choice(["sev2", "sev3"])
    return ChaosIncident(
        service=service,
        severity=severity,
        title=f"{service} degraded due to an upstream dependency outage",
        description=(
            f"{service} is seeing elevated error rates; {provider} is returning 5xx / timing "
            "out. Circuit breaker tripped, requests are now failing fast."
        ),
        metadata={"scenario": "dependency_outage"},
    )


#: At least 5 distinct incident classes (FR-10 requires >=5; this repo ships 6).
SCENARIOS: dict[str, ScenarioFn] = {
    "db_connection_exhaustion": _db_connection_exhaustion,
    "memory_leak": _memory_leak,
    "cert_expiry": _cert_expiry,
    "disk_space_exhaustion": _disk_space_exhaustion,
    "api_latency_spike": _api_latency_spike,
    "dependency_outage": _dependency_outage,
}


def generate_incident(scenario_name: str, rng: random.Random) -> ChaosIncident:
    """Generate one incident from a named scenario class using `rng`.

    Raises:
        KeyError: `scenario_name` isn't in `SCENARIOS`.
    """
    return SCENARIOS[scenario_name](rng)


def generate_incidents(
    count: int, *, seed: int, scenario_names: Sequence[str] | None = None
) -> list[ChaosIncident]:
    """Deterministically generate `count` incidents, cycling/sampling over `scenario_names`
    (defaults to all of `SCENARIOS`) — same `seed` always produces the same sequence.
    """
    if count <= 0:
        raise ValueError("count must be positive")
    rng = random.Random(seed)
    names = list(scenario_names) if scenario_names else list(SCENARIOS)
    if not names:
        raise ValueError("scenario_names must be non-empty when provided")
    return [generate_incident(rng.choice(names), rng) for _ in range(count)]


__all__ = [
    "SCENARIOS",
    "ChaosIncident",
    "generate_incident",
    "generate_incidents",
]
