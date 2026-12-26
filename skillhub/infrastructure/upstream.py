"""Read public upstream packages. No local skill names or files are uploaded."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO
import json
import re
from urllib.parse import quote, urlsplit
from zipfile import BadZipFile, ZipFile

import requests

from skillhub.domain.skill_updates import fingerprint, valid_path
from skillhub.settings import SKILLHUB_DOWNLOAD_URL, SKILLHUB_SEARCH_URL
from .asset_reads import ordered_asset_batches

# A GitHub archive can include demos and unrelated skills. Limit the transfer
# separately from the subtree selected for installation.
MAX_ARCHIVE = 160 * 1024 * 1024
MAX_PACKAGE = 96 * 1024 * 1024
MAX_MEMBER = 24 * 1024 * 1024
MAX_ENTRIES = 25000
HEADERS = {"User-Agent": "SkillHub-desktop/updates", "Accept": "*/*"}


@dataclass
class Snapshot:
    marker: str
    revision: str = ""
    archive: bytes = b""
    tree: list | None = None


def _get(url, limit, **kwargs):
    with requests.get(url, stream=True, headers=HEADERS, timeout=(6, 30), **kwargs) as response:
        response.raise_for_status()
        if urlsplit(response.url).scheme != "https":
            raise ValueError("invalid_source")
        data = BytesIO()
        for chunk in response.iter_content(256 * 1024):
            if data.tell() + len(chunk) > limit:
                raise ValueError("too_large")
            data.write(chunk)
        return data.getvalue(), response.headers.get("ETag", "")


def _catalog_version(slug):
    data, _ = _get(SKILLHUB_SEARCH_URL, 2_000_000, params={"q": slug, "limit": 20})
    for item in json.loads(data).get("results", []):
        if item.get("slug") == slug and item.get("version"):
            return str(item["version"])
    raise ValueError("missing_skill")


def _release(source):
    root = f"https://github.com/{source.repo}/releases/"
    with requests.head(root + "latest", headers=HEADERS, timeout=(6, 12),
                       allow_redirects=False) as response:
        response.raise_for_status()
        tag = response.headers.get("Location", "").removeprefix(root + "tag/")
        if not re.fullmatch(r"v?\d+(?:\.\d+){1,3}", tag):
            raise ValueError("missing_skill")
    asset = source.ref.replace("{version}", tag.lstrip("v"))
    return tag, f"{root}download/{tag}/{asset}"


def fetch_snapshot(source, previous="", sparse=False):
    """Probe once per repository/ref. Only download a changed archive."""
    if source.kind == "catalog":
        marker = _catalog_version(source.repo)
        if previous == marker:
            return Snapshot(marker)
        data, _ = _get(SKILLHUB_DOWNLOAD_URL, MAX_PACKAGE, params={"slug": source.repo})
        return Snapshot(marker, marker, data)
    if source.kind == "release":
        marker, url = _release(source)
        if previous == marker:
            return Snapshot(marker)
        data, _ = _get(url, MAX_PACKAGE)
        return Snapshot(marker, marker, data)

    ref = source.ref
    if source.kind == "stable":
        ref, _ = _release(source)
        if previous == ref:
            return Snapshot(ref)
    url = f"https://codeload.github.com/{source.repo}/zip/{ref}"
    marker = ""
    if (previous or sparse) and source.kind != "stable":
        with requests.head(url, headers=HEADERS, timeout=(6, 12)) as response:
            marker = response.headers.get("ETag", "")
            if previous and response.status_code == 200 and marker == previous:
                return Snapshot(previous)
            if response.status_code not in (405, 501):
                response.raise_for_status()
    if sparse:
        data, _ = _get(f"https://api.github.com/repos/{source.repo}/git/trees/{ref}",
                       32 * 1024 * 1024, params={"recursive": "1"}, allow_redirects=False)
        tree = json.loads(data)
        if tree.get("truncated") or not re.fullmatch(r"[0-9a-f]{40}", tree.get("sha", "")):
            raise ValueError("too_large")
        return Snapshot(ref if source.kind == "stable" else marker, tree["sha"], tree=tree["tree"])
    data, marker = _get(url, MAX_ARCHIVE, allow_redirects=False)
    with ZipFile(BytesIO(data)) as archive:
        revision = archive.comment.decode("ascii", errors="ignore")
    if source.kind == "stable":
        return Snapshot(ref, ref, data)
    return Snapshot(marker, revision[:10], data)


def read_package(archive, source, entry, single=False):
    """Select exactly one skill from a shared ZipFile, without extracting the repository."""
    members = archive.infolist()
    if not members:
        raise BadZipFile()
    prefix = ""
    if source.kind in ("github", "stable") or (source.kind == "release" and "SKILL.md" not in archive.NameToInfo):
        prefix = members[0].filename.partition("/")[0] + "/"
    if source.folder:
        prefix += source.folder + "/"
    files = {}
    known = set()
    total = 0
    for info in members:
        if info.is_dir() or not info.filename.startswith(prefix):
            continue
        path = info.filename[len(prefix):]
        if not valid_path(path) or (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("unsafe_package")
        if ((single or source.single) and path != "SKILL.md"
                and not (source.kind == "catalog" and path == "_meta.json")):
            continue
        parts = path.split("/")
        if entry.get("include") and parts[0] not in entry["include"]:
            continue
        if "__pycache__" in parts or "__MACOSX" in parts or path.endswith((".pyc", ".pyo")):
            continue
        if path.casefold() in known:
            raise ValueError("unsafe_package")
        known.add(path.casefold())
        total += info.file_size
        if len(known) > MAX_ENTRIES or total > MAX_PACKAGE or info.file_size > MAX_MEMBER:
            raise ValueError("too_large")
        files[path] = archive.read(info)
    if not files.get("SKILL.md"):
        raise ValueError("missing_skill")
    if source.kind == "catalog":
        meta = json.loads(files.get("_meta.json", b"{}"))
        if (meta.get("slug") != source.repo or not meta.get("ownerId")
                or (entry.get("owner") and str(meta["ownerId"]) != entry["owner"])):
            raise ValueError("owner_changed")
    return files


def read_tree_package(snapshot, source, entry, read_local, single=False):
    """For large skills, fetch only blobs changed since the installed revision."""
    prefix = source.folder + "/" if source.folder else ""
    index = {}
    needed = []
    old = entry.get("base", {}).get("files", {})
    folded = set()
    for obj in snapshot.tree:
        if obj["type"] == "tree" or not obj["path"].startswith(prefix):
            continue
        path = obj["path"][len(prefix):]
        if (single or source.single) and path != "SKILL.md":
            continue
        if entry.get("include") and path.split("/")[0] not in entry["include"]:
            continue
        if "__pycache__" in path.split("/") or path.endswith((".pyc", ".pyo")):
            continue
        if (not valid_path(path) or obj["type"] != "blob" or obj["mode"] == "120000"
                or path.casefold() in folded):
            raise ValueError("unsafe_package")
        folded.add(path.casefold())
        index[path] = obj["sha"]
        if old.get(path) != obj["sha"]:
            needed.append((path, obj["size"]))
    if "SKILL.md" not in index:
        raise ValueError("missing_skill")
    files = {}
    if not old:
        # On first association most files usually match. Retain just the entry
        # point, never a second in-memory copy of the local asset collection.
        def compare(batch):
            different = []
            main = None
            for path, size in batch:
                local = read_local(path)
                if fingerprint(local) != index[path]:
                    different.append((path, size))
                elif path == "SKILL.md":
                    main = local
            return different, main

        missing = []
        for different, main in ordered_asset_batches(needed, compare):
            missing.extend(different)
            if main is not None:
                files["SKILL.md"] = main
        needed = missing

    if not needed:
        return files, index
    if any(size > MAX_MEMBER for _, size in needed) or sum(size for _, size in needed) > MAX_PACKAGE:
        raise ValueError("too_large")

    def accept(path, data):
        if fingerprint(data) != index[path]:
            raise ValueError("changed")
        files[path] = data

    # Avoid thousands of HTTP requests when a whole icon pack is replaced.
    # For a huge monorepo continue to retrieve only the changed blobs.
    if len(needed) > 32 and sum(obj.get("size", 0) for obj in snapshot.tree) <= MAX_ARCHIVE:
        url = f"https://codeload.github.com/{source.repo}/zip/{snapshot.revision}"
        data, _ = _get(url, MAX_ARCHIVE, allow_redirects=False)
        with ZipFile(BytesIO(data)) as archive:
            root = next(iter(archive.NameToInfo), "").partition("/")[0] + "/"
            for path, size in needed:
                info = archive.getinfo(root + prefix + path)
                if info.file_size != size:
                    raise ValueError("changed")
                accept(path, archive.read(info))
    else:
        def download(item):
            path, _ = item
            url = f"https://raw.githubusercontent.com/{source.repo}/{snapshot.revision}/{quote(prefix + path)}"
            return path, _get(url, MAX_MEMBER, allow_redirects=False)[0]

        if len(needed) == 1:
            accept(*download(needed[0]))
        else:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for start in range(0, len(needed), 16):
                    for path, data in pool.map(download, needed[start:start + 16]):
                        accept(path, data)
    return files, index
