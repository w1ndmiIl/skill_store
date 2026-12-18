"""User workspace state survives random WebView ports and application restarts."""
import difflib
import hashlib
import json
import os
from skillhub.settings import USER_DATA_DIR
from skillhub.infrastructure.filesystem import atomic_write_json, safe_real_child_path
from skillhub.infrastructure.json_store import file_lock, read_json, write_json
from skillhub.infrastructure.sync_backups import BackupReader, central_backup_base, locate_backup

def valid_draft(v):
    if not isinstance(v, dict) or not isinstance(v.get("snapshot"), dict):
        return False
    s = v["snapshot"]
    return (all(isinstance(s.get(k, ""), str) for k in ("skillContent", "openaiYaml", "category"))
            and isinstance(s.get("openaiForm", {}), dict)
            and isinstance(v.get("at"), (int, float)))

class WorkspaceStateApiMixin:
    def _draft_path(self, filename):
        identity = os.path.normcase(os.path.realpath(self.skills_dir)) + "|" + str(filename)
        return os.path.join(USER_DATA_DIR, "editor-drafts", hashlib.sha256(identity.encode()).hexdigest() + ".json")
    def save_editor_draft(self, filename, draft):
        if not valid_draft(draft) or len(json.dumps(draft)) > 2_000_000:
            return {"error": "Invalid or oversized draft"}
        try:
            write_json(self._draft_path(filename), draft, valid_draft)
            return {"ok": True}
        except (OSError, ValueError) as error:
            return {"error": str(error)}
    def load_editor_draft(self, filename):
        try:
            return {"draft": read_json(self._draft_path(filename), None, valid_draft)}
        except OSError as error:
            return {"error": str(error)}
    def clear_editor_draft(self, filename):
        path = self._draft_path(filename)
        try:
            with file_lock(path):
                for candidate in (path, path + ".bak"):
                    if os.path.isfile(candidate):
                        os.remove(candidate)
            return {"ok": True}
        except OSError as error:
            return {"error": str(error)}
    def _remember_sync_result(self, project, preview, transaction, backup_root):
        atomic_write_json(os.path.join(USER_DATA_DIR, "latest-sync-result.json"), {
            "project": project, "at": transaction["created_at"], "summary": preview["summary"],
            "transaction_id": transaction["id"],
            "changes": [{key: item[key] for key in ("path", "action", "owner", "reason", "conflict") if key in item}
                        for item in preview["changes"]],
        })

    def _last_sync_report(self):
        path = os.path.join(USER_DATA_DIR, "latest-sync-result.json")
        try:
            info = os.stat(path)
        except FileNotFoundError:
            return None
        signature = (info.st_mtime_ns, info.st_ctime_ns, info.st_size)
        cached = getattr(self, "_sync_report_cache", None)
        if cached and cached[0] == signature:
            return cached[1]
        report = read_json(path, None, lambda value: isinstance(value, dict) and isinstance(value.get("changes"), list))
        self._sync_report_cache = (signature, report)
        return report

    def _compact_sync_report(self, project):
        report = self._last_sync_report()
        if not report or report.get("project") != project:
            return False
        paths = {"backups": central_backup_base(project),
                 "legacy_backups": safe_real_child_path(project, ".agent/.skill-hub/backups")}
        if not locate_backup(paths, report.get("transaction_id")):
            return False
        compact = {**report, "changes": [
            {key: item[key] for key in ("path", "action", "owner", "reason", "conflict") if key in item}
            for item in report["changes"]]}
        atomic_write_json(os.path.join(USER_DATA_DIR, "latest-sync-result.json"), compact)
        return True

    def get_last_sync_result(self, offset=0, limit=100, transaction_id=""):
        try:
            if not isinstance(offset, int) or offset < 0 or not isinstance(limit, int) or not 1 <= limit <= 100:
                return {"error": "Invalid sync result page"}
            report = self._last_sync_report()
            if not report:
                return {"report": None}
            if transaction_id and transaction_id != report.get("transaction_id"):
                return {"error": "Sync history changed; reopen the latest result"}
            changes = report["changes"]
            rows = [{**{key: value for key, value in item.items() if key != "diff"},
                     "diff_available": item.get("action") in ("add", "modify", "delete")}
                    for item in changes[offset:offset + limit]]
            return {"report": {**{key: value for key, value in report.items() if key != "changes"},
                               "changes": rows, "offset": offset, "total_changes": len(changes),
                               "next_offset": offset + len(rows) if offset + len(rows) < len(changes) else None}}
        except OSError as error:
            return {"error": str(error)}

    def get_sync_change_detail(self, transaction_id, relative_path):
        try:
            report = self._last_sync_report()
            if not report or report.get("transaction_id") != transaction_id:
                return {"error": "Sync history changed; reopen the latest result"}
            row = next((item for item in report["changes"] if item.get("path") == relative_path), None)
            if not row:
                return {"error": "Change is not in this sync result"}
            if "diff" in row:  # Compatibility with older, eagerly generated reports.
                return {"diff": str(row["diff"])[:20000]}
            project = report["project"]
            if hasattr(self, "_registered_project_path") and not self._registered_project_path(project):
                return {"error": "Project is no longer registered"}
            target = safe_real_child_path(project, relative_path)
            if not target:
                return {"error": "Unsafe sync result path"}
            paths = {"backups": central_backup_base(project),
                     "legacy_backups": safe_real_child_path(project, ".agent/.skill-hub/backups")}
            backup_root = locate_backup(paths, transaction_id)
            if not backup_root:
                return {"error": "Undo archive is unavailable"}
            from skillhub.infrastructure.filesystem import get_file_md5, load_json_file
            transaction = load_json_file(os.path.join(backup_root, "transaction.json"), {})
            change = next((item for item in transaction.get("changes", []) if item.get("path") == relative_path), None)
            if not change:
                return {"diff": ""}
            current = get_file_md5(target) if os.path.isfile(target) else ""
            if current != change.get("after_hash", ""):
                return {"error": "File changed after synchronization; the historical diff is unavailable"}
            def decode(data):
                return "[Binary or large file: diff omitted]" if len(data) > 256000 or b"\0" in data else data.decode("utf-8", errors="replace")
            before = ""
            with BackupReader(backup_root) as reader:
                if change.get("backup"):
                    with reader.open(change["backup"]) as handle:
                        before = decode(handle.read(256001))
            after = ""
            if os.path.isfile(target):
                with open(target, "rb") as handle:
                    after = decode(handle.read(256001))
            return {"diff": "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                                     fromfile="Before", tofile="After"))[:20000]}
        except (OSError, ValueError) as error:
            return {"error": str(error)}
