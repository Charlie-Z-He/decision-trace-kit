"""按工作对象（交付物、路径、话题、任务号）反查现行原话片段。索引是可重建的派生缓存。

来源：checks/scope_lookup.py（原项目防漏体系，已对照其正式版同步）。通用化改动：
- 交付物→领域取自项目配置，不再读 concepts.json 的 domains；
- 缓存地址由范围目录内容与配置摘要寻址，存于配置的 cache 目录或系统临时目录；
  原脚本用 Git 树号寻址并要求范围目录已提交（行为变化，见 docs/zh-CN/provenance.md）；
- 收尾回填只保留“曾参考”一级；“同版路径已验证”依赖项目探针，未迁入；
- 开工钩子里按分支、路径猜交付物的项目专用逻辑已去掉。

范围目录文件：
  sources.jsonl   已读原件（id、subject、question、answer、domains、sha256）
  pending.jsonl   未整理原件，字段同上，只机械提取
  pre-cutover-receipts.jsonl  关系声明强制前已落盘的原件（可选），与 pending 同等对待
  fragments.jsonl 原话片段（id、anchor、quote、summary、topics、kinds、state）
  relations.jsonl 片段级关系（old、new、mode=replace/narrow/supplement、topics）
  concepts.json   terms（话题→同义词）、parents、paths（路径前缀→话题）、path_aliases、exclusions
"""
from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from .util import dump, records

FILES = ("sources.jsonl", "pending.jsonl", "pre-cutover-receipts.jsonl", "fragments.jsonl", "relations.jsonl",
         "concepts.json")
EMPTY_CONCEPTS = {"terms": {}, "parents": {}, "paths": {}, "path_aliases": {}, "exclusions": []}


def concepts_of(folder):
    path = folder / "concepts.json"
    data = json.loads(path.read_bytes()) if path.exists() else {}
    return {**EMPTY_CONCEPTS, **data}


def concepts(config, paths, topics):
    words = " ".join(topics).casefold()
    tags = {tag for tag, names in config["terms"].items() if any(n.casefold() in words for n in names)}
    for path in paths:
        path = config.get("path_aliases", {}).get(path, path)
        for prefix, mapped in config["paths"].items():
            if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
                tags.update(mapped)
    result = set(tags)
    pending = list(tags)
    while pending:
        for parent in config["parents"].get(pending.pop(), []):
            if parent not in result:
                result.add(parent)
                pending.append(parent)
    return tags, result


def build(db, folder, deliverables, leads_limit=3):
    config = concepts_of(folder)
    config["domains"] = deliverables
    config["leads_limit"] = leads_limit
    sources = {s["id"]: s for s in records(folder / "sources.jsonl")}
    db.executescript("""
        CREATE TABLE config(value TEXT);
        CREATE TABLE fragment(id TEXT PRIMARY KEY, content TEXT);
        CREATE TABLE scope(kind TEXT, topic TEXT, id TEXT, PRIMARY KEY(kind,topic,id));
        CREATE TABLE relation(old TEXT, new TEXT, mode TEXT, topics TEXT, PRIMARY KEY(old,new));
        CREATE TABLE pending(domain TEXT, id TEXT, PRIMARY KEY(domain,id));
        CREATE TABLE origin(anchor TEXT, id TEXT, PRIMARY KEY(anchor,id));
    """)
    db.execute("INSERT INTO config VALUES(?)", (dump(config),))
    fragments = records(folder / "fragments.jsonl")
    for item in fragments:
        source = sources.get(item["anchor"])
        if source is None:
            raise ValueError("片段的原件不在 sources.jsonl " + item["id"])
        if not item["quote"] or source["answer"].count(item["quote"]) != 1:
            raise ValueError("原话片段定位失败 " + item["id"])
        row = item | {"question": source["question"], "subject": source["subject"], "source_sha256": source["sha256"]}
        db.execute("INSERT INTO fragment VALUES(?,?)", (row["id"], dump(row)))
        db.execute("INSERT INTO origin VALUES(?,?)", (row["anchor"], row["id"]))
        db.executemany("INSERT INTO scope VALUES(?,?,?)",
                       ((k, t, row["id"]) for k in row["kinds"] for t in row["topics"]))
    graph = {}
    for link in records(folder / "relations.jsonl"):
        old, new, mode = (link[k] for k in ("old", "new", "mode"))
        if mode not in ("replace", "narrow", "supplement") or (mode == "narrow" and not link["topics"]):
            raise ValueError("关系或适用范围错误")
        for key in (old, new):
            if not db.execute("SELECT 1 FROM fragment WHERE id=?", (key,)).fetchone():
                raise ValueError("关系缺少片段 " + key)
        graph.setdefault(old, []).append(new)
        db.execute("INSERT INTO relation VALUES(?,?,?,?)", (old, new, mode, dump(link["topics"])))
    visited = set()

    def check(key, trail):
        if key in trail:
            raise ValueError("取代或补充关系形成环")
        if key not in visited:
            for dest in graph.get(key, []):
                check(dest, trail | {key})
            visited.add(key)
    for key in graph:
        check(key, set())
    # 一份原件编目了几个片段不等于整份已覆盖：其余有实义的字符仍待核。
    assigned = {}
    for content, in db.execute("SELECT content FROM fragment"):
        row = json.loads(content)
        assigned.setdefault(row["anchor"], []).append(row["quote"])
    untouched = records(folder / "pending.jsonl") + records(folder / "pre-cutover-receipts.jsonl")
    backlog = list(untouched)
    for key, source in sources.items():
        residual = source["answer"]
        for quote in sorted(assigned.get(key, []), key=len, reverse=True):
            residual = residual.replace(quote, "")
        if any(char.isalnum() for char in residual):
            backlog.append({"id": key, "domains": source["domains"]})
    from .terms import install
    install(db, [*sources.values(), *untouched], fragments, {r["id"] for r in backlog})
    for item in backlog:
        db.executemany("INSERT OR IGNORE INTO pending VALUES(?,?)", ((d, item["id"]) for d in item["domains"] or ["*"]))
    db.execute("CREATE TABLE counts(kind TEXT PRIMARY KEY, n INTEGER)")
    for kind, domains in deliverables.items():
        keys = ["*", *domains]
        count = db.execute("SELECT count(DISTINCT id) FROM pending WHERE domain IN (" +
                           ",".join("?" for _ in keys) + ")", keys).fetchone()[0]
        db.execute("INSERT INTO counts VALUES(?,?)", (kind, count))
    db.commit()


def index_key(cfg):
    h = hashlib.sha256()
    h.update(b"dtk-scope-v1\n")
    h.update(dump(cfg.deliverables).encode())
    h.update(str(cfg["matching"]["pending_leads"]).encode())
    for name in FILES:
        path = cfg.scope_dir / name
        h.update(name.encode() + b"\0" + (path.read_bytes() if path.exists() else b"") + b"\0")
    return h.hexdigest()


@contextmanager
def connect(cfg, store=None, create_store=False):
    """打开（必要时先建）索引。缓存先建在临时文件再原子发布，失败不覆盖旧缓存。"""
    key = index_key(cfg)
    base = cfg.path("cache") or Path(tempfile.gettempdir()) / "dtk-scope"
    location = base / key
    location.mkdir(parents=True, exist_ok=True)
    path = location / "scope.sqlite"
    if not path.exists():
        fd, tmp = tempfile.mkstemp(dir=location)
        os.close(fd)
        try:
            db = sqlite3.connect(tmp)
            try:
                build(db, cfg.scope_dir, cfg.deliverables, cfg["matching"]["pending_leads"])
            finally:
                db.close()
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass
        finally:
            os.unlink(tmp)
    db = sqlite3.connect(path)
    try:
        use_store = store is not None and (create_store or (store / "scope-observations.sqlite").exists())
        attach_observations(db, str(store / "scope-observations.sqlite") if use_store else ":memory:")
        yield db
    finally:
        db.close()


def attach_observations(db, path):
    db.execute("ATTACH DATABASE ? AS evidence", (path,))
    db.executescript("""CREATE TABLE IF NOT EXISTS evidence.observed(
        task TEXT, ref TEXT, path TEXT, id TEXT, level TEXT,
        PRIMARY KEY(task,ref,path,id));
        CREATE INDEX IF NOT EXISTS evidence.by_path ON observed(path);""")


def lookup(db, kind, paths, topics, page=1, history=False, task=None, page_size=6):
    if page < 1:
        raise ValueError("页码须大于零")
    config = json.loads(db.execute("SELECT value FROM config").fetchone()[0])
    if kind not in config["domains"]:
        raise ValueError("交付物未登记 " + str(kind))
    exact, tags = concepts(config, paths, topics)
    scores = {}
    for tag in tags:
        for key, in db.execute("SELECT id FROM scope WHERE kind=? AND topic=?", (kind, tag)):
            scores[key] = scores.get(key, 0) + (4 if tag in exact else 1)
    from .terms import retrieve
    domains = config["domains"][kind]
    local, parents, leads = retrieve(db, topics, paths, domains, task, config.get("leads_limit", 3))
    # 原话或摘要直接命中，或强匹配其所答问题，都可在没有手工话题时取回。
    # 同件有多个片段时，单凭问句相似不足以把答复中所有条件套到当前任务。
    local_floor = max(4.0, max(local.values(), default=0) * 0.16)
    parent_floor = max(7.0, max(parents.values(), default=0) * 0.22)
    candidates = set(local) | set(scores)
    for anchor, strength in parents.items():
        if strength >= parent_floor:
            candidates.update(key for key, in db.execute("SELECT id FROM origin WHERE anchor=?", (anchor,)))
    for key in candidates:
        row = json.loads(db.execute("SELECT content FROM fragment WHERE id=?", (key,)).fetchone()[0])
        if "anchor" not in row:
            continue
        own = local.get(key, 0)
        parent = parents.get(row["anchor"], 0)
        count = db.execute("SELECT count(*) FROM origin WHERE anchor=?", (row["anchor"],)).fetchone()[0]
        reviewed = key in scores
        if kind not in row["kinds"] and not (own >= local_floor and parent >= parent_floor):
            continue
        if not reviewed and not (own >= local_floor or
                                 parent >= parent_floor and (count == 1 or own > 1.5)):
            continue
        scores[key] = scores.get(key, 0) * 7 + own + min(parent, 60) * 0.55
    # 同一上位规则有按条件补充的分支；已匹配其中一种时，
    # 其它分支不能仅凭同一原件共词成为本次有效要求。
    families = {}
    for old, new, scope in db.execute("SELECT old,new,topics FROM relation WHERE mode='supplement'"):
        families.setdefault(old, []).append((new, set(json.loads(scope))))
    for branches in families.values():
        if any(condition & tags for _, condition in branches):
            for key, condition in branches:
                if condition and condition.isdisjoint(tags):
                    scores.pop(key, None)
    observed = set()
    for path in paths:
        for key, in db.execute("SELECT DISTINCT id FROM observed WHERE path=?", (path,)):
            if not any(x["id"] == key and x["path"] == path and x["reason"]
                       for x in config.get("exclusions", [])):
                if db.execute("SELECT 1 FROM scope WHERE kind=? AND id=? LIMIT 1", (kind, key)).fetchone():
                    observed.add(key)
    active = []
    notes = []
    seen = set()

    def visit(key, score):
        if key in seen:
            return
        seen.add(key)
        row = json.loads(db.execute("SELECT content FROM fragment WHERE id=?", (key,)).fetchone()[0])
        replaced = False
        for dest, mode, scope in db.execute("SELECT new,mode,topics FROM relation WHERE old=?", (key,)):
            if mode == "replace" or not json.loads(scope) or tags.intersection(json.loads(scope)):
                replaced |= mode in ("replace", "narrow")
                visit(dest, scores.get(dest, score))
        if replaced or row["state"] not in ("C", "B"):
            if history or not replaced:
                notes.append(row | {"effective": False})
        else:
            active.append((score, key, row))
    for key in sorted(scores, key=lambda k: (-scores[k], k)):
        visit(key, scores[key])
    ordered = [r for _, _, r in sorted(active, key=lambda item: (-item[0], item[1]))]
    count = db.execute("SELECT n FROM counts WHERE kind=?", (kind,)).fetchone()[0]
    return dict(kind=kind, tags=sorted(tags), total=len(ordered), page=page, all_ids=[r["id"] for r in ordered],
                items=ordered[(page - 1) * page_size:page * page_size], notes=notes, pending=count,
                pending_leads=leads, pending_remaining=count - sum(r["in_domain"] for r in leads),
                observed=sorted(observed - set(scores)), domains=["*", *domains])


def brief_text(result, page_size=6):
    parts = [f"相关现行条款 {result['total']} 条 · 第 {result['page']} 页"]
    for row in result["items"]:
        parts.append(f"{row['summary']} · {row['id']}")
    if result["total"] > page_size:
        parts.append("其余必读按同一查询加 --page 页码。")
    for lead in result["pending_leads"]:
        parts.append(f"未整理、待核 · {lead['subject'][:26]} · 问：{lead['question'][:34]} · {lead['anchor']}")
    parts.append(f"查原话用 scope --fragment 片段号；邻域另有 {result['pending_remaining']} 件含待核范围。")
    if result["notes"]:
        parts.append(f"另有 {len(result['notes'])} 条历史／待核提示。")
    if result["observed"]:
        parts.append(f"收尾引用线索 {len(result['observed'])} 条（待核范围）。")
    return "\n".join(parts)


def observe(db, task, repo, base, head, anchors):
    """具名原件关联本次差分的路径。只能记“曾参考”，共同出现不证明逐文件落实。"""
    for ref in (base, head):
        if len(ref) != 40 or any(c not in "0123456789abcdef" for c in ref):
            raise ValueError("需要完整提交")
    subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", base, head], check=True)
    files = subprocess.check_output(["git", "-C", str(repo), "diff", "--name-only", "-z", base, head]).decode().split("\0")
    evidence = []
    for anchor in anchors:
        for key, in db.execute("SELECT id FROM origin WHERE anchor=?", (anchor,)):
            for file in filter(None, files):
                evidence.append((task, head, file, key, "曾参考"))
    with db:
        db.executemany("INSERT OR REPLACE INTO observed VALUES(?,?,?,?,?)", evidence)
    return len(evidence)


def fragment(db, fid):
    row = db.execute("SELECT content FROM fragment WHERE id=?", (fid,)).fetchone()
    if not row:
        raise ValueError("未知片段")
    return json.loads(row[0])


def package_lookup(cfg, package, store=None):
    with connect(cfg, store) as db:
        return lookup(db, package["deliverable"], package.get("paths", []), package.get("topics", []),
                      task=package.get("task"), page_size=cfg["matching"]["page"])
