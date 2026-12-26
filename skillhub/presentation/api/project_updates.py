"""Refresh previously enabled project copies after a library update."""

import os
from pathlib import Path

from skillhub.domain.agent_index import AGENTS_MANAGED_END, AGENTS_MANAGED_START, build_agents_managed_section
from skillhub.domain.catalog import parse_markdown_metadata
from skillhub.infrastructure.filesystem import get_bytes_md5, safe_real_child_path
from skillhub.infrastructure.json_store import file_lock


class ProjectUpdatesApiMixin:
    """Apply a scoped subset of a normal project sync with the same undo transaction."""

    @staticmethod
    def _merge_updated_manifest(plan, new):
        previous = plan["previous_manifest"]
        owners = set(plan["updated_owners"])
        files = {path: item for path, item in previous["files"].items()
                 if item.get("owner") not in owners}
        references = {name: record for name, record in previous.get("references", {}).items()
                      if name not in owners}
        return {
            **previous,
            "updated_at": new["updated_at"],
            "files": {**files, **new["files"]},
            "references": {**references, **new["references"]},
        }

    def _sync_updated_projects(self, filenames):
        """Refresh only managed selections. An unavailable project cannot stop the rest."""
        requested = {filenames} if isinstance(filenames, str) else set(filenames or ())
        if not requested:
            return []
        if any(name.startswith("@collection:") for name in requested):
            for collection in self._load_skill_collections().get("collections", []):
                if "@collection:" + collection["id"] in requested:
                    requested.update(collection.get("members", []))
        library = self.skills_dir
        rows = []
        for project in list(self.projects):
            path = project.get("path", "")
            if not path or not os.path.isdir(path):
                continue
            names = []
            try:
                with file_lock(path):
                    manifest = self._load_sync_manifest(path)
                    managed = {item.get("owner") for item in manifest.get("files", {}).values()}
                    selected = managed & requested & set(manifest.get("enabled_skills") or ())
                    if not selected:
                        continue
                    names = sorted(self._effective_enabled_skills(selected))
                    if not names:
                        continue
                    outcomes = self._refresh_project_copies(path, manifest, names, library)
            except Exception:
                reason = ("项目同步失败，请检查项目目录和权限。" if self.language == "zh"
                          else "Project sync failed. Check the project folder and permissions.")
                outcomes = [("error", names, reason)]
            for status, members, reason in outcomes:
                rows.append({"target": project.get("name") or os.path.basename(path), "path": path,
                             "status": status, "names": sorted(members), "reason": reason})
        return rows

    def _refresh_project_copies(self, path, manifest, names, library):
        zh = self.language == "zh"
        review = ("项目副本有改动或启用范围冲突，请预览同步。" if zh
                  else "Review the project copy or a scope conflict before syncing.")
        failed = "无法同步，请检查项目和原件。" if zh else "Check the project and source files."
        # Standard packages and standalone Markdown have a single, known entry.
        # A legacy bundle may also write arbitrary project files, requiring approval.
        entries = {}
        for name in names:
            source = safe_real_child_path(self.skills_dir, name)
            if not source or os.path.basename(name) != name:
                continue
            if os.path.isfile(os.path.join(source, "SKILL.md")):
                entry = f".agent/skills/{name}/SKILL.md"
            elif name.lower().endswith(".md") and os.path.isfile(source):
                entry = f".agent/skills/{name}"
            else:
                continue
            if manifest["files"].get(entry, {}).get("owner") == name:
                entries[name] = entry
        outcomes = []
        unsupported = set(names) - entries.keys()
        if unsupported:
            reason = "缺少原件或需要单独授权，已保留副本。" if zh else "Missing source or extra approval needed."
            outcomes.append(("review", unsupported, reason))
        if not entries:
            return outcomes

        plan = self._build_sync_plan(path, sorted(entries), updated_only=True)
        if plan.get("error"):
            return outcomes + [("error", entries, failed)]
        if plan["previous_manifest"] != manifest:
            return outcomes + [("review", entries, review)]
        changes = {name: [] for name in entries}
        for item in plan["changes"]:
            if item["owner"] in changes:
                changes[item["owner"]].append(item)
        conflicts = {c["filename"] for c in plan["scope_conflicts"]}
        previous = {key.casefold(): value for key, value in manifest["files"].items()}
        preserved = {key.casefold() for key in manifest.get("preserved_files", {})}
        accepted = set()
        blocked = set()
        for owner, entry in entries.items():
            if plan["desired"].get(entry, {}).get("owner") != owner:
                blocked.add(owner)
                continue
            if all(item["action"] == "unchanged" for item in changes[owner]):
                continue
            if owner in conflicts or not _clean_changes(path, entry, changes[owner], previous, preserved):
                blocked.add(owner)
                continue
            accepted.add(owner)

        index_change, edited_rows = _update_index(path, plan, entries, accepted, self.language)
        blocked.update(edited_rows)
        accepted.difference_update(blocked)
        if blocked:
            outcomes.append(("review", blocked, review))
        if not accepted:
            return outcomes

        # Keep unrelated ownership records, detached edits and unavailable sources
        # out of the transaction. Merge the new records into the original manifest.
        plan["updated_owners"] = plan["enabled_skills"] = sorted(accepted)
        plan["desired"] = {key: spec for key, spec in plan["desired"].items() if spec["owner"] in accepted}
        plan["changes"] = [item for item in plan["changes"] if item["owner"] in accepted]
        plan["active_metadata"] = [meta for meta in plan["active_metadata"] if meta["filename"] in accepted]
        plan["references"] = {key: ref for key, ref in plan["references"].items() if key in accepted}
        plan["scope_conflicts"] = [item for item in plan["scope_conflicts"] if item["filename"] in accepted]
        plan["preserved_files"] = {}
        if index_change:
            plan["desired"]["AGENTS.md"] = index_change["spec"]
            plan["changes"].append(index_change)

        if (library != self.skills_dir or self._registered_project_path(path) != plan["project_path"]
                or self._load_sync_manifest(path) != manifest):
            return outcomes + [("review", accepted, review)]
        result = self._apply_sync_plan(plan, manifest["enabled_skills"])
        if result.get("ok"):
            reason = result.get("history_warning") or ("项目副本已更新，可撤销。" if zh else "Project updated. Undo is available.")
            outcomes.append(("synced", accepted, reason))
        elif result.get("error"):
            outcomes.append(("error", accepted, failed))
        else:
            outcomes.append(("review", accepted, review))
        return outcomes


def _clean_changes(project, entry, changes, previous, preserved):
    """Refuse adoptions, local edits, missing owned files and cross-owner changes."""
    folder = entry.removesuffix("SKILL.md") if entry.endswith("/SKILL.md") else ""
    for item in changes:
        name = item["path"]
        key = name.casefold()
        if (item["conflict"] or item["requires_bundle_authorization"] or key in preserved
                or item["action"] in ("adopt", "preserve")
                or (name != entry and not (folder and name.startswith(folder)))
                or ".." in name.replace("\\", "/").split("/")):
            return False
        prior = previous.get(key)
        if prior and (prior.get("owner") != item["owner"] or prior.get("hash") != item["before_hash"]):
            return False
        if item["action"] != "unchanged" and not _direct_target(project, name):
            return False
    return True


def _direct_target(project, name):
    """Do not follow a project-local alias into another skill or folder."""
    target = safe_real_child_path(project, name)
    expected = os.path.normcase(os.path.join(os.path.realpath(project), name))
    return bool(target and os.path.normcase(os.path.realpath(target)) == expected)


def _index_row(metadata, language):
    section = build_agents_managed_section([metadata], language)
    return next(line for line in section.splitlines() if "](.agent/skills/" in line)


def _update_index(project, plan, entries, accepted, language):
    """Patch only matching table rows. Keep project text, line endings and other rows intact."""
    previous = plan["previous_manifest"]["files"].get("AGENTS.md", {})
    if not accepted or previous.get("owner") != "__agents_index__":
        return None, set()
    replacements = {}
    for metadata in plan["active_metadata"]:
        name = metadata["filename"]
        if name not in accepted:
            continue
        old = parse_markdown_metadata(os.path.join(project, entries[name]))
        old.update(filename=name, is_dir=metadata.get("is_dir"), folder_kind=metadata.get("folder_kind"))
        old_row, new_row = _index_row(old, language), _index_row(metadata, language)
        if old_row != new_row:
            replacements[name] = (old_row, new_row)
    if not replacements:
        return None, set()
    source = Path(project, "AGENTS.md")
    if not _direct_target(project, "AGENTS.md") or not source.is_file():
        return None, set(replacements)
    data = source.read_bytes()
    text = data.decode("utf-8")
    start, end = text.find(AGENTS_MANAGED_START), text.find(AGENTS_MANAGED_END)
    if start < 0 or start >= end or text.count(AGENTS_MANAGED_START) != 1 or text.count(AGENTS_MANAGED_END) != 1:
        return None, set(replacements)

    before_hash = get_bytes_md5(data)
    lines = text[start:end].splitlines(keepends=True)
    blocked = set()
    for owner, (old, new) in replacements.items():
        suffix = new[new.rfind("](.agent/skills/"):]
        matches = [i for i, line in enumerate(lines) if line.rstrip("\r\n").endswith(suffix)]
        if len(matches) != 1:
            blocked.add(owner)
            continue
        i = matches[0]
        row = lines[i].rstrip("\r\n")
        # A previous partial refresh may already have preserved a user's custom
        # row in a file with a known hash. Compare the row itself every time.
        if row not in (old, new):
            blocked.add(owner)
            continue
        lines[i] = new + lines[i][len(row):]
    content = text[:start] + "".join(lines) + text[end:]
    if content == text:
        return None, blocked
    digest = get_bytes_md5(content.encode("utf-8"))
    spec = {"path": "AGENTS.md", "owner": "__agents_index__", "content": content, "hash": digest}
    return {
        "path": "AGENTS.md", "owner": "__agents_index__", "action": "modify",
        "before_hash": before_hash, "after_hash": digest, "spec": spec,
        "conflict": False, "reason": "", "requires_bundle_authorization": False,
    }, blocked
