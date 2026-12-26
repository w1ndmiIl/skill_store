"""Ordered cold reads and short-lived, read-only shared Skill snapshots."""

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
from skillhub.infrastructure import asset_reads, skill_reference
from skillhub.infrastructure.asset_reads import ordered_asset_batches
from skillhub.infrastructure.filesystem import get_bytes_md5, get_file_md5
from skillhub.infrastructure.skill_reference import ProjectHashCache, inventory_hash, skill_inventory


class AssetReadTests(unittest.TestCase):
    def test_short_inputs_stay_serial_and_generators_keep_order(self):
        with mock.patch.object(asset_reads._READERS, "submit", side_effect=AssertionError("unneeded worker")):
            self.assertEqual(list(ordered_asset_batches(iter([1, 2, 3]), sum, batch_size=2)), [3, 3])
            self.assertEqual(list(ordered_asset_batches(iter([]), sum)), [])

        later = threading.Event()

        def read(batch):
            if batch[0] == 0 and not later.wait(5):
                raise AssertionError("independent batches did not overlap")
            later.set()
            return batch

        batches = ordered_asset_batches(iter(range(161)), read, batch_size=16)
        self.assertEqual([item for batch in batches for item in batch], list(range(161)))

    def test_early_close_limits_outstanding_batches(self):
        consumed = []

        def items():
            for item in range(10000):
                consumed.append(item)
                yield item

        batches = ordered_asset_batches(items(), sum)
        self.assertEqual(next(batches), sum(range(32)))
        batches.close()
        self.assertLessEqual(len(consumed), 16 * 32)


class ReferenceCacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(directory.cleanup)
        self.library = Path(directory.name)
        self.package = self.library / "示例"
        self.assets = self.package / "assets"
        self.assets.mkdir(parents=True)
        (self.package / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
        self.asset = self.assets / "示例.svg"
        self.asset.write_bytes(b"<svg/>")
        threshold = mock.patch.object(ProjectHashCache, "DISK_THRESHOLD", 2)
        threshold.start()
        self.addCleanup(threshold.stop)

    def digest(self, cache):
        return inventory_hash(skill_inventory(str(self.package)), cache)

    def disk_entry(self):
        directory = self.library / ".skill-hub/cache/references"
        entry, = directory.glob("*.json")
        return entry

    def test_same_manifest_bytes_in_parallel_and_changed_file_during_scan_is_rejected(self):
        for i in range(130):
            (self.assets / f"{i}.svg").write_bytes(f"<svg>{i}</svg>".encode())
        before = skill_inventory(str(self.package))
        expected = hashlib.sha256()
        for relative, path in before["files"]:
            line = json.dumps([relative, get_bytes_md5(Path(path).read_bytes())], ensure_ascii=False)
            expected.update((line + "\n").encode("utf-8"))
        self.assertEqual(inventory_hash(before), expected.hexdigest())

        def change(path, cache):
            value = get_file_md5(path, cache)
            if Path(path) == self.asset:
                self.asset.write_bytes(b"edited after read")
            return value

        cache = ProjectHashCache(self.library)
        with mock.patch.object(skill_reference, "get_file_md5", side_effect=change):
            with self.assertRaisesRegex(OSError, "source changed"):
                inventory_hash(before, cache)
        self.assertFalse(cache.packages)
        self.assertFalse((self.library / ".skill-hub").exists())

    def test_deep_inventory_includes_all_branches_and_rejects_escaped_directories(self):
        for i in range(55):
            branch = self.assets / str(i)
            branch.mkdir()
            (branch / "sample.svg").write_text("<svg/>", "utf8")
        root = str(self.package)
        result = skill_inventory(root)
        self.assertEqual(result["file_count"], 57)
        self.assertIn("assets/54/sample.svg", result["file_info"])
        # A sibling may start with the same characters as the skill directory.
        other = self.library / (self.package.name + "-other")
        other.mkdir()
        (other / "file").write_bytes(b"unrelated")
        with mock.patch.object(skill_reference, "walk_skill_resources",
                               return_value=[(str(other), [], ["file"])]):
            with self.assertRaisesRegex(OSError, "Unsafe"):
                skill_inventory(root)

    def test_restart_reuses_only_unmodified_assets_and_writes_never_trust_cache(self):
        original = self.digest(ProjectHashCache(self.library))
        self.assertTrue(self.disk_entry().is_file())
        with (mock.patch.object(skill_reference, "get_file_md5", side_effect=AssertionError("read content")),
              mock.patch.object(skill_reference, "atomic_write_bytes", side_effect=AssertionError("rewrote cache"))):
            self.assertEqual(self.digest(ProjectHashCache(self.library)), original)

        before = self.asset.stat()
        replacement = self.library / "new.svg"
        replacement.write_bytes(b"edited")
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, self.asset)
        with mock.patch.object(skill_reference, "get_file_md5", wraps=get_file_md5) as read:
            changed = self.digest(ProjectHashCache(self.library))
            read.assert_called_once_with(str(self.asset), None)
            self.assertNotEqual(changed, original)
            self.asset.unlink()
            read.reset_mock()
            removed = self.digest(ProjectHashCache(self.library))
            self.assertNotEqual(changed, removed)
            read.assert_not_called()

        # Even a matching metadata record never authorizes a write.
        with (mock.patch.object(skill_reference, "load_json_file", side_effect=AssertionError("read cache")),
              mock.patch.object(skill_reference, "get_file_md5", wraps=get_file_md5) as read):
            self.assertEqual(self.digest(None), removed)
            read.assert_called_once_with(str(self.package / "SKILL.md"), None)

    def test_corrupt_expired_or_read_only_disk_cache_degrades_to_fresh_reads(self):
        original = self.digest(ProjectHashCache(self.library))
        self.disk_entry().write_bytes(b"broken")
        cache = ProjectHashCache(self.library)
        with (mock.patch.object(skill_reference, "atomic_write_bytes", side_effect=PermissionError),
              mock.patch.object(skill_reference, "get_file_md5", wraps=get_file_md5) as read):
            self.assertEqual(self.digest(cache), original)
            self.assertEqual(self.digest(cache), original)
            self.assertEqual(read.call_count, 2)
        self.assertEqual(self.digest(ProjectHashCache(self.library)), original)
        future = time.time() + ProjectHashCache.MAX_AGE + 1
        with (mock.patch.object(skill_reference.time, "time", return_value=future),
              mock.patch.object(skill_reference, "get_file_md5", wraps=get_file_md5) as read):
            self.assertEqual(self.digest(cache), original)
            self.assertEqual(read.call_count, 2)

    def test_status_cache_tracks_the_selected_library(self):
        api = Api.__new__(Api)
        api.skills_dir = str(self.library)
        cache = api._project_hash_cache()
        self.assertIs(cache, api._project_hash_cache())
        api.skills_dir = str(self.library / "another")
        self.assertIsNot(cache, api._project_hash_cache())
