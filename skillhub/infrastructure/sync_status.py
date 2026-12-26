"""Read-only project synchronization status evaluation."""

import os
from .skill_resources import walk_skill_resources

from skillhub.infrastructure.filesystem import (
    get_file_md5,
    normalize_relative_path,
    safe_real_child_path,
)


SYNC_STATE_DIR = os.path.join(".agent", ".skill-hub")
SYNC_MANIFEST_NAME = "manifest.json"
SYNC_LAST_TRANSACTION_NAME = "last-transaction.json"

def _walk_source_entries(src_dir: str, walk_cache: dict = None) -> list:
    if walk_cache is not None:
        key = os.path.normcase(os.path.abspath(src_dir))
        cached = walk_cache.get(key)
        if cached is not None:
            return cached
    entries = []
    for root, _dirs, files in walk_skill_resources(src_dir):
        folder = os.path.relpath(root, src_dir)
        for f in files:
            rel_path = f if folder == "." else os.path.join(folder, f)
            entries.append((os.path.join(root, f), rel_path, f))
    if walk_cache is not None:
        walk_cache[key] = entries
    return entries


def existing_standard_resources(source_root, project_path, base):
    """Only visit source branches also present in a disabled project's copy.

    A shared entry may own just a handful of files out of thousands. Filter
    candidates by directory listing, retaining the normal per-target safety and
    ownership checks in the planner for every file that actually exists.
    """
    for root, dirs, files in walk_skill_resources(source_root):
        folder = os.path.relpath(root, source_root)
        parent = base if folder == "." else os.path.join(base, folder)
        destination = safe_real_child_path(project_path, parent)
        if not destination:
            dirs.clear()
            continue
        try:
            with os.scandir(destination) as entries:
                present = {os.path.normcase(entry.name) for entry in entries}
        except (FileNotFoundError, NotADirectoryError):
            dirs.clear()
            continue
        except OSError:
            # Fall back to the per-file checks if we cannot list the directory.
            pass
        else:
            dirs[:] = [d for d in dirs if os.path.normcase(d) in present]
            files = [f for f in files if os.path.normcase(f) in present]
        for name in files:
            yield os.path.join(parent, name), os.path.join(root, name)


def check_dir_sync_status(
    src_dir: str,
    dst_root: str,
    skills_dir: str = None,
    md5_cache: dict = None,
    standard_skill: bool = False,
    ignored_relative_paths: set = None,
    walk_cache: dict = None,
    managed_paths: dict = None,
) -> str:
    """
    Check the synchronization status of a folder skill in a project.
    When skills_dir is provided, a destination file that doesn't match the folder's
    bundled copy is also checked against the standalone global skill file — if it
    matches the standalone version, it is counted as matched because standalone
    file skills take precedence over folder-bundled copies during sync.
    Returns:
      "synced": all files in src_dir exist in dst_root and have matching MD5s.
      "out_of_sync": at least one file exists in dst_root but has mismatched MD5 or some files are missing.
      "unloaded": none of the files in src_dir exist in dst_root.
    """
    total_files = 0
    matched_files = 0
    missing_files = 0

    destination_root = (
        os.path.join(dst_root, ".agent", "skills", os.path.basename(src_dir))
        if standard_skill
        else dst_root
    )
    if standard_skill and not os.path.isdir(destination_root):
        return "unloaded"
    obsolete = {}
    if standard_skill and managed_paths:
        prefix = ".agent/skills/" + os.path.basename(src_dir).casefold() + "/"
        obsolete = {normalize_relative_path(path).casefold(): path for path in managed_paths}
    ignored = {
        normalize_relative_path(path).lower()
        for path in (ignored_relative_paths or set())
    }
    for src_file, rel_path, f in _walk_source_entries(src_dir, walk_cache):
        if normalize_relative_path(rel_path).lower() in ignored:
            continue

        # Skip checking root README.md and AGENTS.md to avoid constant out-of-sync status
        if not standard_skill and rel_path.lower() in ("readme.md", "agents.md"):
            continue

        total_files += 1
        if obsolete:
            obsolete.pop(prefix + normalize_relative_path(rel_path).casefold(), None)
        dst_file = os.path.join(destination_root, rel_path)

        if os.path.exists(dst_file):
            if get_file_md5(src_file, md5_cache) == get_file_md5(dst_file, md5_cache):
                matched_files += 1
            elif (
                not standard_skill
                and skills_dir
                and _matches_standalone_skill(skills_dir, f, dst_file, md5_cache)
            ):
                # The project file matches the standalone global skill version
                # (which takes precedence over the folder-bundled copy during sync).
                matched_files += 1
            else:
                return "out_of_sync"
        else:
            missing_files += 1
        if matched_files > 0 and missing_files > 0:
            return "out_of_sync"

    if total_files == 0:
        return "unloaded"
    if matched_files == total_files:
        # A source deletion leaves a pending removal only for a managed copy.
        # Unrelated project-local resources never make a Skill stale.
        for relative in obsolete.values():
            target = safe_real_child_path(dst_root, relative)
            if target and os.path.isfile(target):
                return "out_of_sync"
        return "synced"
    return "unloaded"

def _matches_standalone_skill(skills_dir: str, filename: str, dst_file: str, md5_cache: dict = None) -> bool:
    """Return True if dst_file's MD5 matches the standalone file skills_dir/filename."""
    standalone = os.path.join(skills_dir, filename)
    if not os.path.isfile(standalone):
        return False
    return get_file_md5(standalone, md5_cache) == get_file_md5(dst_file, md5_cache)
