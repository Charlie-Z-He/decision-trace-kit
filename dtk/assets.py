"""Registry queries and optional review hints. No selection or publication."""
import ast
import re
from collections import Counter
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

from .orphans import git_reader
from .util import check_output, digest


def retired(row):
    return bool(row.get("successor")) or row.get("state") in {"deprecated", "retired"}


def validate(rows):
    """IDs are map keys. An entry names a function or Class.method."""
    selected, implementations = {}, {}
    if not isinstance(rows, dict):
        raise ValueError("expected a registry")
    for key, row in rows.items():
        if not isinstance(row, dict) or not isinstance(key, str) or not key.strip():
            raise ValueError("invalid declaration")
        for field in ("slot", "path", "version", "state"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"{key}: invalid {field}")
        path = row["path"]
        if path.startswith("/") or ".." in path.split("/") or re.search(r"[:\\\r\n\x00]", path):
            raise ValueError(f"{key}: invalid path")
        for field in ("entries", "needs", "gives", "references", "affects"):
            names = row.get(field, [])
            if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names) or len(set(names)) != len(names):
                raise ValueError(f"{key}: invalid {field}")
        if not row.get("entries"):
            raise ValueError(f"{key}: missing entries")
        identity = (row["slot"], row.get("implementation", key), row["version"])
        if not isinstance(identity[1], str) or not identity[1] or identity in implementations:
            raise ValueError(f"{key}: conflicting implementation version")
        implementations[identity] = key
        if row["state"] == "selected":
            if row.get("successor") or row["slot"] in selected:
                raise ValueError(f"{key}: conflicting selection for {row['slot']}")
            selected[row["slot"]] = key
    for key, row in rows.items():
        for target in row.get("affects", []):
            if target not in rows or target == key:
                raise ValueError(f"{key}: bad edge {target}")
        for ref in row.get("references", []):
            if ref.startswith("call:"):
                target, _, entry = ref[5:].partition(":")
                if target not in rows or entry not in rows[target]["entries"]:
                    raise ValueError(f"{key}: broken {ref}")
        seen = set()
        while row.get("successor"):
            target = row["successor"]
            if not isinstance(target, str) or target not in rows or target in seen or rows[target]["slot"] != row["slot"]:
                raise ValueError(f"{key}: bad successor")
            seen.add(target)
            row = rows[target]


def find(rows, query):
    validate(rows)
    hits = []
    for key, row in rows.items():
        fields = [key] + [row.get(k, "") for k in ("slot", "title", "description", "path", "version")]
        for field in ("entries", "references", "needs", "gives", "affects"):
            fields.extend(row.get(field, []))
        text = " ".join(fields).casefold()
        if not retired(row) and all(word in text for word in query.casefold().split()):
            hits.append(key)
    return sorted(hits, key=lambda k: (rows[k]["state"] != "selected", k))


def impact(rows, target):
    validate(rows)
    starts = [target] if target in rows else [k for k in find(rows, "") if rows[k]["slot"] == target]
    if not starts:
        raise ValueError(f"unknown target {target}")
    queue, edges = starts[:], []
    for key in queue:
        row = rows[key]
        for other, dest in rows.items():
            if key == other or retired(dest):
                continue
            reasons = sorted(set(row.get("gives", [])) & set(dest.get("needs", [])))
            reasons.extend(r for r in row.get("references", []) if r.startswith(f"call:{other}:"))
            if other in row.get("affects", []):
                reasons.append("implicit")
            if reasons:
                edges.append((key, other, reasons))
                if other not in queue:
                    queue.append(other)
    return dict(starts=starts, downstream=queue[len(starts):], edges=edges)


def revision(repo, ref):
    return check_output(["git", "-C", str(repo), "rev-parse", "--verify", "--end-of-options",
                         ref + "^{commit}"], timeout=10).decode().strip()


def corpus_export(repo, ref, sections, radius=1):
    """Expand (path, first, last) inclusive line ranges against one snapshot."""
    commit = revision(repo, ref)
    if radius < 0:
        raise ValueError("negative context")
    result = []
    with git_reader(repo, commit) as read:
        for path, first, last in sections:
            lines = read(path).splitlines()
            if not 1 <= first <= last <= len(lines):
                raise ValueError(path)
            result.append(dict(path=path, first=first, last=last, text=lines[first-1:last],
                               before=lines[max(0, first-1-radius):first-1], after=lines[last:last+radius]))
    return dict(source_commit=commit, sections=result)


def definitions(text):
    types = (ast.FunctionDef, ast.AsyncFunctionDef)
    result = {}
    for node in ast.parse(text).body:
        if isinstance(node, types):
            result[node.name] = ast.dump(node)
        if isinstance(node, ast.ClassDef):
            for fn in node.body:
                if isinstance(fn, types):
                    result[node.name+"."+fn.name] = ast.dump(fn)
    return result


def coverage(sources, observed, rows, parser=definitions):
    """Observations are (path, qualified name) pairs from the caller's trace."""
    validate(rows)
    static = {(path, n) for path, text in sources.items() for n in parser(text)}
    called = {tuple(pair) for pair in observed}
    registered = {(r["path"], e) for r in rows.values() if not retired(r) for e in r["entries"]}
    return [dict(path=p, entry=e, defined=(p,e) in static, observed=(p,e) in called,
                 registered=(p,e) in registered) for p,e in sorted(static | called | registered)]


def conflicts(rows, versions):
    """Compare declared active versions to the supplied evidence by ID."""
    validate(rows)
    return {k: (r["version"], versions.get(k)) for k,r in rows.items()
            if not retired(r) and versions.get(k) != r["version"]}


def candidate_notes(rows, before, after, pins=None, parser=definitions):
    try:
        return _notes(rows, before, after, pins, parser)
    except Exception as exc:
        return [("unchecked", type(exc).__name__)]


def _notes(rows, before, after, pins=None, parser=definitions):
    """Mappings contain complete source text per path. Pins hash UTF-8 text."""
    validate(rows)
    notes = []
    for path in sorted(before.keys() | after.keys()):
        if before.get(path) == after.get(path):
            continue
        old, new = parser(before.get(path, "")), parser(after.get(path, ""))
        known = set()
        for key, row in rows.items():
            if retired(row) or row["path"] != path:
                continue
            known.update(row["entries"])
            for name in sorted(set(row["entries"]) - new.keys()):
                renamed = [n for n in new.keys()-old.keys()
                           if old.get(name) == new[n].replace(repr(n.split(".")[-1]), repr(name.split(".")[-1]), 1)]
                notes.append((path, name, "possible rename: "+sorted(renamed)[0] if renamed else "missing"))
            if pins and key in pins and (path not in after or pins[key] != digest(after[path].encode())):
                notes.append((path, key, "stale pin"))
        notes.extend((path, n, "new") for n in sorted(new.keys()-old.keys()-known))
    return notes


def structure_hint(rows, before, after, *, limit=800, similarity=.9, minimum=30,
                   languages=None, exclude=("generated", "frozen", "vendor", "archive")):
    """Map extensions to definition parsers. A failed check is advisory."""
    try:
        validate(rows)
        languages = {".py": definitions} if languages is None else languages
        owners = {}
        for row in rows.values():
            if not retired(row):
                owners.setdefault(row["path"], set()).add(row["slot"])

        def describe(path, text):
            file = PurePosixPath(path)
            if file.suffix not in languages or any(fnmatchcase(part, pat) for pat in exclude for part in file.parts):
                return None
            if re.search("generated by|do not edit", text[:512], re.I):
                return None
            if languages[file.suffix] is definitions and any(
                    isinstance(n, (ast.Assign, ast.AnnAssign)) and n.end_lineno-n.lineno > len(text.splitlines())/2
                    for n in ast.parse(text).body):
                return None
            names = set(languages[file.suffix](text))
            if not names:
                return None
            lines = [s.strip() for s in text.splitlines() if s.strip() and not s.lstrip().startswith("#")]
            return names, Counter(zip(lines, lines[1:], lines[2:])), len(text.splitlines())

        def near(a, b):
            if not a or not b or not a[0] & b[0]:
                return False
            count = max(sum(a[1].values()), sum(b[1].values()))
            return count >= max(1, minimum-2) and sum((a[1] & b[1]).values()) >= similarity * count

        def family(path):
            f = PurePosixPath(path)
            return f.parent, re.sub(r"\d+", "#", f.name)

        notes, seen = [], set()
        for path in sorted(after):
            if before.get(path) == after[path]:
                continue
            new = describe(path, after[path])
            if not new:
                continue
            old = describe(path, before[path]) if path in before else None
            if new[2] > limit and (not old or old[2] <= limit):
                notes.append((path, "large", new[2]))
            if re.search(r"\d", PurePosixPath(path).stem):
                for other in sorted(owners.keys() & after.keys() - {path}):
                    pair = tuple(sorted((path, other)))
                    if pair in seen or family(path) != family(other) or not owners.get(path, set()) & owners[other]:
                        continue
                    seen.add(pair)
                    if near(new, describe(other, after[other])) and not near(old, describe(other, before[other]) if other in before else None):
                        notes.append((path, "similar", other))
                    if len(notes) >= 3:
                        return notes[:3]
            if len(notes) >= 3:
                break
        return notes[:3]
    except Exception as exc:
        return [("unchecked", type(exc).__name__)]
