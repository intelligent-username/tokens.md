"""HTTP fetch strategies for curl_cffi, requests, and urllib."""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urljoin, urlparse

from .constants import MAX_REDIRECT_HOPS
from .decompress import decompress_body


def _public_addresses(url: str) -> list[tuple[int, tuple]]:
    """Resolve once; every returned address must be safe to connect to."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("Expected an HTTP(S) URL without credentials")
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
    addresses = []
    for family, _, _, _, address in socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(address[0])
        mapped = getattr(ip, "ipv4_mapped", None)
        if not ip.is_global or ip.is_multicast or (mapped is not None and (not mapped.is_global or mapped.is_multicast)):
            raise ValueError("Blocked non-public destination")
        addresses.append((family, address))
    if not addresses:
        raise ValueError("Host has no public addresses")
    return addresses


def assert_public_http_url(url: str) -> None:
    """Validate a URL; fetches must also pin the resulting socket addresses."""
    _public_addresses(url)


def _connect_public(addresses: list[tuple[int, tuple]], timeout: float) -> socket.socket:
    """Connect directly to a validated sockaddr without another DNS lookup."""
    for family, address in addresses:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError:
            sock.close()
    raise OSError("Could not connect to a public destination")


class _PublicHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, addresses: list[tuple[int, tuple]], timeout: float, context: ssl.SSLContext | None = None) -> None:
        super().__init__(host, port, timeout=timeout)
        self._public_addresses = addresses
        self._public_timeout = timeout
        self._tls_context = context

    def connect(self) -> None:
        sock = _connect_public(self._public_addresses, self._public_timeout)
        try:
            # Keep the original hostname for certificate verification and SNI.
            self.sock = self._tls_context.wrap_socket(sock, server_hostname=self.host) if self._tls_context else sock
        except Exception:
            sock.close()
            raise


def _fetch_public(target_url: str, headers: dict[str, str], timeout_sec: float) -> str | None:
    """Use one pinned transport for every strategy; never use environment proxies."""
    try:
        url = target_url
        for _ in range(MAX_REDIRECT_HOPS):
            addresses = _public_addresses(url)
            parsed = urlparse(url)
            port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
            context = ssl.create_default_context() if parsed.scheme == "https" else None
            connection = _PublicHTTPConnection(parsed.hostname or "", port, addresses, timeout_sec, context)
            try:
                path = parsed.path or "/"
                if parsed.query:
                    path += "?" + parsed.query
                # Host must describe the validated URL, not a caller-supplied host.
                request_headers = {key: value for key, value in headers.items() if key.lower() != "host"}
                connection.request("GET", path, headers=request_headers)
                response = connection.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location:
                        return None
                    url = urljoin(url, location)
                    continue
                if response.status == 200:
                    body = decompress_body(response.read(), response.getheader("Content-Encoding", ""))
                    return body if body.strip() else None
                return None
            finally:
                connection.close()
    except Exception:
        return None
    return None


def fetch_via_curl_cffi(target_url: str, headers: dict[str, str], timeout_sec: float) -> str | None:
    """Compatibility entry point using the DNS-pinned public transport."""
    return _fetch_public(target_url, headers, timeout_sec)


def fetch_via_requests(target_url: str, headers: dict[str, str], timeout_sec: float) -> str | None:
    """Compatibility entry point using the DNS-pinned public transport."""
    return _fetch_public(target_url, headers, timeout_sec)


def fetch_via_urllib(target_url: str, headers: dict[str, str], timeout_sec: float) -> str | None:
    """Compatibility entry point using the DNS-pinned public transport."""
    return _fetch_public(target_url, headers, timeout_sec)
