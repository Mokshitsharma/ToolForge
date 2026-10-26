"""Safe fetching of untrusted URLs (spec downloads) and private-network checks.

A spec URL comes from whoever started the build. Without these checks a build could be
pointed at cloud metadata (169.254.169.254), localhost admin ports or the office LAN.

Rules:
  * http(s) only, no credentials in the URL;
  * every address the host resolves to must be public (not private, loopback,
    link-local, multicast, reserved or unspecified) - checked again on every redirect;
  * at most MAX_REDIRECTS redirects, followed by hand so each hop is checked;
  * connect/read timeouts and a hard cap on the downloaded size (streamed, so a huge or
    endless body never sits in memory).

Residual risk (documented in SECURITY.md): DNS can change between our check and
httpx's own lookup (rebinding). Set TOOLFORGE_ALLOW_PRIVATE_NETWORK=1 only for local
development and tests.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urljoin, urlsplit

import httpx

MAX_SPEC_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(20.0, connect=10.0)
ALLOW_PRIVATE_ENV = "TOOLFORGE_ALLOW_PRIVATE_NETWORK"


class UnsafeURLError(ValueError):
    """The URL points somewhere a build must not reach, or the response is too big."""


def private_allowed() -> bool:
    return os.environ.get(ALLOW_PRIVATE_ENV, "") in {"1", "true", "yes"}


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise UnsafeURLError(f"cannot resolve host {host!r}: {exc}") from None
    return sorted({str(info[4][0]).split("%")[0] for info in infos})


def check_url(url: str, allow_private: bool | None = None) -> None:
    """Raise UnsafeURLError unless `url` is http(s) and its host is public."""
    allow = private_allowed() if allow_private is None else allow_private
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURLError(f"only http(s) URLs are allowed, got {parts.scheme or 'none'!r}")
    if parts.username or parts.password:
        raise UnsafeURLError("credentials in URLs are not allowed")
    host = parts.hostname
    if not host:
        raise UnsafeURLError("URL has no host")
    if allow:
        return
    bad = [ip for ip in resolve(host) if not is_public_ip(ip)]
    if bad:
        raise UnsafeURLError(
            f"host {host!r} resolves to a non-public address ({', '.join(bad)}); "
            f"set {ALLOW_PRIVATE_ENV}=1 to allow this for local development"
        )


def fetch_text(
    url: str,
    *,
    max_bytes: int = MAX_SPEC_BYTES,
    max_redirects: int = MAX_REDIRECTS,
    allow_private: bool | None = None,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """GET an untrusted URL with the rules in the module docstring."""
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, transport=transport) as client:
        for _ in range(max_redirects + 1):
            check_url(url, allow_private)
            with client.stream("GET", url, headers={"Accept": "application/json, application/yaml, */*"}) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise UnsafeURLError("redirect without a Location header")
                    url = urljoin(url, location)
                    continue
                resp.raise_for_status()
                declared = resp.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise UnsafeURLError(f"spec is {int(declared)} bytes; the limit is {max_bytes}")
                chunks, size = [], 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise UnsafeURLError(f"spec is over the {max_bytes}-byte limit")
                    chunks.append(chunk)
                return b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
    raise UnsafeURLError(f"more than {max_redirects} redirects")
