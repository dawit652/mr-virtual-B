"""Round storage in Postgres: one row per (site, game, round_id), plus optional daily JSONL files."""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .games import Round, merge_result

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS virtual_rounds (
    site        text        NOT NULL,
    game        text        NOT NULL,
    round_id    bigint      NOT NULL,
    result      jsonb       NOT NULL,
    closed_at   timestamptz,
    source      text        NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (site, game, round_id)
);
CREATE INDEX IF NOT EXISTS virtual_rounds_recorded_at ON virtual_rounds (recorded_at);
"""

NEW, UPDATED = "new", "updated"


def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class Store:
    """Thread-safe: every call takes one lock and runs on one autocommit connection."""

    def __init__(self, dsn: str, site: str, jsonl_dir: Path | None = None):
        self.site = site
        self._dsn = dsn
        self._lock = threading.Lock()
        self._closed = False
        self._jsonl_dir = Path(jsonl_dir) if jsonl_dir else None
        if self._jsonl_dir:
            self._jsonl_dir.mkdir(parents=True, exist_ok=True)
        self._conn = self._connect()

    def _connect(self) -> psycopg.Connection:
        conn = psycopg.connect(self._dsn, autocommit=True, connect_timeout=10)
        # Create the table only when it is missing, so a database user without CREATE rights works too.
        if conn.execute("SELECT to_regclass('virtual_rounds')").fetchone()[0] is None:
            conn.execute(SCHEMA)
        self.where = f"{conn.info.host}:{conn.info.port}/{conn.info.dbname}"  # for the log, no password
        return conn

    def _run(self, work):
        """Run work(conn) under the lock; reconnect once if the connection was lost."""
        with self._lock:
            if self._closed:
                raise psycopg.InterfaceError("the store is closed")
            try:
                return work(self._conn)
            except psycopg.OperationalError:
                log.warning("database connection lost; reconnecting")
                try:
                    self._conn.close()
                except psycopg.Error:
                    pass
                self._conn = self._connect()
                return work(self._conn)

    def add(self, rnd: Round) -> str | None:
        """Save a round. Returns "new", "updated" (details filled in) or None (already known, nothing new)."""
        status = self._run(lambda conn: self._add(conn, rnd))
        if status == NEW and self._jsonl_dir:
            with self._lock:  # one writer at a time, so lines never mix
                self._jsonl(rnd)
        return status

    def _add(self, conn: psycopg.Connection, rnd: Round) -> str | None:
        key = (self.site, rnd.game, rnd.round_id)
        closed = _when(rnd.closed_at)
        with conn.transaction():
            inserted = conn.execute(
                "INSERT INTO virtual_rounds (site, game, round_id, result, closed_at, source) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (site, game, round_id) DO NOTHING RETURNING 1",
                (*key, Jsonb(rnd.result), closed, rnd.source)).fetchone()
            if inserted:
                return NEW
            old_result, old_closed = conn.execute(
                "SELECT result, closed_at FROM virtual_rounds WHERE site = %s AND game = %s AND round_id = %s FOR UPDATE",
                key).fetchone()
            merged, notes = merge_result(old_result, rnd.result)
            for note in notes:
                log.warning("%s #%s: %s", rnd.game, rnd.round_id, note)
            new_closed = old_closed or closed
            if merged == old_result and new_closed == old_closed:
                return None
            conn.execute(
                "UPDATE virtual_rounds SET result = %s, closed_at = %s WHERE site = %s AND game = %s AND round_id = %s",
                (Jsonb(merged), new_closed, *key))
            return UPDATED

    def _jsonl(self, rnd: Round) -> None:
        now = datetime.now(timezone.utc)
        line = {"site": self.site, "game": rnd.game, "round_id": rnd.round_id, "result": rnd.result,
                "closed_at": rnd.closed_at, "source": rnd.source, "recorded_at": now.isoformat(timespec="seconds")}
        with open(self._jsonl_dir / f"rounds-{now:%Y-%m-%d}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, separators=(",", ":")) + "\n")

    def stats(self) -> list[tuple]:
        """Per game: rounds saved, first and last round id, ids missing in between, last save time."""
        return self._run(lambda conn: conn.execute(
            "SELECT game, count(*), min(round_id), max(round_id), max(round_id) - min(round_id) + 1 - count(*), "
            "max(recorded_at) FROM virtual_rounds WHERE site = %s GROUP BY game ORDER BY game",
            (self.site,)).fetchall())

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                self._conn.close()
            except psycopg.Error:
                pass
