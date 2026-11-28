"""Test proxy egress lokal: tolak target privat dan teruskan request ke IP yang di-pin."""

import http.server
import socket
import threading

import policy.egress as egress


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
