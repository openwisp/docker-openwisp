"""Check the integration hostname preflight without starting containers."""

import io
import json
import os
import runpy
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent


class HostPreflightTests(unittest.TestCase):
    def setUp(self):
        self.runner = runpy.run_path(str(ROOT / "runtests"), run_name="runtests_module")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / "config.json"
        self.write_config()
        patcher = patch.dict(
            os.environ, {"OPENWISP_TEST_CONFIG": str(self.config), "TEST_LABELS": ""}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_config(self, **values):
        config = {
            "app_url": "https://dashboard.openwisp.org",
            "api_url": "https://api.openwisp.org",
        }
        config.update(values)
        self.config.write_text(json.dumps(config))

    def test_get_integration_hosts_deduplicates_configured_hosts(self):
        self.write_config(
            app_url="https://example.test/path", api_url="https://example.test/api"
        )
        self.assertEqual(self.runner["get_integration_hosts"](), ["example.test"])

    def test_resolved_hosts_pass(self):
        with patch("socket.getaddrinfo") as resolve:
            self.assertTrue(self.runner["check_integration_hosts"]())
        self.assertEqual(resolve.call_count, 2)

    def test_missing_hosts_print_setup_instructions(self):
        def resolve(host, port):
            if host == "api.openwisp.org":
                raise socket.gaierror()

        with patch("socket.getaddrinfo", side_effect=resolve):
            with patch("sys.stderr", new_callable=io.StringIO) as stderr:
                self.assertFalse(self.runner["check_integration_hosts"]())
        output = stderr.getvalue()
        self.assertIn("api.openwisp.org", output)
        self.assertIn(
            'echo "127.0.0.1 dashboard.openwisp.org api.openwisp.org" | '
            "sudo tee -a /etc/hosts",
            output,
        )

    def test_main_stops_before_running_tests_when_hosts_are_missing(self):
        with patch("socket.getaddrinfo", side_effect=socket.gaierror):
            with patch("subprocess.call") as call:
                with patch("os.execvp") as execute:
                    with patch("sys.argv", ["runtests"]):
                        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
                            status = self.runner["main"]()
        self.assertEqual(status, 1)
        call.assert_not_called()
        execute.assert_not_called()
        self.assertIn("/etc/hosts", stderr.getvalue())
