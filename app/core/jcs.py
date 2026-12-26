"""Strict JSON text parsing and RFC 8785 canonicalization boundary for AKSI.

This module is deliberately not wired into existing signing paths yet. Migration
requires cross-runtime vectors and protocol-version review.
"""
from __future__ import annotations

import json
from typing import Any

import rfc8785


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object member: {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-JSON numeric constant: {value}")


def parse_json_strict(data: str | bytes) -> Any:
    """Parse UTF-8 JSON while rejecting duplicate names and NaN/Infinity."""
    if isinstance(data, bytes):
        data = data.decode("utf-8", errors="strict")
    return json.loads(
        data,
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )


def canonicalize_jcs(value: Any) -> bytes:
    """Return RFC 8785 canonical UTF-8 bytes using the pinned library."""
    return rfc8785.dumps(value)


def parse_and_canonicalize(data: str | bytes) -> bytes:
    return canonicalize_jcs(parse_json_strict(data))
