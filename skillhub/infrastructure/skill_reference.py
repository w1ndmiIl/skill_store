"""Small project entries that delegate execution to an intact local Skill."""

from collections import OrderedDict
import hashlib
import json
import os
import threading
import time

import yaml

from skillhub.domain.frontmatter import split_markdown_frontmatter_source
from skillhub.domain.global_targets import SKILL_LIBRARY_STATE_DIR
from .asset_reads import ordered_asset_batches
from .filesystem import FileHashCache, atomic_write_bytes, get_file_md5, load_json_file, safe_real_child_path
from .skill_resources import walk_skill_resources


REFERENCE_MANIFEST = "skillhub-reference.json"
LARGE_SKILL_FILE_COUNT = 2000


class ProjectHashCache(FileHashCache):
    """Keep large shared packages separate from individually managed project files."""

    MAX_ASSETS = 64_000
    DISK_THRESHOLD = 512
    MAX_AGE = 3600

    def __init__(self, library=""):
        super().__init__()
        self.library = os.path.normcase(os.path.abspath(library)) if library else ""
        self.packages = OrderedDict()
        self.asset_count = 0

    def _disk_path(self, root):
        if not self.library or os.path.dirname(root) != self.library:
            return ""
        filename = hashlib.blake2s(os.fsencode(root), digest_size=16).hexdigest() + ".json"
        return safe_real_child_path(self.library, os.path.join(
            SKILL_LIBRARY_STATE_DIR, "cache", "references", filename))

    def lookup(self, root):
        now = time.time()
        with self.lock:
            package = self.packages.get(root)
            if package and now - self.MAX_AGE < package[3] <= now:
                self.packages.move_to_end(root)
                return package

        # Only read-side callers have a cache. Match every saved digest to this
        # scan's current path and stat signature, including after a restart.
        path = self._disk_path(root)
        saved = load_json_file(path, {}) if path else {}
        if isinstance(saved, dict):
            checked = saved.get("checked_at")
            assets = saved.get("assets")
            if (isinstance(checked, (int, float)) and now - self.MAX_AGE < checked <= now
                    and isinstance(assets, dict) and len(assets) <= self.MAX_ASSETS):
                info, hashes = {}, {}
                for name, record in assets.items():
                    if (isinstance(record, list) and len(record) == 5
                            and isinstance(record[-1], str) and len(record[-1]) == 32
                            and all(c in "0123456789abcdef" for c in record[-1])):
                        info[name], hashes[name] = tuple(record[:4]), record[-1]
                return info, hashes, None, checked
        return {}, {}, None, now

    def remember(self, root, info, hashes, result, checked, *, persist):
        if len(info) > self.MAX_ASSETS:
            return
        with self.lock:
            if root in self.packages:
                self.asset_count -= len(self.packages.pop(root)[0])
            while self.asset_count + len(info) > self.MAX_ASSETS:
                _, old = self.packages.popitem(last=False)
                self.asset_count -= len(old[0])
            self.packages[root] = info, hashes, result, checked
            self.asset_count += len(info)
        path = self._disk_path(root) if persist and len(info) >= self.DISK_THRESHOLD else ""
        if path:
            assets = {name: [*signature, hashes[name]] for name, signature in info.items()}
            content = json.dumps({"checked_at": checked, "assets": assets}, separators=(",", ":"))
            try:
                atomic_write_bytes(path, content.encode("ascii"))
            except OSError:
                pass  # Status queries also work with a read-only library.


def skill_inventory(root):
    # Resolve the package root once per scan. Some illustration packages have
    # over a thousand small directories, each requiring its own Windows lookup.
    resolved_root = os.path.normcase(os.path.realpath(root))
    child_prefix = resolved_root.rstrip(os.sep) + os.sep

    def inspect_directories(batch):
        entries = []
        for directory, _dirs, names in batch:
            resolved = os.path.normcase(os.path.realpath(directory))
            if resolved != resolved_root and not resolved.startswith(child_prefix):
                raise OSError("Unsafe Skill resource directory")
            folder = os.path.relpath(directory, root)
            prefix = "" if folder == "." else folder.replace("\\", "/") + "/"
            for name in names:
                path = os.path.join(directory, name)
                relative = prefix + name.replace("\\", "/")
                info = os.stat(path)
                signature = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)
                entries.append((relative, path, signature))
        return entries

    files = []
    file_info = {}
    total_bytes = 0
    batches = ordered_asset_batches(walk_skill_resources(root), inspect_directories,
                                    batch_size=8, min_items=48)
    for batch in batches:
        for relative, path, signature in batch:
            files.append((relative, path))
            file_info[relative] = signature
            total_bytes += signature[2]
    return {"root": os.path.normcase(os.path.abspath(root)), "files": sorted(files),
            "file_count": len(files), "total_bytes": total_bytes, "file_info": file_info}


def inventory_hash(inventory, cache=None):
    # Every invocation receives a fresh tree scan, including nested additions,
    # deletions and replacements. Apply passes no cache and re-reads every asset.
    snapshots = cache if isinstance(cache, ProjectHashCache) else None
    current = inventory["file_info"]
    updated = {}
    if snapshots:
        previous, hashes, result, checked = snapshots.lookup(inventory["root"])
        if result is not None and previous == current:
            return result
        updated = {name: hashes[name] for name, info in current.items() if previous.get(name) == info}

    def read_batch(batch):
        values = []
        for relative, path in batch:
            value = get_file_md5(path, None if snapshots else cache)
            if snapshots or cache is None:
                info = os.stat(path)
                signature = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)
                if signature != current[relative]:
                    raise OSError("Shared Skill source changed while hashing; preview again")
            values.append((relative, value))
        return values

    missing = (item for item in inventory["files"] if item[0] not in updated)
    if snapshots or cache is None:
        for values in ordered_asset_batches(missing, read_batch):
            updated.update(values)
    else:
        # Legacy caller-provided dict caches are single-threaded.
        updated.update(read_batch(missing))
    digest = hashlib.sha256()
    for relative, _ in inventory["files"]:
        digest.update(json.dumps([relative, updated[relative]], ensure_ascii=False).encode("utf-8"))
        digest.update(b"\n")
    result = digest.hexdigest()
    if snapshots:
        snapshots.remember(inventory["root"], current, updated, result, checked, persist=previous != current)
    return result


def build_skill_reference(root, inventory, hash_cache=None):
    if os.path.exists(os.path.join(root, REFERENCE_MANIFEST)):
        raise ValueError("This is already a shared entry; use the original complete Skill as the source")
    entry = safe_real_child_path(root, "SKILL.md")
    with open(entry, encoding="utf-8-sig") as handle:
        original = handle.read()
    raw, _body, valid = split_markdown_frontmatter_source(original)
    try:
        metadata = yaml.safe_load(raw) if valid else {}
    except yaml.YAMLError as error:
        raise ValueError("Skill reference requires valid frontmatter") from error
    if not isinstance(metadata, dict):
        raise ValueError("Skill reference requires valid frontmatter")
    extra = metadata.get("metadata", {})
    version = str((extra.get("version") if isinstance(extra, dict) else "") or metadata.get("version") or "unspecified")
    record = {
        "version": 1,
        "source_root": os.path.abspath(root),
        "source_entry": os.path.abspath(entry),
        "source_version": version,
        "source_hash": inventory_hash(inventory, hash_cache),
        "file_count": inventory["file_count"],
        "total_bytes": inventory["total_bytes"],
    }
    # Preserve discovery metadata, but execute the original body in its original
    # directory. Copying scripts without their resource tree breaks relative paths.
    content = "---\n" + raw.rstrip("\r\n") + "\n---\n\n"
    content += "# SkillHub 共享 Skill 入口 / Shared Skill entry\n\n"
    content += "本项目仅保存调用入口和来源清单，完整 Skill、脚本、文档、模板及资源集中保存在下方目录。\n"
    content += "This project contains an entry and source manifest. The complete Skill and its resources remain in the source directory.\n\n"
    content += "完整 Skill 目录 / Complete Skill directory:\n\n    " + json.dumps(record["source_root"], ensure_ascii=False) + "\n\n"
    content += "完整入口 / Original entry:\n\n    " + json.dumps(record["source_entry"], ensure_ascii=False) + "\n\n"
    content += "来源版本 / Source version: " + json.dumps(version, ensure_ascii=False) + "\n\n"
    content += "1. 使用前先读取上述原始 SKILL.md，以原始文档作为完整执行依据。\n"
    content += "   Before use, read the original SKILL.md above and follow its complete workflow.\n"
    content += "2. 将 SKILL_DIR 等运行根目录设为上述完整 Skill 目录；脚本、相对链接和资源均从该目录解析。\n"
    content += "   Use the complete source directory as SKILL_DIR and resolve scripts, relative links and resources there, rather than beside this entry.\n"
    content += "3. 不要修改共享源文件；工作产物写入当前项目。需要的素材可由原 Skill 按需复制进项目。\n"
    content += "   Keep shared source files unchanged. Write outputs to this project; copy selected assets only as required by the original workflow.\n"
    content += "4. 来源不可访问时停止并提示恢复技能库位置；源版本变化后先在 SkillHub 重新预览同步。\n"
    content += "   If the source is unavailable, stop and restore its location. Review synchronization after the source changes.\n\n"
    content += "来源完整性记录 / Source fingerprint: `" + record["source_hash"] + "`\n"
    return content, record


class ReferenceSources:
    """Share one source scan per root within a single project-list request."""

    def __init__(self, cache):
        self.cache = cache
        self.locks = {}
        self.hashes = {}

    def digest(self, root):
        key = os.path.normcase(os.path.abspath(root))
        with self.locks.setdefault(key, threading.Lock()):
            if key not in self.hashes:
                if not os.path.isfile(os.path.join(root, "SKILL.md")):
                    raise FileNotFoundError(root)
                self.hashes[key] = inventory_hash(skill_inventory(root), self.cache)
            return self.hashes[key]


def reference_sync_status(project, filename, record, manifest, cache=None, *, sources=None, owned=None):
    if owned is None:
        owned = {path: item for path, item in manifest.get("files", {}).items() if item.get("owner") == filename}
    if not owned:
        return "out_of_sync"
    present = 0
    for relative, item in owned.items():
        target = safe_real_child_path(project, relative)
        if not target or not os.path.isfile(target):
            continue
        present += 1
        if get_file_md5(target, cache) != item.get("hash"):
            return "out_of_sync"
    if not present:
        return "unloaded"
    if present != len(owned):
        return "out_of_sync"
    root = record.get("source_root", "")
    try:
        if (sources or ReferenceSources(cache)).digest(root) != record.get("source_hash"):
            return "out_of_sync"
    except OSError:
        return "out_of_sync"
    return "synced"
