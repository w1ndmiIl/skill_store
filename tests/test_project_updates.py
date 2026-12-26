"""An upstream refresh must never double as a general project sync."""

import json
from pathlib import Path
import shutil
import unittest
from unittest import mock

import test_shared_skill_sync as shared


class ProjectUpdateTests(unittest.TestCase):
    def setUp(self):
        self.fixture = shared.SharedSkillSyncTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.api = self.fixture.api
        self.library = self.fixture.library
        self.project = self.fixture.project
        self.destination = self.project / ".agent/skills"
        self.index = self.project / "AGENTS.md"
        self.manifest = self.project / ".agent/.skill-hub/manifest.json"

    def skill(self, name, version="old"):
        file = self.library / (name if name.endswith(".md") else name + "/SKILL.md")
        self.fixture.write(file, f"---\nname: {name}\ndescription: {name} {version}\n---\n\n# {version}\n")
        return file

    def install(self, *names):
        result = self.api.sync_skills(str(self.project), list(names))
        self.assertTrue(result.get("ok"), result)

    def test_targeted_update_and_undo_preserve_missing_sources_and_unrelated_work(self):
        for name in ("a", "b", "missing", "new"):
            self.skill(name)
        self.fixture.write(self.library / "a/removed.txt", "old")
        self.install("a", "b", "missing", "demo")
        # The project has unavailable full and shared sources, and an unrelated
        # local edit. A normal sync would remove or rewrite these files.
        (self.library / "missing").rename(self.fixture.root / "absent")
        self.fixture.skill.rename(self.fixture.root / "gone-shared")
        (self.library / "a/removed.txt").unlink()
        self.fixture.write(self.library / "a/added.txt", "new")
        self.skill("a", "new")
        self.skill("b", "new")
        self.fixture.write(self.destination / "b/SKILL.md", "local b")
        self.fixture.write(self.destination / "a/custom.txt", "unmanaged")
        self.fixture.write(self.destination / "personal.md", "personal")
        original = self.fixture.manifest()
        original["custom"] = {"keep": True}
        original["preserved_files"] = {".agent/skills/personal.md": {"owner": "mine", "hash": "saved"}}
        self.manifest.write_text(json.dumps(original), encoding="utf-8")
        index = b"Owner preface\r\n" + self.index.read_bytes().replace(b"\n", b"\r\n") + b"\r\nOwner notes"
        self.index.write_bytes(index)

        result = self.api._sync_updated_projects(["a", "new"])
        self.assertEqual([(r["status"], r["names"]) for r in result], [("synced", ["a"])])
        self.assertEqual(self.index.read_bytes(), index.replace(b"a old", b"a new"))
        self.assertFalse((self.destination / "a/removed.txt").exists())
        self.assertEqual((self.destination / "a/added.txt").read_text(), "new")
        self.assertEqual((self.destination / "b/SKILL.md").read_text(), "local b")
        self.assertEqual((self.destination / "a/custom.txt").read_text(), "unmanaged")
        self.assertEqual((self.destination / "personal.md").read_text(), "personal")
        self.assertFalse((self.destination / "new").exists())
        current = self.fixture.manifest()
        for key in ("enabled_skills", "custom", "preserved_files", "references"):
            self.assertEqual(current[key], original[key])
        for path, record in original["files"].items():
            if record["owner"] not in ("a", "__agents_index__"):
                self.assertEqual(current["files"][path], record)
                self.assertTrue((self.project / path).is_file())
        self.assertEqual(self.api._sync_updated_projects(["a"]), [])
        self.assertTrue(self.api.undo_last_sync(str(self.project))["ok"])
        self.assertEqual(self.fixture.manifest(), original)
        self.assertEqual(self.index.read_bytes(), index)
        self.assertEqual((self.destination / "a/removed.txt").read_text(), "old")
        self.assertFalse((self.destination / "a/added.txt").exists())

    def test_shared_package_updates_entry_and_keeps_assets_at_source(self):
        self.fixture.apply()
        original = self.fixture.manifest()
        self.fixture.write(self.fixture.skill / "templates/icon.svg", "<svg>new</svg>")
        rows = self.api._sync_updated_projects(["demo"])
        self.assertEqual([r["status"] for r in rows], ["synced"])
        current = self.fixture.manifest()
        self.assertEqual(current["files"].keys(), original["files"].keys())
        self.assertNotEqual(current["references"]["demo"]["source_hash"], original["references"]["demo"]["source_hash"])
        self.assertFalse((self.destination / "demo/templates").exists())
        self.assertEqual(self.api.get_project(str(self.project))["skills_status"]["demo"], "synced")

    def test_collection_refresh_only_touches_active_managed_members_and_preserves_user_edits(self):
        names = ["one", "two", "off", "never", "dual", "missing"]
        for name in names:
            self.skill(name)
        self.install("one", "two", "off", "dual", "missing")
        self.fixture.write(self.destination / "two/SKILL.md", "local")
        (self.destination / "missing/SKILL.md").unlink()
        for name in names:
            self.skill(name, "new")
        self.api._load_skill_collections = lambda: {"collections": [{
            "id": "pack", "members": names, "enabled_members": [n for n in names if n != "off"],
        }]}
        self.api._codex_global_skill_state = lambda name: {
            "global_target_states": [{"kind": "link", "id": "codex", "label": "Codex", "enabled": name == "dual"}]
        }
        rows = self.api._sync_updated_projects(["@collection:pack"])
        self.assertEqual({r["status"]: r["names"] for r in rows}, {
            "review": ["dual", "missing", "two"], "synced": ["one"],
        })
        for name in ("off", "dual"):
            self.assertIn(name + " old", (self.destination / name / "SKILL.md").read_text())
        self.assertEqual((self.destination / "two/SKILL.md").read_text(), "local")
        self.assertFalse((self.destination / "missing/SKILL.md").exists())
        self.assertFalse((self.destination / "never").exists())
        self.assertIn("one new", (self.destination / "one/SKILL.md").read_text())

    def test_local_index_edits_and_unmanaged_destination_require_review(self):
        for name in ("a", "b", "c.md"):
            self.skill(name)
        self.install("a", "b", "c.md")
        self.index.write_bytes(self.index.read_bytes().replace(b"a old", b"hand edited row"))
        self.fixture.write(self.destination / "b/extra.txt", "local")
        self.fixture.write(self.library / "b/extra.txt", "local")
        for name in ("a", "b", "c.md"):
            self.skill(name, "new")
        rows = self.api._sync_updated_projects(["a", "b", "c.md"])
        self.assertEqual({r["status"]: r["names"] for r in rows}, {
            "review": ["a", "b"], "synced": ["c.md"],
        })
        self.assertIn(b"hand edited row", self.index.read_bytes())
        self.assertIn(b"c.md new", self.index.read_bytes())
        self.assertIn("a old", (self.destination / "a/SKILL.md").read_text())
        self.assertIn("b old", (self.destination / "b/SKILL.md").read_text())
        self.assertNotIn(".agent/skills/b/extra.txt", self.fixture.manifest()["files"])
        # A second refresh must still regard the preserved custom row as edited.
        self.assertEqual(self.api._sync_updated_projects(["a"])[0]["status"], "review")
        self.assertIn(b"hand edited row", self.index.read_bytes())

    def test_project_failure_rolls_back_and_unregistered_copies_are_left_alone(self):
        self.skill("a")
        self.install("a")
        other = self.fixture.root / "other"
        unmanaged = self.fixture.root / "manual"
        shutil.copytree(self.project, other)
        shutil.copytree(self.destination, unmanaged / ".agent/skills")
        for project in (other, unmanaged):
            self.api.projects.append({"name": project.name, "path": str(project)})
        self.skill("a", "new")
        write = self.api._write_sync_target

        def fail_index(target, spec):
            if Path(target) == self.index:
                raise OSError("simulated failure")
            return write(target, spec)

        original = self.fixture.manifest()
        with mock.patch.object(self.api, "_write_sync_target", side_effect=fail_index):
            result = self.api._sync_updated_projects(["a"])
        self.assertEqual([(row["path"], row["status"]) for row in result], [
            (str(self.project), "error"), (str(other), "synced"),
        ])
        self.assertEqual(self.fixture.manifest(), original)
        for project in (self.project, unmanaged):
            self.assertIn("a old", (project / ".agent/skills/a/SKILL.md").read_text())
        self.assertFalse((unmanaged / ".agent/.skill-hub").exists())
        self.assertIn("a new", (other / ".agent/skills/a/SKILL.md").read_text())
