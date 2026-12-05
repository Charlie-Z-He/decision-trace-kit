"""进度视图：七种状态、八项不一致检查、多轮、初始状态被覆盖、停工只叠加在工作线手里的状态上、输出确定。"""
import copy
import io
import json
import random
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from dtk import progress
from helpers import REPO

EXAMPLE = REPO / "examples/library/progress/records.json"
C1, C2, C3 = "a" * 40, "b" * 40, "c" * 40


def example():
    return json.loads(EXAMPLE.read_bytes())


def job(i, task="T01", stage="一", line="desk", time="2031-01-01T00:00:00Z", obligations=("o1",)):
    return dict(id=i, task=task, stage=stage, line=line, time=time, obligations=list(obligations))


def report(i, dispatch, commit=C1, time="2031-01-02T00:00:00Z", obligations=("o1",), **extra):
    return dict(id=i, dispatch=dispatch, commit=commit, time=time, obligations=list(obligations), **extra)


def accept(commit, verdict="通过", task="T01", stage="一", time="2031-01-03T00:00:00Z"):
    return dict(task=task, stage=stage, commit=commit, verdict=verdict, time=time)


def base(**extra):
    records = dict(tasks=[dict(task="T01", stage="一", stages=["一", "二"], line="desk")],
                   dispatches=[], reports=[], processing=[], acceptances=[], obligations=[],
                   open_questions=[], stops=[], baseline=[], commits={})
    records.update(extra)
    return records


def rows(records, rules=None):
    return {(r["task"], r["stage"]): r for r in progress.evaluate(records, rules)["rows"]}


def row(records, key=("T01", "一"), rules=None):
    return rows(records, rules)[key]


def ids(r):
    return sorted({f["id"] for f in r["findings"]})


class StatusTest(unittest.TestCase):
    def test_example_covers_seven_statuses(self):
        view = progress.evaluate(example())
        shown = {r["status"] for r in view["rows"]}
        self.assertEqual(shown, {"验收通过", "退回返工", "已回待验", "已派未回", "未派工", "停工", "等你决定"})
        got = {(r["task"], r["stage"]): (r["status"], r["main_status"]) for r in view["rows"]}
        self.assertEqual(got[("E01", "筹备")], ("停工", "已派未回"))
        self.assertEqual(got[("S01", "调研")], ("等你决定", "已派未回"))
        self.assertEqual(got[("W01", "实现")], ("验收通过", "验收通过"))
        self.assertEqual(got[("H02", "初稿")], ("已派未回", "已派未回"))   # 已解除的停工不算
        self.assertEqual([r["stage"] for r in view["rows"] if r["task"] == "W01"], ["实现", "上线"])

    def test_acceptance_limits_in_basis(self):
        rules = progress.load_rules()
        rules["verdicts"]["pass"].append("有限通过")
        a = dict(accept(C1, "有限通过"), limits="只验了离线部分")
        r = row(base(dispatches=[job("j1")], reports=[report("r1", "j1")], acceptances=[a]), rules=rules)
        self.assertEqual(r["main_status"], "验收通过")
        self.assertIn({"kind": "验收限定", "ref": "只验了离线部分"}, r["basis"])

    def test_acceptance_bound_to_named_report(self):
        records = base(dispatches=[job("j1")], reports=[report("r1", "j1"), report("r2", "j1", time="2031-01-04T00:00:00Z")],
                       acceptances=[dict(accept(C1), report="r1")])
        r = row(records)
        self.assertEqual((r["main_status"], ids(r)), ("已回待验", []))
        self.assertIn({"kind": "此前回报验收", "ref": "上一份回报 r1 已通过（acceptance:" + C1 + "）"}, r["basis"])
        r = row(dict(records, acceptances=[dict(accept(C1, "不通过"), report="r1")]))
        self.assertEqual((r["main_status"], ids(r)), ("已回待验", []))
        r = row(dict(records, acceptances=[dict(accept(C1), report="r2")]))
        self.assertEqual(r["main_status"], "验收通过")
        r = row(dict(records, acceptances=[accept(C1)]))                # 不写回报号：仍按提交号
        self.assertEqual(r["main_status"], "验收通过")
        r = row(dict(records, acceptances=[dict(accept(C1, time="2031-01-05T00:00:00Z"), report="r1")]))
        self.assertEqual((r["main_status"], ids(r)), ("已回待验", ["A2"]))   # 新回报到后仍验旧回报
        r = row(dict(records, acceptances=[dict(accept(C1), report="r9")]))
        self.assertEqual((r["main_status"], ids(r)), ("已回待验", ["A2"]))   # 写的回报不在本行

    def test_returned_by_processing(self):
        r = row(base(dispatches=[job("j1")], reports=[report("r1", "j1")],
                     processing=[dict(report="r1", outcome="returned")]))
        self.assertEqual(r["main_status"], "退回返工")
        r = row(base(dispatches=[job("j1")], reports=[report("r1", "j1")],
                     processing=[dict(report="r1", outcome="reviewed")]))
        self.assertEqual(r["main_status"], "已回待验")

    def test_multi_round_only_latest(self):
        records = base(dispatches=[job("j1")], reports=[report("r1", "j1")],
                       acceptances=[accept(C1, "不通过")])
        self.assertEqual(row(records)["main_status"], "退回返工")
        records["dispatches"].append(job("j2", time="2031-01-04T00:00:00Z"))
        self.assertEqual(row(records)["main_status"], "已派未回")
        records["reports"].append(report("r2", "j2", commit=C2, time="2031-01-05T00:00:00Z"))
        r = row(records)
        self.assertEqual(r["main_status"], "已回待验")
        self.assertEqual(ids(r), [])                       # 上一轮验旧提交不算 A2
        records["acceptances"].append(accept(C2, "通过", time="2031-01-06T00:00:00Z"))
        r = row(records)
        self.assertEqual(r["main_status"], "验收通过")
        self.assertIn({"kind": "回报", "ref": "report:r2"}, r["basis"])
        # 旧派工单的迟到回报不改变本轮
        records["reports"].append(report("r1b", "j1", time="2031-01-07T00:00:00Z"))
        self.assertEqual(row(records)["main_status"], "验收通过")

    def test_baseline_then_overridden(self):
        survey = dict(task="T01", stage="一", status="已回待验", refs=["notes.md#a"], confirmed=False,
                      surveyed_at="2030-12-30T00:00:00Z", open_decisions=["要不要拆"])
        r = row(base(baseline=[survey]))
        self.assertEqual((r["main_status"], r["source"]), ("已回待验", "baseline"))
        self.assertEqual(ids(r), ["A7"])
        self.assertEqual(r["baseline"]["open_decisions"], ["要不要拆"])
        r = row(base(baseline=[dict(survey, confirmed=True)]))
        self.assertEqual(ids(r), [])
        r = row(base(baseline=[dict(survey, status="不确定", confirmed=True)]))
        self.assertEqual(r["main_status"], "不确定")
        r = row(base(baseline=[survey], dispatches=[job("j1")]))
        self.assertEqual((r["main_status"], r["source"], r["baseline"]), ("已派未回", "records", None))
        self.assertEqual(ids(r), [])
        self.assertEqual(row(base())["main_status"], "未派工")

    def test_stop_only_on_worker_hand(self):
        stop = dict(scope="*", words="停！", released=False)
        cases = {"未派工": base(), "已派未回": base(dispatches=[job("j1")]),
                 "退回返工": base(dispatches=[job("j1")], reports=[report("r1", "j1")], acceptances=[accept(C1, "不通过")]),
                 "已回待验": base(dispatches=[job("j1")], reports=[report("r1", "j1")]),
                 "验收通过": base(dispatches=[job("j1")], reports=[report("r1", "j1")], acceptances=[accept(C1)])}
        for main, records in cases.items():
            with self.subTest(main=main):
                r = row(dict(records, stops=[stop]))
                self.assertEqual(r["main_status"], main)
                stopped = main in ("未派工", "已派未回", "退回返工")
                self.assertEqual(r["status"], "停工" if stopped else main)
                self.assertEqual(r["blocked"], ["停工"] if stopped else [])
        line = dict(scope="desk", released=False)
        self.assertEqual(row(base(dispatches=[job("j1")], stops=[line]))["status"], "停工")
        self.assertEqual(row(base(dispatches=[job("j1")], stops=[dict(line, scope="other")]))["status"], "已派未回")
        self.assertEqual(row(base(dispatches=[job("j1")], stops=[dict(line, released=True)]))["status"], "已派未回")

    def test_both_overlays(self):
        q = dict(id="q1", task="T01", answered=False)
        r = row(base(dispatches=[job("j1")], stops=[dict(scope="*", released=False)], open_questions=[q]))
        self.assertEqual((r["status"], r["blocked"], r["main_status"]), ("等你决定", ["等你决定", "停工"], "已派未回"))
        r = row(base(open_questions=[dict(q, answered=True)]))
        self.assertEqual(r["blocked"], [])
        r = row(base(dispatches=[job("j1")], reports=[report("r1", "j1")], open_questions=[dict(q, stage="一")]))
        self.assertEqual((r["status"], r["main_status"]), ("等你决定", "已回待验"))


class CheckTest(unittest.TestCase):
    def test_a1_commit_missing(self):
        records = base(dispatches=[job("j1")], reports=[report("r1", "j1")], commits={C1: False})
        self.assertEqual(ids(row(records)), ["A1"])
        self.assertEqual(ids(row(dict(records, commits={}))), [])      # 未探测不报
        self.assertEqual(ids(row(dict(records, commits={C1: True}))), [])

    def test_a2_old_version(self):
        records = base(dispatches=[job("j1")], reports=[report("r1", "j1"), report("r2", "j1", commit=C2, time="2031-01-04T00:00:00Z")],
                       acceptances=[accept(C1, time="2031-01-05T00:00:00Z")])
        r = row(records)
        self.assertEqual((ids(r), r["main_status"]), (["A2"], "已回待验"))
        self.assertEqual(ids(row(dict(records, acceptances=[accept(C3, time="2031-01-01T00:00:00Z")]))), ["A2"])

    def test_a3_acceptance_without_report(self):
        r = row(base(dispatches=[job("j1")], acceptances=[accept(C1)]))
        self.assertEqual((ids(r), r["main_status"]), (["A3"], "已派未回"))
        r = row(base(acceptances=[accept(C1)]))
        self.assertEqual((ids(r), r["main_status"]), (["A3"], "未派工"))

    def test_a4_report_without_dispatch(self):
        r = row(base(reports=[report("r1", "nope", task="T01", stage="一")]))
        self.assertEqual((ids(r), r["main_status"]), (["A4"], "已回待验"))
        with self.assertRaises(ValueError):
            progress.evaluate(base(reports=[report("r1", "nope")]))      # 无单又无任务号：拒收

    def test_a5_obligation(self):
        records = base(dispatches=[job("j1", obligations=("o1", "o2"))], reports=[report("r1", "j1", obligations=("o1",))])
        r = row(records)
        self.assertEqual(ids(r), ["A5"])
        self.assertIn("o2", r["findings"][0]["detail"])
        self.assertEqual(ids(row(dict(records, obligations=[dict(id="o2", dispatch="j1", fulfilled=True)]))), [])
        self.assertEqual(ids(row(dict(records, reports=[report("r1", "j1", obligations=("o1", "o2"))],
                                      obligations=[dict(id="o1", dispatch="j1", fulfilled=False)]))), ["A5"])
        self.assertEqual(ids(row(base(dispatches=[job("j1", obligations=("o1", "o2"))]))), [])   # 未回报不查

    def test_a6_hint_threshold(self):
        records = base(dispatches=[job("j1")], as_of="2031-01-03T00:00:00Z")
        self.assertEqual(ids(row(records)), [])                         # 默认不查
        rules = progress.load_rules()
        for item in rules["checks"]:
            if item["id"] == "A6":
                item["hours"] = 24
        r = row(records, rules=rules)
        self.assertEqual(ids(r), ["A6"])
        self.assertEqual(r["findings"][0]["level"], "提示")
        self.assertEqual(r["main_status"], "已派未回")                  # 只报，不改状态
        self.assertEqual(ids(row(dict(records, as_of="2031-01-01T12:00:00Z"), rules=rules)), [])

    def test_a7_unconfirmed_baseline(self):
        r = row(base(baseline=[dict(task="T01", stage="一", status="已派未回", confirmed=False)]))
        self.assertEqual(ids(r), ["A7"])
        self.assertEqual(r["findings"][0]["level"], "提示")

    def test_a9_link_issue(self):
        r = row(base(dispatches=[job("j1")], reports=[report("r1", "j1")],
                     link_issues=[dict(task="T01", stage="一", detail="验收写的回报 R-typo 不存在", ref="reviews#1")]))
        self.assertEqual((ids(r), r["main_status"]), (["A9"], "已回待验"))
        r = rows(base(link_issues=[dict(task="T01", stage="九", detail="x")]))[("T01", "九")]
        self.assertEqual(ids(r), ["A8", "A9"])

    def test_a8_registry(self):
        r = rows(base(dispatches=[job("j1", task="X99")]))[("X99", "一")]
        self.assertEqual(ids(r), ["A8"])
        r = rows(base(dispatches=[job("j1", stage="九")]))[("T01", "九")]
        self.assertEqual(ids(r), ["A8"])
        r = rows(base(dispatches=[job("j1", stage="二")]))[("T01", "二")]
        self.assertEqual(ids(r), ["A8"])                               # 登记当前阶段“一”早于记录阶段“二”
        self.assertEqual(ids(rows(base(dispatches=[job("j1", task="X99")], tasks=None))[("X99", "一")]), [])


class RulesAndOutputTest(unittest.TestCase):
    def test_rules_are_data(self):
        rules = progress.load_rules()
        rules["statuses"][2]["name"] = "回报待验"
        r = row(base(dispatches=[job("j1")], reports=[report("r1", "j1")]), rules=rules)
        self.assertEqual(r["main_status"], "回报待验")
        broken = copy.deepcopy(rules)
        broken["checks"][0]["when"] = "nothing"
        with self.assertRaises(ValueError):
            progress.evaluate(base(), broken)

    def test_deterministic(self):
        records = example()
        first = progress.render_json(progress.evaluate(records)), progress.render_markdown(progress.evaluate(records))
        shuffled = copy.deepcopy(records)
        rng = random.Random(7)
        for key in ("tasks", "dispatches", "reports", "acceptances", "stops"):
            rng.shuffle(shuffled[key])
        second = progress.render_json(progress.evaluate(shuffled)), progress.render_markdown(progress.evaluate(shuffled))
        self.assertEqual(first, second)
        view = json.loads(first[0])
        self.assertEqual(view["schema"], "dtk-progress-view-v1")
        self.assertIn("| E01 | 筹备 | 停工 | 已派未回 | 停工 |", first[1])

    def test_cli_writes_same_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(progress.main(["--records", str(EXAMPLE), "--out", str(out / "a")]), 0)
                self.assertEqual(progress.main(["--records", str(EXAMPLE), "--out", str(out / "b")]), 0)
            for name in ("progress.md", "progress.json"):
                self.assertEqual((out / "a" / name).read_bytes(), (out / "b" / name).read_bytes())
        self.assertEqual(progress.render_markdown(progress.evaluate(dict(tasks=[]))).count("（没有任务）"), 1)


if __name__ == "__main__":
    unittest.main()
