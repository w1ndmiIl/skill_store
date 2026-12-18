"""Central ZIP undo archives with verified legacy-project history migration."""

from contextlib import contextmanager
import hashlib
import os
import re
import uuid
import zipfile

from skillhub.settings import USER_DATA_DIR
from .filesystem import atomic_write_json, is_path_reparse_point, load_json_file, safe_real_child_path


def central_backup_base(project):
    identity = os.path.normcase(os.path.realpath(project)).encode("utf-8")
    result = safe_real_child_path(USER_DATA_DIR, os.path.join("project-sync-backups", hashlib.sha256(identity).hexdigest()[:24]))
    if not result:
        raise OSError("Unsafe central backup directory")
    return result


def locate_backup(paths, transaction_id):
    if not re.fullmatch(r"[0-9a-f]{32}", str(transaction_id)):
        return ""
    for base in (paths["backups"], paths.get("legacy_backups", "")):
        root = safe_real_child_path(base, transaction_id) if base else ""
        if root and os.path.isfile(os.path.join(root, "transaction.json")):
            return root
    return ""


class BackupWriter:
    def __init__(self, root):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self.archive = zipfile.ZipFile(os.path.join(root, "files.zip"), "x", zipfile.ZIP_DEFLATED, compresslevel=1)

    def save(self, source, name, expected_hash):
        digest = hashlib.md5()
        with open(source, "rb") as incoming, self.archive.open(name, "w") as outgoing:
            for chunk in iter(lambda: incoming.read(1024 * 1024), b""):
                digest.update(chunk)
                outgoing.write(chunk)
        if expected_hash and digest.hexdigest() != expected_hash:
            raise OSError("File changed before undo backup completed")

    def close(self):
        self.archive.close()


class BackupReader:
    def __init__(self, root):
        self.root = root
        archive = safe_real_child_path(root, "files.zip")
        try:
            self.archive = zipfile.ZipFile(archive) if archive and os.path.isfile(archive) else None
        except zipfile.BadZipFile as error:
            raise OSError("Undo archive is damaged") from error

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        if self.archive:
            self.archive.close()

    def has(self, name):
        if not name:
            return False
        if self.archive:
            return name in self.archive.NameToInfo
        path = safe_real_child_path(self.root, name)
        return bool(path and os.path.isfile(path))

    @contextmanager
    def open(self, name):
        if self.archive:
            try:
                with self.archive.open(name) as handle:
                    yield handle
            except (KeyError, zipfile.BadZipFile) as error:
                raise OSError("Undo archive entry is missing or damaged") from error
        else:
            path = safe_real_child_path(self.root, name)
            if not path:
                raise OSError("Unsafe undo backup path")
            with open(path, "rb") as handle:
                yield handle

    def restore(self, name, target, expected_hash=""):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        temporary = target + "." + uuid.uuid4().hex + ".tmp"
        try:
            digest = hashlib.md5()
            with self.open(name) as source, open(temporary, "xb") as output:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
                    output.write(chunk)
            if expected_hash and digest.hexdigest() != expected_hash:
                raise OSError("Undo backup integrity mismatch")
            os.replace(temporary, target)
        finally:
            if os.path.isfile(temporary):
                os.remove(temporary)


def migrate_legacy_backups(paths):
    """Verify every recorded backup before removing its old project-local copy."""
    legacy = paths.get("legacy_backups", "")
    migrated = 0
    removed_files = 0
    if not legacy or not os.path.isdir(legacy):
        return {"ok": True, "migrated": 0, "removed_project_files": 0}
    for name in sorted(os.listdir(legacy)):
        if not re.fullmatch(r"[0-9a-f]{32}", name):
            continue
        old = safe_real_child_path(legacy, name)
        if not old or not os.path.isdir(old) or is_path_reparse_point(old):
            raise OSError("Unsafe legacy backup directory")
        transaction = load_json_file(os.path.join(old, "transaction.json"), {})
        if transaction.get("id") != name or not isinstance(transaction.get("changes"), list):
            # Failed transactions without a commit record are left for recovery.
            continue
        records = {item["backup"]: item for item in transaction["changes"] if item.get("backup")}
        expected_names = {"transaction.json", *records}
        existing = []
        for directory, dirs, files in os.walk(old, followlinks=False):
            if any(is_path_reparse_point(os.path.join(directory, child)) for child in [*dirs, *files]):
                raise OSError("Legacy backup contains a reparse point")
            existing.extend(os.path.relpath(os.path.join(directory, child), old).replace("\\", "/") for child in files)
        if set(existing) - expected_names:
            raise OSError("Unrecognized files in legacy backup; originals preserved")
        destination = safe_real_child_path(paths["backups"], name)
        if not destination:
            raise OSError("Unsafe central backup directory")
        if not os.path.exists(destination):
            staged = destination + ".m-" + uuid.uuid4().hex[:8]
            writer = BackupWriter(staged)
            try:
                for relative, record in records.items():
                    source = safe_real_child_path(old, relative)
                    if not source or not os.path.isfile(source):
                        raise OSError("Missing legacy backup; originals preserved")
                    writer.save(source, relative, record.get("before_hash", ""))
                writer.close()
                atomic_write_json(os.path.join(staged, "transaction.json"), transaction)
                os.replace(staged, destination)
            finally:
                writer.close()
                if os.path.isdir(staged):
                    for generated in ("files.zip", "transaction.json"):
                        path = os.path.join(staged, generated)
                        if os.path.isfile(path):
                            os.remove(path)
                    os.rmdir(staged)
        stored = load_json_file(os.path.join(destination, "transaction.json"), {})
        if stored != transaction:
            raise OSError("Conflicting central history; originals preserved")
        with BackupReader(destination) as reader:
            for relative, record in records.items():
                digest = hashlib.md5()
                with reader.open(relative) as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
                if record.get("before_hash") and digest.hexdigest() != record["before_hash"]:
                    raise OSError("Migrated archive integrity mismatch; originals preserved")
        # The complete central archive is now committed and verified. Remove only
        # the enumerated transaction files, never recursively follow a directory.
        for relative in existing:
            path = safe_real_child_path(old, relative)
            if not path:
                raise OSError("Legacy backup changed during migration")
            os.remove(path)
            removed_files += 1
        for directory, _dirs, _files in os.walk(old, topdown=False, followlinks=False):
            if not os.listdir(directory):
                os.rmdir(directory)
        migrated += 1
    if not os.listdir(legacy):
        os.rmdir(legacy)
    return {"ok": True, "migrated": migrated, "removed_project_files": removed_files,
            "backup_directory": paths["backups"]}
