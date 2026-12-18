"""全文小节检索：search 的扩展。search 只查裁决清单条目；本模块把整个文档库按标题切成小节一起查，
供“联想”式的快速提示（零模型，常驻时单次查询十几毫秒）。

- 中文二字 BM25（小节为索引单位，展示时按文档合并，保留最佳小节）；
- 专名（项目配置的正则，另加裁决条目 key）单列精确索引，不参与模糊匹配；
- 日常问法：概念表（paths.search_concepts）、问法页（Markdown 链接后跟问法）、条目自身的 aliases/questions，
  须整句出现在查询里且至少 3 字，不做短词双向包含；
- 权威分级（配置的路径规则）、已取代条目降权并带出现行后继（复用 search.successors）；
- 前几名沿文内链接、条目出处与专名目录走一跳。

项目专用的东西都在配置 fulltext 段（见 DEFAULTS）；代码不写任何项目名或路径。
慢路（模型扩词）见 expand()：请求交给 matcher（CommandMatcher 接外部小模型），结果再查一遍本索引。
"""
import collections
import fnmatch
import json
import math
import os
import pickle
import posixpath
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .search import normalized, phrase_text, successors
from .util import run

DEFAULTS = {
    "root": None,               # 文档库根目录（相对配置文件）；空则不启用
    "include": [],              # 参与索引的 .md 路径前缀；空 = 全部
    "exclude": [],              # 排除的路径前缀
    "names": [],                # 专名正则（只做精确匹配）；条目 key 总是专名
    "authority": [],            # [{"match": 正则, "label": 名称, "weight": 权重}]，按顺序取第一条
    "default_authority": {"label": "文档", "weight": 1.0},
    "claims_authority": {"label": "裁定", "weight": 1.1},
    "alias_pages": [],          # 问法页：每行 "[标题](目标.md) 问法？问法？"
    "index": None,              # 索引文件；空则放 paths.cache 或系统临时目录
    "top": 8,
    # 另外的语料：[{"name": 前缀名, "root": 目录, "include": [glob], "exclude": [glob], "max_bytes": 上限}]。
    # 出处写成 "<name>:<相对路径>"；glob 用 fnmatch（* 可跨目录）；被 exclude 命中的目录整个剪掉、从不打开。
    # 非 Git 目录按“文件数＋最新修改时间”判断是否变化（每 scan_seconds 查一次）。
    "roots": [],
    "scan_seconds": 60,
    "watch_seconds": 5,         # serve 查主语料 HEAD 的间隔
    # 增量重建：按文件签名（大小＋修改时间；Git 语料另按 git diff 前后提交）只重切改动的文件，全局表照常重算。
    # 改动文件占比超过 full_ratio，或连续增量 full_every 次之后，做一次全量（不用缓存）。
    "full_ratio": 0.2,
    "full_every": 50,
    "catalog": None,            # 目录文件（相对配置）：文中提到的语料路径组成“目录”子集，查询时可按 scope 只取它
    # 以下排名参数在查询时生效，可逐次覆盖（命令行 --weights '<json>'，服务请求 "weights"），不必重建索引。
    "scope": "all",             # all：全部；catalog：目录内文档＋裁决条目；catalog-docs：只取目录内文档
    "aggregate": {"second": 0.3, "rest": 0.0},   # 文档分 = 最高小节 + second×次高 + rest×其余之和
    "low_score": 30.0,          # 最高分低于此且无专名命中时记“低置信”（调用方可据此起慢路）
    "superseded_weight": 0.5,   # 已取代条目的乘数
    "hop": 0.25,                # 一跳加分：来源分 × hop
    "hop_from": 5,              # 从前几名出发走一跳
    "alias_share": 0.6,         # 问法命中加分：最高正文分 × alias_share
    "name_boost": 1.15,         # 专名命中乘数
    "ascii_min_len": 2,         # 查询里的拉丁字母词至少几个字母才计（如 4：the、code 不计）
    "ascii_stop": None,         # 拉丁字母停用词；None 用内置英文常用词表
    "stop_bigrams": None,       # 覆盖内置虚词表
    "expand": {"matcher": None, "glossary": True, "batch": 8, "terms": 12},
}

K1, B = 1.2, 0.75
COMMON = 0.15
TUNABLE = ("scope", "aggregate", "low_score", "superseded_weight", "hop", "hop_from", "alias_share", "name_boost",
           "ascii_min_len", "ascii_stop")
ASCII_STOP = set("""a an and are as at be but by for from has have i if in into is it its no not of on or so that the their
then there these they this to was were will with you your we our can may do does did done just also than which who what when
where why how all any each more most other some such only own same too very s t don should now one two new use used using""".split())
CJK = re.compile(r"[一-鿿]+")
ASC = re.compile(r"[a-z][a-z0-9_\-\.]*[a-z0-9]|[a-z]")
STOP_CHARS = set("的了吗呢吧啊么着过")
STOP_BIGRAMS = set("""一个 然后 这些 那些 之类 东西 如何 这种 那种 以前 部分 应该 可以 需要 什么 怎么 没有 就是 还是 但是
因为 所以 如果 我们 你们 他们 这个 那个 也是 都是 也要 都要 不是 现在 时候 一下 一些 这样 那样 其实 已经 还有 而且 或者 比如""".split())
SEG = re.compile(r"[^一-鿿]+|[的了吗呢吧啊么着过和与或及在是也都就把被让给对从]")
LINK = re.compile(r"\]\(([^)#\s]+\.md)")
ALIAS_LINE = re.compile(r"\[([^\]]+)\]\(([^)#\s]+)(?:#[^)]*)?\)([^\[]*)")
SPLIT = re.compile(r"[？?、，,；;。\n]|\s{2,}|　")


def settings(cfg):
    from .config import merge
    s = merge(DEFAULTS, cfg.data.get("fulltext") or {})
    if not s["root"]:
        raise ValueError("未配置全文检索 fulltext.root")
    return s


def index_path(cfg, s=None):
    s = s or settings(cfg)
    if s["index"]:
        return cfg.path_of(s["index"])
    cache = cfg.path("cache") or Path(tempfile.gettempdir()) / "dtk-cache"
    return Path(cache) / "fulltext.pkl"


# ---------- 切词 ----------

def compile_names(patterns):
    return [re.compile(p) for p in patterns]


def find_names(text, pats):
    found = set()
    for p in pats:
        for m in p.finditer(text):
            found.add(m.group(1) if m.groups() else m.group(0))
    return found


def toks(text, pats=()):
    """中文二字片段＋小写英文词；专名不进模糊词表。"""
    names = {normalized(n) for n in find_names(text, pats)} if pats else set()
    text = normalized(text)
    out = []
    for r in CJK.findall(text):
        out += [r[i:i + 2] for i in range(len(r) - 1)] if len(r) > 1 else [r]
    out += [w for w in ASC.findall(text) if len(w) > 1 and w not in names]
    return out


# ---------- 建索引 ----------

def corpus_commit(root):
    try:
        return run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def head_marker(root):
    """不调 git 的变更探测：读 .git 里 HEAD 指向的提交号（取不到返回 None）。"""
    g = Path(root) / ".git"
    try:
        if g.is_file():
            g = Path(g.read_text(encoding="utf-8").split(":", 1)[1].strip())
        head = (g / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head
        ref = head[4:].strip()
        common = g
        if (g / "commondir").is_file():
            common = (g / (g / "commondir").read_text(encoding="utf-8").strip()).resolve()
        for base in (g, common):
            if (base / ref).is_file():
                return (base / ref).read_text(encoding="utf-8").strip()
        for line in (common / "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split()[0]
    except (OSError, IndexError):
        pass
    return None


def listed(root):
    """Git 仓库取已登记文件（只读，不 fetch 不 checkout）；否则走目录。"""
    try:
        out = run(["git", "-C", str(root), "-c", "core.quotepath=false", "ls-files", "-z"],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        return [p for p in out.split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        return [p.relative_to(root).as_posix() for p in Path(root).rglob("*") if p.is_file()]


def _match(rel, patterns):
    return any(fnmatch.fnmatchcase(rel, pat) for pat in patterns)


SKIP_DIRS = (".git", "node_modules", "__pycache__", ".venv", "venv")


def _reachable(rel_dir, prefixes):
    """这个目录下面可能有 include 命中的文件吗：它在某个 include 的固定前缀之上，或已在前缀之内。"""
    if prefixes is None:
        return True
    d = rel_dir + "/"
    return any(pre.startswith(d) or d.startswith(pre) for pre in prefixes)


def walk_root(spec, base):
    """另一语料里要收的文件：[(相对路径, 绝对路径, 大小, 修改时间)]。exclude 命中的目录不进入；
    不在任何 include 固定前缀路上的目录、skip_dirs（默认 .git、node_modules 等与以点开头的目录）也不进入。"""
    root = base.path_of(spec["root"]) if hasattr(base, "path_of") else Path(spec["root"])
    inc, exc = spec.get("include") or ["*"], spec.get("exclude") or []
    cap = spec.get("max_bytes") or 0
    skip = set(spec.get("skip_dirs", SKIP_DIRS))
    # include 里通配符之前的目录部分；有一条没有固定目录前缀（如 "*.md"）就不按前缀剪
    prefixes = []
    for pat in inc:
        head = re.split(r"[*?\[]", pat, 1)[0]
        if "/" not in head:
            prefixes = None
            break
        prefixes.append(head[:head.rfind("/") + 1])
    root_str = str(root)
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = dirpath[len(root_str):].lstrip("\\/").replace("\\", "/")
        rel_dir = rel_dir + "/" if rel_dir else ""
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith(".")
                             and _reachable(rel_dir + d, prefixes)
                             and not _match(rel_dir + d, exc) and not _match(rel_dir + d + "/", exc))
        for name in sorted(filenames):
            rel = rel_dir + name
            if not _match(rel, inc) or _match(rel, exc):
                continue
            try:
                st = os.stat(os.path.join(dirpath, name))
            except OSError:
                continue
            if cap and st.st_size > cap:
                continue
            out.append((rel, os.path.join(dirpath, name), st.st_size, st.st_mtime))
    return root, out


def root_marker(spec, base, files=None):
    """另一语料的变更标记：Git 取 HEAD，否则“文件数＋最新修改时间＋总大小”（files 为已走过的结果时不再走一遍）。"""
    root = base.path_of(spec["root"])
    head = head_marker(root)
    if head:
        return head, head
    if files is None:
        _, files = walk_root(spec, base)
    latest = max((f[3] for f in files), default=0)
    marker = f"files:{len(files)}:{latest:.0f}:{sum(f[2] for f in files)}"
    return marker, "mtime:" + time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(latest)) if files else "empty"


def authority(path, s):
    for rule in s["authority"]:
        if re.search(rule["match"], path):
            return rule["label"], float(rule["weight"])
    return s["default_authority"]["label"], float(s["default_authority"]["weight"])


def phrases_of(text):
    return [p.strip(" 　`*") for p in SPLIT.split(text) if p.strip(" 　`*")]


CACHE_VERSION = 1


def parse_doc(p, txt, pats):
    """一个文件切成的东西：标题、小节（标题、词频、长度）、文内链接目标、专名。只依赖文件本身。"""
    m = re.match(r"#\s+(.+)", txt)
    base = posixpath.dirname(p)
    parts = []
    for part in re.split(r"(?m)^(?=#{1,3} )", txt):
        if part.strip():
            tf = collections.Counter(toks(part, pats))
            if tf:
                parts.append((part.split("\n", 1)[0].strip("# ").strip()[:60], dict(tf), sum(tf.values())))
    return dict(title=(m.group(1).strip() if m else posixpath.basename(p))[:80],
                links=sorted({posixpath.normpath(posixpath.join(base, l)) for l in LINK.findall(txt)}),
                names=sorted(find_names(txt, pats)), parts=parts)


def _cache_path(out):
    return Path(str(out) + ".files.pkl")


def _changed_by_git(root, old, new):
    if not old or not new or old == new:
        return set()
    try:
        out = run(["git", "-C", str(root), "-c", "core.quotepath=false", "diff", "--name-only", "-z", old, new],
                  capture_output=True, text=True, encoding="utf-8", check=True).stdout
        return {x for x in out.split("\0") if x}
    except (OSError, subprocess.CalledProcessError):
        return set()


def build(cfg, out=None, incremental=False):
    """建索引。incremental：只重切签名变了的文件（新增、修改；删除的丢掉），其余取上次的切分缓存；
    全局表（倒排、频次、链接、专名、问法、裁决条目）每次都由全部文件的切分结果重算，所以与全量结果一致。"""
    t0 = time.time()
    s = settings(cfg)
    root = cfg.path_of(s["root"])
    pats = compile_names(s["names"])
    files = [p for p in listed(root) if p.endswith(".md")
             and (not s["include"] or p.startswith(tuple(s["include"])))
             and not (s["exclude"] and p.startswith(tuple(s["exclude"])))]
    units, uid = [], {}
    catalog = set()
    if s["catalog"]:
        listing = cfg.path_of(s["catalog"]).read_text(encoding="utf-8")
        # 整词匹配（按分隔符切开），免得短路径因是长路径的一段而被算进来。
        catalog = set(files) & set(re.split(r"[\s｜|()\[\]<>`\"'，、；：,;]+", listing))

    def add(key, path, title, auth, state=None, superseded=False, succ=()):
        uid[key] = len(units)
        units.append(dict(id=key, path=path, title=title, auth=auth[0], w=auth[1], state=state,
                          superseded=superseded, successors=list(succ), cat=key.startswith("claim:") or key in catalog))
        return uid[key]

    secs, tfs = [], []
    names = collections.defaultdict(set)
    links = collections.defaultdict(set)
    dirs = collections.defaultdict(set)
    texts = {}
    sources = [(p, root / p) for p in sorted(files)]
    markers, commits = {}, {}
    for spec in s["roots"]:
        _, extra = walk_root(spec, cfg)
        sources += [(spec["name"] + ":" + rel, Path(full)) for rel, full, _, _ in extra]
        markers[spec["name"]], commits[spec["name"]] = root_marker(spec, cfg, extra)
    out = Path(out) if out else index_path(cfg, s)
    commit = corpus_commit(root)
    cache = None
    if incremental and _cache_path(out).exists():
        try:
            with open(_cache_path(out), "rb") as f:
                cache = pickle.load(f)
            if cache.get("v") != CACHE_VERSION or cache.get("names") != s["names"]:
                cache = None
        except (OSError, pickle.UnpicklingError, EOFError, AttributeError):
            cache = None
    entries = (cache or {}).get("files", {})
    forced = _changed_by_git(root, (cache or {}).get("commit"), commit) if cache else set()
    mode = "incremental" if cache else "full"
    sigs = {}
    for p, full in sources:      # 每个文件只 stat 一次
        try:
            st = full.stat()
            sigs[p] = (st.st_size, st.st_mtime_ns)
        except OSError:
            pass
    if cache:   # 改动太多或连续增量太多：这次做全量对账
        changed = 0
        for p, _ in sources:
            e = entries.get(p)
            if p in sigs and (not e or e["sig"] != sigs[p] or p in forced):
                changed += 1
        changed += len(set(entries) - {p for p, _ in sources})
        if changed > float(s["full_ratio"]) * max(len(sources), 1) or cache.get("incrementals", 0) >= int(s["full_every"]):
            entries, mode = {}, "full"
    fresh, reparsed = {}, 0
    for p, full in sources:
        sig = sigs.get(p)
        if sig is None:
            continue
        e = entries.get(p)
        if not e or e["sig"] != sig or p in forced:
            try:
                txt = full.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            e = dict(parse_doc(p, txt, pats), sig=sig)
            reparsed += 1
        fresh[p] = e
    removed = len(set(entries) - set(fresh))
    for p, e in fresh.items():
        i = add(p, p, e["title"], authority(p, s))
        for seg in p.split("/")[:-1]:
            dirs[seg.casefold()].add(i)
    for p, e in fresh.items():
        i = uid[p]
        texts[p] = True
        for tgt in e["links"]:
            if tgt in uid and uid[tgt] != i:
                links[i].add(uid[tgt])
        for n in e["names"]:
            names[n].add(i)
        for heading, tf, length in e["parts"]:
            secs.append((i, heading, length))
            tfs.append(tf)

    # 裁决清单条目：独立单元；已取代的带现行后继。
    alias = []
    claims = {}
    cp = cfg.path("claims")
    if cp and cp.exists():
        with cp.open(encoding="utf-8") as f:
            claims = {r["key"]: r for r in map(json.loads, filter(str.strip, f))}
    for key, r in claims.items():
        succ = [{"key": x["key"], "title": x["title"], "path": x["page"] + "#" + x["anchor"]}
                for x in successors(r, claims)] if r.get("state") == "S" else []
        i = add("claim:" + key, r["page"] + "#" + r["anchor"], r["title"],
                (s["claims_authority"]["label"], float(s["claims_authority"]["weight"])),
                state=r.get("state"), superseded=r.get("state") == "S", succ=succ)
        text = "\n".join([r["title"], *r.get("aliases", []), *r.get("questions", []), r.get("rule", ""), r.get("scope", "")])
        tf = collections.Counter(toks(text, pats))
        if tf:
            secs.append((i, r["title"][:60], sum(tf.values()))); tfs.append(tf)
        for n in {key, *r.get("ids", [])} | find_names(text, pats):
            names[n].add(i)
        if r["page"] in uid:
            links[i].add(uid[r["page"]])
        for ref in r.get("refs", []):
            if ref and ref[0] in uid:
                links[i].add(uid[ref[0]])
        for ph in [*r.get("aliases", []), *r.get("questions", [])]:
            alias.append((ph, [i], "问法"))

    cpath = cfg.path("search_concepts")
    if cpath and cpath.exists():
        for group in json.loads(cpath.read_text(encoding="utf-8")):
            targets = [uid["claim:" + k] for k in group.get("rules", []) if "claim:" + k in uid]
            for ph in group.get("phrases", []) + ([group["formal"]] if group.get("formal") else []):
                if targets:
                    alias.append((ph, targets, "问法"))
    for page in s["alias_pages"]:
        f = root / page
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            for title, target, rest in ALIAS_LINE.findall(line):
                tgt = posixpath.normpath(posixpath.join(posixpath.dirname(page), target))
                if tgt in uid:
                    for ph in [title] + phrases_of(rest):
                        alias.append((ph, [uid[tgt]], "问法"))
    table = collections.defaultdict(set)
    for ph, ts, _ in alias:
        ph = phrase_text(ph)
        if len(ph) >= 3 and not ph.isascii():
            table[ph].update(ts)

    df = collections.Counter()
    for tf in tfs:
        df.update(tf.keys())
    post = collections.defaultdict(list)
    for n, tf in enumerate(tfs):
        for w, c in tf.items():
            post[w].append((n, c))
    N = len(secs)
    glossary = []
    if cpath and cpath.exists():
        glossary = [(g.get("formal") or "") + "：" + "、".join(g.get("phrases", [])[:8])
                    for g in json.loads(cpath.read_text(encoding="utf-8"))]
    idx = dict(schema="dtk-fulltext-v2", commit=commit, head=head_marker(root), root=str(root),
               built=time.time(), units=units, secs=secs, post=dict(post), df=dict(df), N=N,
               avg=sum(x[2] for x in secs) / max(N, 1), links={k: sorted(v) for k, v in links.items()},
               names={k: sorted(v) for k, v in names.items()}, dirs={k: sorted(v) for k, v in dirs.items()},
               alias={k: sorted(v) for k, v in table.items()}, names_re=s["names"], glossary=glossary,
               claim_keys=sorted(claims),
               stop=s["stop_bigrams"], catalog_docs=len(catalog), params=default_params(s),
               markers=markers, commits=commits)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not (mode == "incremental" and reparsed == 0 and removed == 0 and commit == cache.get("commit")):
        ctmp = _cache_path(out).with_name(_cache_path(out).name + f".{os.getpid()}.tmp")
        with open(ctmp, "wb") as f:     # 切分缓存：文件没变时不重写
            pickle.dump(dict(v=CACHE_VERSION, names=s["names"], commit=commit, files=fresh,
                             incrementals=(cache.get("incrementals", 0) + 1) if mode == "incremental" else 0),
                        f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(ctmp, _cache_path(out))
    tmp = out.with_name(out.name + f".{os.getpid()}.tmp")
    with open(tmp, "wb") as f:
        pickle.dump(idx, f, protocol=pickle.HIGHEST_PROTOCOL)
    for attempt in range(10):       # Windows：目标文件可能正被别的进程（刚退出的服务、杀毒扫描）短暂占用
        try:
            os.replace(tmp, out)
            break
        except PermissionError:
            if attempt == 9:
                os.unlink(tmp)
                raise
            time.sleep(0.5)
    return dict(commit=idx["commit"], corpora=commits, mode=mode, reparsed=reparsed, removed=removed,
                docs=len(texts), catalog_docs=len(catalog), claims=len(claims), sections=N, terms=len(df),
                phrases=len(table), seconds=round(time.time() - t0, 2), index=str(out),
                mb=round(out.stat().st_size / 1e6, 1))


def default_params(s):
    weights = {r["label"]: float(r["weight"]) for r in s["authority"]}
    weights.setdefault(s["default_authority"]["label"], float(s["default_authority"]["weight"]))
    weights.setdefault(s["claims_authority"]["label"], float(s["claims_authority"]["weight"]))
    return dict({k: s[k] for k in TUNABLE}, authority=weights)


def params(idx, override=None):
    """索引里记下的默认排名参数，叠加本次覆盖（authority 与 aggregate 逐键合并）。"""
    p = json.loads(json.dumps(idx["params"]))
    for k, v in (override or {}).items():
        if k in ("authority", "aggregate"):
            p[k].update(v)
        elif k in TUNABLE:
            p[k] = v
        else:
            raise ValueError("未知的排名参数 " + k + "（可用：authority、" + "、".join(TUNABLE) + "）")
    if p["scope"] not in ("all", "catalog", "catalog-docs"):
        raise ValueError("scope 只能是 all、catalog 或 catalog-docs")
    return p


SCHEMA = "dtk-fulltext-v2"


class IndexMismatch(ValueError):
    """索引文件缺失、读不了或版本不符：重建即可。"""


def load(path):
    import gc
    try:
        with open(path, "rb") as f:
            gc.disable()            # 载入几百万个小对象时不触发回收
            try:
                idx = pickle.load(f)
            finally:
                gc.enable()
        # 索引只读：移出回收器的扫描范围，免得常驻服务每次完整回收都停顿上百毫秒。
        gc.freeze()
    except FileNotFoundError:
        raise IndexMismatch("全文索引不存在，请先 fulltext build")
    except (OSError, pickle.UnpicklingError, EOFError, AttributeError, ImportError) as exc:
        raise IndexMismatch("全文索引读不了（" + type(exc).__name__ + "），请重建")
    if not isinstance(idx, dict) or idx.get("schema") != SCHEMA:
        raise IndexMismatch("全文索引版本不符（" + str(isinstance(idx, dict) and idx.get("schema")) + "，需 " + SCHEMA + "），请重建")
    idx["_pats"] = compile_names(idx["names_re"])
    idx["_stop"] = set(idx["stop"]) if idx["stop"] is not None else STOP_BIGRAMS
    idx["_keys"] = set(idx["claim_keys"])
    return idx


def load_or_build(cfg, path=None, notice=None):
    """载入索引；缺失、读不了或版本不符时就地重建再载入（notice 收到原因）。"""
    path = Path(path) if path else index_path(cfg)
    try:
        idx = load(path)
    except IndexMismatch as exc:
        if notice:
            notice(str(exc) + "；正在重建")
        build(cfg, path)
        idx = load(path)
    idx["params"] = default_params(settings(cfg))   # 排名参数以当前配置为准，不用建索引时的
    return idx


# ---------- 查询 ----------

def _stop(w, stop):
    return w in stop or (len(w) == 2 and (w[0] in STOP_CHARS or w[1] in STOP_CHARS))


def phrase_df(idx, phrase):
    """多少个单元（文档或裁决条目）含有这个词的全部二字片段：词频的上界（宁可说它常见）。
    返回 (单元数, 占全部单元的比例)。"""
    w = normalized(phrase)
    pieces = [w[i:i + 2] for i in range(len(w) - 1)] if CJK.fullmatch(w) else [w]
    secs, post = idx["secs"], idx["post"]
    units = None
    for piece in dict.fromkeys(pieces):
        found = {secs[n][0] for n, _ in post.get(piece, ())}
        units = found if units is None else units & found
        if not units:
            return 0, 0.0
    count = len(units or ())
    return count, count / max(len(idx["units"]), 1)


def novel_terms(text, df):
    """新话题词：按标点与虚词切开后，所有二字片段都不在库里的段。"""
    return [seg for seg in SEG.split(normalized(text))
            if len(seg) >= 2 and all(df.get(seg[i:i + 2], 0) == 0 for i in range(len(seg) - 1))]


def hit_words(text, matched):
    """把命中的二字片段拼回查询里的连续原文。"""
    out = []
    for r in CJK.finditer(normalized(text)):
        w = r.group(); cover = [False] * len(w)
        for i in range(len(w) - 1):
            if w[i:i + 2] in matched:
                cover[i] = cover[i + 1] = True
        i = 0
        while i < len(w):
            if cover[i]:
                j = i
                while j < len(w) and cover[j]:
                    j += 1
                out.append(w[i:j]); i = j
            else:
                i += 1
    out += [w for w in ASC.findall(normalized(text)) if w in matched]
    return list(dict.fromkeys(out))


def query(idx, text, limit=None, extra=(), exclude=(), weights=None):
    limit = limit or 8
    secs, post, df, N, avg, units = idx["secs"], idx["post"], idx["df"], idx["N"], idx["avg"], idx["units"]
    pats, stop = idx["_pats"], idx["_stop"]
    p = params(idx, weights)
    w_of = lambda u: p["authority"].get(units[u]["auth"], units[u]["w"])  # noqa: E731
    scope = p["scope"]
    in_scope = (lambda u: True) if scope == "all" else \
        (lambda u: units[u]["cat"] and (scope == "catalog" or not units[u]["id"].startswith("claim:")))
    agg = p["aggregate"]
    q = collections.Counter(toks(text, pats))
    for w in extra:
        q.update({t: 2 for t in toks(w, pats)})
    sc = collections.Counter()
    words = collections.defaultdict(set)
    ascii_stop = set(p["ascii_stop"]) if p["ascii_stop"] is not None else ASCII_STOP
    for w, qc in q.items():
        nd = df.get(w, 0)
        if nd == 0 or nd > max(N * COMMON, 20) or _stop(w, stop):   # 太常见的词不计（小语料不套用）
            continue
        if w.isascii() and (len(w) < int(p["ascii_min_len"]) or w in ascii_stop):
            continue
        idf = math.log(1 + (N - nd + 0.5) / (nd + 0.5))
        for n, c in post[w]:
            sc[n] += min(qc, 3) * idf * c * (K1 + 1) / (c + K1 * (1 - B + B * secs[n][2] / avg))
            words[n].add(w)
    per = collections.defaultdict(list)
    for n, v in sc.items():
        per[secs[n][0]].append((v, n))
    ds, best_sec = {}, {}
    for u, l in per.items():
        if not in_scope(u):
            continue
        l.sort(reverse=True)
        ds[u] = (l[0][0] + agg.get("second", 0) * (l[1][0] if len(l) > 1 else 0)
                 + agg.get("rest", 0) * sum(v for v, _ in l[2:])) * w_of(u)
        best_sec[u] = l[0][1]
    best = max(ds.values()) if ds else 0.0
    base = max(best, 1.0)
    flat = phrase_text(text + "".join(extra))
    alias_hits = collections.defaultdict(list)
    for ph, targets in idx["alias"].items():
        if ph in flat:
            for u in targets:
                alias_hits[u].append(ph)
    for u, phs in alias_hits.items():
        if in_scope(u):
            ds[u] = ds.get(u, 0) + p["alias_share"] * max(best, p["low_score"]) * (1.3 if len(phs) > 1 else 1.0) * w_of(u)
    named = collections.defaultdict(list)
    keys = idx["_keys"]
    qnames = find_names(text, pats) | {w for w in re.findall(r"[\w\-]{3,}", text) if w in keys}
    for nm in qnames:
        targets = set(idx["names"].get(nm, ())) | set(idx["dirs"].get(nm.casefold(), ()))
        for u in targets:
            if not in_scope(u):
                continue
            if u in ds:
                ds[u] *= p["name_boost"]
            else:
                ds[u] = base * 0.3
            if u in idx["dirs"].get(nm.casefold(), ()):
                ds[u] += base * 0.3
            named[u].append(nm)
    for u in ds:
        if units[u]["superseded"]:
            ds[u] *= p["superseded_weight"]
    ex = set(exclude)

    def ranked():
        return [u for u in sorted(ds, key=lambda u: (-ds[u], u)) if units[u]["path"] not in ex and units[u]["id"] not in ex]
    rank = ranked()
    hopped = {}
    if p["hop"] and ds:
        bonus = collections.Counter()
        # 一跳从全部排名出发（含被排除的出处：正在读的文件也应带出它链接的文档）。
        for u in sorted(ds, key=lambda u: (-ds[u], u))[:int(p["hop_from"])]:
            for nb in idx["links"].get(u, ()):
                if in_scope(nb):
                    bonus[nb] += p["hop"] * ds[u]
                    hopped.setdefault(nb, u)
        for nb, v in bonus.items():
            ds[nb] = ds.get(nb, 0) + v
        rank = ranked()
    results = []
    for u in rank[:limit]:
        x = units[u]
        sec = best_sec.get(u)
        why = []
        if sec is not None:
            why.append(f"小节「{secs[sec][1]}」")
        if alias_hits.get(u):
            why.append("问法「" + "」「".join(alias_hits[u][:2]) + "」")
        if named.get(u):
            why.append("专名 " + "、".join(sorted(set(named[u]))))
        if not why and u in hopped:
            why.append("一跳：自 " + units[hopped[u]]["path"])
        results.append(dict(path=x["path"], page=x["path"].split("#", 1)[0],
                            key=x["id"][6:] if x["id"].startswith("claim:") else None,
                            title=x["title"], section=secs[sec][1] if sec is not None else None,
                            hits=hit_words(text + " " + " ".join(extra), words[sec]) if sec is not None else [],
                            authority=x["auth"], state=x["state"], superseded=x["superseded"],
                            successors=x["successors"], why="；".join(why), score=round(ds[u], 2)))
    return dict(commit=idx["commit"], corpora=idx.get("commits", {}), results=results, best=round(best, 2),
                low_confidence=best < p["low_score"] and not any(named.values()), novel=novel_terms(text, df),
                scope=scope)


# ---------- 慢路：模型扩词 ----------

EXPAND_SCHEMA = "fulltext-expand-v1"
EXPAND_PROMPT = """你是检索扩词器，服务一个设计文档库。对每个编号的输入（用户原话或方案片段），给出 6–12 个中文检索词：
文档库里可能用的正式说法、同义改写、上位概念、相关机制词。不要解释，不要复述原句，专名原样保留。
只输出一个 JSON 对象：{"1": ["词", ...], "2": [...]}。"""


def expand_request(idx, texts, s):
    system = EXPAND_PROMPT
    if s["expand"]["glossary"] and idx.get("glossary"):
        system += "\n文档库常用概念（正式名：日常问法）：\n" + "\n".join(idx["glossary"])
    return {"schema": EXPAND_SCHEMA, "system": system,
            "input": "\n\n".join(f"{i}. {t}" for i, t in enumerate(texts, 1))}


def expand(cfg, jobs, matcher_spec=None, workdir=None, weights=None):
    """jobs: [{"id", "text", "exclude"?}] → {"results": {id: {"terms", "query"}}, "usage", "seconds"}。
    请求与结果都走文件，matcher 用 matcher.from_spec（CommandMatcher 接外部模型）。"""
    from . import matcher as matchers
    s = settings(cfg)
    idx = load_or_build(cfg, index_path(cfg, s))
    jobs = jobs[:int(s["expand"]["batch"])]
    spec = matcher_spec or s["expand"]["matcher"]
    m = matchers.from_spec(spec)
    work = Path(workdir or tempfile.mkdtemp(prefix="dtk-expand-"))
    work.mkdir(parents=True, exist_ok=True)
    req, res = work / "request.json", work / "result.json"
    req.write_text(json.dumps(expand_request(idx, [j["text"][:1500] for j in jobs], s), ensure_ascii=False),
                   encoding="utf-8")
    t = time.time()
    error = None
    try:
        got = m.run(req, res) or {}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:   # 匹配器失败：不扩词，调用方照常放行
        got, error = {}, repr(exc)[:300]
    seconds = round(time.time() - t, 2)
    if not isinstance(got, dict):
        got = {}
    usage = got.pop("_usage", None)
    out = {}
    for i, j in enumerate(jobs, 1):
        terms = [w for w in (got.get(str(i)) or got.get(i) or []) if isinstance(w, str)][:int(s["expand"]["terms"])]
        out[j["id"]] = {"terms": terms, "query": query(idx, j["text"], extra=terms, exclude=j.get("exclude", ()),
                                                       limit=j.get("limit"), weights=weights) if terms else None}
    return {"results": out, "usage": usage, "seconds": seconds, "matcher": m.name, "error": error}


# ---------- 常驻服务 ----------

def single_instance(lock_path):
    """独占锁：同一 port_file 只允许一个服务。拿到锁返回打开的文件（进程活着就一直持有），拿不到返回 None。"""
    Path(lock_path).parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def serve(cfg, port_file, port=0, watch_seconds=None, log=None):
    """127.0.0.1 上每行一个 JSON 请求：{"token","op":"query|status|stop", "q","n","extra","exclude"}。
    端口与令牌写入 port_file。同一 port_file 只起一个服务（独占锁），后起的直接退出。端口先开、先写 port_file，
    再载入或重建索引（其间查询答“索引未就绪”），免得调用方在长时间重建里以为没有服务、再拉起一个。
    语料 HEAD 变了就在子进程重建再换上；重建期间旧索引照答并标 stale。"""
    import secrets
    import socketserver
    import sys
    import threading
    s = settings(cfg)
    port_file = Path(port_file)
    held = single_instance(port_file.with_name(port_file.name + ".lock"))
    if held is None:
        if log:
            with open(log, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%dT%H:%M:%S ") + f"已有服务持有 {port_file.name}.lock，本进程 {os.getpid()} 退出\n")
        return False
    watch_seconds = float(watch_seconds or s["watch_seconds"])
    root = cfg.path_of(s["root"])
    path = index_path(cfg, s)
    token = secrets.token_hex(16)
    state = {"idx": None, "rebuilding": False, "served": 0, "started": time.time()}
    lock = threading.Lock()

    def note(msg):
        if log:
            with open(log, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%dT%H:%M:%S ") + msg + "\n")

    def current_params():
        # 配置文件改了就重读：排名参数改动不必重启服务。
        try:
            stamp = Path(cfg.source).stat().st_mtime
            if stamp != state.get("cfg_stamp"):
                from .config import load as load_config
                state["cfg_params"] = default_params(settings(load_config(cfg.source)))
                state["cfg_stamp"] = stamp
        except (OSError, ValueError, AttributeError):
            state.setdefault("cfg_params", default_params(s))
        return state["cfg_params"]

    def swap():
        idx = load(path)
        idx["params"] = current_params()
        query(idx, "预热 warm 历史 地面")
        with lock:
            state["idx"] = idx

    def rebuild():
        state["rebuilding"] = True
        try:
            r = run([sys.executable, "-B", "-m", "dtk", "--config", str(cfg.source), "fulltext", "build", "--incremental"],
                    cwd=str(Path(__file__).resolve().parent.parent), capture_output=True, text=True,
                    encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            if r.returncode:
                note("重建失败：" + (r.stderr or r.stdout)[-600:])
                return
            swap()
            try:
                info = json.loads(r.stdout)
                note(f"索引就绪 {state['idx']['commit']}（{info.get('mode')}，重切 {info.get('reparsed')} 个、"
                     f"删 {info.get('removed')} 个，{info.get('seconds')} s）")
            except ValueError:
                note("索引就绪 " + str(state["idx"]["commit"]))
        except Exception as exc:
            note("重建出错：" + repr(exc))
        finally:
            state["rebuilding"] = False

    def extra_moved():
        idx = state["idx"]
        if idx is None:
            return None
        for spec in s["roots"]:
            marker, _ = root_marker(spec, cfg)
            if marker != (idx.get("markers") or {}).get(spec["name"]):
                return spec["name"]
        return None

    def initial():
        if path.exists():
            try:
                swap()
            except Exception as exc:
                note("载入失败，将重建：" + str(exc))
        if state["idx"] is None or (head_marker(root) and head_marker(root) != state["idx"]["head"]) or extra_moved():
            rebuild()

    def watch():
        last_scan = time.time()
        while True:
            time.sleep(watch_seconds)
            if not state["idx"] or state["rebuilding"]:
                continue
            h = head_marker(root)
            moved = ("主语料 " + h) if h and h != state["idx"]["head"] else None
            if not moved and s["roots"] and time.time() - last_scan >= float(s["scan_seconds"]):
                last_scan = time.time()
                name = extra_moved()
                moved = ("语料 " + name) if name else None
                state["extra_stale"] = bool(name)
            if moved:
                note("语料已变：" + moved)
                rebuild()
                state["extra_stale"] = False

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                req = json.loads(self.rfile.readline(1 << 20).decode("utf-8"))
                if req.get("token") != token:
                    return self.send({"error": "token"})
                op = req.get("op", "query")
                idx = state["idx"]
                if idx is not None:
                    idx["params"] = current_params()
                if op == "status":
                    return self.send({"pid": os.getpid(), "commit": idx and idx["commit"], "head": head_marker(root),
                                      "rebuilding": state["rebuilding"], "served": state["served"],
                                      "uptime": round(time.time() - state["started"])})
                if op == "df":            # 词的文档频次（上界）：{"words": [...]} → {"ratios": {词: 比例}, "counts": {...}}
                    if idx is None:
                        return self.send({"error": "索引未就绪"})
                    words = [str(w) for w in (req.get("words") or [])][:50]
                    got = {w: phrase_df(idx, w) for w in words}
                    return self.send({"ratios": {w: round(v[1], 6) for w, v in got.items()},
                                      "counts": {w: v[0] for w, v in got.items()}, "units": len(idx["units"])})
                if op == "stop":
                    self.send({"stopping": True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
                if idx is None:
                    return self.send({"error": "索引未就绪"})
                t = time.perf_counter()
                r = query(idx, str(req.get("q", ""))[:8000], limit=int(req.get("n") or s["top"]),
                          extra=req.get("extra") or (), exclude=req.get("exclude") or (), weights=req.get("weights"))
                r["ms"] = round((time.perf_counter() - t) * 1000, 1)
                r["stale"] = state["rebuilding"] or state.get("extra_stale", False) or head_marker(root) not in (None, idx["head"])
                state["served"] += 1
                self.send(r)
            except Exception as exc:
                note("请求出错：" + repr(exc))
                try:
                    self.send({"error": repr(exc)})
                except OSError:
                    pass

        def send(self, obj):
            self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True

    srv = Server(("127.0.0.1", port), Handler)
    port_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = port_file.with_name(port_file.name + ".tmp")
    tmp.write_text(json.dumps({"port": srv.server_address[1], "token": token, "pid": os.getpid(),
                               "started": state["started"]}), encoding="utf-8")
    os.replace(tmp, port_file)
    note(f"服务 127.0.0.1:{srv.server_address[1]}")
    server_thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5})
    server_thread.start()
    try:
        state["rebuilding"] = True          # 载入或首次重建期间：查询答“索引未就绪”
        initial()
        state["rebuilding"] = False
        threading.Thread(target=watch, daemon=True).start()
        server_thread.join()
    finally:
        srv.shutdown()
        held.close()
        try:
            if json.loads(port_file.read_text(encoding="utf-8")).get("pid") == os.getpid():
                port_file.unlink()
        except (OSError, ValueError):
            pass
