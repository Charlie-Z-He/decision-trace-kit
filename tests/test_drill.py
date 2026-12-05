"""示例演练端到端：不依赖模型或网络，结果应符合预期且可复现。"""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import REPO

R1, R2, R3, R4, R5 = ("20310301T020000Z-desk-0a1b2c3d", "20310302T020000Z-desk-1b2c3d4e",
                      "20310303T020000Z-desk-2c3d4e5f", "20310304T020000Z-desk-3d4e5f60",
                      "20310306T020000Z-desk-4e5f6071")


RENEW = "rules/lending.md#rule-renew-online"
ROOM_ADVANCE, ROOM_CAPACITY = "rules/space.md#rule-room-advance", "rules/space.md#rule-room-capacity"


def load_drill():
    spec = importlib.util.spec_from_file_location("library_drill", REPO / "examples/library/drill.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DrillTest(unittest.TestCase):
    def run_once(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with redirect_stdout(io.StringIO()):
            return load_drill().run(Path(tmp.name) / "run")

    def test_end_to_end(self):
        result = self.run_once()
        self.assertIn("confirm-new", result["refused_unconfirmed_new"])
        self.assertEqual(result["ledger"]["ledger_rows"], 6)
        self.assertEqual(result["ledger"]["r1_uncovered"], ["逾期不罚款。"])
        self.assertTrue(result["ledger"]["enforce_blocked"])
        self.assertEqual(result["synced"], 3)
        w, h = result["dispatch"]
        # 局部改用与补充经登记沿革带出；正式条款按主次插进同一份必读：主要 → 未分级 → 次要，同级近期裁定在前。
        self.assertEqual(w["required"], [R1, R2, RENEW, R3])
        self.assertEqual(w["order_by"], [("近期裁定", "主要"), ("近期裁定", "未分级"), ("正式条款", "未分级"),
                                         ("近期裁定", "次要")])
        self.assertEqual(w["clause_matching"], "匹配完成")
        self.assertEqual(w["ungraded"], [RENEW])             # 进了必读的未分级条款交维护方补定主次
        # 完全取代：旧件 R4 退出、转向 R5；正式条款两条均为主要。
        self.assertEqual(h["required"], [R5, ROOM_ADVANCE, ROOM_CAPACITY])
        self.assertEqual([f["anchor"] for f in h["filtered"]], [R4])
        self.assertTrue(w["rejected"].startswith("must 缺判"))
        self.assertTrue(w["duplicate"]["duplicate"])
        self.assertEqual(result["reviews"], 2)
        self.assertEqual(result["scores"]["W01-001"]["union_found"], 2)
        hd = result["handling"]
        self.assertEqual(hd["generations"], [1, 2])          # 接管后代次加一
        self.assertFalse(hd["late_adopted"])                 # 旧代次结果不采用
        self.assertTrue(hd["adopted"])
        # 两路请求时，正式条款请求摘要先记进事件表（不改 match_requests 的一单一行）。
        self.assertEqual(hd["events"], ["正式条款请求", "领取", "撤销原领取", "接管", "迟到结果"])
        self.assertIn("尚无封单登记", hd["unsealed"])         # 封单后才可发送
        self.assertIn("未经逐单登记", hd["tampered"])
        self.assertTrue(hd["sealed_ok"] and hd["read_back"])
        cl = result["clauses"]
        self.assertEqual(cl["failed"]["retry_routes"], ["正式条款"])   # 只重跑失败的那一路，请求字节相同
        self.assertTrue(cl["failed"]["same_request"])
        self.assertEqual(cl["failed"]["clause_matching"], "正式条款匹配待办")
        self.assertTrue(cl["failed"]["eligible"] and cl["failed"]["flagged"] and cl["failed"]["sealed"])
        self.assertEqual(cl["failed"]["lookup_read"], "未读")
        self.assertEqual(cl["failed"]["origins"], ["近期裁定"])        # 查表结果不进必读
        self.assertIn("工作包须登记至少一个词表标签", cl["no_tags"])
        self.assertFalse(cl["no_tags_left_files"])
        self.assertTrue(result["stop_gate"])
        again = self.run_once()
        self.assertEqual(again["table_sha256"], result["table_sha256"])  # 统计表字节可复现

    def test_cli_scope_on_example(self):
        env = dict(os.environ, PYTHONUTF8="1")
        out = subprocess.check_output([sys.executable, "-B", "-m", "dtk", "--config", "examples/library/dtk.json",
                                       "scope", "--deliverable", "website", "--topic", "借期", "--json"],
                                      cwd=REPO, env=env)
        result = json.loads(out)
        self.assertIn("0a1b2c3d-01", result["all_ids"])

    def test_cli_managed_dispatch(self):
        """命令行办理登记：领取 → 接管 → 交本代结果 → 封单 → 发送前校验 → 读回。"""
        sys.path.insert(0, str(REPO))
        from dtk.matcher import FakeMatcher
        from dtk.util import data, publish
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        root = base / "root"
        env = dict(os.environ, PYTHONUTF8="1")

        def dtk(*args):
            out = subprocess.check_output([sys.executable, "-B", "-m", "dtk", "--config", "examples/library/dtk.json",
                                           "dispatch", *args, "--root", str(root)], cwd=REPO, env=env)
            return json.loads(out.decode("utf8").splitlines()[-1]) if args[0] != "init" else None

        dtk("init")
        job = root / "jobs" / "W01-009"
        publish(job / "draft.json", data(dict(sequence=1, envelope=dict(id="W01-009", task="W01", line="v",
                                                                       instruction="做事。"))))
        publish(job / "package.json", data(dict(id="W01-009", task="W01", deliverable="website", paths=[],
                                                topics=["借期"], goal="借期")))
        sig = dtk("start", "--order", "W01-009")
        self.assertEqual([r["id"] for r in dtk("status")["unclaimed"]], ["W01-009"])
        self.assertEqual(dtk("claim", "--order", "W01-009")["generation"], 1)
        self.assertEqual(dtk("takeover", "--order", "W01-009", "--actor", "desk-coordinator",
                             "--reason", "超时")["generation"], 2)
        FakeMatcher().run(sig["request"], base / "res.json")
        FakeMatcher(must_min=2, maybe_min=1).run(sig["clause_request"], base / "clauses.json")
        both = ["--result", str(base / "res.json"), "--clause-result", str(base / "clauses.json")]
        late = dtk("submit", "--order", "W01-009", "--actor", "desk-secretary", "--generation", "1", *both)
        self.assertFalse(late["adopted"])
        done = dtk("submit", "--order", "W01-009", "--actor", "desk-coordinator", "--generation", "2", *both)
        self.assertEqual(done["projection"]["matching"], "匹配完成")
        self.assertEqual(done["projection"]["clause_matching"], "匹配完成")
        dtk("seal", "--order", "W01-009")
        self.assertEqual(dtk("verify", "--order", "W01-009")["attachment"], done["projection"]["sha256"])
        back = dtk("read-back", "--dispatch", str(job / "dispatch.json"), "--evidence-root", str(root),
                   "--out", str(base / "rb.json"))
        self.assertEqual(back["sha256"], done["projection"]["sha256"])


if __name__ == "__main__":
    unittest.main()
