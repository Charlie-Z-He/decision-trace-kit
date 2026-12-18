"""Read-only checkout review. No ref changes or cleanup operations."""
from fnmatch import fnmatchcase
from pathlib import Path

from .assets import revision
from .util import check_output


def inventory(repo, target, protected=(), evidence=None, synchronized=None, regenerable=None):
    """Evidence keyed by absolute path must describe the observed head.
    A synchronization predicate receives (name, original bytes, local bytes).
    """
    def git(root, *args):
        return check_output(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                             "-C", str(root), *args], timeout=30)

    base = revision(repo, target)
    raw = git(repo, "worktree", "list", "--porcelain", "-z")
    rows = []
    for block in raw.decode().strip("\0").split("\0\0"):
        row = dict(line.partition(" ")[::2] for line in block.split("\0"))
        path, head, branch = row["worktree"], row.get("HEAD"), row.get("branch", "")
        reasons, changes, ignored, sync, cache = [], [], [], [], []
        item = dict(path=path, head=head, branch=branch, target=base, reasons=reasons,
                    changes=changes, ignored=ignored, synchronized=sync, regenerable=cache)
        rows.append(item)
        if "locked" in row or "prunable" in row or not head:
            reasons.append("locked or unavailable")
        if any(fnmatchcase(value, pat) for pat in protected for value in (path, branch, head or "")):
            reasons.append("protected")
        facts = (evidence or {}).get(path, {})
        if facts.get("head") != head or any(facts.get(key) is not False for key in ("active", "running", "referenced")):
            reasons.append("active or unverified")
        try:
            if reasons and ("protected" in reasons or not head):
                continue
            refs = git(repo, "for-each-ref", "--contains", head, "--format=%(refname)",
                       "refs/heads", "refs/remotes", "refs/tags").decode().splitlines()
            item["refs"] = refs
            if not refs:
                reasons.append("unreferenced")
            if any(fnmatchcase(ref, pat) for pat in protected for ref in refs):
                reasons.append("protected")
                continue
            item["merged"] = git(repo, "merge-base", head, base).decode().strip() == head
            item["time"] = git(repo, "show", "-s", "--format=%cI", head).decode().strip()
            if git(path, "rev-parse", "HEAD").decode().strip() != head:
                raise ValueError("head changed")
            if any(e and (e[0:1].islower() or e.startswith(b"S")) for e in git(path, "ls-files","-v","-z").split(b"\0")):
                reasons.append("hidden index entries")
            status = git(path, "status", "--porcelain=v1", "-z", "--no-renames", "--ignored=traditional",
                         "--untracked-files=all", "--ignore-submodules=none")
            for entry in status.decode().split("\0"):
                if not entry:
                    continue
                flag, name = entry[:2], entry[3:]
                local = Path(path) / name
                if flag == " M" and synchronized and not local.is_symlink() and not git(path,"diff","--summary","--",name):
                    original = git(repo, "cat-file", "blob", head+":"+name)
                    if synchronized(name, original, local.read_bytes()) is True:
                        sync.append(name)
                        continue
                if flag in {"??","!!"}:
                    record = dict(name=name, size=local.lstat().st_size)
                    if regenerable and not local.is_symlink() and local.is_file() and regenerable(name, flag) is True:
                        cache.append(record)
                    else:
                        (ignored if flag == "!!" else changes).append(record)
                else:
                    changes.append(dict(name=name, status=flag))
            if changes or ignored:
                reasons.append("local content")
        except Exception as exc:
            reasons.append("unchecked: "+type(exc).__name__)
        finally:
            item["status"] = "review" if reasons else "candidate"
    if raw != git(repo, "worktree", "list", "--porcelain", "-z") or base != revision(repo, target):
        raise ValueError("snapshot changed")
    return rows
