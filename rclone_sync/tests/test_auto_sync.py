import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1]))
import auto_sync as auto

class DetectorTests(unittest.TestCase):
    def test_cloud_fingerprint_order_changes_and_marker(self):
        def fp(s):
            return auto.remote_fingerprint(io.StringIO(s), True)
        a='"file, name",12,2027-01-01T10:00:00,id-1\nsub/,-1,time,id-dir\n'
        b='sub/,-1,different,id-dir\n"file, name",12,2027-01-01T10:00:00,id-1\nRCLONE_TEST,0,now,marker\n'
        self.assertEqual(fp(a),fp(b))
        self.assertNotEqual(fp(a),fp(a.replace(",12,",",13,")))
        self.assertNotEqual(fp(a),fp(a.replace("id-1","id-2")))
        self.assertNotEqual(fp(a),fp(a+'other,1,now,id-3\n'))
        self.assertNotEqual(fp(a),fp(''))
        with self.assertRaises(ValueError):
            fp('invalid\n')

    def test_native_inotify_close_write_and_nested_scope(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sub").mkdir()
            w = auto.LocalWatch(td, True, True)
            tree = auto.LocalWatch(td, False, True)
            try:
                (root / "sub" / "hidden").write_text("only nested")
                self.assertFalse(w.poll())
                self.assertTrue(tree.poll())
                (root / "RCLONE_TEST").touch()
                self.assertFalse(w.poll())
                self.assertFalse(tree.poll())
                # A partially written new file must not start a copy yet.
                with (root / "new").open("wb") as file:
                    file.write(b"in progress")
                    file.flush()
                    self.assertFalse(w.poll())
                self.assertTrue(w.poll())
                self.assertTrue(tree.poll())
                (root / "new").rename(root / "renamed")
                self.assertTrue(w.poll())
                (root / "renamed").unlink()
                self.assertTrue(w.poll())
                (root / "next-dir").mkdir()
                self.assertFalse(w.poll())
                self.assertTrue(tree.poll())
                (root / "next-dir" / "new").touch()
                self.assertTrue(tree.poll())
            finally:
                w.close()
                tree.close()

    def test_polling_fallback_metadata_only_and_root_filter(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sub").mkdir()
            w = auto.PollingWatch(td, True, True, interval=0)
            (root / "sub" / "nested").touch()
            self.assertFalse(w.poll())
            (root / "one").write_text("test")
            self.assertTrue(w.poll())
            self.assertFalse(w.poll())
            (root / "one").write_text("changed")
            self.assertTrue(w.poll())

    def test_excluded_local_paths_never_trigger_watch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root/"omit").mkdir()
            rules = ["omit/", "skip.txt"]
            w = auto.LocalWatch(td, False, False, rules)
            poll = auto.PollingWatch(td, False, False, interval=0, exclusions=rules)
            try:
                (root/"omit"/"file").write_text("excluded")
                (root/"skip.txt").write_text("excluded")
                self.assertFalse(w.poll())
                self.assertFalse(poll.poll())
                (root/"included").touch()
                self.assertTrue(w.poll())
                self.assertTrue(poll.poll())
            finally:
                w.close()

    def test_drive_cursor_batches_dedup_and_retry(self):
        seen = {}
        with patch.object(auto, "drive_get", return_value={"startPageToken": "A"}) as get:
            self.assertEqual(auto.drive_changes("secret", None, "drive-id", seen), ("A", True))
            self.assertEqual(get.call_args.args[1], "changes/startPageToken")
            self.assertEqual(get.call_args.args[2]["driveId"], "drive-id")
        change = {"fileId": "one", "file": {"name": "a", "modifiedTime": "2027-01-01T10:00:00Z"}}
        with patch.object(auto, "drive_get", side_effect=[
            {"nextPageToken": "B", "changes": [change]},
            {"newStartPageToken": "C", "changes": []},
        ]) as get:
            self.assertEqual(auto.drive_changes("secret", "A", "", seen), ("C", True))
            self.assertEqual(get.call_args_list[1].args[2]["pageToken"], "B")
        with patch.object(auto, "drive_get", return_value={"newStartPageToken": "D", "changes": [change]}):
            self.assertEqual(auto.drive_changes("secret", "C", "", seen), ("D", False))
        original = seen.copy()
        changed = {"fileId": "one", "file": {"name": "a", "modifiedTime": "2027-01-01T11:00:00Z"}}
        with patch.object(auto, "drive_get", side_effect=[
            {"nextPageToken": "E", "changes": [changed]}, auto.DriveError(429)
        ]):
            with self.assertRaises(auto.DriveError):
                auto.drive_changes("secret", "D", "", seen)
        self.assertEqual(seen, original)
        with patch.object(auto, "drive_get", return_value={"newStartPageToken": "F", "changes": [changed]}):
            self.assertEqual(auto.drive_changes("secret", "D", "", seen), ("F", True))
        with patch.object(auto, "drive_get", return_value={"newStartPageToken": "G", "changes": [{"fileId": "one", "removed": True}]}):
            self.assertEqual(auto.drive_changes("secret", "F", "", seen), ("G", True))

if __name__ == "__main__":
    unittest.main()
