"""Filesystem safety, hashing, and atomic persistence primitives."""

import hashlib
import json
import os
import shutil
import stat
import uuid
import threading
import time

from skillhub.domain.naming import normalize_relative_path
from .asset_reads import ordered_asset_batches


def get_file_md5(file_path: str, cache: dict = None) -> str:
    if isinstance(cache, FileHashCache):
        return cache.md5(file_path)
    if not os.path.isfile(file_path):
        return ""
    if cache is not None:
        cache_key = os.path.normcase(os.path.abspath(file_path))
        if cache_key in cache:
            return cache[cache_key]
    digest = hashlib.md5()
    # Most Skill assets are tiny. Avoid a fresh megabyte allocation for each read.
    with open(file_path, "rb") as handle:
        while chunk := handle.read(64 * 1024):
            digest.update(chunk)
    value = digest.hexdigest()
    if cache is not None:
        cache[cache_key] = value
    return value


class FileHashCache:
    """Status-query cache; writes and reviewed sync plans always hash afresh."""
    def __init__(self):
        self.entries = {}
        self.lock = threading.RLock()

    def md5(self, path):
        key = os.path.normcase(os.path.abspath(path))
        try:
            before = os.stat(path)
        except FileNotFoundError:
            return ""
        if not stat.S_ISREG(before.st_mode):
            return ""
        signature = (before.st_mtime_ns, before.st_ctime_ns, before.st_size, before.st_ino)
        with self.lock:
            old = self.entries.get(key)
            if old and old[0] == signature:
                return old[1]
        digest = get_file_md5(path)
        try:
            after = os.stat(path)
        except FileNotFoundError:
            return ""
        if signature == (after.st_mtime_ns, after.st_ctime_ns, after.st_size, after.st_ino):
            with self.lock:
                if len(self.entries) >= 20000:
                    self.entries.clear()
                self.entries[key] = (signature, digest)
        return digest


def get_bytes_md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def atomic_write_bytes(path: str, data: bytes):
    """Write bytes beside the destination and atomically replace it."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    temp_path = f"{path}.tmp-{uuid.uuid4().hex}"
    try:
        with open(temp_path, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def atomic_write_text(path: str, content: str):
    atomic_write_bytes(path, content.encode("utf-8"))


def atomic_write_json(path: str, value):
    content = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, content)


def atomic_copy_file(source: str, destination: str):
    os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
    temp_path = f"{destination}.tmp-{uuid.uuid4().hex}"
    try:
        shutil.copy2(source, temp_path)
        os.replace(temp_path, destination)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def load_json_file(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return default


def safe_child_path(root: str, child: str) -> str:
    """Resolve child under root and reject path traversal or absolute paths."""
    if not child or os.path.isabs(child):
        return ""
    root_abs = os.path.abspath(root)
    target = os.path.abspath(os.path.join(root_abs, child))
    try:
        if os.path.commonpath([root_abs, target]) != root_abs:
            return ""
    except ValueError:
        return ""
    return target


def safe_real_child_path(root: str, relative_path: str) -> str:
    """Resolve a relative path while rejecting traversal and symlink escapes."""
    target = safe_child_path(root, relative_path)
    if not target:
        return ""
    root_real = os.path.normcase(os.path.realpath(root))
    target_real = os.path.normcase(os.path.realpath(target))
    try:
        if os.path.commonpath([root_real, target_real]) != root_real:
            return ""
    except ValueError:
        return ""
    return target


def paths_overlap(first: str, second: str) -> bool:
    """Return whether either resolved path contains the other."""
    first_real = os.path.normcase(os.path.realpath(os.path.abspath(first)))
    second_real = os.path.normcase(os.path.realpath(os.path.abspath(second)))
    try:
        common = os.path.commonpath([first_real, second_real])
    except ValueError:
        return False
    return common in (first_real, second_real)


def is_path_reparse_point(path: str) -> bool:
    """Detect symlinks and Windows junction/reparse-point entries."""
    if os.path.islink(path):
        return True
    is_junction = getattr(os.path, "isjunction", None)
    if is_junction and is_junction(path):
        return True
    try:
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _python_bytecode(prefix, filename):
    """Only ignore interpreter output in its usual cache directory for library inspections."""
    return (filename.endswith(".pyc") and
            (prefix == "__pycache__/" or prefix.endswith("/__pycache__/")))


class TreeHashCache:
    """Stat-validated digests for read-only status queries, never write approvals."""

    # Share large-tree results across launches. A bounded lifetime also covers
    # tools that rewrite a file in place and restore its exact timestamps.
    DISK_THRESHOLD = 512
    MAX_AGE = 3600
    # Inspections still compare the full file list and stat signatures on every
    # visit. Unchanged large libraries need a content reread at most once a day.
    INSPECTION_MAX_AGE = 24 * 3600

    def __init__(self, library="", cache_directory=""):
        self.entries = {}
        self.lock = threading.RLock()
        self.library = os.path.normcase(os.path.abspath(library)) if library else ""
        self.cache_directory = cache_directory

    @staticmethod
    def _tree_signature(path: str, *, ignore_bytecode=False):
        try:
            root = os.stat(path)
            if stat.S_ISREG(root.st_mode):
                return (("file", root.st_mtime_ns, root.st_ctime_ns, root.st_size, root.st_ino),)
            if not stat.S_ISDIR(root.st_mode):
                return None
            signature = []
            pending = [(path, "", root)]
            while pending:
                current, prefix, info = pending.pop()
                # On Windows DirEntry.stat may omit the inode. A directory
                # timestamp also catches replacements that preserve file times.
                with os.scandir(current) as it:
                    entries = sorted(it, key=lambda entry: entry.name)
                if (ignore_bytecode and prefix.endswith("__pycache__/")
                        and all(_python_bytecode(prefix, e.name) and e.is_file() for e in entries)):
                    # Creating a new cache file changes the directory timestamp.
                    signature.append((prefix,))
                    continue
                signature.append((prefix, info.st_mtime_ns, info.st_ctime_ns, info.st_ino))
                for entry in entries:
                    relative = prefix + entry.name
                    if entry.is_dir():
                        if entry.name != "__MACOSX" and not entry.is_symlink():
                            pending.append((entry.path, relative + "/", entry.stat()))
                    elif entry.is_file():
                        if ignore_bytecode and _python_bytecode(prefix, entry.name):
                            continue
                        st = entry.stat()
                        signature.append((relative, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino))
            return tuple(signature)
        except OSError:
            return None

    def _disk_entry(self, key, signature):
        if (len(signature) < self.DISK_THRESHOLD or not self.cache_directory
                or os.path.dirname(key) != self.library):
            return "", ""
        filename = hashlib.blake2s(os.fsencode(key), digest_size=16).hexdigest() + ".json"
        path = safe_real_child_path(self.library, os.path.join(self.cache_directory, filename))
        payload = json.dumps(signature, separators=(",", ":")).encode("ascii")
        return path, hashlib.blake2s(payload, digest_size=16).hexdigest()

    def _remember(self, key, signature, digest, checked_at):
        with self.lock:
            if len(self.entries) >= 5000:
                self.entries.clear()
            self.entries[key] = (signature, digest, checked_at)

    def sha256(self, path: str, *, fresh=False, ignore_bytecode=False) -> str:
        key = os.path.normcase(os.path.abspath(path))
        before = self._tree_signature(path, ignore_bytecode=ignore_bytecode)
        if before is None:
            return ""
        # Keep scan and publication digests separate when they may cover different files.
        if ignore_bytecode and any(row[0].endswith("__pycache__/") for row in before):
            key += ":inspection"
        max_age = self.INSPECTION_MAX_AGE if ignore_bytecode and len(before) >= self.DISK_THRESHOLD else self.MAX_AGE
        now = time.time()
        with self.lock:
            old = self.entries.get(key)
            if not fresh and old and old[0] == before and 0 <= now - old[2] < max_age:
                return old[1]
        cache_path, fingerprint = self._disk_entry(key, before)
        if cache_path and not fresh:
            saved = load_json_file(cache_path, {})
            if isinstance(saved, dict) and saved.get("signature") == fingerprint:
                digest = saved.get("hash")
                checked_at = saved.get("checked_at")
                if (isinstance(digest, str) and len(digest) == 64
                        and all(c in "0123456789abcdef" for c in digest)
                        and isinstance(checked_at, (int, float))
                        and now - max_age < checked_at <= now):
                    self._remember(key, before, digest, checked_at)
                    return digest
        digest = get_tree_sha256(path, ignore_bytecode=True) if ignore_bytecode else get_tree_sha256(path)
        if self._tree_signature(path, ignore_bytecode=ignore_bytecode) == before:
            self._remember(key, before, digest, now)
            if cache_path:
                try:
                    atomic_write_json(cache_path, {
                        "signature": fingerprint, "hash": digest, "checked_at": now,
                    })
                except OSError:
                    pass  # Read-only libraries still benefit from the in-memory cache.
        return digest


_PREFETCH_BYTES = 512 * 1024


def _tree_files(path, *, ignore_bytecode=False):
    """Keep the historical manifest order: sorted files, then sorted subtrees."""
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(item for item in dirs if item != "__MACOSX")
        relative_dir = os.path.relpath(root, path)
        prefix = "" if relative_dir == "." else normalize_relative_path(relative_dir) + "/"
        for filename in sorted(files):
            if ignore_bytecode and _python_bytecode(prefix, filename):
                continue
            relative = normalize_relative_path(prefix + filename).encode("utf-8")
            yield relative, os.path.join(root, filename)


def _prefetch_tree_files(batch):
    results = []
    remaining = _PREFETCH_BYTES
    for relative, filename in batch:
        data = None
        size = os.path.getsize(filename)
        if size <= remaining:
            with open(filename, "rb") as handle:
                # A file may grow between stat and open. Limit the read too.
                chunk = handle.read(size + 1)
                if len(chunk) <= size:
                    data = chunk
                    remaining -= len(chunk)
        results.append((relative, filename, data))
    return results


def get_tree_sha256(path: str, cache=None, *, ignore_bytecode=False) -> str:
    if isinstance(cache, TreeHashCache):
        return cache.sha256(path, ignore_bytecode=ignore_bytecode)
    digest = hashlib.sha256()
    # Individual files and oversized assets are always streamed.
    buffer = memoryview(bytearray(128 * 1024))

    def update_file(filename):
        with open(filename, "rb", buffering=0) as handle:
            while size := handle.readinto(buffer):
                digest.update(buffer[:size])

    if os.path.isfile(path):
        update_file(path)
        return digest.hexdigest()
    # Share 512 KiB among each batch's files so medium images can be read
    # concurrently with tiny assets. Keep ordered reads bounded to 16 batches.
    files = _tree_files(path, ignore_bytecode=ignore_bytecode)
    for batch in ordered_asset_batches(files, _prefetch_tree_files, batch_size=8):
        for relative, filename, data in batch:
            digest.update(relative)
            if data is None:
                update_file(filename)
            else:
                digest.update(data)
    return digest.hexdigest()
