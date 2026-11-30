"""固定工作包评分。只读显式传入的答案文件，绝不自行寻找答案。

来源：checks/scope_score.py 与 secretary_tiers.metrics（原项目防漏体系，已对照其正式版同步），逻辑未改。

答案文件每行：{"id": 工作包号, "must": [...], "optional": [...], "forbidden": [...]}，
每项 {"anchor": 原件号, "quote": 逐字引文, "occurrence"?: 第几处}。
严格分按原件与逐字区间完全相同；放宽分要求同一原件且区间相交；一对一匹配，
一条长引文不能替数条标准答案得分。
"""
import json

from .util import records


def span(item, originals):
    text = originals[item["anchor"]]
    quote = item["quote"]
    if not quote:
        raise ValueError("空引文")
    positions = []
    start = text.find(quote)
    while start >= 0:
        positions.append(start)
        start = text.find(quote, start + 1)
    occurrence = item.get("occurrence", 1)
    if not positions or not 1 <= occurrence <= len(positions) or (len(positions) > 1 and "occurrence" not in item):
        raise ValueError("原话位置不唯一或不存在 " + item["anchor"])
    start = positions[occurrence - 1]
    return item["anchor"], start, start + len(quote)


def matches(left, right, relaxed):
    """同锚区间一对一最大匹配。"""
    owner = {}

    def assign(i, visited):
        a, start, end = left[i]
        for j, (b, lo, hi) in enumerate(right):
            hit = (start < hi and lo < end) if relaxed else (start == lo and end == hi)
            if a != b or not hit or j in visited:
                continue
            visited.add(j)
            if j not in owner or assign(owner[j], visited):
                owner[j] = i
                return True
        return False
    for i in range(len(left)):
        assign(i, set())
    return set(owner.values())


def score(answer, items, leads, originals, first_page=6):
    must, optional, forbidden = ([span(x, originals) for x in answer[k]] for k in ("must", "optional", "forbidden"))
    returned = [span(x, originals) for x in items]
    results = {}
    for label, relaxed in (("strict", False), ("overlap", True)):
        found = matches(must, returned, relaxed)
        first = returned[:first_page]
        relevant = matches(first, must + optional, relaxed)
        results[label] = {"must": [len(found), len(must)], "forbidden": len(matches(forbidden, returned, relaxed)),
                          "unlabelled_first": [len(first) - len(relevant), len(first)],
                          "missing": [answer["must"][i] for i in range(len(must)) if i not in found]}
    results["pending_anchors"] = [x["anchor"] for x in leads]
    return results


def tier_metrics(tiers, answer):
    """两档选件的原件级取回：must 档召回、must 档答案外占比、两档合计召回。"""
    gold = {r["anchor"] for r in answer["must"]}
    relevant = gold | {r["anchor"] for r in answer["optional"]}
    must = set(tiers["must"])
    both = must | set(tiers["maybe"])
    return dict(must_recall=[len(gold & must), len(gold)],
                must_outside=[len(must - relevant), len(must)],
                both_recall=[len(gold & both), len(gold)],
                must_count=len(must), maybe_count=len(tiers["maybe"]),
                outside_ids=sorted(must - relevant))


def score_scope(cfg, inputs, answers_path):
    """对脚本这一路（范围索引）评分；返回 (按交付物分组, 逐包结果)。"""
    from .scope import connect, lookup
    answers = {r["id"]: r for r in records(answers_path)}
    packages = records(inputs)
    if not set(answers) <= {p["id"] for p in packages}:
        raise ValueError("答案存在未知工作包")
    page = cfg["matching"]["page"]
    report = {}
    groups = {}
    with connect(cfg) as db:
        originals = dict(db.execute("SELECT id,answer FROM original"))
        for p in packages:
            if p["id"] not in answers:
                continue
            args = (db, p["deliverable"], p.get("paths", []), p.get("topics", []))
            first = lookup(*args, task=p.get("task"), page_size=page)
            items = list(first["items"])
            for n in range(2, (first["total"] + page - 1) // page + 1):
                items += lookup(*args, page=n, task=p.get("task"), page_size=page)["items"]
            result = score(answers[p["id"]], items, first["pending_leads"], originals, page)
            report[p["id"]] = result
            group = groups.setdefault(p["deliverable"], {})
            for mode in ("strict", "overlap"):
                counters = group.setdefault(mode, [0] * 5)
                m = result[mode]
                for i, n in enumerate(m["must"] + [m["forbidden"]] + m["unlabelled_first"]):
                    counters[i] += n
    return groups, report


def dumps(value):
    return json.dumps(value, ensure_ascii=False, indent=2)
