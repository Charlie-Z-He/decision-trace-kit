"""孤儿检查：在固定提交上从登记的入口出发做静态可达，列出“做了但没接上”的模块和文档。

来源（原项目防漏体系，已对照其正式版同步）：obligation_orphans.py、source_graph.py（Python 部分）、obligation_links.py。
通用化改动：
- 只内置 Python 模块边（AST 解析，不执行被检查的代码）。JS/TS 边原脚本依赖本机 Node 与
  TypeScript 编译器 API，未迁入；这类文件当作叶子，不再向下追。需要时实现一个
  edges(file, source, files) -> (边集合, 未闭合洞集合) 并在 MODULE_RESOLVERS 里按后缀登记；
- Markdown 链接：装了 markdown-it-py 时按 CommonMark 解析（与原脚本相同）；否则用标准库
  回退解析器（去掉代码块与行内代码后按正则取 [..](..)、引用式链接和 HTML href/src）。回退
  解析对少见的嵌套括号、转义写法可能与 CommonMark 不同，见 docs/zh-CN/known-limitations.md；
- 入口、目录、处置、补边登记的文件位置由配置给出。

判定口径：任一可达文件有未闭合的边（动态导入、未知模块、动态地址…）时，未访问对象一律记
“未知”，不判孤儿；只有图闭合时，未从入口抵达且没有处置登记（暂存/试验/已废弃）的才列为
孤儿候选。补边登记（edge-resolutions）须给依据文件的 Git 对象号，且必须在可达图里命中才采用。
"""
from collections import deque
from contextlib import contextmanager
from functools import lru_cache
from html.parser import HTMLParser
import ast
import importlib.util
import posixpath
import re
import subprocess
import sys
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from .util import check_output, popen

DOC_SUFFIXES = {".md", ".html", ".htm"}
STATUSES = ("暂存", "试验", "已废弃")


def git(repo, *args):
    return check_output(["git", "-C", str(repo), *args], stderr=subprocess.PIPE)


@lru_cache(maxsize=32)
def tracked(repo, commit):
    return frozenset(git(repo, "ls-tree", "-rz", "--name-only", commit).decode().split("\0")) - {""}


# ---------- Python 模块边 ----------

def literal(node, env, file):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return file if node.id == "__file__" else env.get(node.id)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [literal(n, env, file) for n in node.elts]
    if isinstance(node, ast.Call) and node.args and ast.unparse(node.func) in ("Path", "str"):
        return literal(node.args[0], env, file)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "resolve":
        return literal(node.func.value, env, file)
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
        path = literal(node.value.value, env, file)
        index = literal(node.slice, env, file)
        if isinstance(path, str) and isinstance(index, int) and 0 <= index < len(PurePosixPath(path).parents):
            return str(PurePosixPath(path).parents[index])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        a, b = literal(node.left, env, file), literal(node.right, env, file)
        if isinstance(a, str) and isinstance(b, str):
            return posixpath.normpath(posixpath.join(a, b))
    return None


def python_edges(file, source, files):
    tree = ast.parse(source)
    directory = posixpath.dirname(file)
    edges, unknown, env = set(), set(), {}

    def lookup(name, base):
        stem = posixpath.join(base, name.replace(".", "/"))
        return next((f for f in (stem + ".py", stem + "/__init__.py") if f in files), None)

    def module(name, level=0):
        base = directory
        for _ in range(max(0, level - 1)):
            base = posixpath.dirname(base)
        hit = lookup(name, base) or (None if level else lookup(name, ""))
        if hit:
            edges.add(hit)
        elif level or (name.split(".")[0] not in sys.stdlib_module_names
                       and importlib.util.find_spec(name.split(".")[0]) is None):
            unknown.add("import " + name)
    for n in sorted(ast.walk(tree), key=lambda n: getattr(n, "lineno", 0)):
        if isinstance(n, ast.Assign):
            for target in n.targets:
                if isinstance(target, ast.Name):
                    env[target.id] = literal(n.value, env, file)
        if isinstance(n, ast.Import):
            for a in n.names:
                module(a.name)
        if isinstance(n, ast.ImportFrom):
            if n.module:
                module(n.module, n.level)
            for a in n.names:
                sub = ".".join(x for x in (n.module, a.name) if x)
                if lookup(sub, directory) or lookup(sub, "") or not n.module:
                    module(sub, n.level)
        if isinstance(n, ast.Call):
            f = ast.unparse(n.func)
            if f in ("__import__", "importlib.import_module", "exec", "eval", "runpy.run_path"):
                unknown.add(f + "@" + str(n.lineno))
            if f.startswith("subprocess.") and n.args:
                cmd = literal(n.args[0], env, file)
                if isinstance(cmd, list) and len(cmd) > 1 and cmd[0] in ("node", "python", "python3") and cmd[1] in files:
                    edges.add(cmd[1])
                else:
                    unknown.add(f + "@" + str(n.lineno))
    return edges, unknown


# 按后缀登记的模块边解析器：edges(file, source, files) -> (edges, holes)
MODULE_RESOLVERS = {".py": python_edges}


# ---------- 文档边 ----------

class _HTML(HTMLParser):
    def __init__(self, start, link, holes):
        super().__init__(convert_charrefs=True)
        self.start, self.link, self.holes, self.script = start, link, holes, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        line = self.start + self.getpos()[0] - 1
        if tag == "script":
            self.script = line if not a.get("src") and a.get("type", "").lower() in (
                "", "module", "text/javascript", "application/javascript") else None
        for key in ("href", "src"):
            if key in a:
                self.link(a[key], line)
        if tag == "base" and a.get("href"):
            self.holes.add(f"文档基地址@{line}")
        for k, v in attrs:
            if k.startswith("on") and v:
                self.holes.add(f"事件脚本 {k}@{line}")

    def handle_data(self, text):
        if self.script and text.strip():
            self.holes.add(f"inline-script@{self.script}")

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = None


def _markdown_tokens(body, html, link, holes, use_markdown_it):
    if use_markdown_it:
        try:
            from markdown_it import MarkdownIt
        except ImportError:
            use_markdown_it = False
    if use_markdown_it:
        for token in MarkdownIt("commonmark", {"html": True}).parse(body):
            start = token.map[0] + 1 if token.map else 1
            if token.type == "html_block":
                html(token.content, start)
            if token.type == "inline":
                line = start
                for child in token.children or []:
                    if child.type == "link_open":
                        link(child.attrGet("href"), line)
                    elif child.type == "image":
                        link(child.attrGet("src"), line)
                    elif child.type == "html_inline":
                        html(child.content, line)
                        if re.match(r"<script(?:\s|>)", child.content, re.I) and "src=" not in child.content.lower():
                            holes.add(f"inline-script@{line}")
                    if child.type in ("softbreak", "hardbreak"):
                        line += 1
        return
    # 标准库回退：去掉围栏代码块与行内代码，再取链接。
    definitions = {}
    for m in re.finditer(r"(?m)^ {0,3}\[([^\]]+)\]:\s*(<[^>]*>|\S+)", body):
        definitions[m[1].casefold()] = m[2][1:-1] if m[2].startswith("<") else m[2]
    in_fence = False
    for number, line in enumerate(body.splitlines(), 1):
        if re.match(r" {0,3}(```|~~~)", line):
            in_fence = not in_fence
            continue
        if in_fence or re.match(r" {0,3}\[[^\]]+\]:", line):
            continue
        text = re.sub(r"`+[^`]*`+", "", line)
        for m in re.finditer(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\((<[^>]*>|(?:[^()\s]|\([^()\s]*\))*)(?:\s+\"[^\"]*\")?\)", text):
            target = m[1][1:-1] if m[1].startswith("<") else m[1]
            link(target, number)
        for m in re.finditer(r"\[([^\]]+)\]\[([^\]]*)\]", text):
            key = (m[2] or m[1]).casefold()
            if key in definitions:
                link(definitions[key], number)
        if "<" in text:
            html(text, number)
            if re.search(r"<script(?:\s|>)", text, re.I) and "src=" not in text.lower():
                holes.add(f"inline-script@{number}")


def doc_edges(file, body, files, web_root="", public_dir=None, use_markdown_it=True):
    edges, holes, broken = set(), set(), set()

    def link(raw, line):
        if not raw:
            return
        if any(marker in unquote(raw) for marker in ("${", "{{", "<%")):
            holes.add(f"动态地址@{line} {raw}")
            return
        try:
            ref = urlsplit(raw)
        except ValueError:
            holes.add(f"地址无法解析@{line} {raw}")
            return
        if ref.scheme or ref.netloc or not ref.path:
            return
        path = unquote(ref.path)
        if path.startswith("/"):
            bases = [posixpath.join(web_root, path.lstrip("/"))]
            if public_dir:
                bases.append(posixpath.join(public_dir, path.lstrip("/")))
        else:
            bases = [posixpath.join(posixpath.dirname(file), path)]
        found = set()
        for base in bases:
            base = posixpath.normpath(base)
            found.update(p for p in (base, base + "/index.html", base + "/README.md") if p in files)
        if found:
            edges.update(found)
        else:
            broken.add(f"{line} {raw}")

    def html(raw, start):
        parser = _HTML(start, link, holes)
        parser.feed(raw)
        parser.close()

    if file.lower().endswith((".html", ".htm")):
        html(body, 1)
    else:
        _markdown_tokens(body, html, link, holes, use_markdown_it)
    return edges, holes, broken


# ---------- 遍历与清单 ----------

def traverse(entry, target, resolve):
    queue = deque([(entry, [entry])])
    visited, unresolved, cross = set(), set(), []
    while queue:
        file, chain = queue.popleft()
        if file in visited:
            continue
        visited.add(file)
        if file == target:
            return "green", {"chain": chain}
        edges, holes = resolve(file)
        unresolved.update(file + " → " + h for h in holes)
        for e in sorted(edges):
            if file.endswith(".py") and not e.endswith(".py"):
                cross.append([file, e])
            queue.append((e, chain + [e]))
    return ("unknown" if unresolved else "red"), {"visited": sorted(visited), "unresolved": sorted(unresolved),
                                                 "cross_language": sorted(cross)}


@contextmanager
def git_reader(repo, commit):
    with popen(["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as p:
        def read(file):
            if "\n" in file or "\r" in file:
                raise ValueError("文件名含换行")
            p.stdin.write((commit + ":" + file + "\n").encode())
            p.stdin.flush()
            fields = p.stdout.readline().split()
            if len(fields) != 3 or fields[1] != b"blob":
                raise ValueError("固定对象不可读取 " + file)
            blob = p.stdout.read(int(fields[2]))
            if p.stdout.read(1) != b"\n":
                raise ValueError("固定文档读取不完整 " + file)
            return blob.decode("utf-8-sig")
        try:
            yield read
        finally:
            p.stdin.close()


def inventory(kind, commit, repo, spec, dispositions, closures=(), use_markdown_it=True):
    """spec: {"modules": {"entries": [...], "directories": [...]}, "documents": {...}, "web_root"?, "public_dir"?}"""
    if git(repo, "rev-parse", commit + "^{commit}").decode().strip() != commit:
        raise ValueError("需要完整固定提交")
    files = tracked(str(repo), commit)
    registered = {}
    for r in dispositions:
        if (r["deliverable"], r["commit"]) != (kind, commit):
            continue
        if r["path"] not in files or r["status"] not in STATUSES or not r["reason"].strip():
            raise ValueError("孤儿处置缺固定对象、类别或理由")
        if r["path"] in registered:
            raise ValueError("重复孤儿处置 " + r["path"])
        registered[r["path"]] = r["status"]
    proofs = [r for r in closures if (r["deliverable"], r["commit"]) == (kind, commit)]
    module_suffixes = set(MODULE_RESOLVERS) | {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}
    results = {}
    for column, extensions in (("modules", module_suffixes), ("documents", DOC_SUFFIXES)):
        scope = spec.get(column)
        if not scope:
            continue
        population = sorted(f for f in files if PurePosixPath(f).suffix.lower() in extensions and
                            any(not prefix or f.startswith(prefix.rstrip("/") + "/") for prefix in scope["directories"]))
        entries = scope.get("entries", [])
        fixed = {}
        used = []
        broken = []
        for r in proofs:
            if column not in r["columns"]:
                continue
            key = (r["file"], r["hole"])
            if r["entries"][column] != entries or key in fixed or not r["reason"].strip() or r["file"] not in r["blobs"]:
                raise ValueError("固定边缺来源或有重复 " + str(key))
            for path, oid in r["blobs"].items():
                if path not in files or git(repo, "rev-parse", commit + ":" + path).decode().strip() != oid:
                    raise ValueError("固定边证据已变 " + path)
            if not set(r["targets"]) <= files:
                raise ValueError("固定边指向树外对象")
            fixed[key] = r

        with git_reader(repo, commit) as read:
            @lru_cache(None)
            def resolve(f):
                if f == "":
                    return set(entries) & files, set(entries) - files
                suffix = PurePosixPath(f).suffix.lower()
                try:
                    if suffix in (".html", ".htm") or column == "documents" and suffix == ".md":
                        edges, holes, links = doc_edges(f, read(f), files, spec.get("web_root", ""),
                                                        spec.get("public_dir"), use_markdown_it)
                        broken.extend(f + " → " + item for item in sorted(links))
                    elif column == "modules" and suffix in MODULE_RESOLVERS:
                        edges, holes = MODULE_RESOLVERS[suffix](f, read(f), files)
                    else:
                        return set(), set()
                except (ValueError, OSError, SyntaxError, subprocess.SubprocessError) as exc:
                    return set(), {"固定文件解析未闭合 " + type(exc).__name__}
                edges = set(edges)
                open_edges = set()
                for hole in sorted(holes):
                    rule = fixed.get((f, hole))
                    if rule is None:
                        open_edges.add(hole)
                    else:
                        edges.update(rule["targets"])
                        used.append(rule)
                return edges, open_edges
            _, fact = traverse("", None, resolve)
        holes = fact["unresolved"] if entries else ["缺正式入口映射"]
        unused = set(fixed) - {(r["file"], r["hole"]) for r in used}
        if unused:
            raise ValueError("没有在可达图中命中所登记的边 " + str(sorted(unused)))
        remaining = set(population) - set(fact["visited"])
        results[column] = dict(entries=entries, total=len(population), unresolved=holes,
                               resolved=used, broken_links=sorted(broken),
                               registered={f: registered[f] for f in sorted(remaining & registered.keys())},
                               unknown=sorted(remaining - registered.keys()) if holes else [],
                               orphans=[] if holes else sorted(remaining - registered.keys()))
    return {"deliverable": kind, "commit": commit, "inventory": results}
