"""收件、待拆台账、片段覆盖、未决到期、拦截开关。对应原 obligation_intake_test / intake_test 的行为。"""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import argparse
import io
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from dtk import intake, ledger
from dtk.util import digest, encode
from helpers import REPO, ProjectCase, question, ruling, write_jsonl

AS_OF = datetime(2030, 1, 3, tzinfo=timezone.utc)


class LedgerTest(ProjectCase):
    def submit(self, r):
        return intake.submit_raw(self.cfg, encode(r))

    def report(self):
        return ledger.inspect(self.cfg, self.handoff, AS_OF)

    def obligations(self, rows):
        write_jsonl(self.defs / "obligations.jsonl", rows)

    def claims(self, rows):
        write_jsonl(self.defs / "fragment-claims.jsonl", rows)

    def test_reconcile_both_directions_and_rebuild(self):
        r = ruling(1, answer="保留入口；记录来源；复核接线。")
        self.submit(r)
        self.submit(r)  # 同号同原文重放无害
        rows = self.report()["ledger"]
        self.assertEqual([x["receipt"] for x in rows], [r["id"]])
        with intake.receipt_db(self.handoff, write=True) as db:
            db.execute("DELETE FROM obligation_intake")
        self.assertIn(("缺待拆行", r["id"]), [(i["reason"], i["receipt"]) for i in self.report()["issues"]])
        command = [sys.executable, "-B", "-m", "dtk", "--config", str(self.base / "dtk.json"), "ledger", "rebuild",
                   "--as-of", AS_OF.isoformat()]
        env = dict(os.environ, PYTHONUTF8="1")
        first = subprocess.check_output(command, cwd=REPO, env=env)
        self.assertEqual(first, subprocess.check_output(command, cwd=REPO, env=env))
        self.assertEqual(json.loads(first)["ledger"], rows)
        (self.handoff / "requests" / (r["id"] + ".json")).unlink()
        issue = self.report()["issues"][0]
        self.assertEqual((issue["reason"], issue["receipt"]), ("有台账无收件", r["id"]))

    def test_conflicting_bytes_rejected(self):
        r = ruling(1)
        self.submit(r)
        with self.assertRaises(ValueError):
            self.submit(dict(r, answer="另一份原文。"))

    def test_fragment_coverage(self):
        r = ruling(1, answer="保留入口；记录来源；复核接线。")
        self.submit(r)
        self.obligations([dict(id="o1", ruling=["r-00000001"], text="入口")])
        pieces = ledger.fragments(self.cfg, r)
        claims = []

        def add(n, kind, **extra):
            claims.append(dict(receipt=r["id"], fragment=pieces[n]["key"], kind=kind, source_sha256=digest(encode(r)), **extra))
            self.claims(claims)
        add(0, "obligation", ref="o1")
        rows = self.report()["issues"]
        self.assertEqual([i["fragment"]["text"] for i in rows], ["记录来源；", "复核接线。"])
        self.assertEqual(encode(rows), encode(self.report()["issues"]))  # 字节可复现
        add(1, "no-requirement", reason="夹具中的重复")
        write_jsonl(self.defs / "non-obligations.jsonl", [dict(ruling="r-00000001", category="historical", reason="夹具")])
        add(2, "exemption", ref="r-00000001")
        self.assertEqual(self.report()["issues"], [])
        claims[0]["source_sha256"] = "0" * 64
        self.claims(claims)
        self.assertEqual(len(self.report()["issues"]), 1)
        write_jsonl(self.defs / "fragment-breaks.jsonl", [dict(receipt=r["id"], source_sha256=digest(encode(r)), offsets=[2])])
        self.assertEqual(self.report()["coverage"][r["id"]]["total"], 4)
        self.assertEqual((self.handoff / "requests" / (r["id"] + ".json")).read_bytes(), encode(r))

    def test_interrupted_export_is_repaired_by_intake(self):
        r = ruling(1)
        with patch.object(intake, "put_request", side_effect=OSError("中断")), self.assertRaises(OSError):
            self.submit(r)
        self.assertEqual(self.report()["issues"][0]["reason"], "有台账无收件")
        with redirect_stdout(io.StringIO()):
            intake.receive_local_all(self.cfg, self.handoff, set(), out=lambda *a: None)
        self.assertEqual((self.handoff / "requests" / (r["id"] + ".json")).read_bytes(), encode(r))
        self.assertEqual(len(self.report()["ledger"]), 1)

    def test_minor_open_trigger_deadline_and_resolution(self):
        self.submit(ruling(1))
        self.submit(ruling(2, subject="【次要】材料"))
        q = question(3, trigger="sample-arrived")
        self.submit(q)
        self.submit(ruling(4, ruling_kind="open", review_at="2030-01-02T00:00:00Z"))

        def due():
            return [i["receipt"] for i in self.report()["issues"] if i["reason"] == "未决到期或触发"]
        self.assertEqual([x["category"] for x in self.report()["ledger"]], ["major", "minor", "open", "open"])
        self.assertEqual(due(), [ruling(4)["id"]])
        write_jsonl(self.defs / "question-events.jsonl", [dict(id="sample-arrived", at=AS_OF.isoformat(), evidence="夹具#到货")])
        self.assertEqual(due(), [q["id"], ruling(4)["id"]])
        self.submit(ruling(5, resolves=q["id"]))
        self.assertEqual(due(), [ruling(4)["id"]])

    def test_open_phrase_and_default_review(self):
        self.submit(ruling(1, answer="以后再说。"))
        row = self.report()["ledger"][0]
        self.assertEqual(row["category"], "open")
        self.assertEqual(row["review_at"], "2030-01-02T00:00:01+00:00")

    def test_domain_gate(self):
        self.submit(ruling(1, ruling_kind="open", review_at="2000-01-01T00:00:00Z"))
        self.assertIn("bakery", self.report()["preview"])
        (self.defs / "intake-policy.json").write_text('{"enforce_domains":["bakery"]}', encoding="utf8")
        candidate = ruling(2)
        with self.assertRaises(ValueError) as caught:
            self.submit(candidate)
        self.assertIn("原话片段未覆盖", str(caught.exception))
        self.assertIn("未决到期", str(caught.exception))
        self.assertFalse((self.handoff / "requests" / (candidate["id"] + ".json")).exists())
        self.submit(ruling(3, domains=["front"]))  # 未开启的领域不拦

    def test_unknown_enforce_domain_rejected(self):
        (self.defs / "intake-policy.json").write_text('{"enforce_domains":["nope"]}', encoding="utf8")
        with self.assertRaises(ValueError):
            self.report()

    def test_ownership_alerts_and_exemption_errors(self):
        self.submit(ruling(1))
        write_jsonl(self.defs / "non-obligations.jsonl", [dict(ruling="r-0000000x", category="superseded", reason="r")])
        report = ledger.gate_report(self.cfg, self.handoff, AS_OF)
        self.assertEqual(report["mode"], "report-only")
        self.assertIn("超24小时缺归属 r-00000001", report["alerts"])
        self.assertIn("被取代记录缺后继", report["alerts"])


class IntakeTest(ProjectCase):
    def args(self, **kw):
        base = {k: None for k in intake.FIELDS}
        base.update(request=None, **kw)
        return argparse.Namespace(**base)

    def test_generate_types_and_validation(self):
        raw = intake.submitted_bytes(self.args(type="fix", line="ops", domain=["front"], subject="旧入口", description="修正入口"),
                                     now=datetime(2030, 1, 1, tzinfo=timezone.utc))
        record = intake.validate(self.cfg, raw, set())
        self.assertTrue(record["id"].startswith("20300101T000000Z-ops-"))
        for bad in (dict(domains=["nope"]), dict(line="other"), dict(time="2030-01-01T00:00:00")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                intake.validate(self.cfg, encode(dict(record, **bad)), set())
        with self.assertRaises(ValueError):
            intake.submitted_bytes(self.args(type="ruling", line="ops", domain=["front"], subject="缺问答"))

    def test_receive_resolve_and_terminal_receipt(self):
        r = ruling(1)
        intake.submit_raw(self.cfg, encode(r))
        row = intake.receive_one(self.cfg, self.handoff, r["id"], set())
        self.assertEqual(row["status"], "pending")
        items = intake.queue_items(self.cfg, self.handoff, keys=set(), now=datetime(2030, 1, 1, 3, tzinfo=timezone.utc))
        self.assertTrue(items[0]["overdue"])  # 普通件 120 分钟期限
        intake.resolve(self.cfg, self.handoff, r["id"], "answered", "已答复")
        with self.assertRaises(ValueError):
            intake.resolve(self.cfg, self.handoff, r["id"], "answered", "改口")
        with self.assertRaises(ValueError):
            intake.resolve(self.cfg, self.handoff, r["id"], "published", "缺文档引用")

    def test_returned_file_preserved_and_visible(self):
        folder = self.handoff / "requests"
        folder.mkdir()
        bad = ruling(1, domains=["nope"])
        (folder / (bad["id"] + ".json")).write_bytes(encode(bad))
        self.assertEqual(intake.receive_local_all(self.cfg, self.handoff, set(), out=lambda *a: None), 1)
        items = intake.queue_items(self.cfg, self.handoff, keys=set())
        self.assertEqual(items[0]["status"], "returned")
        self.assertEqual((folder / (bad["id"] + ".json")).read_bytes(), encode(bad))

    def test_handoff_must_be_outside_worktree(self):
        work = self.base / "worktree"
        (work / ".git").mkdir(parents=True)
        with self.assertRaises(ValueError):
            intake.location(self.cfg, str(work / "inbox"))

    def test_witness_check(self):
        r = ruling(1)
        intake.submit_raw(self.cfg, encode(r))
        self.assertEqual(intake.witness_check(self.cfg, "yes", [r["id"]]), [(r["id"], "夹具")])
        with self.assertRaises(ValueError):
            intake.witness_check(self.cfg, "yes", [])
        with self.assertRaises(ValueError):
            intake.witness_check(self.cfg, "no", [r["id"]])
        with self.assertRaises(ValueError):
            intake.witness_check(self.cfg, "yes", [r["id"]], line="other")


if __name__ == "__main__":
    unittest.main()
