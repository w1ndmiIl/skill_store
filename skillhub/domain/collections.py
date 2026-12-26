"""Built-in display metadata for upstream Skill collections."""


COLLECTION_DISPLAY_LOCALIZATIONS = {
    "nature-skills": {
        "zh": {
            "description": "检索和精读文献，整理实验记录，绘制科研图表，撰写论文、组会报告和审稿意见回复。",
        },
    },
    "taste-skill": {
        "zh": {
            "description": "设计、实现或改版网页和移动界面，制作品牌与界面参考图，调整排版、配色和交互动效。",
        },
    },
    "obsidian-skills": {
        "zh": {
            "title": "Obsidian 技能集",
            "description": (
                "将网页正文整理成 Obsidian 笔记，用双链、画布和数据库视图组织内容，通过命令行管理笔记与任务。"
            ),
            "members": {
                "defuddle": {
                    "title": "网页正文提取（Defuddle）",
                    "description": (
                        "用 Defuddle 去掉网页导航和广告，将文章或文档正文提取为 Markdown。直链 .md 文件无需转换。"
                    ),
                },
                "json-canvas": {
                    "title": "JSON 画布（JSON Canvas）",
                    "description": (
                        "在 JSON Canvas 画布中创建和编辑节点、连线与分组，绘制思维导图或流程图。"
                    ),
                },
                "obsidian-bases": {
                    "title": "Obsidian 数据库视图（Bases）",
                    "description": (
                        "将 Obsidian 笔记组织为表格或卡片视图，在 .base 文件中设置筛选、公式和汇总。"
                    ),
                },
                "obsidian-cli": {
                    "title": "Obsidian 命令行（CLI）",
                    "description": (
                        "通过 Obsidian CLI 读取、创建、搜索和管理仓库中的笔记、任务与属性，"
                        "也支持插件和主题开发调试。"
                    ),
                },
                "obsidian-markdown": {
                    "title": "Obsidian Markdown 编辑",
                    "description": (
                        "编写和修改 Obsidian Markdown 笔记，设置双链、嵌入内容、提示框、属性和标签。"
                    ),
                },
            },
        },
    },
}
