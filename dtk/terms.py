"""原件字段和片段的倒排索引；已确认与待核共用取词和排名规则。

来源：checks/scope_terms.py（原项目防漏体系，已对照其正式版同步），逻辑未改。
中文取相邻二字与三字，标识和路径按整体与分段同时入索引。需要 SQLite FTS5。
"""
from collections import Counter
import json
import math
import re
import unicodedata

PARTS = re.compile(r"[㐀-鿿]+|[a-z0-9][a-z0-9_.:/-]*", re.I)


def terms(text):
    result = set()
    for word in PARTS.findall(unicodedata.normalize("NFKC", text).casefold()):
        if word.isascii():
            result.add(word.strip("./:-"))
            result.update(w for w in re.split(r"[/_.:-]", word) if len(w) > 1)
        else:
            for n in (2, 3):
                result.update(word[i:i + n] for i in range(len(word) - n + 1))
    return sorted(result - {""})


def install(db, sources, fragments, pending):
    db.executescript("""
        CREATE VIRTUAL TABLE lexical USING fts5(key UNINDEXED, fieldtype UNINDEXED,
            direct, title, question, answer, metadata);
        CREATE TABLE original(id TEXT PRIMARY KEY, subject TEXT, question TEXT, answer TEXT,
                              domains TEXT, pending INTEGER);
    """)

    def index(key, kind, *fields):
        db.execute("INSERT INTO lexical VALUES(?,?,?,?,?,?,?)",
                   (key, kind, *(" ".join(terms(field)) for field in fields)))
    for src in sources:
        title, question, answer = (src[k] for k in ("subject", "question", "answer"))
        metadata = " ".join(src["domains"])
        db.execute("INSERT INTO original VALUES(?,?,?,?,?,?)", (src["id"], title, question,
                   answer, json.dumps(src["domains"]), int(src["id"] in pending)))
        index(src["id"], "source", "", title, question, answer, metadata)
    for row in fragments:
        index(row["id"], "fragment", row["quote"] + " " + row["summary"], "", "", "", "")


def matches(db, query, fieldtype):
    tokens = terms(query)
    if not tokens:
        return []
    expr = " OR ".join('"' + t + '"' for t in tokens)
    # 只在本次真正命中的文档中计算稀有度；追加无关记录时排名可复现。
    words = set(tokens)
    hits = []
    freq = Counter()
    for key, *fields in db.execute("""
        SELECT key,direct,title,question,answer,metadata FROM lexical
        WHERE lexical MATCH ? AND fieldtype=?
    """, (expr, fieldtype)):
        evidence = [words.intersection(field.split()) for field in fields]
        shared = set.union(*evidence)
        if shared:
            hits.append((key, evidence))
            freq.update(shared)
    weights = {w: (1 + math.log2(1 + len(hits) / n)) * (1.5 if len(w) >= 3 else 1)
               for w, n in freq.items()}
    return [(key, sum(weights[w] * max(weight for weight, field in zip((1, 1.4, 1.1, 0.8, 0.3), fields)
                                       if w in field) for w in set.union(*fields)))
            for key, fields in hits]


def retrieve(db, topics, paths, domains, task=None, leads_limit=3):
    query = " ".join([*topics, *paths])
    scores = dict(matches(db, query, "fragment"))
    sources = matches(db, query or task or "", "source")
    source_scores = {}
    leads = []
    for anchor, value in sources:
        title, question, answer, stored, pending = db.execute(
            "SELECT subject,question,answer,domains,pending FROM original WHERE id=?", (anchor,)).fetchone()
        same_domain = bool(set(json.loads(stored)).intersection(domains))
        mentions_task = bool(task and re.search(r"(?<![A-Z0-9])" + re.escape(task) + r"(?![A-Z0-9])",
                                                " ".join((title, question, answer)), re.I))
        rank = value * (1 + 0.15 * same_domain + 0.1 * mentions_task)
        if query.strip():
            source_scores[anchor] = rank
        if pending:
            leads.append((rank, anchor, {"anchor": anchor, "subject": title, "question": question,
                                         "in_domain": same_domain, "status": "未整理、待核"}))
    leads.sort(key=lambda hit: (-hit[0], hit[1]))
    # 稀有字串与引用地址可跨领域命中；领域只作加权。
    return scores, source_scores, [row for _, _, row in leads[:leads_limit]]
