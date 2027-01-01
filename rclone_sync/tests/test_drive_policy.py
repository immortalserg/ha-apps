import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1]))
import drive_policy as policy

class DrivePolicyTests(unittest.TestCase):
    def item(self, ident, name="Новая таблица", parent="parent", rename=True):
        return dict(id=ident, name=name, parents=[parent], mimeType="application/vnd.google-apps.spreadsheet",
                    trashed=False, capabilities={"canRename":rename})

    def test_duplicates_by_path_and_scope(self):
        def file(path, ident):
            return dict(Path=path, ID=ident, IsDir=False)
        entries=[file("folder/a.txt","id1"),file("folder/a.txt","id2"),
                 file("omit/a.txt","id3"),file("omit/a.txt","id4"),
                 file("ambig/a.txt","id5"),file("ambig/a.txt","id6"),
                 dict(Path="ambig",ID="d1",IsDir=True),dict(Path="ambig",ID="d2",IsDir=True),
                 file("same", "id7"),file("same","id7"),
                 file("RCLONE_TEST","id9"),file("RCLONE_TEST","id10"),
                 file("bad", "bad/id"),file("bad","id8")]
        groups=policy.duplicate_groups(entries,dict(exclusions=["omit/"],scope="tree"))
        self.assertEqual([x[0] for x in groups],["folder/a.txt"])
        self.assertEqual(policy.duplicate_groups(entries,dict(scope="files")),[])

    def test_native_google_sheet_preserves_format_and_unique_names(self):
        entries=[dict(ID="a"),dict(ID="b"),dict(ID="c")]
        docs={i:self.item(i) for i in ("a","b","c")}
        calls=[];logs=[]
        def update(token,ident,name,query):
            calls.append((ident,name))
            return dict(id=ident,name=name)
        reserved={"новая таблица.xlsx","новая таблица (1).xlsx"}
        with patch.object(policy,"metadata",side_effect=lambda token,i:docs[i]), \
             patch.object(policy,"raw_name_taken",side_effect=lambda token,parent,name,shared: name=="Новая таблица (2)"), \
             patch.object(policy,"request",side_effect=update):
            policy.rename_group("Новая таблица.xlsx",entries,"secret",reserved,{},True,logs.append)
            self.assertFalse(calls)
            self.assertIn("План переименования",logs[0])
            reserved={"новая таблица.xlsx","новая таблица (1).xlsx"}
            policy.rename_group("Новая таблица.xlsx",entries,"secret",reserved,{},False,logs.append)
        self.assertEqual(calls,[("b","Новая таблица (3)"),("c","Новая таблица (4)")])
        self.assertIn("новая таблица (4).xlsx",reserved)

    def test_link_export_names_rename_native_title_not_html(self):
        docs={i:self.item(i) for i in ("a","b")}
        calls=[]
        with patch.object(policy,"metadata",side_effect=lambda token,i:docs[i]),patch.object(policy,"raw_name_taken",return_value=False),patch.object(policy,"request",side_effect=lambda token,ident,name,query:(calls.append(name) or dict(id=ident,name=name))):
            policy.rename_group("Новая таблица.link.html",[dict(ID="a"),dict(ID="b")],"token",set(),{},False,lambda _:None)
        self.assertEqual(calls,["Новая таблица (1)"])

    def test_distinct_parents_and_unrenameable_skip(self):
        docs={"a":self.item("a",parent="p1"),"b":self.item("b",parent="p2")}
        logs=[]
        with patch.object(policy,"metadata",side_effect=lambda token,i:docs[i]),patch.object(policy,"request") as req:
            policy.rename_group("Новая таблица.xlsx",[dict(ID="a"),dict(ID="b")],"token",set(),{},False,logs.append)
            req.assert_not_called()
        self.assertIn("разные родительские папки",logs[0])

    def test_policy_denial_only_valid_file_paths(self):
        def event(obj,msg):
            return dict(level="error",object=obj,msg=msg)
        deny="Failed to copy: googleapi: Error 403 cannotDownloadAbusiveFile"
        self.assertEqual(policy.blocked_object(event("dir/один [1].apk",deny)),"dir/один [1].apk")
        for path in ("../bad","/root","RCLONE_TEST","sub/RCLONE_TEST","dir/","a\\b"):
            self.assertIsNone(policy.blocked_object(event(path,deny)))
        for msg in ("403 Forbidden","downloadQuotaExceeded","insufficientFilePermissions","connection reset","Failed to copy: disk full"):
            self.assertIsNone(policy.blocked_object(event("a.apk",msg)))

if __name__=="__main__":
    unittest.main()
