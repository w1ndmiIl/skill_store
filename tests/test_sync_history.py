"""Central undo archives and paged reports retain recoverability without bulk diffs."""

import hashlib
import json
from pathlib import Path
import unittest
from unittest import mock
import zipfile

import test_shared_skill_sync as shared
from skillhub.presentation.api.workspace_state import WorkspaceStateApiMixin


class SyncHistoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = shared.SharedSkillSyncTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.api = self.fixture.api
        self.project = self.fixture.project
        self.appdata = self.fixture.root / "app-data"
        patch = mock.patch("skillhub.presentation.api.workspace_state.USER_DATA_DIR", str(self.appdata))
        patch.start()
        self.addCleanup(patch.stop)

    def legacy(self):
        token = "a" * 32
        root = self.project / ".agent/.skill-hub/backups" / token
        self.fixture.write(root / "files/0000.bak", "before\n")
        self.fixture.write(self.project / "notes.txt", "after\n")
        change = {"path": "notes.txt", "action": "modify", "backup": "files/0000.bak",
                  "before_hash": hashlib.md5((root / "files/0000.bak").read_bytes()).hexdigest(),
                  "after_hash": hashlib.md5((self.project / "notes.txt").read_bytes()).hexdigest()}
        transaction = {"id": token, "created_at": "now", "had_manifest": False,
                       "previous_manifest": {}, "changes": [change]}
        self.fixture.write(root / "transaction.json", json.dumps(transaction))
        self.fixture.write(self.project / ".agent/.skill-hub/last-transaction.json", json.dumps({"id": token}))
        return root, transaction

    def test_new_backups_are_one_archive_outside_project_and_undo_restores_contents(self):
        with mock.patch("skillhub.presentation.api.project_sync.LARGE_SKILL_FILE_COUNT", 2000):
            self.fixture.apply()
        self.fixture.apply()
        paths = self.api._sync_state_paths(str(self.project))
        pointer = json.loads(Path(paths["last_transaction"]).read_text(encoding="utf-8"))
        archive_root = Path(paths["backups"]) / pointer["id"]
        self.assertFalse((self.project / ".agent/.skill-hub/backups").exists())
        self.assertEqual(sorted(p.name for p in archive_root.iterdir()), ["files.zip", "transaction.json"])
        with zipfile.ZipFile(archive_root / "files.zip") as archive:
            self.assertGreater(len(archive.namelist()), 0)
        result = self.api.undo_last_sync(str(self.project))
        self.assertTrue(result["ok"])
        self.assertEqual((self.project / ".agent/skills/demo/scripts/run.py").read_text(), "print('source script')\n")

    def test_legacy_history_migrates_with_verified_contents_and_remains_undoable(self):
        old, transaction = self.legacy()
        result = self.api.migrate_project_sync_history(str(self.project))
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result["removed_project_files"], 2)
        self.assertFalse(old.exists())
        self.assertTrue(self.api.undo_last_sync(str(self.project))["ok"])
        self.assertEqual((self.project / "notes.txt").read_text(), "before\n")

    def test_legacy_history_is_still_readable_without_migration(self):
        self.legacy()
        self.assertTrue(self.api.undo_last_sync(str(self.project))["ok"])
        self.assertEqual((self.project / "notes.txt").read_text(), "before\n")

    def test_bad_legacy_backup_is_not_removed(self):
        old, _ = self.legacy()
        (old / "files/0000.bak").write_text("changed backup", encoding="utf-8")
        result = self.api.migrate_project_sync_history(str(self.project))
        self.assertIn("error", result)
        self.assertTrue((old / "files/0000.bak").exists())
        self.assertTrue((old / "transaction.json").exists())

    def test_unrecognized_history_files_are_preserved(self):
        old, _ = self.legacy()
        (old / "personal.txt").write_text("preserve", encoding="utf-8")
        self.assertIn("error", self.api.migrate_project_sync_history(str(self.project)))
        self.assertTrue((old / "personal.txt").is_file())

    def test_large_reports_never_generate_eager_diffs_and_pages_are_bounded(self):
        changes = [{"path": f"icons/{index}.svg", "action": "delete"} for index in range(13022)]
        with mock.patch("skillhub.presentation.api.workspace_state.difflib.unified_diff", side_effect=AssertionError("eager diff")):
            WorkspaceStateApiMixin._remember_sync_result(self.api, str(self.project), {"summary": {"delete": 13022}, "changes": changes},
                                                        {"id": "b" * 32, "created_at": "now", "changes": []}, "")
        report = self.api.get_last_sync_result()["report"]
        self.assertEqual(len(report["changes"]), 100)
        self.assertEqual(report["total_changes"], 13022)
        self.assertLess(len(json.dumps(report)), 40000)
        next_page = self.api.get_last_sync_result(report["next_offset"], 100, report["transaction_id"])["report"]
        self.assertEqual(next_page["changes"][0]["path"], "icons/100.svg")
        self.assertIn("error", self.api.get_last_sync_result(100, 100, "stale"))

    def test_diffs_load_on_demand_and_reject_files_changed_after_sync(self):
        root, transaction = self.legacy()
        preview = {"summary": {"modify": 1}, "changes": [{"path": "notes.txt", "action": "modify"}]}
        WorkspaceStateApiMixin._remember_sync_result(self.api, str(self.project), preview, transaction, str(root))
        self.assertNotIn("diff", self.api.get_last_sync_result()["report"]["changes"][0])
        detail = self.api.get_sync_change_detail(transaction["id"], "notes.txt")
        self.assertIn("-before", detail["diff"])
        self.assertIn("+after", detail["diff"])
        (self.project / "notes.txt").write_text("new user edit", encoding="utf-8")
        self.assertIn("error", self.api.get_sync_change_detail(transaction["id"], "notes.txt"))


if __name__ == "__main__":
    unittest.main()
