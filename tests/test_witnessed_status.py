"""Focused tests, using the pinned drbd-utils JSON field names."""
import importlib.util
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen


SCRIPT = Path(__file__).resolve().parents[1] / "assembly" / "witnessed-status.py"
SPEC = importlib.util.spec_from_file_location("witnessed_status", SCRIPT)
status = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(status)


def fixture():
    def connection(peer, disk):
        return {"peer-node-id": peer, "connection-state": "Connected", "peer_devices": [
            {"volume": 0, "replication-state": "Established", "peer-disk-state": disk}
        ]}

    return [{"name": "r0", "node-id": 1, "role": "Primary", "suspended": False,
             "force-io-failures": False, "devices": [
                 {"volume": 0, "disk-state": "UpToDate", "quorum": True}
             ], "connections": [connection(2, "UpToDate"), connection(0, "Diskless")]}]


def observed(state):
    return {"app": True, **status.classify(state, 1, 2, 0)}


class WitnessedStatusTest(unittest.TestCase):
    def test_all_observations_explicitly_healthy(self):
        self.assertTrue(status.render(observed(fixture()))[0])

    def test_syncing_never_looks_ready(self):
        state = fixture()
        state[0]["connections"][0]["peer_devices"][0]["replication-state"] = "SyncSource"
        checks = observed(state)
        self.assertFalse(checks["peer"])
        self.assertFalse(status.render(checks)[0])

    def test_witness_disconnect_distinct_from_replica(self):
        state = fixture()
        state[0]["connections"][1]["connection-state"] = "StandAlone"
        checks = observed(state)
        self.assertTrue(checks["app"])
        self.assertTrue(checks["peer"])
        self.assertFalse(checks["witness"])
        self.assertFalse(status.render(checks)[0])

    def test_ambiguous_identity(self):
        with self.assertRaises(ValueError):
            status.classify(fixture(), 2, 1, 0)
        state = fixture()
        state[0]["connections"].append(state[0]["connections"][0])
        self.assertIsNone(observed(state)["peer"])
        self.assertFalse(status.render(observed(state))[0])

    def test_unhealthy_app_or_suspended_resource(self):
        checks = observed(fixture())
        checks["app"] = False
        self.assertFalse(status.render(checks)[0])
        state = fixture()
        state[0]["force-io-failures"] = True
        self.assertFalse(status.render(observed(state))[0])

    def test_http_only_vip_and_fresh_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            snap = Path(directory) / "latest.json"
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            process = subprocess.Popen([sys.executable, SCRIPT, "serve", snap, "127.0.0.1", str(port)])
            self.addCleanup(process.wait, 3)
            self.addCleanup(process.terminate)
            for _ in range(40):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.05)
            else:
                self.fail("status server did not start")
            url = f"http://127.0.0.1:{port}/status"
            healthy = observed(fixture())
            for at, checks in [(time.monotonic() - 10, healthy), (time.monotonic(), {"app": True})]:
                snap.write_text(json.dumps({"at": at, "checks": checks}), encoding="utf-8")
                with self.assertRaises(HTTPError) as err:
                    urlopen(url, timeout=2)
                self.assertEqual(err.exception.code, 503)
                self.assertIn("暂未通过", err.exception.read().decode("utf-8"))
            snap.write_text(json.dumps({"at": time.monotonic(), "checks": healthy}), encoding="utf-8")
            with urlopen(url, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertIn("可以验收", response.read().decode("utf-8"))
            for request, code in [
                (Request(url, headers={"Host": "example.org"}), 404),
                (Request(url.replace("127.0.0.1", "127.0.0.2"), headers={"Host": f"127.0.0.1:{port}"}), 404),
                (Request(url, method="POST"), 501),
            ]:
                with self.assertRaises(HTTPError) as err:
                    urlopen(request, timeout=2)
                self.assertEqual(err.exception.code, code)


if __name__ == "__main__":
    unittest.main()
