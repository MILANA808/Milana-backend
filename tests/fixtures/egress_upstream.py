"""Disposable upstream HTTP fixture for the two-network CI topology."""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LABEL = sys.argv[1] if len(sys.argv) > 1 else "unspecified"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        payload = {
            "label": LABEL,
            "peer_ip": self.client_address[0],
            "host": self.headers.get("Host", ""),
            "path": self.path,
        }
        print("UPSTREAM_REQUEST " + json.dumps(payload, sort_keys=True), flush=True)
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 80), _Handler).serve_forever()
