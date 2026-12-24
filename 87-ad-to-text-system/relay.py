"""Loopback-only visitor endpoint for a dedicated, TLS-terminated Cloudflare Tunnel."""
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
import os
import re
import socket
import threading
import time
from urllib.error import HTTPError

from connection import post
from owner_binding import unique
from relay_edge import (PATH, MAX_BODY, MAX_CONNECTIONS, READ_SECONDS, UPSTREAM_SECONDS,
                        WINDOW_SECONDS, PER_ADDRESS, PER_INSTALLATION, port, host, origin_host)


class Budget:
    """One bounded rolling window per installation. Never persist visitor addresses."""
    def __init__(self):
        self.window = deque()
        self.lock = threading.Lock()

    def allow(self, address):
        with self.lock:
            now = time.monotonic()
            while self.window and self.window[0][0] <= now - WINDOW_SECONDS:
                self.window.popleft()
            if (len(self.window) >= PER_INSTALLATION or
                    sum(key == address for _, key in self.window) >= PER_ADDRESS):
                return False
            self.window.append((now, address))
            return True


def request_fields(line, headers, relay, page):
    # BaseHTTPRequestHandler may normalize a leading double slash. Compare raw bytes.
    if line not in (f"POST {PATH} HTTP/1.1\r\n".encode(), f"POST {PATH} HTTP/1.0\r\n".encode()):
        raise ValueError()
    if (headers.defects or any(name in headers for name in
            ("Authorization", "Cookie", "Proxy-Authorization", "Transfer-Encoding", "Content-Encoding",
             "Expect", "Upgrade", "Trailer", "CF-Access-Client-Id", "CF-Access-Client-Secret",
             "CF-Access-Jwt-Assertion", "X-ATS-Time", "X-ATS-Signature"))):
        raise ValueError()
    if sum(len(k) + len(v) + 4 for k,v in headers.raw_items()) > 16384:
        raise ValueError()

    def one(name):
        value, = headers.get_all(name, [])
        return value

    if (one("Host") != relay or one("Origin") != page or one("X-Forwarded-Proto") != "https"
            or not re.fullmatch(r"text/plain(?:; *charset=utf-8)?", one("Content-Type"), re.I | re.ASCII)):
        raise ValueError()
    raw = one("CF-Connecting-IP")
    if "%" in raw:
        raise ValueError()
    ip = ip_address(raw)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # Count temporary IPv6 addresses from one /64 together.
    key = ip.packed[:8]
    size = one("Content-Length")
    if not re.fullmatch("[1-9][0-9]{0,2}", size) or int(size) > MAX_BODY:
        raise OverflowError()
    return key, int(size)


def event(body):
    data = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
    if (not isinstance(data, dict) or set(data) != {"visitScope","code","kind","eventId"}
            or not all(isinstance(v,str) for v in data.values())
            or data["kind"] not in ("view","tap")
            or not re.fullmatch("[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", data["eventId"])
            or not re.fullmatch("[0-9a-f]{48}", data["visitScope"])
            or not re.fullmatch("[A-Z0-9]{4}-[ABCDU]-[A-HJ-NP-Z2-9]{10}", data["code"])):
        raise ValueError()
    return data


class Visits(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle(self):
        # Absolute deadline, including request line, headers and body. A drip
        # feed must not retain a slot by resetting the socket idle timeout.
        def cutoff():
            try:
                self.connection.shutdown(socket.SHUT_RD)
            except OSError:
                pass
        self.connection.settimeout(READ_SECONDS)
        self.deadline = threading.Timer(READ_SECONDS, cutoff)
        self.deadline.start()
        try:
            self.close_connection = True
            self.handle_one_request()
        finally:
            self.deadline.cancel()

    def send_error(self, code, *args):
        self.reply(405 if code == 501 else code)

    def reply(self, code, cors=False):
        self.close_connection = True
        self.send_response_only(code)
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        if code != 204:
            self.send_header("Content-Length", "0")
        if cors:
            self.send_header("Access-Control-Allow-Origin", self.server.page)
            self.send_header("Vary", "Origin")
        self.end_headers()

    def do_POST(self):
        try:
            address, size = request_fields(self.raw_requestline, self.headers, self.server.relay, self.server.page)
        except OverflowError:
            return self.reply(413)
        except ValueError:
            return self.reply(403)
        if not self.server.budget.allow(address):
            return self.reply(429, True)
        body = self.rfile.read(size)
        self.deadline.cancel()
        if len(body) != size:
            return self.reply(400)
        try:
            data = event(body)
        except ValueError:
            return self.reply(400)
        try:
            result = post("visits", dict(data, origin=self.server.page), signed=True, timeout=UPSTREAM_SECONDS)
            code = 204 if result["accepted"] is True else 429
        except HTTPError as exc:
            exc.close()
            code = 429 if exc.code == 429 else 502
        except Exception:
            code = 502
        self.reply(code, True)


class Relay(ThreadingHTTPServer):
    def __init__(self, env):
        self.relay = host(env["AD_TO_TEXT_RELAY_HOST"])
        self.page = env["AD_TO_TEXT_PAGE_ORIGINS"]
        if len({self.relay, origin_host(self.page), origin_host(env["CC_PUBLIC_URL"])}) != 3:
            raise ValueError("A separate visitor host is required")
        self.budget = Budget()
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(("127.0.0.1", port(env["AD_TO_TEXT_RELAY_PORT"])), Visits)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Never log client data, service headers or upstream error bodies.
        pass


if __name__ == "__main__":
    with Relay(os.environ) as server:
        server.serve_forever()
