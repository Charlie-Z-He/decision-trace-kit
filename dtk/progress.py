"""进度视图：从已有记录派生每个“任务＋阶段”的状态，不采信自报、不建手填进度表、不调模型。

纯函数：不读数据库、不调 git、不联网。调用方把项目自己的记录读成下面几类通用记录交进来，
“提交是否存在”的探测结果也由调用方给（commits 映射）。同输入同字节输出。

判定顺序、叠加标记和不一致检查都在数据表 progress_rules.json 里（可用 --rules 换一份），
代码只提供表里 when 字段可选的判定函数（PREDICATES、CHECKS）。

通用记录（JSON 对象；ref 为记录定位，如“文件#行”或“库:表:主键”，缺省时按类型和编号生成）：
  tasks           [{task, stage?（登记的当前阶段）, stages?（阶段先后表）, line?, ref?}]
                  不给 tasks 键（null）时不做“登记里没有”的检查；给了空表则一律算登记缺失。
  dispatches      [{id, task, stage?, line?, time?, obligations?: [义务号], ref?}]
  reports         [{id, dispatch?, task?, stage?, commit?, time?, obligations?: [已落实义务号], ref?}]
                  有 dispatch 且找得到时，任务与阶段以派工单为准。
  processing      [{report, outcome, time?, ref?}]          回报办理；outcome 属 returned_outcomes 即退回
  acceptances     [{task, stage?, commit, verdict, report?, time?, round?, limits?, ref?}]   verdict 取 verdicts.pass/fail 之一；
                  写了 report（回报号）时只绑那一份回报（回报号与提交号都须相符），不按提交号套到同提交的其它回报；
                  limits 为有限定的结论所限范围（文字），状态照结论判定，限定范围写进依据
  obligations     [{id, dispatch, fulfilled: bool, ref?}]  可选：逐条写明义务是否落实，优先于按回报推算
  open_questions  [{id, task, stage?, time?, answered: bool, ref?}]  stage 为空表示挂在整个任务上
  stops           [{scope, words?, time?, released: bool, ref?}]      scope 为线名，"*" 表示全线
  baseline        [{task, stage?, line?, status, refs?: [...], surveyed_at?, confirmed: bool, ref?, ...}]
                  status 为七种之一或“不确定”；其余字段原样保留在输出的 baseline 里
  commits         {提交号: true/false}   缺项表示未探测，不报 A1
  link_issues     [{task, stage?, detail, ref?}]  调用方核对关联时发现对不上、因而没有交进来的记录
                  （如验收写的回报号不存在）；挂到对应“任务＋阶段”行，报 A9，不参与状态判定
  as_of           ISO 时间；只用于 A6 时限提示，不给就不查 A6

一轮：以最新派工单为界（新派工单开启新一轮）；没有派工单而有回报时，以最新的无单回报为界。
状态只看最新一轮；更早轮次的记录只出现在不一致检查里（A1、A3、A4、A8）。

用法：
  python -m dtk.progress --records <通用记录.json> [--rules <规则表.json>] [--out <目录>]
  --out 给出时写 progress.md 与 progress.json；否则把 Markdown 打到标准输出。
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from .util import atomic

RULES_PATH = Path(__file__).with_name("progress_rules.json")
VIEW_SCHEMA = "dtk-progress-view-v1"
NO_STAGE = "—"
GLOBAL = "*"
KINDS = {"dispatch": "派工单", "report": "回报", "processing": "回报办理", "acceptance": "验收",
         "baseline": "初始状态", "stop": "停工", "open_question": "待用户决定", "task": "任务登记"}
EPOCH = datetime.min.replace(tzinfo=timezone.utc)


# ---------- 读表与校验 ----------

def load_rules(path=None):
    rules = json.loads(Path(path or RULES_PATH).read_bytes().decode("utf-8-sig"))
    check_rules(rules)
    return rules


def check_rules(rules):
    if rules.get("schema") != "dtk-progress-rules-v1":
        raise ValueError("规则表 schema 须为 dtk-progress-rules-v1")
    for item in rules["statuses"]:
        if item["when"] not in PREDICATES:
            raise ValueError("规则表状态判定未知：" + item["when"])
        if item.get("name") is None and item.get("use") != "baseline":
            raise ValueError("规则表状态缺名称（只有取初始状态的那条可以不写）")
    for item in rules["overlays"]:
        if item["when"] not in OVERLAYS:
            raise ValueError("规则表叠加标记未知：" + item["when"])
    for item in rules["checks"]:
        if item["when"] not in CHECKS:
            raise ValueError("规则表检查项未知：" + item["when"])
    ids = [c["id"] for c in rules["checks"]]
    if len(ids) != len(set(ids)):
        raise ValueError("规则表检查项编号重复")


def when(value):
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("不是有效时间：" + str(value)) from None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def order(record, id_key="id"):
    return (when(record.get("time")) or EPOCH, str(record.get(id_key, "")))


def stage_of(value):
    return "" if value in (None, "") else str(value)


def ref(kind, record, id_key="id"):
    return record.get("ref") or f"{kind}:{record.get(id_key, '?')}"


def require(record, kind, *fields):
    for field in fields:
        if record.get(field) in (None, ""):
            raise ValueError(f"{KINDS.get(kind, kind)}记录缺 {field}：{json.dumps(record, ensure_ascii=False)}")


# ---------- 每行的上下文 ----------

class Row:
    """一个“任务＋阶段”的全部记录与本轮划分。"""

    def __init__(self, task, stage, data, rules):
        self.task, self.stage, self.rules = task, stage, rules
        self.data = data
        key = (task, stage)
        self.dispatches = sorted(data["by_key"]["dispatch"].get(key, []), key=order)
        self.reports = sorted(data["by_key"]["report"].get(key, []), key=order)
        self.acceptances = sorted(data["by_key"]["acceptance"].get(key, []), key=order)
        self.link_issues = data["by_key"]["link_issue"].get(key, [])
        baselines = sorted(data["by_key"]["baseline"].get(key, []),
                           key=lambda b: (when(b.get("surveyed_at")) or EPOCH, json.dumps(b, sort_keys=True)))
        self.baseline = baselines[-1] if baselines else None
        self.registered = data["tasks"].get(task) if data["tasks"] is not None else None
        known = {d["id"] for d in data["dispatch_index"].values()}
        self.orphans = [r for r in self.reports if r.get("dispatch") not in known]
        self.D = self.dispatches[-1] if self.dispatches else None
        late_orphans = [r for r in self.orphans if not self.D or order(r) > order(self.D)]
        if late_orphans:
            self.anchor = "report"
            self.round_reports = late_orphans
        elif self.D:
            self.anchor = "dispatch"
            self.round_reports = [r for r in self.reports if r.get("dispatch") == self.D["id"]]
        else:
            self.anchor = None
            self.round_reports = []
        self.R = self.round_reports[-1] if self.round_reports else None
        self.processing = data["processing"].get(self.R["id"]) if self.R else None
        self.line = ((self.D or {}).get("line") or (self.registered or {}).get("line")
                     or (self.baseline or {}).get("line"))

    def binds(self, a, report):
        """验收记录是否绑定这份回报：写了回报号的须回报号与提交号都相符；没写的按提交号。"""
        if not report or not report.get("commit") or a.get("commit") != report["commit"]:
            return False
        return a.get("report") in (None, "") or a["report"] == report["id"]

    def verdict(self):
        """绑定本轮最新回报的最新验收记录。"""
        bound = [a for a in self.acceptances if self.binds(a, self.R)]
        return bound[-1] if bound else None

    def earlier_verdicts(self):
        """写明回报号、验的是本行更早回报的验收记录（只进依据，不改状态）。"""
        if not self.R:
            return []
        earlier = {r["id"] for r in self.reports if r is not self.R}
        return [a for a in self.acceptances if a.get("report") in earlier]

    def overridden(self):
        kinds = self.rules["baseline_overridden_by"]
        return any(getattr(self, {"dispatch": "dispatches", "report": "reports",
                                  "acceptance": "acceptances"}[k]) for k in kinds)


# ---------- 状态判定（规则表 statuses[].when） ----------

def latest_report_passed(row):
    v = row.verdict()
    return bool(v) and v.get("verdict") in row.rules["verdicts"]["pass"]


def latest_report_returned(row):
    if not row.R:
        return False
    v = row.verdict()
    if v and v.get("verdict") in row.rules["verdicts"]["fail"]:
        return True
    return bool(row.processing) and row.processing.get("outcome") in row.rules["returned_outcomes"]


def has_latest_report(row):
    return row.R is not None


def dispatch_without_report(row):
    return row.anchor == "dispatch" and not row.round_reports


def baseline_only(row):
    return row.baseline is not None and not row.overridden()


PREDICATES = {"latest_report_passed": latest_report_passed, "latest_report_returned": latest_report_returned,
              "has_latest_report": has_latest_report, "dispatch_without_report": dispatch_without_report,
              "baseline_only": baseline_only, "always": lambda row: True}


# ---------- 叠加标记（规则表 overlays[].when） ----------

def open_question(row):
    return [q for q in row.data["open_questions"]
            if q["task"] == row.task and stage_of(q.get("stage")) in ("", row.stage) and not q.get("answered")]


def stopped(row):
    return [s for s in row.data["stops"]
            if not s.get("released") and (s["scope"] == GLOBAL or (row.line and s["scope"] == row.line))]


OVERLAYS = {"open_question": open_question, "stopped": stopped}


# ---------- 不一致检查（规则表 checks[].when）：每项返回 [(说明, [定位])] ----------

def report_commit_missing(row, item):
    return [(f"回报 {r['id']} 的提交 {r['commit']}", [ref("report", r)]) for r in row.reports
            if r.get("commit") and row.data["commits"].get(r["commit"]) is False]


def acceptance_not_latest(row, item):
    if not row.R or not row.R.get("commit"):
        return []
    commits = {r.get("commit") for r in row.reports}
    reports = {r["id"]: r for r in row.reports}
    out = []
    for a in row.acceptances:
        if a.get("report"):
            target = reports.get(a["report"])
            if target is None:
                out.append((f"验收写的回报 {a['report']} 不在本行回报里", [ref("acceptance", a, "commit")]))
            elif a.get("commit") != target.get("commit"):
                out.append((f"验收绑 {a.get('commit')}，所写回报 {a['report']} 是 {target.get('commit')}",
                            [ref("acceptance", a, "commit")]))
            elif target is not row.R:
                stamp = when(a.get("time"))
                if stamp is not None and stamp >= (when(row.R.get("time")) or EPOCH):
                    out.append((f"最新回报 {row.R['id']} 到后仍只验了更早的回报 {a['report']}", [ref("acceptance", a, "commit")]))
            continue
        if a.get("commit") == row.R["commit"]:
            continue
        stamp = when(a.get("time"))
        if stamp is None or stamp >= (when(row.R.get("time")) or EPOCH) or a.get("commit") not in commits:
            out.append((f"验收绑 {a.get('commit')}，最新回报 {row.R['id']} 是 {row.R['commit']}", [ref("acceptance", a, "commit")]))
    return out


def acceptance_without_report(row, item):
    if row.acceptances and not row.reports:
        return [(f"{len(row.acceptances)} 条验收记录", [ref("acceptance", a, "commit") for a in row.acceptances])]
    return []


def report_without_dispatch(row, item):
    return [(f"回报 {r['id']} 所写派工单 {r.get('dispatch') or '（未写）'} 不存在", [ref("report", r)]) for r in row.orphans]


def obligation_unfulfilled(row, item):
    if row.anchor != "dispatch" or not row.round_reports:
        return []
    explicit = {o["id"]: o for o in row.data["obligations"].get(row.D["id"], [])}
    done = {i for r in row.round_reports for i in r.get("obligations") or []}
    done |= {i for i, o in explicit.items() if o.get("fulfilled") is True}
    missing = sorted((set(row.D.get("obligations") or []) - done) | {i for i, o in explicit.items() if o.get("fulfilled") is False})
    if not missing:
        return []
    refs = [ref("dispatch", row.D)] + [ref("obligation", explicit[i]) for i in missing if i in explicit]
    return [(f"派工单 {row.D['id']} 未落实：" + "、".join(missing), refs)]


def dispatch_overdue(row, item):
    hours, now = item.get("hours"), when(row.data["as_of"])
    if hours is None or now is None or not dispatch_without_report(row):
        return []
    sent = when(row.D.get("time"))
    if sent is None:
        return []
    elapsed = (now - sent).total_seconds() / 3600
    if elapsed <= hours:
        return []
    return [(f"派工单 {row.D['id']} 已派出 {elapsed:.1f} 小时（提示阈值 {hours} 小时）", [ref("dispatch", row.D)])]


def baseline_unconfirmed(row, item):
    if row.source != "baseline" or row.baseline.get("confirmed") is True:
        return []
    return [("初始状态 " + str(row.baseline.get("status")), [ref("baseline", row.baseline, "task")])]


def link_unverified(row, item):
    return [(str(i["detail"]), [i.get("ref") or "link_issue"]) for i in sorted(row.link_issues, key=lambda i: str(i["detail"]))]


def registry_mismatch(row, item):
    if row.data["tasks"] is None:
        return []
    records = ([("dispatch", d, "id") for d in row.dispatches] + [("report", r, "id") for r in row.reports]
               + [("acceptance", a, "commit") for a in row.acceptances]
               + [("open_question", q, "id") for q in open_question(row)])
    if row.baseline:
        records.append(("baseline", row.baseline, "task"))
    if row.registered is None:
        if not records:
            return []
        return [(f"登记里没有任务 {row.task}", sorted({ref(k, r, i) for k, r, i in records}))]
    stages = list(row.registered.get("stages") or [])
    current = stage_of(row.registered.get("stage"))
    known = stages or ([current] if current else [])
    out = []
    if row.stage and known and row.stage not in known:
        out.append((f"登记里任务 {row.task} 没有阶段 {row.stage}", sorted({ref(k, r, i) for k, r, i in records})))
    elif row.stage and current and stages and current in stages and stages.index(current) < stages.index(row.stage):
        out.append((f"登记的当前阶段 {current} 早于记录阶段 {row.stage}", sorted({ref(k, r, i) for k, r, i in records})))
    return out


CHECKS = {"report_commit_missing": report_commit_missing, "acceptance_not_latest": acceptance_not_latest,
          "acceptance_without_report": acceptance_without_report, "report_without_dispatch": report_without_dispatch,
          "obligation_unfulfilled": obligation_unfulfilled, "dispatch_overdue": dispatch_overdue,
          "baseline_unconfirmed": baseline_unconfirmed, "registry_mismatch": registry_mismatch,
          "link_unverified": link_unverified}


# ---------- 汇总 ----------

def prepare(records):
    tasks = records.get("tasks")
    data = {"as_of": records.get("as_of"), "commits": dict(records.get("commits") or {}),
            "tasks": None if tasks is None else {}, "processing": {}, "obligations": {},
            "open_questions": [], "stops": [], "dispatch_index": {},
            "by_key": {k: {} for k in ("dispatch", "report", "acceptance", "baseline", "link_issue")}}
    for t in tasks or []:
        require(t, "task", "task")
        data["tasks"][t["task"]] = t

    def put(kind, key, record):
        data["by_key"][kind].setdefault(key, []).append(record)

    for d in records.get("dispatches") or []:
        require(d, "dispatch", "id", "task")
        if d["id"] in data["dispatch_index"]:
            raise ValueError("派工单号重复：" + d["id"])
        data["dispatch_index"][d["id"]] = d
        put("dispatch", (d["task"], stage_of(d.get("stage"))), d)
    for r in records.get("reports") or []:
        require(r, "report", "id")
        d = data["dispatch_index"].get(r.get("dispatch"))
        if d:
            put("report", (d["task"], stage_of(d.get("stage"))), r)
        else:
            require(r, "report", "task")
            put("report", (r["task"], stage_of(r.get("stage"))), r)
    for p in records.get("processing") or []:
        require(p, "processing", "report", "outcome")
        old = data["processing"].get(p["report"])
        if old is None or order(p, "report") >= order(old, "report"):
            data["processing"][p["report"]] = p
    for a in records.get("acceptances") or []:
        require(a, "acceptance", "task", "commit", "verdict")
        put("acceptance", (a["task"], stage_of(a.get("stage"))), a)
    for o in records.get("obligations") or []:
        require(o, "obligation", "id", "dispatch")
        data["obligations"].setdefault(o["dispatch"], []).append(o)
    for q in records.get("open_questions") or []:
        require(q, "open_question", "id", "task")
        data["open_questions"].append(q)
    for s in records.get("stops") or []:
        require(s, "stop", "scope")
        data["stops"].append(s)
    for i in records.get("link_issues") or []:
        require(i, "link_issue", "task", "detail")
        put("link_issue", (i["task"], stage_of(i.get("stage"))), i)
    for b in records.get("baseline") or []:
        require(b, "baseline", "task", "status")
        put("baseline", (b["task"], stage_of(b.get("stage"))), b)
    return data


def keys(data):
    found = {k for kind in data["by_key"].values() for k in kind}
    found |= {(q["task"], stage_of(q.get("stage"))) for q in data["open_questions"] if stage_of(q.get("stage"))}
    tasks_seen = {t for t, _ in found}
    for q in data["open_questions"]:
        if q["task"] not in tasks_seen and not stage_of(q.get("stage")):
            found.add((q["task"], ""))
    for task, t in (data["tasks"] or {}).items():
        current = stage_of(t.get("stage"))
        if current or task not in {k[0] for k in found}:
            found.add((task, current))

    def position(key):
        stages = list(((data["tasks"] or {}).get(key[0]) or {}).get("stages") or [])
        return (key[0], stages.index(key[1]) if key[1] in stages else len(stages), key[1])

    return sorted(found, key=position)


def evaluate(records, rules=None):
    """返回进度视图（dict）。rules 缺省用包内 progress_rules.json。"""
    rules = rules or load_rules()
    check_rules(rules)
    data = prepare(records)
    rows = []
    for task, stage in keys(data):
        row = Row(task, stage, data, rules)
        for rule in rules["statuses"]:
            if PREDICATES[rule["when"]](row):
                if rule.get("use") == "baseline":
                    row.main, row.source = str(row.baseline["status"]), "baseline"
                else:
                    row.main, row.source = rule["name"], "records"
                break
        else:
            raise ValueError("规则表没有兜底状态（最后一条应为 always）")
        blocked, overlay_refs = [], []
        for item in rules["overlays"]:
            hits = OVERLAYS[item["when"]](row)
            if hits and (item.get("statuses") is None or row.main in item["statuses"]):
                blocked.append(item["name"])
                kind = "open_question" if item["when"] == "open_question" else "stop"
                overlay_refs += [(KINDS[kind], ref(kind, h, "id" if kind == "open_question" else "scope")) for h in hits]
        basis = []
        if row.source == "baseline":
            basis.append((KINDS["baseline"], ref("baseline", row.baseline, "task")))
            basis += [("初始状态依据", str(x)) for x in row.baseline.get("refs") or []]
        else:
            if row.D and row.anchor == "dispatch":
                basis.append((KINDS["dispatch"], ref("dispatch", row.D)))
            if row.R:
                basis.append((KINDS["report"], ref("report", row.R)))
            if row.processing:
                basis.append((KINDS["processing"], ref("processing", row.processing, "report")))
            if row.verdict():
                basis.append((KINDS["acceptance"], ref("acceptance", row.verdict(), "commit")))
                if row.verdict().get("limits"):
                    basis.append(("验收限定", str(row.verdict()["limits"])))
            for a in row.earlier_verdicts():
                basis.append(("此前回报验收", f"上一份回报 {a['report']} 已{a['verdict']}（{ref('acceptance', a, 'commit')}）"))
        basis += overlay_refs
        findings = []
        for item in rules["checks"]:
            for detail, refs in CHECKS[item["when"]](row, item):
                findings.append({"id": item["id"], "level": item["level"], "text": item["text"],
                                 "detail": detail, "refs": refs})
        rows.append({"task": task, "stage": stage or NO_STAGE, "line": row.line, "status": blocked[0] if blocked else row.main,
                     "main_status": row.main, "source": row.source, "blocked": blocked,
                     "basis": [{"kind": k, "ref": r} for k, r in basis], "findings": findings,
                     "baseline": row.baseline if row.source == "baseline" else None})
    return {"schema": VIEW_SCHEMA, "rules": rules.get("version"), "as_of": records.get("as_of"), "rows": rows}


# ---------- 渲染 ----------

def cell(text):
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_markdown(view):
    lines = ["# 进度视图", "",
             f"规则表：{view['rules']}；时点：{view['as_of'] or '（未给）'}；行数：{len(view['rows'])}。"
             "状态由记录派生，不含自报、百分比或预计完成时间。", "",
             "| 任务 | 阶段 | 状态 | 主状态 | 卡在哪 | 依据 | 不一致项 |", "|---|---|---|---|---|---|---|"]
    for r in view["rows"]:
        basis = "<br>".join(cell(f"{b['kind']}：{b['ref']}") for b in r["basis"]) or "—"
        found = "<br>".join(cell(f"{f['id']}［{f['level']}］{f['text']}：{f['detail']}") for f in r["findings"]) or "—"
        lines.append("| " + " | ".join([cell(r["task"]), cell(r["stage"]), cell(r["status"]), cell(r["main_status"]),
                                         cell("、".join(r["blocked"]) or "—"), basis, found]) + " |")
    if not view["rows"]:
        lines.append("| （没有任务） | | | | | | |")
    return "\n".join(lines) + "\n"


def render_json(view):
    return json.dumps(view, ensure_ascii=False, sort_keys=True, indent=1) + "\n"


def write(view, out):
    out = Path(out)
    atomic(out / "progress.md", render_markdown(view).encode("utf-8"))
    atomic(out / "progress.json", render_json(view).encode("utf-8"))
    return [out / "progress.md", out / "progress.json"]


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m dtk.progress", description="从通用记录派生进度视图")
    p.add_argument("--records", type=Path, required=True)
    p.add_argument("--rules", type=Path)
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)
    try:
        view = evaluate(json.loads(a.records.read_bytes().decode("utf-8-sig")), load_rules(a.rules))
    except ValueError as exc:
        print("错误：" + str(exc), file=sys.stderr)
        return 1
    if a.out:
        for path in write(view, a.out):
            print("已写", path)
    else:
        sys.stdout.write(render_markdown(view))
    return 0


if __name__ == "__main__":
    sys.exit(main())
