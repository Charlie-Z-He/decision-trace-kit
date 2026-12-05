"""正式条款一路的数据与查表：条款目录、标签词表、逐条标签与补标、主次、所答问题、收件→条款更正关系。

来源：原项目 clause_catalog.py、clause_tags.py、clause_lookup.py（正式版之后加入的“更早的正式条款进
派工前匹配”）。通用化改动：
- 条款不再从项目的裁决登记表和专题页现场截取，改由项目把条款整理成 clauses.jsonl 交给本模块
  （字段见下）；已被取代的条款（state 为 S）与 redirects.jsonl 一起构成旧锚转向表；
- 词表改为单个 vocabulary.json；不再从项目的框架登记表生成模块标签；交付物标签 d.<交付物> 须
  对应配置里的交付物；模块标签的 paths 是相对项目根的 glob，不再带仓库前缀；
- 补标、主次旁表从 TSV 改为 JSONL，字段名用英文；
- 只保留查表规则 v2（IDF 加权）；标注合并、抽检比对、理想标签反推等标注期工具未迁入。

条款目录目录（配置 clauses.dir）下的文件：
  clauses.jsonl     {"anchor","domain","title","scope","state","points":[{"state","text"}],"successors":[]}
                    anchor 形如 "<路径>#<编号>"；state 为 S 的条款不进目录，按 successors 转向
  redirects.jsonl   可选：{"old","to":[锚],"kind","note"}，例如合并重复登记的旧锚
  vocabulary.json   {"version","tags":[{"id","class","name","includes","excludes","synonyms",
                    "related"?,"paths"?}]}；id 前缀 d. 交付物、m. 模块或目录、c. 概念
  labels.jsonl      {"anchor","tags","basis","insufficient"?,"text_sha"?}，basis 须逐字出现在条款里
  supplement.jsonl  可选：{"anchor","tags","basis","source","by","date"}，只加不减
  grades.jsonl      可选：{"anchor","grade":"主要|次要","basis","by"}；未登记的为“未分级”
  questions.jsonl   可选：{"anchor","source","question","quotes"?}，条款当时所答的问题与原话
  relations.jsonl   可选：收件→条款更正关系 {"old":条款锚,"new":收件号,"kind","scope","basis","by","date"}
"""
from collections import Counter
from datetime import date
import fnmatch
import hashlib
import json
import math
from pathlib import Path
import re

from .util import records

ID = re.compile(r"^[dmc]\.[a-z0-9]+(?:-[a-z0-9]+)*$")
CLASSES = {"d": "交付物", "m": "模块或目录", "c": "概念"}
GRADES = ("主要", "次要")
UNGRADED = "未分级"
SEP = "｜"
RELATION_KINDS = {"replace": "已被收件取代", "narrow": "适用范围已被收件收窄", "supplement": "另见收件补充"}
RELATION_KEYS = {"old", "new", "kind", "scope", "basis", "by", "date"}


def short(anchor):
    return anchor.rpartition("#")[2]


# ---- 条款目录 ----

def load_catalog(folder):
    """返回 (现行条款 {锚: 行}, 旧锚转向 {旧锚: [后继锚]}, 问题列表)。"""
    rows, redirects, problems = {}, {}, []
    raw = records(Path(folder) / "clauses.jsonl")
    by_anchor = {}
    for number, r in enumerate(raw, 1):
        need = {"anchor", "domain", "title", "scope", "state", "points"}
        if not need <= set(r) or "#" not in str(r.get("anchor", "")):
            problems.append(f"clauses.jsonl 第{number}行缺字段或锚不含 #")
            continue
        if r["anchor"] in by_anchor:
            problems.append(f"clauses.jsonl 条款锚重复：{r['anchor']}")
            continue
        if not r["points"]:
            problems.append(f"{r['anchor']} 没有要点行")
        by_anchor[r["anchor"]] = r
    for anchor, r in by_anchor.items():
        if r["state"] != "S":
            rows[anchor] = dict(anchor=anchor, domain=r["domain"], title=r["title"], scope=r["scope"],
                                state=r["state"], points=r["points"], successors=list(r.get("successors", [])))

    def latest(anchor, seen=()):
        r = by_anchor.get(anchor)
        if r is None or anchor in seen:
            return []
        if r["state"] != "S":
            return [anchor]
        out = []
        for nxt in r.get("successors", []):
            out += [a for a in latest(nxt, (*seen, anchor)) if a not in out]
        return out
    for anchor, r in by_anchor.items():
        if r["state"] == "S":
            redirects[anchor] = latest(anchor)
    for r in records(Path(folder) / "redirects.jsonl"):
        if r["old"] in rows:
            problems.append(f"redirects.jsonl 的旧锚仍是现行条款：{r['old']}")
        bad = [t for t in r.get("to", []) if t not in rows]
        if bad:
            problems.append(f"redirects.jsonl 的后继不是现行条款：{'、'.join(bad)}")
        redirects[r["old"]] = [t for t in r.get("to", []) if t in rows]
    return rows, redirects, problems


def clause_text(row):
    return SEP.join([row["title"], row["scope"], *(p["text"] for p in row["points"])])


def text_sha(row):
    return hashlib.sha256(clause_text(row).encode("utf-8")).hexdigest()[:16]


# ---- 词表 ----

def load_vocabulary(path, deliverables):
    """读入并校验词表；“相关”按无向边补全。返回 (标签列表, 问题列表)。"""
    raw = json.loads(Path(path).read_bytes())
    tags = [dict(t) for t in raw.get("tags", [])]
    problems = []
    ids = Counter(t.get("id") for t in tags)
    problems += [f"标识重复：{i}" for i, n in ids.items() if n > 1]
    names = Counter(t.get("name") for t in tags)
    problems += [f"名称重复：{n}" for n, k in names.items() if k > 1]
    for t in tags:
        tid = str(t.get("id", ""))
        if not ID.match(tid):
            problems.append(f"标识格式不对：{tid}")
            continue
        if CLASSES.get(tid[0]) != t.get("class"):
            problems.append(f"标识前缀与类别不符：{tid}")
        if not str(t.get("includes", "")).strip() or not str(t.get("excludes", "")).strip():
            problems.append(f"缺“算／不算”界定：{tid}")
        t.setdefault("synonyms", [])
        if tid.startswith("d.") and tid[2:] not in deliverables:
            problems.append(f"交付物标签不对应配置里的交付物：{tid}")
    missing = set(deliverables) - {t["id"][2:] for t in tags if str(t.get("id", "")).startswith("d.")}
    if missing:
        problems.append("配置里的交付物没有对应标签：" + "、".join(sorted(missing)))
    by_id = {t["id"]: t for t in tags if "id" in t}
    for t in tags:
        for other in list(t.get("related", [])):
            if other not in by_id or other == t["id"]:
                problems.append(f"{t['id']} 的相关标签不存在：{other}")
                continue
            peer = by_id[other].setdefault("related", [])
            if t["id"] not in peer:
                peer.append(t["id"])
    for t in tags:
        if t.get("related"):
            t["related"] = sorted(set(t["related"]))
    return tags, problems


def glob_match(path, pattern):
    if pattern.endswith("/**"):
        return path == pattern[:-3] or path.startswith(pattern[:-2])
    return fnmatch.fnmatchcase(path, pattern)


def modules_for(path, vocab):
    """相对项目根的路径 → 模块标签。"""
    return [t["id"] for t in vocab if any(glob_match(path, p) for p in t.get("paths", []))]


def synonym_clashes(vocab):
    """同一说法挂在多个标签下：不算错，但这是派工人最容易选混的地方。"""
    owners = {}
    for t in vocab:
        for s in [t["name"], *t["synonyms"]]:
            owners.setdefault(s.casefold(), set()).add(t["id"])
    return {s: sorted(v) for s, v in owners.items() if len(v) > 1}


# ---- 标签、补标、主次、所答问题 ----

def load_labels(path, catalog, vocab_ids):
    """逐条标签：每条至多一次、标签在词表里、依据逐字出现在条款里、空标签须写词表不足。"""
    labels, problems = {}, []
    for number, item in enumerate(records(path), 1):
        anchor = item.get("anchor", "")
        where = f"labels.jsonl 第{number}行"
        if anchor not in catalog:
            problems.append(f"{where}条款不在现行目录：{anchor}")
            continue
        if anchor in labels:
            problems.append(f"{where}条款重复：{anchor}")
            continue
        tags = list(dict.fromkeys(item.get("tags") or []))
        bad = [t for t in tags if t not in vocab_ids]
        if bad:
            problems.append(f"{where}标签不在词表：{'、'.join(bad)}")
        basis = str(item.get("basis") or "").strip()
        if not basis or basis not in clause_text(catalog[anchor]):
            problems.append(f"{where}依据须逐字出现在条款里")
        insufficient = str(item.get("insufficient") or "").strip()
        if not tags and not insufficient:
            problems.append(f"{where}标签为空时须写明词表不足之处")
        labels[anchor] = dict(anchor=anchor, tags=[t for t in tags if t in vocab_ids], basis=basis,
                              insufficient=insufficient, text_sha=item.get("text_sha") or text_sha(catalog[anchor]))
    return labels, problems


def load_supplement(path, catalog, vocab_ids):
    extra, problems = {}, []
    for number, row in enumerate(records(path), 1):
        where = f"supplement.jsonl 第{number}行"
        anchor, tags = row.get("anchor", ""), row.get("tags") or []
        if anchor not in catalog:
            problems.append(f"{where}条款不在现行目录：{anchor}")
        elif not tags or any(t not in vocab_ids for t in tags):
            problems.append(f"{where}标签不在词表：{tags}")
        elif not all(str(row.get(k, "")).strip() for k in ("basis", "source", "by", "date")):
            problems.append(f"{where}basis、source、by、date 不能空")
        else:
            extra.setdefault(anchor, set()).update(tags)
    return extra, problems


def load_grades(path, catalog):
    grades, problems = {}, []
    for number, row in enumerate(records(path), 1):
        where = f"grades.jsonl 第{number}行"
        anchor = row.get("anchor", "")
        if row.get("grade") not in GRADES or not str(row.get("basis", "")).strip() or not str(row.get("by", "")).strip():
            problems.append(f"{where}grade 须为 主要/次要，basis、by 不能空")
        elif anchor in grades:
            problems.append(f"{where}条款重复：{anchor}")
        elif anchor not in catalog:
            problems.append(f"{where}条款不在现行目录：{anchor}")
        else:
            grades[anchor] = row["grade"]
    return grades, problems


def load_questions(path, catalog):
    fill, problems = {}, []
    allowed = {"anchor", "source", "question", "quotes"}
    for number, row in enumerate(records(path), 1):
        where = f"questions.jsonl 第{number}行"
        anchor = row.get("anchor") if isinstance(row, dict) else None
        if not isinstance(row, dict) or not {"anchor", "source", "question"} <= set(row) <= allowed:
            problems.append(f"{where}字段不对")
        elif anchor not in catalog:
            problems.append(f"{where}条款不在现行目录：{anchor}")
        elif anchor in fill:
            problems.append(f"{where}条款重复：{anchor}")
        elif not str(row["question"]).strip() or not isinstance(row.get("quotes", []), list):
            problems.append(f"{where}问题不能空，原话须为数组")
        else:
            fill[anchor] = row
    return fill, problems


def effective_tags(labels, supplement):
    tags = {a: set(r["tags"]) for a, r in labels.items()}
    for anchor, more in supplement.items():
        tags.setdefault(anchor, set()).update(more)
    return tags


def uncovered(labels, catalog):
    """未标、标签为空、写了词表不足或正文已变的条款：按领域计数，查表结果里始终附带。"""
    stale = [a for a in catalog if a in labels and labels[a]["text_sha"] != text_sha(catalog[a])]
    rows = [a for a in catalog if a not in labels or not labels[a]["tags"] or labels[a]["insufficient"]
            or a in stale]
    return {"count": len(rows), "by_domain": dict(Counter(catalog[a]["domain"] for a in rows).most_common()),
            "anchors": rows, "unlabelled": [a for a in catalog if a not in labels], "stale": stale}


# ---- 更正关系 ----

def read_relations(path, live, redirects, sources, required=False):
    """收件→条款更正关系。返回 (有效行, 问题)；有问题的行不参与转向，问题随附件列出。
    required 为真时缺表本身记为问题。"""
    rows, problems, seen = [], [], set()
    if not Path(path).is_file():
        return rows, (["缺少更正关系表 " + str(path)] if required else problems)
    for number, line in enumerate(Path(path).read_text("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        where = f"第{number}行"
        try:
            row = json.loads(line)
        except ValueError as error:
            problems.append(f"{where}不是 JSON：{error}")
            continue
        if not isinstance(row, dict) or set(row) != RELATION_KEYS or not all(isinstance(row[k], str) for k in RELATION_KEYS):
            problems.append(where + "字段须恰为 old、new、kind、scope、basis、by、date，且都是字符串")
            continue
        old, new = row["old"], row["new"]
        if old not in live:
            if old in redirects:
                to = "、".join(redirects[old]) or "（无后继）"
                problems.append(f"{where}条款已转向后继 {to}，请把关系挪到后继：{old}")
            else:
                problems.append(f"{where}条款不在现行目录：{old}")
            continue
        if new not in sources:
            problems.append(f"{where}收件不存在：{new}")
        elif row["kind"] not in RELATION_KINDS:
            problems.append(f"{where}kind 只能是 replace、narrow、supplement")
        elif not row["basis"].strip() or row["basis"] not in sources[new]["answer"]:
            problems.append(f"{where}basis 须是该收件答复里的逐字片段")
        elif not row["by"].strip():
            problems.append(where + "缺登记人")
        else:
            try:
                date.fromisoformat(row["date"])
            except ValueError:
                problems.append(where + "日期须为 YYYY-MM-DD")
                continue
            if (old, new) in seen:
                problems.append(f"{where}同一对条款与收件重复登记")
                continue
            seen.add((old, new))
            rows.append(row)
    return rows, problems


# ---- 合起来 ----

def enabled(cfg):
    return cfg["clauses"]["dir"] is not None


def folder(cfg):
    return cfg.path_of(cfg["clauses"]["dir"])


def snapshot(cfg):
    """读入目录、词表、标签、补标、主次和所答问题；任何一项校验不过都不出请求。"""
    base = folder(cfg)
    catalog, redirects, problems = load_catalog(base)
    if problems:
        raise ValueError("条款目录校验失败：" + "；".join(problems[:5]))
    vocab, problems = load_vocabulary(base / "vocabulary.json", cfg.deliverables)
    if problems:
        raise ValueError("词表校验失败：" + "；".join(problems[:5]))
    ids = {t["id"] for t in vocab}
    checks = [load_labels(base / "labels.jsonl", catalog, ids), load_supplement(base / "supplement.jsonl", catalog, ids),
              load_grades(base / "grades.jsonl", catalog), load_questions(base / "questions.jsonl", catalog)]
    for name, (_, problems) in zip(("标签", "补标", "主次", "所答问题"), checks):
        if problems:
            raise ValueError(f"{name}校验失败：" + "；".join(problems[:5]))
    (labels, _), (extra, _), (grades, _), (fill, _) = checks
    for anchor, row in catalog.items():
        row["grade"] = grades.get(anchor, UNGRADED)
    return dict(catalog=catalog, redirects=redirects, vocab=vocab, labels=labels,
                tags=effective_tags(labels, extra), fill=fill, folder=base)


# ---- 查表 ----

def idf_weights(tags_by_anchor):
    """标签越少见，命中越能说明相关：log(N / (1 + 挂该标签的条款数))，下限 0.1。"""
    n = len(tags_by_anchor)
    df = Counter(t for tags in tags_by_anchor.values() for t in tags)
    return {t: max(0.1, math.log(n / (1 + k))) for t, k in df.items()}


def norm(text):
    return re.sub(r"\s+", "", str(text)).casefold()


def package_tags(pack, vocab, hint="vocabulary.json"):
    """工作包登记了 tags 就用它；没有时按 topics 文字对词表名称与同义词逐字匹配。
    最终没有任何概念或模块标签就拒绝起单：只剩常驻条款的清单等于没查，免得这一路静默退化。"""
    ids = {t["id"] for t in vocab}
    if "tags" in pack:
        tags = pack["tags"]
        if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
            raise ValueError("工作包 tags 须为词表编号数组")
        unknown = sorted({t for t in tags if t not in ids})
        if unknown:
            raise ValueError("工作包标签不在词表里：" + "、".join(unknown) + f"（词表：{hint}）")
        found, source = set(tags), "工作包登记"
    else:
        text = norm(" ".join(pack.get("topics", [])))
        found, source = set(), "按主题文字匹配"
        for tag in vocab:
            if tag["id"].startswith("d."):
                continue
            if any(len(norm(w)) >= 2 and norm(w) in text for w in [tag["name"], *tag.get("synonyms", [])]):
                found.add(tag["id"])
    if not any(t.startswith(("c.", "m.")) for t in found):
        raise ValueError("工作包须登记至少一个词表标签（概念 c.* 或模块 m.*）；主题文字也没有匹配到词表名称或同义词。"
                         f"词表：{hint}")
    return sorted(found), source


def query(package, tags_by_anchor, vocab, catalog, limits, path_modules=None):
    """按 IDF 加权分排名：有直接概念命中的前 must 名进 must 候选，其后 maybe 名进 maybe 候选；
    常驻条款（挂本交付物标签）另列，不占名额；两档之外的命中留在 rest。"""
    by_id = {t["id"]: t for t in vocab}
    deliverable = "d." + package["deliverable"]
    concepts = {t for t in package["tags"] if t.startswith("c.")}
    modules = {t for t in package["tags"] if t.startswith("m.")}
    for path in package.get("paths", []):
        modules.update((path_modules or modules_for)(path, vocab))
    hop = {r for t in concepts for r in by_id[t].get("related", [])} - concepts
    idf = idf_weights(tags_by_anchor)
    order = {a: i for i, a in enumerate(catalog)}
    scored, standing = [], []
    for anchor, tags in tags_by_anchor.items():
        if anchor not in catalog:
            continue
        direct, related = tags & (concepts | modules), tags & hop
        why = {"concepts": sorted(tags & concepts), "modules": sorted(tags & modules),
               "related": sorted(related), "standing": deliverable in tags}
        score = sum(idf.get(t, 0) for t in direct) + 0.5 * sum(idf.get(t, 0) for t in related)
        entry = {"anchor": anchor, "score": round(score, 3), "grade": catalog[anchor].get("grade", UNGRADED), "why": why}
        if deliverable in tags:
            standing.append(entry)
        elif score > 0:
            scored.append(entry)

    def key(e):
        return (-e["score"], e["grade"] != "主要", order.get(e["anchor"], 0))
    scored.sort(key=key)
    must = [e for e in scored if e["why"]["concepts"]][:limits["must"]]
    taken = {e["anchor"] for e in must}
    rest = [e for e in scored if e["anchor"] not in taken]
    maybe = rest[:limits["maybe"]] + sorted(standing, key=key)
    return {"deliverable": deliverable, "concepts": sorted(concepts), "modules": sorted(modules),
            "related": sorted(hop), "must": must, "maybe": maybe, "rest": rest[limits["maybe"]:],
            "standing": [e["anchor"] for e in standing]}


def lookup(cfg, pack, snap):
    """返回 (查表结果, 全部排名, 本次清单, 包标签, 标签来源, 未覆盖统计)。清单取前 top 名加常驻条款，按领域聚拢。

    snap 可带项目自己的 vocab_hint（报错里指向词表的说明）与 path_modules（路径 → 模块标签）。"""
    c = cfg["clauses"]
    catalog = snap["catalog"]
    tags, source = package_tags(pack, snap["vocab"], hint=snap.get("vocab_hint", "vocabulary.json"))
    res = query({"deliverable": pack["deliverable"], "paths": pack.get("paths", []), "tags": tags},
                snap["tags"], snap["vocab"], catalog, c["limits"], snap.get("path_modules"))
    standing = set(res["standing"])
    ranked = res["must"] + [e for e in res["maybe"] if e["anchor"] not in standing] + res["rest"]
    order = {a: i for i, a in enumerate(catalog)}
    listed = sorted({e["anchor"] for e in ranked[:c["top"]]} | standing, key=lambda a: (catalog[a]["domain"], order[a]))
    return res, ranked, listed, tags, source, uncovered(snap["labels"], catalog)


def check(cfg, sources):
    """校验全部条款数据与更正关系；返回摘要（供 dtk clauses check）。"""
    snap = snapshot(cfg)
    rows, problems = read_relations(snap["folder"] / "relations.jsonl", snap["catalog"], snap["redirects"], sources)
    cov = uncovered(snap["labels"], snap["catalog"])
    return dict(catalog=len(snap["catalog"]), redirects=len(snap["redirects"]), vocabulary=len(snap["vocab"]),
                synonym_clashes=synonym_clashes(snap["vocab"]), questions=len(snap["fill"]),
                graded=sum(r["grade"] != UNGRADED for r in snap["catalog"].values()),
                uncovered=dict(count=cov["count"], by_domain=cov["by_domain"]),
                relations=len(rows), relation_problems=problems)
