"""API key validation, cryptographic hashing, and constant-time verification."""
from __future__ import annotations

import hashlib
import hmac
import os

MIN_API_KEY_LENGTH = 16
_DUMMY_HASH = "sha256$" + ("0" * 64)


def validate_new_api_key(api_key: str) -> str:
    """Enforce non-empty minimum-length API keys without surrounding whitespace."""
    if not isinstance(api_key, str) or not api_key or api_key != api_key.strip():
        raise ValueError("api_key must be a non-empty string without surrounding whitespace")
    if len(api_key) < MIN_API_KEY_LENGTH:
        raise ValueError(f"api_key must be at least {MIN_API_KEY_LENGTH} characters")
    return api_key


def hash_api_key(api_key: str, *, salt: bytes | None = None) -> str:
    """Return a salted SHA-256 hash representation for storage."""
    salt_bytes = salt if salt is not None else os.urandom(16)
    digest = hashlib.sha256(salt_bytes + api_key.encode("utf-8")).hexdigest()
    return f"sha256s${salt_bytes.hex()}${digest}"


def verify_api_key(api_key: str, stored_hash: str) -> bool:
    """Verify an API key against a stored hash in constant time."""
    if not isinstance(api_key, str) or not api_key or not isinstance(stored_hash, str):
        return False
    if stored_hash.startswith("sha256s$"):
        parts = stored_hash.split("$")
        if len(parts) == 3:
            try:
                salt = bytes.fromhex(parts[1])
            except ValueError:
                salt = b""
            else:
                computed = hashlib.sha256(salt + api_key.encode("utf-8")).hexdigest()
                return hmac.compare_digest(computed, parts[2])
    elif stored_hash.startswith("sha256$"):
        expected = stored_hash[7:]
        computed = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        return hmac.compare_digest(computed, expected)
    dummy = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    hmac.compare_digest(dummy, _DUMMY_HASH[7:])
    return False


def dummy_verify(api_key: str) -> None:
    """Perform a constant-time dummy verification when a project is absent."""
    computed = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    hmac.compare_digest(computed, _DUMMY_HASH[7:])


def api_key_actor(api_key: str) -> str:
    """Return a non-secret, deterministic identifier for an authenticated API key."""
    digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    return f"api-key:{digest}"
