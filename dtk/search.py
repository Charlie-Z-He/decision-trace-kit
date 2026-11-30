"""离线按裁决条款、问法和项目词义找现行出处（裁决清单检索）。

来源：checks/ruling_search.py（原项目防漏体系，已对照其正式版同步）。通用化改动：裁决清单与概念表的路径由项目配置
paths.claims、paths.search_concepts 给出（原为 registry/decision-inventory/claims.jsonl 与
index/search-concepts.json）；排名、取代跳转与提示逻辑未改。

裁决清单每行一条条款：key、title、aliases、questions、rule、scope、state(C/B/P/Q/S)、domain、
page、anchor、ids、successors、clauses（[{state,text}]）、old（历史标题三元组）、titles、no_successor。
概念表：[{"phrases": [问法...], "rules": [条款 key...]}]。
"""
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

WORD = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[-/][a-z0-9]+)*")
QUESTION_FRAME = re.compile(r"请问|我想知道|到底|是不是|会不会|能不能|可不可以|怎么办|吗[？?。！!]*$")
PHRASE_SEPARATOR = re.compile(r"[\s，、。！？…；：‘’“”「」『』,.!?;:\x27\x22（）()《》]+")
STATES = {"C": "用户确认", "B": "执行基线", "P": "提案", "Q": "待裁或待研究", "S": "已被取代"}
STATE_WEIGHT = {"C": 1, "B": 0.98, "P": 0.88, "Q": 0.87, "S": 0.68}


@dataclass
class Hit:
    record: dict
    score: float
    concepts: list = field(default_factory=list)
    history: list = field(default_factory=list)


def normalized(text):
    return unicodedata.normalize("NFKC", text).casefold()


def phrase_text(text):
    return PHRASE_SEPARATOR.sub("", normalized(text))


def grams(text):
    tokens = set()
    for word in WORD.findall(normalized(text)):
        if word.isascii():
            tokens.add(word)
        else:
            for size in (2, 3):
                tokens.update(word[i:i + size] for i in range(len(word) - size + 1))
    return tokens


def fields(record):
    return [record["title"], *record["aliases"], *record["questions"], record["rule"], record["scope"]]


def address(record):
    return record["page"] + "#" + record["anchor"]


def successors(record, index):
    """沿已登记的取代关系走到仍可用的条目；有环、缺失或撤回时止步。"""
    visited = {record["key"]}
    pending = list(record["successors"])
    for key in pending:
        if key in visited or key not in index:
            continue
        visited.add(key)
        candidate = index[key]
        if candidate["state"] == "S":
            pending.extend(candidate["successors"])
        else:
            yield candidate


def historical_labels(record):
    if record["state"] != "S":
        return []
    return [row[2] for row in record.get("old", [])]


def concept_matches(cfg, query):
    path = cfg.path("search_concepts")
    table = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else []
    query = phrase_text(query)
    matches = defaultdict(list)
    for group in table:
        found = [phrase for phrase in group["phrases"] if phrase_text(phrase) in query]
        if not found:
            continue
        for key in group["rules"]:
            matches[key].extend(found)
    return {key: list(dict.fromkeys(phrases)) for key, phrases in matches.items()}


def phrase_match(query, labels):
    return any(query == label or (len(label) >= 4 and label in query) for label in labels if label)


def ranks(records, query, tokens, concepts):
    profiles = []
    frequency = Counter()
    for record in records:
        familiar = fields(record)
        labels = familiar[:-2] + record.get("titles", []) + historical_labels(record)
        primary = grams("\n".join(labels))
        clauses = [c["text"] for c in record.get("clauses", []) if c["state"] in {"C", "B"}]
        remaining = grams("\n".join(familiar[-2:] + clauses)) - primary
        frequency.update((primary | remaining) & tokens)
        profiles.append((record, primary, remaining, [normalized(label) for label in labels], familiar))
    compact_query = phrase_text(query)
    weights = {token: math.log(1 + len(profiles) / (1 + frequency[token])) for token in sorted(tokens)}
    total = sum(weights[t] for t in weights if frequency[t]) or 1
    for record, primary, remaining, labels, familiar in profiles:
        matched_primary = primary & tokens
        shared = matched_primary | (remaining & tokens)
        primary_score = sum(weights[t] for t in sorted(matched_primary))
        secondary_score = sum(weights[t] for t in sorted(shared - matched_primary))
        exact_phrase = any(query in normalized(text) for text in familiar + historical_labels(record))
        named_phrase = phrase_match(compact_query, map(phrase_text, labels))
        hints = concepts.get(record["key"], [])
        if not (exact_phrase or named_phrase or hints or len(shared) >= 3):
            continue
        score = (primary_score + 0.65 * secondary_score) / total
        if query in labels[:1]:
            score += 0.8
        elif exact_phrase or named_phrase:
            score += 0.32
        if hints:
            exact_hint = any(phrase_text(hint) == compact_query for hint in hints)
            score += 1.65 if exact_hint else 0.33 + 0.05 * min(len(hints) - 1, 2)
        if score < 0.19:
            continue
        strong_match = named_phrase or bool(hints) or (exact_phrase and len(compact_query) >= 4)
        yield Hit(record, score * STATE_WEIGHT[record["state"]], hints), strong_match


def search_candidates(cfg, query, domain, include_history, literal, index):
    scoped = [record for record in index.values() if not domain or record["domain"] == domain]
    if literal:
        scoped = [r for r in scoped if include_history or r["state"] != "S"]
    exact_ids = [r for r in scoped if query in {normalized(k) for k in (r["key"], r["anchor"], *r["ids"])}]
    if exact_ids:
        return [(Hit(record, 4), True) for record in exact_ids]
    if literal:
        return [(Hit(r, 1), False) for r in scoped if any(query in normalized(text) for text in fields(r))]
    tokens = grams(QUESTION_FRAME.sub(" ", query)) or grams(query)
    return list(ranks(scoped, query, tokens, concept_matches(cfg, query)))


def search_results(cfg, query, domain=None, include_history=False, literal=False, limit=5):
    query = normalized(query.strip())
    if len(query) > 250 or not WORD.search(query):
        raise ValueError("检索请给 1–250 个字符的有效问法")
    path = cfg.path("claims")
    if path is None or not path.exists():
        raise ValueError("未配置裁决清单 paths.claims")
    with path.open(encoding="utf-8") as file:
        index = {record["key"]: record for record in map(json.loads, filter(str.strip, file))}
    ranked = search_candidates(cfg, query, domain, include_history, literal, index)
    visible = {hit.record["key"]: hit for hit, _ in ranked if include_history or hit.record["state"] != "S"}
    direct_scores = {key: hit.score for key, hit in visible.items()}
    weak_history = []
    for hit, strong_match in ranked:
        old = hit.record
        if old["state"] != "S" or literal:
            continue
        replacements = list(successors(old, index))
        if not strong_match:
            if replacements:
                weak_history.append((hit, replacements))
            continue
        for position, latest in enumerate(replacements):
            key = latest["key"]
            target = visible.setdefault(key, Hit(latest, 0))
            # 多个后继按登记次序与自身相关度排序。历史分只用于发现后继。
            inherited = 0.91 * hit.score + 0.12 * min(direct_scores.get(key, 0), 1) - 0.04 * position
            target.score = max(target.score, inherited * STATE_WEIGHT[latest["state"]])
            target.history.append(hit)
    ordered = list(visible.values())
    if not literal:
        ordered.sort(key=lambda h: (-h.score, h.record["key"]))
    results = []
    for hit in ordered[:limit]:
        record = hit.record
        entry = rule_pointer(record)
        entry["rule"] = record["rule"]
        entry["matchedConcepts"] = hit.concepts
        entry["successors"] = [address(r) for r in successors(record, index)]
        old_hits = sorted(hit.history, key=lambda h: (-h.score, h.record["key"]))
        entry["matchedHistory"] = [historical_pointer(h.record) for h in old_hits[:2]]
        if record["state"] == "S" and not entry["successors"]:
            entry["no_successor"] = record.get("no_successor", "")
        results.append(entry)
    weak_history.sort(key=lambda row: (-row[0].score, row[0].record["key"]))
    suggestions = [
        {"old": historical_pointer(hit.record), "successors": [rule_pointer(r) for r in replacements]}
        for hit, replacements in weak_history[:min(limit, 3)]
    ]
    return results, suggestions


def outputs(cfg, query, domain=None, include_history=False, literal=False, limit=5):
    """沿用只返回主结果的接口。"""
    results, _ = search_results(cfg, query, domain=domain, include_history=include_history,
                                literal=literal, limit=limit)
    yield from results


def rule_pointer(record):
    entry = {key: record[key] for key in ("key", "title", "scope", "state", "domain")}
    entry["state_label"] = STATES[record["state"]]
    entry["path"] = address(record)
    return entry


def historical_pointer(record):
    return {"key": record["key"], "title": record["title"], "state": "S", "state_label": STATES["S"],
            "domain": record["domain"], "path": address(record)}
