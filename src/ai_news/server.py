from __future__ import annotations

import argparse
import json
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .config import data_dir, load_environment, public_dir
from .db import Database
from .render import render_favorites_page


class NewsHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        db_path: Path,
        public_root: Path,
    ) -> None:
        self.db_path = db_path
        self.public_root = public_root
        self.default_directory = str(public_root)
        super().__init__(server_address, partial(NewsRequestHandler, directory=str(public_root)))


class NewsRequestHandler(SimpleHTTPRequestHandler):
    server: NewsHTTPServer
    server_version = "AINewsLocal/1.0"

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/favorites":
            self._favorite_state()
            return
        if path in {"/favorites", "/favorites/"}:
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", "/favorites.html")
            self.end_headers()
            return
        if path == "/favorites.html":
            self._refresh_favorites_page()
        super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/api/favorites":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_json({"error": "invalid content length"}, HTTPStatus.BAD_REQUEST)
            return
        if length <= 0 or length > 4096:
            self._send_json({"error": "invalid request size"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "invalid JSON"}, HTTPStatus.BAD_REQUEST)
            return

        item_id = payload.get("item_id") if isinstance(payload, dict) else None
        favorite = payload.get("favorite") if isinstance(payload, dict) else None
        if not isinstance(item_id, str) or not item_id.strip() or len(item_id) > 256:
            self._send_json({"error": "invalid item_id"}, HTTPStatus.BAD_REQUEST)
            return
        if not isinstance(favorite, bool):
            self._send_json({"error": "favorite must be a boolean"}, HTTPStatus.BAD_REQUEST)
            return

        db = self._database()
        try:
            actual = db.set_favorite(item_id.strip(), favorite)
            items = db.favorite_items()
            favorite_ids = db.favorite_ids()
            render_favorites_page(
                items,
                self.server.public_root,
                favorite_ids=favorite_ids,
            )
            self._send_json(
                {
                    "item_id": item_id.strip(),
                    "favorite": actual,
                    "count": len(items),
                }
            )
        except KeyError:
            self._send_json({"error": "item not found"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.log_error("favorite update failed: %s", exc)
            self._send_json({"error": "favorite update failed"}, HTTPStatus.INTERNAL_SERVER_ERROR)
        finally:
            db.close()

    def _favorite_state(self) -> None:
        db = self._database()
        try:
            items = sorted(db.favorite_ids())
            self._send_json({"items": items, "count": len(items)})
        finally:
            db.close()

    def _refresh_favorites_page(self) -> None:
        db = self._database()
        try:
            render_favorites_page(
                db.favorite_items(),
                self.server.public_root,
                favorite_ids=db.favorite_ids(),
            )
        finally:
            db.close()

    def _database(self) -> Database:
        db = Database(self.server.db_path)
        db.init()
        return db

    def _send_json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-news-server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--directory", type=Path)
    return parser


def main() -> None:
    load_environment()
    args = build_parser().parse_args()
    root = args.directory.resolve() if args.directory else public_dir()
    db_path = data_dir() / "news.sqlite"
    db = Database(db_path)
    db.init()
    db.close()
    server = NewsHTTPServer((args.host, args.port), db_path=db_path, public_root=root)
    print(f"serving http://{args.host}:{args.port}/ from {root}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
