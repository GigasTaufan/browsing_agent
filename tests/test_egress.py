"""Test proxy egress lokal: tolak target privat dan teruskan request ke IP yang di-pin."""

import http.server
import socket
import socketserver
import threading

import policy.egress as egress
import tools.fetch as fetch


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def test_connect_to_private_target_is_rejected():
    proxy = egress.EgressProxy()
    try:
        with socket.create_connection(proxy.address, timeout=2) as sock:
            sock.sendall(b"CONNECT 127.0.0.1:80 HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n")
            response = sock.recv(4096)
    finally:
        proxy.close()

    assert b"403" in response


def test_http_request_is_forwarded_to_pinned_ip(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("hello-egress", encoding="utf-8")
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: _QuietHandler(*args, directory=str(tmp_path), **kwargs),
    )
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    target_port = server.server_address[1]

    def fake_resolve(url):
        return "example.com", target_port, "127.0.0.1"

    monkeypatch.setattr(egress, "resolve_url_target", fake_resolve)
    proxy = egress.EgressProxy()
    try:
        with socket.create_connection(proxy.address, timeout=2) as sock:
            sock.sendall(
                b"GET http://example.com/index.html HTTP/1.1\r\n"
                b"Host: example.com\r\n"
                b"Connection: close\r\n\r\n"
            )
            chunks = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
    finally:
        proxy.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)

    response = b"".join(chunks)
    assert b"200" in response
    assert b"hello-egress" in response


def test_proxy_binds_localhost_and_exposes_url():
    proxy = egress.EgressProxy()
    try:
        assert proxy.address[0] == "127.0.0.1"
        assert proxy.url == f"http://127.0.0.1:{proxy.address[1]}"
    finally:
        proxy.close()


def _read_until_headers(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            break
        data += chunk
    return data


class _EchoHandler(socketserver.BaseRequestHandler):
    def handle(self):
        while True:
            data = self.request.recv(65536)
            if not data:
                return
            self.request.sendall(data)


def test_connect_tunnel_forwards_bytes(monkeypatch):
    echo_server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _EchoHandler)
    echo_server.daemon_threads = True
    echo_thread = threading.Thread(target=echo_server.serve_forever, daemon=True)
    echo_thread.start()
    echo_port = echo_server.server_address[1]
    calls = []

    def fake_resolve(url):
        calls.append(url)
        return "example.com", echo_port, "127.0.0.1"

    monkeypatch.setattr(egress, "resolve_url_target", fake_resolve)
    proxy = egress.EgressProxy()
    try:
        with socket.create_connection(proxy.address, timeout=2) as sock:
            sock.sendall(
                f"CONNECT example.com:{echo_port} HTTP/1.1\r\n"
                f"Host: example.com:{echo_port}\r\n\r\n".encode()
            )
            assert b"200" in _read_until_headers(sock)
            sock.sendall(b"ping")
            assert _recv_exact(sock, 4) == b"ping"
    finally:
        proxy.close()
        echo_server.shutdown()
        echo_server.server_close()
        echo_thread.join(timeout=2)

    assert len(calls) == 1


def test_http_request_to_private_is_rejected():
    proxy = egress.EgressProxy()
    try:
        with socket.create_connection(proxy.address, timeout=2) as sock:
            sock.sendall(
                b"GET http://127.0.0.1:80/ HTTP/1.1\r\n"
                b"Host: 127.0.0.1:80\r\n"
                b"Connection: close\r\n\r\n"
            )
            response = sock.recv(4096)
    finally:
        proxy.close()

    assert b"403" in response


def test_http_upgrade_is_rejected():
    proxy = egress.EgressProxy()
    try:
        with socket.create_connection(proxy.address, timeout=2) as sock:
            sock.sendall(
                b"GET http://example.com/ HTTP/1.1\r\n"
                b"Host: example.com\r\n"
                b"Upgrade: websocket\r\n"
                b"Connection: Upgrade\r\n\r\n"
            )
            response = sock.recv(4096)
    finally:
        proxy.close()

    assert b"501" in response


def test_http_fetcher_uses_real_proxy(tmp_path, monkeypatch):
    (tmp_path / "pinned.txt").write_text("pinned-body", encoding="utf-8")
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: _QuietHandler(*args, directory=str(tmp_path), **kwargs),
    )
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    target_port = server.server_address[1]
    calls = []

    def fake_resolve(url):
        calls.append(url)
        return "example.com", target_port, "127.0.0.1"

    monkeypatch.setattr(egress, "resolve_url_target", fake_resolve)
    proxy = egress.EgressProxy()
    fetcher = fetch.HttpFetcher(proxy_url=proxy.url)
    try:
        status, content_type, text = fetcher.fetch("http://example.com/pinned.txt")
    finally:
        fetcher.client.close()
        proxy.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)

    assert status == 200
    assert content_type == "text/plain"
    assert text == "pinned-body"
    assert len(calls) == 1


def test_relay_limited_writes_exactly_cap_and_reports_truncation():
    chunks = iter([b"a" * 60, b"b" * 60, b""])
    written: list[bytes] = []

    total, capped = egress._relay_limited(lambda: next(chunks), written.append, 100)

    assert total == 120
    assert capped is True
    assert b"".join(written) == b"a" * 60 + b"b" * 40


def test_relay_limited_passes_through_under_cap():
    chunks = iter([b"a" * 40, b"b" * 40, b""])
    written: list[bytes] = []

    total, capped = egress._relay_limited(lambda: next(chunks), written.append, 100)

    assert total == 80
    assert capped is False
    assert b"".join(written) == b"a" * 40 + b"b" * 40


def test_http_response_is_capped_at_proxy(tmp_path, monkeypatch):
    (tmp_path / "big.txt").write_bytes(b"x" * 500)
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0),
        lambda *args, **kwargs: _QuietHandler(*args, directory=str(tmp_path), **kwargs),
    )
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    target_port = server.server_address[1]

    def fake_resolve(url):
        return "example.com", target_port, "127.0.0.1"

    monkeypatch.setattr(egress, "resolve_url_target", fake_resolve)
    monkeypatch.setattr(egress.config, "FETCH_MAX_RESPONSE_BYTES", 120)
    proxy = egress.EgressProxy()
    try:
        with socket.create_connection(proxy.address, timeout=2) as sock:
            sock.sendall(
                b"GET http://example.com/big.txt HTTP/1.1\r\n"
                b"Host: example.com\r\n"
                b"Connection: close\r\n\r\n"
            )
            chunks = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
    finally:
        proxy.close()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)

    response = b"".join(chunks)
    assert len(response) == 120
    assert response.count(b"x") < 500
