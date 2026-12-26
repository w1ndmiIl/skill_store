"""Large library scans, cached status correctness and collection payloads."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from main import Api
from skillhub.domain.global_targets import CODEX_ADAPTER_MANIFEST, GLOBAL_SKILL_TARGETS
from skillhub.infrastructure import asset_reads, filesystem
from skillhub.infrastructure.filesystem import TreeHashCache, get_tree_sha256


class LibraryPerformanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.skills = self.root / "library"
        self.skills.mkdir()
        self.api = Api.__new__(Api)
        self.api.skills_dir = str(self.skills)
        self.api.language = "en"
        self.api.projects = []
        self.api.global_skill_targets = ["codex"]
        self.api._global_skill_target_dir_overrides = {
            target: str(self.root / target) for target in GLOBAL_SKILL_TARGETS
        }
        self.api._legacy_codex_global_skills_dir_override = str(self.root / "legacy")
        # Exercise the large-package code paths without a large fixture in CI.
        patcher = mock.patch.object(TreeHashCache, "DISK_THRESHOLD", 4)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_package(self):
        package = self.skills / "sample"
        nested = package / "assets" / "deep"
        nested.mkdir(parents=True)
        (package / "SKILL.md").write_bytes(b"---\nname: sample\ndescription: Example\n---\n")
        (nested / "data.bin").write_bytes(b"data")
        return package, nested / "data.bin"

    def test_buffered_hash_matches_existing_portable_manifest_order(self):
        package, data = self.make_package()
        (package / "__MACOSX").mkdir()
        (package / "__MACOSX" / "ignored").write_bytes(b"ignored")
        (package / "another.txt").write_bytes(b"")
        (package / "assets" / "说明.txt").write_bytes(b"xyz" * 200000)
        expected = hashlib.sha256()
        for relative in ("SKILL.md", "another.txt", "assets/说明.txt", "assets/deep/data.bin"):
            expected.update(relative.encode("utf-8"))
            expected.update((package / relative).read_bytes())
        self.assertEqual(get_tree_sha256(package), expected.hexdigest())
        self.assertEqual(get_tree_sha256(data), hashlib.sha256(b"data").hexdigest())

    def test_parallel_reads_preserve_raw_byte_order_across_directories(self):
        package = self.skills / "many"
        package.mkdir()
        expected = hashlib.sha256()

        def add(relative, data):
            file = package / relative
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
            expected.update(relative.encode("utf-8"))
            expected.update(data)

        add("SKILL.md", b"Demo")
        add("empty", b"")
        # Top-level files precede subtrees even if a child sorts earlier.
        for folder in ("a", "图标"):
            for index in range(80):
                add(f"{folder}/icon-{index:03}.txt", (index + 1) * b"sample")
        add("图标/large.dat", b"data" * 100000)
        other_finished = threading.Event()
        prefetch = filesystem._prefetch_tree_files

        def reorder(batch):
            if batch[0][0] == b"SKILL.md":
                self.assertTrue(other_finished.wait(5))
            result = prefetch(batch)
            other_finished.set()
            return result

        with mock.patch.object(filesystem, "_prefetch_tree_files", side_effect=reorder):
            self.assertEqual(get_tree_sha256(package), expected.hexdigest())

    def test_small_tree_stays_serial_and_growing_assets_use_bounded_reads(self):
        package, data = self.make_package()
        data.write_bytes(b"X" * (filesystem._PREFETCH_BYTES + 1))
        expected = get_tree_sha256(package)
        batch = [(b"assets/deep/data.bin", data)]
        with (
            mock.patch.object(asset_reads._READERS, "submit", side_effect=AssertionError("small tree")),
            mock.patch.object(filesystem.os.path, "getsize", return_value=10),
        ):
            # An asset that has grown since stat is streamed from the start.
            self.assertIsNone(filesystem._prefetch_tree_files(batch)[0][2])
            self.assertEqual(get_tree_sha256(package), expected)

    def test_medium_assets_share_one_bounded_read_budget(self):
        sizes = [128, 225, 280, 34]
        batch = []
        for i, size in enumerate(sizes):
            path = self.root / f"asset-{i}"
            path.write_bytes(b"x" * (size * 1024))
            batch.append((path.name.encode(), path))
        data = [payload for _, _, payload in filesystem._prefetch_tree_files(batch)]
        self.assertEqual([len(b) // 1024 if b else None for b in data], [128, 225, None, 34])
        self.assertLessEqual(sum(len(b) for b in data if b), 512 * 1024)

    def test_restart_reuses_only_unchanged_large_trees(self):
        package, data = self.make_package()
        expected = get_tree_sha256(package)
        self.assertTrue(self.api.scan_unregistered_skills()["initialized"])
        self.api._tree_hash_cache = None
        with mock.patch.object(filesystem, "get_tree_sha256", side_effect=AssertionError("read content")):
            self.assertEqual(self.api.scan_unregistered_skills()["skills"], [])
        before = data.stat()
        replacement = self.root / "new.bin"
        replacement.write_bytes(b"edit")
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, data)
        self.api._tree_hash_cache = None
        result = self.api.scan_unregistered_skills()["skills"]
        self.assertEqual(result[0]["previous_hash"], expected)
        self.assertEqual(result[0]["hash"], get_tree_sha256(package))
        self.assertNotEqual(result[0]["hash"], expected)

        data.write_bytes(b"longer")
        self.assertEqual(self.api.scan_unregistered_skills()["skills"][0]["hash"], get_tree_sha256(package))
        sibling = data.parent / "more.txt"
        sibling.write_bytes(b"new")
        self.assertEqual(self.api.scan_unregistered_skills()["skills"][0]["hash"], get_tree_sha256(package))
        sibling.unlink()
        data.write_bytes(b"data")
        self.assertEqual(self.api.scan_unregistered_skills()["skills"], [])

    def test_only_inspection_ignores_generated_python_cache_files(self):
        package, source = self.make_package()
        self.api._register_library_entry("sample", source="created")
        before = get_tree_sha256(package)
        folder = source.parent / "__pycache__"
        folder.mkdir()
        bytecode = folder / "tool.cpython-312.pyc"
        bytecode.write_bytes(b"generated")
        self.assertEqual(self.api.scan_unregistered_skills()["skills"], [])
        full = get_tree_sha256(package, self.api._get_tree_hash_cache())
        self.assertNotEqual(full, before)
        self.assertEqual(full, get_tree_sha256(package))
        # Windows may publish the new directory timestamp only after the first
        # traversal. Warm the inspection cache after that change has settled.
        self.assertEqual(self.api.scan_unregistered_skills()["skills"], [])
        self.api._tree_hash_cache = None
        bytecode.write_bytes(b"regenerated")
        (folder / "new.cpython-312.pyc").write_bytes(b"new cache")
        with mock.patch.object(filesystem, "_prefetch_tree_files", side_effect=AssertionError("read content")):
            self.assertEqual(self.api.scan_unregistered_skills()["skills"], [])
        self.assertNotEqual(get_tree_sha256(package, self.api._get_tree_hash_cache()), full)
        for file in (folder / "readme.md", source.parent / "standalone.pyc", package / "tool.py"):
            file.write_bytes(b"real changes")
            item, = self.api.scan_unregistered_skills()["skills"]
            self.assertEqual(item["change_type"], "modified")
            self.assertTrue(self.api.acknowledge_unregistered_skill("sample", item["hash"])["ok"])
            self.assertEqual(self.api.scan_unregistered_skills()["skills"], [])
        source.write_bytes(b"changed data")
        self.assertEqual(len(self.api.scan_unregistered_skills()["skills"]), 1)

    def test_inspection_preview_skips_other_packages_after_initial_scan(self):
        self.make_package()
        other = self.skills / "other.md"
        other.write_text("unchanged", "utf8")
        self.assertEqual(self.api.scan_unregistered_skills()["skills"], [])
        other.write_text("changed outside the library", "utf8")
        cache = self.api._get_tree_hash_cache()
        with mock.patch.object(cache, "sha256", wraps=cache.sha256) as read, \
             mock.patch.object(self.api, "preview_skill_import", return_value={"ok": True}) as preview:
            self.assertEqual(self.api.preview_unregistered_skill("other.md"), {"ok": True})
            self.assertEqual([Path(call.args[0]) for call in read.call_args_list], [other])
            self.assertIn("error", self.api.preview_unregistered_skill("sample"))
            self.assertIn("error", self.api.preview_unregistered_skill("sample/SKILL.md"))
            preview.assert_called_once_with(str(other), replace_active_name="other.md")

    def test_cache_failure_and_expiry_fall_back_to_content(self):
        package, _ = self.make_package()
        expected = get_tree_sha256(package)
        self.assertEqual(self.api._get_tree_hash_cache().sha256(package), expected)
        cache_dir = self.skills / ".skill-hub" / "cache" / "trees"
        entry, = cache_dir.glob("*.json")
        entry.write_bytes(b"broken")
        self.api._tree_hash_cache = None
        cache = self.api._get_tree_hash_cache()
        with mock.patch.object(filesystem, "atomic_write_json", side_effect=PermissionError):
            self.assertEqual(cache.sha256(package), expected)
        future = time.time() + TreeHashCache.MAX_AGE + 5
        with (
            mock.patch.object(filesystem.time, "time", return_value=future),
            mock.patch.object(filesystem, "get_tree_sha256", wraps=get_tree_sha256) as fresh,
        ):
            self.assertEqual(cache.sha256(package), expected)
            fresh.assert_called_once()
        other = self.root / "another"
        other.mkdir()
        self.api.skills_dir = str(other)
        self.assertIsNot(cache, self.api._get_tree_hash_cache())

    def test_changed_during_scan_is_not_persisted(self):
        package, data = self.make_package()
        cache = self.api._get_tree_hash_cache()

        def change_after_read(path):
            previous = get_tree_sha256(path)
            data.write_bytes(b"changed")
            return previous

        with mock.patch.object(filesystem, "get_tree_sha256", side_effect=change_after_read):
            original = cache.sha256(package)
        self.assertFalse(cache.entries)
        self.assertFalse((self.skills / ".skill-hub" / "cache").exists())
        self.assertNotEqual(cache.sha256(package), original)

    def test_publication_and_manual_acknowledgment_do_not_trust_status_cache(self):
        package, _ = self.make_package()
        descriptor = self.api._codex_global_skill_descriptor("sample")
        fake = "b" * 64
        with mock.patch.object(self.api._get_tree_hash_cache(), "sha256", return_value=fake):
            self.api._write_codex_standard_adapter(descriptor)
            self.assertIn("error", self.api.acknowledge_unregistered_skill("sample", fake))
        manifest = Path(descriptor["codex_link_source"]) / CODEX_ADAPTER_MANIFEST
        self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["source_hash"],
                         get_tree_sha256(package))

    def test_bundle_listing_loads_members_once_and_toggle_returns_the_effective_group(self):
        parent = self.skills / "bundle"
        members = parent / ".agent" / "skills"
        members.mkdir(parents=True)
        (parent / "README.md").write_text("# Bundle\n", encoding="utf-8")
        for index in range(16):
            (members / f"member-{index}.md").write_text("# Member\n", encoding="utf-8")
        with mock.patch.object(self.api, "_load_skill_collections",
                               wraps=self.api._load_skill_collections) as load:
            skills = self.api.get_skills()
            load.assert_called_once()
        self.assertEqual(len(skills), 17)
        self.assertTrue(all(row["collection"]["member_count"] == 17 for row in skills))
        self.assertTrue(all("members" not in row["collection"] for row in skills))
        child = next(row for row in skills if row.get("is_virtual"))
        standalone = self.api._codex_global_skill_state(child["filename"])
        self.assertEqual(child["codex_global_entry_name"], standalone["codex_global_entry_name"])
        result = self.api.set_collection_member_enabled("bundle", "bundle", False)
        self.assertEqual(result["controller"], "bundle")
        self.assertEqual(set(result["enabled_members"]),
                         {row["filename"] for row in skills if row.get("is_virtual")})
        self.assertFalse(any(row["collection"]["effective_enabled"] for row in self.api.get_skills()))


if __name__ == "__main__":
    unittest.main()
