"""
Proxy egress lokal untuk HTTP/HTTPS.

Proxy me-resolve target sekali, memvalidasi semua alamat dengan guardrail, lalu
connect ke IP hasil validasi. Dipakai oleh httpx dan Chrome agar DNS rebinding
tidak dapat mengganti target antara pengecekan dan koneksi.
"""

import select
import socket
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import config
from policy.guardrails import BlockedTarget, resolve_url_target


class _ProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _relay_limited(
    read: Callable[[], bytes],
    write: Callable[[bytes], object],
    max_bytes: int,
) -> tuple[int, bool]:
    """Salin read() ke write() sampai EOF atau batas byte; True jika terpotong."""
    total = 0
    while True:
        chunk = read()
        if not chunk:
            return total, False
        total += len(chunk)
        if total > max_bytes:
            allowed = max_bytes - (total - len(chunk))
            if allowed > 0:
                write(chunk[:allowed])
            return total, True
        write(chunk)


class _ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "BrowsingAgentEgress/1.0"

    def log_message(self, format, *args):
        pass

    def _deny(self, reason: str) -> None:
        self.send_error(403, explain=reason)

    def do_CONNECT(self):
        try:
            _hostname, port, ip = resolve_url_target(f"https://{self.path}/")
        except BlockedTarget as exc:
            self._deny(str(exc))
            return
        except Exception:
            self.send_error(400, "Bad Request")
            return

        try:
            upstream = socket.create_connection((ip, port), timeout=config.REQUEST_TIMEOUT)
        except OSError:
            self.send_error(502, "Bad Gateway")
            return

        with upstream:
            self.send_response(200, "Connection Established")
            self.end_headers()
            self.close_connection = True
            self._tunnel(upstream)

    def _tunnel(self, upstream: socket.socket) -> None:
        peers = {self.connection: upstream, upstream: self.connection}
        sockets = [self.connection, upstream]
        transferred = {self.connection: 0, upstream: 0}
        limit = config.FETCH_MAX_RESPONSE_BYTES
        while True:
            readable, _, _ = select.select(sockets, [], [], config.REQUEST_TIMEOUT)
            if not readable:
                return
            for source in readable:
                try:
                    data = source.recv(65536)
                except OSError:
                    return
                if not data:
                    return
                allowed = limit - transferred[source]
                if len(data) > allowed:
                    if allowed > 0:
                        peers[source].sendall(data[:allowed])
                    return
                transferred[source] += len(data)
                try:
                    peers[source].sendall(data)
                except OSError:
                    return

    def _forward_http(self):
        if self.path == "*" or self.headers.get("Upgrade"):
            self.send_error(501, "Upgrade not supported")
            return
        try:
            hostname, port, ip = resolve_url_target(self.path)
        except BlockedTarget as exc:
            self._deny(str(exc))
            return
        except Exception:
            self.send_error(400, "Bad Request")
            return

        parsed = urlsplit(self.path)
        origin = parsed.path or "/"
        if parsed.query:
            origin += "?" + parsed.query
        scheme = (parsed.scheme or "http").lower()
        default_port = 443 if scheme == "https" else 80
        host_display = f"[{hostname}]" if ":" in hostname else hostname
        host_header = host_display if port == default_port else f"{host_display}:{port}"

        headers: list[str] = []
        for key, value in self.headers.items():
            if key.lower() in {
                "proxy-connection",
                "proxy-authorization",
                "connection",
                "host",
                "expect",
            }:
                continue
            headers.append(f"{key}: {value}")
        headers.append(f"Host: {host_header}")
        headers.append("Connection: close")

        if self.headers.get("Expect", "").lower() == "100-continue":
            self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")
            self.wfile.flush()

        body = self._read_body()
        request = (
            f"{self.command} {origin} HTTP/1.1\r\n" + "\r\n".join(headers) + "\r\n\r\n"
        ).encode("latin-1") + body

        try:
            upstream = socket.create_connection((ip, port), timeout=config.REQUEST_TIMEOUT)
        except OSError:
            self.send_error(502, "Bad Gateway")
            return

        with upstream:
            try:
                upstream.sendall(request)
                self._relay(upstream)
            except OSError:
                return

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks: list[bytes] = []
            while True:
                line = self.rfile.readline(65536)
                if not line:
                    return b"".join(chunks)
                chunks.append(line)
                try:
                    size = int(line.split(b";", 1)[0].strip() or b"0", 16)
                except ValueError:
                    return b"".join(chunks)
                if size == 0:
                    while True:
                        trailer = self.rfile.readline(65536)
                        chunks.append(trailer)
                        if trailer in (b"\r\n", b"\n", b""):
                            break
                    return b"".join(chunks)
                chunks.append(self.rfile.read(size))
                chunks.append(self.rfile.read(2))
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return b""
        return self.rfile.read(length) if length > 0 else b""

    def _relay(self, upstream: socket.socket) -> None:
        self.close_connection = True
        _relay_limited(
            lambda: upstream.recv(65536),
            self.wfile.write,
            config.FETCH_MAX_RESPONSE_BYTES,
        )
        self.wfile.flush()

    do_GET = _forward_http
    do_HEAD = _forward_http
    do_POST = _forward_http
    do_PUT = _forward_http
    do_DELETE = _forward_http
    do_OPTIONS = _forward_http
    do_PATCH = _forward_http


class EgressProxy:
    """Proxy lokal di 127.0.0.1 dengan port ephemeral."""

    def __init__(self):
        self._server = _ProxyServer(("127.0.0.1", 0), _ProxyHandler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="egress-proxy",
            daemon=True,
        )
        self._thread.start()
        self._closed = False

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address
        return str(host), int(port)

    @property
    def url(self) -> str:
        host, port = self.address
        return f"http://{host}:{port}"

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
