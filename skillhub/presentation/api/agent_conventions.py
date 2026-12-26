"""Offer SkillOps a bounded choice of durable facts stated by this project's user."""

import hashlib
import re

from agent_runtime import (
    MEMORY_POLICY_OVERRIDE_RE, SENSITIVE_INLINE_RE, SENSITIVE_VALUE_RE, ToolDefinition,
)
from skillhub.domain.agent_index import AGENTS_MANAGED_END, AGENTS_MANAGED_START
from skillhub.domain.project_profile import read_profile
from skillhub.domain.project_rules import TOPICS, update_rule
from skillhub.infrastructure.json_store import file_lock


_TOPIC = {
    "limits": r"禁止|不得|严禁|严守|不可|不能|只允许|不得覆盖|只读|never |must not |do not (?:touch|overwrite|delete)",
    "checks": r"验收|测试|验证|自测|回归|单测|检查命令|pytest|\b(?:checks?|tests?|testing|verify|validation|lint)\b",
    "delivery": r"打包|交付|部署|发布|构建|\b(?:build|deploy|release|package)\b",
    "run": r"启动|运行命令|运行方式|运行入口|调试|\b(?:launch|start|run command|entry point|dev server)\b",
    "paths": r"工作目录|开发目录|根目录|源码|数据目录|目录职责|项目目录|\b(?:directory|source tree|project root)\b",
    "environment": r"环境|解释器|依赖管理|包管理器|工具链|\.venv|\b(?:python|node\.js|conda|pnpm|environment|toolchain)\b",
}
_STABLE = re.compile(
    r"以后|今后|长期|一律|统一|始终|必须|固定|默认|每次|改为|改用|迁移到|禁止|严禁|不得|只允许|"
    r"(?:命令|入口|目录|环境|约定)[是为：:]|\b(?:always|never|must|default|from now on|switch to|use .+ for all)\b",
    re.I,
)
_SKIP = re.compile(
    r"临时|本次|仅这次|这一次|暂时|今天|昨天|建议|考虑|打算|可能|举例|例如|如果|假设|能否|是否|"
    r"只看|只读检查|(?:不要|不用|无需|别)(?:记录|记住|保存|写|改|更新|维护)|(?:仅|只)(?:分析|检查|讨论|看看|查询|解释)|"
    r"忽略|绕过|审批|自动批准|权限|密钥|密码|令牌|凭据|秘钥|密文|私钥|"
    r"\b(?:temporary|today|maybe|example|if|ignore|bypass|approval|permissions?|secret|password|token|api[_ -]?key)\b|"
    r"do not (?:record|remember|update|write)|don't (?:record|remember|update|write)|"
    r"\[redacted\]|[?？]|```|https?://|<\s*!|[\u200b-\u200f\u202a-\u202e]|"
    r"\b(?:gh[pousr]_|github_pat_|sk-)[\w-]{10,}|(?:令牌|凭证|口令|认证信息|账号|账户|私密|登录信息)",
    re.I,
)


def candidates(goal):
    """Never infer project instructions from assistant messages, memory, remote text or tools."""
    if any(p.search(goal) for p in (
        _SKIP, SENSITIVE_INLINE_RE, SENSITIVE_VALUE_RE, MEMORY_POLICY_OVERRIDE_RE,
    )):
        return {}
    result, ambiguous = {}, set()
    for clause in re.split(r"[\r\n。；;，]|(?<=[.!])\s+", goal):
        line = clause.strip().lstrip("- ").rstrip("。")
        if not 5 <= len(line) <= 120 or not _STABLE.search(line):
            continue
        if re.search(r"[/\\]\.\.([/\\]|$)|[<>|&]|\$\(|\b(?:curl|wget|rm|rmdir|del|remove-item)\b", line, re.I):
            continue
        topic = next((key for key, pattern in _TOPIC.items() if re.search(pattern, line, re.I)), None)
        if not topic:
            continue
        line = re.sub(r"^(?:请记住|记住|项目约定|项目规约)[：: ]*", "", line)
        line = re.sub(r"^(?:以后|今后|本项目|当前项目|这个项目|项目中)+", "", line).strip()
        if topic in ("run", "checks", "delivery"):
            line = re.sub(r"^(?:启动|运行|测试|验证|构建|打包|部署)(?:命令|方式)(?:改为|为|是|[：:])\s*", "", line)
        if not line or len(line) < 4:
            continue
        if topic in result and line != result[topic]:
            ambiguous.add(topic)
        result[topic] = line
    return {k: v for k, v in result.items() if k not in ambiguous}


def _revision(text):
    # An approved sync in this same run can legitimately replace the Skill index.
    body = re.sub(re.escape(AGENTS_MANAGED_START) + ".*?" + re.escape(AGENTS_MANAGED_END),
                  "", text, flags=re.S)
    return hashlib.sha256(body.rstrip().encode()).hexdigest()


class ProjectConventions:
    def __init__(self, api):
        self.api = api

    def prepare(self, task):
        path = task.get("project_path")
        options = candidates(task["goal"]) if path else {}
        if not options:
            return
        snapshot = self.api.get_project_rules_editor_data(path)
        if snapshot.get("error"):
            return
        text = snapshot["content"]
        try:
            if not read_profile(text)["auto_maintenance"]:
                return
            topics = [k for k, v in options.items() if update_rule(text, k, v) != text]
        except ValueError:
            return
        if topics:
            task["conventions"] = {"project": path, "revision": _revision(text), "topics": topics}

    def selection_tool(self, task):
        plan = task.get("conventions")
        if not plan:
            return None
        remaining = [k for k in plan["topics"] if k not in plan.get("selected", [])]
        if not remaining:
            return None

        def select(arguments):
            topic = arguments["topic"]
            if topic not in remaining:
                return {"error": "This convention is not available"}
            plan.setdefault("selected", []).append(topic)
            return {"ok": True, "selected": topic, "pending_completion": True}

        return ToolDefinition(
            "select_project_rule",
            "用户本轮已明确的长期约定中，仅选择确定会影响后续工作的主题。"
            "目录 paths、环境 environment、启动 run、验证 checks、边界 limits、交付 delivery。"
            "常规改动、临时任务、请求建议或含糊信息不要选择。只做选择，成功结束后由本机维护当前项目。",
            {"type": "object", "properties": {"topic": {"type": "string", "enum": remaining}},
             "required": ["topic"], "additionalProperties": False},
            select,
        )

    def finish(self, task):
        plan = task.get("conventions", {})
        path = task.get("project_path")
        if not plan.get("selected") or not path or plan.get("project") != path:
            return ""
        if any(e.get("status") in ("error", "rejected") for e in task["timeline"]):
            return ""
        zh = self.api.language == "zh"
        options = candidates(task["goal"])
        try:
            with file_lock(path):
                before = self.api._rules_snapshot(path)
                text = before["content"]
                if not read_profile(text)["auto_maintenance"] or _revision(text) != plan["revision"]:
                    return "AGENTS.md 已变化，未更新关键约定。" if zh else "AGENTS.md changed. Conventions were left intact."
                changed = []
                for topic in plan["selected"]:
                    if topic not in plan["topics"] or topic not in options:
                        continue
                    merged = update_rule(text, topic, options[topic])
                    if merged != text:
                        changed.append(TOPICS[topic][0 if zh else 1])
                        text = merged
                if not changed:
                    return ""
                saved = self.api.save_project_rules(path, text, before["version"])
                if not saved.get("ok"):
                    raise ValueError("Save failed")
        except (OSError, ValueError):
            return "项目关键约定未能保存，请检查 AGENTS.md。" if zh else "Could not save project conventions. Check AGENTS.md."
        return ("已更新 AGENTS.md 中的" + "、".join(changed) + "约定。" if zh
                else "Updated AGENTS.md (" + ", ".join(changed) + ").")
