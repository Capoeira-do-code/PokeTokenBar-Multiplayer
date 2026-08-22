"""One API call's worth of usage, and what it would cost at list price."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

# USD per 1,000,000 tokens: (input, output).
PRICING: dict[str, tuple[float, float]] = {
    "claude-fable-5": (10.00, 50.00),
    "claude-mythos-5": (10.00, 50.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-opus-4-5": (5.00, 25.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


@dataclass(frozen=True, slots=True)
class Rate:
    input: float
    output: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float


# Public API list prices used only as a comparable estimate. ChatGPT/Codex
# subscriptions can bill differently and the app says so wherever it displays
# these values.
OPENAI_PRICING: dict[str, Rate] = {
    "gpt-5.5": Rate(5.00, 30.00, 5.00, 5.00, 0.50),
    "gpt-5-codex": Rate(1.25, 10.00, 1.25, 1.25, 0.125),
    "gpt-5.6-sol": Rate(5.00, 30.00, 6.25, 6.25, 0.50),
    "gpt-5.6-terra": Rate(2.50, 15.00, 3.125, 3.125, 0.25),
    "gpt-5.6-luna": Rate(1.00, 6.00, 1.25, 1.25, 0.10),
    "gpt-5.4": Rate(2.50, 15.00, 2.50, 2.50, 0.25),
    "gpt-5.4-mini": Rate(0.75, 4.50, 0.75, 0.75, 0.075),
    "gpt-5.4-nano": Rate(0.20, 1.25, 0.20, 0.20, 0.02),
}

# Claude Sonnet 5 introductory pricing runs through 2026-08-31.
SONNET_5_INTRO_UNTIL = datetime(2026, 9, 1, tzinfo=timezone.utc)
SONNET_5_INTRO = (2.00, 10.00)

CACHE_WRITE_5M = 1.25
CACHE_WRITE_1H = 2.00
CACHE_READ = 0.10


def rates(model: str, when: datetime) -> Rate | None:
    lowered = model.lower()
    if lowered in OPENAI_PRICING:
        return OPENAI_PRICING[lowered]
    # Codex rollout names sometimes carry an extra release suffix. They are
    # coding-model traffic, not generic GPT-5.5 traffic.
    if "codex" in lowered:
        return OPENAI_PRICING["gpt-5-codex"]
    for prefix in ("gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna",
                   "gpt-5.4-mini", "gpt-5.4-nano", "gpt-5.4", "gpt-5.5"):
        if lowered.startswith(prefix):
            return OPENAI_PRICING[prefix]
    if model == "claude-sonnet-5" and when < SONNET_5_INTRO_UNTIL:
        return Rate(SONNET_5_INTRO[0], SONNET_5_INTRO[1],
                    SONNET_5_INTRO[0] * CACHE_WRITE_5M,
                    SONNET_5_INTRO[0] * CACHE_WRITE_1H,
                    SONNET_5_INTRO[0] * CACHE_READ)
    base = PRICING.get(model)
    if base:
        return Rate(base[0], base[1], base[0] * CACHE_WRITE_5M,
                    base[0] * CACHE_WRITE_1H, base[0] * CACHE_READ)
    # Unknown model id: fall back to the closest family we recognise so a newly
    # released Claude model does not silently count as free. Non-Claude agents
    # fall through to None, which means "tokens tracked, cost not estimated".
    for prefix, rate in (("claude-fable", (10.0, 50.0)),
                         ("claude-opus", (5.0, 25.0)),
                         ("claude-sonnet", (3.0, 15.0)),
                         ("claude-haiku", (1.0, 5.0))):
        if model.startswith(prefix):
            return Rate(rate[0], rate[1], rate[0] * CACHE_WRITE_5M,
                        rate[0] * CACHE_WRITE_1H, rate[0] * CACHE_READ)
    return None


def price(model: str, when: datetime, inp: int, out: int,
          cache_w5: int, cache_w1h: int, cache_r: int) -> float:
    r = rates(model, when)
    if r is None:
        return 0.0
    return (
        inp * r.input
        + out * r.output
        + cache_w5 * r.cache_write_5m
        + cache_w1h * r.cache_write_1h
        + cache_r * r.cache_read
    ) / 1_000_000


@dataclass(slots=True)
class Entry:
    """One assistant API call."""

    ts: datetime          # UTC
    model: str
    inp: int
    out: int
    cache_w5: int
    cache_w1h: int
    cache_r: int
    cost: float
    provider: str = "claude"

    @property
    def total(self) -> int:
        """Total tokens, matching the original app: input + output + cache."""
        return self.inp + self.out + self.cache_w5 + self.cache_w1h + self.cache_r
