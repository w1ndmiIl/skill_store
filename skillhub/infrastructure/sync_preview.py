"""Public, hash-bound view of a project synchronization plan."""

import json

from .filesystem import get_bytes_md5


def build_sync_preview(plan: dict) -> dict:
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
    for item in plan["changes"]:
        summary[item["action"]] += 1
        owner = item.get("owner", "")
        if owner and owner != "__agents_index__":
            skill_owners[item["action"]].add(owner)
            if item["action"] == "delete" and owner not in plan["enabled_skills"]:
                removal_counts[owner] = removal_counts.get(owner, 0) + 1
        if item["conflict"]:
            summary["conflict"] += 1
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
    plan_token = get_bytes_md5(
        json.dumps(token_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    restricted_bundle_files = [
        item["path"]
        for item in plan["changes"]
        if item["requires_bundle_authorization"]
        and item["action"] in ("add", "modify")
    ]
    return {
        "ok": True,
        "summary": summary,
        "skill_summary": {
            **{action: len(owners) for action, owners in skill_owners.items()},
            "delete": len(removal_counts),
        },
        "sync_mode": plan.get("sync_mode", "auto"),
        "shared_skills": [
            {"filename": owner, **record,
             "project_file_count": sum(spec["owner"] == owner for spec in plan["desired"].values())}
            for owner, record in sorted(plan.get("references", {}).items())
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
