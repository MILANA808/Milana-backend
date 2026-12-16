"""Deterministic test-only resolver fixture for DNS rebinding contracts.

This is not a DNS server and performs no network lookup. Each call returns the
next complete synthetic A+AAAA answer set for the requested hostname.
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Iterable, Mapping


class ControlledResolverError(RuntimeError):
    """Raised when a synthetic DNS answer set is unavailable."""


class ScriptedResolver:
    def __init__(self, answer_sequences: Mapping[str, Iterable[Iterable[str]]]):
        self._answers = {
            hostname.lower(): deque(tuple(answer_set) for answer_set in sequences)
            for hostname, sequences in answer_sequences.items()
        }
        self.queries: list[str] = []

    def resolve_all(self, hostname: str) -> tuple[str, ...]:
        if not isinstance(hostname, str) or not hostname or hostname != hostname.strip():
            raise ControlledResolverError("invalid resolver hostname")
        normalized = hostname.lower()
        self.queries.append(normalized)
        pending = self._answers.get(normalized)
        if not pending:
            raise ControlledResolverError("no synthetic DNS answer set remains")
        # Each item is deliberately the complete combined A and AAAA set.
        return pending.popleft()
