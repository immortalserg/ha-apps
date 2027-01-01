import os
import subprocess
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
    def test_interrupted_job_disabled(self):
        j=self.job("bisync")
        self.c.get(j["id"]).update(status="running",enabled=True,initialized=True,previewed=True)
        self.c.save()
        j2=self.app.Controller().get(j["id"])
        self.assertEqual(j2["status"],"interrupted")
        self.assertFalse(j2["enabled"]); self.assertFalse(j2["initialized"])
    def test_http_and_csrf(self):
        server=self.app.ThreadingHTTPServer(("127.0.0.1",0),self.app.Handler)
        server.ctrl=self.c
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        url="http://127.0.0.1:"+str(server.server_port)
        try:
            self.assertIn("Rclone Sync",urllib.request.urlopen(url+"/").read().decode())
            self.assertEqual(json.load(urllib.request.urlopen(url+"/api/state"))["jobs"],[])
            req=urllib.request.Request(url+"/api/job",data=b"{}",headers={"Content-Type":"application/json"})
            with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(req)
            self.assertEqual(e.exception.code,403)
        finally:
            server.shutdown(); server.server_close()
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
