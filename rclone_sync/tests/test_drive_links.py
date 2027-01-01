import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]))
import drive_links as links

class GoogleLinksTests(unittest.TestCase):
    def test_native_detection_distinguishes_same_name_binary(self):
        full=[dict(Path="A.link.html",ID="native_1",IsDir=False),
              dict(Path="A.link.html",ID="binary_1",IsDir=False),
              dict(Path="B.link.html",ID="target\tshortcut",IsDir=False),
              dict(Path="folder",ID="folderID",IsDir=True)]
        visible=[full[1],full[3]]
        self.assertEqual([x["ID"] for x in links.native_entries(full,visible)],["native_1","target\tshortcut"])

    def test_browser_links_preserve_unrelated_files_and_clean_only_owned(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            unrelated=root/"A.google.html";unrelated.write_text("unrelated")
            entries=[dict(Path="A.link.html",ID="a",IsDir=False),dict(Path="A.link.html",ID="b",IsDir=False),
                     dict(Path="nested/B.link.html",ID="c",IsDir=False)]
            job=dict(mode="bisync",google_docs="links",doc_links={},exclusions=[])
            plan=links.build_plan(root,entries,job)
            self.assertEqual(len(plan),3)
            self.assertFalse((root/"A (1).google.html").exists())
            result=links.apply_plan(root,plan,job,lambda _:None)
            self.assertEqual(unrelated.read_text(),"unrelated")
            self.assertIn("https://drive.google.com/open?id=a",(root/"A (1).google.html").read_text())
            self.assertIn("http-equiv=\"refresh\"",(root/"A (1).google.html").read_text())
            self.assertTrue((root/"nested/B.google.html").exists())
            job["doc_links"]=result
            # The next run neither duplicates nor rewrites the same pointers.
            again=links.build_plan(root,entries,job)
            self.assertEqual(links.apply_plan(root,again,job,lambda _:None),result)
            # If an owned link has been edited, do not delete that local file.
            modified=root/"nested/B.google.html";modified.write_text("user change")
            job["doc_links"]=result
            links.apply_plan(root,links.build_plan(root,[],job),job,lambda _:None)
            self.assertTrue(unrelated.exists());self.assertEqual(modified.read_text(),"user change")
            self.assertFalse((root/"A (1).google.html").exists())
            self.assertFalse((root/"A (2).google.html").exists())

    def test_scope_and_symlink_safety(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"bad").symlink_to("/tmp",target_is_directory=True)
            entries=[dict(Path="bad/A.link.html",ID="a",IsDir=False)]
            with self.assertRaises(ValueError):
                links.build_plan(root,entries,dict(mode="copy",exclusions=[]))
            self.assertEqual(links.build_plan(root,entries,dict(mode="copy",exclusions=["bad/"])),{})

    def test_copy_keeps_old_links_and_local_deletion_recreates_pointer(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);job=dict(mode="copy",doc_links={})
            entries=[dict(Path="A.link.html",ID="a",IsDir=False)]
            job["doc_links"]=links.apply_plan(root,links.build_plan(root,entries,job),job,lambda _:None)
            p=root/"A.google.html";p.unlink()
            job["doc_links"]=links.apply_plan(root,links.build_plan(root,entries,job),job,lambda _:None)
            self.assertTrue(p.exists())
            links.apply_plan(root,{},job,lambda _:None)
            self.assertTrue(p.exists())
