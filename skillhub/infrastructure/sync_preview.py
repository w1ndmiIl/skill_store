"""Public, hash-bound view of a project synchronization plan."""

from collections import Counter
import hashlib
import json
import os
import stat

from .filesystem import safe_child_path, safe_real_child_path


def sync_target_path(project, relative, preview_dirs=None):
    """Reuse verified parent directories only within a read-only preview.

    A full apply resolves every destination from scratch. During preview, check
    each parent's identity and still fully resolve links and reparse points.
    """
    if preview_dirs is None:
        return safe_real_child_path(project, relative)
    target = safe_child_path(project, relative)
    if not target:
        return ""
    parent = os.path.dirname(target)
    try:
        directory = os.stat(parent)
        if not directory.st_ino:
            return safe_real_child_path(project, relative)
        identity = directory.st_dev, directory.st_ino
    except FileNotFoundError:
        identity = None
    except OSError:
        return safe_real_child_path(project, relative)

    if parent not in preview_dirs or preview_dirs[parent] != identity:
        if not safe_real_child_path(project, os.path.relpath(parent, project)):
            return ""
        preview_dirs[parent] = identity
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        return target
    except OSError:
        return safe_real_child_path(project, relative)
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
        return safe_real_child_path(project, relative)
    return target


def build_sync_preview(plan: dict, *, summary_only=False) -> dict:
    if plan.get("error"):
        return {"error": plan["error"]}
    summary = {
        "add": 0,
        "adopt": 0,
        "modify": 0,
        "delete": 0,
        "preserve": 0,
        "unchanged": 0,
        "conflict": 0,
    }
    changes = []
    skill_owners = {action: set() for action in summary if action != "conflict"}
    removal_counts = {}
    enabled = set(plan["enabled_skills"])
    for item in plan["changes"]:
        summary[item["action"]] += 1
        owner = item.get("owner", "")
        if owner and owner != "__agents_index__":
            skill_owners[item["action"]].add(owner)
            if item["action"] == "delete" and owner not in enabled:
                removal_counts[owner] = removal_counts.get(owner, 0) + 1
        if item["conflict"]:
            summary["conflict"] += 1
        if summary_only:
            continue
        changes.append({
            "path": item["path"],
            "action": item["action"],
            "owner": item["owner"],
            "conflict": item["conflict"],
            "reason": item["reason"],
            "reason_code": item.get("reason_code", ""),
            "requires_bundle_authorization": item[
                "requires_bundle_authorization"
            ],
        })
    scope_conflicts = list(plan.get("scope_conflicts", []))
    summary["conflict"] += len(scope_conflicts)
    counts = {
        "ok": True,
        "summary": summary,
        "skill_summary": {
            **{action: len(owners) for action, owners in skill_owners.items()},
            "delete": len(removal_counts),
        },
    }
    if summary_only:
        return counts
    token_payload = {
        "enabled_skills": plan["enabled_skills"],
        "sync_mode": plan.get("sync_mode", "auto"),
        "references": plan.get("references", {}),
        "scope_conflicts": scope_conflicts,
        "changes": [
            {
                "path": item["path"],
                "action": item["action"],
                "before_hash": item["before_hash"],
                "after_hash": item["after_hash"],
                "conflict": item["conflict"],
                "requires_bundle_authorization": item[
                    "requires_bundle_authorization"
                ],
            }
            for item in plan["changes"]
        ],
    }
    # The SkillOps sync tool binds approval to a 64-character plan digest.
    plan_token = hashlib.sha256(
        json.dumps(token_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    restricted_bundle_files = [
        item["path"]
        for item in plan["changes"]
        if item["requires_bundle_authorization"]
        and item["action"] in ("add", "modify")
    ]
    references = plan.get("references", {})
    file_counts = Counter(spec["owner"] for spec in plan["desired"].values()) if references else {}
    return {
        **counts,
        "sync_mode": plan.get("sync_mode", "auto"),
        "adds_project_rules": bool(plan.get("desired", {}).get("AGENTS.md", {}).get("adds_project_rules")),
        "shared_skills": [
            {"filename": owner, **record, "project_file_count": file_counts[owner]}
            for owner, record in sorted(references.items())
        ],
        "removed_skills": [
            {"filename": owner, "file_count": count}
            for owner, count in sorted(removal_counts.items())
        ],
        "changes": changes,
        "enabled_skills": list(plan["enabled_skills"]),
        "synced_count": len(plan["active_metadata"]),
        "scope_conflict_count": len(scope_conflicts),
        "scope_conflicts": scope_conflicts,
        "has_conflicts": summary["conflict"] > 0,
        "has_restricted_bundle_files": bool(restricted_bundle_files),
        "restricted_bundle_files": restricted_bundle_files,
        "plan_token": plan_token,
    }
