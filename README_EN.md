# SkillHub

[Download for Windows](https://github.com/w1ndmiIl/skill_store/releases/latest/download/SkillHub.exe) · [Releases](https://github.com/w1ndmiIl/skill_store/releases) · [User manual (Chinese)](docs/SkillHub使用说明书.md) · [Architecture (Chinese)](docs/ARCHITECTURE.md) · [中文](README.md)

Keep your AI skills in one local library. Choose a different set of skills for each project or client, see where each skill came from, and decide when to install upstream changes and where to sync them.

Current version: **3.7.0** · [Release notes](docs/releases/v3.7.0.md#english) · [Dark theme](docs/screenshots/en/skill-library-dark.png)

![The SkillHub library with origins, descriptions, categories and global targets](docs/screenshots/en/skill-library.png)

*Captured in the Windows app with sample skills, paths, conversations and update records.*

## Quick start

1. Download and run [SkillHub.exe](https://github.com/w1ndmiIl/skill_store/releases/latest/download/SkillHub.exe). The app uses WebView2. Local library management works without an AI account.
2. Choose a folder in **Settings → Paths**. Point it at an existing library or import Markdown files, ZIP archives, folders containing `SKILL.md`, or collections.
3. For a project, use **+** next to **Target Projects**, choose a folder, select skills and review the sync preview. To make a skill available across projects, click **Enable** in its row and choose clients.

Upgrading from a previous release? Exit SkillHub and replace `SkillHub.exe`. Settings and conversations live in `%LOCALAPPDATA%\SkillHub` by default. Your skills stay in the library you chose. Switching libraries does not move files.

## Track upstream changes

Open **Updates** to link an existing skill to a public GitHub repository, a directory within it, a stable release, or a SkillHub catalog entry. Agent installs from supported sources record the link. Expand a change summary to see which files would be added, changed or removed.

![Two ready updates are selected. A third has local changes and needs review.](docs/screenshots/en/skill-updates.png)

Three independent controls in **Settings → Updates** govern skills in the library. Get updates to the SkillHub app itself from [GitHub Releases](https://github.com/w1ndmiIl/skill_store/releases/latest).

| Control | Default | When enabled |
| --- | --- | --- |
| Check automatically | On | Check once per day while the app is open. Switch off for manual checks only |
| Install silently | Off | After a manual or automatic check, back up old files and install eligible changes |
| Sync after updates | Off | Refresh managed copies in projects and clients where the skill is enabled. Preserve local edits and report conflicts |

Differences on the first comparison, conflicting edits and flagged content require approval even with silent installs enabled. Approving a conflict replaces the affected library files with the upstream versions. **Select ready** skips items that need review.

<details>
<summary>Update settings, source URLs and origin labels</summary>

![The controls for checking, installing and syncing updates](docs/screenshots/en/update-settings.png)

Use a repository URL when `SKILL.md` is at the root. For a skill in a collection, link the exact folder, such as `https://github.com/owner/repo/tree/main/skills/example`. To track the latest stable release, use `https://github.com/owner/repo/releases/latest#skills/example`. Catalog links use `https://skillhub.cn/skills/slug`.

Filter by **Created by me**, **Imported** or **Unconfirmed**. Click a label to correct it or return to automatic detection. A label is local metadata. Changing it leaves both the original skill and its update URL intact.

![The origin menu with a manual override and automatic detection](docs/screenshots/en/skill-origin.png)

</details>

## Configure a project

Use **Preview & Sync** to review additions, edits, removals and conflicts. SkillHub flags unmanaged files and overlaps between project and global scope. You can undo the last sync. Files you have edited since then are preserved.

![Atlas Lab has four enabled skills and its project settings pinned above them](docs/screenshots/en/project-configuration.png)

- Each project keeps its own selection. Skills go in `.agent/skills/` and the index goes in the root `AGENTS.md`. Unlinking a project leaves its files in place.
- For a standard skill with over 2,000 files, the project gets an entry point, a source manifest, configuration and license files. Resources stay in the library. After moving the library or changing machines, make sure the source is accessible and preview the sync again.
- The first row opens the project settings. Document the environment, commands, checks and delivery requirements. The form, lasting conventions and skill index use separate sections. Keep handwritten rules outside them.

<details>
<summary>Project settings, rendered rules and Markdown editing</summary>

![The project form for environment, run commands, testing and delivery](docs/screenshots/en/project-profile.png)

![Rendered AGENTS.md with a directory table and submission checklist](docs/screenshots/en/project-rules.png)

The editor supports Markdown preview, draft recovery, external change detection and `Ctrl+S`. **Authorize AI draft** grants a single request for the current document version. Review and save the result yourself. Lasting project conventions have a separate local update process.

![The project rules editor with preview and one-time AI drafting](docs/screenshots/en/project-rules-editor.png)

</details>

<details>
<summary>Global targets and client defaults</summary>

Choose Codex, Claude Code, Cursor, Cline, OpenCode, Windsurf, Antigravity, Gemini CLI or VS Code / Copilot. SkillHub publishes to detected client directories. For Claude Desktop, export a ZIP and upload it in the client.

![Picking Codex and Claude Code for one skill](docs/screenshots/en/global-target-selection.png)

Settings determine the initial checkboxes the first time you enable a skill. You can change the targets for each skill separately.

![Default targets for newly enabled skills](docs/screenshots/en/global-target-settings.png)

</details>

## Manage the library

| Task | How it works |
| --- | --- |
| Find a skill | Press `Ctrl+K`, then filter by category or origin. Hover over a summary to see the original text |
| Manage a collection | Load members on demand, change availability, or edit shared requirements. Mixed collections show matching members first when filtering by origin |
| Read and edit | Click a skill to read it. Edit `SKILL.md` and `agents/openai.yaml` separately, with form and YAML modes for the latter |
| Review external changes | Inspect individual items in the local queue. You can dismiss the queue while checks continue in the app |
| Restore deleted skills | Restore skills with their labels and source links from Trash. Resolve name conflicts before restoring |

<details>
<summary>Documents, collections, categories, invocation settings and Trash</summary>

![A skill document with its metadata and rendered Markdown](docs/screenshots/en/skill-detail.png)

![Member availability and global targets in a collection](docs/screenshots/en/collection-manager.png)

![A searchable category picker in the editor](docs/screenshots/en/skill-category-picker.png)

Global enablement controls where clients can find a skill. The separate `allow_implicit_invocation` setting controls whether a model can select it automatically.

![A form for the display name, prompt and invocation policy](docs/screenshots/en/skill-metadata-editor.png)

![Trash with restore and permanent delete actions](docs/screenshots/en/trash.png)

</details>

## Optional AI assistance

The Chinese interface uses saved translations, author descriptions or local summaries. Browsing the library does not call a model. Optional bilingual descriptions send only titles and descriptions and store the results separately. AI import optimization works on a staged entry document and lets you review the changes before import.

With an OpenAI-compatible service configured, SkillOps Agent can find, inspect and install skills, or preview project syncs. Writes require approval for the specific preview. You can search, rename and resume conversations.

<details>
<summary>SkillOps Agent in wide and narrow windows</summary>

![SkillOps Agent recommending existing skills for an experiment](docs/screenshots/en/skillops-agent.png)

![Conversations and activity in a narrow window](docs/screenshots/en/skillops-agent-narrow.png)

</details>

## Data and permissions

- Skills, settings, conversations, memory and backups stay on your computer. Keep personal configuration, API keys and conversation data out of public repositories.
- Update checks query linked public sources without sending local skill contents. Checks need no AI key and stop when you exit SkillHub.
- Importing does not run scripts, hooks or MCP services from a package. Review third-party content before enabling it. Model and search requests go to the services you use.
- Skill updates back up old files in `.skill-hub/backups/updates/` inside the library. Project sync has its own undo history.

## Run from source

Windows CI uses Python 3.14, Node.js 22 and Git. In PowerShell, use the development launcher for separate data and library folders under `.local/runtime` and `.local/skills`.

```powershell
git clone https://github.com/w1ndmiIl/skill_store.git
Set-Location skill_store
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/run_dev.py
```

Exit the development window, run the same offline checks as GitHub Actions and build the portable app.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/check.py
.\.venv\Scripts\python.exe -B -X utf8 scripts/build.py
```

The checks cover JavaScript syntax, Python regressions, frontend interactions, offline agent safety evaluations and Git whitespace. The build writes the executable, `SHA256SUMS.txt` and `BUILD_INFO.json` to `dist/`. The build metadata identifies the commit and source files.

[Backend](skillhub/) · [Desktop UI](static/) · [Tests](tests/) · [Safety evaluations](security_evals/) · [Architecture (Chinese)](docs/ARCHITECTURE.md) · [MIT license](LICENSE)
