"""A fake ticket service, for tests and demos only.

This is NOT part of rekskemma and must not be deployed. rekskemma is not a
ticket system; a job starts from a ticket that lives somewhere else. This
stand-in plays that somewhere else, so the flow that starts from a ticket
number can be tested without Jira or a network.

It speaks the small JSON protocol described in app/tickets.py, plus three
routes that only tests use (marked below). Tickets live in memory and are
gone when it stops.

Run it:
    python3 fake_tickets.py --port 8770
Then start the app with:
    INVENTORY_TICKETS_URL=http://127.0.0.1:8770 INVENTORY_TICKETS_NAME=fake

Use it from a test:
    server, url = start()      # picks a free port
    ...
    server.shutdown()
"""
import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

SAMPLE = [
    {"key": "DCOPS-101", "title": "SV-01: drive in bay 2 failing SMART",
     "description": "Replace the drive in bay 2. Host is drained.", "asset": "SV-01"},
    {"key": "DCOPS-102", "title": "SV-02: GPU errors on PCIe 1",
     "description": "Swap the GPU in PCIe 1. Keep the old card for vendor return.", "asset": "SV-02"},
    {"key": "DCOPS-103", "title": "Row A: add a network card to SV-01",
     "description": "Install one 100G card in a free PCIe slot.", "asset": "SV-01"},
    {"key": "DCOPS-104", "title": "Check cabling in cage 12",
     "description": "No host named. Walk the row and reseat anything loose."},
    {"key": "DCOPS-090", "title": "SV-01: memory error (done last week)",
     "description": "Closed.", "asset": "SV-01", "status": "Done", "closed": True},
]


def make_handler(tickets, lock):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):   # keep test output quiet
            pass

        def _send(self, status, payload=None):
            body = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return None

        def _parts(self):
            return [unquote(p) for p in self.path.split("?")[0].strip("/").split("/")]

        def _public(self, t):
            return {k: t.get(k) for k in ("key", "title", "description", "status", "closed", "url", "asset")}

        def do_GET(self):
            parts = self._parts()
            with lock:
                if parts == ["tickets"]:                                 # tests only: list
                    return self._send(200, [self._public(t) for t in tickets.values()])
                if len(parts) == 2 and parts[0] == "tickets":            # protocol: fetch
                    t = tickets.get(parts[1])
                    return self._send(200, self._public(t)) if t else self._send(404)
                if len(parts) == 3 and parts[0] == "tickets" and parts[2] == "updates":   # tests only: read notes
                    t = tickets.get(parts[1])
                    return self._send(200, t["updates"]) if t else self._send(404)
            self._send(404)

        def do_POST(self):
            parts = self._parts()
            data = self._body()
            if data is None:
                return self._send(400)
            with lock:
                if parts == ["tickets"]:                                 # protocol: raise a ticket
                    if not data.get("title"):
                        return self._send(400)
                    if not data.get("key"):                              # the service chooses the key
                        data["key"] = "DCOPS-" + str(200 + sum(1 for k in tickets if k.startswith("DCOPS-2")))
                    tickets[data["key"]] = new_ticket(data, self.server.server_address)
                    return self._send(201, self._public(tickets[data["key"]]))
                if len(parts) == 3 and parts[0] == "tickets":
                    t = tickets.get(parts[1])
                    if not t:
                        return self._send(404)
                    if parts[2] == "updates":                            # protocol: post a note
                        if not str(data.get("text") or "").strip():
                            return self._send(400)
                        t["updates"].append({"text": str(data["text"]), "author": str(data.get("author") or "")})
                        return self._send(201)
                    if parts[2] == "close":                              # tests only: close it
                        t["status"], t["closed"] = "Done", True
                        return self._send(200, self._public(t))
            self._send(404)

    return Handler


def new_ticket(data, address):
    host, port = address
    return {"key": data["key"], "title": data["title"], "description": data.get("description", ""),
            "status": data.get("status", "Open"), "closed": bool(data.get("closed", False)),
            "url": data.get("url") or f"http://{host}:{port}/tickets/{data['key']}",
            "asset": data.get("asset"), "updates": []}


def start(port=0, host="127.0.0.1", sample=True):
    """Start the service on a background thread. Returns (server, base_url)."""
    tickets, lock = {}, threading.Lock()
    server = ThreadingHTTPServer((host, port), make_handler(tickets, lock))
    if sample:
        for data in SAMPLE:
            tickets[data["key"]] = new_ticket(data, server.server_address)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{host}:{server.server_address[1]}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fake ticket service for rekskemma tests. Not for production.")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    server, url = start(args.port, args.host)
    print(f"Fake ticket service on {url} (test tool, not part of rekskemma). Ctrl-C to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()
