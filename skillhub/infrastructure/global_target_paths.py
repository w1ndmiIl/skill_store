"""Global target paths, descriptors, and read-only publication state."""

from contextlib import contextmanager
import hashlib
import os
import re
import threading

from skillhub.domain.frontmatter import split_markdown_frontmatter
from skillhub.domain.global_targets import (
    CODEX_ADAPTER_MANIFEST,
    DEFAULT_GLOBAL_SKILL_TARGETS,
    FORCE_PORTABLE_NAME_TARGETS,
    GLOBAL_SKILL_TARGETS,
    SKILL_LIBRARY_STATE_DIR,
    normalize_global_skill_targets,
)
from skillhub.domain.naming import normalize_agent_skill_name
from skillhub.infrastructure.filesystem import (
    TreeHashCache,
    get_tree_sha256,
    is_path_reparse_point,
    load_json_file,
    safe_child_path,
    safe_real_child_path,
)


class GlobalTargetPathsMixin:
    """Resolve portable client targets and report their managed state."""

    @contextmanager
    def _global_state_batch(self):
        """Cache target availability within a single read-only collection pass."""
        local = getattr(self, "_global_state_local", None)
        if local is None:
            local = self._global_state_local = threading.local()
        previous = getattr(local, "batch", None)
        if previous is not None:
            yield previous
            return
        batch = {
            "availability": {},
            "target_dirs": {},
            "target_entries": {},
            "adapter_entries": {},
        }
        local.batch = batch
        try:
            yield batch
        finally:
            local.batch = None

    def _current_global_state_batch(self):
        local = getattr(self, "_global_state_local", None)
        return getattr(local, "batch", None) if local is not None else None

    def _batch_global_skill_target_dir(self, target_id: str) -> str:
        batch = self._current_global_state_batch()
        if batch is not None and target_id in batch["target_dirs"]:
            return batch["target_dirs"][target_id]
        target_dir = self._global_skill_target_dir(target_id)
        if batch is not None:
            batch["target_dirs"][target_id] = target_dir
        return target_dir

    @staticmethod
    def _scan_dir_entry_names(directory: str):
        if not directory or not os.path.isdir(directory):
            return set()
        try:
            with os.scandir(directory) as it:
                return {entry.name.casefold() for entry in it}
        except OSError:
            return None

    def _batch_target_entries(self, target_id: str):
        batch = self._current_global_state_batch()
        if batch is None:
            return None
        entries_map = batch["target_entries"]
        if target_id not in entries_map:
            target_dir = self._batch_global_skill_target_dir(target_id)
            entries_map[target_id] = self._scan_dir_entry_names(target_dir)
        return entries_map[target_id]

    def _batch_legacy_codex_entries(self):
        batch = self._current_global_state_batch()
        if batch is None:
            return None
        if "legacy_codex_entries" not in batch:
            batch["legacy_codex_entries"] = self._scan_dir_entry_names(
                self._legacy_codex_global_skills_dir()
            )
        return batch["legacy_codex_entries"]

    def _batch_export_entries(self):
        batch = self._current_global_state_batch()
        if batch is None:
            return None
        if "export_entries" not in batch:
            batch["export_entries"] = self._scan_dir_entry_names(
                self._claude_desktop_export_root()
            )
        return batch["export_entries"]

    def _batch_safe_real_child_path(self, root: str, child: str) -> str:
        batch = self._current_global_state_batch()
        if batch is not None and os.sep not in child and "/" not in child:
            # Most adapters do not exist. Read each root once instead of
            # probing every possible client path for every collection member.
            entries = batch["adapter_entries"]
            if root not in entries:
                entries[root] = self._scan_dir_entry_names(root)
            if entries[root] is not None and child.casefold() not in entries[root]:
                return safe_child_path(root, child)
        return safe_real_child_path(root, child)

    def _cached_portable_name(self, skill_file: str, entry_name: str) -> str:
        cache = getattr(self, "_portable_name_cache", None)
        if cache is None:
            cache = self._portable_name_cache = {}
        lock = getattr(self, "_portable_name_lock", None)
        if lock is None:
            lock = self._portable_name_lock = threading.RLock()
        try:
            st = os.stat(skill_file)
            signature = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
        except OSError:
            return normalize_agent_skill_name(entry_name, entry_name)
        with lock:
            cached = cache.get(skill_file)
            if cached and cached[0] == signature:
                return cached[1]
        try:
            with open(skill_file, "r", encoding="utf-8") as handle:
                source_content = handle.read()
            source_frontmatter, _source_body = split_markdown_frontmatter(
                source_content
            )
        except OSError:
            source_frontmatter = {}
        portable_name = normalize_agent_skill_name(
            source_frontmatter.get("name") or entry_name,
            entry_name,
        )
        with lock:
            if len(cache) >= 5000:
                cache.clear()
            cache[skill_file] = (signature, portable_name)
        return portable_name

    @staticmethod
    def _normalize_global_skill_targets(targets) -> list:
        return normalize_global_skill_targets(targets)

    def _configured_global_target_ids(self) -> list:
        configured = getattr(
            self, "global_skill_targets", list(DEFAULT_GLOBAL_SKILL_TARGETS)
        )
        normalized = self._normalize_global_skill_targets(configured)
        return normalized or list(DEFAULT_GLOBAL_SKILL_TARGETS)

    def _global_skill_target_dir(self, target_id: str) -> str:
        definition = GLOBAL_SKILL_TARGETS.get(target_id, {})
        if definition.get("kind") != "link":
            return ""
        overrides = getattr(self, "_global_skill_target_dir_overrides", {})
        if isinstance(overrides, dict) and overrides.get(target_id):
            return os.path.abspath(overrides[target_id])
        if target_id == "codex":
            legacy_override = getattr(
                self, "_codex_global_skills_dir_override", ""
            )
            if legacy_override:
                return os.path.abspath(legacy_override)
            codex_home = os.environ.get("CODEX_HOME") or os.path.join(
                os.path.expanduser("~"), ".codex"
            )
            return os.path.abspath(os.path.join(codex_home, "skills"))
        return os.path.join(
            os.path.expanduser("~"), *definition.get("path_parts", ())
        )

    def _global_skill_target_available(self, target_id: str) -> bool:
        """Return whether a client-owned Skill directory already exists.

        SkillHub may add managed entries inside a detected client directory, but
        it must not manufacture that directory for a client that is not present.
        Export-only targets remain available because they do not write into a
        client-owned path.
        """
        batch = self._current_global_state_batch()
        if batch is not None and target_id in batch["availability"]:
            return batch["availability"][target_id]
        definition = GLOBAL_SKILL_TARGETS.get(target_id, {})
        if definition.get("kind") == "export":
            available = True
        else:
            target_dir = self._batch_global_skill_target_dir(target_id)
            available = bool(target_dir and os.path.isdir(target_dir))
        if batch is not None:
            batch["availability"][target_id] = available
        return available

    def _legacy_codex_global_skills_dir(self) -> str:
        """Return the pre-3.3.2 SkillHub Codex target for safe migration."""
        override = getattr(self, "_legacy_codex_global_skills_dir_override", "")
        if override:
            return os.path.abspath(override)
        return os.path.join(os.path.expanduser("~"), ".agents", "skills")

    def _claude_desktop_export_root(self) -> str:
        return os.path.join(
            self.skills_dir,
            SKILL_LIBRARY_STATE_DIR,
            "exports",
            "claude-desktop",
        )

    def _global_skill_target_options(self) -> list:
        options = []
        for target_id, definition in GLOBAL_SKILL_TARGETS.items():
            kind = definition["kind"]
            options.append({
                "id": target_id,
                "label": definition["label"],
                "kind": kind,
                "available": self._global_skill_target_available(target_id),
                "path": (
                    self._global_skill_target_dir(target_id)
                    if kind == "link"
                    else self._claude_desktop_export_root()
                ),
                "requires_manual_install": kind == "export",
            })
        return options

    def _codex_global_skills_dir(self) -> str:
        """Return Codex's per-user Skill directory.

        Tests may set ``_codex_global_skills_dir_override`` so global-link
        behavior can be verified without touching the real user directory.
        """
        return self._global_skill_target_dir("codex")

    @staticmethod
    def _same_real_path(first: str, second: str) -> bool:
        if not first or not second:
            return False
        return os.path.normcase(os.path.realpath(first)) == os.path.normcase(
            os.path.realpath(second)
        )

    def _codex_global_adapter_root(self) -> str:
        return os.path.join(
            self.skills_dir,
            SKILL_LIBRARY_STATE_DIR,
            "codex-global",
        )

    def _codex_standard_adapter_root(self) -> str:
        """Store Codex-only normalized views beside the D-drive Skill library."""
        return self._target_standard_adapter_root("codex")

    def _target_standard_adapter_root(self, target_id: str) -> str:
        safe_target = re.sub(r"[^a-z0-9-]+", "-", target_id.casefold()).strip("-")
        return os.path.join(
            self.skills_dir,
            SKILL_LIBRARY_STATE_DIR,
            f"{safe_target}-standard",
        )

    def _codex_global_entry_name(self, filename: str, source: str, parent="") -> str:
        """Return a stable Codex package name for an adapted Skill."""
        source_name = os.path.splitext(os.path.basename(source))[0]
        seed = "-".join(part for part in (parent, source_name) if part)
        ascii_slug = re.sub(r"[^a-z0-9]+", "-", seed.casefold()).strip("-")
        if not ascii_slug:
            ascii_slug = "skill"
        digest = hashlib.sha256(filename.encode("utf-8")).hexdigest()[:8]
        return f"skillhub-{ascii_slug[:40].strip('-')}-{digest}"

    def _codex_global_skill_descriptor(self, filename: str, source="", parent="") -> dict:
        """Resolve a Skill, reusing bundle paths already verified by the listing."""
        if filename.startswith("@bundle:") and not (source and parent):
            virtual = self._resolve_virtual_skill(filename)
            source = virtual.get("path", "")
            parent = virtual.get("parent", "")
        elif not source:
            source = safe_child_path(self.skills_dir, filename)
        if not source or not os.path.exists(source):
            return {}

        if os.path.isdir(source):
            skill_file = os.path.join(source, "SKILL.md")
            if os.path.isfile(skill_file):
                entry_name = os.path.basename(source)
                portable_name = self._cached_portable_name(skill_file, entry_name)
                target_entry_names = {
                    target_id: portable_name
                    for target_id in FORCE_PORTABLE_NAME_TARGETS
                }
                target_adapter_paths = {
                    target_id: self._batch_safe_real_child_path(
                        self._target_standard_adapter_root(target_id),
                        target_entry_names.get(target_id, entry_name),
                    )
                    for target_id in GLOBAL_SKILL_TARGETS
                }
                if not all(target_adapter_paths.values()):
                    return {}
                return {
                    "filename": filename,
                    "source": source,
                    "source_root": source,
                    "entry_file": skill_file,
                    "entry_name": entry_name,
                    "link_source": source,
                    "adapted": False,
                    "codex_link_source": target_adapter_paths["codex"],
                    "codex_adapted": True,
                    "target_entry_names": target_entry_names,
                    "target_adapter_paths": target_adapter_paths,
                }
            readme_file = os.path.join(source, "README.md")
            if not os.path.isfile(readme_file):
                return {}
            entry_file = readme_file
            source_root = source
        elif os.path.isfile(source) and source.lower().endswith(".md"):
            entry_file = source
            source_root = source
        else:
            return {}

        naming_source = source if os.path.isdir(source) else entry_file
        entry_name = self._codex_global_entry_name(filename, naming_source, parent)
        adapter = self._batch_safe_real_child_path(self._codex_global_adapter_root(), entry_name)
        target_adapter_paths = {
            target_id: self._batch_safe_real_child_path(
                self._target_standard_adapter_root(target_id), entry_name
            )
            for target_id in GLOBAL_SKILL_TARGETS
        }
        if not adapter or not all(target_adapter_paths.values()):
            return {}
        return {
            "filename": filename,
            "source": source,
            "source_root": source_root,
            "entry_file": entry_file,
            "entry_name": entry_name,
            "link_source": adapter,
            "adapted": True,
            "codex_link_source": target_adapter_paths["codex"],
            "codex_adapted": True,
            "target_entry_names": {
                target_id: entry_name
                for target_id in FORCE_PORTABLE_NAME_TARGETS
            },
            "target_adapter_paths": target_adapter_paths,
        }

    def _get_tree_hash_cache(self) -> TreeHashCache:
        cache = getattr(self, "_tree_hash_cache", None)
        if cache is None or cache.library != os.path.normcase(os.path.abspath(self.skills_dir)):
            cache = self._tree_hash_cache = TreeHashCache(
                self.skills_dir, os.path.join(SKILL_LIBRARY_STATE_DIR, "cache", "trees")
            )
        return cache

    def _codex_global_source_hash(self, descriptor: dict, *, for_write=False) -> str:
        source_root = descriptor.get("source_root", "")
        if not source_root or not os.path.exists(source_root):
            return ""
        return get_tree_sha256(source_root, None if for_write else self._get_tree_hash_cache())

    @staticmethod
    def _global_target_entry_name(descriptor: dict, target_id: str) -> str:
        return descriptor.get("target_entry_names", {}).get(
            target_id, descriptor.get("entry_name", "")
        )

    @staticmethod
    def _global_target_link_source(descriptor: dict, target_id: str) -> str:
        if target_id in GLOBAL_SKILL_TARGETS:
            return descriptor.get("target_adapter_paths", {}).get(
                target_id,
                descriptor.get("codex_link_source", "")
                if target_id == "codex" else "",
            )
        return descriptor.get("link_source", "")

    @staticmethod
    def _global_target_uses_adapter(descriptor: dict, target_id: str) -> bool:
        return target_id in GLOBAL_SKILL_TARGETS

    def _legacy_codex_global_target(self, descriptor: dict) -> str:
        return safe_child_path(
            self._legacy_codex_global_skills_dir(), descriptor["entry_name"]
        )

    def _is_managed_codex_source(self, path: str, descriptor: dict) -> bool:
        candidates = {
            descriptor.get("source", ""),
            descriptor.get("link_source", ""),
            descriptor.get("codex_link_source", ""),
            *descriptor.get("target_adapter_paths", {}).values(),
        }
        return any(
            candidate and self._same_real_path(path, candidate)
            for candidate in candidates
        )

    def _global_target_state(
        self,
        descriptor: dict,
        target_id: str,
        source_hash_getter=None,
    ) -> dict:
        definition = GLOBAL_SKILL_TARGETS.get(target_id, {})
        kind = definition.get("kind", "")
        available = self._global_skill_target_available(target_id)
        state = {
            "id": target_id,
            "label": definition.get("label", target_id),
            "kind": kind,
            "available": available,
            "enabled": False,
            "status": "disabled",
            "managed": False,
            "target": "",
            "requires_manual_install": kind == "export",
        }
        if not definition:
            state["status"] = "invalid"
            return state

        def current_source_hash() -> str:
            if source_hash_getter is not None:
                return source_hash_getter()
            return self._codex_global_source_hash(descriptor)

        if kind == "export":
            export_root = self._claude_desktop_export_root()
            entry_name = self._global_target_entry_name(descriptor, target_id)
            package_path = safe_child_path(
                export_root,
                f'{entry_name}.zip',
            )
            manifest_path = safe_child_path(
                export_root,
                f'{entry_name}.json',
            )
            if not package_path or not manifest_path:
                state["status"] = "invalid"
                return state
            state["target"] = package_path
            export_entries = self._batch_export_entries()
            if export_entries is not None:
                if f"{entry_name}.zip".casefold() not in export_entries:
                    return state
            elif not os.path.isfile(package_path):
                return state
            if not os.path.isfile(package_path):
                return state
            manifest = load_json_file(manifest_path, {})
            state.update({"enabled": True, "status": "enabled", "managed": True})
            if manifest.get("source_hash") != current_source_hash():
                state["status"] = "outdated"
            return state

        target_dir = self._batch_global_skill_target_dir(target_id)
        entry_name = self._global_target_entry_name(descriptor, target_id)
        target = safe_child_path(
            target_dir, entry_name
        )
        if not target:
            state["status"] = "invalid"
            return state
        state["target"] = target
        if not available and target_id != "codex":
            state["status"] = "unavailable"
            return state
        target_entries = self._batch_target_entries(target_id) if available else None
        if target_entries is not None and entry_name.casefold() not in target_entries:
            if target_id == "codex":
                legacy_entries = self._batch_legacy_codex_entries()
                if legacy_entries is not None and descriptor["entry_name"].casefold() not in legacy_entries:
                    if not available:
                        state["status"] = "unavailable"
                    return state
            else:
                return state
        if not os.path.lexists(target):
            if target_id == "codex":
                legacy_target = self._legacy_codex_global_target(descriptor)
                if (
                    legacy_target
                    and os.path.lexists(legacy_target)
                    and is_path_reparse_point(legacy_target)
                    and self._is_managed_codex_source(legacy_target, descriptor)
                ):
                    state.update({
                        "enabled": True,
                        "status": "legacy",
                        "managed": True,
                        "legacy_target": legacy_target,
                    })
            if not state["enabled"] and not available:
                state["status"] = "unavailable"
            return state
        expected_source = self._global_target_link_source(descriptor, target_id)
        if not self._same_real_path(target, expected_source):
            if (
                is_path_reparse_point(target)
                and self._is_managed_codex_source(target, descriptor)
            ):
                state.update({
                    "enabled": True,
                    "status": "legacy",
                    "managed": True,
                })
                return state
            state["status"] = "conflict"
            return state
        state.update({
            "enabled": True,
            "status": "enabled",
            "managed": is_path_reparse_point(target),
        })
        if self._global_target_uses_adapter(descriptor, target_id):
            manifest = load_json_file(
                os.path.join(expected_source, CODEX_ADAPTER_MANIFEST), {}
            )
            if manifest.get("source_hash") != current_source_hash():
                state["status"] = "outdated"
        return state

    def _codex_global_skill_state(self, filename: str, source="", virtual_parent="") -> dict:
        """Describe aggregate state across configured global Skill targets."""
        descriptor = self._codex_global_skill_descriptor(filename, source, virtual_parent)
        compatible = bool(descriptor)
        state = {
            "codex_global_compatible": compatible,
            "codex_global_enabled": False,
            "codex_global_status": "unsupported" if not compatible else "disabled",
            "codex_global_managed": False,
            "codex_global_target": "",
            "codex_global_entry_name": descriptor.get("entry_name", ""),
            "codex_global_adapted": bool(
                descriptor.get("adapted") or descriptor.get("codex_adapted")
            ),
            "global_target_states": [],
            "global_target_ids": self._configured_global_target_ids(),
        }
        if not compatible:
            return state

        source_hash = []

        def current_source_hash() -> str:
            if not source_hash:
                source_hash.append(self._codex_global_source_hash(descriptor))
            return source_hash[0]

        target_states = [
            self._global_target_state(
                descriptor,
                target_id,
                source_hash_getter=current_source_hash,
            )
            for target_id in GLOBAL_SKILL_TARGETS
        ]
        state["global_target_states"] = target_states
        state["codex_global_target"] = (
            target_states[0]["target"] if target_states else ""
        )
        enabled_targets = [target for target in target_states if target["enabled"]]
        if any(target["status"] == "outdated" for target in enabled_targets):
            aggregate = "outdated"
        elif enabled_targets:
            aggregate = "enabled"
        else:
            aggregate = "disabled"
        state.update({
            "codex_global_enabled": aggregate == "enabled",
            "codex_global_status": aggregate,
            "codex_global_managed": bool(enabled_targets) and all(
                target["managed"] for target in enabled_targets
            ),
        })
        return state
