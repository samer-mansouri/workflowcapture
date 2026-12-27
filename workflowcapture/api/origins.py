"""Origin normalization and private/loopback/link-local SSRF guardrails."""
from __future__ import annotations

from workflowcapture.origins import (
    extract_url_origin,
    is_private_or_local_host,
    is_write_guard_excepted,
    normalize_origin,
    serialize_write_guard_exceptions,
    validate_allowed_origins,
    validate_write_guard_exceptions,
)

__all__ = [
    "extract_url_origin",
    "is_private_or_local_host",
    "is_write_guard_excepted",
    "normalize_origin",
    "serialize_write_guard_exceptions",
    "validate_allowed_origins",
    "validate_write_guard_exceptions",
]
