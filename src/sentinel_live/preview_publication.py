from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreviewFrame:
    png: bytes
    etag: str


@dataclass(frozen=True)
class PreviewStore:
    """One active preview shared by independent Live processes."""

    path: Path

    def __post_init__(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS preview ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), generation INTEGER NOT NULL, "
                "png BLOB, etag TEXT)"
            )
            db.execute("INSERT OR IGNORE INTO preview (id, generation) VALUES (1, 0)")

    def begin(self) -> int:
        """Reserve publication before compiling, leaving the current frame visible."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE preview SET generation = generation + 1 WHERE id = 1")
            row = db.execute("SELECT generation FROM preview WHERE id = 1").fetchone()
            return int(row[0])

    def finish(self, generation: int, png: bytes | None) -> bool:
        """Publish or invalidate only if this compile still owns the display."""
        etag = f'"{sha256(png).hexdigest()}"' if png is not None else None
        with closing(sqlite3.connect(self.path)) as db, db:
            updated = db.execute(
                "UPDATE preview SET png = ?, etag = ? WHERE id = 1 AND generation = ?",
                (png, etag, generation),
            )
            return updated.rowcount == 1

    def clear(self) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE preview SET generation = generation + 1, png = NULL, etag = NULL "
                "WHERE id = 1"
            )

    def read(self) -> PreviewFrame | None:
        with closing(sqlite3.connect(self.path)) as db:
            png, etag = db.execute("SELECT png, etag FROM preview WHERE id = 1").fetchone()
        return PreviewFrame(png, etag) if png is not None else None


def preview_server(address: tuple[str, int], store: PreviewStore) -> ThreadingHTTPServer:
    class PreviewHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path.partition("?")[0] != "/preview.png":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            try:
                frame = store.read()
            except sqlite3.Error as error:
                _logger.error("Could not read the active preview: %s", error)
                self.send_error(HTTPStatus.SERVICE_UNAVAILABLE)
                return
            if frame is None:
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                return

            validators = ",".join(self.headers.get_all("If-None-Match", [])).split(",")
            unchanged = any(
                tag.strip().removeprefix("W/") in ("*", frame.etag) for tag in validators
            )
            self.send_response(HTTPStatus.NOT_MODIFIED if unchanged else HTTPStatus.OK)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("ETag", frame.etag)
            if not unchanged:
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(frame.png)))
            self.end_headers()
            if not unchanged:
                self.wfile.write(frame.png)

        def log_message(self, format: str, *args: object) -> None:
            _logger.debug(format, *args)

    return ThreadingHTTPServer(address, PreviewHandler)
