"""由不可变收件生成待拆行，按原话片段对账；拦截开关按领域开启。

来源：checks/obligation_intake.py 与 obligation_gate.py 中的豁免校验、主要裁定归属提醒
（原项目防漏体系，已对照其正式版同步）。通用化改动：
- 领域、类别标记、未决措辞、片段边界从配置读取；
- 义务登记改为 obligations.jsonl（id、ruling 锚列表、text），原项目从探针定义读取；
- 探针、L0–L4 等级、交付物发布查询未迁入（项目专用），见 docs/zh-CN/design-notes.md；
- 任务卡领域的门禁入口（task_gate）改为调用方直接给领域。
报告不回写原件或人工处置。
"""
from datetime import datetime, timedelta, timezone
import json
import re

from .util import atomic, digest, encode, read_json, records


def instant(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("回看时刻需要时区")
    return at.astimezone(timezone.utc)


def text_of(r):
    return r["question"] if r["type"] == "question" else r["answer"]


def anchor_of(receipt_id):
    return "r-" + receipt_id.rsplit("-", 1)[-1]


def projection(cfg, r, raw):
    if r["type"] not in ("ruling", "question"):
        return None
    lc = cfg["ledger"]
    text = text_of(r)
    category = r.get("ruling_kind")
    if r["type"] == "question":
        category = "open"
    elif not category:
        category = ("open" if lc["open_marker"] in r["subject"] or re.fullmatch(lc["open_phrase"], text)
                    else "minor" if lc["minor_marker"] in r["subject"] else "major")
    if category not in ("major", "minor", "open"):
        raise ValueError("未知裁定类别")
    n = lc["summary_chars"]
    row = dict(receipt=r["id"], anchor=anchor_of(r["id"]), domains=sorted(set(r["domains"])),
               category=category, source_sha256=digest(raw), text_sha256=digest(text.encode()),
               summary=text[:n], question=r["question"][:n], stage="待拆")
    if category == "open":
        row["stage"] = "未决"
        if "trigger" in r:
            row["trigger"] = r["trigger"]
        if "review_at" in r:
            row["review_at"] = instant(r["review_at"]).isoformat()
        if not (row.get("trigger") or row.get("review_at")):
            # 没有回看字段时只约下次查看，不推定用户的决定日期。
            hours = cfg["intake"]["open_default_review_hours"]
            row["review_at"] = (instant(r["time"]) + timedelta(hours=hours)).isoformat()
    elif "trigger" in r or "review_at" in r:
        raise ValueError("仅未决收件可登记触发条件或回看时点")
    return row


def fragments(cfg, r, extra=()):
    """按原话字符偏移切片。自动边界只能再细分，人工大段标注抹不掉。"""
    text = text_of(r)
    cuts = {0, len(text), *(m.end() for m in re.finditer(cfg["ledger"]["fragment_boundary"], text))}
    for n in (*r.get("fragment_breaks", []), *extra):
        if type(n) is not int or not 0 < n < len(text):
            raise ValueError("原话片段偏移越界")
        cuts.add(n)
    points = sorted(cuts)
    return [{"start": a, "end": b, "text": text[a:b], "key": f"{a}-{b}-" + digest(text[a:b].encode())}
            for a, b in zip(points, points[1:]) if text[a:b].strip()]


def install(db):
    db.execute("CREATE TABLE IF NOT EXISTS obligation_intake(id TEXT PRIMARY KEY,row_json TEXT NOT NULL)")


def register(cfg, db, r, raw):
    row = projection(cfg, r, raw)
    if row is None:
        return
    install(db)
    payload = encode(row).decode()
    db.execute("INSERT OR IGNORE INTO obligation_intake VALUES(?,?)", (r["id"], payload))
    if db.execute("SELECT row_json FROM obligation_intake WHERE id=?", (r["id"],)).fetchone()[0] != payload:
        raise ValueError("待拆行已绑定不同原件 " + r["id"])


def submit_local(cfg, path, r, raw):
    """待拆行与待导出原件先在同一事务里保全，再写 requests 文件；中断后下次提交或批量接件恢复。"""
    from . import intake
    with intake.receipt_db(path, write=True) as db:
        enforce(cfg, path, r["domains"], (r, raw), db)
        target = path / "requests" / (r["id"] + ".json")
        if target.exists() and intake.read_file(cfg, target) != raw:
            raise ValueError("请求号已有不同原文 " + r["id"])
        register(cfg, db, r, raw)
        db.execute("CREATE TABLE IF NOT EXISTS obligation_exports(id TEXT PRIMARY KEY,raw BLOB NOT NULL)")
        db.execute("INSERT OR IGNORE INTO obligation_exports VALUES(?,?)", (r["id"], raw))
    publish_pending(cfg, path)
    return target


def publish_pending(cfg, path):
    from . import intake
    with intake.receipt_db(path) as db:
        if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='obligation_exports'").fetchone():
            return
        rows = db.execute("SELECT id,raw FROM obligation_exports ORDER BY id").fetchall()
    for name, raw in rows:
        intake.put_request(cfg, path, name, raw)
        with intake.receipt_db(path, write=True) as db:
            db.execute("DELETE FROM obligation_exports WHERE id=? AND raw=?", (name, raw))


def sources(cfg, path, db, diagnostics):
    from . import intake
    inputs = {}

    def add(raw, name):
        try:
            r = json.loads(raw)
            if not isinstance(r, dict):
                raise ValueError("收件格式不符")
            if r.get("type") not in ("ruling", "question"):
                return
            intake.validate(cfg, raw, set(r.get("rule_ids", [])), name)
            if name in inputs and inputs[name][1] != raw:
                diagnostics.append(dict(reason="同号收件冲突", receipt=name,
                                        domains=sorted(set(r["domains"]) | set(inputs[name][0]["domains"]))))
                return
        except (ValueError, TypeError, KeyError) as exc:
            diagnostics.append(dict(reason="来源不可核", receipt=name, domains=[], diagnostic=str(exc)))
            return
        inputs[name] = (r, raw)
    if path is not None and (path / "requests").is_dir():
        for f in sorted((path / "requests").glob("*.json")):
            try:
                add(intake.read_file(cfg, f), f.stem)
            except (OSError, ValueError) as exc:
                diagnostics.append(dict(reason="来源不可核", receipt=f.stem, domains=[], diagnostic=str(exc)))
    if db:
        for r in db.execute("SELECT id,raw FROM receipts WHERE record IS NOT NULL AND source NOT LIKE 'requests/%'"):
            add(bytes(r["raw"]), r["id"])
    return inputs


def stored(db):
    if not db or not db.execute("SELECT 1 FROM sqlite_master WHERE name='obligation_intake'").fetchone():
        return {}
    return {r[0]: json.loads(r[1]) for r in db.execute("SELECT id,row_json FROM obligation_intake")}


def policy(cfg):
    path = cfg.obligations_dir / "intake-policy.json"
    return read_json(path) if path.exists() else {"enforce_domains": []}


def definitions(cfg):
    folder = cfg.obligations_dir
    obligations = records(folder / "obligations.jsonl")
    return dict(policy=policy(cfg), annotations=records(folder / "fragment-claims.jsonl"),
                breaks=records(folder / "fragment-breaks.jsonl"),
                events=records(folder / "question-events.jsonl"),
                obligations={o["id"]: o["ruling"] for o in obligations},
                exemptions={e["ruling"] for e in records(folder / "non-obligations.jsonl")})


def report(cfg, inputs, ledger, defs, now):
    annotations = {}
    boundaries = {}
    for b in defs.get("breaks", []):
        boundaries.setdefault((b["receipt"], b["source_sha256"]), []).extend(b["offsets"])
    for a in defs["annotations"]:
        annotations.setdefault((a["receipt"], a["fragment"]), []).append(a)
    events = {e["id"] for e in defs["events"] if e.get("evidence") and instant(e["at"]) <= now}
    events.update("receipt:" + name for name, (r, _) in inputs.items() if instant(r["time"]) <= now)
    issues = []
    coverage = {}
    resolutions = {}
    for other, raw in inputs.values():
        if other.get("resolves") and projection(cfg, other, raw)["category"] != "open":
            resolutions.setdefault(other["resolves"], []).append(instant(other["time"]))
    for name in sorted(inputs.keys() | ledger.keys()):
        row = ledger.get(name)
        if name not in inputs:
            issues.append(dict(reason="有台账无收件", receipt=name, domains=row["domains"]))
            continue
        r, raw = inputs[name]
        expected = projection(cfg, r, raw)

        def issue(reason, **detail):
            issues.append(dict(reason=reason, receipt=name, domains=expected["domains"], **detail))
        if row != expected:
            issue("缺待拆行" if row is None else "待拆行与原件不符")
        if expected["category"] == "open":
            resolved = any(at >= instant(r["time"]) for at in resolutions.get(name, []))
            if not resolved and ((expected.get("review_at") and instant(expected["review_at"]) <= now)
                                 or expected.get("trigger") in events):
                issue("未决到期或触发", trigger=expected.get("trigger"), review_at=expected.get("review_at"))
        pieces = fragments(cfg, r, boundaries.get((name, expected["source_sha256"]), []))
        covered = []
        for piece in pieces:
            def valid(a):
                kind = a["kind"]
                if a.get("source_sha256") != expected["source_sha256"]:
                    return False
                if kind == "obligation":
                    return expected["anchor"] in defs["obligations"].get(a.get("ref"), [])
                if kind == "exemption":
                    return a.get("ref") == expected["anchor"] and a["ref"] in defs["exemptions"]
                return kind == "no-requirement" and bool(a.get("reason", "").strip())
            matches = [a for a in annotations.get((name, piece["key"]), []) if valid(a)]
            if matches:
                covered.append({"fragment": piece["key"], "claims": matches})
            else:
                issue("原话片段未覆盖", fragment=piece)
        coverage[name] = {"total": len(pieces), "covered": len(covered), "matches": covered}
    return issues, coverage


def inspect(cfg, path, now, defs=None, candidate=None, db=None):
    from . import intake
    if db is None:
        with intake.receipt_db(path) as con:
            return snapshot(cfg, path, con, now, defs or definitions(cfg), candidate)
    return snapshot(cfg, path, db, now, defs or definitions(cfg), candidate)


def snapshot(cfg, path, db, now, defs, candidate):
    diagnostics = []
    inputs = sources(cfg, path, db, diagnostics)
    ledger = stored(db)
    if candidate:
        r, raw = candidate
        row = projection(cfg, r, raw)
        if row and r["id"] not in inputs:
            inputs[r["id"]] = candidate
            ledger.setdefault(r["id"], row)
    unreadable = {x["receipt"] for x in diagnostics if x["reason"] == "来源不可核"}
    findings, coverage = report(cfg, inputs, ledger, defs, now)
    issues = [i for i in findings if i["reason"] != "有台账无收件" or i["receipt"] not in unreadable]
    issues.extend(x for x in diagnostics if x["reason"] == "同号收件冲突")
    flags = defs["policy"]["enforce_domains"]
    if not isinstance(flags, list) or set(flags) - cfg.domains:
        raise ValueError("未登记的拦截领域")
    return {"ledger": [ledger[k] for k in sorted(ledger)], "coverage": coverage, "diagnostics": diagnostics,
            "issues": issues,
            "preview": {d: [i for i in issues if d in i["domains"]] for d in sorted({d for i in issues for d in i["domains"]})},
            "enforce_domains": flags}


def enforce(cfg, path, domains, candidate=None, db=None, now=None):
    """拦截开关。只对已开启的领域、只按确定事实（未覆盖、到期未决、账源不符）拦截。"""
    flags = policy(cfg)["enforce_domains"]
    if not set(domains).intersection(flags):
        return None
    if path is None:
        raise ValueError("此领域已开启拦截，缺少收件来源")
    result = inspect(cfg, path, now or datetime.now(timezone.utc), candidate=candidate, db=db)
    affected = set(domains) & set(result["enforce_domains"])
    blocked = [i for i in result["issues"] if affected.intersection(i["domains"])]
    if blocked:
        raise ValueError("义务门禁拦截 " + json.dumps(blocked, ensure_ascii=False))
    return result


def exemption_errors(cfg):
    """豁免登记的结构检查（来自 obligation_gate.review）。"""
    defs = definitions(cfg)
    errors = []
    rows = records(cfg.obligations_dir / "non-obligations.jsonl")
    seen = set()
    covered = {r for refs in defs["obligations"].values() for r in refs}
    for item in rows:
        if item.get("ruling") in seen:
            errors.append("重复豁免 " + str(item.get("ruling")))
        seen.add(item.get("ruling"))
        if not item.get("reason") or not item.get("ruling"):
            errors.append("non-obligation 缺原因或原件")
        if item.get("category") == "superseded" and not item.get("successor"):
            errors.append("被取代记录缺后继")
        if item.get("category") not in ("authorization", "historical", "superseded"):
            errors.append("non-obligation 类别无效 " + str(item.get("ruling")))
        if item.get("ruling") in covered and not any(a.get("kind") == "exemption" and a.get("ref") == item["ruling"]
                                                     for a in defs["annotations"]):
            errors.append("整条豁免与同一义务锚冲突 " + str(item.get("ruling")))
    return errors


def ownership_alerts(cfg, result, now):
    """主要裁定是否已有义务或豁免归属；只报告，不拦截（软性提醒）。"""
    defs = definitions(cfg)
    declared = {r for refs in defs["obligations"].values() for r in refs} | defs["exemptions"]
    alerts = []
    for row in result["ledger"]:
        if row["category"] != "major" or row["anchor"] in declared:
            continue
        stamp = datetime.strptime(row["receipt"][:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        due = (now - stamp).total_seconds() >= 86400
        alerts.append(("超24小时缺归属 " if due else "待分类 ") + row["anchor"])
    return alerts


def gate_report(cfg, path, now):
    result = inspect(cfg, path, now) if path else {"issues": [], "preview": {}, "enforce_domains": policy(cfg)["enforce_domains"], "ledger": []}
    alerts = exemption_errors(cfg) + ownership_alerts(cfg, result, now)
    return {"mode": "domain-gated" if result["enforce_domains"] else "report-only", "alerts": alerts, "intake": result}


def rebuild(cfg, path):
    """只补缺行；冲突与多余行留原件，在报告里给出具体身份。"""
    from . import intake
    with intake.receipt_db(path, write=True) as db:
        diagnostics = []
        rows = sources(cfg, path, db, diagnostics)
        install(db)
        existing = stored(db)
        for name, (r, raw) in rows.items():
            if name not in existing and not any(x["receipt"] == name for x in diagnostics):
                register(cfg, db, r, raw)


def write_report(result, out):
    if out:
        atomic(out, encode(result))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
