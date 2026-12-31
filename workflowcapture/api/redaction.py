"""Redaction and size enforcement for untrusted raw browser recordings."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..schema import SENSITIVE_KEY_PATTERN, SENSITIVE_QUERY_KEY_RE, SENSITIVE_VALUE_RE, sanitize_fragment
from .models import RawRecording

MAX_RAW_RECORDING_BYTES = 1_000_000
MAX_RAW_REQUEST_BYTES = 1_050_000
MAX_REQUEST_BODY_BYTES = 1_048_576
REDACTED_PLACEHOLDER = "[REDACTED]"

# Stored data is held to a stricter rule than capture: the shared definition plus broad key names.
_SENSITIVE_KEY = re.compile(
    SENSITIVE_KEY_PATTERN + r"|auth(?:orization)?|credit|card",
    re.IGNORECASE,
)
_SENSITIVE_VALUE = re.compile(
    SENSITIVE_VALUE_RE.pattern
    + r"|(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{20,})",
    re.IGNORECASE,
)


class RecordingTooLargeError(ValueError):
    """Raised when a raw recording exceeds the configured byte limit."""


def _sanitize_url(url: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port is not None else host
    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not _SENSITIVE_KEY.search(key)
        and not SENSITIVE_QUERY_KEY_RE.search(key)
        and not _SENSITIVE_VALUE.search(value)
    ]
    # Hash-routed applications keep their page identity in the fragment.
    fragment = sanitize_fragment(parts.fragment)
    return urlunsplit((parts.scheme, netloc, parts.path, urlencode(query_pairs), fragment))


def _sanitize_selectors(raw_selectors: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if raw_selectors is None:
        return None
    cleaned: list[dict[str, Any]] = []
    for selector in raw_selectors:
        value = str(selector.get("value", ""))
        if _SENSITIVE_VALUE.search(value):
            continue
        item = {"kind": selector["kind"], "value": value}
        if selector.get("role") is not None:
            item["role"] = selector["role"]
        cleaned.append(item)
    return cleaned


def _has_sensitive_selector(selectors: list[dict[str, Any]] | None) -> bool:
    if not selectors:
        return False
    for selector in selectors:
        if _SENSITIVE_KEY.search(str(selector.get("value", ""))):
            return True
        if selector.get("role") and _SENSITIVE_KEY.search(str(selector["role"])):
            return True
    return False


def redact_raw_recording(recording: RawRecording) -> tuple[dict[str, Any], int]:
    """Return a redacted recording dictionary and its UTF-8 JSON byte size."""
    raw = recording.model_dump(mode="json", exclude_none=True)
    redacted_events: list[dict[str, Any]] = []
    for event in raw["events"]:
        sanitized_event: dict[str, Any] = {
            "kind": event["kind"],
            "url": _sanitize_url(event["url"]),
            "timestamp": event["timestamp"],
        }
        selectors = _sanitize_selectors(event.get("selectors"))
        if selectors is not None:
            sanitized_event["selectors"] = selectors
        value = event.get("value")
        if value is not None:
            sensitive_field = _has_sensitive_selector(event.get("selectors")) or _SENSITIVE_VALUE.search(str(value))
            if not sensitive_field:
                sanitized_event["value"] = value
        context = event.get("context")
        if isinstance(context, dict):
            clean_context = {
                key: val
                for key, val in context.items()
                if not _SENSITIVE_KEY.search(str(key)) and not _SENSITIVE_VALUE.search(str(val))
            }
            if clean_context:
                sanitized_event["context"] = clean_context
        redacted_events.append(sanitized_event)

    result = {
        "version": raw["version"],
        "id": raw["id"],
        "events": redacted_events,
    }
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_RAW_RECORDING_BYTES:
        raise RecordingTooLargeError(
            f"raw recording exceeds maximum size limit of {MAX_RAW_RECORDING_BYTES} bytes"
        )
    return result, len(encoded)


def redact_mapping(value: Any) -> Any:
    """Recursively redact sensitive keys and credential-like values in JSON structures."""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if _SENSITIVE_KEY.search(key_str) and item is not None:
                cleaned[key_str] = REDACTED_PLACEHOLDER
            else:
                cleaned[key_str] = redact_mapping(item)
        return cleaned
    if isinstance(value, list):
        return [redact_mapping(item) for item in value]
    if isinstance(value, str) and _SENSITIVE_VALUE.search(value):
        return REDACTED_PLACEHOLDER
    return value


def sanitize_validation_errors(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Strip raw input values and unsafe context objects from FastAPI validation errors."""
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        item: dict[str, Any] = {
            "type": str(err.get("type", "validation_error")),
            "loc": list(err.get("loc") or ()),
            "msg": str(err.get("msg", "validation error")),
        }
        ctx = err.get("ctx")
        if isinstance(ctx, Mapping):
            safe_ctx = {
                str(k): v
                for k, v in ctx.items()
                if isinstance(v, (int, float, bool))
            }
            if safe_ctx:
                item["ctx"] = safe_ctx
        sanitized.append(item)
    return sanitized
