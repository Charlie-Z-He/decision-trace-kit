"""原件沿革、片段级范围索引、评分区间。对应原 receipt_relations_test / scope_lookup_test 的行为。"""
import subprocess
import unittest

from dtk import intake
from dtk.relations import Relations
from dtk.scope import connect, lookup, observe
from dtk.score import matches, span
from dtk.util import encode
from helpers import ProjectCase, rid, ruling, source_row

A, B, C, D = (rid(n) for n in range(1, 5))


class RelationsTest(ProjectCase):
    def receive(self, r):
        return intake.receive_record(self.cfg, self.handoff, r["id"], encode(r), set(), "requests/" + r["id"] + ".json")

    def test_declarations_at_intake(self):
        a = ruling(1, subject="新样本")
        del a["receipt_relation"]
        self.assertEqual(self.receive(a)["status"], "returned")  # 必须显式声明
        a = ruling(1, subject="新样本")
        self.assertEqual(self.receive(a)["status"], "pending")
        b = ruling(2, subject="更正样本")
        self.assertIn("confirm-new", self.receive(b)["reason"])
        b = ruling(2, subject="更正样本", relation=dict(kind="replace", old=[C]))
        self.assertIn("不存在", self.receive(b)["reason"])
        b = ruling(2, subject="更正样本", relation=dict(kind="replace", old=[A]))
        self.assertEqual(self.receive(b)["status"], "pending")
        c = ruling(3, subject="改为新事项", relation=dict(kind="new", old=[], confirmed_new=True))
        self.assertEqual(self.receive(c)["status"], "pending")
        d = ruling(4, relation=dict(kind="narrow", old=[A]))
        self.assertIn("缺适用范围", self.receive(d)["reason"])

    def test_chain_and_supplement(self):
        src = {k: dict(id=k, subject="固定", question="样本？", answer="同意。") for k in (A, B, C, D)}
        rows = [dict(old=i, new=j, kind=k, basis="同意") for i, j, k in ((A, B, "replace"), (B, C, "replace"), (C, D, "supplement"))]
        graph = Relations(self.cfg, src, rows)
        active, notes = graph.resolve([A, B])
        self.assertEqual(active, [C, D])
        self.assertIn(A, " ".join(notes[C]))
        for bad in (dict(rows[0], basis="未说过的话"), dict(rows[0], new="missing"),
                    dict(rows[0], kind="narrow"), dict(rows[0], new=A), dict(rows[0], old=B, new=A)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Relations(self.cfg, src, [bad])
        with self.assertRaises(ValueError):
            Relations(self.cfg, src, [rows[0], dict(rows[0], kind="supplement")])

    def test_hint_without_registration(self):
        src = {A: dict(id=A, subject="样本", question="样本？", answer="同意。"),
               B: dict(id=B, subject="更正上一条", question="样本？", answer="同意。")}
        graph = Relations(self.cfg, src, [])
        active, notes = graph.resolve([A])
        self.assertEqual(active, [A])  # 提示不屏蔽前件
        self.assertIn("可能已被更正", notes[A][0])


class ScopeTest(ProjectCase):
    def setUp(self):
        super().setUp()
        self.r1 = ruling(1, answer="燃气烤炉须预热十分钟，电烤炉则不用。", question="烤炉开工前要预热吗？")
        self.r2 = ruling(2, answer="同意。", question="早班面包的出炉时间改为六点半可以吗？")
        self.r3 = ruling(3, answer="收银台只收现金。", question="收银方式？", domains=["front"])
        self.r4 = ruling(4, answer="收银台改收扫码，不再收现金。", question="收银方式要不要改？", domains=["front"])
        frags = [
            dict(id="gas", anchor=self.r1["id"], quote="燃气烤炉须预热十分钟", summary="燃气烤炉预热十分钟",
                 topics=["gas-oven"], kinds=["menu"], state="C"),
            dict(id="electric", anchor=self.r1["id"], quote="电烤炉则不用", summary="电烤炉不用预热",
                 topics=["electric-oven"], kinds=["menu"], state="C"),
            dict(id="early", anchor=self.r2["id"], quote="同意", summary="早班出炉六点半", topics=["schedule"],
                 kinds=["menu"], state="C"),
            dict(id="cash", anchor=self.r3["id"], quote="收银台只收现金", summary="只收现金", topics=["payment"],
                 kinds=["manual"], state="C"),
            dict(id="scan", anchor=self.r4["id"], quote="收银台改收扫码", summary="改收扫码", topics=["payment"],
                 kinds=["manual"], state="C"),
        ]
        relations = [dict(old="gas", new="electric", mode="supplement", topics=["electric-oven"]),
                     dict(old="cash", new="scan", mode="replace", topics=[])]
        concepts = {"terms": {"gas-oven": ["燃气"], "electric-oven": ["电烤炉"], "payment": ["收银"], "oven": ["烤炉"]},
                    "parents": {"gas-oven": ["oven"], "electric-oven": ["oven"]},
                    "paths": {"manual/cashier.md": ["payment"]}}
        pend = ruling(5, subject="面团醒发间温度", question="醒发间温度定多少？", answer="待定。")
        self.scope([source_row(r) for r in (self.r1, self.r2, self.r3, self.r4)], frags, relations,
                   [source_row(pend)], concepts)

    def query(self, kind, topics=(), paths=(), **kw):
        with connect(self.cfg) as db:
            return lookup(db, kind, list(paths), list(topics), **kw)

    def test_supplement_branches(self):
        gas = self.query("menu", ["燃气"])["all_ids"]
        electric = self.query("menu", ["电烤炉"])["all_ids"]
        self.assertIn("gas", gas)
        self.assertNotIn("electric", gas)
        self.assertIn("electric", electric)

    def test_replacement_and_history(self):
        result = self.query("manual", paths=["manual/cashier.md"], history=True)
        self.assertEqual(result["all_ids"], ["scan"])
        self.assertEqual([n["id"] for n in result["notes"]], ["cash"])

    def test_short_answer_carries_question_and_pending_leads(self):
        result = self.query("menu", ["早班出炉"])
        row = next(x for x in result["items"] if x["id"] == "early")
        self.assertIn("六点半", row["question"])
        leads = self.query("menu", ["醒发间温度"])
        self.assertIn(rid(5), [r["anchor"] for r in leads["pending_leads"]])
        self.assertNotIn(rid(5), [r["anchor"] for r in leads["items"]])
        self.assertGreater(leads["pending"], 0)

    def test_cycle_rejected(self):
        rows = (self.scope_dir / "relations.jsonl").read_text(encoding="utf8")
        (self.scope_dir / "relations.jsonl").write_text(
            rows + '{"old":"scan","new":"cash","mode":"replace","topics":[]}\n', encoding="utf8")
        with self.assertRaisesRegex(ValueError, "环"):
            self.query("manual")

    def test_observe_close(self):
        repo = self.base / "repo"
        repo.mkdir()

        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), "-c", "user.name=fixture",
                                            "-c", "user.email=fixture@invalid", *args]).decode().strip()
        git("init", "-q")
        git("commit", "-qm", "base", "--allow-empty")
        base = git("rev-parse", "HEAD")
        (repo / "sample.py").write_text("pass")
        git("add", "sample.py")
        git("commit", "-qm", "sample")
        head = git("rev-parse", "HEAD")
        store = self.base / "store"
        store.mkdir()
        with connect(self.cfg, store, create_store=True) as db:
            for _ in range(2):
                observe(db, "M01", repo, base, head, [self.r1["id"]])
            self.assertEqual(db.execute("SELECT count(*) FROM observed").fetchone()[0], 2)
            result = lookup(db, "menu", ["sample.py"], [])
            self.assertEqual(result["observed"], ["electric", "gas"])


class ScoreTest(unittest.TestCase):
    def test_shared_quote_intervals(self):
        original = {"r": "而登记铅封，登记日期。"}
        narrow = span({"anchor": "r", "quote": "登记铅封"}, original)
        long = span({"anchor": "r", "quote": original["r"]}, original)
        other = span({"anchor": "r", "quote": "登记日期"}, original)
        self.assertEqual(len(matches([narrow, other], [long], True)), 1)
        self.assertFalse(matches([narrow], [long], False))
        self.assertFalse(matches([narrow], [other], True))
        self.assertFalse(matches([narrow], [("else", 1, 5)], True))
        with self.assertRaises(ValueError):
            span({"anchor": "r", "quote": "登记"}, original)  # 不唯一须给 occurrence


if __name__ == "__main__":
    unittest.main()
