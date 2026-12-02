"""Offline regression tests for the socket-level SSRF boundary."""

from __future__ import annotations

import io
import socket
import ssl
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest

from src.fetch import _Fetcher
from src.spoof_support import fetchers

FETCHERS = [fetchers.fetch_via_curl_cffi, fetchers.fetch_via_requests, fetchers.fetch_via_urllib]
PUBLIC_IP = "93.184.216.34"
OK = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello"


def _dns(address: str, port: int) -> list[tuple]:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sockaddr = (address, port, 0, 0) if family == socket.AF_INET6 else (address, port)
    return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr)]


def _mock_socket(monkeypatch: pytest.MonkeyPatch, responses: list[bytes]) -> MagicMock:
    sockets = []
    for response in responses:
        sock = MagicMock()
        sock.makefile.return_value = io.BytesIO(response)
        sockets.append(sock)
    factory = MagicMock(side_effect=sockets)
    monkeypatch.setattr(socket, "socket", factory)
    return factory


@pytest.mark.parametrize("fetch", FETCHERS)
@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "0.0.0.0", "::1", "fe80::1", "::ffff:127.0.0.1", "224.0.0.1"])
def test_private_destinations_never_open_socket(monkeypatch: pytest.MonkeyPatch, fetch: Callable, address: str) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kwargs: _dns(address, port))
    factory = _mock_socket(monkeypatch, [])
    assert fetch("http://untrusted.example/", {}, 2.0) is None
    factory.assert_not_called()


@pytest.mark.parametrize("fetch", FETCHERS)
@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/file", "http://user:secret@example.com/", "http://example.com:99999/"])
def test_invalid_urls_never_resolve_or_connect(monkeypatch: pytest.MonkeyPatch, fetch: Callable, url: str) -> None:
    resolver = MagicMock(side_effect=AssertionError("Unexpected DNS lookup"))
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    factory = _mock_socket(monkeypatch, [])
    assert fetch(url, {}, 2.0) is None
    resolver.assert_not_called()
    factory.assert_not_called()


@pytest.mark.parametrize("fetch", FETCHERS)
def test_dns_rebinding_cannot_change_connected_address(monkeypatch: pytest.MonkeyPatch, fetch: Callable) -> None:
    resolver = MagicMock(side_effect=[_dns(PUBLIC_IP, 8080), _dns("127.0.0.1", 8080)])
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    sock = MagicMock()
    sock.makefile.return_value = io.BytesIO(OK)
    monkeypatch.setattr(socket, "socket", MagicMock(return_value=sock))
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:8888")
    assert fetch("http://untrusted.example:8080/article?q=1", {"Host": "internal.example"}, 2.0) == "hello"
    resolver.assert_called_once()
    sock.connect.assert_called_once_with((PUBLIC_IP, 8080))
    sent = b"".join(call.args[0] for call in sock.sendall.call_args_list)
    assert b"GET /article?q=1 HTTP/1.1" in sent
    assert b"Host: untrusted.example:8080" in sent
    assert b"internal.example" not in sent
    sock.close.assert_called_once()


@pytest.mark.parametrize("fetch", FETCHERS)
@pytest.mark.parametrize("location", ["http://127.0.0.1/admin", "//127.0.0.1/admin", "file:///etc/passwd"])
def test_redirects_cannot_reach_private_or_non_http_targets(monkeypatch: pytest.MonkeyPatch, fetch: Callable, location: str) -> None:
    def resolve(host: str, port: int, **kwargs: object) -> list[tuple]:
        return _dns(PUBLIC_IP if host == "public.example" else "127.0.0.1", port)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    redirect = f"HTTP/1.1 302 Found\r\nLocation: {location}\r\nContent-Length: 0\r\n\r\n".encode()
    factory = _mock_socket(monkeypatch, [redirect])
    assert fetch("http://public.example/start", {}, 2.0) is None
    factory.assert_called_once()


def test_mixed_public_private_dns_answers_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kwargs: _dns(PUBLIC_IP, port) + _dns("10.0.0.1", port))
    factory = _mock_socket(monkeypatch, [])
    assert fetchers.fetch_via_requests("http://mixed.example/", {}, 2.0) is None
    factory.assert_not_called()


def test_relative_redirects_are_resolved_and_revalidated(monkeypatch: pytest.MonkeyPatch) -> None:
    resolver = MagicMock(side_effect=lambda host, port, **kwargs: _dns(PUBLIC_IP, port))
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    redirect = b"HTTP/1.1 302 Found\r\nLocation: ../article\r\nContent-Length: 0\r\n\r\n"
    factory = _mock_socket(monkeypatch, [redirect, OK])
    assert fetchers.fetch_via_urllib("http://public.example/folder/start", {}, 2.0) == "hello"
    assert resolver.call_count == 2
    assert factory.call_count == 2


def test_https_verifies_certificate_and_original_hostname(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kwargs: _dns(PUBLIC_IP, port))
    sock = MagicMock()
    sock.makefile.return_value = io.BytesIO(OK)
    monkeypatch.setattr(socket, "socket", MagicMock(return_value=sock))
    seen = []

    def wrap(context: ssl.SSLContext, connected: socket.socket, *, server_hostname: str) -> socket.socket:
        seen.append((context.check_hostname, context.verify_mode, server_hostname))
        return connected

    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    assert fetchers.fetch_via_requests("https://public.example/", {}, 2.0) == "hello"
    assert seen == [(True, ssl.CERT_REQUIRED, "public.example")]
    sock.connect.assert_called_once_with((PUBLIC_IP, 443))


def test_tls_failure_closes_socket_and_returns_no_content(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kwargs: _dns(PUBLIC_IP, port))
    sock = MagicMock()
    monkeypatch.setattr(socket, "socket", MagicMock(return_value=sock))
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", MagicMock(side_effect=ssl.SSLError("Bad certificate")))
    assert fetchers.fetch_via_requests("https://public.example/", {}, 2.0) is None
    sock.sendall.assert_not_called()
    sock.close.assert_called_once()


def test_redirect_limit_is_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kwargs: _dns(PUBLIC_IP, port))
    redirect = b"HTTP/1.1 302 Found\r\nLocation: /loop\r\nContent-Length: 0\r\n\r\n"
    factory = _mock_socket(monkeypatch, [redirect] * fetchers.MAX_REDIRECT_HOPS)
    assert fetchers.fetch_via_requests("http://public.example/loop", {}, 2.0) is None
    assert factory.call_count == fetchers.MAX_REDIRECT_HOPS


def test_normal_url_fetch_cannot_bypass_public_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kwargs: _dns("169.254.169.254", port))
    factory = _mock_socket(monkeypatch, [])
    unprotected = MagicMock()
    monkeypatch.setattr("src.fetch.trafilatura", unprotected)
    assert _Fetcher().fetch_url("http://metadata.example/latest") == ""
    factory.assert_not_called()
    unprotected.fetch_url.assert_not_called()
