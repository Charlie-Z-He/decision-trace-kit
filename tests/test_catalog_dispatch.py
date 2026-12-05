"""目录、两档结果校验、附件沿革投影、派工流程（重跑、超时、停工、封单）。

对应原 secretary_trial_test（v4 部分）、receipt_relations_test.test_attachment_and_scoring、
dispatch_match_drill 的行为。
"""
import json
import os
from pathlib import Path

from dtk.catalog import Catalog, InvalidResult, NoValidIds, parse_request, process, score_package, select, trial_dir
from dtk.dispatch import Match, Stopped, init_root, obj
from dtk.matcher import FakeMatcher, Matcher
from dtk.util import data, publish
from helpers import ProjectCase, rid, ruling, source_row

LIMITS = {"must": 12, "maybe": 12}


class SelectTest(ProjectCase):
    def test_invalid_ids_dropped_not_filled(self):
        offered = {rid(1), rid(2)}
        catalog = {rid(1): {}, rid(2): {}, rid(3): {}}
        typo = rid(1).replace("000001Z", "000009Z")  # 只错时间戳、哈希段唯一对应
        tiers = select({"must": [rid(1), typo, rid(3), "unknown"], "maybe": [rid(1), rid(2)]}, offered, LIMITS, catalog)
        self.assertEqual(tiers["must"], [rid(1)])
        self.assertEqual(tiers["maybe"], [rid(2)])  # 同一原件只算一次，先到 must
        reasons = [x["reason"] for x in tiers["invalid"]]
        self.assertEqual(reasons, ["疑似抄写错误、已剔除", "本轮未提供", "编号不存在"])

    def test_truncate_and_reject(self):
        offered = {rid(n) for n in range(1, 16)}
        tiers = select({"must": sorted(offered), "maybe": []}, offered, LIMITS, offered)
        self.assertEqual(len(tiers["must"]), 12)
        self.assertTrue(tiers["truncated"])
        self.assertEqual(len(tiers["omitted"]["must"]), 3)
        self.assertEqual(select({"must": [], "maybe": []}, offered, LIMITS)["must"], [])  # 明确的双空可交件
        with self.assertRaises(NoValidIds):
            select({"must": ["x"], "maybe": []}, offered, LIMITS)
        for bad in ({"ids": []}, {"must": []}, {"must": [1], "maybe": []}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                select(bad, offered, LIMITS)


class CatalogCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.r = {
            1: ruling(1, subject="燃气烤炉预热", question="烤炉开工前要预热吗？", answer="燃气烤炉须预热十分钟。"),
            2: ruling(2, subject="早班出炉时间", question="早班面包几点出炉？", answer="六点出炉。"),
            3: ruling(3, subject="更正早班出炉时间", question="早班出炉改到六点半？", answer="同意改为六点半出炉。",
                      relation=dict(kind="replace", old=[rid(2)])),
            4: ruling(4, subject="收银方式", question="收银收什么？", answer="只收现金。", domains=["front"]),
            5: ruling(5, subject="样本", question="更正上一条吗？", answer="对。", domains=["front"]),
        }
        rows = [source_row(r) | ({"receipt_relation": r["receipt_relation"]} if r["receipt_relation"]["kind"] != "new" else {})
                for r in self.r.values()]
        self.scope(sources=[rows[0]], pending=rows[1:],
                   fragments=[dict(id="gas", anchor=rid(1), quote="燃气烤炉须预热十分钟", summary="燃气烤炉预热十分钟",
                                   topics=["oven"], kinds=["menu"], state="C")],
                   concepts={"terms": {"oven": ["烤炉"]}})
        self.package = dict(id="P1", task="M01", deliverable="menu", paths=[], topics=["烤炉预热"], goal="早班烤炉与出炉")

    def trial(self, name):
        return trial_dir(self.base / name, True)


class CatalogTest(CatalogCase):
    def write(self, cat, state, value):
        path = Path(state["result"])
        publish(path, data(value))

    def test_full_catalog_and_books(self):
        cat = Catalog(self.cfg, self.trial("t1"))
        self.assertEqual(cat.initial(self.package), list(cat.books))
        self.cfg.data["matching"]["full_catalog_chars"] = 10  # 超阈值才分册预筛
        self.cfg.data["matching"]["book_rows"] = 1
        cat = Catalog(self.cfg, self.trial("t2"))
        self.assertLessEqual(len(cat.initial(self.package)), 3)
        self.assertGreater(len(cat.books), 3)

    def test_round_trip_and_receipt_history(self):
        cat = Catalog(self.cfg, self.trial("t3"))
        cat.export()
        state = process(cat, self.package)
        self.assertEqual(state["status"], "未完成")
        text = Path(state["request"]).read_text(encoding="utf8")
        parsed = parse_request(text)
        self.assertEqual(parsed["package"]["id"], "P1")
        self.assertEqual(len(parsed["rows"]), 5)
        self.write(cat, state, {"must": [rid(2), rid(5)], "maybe": [rid(4)]})
        done = process(cat, self.package)
        attachment = obj(done["attachment"])
        rows = {r["anchor"]: r for r in attachment["required_reading"]}
        self.assertEqual(set(rows), {rid(1), rid(3), rid(5)})  # 旧件 2 转向后继 3；脚本命中 1
        self.assertIn("取代了 " + rid(2), rows[rid(3)]["receipt_history"])
        self.assertIn("可能已被更正", rows[rid(5)]["receipt_history"][0])
        self.assertEqual([f["anchor"] for f in attachment["filtered"]], [rid(2)])
        self.assertTrue(attachment["first_screen"].startswith("必读共 3 条，本页 3 条。"))
        self.assertNotIn("已齐", attachment["first_screen"])
        self.assertEqual(process(cat, self.package)["attachment_sha256"], done["attachment_sha256"])  # 重放一致
        answer = dict(must=[dict(anchor=rid(3), quote="同意改为六点半出炉")], optional=[], forbidden=[])
        ev = score_package(cat, self.package, None, answer)["evaluation"]
        self.assertEqual([ev["registered_replaced_must"], ev["hint_unregistered_must"]], [1, 1])
        self.assertEqual(ev["attachment_found"], 1)

    def test_changed_result_rejected(self):
        cat = Catalog(self.cfg, self.trial("t4"))
        cat.export()
        state = process(cat, self.package)
        self.write(cat, state, {"must": [], "maybe": []})
        self.assertEqual(process(cat, self.package)["status"], "完成，零选件")
        Path(state["result"]).write_bytes(data({"must": [rid(1)], "maybe": []}))
        state = score_package(cat, self.package, None, dict(must=[], optional=[], forbidden=[]))
        self.assertEqual(state["status"], "拒收")
        self.assertIn("已收结果摘要改变", state["reason"])
        with self.assertRaises(InvalidResult):
            process(cat, self.package, scoring=True)

    def test_full_catalog_rejects_book_request(self):
        cat = Catalog(self.cfg, self.trial("t5"))
        cat.export()
        state = process(cat, self.package)
        self.write(cat, state, {"request_books": ["bakery-01"]})
        invalid = process(cat, self.package)
        self.assertEqual(invalid["reason"], "全目录已提供，仍请求加读")
        self.assertTrue(invalid["retryable"])

    def test_tampered_book(self):
        cat = Catalog(self.cfg, self.trial("t6"))
        cat.export()
        book = next((cat.root / cat.base / "books").glob("*.jsonl"))
        book.write_bytes(b"{}\n")
        with self.assertRaises(ValueError):
            process(cat, self.package)


class Silent(Matcher):
    def run(self, request_path, result_path):
        return None   # 进程结束但没有结果


class Broken(Matcher):
    def match(self, request_text):
        return {"must": ["not-an-id"], "maybe": []}


class DispatchTest(CatalogCase):
    def order(self, root, name, line="line-a"):
        job = root / "jobs" / name
        publish(job / "draft.json", data(dict(sequence=1, envelope=dict(id=name, task="M01", line=line, instruction="做事。"))))
        publish(job / "package.json", data(dict(self.package, id=name)))
        return Match(self.cfg, root, name)

    def test_happy_path_seal(self):
        root = init_root(self.base / "dispatch")
        m = self.order(root, "o1")
        sig = m.start(1)
        self.assertEqual(m.start(1), sig)  # 重复事件安全重放
        bundle = m.run_matcher(1, FakeMatcher(must_min=2, maybe_min=1))
        self.assertTrue(bundle["eligible_for_send"])
        self.assertFalse(m.claim(1)["launch"])  # 已终结不重复启动
        sealed = m.seal()
        env = obj(sealed["file"])["envelope"]
        self.assertIn("[收尾相关性 v1]", env["instruction"])
        self.assertIn(bundle["sha256"], env["instruction"])
        attachment = obj(bundle["file"])
        self.assertEqual([x[0] for x in attachment["relevance_template"]["must"]],
                         [r["anchor"] for r in attachment["required_reading"]])

    def test_retry_then_pending(self):
        root = init_root(self.base / "dispatch")
        m = self.order(root, "o2")
        sig1 = m.start(1)
        sig2 = m.run_matcher(1, Silent())  # 首轮无结果 → 自动建第二次尝试
        self.assertEqual(sig2["attempt"], 2)
        self.assertEqual(sig1["request_sha256"], sig2["request_sha256"])
        m.claim(2)
        self.assertEqual(m.tick(2, 300)["status"], "等待结果")
        os.utime(m.job / "claim-2.json", (100000, 100000))  # 模拟宿主失联超时
        fallback = m.tick(2, 300)
        self.assertEqual(fallback["matching"], "匹配待办")
        self.assertIn("匹配待办", obj(fallback["file"])["first_screen"])
        with self.assertRaises(ValueError):
            m.seal()

    def test_rejected_result_is_pending(self):
        root = init_root(self.base / "dispatch")
        m = self.order(root, "o3")
        m.start(1)
        bundle = m.run_matcher(1, Broken())
        self.assertEqual(bundle["matching"], "匹配待办")
        self.assertEqual(obj(m.job / "attempt-1.json")["status"], "拒收")

    def test_stop_gate(self):
        root = init_root(self.base / "dispatch")
        m = self.order(root, "o4", line="line-b")
        m.start(1)
        (root / "stops.json").write_text(json.dumps({"stopped": ["line-b"]}), encoding="utf8")
        with self.assertRaises(Stopped):
            m.claim(1)
        (root / "stops.json").write_text(json.dumps({"stopped": []}), encoding="utf8")
        self.assertTrue(m.claim(1)["launch"])

    def test_root_and_identity_checks(self):
        with self.assertRaises(ValueError):
            Match(self.cfg, self.base, "o5")
        root = init_root(self.base / "dispatch")
        job = root / "jobs" / "o6"
        publish(job / "draft.json", data(dict(sequence=1, envelope=dict(id="o6", task="S01", line="x", instruction=""))))
        publish(job / "package.json", data(self.package))
        with self.assertRaises(ValueError):
            Match(self.cfg, root, "o6")
