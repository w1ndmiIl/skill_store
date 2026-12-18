"""Small project entries that delegate execution to an intact local Skill."""

import hashlib
import json
import os

import yaml

from skillhub.domain.frontmatter import split_markdown_frontmatter_source
from .filesystem import get_file_md5, safe_real_child_path
from .skill_resources import walk_skill_resources


REFERENCE_MANIFEST = "skillhub-reference.json"
LARGE_SKILL_FILE_COUNT = 2000


def skill_inventory(root):
    files = []
    file_info = {}
    total_bytes = 0
    for directory, _dirs, names in walk_skill_resources(root):
        # The shared walker rejects reparse-point directories and files. Validate
        # each containing directory once instead of resolving every asset path.
        if not safe_real_child_path(root, os.path.relpath(directory, root)):
            raise OSError("Unsafe Skill resource directory")
        for name in names:
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, root).replace("\\", "/")
            files.append((relative, path))
            info = os.stat(path)
            total_bytes += info.st_size
            file_info[relative] = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)
    return {"files": sorted(files), "file_count": len(files), "total_bytes": total_bytes,
            "file_info": file_info}


def inventory_hash(inventory, cache=None):
    digest = hashlib.sha256()
    for relative, path in inventory["files"]:
        digest.update(json.dumps([relative, get_file_md5(path, cache)], ensure_ascii=False).encode("utf-8"))
        digest.update(b"\n")
        if cache is None:
            info = os.stat(path)
            if (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino) != inventory["file_info"][relative]:
                raise OSError("Shared Skill source changed while hashing; preview again")
    return digest.hexdigest()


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


def reference_sync_status(project, filename, record, manifest, cache=None):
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
        if not os.path.isfile(os.path.join(root, "SKILL.md")):
            return "out_of_sync"
        if inventory_hash(skill_inventory(root), cache) != record.get("source_hash"):
            return "out_of_sync"
    except OSError:
        return "out_of_sync"
    return "synced"
