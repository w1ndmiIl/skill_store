"""Library-scoped update metadata and reversible changes to managed files."""

import json
import os
from pathlib import Path
import time
import uuid
from zipfile import ZipFile, ZIP_DEFLATED

from skillhub.domain.global_targets import SKILL_LIBRARY_STATE_DIR
from skillhub.domain.skill_updates import valid_path
from .filesystem import atomic_write_bytes, is_path_reparse_point, safe_real_child_path
from .json_store import read_json


class UpdateStore:
    def __init__(self, root):
        self.root = Path(root)
        self.directory = self.root / SKILL_LIBRARY_STATE_DIR
        self.path = self.directory / "upstreams.json"
        if is_path_reparse_point(self.directory) or is_path_reparse_point(self.path):
            raise ValueError("unsafe_path")

    def load(self):
        return read_json(self.path, {"version": 1, "sources": {}, "checked_at": 0},
                         lambda data: isinstance(data, dict) and data.get("version") == 1
                         and isinstance(data.get("sources"), dict)
                         and all(isinstance(v, dict) and isinstance(v.get("url"), str)
                                 for v in data["sources"].values()))

    def save(self, state):
        content = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        atomic_write_bytes(str(self.path), content.encode())

    def names(self):
        if not self.root.is_dir():
            return []
        with os.scandir(self.root) as entries:
            return sorted([
                entry.name for entry in entries
                if not entry.name.startswith(".") and valid_path(entry.name)
                and not is_path_reparse_point(entry.path)
                and ((entry.is_file() and entry.name.lower().endswith(".md"))
                     or (entry.is_dir() and os.path.isfile(os.path.join(entry.path, "SKILL.md"))))
            ], key=str.casefold)

    def target(self, name):
        if not valid_path(name) or "/" in name or name.startswith("."):
            raise ValueError("unsafe_path")
        path = self.root / name
        if is_path_reparse_point(path):
            raise ValueError("unsafe_path")
        if (path.is_file() and name.lower().endswith(".md")) or (path / "SKILL.md").is_file():
            return path
        raise ValueError("missing_local")

    @staticmethod
    def member(target, relative):
        if not valid_path(relative):
            raise ValueError("unsafe_path")
        if target.is_file():
            if relative != "SKILL.md":
                raise ValueError("unsafe_path")
            return target
        path = target
        for part in relative.split("/"):
            path = path / part
            if is_path_reparse_point(path):
                raise ValueError("unsafe_path")
        return path

    def read(self, target, relative):
        path = self.member(target, relative)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def commit(self, name, state, installed, changes, register):
        """Back up exactly the touched paths, reverting all of them on failure."""
        target = self.target(name)
        backup_dir = safe_real_child_path(str(self.root), SKILL_LIBRARY_STATE_DIR + "/backups/updates")
        if not backup_dir:
            raise ValueError("unsafe_path")
        folder = Path(backup_dir)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = folder / f"{stamp}-{name[:60]}-{uuid.uuid4().hex[:8]}.zip"
        paths = {key: self.member(target, key) for key in changes}
        previous = state["sources"][name]
        existed = {}
        for key, path in paths.items():
            if path.exists() and not path.is_file():
                raise ValueError("unsafe_path")
            existed[key] = path.is_file()
        with ZipFile(backup, "x", compression=ZIP_DEFLATED) as archive:
            for key, path in paths.items():
                if existed[key]:
                    archive.write(path, name if target.is_file() else name + "/" + key)
            archive.writestr("UPDATE-MANIFEST.json", json.dumps({
                "name": name, "source": previous["url"], "from": previous.get("revision", ""),
                "to": installed["revision"], "added": [k for k in changes if not existed[k]],
            }, ensure_ascii=False))
        installed.update(backup=backup.name, updated_at=int(time.time()))
        applied = []
        try:
            for key, data in changes.items():
                path = paths[key]
                if data is None:
                    path.unlink()
                else:
                    atomic_write_bytes(str(path), data)
                applied.append(key)
            register(name)
            state["sources"][name] = installed
            self.save(state)
        except Exception:
            state["sources"][name] = previous
            with ZipFile(backup) as archive:
                for key in reversed(applied):
                    if existed[key]:
                        original = archive.read(name if target.is_file() else name + "/" + key)
                        atomic_write_bytes(str(paths[key]), original)
                    else:
                        paths[key].unlink(missing_ok=True)
            if applied:
                register(name)
            raise
