import gzip
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def utcnow():
    return datetime.now(timezone.utc)


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS feeds (
                    name TEXT PRIMARY KEY, payload BLOB, last_success TEXT,
                    last_attempt TEXT, error TEXT);
                CREATE TABLE IF NOT EXISTS notes (game_id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS manual_odds (
                    id INTEGER PRIMARY KEY, game_id TEXT NOT NULL, book TEXT NOT NULL,
                    market TEXT NOT NULL, selection TEXT NOT NULL, line REAL,
                    decimal REAL NOT NULL, updated_at TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def feed(self, name):
        with self.connect() as db:
            row = db.execute("SELECT * FROM feeds WHERE name=?", (name,)).fetchone()
        if not row:
            return {"payload": None, "last_success": None, "last_attempt": None, "error": None}
        value = dict(row)
        value["payload"] = json.loads(gzip.decompress(value["payload"])) if value["payload"] else None
        return value

    def success(self, name, payload, now=None):
        stamp = (now or utcnow()).isoformat()
        data = gzip.compress(json.dumps(payload, allow_nan=False).encode())
        with self.connect() as db:
            db.execute("""INSERT INTO feeds VALUES (?,?,?,?,NULL)
                ON CONFLICT(name) DO UPDATE SET payload=excluded.payload,
                last_success=excluded.last_success,last_attempt=excluded.last_attempt,error=NULL""",
                       (name, data, stamp, stamp))

    def failure(self, name, error, now=None):
        with self.connect() as db:
            db.execute("""INSERT INTO feeds(name,last_attempt,error) VALUES (?,?,?)
                ON CONFLICT(name) DO UPDATE SET last_attempt=excluded.last_attempt,error=excluded.error""",
                       (name, (now or utcnow()).isoformat(), error))

    def note(self, game_id):
        with self.connect() as db:
            row = db.execute("SELECT body FROM notes WHERE game_id=?", (game_id,)).fetchone()
        return row[0] if row else ""

    def save_note(self, game_id, body):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO notes VALUES (?,?)", (game_id, body))

    def add_odds(self, game_id, book, market, selection, line, decimal):
        from .odds import validate_manual
        validate_manual(book, market, selection, line, decimal)
        with self.connect() as db:
            db.execute("""INSERT INTO manual_odds
                (game_id,book,market,selection,line,decimal,updated_at) VALUES (?,?,?,?,?,?,?)""",
                       (game_id, book.strip(), market, selection, line, decimal, utcnow().isoformat()))

    def manual_odds(self, game_id):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM manual_odds WHERE game_id=?", (game_id,))]

    def delete_odds(self, row_id, game_id):
        with self.connect() as db:
            db.execute("DELETE FROM manual_odds WHERE id=? AND game_id=?", (row_id, game_id))
