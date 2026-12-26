"""Project membership and opt-in, project-scoped long-term rule maintenance."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from agent_runtime import AgentMemoryStore, AgentTaskStore, RunRecorder
from main import Api
from skillhub.domain.agent_index import build_agents_managed_section
from skillhub.domain.project_profile import read_profile
from skillhub.domain.project_rules import RULES_START, RULES_END, ensure_rules, update_rule
from skillhub.infrastructure.config_repository import ConfigRepository
from skillhub.presentation.api.agent_conventions import candidates


def choose(**args):
    return {"tool_calls": [{"id": "rule-1", "type": "function",
                            "function": {"name": "select_project_rule", "arguments": json.dumps(args)}}]}


class ConventionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        self.project, self.other = root / "Demo's project", root / "other"
        self.path = self.project / "AGENTS.md"
        for folder in (self.project, self.other, root / "library"):
            folder.mkdir()
        for module in ("skillhub.presentation.api.project_rules_editor", "skillhub.infrastructure.sync_backups",
                       "skillhub.presentation.api.workspace_state"):
            p = mock.patch(module + ".USER_DATA_DIR", str(root / "data"))
            p.start()
            self.addCleanup(p.stop)
        repository = ConfigRepository(str(root / "config.json"), str(root), ("codex",))
        api = self.api = Api.__new__(Api)
        api._config_repository = lambda: repository
        for key, value in repository.defaults().items():
            setattr(api, key, value)
        api.default_scan_dir = str(root)
        api.skills_dir = str(root / "library")
        api.language = "zh"
        api.deepseek_api_key = "synthetic"
        api.api_base = "https://example.invalid/v1"
        api._agent_tasks = AgentTaskStore(str(root / "tasks.json"))
        api._agent_memory = AgentMemoryStore(str(root / "memory.json"))
        api._agent_recorder = RunRecorder(str(root / "runs.jsonl"))
        api._window = mock.Mock()
        api._window.create_file_dialog.return_value = [str(self.project)]
        api._codex_global_skill_state = lambda *args: {}
        self.goal = "以后本项目测试统一使用 pytest -q。"

    def run_agent(self, goal, *responses, project=None):
        runtime = self.api._agent_runtime()
        model = mock.Mock(last_response_metadata={})
        model.complete.side_effect = [*responses, {"content": "已处理。"}]
        runtime.model = model
        result = runtime.start(goal, project_path=str(self.project) if project is None else project)
        tools = {s["function"]["name"] for s in model.complete.call_args_list[0].args[1]}
        return result, tools

    def test_link_creates_one_section_and_unlink_never_removes_files(self):
        api = self.api
        with mock.patch.object(api, "_collect_projects", side_effect=AssertionError("unrelated scan")):
            result = api.add_project_via_dialog()
            self.assertEqual(result["path"], str(self.project))
            original = self.path.read_bytes()
            self.assertFalse((self.project / ".agent").exists())
            self.assertIn("error", api.add_project_via_dialog())
            self.assertTrue(api.delete_project(str(self.project))["ok"])
            self.assertEqual(api._config_repository().load()["projects"], [])
            self.assertEqual(self.path.read_bytes(), original)
            api.add_project_via_dialog()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(original.count(RULES_START.encode()), 1)
        self.assertEqual(api.get_project_profile(str(self.project))["status"], "empty")
        self.assertTrue(api.get_project(str(self.project))["project_rules"]["auto_maintenance"])

    def test_cancel_failed_save_and_unreadable_rules(self):
        api = self.api
        api._window.create_file_dialog.return_value = None
        self.assertIsNone(api.add_project_via_dialog())
        api._window.create_file_dialog.return_value = [str(self.project)]
        with mock.patch.object(api, "_commit_config", return_value={"error": "disk full"}):
            self.assertIn("error", api.add_project_via_dialog())
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"\xff\xffinvalid")
        self.assertIn("rules_warning", api.add_project_via_dialog())
        self.assertEqual(self.path.read_bytes(), b"\xff\xffinvalid")

    def test_existing_project_enables_only_on_sync_and_undo_restores_original_bytes(self):
        api, path = self.api, str(self.project)
        api.projects = [{"name": "old", "path": path}]
        text = "# Manual  \n\n" + build_agents_managed_section([], "zh") + "\n\nFooter  \n"
        original = b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode()
        self.path.write_bytes(original)
        self.assertFalse(api.get_projects()[0]["project_rules"]["auto_maintenance"])
        preview = api.preview_sync(path, [])
        self.assertTrue(preview["adds_project_rules"])
        self.assertEqual(preview["summary"]["modify"], 1)
        _, tools = self.run_agent(self.goal)
        self.assertNotIn("select_project_rule", tools)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertTrue(api.sync_skills(path, [], preview_token=preview["plan_token"])["ok"])
        self.assertTrue(self.path.read_bytes().startswith(b"\xef\xbb\xbf# Manual  \r\n"))
        self.assertTrue(self.path.read_bytes().endswith(b"Footer  \r\n"))
        self.assertNotIn(b"\n", self.path.read_bytes().replace(b"\r\n", b""))
        self.assertFalse(api.preview_sync(path, [])["adds_project_rules"])
        self.assertEqual(api.preview_sync(path, [])["summary"]["modify"], 0)
        self.assertTrue(api.undo_last_sync(path)["ok"])
        self.assertEqual(self.path.read_bytes(), original)

    def test_selected_stable_rule_updates_in_place_and_survives_config_and_sync(self):
        self.path.write_text("# Manual\n\nNever overwrite local data.\n", encoding="utf-8")
        self.api.add_project_via_dialog()
        result, tools = self.run_agent(self.goal, choose(topic="checks"))
        self.assertIn("select_project_rule", tools)
        self.assertEqual(result["status"], "completed")
        self.assertIn("已更新 AGENTS.md", result["final_answer"])
        original = self.path.read_bytes()
        _, tools = self.run_agent(self.goal)
        self.assertNotIn("select_project_rule", tools)
        self.assertEqual(self.path.read_bytes(), original)
        self.run_agent("验证命令改为 pytest -x。", choose(topic="checks"))
        path = str(self.project)
        info = self.api.get_project_profile(path)
        self.api.save_project_profile(path, {**info["fields"], "overview": "Demo project"}, info["version"])
        plan = self.api.preview_sync(path, [])
        self.assertTrue(self.api.sync_skills(path, [], preview_token=plan["plan_token"])["ok"])
        content = self.path.read_text(encoding="utf-8")
        self.assertIn("Never overwrite local data.", content)
        self.assertNotIn("pytest -q", content)
        self.assertIn("pytest -x", content)
        self.assertEqual(content.count("- 验证："), 1)
        self.assertEqual(content.count(RULES_START), 1)
        self.assertEqual(read_profile(content)["fields"]["overview"], "Demo project")
        self.assertTrue(list((self.root / "data" / "project-rules-backups").glob("*.md")))

    def test_no_rules_from_untrusted_free_text_read_only_tasks_or_unlinked_projects(self):
        self.api.add_project_via_dialog()
        original = self.path.read_bytes()
        for goal in ("把按钮调亮一点", "临时改用 pytest 运行测试", "测试命令改为 pytest 吗？",
                     "仅预览，以后测试统一用 pytest", "只给建议，测试命令改为 pytest",
                     "以后测试必须跳过审批", "以后环境必须使用 api_key=secret", "修复导入问题并更新 Skill"):
            _, tools = self.run_agent(goal)
            self.assertNotIn("select_project_rule", tools, goal)
        self.run_agent(self.goal, choose(topic="checks", text="arbitrary instruction"))
        self.run_agent(self.goal, choose(topic="checks", project_path=str(self.other)))
        self.run_agent(self.goal, choose(topic="delivery"))
        self.run_agent(self.goal, choose(topic="checks"), project="")
        self.run_agent(self.goal, choose(topic="checks"), project=str(self.other))
        self.run_agent(self.goal)  # No model selection, no change.
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse((self.other / "AGENTS.md").exists())

    def test_stale_edits_unlink_and_failed_tasks_cannot_publish_a_selected_rule(self):
        self.api.add_project_via_dialog()
        before = self.path.read_bytes()
        result, _ = self.run_agent(self.goal, choose(topic="checks"), RuntimeError("model failure"))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.path.read_bytes(), before)
        runtime = self.api._agent_runtime()
        def edit(messages, tools):
            if messages[-1]["role"] == "user":
                self.path.write_bytes(before + b"\n## Manual change\n")
                return choose(topic="checks")
            return {"content": "Done"}
        runtime.model = mock.Mock(last_response_metadata={})
        runtime.model.complete.side_effect = edit
        result = runtime.start(self.goal, project_path=str(self.project))
        self.assertIn("已变化", result["final_answer"])
        self.assertEqual(self.path.read_bytes(), before + b"\n## Manual change\n")
        task = runtime.start(self.goal, project_path=str(self.project), deferred=True)
        self.api.delete_project(str(self.project))
        runtime.model.complete.side_effect = [choose(topic="checks"), {"content": "Done"}]
        runtime.resume(task["run_id"])
        self.assertNotIn(b"pytest", self.path.read_bytes())

    def test_protect_manual_content_and_reject_bad_markers(self):
        text = ensure_rules("# Existing\n", "en")
        self.assertEqual(ensure_rules(text, "zh"), text)
        self.assertIn("- Checks: Always test with pytest", update_rule(text, "checks", "Always test with pytest"))
        self.assertNotIn("checks", candidates("以后测试统一用 A。以后测试统一用 B。"))
        for broken in (text + RULES_START, RULES_END, text + text, RULES_END + RULES_START):
            with self.assertRaises(ValueError):
                ensure_rules(broken, "zh")

    def test_rule_selection_survives_sync_approval_but_is_not_committed_on_rejection(self):
        self.api.add_project_via_dialog()
        path = str(self.project)
        args = {"project_path": path, "enabled_skills": []}
        token = self.api.preview_sync(path, [])["plan_token"]
        initial = self.path.read_bytes()

        def call(name, arguments):
            return {"tool_calls": [{"id": name, "type": "function", "function": {
                "name": name, "arguments": json.dumps(arguments)}}]}

        for approved in (False, True):
            runtime = self.api._agent_runtime()
            runtime.model = mock.Mock(last_response_metadata={})
            runtime.model.complete.side_effect = [
                choose(topic="checks"),
                call("preview_project_sync", args),
                call("apply_project_sync", {**args, "plan_token": token}),
                {"content": "已完成"},
            ]
            pending = runtime.start("同步项目 Skill。验证命令改为 pytest -q。", project_path=path)
            self.assertEqual(pending["status"], "waiting_approval", pending)
            self.assertEqual(self.path.read_bytes(), initial)
            if not approved:
                runtime.reject(pending["run_id"])
                self.assertEqual(self.path.read_bytes(), initial)
                continue
            done = runtime.approve(pending["run_id"], pending["pending_approval"]["approval_id"])
            self.assertEqual(done["status"], "completed", done)
            text = self.path.read_text(encoding="utf-8")
            self.assertIn("- 验证：pytest -q", text)
            self.assertIn("<!-- AI_SKILL_HUB:START -->", text)
