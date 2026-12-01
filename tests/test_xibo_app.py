"""Regression tests for the Xibo CMS Home Assistant configuration shim."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "xibo_cms" / "run.py"
spec = importlib.util.spec_from_file_location("ha_xibo_run", SCRIPT)
xibo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xibo)


class XiboLauncherTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.options_file = base / "options.json"
        self.root = base / "xibo"
        self.path_patch = patch.object(xibo, "OPTIONS", self.options_file)
        self.data_patch = patch.object(xibo, "VOLUME_ROOT", self.root)
        self.path_patch.start()
        self.data_patch.start()
        self.addCleanup(self.path_patch.stop)
        self.addCleanup(self.data_patch.stop)

    def test_missing_database_credentials_prevents_start(self):
        self.options_file.write_text(json.dumps({"mysql_host": "db"}))
        with patch.object(xibo, "supervise") as supervise:
            self.assertEqual(xibo.main(), 1)
            supervise.assert_not_called()

    def test_valid_configuration_launches_upstream_entrypoint(self):
        self.options_file.write_text(json.dumps({
            "mysql_host": "mysql.internal",
            "mysql_port": 3307,
            "mysql_database": "cms",
            "mysql_user": "cms",
            "mysql_password": "testSecret123",
            "usage_report": False,
        }))
        with patch.object(xibo.os, "chown"), patch.object(xibo.subprocess, "run") as probe, patch.object(xibo, "configure_pwa_embedding"), patch.object(xibo, "supervise") as supervise, \
                patch.dict(xibo.os.environ, {}, clear=False):
            xibo.main()
            supervise.assert_called_once_with()
            self.assertEqual(xibo.os.environ["MYSQL_HOST"], "mysql.internal")
            self.assertEqual(xibo.os.environ["MYSQL_PORT"], "3307")
            self.assertEqual(xibo.os.environ["XMR_HOST"], "127.0.0.1")
            self.assertEqual(xibo.os.environ["CMS_USAGE_REPORT"], "false")
        probe.assert_called_once()
        self.assertTrue((self.root / "library" / "temp").is_dir())
        self.assertTrue((self.root / "backup").is_dir())

    def test_player_frame_origin_validation(self):
        for value in ("https://example.org/path", "https://a.org?x=1", "javascript://a.org", "https://user:pass@a.org", "https://a.org:0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                xibo.configure_pwa_embedding(value)

    def test_player_frame_origin_writes_narrow_policy(self):
        self.root.mkdir()
        (self.root / "index.html").write_text("<html></html>")
        with patch.object(xibo, "Path", return_value=self.root):
            xibo.configure_pwa_embedding("https://ha.example.org")
        policy = (self.root / ".htaccess").read_text()
        self.assertIn("frame-ancestors 'self' https://ha.example.org", policy)
        self.assertIn("Header always unset X-Frame-Options", policy)

    def test_invalid_json_does_not_launch(self):
        self.options_file.write_text("{invalid")
        with patch.object(xibo, "supervise") as supervise:
            self.assertEqual(xibo.main(), 1)
            supervise.assert_not_called()


if __name__ == "__main__":
    unittest.main()
