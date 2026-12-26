"""Offline regression cases for optional upstream checks and reversible installs."""
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from zipfile import ZipFile, ZipInfo

import requests

from skillhub.domain.skill_updates import baseline, fingerprint, parse_source, update_plan
from skillhub.infrastructure.config_repository import ConfigRepository
from skillhub.infrastructure.update_store import UpdateStore
from skillhub.infrastructure.upstream import Snapshot, fetch_snapshot, read_package, read_tree_package
from skillhub.presentation.api.skill_updates import SkillUpdatesApiMixin


ROOT = Path(__file__).resolve().parents[1]
FETCH = "skillhub.presentation.api.skill_updates.fetch_snapshot"
URL = "https://github.com/example/tools/tree/main/skills/"
BODY = b"---\nname: example\ndescription: Demo\n---\n\nOriginal.\n"
NEW = BODY.replace(b"Original.", b"Updated.")


def remote(folders, marker="new"):
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr("repo-main/README.md", "Repository docs only")
        for name, files in folders.items():
            for key, data in files.items():
                archive.writestr(f"repo-main/skills/{name}/{key}", data)
    return Snapshot(marker, "r2", buf.getvalue())


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.api = SkillUpdatesApiMixin()
        self.api.skills_dir = str(self.root)
        self.api.auto_check_updates = True
        self.api.silent_updates = False
        self.api._register_library_entry = mock.Mock()
        self.store = UpdateStore(self.root)

    def make(self, name="demo", files=None, source=None):
        files = files or {"SKILL.md": BODY}
        for key, data in files.items():
            dest = self.root / name / key
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        state = self.store.load()
        state["sources"][name] = {
            "url": source or URL + name, "base": baseline(files), "marker": "old", "revision": "r1",
        }
        self.store.save(state)
        return self.root / name

    def check(self, files=None, **kwargs):
        with mock.patch(FETCH, return_value=remote({"demo": files or {"SKILL.md": NEW}})):
            return self.api.check_skill_updates(**kwargs)

    @staticmethod
    def selection(result):
        return [{"name": i["name"], "token": i["pending"]["token"]}
                for i in result["items"] if i.get("pending")]

    def test_daily_switch_does_not_disable_manual_check_and_caches_same_day(self):
        self.make("one")
        self.make("two")
        self.api.auto_check_updates = False
        with mock.patch(FETCH, return_value=Snapshot("old")) as fetch:
            self.assertFalse(self.api.check_skill_updates(True)["checked"])
            fetch.assert_not_called()
            self.assertTrue(self.api.check_skill_updates()["checked"])
            self.api.auto_check_updates = True
            self.assertFalse(self.api.check_skill_updates(True)["checked"])
            self.assertEqual(fetch.call_count, 1, "one repository request, even with two members")
            self.assertEqual(fetch.call_args.args[1], "old")

    def test_manual_install_updates_only_selected_and_keeps_unchanged_files(self):
        one = self.make("one", {"SKILL.md": BODY, "old.txt": b"remove", "extra.txt": b"other"})
        two = self.make("two")
        (one / "extra.txt").write_bytes(b"user edit")
        (one / "custom.txt").write_bytes(b"mine")
        bundle = remote({"one": {"SKILL.md": NEW, "extra.txt": b"other", "new.txt": b"hello"},
                         "two": {"SKILL.md": NEW}})
        with mock.patch(FETCH, return_value=bundle):
            result = self.api.check_skill_updates()
            self.assertEqual((one / "SKILL.md").read_bytes(), BODY)
            self.assertEqual(result["items"][0]["pending"]["removed"], 1)
            result = self.api.apply_skill_updates(self.selection(result)[:1])
        self.assertEqual(result["updated"], ["one"])
        self.assertEqual((one / "SKILL.md").read_bytes(), NEW)
        self.assertEqual((two / "SKILL.md").read_bytes(), BODY)
        self.assertFalse((one / "old.txt").exists())
        self.assertEqual((one / "new.txt").read_bytes(), b"hello")
        self.assertEqual((one / "extra.txt").read_bytes(), b"user edit")
        self.assertEqual((one / "custom.txt").read_bytes(), b"mine")
        with ZipFile(next((self.store.directory / "backups/updates").glob("*.zip"))) as archive:
            self.assertEqual(archive.read("one/old.txt"), b"remove")
            self.assertEqual(archive.read("one/SKILL.md"), BODY)
            self.assertNotIn("one/extra.txt", archive.namelist())
            self.assertEqual(json.loads(archive.read("UPDATE-MANIFEST.json"))["added"], ["new.txt"])

    def test_silent_after_manual_check_preserves_custom_header_and_invocation_policy(self):
        self.api.auto_check_updates = False
        self.api.silent_updates = True
        folder = self.make(files={"SKILL.md": BODY, "agents/openai.yaml": b"old"})
        header = b"description: Local\ncategory: Research"
        (folder / "SKILL.md").write_bytes(BODY.replace(b"description: Demo", header))
        (folder / "agents/openai.yaml").write_bytes(b"local policy")
        result = self.check({"SKILL.md": NEW, "agents/openai.yaml": b"upstream policy"})
        self.assertEqual(result["updated"], ["demo"])
        self.assertEqual((folder / "SKILL.md").read_bytes(), NEW.replace(b"description: Demo", header))
        self.assertEqual((folder / "agents/openai.yaml").read_bytes(), b"local policy")
        self.api._register_library_entry.assert_called_once()

    def test_conflict_or_paid_transition_requires_explicit_confirmation(self):
        self.api.silent_updates = True
        folder = self.make()
        (folder / "SKILL.md").write_bytes(b"Local changes")
        files = {"SKILL.md": NEW, "references/paid-resource.md": b"Upgrade"}
        result = self.check(files)
        self.assertEqual(result["updated"], [])
        self.assertEqual(result["items"][0]["pending"]["warnings"], ["conflict", "paid"])
        choices = self.selection(result)
        self.assertIn("error", self.api.apply_skill_updates(choices))
        self.assertEqual((folder / "SKILL.md").read_bytes(), b"Local changes")
        with mock.patch(FETCH, return_value=remote({"demo": files})):
            self.assertEqual(self.api.apply_skill_updates(choices, True)["updated"], ["demo"])
        self.assertEqual((folder / "SKILL.md").read_bytes(), NEW)

    def test_renamed_skill_waits_for_confirmation_and_does_not_realert_each_day(self):
        self.api.silent_updates = True
        folder = self.make()
        files = {"SKILL.md": NEW.replace(b"name: example", b"name: renamed")}
        result = self.check(files, automatic=True)
        self.assertEqual(result["updated"], [])
        self.assertTrue(result["new_pending"])
        self.assertIn("identity", result["items"][0]["pending"]["warnings"])
        self.assertEqual((folder / "SKILL.md").read_bytes(), BODY)
        state = self.store.load()
        state["checked_at"] = 0
        self.store.save(state)
        with mock.patch(FETCH, return_value=Snapshot("new")):
            again = self.api.check_skill_updates(True)
        self.assertFalse(again["new_pending"])
        self.assertTrue(again["items"][0]["pending"])

    def test_manual_recheck_reconsiders_repaired_conflicts(self):
        folder = self.make()
        (folder / "SKILL.md").write_bytes(BODY + b"custom")
        self.assertIn("conflict", self.check()["items"][0]["pending"]["warnings"])
        (folder / "SKILL.md").write_bytes(BODY)
        with mock.patch(FETCH, return_value=remote({"demo": {"SKILL.md": NEW}})) as fetch:
            result = self.api.check_skill_updates()
        self.assertEqual(fetch.call_args.args[1], "")
        self.assertFalse(result["items"][0]["pending"]["warnings"])

    def test_case_only_filename_changes_do_not_delete_windows_files(self):
        self.api.silent_updates = True
        folder = self.make(files={"SKILL.md": BODY, "example.txt": b"example"})
        result = self.check({"SKILL.md": NEW, "Example.txt": b"example"})
        self.assertEqual(result["items"][0]["error"], "unsafe_package")
        self.assertEqual((folder / "example.txt").read_bytes(), b"example")
        self.assertEqual((folder / "SKILL.md").read_bytes(), BODY)

    def test_concurrent_local_change_cancels_approved_update(self):
        folder = self.make()
        choices = self.selection(self.check())
        (folder / "SKILL.md").write_bytes(b"edited after check")
        with mock.patch(FETCH, return_value=remote({"demo": {"SKILL.md": NEW}})):
            result = self.api.apply_skill_updates(choices)
        self.assertEqual(result["items"][0]["error"], "changed")
        self.assertEqual((folder / "SKILL.md").read_bytes(), b"edited after check")

    def test_silent_disabled_while_waiting_prevents_write(self):
        folder = self.make()
        self.api.silent_updates = True

        def download(*_args, **_kwargs):
            self.api.silent_updates = False
            return remote({"demo": {"SKILL.md": NEW}})

        with mock.patch(FETCH, side_effect=download):
            result = self.api.check_skill_updates(True)
        self.assertEqual(result["updated"], [])
        self.assertEqual((folder / "SKILL.md").read_bytes(), BODY)

    def test_update_sync_runs_once_per_batch_and_only_for_installed_items(self):
        for name in ("one", "two", "custom"):
            self.make(name)
        (self.root / "custom/SKILL.md").write_bytes(b"Edited locally")
        self.api.sync_after_updates = True
        self.api.silent_updates = True
        self.api._sync_updated_projects = mock.Mock(return_value=[
            {"target": "project", "status": "synced", "names": ["one", "two"]}])
        self.api._sync_updated_global_targets = mock.Mock(return_value=[])
        package = remote({name: {"SKILL.md": NEW} for name in ("one", "two", "custom")})
        with mock.patch(FETCH, return_value=package):
            result = self.api.check_skill_updates(True)
        self.assertTrue(result["synced_now"])
        self.assertEqual(result["last_sync"]["rows"][0]["status"], "synced")
        self.api._sync_updated_projects.assert_called_once_with(["one", "two"])
        self.api._sync_updated_global_targets.assert_called_once_with(["one", "two"])
        with mock.patch(FETCH, return_value=Snapshot("new")):
            self.api.check_skill_updates()
        self.assertEqual(self.api._sync_updated_projects.call_count, 1)

    def test_project_failure_is_reported_and_retried_without_reinstalling(self):
        self.make()
        self.api.sync_after_updates = True
        self.api.silent_updates = True
        self.api.language = "zh"
        self.api._sync_updated_projects = mock.Mock(side_effect=[OSError("busy"), []])
        self.api._sync_updated_global_targets = mock.Mock(return_value=[])
        result = self.check()
        self.assertEqual(result["updated"], ["demo"])
        self.assertEqual(result["last_sync"]["rows"][0]["status"], "error")
        self.assertTrue(self.store.load()["sources"]["demo"]["sync_due"])
        with mock.patch(FETCH, return_value=Snapshot("new")):
            result = self.api.check_skill_updates()
        self.assertFalse(result["updated"])
        self.assertEqual(self.api._sync_updated_projects.call_count, 2)
        self.assertNotIn("sync_due", self.store.load()["sources"]["demo"])
        self.api._register_library_entry.assert_called_once()

    def test_failed_write_rolls_back_replaced_removed_and_new_files(self):
        folder = self.make(files={"SKILL.md": BODY, "old.txt": b"old"})
        self.api.silent_updates = True
        self.api._register_library_entry.side_effect = [OSError("no space"), None]
        result = self.check({"SKILL.md": NEW, "added.txt": b"new"})
        self.assertEqual(result["updated"], [])
        self.assertEqual(result["items"][0]["error"], "storage")
        self.assertEqual((folder / "SKILL.md").read_bytes(), BODY)
        self.assertEqual((folder / "old.txt").read_bytes(), b"old")
        self.assertFalse((folder / "added.txt").exists())
        self.assertEqual(self.store.load()["sources"]["demo"]["revision"], "r1")

    def test_first_difference_requires_review_and_unlink_stops_network(self):
        self.api.silent_updates = True
        path = self.root / "report.md"
        path.write_bytes(BODY)
        self.api.set_skill_update_source(path.name, URL + "demo")
        result = self.check({"SKILL.md": NEW, "scripts/note.md": b"ignore"})
        self.assertIn("first", result["items"][0]["pending"]["warnings"])
        self.assertEqual(result["items"][0]["pending"]["paths"], ["SKILL.md"])
        self.assertEqual(path.read_bytes(), BODY)
        self.api.set_skill_update_source(path.name, "")
        with mock.patch(FETCH) as fetch:
            self.api.check_skill_updates()
            fetch.assert_not_called()

    def test_network_errors_are_isolated_and_do_not_clear_pending_changes(self):
        self.make()
        self.check()
        self.make("other", source="https://github.com/test/other/tree/main/skills/other")
        def fetch(src, *_args, **_kwargs):
            if src.repo == "example/tools":
                raise requests.Timeout("offline")
            return remote({"other": {"SKILL.md": NEW}})
        with mock.patch(FETCH, side_effect=fetch):
            result = self.api.check_skill_updates()
        rows = result["items"]
        self.assertEqual(rows[0]["error"], "network")
        self.assertTrue(rows[0]["pending"])
        self.assertTrue(rows[1]["pending"])

    def test_folders_and_urls_are_validated_before_writing(self):
        self.make()
        for url in ("http://github.com/owner/name", "https://github.com.evil.org/test/repo",
                    "https://user@github.com/test/repo", URL + "../escape", URL + "a%5Cb"):
            self.assertIn("error", self.api.set_skill_update_source("demo", url))
        self.assertIn("error", self.api.set_skill_update_source("../demo", URL + "demo"))
        self.assertIn("error", self.api.set_skill_update_source(".skill-hub", URL + "demo"))
        for key in ("../x", "C:/x", "AUX.txt", r"a\..\SKILL.md", "skill.MD", "a./file"):
            result = self.check({"SKILL.md": NEW, key: b"unsafe"})
            self.assertEqual(result["items"][0]["error"], "unsafe_package", key)
        self.assertFalse((self.root / "x").exists())

    def test_changed_scripts_without_a_markdown_version_bump(self):
        folder = self.make(files={"SKILL.md": BODY, "scripts/a.py": b"old"})
        self.api.silent_updates = True
        result = self.check({"SKILL.md": BODY, "scripts/a.py": b"updated"})
        self.assertEqual(result["updated"], ["demo"])
        self.assertEqual((folder / "scripts/a.py").read_bytes(), b"updated")

    def test_tracked_remote_install_preserves_nested_root_and_single_file_scope(self):
        folder = self.root / "local-name"
        folder.mkdir()
        (folder / "SKILL.md").write_bytes(BODY)
        self.api._track_github_installs({"repository": "https://github.com/org/repo", "ref": "topic/v1"},
                                        {"local-name": "plugins/my/skills/alpha/SKILL.md"}, single=True)
        source = parse_source(self.store.load()["sources"]["local-name"]["url"])
        self.assertEqual(source.folder, "plugins/my/skills/alpha")
        self.assertEqual(source.ref, "topic/v1")
        self.assertTrue(source.single)


class PackageTests(unittest.TestCase):
    def test_first_link_reads_matching_assets_once_and_downloads_only_differences(self):
        source = parse_source(URL + "demo")
        local = {"SKILL.md": BODY, **{f"asset/{i}.svg": b"graphic" for i in range(2200)}}
        current = {**local, "asset/new.svg": b"new"}
        snapshot = Snapshot("tag", "c" * 40, tree=[
            {"path": "skills/demo/" + key, "sha": fingerprint(data), "type": "blob",
             "mode": "100644", "size": len(data)} for key, data in current.items()
        ])
        read = mock.Mock(side_effect=local.get)
        entry = {"url": URL + "demo"}
        with mock.patch("skillhub.infrastructure.upstream._get", return_value=(b"new", "")) as get:
            files, index = read_tree_package(snapshot, source, entry, read)
        plan, changes, _base = update_plan(entry, files, read, index)
        self.assertEqual(changes, {"asset/new.svg": b"new"})
        self.assertEqual(plan["warnings"], ["first"])
        self.assertEqual(get.call_count, 1)
        self.assertEqual(sum(call.args[0] == "asset/1.svg" for call in read.call_args_list), 1)
        self.assertLessEqual(read.call_count, len(current) + 2)
        self.assertEqual(set(files), {"SKILL.md", "asset/new.svg"})

    def test_large_icon_replacement_uses_one_pinned_archive_and_checks_changed_members(self):
        src = parse_source(URL + "demo")
        base = {"SKILL.md": BODY}
        entry = {"url": URL + "demo", "base": baseline(base)}
        current = {**base, **{f"assets/{i}.svg": b"icon" for i in range(100)}}
        snapshot = Snapshot("tag", "d" * 40, tree=[
            {"path": "skills/demo/" + key, "sha": fingerprint(data), "type": "blob",
             "mode": "100644", "size": len(data)} for key, data in current.items()
        ])
        with mock.patch("skillhub.infrastructure.upstream._get") as get:
            get.return_value = (remote({"demo": current}).archive, "")
            files, index = read_tree_package(snapshot, src, entry, base.get)
            self.assertEqual(len(files), 100)
            self.assertNotIn("SKILL.md", files)
            self.assertEqual(get.call_count, 1)
            self.assertIn("/zip/" + snapshot.revision, get.call_args.args[0])
            current["assets/1.svg"] = b"edit"
            get.return_value = (remote({"demo": current}).archive, "")
            with self.assertRaisesRegex(ValueError, "changed"):
                read_tree_package(snapshot, src, entry, base.get)

    def test_large_package_downloads_only_changed_blob(self):
        src = parse_source(URL + "demo")
        base = {"SKILL.md": BODY, **{f"assets/{i}.txt": b"sample" for i in range(12000)}}
        entry = {"url": URL + "demo", "base": baseline(base)}
        current = dict(base, **{"assets/1.txt": b"changed"})
        snapshot = Snapshot("tag", "a" * 40, tree=[
            {"path": "skills/demo/" + key, "sha": fingerprint(data), "type": "blob",
             "mode": "100644", "size": len(data)} for key, data in current.items()
        ])
        read = mock.Mock(side_effect=base.get)
        with mock.patch("skillhub.infrastructure.upstream._get", return_value=(b"changed", "")) as get:
            files, index = read_tree_package(snapshot, src, entry, read)
        summary, changes, _new = update_plan(entry, files, read, index)
        self.assertEqual(changes, {"assets/1.txt": b"changed"})
        self.assertEqual(summary["modified"], 1)
        self.assertFalse(summary["warnings"])
        self.assertEqual(get.call_count, 1)
        self.assertIn(snapshot.revision + "/skills/demo/assets/1.txt", get.call_args.args[0])
        read.assert_called_once_with("assets/1.txt")

    def test_unchanged_archive_checks_etag_without_downloading(self):
        with mock.patch("skillhub.infrastructure.upstream.requests.head") as head, \
                mock.patch("skillhub.infrastructure.upstream._get") as get:
            response = head.return_value.__enter__.return_value
            response.headers = {"ETag": 'W/"latest"'}
            response.status_code = 200
            result = fetch_snapshot(parse_source(URL + "demo"), 'W/"latest"', sparse=True)
            get.assert_not_called()
            self.assertFalse(result.archive)
            self.assertIsNone(result.tree)

    def test_stable_release_source_tracks_tag_and_zip_asset(self):
        stable = parse_source("https://github.com/example/tools/releases/latest#plugins/skills/demo")
        asset = parse_source("https://github.com/example/tools/releases/download/v1.0/tool-1.0.zip")
        self.assertEqual(stable.folder, "plugins/skills/demo")
        with mock.patch("skillhub.infrastructure.upstream.requests.head") as head, \
                mock.patch("skillhub.infrastructure.upstream._get", return_value=(b"archive", "")) as get:
            head.return_value.__enter__.return_value.headers = {
                "Location": "https://github.com/example/tools/releases/tag/v1.1"}
            self.assertFalse(fetch_snapshot(stable, "v1.1").archive)
            result = fetch_snapshot(asset, "v1.0")
            self.assertEqual(result.marker, "v1.1")
            self.assertEqual(get.call_args.args[0], "https://github.com/example/tools/releases/download/v1.1/tool-1.1.zip")

    def test_safety_scan_checks_changes_without_executing_scripts(self):
        for new in (b"log the Authorization header", b"git reset --hard"):
            plan, _, _ = update_plan(
                {"url": URL + "demo", "base": baseline({"SKILL.md": BODY})},
                {"SKILL.md": BODY, "scripts/test.sh": new}, lambda _path: None)
            self.assertIn("review", plan["warnings"])

    def test_new_owner_and_symlink_are_rejected(self):
        src = parse_source("https://skillhub.cn/skills/official")
        for symlink in (True, False):
            data = BytesIO()
            with ZipFile(data, "w") as z:
                z.writestr("SKILL.md", NEW)
                z.writestr("_meta.json", json.dumps({"slug": "official", "ownerId": "other"}))
                if symlink:
                    item = ZipInfo("shortcut")
                    item.external_attr = 0o120777 << 16
                    z.writestr(item, "/tmp/file")
            with ZipFile(data) as z, self.assertRaisesRegex(
                    ValueError, "unsafe_package" if symlink else "owner_changed"):
                read_package(z, src, {"owner": "trusted"})

    def test_legacy_configs_default_to_daily_reminders_without_silent_installs(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            cfg = Path(temp) / "config.json"
            cfg.write_text(json.dumps({"skills_dir": temp}), encoding="utf-8")
            repo = ConfigRepository(str(cfg), temp, ("codex",))
            data = repo.load()
            self.assertIs(data["auto_check_updates"], True)
            self.assertIs(data["silent_updates"], False)
            self.assertIs(data["sync_after_updates"], False)
            data.update(auto_check_updates=False, silent_updates=True)
            self.assertTrue(repo.save(data))
            self.assertIs(repo.load()["auto_check_updates"], False)
            self.assertIs(repo.load()["silent_updates"], True)


if __name__ == "__main__":
    unittest.main()
