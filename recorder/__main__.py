"""python -m recorder: save every new round to Postgres until Ctrl+C (or --for SECONDS)."""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import sys
import threading
import time
import urllib.parse
from datetime import timezone
from pathlib import Path

import psycopg

from . import config, games
from .site import USER_AGENT, AuthError, Site
from .store import NEW, UPDATED, Store
from .ws import WebSocket

log = logging.getLogger("recorder")

# Seconds between reads. The site's own pages poll every 0.25 to 1.5 s, so these are gentle.
EVERY = {
    "fast_keno": 15,      # /fast-keno/history: a round about every 76 s, the last 20 kept
    "quick_keno": 15,     # /keno/history: a round every 60 s, the last 20 kept
    "keno_state": 10,     # /new-keno/state: the draw and side result show for about 35 s
    "keno_history": 60,   # /new-keno/history: fills gaps (side result worked out from the numbers)
    "head_tail": 8,       # /state: the coins show for about 30 s after each round
    "aviator_check": 60,  # /aviator/state: the last 10 crashes, fills gaps in the socket feed
}


class Recorder:
    SOCKET_RETRY = 2.0  # seconds before the first reconnect; doubles up to 120

    def __init__(self, site: Site, store: Store, selected: list[str], stop: threading.Event):
        self.site, self.store, self.selected, self.stop = site, store, selected, stop
        self.counts = {game: 0 for game in selected}
        self._count_lock = threading.Lock()
        self._session_dead = threading.Event()
        self._ws: WebSocket | None = None

    def summary(self) -> str:
        return ", ".join(f"{game} {n}" for game, n in self.counts.items())

    def shutdown(self) -> None:
        """Stop every loop, and wake the socket reader, which may be waiting for a message."""
        self.stop.set()
        if self._ws:
            self._ws.interrupt()

    def save(self, rounds) -> None:
        for rnd in rounds:
            if rnd is None:
                continue
            status = self.store.add(rnd)
            if status == NEW:
                with self._count_lock:
                    self.counts[rnd.game] += 1
                log.info(games.describe(rnd))
            elif status == UPDATED:
                log.debug("updated  %s", games.describe(rnd))

    # One read each. Used by the loops and by --once.
    def read_fast_keno(self):
        self.save(games.keno_history("fast_keno", self.site.get_json("/tg/api/fast-keno/history"), "closed_at"))

    def read_quick_keno(self):
        self.save(games.keno_history("quick_keno", self.site.get_json("/tg/api/keno/history"), "closed_at"))

    def read_keno_state(self):
        self.save([games.keno_state(self.site.get_json("/tg/api/new-keno/state"))])

    def read_keno_history(self):
        self.save(games.keno_history("keno", self.site.get_json("/tg/api/new-keno/history"), "drawn_at"))

    def read_head_tail(self):
        self.save([games.head_tail_state(self.site.get_json("/tg/api/state"))])

    def read_aviator_check(self):
        self.save(games.aviator_state_history(self.site.get_json("/tg/api/aviator/state")))

    def session_jobs(self) -> list[tuple[str, int, callable]]:
        table = {
            "fast_keno": [("fast_keno", self.read_fast_keno)],
            "quick_keno": [("quick_keno", self.read_quick_keno)],
            "keno": [("keno_history", self.read_keno_history), ("keno_state", self.read_keno_state)],
            "head_tail": [("head_tail", self.read_head_tail)],
            "aviator": [("aviator_check", self.read_aviator_check)],
        }
        return [(name, EVERY[name], fn) for game in self.selected for name, fn in table[game]]

    def loop(self, name: str, seconds: int, fn) -> None:
        """Run fn now and then every `seconds`; back off on errors; stop for good if the session is refused."""
        delay, backoff = 0.0, float(seconds)
        while not self.stop.wait(delay):
            if self._session_dead.is_set():
                return
            try:
                fn()
                delay, backoff = seconds, float(seconds)
            except AuthError as exc:
                if not self._session_dead.is_set():
                    self._session_dead.set()
                    log.error("player session refused, session games stopped: %s", exc)
                return
            except Exception as exc:  # keep recording: report, wait longer, try again
                if self.stop.is_set():
                    return
                backoff = min(backoff * 2, 300.0)
                log.warning("%s: %s (next try in %ds)", name, exc, backoff)
                delay = backoff

    def aviator_socket(self, base: str) -> None:
        """Follow the public push socket; every crashed message is a finished round."""
        parts = urllib.parse.urlsplit(base)
        url = ("wss" if parts.scheme == "https" else "ws") + "://" + parts.netloc + "/tg/ws"
        backoff = self.SOCKET_RETRY
        while not self.stop.is_set():
            ws = None
            try:
                ws = self._ws = WebSocket.connect(url, headers={"Origin": base, "User-Agent": USER_AGENT})
                log.info("aviator socket connected")
                backoff = self.SOCKET_RETRY
                while not self.stop.is_set():
                    message = ws.recv()
                    if isinstance(message, bytes):
                        continue
                    try:
                        data = json.loads(message)
                    except ValueError:
                        continue
                    self.save([games.aviator_ws(data)])
            except Exception as exc:
                if self.stop.is_set():
                    break
                log.warning("aviator socket: %s (reconnecting in %ds)", exc, backoff)
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 120.0)
            finally:
                self._ws = None
                if ws:
                    ws.close()


def parse_args(argv):
    p = argparse.ArgumentParser(prog="python -m recorder",
                                description="Save every new round of behulusport.com's virtual games to Postgres.")
    p.add_argument("--games", default=",".join(games.GAMES),
                   help="comma-separated, from: " + ", ".join(games.GAMES) + " (default: all)")
    p.add_argument("--once", action="store_true", help="read every game once (backfills the last 20 rounds), then exit")
    p.add_argument("--stats", action="store_true", help="show what is saved so far, then exit")
    p.add_argument("--for", dest="duration", type=float, metavar="SECONDS", help="stop after this many seconds")
    p.add_argument("--env", type=Path, help=".env file to read (default: ./.env, then the project's .env)")
    p.add_argument("--database-url", help="Postgres URL (default: DATABASE_URL)")
    p.add_argument("--jsonl", type=Path, metavar="DIR", help="also append new rounds to daily JSONL files in DIR")
    p.add_argument("--log", type=Path, metavar="FILE", help="also write the log to FILE (up to 2 MB, 3 older files kept)")
    p.add_argument("-v", "--verbose", action="store_true", help="also log rounds that were only updated")
    return p.parse_args(argv)


def print_stats(store: Store) -> None:
    rows = store.stats()
    if not rows:
        print(f"No rounds saved yet for {store.site}.")
        return
    print(f"{'game':<11}{'rounds':>8}{'first':>10}{'last':>10}{'missing':>9}  last saved (UTC)")
    for game, count, first, last, missing, saved in rows:
        saved = saved.astimezone(timezone.utc)  # Postgres answers in the database's own time zone
        print(f"{game:<11}{count:>8}{first:>10}{last:>10}{missing:>9}  {saved:%Y-%m-%d %H:%M:%S}")


def complain(message: str) -> None:
    """Show a problem that stops the program. It also goes to the --log file, for runs without a window."""
    if sys.stderr:
        print(message, file=sys.stderr)
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.handlers.RotatingFileHandler):
            handler.handle(log.makeRecord(log.name, logging.ERROR, "", 0, message, (), None))


def main(argv=None) -> int:
    args = parse_args(argv)
    line = {"fmt": "%(asctime)s %(message)s", "datefmt": "%Y-%m-%d %H:%M:%S"}
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format=line["fmt"], datefmt=line["datefmt"])
    if not args.log:
        return start(args)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(args.log, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(**line))
    logging.getLogger().addHandler(handler)
    try:
        return start(args)
    except Exception:
        log.exception("the recorder stopped on an unexpected error")
        return 1
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()


def start(args) -> int:
    settings = config.load(args.env)
    selected = list(dict.fromkeys(g.strip() for g in args.games.split(",") if g.strip()))
    unknown = [g for g in selected if g not in games.GAMES]
    if unknown:
        complain(f"Unknown game(s): {', '.join(unknown)}. Choose from: {', '.join(games.GAMES)}")
        return 2
    dsn = args.database_url or settings.database_url
    if not dsn:
        complain("Set DATABASE_URL in .env, e.g. postgresql://user:password@localhost:5432/mrvirtual")
        return 2

    site_name = urllib.parse.urlsplit(settings.base).hostname or settings.base
    try:
        store = Store(dsn, site_name, args.jsonl or settings.jsonl_dir)
    except psycopg.ProgrammingError:  # its text can quote the URL, password included, so it is not shown
        complain("DATABASE_URL is not a valid Postgres URL, or its user may not create the table.")
        return 1
    except psycopg.Error as exc:
        complain(f"Can't use the database: {str(exc).strip()}")
        return 1
    try:
        if args.stats:
            print_stats(store)
            return 0
        return run(args, settings, store, selected)
    finally:
        store.close()


def run(args, settings: config.Settings, store: Store, selected: list[str]) -> int:
    site = Site(settings.base, settings.phone, settings.password, settings.cookie)
    stop = threading.Event()
    recorder = Recorder(site, store, selected, stop)
    needs_session = [g for g in selected if g != "aviator"]
    if not site.can_auth and needs_session:
        log.warning("no BEHULU_PHONE/BEHULU_PASSWORD or BEHULU_COOKIE in .env: skipping %s (they need a player session)",
                    ", ".join(needs_session))

    if args.once:
        if not site.can_auth:
            log.error("--once reads with the player session; add it to .env first")
            return 1
        for name, _, fn in recorder.session_jobs():
            try:
                fn()
            except AuthError as exc:
                log.error("player session refused: %s", exc)
                return 1
            except Exception as exc:
                log.warning("%s: %s", name, exc)
        log.info("new rounds saved: %s", recorder.summary())
        return 0

    threads = []
    if site.can_auth:
        threads += [threading.Thread(target=recorder.loop, args=job, name=job[0], daemon=True) for job in recorder.session_jobs()]
    if "aviator" in selected:
        threads.append(threading.Thread(target=recorder.aviator_socket, args=(settings.base,), name="aviator_socket", daemon=True))
    if not threads:
        log.error("nothing to record")
        return 1
    for thread in threads:
        thread.start()
    running = selected if site.can_auth else ["aviator"]
    log.info("recording %s from %s into Postgres %s (Ctrl+C stops)", ", ".join(running), settings.base, store.where)
    deadline = time.monotonic() + args.duration if args.duration else None
    try:
        while not stop.wait(1.0):  # short waits so Ctrl+C is noticed on Windows too
            if deadline and time.monotonic() >= deadline:
                break
    except KeyboardInterrupt:
        pass
    recorder.shutdown()
    deadline = time.monotonic() + 5
    for thread in threads:  # let a save in progress finish before the database closes
        thread.join(max(0.0, deadline - time.monotonic()))
    log.info("stopped. New rounds this run: %s", recorder.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
