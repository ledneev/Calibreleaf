"""Process-local Free profile limits. No await separates a check from its debit."""

import re
import uuid
from collections import deque
from dataclasses import dataclass, field
from time import monotonic

from benchpress_api.providers.base import RateLimits, Usage
from benchpress_api.services.pricing import ModelPrice


@dataclass(eq=False)
class Permit:
    at: float
    tokens: int
    settled: bool = False


@dataclass
class Remaining:
    count: int
    until: float

    @classmethod
    def observe(
        cls, current: "Remaining | None", count: int, now: float, duration: float
    ) -> "Remaining":
        until = now + duration
        if current and current.until > now:
            return cls(min(current.count, count), max(current.until, until))
        return cls(count, until)


@dataclass
class Window:
    minute: deque[Permit] = field(default_factory=deque[Permit])
    day: deque[Permit] = field(default_factory=deque[Permit])
    blocked_until: float = 0
    requests: Remaining | None = None
    tokens: Remaining | None = None


def reset_seconds(value: str | None) -> float | None:
    if not value:
        return None
    parts = re.findall(r"([0-9]+(?:\.[0-9]+)?)(ms|s|m|h|d)", value)
    if not parts or "".join(n + unit for n, unit in parts) != value:
        return None
    scale = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
    return sum(float(n) * scale[unit] for n, unit in parts)


class Limiter:
    def __init__(self) -> None:
        self.windows: dict[tuple[uuid.UUID, str], Window] = {}

    def admit(self, org: uuid.UUID, price: ModelPrice, tokens: int) -> Permit | float:
        now = monotonic()
        w = self.windows.setdefault((org, price.model), Window())
        while w.minute and w.minute[0].at <= now - 60:
            w.minute.popleft()
        while w.day and w.day[0].at <= now - 86400:
            w.day.popleft()
        assert price.rpm and price.tpm and price.rpd
        debit = min(tokens, price.tpm)
        until = w.blocked_until
        if w.minute and (
            len(w.minute) >= price.rpm or debit + sum(p.tokens for p in w.minute) > price.tpm
        ):
            until = max(until, w.minute[0].at + 60)
        if len(w.day) >= price.rpd:
            until = max(until, w.day[0].at + 86400)
        if w.requests and w.requests.until > now and w.requests.count < 1:
            until = max(until, w.requests.until)
        if w.tokens and w.tokens.until > now and w.tokens.count < debit:
            until = max(until, w.tokens.until)
        if until > now:
            return until - now
        if w.requests:
            w.requests.count -= 1
        if w.tokens:
            w.tokens.count -= debit
        permit = Permit(now, debit)
        w.minute.append(permit)
        w.day.append(permit)
        return permit

    def cancel(self, org: uuid.UUID, model: str, permit: Permit) -> None:
        window = self.windows[org, model]
        if window.requests:
            window.requests.count += 1
        if window.tokens:
            window.tokens.count += permit.tokens
        for debits in (window.minute, window.day):
            if permit in debits:
                debits.remove(permit)

    def settle(
        self,
        org: uuid.UUID,
        model: str,
        permit: Permit,
        usage: Usage | None,
        limits: RateLimits,
        *,
        rate_limited: bool,
    ) -> None:
        w = self.windows[org, model]
        before = permit.tokens
        permit.settled = True
        if usage:
            permit.tokens = usage.input_tokens + usage.output_tokens
        if w.tokens:
            w.tokens.count += before - permit.tokens
        delay = min(60, limits.retry_after_seconds or 0) if rate_limited else 0
        now = monotonic()
        if limits.remaining_requests is not None:
            duration = min(86400, reset_seconds(limits.reset_requests) or 60)
            outstanding = sum(not p.settled for p in w.day)
            w.requests = Remaining.observe(
                w.requests, limits.remaining_requests - outstanding, now, duration
            )
        if limits.remaining_tokens is not None:
            duration = min(60, reset_seconds(limits.reset_tokens) or 60)
            reserved = sum(p.tokens for p in w.minute if not p.settled)
            w.tokens = Remaining.observe(
                w.tokens, limits.remaining_tokens - reserved, now, duration
            )
        w.blocked_until = max(w.blocked_until, now + delay)
