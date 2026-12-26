"""One resource traversal contract shared by sync planning and status checks."""
import os
import stat


def _entry_is_reparse_point(entry) -> bool:
    if entry.is_symlink():
        return True
    # DirEntry exposes Windows reparse attributes from the directory listing,
    # including junctions. Avoid a new path lookup for every resource.
    try:
        attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return True
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def walk_skill_resources(root):
    pending = [root]
    while pending:
        directory = pending.pop()
        dirs = []
        files = []
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    name = entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if (
                            not name.startswith(".git")
                            and name not in ("__pycache__", "__MACOSX")
                            and not _entry_is_reparse_point(entry)
                        ):
                            dirs.append(name)
                    elif entry.is_file(follow_symlinks=False):
                        if not name.endswith(".pyc") and not _entry_is_reparse_point(entry):
                            files.append(name)
        except OSError:
            continue
        dirs.sort()
        files.sort()
        yield directory, dirs, files
        for name in reversed(dirs):
            pending.append(os.path.join(directory, name))
