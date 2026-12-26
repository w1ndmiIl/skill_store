"""Chinese display summaries never edit source instructions or start a model request."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from main import Api
from skillhub.domain.display_summary import apply_local_summary, has_chinese_description


class DisplaySummaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.library = self.root / "library"
        self.library.mkdir()
        api = self.api = Api.__new__(Api)
        api.skills_dir = str(self.library)
        api.projects = []
        api.language = "zh"
        api.ai_display_translation = api.ai_import_optimization = False
        api.deepseek_api_key = "synthetic"
        api.deepseek_model = "test"
        api.api_base = "https://example.invalid/v1"
        api._agent_memory = mock.Mock()
        api._codex_global_skill_state = lambda *args: {}
        post = mock.patch("requests.post", side_effect=AssertionError("No model call expected"))
        self.post = post.start()
        self.addCleanup(post.stop)

    @staticmethod
    def package(root, name, description, extra=""):
        path = root / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {name}\ndescription: {description}\n{extra}---\n# Instructions\n", encoding="utf-8")
        return path

    def test_existing_english_skills_get_workflow_specific_chinese_display_only(self):
        examples = {
            "Reviews and improves iOS, macOS, and cross-platform UI/UX designs using Apple's Human Interface Guidelines. Evaluates accessibility, typography.": "无障碍",
            "Design and build native-feeling macOS application UIs.": "macOS 原生风格",
            "AI-driven workflow for generating editable PPTX decks and slides, filling native PPTX templates.": "填充原生模板",
            "Use when a user needs lawful academic full text, CNKI institutional access.": "知网",
            "Complete automated literature discovery pipeline: multi-source search and scoring.": "多源检索",
            "Build a source-grounded deep-reading Paper Card for a scientific paper, preprint, PDF.": "精读卡片",
            "Internal shared-reference support package for installed Nature Skills. Do not invoke it as a standalone workflow.": "不可作为独立",
            "Proposal-first scientific writing pipeline. Use for composing research proposals.": "研究计划书",
        }
        originals = {}
        for i, description in enumerate(examples):
            path = self.package(self.library, f"sample-{i}", description)
            originals[path] = path.read_bytes()
        skills = self.api.get_skills()
        self.assertEqual(len(skills), len(examples))
        for skill in skills:
            self.assertIn(examples[skill["description"]], skill["display_description"])
            self.assertEqual(skill["display_description_source"], "local")
        self.api.language = "en"
        self.assertFalse(any("display_description" in skill for skill in self.api.get_skills()))
        self.assertEqual(originals, {path: path.read_bytes() for path in originals})
        self.assertFalse(Path(self.api._display_localizations_path()).exists())
        self.post.assert_not_called()

    def test_native_author_cache_change_and_unsupported_text(self):
        path = self.package(self.library, "demo", "Convert Markdown to PDF.")
        skill = self.api.get_skills()[0]
        self.assertEqual(skill["display_description"], "将 Markdown 文档转换为 PDF 文件。")
        record = {"source_signature": self.api._display_metadata_signature(skill),
                  "translations": {"zh": {"description": "专用译文"}}}
        self.api._persist_display_localizations({"demo": record})
        self.assertEqual(self.api.get_skills()[0]["display_description"], "专用译文")
        self.package(self.library, "demo", "Generate reports from CSV files.")
        self.assertIn("生成报告", self.api.get_skills()[0]["display_description"])
        self.package(self.library, "demo", "Generate reports.", "description_zh: 作者提供的说明\n")
        self.assertEqual(self.api.get_skills()[0]["display_description"], "作者提供的说明")
        self.package(self.library, "demo", "检查 Python 代码。")
        self.assertNotIn("display_description", self.api.get_skills()[0])
        self.package(self.library, "demo", "Zyxw unknown task.")
        self.assertIn("暂时无法概括", self.api.get_skills()[0]["display_description"])
        self.assertIn("Zyxw", path.read_text(encoding="utf-8"))
        self.post.assert_not_called()

    def test_optional_package_interface_is_cached_invalidated_and_scoped(self):
        package = self.package(self.library, "sample", "Analyze logs.")
        yaml = package.parent / "agents" / "openai.yaml"
        yaml.parent.mkdir()
        yaml.write_text("interface:\n  short_description: 日志异常分析\n", encoding="utf-8")
        self.assertEqual(self.api.get_skills()[0]["display_description"], "日志异常分析")
        yaml.write_text("interface:\n  short_description: 日志分析（新）\n", encoding="utf-8")
        self.assertEqual(self.api.get_skills()[0]["display_description"], "日志分析（新）")
        with mock.patch("skillhub.infrastructure.display_sources.is_path_reparse_point", return_value=True):
            self.assertEqual(self.api.get_skills()[0]["display_description_source"], "local")
        yaml.write_text("[invalid", encoding="utf-8")
        self.assertEqual(self.api.get_skills()[0]["display_description"], "分析日志。")

    def test_manual_preview_and_import_preserve_description_and_cover_collections(self):
        package = self.package(self.root, "demo", "Extract text from PDF files.")
        original = package.read_bytes()
        preview = self.api.preview_skill_import(str(package.parent))
        self.assertIn("提取文本", preview["display_description"])
        self.assertEqual(preview["display_language"], "zh")
        self.assertFalse(preview["display_translation_used"])
        self.assertTrue(self.api.apply_skill_import(preview["token"])["ok"])
        self.assertEqual((self.library / "demo" / "SKILL.md").read_bytes(), original)
        self.assertEqual(self.api.get_skills()[0]["display_description"], preview["display_description"])
        for i in range(9):
            self.package(self.root / "repo" / "skills", f"chart-{i}", "Generate charts from CSV files.")
        self.api.ai_display_translation = True
        group = self.api.preview_skill_import(str(self.root / "repo"))
        self.assertEqual(len(group["collection_items"]), 9)
        for child in group["collection_items"]:
            self.assertIn("生成图表", child["display_description"])
        self.post.assert_not_called()

    def test_english_prose_with_chinese_triggers_gets_a_real_local_summary(self):
        source = ("Create or improve a Chinese academic PPTX from a scientific paper or research reading notes, "
                  "with source figures and speaker notes. Use for 论文做PPT、文献汇报、组会PPT.")
        self.assertFalse(has_chinese_description(source))
        self.assertFalse(has_chinese_description("Review code. Keywords: 审查代码"))
        self.assertTrue(has_chinese_description("使用 PyTorch Lightning 和 CUDA 训练模型。"))
        basic = {"description": "Create scientific figures in Python or R. Use for 论文配图。"}
        apply_local_summary(basic)
        self.assertEqual(basic["display_description"], "用 Python 或 R 创建科研图表。")
        nominal = {"description": "本技能用于 Excel。"}
        apply_local_summary(nominal)
        self.assertNotIn("display_description", nominal)
        path = self.package(self.root, "talk", source)
        preview = self.api.preview_skill_import(str(path.parent))
        self.assertIn("逐页讲稿", preview["display_description"])
        self.assertNotIn("Use for", preview["display_description"])
        self.assertTrue(self.api.apply_skill_import(preview["token"])["ok"])
        item = self.api.get_skills()[0]
        self.assertEqual(item["display_description"], preview["display_description"])
        self.assertEqual(item["description"], source)
        self.assertIsNotNone(self.api._description_candidate(str(self.library), "talk", {}))
        self.post.assert_not_called()

    def test_concise_display_skips_trigger_lists_without_losing_restrictions(self):
        summary = "根据研究问题和实验结果撰写项目报告，标明证据来源。"
        examples = "当用户要求整理以下内容时使用。" + "课程作业、开题报告、项目总结等。" * 4
        path = self.package(self.root, "draft", "本技能用于" + summary + examples)
        original = path.read_bytes()
        preview = self.api.preview_skill_import(str(path.parent))
        self.assertEqual(preview["display_description"], summary)
        self.assertTrue(self.api.apply_skill_import(preview["token"])["ok"])
        self.assertEqual(self.api.get_skills()[0]["display_description"], summary)
        self.assertEqual((self.library / "draft/SKILL.md").read_bytes(), original)
        restricted = {"description": summary + examples + "仅供内部使用，禁止公开发布。"}
        apply_local_summary(restricted)
        self.assertIn("禁止公开发布", restricted.get("display_description", restricted["description"]))
        self.post.assert_not_called()

    def test_compatible_display_fields_survive_catalog_and_description_queue(self):
        nested = ("metadata:\n  title: 实验报告\n  category: 科研学术\n"
                  "  emoji: 🧪\n  tags: [实验, 报告]\n")
        path = self.package(self.library, "report", "Generate reports from CSV files.", nested)
        row = self.api.get_skills()[0]
        self.assertEqual((row["title"], row["emoji"], row["tags"], row["category"]),
                         ("实验报告", "🧪", ["实验", "报告"], "科研学术"))
        signature, fields = self.api._description_candidate(str(self.library), "report", {})
        self.assertEqual(signature, self.api._display_metadata_signature(row))
        self.assertEqual(fields["title"], "实验报告")
        self.package(self.library, "report", "Generate reports.", "title: 原始标题\ncategory: 原始分类\n" + nested)
        row = self.api.get_skills()[0]
        self.assertEqual((row["title"], row["category"]), ("原始标题", "原始分类"))
        self.assertIn("  title: 实验报告", path.read_text(encoding="utf8"))

    def test_bilingual_preview_keeps_chinese_for_the_chinese_ui(self):
        source = "整理实验结果，生成中文报告。"
        path = self.package(self.root, "report", source)
        self.api.ai_display_translation = True
        self.post.side_effect = None
        self.post.return_value = mock.Mock(status_code=200, json=lambda: {
            "choices": [{"message": {"content": '{"title":"Report","description":"Create a research report."}'}}]})
        preview = self.api.preview_skill_import(str(path.parent))
        self.assertEqual(preview["display_language"], "zh")
        self.assertEqual(preview["display_description"], source)
        self.assertTrue(self.api.apply_skill_import(preview["token"])["ok"])
        self.api.language = "en"
        translated = self.api.get_skills()[0]
        self.assertEqual(translated["display_description"], "Create a research report.")
        self.assertEqual(translated["display_description_source"], "ai")
        self.assertEqual(translated["description"], source)
        self.post.assert_called_once()

    def test_background_batch_is_bound_to_committed_metadata_not_scans(self):
        api = self.api
        api.ai_display_translation = True
        self.package(self.library, "legacy", "Review code.")
        (self.library / "plain.md").write_text("# Plain\n\nPrivate body text.", encoding="utf-8")
        self.package(self.library, "placeholder", "此技能暂无详细描述信息。")
        api._queue_import_descriptions(["plain.md", "placeholder"])
        self.assertEqual(api.complete_import_descriptions()["updated"], 0)
        for name in ("alpha", "beta"):
            self.assertTrue(api.ai_save_skill({"filename": name, "description": "Analyze logs.",
                                                "content": "# PRIVATE_BODY\nDo not send my instructions."})["ok"])
        api.ai_save_skill({"filename": "native", "description": "分析日志。", "content": "# Native"})
        self.assertEqual({s["filename"] for s in api.get_skills() if s.get("display_translation_pending")},
                         {"alpha", "beta"})
        self.post.assert_not_called()
        self.post.side_effect = None
        self.post.return_value = mock.Mock(status_code=200, json=lambda: {
            "choices": [{"message": {"content": '{"0":"分析应用日志，定位异常。","1":"Untranslated"}'}}]})
        self.assertEqual(api.complete_import_descriptions()["updated"], 1)
        self.post.assert_called_once()
        payload = self.post.call_args.kwargs["json"]["messages"][-1]["content"]
        self.assertNotIn("PRIVATE_BODY", payload)
        self.assertNotIn("legacy", payload)
        self.assertNotIn(str(self.library), payload)
        skills = {s["filename"]: s for s in api.get_skills()}
        self.assertEqual(skills["alpha"]["display_description"], "分析应用日志，定位异常。")
        self.assertEqual(skills["alpha"]["display_description_source"], "ai")
        self.assertIn("动作、处理对象和结果", self.post.call_args.kwargs["json"]["messages"][0]["content"])
        self.assertEqual(skills["beta"]["display_description"], "分析日志。")
        self.assertEqual(api.complete_import_descriptions()["updated"], 0)
        self.assertNotIn("定位异常", (self.library / "alpha" / "SKILL.md").read_text(encoding="utf-8"))

    def test_pending_work_expires_on_setting_changes_and_concurrent_edits(self):
        api = self.api
        api.ai_display_translation = True
        path = self.package(self.library, "demo", "Review code.")
        api._queue_import_descriptions(["demo"])
        api.api_base = "https://other.invalid/v1"
        self.assertEqual(api.complete_import_descriptions()["updated"], 0)
        api._queue_import_descriptions(["demo"])
        api.ai_display_translation = False
        self.assertEqual(api.complete_import_descriptions()["updated"], 0)
        self.post.assert_not_called()
        api.ai_display_translation = True
        api._queue_import_descriptions(["demo"])

        def delayed_response(*args):
            self.package(self.library, "demo", "Generate charts.")
            return {"0": "这次译文已过期"}

        with mock.patch.object(api, "_request_import_descriptions", side_effect=delayed_response):
            self.assertEqual(api.complete_import_descriptions()["updated"], 0)
        self.assertIn("Generate charts.", path.read_text(encoding="utf-8"))
        self.assertFalse(Path(api._display_localizations_path()).exists())

    def test_large_collection_batches_only_after_approval(self):
        api = self.api
        api.ai_display_translation = True
        for i in range(9):
            self.package(self.root / "repo" / "skills", f"log-{i}", f"Analyze logs for service {i}.")
        preview = api.preview_skill_import(str(self.root / "repo"))
        self.assertEqual(api.complete_import_descriptions()["updated"], 0)
        result = api.apply_skill_import(preview["token"])
        self.assertTrue(result.get("ok"), result)
        self.post.assert_not_called()
        with mock.patch.object(api, "_request_import_descriptions",
                               side_effect=lambda items, ctx: {k: "分析服务日志。" for k in items}) as translate:
            self.assertEqual(api.complete_import_descriptions(), {"updated": 8, "remaining": True})
            self.assertEqual(api.complete_import_descriptions(), {"updated": 1, "remaining": False})
            self.assertEqual(translate.call_count, 2)
        self.assertTrue(all(s["display_description"] == "分析服务日志。" for s in api.get_skills()))

    def test_ai_save_and_remote_install_are_localized_after_install(self):
        self.assertTrue(self.api.ai_save_skill({"filename": "demo", "description": "Review code.",
                                                "content": "# Demo\n\nReview code."})["ok"])
        remote = self.package(self.root, "from-github", "Generate slides.").read_bytes()
        with mock.patch("requests.get", return_value=mock.Mock(status_code=200, content=remote)):
            preview = self.api._tool_preview_remote_skill_install({
                "repository": "https://github.com/example/demo", "skill_path": "skills/from-github/SKILL.md",
                "install_name": "from-github",
            })
        result = self.api._tool_apply_remote_skill_install({
            "preview_token": preview["preview_token"], "install_name": "from-github",
            "expected_sha256": preview["source_sha256"],
        })
        self.assertTrue(result["ok"])
        installed = {s["filename"]: s for s in self.api.get_skills()}
        self.assertIn("审查代码", installed["demo"]["display_description"])
        self.assertIn("生成幻灯片", installed["from-github"]["display_description"])
        self.assertEqual((self.library / "from-github" / "SKILL.md").read_bytes(), remote)
        self.post.assert_not_called()

    def test_invalid_translation_and_missing_source_do_not_fabricate_a_capability(self):
        self.package(self.library, "sample", "Generate diagrams.")
        self.api.ai_display_translation = True
        self.post.side_effect = None
        response = mock.Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": '{"title":"demo","description":"Generate diagrams."}'}}]}
        self.post.return_value = response
        translated = self.api._translate_import_display_metadata(str(self.library / "sample"), "standard")
        self.assertIn("error", translated)
        self.assertNotIn("localization", translated)
        meta = {"title": "sample", "description": ""}
        apply_local_summary(meta)
        self.assertIn("暂时无法概括", meta["display_description"])
        self.assertTrue(has_chinese_description("使用 GitHub CLI 打开 Pull Request。"))
