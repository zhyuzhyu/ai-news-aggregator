"""Serve the existing news HTTP handler on a systemd-provided Unix socket."""

import os
import re
import socket
from functools import partial
from http import HTTPStatus
from socketserver import ThreadingUnixStreamServer

from ai_news.config import data_dir, public_dir
from ai_news.db import Database
from ai_news.server import NewsRequestHandler


class LocalNewsHandler(NewsRequestHandler):
    def address_string(self):
        return "local-ssh-tunnel"

    def parse_request(self):
        if not super().parse_request():
            return False
        host = self.headers.get("Host", "")
        if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host):
            self.send_error(HTTPStatus.FORBIDDEN, "Loopback Host required")
            return False
        if self.command == "POST" and (
            self.headers.get("Origin", f"http://{host}") != f"http://{host}"
            or self.headers.get_content_type() != "application/json"
        ):
            self.send_error(HTTPStatus.FORBIDDEN, "Same-origin JSON required")
            return False
        return True


def main():
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise RuntimeError("Expected one systemd activation socket")
    listener = socket.socket(fileno=3)
    if listener.family != socket.AF_UNIX or not listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
        listener.close()
        raise RuntimeError("Expected a listening Unix stream socket")

    root = public_dir()
    db_path = data_dir() / "news.sqlite"
    if not (root / "index.html").is_file() or not db_path.is_file():
        listener.close()
        raise RuntimeError("Published index or SQLite database is missing")
    db = Database(db_path)
    try:
        db.init()
    finally:
        db.close()

    handler = partial(LocalNewsHandler, directory=str(root))
    with ThreadingUnixStreamServer(listener.getsockname(), handler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = listener
        server.daemon_threads = True
        server.db_path = db_path
        server.public_root = root
        server.serve_forever()


if __name__ == "__main__":
    main()
