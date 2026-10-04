"""Tests for config.py — path resolution and constants."""
import os
import sys
import unittest
from unittest.mock import patch


class TestGetBaseDir(unittest.TestCase):
    def test_returns_string(self):
        import config
        result = config.get_base_dir()
        self.assertIsInstance(result, str)

    def test_returns_existing_directory(self):
        import config
        result = config.get_base_dir()
        self.assertTrue(os.path.isdir(result), f"BASE_DIR does not exist: {result}")

    def test_not_frozen_returns_file_dir(self):
        """In dev (non-frozen) mode, BASE_DIR should be the project root."""
        import config
        # sys.frozen is not set in test environment
        self.assertFalse(getattr(sys, 'frozen', False))
        expected = os.path.dirname(os.path.abspath(config.__file__))
        self.assertEqual(config.BASE_DIR, expected)

    def test_frozen_returns_executable_dir(self):
        """In frozen mode, get_base_dir() should return the directory of the executable."""
        import config
        with patch.object(sys, 'frozen', True, create=True), \
             patch.object(sys, 'executable', os.path.join("mock", "dir", "app.exe")):
            self.assertEqual(config.get_base_dir(), os.path.join("mock", "dir"))

    def test_derived_paths_are_absolute(self):
        import config
        for path in [config.DATA_DIR, config.DB_PATH, config.DB_BACKUP_DIR,
                     config.CASES_DIR, config.EVAL_DIR, config.INTERVIEW_BANKS_DIR]:
            self.assertTrue(os.path.isabs(path), f"Expected absolute path: {path}")

    def test_db_path_ends_with_db(self):
        import config
        self.assertTrue(config.DB_PATH.endswith(".db"))

    def test_case_systems_list(self):
        import config
        for track in ("foundations", "drills", "chart_drills"):
            self.assertIn(track, config.CASE_SYSTEMS)
        self.assertEqual(config.CASE_COACHING_TRACKS + config.CASE_BODY_SYSTEMS,
                         config.CASE_SYSTEMS)
        self.assertEqual(len(config.CASE_BODY_SYSTEMS), 25,
                         "25 body systems mirrored from the Android catalogue (CON-01)")
        self.assertEqual(len(config.CASE_SYSTEMS), 28)
        self.assertEqual(len(set(config.CASE_SYSTEMS)), len(config.CASE_SYSTEMS))

    def test_every_case_system_has_a_content_folder(self):
        """A system listed but not shipped would show an empty picker entry."""
        import config
        for system in config.CASE_SYSTEMS:
            path = os.path.join(config.CASES_DIR, system)
            self.assertTrue(os.path.isdir(path), f"no case folder for system '{system}'")
            self.assertTrue([n for n in os.listdir(path) if n.endswith(".json")],
                            f"case folder '{system}' ships no cases")

    def test_case_system_categories_reference_known_systems(self):
        import config
        for label, members in config.CASE_SYSTEM_CATEGORIES:
            self.assertTrue(label)
            for member in members:
                self.assertIn(member, config.CASE_BODY_SYSTEMS,
                              f"category '{label}' names unknown system '{member}'")
        grouped = {m for _label, members in config.CASE_SYSTEM_CATEGORIES for m in members}
        self.assertEqual(grouped, set(config.CASE_BODY_SYSTEMS),
                         "every body system must appear in at least one category")

    def test_window_size_format(self):
        import config
        parts = config.WINDOW_SIZE.split("x")
        self.assertEqual(len(parts), 2)
        width, height = int(parts[0]), int(parts[1])
        self.assertGreater(width, 600)
        self.assertGreater(height, 400)

    def test_max_backups_positive_int(self):
        import config
        self.assertIsInstance(config.MAX_DB_BACKUPS, int)
        self.assertGreater(config.MAX_DB_BACKUPS, 0)


if __name__ == "__main__":
    unittest.main()
