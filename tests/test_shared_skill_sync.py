"""Shared entries remain executable through their intact sources and undo safely."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from main import Api
from skillhub.infrastructure.config_repository import ConfigRepository
from skillhub.infrastructure.skill_reference import REFERENCE_MANIFEST


ROOT = Path(__file__).resolve().parents[1]


class SharedSkillSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        storage = mock.patch("skillhub.infrastructure.sync_backups.USER_DATA_DIR", str(self.root / "app-data"))
        storage.start()
        self.addCleanup(storage.stop)
        self.library = self.root / "主技能库 with spaces"
        self.project = self.root / "项目"
        self.library.mkdir()
        self.project.mkdir()
        self.skill = self.library / "demo"
        self.write(self.skill / "SKILL.md", '---\nname: demo\ndescription: Draw a report.\nmetadata:\n  version: "1.2"\n---\n# Original workflow\n')
        self.write(self.skill / "scripts" / "run.py", "print('source script')\n")
        self.write(self.skill / "templates" / "icon.svg", "<svg/>\n")
        self.write(self.skill / "LICENSE", "Sample license\n")
        self.write(self.skill / "agents" / "openai.yaml", "policy:\n  allow_implicit_invocation: false\n")
        self.repository = ConfigRepository(str(self.root / "config.json"), str(self.root), ("codex",))
        self.api = Api.__new__(Api)
        for key, value in {**self.repository.defaults(), "deepseek_api_key": "", "api_base": "https://example.invalid/v1"}.items():
            setattr(self.api, key, value)
        self.api.skills_dir = str(self.library)
        self.api.projects = [{"name": "项目", "path": str(self.project), "sync_mode": "reference"}]
        self.api._config_repository = lambda: self.repository
        self.api._load_skill_collections = lambda: {"collections": []}
        self.api._load_display_localizations = lambda: {}
        self.api._codex_global_skill_state = lambda *args: {}
        self.api._remember_sync_result = lambda *args: None
        # Most cases exercise a large package without creating thousands of fixtures.
        threshold = mock.patch("skillhub.presentation.api.project_sync.LARGE_SKILL_FILE_COUNT", 4)
        threshold.start()
        self.addCleanup(threshold.stop)

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def apply(self):
        preview = self.api.preview_sync(str(self.project), ["demo"])
        self.assertNotIn("error", preview)
        result = self.api.sync_skills(str(self.project), ["demo"], preview_token=preview["plan_token"])
        self.assertTrue(result.get("ok"), result)
        return preview

    def manifest(self):
        return json.loads((self.project / ".agent" / ".skill-hub" / "manifest.json").read_text(encoding="utf-8"))

    def test_reference_records_location_version_and_leaves_resources_in_source(self):
        original = (self.skill / "SKILL.md").read_bytes()
        preview = self.apply()
        target = self.project / ".agent" / "skills" / "demo"
        text = (target / "SKILL.md").read_text(encoding="utf-8")
        record = json.loads((target / REFERENCE_MANIFEST).read_text(encoding="utf-8"))
        self.assertIn(str(self.skill).replace("\\", "\\\\"), text)
        self.assertEqual(record["source_version"], "1.2")
        self.assertEqual(record["source_root"], str(self.skill))
        self.assertFalse((target / "templates").exists())
        self.assertFalse((target / "scripts").exists())
        self.assertEqual((target / "agents" / "openai.yaml").read_bytes(), (self.skill / "agents" / "openai.yaml").read_bytes())
        self.assertEqual((self.skill / "SKILL.md").read_bytes(), original)
        self.assertEqual(preview["shared_skills"][0]["project_file_count"], 4)
        self.assertEqual(self.api.get_project(str(self.project))["skills_status"]["demo"], "synced")
        self.assertEqual(self.api.preview_sync(str(self.project), ["demo"])["summary"]["modify"], 0)

    def test_small_package_is_fully_copied_despite_legacy_reference_setting(self):
        with mock.patch("skillhub.presentation.api.project_sync.LARGE_SKILL_FILE_COUNT", 2000):
            preview = self.apply()
        self.assertEqual(preview["shared_skills"], [])
        self.assertTrue((self.project / ".agent" / "skills" / "demo" / "templates" / "icon.svg").is_file())

    def test_large_package_automatically_shared_despite_legacy_full_setting(self):
        self.api.projects[0]["sync_mode"] = "full"
        self.assertEqual(len(self.apply()["shared_skills"]), 1)

    def test_file_count_equal_to_threshold_still_gets_a_full_copy(self):
        with mock.patch("skillhub.presentation.api.project_sync.LARGE_SKILL_FILE_COUNT", 5):
            preview = self.apply()
        self.assertEqual(preview["shared_skills"], [])

    def test_mixed_selection_copies_small_skill_and_shares_only_large_skill(self):
        small = self.library / "small"
        self.write(small / "SKILL.md", "---\nname: small\ndescription: Small skill\n---\n# Small\n")
        self.write(small / "scripts" / "run.py", "print('small')\n")
        preview = self.api.preview_sync(str(self.project), ["demo", "small"])
        self.assertEqual([item["filename"] for item in preview["shared_skills"]], ["demo"])
        result = self.api.sync_skills(str(self.project), ["demo", "small"], preview_token=preview["plan_token"])
        self.assertTrue(result["ok"])
        self.assertTrue((self.project / ".agent/skills/small/scripts/run.py").is_file())
        self.assertFalse((self.project / ".agent/skills/demo/scripts/run.py").exists())

    def test_existing_small_shared_entry_returns_to_full_copy_automatically(self):
        self.apply()
        with mock.patch("skillhub.presentation.api.project_sync.LARGE_SKILL_FILE_COUNT", 2000):
            preview = self.apply()
        self.assertEqual(preview["shared_skills"], [])
        self.assertFalse((self.project / ".agent/skills/demo" / REFERENCE_MANIFEST).exists())
        self.assertTrue((self.project / ".agent/skills/demo/scripts/run.py").is_file())

    def test_resource_change_invalidates_review_and_status_even_when_entry_unchanged(self):
        self.apply()
        preview = self.api.preview_sync(str(self.project), ["demo"])
        (self.skill / "templates" / "icon.svg").write_text("<svg>changed</svg>", encoding="utf-8")
        self.assertEqual(self.api.get_project(str(self.project))["skills_status"]["demo"], "out_of_sync")
        result = self.api.sync_skills(str(self.project), ["demo"], preview_token=preview["plan_token"])
        self.assertTrue(result["requires_confirmation"])

    def test_repeated_previews_reuse_asset_hashes_but_apply_hashes_sources_fresh(self):
        self.api.preview_sync(str(self.project), ["demo"])
        asset = self.skill / "templates" / "icon.svg"
        real_open = open
        reads = []
        def observe(path, *args, **kwargs):
            if os.fspath(path) == str(asset) and args and args[0] == "rb":
                reads.append(path)
            return real_open(path, *args, **kwargs)
        with mock.patch("builtins.open", side_effect=observe):
            preview = self.api.preview_sync(str(self.project), ["demo"])
            self.assertEqual(reads, [])
            result = self.api.sync_skills(str(self.project), ["demo"], preview_token=preview["plan_token"])
        self.assertTrue(result["ok"])
        self.assertEqual(len(reads), 1)

    def test_source_removed_or_library_moved_reports_out_of_sync(self):
        self.apply()
        self.skill.rename(self.library / "renamed")
        self.assertEqual(self.api.get_project(str(self.project))["skills_status"]["demo"], "out_of_sync")
        preview = self.api.preview_sync(str(self.project), ["demo"])
        self.assertIn("source unavailable", preview["error"])
        self.assertTrue((self.project / ".agent" / "skills" / "demo" / "SKILL.md").exists())

    def test_full_to_reference_preserves_user_edits_and_undo_restores_full_copy(self):
        with mock.patch("skillhub.presentation.api.project_sync.LARGE_SKILL_FILE_COUNT", 2000):
            self.apply()
        target = self.project / ".agent" / "skills" / "demo"
        self.write(target / "templates" / "icon.svg", "user edited icon")
        preview = self.apply()
        self.assertEqual(preview["skill_summary"]["delete"], 0)
        self.assertEqual((target / "templates" / "icon.svg").read_text(), "user edited icon")
        self.assertFalse((target / "scripts" / "run.py").exists())
        self.assertTrue(self.api.undo_last_sync(str(self.project))["ok"])
        self.assertTrue((target / "scripts" / "run.py").is_file())
        self.assertFalse((target / REFERENCE_MANIFEST).exists())
        self.assertEqual(self.manifest()["sync_mode"], "auto")

    def test_source_change_during_apply_rolls_back_project_files(self):
        write = self.api._write_sync_target
        def change_source(target, spec):
            write(target, spec)
            (self.skill / "templates" / "icon.svg").write_text("changed during apply", encoding="utf-8")
        with mock.patch.object(self.api, "_write_sync_target", side_effect=change_source):
            result = self.api.sync_skills(str(self.project), ["demo"])
        self.assertIn("error", result)
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertFalse((self.project / ".agent" / "skills" / "demo" / "SKILL.md").exists())

    def test_project_order_survives_reload_without_losing_metadata(self):
        other = {"name": "other", "path": str(self.root / "other"), "custom": "keep"}
        self.api.projects.append(other)
        self.assertTrue(self.api.reorder_projects([other["path"], str(self.project)])["ok"])
        saved = self.repository.load()["projects"]
        self.assertEqual([item["path"] for item in saved], [other["path"], str(self.project)])
        self.assertEqual(saved[0]["custom"], "keep")
        self.assertIn("error", self.api.reorder_projects([str(self.project), str(self.project)]))
        self.assertIn("error", self.api.reorder_projects([str(self.project)]))
        before = list(self.api.projects)
        with mock.patch.object(self.repository, "save", return_value=False):
            self.assertIn("error", self.api.reorder_projects([str(self.project), other["path"]]))
        self.assertEqual(self.api.projects, before)


if __name__ == "__main__":
    unittest.main()
