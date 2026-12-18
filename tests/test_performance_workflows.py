"""Bound scan cost while preserving sync and project read contracts."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from main import Api
from skillhub.presentation.api import library


ROOT = Path(__file__).resolve().parents[1]


class PerformanceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.skills = self.root / "skills"
        self.project = self.root / "project"
        self.other = self.root / "other"
        for directory in (self.skills, self.project, self.other):
            directory.mkdir()
        for index in range(20):
            (self.skills / f"skill-{index}.md").write_text(
                f"---\ntitle: Skill {index}\ndescription: Example {index}\n---\n# Example\n",
                encoding="utf-8",
            )
        # Avoid touching the user's configuration, library, or global targets.
        self.api = Api.__new__(Api)
        self.api.skills_dir = str(self.skills)
        self.api.language = "en"
        self.api.projects = [
            {"name": "project", "path": str(self.project)},
            {"name": "other", "path": str(self.other)},
        ]
        for name, value in (
            ("_load_skill_collections", {"collections": []}),
            ("_load_display_localizations", {}),
            ("_codex_global_skill_state", {}),
        ):
            patcher = mock.patch.object(self.api, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_preview_scans_metadata_once_and_checks_only_selected_global_state(self):
        with (
            mock.patch.object(self.api, "_collect_skills", wraps=self.api._collect_skills) as collect,
            mock.patch.object(library, "parse_markdown_metadata", wraps=library.parse_markdown_metadata) as parse,
        ):
            preview = self.api.preview_sync(str(self.project), ["skill-0.md"])
        self.assertTrue(preview["ok"])
        collect.assert_called_once_with(include_global_state=False)
        self.assertEqual(parse.call_count, 20)
        self.api._codex_global_skill_state.assert_called_once_with("skill-0.md")
        self.assertEqual(preview["summary"]["add"], 2)  # Skill plus AGENTS index

    def test_metadata_only_search_keeps_results_and_avoids_deployment_inspection(self):
        result = self.api._tool_search_skills({"query": "Example 19", "limit": 1})
        self.assertEqual([item["filename"] for item in result["results"]], ["skill-19.md"])
        self.api._codex_global_skill_state.assert_not_called()

    def test_source_edit_after_preview_requires_new_confirmation_without_writing(self):
        preview = self.api.preview_sync(str(self.project), ["skill-0.md"])
        (self.skills / "skill-0.md").write_text("# Changed source\n", encoding="utf-8")
        result = self.api.sync_skills(
            str(self.project), ["skill-0.md"], preview_token=preview["plan_token"]
        )
        self.assertTrue(result["plan_changed"])
        self.assertTrue(result["requires_confirmation"])
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertFalse((self.project / ".agent").exists())

    def test_target_edit_after_preview_is_preserved(self):
        preview = self.api.preview_sync(str(self.project), ["skill-0.md"])
        target = self.project / ".agent" / "skills" / "skill-0.md"
        target.parent.mkdir(parents=True)
        target.write_text("# User edit\n", encoding="utf-8")
        result = self.api.sync_skills(
            str(self.project), ["skill-0.md"], preview_token=preview["plan_token"]
        )
        self.assertTrue(result["plan_changed"])
        self.assertEqual(target.read_text(encoding="utf-8"), "# User edit\n")

    def test_scope_conflicts_remain_in_preview(self):
        self.api._codex_global_skill_state.return_value = {
            "global_target_states": [{"id": "codex", "label": "Codex", "enabled": True, "kind": "link"}]
        }
        preview = self.api.preview_sync(str(self.project), ["skill-0.md"])
        self.assertEqual(preview["scope_conflict_count"], 1)
        self.assertTrue(preview["has_conflicts"])

    def test_single_project_query_matches_full_query_and_skips_other_manifests(self):
        expected = self.api.get_projects()[0]
        with mock.patch.object(self.api, "_load_sync_manifest", wraps=self.api._load_sync_manifest) as manifest:
            self.assertEqual(self.api.get_project(str(self.project)), expected)
        manifest.assert_called_once_with(str(self.project))

    def test_project_only_view_is_scoped_and_rejects_unavailable_paths(self):
        local = self.project / ".agent" / "skills" / "local.md"
        local.parent.mkdir(parents=True)
        local.write_text("# Local skill\n", encoding="utf-8")
        with (
            mock.patch.object(self.api, "get_projects", side_effect=AssertionError("Full project scan")),
            mock.patch.object(self.api, "_load_sync_manifest", wraps=self.api._load_sync_manifest) as manifest,
        ):
            result = self.api.get_project_skill_content(str(self.project), "local.md")
        self.assertEqual(result, {"content": "# Local skill\n"})
        manifest.assert_called_once_with(str(self.project))
        self.assertIn("error", self.api.get_project_skill_content(str(self.project), "../../secret.md"))
        self.assertIn("error", self.api.get_project(str(self.root)))

    def test_empty_project_list_does_not_scan_library(self):
        self.api.projects = []
        with mock.patch.object(self.api, "_collect_skills", side_effect=AssertionError("Unneeded scan")):
            self.assertEqual(self.api.get_projects(), [])

    def test_tree_hash_cache_reuses_unchanged_trees_and_invalidates_on_edit(self):
        from skillhub.infrastructure import filesystem
        from skillhub.infrastructure.filesystem import TreeHashCache, get_tree_sha256

        pkg = self.skills / "demo-pkg"
        pkg.mkdir()
        entry = pkg / "SKILL.md"
        entry.write_text("# Demo\n", encoding="utf-8")
        cache = TreeHashCache()
        first = get_tree_sha256(str(pkg), cache)
        self.assertEqual(first, get_tree_sha256(str(pkg)))
        with mock.patch.object(filesystem, "get_tree_sha256", wraps=filesystem.get_tree_sha256) as raw_hash:
            self.assertEqual(cache.sha256(str(pkg)), first)
            raw_hash.assert_not_called()
        entry.write_text("# Demo updated\n", encoding="utf-8")
        updated = get_tree_sha256(str(pkg), cache)
        self.assertNotEqual(updated, first)
        self.assertEqual(updated, get_tree_sha256(str(pkg)))
        (pkg / "extra.txt").write_text("more", encoding="utf-8")
        self.assertEqual(get_tree_sha256(str(pkg), cache), get_tree_sha256(str(pkg)))

    def test_get_skills_batches_global_target_availability_once_per_target(self):
        api = Api.__new__(Api)
        api.skills_dir = str(self.skills)
        api.language = "en"
        api.projects = []
        api.global_skill_targets = ["codex"]
        with (
            mock.patch.object(api, "_load_skill_collections", return_value={"collections": []}),
            mock.patch.object(api, "_load_display_localizations", return_value={}),
            mock.patch.object(api, "_global_skill_target_dir", return_value=str(self.root / "missing-target")) as dir_lookup,
        ):
            skills = api.get_skills()
        self.assertEqual(len(skills), 20)
        self.assertLessEqual(dir_lookup.call_count, 9)

    def test_collections_and_display_localizations_cache_hit_and_invalidation(self):
        from skillhub.infrastructure import json_store
        from skillhub.presentation.api import collections as collections_mod

        api = Api.__new__(Api)
        api.skills_dir = str(self.skills)
        api.language = "en"
        (self.skills / ".skill-hub").mkdir(exist_ok=True)
        (self.skills / ".skill-hub" / "collections.json").write_text(
            '{"version": 1, "collections": [{"id": "demo", "title": "Demo", "members": ["skill-0.md", "skill-1.md"], "enabled_members": ["skill-0.md"]}]}',
            encoding="utf-8",
        )
        (self.skills / ".skill-hub" / "display-localizations.json").write_text(
            '{"version": 1, "skills": {"skill-0.md": {"source_signature": "sig", "translations": {"en": {"title": "T0", "description": "D0"}}}}}',
            encoding="utf-8",
        )
        with mock.patch.object(collections_mod, "load_json_file", wraps=collections_mod.load_json_file) as load_mock:
            first_c = api._load_skill_collections()
            second_c = api._load_skill_collections()
            first_d = api._load_display_localizations()
            second_d = api._load_display_localizations()
        self.assertEqual(first_c, second_c)
        self.assertEqual(first_d, second_d)
        # First pass loads collections.json, catalog.json, display-localizations.json (3 calls); second pass hits cache (0 calls).
        self.assertEqual(load_mock.call_count, 3)

        # Mutate returned copy and verify cache isolation + invalidation on disk write.
        second_c["collections"][0]["title"] = "Mutated"
        self.assertEqual(api._load_skill_collections()["collections"][0]["title"], "Demo")
        api._persist_display_localizations({"skill-1.md": {"source_signature": "s1", "translations": {"en": {"title": "T1", "description": "D1"}}}})
        self.assertIn("skill-1.md", api._load_display_localizations()["skills"])

    def test_check_dir_sync_status_early_exit_and_walk_cache(self):
        from skillhub.infrastructure import sync_status

        pkg = self.skills / "big-pkg"
        pkg.mkdir()
        (pkg / "SKILL.md").write_text("# Big\n", encoding="utf-8")
        (pkg / "a.txt").write_text("alpha", encoding="utf-8")
        (pkg / "b.txt").write_text("beta", encoding="utf-8")
        dst = self.project / ".agent" / "skills" / "big-pkg"
        dst.mkdir(parents=True)
        (dst / "SKILL.md").write_text("# Changed\n", encoding="utf-8")
        (dst / "a.txt").write_text("alpha", encoding="utf-8")
        (dst / "b.txt").write_text("beta", encoding="utf-8")

        walk_cache = {}
        with mock.patch.object(sync_status, "get_file_md5", wraps=sync_status.get_file_md5) as md5_mock:
            status = sync_status.check_dir_sync_status(str(pkg), str(self.project), standard_skill=True, walk_cache=walk_cache)
        self.assertEqual(status, "out_of_sync")
        # SKILL.md is sorted first and mismatches, so early exit stops after 1 file pair (2 md5 calls).
        self.assertEqual(md5_mock.call_count, 2)
        with mock.patch.object(sync_status, "walk_skill_resources", side_effect=AssertionError("walk_cache missed")):
            self.assertEqual(
                sync_status.check_dir_sync_status(str(pkg), str(self.project), standard_skill=True, walk_cache=walk_cache),
                "out_of_sync",
            )

    def test_parallel_collect_projects_preserves_order(self):
        third = self.root / "third"
        third.mkdir()
        self.api.projects.append({"name": "third", "path": str(third)})
        results = self.api.get_projects()
        self.assertEqual([item["name"] for item in results], ["project", "other", "third"])

    def test_file_hash_cache_concurrent_reads_and_invalidation(self):
        from concurrent.futures import ThreadPoolExecutor
        from skillhub.infrastructure.filesystem import FileHashCache

        target = self.skills / "skill-0.md"
        cache = FileHashCache()
        with ThreadPoolExecutor(max_workers=4) as pool:
            hashes = list(pool.map(lambda _i: cache.md5(str(target)), range(16)))
        self.assertEqual(len(set(hashes)), 1)
        target.write_text("# Updated\n", encoding="utf-8")
        self.assertNotEqual(cache.md5(str(target)), hashes[0])


if __name__ == "__main__":
    unittest.main()
