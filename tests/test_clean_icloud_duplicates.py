"""Protect source files during automatic iCloud cleanup."""
import contextlib
import importlib.util
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1]/"scripts/clean_icloud_duplicates.py"
SPEC = importlib.util.spec_from_file_location("icloud_cleanup", SCRIPT)
CLEANUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLEANUP)


class AutomaticCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def write(self, name, content):
        path = self.root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def run_cleanup(self, *options):
        argv = [str(SCRIPT), "--root", str(self.root), *options]
        with patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
            return CLEANUP.main()

    def test_identical_only_preserves_conflicts_and_tracked_files(self):
        self.write("report.txt", "original")
        duplicate = self.write("report 2.txt", "original")
        conflict = self.write("report 3.txt", "new work")
        tracked = self.write("report 4.txt", "original")
        standalone = self.write("orphan 2.txt", "standalone")
        ordinary = self.write("report_2.txt", "original")
        cache = self.write("build.nosync/report 2.txt", "original")
        self.write("build.nosync/report.txt", "original")
        subprocess.run(["git", "-C", str(self.root), "add", tracked.name], check=True)
        moved = []

        def trash(path):
            moved.append(path)
            path.unlink()
            return "test Trash"

        with patch.object(CLEANUP, "move_to_trash", side_effect=trash):
            self.assertEqual(self.run_cleanup("--apply", "--identical-only"), 0)
        self.assertEqual(moved, [duplicate])
        for kept in (conflict, tracked, standalone, ordinary, cache, self.root/"report.txt"):
            self.assertTrue(kept.exists(), kept)
        self.assertEqual(conflict.read_text(), "new work")

    def test_dry_run_does_not_move_files(self):
        self.write("config.toml", "config")
        duplicate = self.write("config 2.toml", "config")
        with patch.object(CLEANUP, "move_to_trash") as trash:
            self.assertEqual(self.run_cleanup("--identical-only"), 0)
            trash.assert_not_called()
        self.assertTrue(duplicate.exists())

    def test_removal_failure_is_reported(self):
        self.write("config.toml", "config")
        duplicate = self.write("config 2.toml", "config")
        with patch.object(CLEANUP, "move_to_trash", side_effect=OSError("Trash unavailable")):
            self.assertEqual(self.run_cleanup("--apply", "--identical-only"), 1)
        self.assertTrue(duplicate.exists())

    def test_no_duplicates_succeeds(self):
        self.write("report.txt", "original")
        self.assertEqual(self.run_cleanup("--apply", "--identical-only"), 0)

    def test_trash_name_collisions_do_not_overwrite_copies(self):
        sources = [self.write(f"folder{i}/config 2.toml", str(i)) for i in range(3)]
        with patch.object(CLEANUP, "_send2trash", None), patch.object(Path, "home", return_value=self.root), \
                patch.object(CLEANUP, "datetime") as clock:
            clock.now.return_value.strftime.return_value = "20261210-120000"
            for source in sources:
                CLEANUP.move_to_trash(source)
        trashed = list((self.root/".Trash").iterdir())
        self.assertEqual(len(trashed), 3)
        self.assertEqual({p.read_text() for p in trashed}, {"0", "1", "2"})


if __name__ == "__main__":
    unittest.main()
