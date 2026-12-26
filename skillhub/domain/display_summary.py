"""Local, display-only Chinese summaries derived from a Skill's declared metadata."""

from functools import lru_cache
import re


_EMPTY = {
    "", "此技能暂无详细描述信息。", "导入的技能规范；启用前请确认其适用范围。",
    "Imported skill guideline. Review its scope before enabling it.",
}


def is_blank_description(text):
    return not isinstance(text, str) or text.strip() in _EMPTY


CHINESE_DESCRIPTION_STYLE = (
    "用自然的简体中文说明具体用途。直接写动作、处理对象和结果，必要时保留关键适用条件、"
    "限制及技术名词。用一两句，通常 30 到 65 字，信息少可更短。不要自称 Skill、堆触发词、"
    "写宣传语或补充原文没有的功能。例如“从论文中提取研究问题、方法和实验结果，整理成组会幻灯片和逐页讲稿。”"
)


@lru_cache(maxsize=1024)
def _chinese_prose(sample: str) -> bool:
    if not re.search(r"[\u3400-\u9fff]{2}", sample) or re.search(r"[\u3040-\u30ff]", sample):
        return False
    # English descriptions often append a Chinese keyword list after "Use for …".
    # A Chinese sentence may itself contain several English product or API names.
    lead = re.split(r"[\u3400-\u9fff]", sample, maxsplit=1)[0]
    if re.search(r"\b(?:use (?:this (?:skill )?)?(?:for|when)|triggers?|keywords?)\b", lead, re.I):
        return False
    english = re.findall(r"\b[a-z]{2,}\b", lead)
    return len(english) < 4 or len(re.findall(r"[\u3400-\u9fff]", sample)) >= len(english) * 2


def has_chinese_description(text: str) -> bool:
    """Distinguish a Chinese explanation from Chinese search keywords in English prose."""
    return not is_blank_description(text) and _chinese_prose(text.strip()[:1000])


@lru_cache(maxsize=1024)
def brief_chinese_description(text: str) -> str:
    """Clean display copy at sentence boundaries. Never trim away a stated restriction."""
    value = " ".join(text.split())
    cleaned = re.sub(
        r"^(?:本|该|此|这个)\s*(?:技能|Skill)\s*(?:主要)?(?:用于|可以|能够|可帮助(?:用户)?)\s*",
        "", value, flags=re.I,
    )
    if cleaned != value and has_chinese_description(cleaned):
        value = cleaned
    if len(value) <= 76:
        return value
    # Prefer a complete task description over lists of examples or invocation phrases.
    sentences = re.split(r"(?<=[。！？])\s*", value)
    result = ""
    for sentence in sentences:
        if result and (len(result) + len(sentence) > 76 or re.match(r"^(?:当用户|触发词|触发条件|关键词|使用场景)", sentence)):
            break
        result += sentence
    tail = "".join(sentences)[len(result):]
    if (len(result) < 12 or not has_chinese_description(result)
            or re.search(r"不能|不[可应得用支适]|仅[限在供用]|禁止|必须|除非|不要|需要授权|只[限在能读供]", tail)):
        return value
    return result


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
    # Match declared tasks and their outputs, independent of the package or file name.
    lead = re.split(r"[.!?;](?:\s|$)", source, maxsplit=1)[0]
    if "scientific figures" in lead and "python or r" in lead and "create, revise, audit, and export" in lead:
        return "使用 Python 或 R 制作、修改、检查并导出论文图表。"
    if "chinese academic pptx" in lead and "from a scientific paper" in lead and "create" in lead:
        inputs = "论文或阅读笔记" if "reading notes" in lead else "论文"
        detail = "，配上原文插图和逐页讲稿" if "source figures and speaker notes" in lead else ""
        return f"将{inputs}整理成中文学术演示文稿{detail}。"
    if "editable powerpoint" in lead and "reconstruct" in lead:
        formats = [label for key, label in (("slide images", "幻灯片图片"), ("screenshots", "截图"),
                   ("scanned pdf", "扫描版 PDF"), ("image-only pptx", "纯图片 PPTX")) if key in lead]
        if formats:
            inputs = "、".join(formats)
            return "把" + inputs + (" " if inputs[-1].isascii() else "") + "还原为可编辑的 PowerPoint 幻灯片。"
    if "statistical reporting" in lead and "manuscript" in lead and "audit" in lead:
        items = [v for k, v in (("sample size", "样本量"), ("p values", "p 值"),
                 ("confidence intervals", "置信区间"), ("multiple-comparison", "多重比较校正")) if k in source]
        return "检查论文的统计报告" + ("，核对" + "、".join(items) + "的写法" if items else "") + "。"
    if all(key in lead for key in ("paper card", "experiment-to-claim evidence", "methods", "limitations")):
        return "把单篇论文整理成精读卡片，梳理研究方法、各项结论的实验证据和研究局限。"
    if all(key in lead for key in ("search literature across sources", "mesh strategies", "verify", "citation-impact")):
        return "跨库检索文献，设计 MeSH 检索式，核对引文并分析引用影响。"
    if all(key in lead for key in ("find and verify", "nature/cns", "claim-to-source mapping")):
        return "从 Nature 和 CNS 系列期刊中查找并核实支持论文论点的文献，逐条标明出处。"
    if all(key in lead for key in ("draft or audit", "data/code availability statements", "repository", "fair metadata")):
        return "撰写或核查论文的数据与代码可用性声明，说明获取途径、存储方案和 FAIR 元数据。"
    if all(key in lead for key in ("research papers", "inventor materials", "chinese invention patent drafts", "technical disclosures")):
        return "根据论文或发明材料撰写中文发明专利草案和技术交底书。"
    if all(key in lead for key in ("existing academic prose", "polish, translate", "tighten", "evidence boundaries")):
        return "润色、翻译或精简已有学术文稿，保留事实、专业术语和证据所支持的结论。"
    if all(key in lead for key in ("chinese-english paper readers", "aligned text", "figures", "tables", "equations")):
        return "制作中英文对照的论文精读稿，按原文对齐正文、图表和公式。"
    if all(key in lead for key in ("draft", "revise", "responses to peer review", "revision cover letters", "latex")):
        return "起草或修订审稿意见回复和返修信，整理标注改动的论文或 LaTeX 返修材料。"
    if all(key in lead for key in ("mock peer review", "scientific manuscripts", "significance", "validity", "major/minor")):
        return "模拟同行评审，评估论文的研究意义和结论可信度，区分主要问题与次要问题。"
    if all(key in lead for key in ("draft or restructure", "scientific manuscript arguments", "initial-submission materials", "evidence")):
        return "依据作者提供的证据组织论文论证，起草或重写章节，准备首次投稿材料。"
    if "research proposals" in lead and "opening reports" in lead and "research plans" in lead:
        if "compose, revise, or audit" in lead:
            return "依据已有研究材料，撰写、修改或审查项目申请书、开题报告和研究计划。"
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
        return "发现并整理研究文献" + ("，支持" + "、".join(steps) if steps else "") + "。"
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
            tools = re.search(r"\s+(?:using|with|in)\s+([A-Z][\w+#.-]*(?:(?: or | and )[A-Z][\w+#.-]*)?)$", rest)
            if tools:
                name = tools[1].replace(" or ", " 或 ").replace(" and ", " 和 ")
                return f"用 {name} {action}{_inline(label)}。"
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
    translated = skill.get("display_description")
    if has_chinese_description(translated):
        skill["display_description"] = brief_chinese_description(translated)
        return
    skill.pop("display_description", None)
    skill.pop("display_description_source", None)
    text = skill.get("description", "")
    if has_chinese_description(text):
        short = brief_chinese_description(text)
        if short != text:
            skill["display_description"] = short
            skill["display_description_source"] = "local"
        return
    supplied = skill.get("description_zh", "")
    if has_chinese_description(supplied):
        skill["display_description"] = brief_chinese_description(supplied)
        skill["display_description_source"] = "author"
        return
    summary = _summary(str(skill.get("title") or "")[:120], str(text or "")[:800])
    if summary:
        skill["display_description"] = summary
        skill["display_description_source"] = "local"
