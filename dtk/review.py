"""随单必读的事后相关性：收件时绑定原派工附件，逐件判定入账；统计表只读汇总。

来源：checks/reading_review.py（原项目防漏体系，已对照其正式版同步）。通用化改动：
- 原 capture 在控制端 channel_control.py receive 里调用、与回报同事务入库；
  这里提供独立的 receive()，只做相关性这一块，入库表结构不变（reading_reviews）；
- 原件号格式取自收件约定（与 intake 相同）。
- 原项目正式版起：附件读取拆成 read_attachment()，附件带 dispatch_id 时须与本单一致；
  新增 read_back()（原 match_attachment_read.py），供工作线复读附件并留回执。
- 正式条款一路：每条必读带 origin（近期裁定／正式条款）与 grade（封单时的主次），
  统计表另按来源 × 主次分列，缺件按来源计。

判定只进统计：一次“不相关”不改变裁定效力、取代关系、检索权重或必读范围。
"""
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from .dispatch import MARK
from .util import atomic, publish, strict_object

LABELS = ("用上了", "相关但没改变做法", "不相关")
SOURCES = ("秘书", "脚本", "两者都有")
# 原件号，或正式条款锚（形如 <路径>#<编号>）。
ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[\w.-]+-[a-fA-F0-9]{8}|[\w./-]+#[\w-]+")
ORIGINS = ("近期裁定", "正式条款")
GRADES = ("主要", "次要", "未分级")


def ids(values, field):
    if not isinstance(values, list) or not all(isinstance(x, str) and ID.fullmatch(x) for x in values):
        raise ValueError(field + " 须为原件号或条款锚数组")
    if len(set(values)) != len(values):
        raise ValueError(field + " 存在重复原件号")
    return set(values)


def validate(feedback, attachment):
    if not isinstance(feedback, dict) or not {"must", "missing"} <= feedback.keys() <= {"must", "missing", "maybe_used"}:
        raise ValueError("最终回报须提供 relevance.must 与 relevance.missing，可另报 maybe_used")
    rows = feedback["must"]
    if not isinstance(rows, list) or any(not isinstance(p, list) or len(p) != 2 or p[1] not in LABELS for p in rows):
        raise ValueError("must 每项须为 [原件号,三值判定]")
    received = ids([p[0] for p in rows], "must")
    expected = {r["anchor"] for r in attachment["required_reading"]}
    if received != expected:
        raise ValueError(f"must 缺判 {sorted(expected - received)}，不属于本单必读 {sorted(received - expected)}")
    maybe = ids(feedback.get("maybe_used", []), "maybe_used")
    provided = {r["anchor"] for r in attachment["reference_titles"]}
    if maybe - provided:
        raise ValueError("maybe_used 含非本单参考原件 " + str(sorted(maybe - provided)))
    missing = ids(feedback["missing"], "missing")
    if missing & (expected | provided):
        raise ValueError("missing 含随单已给的原件")
    return dict(rows), sorted(maybe), sorted(missing)


def read_attachment(dispatch, evidence_roots):
    """按派工正文里的路径与摘要读回随单附件；附件须在登记的证据根内、摘要相符、属于本单。

    来源：reading_review.read_attachment（原项目正式版）。返回 (附件对象, 摘要)。
    """
    text = dispatch["instruction"]
    if text.count(MARK) != 1:
        raise ValueError("派工正文反馈锚重复" if MARK in text else "派工正文没有反馈锚")
    header = text.partition(MARK)[2].splitlines()
    if len(header) < 2 or not header[0].startswith("本单必读附件 ") or not header[1].startswith("SHA-256 "):
        raise ValueError("反馈锚未绑定附件路径和摘要")
    path = Path(header[0].removeprefix("本单必读附件 ")).resolve()
    if not any(path.is_relative_to(Path(r).resolve()) for r in evidence_roots):
        raise ValueError("附件目录未登记")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"附件不可读：{path}") from exc
    digest = hashlib.sha256(raw).hexdigest()
    if digest != header[1].removeprefix("SHA-256 "):
        raise ValueError("原派工附件摘要不符")
    bundle = json.loads(raw)
    if "dispatch_id" in bundle and bundle["dispatch_id"] != dispatch["id"]:
        raise ValueError("附件属于其他派工单")
    return bundle, digest


def read_back(dispatch_file, evidence_roots, out):
    """工作线收到派工单后复读附件，写一份读回回执（同内容重放无害、不同内容拒绝）。

    来源：checks/match_attachment_read.py（原项目正式版）。只证明“附件可读且属于本单”，
    不等于“已读”：系统从不宣布必读已齐。
    """
    env = json.loads(Path(dispatch_file).read_bytes(), object_pairs_hook=strict_object)["envelope"]
    bundle, digest = read_attachment(env, evidence_roots)
    if bundle.get("dispatch_id") != env["id"] or bundle.get("matching") != "匹配完成":
        raise ValueError("附件未绑定本单或匹配待办")
    result = dict(order=env["id"], line=env["line"], sha256=digest,
                  first_required=next((r["anchor"] for r in bundle["required_reading"]), None))
    raw = (json.dumps(result, ensure_ascii=False) + "\n").encode()
    out = Path(out)
    if out.exists():
        if out.read_bytes() != raw:
            raise ValueError("读回回执路径已有不同内容")
    else:
        publish(out, raw)
    return result


def capture(dispatch, report, evidence_roots):
    """dispatch 为最终派工单的 envelope；report 为工作线最终回报。返回入账行或 None（不适用）。"""
    if MARK not in dispatch["instruction"] or not report.get("final"):
        if "relevance" in report:
            raise ValueError("原派工单未绑定阅读反馈" if MARK not in dispatch["instruction"] else "请在最终回报提交阅读反馈")
        return None
    bundle, digest = read_attachment(dispatch, evidence_roots)
    rated, maybe, missing = validate(report.get("relevance"), bundle)
    secret = set(bundle["selection"].get("secretary_must", bundle["selection"]["must"]))
    # 经登记后继转入的原件也由脚本给出；以真正展示的片段为准。由正式条款更正关系转入的收件同样是脚本给出的。
    script = set(bundle.get("script_ids", [])) | {r["anchor"] for r in bundle["current"]} | set(bundle.get("relation_ids", []))
    clauses = set(bundle.get("clause_selection", {}).get("must", []))
    entries = {r["anchor"]: r for r in bundle["required_reading"]}
    items = []
    for anchor, label in sorted(rated.items()):
        # 来源与主次取封单时固化在附件里的值，不随旁表后来的改动回写。
        origin = entries[anchor].get("origin", "近期裁定")
        grade = entries[anchor].get("grade", "未分级")
        if origin == "正式条款":
            if anchor not in clauses:
                raise ValueError("派工附件缺少必读来源")
            source = "秘书"
        else:
            if anchor not in secret | script:
                raise ValueError("派工附件缺少必读来源")
            source = "两者都有" if anchor in secret & script else "秘书" if anchor in secret else "脚本"
        items.append(dict(anchor=anchor, label=label, source=source, origin=origin, grade=grade))
    return dict(order=dispatch["id"], report=report["id"], task=dispatch["task"], line=dispatch["line"],
                attachment=digest, items=items, maybe_used=maybe, missing=missing, **bundle["matching_metadata"])


def install(c):
    c.execute("""CREATE TABLE IF NOT EXISTS reading_reviews(
        job TEXT PRIMARY KEY,report TEXT UNIQUE NOT NULL,at TEXT NOT NULL,body TEXT NOT NULL)""")


def receive(db, dispatch_file, report_file, evidence_roots, received_at=None):
    """校验并入账一份最终回报。缺判、多判、重判在入账前退回；同一回报重复交只记一次。"""
    order = json.loads(Path(dispatch_file).read_bytes(), object_pairs_hook=strict_object)
    report = json.loads(Path(report_file).read_bytes(), object_pairs_hook=strict_object)
    env = order["envelope"]
    if report.get("dispatch_id") != env["id"]:
        raise ValueError("回报指向的派工单不符")
    row = capture(env, report, evidence_roots)
    if row is None:
        return {"recorded": False, "reason": "非最终回报或派工单未绑定阅读反馈"}
    body = json.dumps(row, ensure_ascii=False, sort_keys=True)
    at = received_at or datetime.now(UTC).isoformat(timespec="seconds")
    con = sqlite3.connect(Path(db))
    try:
        with con:
            install(con)
            old = con.execute("SELECT report,body FROM reading_reviews WHERE job=?", (row["order"],)).fetchone()
            if old:
                if old == (row["report"], body):
                    return {"recorded": False, "duplicate": True, "order": row["order"]}
                raise ValueError("该派工单已有另一份最终回报的判定")
            con.execute("INSERT INTO reading_reviews VALUES(?,?,?,?)", (row["order"], row["report"], at, body))
    finally:
        con.close()
    return {"recorded": True, "order": row["order"], "items": len(row["items"])}


def stats(rows):
    labels = Counter(item["label"] for r in rows for item in r["items"])
    sources = Counter(item["source"] for r in rows for item in r["items"])
    return [sum(labels.values()), *(labels[k] for k in LABELS),
            sum(len(r["missing"]) for r in rows), sum(len(r["maybe_used"]) for r in rows),
            *(sources[k] for k in SOURCES)]


def origin_of(anchor):
    return "正式条款" if "#" in anchor else "近期裁定"


def split(rows):
    """按 来源 × 主次 计必读与三值判定；旧附件没有这两栏时记为近期裁定、未分级。"""
    groups = {}
    for r in rows:
        for item in r["items"]:
            key = (item.get("origin", origin_of(item["anchor"])), item.get("grade", "未分级"))
            c = groups.setdefault(key, [0, 0, 0, 0])
            c[0] += 1
            c[1 + LABELS.index(item["label"])] += 1
    return dict(sorted(groups.items(), key=lambda kv: (ORIGINS.index(kv[0][0]), GRADES.index(kv[0][1]))))


def table(columns, rows):
    def cell(v):
        return str(v).replace("\n", " ").replace("|", "\\|")
    return ["|" + "|".join(map(cell, row)) + "|" for row in [columns, ["---"] * len(columns), *rows]]


def ratio(n, d):
    return f"{n}/{d}（{100 * n / d:.1f}%）" if d else "0/0（无必读）"


def render(rows):
    cols = ["必读", "用上了", "相关但没改变做法", "不相关", "缺件", "参考用上", "仅秘书", "仅脚本", "两者都有"]
    out = ["# 随单必读的事后相关性", "",
           "口径为已收最终回报。判定来自执行工作线；不能据此改变裁定效力、检索权重或派工授权。", ""]
    out += table(["派工单", "任务", "领域", "匹配指令", "目录版本", "模型", *cols],
                 [[r[k] for k in ("order", "task", "domain", "prompt", "catalog", "model")] + stats([r]) for r in rows])
    for key, title in (("task", "任务"), ("domain", "领域"), ("prompt", "匹配指令版本")):
        groups = defaultdict(list)
        for r in rows:
            groups[r[key]].append(r)
        body = []
        for name, group in sorted(groups.items()):
            s = stats(group)
            body.append([name, len(group), *s, ratio(s[1], s[0])])
        out += ["", f"## 按{title}合计", ""] + table([title, "单数", *cols, "用上了占比"], body)
    weeks = defaultdict(list)
    missing = defaultdict(list)
    for r in rows:
        year, week, _ = date.fromisoformat(r["received"][:10]).isocalendar()
        weeks[(r["prompt"], f"{year}-W{week:02}")].append(r)
        for anchor in r["missing"]:
            missing[anchor].append(r["order"])
    out += ["", "## 不相关占比（按指令版本、UTC 收件周）", ""]
    out += table(["指令版本", "周", "单数", "不相关／必读"], [[v, w, len(g), ratio(stats(g)[3], stats(g)[0])]
                                                    for (v, w), g in sorted(weeks.items())])
    out += ["", "## 指令版本对照（最近有回报的一周与此前累计）", ""]
    comparison = []
    for version in sorted({r["prompt"] for r in rows}):
        series = sorted((w, g) for (v, w), g in weeks.items() if v == version)
        week, latest = series[-1]
        now = stats(latest)
        prior = stats([r for _, g in series[:-1] for r in g])
        diff = f"{100 * (now[3] / now[0] - prior[3] / prior[0]):+.1f}" if now[0] and prior[0] else "—"
        comparison.append([version, week, len(series), ratio(now[3], now[0]), ratio(prior[3], prior[0]), diff])
    out += table(["指令版本", "最近收件周", "有回报周数", "最近不相关占比", "此前不相关占比", "差（百分点）"], comparison)
    out += ["", "## 按来源与主次合计", ""]
    out += table(["来源", "主次", "必读", "用上了", "相关但没改变做法", "不相关", "用上了占比"],
                 [[o, g, *c, ratio(c[1], c[0])] for (o, g), c in split(rows).items()])
    out += ["", "## 逐单按来源与主次", ""]
    out += table(["派工单", "来源", "主次", "必读", "用上了", "相关但没改变做法", "不相关"],
                 [[r["order"], o, g, *c] for r in rows for (o, g), c in split([r]).items()])
    out += ["", "## 缺件按来源", ""]
    gaps = Counter(origin_of(a) for r in rows for a in r["missing"])
    out += table(["来源", "缺件"], [[o, gaps[o]] for o in ORIGINS])
    out += ["", "## 缺件待核实（重复提及优先）", ""]
    out += table(["缺件原号", "提及单数", "派工单"], [[a, len(g), "、".join(g)]
                                              for a, g in sorted(missing.items(), key=lambda x: (-len(x[1]), x[0]))])
    return "\n".join(out) + "\n"


def project(db, out):
    if Path(out).resolve() == Path(db).resolve():
        raise ValueError("输出不可覆盖收件库")
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reading_reviews'").fetchone()
        rows = [json.loads(body) | {"received": at} for body, at in con.execute(
            "SELECT body,at FROM reading_reviews ORDER BY at,job")] if exists else []
    finally:
        con.close()
    atomic(out, render(rows).encode())
    return len(rows)
