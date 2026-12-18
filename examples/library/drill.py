"""示例演练：提交裁定 → 入账对账 → 派工前匹配 → 随单附件 → 回报带相关性判定 → 统计表
→ 办理登记（领取、接管代次、封单后才可发送、附件读回）→ 正式条款一路（两路都成功、失败照发、
无标签拒绝起单）→ 停工接缝。

不依赖任何模型或网络：匹配那一步用确定性的假匹配器（dtk.matcher.FakeMatcher）。
用法（在仓库根目录）：
    python examples/library/drill.py                # 输出到新的临时目录
    python examples/library/drill.py --out <新目录>  # 指定输出目录（须不存在，且不在 Git 工作树内）
"""
import argparse
from datetime import datetime, timezone
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from dtk import config as configuration  # noqa: E402
from dtk import intake, ledger, review  # noqa: E402
from dtk.catalog import Catalog, score_package  # noqa: E402
from dtk.dispatch import FileStopGate, Match, Stopped, init_root, obj  # noqa: E402
from dtk.matcher import FakeMatcher  # noqa: E402
from dtk.sync import sync_pending  # noqa: E402
from dtk.util import data, publish, records, sha  # noqa: E402

AS_OF = datetime(2031, 3, 8, tzinfo=timezone.utc)
RECEIVED = ["2031-03-10T09:00:00+00:00", "2031-03-17T09:00:00+00:00"]
R1, R2, R3, R4, R5 = ("20310301T020000Z-desk-0a1b2c3d", "20310302T020000Z-desk-1b2c3d4e",
                      "20310303T020000Z-desk-2c3d4e5f", "20310304T020000Z-desk-3d4e5f60",
                      "20310306T020000Z-desk-4e5f6071")
Q6 = "20310307T020000Z-desk-5f607182"


def say(*parts):
    print(*parts, flush=True)


def setup(out):
    if out.exists():
        raise ValueError("演练只接受全新目录 " + str(out))
    project = out / "project"
    shutil.copytree(HERE, project, ignore=shutil.ignore_patterns("drill.py", "__pycache__"))
    (out / "handoff").mkdir()
    cfg_data = json.loads((project / "dtk.json").read_bytes())
    cfg_data["paths"]["handoff"] = str(out / "handoff")
    cfg_data["paths"]["cache"] = str(out / "cache")
    (project / "dtk.json").write_text(json.dumps(cfg_data, ensure_ascii=False, indent=2), encoding="utf8")
    return configuration.load(project / "dtk.json"), project


def step_submit(cfg, project):
    say("\n== 1. 提交裁定（6 件：5 条裁定 + 1 个未决问题）==")
    for path in sorted((project / "rulings").glob("*.json")):
        intake.submit_raw(cfg, path.read_bytes())
        say("  已交", path.stem)
    # 反例：声明 new 但标题有“更正”字样且未 --confirm-new，收件入口拒收。
    bad = json.loads((project / "rulings" / (R5 + ".json")).read_bytes())
    bad.update(id="20310306T030000Z-desk-77777777", time="2031-03-06T11:00:00+08:00",
               receipt_relation={"kind": "new", "old": []})
    try:
        intake.submit_raw(cfg, (json.dumps(bad, ensure_ascii=False) + "\n").encode())
        raise AssertionError("反例意外放行")
    except ValueError as err:
        say("  反例被拒：", str(err))
        return str(err)


def step_ledger(cfg):
    say("\n== 2. 入账对账（按原话片段算覆盖）==")
    path = intake.location(cfg)
    result = ledger.inspect(cfg, path, AS_OF)
    by_reason = {}
    for issue in result["issues"]:
        by_reason.setdefault(issue["reason"], []).append(issue)
    say("  台账行", len(result["ledger"]), "；类别", [r["category"] for r in result["ledger"]])
    for reason, rows in sorted(by_reason.items()):
        say(f"  {reason}：{len(rows)}")
    r1 = [i["fragment"]["text"] for i in by_reason.get("原话片段未覆盖", []) if i["receipt"] == R1]
    say("  R1 三段原话只登记了两段义务，报告指出未覆盖的是：", r1)
    gate = ledger.gate_report(cfg, path, AS_OF)
    say("  门禁模式", gate["mode"], "；若现在对 lending 开启拦截会挡住", len(gate["intake"]["preview"].get("lending", [])), "项")
    say("  主要裁定归属提醒：", gate["alerts"])
    # 拦截开关演示：临时对 lending 开启，再交一条 lending 裁定，应被挡住。
    policy = cfg.obligations_dir / "intake-policy.json"
    policy.write_text('{"enforce_domains":["lending"]}\n', encoding="utf8")
    probe = dict(json.loads((cfg.base / "rulings" / (R3 + ".json")).read_bytes()),
                 id="20310308T020000Z-desk-88888888", time="2031-03-08T10:00:00+08:00", subject="【次要】续借次数",
                 question="可以续借几次？", answer="可续借一次。", receipt_relation={"kind": "new", "old": []})
    try:
        intake.submit_raw(cfg, (json.dumps(probe, ensure_ascii=False) + "\n").encode())
        raise AssertionError("拦截开关未生效")
    except ValueError as err:
        blocked = "义务门禁拦截" in str(err)
        say("  开启 lending 拦截后新交件被挡：", blocked)
    policy.write_text('{"enforce_domains":[]}\n', encoding="utf8")
    return dict(ledger_rows=len(result["ledger"]), issues={k: len(v) for k, v in by_reason.items()},
                r1_uncovered=r1, gate_mode=gate["mode"], alerts=gate["alerts"], enforce_blocked=blocked)


def step_dispatch(cfg, root, order, package, report_feedback, received_at, out):
    say(f"\n== 3. 派工前匹配：{order}（{package['goal']}）==")
    job = root / "jobs" / order
    env = dict(id=order, task=package["task"], line="volunteer-a", instruction="按工作包完成任务。")
    publish(job / "draft.json", data(dict(sequence=1, envelope=env)))
    publish(job / "package.json", data(package))
    m = Match(cfg, root, order)
    signal = m.start(1)
    say("  请求已写出", Path(signal["request"]).relative_to(root).as_posix(), "；字节", Path(signal["request"]).stat().st_size)
    bundle = m.run_matcher(1, FakeMatcher(), clause_matcher=FakeMatcher(must_min=2, maybe_min=1))
    attachment = obj(bundle["file"])
    sel = attachment["selection"]
    hist = attachment["receipt_history"]
    say("  匹配结论", bundle["matching"], "；匹配器交回 must", hist["submitted_must"], "maybe", hist["submitted_maybe"])
    say("  按登记沿革处理后的必读", [r["anchor"] for r in attachment["required_reading"]])
    say("  沿革说明", {k: v for k, v in attachment["receipt_history"]["notes"].items()})
    say("  已过滤", [(f["anchor"], f["reason"]) for f in attachment["filtered"]])
    say("  首屏：\n    " + attachment["first_screen"].replace("\n", "\n    "))
    sealed = m.seal()
    say("  派工单", Path(sealed["file"]).relative_to(root).as_posix())
    # 工作线回报：先交一份缺判的（应被退回），再交完整的，最后重复交一次（不重复计数）。
    must = [r["anchor"] for r in attachment["required_reading"]]
    feedback = dict(must=[[a, report_feedback.get(a, "相关但没改变做法")] for a in must],
                    missing=report_feedback.get("missing", []))
    def report(name, fb):
        path = job / f"{name}.json"
        publish(path, data(dict(id=order + "-" + name, dispatch_id=order, final=True, relevance=fb)))
        return path
    db = out / "review.sqlite"
    rejected = None
    if must:
        try:
            review.receive(db, sealed["file"], report(order and "report-missing", dict(feedback, must=feedback["must"][1:])), [root], received_at)
            raise AssertionError("缺判回报意外入账")
        except ValueError as err:
            rejected = str(err)
            say("  缺判回报被退回：", rejected)
    good = report("report-final", feedback)
    accepted = review.receive(db, sealed["file"], good, [root], received_at)
    again = review.receive(db, sealed["file"], good, [root], received_at)
    say("  完整回报入账", accepted, "；重复提交", again)
    return dict(order=order, matching=bundle["matching"], submitted_must=hist["submitted_must"],
                submitted_maybe=hist["submitted_maybe"], resolved_must=sel["secretary_must"],
                required=must, filtered=attachment["filtered"], notes=attachment["receipt_history"]["notes"],
                first_screen=attachment["first_screen"], rejected=rejected, accepted=accepted, duplicate=again,
                attachment_sha256=bundle["sha256"], clause_matching=bundle.get("clause_matching"),
                order_by=[(r["origin"], r["grade"]) for r in attachment["required_reading"]],
                ungraded=[c["anchor"] for c in sealed.get("ungraded_clauses", [])])


def step_score(cfg, root, order, answer):
    """用一份标准答案给这一单评分（示例答案只为演示格式；真实评分须用出题人私存的留出题）。"""
    run = root / "jobs" / order / "run-1"
    cat = Catalog(cfg, run)
    package = obj(root / "jobs" / order / "package.json")
    state = score_package(cat, package, None, answer)
    ev = state["evaluation"]
    say(f"  {order} 评分：必见 {ev['required']}，秘书取到 {ev['secretary_found']}，并集 {ev['union_found']}，"
        f"附件可见 {ev['attachment_found']}；预筛未给 {ev['prefilter_missed']}；给了未选 {ev['offered_not_selected']}")
    return ev


def step_handling(cfg, root, out):
    """办理登记模式：实名领取、后备人接管（代次加一）、旧代次结果不采用、封单后才可发送、工作线读回附件。"""
    say("\n== 4b. 办理登记：领取、接管代次、封单与发送前校验 ==")
    from dtk.handling import Handling
    from dtk.review import read_back
    h = Handling.from_config(cfg, root)
    order = "W01-002"
    job = root / "jobs" / order
    publish(job / "draft.json", data(dict(sequence=1, envelope=dict(
        id=order, task="W01", line="volunteer-c", instruction="借阅详情页加续借按钮。"))))
    publish(job / "package.json", data(dict(id=order, task="W01", deliverable="website", domain="lending",
                                            goal="借阅详情页加续借按钮", decision="续借规则",
                                            topics=["借期", "续借"], paths=["site/loans/detail.html"])))
    m = Match(cfg, root, order, handling=h)
    sig = m.start(1)
    key, digest = (order, 1), sig["request_sha256"]
    say("  待领取：", [r["id"] for r in h.status()["unclaimed"]])
    first = h.claim(key, h.secretary, digest)
    say(f"  {h.secretary} 领取，代次 {first['generation']}")
    second = h.takeover(key, "desk-coordinator", digest, "首办人超时未交")
    say(f"  desk-coordinator 接管，代次 {second['generation']}")
    result, clause_result = out / "handling-result.json", out / "handling-clauses.json"
    FakeMatcher().run(sig["request"], result)
    FakeMatcher(must_min=2, maybe_min=1).run(sig["clause_request"], clause_result)
    payload, clause_payload = result.read_bytes(), clause_result.read_bytes()
    late = h.submit(key, h.secretary, digest, first["generation"], payload, clause_payload=clause_payload)
    say("  原领取人按旧代次交结果：", "已采用" if late["adopted"] else "不采用（记为迟到结果）")
    # 两路一次交回；提交了几路只由传入的参数决定。
    adopted = h.submit(key, "desk-coordinator", digest, second["generation"], payload, clause_payload=clause_payload)
    bundle = m.finish(1, accepted=h.result(key))
    say("  接管人交结果：", "已采用" if adopted["adopted"] else "不采用", "；附件", bundle["matching"])
    draft_env = obj(job / "draft.json")["envelope"]
    try:
        h.verify_dispatch(draft_env, [root])
        raise AssertionError("未封单的派工单通过了发送前校验")
    except ValueError as err:
        unsealed = str(err)
        say("  封单前送发：", unsealed)
    sealed = m.seal()
    env = obj(sealed["file"])["envelope"]
    verified = h.verify_dispatch(env, [root])
    say("  封单后送发校验通过，附件", verified["attachment"][:12] + "…")
    try:
        h.verify_dispatch(dict(env, instruction=env["instruction"] + "\n另加一件事。"), [root])
        raise AssertionError("封单后改动的正文通过了校验")
    except ValueError as err:
        tampered = str(err)
        say("  封单后改正文：", tampered)
    back = read_back(sealed["file"], [root], out / "readback" / f"{order}.json")
    say("  工作线读回附件：首条必读", back["first_required"])
    return dict(generations=[first["generation"], second["generation"]], late_adopted=late["adopted"],
                adopted=adopted["adopted"], events=[e["kind"] for e in h.events(order)],
                unsealed=unsealed, tampered=tampered, sealed_ok=verified["attachment"] == bundle["sha256"],
                read_back=back["sha256"] == bundle["sha256"])


class GarbageMatcher(FakeMatcher):
    """只用于演练正式条款一路失败：写一个不是 JSON 的结果。"""

    def run(self, request_path, result_path):
        publish(Path(result_path), b"not json\n")


def step_clauses(cfg, root):
    """正式条款一路的另外两种情况：这一路两次都失败照发并在首屏标明；工作包没有可用标签时拒绝起单。"""
    say("\n== 4c. 正式条款一路：失败照发、无标签拒绝起单 ==")
    order = "H01-003"
    job = root / "jobs" / order
    publish(job / "draft.json", data(dict(sequence=1, envelope=dict(
        id=order, task="H01", line="volunteer-d", instruction="手册补一节活动室人数上限。"))))
    publish(job / "package.json", data(dict(id=order, task="H01", deliverable="handbook", domain="space",
                                            goal="手册写明活动室容量", decision="人数上限",
                                            topics=["活动室预约", "容量"], paths=["handbook/rooms.md"])))
    m = Match(cfg, root, order)
    first = m.start(1)
    retry = m.run_matcher(1, FakeMatcher(must_min=2, maybe_min=1), clause_matcher=GarbageMatcher())
    say(f"  首轮正式条款结果不是 JSON：重跑第 {retry['attempt']} 次，只跑 {retry['routes']}；"
        f"请求字节相同：{retry['clause_request_sha256'] == first['clause_request_sha256']}")
    bundle = m.run_matcher(2, FakeMatcher(must_min=2, maybe_min=1), clause_matcher=GarbageMatcher())
    attachment = obj(bundle["file"])
    say("  重跑仍失败：", bundle["clause_matching"], "；可发送：", bundle["eligible_for_send"])
    for line in attachment["first_screen"].splitlines()[:2]:
        say("    " + line)
    sealed = m.seal()
    failed = dict(retry_routes=retry["routes"], same_request=retry["clause_request_sha256"] == first["clause_request_sha256"],
                  clause_matching=bundle["clause_matching"], eligible=bundle["eligible_for_send"],
                  flagged="正式条款匹配待办" in attachment["first_screen"],
                  lookup_read=attachment["clause_selection"]["lookup"]["read"],
                  origins=sorted({r["origin"] for r in attachment["required_reading"]}),
                  sealed=Path(sealed["file"]).exists(), ungraded=sealed["ungraded_clauses"])
    order = "H01-004"
    job = root / "jobs" / order
    publish(job / "draft.json", data(dict(sequence=1, envelope=dict(
        id=order, task="H01", line="volunteer-d", instruction="给前台换一盏台灯。"))))
    publish(job / "package.json", data(dict(id=order, task="H01", deliverable="handbook", paths=[],
                                            topics=["给前台换一盏台灯"], goal="前台照明")))
    try:
        Match(cfg, root, order).start(1)
        raise AssertionError("没有可用标签的工作包被起单")
    except ValueError as err:
        refused = str(err)
    say("  无标签拒绝起单：", refused[:40] + "…；未留下请求目录：", not (job / "run-1").exists())
    return dict(failed=failed, no_tags=refused, no_tags_left_files=(job / "run-1").exists())


def step_stop(cfg, root):
    say("\n== 5. 停工接缝 ==")
    order = "H01-002"
    job = root / "jobs" / order
    publish(job / "draft.json", data(dict(sequence=1, envelope=dict(id=order, task="H01", line="volunteer-b", instruction="x"))))
    publish(job / "package.json", data(dict(id=order, task="H01", deliverable="handbook", paths=[], topics=[], goal="x")))
    (root / "stops.json").write_text('{"stopped":["*"]}', encoding="utf8")
    try:
        Match(cfg, root, order).start(1)
        raise AssertionError("停工未生效")
    except Stopped as err:
        say("  全局停工时 start 被拒：", str(err))
    finally:
        (root / "stops.json").unlink()
    return True


def run(out):
    out = out.resolve()
    cfg, project = setup(out)
    say("演练目录", out.name)
    refused = step_submit(cfg, project)
    led = step_ledger(cfg)
    say("\n== 2b. 文档维护方接件入账（receive --all-local），再机械编目录 ==")
    intake.receive_local_all(cfg, intake.location(cfg), intake.rule_keys(cfg), out=lambda *a: say("  ", *a))
    n = sync_pending(cfg)
    say(f"  已把 {n} 件未整理原件机械编入目录（pending.jsonl）；已读并拆片段的 2 件在 sources.jsonl")
    root = init_root(out / "dispatch")
    w = step_dispatch(cfg, root, "W01-001",
                      dict(id="W01-001", task="W01", deliverable="website", domain="lending",
                           goal="借阅详情页改版：显示借期和到期提醒", decision="借期与提醒文案",
                           topics=["借期", "到期提醒"], paths=["site/loans/detail.html"]),
                      {R1: "用上了", R2: "用上了", R3: "不相关", "missing": []}, RECEIVED[0], out)
    h = step_dispatch(cfg, root, "H01-001",
                      dict(id="H01-001", task="H01", deliverable="handbook", domain="space",
                           goal="志愿者手册：活动室预约流程", decision="预约方式",
                           topics=["活动室预约"], paths=["handbook/rooms.md"]),
                      {R5: "用上了", "missing": [Q6]}, RECEIVED[1], out)
    say("\n== 4. 统计表与评分 ==")
    table = out / "必须看事后相关性.md"
    rows = review.project(out / "review.sqlite", table)
    say("  统计表", table.name, "；已收最终回报", rows, "单")
    answers = {
        "W01-001": dict(must=[dict(anchor=R1, quote="借期一律 21 天"), dict(anchor=R2, quote="儿童绘本借期改为 14 天")],
                        optional=[dict(anchor=R3, quote="提醒只发邮件")], forbidden=[]),
        "H01-001": dict(must=[dict(anchor=R5, quote="活动室改为网上预约")], optional=[],
                        forbidden=[dict(anchor=R4, quote="活动室只接受当面预约")]),
    }
    scores = {k: step_score(cfg, root, k, v) for k, v in answers.items()}
    handled = step_handling(cfg, root, out)
    clause_cases = step_clauses(cfg, root)
    stopped = step_stop(cfg, root)
    result = dict(refused_unconfirmed_new=refused, ledger=led, synced=n, dispatch=[w, h], handling=handled, clauses=clause_cases,
                  table=str(table),
                  table_sha256=sha(table.read_bytes()), reviews=rows,
                  scores={k: {f: v[f] for f in ("required", "secretary_found", "union_found", "attachment_found",
                                                 "registered_replaced_must")} for k, v in scores.items()},
                  stop_gate=stopped)
    publish(out / "演练回执.json", data(result))
    say("\n演练完成。回执：", "演练回执.json")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    out = a.out or Path(tempfile.mkdtemp(prefix="dtk-drill-")) / "run"
    run(out)


if __name__ == "__main__":
    main()
