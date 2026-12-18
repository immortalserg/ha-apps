import importlib.util
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

MODULE = pathlib.Path(__file__).resolve().parents[1] / "smartrestaurant" / "setup.py"
spec = importlib.util.spec_from_file_location("ha_smartrestaurant", MODULE)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

BASE = {"odoo_app": "odoo20_dev", "database": "o20dev", "login": "admin", "password": "secret"}


def options(**extra):
    return app.load_options(dict(BASE, **extra))


class FakeOdoo:
    """Records calls; answers like an Odoo with base/kds installed, translate missing."""

    def __init__(self, url, database):
        self.url, self.database, self.calls = url, database, []
        self.modules = [
            {"id": 1, "name": "smart_restaurant_base", "state": "installed"},
            {"id": 2, "name": "smart_restaurant_kds", "state": "installed"},
            {"id": 3, "name": "smart_restaurant_translate", "state": "uninstalled"},
        ]

    def wait(self, timeout):
        self.calls.append(("wait",))

    def login(self, login, password):
        self.calls.append(("login", login))

    def call(self, model, method, *args, **kwargs):
        self.calls.append((model, method))
        if (model, method) == ("ir.module.module", "search_read"):
            return self.modules
        if (model, method) == ("ir.module.module", "search_count"):
            return int(args[0][0][2] in ("smart_restaurant_menu", "smart_restaurant_catalog"))
        if (model, method) == ("res.config.settings", "action_sr_photo_sync"):
            return {"params": {"message": "2 saved, 0 unchanged"}}
        if (model, method) == ("res.config.settings", "read"):
            return [{"sr_menu_board_url": "http://odoo/smartrestaurant/menu-board?token=t"}]
        if (model, method) == ("res.lang", "search_read"):
            return [{"id": 9, "code": "ru_RU", "active": False}]
        if method == "create":
            return [7]
        return True


class TestOptions(unittest.TestCase):
    def test_defaults(self):
        o = options()
        self.assertEqual(o["modules_path"], "/share/odoo20_dev/addons")
        self.assertEqual(o["modules_branch"], "20.0")
        self.assertEqual(o["wait_timeout"], 300)

    def test_required(self):
        with self.assertRaises(app.SetupError):
            app.load_options({"database": "o20dev", "login": "admin"})
        with self.assertRaises(app.SetupError):
            app.load_options(dict(BASE, odoo_app=""))

    def test_invalid_values(self):
        for bad in (
            {"languages": ["russian"]},
            {"modules": ["bad-name"]},
            {"modules_path": "/data/addons"},
            {"modules_path": "/share/../etc"},
            {"modules_repo": "git@github.com:x/y"},
            {"modules_repo": "https://github.com/x/y", "modules_branch": "--upload-pack=x"},
            {"libretranslate_url": "192.168.1.10:5000"},
            {"odoo_url": "odoo.local"},
        ):
            with self.subTest(bad=bad), self.assertRaises(app.SetupError):
                options(**bad)


class TestCodeHash(unittest.TestCase):
    def test_hash_follows_module_content_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "smart_restaurant_kds").mkdir()
            (root / "smart_restaurant_kds" / "a.py").write_text("x = 1\n")
            (root / "other_module").mkdir()
            first = app.code_hash(tmp)
            (root / "other_module" / "b.py").write_text("y = 2\n")
            self.assertEqual(app.code_hash(tmp), first)
            (root / "smart_restaurant_kds" / "a.py").write_text("x = 2\n")
            self.assertNotEqual(app.code_hash(tmp), first)
            self.assertEqual(app.code_hash(root / "missing"), "")


class TestGitSync(unittest.TestCase):
    def _repo(self, tmp):
        origin = pathlib.Path(tmp) / "origin"
        subprocess.run(["git", "init", "-q", "-b", "develop", str(origin)], check=True)
        (origin / "smart_restaurant_base").mkdir()
        (origin / "smart_restaurant_base" / "__manifest__.py").write_text("{}\n")
        for cmd in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1"]):
            subprocess.run(["git", "-C", str(origin), *cmd], check=True)
        return origin

    def test_clone_then_fast_forward(self):
        with tempfile.TemporaryDirectory() as tmp:
            origin = self._repo(tmp)
            target = pathlib.Path(tmp) / "share" / "addons"
            o = {"modules_path": str(target), "modules_repo": str(origin),
                 "modules_branch": "develop", "github_token": ""}
            self.assertTrue(app.sync_modules(o))
            self.assertTrue((target / "smart_restaurant_base" / "__manifest__.py").exists())
            (origin / "smart_restaurant_base" / "new.py").write_text("z = 1\n")
            subprocess.run(["git", "-C", str(origin), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(origin), "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "-qm", "2"], check=True)
            self.assertFalse(app.sync_modules(o))
            self.assertTrue((target / "smart_restaurant_base" / "new.py").exists())

    def test_refuses_foreign_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            origin = self._repo(tmp)
            target = pathlib.Path(tmp) / "addons"
            target.mkdir()
            (target / "keep.txt").write_text("mine")
            o = {"modules_path": str(target), "modules_repo": str(origin),
                 "modules_branch": "develop", "github_token": ""}
            with self.assertRaises(app.SetupError):
                app.sync_modules(o)
            self.assertEqual((target / "keep.txt").read_text(), "mine")

    def test_token_is_masked_in_errors(self):
        with self.assertRaises(app.SetupError) as ctx:
            app.git(["ls-remote", "/nonexistent/repo"], token="s3cr3t-token")
        self.assertNotIn("s3cr3t-token", str(ctx.exception))


class TestRun(unittest.TestCase):
    def _run(self, tmp, previous_hash=None, cloned=None):
        root = pathlib.Path(tmp) / "addons"
        (root / "smart_restaurant_base").mkdir(parents=True)
        (root / "smart_restaurant_base" / "x.py").write_text("v = 1\n")
        state = pathlib.Path(tmp) / "state.json"
        if previous_hash is not None:
            state.write_text('{"o20dev": {"code_hash": "%s"}}' % previous_hash)
        o = options(languages=["ru_RU"])
        o["modules_path"] = str(root)
        o["photos_folder"] = str(pathlib.Path(tmp) / "photos")
        if cloned is not None:
            o["modules_repo"] = "https://example.invalid/repo"
        created = []

        def factory(url, db):
            created.append(FakeOdoo(url, db))
            return created[0]

        with (
            patch.object(app, "STATE", state),
            patch.object(app, "find_app", return_value="abc_odoo20_dev"),
            patch.object(app, "app_url", return_value="http://abc-odoo20-dev:8069"),
            patch.object(app, "restart_app") as restart,
            patch.object(app.time, "sleep"),
            patch.object(app, "sync_modules", return_value=bool(cloned)),
        ):
            app.run(o, odoo_factory=factory)
        return created[0], restart, app.code_hash(root)

    def test_first_run_restarts_upgrades_and_installs(self):
        with tempfile.TemporaryDirectory() as tmp:
            odoo, restart, _hash = self._run(tmp)
        restart.assert_called_once_with("abc_odoo20_dev")
        self.assertEqual(odoo.url, "http://abc-odoo20-dev:8069")
        methods = [c[1] for c in odoo.calls if len(c) > 1]
        self.assertIn("lang_install", methods)
        self.assertLess(methods.index("button_immediate_upgrade"), methods.index("button_immediate_install"))

    def test_unchanged_code_does_not_restart_or_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            _odoo, _restart, current = self._run(tmp)
        with tempfile.TemporaryDirectory() as tmp:
            odoo, restart, _hash = self._run(tmp, previous_hash=current)
        restart.assert_not_called()
        methods = [c[1] for c in odoo.calls if len(c) > 1]
        self.assertNotIn("button_immediate_upgrade", methods)
        self.assertIn("button_immediate_install", methods)

    def test_menu_screen_address_is_logged(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "log") as log:
            self._run(tmp)
        self.assertIn(
            "Menu screen: http://odoo/smartrestaurant/menu-board?token=t",
            [call.args[0] for call in log.call_args_list],
        )

    def test_photo_folder_created_configured_and_synced(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "log") as log:
            odoo, _restart, _hash = self._run(tmp)
            for name in ("dishes", "ingredients", "categories"):
                self.assertTrue((pathlib.Path(tmp) / "photos" / name).is_dir())
        methods = [c[1] for c in odoo.calls if len(c) > 1]
        self.assertIn("action_sr_photo_sync", methods)
        self.assertIn("Photos: 2 saved, 0 unchanged", [c.args[0] for c in log.call_args_list])

    def test_photo_options(self):
        o = options()
        self.assertEqual(o["photos_folder"], "/share/smartrestaurant/photos")
        self.assertTrue(o["photos_sync"])
        self.assertEqual(o["photos_auto_sync_minutes"], 10)
        self.assertEqual(options(photos_folder="")["photos_folder"], "")
        with self.assertRaises(app.SetupError):
            options(photos_folder="/etc/photos")

    def test_fresh_clone_restarts_odoo_even_with_same_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            _odoo, _restart, current = self._run(tmp)
        with tempfile.TemporaryDirectory() as tmp:
            _odoo, restart, _hash = self._run(tmp, previous_hash=current, cloned=True)
        restart.assert_called_once_with("abc_odoo20_dev")


if __name__ == "__main__":
    unittest.main()
