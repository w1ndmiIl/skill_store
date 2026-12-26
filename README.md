# SkillHub

[下载 Windows 便携版](https://github.com/w1ndmiIl/skill_store/releases/latest/download/SkillHub.exe) · [发布记录](https://github.com/w1ndmiIl/skill_store/releases) · [使用说明书](docs/SkillHub使用说明书.md) · [架构手册](docs/ARCHITECTURE.md) · [English](README_EN.md)

SkillHub 把分散在不同项目和 AI 客户端里的技能集中到一个本地库。你可以给每个项目选一套 Skill，查看哪些来自外部、哪些由自己编写，再决定何时安装上游更新、同步到哪些地方。

当前版本：**3.7.0** · [本版变化与升级说明](docs/releases/v3.7.0.md) · [查看深色界面](docs/screenshots/zh/skill-library-dark.png)

![SkillHub 技能库，列表展示来源、用途、分类和全局启用状态](docs/screenshots/zh/skill-library.png)

*截图来自 Windows 便携版。技能、路径、会话与上游更新记录均为演示数据。*

## 开始使用

1. 下载 [SkillHub.exe](https://github.com/w1ndmiIl/skill_store/releases/latest/download/SkillHub.exe) 并运行。应用使用系统 WebView2，管理本地技能无需配置 AI。
2. 在 **系统设置 → 路径** 里选择技能库。可以直接使用已有目录，或导入 Markdown、ZIP、含 `SKILL.md` 的文件夹和技能集合。
3. 若只给一个项目使用，点击 **目标项目** 旁的 **+**，选择项目、勾选技能，预览差异后同步。若希望多个项目共用，点击技能旁的 **全局启用**，选择客户端。

从旧版升级时，先退出程序，再替换 `SkillHub.exe`。默认配置和会话位于 `%LOCALAPPDATA%\SkillHub`，技能原件保留在你选定的库里。切换库路径不会搬移文件。

## 追踪技能更新

打开 **技能更新**，为已有技能关联 GitHub 仓库、仓库内的技能目录、正式发布版或 SkillHub 商店条目。通过 Agent 从支持的来源安装时会记录链接。检查结果按技能列出增删改数量，展开后可以查看文件名。

![技能更新窗口选中了两个可更新项，另一个存在本地改动，等待确认](docs/screenshots/zh/skill-updates.png)

在 **系统设置 → 技能更新** 里独立调整三个开关。它们管理技能库里的内容，SkillHub 应用本身通过 [GitHub Releases](https://github.com/w1ndmiIl/skill_store/releases/latest) 升级。

| 开关 | 默认 | 开启后会发生什么 |
| --- | --- | --- |
| 自动检查更新 | 开 | 应用打开期间每天检查一次。关闭后只在手动检查时查询来源 |
| 静默更新 | 关 | 无论手动还是自动检查，都直接安装可安全应用的变更并备份旧文件 |
| 更新后自动同步 | 关 | 只刷新已启用该技能的托管项目和全局目标。保留手工修改，列出需要处理的目标 |

第一次比对就有差异、双方改了同一文件或发现风险时，即使启用了静默更新也需要你确认。确认覆盖冲突会采用上游文件。使用 **选中可更新项** 可跳过这些条目。[来源链接写法与恢复备份](docs/SkillHub使用说明书.md#66-技能更新)

<details>
<summary>查看更新设置和技能来源</summary>

![自动检查、静默更新和更新后自动同步三个独立开关](docs/screenshots/zh/update-settings.png)

按 **自建**、**外部导入** 或 **待确认** 筛选。来源不明的本地文件会保留为待确认。点击标签可以纠正判断或恢复自动识别。标签与更新链接分别保存，改标签不会修改技能原件或订阅地址。

![点击技能的来源标签打开菜单，可切换来源或恢复自动识别](docs/screenshots/zh/skill-origin.png)

</details>

## 给每个项目配置技能

在项目里打开 **预览并同步**，先看将新增、修改和移除哪些文件。遇到本地改动、未托管的同名文件，或同一技能已全局启用时，预览会标出需要处理的地方。最近一次同步可以撤销，之后手动改过的文件会保留。

![Atlas Lab 项目已选用四个技能，项目规约固定在列表首位](docs/screenshots/zh/project-configuration.png)

- 项目技能放在 `.agent/skills/`，索引写入项目根目录的 `AGENTS.md`。每个项目独立保存选择，解除关联不会删除项目文件。
- 标准技能目录超过 2,000 个文件时，项目保留共享入口、来源清单和必要的配置与许可文件。资源从主库读取。换电脑或移动库后，先确认源目录可用，再重新预览同步。
- 项目首行可填写环境、启动命令、验证方式和交付要求。项目表单、关键约定和技能索引分别维护，手写内容放在这些区块之外。

<details>
<summary>查看项目配置表单、规约原文和编辑器</summary>

![项目配置表单填写环境、运行方式、测试和交付要求](docs/screenshots/zh/project-profile.png)

![查看 AGENTS.md 中的工作目录表格和提交前检查](docs/screenshots/zh/project-rules.png)

编辑器支持 Markdown 预览、草稿恢复、外部修改检查和 `Ctrl+S`。**授权 AI 起草** 仅对当前版本授权一次，返回的草稿由你决定是否保存。项目关键约定通过单独的本地流程维护。[项目配置说明](docs/SkillHub使用说明书.md#填写本地项目配置)

![手动编辑项目规约，可切换预览或授权 AI 起草](docs/screenshots/zh/project-rules-editor.png)

</details>

<details>
<summary>查看全局启用和默认客户端设置</summary>

可选目标包括 Codex、Claude Code、Cursor、Cline、OpenCode、Windsurf、Antigravity、Gemini CLI 和 VS Code / Copilot。SkillHub 只向检测到的客户端目录发布。Claude Desktop 使用 ZIP 导出，需要自行在客户端上传。

![为单个技能选择 Codex 和 Claude Code](docs/screenshots/zh/global-target-selection.png)

系统设置中的选择只决定首次启用时的默认勾选项。单个技能可以使用不同的目标。[各客户端的目录和状态](docs/SkillHub使用说明书.md#12-多客户端全局-skill)

![设置每个新技能首次启用时默认勾选的客户端](docs/screenshots/zh/global-target-settings.png)

</details>

## 管理技能库

| 需要做什么 | 在 SkillHub 中怎么做 |
| --- | --- |
| 找到合适的技能 | 按 `Ctrl+K` 搜索，结合分类和来源筛选。悬停在简介上可对照原文 |
| 维护大集合 | 打开集合，按需加载成员、调整可用性或批量编辑共同要求。混合来源的集合优先显示匹配成员 |
| 查看和编辑 | 点击技能阅读正文。标准技能可分别编辑 `SKILL.md` 和 `agents/openai.yaml`，后者支持表单与 YAML 两种方式 |
| 检查外部修改 | 使用本地体检队列逐项审阅。关闭队列窗口后，体检可在应用内继续 |
| 恢复误删内容 | 在回收站恢复技能及对应的来源与更新链接。遇到同名文件时先解决冲突 |

<details>
<summary>查看技能详情、集合、分类、调用策略和回收站</summary>

![技能详情抽屉展示元数据和 Markdown 文档](docs/screenshots/zh/skill-detail.png)

![集合中可分别切换成员可用性和全局目标](docs/screenshots/zh/collection-manager.png)

![编辑技能时可以搜索并选择分类](docs/screenshots/zh/skill-category-picker.png)

全局启用决定客户端能否发现技能。`allow_implicit_invocation` 单独控制模型能否根据请求自动选用该技能。

![使用表单设置显示名称、提示和自动调用策略](docs/screenshots/zh/skill-metadata-editor.png)

![持久回收站支持按项恢复、批量恢复和永久删除](docs/screenshots/zh/trash.png)

</details>

## 可选的 AI 辅助

中文界面优先展示已有译文、作者简介或本地摘要。浏览列表不会触发模型调用。**导入时生成双语说明** 只发送标题和简介，展示结果与原件分开保存。**导入时使用 AI 优化** 会处理暂存的入口文档，导入前可查看差异。

配置兼容 OpenAI 的服务后，可在 SkillOps Agent 中查找、检查和安装技能，或预览项目同步。写入需要针对本次预览的审批。会话支持搜索、重命名和继续处理任务。

<details>
<summary>查看 SkillOps Agent 的桌面和窄窗口布局</summary>

![SkillOps Agent 根据项目需求推荐已有技能](docs/screenshots/zh/skillops-agent.png)

![窄窗口中的会话列表、对话和执行记录](docs/screenshots/zh/skillops-agent-narrow.png)

</details>

## 数据与权限

- 技能、配置、会话、记忆和备份保存在本机。请勿将个人配置、API 密钥或会话记录提交到公开仓库。[数据位置](docs/SkillHub使用说明书.md#13-本地数据位置)
- 检查更新只查询已关联的公开来源，无需 API 密钥，也不会上传本地技能内容。关闭应用后没有驻留检查服务。
- 导入不会执行仓库里的脚本、Hook 或 MCP 服务。请在启用前审阅第三方内容。启用模型或联网检索时，相应请求会发送到所用服务。
- 上游更新的旧文件备份保存在技能库的 `.skill-hub/backups/updates/`。项目同步另有撤销记录。

## 从源码运行

Windows 持续集成使用 Python 3.14、Node.js 22 和 Git。以下命令在 PowerShell 中运行，开发启动器使用仓库下独立的 `.local/runtime` 和 `.local/skills`。

```powershell
git clone https://github.com/w1ndmiIl/skill_store.git
Set-Location skill_store
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/run_dev.py
```

退出开发窗口后，运行与 GitHub Actions 相同的离线检查，再构建便携版。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/check.py
.\.venv\Scripts\python.exe -B -X utf8 scripts/build.py
```

检查覆盖 JavaScript 语法、Python 回归、前端交互、离线 Agent 安全评测和 Git 差异。构建后 `dist/` 包含可执行文件、`SHA256SUMS.txt` 和 `BUILD_INFO.json`。构建信息记录源码版本与文件指纹。

[后端模块](skillhub/) · [桌面界面](static/) · [回归测试](tests/) · [安全评测](security_evals/) · [架构与扩展](docs/ARCHITECTURE.md) · [MIT 许可证](LICENSE)
