"""Project registration, sync planning, transactional apply, and undo endpoints."""

import json
import os
import re
import time
import uuid

from skillhub.domain.agent_index import (
    build_agents_managed_section,
    merge_agents_managed_section,
)
from skillhub.domain.catalog import (
    collect_folder_skill_metadata,
    parse_markdown_metadata,
    upsert_metadata,
)
from skillhub.domain.naming import normalize_relative_path
from skillhub.domain.project_rules import ensure_rules
from skillhub.infrastructure.filesystem import (
    atomic_copy_file,
    atomic_write_json,
    atomic_write_text,
    get_bytes_md5,
    get_file_md5,
    load_json_file,
    safe_real_child_path,
)
from skillhub.infrastructure.sync_status import SYNC_STATE_DIR, existing_standard_resources
from skillhub.infrastructure.json_store import file_lock
from skillhub.infrastructure.sync_preview import build_sync_preview, sync_target_path
from skillhub.infrastructure.skill_resources import walk_skill_resources
from skillhub.infrastructure.sync_backups import BackupReader, BackupWriter, locate_backup, migrate_legacy_backups
from skillhub.infrastructure.skill_reference import (
    LARGE_SKILL_FILE_COUNT, REFERENCE_MANIFEST, build_skill_reference, skill_inventory,
)
from .project_updates import ProjectUpdatesApiMixin


class ProjectSyncApiMixin(ProjectUpdatesApiMixin):
    """Plan and apply project synchronization with rollback and undo."""

    def _collect_desired_sync_files(
        self, project_path: str, enabled_skills: list, *, global_skills=None,
        existing_only=False, reference_records=None, reference_guards=None,
        source_hash_cache=None, md5_cache=None, collect_metadata=True,
        use_metadata_cache=False, skip_existing_keys=None, preview_dirs=None,
        collect_index=True,
    ):
        parse_meta = (
            self._cached_skill_metadata
            if use_metadata_cache and hasattr(self, "_cached_skill_metadata")
            else parse_markdown_metadata
        )
        enabled_set = set(enabled_skills or [])
        if global_skills is None:
            global_skills = self._collect_skills(include_global_state=False)
        enabled = [skill for skill in global_skills if skill.get("filename") in enabled_set]
        bundle_collections = {
            collection.get("bundle_parent"): collection
            for collection in self._load_skill_collections().get("collections", [])
            if collection.get("kind") == "bundle"
            and collection.get("bundle_parent")
        }
        desired = {}
        desired_paths = {}
        active_metadata = []
        source_collision_keys = set()

        def add_desired(
            relative_path,
            owner,
            source=None,
            content=None,
            merge_safe=False,
            requires_bundle_authorization=False,
        ):
            relative_path = normalize_relative_path(relative_path)
            if existing_only:
                if skip_existing_keys and relative_path.casefold() in skip_existing_keys:
                    return
                target = sync_target_path(project_path, relative_path, preview_dirs)
                if not target or not os.path.isfile(target):
                    return
            if relative_path.lower().startswith(normalize_relative_path(SYNC_STATE_DIR).lower() + "/"):
                return
            path_key = relative_path.casefold()
            previous_path = desired_paths.get(path_key)
            if previous_path:
                previous = desired[previous_path]
                if (
                    previous_path != relative_path
                    or previous.get("owner") != owner
                ):
                    source_collision_keys.add(path_key)
                if previous_path != relative_path:
                    desired.pop(previous_path, None)
            if source:
                digest = get_file_md5(source, md5_cache)
            else:
                digest = get_bytes_md5((content or "").encode("utf-8"))
            desired_paths[path_key] = relative_path
            desired[relative_path] = {
                "path": relative_path,
                "owner": owner,
                "source": source,
                "content": content,
                "hash": digest,
                "merge_safe": merge_safe,
                "requires_bundle_authorization": requires_bundle_authorization,
            }

        # Folder skills are applied first. Standalone skills then override bundled files.
        for skill in enabled:
            if not skill.get("is_dir", False):
                continue
            filename = skill["filename"]
            source_root = safe_real_child_path(self.skills_dir, filename)
            if not source_root or not os.path.isdir(source_root):
                continue

            if skill.get("folder_kind") == "standard":
                base = os.path.join(".agent", "skills", filename)
                if existing_only and not os.path.isdir(os.path.join(project_path, base)):
                    continue
                skill_path = os.path.join(source_root, "SKILL.md")
                if not os.path.isfile(skill_path):
                    continue
                if collect_metadata:
                    folder_meta = parse_meta(skill_path)
                    folder_meta["filename"] = filename
                    folder_meta["is_dir"] = True
                    folder_meta["folder_kind"] = "standard"
                    upsert_metadata(
                        active_metadata,
                        self._skill_metadata_for_index(folder_meta),
                    )
                if not existing_only:
                    inventory = skill_inventory(source_root)
                    if inventory["file_count"] > LARGE_SKILL_FILE_COUNT:
                        content, record = build_skill_reference(source_root, inventory, source_hash_cache)
                        if reference_records is not None:
                            reference_records[filename] = record
                        if reference_guards is not None:
                            reference_guards[filename] = inventory["file_info"]
                        add_desired(os.path.join(base, "SKILL.md"), filename, content=content)
                        add_desired(os.path.join(base, REFERENCE_MANIFEST), filename,
                                    content=json.dumps(record, ensure_ascii=False, indent=2) + "\n")
                        for relative, source in inventory["files"]:
                            # Keep invocation policies and redistribution notices local.
                            if relative.startswith("agents/") or (
                                "/" not in relative and relative.upper().startswith(
                                    ("LICENSE", "COPYING", "NOTICE", "SPONSORS")
                                )
                            ):
                                add_desired(os.path.join(base, relative), filename, source=source)
                        continue
                    for relative, source in inventory["files"]:
                        add_desired(os.path.join(base, relative), filename, source=source)
                else:
                    for relative, source in existing_standard_resources(source_root, project_path, base):
                        add_desired(relative, filename, source=source)
                continue

            readme_path = os.path.join(source_root, "README.md")
            bundle_collection = bundle_collections.get(filename, {})
            virtual_by_source = {
                normalize_relative_path(relative).lower(): virtual_id
                for virtual_id, relative in bundle_collection.get(
                    "member_sources",
                    {},
                ).items()
            }
            if os.path.isfile(readme_path):
                folder_meta = parse_meta(readme_path) if collect_metadata else {}
                add_desired(
                    os.path.join(".agent", "skills", f"{filename}.md"),
                    filename,
                    source=readme_path,
                )
            else:
                folder_meta = {
                    "title": filename,
                    "emoji": "",
                    "category": "工作流" if self.language == "zh" else "Workflow",
                    "tags": ["项目级"] if self.language == "zh" else ["Project-Level"],
                    "description": "项目级技能文件夹" if self.language == "zh" else "Project-level skill folder",
                }
                fallback = f"# {filename}\n"
                add_desired(
                    os.path.join(".agent", "skills", f"{filename}.md"),
                    filename,
                    content=fallback,
                )
            if collect_metadata:
                folder_meta["filename"] = filename
                folder_meta["is_dir"] = True
                upsert_metadata(active_metadata, self._skill_metadata_for_index(folder_meta))

                for bundled_meta in collect_folder_skill_metadata(source_root):
                    source_relative = normalize_relative_path(os.path.join(
                        ".agent",
                        "skills",
                        bundled_meta.get("filename", ""),
                    )).lower()
                    virtual_id = virtual_by_source.get(source_relative)
                    if virtual_id and virtual_id not in enabled_set:
                        continue
                    upsert_metadata(
                        active_metadata,
                        self._skill_metadata_for_index(bundled_meta),
                    )

            for root, dirs, files in walk_skill_resources(source_root):
                for item in files:
                    source = os.path.join(root, item)
                    if not safe_real_child_path(source_root, os.path.relpath(source, source_root)):
                        continue
                    relative_path = normalize_relative_path(os.path.relpath(source, source_root))
                    if relative_path.lower() in ("agents.md", "readme.md"):
                        continue
                    virtual_id = virtual_by_source.get(relative_path.lower())
                    if virtual_id and virtual_id not in enabled_set:
                        continue
                    bundle_allowed = relative_path.casefold().startswith(
                        ".agent/skills/"
                    )
                    add_desired(
                        relative_path,
                        filename,
                        source=source,
                        requires_bundle_authorization=not bundle_allowed,
                    )

        for skill in enabled:
            if skill.get("is_dir", False):
                continue
            filename = skill["filename"]
            if skill.get("is_virtual"):
                parent = skill.get("virtual_parent", "")
                if parent in enabled_set:
                    continue
                source = safe_real_child_path(
                    os.path.join(self.skills_dir, parent),
                    skill.get("virtual_source", ""),
                )
                target_filename = skill.get("target_filename", "")
            else:
                source = safe_real_child_path(self.skills_dir, filename)
                target_filename = filename
            if not source or not os.path.isfile(source):
                continue
            add_desired(
                os.path.join(".agent", "skills", target_filename),
                filename,
                source=source,
            )
            if collect_metadata:
                metadata = parse_meta(source)
                metadata["filename"] = target_filename
                metadata["is_dir"] = False
                upsert_metadata(active_metadata, self._skill_metadata_for_index(metadata))

        if collect_metadata and collect_index:
            agents_path = safe_real_child_path(project_path, "AGENTS.md")
            if not agents_path:
                raise ValueError("Unsafe project path: AGENTS.md")
            existing_agents = ""
            if os.path.isfile(agents_path):
                # A failed read must never turn a project's rules into an empty document.
                with open(agents_path, "r", encoding="utf-8", newline="") as handle:
                    existing_agents = handle.read()
            managed_section = build_agents_managed_section(active_metadata, self.language)
            with_rules = ensure_rules(existing_agents, self.language)
            agents_content = merge_agents_managed_section(with_rules, managed_section)
            add_desired(
                "AGENTS.md",
                "__agents_index__",
                content=agents_content,
                merge_safe=True,
            )
            if "AGENTS.md" in desired:
                desired["AGENTS.md"]["adds_project_rules"] = with_rules != existing_agents
        return desired, active_metadata, source_collision_keys

    def _build_sync_plan(self, project_path: str, enabled_skills: list, *, for_preview=False,
                         updated_only=False) -> dict:
        registered_path = self._registered_project_path(project_path)
        if not registered_path or not os.path.isdir(registered_path):
            return {"error": "Project path is not registered or does not exist"}

        previous_manifest = self._load_sync_manifest(registered_path)
        previous_files = previous_manifest.get("files", {})
        preserved_files = previous_manifest.get("preserved_files", {})
        if not isinstance(preserved_files, dict):
            preserved_files = {}
        effective_enabled = self._effective_enabled_skills(enabled_skills)
        scope_conflicts = self._project_global_scope_conflicts(effective_enabled)
        # Share metadata only within this plan. Apply builds a fresh plan and
        # retains its source/target hash checks against the reviewed preview.
        global_skills = self._collect_skills(include_global_state=False)
        available = {skill.get("filename") for skill in global_skills}
        for filename, reference in previous_manifest.get("references", {}).items():
            if filename in effective_enabled and filename not in available:
                return {"error": f"共享 Skill 来源不可用 / Shared Skill source unavailable: {filename} ({reference.get('source_root', '')})"}
        references = {}
        reference_guards = {}
        source_hash_cache = self._project_hash_cache() if for_preview else None
        preview_dirs = {} if for_preview else None
        try:
            desired, active_metadata, source_collision_keys = self._collect_desired_sync_files(
                registered_path, effective_enabled, global_skills=global_skills,
                reference_records=references,
                reference_guards=reference_guards, source_hash_cache=source_hash_cache,
                md5_cache=source_hash_cache,
                use_metadata_cache=for_preview,
                collect_index=not updated_only,
            )
        except (OSError, ValueError) as error:
            return {"error": str(error)}
        changes = []
        desired_keys = {
            relative_path.casefold(): relative_path
            for relative_path in desired
        }
        previous_by_key = {
            relative_path.casefold(): (relative_path, metadata)
            for relative_path, metadata in previous_files.items()
        }

        for relative_path, spec in desired.items():
            target = sync_target_path(registered_path, relative_path, preview_dirs)
            if not target:
                return {"error": f"Unsafe project path: {relative_path}"}
            if os.path.isdir(target):
                return {"error": f"File destination is a directory: {relative_path}"}

            exists = os.path.isfile(target)
            current_hash = get_file_md5(target, source_hash_cache) if exists else ""
            previous = previous_by_key.get(relative_path.casefold(), ("", {}))[1]
            owner_matches = previous.get("owner") == spec["owner"]
            if not exists:
                action = "add"
            elif current_hash == spec["hash"]:
                action = "unchanged" if owner_matches else "adopt"
            else:
                action = "modify"

            conflict = False
            reason = ""
            reason_code = ""
            if action == "adopt":
                reason = "Existing matching project copy will be added to the SkillHub manifest"
                reason_code = "adopt_existing_copy"
            if relative_path.casefold() in source_collision_keys:
                conflict = True
                reason = "Multiple selected skills provide this path"
            if action == "modify" and not spec.get("merge_safe"):
                if not previous:
                    conflict = True
                    reason = "The destination is not managed by SkillHub"
                elif current_hash != previous.get("hash", ""):
                    conflict = True
                    reason = "The managed destination was modified in the project"

            changes.append({
                "path": relative_path,
                "action": action,
                "owner": spec["owner"],
                "before_hash": current_hash,
                "after_hash": spec["hash"],
                "conflict": conflict,
                "reason": reason,
                "reason_code": reason_code,
                "requires_bundle_authorization": bool(
                    spec.get("requires_bundle_authorization")
                ),
                "spec": spec,
            })

        known_keys = set(desired_keys) | set(previous_by_key)
        known_keys.update(path.casefold() for path in preserved_files)
        enabled_set = set(effective_enabled)
        # An upstream update only touches explicitly requested, already managed owners.
        disabled_filenames = [] if updated_only else [
            skill.get("filename", "")
            for skill in global_skills
            if skill.get("filename")
            and skill.get("filename") not in enabled_set
            and not skill.get("project_only")
        ]
        legacy_desired, _metadata, legacy_collisions = (
            self._collect_desired_sync_files(
                registered_path,
                disabled_filenames,
                global_skills=global_skills,
                existing_only=True,
                skip_existing_keys=known_keys,
                preview_dirs=preview_dirs,
                md5_cache=source_hash_cache,
                collect_metadata=False,
            )
        )
        for relative_path, spec in legacy_desired.items():
            filename = spec.get("owner", "")
            if not filename or filename == "__agents_index__":
                continue
            path_key = relative_path.casefold()
            target = sync_target_path(registered_path, relative_path, preview_dirs)
            if not target or not os.path.isfile(target):
                continue
            current_hash = get_file_md5(target, source_hash_cache)
            matches_source = current_hash == spec["hash"]
            source_collision = path_key in legacy_collisions
            changes.append({
                "path": relative_path,
                "action": "delete",
                "owner": filename,
                "before_hash": current_hash,
                "after_hash": "",
                "conflict": not matches_source or source_collision,
                "reason": (
                    "Multiple disabled Skills map to this unmanaged project path"
                    if source_collision
                    else "Unmanaged project copy differs from the global Skill"
                    if not matches_source
                    else "Matching legacy project copy is not recorded in the SkillHub manifest"
                ),
                "reason_code": (
                    "unmanaged_source_collision"
                    if source_collision
                    else "unmanaged_modified_copy"
                    if not matches_source
                    else "unmanaged_matching_copy"
                ),
                "requires_bundle_authorization": False,
                "spec": None,
            })

        for relative_path, previous in previous_files.items():
            if updated_only and previous.get("owner") not in enabled_set:
                continue
            if relative_path.casefold() in desired_keys:
                continue
            target = sync_target_path(registered_path, relative_path, preview_dirs)
            if not target or not os.path.isfile(target):
                continue
            current_hash = get_file_md5(target, source_hash_cache)
            if current_hash == previous.get("hash", ""):
                action = "delete"
                reason = ""
            else:
                action = "preserve"
                reason = "The managed file was modified in the project"
            changes.append({
                "path": relative_path,
                "action": action,
                "owner": previous.get("owner", ""),
                "before_hash": current_hash,
                "after_hash": "",
                "conflict": False,
                "reason": reason,
                "reason_code": (
                    "managed_modified_copy_preserved"
                    if action == "preserve"
                    else ""
                ),
                "requires_bundle_authorization": False,
                "spec": None,
            })

        changes.sort(key=lambda item: (item["action"], item["path"].lower()))
        return {
            "project_path": registered_path,
            "enabled_skills": effective_enabled,
            "desired": desired,
            "active_metadata": active_metadata,
            "previous_manifest": previous_manifest,
            "preserved_files": preserved_files,
            "scope_conflicts": scope_conflicts,
            "references": references,
            "reference_guards": reference_guards,
            "sync_mode": "auto",
            "changes": changes,
        }

    def _public_sync_preview(self, plan: dict) -> dict:
        return build_sync_preview(plan)

    def preview_sync_summary(self, project_path, enabled_skills):
        """Return just the live selection counts without serializing an approval plan."""
        plan = self._build_sync_plan(project_path, enabled_skills, for_preview=True)
        return build_sync_preview(plan, summary_only=True)

    def preview_sync(self, project_path, enabled_skills):
        """Return a read-only synchronization plan."""
        return self._public_sync_preview(self._build_sync_plan(project_path, enabled_skills, for_preview=True))

    def _rollback_applied_changes(self, project_path: str, backup_root: str, changes: list):
        with BackupReader(backup_root) as reader:
            for change in reversed(changes):
                target = safe_real_child_path(project_path, change["path"])
                if not target:
                    continue
                backup_name = change.get("backup")
                try:
                    if change["action"] == "add":
                        if os.path.isfile(target):
                            os.remove(target)
                    elif reader.has(backup_name):
                        reader.restore(backup_name, target, change.get("before_hash", ""))
                except OSError:
                    continue

    def _write_sync_target(self, target: str, spec: dict):
        if spec.get("source"):
            if get_file_md5(spec["source"]) != spec["hash"]:
                raise OSError(f"Source changed while syncing: {spec['path']}")
            atomic_copy_file(spec["source"], target)
        else:
            atomic_write_text(target, spec.get("content") or "")

    def sync_skills(self, project_path, enabled_skills, allow_conflicts=False, preview_token="", allow_bundle_files=False):
        with file_lock(project_path):
            return self._sync_skills(project_path, enabled_skills, allow_conflicts, preview_token, allow_bundle_files)

    def _sync_skills(
        self,
        project_path,
        enabled_skills,
        allow_conflicts=False,
        preview_token="",
        allow_bundle_files=False,
    ):
        """Apply a previewed synchronization plan with backup and ownership tracking."""
        plan = self._build_sync_plan(project_path, enabled_skills)
        return self._apply_sync_plan(plan, enabled_skills, allow_conflicts, preview_token, allow_bundle_files)

    def _apply_sync_plan(self, plan, enabled_skills, allow_conflicts=False,
                         preview_token="", allow_bundle_files=False):
        preview = self._public_sync_preview(plan)
        if preview.get("error"):
            return preview
        if preview_token and preview_token != preview["plan_token"]:
            return {
                "requires_confirmation": True,
                "plan_changed": True,
                "preview": preview,
                "error": "",
            }
        if preview["has_conflicts"] and not allow_conflicts:
            return {
                "requires_confirmation": True,
                "preview": preview,
                "error": "",
            }
        if preview["has_restricted_bundle_files"] and not allow_bundle_files:
            return {
                "requires_bundle_file_confirmation": True,
                "preview": preview,
                "error": "",
            }

        project_path = plan["project_path"]
        actionable = [
            item for item in plan["changes"]
            if item["action"] in ("add", "modify", "delete")
        ]

        # Abort before writing if any destination changed after planning.
        for item in actionable:
            target = safe_real_child_path(project_path, item["path"])
            current_hash = get_file_md5(target) if target and os.path.isfile(target) else ""
            if current_hash != item["before_hash"]:
                return {"error": f"Project file changed during synchronization: {item['path']}"}

        state_paths = self._sync_state_paths(project_path)
        if not state_paths["state_dir"]:
            return {"error": "Unsafe synchronization state directory"}
        transaction_id = uuid.uuid4().hex
        backup_root = os.path.join(state_paths["backups"], transaction_id)
        applied = []
        backup_writer = None

        try:
            migrate_legacy_backups(state_paths)
            backup_writer = BackupWriter(backup_root)
            for index, item in enumerate(actionable):
                target = safe_real_child_path(project_path, item["path"])
                if not target:
                    raise OSError(f"Unsafe project path: {item['path']}")
                if item["action"] == "add" and os.path.lexists(target):
                    raise OSError(f"Project file appeared during synchronization: {item['path']}")
                change = {
                    "path": item["path"],
                    "action": item["action"],
                    "before_hash": item["before_hash"],
                    "after_hash": item["after_hash"],
                }
                if item["action"] in ("modify", "delete"):
                    backup_name = normalize_relative_path(
                        os.path.join("files", f"{index:04d}.bak")
                    )
                    backup_writer.save(target, backup_name, item["before_hash"])
                    change["backup"] = backup_name

                applied.append(change)
                if item["action"] == "delete":
                    os.remove(target)
                else:
                    self._write_sync_target(target, item["spec"])
            backup_writer.close()

            for owner, reference in plan.get("references", {}).items():
                if skill_inventory(reference["source_root"])["file_info"] != plan["reference_guards"][owner]:
                    raise OSError("Shared Skill source changed during synchronization; preview again")

            preserved_manifest = {}
            desired_keys = {
                relative_path.casefold()
                for relative_path in plan["desired"]
            }
            for relative_path, metadata in plan.get("preserved_files", {}).items():
                if relative_path.casefold() in desired_keys:
                    continue
                target = safe_real_child_path(project_path, relative_path)
                if target and os.path.isfile(target):
                    preserved_manifest[relative_path] = {
                        "hash": get_file_md5(target),
                        "owner": metadata.get("owner", ""),
                    }
            for item in plan["changes"]:
                if item["action"] != "preserve":
                    continue
                preserved_manifest[item["path"]] = {
                    "hash": item["before_hash"],
                    "owner": item["owner"],
                }

            new_manifest = {
                "version": 1,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "enabled_skills": list(enabled_skills or []),
                "sync_mode": plan.get("sync_mode", "auto"),
                "references": plan.get("references", {}),
                "files": {
                    relative_path: {
                        "hash": spec["hash"],
                        "owner": spec["owner"],
                    }
                    for relative_path, spec in plan["desired"].items()
                },
                "preserved_files": preserved_manifest,
            }
            if plan.get("updated_owners"):
                new_manifest = self._merge_updated_manifest(plan, new_manifest)
            transaction = {
                "version": 1,
                "id": transaction_id,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "had_manifest": bool(plan["previous_manifest"]),
                "previous_manifest": plan["previous_manifest"],
                "changes": applied,
            }
            atomic_write_json(state_paths["manifest"], new_manifest)
            atomic_write_json(os.path.join(backup_root, "transaction.json"), transaction)
            atomic_write_json(
                state_paths["last_transaction"],
                {"id": transaction_id, "created_at": transaction["created_at"]},
            )
        except Exception as exc:
            if backup_writer:
                backup_writer.close()
            self._rollback_applied_changes(project_path, backup_root, applied)
            if plan["previous_manifest"]:
                atomic_write_json(state_paths["manifest"], plan["previous_manifest"])
            elif os.path.exists(state_paths["manifest"]):
                os.remove(state_paths["manifest"])
            return {"error": str(exc)}

        history_warning = ""
        if hasattr(self, "_remember_sync_result"):
            try:
                self._remember_sync_result(project_path, preview, transaction, backup_root)
            except OSError:
                history_warning = "同步成功，但结果记录未保存 / Sync succeeded, but result history could not be saved"
        return {
            "ok": True,
            "history_warning": history_warning,
            "synced_count": len(plan["active_metadata"]),
            "summary": preview["summary"],
            "transaction_id": transaction_id,
        }

    def undo_last_sync(self, project_path):
        with file_lock(project_path):
            return self._undo_last_sync(project_path)

    def _undo_last_sync(self, project_path):
        """Undo the most recent sync unless a resulting file was edited afterward."""
        registered_path = self._registered_project_path(project_path)
        if not registered_path or not os.path.isdir(registered_path):
            return {"error": "Project path is not registered or does not exist"}
        state_paths = self._sync_state_paths(registered_path)
        if not state_paths["state_dir"]:
            return {"error": "Unsafe synchronization state directory"}
        pointer = load_json_file(state_paths["last_transaction"], {})
        transaction_id = pointer.get("id", "") if isinstance(pointer, dict) else ""
        if not re.fullmatch(r"[0-9a-f]{32}", transaction_id):
            return {"error": "No synchronization is available to undo"}

        backup_root = locate_backup(state_paths, transaction_id)
        if not backup_root:
            return {"error": "Invalid synchronization backup"}
        transaction_path = os.path.join(backup_root, "transaction.json")
        transaction = load_json_file(transaction_path, {})
        if transaction.get("id") != transaction_id:
            return {"error": "Synchronization backup is missing or invalid"}

        restored = []
        skipped = []
        with BackupReader(backup_root) as reader:
            for change in reversed(transaction.get("changes", [])):
                relative_path = change.get("path", "")
                target = safe_real_child_path(registered_path, relative_path)
                if not target:
                    skipped.append(relative_path)
                    continue
                action = change.get("action")
                current_hash = get_file_md5(target) if os.path.isfile(target) else ""
                backup_name = change.get("backup", "")
                try:
                    if action == "add":
                        if current_hash != change.get("after_hash", ""):
                            skipped.append(relative_path)
                            continue
                        os.remove(target)
                    elif action == "modify":
                        if current_hash != change.get("after_hash", "") or not reader.has(backup_name):
                            skipped.append(relative_path)
                            continue
                        reader.restore(backup_name, target, change.get("before_hash", ""))
                    elif action == "delete":
                        if current_hash or not reader.has(backup_name):
                            skipped.append(relative_path)
                            continue
                        reader.restore(backup_name, target, change.get("before_hash", ""))
                    else:
                        skipped.append(relative_path)
                        continue
                    restored.append(relative_path)
                except OSError:
                    skipped.append(relative_path)

        previous_manifest = transaction.get("previous_manifest", {})
        if isinstance(previous_manifest, dict):
            previous_files = previous_manifest.get("files", {})
            if isinstance(previous_files, dict):
                for relative_path in skipped:
                    previous_files.pop(relative_path, None)
            if transaction.get("had_manifest"):
                atomic_write_json(state_paths["manifest"], previous_manifest)
            elif os.path.exists(state_paths["manifest"]):
                os.remove(state_paths["manifest"])

        transaction["undone_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        transaction["undo_skipped"] = skipped
        atomic_write_json(transaction_path, transaction)
        if os.path.exists(state_paths["last_transaction"]):
            os.remove(state_paths["last_transaction"])
        return {
            "ok": True,
            "restored_count": len(restored),
            "skipped_count": len(skipped),
            "skipped": skipped,
        }
