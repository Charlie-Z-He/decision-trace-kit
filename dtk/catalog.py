"""派工前匹配：机械目录、匹配请求、两档结果校验、与脚本命中合并、随单附件与首屏。

来源（原项目防漏体系，已对照其正式版同步）：
- secretary_trial.py：Catalog、request、process、combine、evaluate；
- secretary_tiers.py：render、select、present；
- receipt_selection.py：apply（把原件沿革投影到附件）。

只迁入最终的 v4 派工口径（must/maybe 两档、坏编号只剔除、全目录阈值内一次给全）。
试验史上的 v1 单档、paired-v1/v2、第三轮 v3 及其回算入口未迁入，原因见 docs/zh-CN/provenance.md。
模型名、指令文件、上限、分册行数、页长由项目配置给出。

秘书（小模型）只决定“值得读哪份材料”：它交回原件号，正文一律由脚本从固定原件读取；
取代关系只按登记处理，不让模型临场判断。
"""
from collections import defaultdict
import json
import re
from pathlib import Path

from .util import clipped, data, publish, records, sha

MARKER = "scope-secretary-trial-v1"
SCHEMA = "scope-match-request-v4"


class InvalidResult(ValueError):
    """单包结果拒收；其它包不受影响。"""


class NoValidIds(ValueError):
    def __init__(self, invalid):
        super().__init__("全部编号无效：" + str(invalid))
        self.invalid = invalid


def trial_dir(path, create=False):
    """匹配工作目录须先登记（含标记文件），防止把结果写进任意目录。"""
    path = Path(path).resolve()
    marker = path / ".scope-trial"
    if create and not marker.exists():
        if path.exists() and any(path.iterdir()):
            raise ValueError("新匹配目录须为空目录")
        publish(marker, data(MARKER))
    if not marker.exists() or marker.read_bytes() != data(MARKER):
        raise ValueError("未登记的匹配目录")
    return path


class Catalog:
    def __init__(self, cfg, root, receipts=None, receipt_relations=None):
        from .relations import registry
        self.cfg = cfg
        m = cfg["matching"]
        self.limits = dict(m["limits"])
        self.page = m["page"]
        self.model = m["model"]
        self.prompt = cfg.prompt_path()
        self.prompt_version = m["prompt_version"]
        self.root = Path(root)
        folder = cfg.scope_dir
        self.sources = {s["id"]: s for name in ("sources.jsonl", "pending.jsonl", "pre-cutover-receipts.jsonl")
                        for s in records(folder / name)}
        self.relations = records(folder / "relations.jsonl")
        self.fragments = records(folder / "fragments.jsonl")
        concepts = json.loads((folder / "concepts.json").read_bytes()) if (folder / "concepts.json").exists() else {}
        self.rel_version = sha(data([self.fragments, self.relations, concepts]))
        extra = records(receipt_relations) if receipt_relations else []
        self.original_links = registry(cfg, self.sources, extra)
        self.rel_version = sha(data([self.rel_version, self.original_links.rows]))
        if receipts:
            for key, src in self.sources.items():
                raw = (Path(receipts) / (key + ".json")).read_bytes()
                if sha(raw) != src["sha256"]:
                    raise ValueError("收件原件摘要不符 " + key)
                obj = json.loads(raw)
                if any(obj[f] != src[f] for f in ("id", "subject", "question", "answer", "domains")):
                    raise ValueError("目录字段与原件不符 " + key)
        self.by_anchor = defaultdict(list)
        for fragment in self.fragments:
            self.by_anchor[fragment["anchor"]].append(fragment)
        self.superseded = {r["old"] for r in self.relations if r["mode"] == "replace"}
        grouped = defaultdict(list)
        for key, src in sorted(self.sources.items()):
            old = self.by_anchor.get(key, [])
            residual = src["answer"]
            for r in old:
                residual = residual.replace(r["quote"], "")
            # 全部片段已被完全取代、且无剩余实义的原件退出日常目录。
            if old and all(r["id"] in self.superseded for r in old) and not any(c.isalnum() for c in residual):
                continue
            ds = src["domains"] or ["unclassified"]
            if not re.fullmatch(r"[a-z0-9_-]+", ds[0]):
                raise ValueError("领域键须为小写英文、数字、下划线或连字符，才能用作册号：" + ds[0])
            short = len(src["answer"]) < m["short_answer_chars"]
            grouped[ds[0]].append(dict(id=key, domains=ds, title=src["subject"],
                                       question=clipped(src["question"], m["short_answer_question_clip"] if short else m["question_clip"]),
                                       answer=clipped(src["answer"], m["answer_clip"])))
        size = m["book_rows"]
        self.books = {}
        for domain, rows in sorted(grouped.items()):
            for i in range(0, len(rows), size):
                self.books[f"{domain}-{i // size + 1:02}"] = (domain, rows[i:i + size])
        self.contents = {k: b"".join(map(data, rows)) for k, (_, rows) in self.books.items()}
        self.index = [dict(id=k, domain=d, rows=len(rows),
                           topics=[clipped(r["title"], 22) for r in (rows[:1] + rows[len(rows) // 2:len(rows) // 2 + 1] + rows[-1:])],
                           sources_digest=sha(data([self.sources[r["id"]]["sha256"] for r in rows])),
                           sha256=sha(self.contents[k])) for k, (d, rows) in self.books.items()]
        self.version = sha(data(self.index))
        self.base = Path("catalog") / self.version

    def export(self):
        publish(self.root / self.base / "index.json", data(self.index))
        for k, raw in self.contents.items():
            publish(self.root / self.base / "books" / (k + ".jsonl"), raw)

    def total_chars(self):
        return sum(len(raw.decode()) for raw in self.contents.values())

    def initial(self, p):
        """阈值内一次给全目录；超出才按词面预筛三册（已知会漏，见设计取舍）。"""
        if self.total_chars() <= self.cfg["matching"]["full_catalog_chars"]:
            return list(self.books)
        from .terms import terms
        query = set(terms(" ".join(p.get("topics", []) + p.get("paths", []))))
        domains = self.cfg.deliverables[p["deliverable"]]
        ranked = []
        for k, (d, rows) in self.books.items():
            weights = []
            for r in rows:
                body = " ".join((r["title"], r["question"], r["answer"]))
                weights.append(len(query.intersection(terms(body))) + 2 * (p["task"].casefold() in body.casefold()))
            ranked.append((sum(sorted(weights, reverse=True)[:3]), k, d))
        ranked.sort(key=lambda x: (-x[0], x[1]))
        primary = next((k for _, k, d in ranked if d == domains[0]), ranked[0][1])
        adjacent = next((k for _, k, d in ranked if d in domains[1:] and k != primary), None)
        return list(dict.fromkeys([primary] + ([adjacent] if adjacent else []) + [k for _, k, _ in ranked]))[:3]

    def request(self, p, number, books):
        body = dict(schema=SCHEMA, package=p, catalog_version=self.version,
                    relations_version=self.rel_version, prompt_version=self.prompt_version,
                    prompt_sha256=sha(self.prompt.read_bytes()), model=self.model,
                    full_catalog_chars_limit=self.cfg["matching"]["full_catalog_chars"], limits=self.limits)
        key = sha(data(body))
        result_path = f"results/{key}/r{number:02}/result.json"
        req = dict(body, key=key, round=number, catalog_index=(self.base / "index.json").as_posix(),
                   allowed_books=[dict(id=k, path=(self.base / "books" / (k + ".jsonl")).as_posix(),
                                       sha256=sha(self.contents[k])) for k in books],
                   result_path=result_path)
        req["instructions"] = self.prompt.read_text(encoding="utf8")
        req["catalog_mode"] = "全目录" if len(books) == len(self.books) else "分册"
        req["catalog_rows"] = [row for book in books for row in self.books[book][1]]
        if req["catalog_mode"] == "分册":
            req["book_index"] = self.index
        return req

    def material(self, req):
        total = 0
        for name, expected in [(req["catalog_index"], self.version)] + [
                (b["path"], b["sha256"]) for b in req["allowed_books"]]:
            raw = (self.root / name).read_bytes()
            if sha(raw) != expected:
                raise ValueError("提供的目录文件已变化 " + name)
            total += len(raw.decode())
        return total


def render(req):
    """纯文本单文件请求：指令、工作包、结果路径、制表符分隔的目录行。"""
    def cell(value):
        return value.replace("\\", "\\\\").replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")
    head = [req["instructions"].rstrip(), "", "工作包 " + json.dumps(req["package"], ensure_ascii=False),
            "结果路径 " + req["result_path"], "提供范围 " + req["catalog_mode"]]
    if "book_index" in req:
        head.append("可申请册 " + json.dumps(req["book_index"], ensure_ascii=False))
    head.extend(["", "目录字段按制表符分隔：编号、领域、标题、所答问题、答复。"])
    for r in req["catalog_rows"]:
        head.append("\t".join(cell(v) for v in (r["id"], "、".join(r["domains"]), r["title"], r["question"], r["answer"])))
    return ("\n".join(head) + "\n").encode()


def parse_request(text):
    """把纯文本请求解析回工作包与目录行（供匹配器使用）。"""
    lines = text.splitlines()
    package = result_path = mode = None
    rows = []
    for line in lines:
        if line.startswith("工作包 ") and package is None:
            package = json.loads(line[len("工作包 "):])
        elif line.startswith("结果路径 ") and result_path is None:
            result_path = line[len("结果路径 "):]
        elif line.startswith("提供范围 ") and mode is None:
            mode = line[len("提供范围 "):]
        elif package is not None and line.count("\t") == 4:
            values = [v.replace("\\t", "\t").replace("\\n", "\n").replace("\\r", "\r").replace("\\\\", "\\")
                      for v in line.split("\t")]
            rows.append(dict(zip(("id", "domains", "title", "question", "answer"), values)))
    return dict(package=package, result_path=result_path, catalog_mode=mode, rows=rows)


def select(obj, offered, limits, catalog=()):
    """校验两档结果。坏编号只剔除并记原因；全部无效才拒收；超上限截断不拒收。"""
    if not isinstance(obj, dict) or set(obj) != {"must", "maybe"}:
        raise ValueError("只接受 must 和 maybe 两个数组，或单独申请加读")
    kept = {}
    dropped = {}
    seen = set()
    invalid = []
    for tier in ("must", "maybe"):
        limit = limits[tier]
        raw = obj[tier]
        if not isinstance(raw, list) or any(not isinstance(k, str) for k in raw):
            raise ValueError(tier + " 含无效类型")
        unique = [k for k in dict.fromkeys(raw) if k in offered and k not in seen]
        for idx, key in enumerate(raw):
            if key in offered:
                continue
            reason = "本轮未提供" if key in catalog else "编号不存在"
            parts = key.split("-", 1)
            if reason == "编号不存在" and len(parts) == 2 and re.fullmatch(r"\d{8}T\d{6}Z", parts[0]):
                suffix = key.rsplit("-", 1)[-1]
                hits = [k for k in catalog if k.rsplit("-", 1)[-1] == suffix]
                if len(hits) == 1 and hits[0].split("-", 1)[1] == parts[1]:
                    reason = "疑似抄写错误、已剔除"   # 绝不代填正确编号
            invalid.append(dict(tier=tier, position=idx + 1, value=key, reason=reason))
        seen.update(unique)
        kept[tier] = unique[:limit]
        dropped[tier] = unique[limit:]
    if invalid and not seen:
        raise NoValidIds(invalid)
    return dict(invalid=invalid, **kept, omitted=dropped, truncated=any(dropped.values()),
                submitted_counts={tier: len(obj[tier]) for tier in ("must", "maybe")})


def combine(cat, db, p, selected):
    """把秘书选件与脚本从已核范围取得的片段合并。按原件去重，保留各自渠道。"""
    from .scope import lookup
    result = lookup(db, p["deliverable"], p.get("paths", []), p.get("topics", []), task=p.get("task"), page_size=cat.page)
    effective = set(result["all_ids"])
    rows = {r["id"]: dict(r) for r in cat.fragments}
    current = [rows[k] for k in result["all_ids"]]
    by_source = defaultdict(list)
    for r in current:
        by_source[r["anchor"]].append(r)
    script_ids = sorted(by_source)
    forwarded = set()
    tags = set(result["tags"])

    def follow(fid):
        if fid in forwarded:
            return
        forwarded.add(fid)
        links = [rel for rel in cat.relations if rel["old"] == fid and
                 (rel["mode"] == "replace" or tags.intersection(rel["topics"]))]
        for rel in links:
            follow(rel["new"])
        if any(rel["mode"] in ("replace", "narrow") for rel in links):
            return
        r = rows[fid]
        if fid not in effective and r["state"] in ("C", "B") and p["deliverable"] in r["kinds"]:
            effective.add(fid)
            current.append(r)

    pending = []
    filtered = []
    for key in selected:
        source = cat.sources[key]
        frags = [r for r in cat.fragments if r["anchor"] == key]
        remainder = source["answer"]
        for f in frags:
            remainder = remainder.replace(f["quote"], "")
        partial = any(c.isalnum() for c in remainder)
        unresolved = not frags or partial
        for f in frags:
            if f["id"] in effective:
                continue
            replacements = [r for r in cat.relations if r["old"] == f["id"] and
                            (r["mode"] == "replace" or r["mode"] == "narrow" and tags.intersection(r["topics"]))]
            if replacements:
                for rel in replacements:
                    follow(rel["new"])
                filtered.append(dict(anchor=key, fragment=f["id"], reason="登记的取代关系", relations=replacements))
            else:
                unresolved = True
        if unresolved:
            pending.append(dict(anchor=key, subject=source["subject"], question=source["question"],
                                quote=source["answer"], status="相关原件，适用范围或沿革待核；可能有先后"))
    for r in current:
        r["question"] = cat.sources[r["anchor"]]["question"]
        r["source_sha256"] = cat.sources[r["anchor"]]["sha256"]
        r["channels"] = (["脚本"] if r["anchor"] in script_ids else ["登记后继"]) + (["秘书"] if r["anchor"] in selected else [])
    planned = sorted(set(by_source) | {r["anchor"] for r in pending} | {rows[k]["anchor"] for k in forwarded if k in effective})
    return dict(current=current, pending=pending, filtered=filtered, planned_anchors=planned,
                first_screen="", script_ids=script_ids)


def apply(cat, db, package, tiers):
    """把已核的原件沿革投影到附件；各档原始选择保留，便于复评分。"""
    links = cat.original_links
    must_raw = tiers["must"]
    must, must_notes = links.resolve(must_raw)
    maybe, maybe_notes = links.resolve(tiers["maybe"])
    attachment = combine(cat, db, package, must)
    script, script_notes = links.resolve(attachment["script_ids"])
    # 脚本也可能指向已失效的旧件；后继若无已核片段，只能标为必读待核。
    extra = [k for k in script if k not in attachment["script_ids"]]
    if extra:
        attachment = combine(cat, db, package, list(dict.fromkeys(must + extra)))
    old_ids = {r["anchor"] for r in attachment["current"] + attachment["pending"] if links.replaced(r["anchor"])}
    for name in ("current", "pending"):
        attachment[name] = [r for r in attachment[name] if r["anchor"] not in old_ids]
    for key in sorted(old_ids | {a for a in must_raw if links.replaced(a)}):
        attachment["filtered"].append(dict(anchor=key, reason="已登记完全取代", successors=sorted(links.terminal(key))))
    attachment["script_ids"] = script
    for r in attachment["current"]:
        if r["anchor"] in extra and "脚本" not in r["channels"]:
            r["channels"].append("脚本")
    notes = {}
    for mapping in (must_notes, maybe_notes, script_notes):
        for k, v in mapping.items():
            notes[k] = list(dict.fromkeys(notes.get(k, []) + v))
    unknown = {k for k in must_raw if k in links.hints and not links.replaced(k)}
    attachment["receipt_history"] = dict(notes=notes, submitted_must=must_raw, submitted_maybe=tiers["maybe"],
                                         registered_replaced=sorted(k for k in must_raw if links.replaced(k)),
                                         hint_only=sorted(unknown))
    required = list(dict.fromkeys(must + extra))
    reference = [k for k in maybe if k not in required]
    return attachment, dict(tiers, must=required, maybe=reference, secretary_must=must)


def present(cat, attachment, tiers):
    """生成必读清单、参考档和首屏。首屏只写“必读共 N 条，本页 K 条”，从不声明“必读已齐”。"""
    page = cat.page
    required = tiers["must"]
    by_id = {}
    for row in attachment["current"]:
        by_id.setdefault(row["anchor"], []).append(row)
    pending = {r["anchor"]: r for r in attachment["pending"]}
    ordered = list(dict.fromkeys(required + list(by_id)))
    entries = []
    for key in ordered:
        if key not in by_id and key not in pending:
            continue
        src = cat.sources[key]
        entries.append(dict(anchor=key, title=src["subject"], question=src["question"],
                            reviewed_fragments=[r["id"] for r in by_id.get(key, [])],
                            must_read=key in required, pending_scope=key in pending))
    maybe = []
    for key in tiers["maybe"]:
        if key not in by_id:
            maybe.append(dict(anchor=key, title=cat.sources[key]["subject"]))
        else:
            for row in by_id[key]:
                row["channels"].append("秘书参考")
    notes = attachment.get("receipt_history", {}).get("notes", {})
    for r in entries + maybe + attachment["current"] + attachment["pending"]:
        if r["anchor"] in notes:
            r["receipt_history"] = notes[r["anchor"]]
    screen = [f"必读共 {len(entries)} 条，本页 {min(page, len(entries))} 条。"]
    for r in entries[:page]:
        label = "待核适用范围" if not r["reviewed_fragments"] else "已核片段／另有待核" if r["pending_scope"] else "已核片段"
        if r.get("receipt_history"):
            label += " · " + r["receipt_history"][0][:65]
        screen.append(f"{label} · {r['title'][:42]} · {r['anchor']}")
    if len(entries) > page:
        screen.append("其余见附件 required_reading。")
    if tiers["truncated"]:
        screen.append("已截断；各档遗漏编号见附件 omitted，原始结果保留。")
    screen.append(f"其余 {max(0, len(entries) - page)} 条；附件 required_reading 每页 {page} 条。")
    if tiers["invalid"]:
        screen.append(f"已剔除 {len(tiers['invalid'])} 个错误编号，见收件回执。")
    attachment["reading_pages"] = [entries[i:i + page] for i in range(0, len(entries), page)]
    attachment.update(selection=tiers, required_reading=entries, reference_titles=maybe,
                      planned_anchors=sorted(set(attachment["planned_anchors"]) | {r["anchor"] for r in maybe}),
                      first_screen=clipped("\n".join(screen), cat.cfg["brief"]["max_chars"]))


def request_file(cat, req):
    return cat.root / "requests" / req["key"] / f"r{req['round']:02}" / "request.txt"


def process(cat, p, imported=None, scoring=False, result_root=None):
    """一轮或数轮文件交接。结果未到返回“未完成”；到了就校验、合并、生成附件。

    result_root：办理登记模式下只从已采用结果的独立目录读结果，不读匹配器写过的路径。
    """
    from .scope import connect
    provided = cat.initial(p)
    trail = []
    number = 1
    while True:
        req = cat.request(p, number, provided)
        request_path = request_file(cat, req)
        chars = cat.material(req)
        if scoring:
            if not request_path.exists() and imported is None:
                return dict(package=p["id"], key=req["key"], status="未完成", rounds=trail)
            if request_path.exists() and request_path.read_bytes() != render(req):
                raise ValueError("已固定请求与当前定义不符")
        else:
            publish(request_path, render(req))
        result_path = Path(imported or result_root or cat.root) / req["result_path"]
        if imported is None and not scoring:
            result_path.parent.mkdir(parents=True, exist_ok=True)
        offered = {r["id"] for k in provided for r in cat.books[k][1]}
        stat = dict(round=number, books=list(provided), directory_chars=sum(len(cat.contents[k].decode()) for k in provided),
                    material_chars=chars, packed_chars=len(render(req).decode()), offered_count=len(offered),
                    requested_ns=request_path.stat().st_mtime_ns if request_path.exists() else None)
        trail.append(stat)
        if not result_path.exists():
            if request_path.with_name("received.json").exists():
                raise InvalidResult("已收结果文件缺失 " + str(result_path))
            return dict(package=p["id"], status="未完成", key=req["key"], request=str(request_path),
                        result=str(result_path), rounds=trail)
        raw = result_path.read_bytes()

        def distinct(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise InvalidResult("结果字段重复 " + key)
                result[key] = value
            return result
        try:
            obj = json.loads(raw, object_pairs_hook=distinct)
            if isinstance(obj, dict) and set(obj) == {"request_books"}:
                values = obj["request_books"]
                if req["catalog_mode"] == "全目录":
                    return dict(package=p["id"], key=req["key"], status="未完成",
                                reason="全目录已提供，仍请求加读", retryable=True,
                                rounds=trail)
                if (not isinstance(values, list) or not all(isinstance(x, str) for x in values)
                        or len(set(values)) != len(values) or not 1 <= len(values) <= 4
                        or not set(values) <= set(cat.books) - set(provided)):
                    raise InvalidResult("加读册不存在、重复或超限")
                kind = "request_books"
            else:
                try:
                    tiers = select(obj, offered, cat.limits, cat.sources)
                except ValueError as err:
                    failure = InvalidResult(str(err))
                    failure.invalid = getattr(err, "invalid", [])
                    raise failure from err
                kind = "selection"
                values = tiers["must"] + tiers["maybe"]
        except (UnicodeDecodeError, json.JSONDecodeError, InvalidResult) as err:
            failure = InvalidResult(f"{result_path}：{err}")
            failure.invalid = getattr(err, "invalid", [])
            raise failure from err
        stat.update(result_ns=result_path.stat().st_mtime_ns if imported is None else None, result_sha256=sha(raw))
        if imported is None and stat["requested_ns"] is not None:
            stat["elapsed_seconds"] = (stat["result_ns"] - stat["requested_ns"]) / 1e9
        # 首次收件固定逐轮回执；再运行时可发现旧轮文件被改写。
        receipt = request_path.with_name("received.json")
        stamp = data(dict(result_sha256=sha(raw)))
        if kind == "selection":
            stamp = data(dict(result_sha256=sha(raw), invalid=tiers["invalid"], omitted=tiers["omitted"]))
        if scoring:
            if receipt.exists() and receipt.read_bytes() != stamp:
                raise InvalidResult("已收结果摘要改变 " + str(result_path))
        else:
            publish(receipt, stamp)
        if kind == "request_books":
            provided += values
            number += 1
            continue
        break
    with connect(cat.cfg) as db:
        attachment, tiers = apply(cat, db, p, tiers)
    present(cat, attachment, tiers)
    attachment.update(package=p, selected=values, offered=sorted(offered), key=req["key"], rounds=trail,
                      timing="文件交接" if imported is None else "离线重放", relations_version=cat.rel_version,
                      catalog_version=cat.version, status="完成" if values else "完成，零选件")
    if scoring:
        return dict(package=p["id"], key=req["key"], status=attachment["status"], rounds=trail, score_input=attachment)
    path = cat.root / "attachments" / req["key"] / "attachment.json"
    publish(path, data(attachment))
    return dict(package=p["id"], status=attachment["status"], key=req["key"], attachment=str(path),
                attachment_sha256=sha(data(attachment)), rounds=trail)


def evaluate(cat, attachment, answer):
    """逐级定位必见件在哪里丢：预筛未给、给了未选、脚本过滤、简报遗漏、首页之后。"""
    from .score import score, tier_metrics
    must = {x["anchor"] for x in answer["must"]}
    offered = set(attachment["offered"])
    selected = set(attachment["selected"])
    effective = {r["anchor"] for r in attachment["current"]}
    printed = effective | {r["anchor"] for r in attachment["pending"]} | {r["anchor"] for r in attachment["reference_titles"]}
    union = selected | set(attachment["script_ids"])
    originals = {k: v["answer"] for k, v in cat.sources.items()}
    history = attachment["receipt_history"]
    tiers = dict(attachment["selection"], must=history["submitted_must"], maybe=history["submitted_maybe"])
    return dict(registered_replaced_must=len(history["registered_replaced"]),
                hint_unregistered_must=len(history["hint_only"]),
                registered_replaced_ids=history["registered_replaced"], hint_unregistered_ids=history["hint_only"],
                required=len(must), secretary_found=len(must & selected), union_found=len(must & union),
                attachment_found=len(must & printed), script_found=len(must & set(attachment["script_ids"])),
                secretary_extra=sorted(selected - {r["anchor"] for r in answer["must"] + answer["optional"]}),
                prefilter_missed=sorted(must - offered),
                offered_not_selected=sorted((must & offered) - selected),
                filtered=sorted((must & union) - set(attachment["planned_anchors"])),
                brief_omissions=sorted((must & set(attachment["planned_anchors"])) - printed),
                first_page_deferred=sorted((must & printed) - {a for a in printed if a in attachment["first_screen"]
                    or any(r["anchor"] == a and r["id"] in attachment["first_screen"] for r in attachment["current"])}),
                fragments=score(answer, attachment["current"], attachment["pending"], originals, cat.page),
                tiers=tier_metrics(tiers, answer))


def score_package(cat, package, imported, answer):
    try:
        state = process(cat, package, imported, scoring=True)
    except InvalidResult as err:
        return dict(package=package["id"], status="拒收", scored=False, reason=str(err))
    attachment = state.pop("score_input", None)
    state["scored"] = attachment is not None and answer is not None
    if state["scored"]:
        state["evaluation"] = evaluate(cat, attachment, answer)
        state["selection"] = attachment["selection"]
    return state
