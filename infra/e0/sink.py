#!/usr/bin/env python3
"""JSON-RPC sink for the generator-capacity run.

Answers eth_sendRawTransaction immediately, so the measured ceiling is the
generator and the tunnel path, not Besu. Any other method returns an error.
The sink stores no keys. Replies stay on one HTTP/1.1 connection, as Besu does.
"""
import argparse
import asyncio
import json

OK_BODY = json.dumps({
    "jsonrpc": "2.0", "id": 1,
    "result": "0x" + "11" * 32,
}).encode()
ERR_BODY = json.dumps({
    "jsonrpc": "2.0", "id": 1,
    "error": {"code": -32601, "message": "method not served by the capacity sink"},
}).encode()


def reply(body, close):
    head = (
        "HTTP/1.1 200 OK\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: {'close' if close else 'keep-alive'}\r\n"
        "\r\n"
    ).encode()
    return head + body


async def handle(reader, writer):
    try:
        while not reader.at_eof():
            header = await reader.readuntil(b"\r\n\r\n")
            lines = header.decode("latin1").split("\r\n")
            fields = {}
            for line in lines[1:]:
                if ":" in line:
                    key, value = line.split(":", 1)
                    fields[key.strip().lower()] = value.strip()
            length = int(fields.get("content-length", "0"))
            raw = await reader.readexactly(length) if length else b""
            try:
                method = json.loads(raw.decode()).get("method")
            except Exception:
                method = None
            close = fields.get("connection", "").lower() == "close"
            writer.write(reply(OK_BODY if method == "eth_sendRawTransaction" else ERR_BODY, close))
            await writer.drain()
            if close:
                break
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, OSError):
        pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass


async def serve(bind, port):
    server = await asyncio.start_server(handle, bind, port)
    async with server:
        await server.serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", required=True)
    ap.add_argument("--port", type=int, default=8545)
    a = ap.parse_args()
    asyncio.run(serve(a.bind, a.port))


if __name__ == "__main__":
    main()
