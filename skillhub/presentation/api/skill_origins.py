"""Local provenance labels. A local edit does not erase the way a skill arrived."""
import os
import re

from skillhub.domain.global_targets import SKILL_LIBRARY_STATE_DIR
from skillhub.domain.skill_updates import parse_source
from skillhub.infrastructure.filesystem import atomic_write_json, load_json_file, safe_real_child_path
from skillhub.infrastructure.json_store import file_lock, read_json, write_json
from skillhub.infrastructure.transactions import capture_files
from skillhub.infrastructure.update_store import UpdateStore

ORIGINS = ("personal", "online", "unknown")


def registered_origin(source, previous=None):
    if source in ("created", "ai-generated", "agent-created"):
        return "personal"
    if source in ("agent-remote-install", "skillhub-catalog", "upstream-update", "remote-collection"):
        return "online"
    if not previous:
        return ""
    return previous.get("origin") or registered_origin(previous.get("source"))


def _valid_labels(data):
    return (isinstance(data, dict) and data.get("version") == 1
            and all(isinstance(data.get(group, {}), dict)
                    and all(value in ORIGINS for value in data.get(group, {}).values())
                    for group in ("identified", "overrides")))


def _has_package_source(folder):
    for filename in ("_meta.json", "DOWNLOAD_INFO.json"):
        path = os.path.join(folder, filename)
        if not os.path.isfile(path) or not safe_real_child_path(folder, filename):
            continue
        metadata = load_json_file(path, {})
        if not isinstance(metadata, dict):
            continue
        if filename == "_meta.json" and metadata.get("slug") and metadata.get("ownerId"):
            return True
        if (re.fullmatch(r"[\w.-]+/[\w.-]+", str(metadata.get("Repository", "")))
                and metadata.get("Commit")):
            return True
    return False


class SkillOriginsMixin:
    def _origin_labels_path(self):
        return safe_real_child_path(self.skills_dir, os.path.join(SKILL_LIBRARY_STATE_DIR, "skill-origins.json"))

    def _tracking_lock(self):
        # Match the updater's lock order before moving entries to or from trash.
        return file_lock(os.path.join(self.skills_dir, SKILL_LIBRARY_STATE_DIR, "upstreams.json"))

    def _move_skill_tracking(self, name, trash, snapshot, *, restore=False):
        """Keep update links and manual labels with the original, even if a name is reused."""
        archived = os.path.join(trash, ".skill-tracking.json")
        if restore and not os.path.isfile(archived):
            return  # Trash created by a previous version.
        store = UpdateStore(self.skills_dir)
        labels_path = self._origin_labels_path()
        if not labels_path:
            raise ValueError("Invalid origin metadata path")
        labels = read_json(labels_path, {"version": 1}, _valid_labels)
        updates = store.load()
        if restore:
            tracking = read_json(archived, {}, _valid_labels)
        else:
            tracking = {"version": 1}
            for group in ("identified", "overrides"):
                tracking[group] = {key: value for key, value in labels.get(group, {}).items()
                                   if key == name or key.startswith(name + "::")}
            if name in updates["sources"]:
                tracking["upstream"] = updates["sources"][name]
            if any(tracking.get(group) for group in ("upstream", "identified", "overrides")):
                atomic_write_json(archived, tracking)

        if tracking.get("identified") or tracking.get("overrides"):
            snapshot.update(capture_files([labels_path]))
            for group in ("identified", "overrides"):
                for key, value in tracking.get(group, {}).items():
                    if key != name and not key.startswith(name + "::"):
                        raise ValueError("Invalid origin metadata")
                    if restore:
                        labels.setdefault(group, {})[key] = value
                    else:
                        labels[group].pop(key, None)
            atomic_write_json(labels_path, labels)
        if tracking.get("upstream"):
            snapshot.update(capture_files([str(store.path)]))
            if restore:
                updates["sources"][name] = tracking["upstream"]
            else:
                updates["sources"].pop(name, None)
            store.save(updates)
        self._origin_cache = None

    def _origin_snapshot(self):
        """Load small labels once per listing, never read a package tree for a label."""
        paths = (self._origin_labels_path(), self._library_index_path(),
                 safe_real_child_path(self.skills_dir, os.path.join(SKILL_LIBRARY_STATE_DIR, "upstreams.json")))
        key = tuple((path, self._path_stat_signature(path)) for path in paths)
        old = getattr(self, "_origin_cache", None)
        if old and old[0] == key:
            return old[1]
        labels, index, sources = [load_json_file(path, {}) if path else {} for path in paths]
        known, references = {}, {}
        if isinstance(sources, dict) and isinstance(sources.get("sources"), dict):
            for name, entry in sources["sources"].items():
                try:
                    source = parse_source(entry.get("url") if isinstance(entry, dict) else None)
                except ValueError:
                    continue
                known[name] = "online"
                platform = "SkillHub" if source.kind == "catalog" else "GitHub"
                references[name] = f"{platform} · {source.repo}"
        if _valid_labels(labels):
            known.update(labels.get("identified", {}))
        if isinstance(index, dict) and isinstance(index.get("entries"), dict):
            for name, entry in index["entries"].items():
                if not isinstance(entry, dict):
                    continue
                origin = registered_origin(None, entry)
                if origin in ORIGINS:
                    known[name] = origin
        if _valid_labels(labels):
            known.update(labels.get("overrides", {}))
        self._origin_cache = key, (known, references)
        return known, references

    def _attach_skill_origins(self, skills):
        known, references = self._origin_snapshot()
        parents = {}
        for skill in skills:
            name = skill["filename"]
            parent = skill.get("virtual_parent")
            origin = known.get(name)
            if not origin and parent:
                origin = parents.get(parent) or known.get(parent)
            if not origin and skill.get("folder_kind") == "standard":
                if _has_package_source(os.path.join(self.skills_dir, name)):
                    origin = "online"
            skill["origin"] = parents[name] = origin or "unknown"
            # The linked update repository is independent of a hand-corrected label.
            reference = references.get(name) or references.get(parent)
            if reference:
                skill["update_source"] = reference

    def set_skill_origin(self, filename, origin):
        """Store a user correction without modifying the skill or its update URL."""
        if not isinstance(filename, str) or not filename or origin not in (*ORIGINS, "auto"):
            return {"error": "Invalid skill origin"}
        with file_lock(self.skills_dir):
            virtual = self._resolve_virtual_skill(filename)
            if not virtual:
                if (filename.startswith(".") or filename != os.path.basename(filename)
                        or "/" in filename or "\\" in filename):
                    return {"error": "Invalid skill"}
                path = safe_real_child_path(self.skills_dir, filename)
                if not path or not (os.path.isdir(path) or (path.lower().endswith(".md") and os.path.isfile(path))):
                    return {"error": "Skill not found"}
            path = self._origin_labels_path()
            if not path:
                return {"error": "Invalid origin metadata path"}
            try:
                data = read_json(path, {"version": 1}, _valid_labels)
                overrides = data.setdefault("overrides", {})
                if origin == "auto":
                    overrides.pop(filename, None)
                else:
                    overrides[filename] = origin
                write_json(path, data, _valid_labels)
            except (OSError, ValueError) as error:
                return {"error": str(error)}
            self._origin_cache = None
            if any(item.get("bundle_parent") == filename for item in self._load_skill_collections()["collections"]):
                return {"ok": True}
            skill = {"filename": filename, "virtual_parent": virtual.get("parent")}
            if not virtual and os.path.isdir(os.path.join(self.skills_dir, filename)):
                skill["folder_kind"] = "standard"
            self._attach_skill_origins([skill])
            return {"ok": True, "origin": skill["origin"]}
