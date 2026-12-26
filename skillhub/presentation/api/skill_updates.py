"""Desktop bridge for per-library upstream tracking and optional updates."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from io import BytesIO
import json
import os
import re
import time
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile

import requests

from skillhub.domain.skill_updates import parse_source, update_plan
from skillhub.infrastructure.json_store import file_lock
from skillhub.infrastructure.skill_resources import walk_skill_resources
from skillhub.infrastructure.skill_reference import LARGE_SKILL_FILE_COUNT
from skillhub.infrastructure.update_store import UpdateStore
from skillhub.infrastructure.upstream import fetch_snapshot, read_package, read_tree_package
from skillhub.settings import CONFIG_PATH


def _error_code(error):
    if isinstance(error, requests.HTTPError):
        return {404: "missing_skill", 403: "limited", 429: "limited"}.get(
            error.response.status_code, "network")
    if isinstance(error, requests.RequestException):
        return "network"
    if isinstance(error, OSError):
        return "storage"
    if str(error) in {"missing_local", "unsafe_path", "unsafe_package", "owner_changed",
                      "too_large", "invalid_source", "missing_skill", "changed", "busy"}:
        return str(error)
    return "invalid_package"


def _summary(store, state, updated=(), checked=False):
    sources = state["sources"]
    items = []
    for name in store.names():
        entry = sources.get(name, {})
        row = {k: entry[k] for k in (
            "url", "revision", "pending", "error", "updated_at", "backup",
        ) if k in entry}
        row["name"] = name
        items.append(row)
    return {"items": items, "checked_at": state["checked_at"], "checked": checked,
            "updated": list(updated), "library": str(store.root), "last_sync": state.get("last_sync")}


def _download_group(members, force):
    entry, source = next(iter(members.values()))
    marker = entry.get("marker", "")
    if force or any(item.get("marker") != marker or item.get("error") for item, _ in members.values()):
        marker = ""
    sparse = any(src.single or item.get("sparse") or
                 len(item.get("base", {}).get("files", {})) > LARGE_SKILL_FILE_COUNT
                 for item, src in members.values())
    return fetch_snapshot(source, marker, sparse=sparse)


class SkillUpdatesApiMixin:
    def get_skill_updates(self):
        """Read the last result without contacting any remote service."""
        try:
            store = UpdateStore(self.skills_dir)
            return _summary(store, store.load())
        except (OSError, ValueError, KeyError, TypeError) as error:
            return {"error": _error_code(error)}

    def _remember_update_sources(self, sources):
        """Called only for explicitly chosen URLs and successful remote imports."""
        try:
            store = UpdateStore(self.skills_dir)
            with file_lock(store.path):
                state = store.load()
                for name, url in sources.items():
                    target = store.target(name)
                    if not url:
                        state["sources"].pop(name, None)
                        continue
                    source = parse_source(url)
                    if state["sources"].get(name, {}).get("url") != url:
                        entry = state["sources"][name] = {"url": url}
                        if target.is_dir() and source.kind in ("github", "stable"):
                            count = 0
                            for _, _, files in walk_skill_resources(target):
                                count += len(files)
                                if count > LARGE_SKILL_FILE_COUNT:
                                    entry["sparse"] = True
                                    break
                store.save(state)
                return _summary(store, state)
        except (OSError, ValueError, KeyError, TypeError) as error:
            return {"error": _error_code(error)}

    def _track_github_installs(self, source, paths, single=False):
        ref = source.get("ref") or "HEAD"
        if re.fullmatch(r"[A-Fa-f0-9]{40}", ref):
            ref = "HEAD"
        kind = "blob" if single else "tree"
        prefix = f"{source['repository']}/{kind}/{quote(ref, safe='')}/"
        if paths:
            self._remember_update_sources({name: prefix + quote(path) for name, path in paths.items()})

    def set_skill_update_source(self, name, url):
        if not isinstance(name, str) or not isinstance(url, str):
            return {"error": "invalid_source"}
        return self._remember_update_sources({name: url.strip()})

    def check_skill_updates(self, automatic=False):
        return self._run_skill_updates(automatic=automatic is True)

    def apply_skill_updates(self, selections, confirm_warnings=False):
        if not isinstance(selections, list) or not selections:
            return {"error": "changed"}
        try:
            approvals = {row["name"]: row["token"] for row in selections}
        except (KeyError, TypeError):
            return {"error": "changed"}
        return self._run_skill_updates(approvals=approvals, confirm=confirm_warnings is True)

    def _run_skill_updates(self, *, automatic=False, approvals=None, confirm=False):
        try:
            store = UpdateStore(self.skills_dir)
            lock = file_lock(store.path)
            if not lock.acquire(blocking=False):
                return {"error": "busy"}
            try:
                state = store.load()
                checked_at = state.get("checked_at", 0)
                today = time.strftime("%Y-%m-%d")
                if automatic and (not getattr(self, "auto_check_updates", True)
                                  or time.strftime("%Y-%m-%d", time.localtime(checked_at)) == today):
                    return _summary(store, state)
                names = set(store.names())
                groups = defaultdict(dict)
                if approvals:
                    for name, token in approvals.items():
                        entry = state["sources"].get(name, {})
                        pending = entry.get("pending", {})
                        if (name not in names or not token or token != pending.get("token")
                                or (pending.get("warnings") and not confirm)):
                            return {"error": "changed"}
                for name, entry in state["sources"].items():
                    if name not in names or (approvals and name not in approvals):
                        continue
                    try:
                        src = parse_source(entry["url"])
                        groups[src.group][name] = (entry, src)
                    except ValueError:
                        entry["error"] = "invalid_source"
                if not groups:
                    return _summary(store, state)

                previous_tokens = {v["pending"]["token"] for v in state["sources"].values()
                                   if v.get("pending")}
                updated = []
                silent = not approvals and getattr(self, "silent_updates", False)
                with ThreadPoolExecutor(max_workers=4) as pool:
                    tasks = {}
                    for group in groups.values():
                        # A manual check must reconsider locally resolved conflicts.
                        force = bool(approvals or any(
                            row.get("pending") and (not automatic or (silent and not row["pending"]["warnings"]))
                            for row, _ in group.values()))
                        tasks[pool.submit(_download_group, group, force)] = group
                    for task in as_completed(tasks):
                        members = tasks.pop(task)
                        if (os.path.normpath(self.skills_dir) != str(store.root) or
                                (automatic and not getattr(self, "auto_check_updates", True))):
                            for remaining in tasks:
                                remaining.cancel()
                            return _summary(store, state, updated)
                        try:
                            snapshot = task.result()
                            if not snapshot.archive and snapshot.tree is None:
                                for entry, _ in members.values():
                                    entry.pop("error", None)
                                continue
                            package = ZipFile(BytesIO(snapshot.archive)) if snapshot.archive else None
                            with package if package else nullcontext():
                                for name, (entry, src) in members.items():
                                    try:
                                        installed = self._process_skill_update(
                                            store, state, name, entry, src, snapshot, package,
                                            approvals, silent, automatic)
                                        if installed:
                                            updated.append(name)
                                    except Exception as error:
                                        entry["error"] = _error_code(error)
                        except (OSError, ValueError, TypeError, KeyError, BadZipFile,
                                AttributeError, requests.RequestException) as error:
                            for entry, _ in members.values():
                                entry["error"] = _error_code(error)
                if not approvals:
                    state["checked_at"] = int(time.time())
                due = sorted(name for name in names if state["sources"].get(name, {}).get("sync_due"))
                synced = self._sync_after_updates(store, state, due) if due else False
                store.save(state)
                result = _summary(store, state, updated, checked=not approvals)
                result["synced_now"] = synced
                result["new_pending"] = any(
                    item["pending"]["token"] not in previous_tokens for item in result["items"]
                    if item.get("pending") and not item.get("error"))
                return result
            finally:
                lock.release()
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
            return {"error": _error_code(error)}

    def _sync_after_updates(self, store, state, names):
        """Sync once for the whole batch, outside the library editor lock."""
        with file_lock(CONFIG_PATH):
            if not (getattr(self, "sync_after_updates", False)
                    and os.path.normpath(self.skills_dir) == str(store.root) and names):
                return False
            rows = []
            for scope, sync in (("projects", self._sync_updated_projects),
                                ("global", self._sync_updated_global_targets)):
                try:
                    rows.extend(sync(names))
                except Exception:
                    reason = ("同步失败，将在下次检查时重试。" if self.language == "zh"
                              else "Sync failed. Will retry on the next check.")
                    rows.append({"target": scope, "names": names, "status": "error", "reason": reason})
            retry = {name for row in rows if row["status"] == "error" for name in row["names"]}
            for name in names:
                if name not in retry:
                    state["sources"][name].pop("sync_due", None)
            state["last_sync"] = {"at": int(time.time()), "rows": rows}
            return True

    def _process_skill_update(self, store, state, name, entry, source, snapshot, package,
                              approvals, silent, automatic):
        target = store.target(name)
        single = target.is_file()

        def read(path):
            return store.read(target, path)

        index = None
        if snapshot.tree is not None:
            files, index = read_tree_package(snapshot, source, entry, read, single)
        else:
            files = read_package(package, source, entry, single)
        if source.kind == "catalog":
            metadata = json.loads(files["_meta.json"])
            if str(metadata.get("version")) != snapshot.revision:
                raise ValueError("changed")
            entry["owner"] = str(metadata["ownerId"])
            if single:
                files.pop("_meta.json")
        plan, changes, base = update_plan(entry, files, read, index)
        plan["revision"] = snapshot.revision[:10] if snapshot.tree is not None else snapshot.revision
        if source.kind == "stable":
            plan["revision"] = snapshot.marker
        if approvals and plan["token"] != approvals[name]:
            raise ValueError("changed")
        entry.pop("error", None)
        entry["marker"] = snapshot.marker
        installed = {**entry, "base": base, "revision": plan["revision"]}
        installed.pop("pending", None)
        if not changes:
            state["sources"][name] = installed
            return False
        entry["pending"] = plan
        if not approvals and (not silent or plan["warnings"]):
            return False

        # Network work is finished. Recheck only affected files under the editor lock.
        with file_lock(CONFIG_PATH), file_lock(store.root):
            if (os.path.normcase(self.skills_dir) != os.path.normcase(str(store.root))
                    or (automatic and not self.auto_check_updates)
                    or (not approvals and not self.silent_updates)):
                return False
            store.target(name)
            fresh, _, _ = update_plan(entry, files, read, index)
            if fresh["token"] != plan["token"]:
                raise ValueError("changed")
            if getattr(self, "sync_after_updates", False):
                installed["sync_due"] = True

            def register(key):
                if hasattr(self, "_get_tree_hash_cache"):
                    # Reuse this fresh read for the first status refresh after an update.
                    digest = self._get_tree_hash_cache().sha256(str(target), fresh=True, ignore_bytecode=True)
                    self._register_library_entry(key, source="upstream-update", content_hash=digest)
                else:
                    self._register_library_entry(key, source="upstream-update")

            store.commit(name, state, installed, changes, register)
        return True
