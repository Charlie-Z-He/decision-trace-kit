"""派工前的正式条款一路：生成读取请求、校验结果、按登记的更正关系转向，并与近期裁定一路合成同一份
随单附件和首屏。

来源：原项目 clause_route.py，以及 dispatch_match.py / match_channel.py 里与两路有关的通用部分。
通用化改动：
- 条款数据由 dtk.clauses 从配置的条款目录读入；读取指令、模型名、清单名额、上限都来自配置；
- 指令摘要只在配置了 clauses.prompt_sha256 时核对；
- 近期裁定的主次取收件标题开头的主次标记（配置 ledger.major_marker / minor_marker）；
- 两路结果的提交封装（split/pack）放在这里，供 dispatch 与 handling 共用。

一单两请求：近期裁定一路照旧由 dtk.catalog 生成请求；本模块在同一试验目录下写
clauses/request.txt 与 clauses/manifest.json。结果路径固定为 clauses/result.json（相对试验目录），
两次尝试的请求字节因此相同。
"""
import base64
import json
from pathlib import Path

from . import clauses as cl
from .util import data, publish, sha

RESULT = "clauses/result.json"
TIERS = ("must", "maybe")
FIELDS = "清单字段按制表符分隔：编号、领域、标题、适用范围、要点（状态码：正文，多条用｜分隔）、所答问题、原话。"
GRADE_RANK = {"主要": 0, cl.UNGRADED: 1, "次要": 2}
RECEIPTS, CLAUSES = "近期裁定", "正式条款"
ORIGIN_RANK = {RECEIPTS: 0, CLAUSES: 1}
SUBMIT_FORMAT = "match-submit-v2"
DEFAULT_LIMITS = {"must": 12, "maybe": 12}
NL = "\n"


# ---- 两路结果的提交封装 ----

def pack(receipts=None, clauses=None):
    """提交了几路只由调用方实际传入的参数决定；各路都是原字节（base64），内容一律不解释。"""
    if receipts is None and clauses is None:
        raise ValueError("须提交至少一路结果")
    parts = {}
    if receipts is not None:
        parts["receipts_base64"] = base64.b64encode(receipts).decode()
    if clauses is not None:
        parts["clauses_base64"] = base64.b64encode(clauses).decode()
    return data({"format": SUBMIT_FORMAT, **parts})


def split(accepted):
    """已入库结果拆成 (近期裁定一路原字节, 正式条款一路原字节)；没有封装的整份视为近期裁定一路。"""
    try:
        value = json.loads(accepted)
    except ValueError:
        return accepted, None
    if isinstance(value, dict) and value.get("format") == SUBMIT_FORMAT:
        if not set(value) <= {"format", "receipts_base64", "clauses_base64"}:
            raise ValueError("入库结果封装不对")
        return tuple(base64.b64decode(value[k], validate=True) if k in value else None
                     for k in ("receipts_base64", "clauses_base64"))
    return accepted, None


# ---- 请求 ----

def instruction(cfg):
    c = cfg["clauses"]
    path = cfg.path_of(c["prompt"]) if c["prompt"] else Path(__file__).with_name("prompts") / "clause-reading-v2.txt"
    raw = path.read_bytes()
    if c["prompt_sha256"] and sha(raw) != c["prompt_sha256"]:
        raise ValueError(c["label"] + "读取指令与登记摘要不符")
    return raw


def reading_line(row, fill):
    points = "｜".join(f"{p['state']}：{p['text']}" for p in row["points"])
    f = fill.get(row["anchor"])
    question = f["question"] if f else "无原始问题"
    quotes = "、".join("「" + q + "」" for q in f.get("quotes", [])) if f else ""
    cells = (cl.short(row["anchor"]), row["domain"], row["title"], row["scope"], points, question, quotes)
    return "\t".join(str(c).replace("\t", " ").replace("\r", " ").replace("\n", " ") for c in cells)


def check_tags(cfg, pack_obj, snap=None):
    """起单前先查标签：没有可用标签就拒绝，不留下半份请求。"""
    snap = snap or cl.snapshot(cfg)
    cl.package_tags(pack_obj, snap["vocab"],
                    hint=snap.get("vocab_hint", str(Path(cfg["clauses"]["dir"]) / "vocabulary.json")))
    return snap


def prepare(cfg, pack_obj, folder, sources, snap=None):
    """在本次试验目录下写读取请求与清单，返回信号里要带的路径和摘要。更正关系在此刻读入并固化进清单。"""
    c = cfg["clauses"]
    raw = instruction(cfg)
    snap = snap or cl.snapshot(cfg)
    catalog, fill = snap["catalog"], snap["fill"]
    res, ranked, listed, tags, source, cov = cl.lookup(cfg, pack_obj, snap)
    relations, relation_problems = cl.read_relations(snap.get("relations_path", snap["folder"] / "relations.jsonl"),
                                                     catalog, snap["redirects"], sources,
                                                     required=snap.get("relations_required", False))
    parts = [raw.decode("utf-8").rstrip(), "", "工作包 " + json.dumps(pack_obj, ensure_ascii=False, sort_keys=True),
             "结果路径 " + RESULT, "", FIELDS] + [reading_line(catalog[a], fill) for a in listed]
    text = (NL.join(parts) + NL).encode("utf-8")

    def brief(a, score=None):
        r = catalog[a]
        out = dict(anchor=a, title=r["title"], domain=r["domain"], grade=r["grade"])
        return out if score is None else dict(out, score=score)
    standing = set(res["standing"])
    manifest = dict(
        schema=c["manifest_schema"], instruction=c["prompt_version"], instruction_sha256=sha(raw), model=c["model"],
        catalog_sha256=sha(data(list(catalog.values()))), request_sha256=sha(text), package=pack_obj["id"],
        deliverable=res["deliverable"], package_tags=tags, tag_source=source, modules=res["modules"],
        related=res["related"], top=c["top"], offered=listed,
        rows={a: dict(title=catalog[a]["title"], domain=catalog[a]["domain"], scope=catalog[a]["scope"],
                      grade=catalog[a]["grade"], question=(fill.get(a) or {}).get("question")) for a in listed},
        lookup=dict(must=[brief(e["anchor"], e["score"]) for e in res["must"]],
                    maybe=[brief(e["anchor"], e["score"]) for e in res["maybe"] if e["anchor"] not in standing],
                    standing=[brief(a) for a in res["standing"]]),
        beyond_top=[brief(e["anchor"], e["score"]) for e in ranked[c["top"]:]],
        uncovered=dict(count=cov["count"], by_domain=cov["by_domain"]),
        redirects=snap["redirects"], relations=relations, relation_problems=relation_problems)
    if c["manifest_limits"]:
        manifest["limits"] = c["limits"]
    request, meta = Path(folder) / "clauses/request.txt", Path(folder) / "clauses/manifest.json"
    publish(request, text)
    publish(meta, data(manifest))
    return dict(clause_request=str(request), clause_request_sha256=sha(text), clause_result=str(Path(folder) / RESULT),
                clause_manifest=str(meta), clause_manifest_sha256=sha(data(manifest)), clause_model=c["model"])


def load_manifest(signal, label="正式条款"):
    raw = Path(signal["clause_manifest"]).read_bytes()
    if sha(raw) != signal["clause_manifest_sha256"]:
        raise ValueError(label + "清单摘要不符")
    if sha(Path(signal["clause_request"]).read_bytes()) != signal["clause_request_sha256"]:
        raise ValueError(label + "请求摘要不符")
    return json.loads(raw)


# ---- 结果校验 ----

def validate(raw, manifest):
    """返回本路状态：收下（已按名额截断）、缺结果或拒收。坏编号只剔除并记原因；全部无效算拒收。"""
    if raw is None:
        return dict(status="缺结果")

    def distinct(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("结果字段重复 " + key)
            out[key] = value
        return out
    try:
        obj = json.loads(raw, object_pairs_hook=distinct)
    except (UnicodeDecodeError, ValueError) as error:
        return dict(status="拒收", reason=f"结果无法解析：{error}")
    if not isinstance(obj, dict) or set(obj) != set(TIERS) or any(not isinstance(obj[t], list) for t in TIERS):
        return dict(status="拒收", reason="结果须恰为 {must:[], maybe:[]}")
    offered = manifest["offered"]
    full = set(offered)
    shorts = {cl.short(a): a for a in offered}
    redirects = manifest["redirects"]
    old_short = {cl.short(a): a for a in redirects}
    state = dict(status="收下", invalid=[], redirected=[], duplicates=[], omitted={t: [] for t in TIERS},
                 submitted_counts={t: len(obj[t]) for t in TIERS}, result_sha256=sha(raw))
    seen, kept = set(), {t: [] for t in TIERS}
    for tier in TIERS:
        for position, value in enumerate(obj[tier], 1):
            item = value.strip() if isinstance(value, str) else value
            if not isinstance(item, str):
                state["invalid"].append(dict(tier=tier, position=position, value=item, reason="不是字符串"))
                continue
            key = item if item in full else shorts.get(item)
            targets = [key] if key else []
            old = item if item in redirects else old_short.get(item)
            if not key and old:
                targets = [t for t in redirects[old] if t in full]
                state["redirected"].append(dict(tier=tier, value=item, to=targets))
                if not targets:
                    state["invalid"].append(dict(tier=tier, position=position, value=item,
                                                 reason="已被取代，后继不在本包清单"))
                    continue
            if not targets:
                tail = cl.short(item)
                reason = "编号不在本包清单里"
                if "#" in item and tail in shorts:
                    reason = f"疑似抄写错误、已剔除（清单中为 {shorts[tail]}）"
                state["invalid"].append(dict(tier=tier, position=position, value=item, reason=reason))
                continue
            for target in targets:
                if target in seen:
                    state["duplicates"].append(dict(tier=tier, value=target))
                    continue
                seen.add(target)
                kept[tier].append(target)
    for tier in TIERS:
        cap = (manifest.get("limits") or DEFAULT_LIMITS)[tier]
        state[tier], state["omitted"][tier] = kept[tier][:cap], kept[tier][cap:]
    state["truncated"] = any(state["omitted"].values())
    if sum(state["submitted_counts"].values()) and not seen:
        return dict(status="拒收", reason="全部编号无效", invalid=state["invalid"])
    return state


# ---- 合并 ----

def apply_relations(clean, rows):
    """replace：条款不再列出，改列收件；narrow／supplement：条款保留并注明，收件同档列出。"""
    by_old = {}
    for r in rows:
        by_old.setdefault(r["old"], []).append(r)
    kept, receipts, notes, applied = {t: [] for t in TIERS}, {t: [] for t in TIERS}, {}, []
    for tier in TIERS:
        for anchor in clean[tier]:
            rels = by_old.get(anchor, [])
            for r in rels:
                if r["new"] not in receipts[tier]:
                    receipts[tier].append(r["new"])
                applied.append(dict(r, tier=tier))
                notes.setdefault(anchor, []).append(
                    f"{cl.RELATION_KINDS[r['kind']]} {r['new']}" + (f"（{r['scope']}）" if r["scope"] else ""))
            if not any(r["kind"] == "replace" for r in rels):
                kept[tier].append(anchor)
    receipts["maybe"] = [k for k in receipts["maybe"] if k not in receipts["must"]]
    return kept, receipts, notes, applied


def receipt_grade(cfg, subject):
    """近期裁定的主次写在收件标题开头的主次标记；没有标记的为未分级。排序与事后统计都取这里的值。"""
    text = (subject or "").lstrip()
    if text.startswith(cfg["ledger"]["major_marker"]):
        return "主要"
    if text.startswith(cfg["ledger"]["minor_marker"]):
        return "次要"
    return cl.UNGRADED


def merge(cfg, attachment, state, manifest, sources, attempt, prefix=()):
    """把正式条款一路并进近期裁定一路已排好的附件；重排必读、重写首屏。"""
    required = attachment["required_reading"]
    reference = attachment["reference_titles"]
    for entry in required + reference:
        entry.setdefault("origin", RECEIPTS)
        source = sources.get(entry["anchor"]) or {"subject": entry.get("title")}
        entry.setdefault("grade", receipt_grade(cfg, source.get("subject")))
    section = dict(instruction=manifest["instruction"], instruction_sha256=manifest["instruction_sha256"],
                   model=manifest["model"], attempt=attempt, catalog_sha256=manifest["catalog_sha256"],
                   package_tags=manifest["package_tags"], tag_source=manifest["tag_source"],
                   offered=len(manifest["offered"]), top=manifest["top"], beyond_top=manifest["beyond_top"],
                   uncovered=manifest["uncovered"], relation_problems=manifest["relation_problems"])
    clause_rows, relation_ids = [], []
    if state["status"] == "收下":
        kept, moved, notes, applied = apply_relations({t: state[t] for t in TIERS}, manifest["relations"])
        rows = manifest["rows"]

        def clause(anchor, must):
            r = rows[anchor]
            out = dict(anchor=anchor, origin=CLAUSES, grade=r["grade"], title=r["title"], domain=r["domain"])
            if must:
                # read 指匹配器读过这条（与查表结果的“未读”相对），不是工作线已读。
                out.update(scope=r["scope"], question=r["question"], must_read=True, read="已读")
            if anchor in notes:
                out["relation_notes"] = notes[anchor]
            return out
        clause_rows = [clause(a, True) for a in kept["must"]]
        reference.extend(clause(a, False) for a in kept["maybe"])
        have = {e["anchor"] for e in required}
        for key in moved["must"]:
            if key in have:
                continue
            src = sources[key]
            reference[:] = [e for e in reference if e["anchor"] != key]
            required.append(dict(anchor=key, title=src["subject"], question=src["question"], reviewed_fragments=[],
                                 must_read=True, pending_scope=True, origin=RECEIPTS,
                                 grade=receipt_grade(cfg, src["subject"]), via="正式条款更正关系"))
            relation_ids.append(key)
            have.add(key)
        listed = have | {e["anchor"] for e in reference}
        for key in moved["maybe"]:
            if key not in listed:
                reference.append(dict(anchor=key, title=sources[key]["subject"], origin=RECEIPTS,
                                      grade=receipt_grade(cfg, sources[key]["subject"]), via="正式条款更正关系"))
        section.update(status="完成", must=kept["must"], maybe=kept["maybe"], submitted_must=state["must"],
                       submitted_maybe=state["maybe"], invalid=state["invalid"], redirected=state["redirected"],
                       duplicates=state["duplicates"], omitted=state["omitted"], truncated=state["truncated"],
                       submitted_counts=state["submitted_counts"], relations_applied=applied)
        if state["truncated"]:
            counts, limits = state["submitted_counts"], manifest.get("limits") or DEFAULT_LIMITS
            kept_text = (f"各档只留前 {limits['must']} 条" if limits["must"] == limits["maybe"]
                         else f"must 只留前 {limits['must']} 条、maybe 只留前 {limits['maybe']} 条")
            section["truncation_note"] = (f"正式条款结果超出名额：must 交 {counts['must']} 条、maybe 交 {counts['maybe']} 条，"
                                          f"{kept_text}；舍去的编号见 omitted，原始结果保留在试验目录。")
    else:
        section.update(status="正式条款匹配待办", reason=state.get("reason") or state["status"],
                       invalid=state.get("invalid", []),
                       lookup=dict(note="以下仅为脚本查表结果，未经阅读；不列入必读，也不要求回报相关性。",
                                   read="未读", **manifest["lookup"]))
    combined = sorted(required + clause_rows, key=lambda e: (GRADE_RANK[e["grade"]], ORIGIN_RANK[e["origin"]]))
    page = cfg["matching"]["page"]
    attachment["required_reading"] = combined
    attachment["reading_pages"] = [combined[i:i + page] for i in range(0, len(combined), page)]
    attachment["clause_selection"] = section
    attachment["relation_ids"] = relation_ids
    attachment["first_screen"] = first_screen(attachment, list(prefix), page, cfg["brief"]["max_chars"],
                                              cfg["clauses"]["label"])
    return attachment


def first_screen(attachment, prefix, page, limit, route_label="正式条款"):
    """首行“必读共 N 条（近期裁定 a、正式条款 b），本页 K 条”；超长时逐级缩短标题，仍超长就报错。"""
    req = attachment["required_reading"]
    receipts = sum(e["origin"] == RECEIPTS for e in req)
    shown = min(page, len(req))
    tiers, section = attachment.get("selection", {}), attachment["clause_selection"]

    def build(width):
        out = prefix + [f"必读共 {len(req)} 条（近期裁定 {receipts}、正式条款 {len(req) - receipts}），本页 {shown} 条。"]
        if section["status"] != "完成":
            out.append(f"正式条款匹配待办：{route_label}一路未得到有效结果；附件 clause_selection.lookup 只列查表结果，标明未读。")
        for e in req[:shown]:
            if e["origin"] == CLAUSES:
                label = "正式条款·" + e["grade"]
                if e.get("relation_notes") and width >= 30:
                    label += " · " + e["relation_notes"][0][:40]
            else:
                label = ("待核适用范围" if not e.get("reviewed_fragments") else
                         "已核片段／另有待核" if e.get("pending_scope") else "已核片段")
                if e.get("receipt_history") and width >= 30:
                    label += " · " + e["receipt_history"][0][:65 if width >= 42 else 30]
            out.append(f"{label} · {e['title'][:width]} · {e['anchor']}" if width else f"{label} · {e['anchor']}")
        if len(req) > shown:
            out.append(f"其余 {len(req) - shown} 条；附件 required_reading 每页 {page} 条。")
        if tiers.get("invalid"):
            out.append(f"已剔除 {len(tiers['invalid'])} 个错误编号，见收件回执。")
        if tiers.get("truncated"):
            out.append("已截断；各档遗漏编号见附件 omitted，原始结果保留。")
        if section.get("invalid"):
            out.append(f"正式条款剔除 {len(section['invalid'])} 个错误编号，见附件 clause_selection.invalid。")
        if section.get("truncated"):
            out.append("正式条款超出名额已截断，见附件 clause_selection.truncation_note。")
        return NL.join(out)
    for width in (42, 30, 20, 12, 0):
        text = build(width)
        if len(text) <= limit:
            return text
    raise ValueError(f"首屏超过 {limit} 字")


def ungraded(attachment):
    """封单时交维护方补定主次的小清单：进了必读的正式条款里“未分级”的。不阻塞发送。"""
    return [dict(anchor=e["anchor"], title=e["title"]) for e in attachment["required_reading"]
            if e.get("origin") == CLAUSES and e.get("grade") == cl.UNGRADED]
