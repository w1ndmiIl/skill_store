"""Small, human-readable project conventions shared with coding assistants."""

import re


RULES_START = "<!-- SKILLHUB_RULES:START -->"
RULES_END = "<!-- SKILLHUB_RULES:END -->"
GUIDANCE = {
    "zh": (
        "## 项目关键约定\n\n"
        "完成修改后，仅当后续工作依赖的长期约定发生变化时，主动更新本节。"
        "按目录、环境、启动、验证、边界、交付分项，用「- 主题：做法」各写一行。"
        "原位修订、去重、删去失效项，保留手写规约、表单和技能索引。"
        "不记日常改动、临时状态、日志或密钥。"
    ),
    "en": (
        "## Project conventions\n\n"
        "After editing, update this section only when a lasting convention affects future work. "
        "Use one actionable line per topic (Paths, Environment, Run, Checks, Limits, Delivery) as '- Topic: rule'. "
        "Revise in place, deduplicate and remove obsolete entries. Preserve manual rules, form fields "
        "and the skill index. Omit routine changes, temporary state, logs and secrets."
    ),
}
TOPICS = {
    "paths": ("目录", "Paths"),
    "environment": ("环境", "Environment"),
    "run": ("启动", "Run"),
    "checks": ("验证", "Checks"),
    "limits": ("边界", "Limits"),
    "delivery": ("交付", "Delivery"),
}


def rules_span(text):
    """Reject partial, duplicate or nested markers rather than guessing ownership."""
    if RULES_START not in text and RULES_END not in text:
        return None
    error = "项目关键约定标记异常，请检查 AGENTS.md / Invalid project convention markers"
    if text.count(RULES_START) != 1 or text.count(RULES_END) != 1:
        raise ValueError(error)
    start, end = text.index(RULES_START), text.index(RULES_END) + len(RULES_END)
    if start >= end:
        raise ValueError(error)
    for prefix in ("AI_SKILL_HUB", "SKILLHUB_PROJECT"):
        opening, closing = f"<!-- {prefix}:START -->", f"<!-- {prefix}:END -->"
        if opening in text[start:end] or closing in text[start:end] or (
            text[:start].count(opening) != text[:start].count(closing)
        ):
            raise ValueError(error)
    return start, end


def ensure_rules(text, language):
    """Insert once, immediately before the index when present, without reformatting other text."""
    if rules_span(text):
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    block = "\n".join((RULES_START, GUIDANCE.get(language, GUIDANCE["zh"]), RULES_END))
    pos = text.find("<!-- AI_SKILL_HUB:START -->")
    before, after = (text[:pos], text[pos:]) if pos >= 0 else (text, "")
    gap = "" if not before.lstrip("\ufeff") or before.endswith(newline * 2) else (
        newline if before.endswith(newline) else newline * 2
    )
    merged = before + gap + block.replace("\n", newline) + newline + (newline if after else "") + after
    rules_span(merged)
    return merged


def _equivalent(value):
    return " ".join(value.replace("`", "").strip().rstrip("。；").split())


def update_rule(text, topic, value):
    """Update one labelled line only. Unknown lines, manual content and the index stay intact."""
    span = rules_span(text)
    if not span or topic not in TOPICS:
        return text
    start, end = span
    block = text[start:end]
    zh = "## 项目关键约定" in block
    labels = TOPICS[topic]
    prefix = "- " + (labels[0] + "：" if zh else labels[1] + ": ")
    line = prefix + value
    normalized = _equivalent(value)
    if not normalized or any(_equivalent(part).endswith(normalized) for part in text.splitlines()):
        return text
    pattern = r"(?m)^- (?:%s)[ \t]*[:：][^\r\n]*" % "|".join(labels)
    matches = list(re.finditer(pattern, block))
    if len(matches) > 1:
        raise ValueError("同一主题有多条约定，请手动整理 / Multiple conventions for the same topic")
    if matches:
        old = matches[0]
        block = block[:old.start()] + line + block[old.end():]
    else:
        newline = "\r\n" if "\r\n" in block else "\n"
        body = block[:-len(RULES_END)].rstrip("\r\n")
        if len(re.findall(r"(?m)^- ", body)) >= len(TOPICS):
            raise ValueError("关键约定已满，请先精简 / Please condense existing conventions")
        gap = newline if re.search(r"(?m)^- ", body) else newline * 2
        block = body + gap + line + newline + RULES_END
    return text[:start] + block + text[end:]
