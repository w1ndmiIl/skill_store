"""Read optional package display text without modifying or executing a Skill."""

from functools import lru_cache
import os

import yaml

from skillhub.domain.display_summary import brief_chinese_description, has_chinese_description
from .filesystem import is_path_reparse_point, safe_real_child_path


@lru_cache(maxsize=1024)
def _short_description(path, signature):
    # Compose nodes rather than constructing or expanding YAML objects.
    with open(path, "rb") as handle:
        data = handle.read(65537)
    if len(data) > 65536:
        return ""
    node = yaml.compose(data.decode("utf-8-sig"), Loader=yaml.SafeLoader)
    for field in ("interface", "short_description"):
        if not isinstance(node, yaml.MappingNode):
            return ""
        node = next((value for key, value in node.value if key.value == field), None)
    if isinstance(node, yaml.ScalarNode) and node.tag == "tag:yaml.org,2002:str":
        text = " ".join(node.value.split())
        if has_chinese_description(text):
            return brief_chinese_description(text)
    return ""


def prefer_package_description(skill, root):
    """An author's Chinese UI description takes precedence over heuristic summaries."""
    if skill.get("display_description_source") != "local":
        return
    try:
        relative = os.path.join("agents", "openai.yaml")
        if not os.path.isfile(os.path.join(root, relative)) or is_path_reparse_point(root):
            return
        path = safe_real_child_path(root, relative)
        if not path or is_path_reparse_point(os.path.dirname(path)) or is_path_reparse_point(path):
            return
        info = os.stat(path)
        text = _short_description(path, (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino))
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        return
    if text:
        skill["display_description"] = text
        skill["display_description_source"] = "author"
