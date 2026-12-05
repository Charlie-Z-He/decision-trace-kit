"""匹配请求的办理登记：谁领取、谁接管、哪一代的结果被采用、哪张单已封单。

来源：checks/match_channel.py（原项目正式版）。通用化改动：
- 原脚本把这些表建在受控通道控制端的 SQLite 库里，复用控制端的策略校验、停工库、
  秘书信箱通知和“实名调用见证”（从承办会话自己的原生日志里核出带随机号的那条命令）。
  这些都与原项目本机部署绑定，未迁入，换成三处接缝：
    gate     停工接缝，接口 check(line)，与 dispatch.Match 相同；
    notify   新请求待领取时的通知回调 notify(order, attempt, digest)，默认不通知；
    witness  实名见证回调 witness(actor, action, key)，默认不核（见 docs/zh-CN/integration-guide.md）。
- 草稿与工作包的逐单授权（原 check_draft）、最终发送都归项目自己的派工通道；
  这里只提供发送前校验 verify_dispatch()。
- claim/takeover 返回的代次取库里的当前值加一（原脚本用调用方传入的代次加一；
  调用方传错时两者不同，见 docs/zh-CN/known-limitations.md）。

状态规则（与来源相同）：
- 同一 (单号, 尝试号) 只能绑定一份请求字节；
- 只有登记的首办人（secretary）能首次领取；登记的后备人（fallbacks）可以写明原因接管，
  每次领取或接管代次加一，原领取记“撤销”；
- 交结果须是当前承办人且代次相符，否则记“迟到结果”、不采用；已采用的结果只能原样重交；
- 领取与接管受停工约束，交结果不受（停工期间已在跑的结果仍可落库，但不会被封单发送）；
- 封单登记 (单号 → 最终正文摘要, 附件摘要)，同单不能改；发送前须逐项核对。
- 一单两请求时（正式条款一路），正式条款请求的摘要记进 match_events（kind 为“正式条款请求”），
  match_requests 仍是一单一行；交结果时两路一次交回，统一封装为 match-submit-v2。
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

from .util import sha

CLAUSE_EVENT = "正式条款请求"


def require(value, message):
    if not value:
        raise ValueError(message)


class Handling:
    def __init__(self, db, secretary, fallbacks=(), gate=None, notify=None, witness=None):
        require(secretary, "须登记首办人")
        fallbacks = set(fallbacks)
        require(secretary not in fallbacks, "首办人不能同时登记为后备人")
        self.db = Path(db)
        self.secretary = secretary
        self.fallbacks = fallbacks
        self.gate = gate
        self.notify = notify
        self.witness = witness

    @classmethod
    def from_config(cls, cfg, root, gate=None, **hooks):
        h = cfg["handling"]
        return cls(Path(root) / h["db"], h["secretary"], h["fallbacks"], gate=gate, **hooks)

    # ---- 库 ----
    def connect(self):
        c = sqlite3.connect(self.db, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS match_requests(
            id TEXT NOT NULL, attempt INTEGER NOT NULL, line TEXT NOT NULL, digest TEXT NOT NULL,
            written REAL NOT NULL, notified INTEGER DEFAULT 0, claimed REAL,
            owner TEXT, generation INTEGER NOT NULL DEFAULT 0, result BLOB, finished REAL,
            PRIMARY KEY(id,attempt))""")
        c.execute("""CREATE TABLE IF NOT EXISTS match_events(
            seq INTEGER PRIMARY KEY,id TEXT,attempt INTEGER,at REAL,kind TEXT,actor TEXT,
            generation INTEGER,detail TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS match_seals(
            id TEXT PRIMARY KEY,instruction TEXT NOT NULL,attachment TEXT NOT NULL)""")
        return c

    def _tx(self, fn):
        with closing(self.connect()) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                result = fn(c)
            except BaseException:
                c.execute("ROLLBACK")
                raise
            c.execute("COMMIT")
            return result

    @staticmethod
    def _log(c, r, kind, actor, detail):
        c.execute("INSERT INTO match_events VALUES(NULL,?,?,?,?,?,?,?)",
                  (r["id"], r["attempt"], time.time(), kind, actor, r["generation"], detail))

    def _stopped(self, line):
        if self.gate is None:
            return False
        try:
            self.gate.check(line)
        except ValueError:
            return True
        return False

    # ---- 登记与通知 ----
    def register(self, signal, line):
        """dispatch.Match.start 发出待领取信号后调用。同号请求只能绑定一份请求字节。"""
        path = Path(signal["request"])
        digest = sha(path.read_bytes())
        require(signal["request_sha256"] == digest, "请求摘要不符")
        key = (signal["order"], signal["attempt"])

        def run(c):
            c.execute("INSERT OR IGNORE INTO match_requests(id,attempt,line,digest,written) VALUES(?,?,?,?,?)",
                      (*key, line, digest, path.stat().st_mtime))
            prior = c.execute("SELECT line,digest FROM match_requests WHERE id=? AND attempt=?", key).fetchone()
            require(tuple(prior) == (line, digest), "同号请求已绑定其他内容")
            if "clause_request" in signal:
                # 一单两请求：正式条款请求的摘要记进既有事件表，不改 match_requests 的“一单一行”。
                clause = sha(Path(signal["clause_request"]).read_bytes())
                require(signal["clause_request_sha256"] == clause, "正式条款请求摘要不符")
                bound = self._clause_digest(c, key)
                if bound is None:
                    row = c.execute("SELECT * FROM match_requests WHERE id=? AND attempt=?", key).fetchone()
                    self._log(c, row, CLAUSE_EVENT, "", clause)
                require(bound in (None, clause), "同号正式条款请求已绑定其他内容")
        self._tx(run)
        self.observe()

    @staticmethod
    def _clause_digest(c, key):
        row = c.execute("SELECT detail FROM match_events WHERE id=? AND attempt=? AND kind=? ORDER BY seq LIMIT 1",
                        (*key, CLAUSE_EVENT)).fetchone()
        return row["detail"] if row else None

    def clause_digest(self, key):
        """登记时绑定的正式条款请求摘要；没有两路请求时为 None。"""
        with closing(self.connect()) as c:
            return self._clause_digest(c, tuple(key))

    def observe(self):
        """给尚未通知、未被领取、所在线未停工的请求发一次通知。停工中的请求保留，复工后再通知。"""
        def run(c):
            sent = []
            for r in c.execute("SELECT * FROM match_requests WHERE notified=0 AND owner IS NULL").fetchall():
                if self._stopped(r["line"]):
                    continue
                if self.notify:
                    self.notify(r["id"], r["attempt"], r["digest"])
                c.execute("UPDATE match_requests SET notified=1 WHERE id=? AND attempt=?", (r["id"], r["attempt"]))
                sent.append((r["id"], r["attempt"]))
            return sent
        return self._tx(run)

    def status(self, order=None):
        cols = "id,attempt,line,digest,written,claimed,owner,generation,finished"
        with closing(self.connect()) as c:
            if order:
                return {"requests": [dict(r) for r in c.execute(
                    f"SELECT {cols} FROM match_requests WHERE id=? ORDER BY attempt", (order,))]}
            return {"unclaimed": [dict(r) for r in c.execute(
                f"SELECT {cols} FROM match_requests WHERE owner IS NULL ORDER BY written,id,attempt")]}

    def events(self, order):
        with closing(self.connect()) as c:
            return [dict(r) for r in c.execute("SELECT * FROM match_events WHERE id=? ORDER BY seq", (order,))]

    # ---- 办理 ----
    def update(self, action, key, actor, digest, generation=0, reason="", payload=b""):
        """action ∈ claim / takeover / submit。key=(单号, 尝试号)，digest 为原请求摘要。"""
        key = tuple(key)
        if self.witness:
            self.witness(actor, action, key)

        def run(c):
            row = c.execute("SELECT * FROM match_requests WHERE id=? AND attempt=?", key).fetchone()
            require(row and row["digest"] == digest, "原请求或摘要不符")
            require(actor in {self.secretary, *self.fallbacks}, "未授权的承办人")
            if action == "submit":
                if actor != row["owner"] or generation != row["generation"]:
                    self._log(c, row, "迟到结果", actor, sha(payload))
                    return {"adopted": False}
                if row["finished"] is not None:
                    require(row["result"] == payload, "已入库结果不同")
                else:
                    c.execute("UPDATE match_requests SET result=?,finished=? WHERE id=? AND attempt=?",
                              (payload, time.time(), *key))
                return {"adopted": True}
            require(not self._stopped(row["line"]), "本线或全局停工")
            require(row["finished"] is None, "该请求已经办结")
            if action == "claim":
                require(actor == self.secretary and row["owner"] is None, "仅首办人可首次领取")
            elif action == "takeover":
                require(actor in self.fallbacks and reason.strip(), "接管须由登记的后备人说明原因")
                self._log(c, row, "撤销原领取", actor, json.dumps([row["owner"], reason, digest], ensure_ascii=False))
            else:
                raise ValueError("未知办理动作")
            new = row["generation"] + 1
            c.execute("UPDATE match_requests SET owner=?,claimed=?,generation=? WHERE id=? AND attempt=?",
                      (actor, time.time(), new, *key))
            self._log(c, row, "接管" if action == "takeover" else "领取", actor, str(new))
            return {"generation": new, "launch": True}
        return self._tx(run)

    def claim(self, key, actor, digest):
        return self.update("claim", key, actor, digest)

    def takeover(self, key, actor, digest, reason):
        return self.update("takeover", key, actor, digest, reason=reason)

    def submit(self, key, actor, digest, generation, payload=None, clause_payload=None):
        """交本代结果。提交了几路只由实际传入的参数决定：payload 是近期裁定一路、clause_payload 是
        正式条款一路，各存原字节，统一封装后入库；正式条款一路解析不了也收下，由 finish 判拒收并重跑。"""
        from .clause_route import pack
        for part in (payload, clause_payload):
            require(part is None or isinstance(part, bytes), "结果须为原始字节")
        if payload is not None:
            require(isinstance(json.loads(payload), dict), "结果须为 JSON 对象")
        return self.update("submit", key, actor, digest, generation, payload=pack(payload, clause_payload))

    def result(self, key):
        with closing(self.connect()) as c:
            row = c.execute("SELECT result FROM match_requests WHERE id=? AND attempt=?", tuple(key)).fetchone()
        require(row and row["result"] is not None, "匹配待办，尚无本代结果")
        return bytes(row["result"])

    # ---- 封单与发送前校验 ----
    def register_seal(self, env, attachment, attachment_sha256, instruction_sha256):
        key = (env["id"], attachment["attempt"])

        def run(c):
            row = c.execute("SELECT finished FROM match_requests WHERE id=? AND attempt=?", key).fetchone()
            require(row and row["finished"] and attachment.get("dispatch_id") == env["id"], "没有该单的已入库匹配")
            c.execute("INSERT OR IGNORE INTO match_seals VALUES(?,?,?)",
                      (env["id"], instruction_sha256, attachment_sha256))
            stored = c.execute("SELECT instruction,attachment FROM match_seals WHERE id=?", (env["id"],)).fetchone()
            require(tuple(stored) == (instruction_sha256, attachment_sha256), "已封单正文发生变化")
        self._tx(run)

    def verify_dispatch(self, env, evidence_roots):
        """项目的发送器在真正发送前调用：最终正文须与封单登记一致，附件须可读、属于本单、匹配完成。"""
        from .review import read_attachment
        with closing(self.connect()) as c:
            row = c.execute("SELECT instruction,attachment FROM match_seals WHERE id=?", (env["id"],)).fetchone()
        require(row, "尚无封单登记")
        require(row["instruction"] == sha(env["instruction"].encode()), "最终正文未经逐单登记")
        bundle, digest = read_attachment(env, evidence_roots)
        require(bundle.get("dispatch_id") == env["id"] and bundle.get("matching") == "匹配完成",
                "附件未绑定本单或匹配待办")
        require(row["attachment"] == digest, "封单附件摘要不符")
        return {"order": env["id"], "attachment": digest}
