"""Serve a one-use click challenge on loopback for manual Yoke acceptance."""

import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


class Challenge(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            page = '<a href="/confirm">Verify Yoke</a>'
        elif self.path == "/confirm":
            self.server.clicked = True
            page = f"<h1>Confirmed {self.server.code}</h1>"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(page.encode())


def main():
    with HTTPServer(("127.0.0.1", 0), Challenge) as server:
        server.timeout = 1
        server.code = secrets.token_hex(5)
        server.clicked = False
        print(
            f"用 browser MCP 打开 http://127.0.0.1:{server.server_port}/ ，"
            "点击 Verify Yoke，把结果页的随机码告诉我。",
            flush=True,
        )
        deadline = time.monotonic() + 180
        while not server.clicked and time.monotonic() < deadline:
            server.handle_request()
        if not server.clicked:
            raise SystemExit("Timed out without a confirmation request")
        print(f"Expected code: {server.code}")


if __name__ == "__main__":
    main()
