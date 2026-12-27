"""Origin normalization and private/loopback/link-local SSRF guardrails."""
from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable
from urllib.parse import urlsplit

_LOCAL_HOSTNAMES = {"localhost", "ip6-localhost", "ip6-loopback"}


def _format_origin(url: str, *, allow_path: bool) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("origin URL must be a non-empty string")
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or "@" in parts.netloc
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError("origin must be an http or https URL without userinfo")
    if not allow_path and (parts.path not in ("", "/") or parts.query or parts.fragment):
        raise ValueError("allowed entries must be exact HTTP origins")
    port = parts.port  # Validates port range 0..65535
    host = parts.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is not None and not ((parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    return f"{parts.scheme}://{host}"


def normalize_origin(url: str) -> str:
    """Validate and normalize an exact HTTP/HTTPS origin (preserving IPv6 brackets)."""
    return _format_origin(url, allow_path=False)


def extract_url_origin(url: str) -> str:
    """Extract and normalize the origin from an HTTP/HTTPS URL, rejecting userinfo."""
    return _format_origin(url, allow_path=True)


def _is_restricted_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        return _is_restricted_ip(mapped)
    return False


def is_private_or_local_host(hostname: str) -> bool:
    """Return True if hostname targets loopback, private, link-local, or reserved space."""
    host = hostname.strip().lower().strip("[]").split("%", 1)[0]
    if not host:
        return True
    if host in _LOCAL_HOSTNAMES or host.endswith((".localhost", ".local", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror:
            return False
        for info in infos:
            addr = info[4][0].split("%", 1)[0]
            try:
                resolved = ipaddress.ip_address(addr)
            except ValueError:
                continue
            if _is_restricted_ip(resolved):
                return True
        return False
    return _is_restricted_ip(ip)


def validate_allowed_origins(values: Iterable[str], *, allow_private_origins: bool = False) -> set[str]:
    """Validate a configured allowlist, failing closed on empty or unapproved private targets."""
    origins: set[str] = set()
    for value in values:
        origin = normalize_origin(value)
        hostname = urlsplit(origin).hostname or ""
        if not allow_private_origins and is_private_or_local_host(hostname):
            raise ValueError(
                f"origin {origin!r} targets a loopback/private/link-local host and requires allow_private_origins=True"
            )
        origins.add(origin)
    if not origins:
        raise ValueError("allowed_origins must be explicitly configured with at least one origin")
    return origins
