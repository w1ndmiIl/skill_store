"""Automatic refresh of existing local publications, entirely under a test root."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile

from main import Api
from skillhub.domain.global_targets import CODEX_ADAPTER_MANIFEST, GLOBAL_SKILL_TARGETS
from skillhub.infrastructure.filesystem import get_tree_sha256
from skillhub.infrastructure.global_update_sync import adapter_hash


class GlobalUpdateSyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.library = self.root / "library"
        self.api = Api.__new__(Api)
        self.api.skills_dir = str(self.library)
        self.api.language = "en"
        self.api.global_skill_targets = ["cursor"]
        self.api._global_skill_target_dir_overrides = {
            target: str(self.root / "clients" / target) for target in GLOBAL_SKILL_TARGETS
        }
        self.api._legacy_codex_global_skills_dir_override = str(self.root / "legacy")
        self.write("demo", "before")
        self.descriptor = self.api._codex_global_skill_descriptor("demo")
        self.adapter = Path(self.descriptor["target_adapter_paths"]["codex"])

    def write(self, name, text):
        package = self.library / name
        (package / "rules").mkdir(parents=True, exist_ok=True)
        (package / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Help\ncategory: local\n---\n# {text}\n",
            encoding="utf-8",
        )
        (package / "rules" / "help.txt").write_text(text, encoding="utf-8")

    def publish(self, name="demo"):
        descriptor = self.api._codex_global_skill_descriptor(name)
        target = Path(self.api._global_skill_target_dir("codex")) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        self.api._write_codex_standard_adapter(descriptor)
        self.api._create_codex_global_link(descriptor["codex_link_source"], str(target))
        return target

    def test_refresh_only_requested_managed_target_even_when_defaults_differ(self):
        target = self.publish()
        self.write("other", "untouched")
        other = self.publish("other")
        self.write("demo", "new behavior")
        self.write("other", "new rules")
        inode = os.lstat(target).st_ino
        with mock.patch.object(self.api, "_create_codex_global_link", side_effect=AssertionError):
            results = self.api._sync_updated_global_targets(["demo", "demo", "missing"])
            self.assertEqual(self.api._sync_updated_global_targets(["demo"]), [])
        row, = results
        self.assertEqual((row["status"], row["target"], row["names"]), ("synced", "Codex", ["demo"]))
        self.assertEqual(row["path"], str(target))
        self.assertEqual(os.lstat(target).st_ino, inode)
        rendered = (target / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("new behavior", rendered)
        self.assertNotIn("category:", rendered)
        self.assertEqual((target / "rules" / "help.txt").read_bytes(), b"new behavior")
        self.assertEqual((other / "rules" / "help.txt").read_bytes(), b"untouched")
        self.assertFalse((self.root / "clients" / "cursor").exists())
        self.assertFalse(Path(self.api._claude_desktop_export_root()).exists())

    def test_user_edits_extra_assets_and_unverified_legacy_manifests_are_preserved(self):
        target = self.publish()
        self.write("demo", "new version")
        extra = target / "local.note"
        extra.write_bytes(b"my note")
        row, = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual(row["status"], "review")
        self.assertEqual(extra.read_bytes(), b"my note")
        extra.unlink()
        record = target / CODEX_ADAPTER_MANIFEST
        original = json.loads(record.read_text(encoding="utf-8"))
        for patch in ({"adapter_hash": None}, {"source": "different"}, {"target": "other"}):
            with self.subTest(patch=patch):
                record.write_text(json.dumps({**original, **patch}), encoding="utf-8")
                row, = self.api._sync_updated_global_targets(["demo"])
                self.assertEqual(row["status"], "review")
                self.assertEqual((target / "rules" / "help.txt").read_bytes(), b"before")
        record.write_text(json.dumps(original), encoding="utf-8")
        (target / "rules" / "help.txt").write_bytes(b"custom")
        row, = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual(row["status"], "review")
        self.assertEqual((target / "rules" / "help.txt").read_bytes(), b"custom")

    def test_edit_during_render_is_detected_before_swap(self):
        target = self.publish()
        self.write("demo", "new behavior")
        render = self.api._write_codex_standard_adapter

        def edit_target(*args, **kwargs):
            result = render(*args, **kwargs)
            (target / "SKILL.md").write_bytes(b"manual change during rendering")
            return result

        with mock.patch.object(self.api, "_write_codex_standard_adapter", side_effect=edit_target):
            row, = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual(row["status"], "review")
        self.assertEqual((target / "SKILL.md").read_bytes(), b"manual change during rendering")

    def test_disabled_and_conflicting_targets_are_never_enabled_or_removed(self):
        target = self.publish()
        self.write("demo", "new behavior")
        if target.is_symlink():
            target.unlink()
        else:
            target.rmdir()  # Windows junction under the isolated clients directory.
        self.assertEqual(self.api._sync_updated_global_targets(["demo"]), [])
        self.assertFalse(target.exists())
        target.mkdir()
        (target / "SKILL.md").write_bytes(b"manual installation")
        row, = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual(row["status"], "review")
        self.assertEqual((target / "SKILL.md").read_bytes(), b"manual installation")
        self.assertEqual((self.adapter / "rules" / "help.txt").read_bytes(), b"before")

    def test_manual_resource_link_is_preserved_while_an_independent_target_updates(self):
        target = self.publish()
        self.api._write_claude_desktop_export(self.descriptor)
        outside = self.root / "private"
        outside.mkdir()
        (outside / "note.txt").write_bytes(b"keep")
        link = target / "rules" / "external"
        self.api._create_codex_global_link(str(outside), str(link))
        self.write("demo", "new behavior")
        rows = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual([(row["target"], row["status"]) for row in rows],
                         [("Codex", "review"), ("Claude Desktop", "synced")])
        self.assertEqual((link / "note.txt").read_bytes(), b"keep")
        self.assertEqual((target / "rules" / "help.txt").read_bytes(), b"before")

    def test_local_export_refresh_rolls_back_all_files_and_never_overwrites_a_modified_zip(self):
        self.api._write_claude_desktop_export(self.descriptor)
        export = Path(self.api._claude_desktop_export_root())
        package, manifest = export / "demo.zip", export / "demo.json"
        view = Path(self.descriptor["target_adapter_paths"]["claude_desktop"])
        before = (package.read_bytes(), manifest.read_bytes(), adapter_hash(view))
        self.write("demo", "new behavior")
        replace = os.replace

        def fail_manifest(source, destination):
            if Path(destination) == manifest and Path(source).parent.name.startswith(".refresh-"):
                raise PermissionError("locked")
            replace(source, destination)

        with mock.patch("os.replace", side_effect=fail_manifest):
            row, = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual(row["status"], "error")
        self.assertEqual((package.read_bytes(), manifest.read_bytes(), adapter_hash(view)), before)
        row, = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual(row["status"], "synced")
        self.assertEqual(row["path"], str(package))
        with ZipFile(package) as z:
            self.assertEqual(z.read("demo/rules/help.txt"), b"new behavior")
        record = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertTrue(record["manual_install"])
        self.assertEqual(record["package_hash"], get_tree_sha256(package))
        self.write("demo", "third version")
        package.write_bytes(b"my own zip")
        row, = self.api._sync_updated_global_targets(["demo"])
        self.assertEqual(row["status"], "review")
        self.assertEqual(package.read_bytes(), b"my own zip")
        self.assertEqual((view / "rules" / "help.txt").read_bytes(), b"new behavior")
        self.assertFalse(list(self.library.rglob("*.bak")))


if __name__ == "__main__":
    unittest.main()
