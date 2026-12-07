"""Receive what Lekto sends to a webhook and write it down for ``record_snapshot.py``.

    python3 -I receiver.py /log/requests.jsonl [--port 8080]

Each request becomes one JSON line of the file (``record_snapshot.py --receiver-log``): its path,
its headers as they came (each name as Lekto wrote it) and its body as text. Every request is
answered 200 without a body, also one for the vision language model of the second instance,
which never reads by itself. Standard library only: it runs in Lekto's image, on the network of
the instance, which reaches it by its name; the log's folder must be writable for the image's
user. The log holds the one-time tokens of the tasks, the signed links and the signatures of the
throwaway instance: keep it out of the repository, as here::

    mkdir -m 777 /tmp/lekto-hook
    docker run -d --name lekto-snapshot-hook --network lekto-snapshot \
      -v "$PWD/script:/app:ro" -v /tmp/lekto-hook:/log --entrypoint /usr/local/bin/python3 \
      ghcr.io/lektohq/lekto:0.20.3 -I /app/receiver.py /log/requests.jsonl
    # then: record_snapshot.py --receiver http://lekto-snapshot-hook:8080/hook \
    #   --receiver-log /tmp/lekto-hook/requests.jsonl

Why it is built so: .knowledge/architecture/pylekto-reasons-recording.md.
"""

import argparse
import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Receiver(ThreadingHTTPServer):
    """A server that writes each request it gets to its log, one line at a time."""

    def __init__(self, address: tuple[str, int], log: Path) -> None:
        """Listen at ``address``; write to ``log``."""
        super().__init__(address, Handler)
        self.log = log
        self.lock = threading.Lock()

    def write(self, request: dict[str, object]) -> None:
        """Append a request to the log as one JSON line."""
        line = json.dumps(request, ensure_ascii=False) + "\n"
        with self.lock, self.log.open("a", encoding="utf-8") as file:
            file.write(line)


class Handler(BaseHTTPRequestHandler):
    """Writes a request to its server's log and answers 200."""

    server: Receiver

    def do_POST(self) -> None:
        """Write the request down; answer 200 without a body."""
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8")
        self.server.write({"path": self.path, "headers": dict(self.headers.items()), "body": body})
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Length", "0")
        self.end_headers()


def main() -> None:
    """Receive until stopped."""
    parser = argparse.ArgumentParser(description="Receive what Lekto sends to a webhook.")
    parser.add_argument("log", type=Path, help="the file record_snapshot.py reads")
    parser.add_argument("--port", type=int, default=8080)
    arguments = parser.parse_args()
    # Listens on every address.
    with Receiver(("", arguments.port), arguments.log) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
