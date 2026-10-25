import concurrent.futures
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from backend import health, http, process, routes, settings
from util.coordinates import gcj02_to_wgs84, wgs84_to_gcj02
from util.route import parse_route

POINTS = [{"lat": 30.3, "lng": 120.08}, {"lat": 30.301, "lng": 120.08}, {"lat": 30.301, "lng": 120.081}]


class RouteTests(unittest.TestCase):
    def test_default_route_migrated_once_from_original(self):
        import math
        root = Path(__file__).resolve().parent.parent
        original = parse_route((root / "backups/zjg.bd09.original.json").read_text())
        migrated = parse_route((root / "zjg.json").read_text())
        self.assertEqual(len(original), len(migrated))
        for old, current in zip(original, migrated):
            x, y = old["lng"] - 0.0065, old["lat"] - 0.006
            xpi = math.pi * 3000 / 180
            radius = math.hypot(x, y) - 0.00002 * math.sin(y * xpi)
            theta = math.atan2(y, x) - 0.000003 * math.cos(x * xpi)
            self.assertAlmostEqual(current["lng"], radius * math.cos(theta), places=8)
            self.assertAlmostEqual(current["lat"], radius * math.sin(theta), places=8)

    def test_coordinate_roundtrip(self):
        for point in POINTS + [{"lat": 51.5, "lng": -0.1}]:
            actual = gcj02_to_wgs84(wgs84_to_gcj02(point))
            self.assertAlmostEqual(actual["lat"], point["lat"], places=6)
            self.assertAlmostEqual(actual["lng"], point["lng"], places=6)

    def test_legacy_and_standard_routes(self):
        expected = parse_route(json.dumps(POINTS))
        self.assertEqual(parse_route(",".join(json.dumps(p) for p in POINTS)), expected)
        self.assertEqual(parse_route(json.dumps(POINTS + [POINTS[0]])), expected)
        for bad in ([POINTS[0]] * 3, [*POINTS[:2], {"lat": float("nan"), "lng": 120}], []):
            with self.assertRaises(ValueError):
                parse_route(json.dumps(bad))

    def test_route_path_stays_in_root(self):
        for name in ("../zjg.json", "/tmp/zjg.json", "backups/zjg.json", "config.yaml"):
            with self.assertRaises(ValueError):
                routes.route_path(name)

    def test_atomic_save_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(routes, "ROOT", Path(directory)):
            routes.write_route_file("park.json", POINTS, exclusive=True)
            original = (Path(directory) / "park.json").read_bytes()
            with self.assertRaises(ValueError):
                routes.write_route_file("park.json", POINTS[::-1], exclusive=True)
            self.assertEqual(original, (Path(directory) / "park.json").read_bytes())
            self.assertEqual(len(routes.read_route_file("park.json")), 3)


class ConfigTests(unittest.TestCase):
    def test_invalid_numeric_and_jitter(self):
        cfg = settings.load_config()
        self.assertFalse(settings.validate_config(cfg))
        for update in ({"dt": 0}, {"dt": float("nan")}, {"fit_samples": 2.5},
                       {"lap_jitter_s": 10000}, {"pace": "nan"}, {"fit_curve": "false"}):
            self.assertTrue(settings.validate_config({**cfg, **update}), update)

    def test_block_scalar_and_duplicate_keys_save_correctly(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            for content in ('pace: >-\n  4:25\nddi_dir: /cache\n', 'pace: "4:25"\npace: "6:00"\nddi_dir: /cache\n'):
                path.write_text(content)
                with patch.object(settings, "CONFIG_PATH", path):
                    settings.save_config_inplace({"pace": "5:00"})
                    self.assertEqual(settings.load_config()["pace"], "5:00")
                    self.assertEqual(path.read_text().count("pace:"), 1)
                    self.assertIn("ddi_dir: /cache", path.read_text())

    def test_save_preserves_comments_and_unknown_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text('pace: "4:25" # 目标配速\nddi_dir: /cache/images\n')
            with patch.object(settings, "CONFIG_PATH", path), patch.object(settings, "ROOT", directory):
                settings.save_config_inplace({"pace": "5:00"})
                text = path.read_text()
                self.assertIn("# 目标配速", text)
                self.assertIn("ddi_dir: /cache/images", text)
                self.assertEqual(settings.load_config()["pace"], "5:00")


class ProcessTests(unittest.TestCase):
    def test_simultaneous_start_cannot_spawn_twice(self):
        manager = process.RunManager()
        entered, release = threading.Event(), threading.Event()
        def gate(mode):
            entered.set()
            release.wait(2)
            return False, "预检拦截"
        with patch.object(manager, "_gate", gate), patch.object(process.subprocess, "Popen") as spawn:
            with concurrent.futures.ThreadPoolExecutor() as pool:
                first = pool.submit(manager.start)
                self.assertTrue(entered.wait(1))
                self.assertFalse(manager.start()[0])
                release.set()
                self.assertFalse(first.result()[0])
            spawn.assert_not_called()
            self.assertFalse(manager.state()["starting"])

    def test_shutdown_serializes_with_stop(self):
        from unittest.mock import Mock
        manager = process.RunManager()
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        manager.proc = Mock()
        manager.proc.poll.side_effect = lambda: 0 if done.is_set() else None
        def stop_process(proc):
            entered.set()
            release.wait(1)
            done.set()
            return True
        with patch.object(manager, "_stop_process", side_effect=stop_process) as stop:
            with concurrent.futures.ThreadPoolExecutor() as pool:
                stopping = pool.submit(manager.stop)
                self.assertTrue(entered.wait(1))
                shutdown = pool.submit(manager.shutdown)
                release.set()
                stopping.result()
                shutdown.result()
            self.assertEqual(stop.call_count, 1)
            self.assertFalse(manager.start()[0])

    @unittest.skipIf(process.os.name == "nt", "POSIX 进程组测试")
    def test_forced_stop_targets_owned_process_group(self):
        from unittest.mock import Mock, call
        manager = process.RunManager()
        proc = Mock(pid=54321)
        proc.poll.side_effect = [None, None, -15]
        proc.wait.side_effect = [process.subprocess.TimeoutExpired("main", 25), -15]
        manager.proc = proc
        with patch.object(process.os, "killpg") as kill_group:
            self.assertTrue(manager.stop()[0])
        self.assertEqual(kill_group.call_args_list,
                         [call(54321, process.signal.SIGTERM), call(54321, process.signal.SIGKILL)])
        proc.send_signal.assert_called_once_with(process.signal.SIGINT)

    def test_forced_stop_does_not_claim_location_cleared(self):
        from unittest.mock import Mock
        manager = process.RunManager()
        proc = Mock()
        proc.poll.side_effect = [None, None, -15]
        proc.wait.side_effect = [process.subprocess.TimeoutExpired("main", 25), -15]
        manager.proc = proc
        ok, message = manager.stop()
        self.assertTrue(ok)
        self.assertIn("可能未清除", message)
        proc.terminate.assert_called_once()


class HealthTests(unittest.TestCase):
    def test_timeout_does_not_wait_for_worker_shutdown(self):
        release = threading.Event()
        started = time.monotonic()
        try:
            ok, error = health._call_with_timeout(lambda: release.wait(2), timeout=0.02)
            self.assertFalse(ok)
            self.assertIsInstance(error, TimeoutError)
            self.assertLess(time.monotonic() - started, 0.5)
        finally:
            release.set()

    def test_dependency_versions_match_required_pins(self):
        self.assertEqual(health.check_deps()["status"], "pass")


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.QuietThreadingHTTPServer(("127.0.0.1", 0), http.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(2)

    def request(self, method, path, body=None, headers=None):
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        client.request(method, path, body, headers or {})
        response = client.getresponse()
        status, data = response.status, response.read()
        client.close()
        return status, json.loads(data)

    def test_bad_json_and_nonobject_have_json_error(self):
        for body in ("{bad", "[]", "null", '{"dt": NaN}'):
            status, data = self.request("PUT", "/api/config", body, {"Content-Type": "application/json"})
            self.assertEqual(status, 400)
            self.assertFalse(data["ok"])

    def test_request_size_and_origin(self):
        status, _ = self.request("POST", "/api/run/start", "", {"Content-Length": "9000000"})
        self.assertEqual(status, 400)
        status, _ = self.request("POST", "/api/run/start", "{}", {"Content-Type": "application/json", "Origin": "https://example.com"})
        self.assertEqual(status, 403)

    def test_preview_returns_gcj_without_baidu_conversion(self):
        status, data = self.request("GET", "/api/preview")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["coordinate_system"], "GCJ-02")
        self.assertGreater(len(data["lap"]), 0)
        self.assertNotIn("wgs_raw", data)

    def test_static_escape(self):
        status, _ = self.request("GET", "/static/../../config.yaml")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
