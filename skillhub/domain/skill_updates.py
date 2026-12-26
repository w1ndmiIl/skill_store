"""Public skill sources and three-way, per-file update decisions."""

from dataclasses import dataclass
import hashlib
import json
import re
from urllib.parse import unquote, urlsplit

from .frontmatter import (
    get_markdown_frontmatter_category, set_markdown_frontmatter_category, split_markdown_frontmatter,
)
from .imports import scan_skill_text


@dataclass(frozen=True)
class Source:
    kind: str
    repo: str
    ref: str = ""
    folder: str = ""
    single: bool = False

    @property
    def group(self):
        return self.kind, self.repo, self.ref


def valid_path(path):
    """A portable relative member, including on Windows."""
    if not isinstance(path, str) or not path or re.search(r'[\\:*?"<>|\x00-\x1f]', path):
        return False
    return all(part and not part.endswith((".", " ")) and part.casefold() not in {
        ".git", ".skill-hub",
    } and not re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", part)
        for part in path.split("/"))


def parse_source(url):
    if not isinstance(url, str) or len(url) > 700:
        raise ValueError("invalid_source")
    parsed = urlsplit(url.strip().rstrip("/"))
    if parsed.scheme != "https" or parsed.query:
        raise ValueError("invalid_source")
    parts = [unquote(item) for item in parsed.path.split("/")[1:]]
    if len(parts) < 2 or not all(re.fullmatch(r"[\w.-]+", x) and valid_path(x) for x in parts[:2]):
        raise ValueError("invalid_source")
    if parsed.fragment and not (parsed.netloc == "github.com" and parts[2:] == ["releases", "latest"]):
        raise ValueError("invalid_source")
    if parsed.netloc == "skillhub.cn" and len(parts) == 2 and parts[0] == "skills":
        return Source("catalog", parts[1])
    if parsed.netloc != "github.com":
        raise ValueError("invalid_source")
    repo = "/".join(parts[:2]).removesuffix(".git")
    if not valid_path(repo):
        raise ValueError("invalid_source")
    if len(parts) == 2:
        return Source("github", repo, "HEAD")
    if parts[2:] == ["releases", "latest"]:
        folder = unquote(parsed.fragment)
        if folder and not valid_path(folder):
            raise ValueError("invalid_source")
        return Source("stable", repo, folder=folder)
    if len(parts) == 6 and parts[2:4] == ["releases", "download"]:
        tag, asset = parts[4:]
        if (re.fullmatch(r"v?\d+(?:\.\d+){1,3}", tag)
                and re.fullmatch(r"[\w.-]+\.zip", asset)):
            return Source("release", repo, asset.replace(tag.lstrip("v"), "{version}"))
    if len(parts) < 4 or parts[2] not in ("tree", "blob"):
        raise ValueError("invalid_source")
    ref = parts[3]
    if not re.fullmatch(r"[\w./-]{1,120}", ref) or not valid_path(ref):
        raise ValueError("invalid_source")
    single = parts[2] == "blob"
    if single and (len(parts) < 5 or parts[-1] != "SKILL.md"):
        raise ValueError("invalid_source")
    folder = "/".join(parts[4:-1] if single else parts[4:])
    if folder and not valid_path(folder):
        raise ValueError("invalid_source")
    return Source("github", repo, ref, folder, single)


def fingerprint(data):
    if data is None:
        return ""
    # Use Git's blob format so remote tree entries compare without a download.
    digest = hashlib.sha1(b"blob %d\0" % len(data), usedforsecurity=False)
    digest.update(data)
    return digest.hexdigest()


def _main_parts(data):
    text = data.decode("utf-8-sig").replace("\r\n", "\n")
    match = re.match(r"\A---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)", text, re.S)
    head = match.group() if match else ""
    return head, text[len(head):]


def _header_key(head):
    return fingerprint(re.sub(r"(?m)^ *category:[^\n]*\n", "", head).encode())


def baseline(files, index=None):
    """Store fingerprints, never skill contents, for comparison with later releases."""
    if not files.get("SKILL.md", b"").strip():
        raise ValueError("missing_skill")
    head, body = _main_parts(files["SKILL.md"])
    return {
        "files": index if index is not None else {key: fingerprint(data) for key, data in files.items()},
        "name": split_markdown_frontmatter(head)[0].get("name", ""),
        "header": _header_key(head),
        "body": fingerprint(body.encode()),
    }


def _merge_main(local, remote, base):
    """Merge header-only customizations separately from the body."""
    left, local_body = _main_parts(local)
    right, new_body = _main_parts(remote)
    conflict = False
    if left != right and _header_key(left) != base.get("header"):
        if left and _header_key(right) == base.get("header"):
            right = left
        elif _header_key(left) != _header_key(right):
            conflict = True
    if local_body != new_body and fingerprint(local_body.encode()) != base.get("body"):
        if fingerprint(new_body.encode()) == base.get("body"):
            new_body = local_body
        else:
            conflict = True
    merged = right + new_body
    category = get_markdown_frontmatter_category(left)
    if category and get_markdown_frontmatter_category(right) != category:
        merged = set_markdown_frontmatter_category(merged, category)
    if merged == left + local_body:
        return local, False
    if b"\r\n" in local:
        merged = merged.replace("\n", "\r\n")
    return merged.encode(), conflict


def update_plan(source, files, read_local, index=None):
    """Touch only files changed upstream since the last installed package."""
    base = source.get("base", {})
    old = base.get("files", {})
    if index and old.get("SKILL.md") == index["SKILL.md"]:
        new = {**base, "files": index}
    else:
        new = baseline(files, index)
    changes = {}
    before = {}
    conflicts = []
    warnings = set()
    if not base:
        warnings.add("first")
    if base.get("name") and new.get("name") != base["name"]:
        warnings.add("identity")
    paths = old.keys() | new["files"].keys()
    if len({path.casefold() for path in paths}) != len(paths):
        # A case-only rename could otherwise delete the replacement on Windows.
        raise ValueError("unsafe_package")
    for path in sorted(paths):
        if old.get(path) == new["files"].get(path):
            continue
        if not valid_path(path):
            raise ValueError("unsafe_package")
        if index and path not in files and path in index:
            # read_tree_package already compared these exact local files. An
            # omitted blob is never a write candidate, even on a later edit.
            if not old:
                continue
            raise ValueError("changed")
        local = read_local(path)
        incoming = files[path] if path in new["files"] else None
        if local == incoming:
            continue
        current = fingerprint(local)
        conflict = current != old.get(path, "")
        if conflict and local and b"\r\n" in local and b"\0" not in local:
            conflict = fingerprint(local.replace(b"\r\n", b"\n")) != old.get(path, "")
        if path == "agents/openai.yaml" and conflict:
            # User invocation and display policy has precedence.
            continue
        if path == "SKILL.md" and local:
            incoming, conflict = _merge_main(local, incoming, base)
            if incoming == local:
                continue
        if conflict:
            conflicts.append(path)
        if incoming and path.lower().endswith((".exe", ".dll", ".msi", ".com", ".lnk")):
            warnings.add("review")
        if incoming and path.lower().endswith((".md", ".py", ".sh", ".ps1", ".js", ".mjs", ".yaml")):
            text = incoming.decode("utf-8", errors="replace")
            if any(x["severity"] == "high" or x["code"] == "destructive_command"
                   for x in scan_skill_text(text, path)):
                warnings.add("review")
        if incoming and (re.search(r"(?i)(^|[/_.-])paid[.-]", path)
                         or (path == "SKILL.md" and re.search(
                             r"付费解锁|付费资源|购买后|paid.resource|requires? payment",
                             incoming.decode("utf-8", errors="replace"), re.I))):
            warnings.add("paid")
        before[path] = current
        changes[path] = incoming

    if conflicts:
        warnings.add("conflict")
    added = sum(not key for key in before.values())
    removed = sum(data is None for data in changes.values())
    token = fingerprint(json.dumps([source["url"], before, new["files"]], sort_keys=True).encode())
    summary = {
        "token": token, "added": added, "removed": removed,
        "modified": len(changes) - added - removed, "warnings": sorted(warnings),
        "conflicts": conflicts[:12], "paths": list(changes)[:12],
    }
    return summary, changes, new
