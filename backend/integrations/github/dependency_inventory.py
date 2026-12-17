"""Dependency inputs from a complete, immutable Git tree."""

import base64
import hashlib
import re

from integrations.github.dependency_manifest import (
    MAX_INPUT_BYTES, MAX_TOTAL_BYTES, dependency_format, discover_components, safe_path,
)

WORKFLOW = ".github/workflows/samanvaya-evidence.yml"
WORKFLOW_PATH = re.compile(r"\.github/workflows/[A-Za-z0-9_-]+\.ya?ml")
SHA = re.compile(r"[a-f0-9]{40}")


async def read_blob(client, owner, repo, entry, maximum):
    size = entry.get("size")
    if type(size) is not int or not 0 <= size <= maximum:
        raise ValueError("Dependency inventory exceeds input limits")
    data = await client.dependency_blob(owner, repo, entry["sha"])
    encoded = data.get("content")
    if (data.get("sha") != entry["sha"] or data.get("encoding") != "base64"
            or not isinstance(encoded, str) or len(encoded) > size * 2 + 128):
        raise ValueError("GitHub returned an unsupported dependency blob")
    raw = base64.b64decode("".join(encoded.split()), validate=True)
    git_hash = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
    if len(raw) != size or git_hash != entry["sha"]:
        raise ValueError("Dependency blob identity does not match the Git tree")
    return raw


async def inventory(client, owner, repo, revision, *, source_blobs=None, workflow_entries=None):
    commit = await client.get_commit(owner, repo, revision)
    sha = commit.get("sha")
    tree_sha = commit.get("commit", {}).get("tree", {}).get("sha")
    if not (isinstance(sha, str) and SHA.fullmatch(sha) and isinstance(tree_sha, str) and SHA.fullmatch(tree_sha)):
        raise ValueError("GitHub did not return an immutable commit and tree")
    if SHA.fullmatch(revision) and revision != sha:
        raise ValueError("GitHub returned a different commit")
    tree = await client.get_source_tree(owner, repo, tree_sha)
    entries = tree.get("tree")
    if tree.get("truncated") is not False or tree.get("sha") != tree_sha or not isinstance(entries, list) or len(entries) > 30_000:
        raise ValueError("A complete bounded Git tree is required")
    selected, paths, workflows, unsupported = {}, set(), {}, []
    for entry in entries:
        path = entry["path"]
        if not isinstance(path, str) or path in paths:
            raise ValueError("Git tree contains duplicate or invalid paths")
        paths.add(path)
        if entry.get("type") == "commit" and entry.get("mode") == "160000":
            if not safe_path(path):
                raise ValueError("Unsafe Git submodule path")
            unsupported.append({"path": path, "reason": "Git submodule dependency inputs are not inventoried"})
            continue
        workflow = WORKFLOW_PATH.fullmatch(path)
        kind = dependency_format(path)
        if not workflow and not kind:
            continue
        if (not safe_path(path) or entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}
                or not isinstance(entry.get("sha"), str) or not SHA.fullmatch(entry["sha"])):
            raise ValueError("Unsafe dependency manifest or workflow path")
        if workflow:
            workflows[path] = entry
        elif kind == "supported":
            selected[path] = entry
        else:
            unsupported.append({"path": path, "reason": kind})
    if len(selected) > 100 or len(workflows) > 100 or len(unsupported) > 100:
        raise ValueError("Dependency inventory exceeds repository limits")
    blobs, bytes_read = {}, 0
    for path in sorted(selected):
        raw = await read_blob(client, owner, repo, selected[path], min(MAX_INPUT_BYTES, MAX_TOTAL_BYTES - bytes_read))
        bytes_read += len(raw)
        blobs[path] = raw

    components, unsupported = discover_components(blobs, unsupported)
    if source_blobs is not None:
        source_blobs.update(blobs)
    if workflow_entries is not None:
        workflow_entries.update(workflows)
    return {"revision": sha, "tree": tree_sha, "workflows": sorted(workflows),
            "unsupported": sorted(unsupported, key=lambda item: item["path"]), "components": components}
