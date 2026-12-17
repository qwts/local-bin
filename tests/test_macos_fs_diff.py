import contextlib
import os
from pathlib import Path
import runpy
import sqlite3
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "utils" / "macos-fs-diff"


class StartupVolumeTests(unittest.TestCase):
    def setUp(self):
        self.traverse = runpy.run_path(str(SCRIPT))["traverse"]
        # The running Mac may report one device ID for both startup volumes.
        # Use distinct IDs to exercise the boundary in either environment.
        self.devices = {
            "/": 1,
            "/System": 1,
            "/System/Volumes": 1,
            "/System/Volumes/Data": 2,
            "/System/Volumes/Data/Applications": 2,
            "/Applications": 2,
            "/Applications/Test.app": 2,
            "/Library": 2,
            "/Users": 2,
            "/Users/test": 2,
            "/Users/test/Snapshots": 2,
            "/Users/test/other-mount": 3,
            "/Volumes": 2,
            "/Volumes/External": 3,
            "/Volumes/External/file": 3,
        }

    def capture(self, *roots):
        def file_info(path):
            if path not in self.devices:
                raise FileNotFoundError(path)
            return SimpleNamespace(
                st_dev=self.devices[path], st_ino=list(self.devices).index(path) + 1,
                st_mode=stat.S_IFREG if path.endswith("/file") else stat.S_IFDIR,
                st_uid=0, st_gid=0, st_flags=0, st_mtime_ns=0,
                st_ctime_ns=0, st_nlink=1, st_size=0,
            )

        def scandir(directory):
            children = [
                SimpleNamespace(name=os.path.basename(path), stat=lambda *, follow_symlinks, p=path: file_info(p))
                for path in self.devices if path != directory and os.path.dirname(path) == directory
            ]
            return contextlib.nullcontext(children)

        fake_os = SimpleNamespace(**vars(os))
        fake_os.stat = fake_os.lstat = fake_os.fstat = file_info
        fake_os.open = lambda path, flags: path
        fake_os.close = lambda fd: None
        fake_os.scandir = scandir
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE entries (path BLOB PRIMARY KEY, data TEXT);
                CREATE TABLE issues (path BLOB, kind TEXT, detail TEXT);
            """)
            with patch.dict(self.traverse.__globals__, os=fake_os):
                self.traverse(roots, "/Users/test/Snapshots", False, 2, db)
            paths = {os.fsdecode(path) for (path,) in db.execute("SELECT path FROM entries")}
            exclusions = {os.fsdecode(path): detail for path, detail in db.execute(
                "SELECT path,detail FROM issues WHERE kind='excluded'")}
            errors = db.execute("SELECT path,detail FROM issues WHERE kind='error'").fetchall()
        self.assertEqual(errors, [])
        return paths, exclusions

    def test_startup_scan_crosses_data_firmlinks_only(self):
        paths, exclusions = self.capture("/")
        self.assertTrue({"/Applications/Test.app", "/Library", "/Users/test"} <= paths)
        self.assertEqual(exclusions["/Users/test/Snapshots"], "snapshot output")
        self.assertEqual(set(exclusions), {"/Users/test/Snapshots", "/Users/test/other-mount",
                                          "/System/Volumes", "/Volumes"})
        self.assertFalse(any(path.startswith(("/System/Volumes/", "/Volumes/")) for path in paths))

    def test_explicit_external_volume_remains_a_separate_root(self):
        paths, _ = self.capture("/", "/Volumes/External")
        self.assertIn("/Volumes/External/file", paths)

    def test_startup_scan_without_data_mount(self):
        del self.devices["/System/Volumes/Data"]
        paths, exclusions = self.capture("/")
        self.assertIn("/System", paths)
        self.assertIn("/Applications", exclusions)


if __name__ == "__main__":
    unittest.main()
