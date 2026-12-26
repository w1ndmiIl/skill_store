"""Origin labels follow the library, independently of categorization and updates."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from main import Api
from skillhub.infrastructure.update_store import UpdateStore


class OriginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.api = Api.__new__(Api)
        self.api.skills_dir = temp.name
        self.api.language = "zh"
        self.api.projects = []
        self.api._codex_global_skill_state = mock.Mock(return_value={})
        self.api._global_skill_target_dir = lambda key: str(self.root / "fake-targets" / key)
        self.api.ai_display_translation = False

    def make(self, name):
        entry = self.root / name / "SKILL.md"
        entry.parent.mkdir()
        entry.write_text(f"---\nname: {name}\ndescription: Example.\n---\nBody.", "utf-8")
        return entry

    def origins(self):
        return {row["filename"]: row["origin"] for row in self.api.get_skills()}

    def test_creation_and_remote_install_origins_survive_later_edits(self):
        for source in ("created", "ai-generated", "agent-created", "skillhub-catalog",
                       "agent-remote-install", "remote-collection"):
            self.make(source)
            self.api._register_library_entry(source, source=source)
            self.api._register_library_entry(source, source="edited")
        result = self.origins()
        for key in ("created", "ai-generated", "agent-created"):
            self.assertEqual(result[key], "personal")
        for key in ("skillhub-catalog", "agent-remote-install", "remote-collection"):
            self.assertEqual(result[key], "online")

    def test_known_package_and_confirmed_source_without_guessing_by_name(self):
        self.make("standard")
        self.make("linked")
        self.make("similar-name")
        (self.root / "standard/_meta.json").write_text('{"slug":"official","ownerId":"42"}', "utf8")
        self.api.set_skill_update_source("linked", "https://github.com/author/official")
        self.assertEqual(self.origins(), {"linked": "online", "standard": "online", "similar-name": "unknown"})

    def test_only_valid_public_references_are_shown_and_survive_origin_override(self):
        for name in ("repo", "catalog", "untrusted", "broken"):
            self.make(name)
        path = UpdateStore(self.root).path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"sources": {
            "repo": {"url": "https://github.com/example/project/tree/main/skills/reader"},
            "catalog": {"url": "https://skillhub.cn/skills/paper-card"},
            "untrusted": {"url": "https://example.invalid/o/r?private=sensitive"},
            "broken": None,
        }}), "utf8")
        self.api.set_skill_origin("repo", "personal")
        rows = {row["filename"]: row for row in self.api.get_skills()}
        self.assertEqual(rows["repo"]["origin"], "personal")
        self.assertEqual(rows["repo"]["update_source"], "GitHub · example/project")
        self.assertEqual(rows["catalog"]["update_source"], "SkillHub · paper-card")
        for name in ("untrusted", "broken"):
            self.assertNotIn("update_source", rows[name])
        virtual = {"filename": "repo::member.md", "virtual_parent": "repo"}
        self.api._attach_skill_origins([virtual])
        self.assertEqual(virtual["update_source"], rows["repo"]["update_source"])

    def test_correction_and_reset_only_change_labels(self):
        entry = self.make("one")
        original = entry.read_bytes()
        self.api.set_skill_update_source("one", "https://github.com/user/demo")
        source = UpdateStore(self.root).path.read_bytes()
        for setting, result in (("personal", "personal"), ("unknown", "unknown"), ("auto", "online")):
            reply = self.api.set_skill_origin("one", setting)
            self.assertEqual(reply, {"ok": True, "origin": result})
            self.assertEqual(self.origins()["one"], result)
        self.assertEqual(entry.read_bytes(), original)
        self.assertEqual(UpdateStore(self.root).path.read_bytes(), source)

    def test_detected_origins_and_inherited_virtual_members(self):
        folder = self.root / "pack"
        folder.mkdir()
        (folder / "README.md").write_text("# My pack", "utf-8")
        (folder / "child.md").write_text("# Child\nChild skill.", "utf-8")
        key = "pack::child.md"
        self.api._load_skill_collections = lambda: {"collections": [
            {"id": "pack", "kind": "bundle", "members": ["pack", key],
             "bundle_parent": "pack", "member_sources": {key: "child.md"}}]}
        labels = Path(self.api._origin_labels_path())
        labels.parent.mkdir(exist_ok=True)
        labels.write_text(json.dumps({"version": 1, "identified": {"pack": "online"}}), "utf-8")
        self.assertEqual(self.origins()[key], "online")
        self.assertEqual(self.api.set_skill_origin("pack", "personal"), {"ok": True})
        self.assertEqual(self.origins()[key], "personal")
        self.assertEqual(self.api.set_skill_origin(key, "online")["origin"], "online")
        self.assertEqual(self.origins(), {"pack": "personal", key: "online"})

    def test_trashed_skill_keeps_its_own_link_and_correction_when_name_is_reused(self):
        self.make("tool")
        self.api._register_library_entry("tool", source="created")
        url = "https://github.com/author/demo"
        self.api.set_skill_update_source("tool", url)
        self.api.set_skill_origin("tool", "online")
        trash = self.api.delete_skill("tool")
        self.assertTrue(trash.get("ok"), trash)
        self.assertEqual(UpdateStore(self.root).load()["sources"], {})
        self.make("tool")
        self.api._register_library_entry("tool", source="created")
        self.assertEqual(self.origins(), {"tool": "personal"})
        self.assertNotIn("url", self.api.get_skill_updates()["items"][0])
        self.assertTrue(self.api.delete_skill("tool").get("ok"))
        result = self.api.restore_deleted_skill(trash["trash_token"])
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(self.api.get_skill_updates()["items"][0]["url"], url)
        self.assertEqual(self.origins(), {"tool": "online"})
        self.assertEqual(self.api.set_skill_origin("tool", "auto")["origin"], "personal")

    def test_broken_tracking_write_rolls_back_labels_and_skill(self):
        entry = self.make("tool")
        self.api.set_skill_update_source("tool", "https://github.com/author/demo")
        self.api.set_skill_origin("tool", "personal")
        with mock.patch.object(UpdateStore, "save", side_effect=OSError("disk full")):
            result = self.api.delete_skill("tool")
        self.assertTrue(result.get("rolled_back"), result)
        self.assertTrue(entry.exists())
        self.assertEqual(self.origins(), {"tool": "personal"})
        self.assertIn("tool", UpdateStore(self.root).load()["sources"])

    def test_invalid_subpath_or_broken_labels_cannot_be_overwritten(self):
        self.make("local")
        for value in ("../other", "local/SKILL.md", ".skill-hub", "missing"):
            self.assertIn("error", self.api.set_skill_origin(value, "online"))
        self.assertIn("error", self.api.set_skill_origin("local", "anything"))
        labels = Path(self.api._origin_labels_path())
        labels.parent.mkdir(exist_ok=True)
        labels.write_text("{broken", "utf-8")
        self.assertIn("error", self.api.set_skill_origin("local", "online"))
        self.assertEqual(labels.read_text("utf-8"), "{broken")


if __name__ == "__main__":
    unittest.main()
