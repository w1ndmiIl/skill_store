import tempfile
import unittest
from pathlib import Path
from unittest import mock

from main import Api
from skillhub.domain.agent_index import build_agents_managed_section, merge_agents_managed_section
from skillhub.domain.project_profile import END, FIELDS, START, merge_profile, read_profile


ROOT = Path(__file__).resolve().parents[1]


class ProjectProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        first, second, library = root / "甲", root / "B", root / "library"
        for folder in (first, second, library):
            folder.mkdir()
        self.path = first / "AGENTS.md"
        self.project, self.other = str(first), str(second)
        self.api = Api.__new__(Api)
        self.api.projects = [{"name": p.name, "path": str(p)} for p in (first, second)]
        self.api.skills_dir = str(library)
        self.api.language = "zh"
        self.api._load_skill_collections = lambda: {"collections": []}
        self.api._load_display_localizations = lambda: {}
        self.api._codex_global_skill_state = lambda *args: {}
        self.api._remember_sync_result = lambda *args: None
        self.data = root / "data"
        for module in ("skillhub.presentation.api.project_rules_editor", "skillhub.infrastructure.sync_backups"):
            patch = mock.patch(module + ".USER_DATA_DIR", str(self.data))
            patch.start()
            self.addCleanup(patch.stop)
        self.blank = dict.fromkeys(FIELDS, "")
        self.fields = {**self.blank, "overview": "第一行\n### 自定义标题", "verify": "运行 `pytest`\n- 检查结果"}

    def status(self):
        return self.api.get_project(self.project)["project_rules"]["profile_status"]

    def test_new_project_preview_save_reopen_and_isolation(self):
        self.assertEqual(self.status(), "empty")
        self.assertEqual(self.api.get_project_profile(self.project)["fields"], self.blank)
        preview = self.api.preview_project_profile(self.project, self.fields, None)
        self.assertIn("### 测试与验收", preview["content"])
        self.assertNotIn("交付要求", preview["content"])
        self.assertFalse(self.path.exists())
        self.api.save_project_profile(self.project, self.blank, None)
        self.assertFalse(self.path.exists())
        saved = self.api.save_project_profile(self.project, self.fields, None)
        self.assertEqual(self.status(), "configured")
        self.assertEqual(self.path.read_bytes(), preview["content"].encode())
        self.assertEqual(saved["fields"], self.fields)
        self.assertEqual(self.api.get_project_profile(self.other)["fields"], self.blank)
        self.assertIn("error", self.api.save_project_profile(self.api.skills_dir, self.fields, None))
        self.assertFalse((Path(self.api.skills_dir) / "AGENTS.md").exists())
        self.api.language = "en"
        revised = {**self.fields, "run": "python main.py"}
        self.api.save_project_profile(self.project, revised, saved["version"])
        self.assertEqual(self.api.get_project_profile(self.project)["fields"], revised)
        self.assertEqual(self.path.read_text(encoding="utf-8").count(START), 1)
        self.assertIn("### 运行与调试", self.path.read_text(encoding="utf-8"))
        self.assertIn("### Run and debug", merge_profile("", revised, "en"))

    def test_preserves_user_markdown_bom_newlines_index_and_backup(self):
        index = build_agents_managed_section([], "zh").replace("\n", "\r\n")
        before = b"\xef\xbb\xbf# Original  \r\n"
        after = (index + "\r\n\r\n## 自定义规则\r\n").encode()
        self.path.write_bytes(before + after)
        self.assertEqual(self.status(), "manual")
        source = self.api.get_project_profile(self.project)
        saved = self.api.save_project_profile(self.project, self.fields, source["version"])
        actual = self.path.read_bytes()
        self.assertTrue(actual.startswith(before))
        self.assertTrue(actual.endswith(after))
        self.assertNotIn(b"\n", actual.replace(b"\r\n", b""))
        self.assertEqual(next(self.data.rglob("*.md")).read_bytes(), before + after)
        self.assertEqual(saved["fields"], self.fields)
        self.api.save_project_profile(self.project, self.blank, saved["version"])
        self.assertEqual(self.status(), "manual")
        self.assertNotIn(START.encode(), self.path.read_bytes())
        self.assertTrue(self.path.read_bytes().endswith(after))

    def test_index_only_status_then_sync_and_undo_keep_fields(self):
        self.assertTrue(self.api.sync_skills(self.project, [])["ok"])
        self.assertEqual(self.status(), "empty")
        data = self.api.get_project_profile(self.project)
        self.api.save_project_profile(self.project, self.fields, data["version"])
        original = self.path.read_bytes()
        (Path(self.api.skills_dir) / "one.md").write_text("# One", encoding="utf-8")
        preview = self.api.preview_sync(self.project, ["one.md"])
        self.assertTrue(self.api.sync_skills(self.project, ["one.md"], preview_token=preview["plan_token"])["ok"])
        self.assertEqual(self.api.get_project_profile(self.project)["fields"], self.fields)
        self.assertIn("one.md", self.path.read_text(encoding="utf-8"))
        self.assertTrue(self.api.undo_last_sync(self.project)["ok"])
        self.assertEqual(self.path.read_bytes(), original)

    def test_legacy_index_detection_does_not_replace_generated_rules(self):
        fields = {**self.fields, "delivery": "SkillHub .agent/skills/ Currently Enabled Development Skills"}
        doc = merge_profile("", fields, "zh")
        self.assertEqual(read_profile(merge_agents_managed_section(doc, build_agents_managed_section([], "zh")))["fields"], fields)

    def test_conflicts_malformed_markers_and_invalid_fields_are_not_overwritten(self):
        self.path.write_text("External", encoding="utf-8")
        for method in (self.api.preview_project_profile, self.api.save_project_profile):
            self.assertTrue(method(self.project, self.fields, None)["conflict"])
        version = self.api.get_project_profile(self.project)["version"]
        for invalid in ({}, {**self.fields, "run": START}, {**self.fields, "verify": "<!-- AI_SKILL_HUB:END -->"},
                        {**self.fields, "limits": 2}, {**self.fields, "run": "x" * 1_000_000}):
            self.assertIn("error", self.api.save_project_profile(self.project, invalid, version))
            self.assertEqual(self.path.read_bytes(), b"External")
        valid = merge_profile("", self.fields, "zh")
        for broken in (START, END, valid + valid, valid.replace("### 项目说明", "### Edited"),
                       "<!-- AI_SKILL_HUB:START -->" + valid + "<!-- AI_SKILL_HUB:END -->"):
            self.path.write_bytes(broken.encode())
            self.assertEqual(self.status(), "invalid")
            version = self.api.get_project_rules_editor_data(self.project)["version"]
            self.assertIn("error", self.api.save_project_profile(self.project, self.fields, version))
            self.assertEqual(self.path.read_bytes(), broken.encode())
