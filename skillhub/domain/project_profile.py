"""Round-trip the project form in AGENTS.md, independently of the Skill index."""

import re

from .agent_index import AGENTS_MANAGED_END, AGENTS_MANAGED_START
from .project_rules import RULES_END, RULES_START, rules_span


FIELDS = {
    "overview": ("项目说明", "Project overview"),
    "environment": ("目录与环境", "Directories and environment"),
    "run": ("运行与调试", "Run and debug"),
    "verify": ("测试与验收", "Tests and acceptance"),
    "limits": ("修改限制", "Editing constraints"),
    "delivery": ("交付要求", "Delivery requirements"),
}
PREFIX = "<!-- SKILLHUB_PROJECT:"
START = PREFIX + "START -->"
END = PREFIX + "END -->"
TITLES = ("## 项目规约", "## Project rules")
INVALID = "规约区块不完整或重复，请先编辑 AGENTS.md / Check the rules markers in AGENTS.md"


def _span(text, start, end):
    if start not in text and end not in text:
        return None
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
        raise ValueError(INVALID)
    return text.index(start), text.index(end) + len(end)


def read_profile(text):
    """Only read explicitly marked fields. Unmarked prose belongs to the author."""
    index = _span(text, AGENTS_MANAGED_START, AGENTS_MANAGED_END)
    section = _span(text, START, END)
    rules = rules_span(text)
    if index and section and index[0] < section[1] and section[0] < index[1]:
        raise ValueError(INVALID)
    manual = text if not index else text[:index[0]] + text[index[1]:]
    if rules:
        manual = manual.replace(text[rules[0]:rules[1]], "", 1)
    fields = dict.fromkeys(FIELDS, "")
    language = None
    if section:
        body = text[section[0] + len(START):section[1] - len(END)].replace("\r\n", "\n")
        parts = body.split(PREFIX)
        if parts[0].strip() not in TITLES or len(parts) < 2:
            raise ValueError(INVALID)
        language = TITLES.index(parts[0].strip())
        for part in parts[1:]:
            key, _, value = part.partition(" -->\n")
            if key not in fields or fields[key]:
                raise ValueError(INVALID)
            heading = "### " + FIELDS[key][language] + "\n"
            if not value.startswith(heading) or not value[len(heading):].strip():
                raise ValueError(INVALID)
            fields[key] = value[len(heading):].strip("\n")
        manual = manual.replace(text[section[0]:section[1]], "", 1)
    if PREFIX in manual or text.count(PREFIX) != (2 + sum(bool(v) for v in fields.values()) if section else 0):
        raise ValueError(INVALID)
    return {
        "fields": fields, "has_manual": bool(manual.strip()), "auto_maintenance": bool(rules),
        "status": "configured" if section else "manual" if manual.strip() else "empty",
        "language": language, "section": section, "index": index,
    }


def merge_profile(text, fields, language):
    if not isinstance(fields, dict) or fields.keys() != FIELDS.keys():
        raise ValueError("项目配置字段不完整 / Incomplete project settings")
    current = read_profile(text)
    lang = current["language"]
    if lang is None:
        lang = 0 if language == "zh" else 1
    newline = "\r\n" if "\r\n" in text else "\n"
    sections = []
    for key, titles in FIELDS.items():
        value = fields[key]
        if not isinstance(value, str) or any(token in value for token in (PREFIX, "AI_SKILL_HUB:", RULES_START, RULES_END, "\x00")):
            raise ValueError("请移除保留的区块标记 / Reserved marker in project settings")
        if value.strip():
            value = value.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
            sections.append(f"{PREFIX}{key} -->\n### {titles[lang]}\n\n{value}")
    block = ""
    if sections:
        block = (START + "\n" + TITLES[lang] + "\n\n" + "\n\n".join(sections) + "\n\n" + END)
        block = block.replace("\n", newline)
    if current["section"]:
        start, end = current["section"]
        return text[:start] + block + text[end:]
    if not block:
        return text
    # Insert before the index, leaving every existing byte outside the new section intact.
    pos = current["index"][0] if current["index"] else len(text)
    before, after = text[:pos], text[pos:]
    gap = "" if not before or before.endswith(newline * 2) else newline if before.endswith(newline) else newline * 2
    return before + gap + block + (newline * 2 if after else newline) + after
