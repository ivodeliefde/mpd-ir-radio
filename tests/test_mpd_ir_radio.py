"""Offline tests. A fake mpc script stands in for MPD, so no server is needed."""
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import unittest.mock

from datetime import datetime

from mpd_ir_radio import cli, daemon, events, health, remote, schedule, stations
from mpd_ir_radio.core import MpcError, Player, PlayerState

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE_MPC = os.path.join(HERE, "fake_mpc.py")

STATIONS = [
    {"name": "One", "url": "http://one/stream", "color": "#111111"},
    {"name": "Two", "url": "http://two/stream", "color": "#222222"},
    {"name": "Three", "url": "http://three/stream", "color": "#333333"},
]


class FakeMpcTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.state_file = os.path.join(self.dir, "state.json")
        self.write_state(state="stopped", file="", title="")
        self.mpc = os.path.join(self.dir, "mpc")
        with open(self.mpc, "w") as f:
            f.write(f"#!/bin/sh\nexec {sys.executable} {FAKE_MPC} {self.state_file} \"$@\"\n")
        os.chmod(self.mpc, os.stat(self.mpc).st_mode | stat.S_IEXEC)
        self.player = Player(STATIONS, mpc=self.mpc)

    def write_state(self, **fields):
        with open(self.state_file, "w") as f:
            json.dump(fields, f)

    def read_state(self):
        with open(self.state_file) as f:
            return json.load(f)


class PlayerTests(FakeMpcTestCase):
    def test_next_from_stopped_starts_first_station(self):
        self.player.next()
        self.assertEqual(self.player.status().url, "http://one/stream")
        self.assertEqual(self.player.status().state, "playing")

    def test_next_moves_through_list_and_wraps(self):
        self.player.next()
        self.player.next()
        self.assertEqual(self.player.status().url, "http://two/stream")
        self.player.next()
        self.player.next()
        self.assertEqual(self.player.status().url, "http://one/stream")

    def test_prev_wraps_to_last(self):
        self.player.prev()
        self.assertEqual(self.player.status().url, "http://three/stream")

    def test_next_while_paused_resumes_instead_of_changing_station(self):
        self.player.play_station(1)
        self.player.pause()
        self.assertEqual(self.player.status().state, "paused")
        self.player.next()
        status = self.player.status()
        self.assertEqual((status.state, status.url), ("playing", "http://two/stream"))

    def test_pause_then_toggle_resumes(self):
        self.player.play_station(0)
        self.player.toggle()
        self.assertEqual(self.player.status().state, "paused")
        self.player.toggle()
        self.assertEqual(self.player.status().state, "playing")

    def test_toggle_from_stopped_starts_first_station(self):
        self.player.toggle()
        self.assertEqual(self.player.status().url, "http://one/stream")

    def test_stop_clears_queue(self):
        self.player.play_station(0)
        self.player.stop()
        status = self.player.status()
        self.assertEqual((status.state, status.url), ("stopped", None))

    def test_foreign_url_is_not_a_station(self):
        self.write_state(state="playing", file="http://cast/x.flac", title="Cast track")
        status = self.player.status()
        self.assertEqual(status, PlayerState("playing", "http://cast/x.flac", "Cast track"))
        self.assertIsNone(self.player.station_index(status.url))


class EventTests(unittest.TestCase):
    def test_initial_station_snapshot(self):
        cur = PlayerState("playing", "http://two/stream", "Song")
        got = events.diff_events(None, cur, STATIONS)
        self.assertEqual(got, [
            {"event": "station", "index": 1, "name": "Two", "url": "http://two/stream"},
            {"event": "playing"},
        ])

    def test_cast_and_pause(self):
        prev = PlayerState("playing", "http://two/stream", "Song")
        cur = PlayerState("paused", "http://cast/x", "Cast")
        got = events.diff_events(prev, cur, STATIONS)
        self.assertEqual(got, [
            {"event": "cast", "url": "http://cast/x", "title": "Cast"},
            {"event": "paused"},
        ])

    def test_title_change_on_same_url_only(self):
        prev = PlayerState("playing", "http://two/stream", "Song A")
        cur = PlayerState("playing", "http://two/stream", "Song B")
        self.assertEqual(events.diff_events(prev, cur, STATIONS),
                         [{"event": "title", "url": "http://two/stream", "title": "Song B"}])

    def test_no_title_event_when_station_changes(self):
        prev = PlayerState("playing", "http://one/stream", "Old")
        cur = PlayerState("playing", "http://two/stream", "New")
        self.assertEqual([e["event"] for e in events.diff_events(prev, cur, STATIONS)], ["station"])


class StationTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "stations.toml")

    def test_round_trip_keeps_stations_and_timing(self):
        timing = {"idle_timeout_min": 45, "idle_level": 0.5}
        stations.save(self.path, STATIONS, timing)
        loaded, loaded_timing = stations.load(self.path)
        self.assertEqual(loaded, STATIONS)
        self.assertEqual(loaded_timing, timing)

    def test_missing_file_is_empty_list(self):
        loaded, timing = stations.load(self.path)
        self.assertEqual(loaded, [])
        self.assertEqual(timing["idle_timeout_min"], 30)

    def test_overwrite_makes_backup(self):
        stations.save(self.path, STATIONS, stations.DEFAULT_TIMING)
        stations.save(self.path, STATIONS[:1], stations.DEFAULT_TIMING)
        backups = [f for f in os.listdir(self.dir) if ".bak-" in f]
        self.assertEqual(len(backups), 1)

    def test_validation_rejects_bad_entries(self):
        bad = [
            [{"name": "", "url": "http://x", "color": "#000000"}],
            [{"name": "X", "url": "ftp://x", "color": "#000000"}],
            [{"name": "X", "url": "http://x", "color": "red"}],
            [STATIONS[0], {"name": "one", "url": "http://y", "color": "#000000"}],
        ]
        for case in bad:
            with self.assertRaises(stations.StationError):
                stations.validate(case)

    def test_find_by_number_and_name(self):
        self.assertEqual(stations.find(STATIONS, "2"), 1)
        self.assertEqual(stations.find(STATIONS, "three"), 2)
        with self.assertRaises(stations.StationError):
            stations.find(STATIONS, "9")


class RemoteTests(unittest.TestCase):
    def test_load_maps_scancodes_to_commands(self):
        path = os.path.join(tempfile.mkdtemp(), "remote.toml")
        with open(path, "w") as f:
            f.write('device_name = "gpio_ir_recv"\n[buttons]\n"0x6D" = "next"\n"0x70" = "pause"\n')
        device_path, device_name, mapping = remote.load(path)
        self.assertIsNone(device_path)
        self.assertEqual(device_name, "gpio_ir_recv")
        self.assertEqual(mapping, {0x6D: "next", 0x70: "pause"})

    def test_unknown_command_is_rejected(self):
        path = os.path.join(tempfile.mkdtemp(), "remote.toml")
        with open(path, "w") as f:
            f.write('device_name = "x"\n[buttons]\n"0x6D" = "launch-rockets"\n')
        with self.assertRaises(ValueError):
            remote.load(path)


class CliTests(FakeMpcTestCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--stations", self.stations_path, "--mpc", self.mpc, *argv])
        return code, out.getvalue()

    def setUp(self):
        super().setUp()
        self.stations_path = os.path.join(self.dir, "stations.toml")
        stations.save(self.stations_path, STATIONS, stations.DEFAULT_TIMING)

    def test_add_at_position_then_move_then_remove(self):
        self.assertEqual(self.run_cli("add", "Four", "http://four/x", "#444444", "--at", "1")[0], 0)
        self.assertEqual(self.run_cli("move", "4", "2")[0], 0)
        self.assertEqual(self.run_cli("remove", "One")[0], 0)
        names = [s["name"] for s in stations.load(self.stations_path)[0]]
        self.assertEqual(names, ["Four", "Three", "Two"])

    def test_play_by_name_and_status(self):
        self.run_cli("play", "Two")
        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("playing: Two", out)

    def test_errors_return_nonzero_without_traceback(self):
        code, _ = self.run_cli("remove", "nope")
        self.assertEqual(code, 1)


class FixTests(FakeMpcTestCase):
    def test_empty_station_list_raises_clear_error(self):
        empty = Player([], mpc=self.mpc)
        with self.assertRaises(MpcError):
            empty.next()
        with self.assertRaises(MpcError):
            empty.play_station(0)

    def test_play_after_stop_resumes_same_station(self):
        self.player.play_station(1)
        self.player.stop()
        self.player.play()
        self.assertEqual(self.player.status().url, "http://two/stream")

    def test_play_after_stop_resumes_station_not_first(self):
        self.player.play_station(2)
        self.player.stop()
        fresh = Player(STATIONS, mpc=self.mpc)  # a new CLI call has no memory of the last station
        fresh.play()
        self.assertEqual(fresh.status().url, "http://three/stream")

    def test_title_starting_with_bracket_does_not_change_state(self):
        self.write_state(state="playing", file="http://two/stream", title="[Live] Song")
        self.assertEqual(self.player.status().state, "playing")

    def test_idle_step_stops_after_timeout(self):
        self.write_state(state="paused", file="http://two/stream", title="")
        paused_since = daemon.idle_step(self.player, None, 60, 0)
        self.assertEqual(paused_since, 0)
        self.assertIsNone(daemon.idle_step(self.player, paused_since, 60, 61))
        self.assertEqual(self.player.status().state, "stopped")

    def test_bad_config_reload_keeps_previous_settings(self):
        path = os.path.join(self.dir, "broken.toml")
        with open(path, "w") as f:
            f.write("stations = [\n")
        self.player.stations = STATIONS
        timing = daemon._reload(self.player, path, {"idle_timeout_min": 5, "idle_level": 0.2})
        self.assertEqual(timing, {"idle_timeout_min": 5, "idle_level": 0.2})
        self.assertEqual(self.player.stations, STATIONS)

    def test_load_rejects_bad_colour_on_read(self):
        path = os.path.join(self.dir, "bad.toml")
        with open(path, "w") as f:
            f.write('[[stations]]\nname = "X"\nurl = "http://x"\ncolor = "red"\n')
        with self.assertRaises(stations.StationError):
            stations.load(path)


class RemoteDispatchTests(unittest.TestCase):
    class Stub:
        def __init__(self, fail=False):
            self.calls = []
            self.fail = fail

        def next(self):
            self.calls.append("next")
            if self.fail:
                raise RuntimeError("boom")

    def test_mapped_button_calls_command(self):
        stub = self.Stub()
        self.assertTrue(remote.dispatch(stub, {0x6D: "next"}, 0x6D))
        self.assertEqual(stub.calls, ["next"])

    def test_unmapped_button_is_ignored(self):
        stub = self.Stub()
        self.assertFalse(remote.dispatch(stub, {0x6D: "next"}, 0x70))
        self.assertEqual(stub.calls, [])

    def test_command_error_is_logged_not_raised(self):
        stub = self.Stub(fail=True)
        self.assertTrue(remote.dispatch(stub, {0x6D: "next"}, 0x6D))
        self.assertEqual(stub.calls, ["next"])


class LockAndCliTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_lock_file_is_openable_by_every_user(self):
        from mpd_ir_radio.lock import exclusive
        path = os.path.join(self.dir, "lock")
        with exclusive(path):
            pass
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o666)

    def test_search_failure_is_one_line_error(self):
        import urllib.error
        path = os.path.join(self.dir, "stations.toml")
        stations.save(path, STATIONS, stations.DEFAULT_TIMING)
        err = io.StringIO()
        with unittest.mock.patch.object(cli, "search", side_effect=urllib.error.URLError("offline")), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["--stations", path, "search", "jazz"])
        self.assertEqual(code, 1)
        self.assertIn("search failed", err.getvalue())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores file permissions")
    def test_permission_error_asks_for_sudo(self):
        locked_dir = os.path.join(self.dir, "ro")
        os.makedirs(locked_dir)
        path = os.path.join(locked_dir, "stations.toml")
        stations.save(path, STATIONS, stations.DEFAULT_TIMING)
        os.chmod(locked_dir, 0o555)
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["--stations", path, "add", "New", "http://n/x"])
        finally:
            os.chmod(locked_dir, 0o755)
        self.assertEqual(code, 1)
        self.assertIn("run with sudo", err.getvalue())
        self.assertIn("stations.toml;", err.getvalue())  # the file itself, not a backup


class CronTests(unittest.TestCase):
    def test_daily_shorthand(self):
        cron = schedule.Cron("07:30")
        self.assertTrue(cron.matches(datetime(2026, 12, 14, 7, 30)))
        self.assertFalse(cron.matches(datetime(2026, 12, 14, 7, 31)))

    def test_weekday_names_ranges_steps_and_lists(self):
        cron = schedule.Cron("*/15 6-8 * * mon-fri")
        self.assertTrue(cron.matches(datetime(2026, 12, 14, 6, 45)))    # Monday
        self.assertFalse(cron.matches(datetime(2026, 12, 14, 6, 50)))
        self.assertFalse(cron.matches(datetime(2026, 12, 19, 7, 0)))    # Saturday
        self.assertTrue(schedule.Cron("0 9 * * sat,sun").matches(datetime(2026, 12, 20, 9, 0)))
        self.assertTrue(schedule.Cron("0 9 * * fri-sun").matches(datetime(2026, 12, 20, 9, 0)))
        self.assertTrue(schedule.Cron("0 9 * * 7").matches(datetime(2026, 12, 20, 9, 0)))

    def test_day_and_weekday_both_set_means_either(self):
        cron = schedule.Cron("0 12 1 * mon")
        self.assertTrue(cron.matches(datetime(2026, 12, 1, 12, 0)))     # 1st, a Tuesday
        self.assertTrue(cron.matches(datetime(2026, 12, 14, 12, 0)))    # a Monday
        self.assertFalse(cron.matches(datetime(2026, 12, 15, 12, 0)))

    def test_bad_expressions_are_rejected(self):
        for expr in ["61 7 * * *", "25:00", "* * *", "0 7 * * xyz", "0 7 * * */0", "0 9-7 * * *", ""]:
            with self.subTest(expr=expr), self.assertRaises(schedule.ScheduleError):
                schedule.Cron(expr)

    def test_next_after(self):
        cron = schedule.Cron("0 7 * * mon-fri")
        self.assertEqual(cron.next_after(datetime(2026, 12, 18, 7, 0)), datetime(2026, 12, 21, 7, 0))
        self.assertIsNone(schedule.Cron("0 7 31 2 *").next_after(datetime(2026, 12, 14)))


class ScheduleRunTests(FakeMpcTestCase):
    def setUp(self):
        super().setUp()
        self.log = []

    def step(self, entries, moment, last=None):
        return schedule.schedule_step(self.player, entries, moment, last, self.log.append)

    def test_fires_once_per_minute(self):
        entries = [{"id": 1, "cron": "07:00", "action": "play", "station": "Two"}]
        last = self.step(entries, datetime(2026, 12, 14, 7, 0, 1))
        self.assertEqual(self.player.status().url, "http://two/stream")
        self.player.stop()
        self.step(entries, datetime(2026, 12, 14, 7, 0, 30), last)
        self.assertEqual(self.player.status().state, "stopped")

    def test_station_already_playing_is_left_alone(self):
        self.player.play_station(1)
        with unittest.mock.patch.object(self.player, "play_station") as play_station:
            self.step([{"id": 1, "cron": "07:00", "action": "play", "station": "two"}],
                      datetime(2026, 12, 14, 7, 0))
        play_station.assert_not_called()

    def test_removed_station_falls_back_to_resume(self):
        self.player.play_station(2)
        self.player.stop()
        self.step([{"id": 1, "cron": "07:00", "action": "play", "station": "Gone"}],
                  datetime(2026, 12, 14, 7, 0))
        self.assertEqual(self.player.status().url, "http://three/stream")
        self.assertTrue(any("not in the list" in line for line in self.log))

    def test_stop_action(self):
        self.player.play_station(0)
        self.step([{"id": 3, "cron": "0 23 * * *", "action": "stop"}], datetime(2026, 12, 14, 23, 0))
        self.assertEqual(self.player.status().state, "stopped")

    def test_sleep_timer_stops_when_due_and_clears(self):
        path = os.path.join(self.dir, "sleep-until")
        schedule.set_sleep(path, datetime(2026, 12, 14, 23, 30))
        self.player.play_station(0)
        schedule.sleep_step(self.player, path, datetime(2026, 12, 14, 23, 29), self.log.append)
        self.assertEqual(self.player.status().state, "playing")
        schedule.sleep_step(self.player, path, datetime(2026, 12, 14, 23, 31), self.log.append)
        self.assertEqual(self.player.status().state, "stopped")
        self.assertFalse(os.path.exists(path))

    def test_schedule_file_reloads_on_change_and_keeps_old_on_error(self):
        path = os.path.join(self.dir, "schedule.toml")
        sched = schedule.ScheduleFile(path, self.log.append)
        schedule.save(path, [{"id": 1, "cron": "07:00", "action": "play"}])
        sched.refresh()
        self.assertEqual(len(sched.entries), 1)
        with open(path, "w") as f:
            f.write('[[schedules]]\nid = 1\ncron = "99:00"\naction = "play"\n')
        os.utime(path, ns=(1, 1))
        sched.refresh()
        self.assertEqual(sched.entries[0]["cron"], "07:00")


class ScheduleCliTests(CliTests):
    def run_cli(self, *argv):
        return super().run_cli("--schedule", os.path.join(self.dir, "schedule.toml"), *argv)

    def test_add_replace_list_remove(self):
        self.assertEqual(self.run_cli("schedule", "add", "1", "07:00", "play", "2")[0], 0)
        self.run_cli("schedule", "add", "1", "0 7 * * mon-fri", "play", "two")
        self.run_cli("schedule", "add", "3", "23:00", "stop")
        entries = schedule.load(os.path.join(self.dir, "schedule.toml"))
        self.assertEqual(entries[0], {"id": 1, "cron": "0 7 * * mon-fri", "action": "play", "station": "Two"})
        self.assertIn("next:", self.run_cli("schedule", "list")[1])
        self.run_cli("schedule", "remove", "1")
        self.assertEqual([e["id"] for e in schedule.load(os.path.join(self.dir, "schedule.toml"))], [3])

    def test_bad_schedules_are_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_cli("schedule", "add", "1", "07:00", "play", "Nope")[0], 1)
            self.assertEqual(self.run_cli("schedule", "add", "1", "07:00", "stop", "One")[0], 1)
            self.assertEqual(self.run_cli("schedule", "remove", "7")[0], 1)

    def test_sleep_durations(self):
        self.assertEqual(schedule.parse_duration("30"), 30)
        self.assertEqual(schedule.parse_duration("90m"), 90)
        self.assertEqual(schedule.parse_duration("2h"), 120)
        self.assertEqual(schedule.parse_duration("1h30"), 90)
        for bad in ["0", "abc", "", "25h"]:
            with self.subTest(bad=bad), self.assertRaises(schedule.ScheduleError):
                schedule.parse_duration(bad)
        self.run_cli("sleep", "45")
        self.assertIn("in 45 min", self.run_cli("sleep")[1])
        self.run_cli("sleep", "off")
        self.assertIn("no sleep timer", self.run_cli("sleep")[1])


class HealthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/missing":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html" if self.path == "/page" else "audio/mpeg")
                self.end_headers()
                self.wfile.write(b"\xff\xfb" * 100)

            def log_message(self, *args):
                pass

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_probe_results(self):
        self.assertEqual(health.probe(self.base + "/stream")[0], "ok")
        self.assertEqual(health.probe(self.base + "/page")[0], "warn")
        self.assertEqual(health.probe(self.base + "/missing"), ("fail", "HTTP 404"))
        self.assertEqual(health.probe("http://127.0.0.1:1/x", timeout=2)[0], "fail")

    def test_check_command_exit_code(self):
        path = os.path.join(tempfile.mkdtemp(), "stations.toml")
        good = [{"name": "Good", "url": self.base + "/stream", "color": "#111111"}]
        stations.save(path, good, stations.DEFAULT_TIMING)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--stations", path, "check"]), 0)
        stations.save(path, good + [{"name": "Bad", "url": self.base + "/missing", "color": "#111111"}],
                      stations.DEFAULT_TIMING)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--stations", path, "check"]), 1)
        self.assertIn("fail  Bad", out.getvalue())


if __name__ == "__main__":
    unittest.main()
