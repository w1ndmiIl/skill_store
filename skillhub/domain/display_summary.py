"""Local, display-only Chinese summaries derived from a Skill's declared metadata."""

from functools import lru_cache
import re


_EMPTY = {
    "", "此技能暂无详细描述信息。", "导入的技能规范；启用前请确认其适用范围。",
    "Imported skill guideline. Review its scope before enabling it.",
}


def is_blank_description(text):
    return not isinstance(text, str) or text.strip() in _EMPTY


def has_chinese_description(text: str) -> bool:
    """Allow technical, mixed-language descriptions without treating a product name as prose."""
    if is_blank_description(text):
        return False
    sample = text.strip()[:1000]
    return bool(re.search(r"[\u3400-\u9fff]{2}", sample)) and not re.search(r"[\u3040-\u30ff]", sample)


# A small vocabulary for common Skill tasks. Keep unrecognized product names intact.
_VERBS = {
    "generate generates generating produce produces producing": "生成",
    "create creates creating": "创建", "build builds building develop develops": "开发",
    "design designs designing": "设计", "write writes writing": "编写",
    "review reviews reviewing inspect inspects": "审查", "check checks checking": "检查",
    "edit edits editing": "编辑", "improve improves improving optimize optimizes": "优化",
    "convert converts converting transform transforms": "转换",
    "extract extracts extracting": "提取", "export exports exporting": "导出",
    "translate translates translating": "翻译", "summarize summarizes summarizing": "总结",
    "analyze analyzes analyzing analyse analyses": "分析", "test tests testing": "测试",
    "debug debugs debugging": "调试", "fix fixes fixing repair repairs": "修复",
    "search searches searching find finds": "查找", "manage manages managing": "管理",
    "organize organizes organizing": "整理", "compare compares comparing": "比较",
    "automate automates automating": "自动处理", "validate validates": "验证",
    "plan plans planning": "规划", "monitor monitors monitoring": "监控",
    "deploy deploys deploying": "部署", "run runs running": "运行",
    "format formats formatting": "格式化", "read reads reading": "读取",
    "scrape scrapes scraping": "抓取", "visualize visualizes": "可视化展示",
}
_ACTION = {word: action for words, action in _VERBS.items() for word in words.split()}
_TOPICS = {
    "research papers": "研究论文", "academic papers": "学术论文", "scientific figures": "科研图表",
    "literature reviews": "文献综述", "pull requests": "拉取请求", "source code": "源代码",
    "code reviews": "代码审查", "unit tests": "单元测试", "test cases": "测试用例",
    "user interfaces": "用户界面", "web pages": "网页", "websites": "网站",
    "design systems": "设计系统", "web apps": "Web 应用", "technical documents": "技术文档",
    "data analysis": "数据分析", "slide decks": "演示文稿", "presentations": "演示文稿",
    "slides": "幻灯片", "templates": "模板", "documents": "文档", "documentation": "文档",
    "spreadsheets": "电子表格", "diagrams": "示意图", "charts": "图表", "reports": "报告",
    "papers": "论文", "articles": "文章", "references": "参考文献", "citations": "引文",
    "research proposals": "研究计划书", "research plans": "研究计划", "opening reports": "开题报告",
    "scientific writing": "科研写作", "research": "研究", "literature": "文献", "preprints": "预印本",
    "screenshots": "屏幕截图", "bookmarks": "书签", "web applications": "Web 应用",
    "archives": "归档文件", "repositories": "代码仓库", "commits": "代码提交",
    "user guides": "用户指南", "documentation sites": "文档网站", "meeting minutes": "会议纪要",
    "visualizations": "可视化图表", "translations": "翻译", "mathematics": "数学",
    "videos": "视频", "images": "图像", "photos": "照片", "posters": "海报",
    "tables": "表格", "text": "文本", "data": "数据", "datasets": "数据集", "files": "文件",
    "logs": "日志", "code": "代码", "bugs": "程序缺陷", "tests": "测试", "scripts": "脚本",
    "components": "组件", "applications": "应用", "dashboards": "仪表盘", "layouts": "布局",
    "databases": "数据库", "queries": "查询",
    "emails": "邮件", "notes": "笔记", "summaries": "摘要", "prompts": "提示词",
}
_TOPICS.update({k[:-1]: v for k, v in _TOPICS.items() if k.endswith("s") and not k.endswith(("ies", "is", "cs", "minutes"))})
_TOPICS.update({"summary": "摘要", "query": "查询", "repository": "代码仓库"})
_TERMS = re.compile(r"\b(?:" + "|".join(sorted(_TOPICS, key=len, reverse=True)) + r")\b", re.I)
_FORMAT = re.compile(r"\b(?:pdf|docx?|xlsx?|pptx?|csv|json|xml|html|markdown|sql|svg|png|yaml)\b", re.I)


def _subject(text: str) -> str:
    """Extract a short object phrase, retaining names such as React or Excel."""
    text = re.split(r"\s+(?:using|with|that|when|which|for|by|based on)\s+|[,;:]", text, maxsplit=1, flags=re.I)[0]
    text = re.sub(r"^(?:(?:the|an?|your|any|new|existing|custom)\s+)+", "", text.strip(), flags=re.I)
    match = _TERMS.search(text)
    if match:
        prefix = text[:match.start()].strip()
        label = _TOPICS[match[0].lower()]
        # Avoid turning an entire English clause into a modifier.
        if prefix and len(prefix.split()) <= 3 and len(prefix) <= 32:
            fmt = _FORMAT.search(prefix)
            if fmt:
                return f"{fmt[0]} {label}"
            if re.fullmatch(r"[A-Z][a-zA-Z0-9.+#-]*", prefix):
                return f"{prefix} {label}"
        return label
    fmt = _FORMAT.search(text)
    if fmt:
        return fmt[0] + (" 文档" if fmt[0].casefold() == "markdown" else " 文件")
    # Unknown technical names (e.g. Redis) are useful. Do not present an
    # arbitrary English sentence with a Chinese prefix as a translation.
    if len(text) <= 36 and len(text.split()) <= 3 and re.search(r"[A-Z0-9]", text):
        return text
    return ""


def _topic_summary(source: str) -> str:
    """Describe recognizable workflows without matching filenames or inferring missing steps."""
    if "academic full text" in source:
        options = [label for key, label in (
            ("cnki", "知网机构访问"), ("oa retrieval", "开放获取检索"),
            ("publisher api", "出版商 API"), ("supporting information", "补充材料下载")
        ) if key in source]
        return "通过合规途径获取学术论文全文" + ("，支持" + "、".join(options) if options else "") + "。"
    if "literature discovery" in source and "pipeline" in source:
        steps = [label for key, label in (
            ("multi-source search", "多源检索"), ("scoring", "文献评分"), ("fine reading", "精读"),
            ("formatted delivery", "格式化交付"), ("archival", "归档"),
        ) if key in source]
        return "用于文献发现" + ("，涵盖" + "、".join(steps) if steps else "") + "。"
    if "paper card" in source and "deep-reading" in source:
        formats = [label for label in ("PDF", "DOI", "arXiv") if label.lower() in source]
        return "根据原文制作单篇论文的精读卡片" + ("，支持" + "、".join(formats) + "等输入" if formats else "") + "。"
    if "shared-reference support package" in source:
        scope = "为 Nature 技能集" if "nature skills" in source else "为其他技能"
        limit = "，不可作为独立工作流调用" if "do not invoke" in source else ""
        return f"{scope}提供共享参考资料{limit}。"
    if "scientific writing" in source:
        tasks = [v for k, v in (("composing", "撰写"), ("revising", "修订"), ("auditing", "审查")) if k in source]
        docs = [v for k, v in (("research proposals", "研究计划书"), ("opening reports", "开题报告"),
                              ("research plans", "研究方案")) if k in source]
        if tasks and docs:
            return "用于" + "、".join(tasks) + "、".join(docs) + "等科研文稿。"
    return ""


@lru_cache(maxsize=1024)
def _summary(title: str, description: str) -> str:
    source = description if description not in _EMPTY else title.replace("-", " ").replace("_", " ")
    source = re.sub(r"\s+", " ", source).strip()
    # Summarize capabilities declared by the author, not a particular package ID.
    lower = source.casefold()
    # A purpose restriction must not become a positive statement of support.
    first_sentence = re.split(r"[.!?;](?:\s|$)", lower, maxsplit=1)[0]
    if re.search(r"\b(?:not|never|avoid|without|cannot|except|don't|doesn't)\b", first_sentence):
        return "说明中包含使用限制，请在详情中查看具体适用条件。"
    topic = _topic_summary(lower)
    if topic:
        return topic
    if "apple" in lower and "human interface guidelines" in lower and "review" in lower:
        targets = [s for s in ("iOS", "macOS") if s.lower() in lower]
        if "cross-platform" in lower:
            targets.append("跨平台应用")
        action = "评审并改进" if "improve" in lower else "评审"
        subject = (" " + "、".join(targets) + "的") if targets else ""
        detail = [label for key, label in (("accessibility", "无障碍"), ("typography", "排版"),
                  ("layout", "布局"), ("dark mode", "深色模式")) if key in lower]
        extra = "，检查" + "、".join(detail) if detail else ""
        return f"依据 Apple 人机界面指南{action}{subject}界面设计{extra}。"
    if "macos" in lower and "native" in lower and re.search(r"design and build.*\buis?\b", lower):
        extra = "，适用于桌面应用和系统工具" if "desktop app" in lower and "system utility" in lower else ""
        return f"设计并开发符合 macOS 原生风格的应用界面{extra}。"
    if "pptx" in lower and re.search(r"generat\w* editable pptx", lower):
        steps = [label for key, label in (("reconstructing page visuals", "还原页面视觉效果"),
                 ("filling native pptx templates", "填充原生模板"), ("enhancing finished pptx", "优化已有幻灯片")) if key in lower]
        return "生成可编辑的 PPTX 演示文稿" + ("，支持" + "、".join(steps) if steps else "") + "。"

    # Positive, simple declarative phrases can be condensed without guessing the
    # meaning of qualifiers or treating instructions in the Skill as code.
    clause = re.split(r"[.!?;](?:\s|$)", source, maxsplit=1)[0]
    clause = re.sub(
        r"^(?:use (?:this skill |it )?(?:to |for |when (?:a |the )?user (?:asks|needs|wants) to )"
        r"|this skill (?:helps (?:you )?(?:to )?)?)", "", clause, flags=re.I,
    )
    verb, _, rest = clause.partition(" ")
    action = _ACTION.get(verb.lower())
    if action and rest and not re.search(r"\b(?:not|never|except|without|only)\b", clause, re.I):
        second = re.match(r"and (\w+) (.+)", rest, re.I)
        if second and second[1].lower() in _ACTION:
            action += "并" + _ACTION[second[1].lower()]
            rest = second[2]
        conversion = re.split(r"\s+(?:to|into)\s+", rest, maxsplit=1, flags=re.I)
        if action == "转换" and len(conversion) == 2:
            a, b = map(_subject, conversion)
            if a and b:
                return f"将{_inline(a)}转换为{_inline(b)}。"
        obj, _, origin = rest.partition(" from ")
        label = _subject(obj)
        if label:
            if origin and (where := _subject(origin)):
                if action in ("提取", "读取", "导出", "抓取"):
                    return f"从{_inline(where)}中{action}{_inline(label)}。"
                if action in ("创建", "生成"):
                    return f"根据{_inline(where)}{action}{_inline(label)}。"
            return f"{action}{_inline(label)}。"
    topics = list(dict.fromkeys(_TOPICS[m[0].lower()] for m in _TERMS.finditer(source)))[:3]
    if topics:
        return "涉及" + "、".join(topics) + "，具体适用条件见技能原文。"
    name = f"「{title}」" if title and title not in ("SKILL", "README") else ""
    return f"暂时无法概括{name}的用途，可在详情中查看原文。" if name else "暂时无法概括用途，可在详情中查看原文。"


def _inline(label):
    return " " + label if label[:1].isascii() else label


def apply_local_summary(skill: dict) -> None:
    """Supply Chinese display text only when a valid source or translation is missing."""
    if has_chinese_description(skill.get("display_description")):
        return
    skill.pop("display_description", None)
    text = skill.get("description", "")
    if has_chinese_description(text):
        return
    supplied = skill.get("description_zh", "")
    if has_chinese_description(supplied):
        skill["display_description"] = supplied
        skill["display_description_source"] = "author"
        return
    summary = _summary(str(skill.get("title") or "")[:120], str(text or "")[:800])
    if summary:
        skill["display_description"] = summary
        skill["display_description_source"] = "local"
