"""Refresh only previously published, unmodified client views after library updates."""

import hashlib
import os
import shutil
import tempfile
import uuid

from skillhub.domain.global_targets import CODEX_ADAPTER_MANIFEST, GLOBAL_SKILL_TARGETS
from .filesystem import (
    get_tree_sha256,
    is_path_reparse_point,
    load_json_file,
    safe_real_child_path,
)
from .json_store import file_lock
from .skill_resources import _entry_is_reparse_point


class _ReviewRequired(Exception):
    """The existing publication cannot safely be replaced."""


def adapter_hash(root):
    """Fingerprint the rendered view, including any extra local assets or folders."""
    digest = hashlib.sha256()
    buffer = memoryview(bytearray(128 * 1024))
    pending = [(root, "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as it:
            entries = sorted(it, key=lambda item: item.name)
        for entry in entries:
            if _entry_is_reparse_point(entry):
                raise _ReviewRequired
            relative = prefix + entry.name
            if relative == CODEX_ADAPTER_MANIFEST:
                continue
            if entry.is_dir(follow_symlinks=False):
                pending.append((entry.path, relative + "/"))
                digest.update(os.fsencode(relative) + b"/\0")
            elif entry.is_file(follow_symlinks=False):
                digest.update(os.fsencode(relative) + b"\0")
                digest.update(entry.stat().st_size.to_bytes(8, "big"))
                with open(entry.path, "rb", buffering=0) as handle:
                    while size := handle.readinto(buffer):
                        digest.update(buffer[:size])
            else:
                raise _ReviewRequired
    return digest.hexdigest()


def _replace_publication(pairs):
    """Swap a staged view and optional ZIP together. Retain backups if rollback fails."""
    backups = []
    try:
        for prepared, current in pairs:
            backup = current + "." + uuid.uuid4().hex + ".bak"
            os.replace(current, backup)
            backups.append((prepared, current, backup))
            os.replace(prepared, current)
    except Exception:
        for prepared, current, backup in reversed(backups):
            if not os.path.exists(prepared):
                os.replace(current, prepared)
            os.replace(backup, current)
        raise
    for _, _, backup in backups:
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        else:
            os.remove(backup)


def _owned_manifest(path, name):
    if is_path_reparse_point(path):
        raise _ReviewRequired
    record = load_json_file(path, {})
    if (not isinstance(record, dict) or record.get("version") != 1
            or record.get("source") != name or not record.get("source_hash")):
        raise _ReviewRequired
    return record


def _check_managed_path(library, path):
    relative = os.path.relpath(path, library)
    if not safe_real_child_path(library, relative):
        raise _ReviewRequired
    # A junction in the state tree may point at a real skill in this same
    # library. Never replace a publication through such a redirected parent.
    current = library
    for part in relative.split(os.sep):
        current = os.path.join(current, part)
        if is_path_reparse_point(current):
            raise _ReviewRequired


class GlobalUpdateSyncMixin:
    """Refresh existing targets without creating, deleting or migrating agent links."""

    def _refresh_published_view(self, descriptor, state, source_hash):
        target_id, target = state["id"], state["target"]
        name = descriptor["filename"]
        adapter = descriptor["target_adapter_paths"][target_id]
        export = state["kind"] == "export"
        paths = [adapter]
        if export:
            package_record = os.path.splitext(target)[0] + ".json"
            paths.extend((target, package_record))
        for path in paths:
            _check_managed_path(self.skills_dir, path)
        record_path = os.path.join(adapter, CODEX_ADAPTER_MANIFEST)
        record = _owned_manifest(record_path, name)
        if record.get("target") != target_id or not record.get("adapter_hash"):
            # Older manifests describe the library source only. A target-side
            # edit cannot be ruled out by comparing that source hash.
            raise _ReviewRequired
        if export:
            package = _owned_manifest(package_record, name)
            if (not package.get("manual_install") or not package.get("package_hash")
                    or package["source_hash"] != record["source_hash"]):
                raise _ReviewRequired

        with tempfile.TemporaryDirectory(dir=os.path.dirname(adapter), prefix=".refresh-") as staging:
            pairs = [(os.path.join(staging, "adapter"), adapter)]
            if export:
                staged_hash = self._write_claude_desktop_export(descriptor, staging=staging)
                pairs.extend((os.path.join(staging, os.path.basename(path)), path)
                             for path in (target, package_record))
            else:
                staged_hash = self._write_codex_standard_adapter(descriptor, target_id, staging=staging)
            # Check the live view *after* rendering, which may take a while for
            # large packages. Never call the normal enable/disable operation.
            for path in paths:
                _check_managed_path(self.skills_dir, path)
            if (staged_hash != source_hash or not os.path.isdir(adapter)
                    or _owned_manifest(record_path, name) != record
                    or adapter_hash(adapter) != record["adapter_hash"]):
                raise _ReviewRequired
            if export:
                if (not os.path.isfile(target) or _owned_manifest(package_record, name) != package
                        or get_tree_sha256(target) != package["package_hash"]):
                    raise _ReviewRequired
            elif not is_path_reparse_point(target) or not self._same_real_path(target, adapter):
                raise _ReviewRequired
            _replace_publication(pairs)

    def _sync_updated_global_targets(self, filenames):
        """Return per-target outcomes for the updated skills that need action."""
        outcomes = []
        zh = getattr(self, "language", "zh") == "zh"
        library = self.skills_dir
        with file_lock(library):
            for name in dict.fromkeys(filenames):
                if library != self.skills_dir:
                    break
                if not name or name.startswith(".") or name != os.path.basename(name):
                    continue
                source = safe_real_child_path(library, name)
                if not source or is_path_reparse_point(source):
                    continue
                descriptor = self._codex_global_skill_descriptor(name, source)
                if not descriptor:
                    continue
                source_hash = None

                def current_hash():
                    nonlocal source_hash
                    if source_hash is None:
                        source_hash = self._codex_global_source_hash(descriptor)
                    return source_hash

                for target_id, definition in GLOBAL_SKILL_TARGETS.items():
                    path = ""
                    try:
                        state = self._global_target_state(descriptor, target_id, current_hash)
                        path = state.get("legacy_target") or state["target"]
                        if state["status"] in ("disabled", "unavailable", "enabled"):
                            continue
                        if state["status"] == "conflict" and not os.path.isdir(
                                descriptor["target_adapter_paths"][target_id]):
                            continue  # Unrelated same-named client installation.
                        if not (state["status"] == "outdated" and state["enabled"] and state["managed"]):
                            raise _ReviewRequired
                        self._refresh_published_view(descriptor, state, current_hash())
                        status = "synced"
                        if state["kind"] == "export":
                            reason = "已刷新本地 ZIP，未上传" if zh else "Local ZIP refreshed, no upload"
                        else:
                            reason = "已刷新全局副本" if zh else "Global copy refreshed"
                    except _ReviewRequired:
                        status = "review"
                        reason = ("全局副本有改动或无法核实，已保留" if zh
                                  else "Global copy changed or unverified. Kept as is.")
                    except Exception as error:
                        # A single unavailable client must not interrupt the other targets.
                        status = "error"
                        reason = ("全局同步失败 " if zh else "Global sync failed ") + str(error)
                    outcomes.append({"target": definition["label"], "path": path,
                                     "status": status, "names": [name], "reason": reason})
        return outcomes
