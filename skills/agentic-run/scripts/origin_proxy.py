#!/usr/bin/env python3
"""origin_proxy.py <seconds> <origin> ...: a forward proxy on port PORT of every address that passes only the origins named,
for the seconds named. The QA role reaches its site through it on loopback, a Pi session its provider from a container."""
import contextlib
import http.client
import http.server
import select
import socket
import sys
import threading
import time
import urllib.parse

PORT = 3128


def tunnel(client, upstream):
    with upstream:
        sockets = [client, upstream]
        while True:
            ready = select.select(sockets, [], [], 60)[0]
            if not ready:
                return
            for source in ready:
                data = source.recv(65536)
                if not data:
                    return
                (upstream if source is client else client).sendall(data)


HOP_BY_HOP = ("connection", "proxy-connection", "keep-alive", "transfer-encoding", "te", "upgrade", "content-length")


@contextlib.contextmanager
def origin_proxy(origins, address=("127.0.0.1", 0)):
    """A forward proxy on `address`, a free loopback port unless named, that passes only the origins named and answers 403 to
    every other, a redirect to one included: the browser asks it again for each hop. A tunnel (CONNECT) is opened only to a
    https origin, a plain request only to a http one. It runs as a thread of the command, for the life of the session; the
    port is yielded."""
    parsed = [urllib.parse.urlsplit(o) for o in origins]
    allowed = {(u.scheme, u.hostname.lower(), u.port or (443 if u.scheme == "https" else 80)) for u in parsed}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_CONNECT(self):
            host, _, port = self.path.rpartition(":")
            if not (host and port.isdigit() and 1 <= int(port) <= 65535):
                return self.send_error(400, "a tunnel needs host:port")
            if ("https", host.lower(), int(port)) not in allowed:
                return self.send_error(403, "%s is not an approved origin" % self.path)
            try:
                upstream = socket.create_connection((host, int(port)), timeout=10)
            except OSError:
                return self.send_error(502)
            self.send_response(200, "Connection established")
            self.end_headers()
            tunnel(self.connection, upstream)

        def forward(self):
            target = urllib.parse.urlsplit(self.path)
            if (target.scheme, (target.hostname or "").lower(), target.port or 80) not in allowed:
                return self.send_error(403, "%s is not an approved origin" % self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            upstream = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=30)
            upstream.request(self.command, (target.path or "/") + ("?" + target.query if target.query else ""), body, headers)
            answer = upstream.getresponse()
            data = answer.read()
            self.send_response(answer.status, answer.reason)
            for name, value in answer.getheaders():
                if name.lower() not in HOP_BY_HOP:
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = forward

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(address, Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    with origin_proxy(sys.argv[2:], ("0.0.0.0", PORT)):
        time.sleep(float(sys.argv[1]))
