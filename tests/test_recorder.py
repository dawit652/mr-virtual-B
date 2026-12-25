"""Tests for the recorder: python -m unittest

The database and end-to-end tests need a Postgres on this computer: set TEST_DATABASE_URL to it. They work in
a schema of their own, dropped at the end, so existing tables are never touched. Without it they are skipped.
"""
from __future__ import annotations

import io
import json
import logging
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import psycopg
from psycopg import conninfo

from recorder import games
from recorder.__main__ import Recorder, main
from recorder.games import Round
from recorder.site import AuthError, Site, SiteError
from recorder.store import NEW, UPDATED, Store
from recorder.ws import WebSocket, WSClosed

from .fake_site import PASSWORD, PHONE, FakeSite, frame, sample

TEST_DB = os.environ.get("TEST_DATABASE_URL", "")
LOGIN = {"BEHULU_PHONE": PHONE, "BEHULU_PASSWORD": PASSWORD}


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


class ParserTests(unittest.TestCase):
    """Against the real answers in samples/."""

    def test_keno_histories(self):
        for game, name, key, newest in (("fast_keno", "fast-keno-history", "closed_at", 10704),
                                        ("quick_keno", "keno-history", "closed_at", 13578),
                                        ("keno", "new-keno-history", "drawn_at", 6578)):
            with self.subTest(game):
                rounds = games.keno_history(game, sample(f"session/{name}"), key)
                self.assertEqual([r.round_id for r in rounds], list(range(newest, newest - 20, -1)))
                self.assertTrue(all(r.game == game and r.closed_at and len(set(r.result["drawn"])) == 20 for r in rounds))

    def test_keno_side_results_match_the_site(self):
        rounds = {r.round_id: r.result for r in games.keno_history("keno", sample("session/new-keno-history"), "drawn_at")}
        self.assertEqual(rounds[6569]["side_result"], ["tails"])  # what the site reported for these two
        self.assertEqual(rounds[6574]["side_result"], ["evens", "heads"])
        self.assertEqual(rounds[6574]["side_result_from"], "derived")

    def test_keno_ten_ten_split_wins_nothing(self):
        self.assertEqual(games.keno_sides(list(range(31, 51))), [])

    def test_keno_state(self):
        betting = sample("session/new-keno-state")
        self.assertIsNone(games.keno_state(betting))
        drawn = list(range(1, 21))
        drawing = {"round": {"round_id": 7, "status": "drawing", "drawn": drawn, "side_result": ["heads"]}}
        self.assertEqual(games.keno_state(drawing).result,
                         {"drawn": drawn, "side_result": ["heads"], "side_result_from": "server"})
        del drawing["round"]["side_result"]
        self.assertEqual(games.keno_state(drawing).result["side_result_from"], "derived")

    def test_head_tail(self):
        data = sample("session/head-tail-state")
        rnd = games.head_tail_state(data)
        self.assertEqual((rnd.round_id, rnd.result),
                         (4960, {"coins": ["HEAD", "TAIL", "TAIL", "HEAD", "HEAD", "TAIL"], "heads": 3}))
        data["round"]["status"] = "closed"
        self.assertIsNone(games.head_tail_state(data))

    def test_aviator_history_is_oldest_first(self):
        data = sample("session/aviator-state")  # round 2107 is flying
        crashes = {r.round_id: r.result["crash_point"] for r in games.aviator_state_history(data)}
        self.assertEqual(crashes, dict(zip(range(2097, 2107), [2.36, 2.09, 1.08, 2.32, 2.75, 1.19, 3.36, 1.06, 1.06, 1.05])))
        data["round"]["status"] = "crashed"
        self.assertEqual(games.aviator_state_history(data), [])

    def test_aviator_push(self):
        rnd = games.aviator_ws(sample("public/ws-aviator_round.observed"))
        self.assertEqual((rnd.round_id, rnd.result), (1999, {"crash_point": 24.74}))
        self.assertIsNone(games.aviator_ws({"type": "aviator_round", "round_id": 5, "status": "flying", "current_multiplier": 2}))
        self.assertIsNone(games.aviator_ws({"type": "aviator_round", "round_id": 5, "status": "crashed"}))
        self.assertIsNone(games.aviator_ws(["not", "a", "message"]))

    def test_broken_answers_are_skipped(self):
        for history in (None, [], [{"round_id": 1, "drawn": list(range(1, 20))}], [{"round_id": 1, "drawn": list(range(62, 82))}],
                        [{"round_id": "1", "drawn": list(range(1, 21))}]):
            self.assertEqual(games.keno_history("fast_keno", {"history": history}, "closed_at"), [])
        for parse in (games.keno_state, games.head_tail_state):
            self.assertIsNone(parse({}))
            self.assertIsNone(parse({"round": None}))

    def test_describe_every_game(self):
        for rnd in (games.keno_history("keno", sample("session/new-keno-history"), "drawn_at")[0],
                    games.head_tail_state(sample("session/head-tail-state")),
                    Round("aviator", 3, {"crash_point": 1.5}), Round("fast_keno", 3, {"drawn": [2, 1]})):
            self.assertIn(f"#{rnd.round_id}", games.describe(rnd))


class SocketTests(unittest.TestCase):
    def setUp(self):
        ours, self.peer = socket.socketpair()
        for sock in (ours, self.peer):
            sock.settimeout(5)
            self.addCleanup(sock.close)
        self.ws = WebSocket(ours)

    def test_joins_fragments_and_answers_a_ping(self):
        self.peer.sendall(frame(b"ab", 1, fin=False) + frame(b"hi", 9) + frame(b"cd", 0))
        self.assertEqual(self.ws.recv(), "abcd")
        pong = self.peer.recv(64)
        self.assertEqual(pong[:2], bytes([0x8A, 0x82]))  # final pong, masked, 2 bytes
        self.assertEqual(bytes(b ^ pong[2 + i % 4] for i, b in enumerate(pong[6:])), b"hi")

    def test_long_message(self):
        text = "x" * 70_000
        sender = threading.Thread(target=self.peer.sendall, args=(frame(text.encode()),))
        sender.start()
        self.assertEqual(self.ws.recv(), text)
        sender.join()

    def test_close_and_drop_raise(self):
        self.peer.sendall(frame(struct.pack("!H", 1000), 8))
        with self.assertRaises(WSClosed):
            self.ws.recv()
        self.peer.close()
        with self.assertRaises((WSClosed, OSError)):
            self.ws.recv()

    def test_interrupt_wakes_a_waiting_reader(self):
        failure = []

        def wait_for_message():
            try:
                self.ws.recv()
            except Exception as exc:
                failure.append(exc)

        reader = threading.Thread(target=wait_for_message)
        reader.start()
        self.ws.interrupt()
        reader.join(3)
        self.assertFalse(reader.is_alive())
        self.assertEqual(len(failure), 1)


class SiteTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeSite()
        self.addCleanup(self.server.stop)

    def site(self, **kwargs) -> Site:
        return Site(self.server.base, **(kwargs or {"phone": PHONE, "password": PASSWORD}))

    def test_logs_in_once_and_again_when_the_session_ends(self):
        site = self.site()
        self.assertEqual(site.get_json("/tg/api/state"), self.server.answers["/tg/api/state"])
        site.get_json("/tg/api/aviator/state")
        self.assertEqual(self.server.logins, 1)
        self.server.session = "somebody-else"
        site.get_json("/tg/api/state")
        self.assertEqual(self.server.logins, 2)

    def test_parallel_reads_share_one_login(self):
        site, barrier, answers = self.site(), threading.Barrier(6), []

        def read():
            barrier.wait()
            answers.append(site.get_json("/tg/api/state"))

        threads = [threading.Thread(target=read) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual((len(answers), self.server.logins), (6, 1))

    def test_refusals(self):
        with self.assertRaisesRegex(AuthError, "web login refused: HTTP 401"):
            self.site(phone=PHONE, password="wrong").get_json("/tg/api/state")
        with self.assertRaisesRegex(AuthError, "no session settings"):
            self.site(phone="").get_json("/tg/api/state")
        with self.assertRaisesRegex(AuthError, "BEHULU_COOKIE"):
            self.site(cookie="session=old").get_json("/tg/api/state")

    def test_cookie_instead_of_a_login(self):
        self.server.session = "from-the-browser"
        self.assertIn("round", self.site(cookie="session=from-the-browser").get_json("/tg/api/state"))
        self.assertEqual(self.server.logins, 0)

    def test_bad_answers(self):
        site = self.site()
        with self.assertRaisesRegex(SiteError, "HTTP 404"):
            site.get_json("/tg/api/nothing-here")
        self.server.answers["/tg/api/state"] = b"<html>maintenance</html>"
        with self.assertRaisesRegex(SiteError, "not JSON"):
            site.get_json("/tg/api/state")

    def test_socket_handshake_refused(self):
        with self.assertRaisesRegex(WSClosed, "refused"):
            WebSocket.connect(self.server.base.replace("http", "ws") + "/not-a-socket")


class DatabaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not TEST_DB:
            raise unittest.SkipTest("set TEST_DATABASE_URL to a Postgres on this computer")
        if conninfo.conninfo_to_dict(TEST_DB).get("host") not in ("localhost", "127.0.0.1", "::1"):
            raise unittest.SkipTest("TEST_DATABASE_URL is not on this computer, so these tests will not touch it")
        cls.schema = f"recorder_test_{uuid.uuid4().hex[:8]}"
        with psycopg.connect(TEST_DB, autocommit=True) as conn:
            conn.execute(f"CREATE SCHEMA {cls.schema}")
        cls.dsn = conninfo.make_conninfo(TEST_DB, options=f"-c search_path={cls.schema}")

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(TEST_DB, autocommit=True) as conn:
            conn.execute(f"DROP SCHEMA {cls.schema} CASCADE")

    def rows(self, site: str, game: str) -> dict:
        with psycopg.connect(self.dsn) as conn:
            return {rid: (result, closed, source) for rid, result, closed, source in conn.execute(
                "SELECT round_id, result, closed_at, source FROM virtual_rounds WHERE site = %s AND game = %s", (site, game))}


class StoreTests(DatabaseCase):
    def setUp(self):
        self.name = self.id().rpartition(".")[2]  # a site name of its own keeps each test's rows apart
        self.store = Store(self.dsn, self.name)
        self.addCleanup(self.store.close)

    def test_saves_a_round_once(self):
        rnd = Round("aviator", 9, {"crash_point": 1.0}, None, "ws")
        self.assertEqual([self.store.add(rnd), self.store.add(rnd)], [NEW, None])
        self.assertEqual(self.rows(self.name, "aviator"), {9: ({"crash_point": 1.0}, None, "ws")})

    def test_the_sites_side_result_replaces_a_derived_one(self):
        drawn = list(range(1, 21))
        derived = Round("keno", 5, {"drawn": drawn, "side_result": ["heads"], "side_result_from": "derived"},
                        "2026-12-25T19:19:26.150000+00:00", "history")
        server = Round("keno", 5, {"drawn": drawn, "side_result": ["heads"], "side_result_from": "server"}, None, "state")
        self.assertEqual([self.store.add(r) for r in (derived, server, derived)], [NEW, UPDATED, None])
        result, closed, _ = self.rows(self.name, "keno")[5]
        self.assertEqual(result["side_result_from"], "server")
        self.assertEqual(closed, datetime(2026, 12, 25, 19, 19, 26, 150000, tzinfo=timezone.utc))

    def test_fills_in_the_time_later(self):
        coins = {"drawn": list(range(1, 21))}
        self.assertEqual(self.store.add(Round("keno", 6, coins, None, "state")), NEW)
        self.assertEqual(self.store.add(Round("keno", 6, coins, "2026-12-25T19:00:00+00:00", "history")), UPDATED)

    def test_a_conflict_keeps_the_first_value(self):
        self.store.add(Round("aviator", 8, {"crash_point": 2.0}, None, "ws"))
        self.assertIsNone(self.store.add(Round("aviator", 8, {"crash_point": 3.0}, None, "state-history")))
        self.assertEqual(self.rows(self.name, "aviator")[8][0], {"crash_point": 2.0})

    def test_sites_are_kept_apart(self):
        other = Store(self.dsn, self.name + "-other")
        self.addCleanup(other.close)
        rnd = Round("aviator", 1, {"crash_point": 1.2}, None, "ws")
        self.assertEqual([self.store.add(rnd), other.add(rnd)], [NEW, NEW])

    def test_stats_count_missing_rounds(self):
        for rid in (1, 2, 5):
            self.store.add(Round("aviator", rid, {"crash_point": 1.2}, None, "ws"))
        [(game, count, first, last, missing, _)] = self.store.stats()
        self.assertEqual((game, count, first, last, missing), ("aviator", 3, 1, 5, 2))

    def test_parallel_saves_store_each_round_once(self):
        statuses = []

        def save():
            for rid in range(40):
                statuses.append(self.store.add(Round("aviator", rid, {"crash_point": 1.5}, None, "ws")))

        threads = [threading.Thread(target=save) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual((statuses.count(NEW), len(statuses)), (40, 160))

    def test_reconnects_after_the_database_drops_the_connection(self):
        with psycopg.connect(self.dsn, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (self.store._conn.info.backend_pid,))
        self.assertEqual(self.store.add(Round("aviator", 3, {"crash_point": 1.1}, None, "ws")), NEW)

    def test_a_closed_store_stays_closed(self):
        self.store.close()
        with self.assertRaises(psycopg.InterfaceError):
            self.store.add(Round("aviator", 3, {"crash_point": 1.1}, None, "ws"))

    def test_jsonl_gets_new_rounds_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(self.dsn, self.name, Path(tmp) / "rounds")
            for _ in range(2):
                store.add(Round("aviator", 4, {"crash_point": 1.3}, None, "ws"))
            store.close()
            [day] = (Path(tmp) / "rounds").iterdir()
            [line] = day.read_text(encoding="utf-8").splitlines()
        self.assertEqual({k: v for k, v in json.loads(line).items() if k != "recorded_at"},
                         {"site": self.name, "game": "aviator", "round_id": 4, "result": {"crash_point": 1.3},
                          "closed_at": None, "source": "ws"})


def run_main(*args: str, **settings: str) -> tuple[int, str, str]:
    """Run the command line with these settings in a .env file and nothing else from this computer's environment."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("BEHULU_", "RECORDER_")) and k != "DATABASE_URL"}
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, kept, clear=True), \
            redirect_stdout(out), redirect_stderr(err):
        env = Path(tmp) / "test.env"
        env.write_text("# test settings\n" + "".join(f'{k}="{v}"\n' for k, v in settings.items()), encoding="utf-8")
        code = main(["--env", str(env), *args])
    return code, out.getvalue(), err.getvalue()


class CommandLineTests(unittest.TestCase):
    def test_wrong_settings(self):
        self.assertEqual(run_main("--games", "aviator,ludo", DATABASE_URL="postgresql://x@127.0.0.1/x")[0], 2)
        code, _, err = run_main()
        self.assertEqual((code, "DATABASE_URL" in err), (2, True))

    def test_a_broken_url_never_shows_the_password(self):
        code, out, err = run_main(DATABASE_URL="postgres:hunter2-secret@localhost")
        self.assertEqual(code, 1)
        self.assertIn("DATABASE_URL", err)
        self.assertNotIn("hunter2-secret", out + err)

    def test_database_not_running(self):
        code, _, err = run_main(DATABASE_URL="postgresql://nobody@127.0.0.1:1/none")
        self.assertEqual(code, 1)
        self.assertIn("Can't use the database", err)


class LogFileTests(unittest.TestCase):
    def test_startup_problems_reach_the_log_file_without_a_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "logs" / "recorder.log"
            with mock.patch.object(sys, "stderr", None):
                code = main(["--env", str(Path(tmp) / "none.env"), "--log", str(path),
                             "--database-url", "postgresql://nobody@127.0.0.1:1/none"])
            self.assertEqual(code, 1)
            self.assertIn("Can't use the database", path.read_text(encoding="utf-8"))


class EndToEndTests(DatabaseCase):
    """The real command against the fake site and a real Postgres."""

    def setUp(self):
        self.server = FakeSite()
        self.addCleanup(self.server.stop)
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS virtual_rounds")

    def run_recorder(self, *args: str, **settings: str):
        return run_main(*args, BEHULU_BASE=self.server.base, DATABASE_URL=self.dsn, **settings)

    def saved(self) -> dict:
        with psycopg.connect(self.dsn) as conn:
            return dict(conn.execute("SELECT game, count(*) FROM virtual_rounds GROUP BY game").fetchall())

    def test_once_backfills_and_repeats_without_duplicates(self):
        everything = {"fast_keno": 20, "quick_keno": 20, "keno": 21, "head_tail": 1, "aviator": 10}
        for _ in range(2):
            self.assertEqual(self.run_recorder("--once", **LOGIN)[0], 0)
            self.assertEqual(self.saved(), everything)
        self.assertEqual(self.rows("127.0.0.1", "keno")[6579][0]["side_result_from"], "server")

    def test_stats_are_in_utc(self):
        self.run_recorder("--once", "--games", "head_tail", **LOGIN)
        code, out, _ = self.run_recorder("--stats")
        [line] = [row for row in out.splitlines() if row.startswith("head_tail")]
        saved = datetime.strptime(line[-19:], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        self.assertEqual(code, 0)
        self.assertLess(abs(datetime.now(timezone.utc) - saved), timedelta(minutes=5))

    def test_live_run_with_every_game(self):
        self.server.pushes = [[{"type": "aviator_round", "round_id": 2107, "status": "crashed", "crash_point": 2.02}]]
        self.assertEqual(self.run_recorder("--for", "1.5", **LOGIN)[0], 0)
        self.assertEqual(self.saved(), {"fast_keno": 20, "quick_keno": 20, "keno": 21, "head_tail": 1, "aviator": 11})
        self.assertEqual(self.server.logins, 1)

    def test_aviator_without_a_login_survives_a_dropped_socket(self):
        self.server.pushes = [
            [{"type": "aviator_round", "round_id": 1, "status": "flying", "current_multiplier": 1.4},
             {"type": "aviator_round", "round_id": 1, "status": "crashed", "crash_point": 1.41}],
            [{"type": "aviator_round", "round_id": 2, "status": "crashed", "crash_point": 7.5}],
        ]
        with mock.patch.object(Recorder, "SOCKET_RETRY", 0.05):
            self.assertEqual(self.run_recorder("--for", "2")[0], 0)
        self.assertEqual({rid: row[0]["crash_point"] for rid, row in self.rows("127.0.0.1", "aviator").items()}, {1: 1.41, 2: 7.5})
        self.assertEqual((self.server.sockets, self.server.logins), (2, 0))

    def test_a_refused_login_is_sent_only_once(self):
        with mock.patch.object(Site, "_send", autospec=True, side_effect=Site._send) as send:
            self.run_recorder("--for", "2", BEHULU_PHONE=PHONE, BEHULU_PASSWORD="wrong")
        self.assertEqual(sum(call.args[1] == "POST" for call in send.call_args_list), 1)

    def test_once_without_a_working_login(self):
        self.assertEqual(self.run_recorder("--once")[0], 1)
        self.assertEqual(self.run_recorder("--once", BEHULU_PHONE=PHONE, BEHULU_PASSWORD="wrong")[0], 1)
        self.assertEqual(self.saved(), {})


if __name__ == "__main__":
    unittest.main()
