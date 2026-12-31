import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from scripts import privacy


class PrivacyGuardTests(unittest.TestCase):
    def test_reject_local_state_and_private_versions(self):
        for name in [
            ".env.local",
            "data/knowledge.sqlite3-wal",
            "private.db",
            "config.toml",
            "past_sesions/test.md",
            "scripts/demo/v4.json",
            "environment.json",
            "voice.raw",
            "service.json",
            "bridge.json",
            "notas.md",
            "libreta.md",
            "private.key",
            "session.json",
        ]:
            with self.subTest(file=name):
                self.assertIn("archivo privado", list(privacy.check(name, "")))

    def test_reject_secrets_devices_and_home(self):
        for content in [
            "/home/" + "personal",
            "ses_" + "x" * 18,
            "ghp_" + "a" * 24,
            "DP-" + "5",
            "HDMI-A-" + "2",
            "alsa_input." + "usb-demo",
            "RTX " + "1234",
        ]:
            self.assertTrue(list(privacy.check("demo.py", content)))

    def test_report_only_reason_without_secret(self):
        fake = "sk-" + "x" * 30
        errors = io.StringIO()
        with (
            patch.object(
                privacy.subprocess, "check_output", side_effect=[b"agent/demo.md\x00", fake.encode()]
            ) as git,
            redirect_stderr(errors),
        ):
            self.assertEqual(privacy.main(), 1)
            git.assert_called_with(["git", "show", ":agent/demo.md"])
        self.assertIn("credencial", errors.getvalue())
        self.assertNotIn(fake, errors.getvalue())

    def test_public_example_paths(self):
        self.assertEqual(
            list(privacy.check("config/config.example.toml", "~/Documents /home/demo/fixture")), []
        )
