"""原项目正式版起新增的部分：办理登记（领取、接管代次、迟到结果、封单与发送前校验）、
附件读回、切换前过渡原件、reviewed_new。对应原 match_channel_test / receipt_relations_test 新增用例的行为。"""
import json
from pathlib import Path

from dtk import intake
from dtk.catalog import Catalog
from dtk.dispatch import Match, init_root, obj
from dtk.handling import Handling
from dtk.matcher import FakeMatcher
from dtk.relations import Relations
from dtk.review import read_attachment, read_back, receive
from dtk.scope import connect, lookup
from dtk.util import data, encode, publish
from helpers import ProjectCase, rid, ruling, source_row, write_jsonl
from test_catalog_dispatch import CatalogCase

SEC, BACKUP, STRANGER = "secretary", "backup", "someone-else"


class HandlingTest(CatalogCase):
    def setUp(self):
        super().setUp()
        self.root = init_root(self.base / "dispatch")
        self.notified = []
        self.h = Handling(self.root / "handling.sqlite3", SEC, [BACKUP],
                          notify=lambda *args: self.notified.append(args))

    def order(self, name, line="line-a"):
        job = self.root / "jobs" / name
        publish(job / "draft.json", data(dict(sequence=1, envelope=dict(id=name, task="M01", line=line,
                                                                       instruction="做事。"))))
        publish(job / "package.json", data(dict(self.package, id=name)))
        return Match(self.cfg, self.root, name, handling=self.h)

    def result_bytes(self, m):
        out = self.base / "matcher-out.json"
        if out.exists():
            out.unlink()
        FakeMatcher(must_min=2, maybe_min=1).run(obj(m.signal(1))["request"], out)
        return out.read_bytes()

    def test_claim_takeover_generation_and_late_result(self):
        m = self.order("h1")
        sig = m.start(1)
        self.assertEqual(self.notified, [("h1", 1, sig["request_sha256"])])
        m.start(1)  # 重放不重复登记、不重复通知
        self.assertEqual(len(self.notified), 1)
        key, digest = ("h1", 1), sig["request_sha256"]
        self.assertEqual([r["id"] for r in self.h.status()["unclaimed"]], ["h1"])
        with self.assertRaises(ValueError):
            m.claim(1)  # 办理登记模式下不走文件领取
        with self.assertRaises(ValueError):
            self.h.claim(key, BACKUP, digest)  # 只有首办人可首次领取
        with self.assertRaises(ValueError):
            self.h.claim(key, SEC, "0" * 64)  # 摘要不符
        first = self.h.claim(key, SEC, digest)
        self.assertEqual(first, {"generation": 1, "launch": True})
        with self.assertRaises(ValueError):
            self.h.claim(key, SEC, digest)  # 已有承办人
        with self.assertRaises(ValueError):
            self.h.takeover(key, BACKUP, digest, " ")  # 接管须写原因
        with self.assertRaises(ValueError):
            self.h.takeover(key, STRANGER, digest, "失联")  # 未登记的承办人
        second = self.h.takeover(key, BACKUP, digest, "首办人失联")
        self.assertEqual(second["generation"], 2)
        payload = self.result_bytes(m)
        late = self.h.submit(key, SEC, digest, 1, payload)  # 旧代次的结果不采用
        self.assertEqual(late, {"adopted": False})
        with self.assertRaises(ValueError):
            m.finish(1, accepted=None)  # 须凭已采用的本代结果
        self.assertEqual(self.h.submit(key, BACKUP, digest, 2, payload), {"adopted": True})
        self.assertEqual(self.h.submit(key, BACKUP, digest, 2, payload), {"adopted": True})  # 原样重交无害
        with self.assertRaises(ValueError):
            self.h.submit(key, BACKUP, digest, 2, b'{"must":[],"maybe":[]}')  # 已入库结果不能改
        with self.assertRaises(ValueError):
            self.h.takeover(key, BACKUP, digest, "再接管")  # 已办结
        kinds = [e["kind"] for e in self.h.events("h1")]
        self.assertEqual(kinds, ["领取", "撤销原领取", "接管", "迟到结果"])
        bundle = m.finish(1, accepted=self.h.result(key))
        self.assertTrue(bundle["eligible_for_send"])
        self.assertEqual(obj(bundle["file"])["dispatch_id"], "h1")

    def test_seal_before_send(self):
        m = self.order("h2")
        m.start(1)
        with self.assertRaises(ValueError) as ctx:
            m.seal()  # 尚无随单附件
        self.assertIn("匹配待办", str(ctx.exception))
        bundle = m.run_matcher(1, FakeMatcher(must_min=2, maybe_min=1))
        self.assertTrue(bundle["eligible_for_send"])
        draft_env = obj(m.job / "draft.json")["envelope"]
        with self.assertRaises(ValueError) as ctx:
            self.h.verify_dispatch(draft_env, [self.root])  # 未封单不得发送
        self.assertIn("尚无封单登记", str(ctx.exception))
        sealed = m.seal()
        env = obj(sealed["file"])["envelope"]
        self.assertEqual(self.h.verify_dispatch(env, [self.root])["attachment"], bundle["sha256"])
        self.assertEqual(m.seal(), sealed)  # 重封同一正文无害
        tampered = dict(env, instruction=env["instruction"] + "\n顺手再做一件事。")
        with self.assertRaises(ValueError) as ctx:
            self.h.verify_dispatch(tampered, [self.root])  # 封单后改正文
        self.assertIn("未经逐单登记", str(ctx.exception))
        with self.assertRaises(ValueError):
            self.h.verify_dispatch(env, [self.base / "elsewhere"])  # 附件不在登记目录
        # 封单登记不可改写：换一份附件摘要重登记会被拒绝。
        with self.assertRaises(ValueError):
            self.h.register_seal(env, obj(bundle["file"]), "f" * 64, sealed["instruction_sha256"])

    def test_stop_blocks_claim_and_notification_but_not_submit(self):
        m = self.order("h3", line="line-b")
        (self.root / "stops.json").write_text(json.dumps({"stopped": ["line-b"]}), encoding="utf8")
        with self.assertRaises(ValueError):
            m.start(1)  # 停工时不发新请求
        (self.root / "stops.json").write_text(json.dumps({"stopped": []}), encoding="utf8")
        sig = m.start(1)
        key, digest = ("h3", 1), sig["request_sha256"]
        gen = self.h.claim(key, SEC, digest)["generation"]
        (self.root / "stops.json").write_text(json.dumps({"stopped": ["*"]}), encoding="utf8")
        with self.assertRaises(ValueError):
            self.h.takeover(key, BACKUP, digest, "失联")  # 停工时不能接管
        payload = self.result_bytes(m)
        self.assertTrue(self.h.submit(key, SEC, digest, gen, payload)["adopted"])  # 在跑的结果仍可落库
        with self.assertRaises(ValueError):
            m.seal()  # 但停工期间不能封单

    def test_same_order_other_bytes_rejected(self):
        m = self.order("h4")
        sig = m.start(1)
        other = self.base / "other-request.txt"
        other.write_bytes(b"different\n")
        from dtk.util import sha
        with self.assertRaises(ValueError):
            self.h.register(dict(sig, request=str(other), request_sha256=sha(b"different\n")), "line-a")

    def test_read_back(self):
        m = self.order("h5")
        m.start(1)
        bundle = m.run_matcher(1, FakeMatcher(must_min=2, maybe_min=1))
        sealed = m.seal()
        out = self.base / "readback" / "h5.json"
        first = read_back(sealed["file"], [self.root], out)
        self.assertEqual(first["sha256"], bundle["sha256"])
        self.assertEqual(read_back(sealed["file"], [self.root], out), first)  # 重放无害
        out.write_bytes(b"{}\n")
        with self.assertRaises(ValueError):
            read_back(sealed["file"], [self.root], out)  # 回执路径已有不同内容
        env = obj(sealed["file"])["envelope"]
        with self.assertRaises(ValueError) as ctx:
            read_attachment(dict(env, id="h-other"), [self.root])
        self.assertIn("其他派工单", str(ctx.exception))
        Path(bundle["file"]).rename(Path(bundle["file"]).with_suffix(".moved"))
        with self.assertRaises(ValueError) as ctx:
            read_attachment(env, [self.root])
        self.assertIn("附件不可读", str(ctx.exception))

    def test_missing_judgment_returned(self):
        m = self.order("h6")
        m.start(1)
        m.run_matcher(1, FakeMatcher(must_min=2, maybe_min=1))
        sealed = m.seal()
        attachment = obj(obj(m.job / "bundle.json")["file"])
        must = [[r["anchor"], "用上了"] for r in attachment["required_reading"]]
        self.assertGreaterEqual(len(must), 2)
        report = self.base / "report.json"
        report.write_text(json.dumps(dict(id="rep-1", dispatch_id="h6", final=True,
                                          relevance=dict(must=must[1:], missing=[])), ensure_ascii=False),
                          encoding="utf8")
        with self.assertRaises(ValueError) as ctx:
            receive(self.base / "reviews.sqlite3", sealed["file"], report, [self.root])
        self.assertIn("缺判", str(ctx.exception))


class PreCutoverTest(ProjectCase):
    """关系声明强制之前已落盘的原件：凭登记摘要读回，不补声明；进目录与积压；登记冲突拒绝。"""

    def setUp(self):
        super().setUp()
        self.old = ruling(1, subject="更正样本", answer="旧件同意。")
        del self.old["receipt_relation"]  # 切换前的旧格式没有关系声明
        self.raw = encode(self.old)
        self.scope(sources=[], pending=[])

    def receive(self, r, raw=None):
        return intake.receive_record(self.cfg, self.handoff, r["id"], raw or encode(r), set(),
                                     "requests/" + r["id"] + ".json")

    def test_legacy_receipt_replays_without_declaration(self):
        self.assertEqual(self.receive(self.old, self.raw)["status"], "returned")
        write_jsonl(self.scope_dir / "pre-cutover-receipts.jsonl", [source_row(self.old)])
        fresh = ruling(1, subject="更正样本", answer="旧件同意。")
        del fresh["receipt_relation"]
        fresh["id"] = rid(9)
        self.assertEqual(self.receive(fresh)["status"], "returned")  # 未登记的仍须声明
        other = self.base / "handoff2"
        other.mkdir()
        got = intake.receive_record(self.cfg, other, self.old["id"], self.raw, set(),
                                    "requests/" + self.old["id"] + ".json")
        self.assertEqual(got["status"], "pending")
        cat = Catalog(self.cfg, self.base / "trial")
        self.assertIn(self.old["id"], cat.sources)
        with connect(self.cfg) as db:
            self.assertEqual(lookup(db, "menu", [], [])["pending"], 1)

    def test_conflicting_registration_rejected(self):
        row = source_row(self.old)
        write_jsonl(self.scope_dir / "sources.jsonl", [row])
        write_jsonl(self.scope_dir / "pre-cutover-receipts.jsonl", [row])
        with self.assertRaises(ValueError):
            intake.legacy_receipt_hashes(self.cfg)
        write_jsonl(self.scope_dir / "sources.jsonl", [])
        write_jsonl(self.scope_dir / "pre-cutover-receipts.jsonl", [dict(row, sha256="xyz")])
        with self.assertRaises(ValueError):
            intake.legacy_receipt_hashes(self.cfg)

    def test_reviewed_new_suppresses_hint(self):
        a, b = rid(1), rid(2)
        src = {a: dict(id=a, subject="样本", question="样本？", answer="同意。"),
               b: dict(id=b, subject="更正上一条", question="样本？", answer="同意。")}
        self.assertTrue(Relations(self.cfg, src, []).hints)
        src[b]["reviewed_new"] = True
        self.assertEqual(Relations(self.cfg, src, []).hints, {})
