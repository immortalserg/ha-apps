import os
import sys
import io
from urllib.parse import urlsplit, parse_qs
import subprocess
import struct
import importlib.util
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import threading
import urllib.request
import urllib.error
import json

sys.path.insert(0, str(Path(__file__).parents[1]))

class RcloneSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "share"
        self.root.mkdir()
        self.source = self.root / "source"; self.source.mkdir()
        self.target = self.root / "target"; self.target.mkdir()
        os.environ["RCLONE_SYNC_DATA"] = str(self.base / "data")
        os.environ["RCLONE_SYNC_ROOTS"] = str(self.root)
        os.environ["RCLONE_SYNC_INGRESS_IP"] = "127.0.0.1"
        spec = importlib.util.spec_from_file_location("controller", Path(__file__).parents[1] / "app.py")
        self.app = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.app)
        self.c = self.app.Controller()
    def tearDown(self):
        self.c.stop()
        if self.c.setup.busy():
            self.c.setup.cancel(self.c.setup.status()["id"])
            self.wait_setup({"error","done"})
        self.wait()
        self.temp.cleanup()
    def wait(self):
        deadline = time.time() + 30
        while self.c.active and time.time() < deadline: time.sleep(.05)
        self.assertIsNone(self.c.active)
    def job(self, mode="copy"):
        return self.c.put_job(dict(name="Test", mode=mode, source=str(self.source), target=str(self.target), interval=5, max_delete=1))
    def run_job(self,j,kind):
        self.c.start(j["id"],kind); self.wait(); return self.c.get(j["id"])
    def test_copy_and_dry_run(self):
        (self.source/"example.txt").write_text("hello")
        (self.target/"keep.txt").write_text("keep")
        j=self.job()
        with self.assertRaises(ValueError): self.c.start(j["id"],"run")
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
        self.assertFalse((self.target/"example.txt").exists())
        self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertEqual((self.target/"example.txt").read_text(),"hello")
        self.assertTrue((self.target/"keep.txt").exists())
    def test_sync(self):
        (self.source/"example.txt").write_text("hello")
        (self.target/"extra.txt").write_text("extra")
        j=self.job("sync")
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
        self.assertTrue((self.target/"extra.txt").exists())
        self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertFalse((self.target/"extra.txt").exists())
    def test_empty_source_rejected(self):
        (self.target/"keep").touch()
        j=self.job("sync")
        self.assertEqual(self.run_job(j,"preview")["status"],"error")
        self.assertTrue((self.target/"keep").exists())
    def test_path_escape(self):
        with self.assertRaises(ValueError): self.app.endpoint(str(self.base),self.app.config())
        (self.root/"link").symlink_to(self.base)
        with self.assertRaises(ValueError): self.app.endpoint(str(self.root/"link"),self.app.config())
    def test_overlapping(self):
        with self.assertRaises(ValueError):
            self.c.put_job(dict(name="x",mode="sync",source=str(self.root),target=str(self.target)))
    def test_remote_import_and_directory_listing(self):
        self.c.import_config("[local-test]\ntype = alias\nremote = "+str(self.source)+"\n")
        (self.source/"testdir").mkdir()
        self.assertEqual(self.c.remotes(),[dict(name="local-test",type="alias")])
        self.assertEqual(self.c.list_dirs("local-test:")["dirs"],["testdir"])
        with self.assertRaises(ValueError):
            self.c.import_config("[local-test]\ntype = alias\nremote = /\n")
    def test_rclone_diagnostics_are_actionable_and_do_not_leak_secrets(self):
        cases = [
            ("googleapi: Error 403: Google Drive API has not been used in project before or it is disabled, accessNotConfigured", "API_DISABLED"),
            ('googleapi: Error 403: API disabled, reason: SERVICE_DISABLED', "API_DISABLED"),
            ('oauth2: cannot fetch token: 400 Bad Request Response: {"error":"invalid_grant"}', "TOKEN_INVALID"),
            ('oauth2: cannot fetch token: {"error":"invalid_client"}', "INVALID_CLIENT"),
            ('googleapi: Error 403: Insufficient Permission, insufficientPermissions', "INSUFFICIENT_PERMISSIONS"),
            ('googleapi: Error 403: userRateLimitExceeded', "RATE_LIMIT"),
            ('googleapi: Error 403: Forbidden', "FORBIDDEN"),
            ('googleapi: Error 401: Unauthorized', "401"),
            ('directory not found', "NOT_FOUND"),
            ('Get "https://example.net": dial tcp: lookup example.net: no such host', "DNS_ERROR"),
            ('tls: x509: certificate signed by unknown authority', "TLS_ERROR"),
            ('connect: connection refused', "NETWORK_ERROR"),
            ('oauth2: cannot fetch token', "TOKEN_REFRESH"),
            ('arbitrary remote diagnostic', "RCLONE_ERROR"),
        ]
        for error, code in cases:
            with self.subTest(code=code):
                stdout = "private stdout"
                stderr = error + " access_token=PRIVATE_TOKEN client_secret=PRIVATE_SECRET"
                result = subprocess.CompletedProcess([], 1, stdout, stderr)
                with patch.object(self.app.subprocess, "run", return_value=result):
                    with self.assertRaises(ValueError) as e:
                        self.app.invoke(["lsf", "google:"])
                self.assertIn(code, str(e.exception))
                self.assertNotIn("PRIVATE", str(e.exception))
                self.assertNotIn(stdout, str(e.exception))
        with patch.object(self.app.subprocess, "run", side_effect=subprocess.TimeoutExpired("rclone", 30)):
            with self.assertRaisesRegex(ValueError, "TIMEOUT"):
                self.app.invoke(["lsf", "google:"])

    def test_drive_browser_diagnostic_keeps_saved_configuration(self):
        self.c.add_drive(dict(name="google",token='{"access_token":"secret","refresh_token":"refresh"}'))
        result = subprocess.CompletedProcess([], 1, "", "googleapi: Error 403: accessNotConfigured, secret")
        with patch.object(self.app.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(ValueError, "API_DISABLED") as e:
                self.c.list_dirs("google:")
        self.assertNotIn("secret", str(e.exception))
        self.assertEqual(self.c.remotes(), [dict(name="google",type="drive")])
        self.assertIn("secret",self.app.config()["google"]["token"])

    def test_batch_folders_preserves_hierarchy_and_copies_independently(self):
        for relative in ("Documents", "Projects/2026", "Other"):
            folder = self.source / relative
            folder.mkdir(parents=True)
            (folder / "example.txt").write_text(relative)
        self.c.import_config("[google]\ntype = alias\nremote = " + str(self.source) + "\n")
        data = dict(source_root="google:", sources=["google:Documents", "google:Projects/2026"],
                    target=str(self.target), mode="copy", interval=15, max_delete=10)
        jobs = self.c.put_jobs_batch(data)
        self.assertEqual(len(jobs), 2)
        self.assertEqual([j["target"] for j in jobs], [
            str(self.target / "Documents"), str(self.target / "Projects/2026")])
        self.assertTrue(all(not j["enabled"] and not j["previewed"] for j in jobs))
        self.assertEqual(len(self.app.Controller().jobs), 2)
        self.assertFalse((self.target / "Other").exists())
        for j in jobs:
            with self.assertRaises(ValueError): self.c.start(j["id"], "run")
            self.assertEqual(self.run_job(j, "preview")["status"], "preview_ok", self.c.tail(j["id"]))
            self.assertFalse((Path(j["target"]) / "example.txt").exists())
            self.assertEqual(self.run_job(j, "run")["status"], "success", self.c.tail(j["id"]))
            self.assertEqual((Path(j["target"]) / "example.txt").read_text(),
                             j["source"].split(":", 1)[1])

    def test_root_files_and_folder_jobs_can_coexist(self):
        for folder in ("Selected", "Other"):
            (self.source / folder).mkdir()
            (self.source / folder / "inside").write_text(folder)
        (self.source / "root.txt").write_text("root file")
        (self.target / "Other").mkdir()
        (self.target / "Other" / "keep").write_text("keep")
        self.c.import_config("[google]\ntype = alias\nremote = " + str(self.source) + "\n")
        data = dict(source_root="google:", target=str(self.target), mode="sync", max_delete=10)
        child = self.c.put_jobs_batch({**data, "sources": ["google:Selected"]})[0]
        j = self.c.put_jobs_batch({**data, "sources": [], "root_files": True})[0]
        self.assertEqual(j["scope"], "files")
        self.assertEqual(j["source"], "google:")
        self.assertEqual(j["target"], str(self.target))
        self.assertEqual(self.app.Controller().get(j["id"])["scope"], "files")
        self.assertEqual(child["scope"], "tree")
        with self.assertRaises(ValueError):
            self.c.put_jobs_batch({**data, "sources": [], "root_files": True})
        with self.assertRaises(ValueError):
            self.c.put_job({**j, "scope": "tree"})
        (self.target / "extra.txt").write_text("extra")
        for kind, expected in (("preview", "preview_ok"), ("run", "success")):
            self.assertEqual(self.run_job(j, kind)["status"], expected, self.c.tail(j["id"]))
        self.assertEqual((self.target / "root.txt").read_text(), "root file")
        self.assertFalse((self.target / "extra.txt").exists())
        self.assertFalse((self.target / "Selected" / "inside").exists())
        self.assertFalse((self.target / "Other" / "inside").exists())
        self.assertEqual((self.target / "Other" / "keep").read_text(), "keep")
        # A nonempty excluded subfolder does not make an empty root safe to mirror.
        (self.source / "root.txt").unlink()
        self.assertEqual(self.run_job(j, "run")["status"], "error", self.c.tail(j["id"]))
        self.assertTrue((self.target / "root.txt").exists())
        self.assertIn("Empty source", self.c.tail(j["id"]))

    def test_root_files_mixed_batch_and_scope_change(self):
        (self.source / "A").mkdir()
        self.c.import_config("[google]\ntype = alias\nremote = " + str(self.source) + "\n")
        jobs = self.c.put_jobs_batch(dict(source_root="google:", sources=["google:A"],
            root_files=True, target=str(self.target), mode="copy"))
        self.assertEqual([j["scope"] for j in jobs], ["tree", "files"])
        self.assertFalse(jobs[1]["enabled"])
        self.c.delete_job(jobs[0]["id"])
        j = jobs[1]
        (self.source / "root.txt").touch()
        self.assertEqual(self.run_job(j, "preview")["status"], "preview_ok", self.c.tail(j["id"]))
        self.c.schedule(j["id"], True)
        changed = self.c.put_job({**self.c.get(j["id"]), "scope": "tree"})
        self.assertFalse(changed["enabled"])
        self.assertFalse(changed["previewed"])
        self.assertFalse(changed["initialized"])

    def test_real_root_files_bisync_when_supported(self):
        if "--resync-mode" not in subprocess.check_output(["rclone","bisync","--help"], text=True):
            self.skipTest("Test requires a recent rclone with --resync-mode")
        for path in (self.source, self.target):
            (path / "sub").mkdir()
        (self.source / "sub" / "source-only").write_text("source")
        (self.target / "sub" / "target-only").write_text("target")
        (self.source / "first").write_text("first")
        (self.target / "second").write_text("second")
        self.c.import_config("[google]\ntype = alias\nremote = " + str(self.source) + "\n")
        jobs = self.c.put_jobs_batch(dict(source_root="google:", sources=["google:sub"],
            root_files=True, target=str(self.target), mode="bisync", max_delete=50))
        j = jobs[1]
        self.c.prepare_markers(j["id"])
        self.assertEqual(self.run_job(j, "preview")["status"], "preview_ok", self.c.tail(j["id"]))
        self.assertFalse((self.target / "first").exists())
        self.assertEqual(self.run_job(j, "initialize")["status"], "success", self.c.tail(j["id"]))
        self.assertTrue((self.source / "second").exists())
        self.assertTrue((self.target / "first").exists())
        (self.source / "third").write_text("third")
        (self.target / "fourth").write_text("fourth")
        self.assertEqual(self.run_job(j, "run")["status"], "success", self.c.tail(j["id"]))
        self.assertTrue((self.source / "fourth").exists())
        self.assertTrue((self.target / "third").exists())
        self.assertEqual(sorted(x.name for x in (self.source / "sub").iterdir()), ["source-only"])
        self.assertEqual(sorted(x.name for x in (self.target / "sub").iterdir()), ["target-only"])

    def test_batch_rejects_parent_child_duplicate_and_same_tree_before_mkdir(self):
        (self.source / "A" / "B").mkdir(parents=True)
        (self.source / "C").mkdir()
        base = dict(source_root=str(self.root), target=str(self.target), mode="sync")
        a, b = str(self.source / "A"), str(self.source / "A/B")
        for sources in ([a, b], [a, a], [str(self.root)], [str(self.base)]):
            with self.assertRaises(ValueError): self.c.put_jobs_batch({**base, "sources": sources})
            self.assertEqual(self.c.jobs, {})
            self.assertEqual(list(self.target.iterdir()), [])
        self.c.import_config("[google]\ntype = alias\nremote = " + str(self.source) + "\n")
        with self.assertRaises(ValueError):
            self.c.put_jobs_batch(dict(source_root="google:", sources=["google:A", "google:C"], target="google:", mode="sync"))
        self.assertEqual(self.c.jobs, {})

    def test_batch_destination_file_symlink_and_existing_job_conflict(self):
        (self.source / "A").mkdir()
        (self.source / "B").mkdir()
        self.c.import_config("[google]\ntype = alias\nremote = " + str(self.source) + "\n")
        data = dict(source_root="google:", sources=["google:A", "google:B"], target=str(self.target), mode="copy")
        (self.target / "B").write_text("keep")
        with self.assertRaises(ValueError): self.c.put_jobs_batch(data)
        self.assertFalse((self.target / "A").exists())
        self.assertEqual((self.target / "B").read_text(), "keep")
        (self.target / "B").unlink()
        (self.target / "B").symlink_to(self.source / "B", target_is_directory=True)
        with self.assertRaises(ValueError): self.c.put_jobs_batch(data)
        self.assertFalse((self.target / "A").exists())
        (self.target / "B").unlink()
        self.c.put_job(dict(name="Existing", mode="copy", source="google:A", target=str(self.target)))
        with self.assertRaises(ValueError): self.c.put_jobs_batch(data)
        self.assertEqual(len(self.c.jobs), 1)
        self.assertFalse((self.target / "A").exists())

    def test_batch_cloud_destination_uses_existing_parent_and_creates_folder(self):
        (self.source / "A").mkdir()
        (self.target / "Backup").mkdir()
        self.c.import_config("[cloud]\ntype = alias\nremote = " + str(self.target) + "\n")
        jobs = self.c.put_jobs_batch(dict(source_root=str(self.root), sources=[str(self.source / "A")],
                                            target="cloud:Backup", mode="bisync"))
        self.assertEqual(jobs[0]["target"], "cloud:Backup/source/A")
        self.assertTrue((self.target / "Backup/source/A").is_dir())
        self.c.prepare_markers(jobs[0]["id"])
        self.assertTrue((self.target / "Backup/source/A/RCLONE_TEST").exists())
        self.assertFalse(jobs[0]["enabled"])

    def test_drive_token_not_exposed(self):
        self.c.add_drive(dict(name="google",token='{"access_token":"secret","refresh_token":"refresh"}'))
        self.assertEqual(self.c.remotes(),[dict(name="google",type="drive")])
        self.assertNotIn("secret",json.dumps(self.c.snapshot()))
        self.assertEqual(self.app.CONFIG.stat().st_mode & 0o777,0o600)
    def test_schedule_and_persistence(self):
        (self.source/"example").touch()
        j=self.job()
        with self.assertRaises(ValueError): self.c.schedule(j["id"],True)
        self.run_job(j,"preview"); self.c.schedule(j["id"],True)
        restored=self.app.Controller()
        self.assertTrue(restored.get(j["id"])["enabled"])
        changed=self.c.put_job({**j,"mode":"sync"})
        self.assertFalse(changed["enabled"])
        self.assertFalse(changed["previewed"])
    def test_bisync_guards_and_flags(self):
        j=self.job("bisync")
        self.c.prepare_markers(j["id"])
        self.assertTrue((self.source/"RCLONE_TEST").exists())
        self.assertTrue((self.target/"RCLONE_TEST").exists())
        with self.assertRaises(ValueError): self.c.start(j["id"],"run")
        args=self.c.build_args(j,"preview")
        for flag in ("--dry-run","--resync","--resync-mode","--check-access","--max-delete","--workdir"):
            self.assertIn(flag,args)
        with self.assertRaises(ValueError): self.c.schedule(j["id"],True)
    def test_real_bisync_when_supported(self):
        help_text = subprocess.check_output(["rclone","bisync","--help"], text=True)
        if "--resync-mode" not in help_text:
            self.skipTest("Test requires a recent rclone with --resync-mode")
        (self.source/"first.txt").write_text("first")
        (self.target/"second.txt").write_text("second")
        j=self.job("bisync")
        self.c.prepare_markers(j["id"])
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
        self.assertFalse((self.target/"first.txt").exists())
        self.assertEqual(self.run_job(j,"initialize")["status"],"success",self.c.tail(j["id"]))
        self.assertTrue((self.source/"second.txt").exists())
        self.assertTrue((self.target/"first.txt").exists())
        (self.source/"later-source.txt").write_text("source")
        (self.target/"later-target.txt").write_text("target")
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
        self.assertFalse((self.target/"later-source.txt").exists())
        self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertTrue((self.source/"later-target.txt").exists())
        self.assertTrue((self.target/"later-source.txt").exists())
    def wait_setup(self, phases, seconds=20):
        end=time.time()+seconds
        while time.time()<end:
            s=self.c.setup.status()
            if s and s["phase"] in phases: return s
            time.sleep(.1)
        self.fail(f"Wizard did not reach {phases}: {self.c.setup.status()}")
    def test_web_wizard_non_oauth_remote(self):
        providers=self.c.setup.providers()
        self.assertIn("alias",[p["name"] for p in providers])
        s=self.c.setup.begin({"name":"alias-web","backend":"alias"})
        s=self.wait_setup({"question","error","done"})
        self.assertEqual(s["phase"],"question",s)
        self.assertEqual(s["question"]["name"],"remote")
        self.c.setup.answer({"id":s["id"],"value":str(self.source)})
        # rclone versions may have a separate advanced-settings prompt.
        for _ in range(10):
            s=self.wait_setup({"question","done","error"})
            if s["phase"]!="question": break
            self.c.setup.answer({"id":s["id"],"value":s["question"]["default"]})
        self.assertEqual(s["phase"],"done",s)
        self.assertEqual(self.c.remotes(),[dict(name="alias-web",type="alias")])
        self.assertFalse(any(self.app.DATA.glob("setup-*")))
    def test_native_google_oauth_link_without_login(self):
        with self.assertRaises(ValueError):
            self.c.setup.begin({"name":"google-native","backend":"drive"})
        s=self.c.setup.begin({"name":"google-native","backend":"drive","client_id":"test-native.apps.googleusercontent.com","client_secret":"fake-test-secret"})
        try:
            s=self.wait_setup({"oauth","question","error"})
            self.assertEqual(s["phase"],"oauth",s)
            self.assertEqual(urlsplit(s["auth_url"]).hostname,"accounts.google.com")
            self.assertEqual(parse_qs(urlsplit(s["auth_url"]).query)["client_id"],["test-native.apps.googleusercontent.com"])
            self.assertNotIn("fake-test-secret",json.dumps(s))
            with self.assertRaises(ValueError):
                self.c.setup.paste_callback({"id":s["id"],"url":"http://127.0.0.1:53682/?code=fake&state=wrong"})
            with self.assertRaises(ValueError): self.c.start(self.job()["id"],"preview")
        finally:
            st=self.c.setup.status()
            if st and self.c.setup.busy(): self.c.setup.cancel(st["id"])
            self.wait_setup({"error","done"})
        self.assertEqual(self.c.remotes(),[])
    def test_google_redirect_tailscale(self):
        uri="https://home.example.ts.net/api/hassio_ingress/custom/oauth-callback"
        self.assertEqual(self.app.validate_web_redirect(uri),uri)
        for bad in ["http://home.example.ts.net/oauth-callback",
                    "https://192.168.1.5/oauth-callback",
                    "https://[fd00::1]/oauth-callback",
                    "https://home.example.ts.net/wrong",
                    "https://home.example.ts.net/oauth-callback?other=1"]:
            with self.assertRaises(ValueError): self.app.validate_web_redirect(bad)
        self.assertEqual(self.app.validate_web_redirect("http://127.0.0.1:8123/oauth-callback"),
                         "http://127.0.0.1:8123/oauth-callback")
        s=self.c.setup.begin_web({"name":"tailscale-google","client_id":"test.apps.googleusercontent.com","client_secret":"fake-secret","redirect":uri})
        self.assertEqual(parse_qs(urlsplit(s["auth_url"]).query)["redirect_uri"],[uri])
        self.c.setup.cancel(s["id"])
    def test_google_web_callback_recovery_after_ingress_401(self):
        uri="https://home.example.ts.net/api/hassio_ingress/session/oauth-callback"
        s=self.c.setup.begin_web({"name":"google-recovery","client_id":"test.apps.googleusercontent.com","client_secret":"fake-secret","redirect":uri})
        sid=s["id"]
        oauth_state=parse_qs(urlsplit(s["auth_url"]).query)["state"][0]
        good=uri+"?state="+oauth_state+"&code=fake-code"
        invalid=[
            good.replace("home.example.ts.net","evil.example.ts.net"),
            good.replace("/oauth-callback","/different"),
            uri+"?state=wrong&code=fake-code",
            uri+"?state="+oauth_state,
            good+"&state=other",
            good+"&code=other",
        ]
        for url in invalid:
            with self.assertRaises(ValueError): self.c.setup.paste_web_callback({"id":sid,"url":url})
        self.assertEqual(self.c.setup.status()["phase"],"web_oauth")
        with self.assertRaises(ValueError): self.c.setup.paste_web_callback({"id":"wrong","url":good})
        response=io.BytesIO(json.dumps({"access_token":"fake-access","refresh_token":"fake-refresh","expires_in":3600,"token_type":"Bearer"}).encode())
        with patch.object(self.app.urllib.request,"urlopen",return_value=response) as req:
            result=self.c.setup.paste_web_callback({"id":sid,"url":good})
            self.assertEqual(result["phase"],"done")
            self.assertEqual(req.call_args.args[0].full_url,self.app.ConnectionWizard.GOOGLE_TOKEN)
            body=parse_qs(req.call_args.args[0].data.decode())
            self.assertEqual(body["redirect_uri"],[uri])
            self.assertEqual(body["code"],["fake-code"])
            self.assertEqual(self.c.setup.paste_web_callback({"id":sid,"url":good})["phase"],"done")
            self.assertEqual(req.call_count,1)
        self.assertNotIn("fake-access",json.dumps(self.c.snapshot()))
        self.assertNotIn("fake-code",json.dumps(self.c.snapshot()))
        self.assertEqual(self.c.remotes(),[dict(name="google-recovery",type="drive")])
    def test_google_web_oauth_callback(self):
        s=self.c.setup.begin_web({"name":"google-web","client_id":"test.apps.googleusercontent.com","client_secret":"supersecret","redirect":"https://ha.example.org/api/hassio_ingress/test/oauth-callback"})
        self.assertEqual(s["phase"],"web_oauth")
        self.assertNotIn("supersecret",json.dumps(s))
        state=parse_qs(urlsplit(s["auth_url"]).query)["state"]
        with self.assertRaises(ValueError): self.c.setup.web_callback({"state":["wrong"],"code":["c"]})
        response=io.BytesIO(json.dumps({"access_token":"fake-access","refresh_token":"fake-refresh","expires_in":3600,"token_type":"Bearer"}).encode())
        with patch.object(self.app.urllib.request,"urlopen",return_value=response) as req:
            self.c.setup.web_callback({"state":state,"code":["fake-code"]})
            self.assertEqual(req.call_args.args[0].full_url,self.app.ConnectionWizard.GOOGLE_TOKEN)
        self.assertEqual(self.c.setup.status()["phase"],"done")
        self.assertEqual(self.c.remotes(),[dict(name="google-web",type="drive")])
        self.assertNotIn("fake-access",json.dumps(self.c.snapshot()))
    def test_mkdir_inside_browser_paths(self):
        path=self.c.mkdir(str(self.source),"new folder")
        self.assertTrue(Path(path).is_dir())
        with self.assertRaises(ValueError): self.c.mkdir(str(self.source),"../outside")
        self.c.import_config("[local-test]\ntype = alias\nremote = "+str(self.target)+"\n")
        result=self.c.mkdir("local-test:","cloud folder")
        self.assertEqual(result,"local-test:cloud folder")
        self.assertTrue((self.target/"cloud folder").is_dir())
    def test_interrupted_job_disabled(self):
        j=self.job("bisync")
        self.c.get(j["id"]).update(status="running",enabled=True,initialized=True,previewed=True)
        self.c.save()
        j2=self.app.Controller().get(j["id"])
        self.assertEqual(j2["status"],"interrupted")
        self.assertFalse(j2["enabled"]); self.assertFalse(j2["initialized"])
    def test_journal_strips_terminal_colors_without_changing_saved_log(self):
        j = self.job()
        raw = ("2027/01/01 INFO  : \x1b[2mChecking access\x1b[0m\n"
               "\x1b[34mPath2\x1b[0m -> \x1b[36mPath1\x1b[0m\n"
               "\x1b[32mBisync successful\x1b[0m\n"
               "папка/[file].txt\t100%\n"
               "\x1b]8;;https://example.invalid\x1b\\link\x1b]8;;\x1b\\")
        path = self.app.log_path(j["id"])
        path.write_text(raw, encoding="utf-8")
        self.assertEqual(self.c.tail(j["id"]),
            "2027/01/01 INFO  : Checking access\nPath2 -> Path1\n"
            "Bisync successful\nпапка/[file].txt\t100%\nlink")
        self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_http_and_csrf(self):
        server=self.app.ThreadingHTTPServer(("127.0.0.1",0),self.app.Handler)
        server.ctrl=self.c
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        url="http://127.0.0.1:"+str(server.server_port)
        try:
            self.assertIn("Rclone Sync",urllib.request.urlopen(url+"/").read().decode())
            self.assertIn("OAuth redirect URL helpers",urllib.request.urlopen(url+"/redirect.js").read().decode())
            self.assertIn("Shared folder selection",urllib.request.urlopen(url+"/paths.js").read().decode())
            with urllib.request.urlopen(url+"/icon.png") as response:
                self.assertEqual(response.headers.get_content_type(),"image/png")
                png=response.read()
                self.assertEqual(png[:8],b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II",png[16:24]),(128,128))

            self.assertEqual(json.load(urllib.request.urlopen(url+"/api/state"))["jobs"],[])
            req=urllib.request.Request(url+"/api/job",data=b"{}",headers={"Content-Type":"application/json"})
            with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(req)
            self.assertEqual(e.exception.code,403)
        finally:
            server.shutdown(); server.server_close()
    def test_root_job_exclusions_preserve_existing_data_and_include_new_files(self):
        for root in (self.source, self.target):
            (root/"Exclude").mkdir()
            (root/"Exclude"/"keep").write_text(str(root))
            (root/"private [a].txt").write_text(str(root))
        (self.source/"included.txt").write_text("first")
        (self.source/"private a.txt").write_text("similar name, not excluded")
        (self.source/"trail ").write_text("excluded space")
        self.c.import_config("[google]\ntype = alias\nremote = " + str(self.source) + "\n")
        j = self.c.put_job(dict(name="Full root",mode="sync",source="google:",target=str(self.target),
            exclusions=["Exclude/", "private [a].txt", "trail "],max_delete=10))
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
        self.assertFalse((self.target/"included.txt").exists())
        self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertEqual((self.target/"Exclude"/"keep").read_text(),str(self.target))
        self.assertEqual((self.target/"private [a].txt").read_text(),str(self.target))
        self.assertTrue((self.target/"private a.txt").exists())
        self.assertFalse((self.target/"trail ").exists())
        (self.source/"new-folder").mkdir()
        (self.source/"new-folder"/"added").write_text("new")
        (self.source/"new-file").write_text("new")
        self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertTrue((self.target/"new-folder"/"added").exists())
        self.assertTrue((self.target/"new-file").exists())
        self.assertEqual(self.app.Controller().get(j["id"])["exclusions"],j["exclusions"])
        for bad in (["../x"], ["/root"], ["a//b"], ["a\\b"], ["a\nb"]):
            with self.assertRaises(ValueError):
                self.c.put_job({**j,"exclusions":bad})
        entries=self.c.list_entries("google:")["entries"]
        self.assertIn({"name":"Exclude","dir":True},entries)
        self.assertIn({"name":"included.txt","dir":False},entries)

    def test_root_job_exclusion_change_requires_reinitialization_and_overlap_guard(self):
        (self.source/"A").mkdir()
        (self.target/"A").mkdir()
        child=self.c.put_job(dict(name="Child",mode="bisync",source=str(self.source/"A"),target=str(self.target/"A")))
        with self.assertRaisesRegex(ValueError,"Child"):
            self.c.put_job(dict(name="Root",mode="bisync",source=str(self.source),target=str(self.target)))
        self.c.delete_job(child["id"])
        j=self.job("bisync")
        j.update(previewed=True,initialized=True,enabled=True)
        changed=self.c.put_job({**j,"exclusions":["A/"]})
        self.assertFalse(changed["initialized"])
        self.assertFalse(changed["previewed"])
        self.assertFalse(changed["enabled"])
        self.assertIn("--filters-file",self.c.build_args(changed,"preview"))
        self.assertTrue((self.source/"A").is_dir())
        with self.assertRaises(ValueError):
            self.c.put_job({**changed,"exclusions":["RCLONE_TEST"]})

    def test_real_bisync_root_exclusions_when_supported(self):
        if "--resync-mode" not in subprocess.check_output(["rclone","bisync","--help"],text=True):
            self.skipTest("Test requires a recent rclone with --resync-mode")
        for root in (self.source,self.target):
            (root/"secret").mkdir()
            (root/"secret"/"file").write_text(str(root))
            (root/"skip.txt").write_text(str(root))
        (self.source/"first").write_text("first")
        (self.target/"second").write_text("second")
        j=self.c.put_job(dict(name="Root",mode="bisync",source=str(self.source),target=str(self.target),
            exclusions=["secret/","skip.txt"],max_delete=50))
        self.c.prepare_markers(j["id"])
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
        self.assertEqual(self.run_job(j,"initialize")["status"],"success",self.c.tail(j["id"]))
        self.assertTrue((self.target/"first").exists())
        self.assertTrue((self.source/"second").exists())
        (self.source/"new-dir").mkdir()
        (self.source/"new-dir"/"added").write_text("new")
        (self.target/"more").write_text("new")
        self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertTrue((self.target/"new-dir"/"added").exists())
        self.assertTrue((self.source/"more").exists())
        for root in (self.source,self.target):
            self.assertEqual((root/"secret"/"file").read_text(),str(root))
            self.assertEqual((root/"skip.txt").read_text(),str(root))

    def test_explicit_three_trigger_modes_for_whole_and_selected_jobs(self):
        self.c.add_drive(dict(name="google",token='{"access_token":"fake-access","refresh_token":"fake-refresh"}'))
        data=dict(name="Root",mode="bisync",source="google:",target=str(self.target),job_type="whole")
        j=self.c.put_job({**data,"trigger_mode":"changes"})
        self.assertEqual(j["job_type"],"whole")
        self.assertTrue(j["watch_local"]);self.assertTrue(j["watch_drive"]);self.assertFalse(j["periodic"])
        j.update(previewed=True,initialized=True,enabled=True)
        changed=self.c.put_job({**data,"id":j["id"],"trigger_mode":"schedule"})
        self.assertFalse(changed["watch_local"]);self.assertFalse(changed["watch_drive"]);self.assertTrue(changed["periodic"])
        self.assertTrue(changed["initialized"]);self.assertTrue(changed["enabled"]);self.assertIsNotNone(changed["next_run"])
        combined=self.c.put_job({**data,"id":j["id"],"trigger_mode":"both"})
        self.assertTrue(combined["watch_local"]);self.assertTrue(combined["watch_drive"]);self.assertTrue(combined["periodic"])
        self.assertTrue(combined["initialized"])
        self.c.delete_job(j["id"])
        # One-way jobs watch their source only.
        j=self.c.put_job({**data,"mode":"copy","trigger_mode":"changes"})
        self.assertFalse(j["watch_local"]);self.assertTrue(j["watch_drive"])
        self.c.delete_job(j["id"])
        j=self.c.put_job(dict(name="Local",mode="bisync",source=str(self.source),target=str(self.target),trigger_mode="both"))
        self.assertTrue(j["watch_local"]);self.assertFalse(j["watch_drive"]);self.assertTrue(j["periodic"])
        self.c.delete_job(j["id"])
        self.c.import_config("[alias]\ntype = alias\nremote = "+str(self.source)+"\n")
        j=self.c.put_job(dict(name="Cloud",mode="copy",source="alias:",target=str(self.target),trigger_mode="changes"))
        self.assertTrue(j["watch_remote"]);self.assertFalse(j["watch_local"]);self.assertFalse(j["watch_drive"]);self.assertFalse(j["periodic"])
        self.c.delete_job(j["id"])
        (self.source/"A").mkdir()
        for trigger, local, periodic in (("changes",True,False),("schedule",False,True),("both",True,True)):
            batch=self.c.put_jobs_batch(dict(source_root=str(self.root),sources=[str(self.source/"A")],target=str(self.target),mode="bisync",trigger_mode=trigger))
            job=batch[0]
            self.assertEqual(job["job_type"],"selected")
            self.assertEqual(job["watch_local"],local);self.assertEqual(job["periodic"],periodic)
            self.c.delete_job(job["id"])
        with self.assertRaises(ValueError):
            self.c.put_job({**data,"trigger_mode":"invalid"})

    def test_auto_settings_migrate_and_preserve_bisync_state(self):
        j = self.job("bisync")
        j.update(previewed=True, initialized=True, enabled=True)
        self.c.save()
        changed = self.c.put_job({**j, "watch_local": True, "periodic": False, "watch_delay": 5})
        self.assertTrue(changed["initialized"])
        self.assertTrue(changed["previewed"])
        self.assertTrue(changed["enabled"])
        self.assertIsNone(changed["next_run"])
        self.assertTrue(self.app.Controller().get(j["id"])["watch_local"])
        with self.assertRaises(ValueError):
            self.c.put_job({**changed, "watch_local": False})
        with self.assertRaises(ValueError):
            self.c.put_job({**changed, "watch_delay": 1})
        with self.assertRaises(ValueError):
            self.c.put_job({**changed, "watch_drive": True})
        self.c.schedule(j["id"], False)
        self.assertFalse(self.c.get(j["id"])["enabled"])

    def test_auto_queue_keeps_concurrent_events_and_clears_on_disable(self):
        j = self.c.put_job(dict(name="Events", mode="copy", source=str(self.source),
                                 target=str(self.target), watch_local=True, periodic=False))
        self.c.get(j["id"])["previewed"] = True
        self.c.schedule(j["id"], True)
        j = dict(self.c.get(j["id"]))
        self.c.queue_trigger(j, "local")
        self.assertIn(j["id"], self.c.pending)
        first = self.c.pending[j["id"]]["due"]
        with patch.object(self.app.time, "time", return_value=first):
            self.c.queue_trigger(j, "local")
        self.assertGreater(self.c.pending[j["id"]]["due"], first)
        self.c.schedule(j["id"], False)
        self.c.queue_trigger(j, "local")
        self.assertNotIn(j["id"], self.c.pending)

    def test_live_local_auto_copy_and_disabled_guard(self):
        j = self.c.put_job(dict(name="Live", mode="copy", source=str(self.source),
            target=str(self.target), watch_local=True, periodic=False, watch_delay=5))
        self.assertEqual(self.run_job(j, "preview")["status"], "preview_ok")
        self.c.schedule(j["id"], True)
        self.c.get(j["id"])["watch_delay"] = .1  # accelerate the test only
        t = threading.Thread(target=self.c.loop,daemon=True);t.start()
        def until(predicate):
            end = time.time() + 15
            while not predicate() and time.time() < end:
                time.sleep(.05)
            self.assertTrue(predicate(), self.c.tail(j["id"]))
        try:
            until(lambda: self.c.get(j["id"])["status"] == "success")
            (self.source/"auto.txt").write_text("one")
            until(lambda: (self.target/"auto.txt").exists() and (self.target/"auto.txt").read_text() == "one")
            self.wait()
            (self.source/"auto.txt").write_text("two")
            until(lambda: (self.target/"auto.txt").read_text() == "two")
            self.wait()
            self.assertEqual(self.c.get(j["id"])["last_trigger"], "local")
            self.assertIsNone(self.c.get(j["id"])["next_run"])
            self.c.schedule(j["id"], False)
            (self.source/"disabled.txt").touch()
            time.sleep(2.2)
            self.assertFalse((self.target/"disabled.txt").exists())
            self.assertFalse(self.c.pending)
        finally:
            self.c.stop_event.set();t.join(4);self.wait()

    def test_remote_metadata_poll_and_real_copy(self):
        self.c.import_config("[other]\ntype = alias\nremote = "+str(self.source)+"\n")
        (self.source/"include.txt").write_text("one")
        (self.source/"omit").mkdir()
        j=self.c.put_job(dict(name="Cloud",mode="copy",source="other:",target=str(self.target),
            trigger_mode="changes",exclusions=["omit/"]))
        self.assertTrue(j["watch_remote"])
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok")
        self.c.schedule(j["id"],True)
        before=self.c.remote_scan(dict(j),"other:")
        self.assertIsNotNone(before)
        (self.source/"omit"/"ignored").write_text("excluded")
        self.assertEqual(self.c.remote_scan(dict(j),"other:"),before)
        self.c.get(j["id"]).update(watch_delay=.1,drive_interval=.1)
        t=threading.Thread(target=self.c.loop,daemon=True);t.start()
        def until(predicate):
            end=time.time()+20
            while not predicate() and time.time()<end:
                time.sleep(.05)
            self.assertTrue(predicate(),self.c.tail(j["id"]))
        try:
            until(lambda: (self.target/"include.txt").exists() and self.c.get(j["id"])["status"]=="success")
            (self.source/"include.txt").write_text("updated-file")
            (self.source/"new.txt").write_text("new")
            until(lambda: (self.target/"new.txt").exists() and (self.target/"include.txt").read_text()=="updated-file"
                  and self.c.get(j["id"])["status"]=="success")
            self.assertEqual(self.c.get(j["id"])["last_trigger"],"remote")
            self.assertIsNone(self.c.get(j["id"])["next_run"])
            self.assertFalse((self.target/"omit"/"ignored").exists())
            self.c.schedule(j["id"],False)
            (self.source/"disabled.txt").touch()
            time.sleep(2.2)
            self.assertFalse((self.target/"disabled.txt").exists())
        finally:
            self.c.stop_event.set();self.c.stop();t.join(4);self.wait()

    def test_popular_oauth_quick_start_uses_default_options(self):
        for backend in ("onedrive","dropbox","box","pcloud","yandex"):
            for advanced in (False,True):
                with patch.object(self.c.setup,"_launch") as launch:
                    state=self.c.setup.begin(dict(name="remote",backend=backend,advanced=advanced,
                                                 client_id="not-google",client_secret="not-google"))
                    args=launch.call_args.args[0]
                    self.assertEqual("--all" in args,advanced)
                    self.assertFalse(any("not-google" in arg for arg in args))
                    self.c.setup.cancel(state["id"])

    def test_structured_google_logs_only_skip_known_denials(self):
        j=self.job()
        event=dict(time="now",level="error",object="blocked.apk",msg="Failed to copy: googleapi: Error 403 cannotDownloadAbusiveFile")
        def command_for(events):
            source="import sys; print("+repr("\n".join(json.dumps(e) for e in events))+"); sys.exit(1)"
            return [sys.executable,"-c",source]
        with tempfile.TemporaryFile(mode="w+t",encoding="utf-8") as out:
            with patch.object(self.app,"command",return_value=command_for([event])):
                code,denied=self.c.transfer_attempt(j,"run",None,out,True)
            self.assertEqual((code,denied),(1,{"blocked.apk"}))
            other=dict(time="now",level="error",object="other.txt",msg="No space left on device")
            with patch.object(self.app,"command",return_value=command_for([event,other])):
                code,denied=self.c.transfer_attempt(j,"run",None,out,True)
            self.assertEqual((code,denied),(1,set()))
            # Real Bisync JSON contains ANSI sequences even in its structured
            # messages; the web journal previously hid these from the user.
            msg = ("Failed to copy: failed to open source object: open file failed: "
                   "use the --drive-acknowledge-abuse flag to download this file: "
                   "googleapi: Error 403: This file has been identified as malware or spam "
                   "and cannot be downloaded., cannotDownloadAbusiveFile")
            events = [
                dict(level="error", object="hoptodesk.apk", msg=msg),
                dict(level="error", msg="\x1b[31mBisync critical error: "+msg+"\x1b[0m"),
                dict(level="error", msg="\x1b[31mBisync aborted. Must run --resync to recover.\x1b[0m"),
                dict(level="notice", msg="Failed to bisync with 2 errors: last error was: bisync aborted"),
            ]
            with patch.object(self.app,"command",return_value=command_for(events)):
                self.assertEqual(self.c.transfer_attempt(j,"run",None,out,True),(1,{"hoptodesk.apk"}))
            with patch.object(self.app,"command",return_value=command_for(events+[dict(level="ERROR",msg="\x1b[31mNo space left on device\x1b[0m")])):
                self.assertEqual(self.c.transfer_attempt(j,"run",None,out,True),(1,set()))

    def test_automatic_skip_copy_preserves_existing_and_persists(self):
        j=self.job("copy")
        (self.source/"blocked [1].apk").write_text("cloud")
        (self.target/"blocked [1].apk").write_text("local existing")
        (self.source/"normal.txt").write_text("normal")
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok")
        original=self.c.transfer_attempt
        calls=[]
        def attempt(job,kind,work,out,structured):
            calls.append(list(job.get("blocked_files",[])))
            if len(calls)==1:
                return 1,{"blocked [1].apk"}
            return original(job,kind,work,out,structured)
        with patch.object(self.c,"transfer_attempt",side_effect=attempt):
            self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertEqual(calls,[[],["blocked [1].apk"]])
        self.assertEqual((self.target/"blocked [1].apk").read_text(),"local existing")
        self.assertEqual((self.target/"normal.txt").read_text(),"normal")
        self.assertEqual(self.app.Controller().get(j["id"])["blocked_files"],["blocked [1].apk"])
        self.assertIn("ПРОПУЩЕН:",self.c.tail(j["id"]))
        self.c.reset_blocked(j["id"])
        self.assertFalse(j["blocked_files"])
        self.assertFalse(j["previewed"])

    def test_automatic_skip_reinitializes_bisync_without_removing_blocked_files(self):
        if "--resync-mode" not in subprocess.run([self.app.RCLONE,"bisync","--help"],capture_output=True,text=True).stdout:
            self.skipTest("Test requires a recent rclone with --resync-mode")
        j=self.job("bisync")
        (self.source/"blocked.apk").write_text("old version")
        (self.source/"normal.txt").write_text("old")
        self.c.prepare_markers(j["id"])
        self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
        self.assertEqual(self.run_job(j,"initialize")["status"],"success",self.c.tail(j["id"]))
        self.c.schedule(j["id"],True)
        (self.source/"blocked.apk").write_text("blocked cloud updated")
        (self.target/"blocked.apk").write_text("different local")
        (self.source/"normal.txt").write_text("new version")
        (self.source/"new.txt").write_text("new")
        original=self.c.transfer_attempt
        calls=[]
        def attempt(job,kind,work,out,structured):
            calls.append((job["initialized"],list(job.get("blocked_files",[]))))
            if len(calls)==1:
                return 1,{"blocked.apk"}
            return original(job,kind,work,out,structured)
        with patch.object(self.c,"transfer_attempt",side_effect=attempt):
            result=self.run_job(j,"run")
        self.assertEqual(result["status"],"success",self.c.tail(j["id"]))
        self.assertEqual(calls,[(True,[]),(False,["blocked.apk"])])
        self.assertTrue(result["enabled"]);self.assertTrue(result["initialized"])
        self.assertEqual((self.source/"blocked.apk").read_text(),"blocked cloud updated")
        self.assertEqual((self.target/"blocked.apk").read_text(),"different local")
        self.assertEqual((self.target/"normal.txt").read_text(),"new version")
        self.assertEqual((self.target/"new.txt").read_text(),"new")
        self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))

    def test_google_docs_settings_and_batch_migrate_safely(self):
        self.c.add_drive(dict(name="google",token='{"access_token":"fake-access","refresh_token":"fake-refresh"}'))
        data=dict(name="Docs",mode="bisync",source="google:",target=str(self.target),trigger_mode="schedule")
        j=self.c.put_job(data)
        self.assertEqual(j["google_docs"],"export")
        j.update(previewed=True,initialized=True,enabled=True)
        changed=self.c.put_job({**data,"id":j["id"],"google_docs":"links"})
        self.assertFalse(changed["initialized"]);self.assertFalse(changed["enabled"])
        self.assertIn("--drive-skip-gdocs=true",self.c.build_args(changed,"preview"))
        self.assertTrue(changed["link_history"])
        self.c.delete_job(j["id"])
        batch=self.c.put_jobs_batch(dict(source_root="google:",sources=["google:Docs"],target=str(self.target),mode="copy",google_docs="links"))
        self.assertEqual(batch[0]["google_docs"],"links")
        self.c.delete_job(batch[0]["id"])
        with self.assertRaises(ValueError):
            self.c.put_job(dict(name="Not Drive",mode="copy",source=str(self.source),target=str(self.target),google_docs="links"))

    def test_google_link_plan_protects_prior_exports_and_regular_copies(self):
        self.c.add_drive(dict(name="google",token='{"access_token":"fake-access","refresh_token":"fake-refresh"}'))
        j=self.c.put_job(dict(name="Links",mode="copy",source="google:",target=str(self.target),google_docs="links"))
        (self.target/"Sheet.xlsx").write_text("previous export")
        full=[dict(Path="Sheet.link.html",ID="doc",IsDir=False),dict(Path="ordinary.xlsx",ID="bin",IsDir=False)]
        visible=[full[1]]
        office=[dict(Path="Sheet.xlsx",ID="doc",IsDir=False),full[1]]
        with patch.object(self.app,"invoke",side_effect=[json.dumps(full),json.dumps(visible),json.dumps(office)]):
            local,plan=self.c.google_link_plan(j,self.c.drive_paths(j),lambda _:None)
        self.assertEqual(local,str(self.target))
        self.assertEqual(j["doc_protected"],["Sheet.xlsx"])
        self.assertEqual([p["path"] for p in plan.values()],["Sheet.google.html"])
        # Real rclone copy with the same filters cannot upload pointers or
        # overwrite the existing local export; ordinary XLSX is unaffected.
        self.c.delete_job(j["id"])
        local_job=self.job("copy")
        local_job.update(google_docs="links",doc_protected=["Sheet.xlsx"],link_history=True)
        (self.source/"Sheet.xlsx").write_text("other")
        (self.source/"ordinary.xlsx").write_text("binary")
        (self.source/"local.google.html").write_text("pointer")
        (self.source/"prior.gdsheet").write_text("old pointer")
        with open(os.devnull,"w") as out:
            code=self.c.transfer_attempt(local_job,"run",None,out,False)[0]
        self.assertEqual(code,0)
        self.assertEqual((self.target/"Sheet.xlsx").read_text(),"previous export")
        self.assertEqual((self.target/"ordinary.xlsx").read_text(),"binary")
        self.assertFalse((self.target/"local.google.html").exists())
        self.assertFalse((self.target/"prior.gdsheet").exists())

    def test_links_created_and_persisted_even_if_transfer_fails(self):
        j=self.job("copy")
        # Use a mocked native-document listing with a real local filesystem.
        j.update(mode="sync",google_docs="links",link_history=True)
        old_entries=[dict(Path="Old.link.html",ID="old",IsDir=False)]
        j["doc_links"]=self.app.apply_plan(self.target,self.app.build_plan(self.target,old_entries,j),j,lambda _:None)
        self.c.save()
        (self.source/"regular.txt").write_text("ordinary file")
        def plan(job, paths, log):
            return str(self.target),self.app.build_plan(self.target,[dict(Path="New.link.html",ID="new",IsDir=False)],job)
        calls=[]
        def attempt(job,kind,work,out,structured):
            calls.append(kind)
            self.assertEqual((self.target/"New.google.html").exists(),kind!="preview")
            return (0 if kind == "preview" else 1),set()
        with patch.object(self.c,"google_link_plan",side_effect=plan),patch.object(self.c,"transfer_attempt",side_effect=attempt):
            self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
            self.assertFalse((self.target/"New.google.html").exists())
            result=self.run_job(j,"run")
            self.assertEqual(result["status"],"error",self.c.tail(j["id"]))
        self.assertEqual(calls,["preview","run"])
        self.assertIn("id=new",(self.target/"New.google.html").read_text())
        self.assertTrue((self.target/"Old.google.html").exists())
        self.assertEqual(len(self.app.Controller().get(j["id"])["doc_links"]),2)
        # On next successful transfer the previously deferred cleanup runs.
        with patch.object(self.c,"google_link_plan",side_effect=plan),patch.object(self.c,"transfer_attempt",return_value=(0,set())):
            self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok")
            self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
        self.assertTrue((self.target/"New.google.html").exists())
        self.assertFalse((self.target/"Old.google.html").exists())

    def test_bisync_colored_denial_retries_and_links_remain_local(self):
        if "--resync-mode" not in subprocess.run([self.app.RCLONE,"bisync","--help"],capture_output=True,text=True).stdout:
            self.skipTest("Test requires a recent rclone with --resync-mode")
        j=self.job("bisync")
        j.update(google_docs="links",link_history=True)
        self.c.prepare_markers(j["id"])
        (self.source/"hoptodesk.apk").write_text("cloud")
        (self.target/"hoptodesk.apk").write_text("local existing")
        (self.source/"normal.txt").write_text("ordinary")
        def plan(job,paths,log):
            return str(self.target),self.app.build_plan(self.target,[dict(Path="Sheet.link.html",ID="sheet",IsDir=False)],job)
        events=[dict(level="error",object="hoptodesk.apk",msg="Failed to copy: googleapi: Error 403 cannotDownloadAbusiveFile"),
                dict(level="error",msg="\x1b[31mBisync critical error: cannotDownloadAbusiveFile\x1b[0m"),
                dict(level="error",msg="\x1b[31mBisync aborted. Must run --resync to recover.\x1b[0m")]
        original=self.app.command
        attempts=[]
        def command(args):
            if args[0]=="bisync" and "--dry-run" not in args:
                attempts.append(args)
                if len(attempts)==1:
                    self.assertTrue((self.target/"Sheet.google.html").exists())
                    return [sys.executable,"-c","import sys; print("+repr("\n".join(json.dumps(e) for e in events))+"); sys.exit(7)"]
            return original(args)
        with patch.object(self.c,"drive_paths",return_value=[("source","google:","google",True)]), \
             patch.object(self.c,"drive_preflight"),patch.object(self.c,"google_link_plan",side_effect=plan), \
             patch.object(self.app,"command",side_effect=command):
            self.assertEqual(self.run_job(j,"preview")["status"],"preview_ok",self.c.tail(j["id"]))
            self.assertFalse((self.target/"Sheet.google.html").exists())
            result=self.run_job(j,"initialize")
        self.assertEqual(result["status"],"success",self.c.tail(j["id"]))
        self.assertEqual(len(attempts),2)
        self.assertTrue(result["initialized"])
        self.assertEqual(result["blocked_files"],["hoptodesk.apk"])
        self.assertEqual((self.target/"hoptodesk.apk").read_text(),"local existing")
        self.assertEqual((self.source/"hoptodesk.apk").read_text(),"cloud")
        self.assertEqual((self.target/"normal.txt").read_text(),"ordinary")
        self.assertFalse((self.source/"Sheet.google.html").exists())
        self.assertIn("id=sheet",(self.target/"Sheet.google.html").read_text())
        self.assertIn("ПРОПУЩЕН: hoptodesk.apk",self.c.tail(j["id"]))

    def test_real_bisync_browser_links_are_only_local_projections(self):
        if "--resync-mode" not in subprocess.run([self.app.RCLONE,"bisync","--help"],capture_output=True,text=True).stdout:
            self.skipTest("Test requires a recent rclone with --resync-mode")
        j=self.job("bisync")
        j.update(google_docs="links",link_history=True)
        (self.source/"regular.xlsx").write_text("ordinary file")
        (self.target/"previous.xlsx").write_text("old export")
        self.c.prepare_markers(j["id"])
        def plan(job, paths, log):
            job["doc_protected"]=["previous.xlsx"]
            return str(self.target),self.app.build_plan(self.target,[dict(Path="Doc.link.html",ID="doc123",IsDir=False)],job)
        with patch.object(self.c,"google_link_plan",side_effect=plan):
            result=self.run_job(j,"preview")
            self.assertEqual(result["status"],"preview_ok",self.c.tail(j["id"]))
            self.assertFalse((self.target/"Doc.google.html").exists())
            result=self.run_job(j,"initialize")
            self.assertEqual(result["status"],"success",self.c.tail(j["id"]))
            self.assertTrue((self.target/"Doc.google.html").exists())
            self.assertFalse((self.source/"Doc.google.html").exists())
            self.assertFalse((self.source/"previous.xlsx").exists())
            self.assertEqual((self.target/"regular.xlsx").read_text(),"ordinary file")
            (self.target/"regular.xlsx").write_text("ordinary changed")
            self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
            self.assertEqual((self.source/"regular.xlsx").read_text(),"ordinary changed")
            self.assertFalse((self.source/"Doc.google.html").exists())
            (self.target/"Doc.google.html").unlink()
            self.assertEqual(self.run_job(j,"run")["status"],"success",self.c.tail(j["id"]))
            self.assertTrue((self.target/"Doc.google.html").exists())

    def test_google_monitor_queues_once_and_uses_existing_oauth(self):
        self.c.add_drive(dict(name="google",token='{"access_token":"fake-access","refresh_token":"fake-refresh"}'))
        j = self.c.put_job(dict(name="Drive", mode="bisync", source="google:", target=str(self.target),
             watch_drive=True, watch_local=True, periodic=False))
        j.update(previewed=True, initialized=True)
        self.c.schedule(j["id"], True)
        # No network or user account is used by tests.
        with patch.object(self.app, "drive_changes", return_value=("cursor", True)) as changes:
            thread = threading.Thread(target=self.c.drive_loop,daemon=True);thread.start()
            end = time.time()+5
            try:
                while j["id"] not in self.c.pending and time.time()<end:
                    time.sleep(.05)
                self.assertEqual(self.c.pending[j["id"]]["reasons"], {"drive"})
                self.assertEqual(changes.call_args.args[:3], ("fake-access", None, ""))
                self.assertEqual(changes.call_count, 1)
                self.assertNotIn("fake-access", json.dumps(self.c.snapshot()))
                self.assertIn("Google Drive", self.c.snapshot()["jobs"][0]["monitor_status"]["drive"]["message"])
            finally:
                self.c.stop_event.set();thread.join(2)

    def test_scheduler(self):
        (self.source/"auto").touch()
        j=self.job();self.run_job(j,"preview");self.c.schedule(j["id"],True)
        self.c.get(j["id"])["next_run"]=time.time()-1
        t=threading.Thread(target=self.c.loop,daemon=True);t.start()
        deadline=time.time()+15
        try:
            while not (self.target/"auto").exists() and time.time()<deadline: time.sleep(.1)
            self.assertTrue((self.target/"auto").exists())
        finally:
            self.c.stop_event.set();t.join(4);self.wait()
if __name__=="__main__": unittest.main()
