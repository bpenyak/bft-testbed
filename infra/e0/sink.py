#!/usr/bin/env python3
"""JSON-RPC sink for the generator-capacity run.

Answers eth_sendRawTransaction immediately, so the measured ceiling is the
generator and the tunnel path, not Besu. Any other method returns an error.
The sink stores no keys.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.0 closes the TCP connection after every reply. At the campaign RTT
    # that doubles the round trips and the generator CPU, so the sink keeps the
    # connection open the way Besu does.
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n)
        try:
            req = json.loads(raw.decode())
        except Exception:
            req = {}
        ok = req.get("method") == "eth_sendRawTransaction"
        body = {"jsonrpc": "2.0", "id": req.get("id", 1)}
        if ok:
            body["result"] = "0x" + "11" * 32
        else:
            body["error"] = {"code": -32601, "message": "method not served by the capacity sink"}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", required=True)
    ap.add_argument("--port", type=int, default=8545)
    a = ap.parse_args()
    ThreadingHTTPServer((a.bind, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
