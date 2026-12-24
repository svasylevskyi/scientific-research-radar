"""Run the deployment probe against a recording curl double. No network access."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PROBE = Path(__file__).resolve().parents[1] / "scripts/check-app-hosts.sh"
BASE = "https://radar.example"
WORKSPACE = "https://workspace.radar.example"
ADMIN = "https://admin.radar.example"

CURL = r'''#!/usr/bin/env python3
import os
import sys
from urllib.parse import urlsplit

url = sys.argv[-1]
with open(os.environ["REQUESTS"], "a") as log:
    print(url, file=log)
if url.startswith("https://radar.example/") and not os.getenv("ALLOW_PUBLIC"):
    sys.exit(6)  # The public domain has no DNS record.
parts = urlsplit(url)
body = {
    "/radar-hosts.js": 'window.radarPublicOrigin = "https://radar.example";',
    "/health": '{"status":"ok"}',
}.get(parts.path, '<script src="/radar-hosts.js"></script><div id="root"></div>')
status = "200"
if url == os.getenv("OVERRIDE_URL"):
    body = os.environ.get("BODY", body)
    status = os.environ.get("STATUS", status)
    if status == "unreachable":
        sys.exit(7)
sys.stdout.write(body)
if "--write-out" in sys.argv:
    template = sys.argv[sys.argv.index("--write-out") + 1]
    sys.stdout.write(template.replace("%{http_code}", status))
'''


class DeploymentChecks(unittest.TestCase):
    def probe(self, *args, **overrides):
        with tempfile.TemporaryDirectory() as directory:
            curl = Path(directory) / "curl"
            curl.write_text(CURL)
            curl.chmod(0o700)
            log = Path(directory) / "requests"
            log.touch()
            result = subprocess.run(
                ["bash", str(PROBE), *args], capture_output=True, text=True, timeout=10,
                env={"PATH": directory + os.pathsep + os.environ["PATH"], "REQUESTS": str(log), **overrides},
            )
            return result, log.read_text().splitlines()

    def test_production_works_with_public_dns_offline(self):
        for args in [(BASE,), (BASE + "/", "production")]:
            result, requests = self.probe(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertCountEqual(requests, [
                WORKSPACE + "/radar-hosts.js", WORKSPACE + "/", WORKSPACE + "/radar/login", WORKSPACE + "/health",
                ADMIN + "/radar-hosts.js", ADMIN + "/", ADMIN + "/admin/login", ADMIN + "/health",
            ])

    def test_bad_app_responses_fail_the_deployment(self):
        for origin, login in [(WORKSPACE, "/radar/login"), (ADMIN, "/admin/login")]:
            for path, override in [
                ("/", {"STATUS": "unreachable"}),
                (login, {"STATUS": "302"}),
                (login, {"BODY": "<html>Marketing site</html>"}),
                ("/radar-hosts.js", {"BODY": "window.radarPublicOrigin = null;"}),
                ("/radar-hosts.js", {"BODY": 'window.radarPublicOrigin = "https://wrong.example";'}),
                ("/health", {"STATUS": "503"}),
                ("/health", {"BODY": '{"status":"down"}'}),
                ("/health", {"BODY": "not JSON"}),
            ]:
                with self.subTest(origin=origin, path=path, override=override):
                    url = origin + path
                    result, requests = self.probe(BASE, "production", OVERRIDE_URL=url, **override)
                    self.assertIn(url, requests)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(url, result.stderr)

    def test_development_detects_single_or_split_hosts(self):
        dev = [BASE + "/", BASE + "/health", BASE + "/radar-hosts.js"]
        result, requests = self.probe(
            BASE, "development", ALLOW_PUBLIC="1", OVERRIDE_URL=dev[2],
            BODY="// default config\nwindow.radarPublicOrigin = null;",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertCountEqual(requests, dev)
        for overrides in ({}, {"ALLOW_PUBLIC": "1", "OVERRIDE_URL": dev[2], "STATUS": "404"}):
            result, requests = self.probe(BASE, "development", **overrides)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(BASE + "/health", requests)
            for url in (WORKSPACE + "/health", ADMIN + "/health"):
                self.assertIn(url, requests)
        result, _ = self.probe(BASE, "development", OVERRIDE_URL=ADMIN + "/health", STATUS="503")
        self.assertNotEqual(result.returncode, 0)

    def test_invalid_inputs_do_not_issue_requests(self):
        for args in [("http://radar.example",), (BASE + "/path",), (BASE, "unknown")]:
            result, requests = self.probe(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(requests, [])
