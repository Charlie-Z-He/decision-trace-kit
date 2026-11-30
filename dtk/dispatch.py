"""一单一目录的派工前匹配流程：start → claim → (匹配器写结果) → finish/tick → seal。

来源：checks/dispatch_match.py（原项目防漏体系，已对照其正式版同步）。通用化改动：
- 原脚本绑定受控通道控制端 channel_control.py（策略、停工库、发送器），未迁入。
  这里换成可替换的停工接缝 Gate：默认 FileStopGate 读派工根目录下的 stops.json；
  项目可传入自己的实现（例如查询自家控制端），接口只有 check(line)。
- seal 只生成带附件引用的 dispatch.json；真正发送、授权核对仍归项目自己的派工通道。
- run_matcher 是新增的便捷入口：领取 → 调匹配器 → finish，供演练和简单部署使用。

原项目正式版起的“办理登记”模式（传入 handling=dtk.handling.Handling）：
- start 发出信号后在办理库登记请求；领取改走办理库（实名首办人、后备人接管、代次），
  不再用 claim-<N>.json 文件；
- finish 须给出办理库里已采用的本代结果字节（accepted），先落到结果路径再投影；
- 附件带 dispatch_id；seal 在办理库登记封单（单号 → 正文摘要、附件摘要），同单不可改；
- 发送器发送前调用 Handling.verify_dispatch() 核对。
两种模式下 seal 都要求已有随单附件（bundle.json），否则报“匹配待办”。

目录结构（ROOT 为派工根，须含 .dtk-dispatch 标记）：
  jobs/<单号>/draft.json      派发方定稿（含 envelope.id/task/line/instruction）
  jobs/<单号>/package.json    工作包（id、task、deliverable、paths、topics、goal…）
  signals/<单号>-<N>.json     待领取信号
  jobs/<单号>/run-<N>/        第 N 次尝试的匹配目录（请求、结果、附件）
  jobs/<单号>/attempt-<N>.json 第 N 次办理结论（晚到件不能改写）
  jobs/<单号>/attachments/<sha256>.json  最终随单附件；bundle.json 为回执
  jobs/<单号>/dispatch.json   最终派工单（instruction 末尾附附件路径、摘要与首屏）
"""
import json
import re
import time
from pathlib import Path

from .catalog import Catalog, InvalidResult, combine, present, process, trial_dir
from .util import data, publish, sha

MARK = "\n[收尾相关性 v1]\n"
ROOT_MARKER = ".dtk-dispatch"


def obj(path):
    return json.loads(Path(path).read_bytes())


class Stopped(ValueError):
    pass


class FileStopGate:
    """停工接缝的默认实现：stops.json 形如 {"stopped": ["*"]} 或 {"stopped": ["某线"]}。"""

    def __init__(self, root):
        self.path = Path(root) / "stops.json"

    def check(self, line):
        stopped = obj(self.path).get("stopped", []) if self.path.exists() else []
        if "*" in stopped or line in stopped:
            raise Stopped("本线或全局停工")


def init_root(root):
    root = Path(root)
    if root.exists() and any(root.iterdir()):
        raise ValueError("派工根须为新目录")
    publish(root / ROOT_MARKER, b"dtk-dispatch-v1\n")
    return root


class Match:
    def __init__(self, cfg, root, order_id, gate=None, handling=None):
        self.cfg = cfg
        self.root = Path(root).resolve()
        if not (self.root / ROOT_MARKER).is_file():
            raise ValueError("需要已登记的派工根目录（先运行 dispatch init）")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", order_id):
            raise ValueError("派工单号不合法")
        self.gate = gate or FileStopGate(self.root)
        self.handling = handling
        if handling is not None and handling.gate is None:
            handling.gate = self.gate
        self.job = self.root / "jobs" / order_id
        self.draft = obj(self.job / "draft.json")
        self.pack = obj(self.job / "package.json")
        env = self.draft["envelope"]
        if env["id"] != order_id or env["task"] != self.pack["task"]:
            raise ValueError("工作包与草稿身份不符")
        self.line = env["line"]
        publish(self.job / "binding.json", data(dict(draft=sha(data(self.draft)), package=sha(data(self.pack)))))

    def signal(self, n):
        return self.root / "signals" / f"{self.job.name}-{n}.json"

    def catalog(self, home):
        return Catalog(self.cfg, home)

    def start(self, n=1):
        if n not in (1, 2):
            raise ValueError("尝试号只允许 1、2")
        if n == 2 and obj(self.job / "attempt-1.json")["status"] != "未完成":
            raise ValueError("首轮未授权重跑")
        self.gate.check(self.line)
        signal = self.signal(n)
        if signal.exists():
            item = obj(signal)
            if self.handling:
                self.handling.register(item, self.line)
            return item
        home = trial_dir(self.job / f"run-{n}", True)
        cat = self.catalog(home)
        cat.export()
        work = process(cat, self.pack)
        path = Path(work["request"])
        item = dict(order=self.job.name, attempt=n, trial=str(home), request=str(path),
                    result=work["result"], request_sha256=sha(path.read_bytes()), model=cat.model)
        if n == 2 and item["request_sha256"] != obj(self.signal(1))["request_sha256"]:
            raise ValueError("重跑请求字节不符")
        publish(signal, data(item))
        if self.handling:
            self.handling.register(item, self.line)
        return item

    def claim(self, n):
        if self.handling:
            raise ValueError("办理登记模式下请经 Handling.claim 领取")
        self.gate.check(self.line)
        signal = obj(self.signal(n))
        if sha(Path(signal["request"]).read_bytes()) != signal["request_sha256"]:
            raise ValueError("匹配请求发生变化")
        claim = self.job / f"claim-{n}.json"
        if claim.exists() or (self.job / f"attempt-{n}.json").exists():
            return {"launch": False, "reason": "已领取或已终结"}
        publish(claim, data(signal))
        return {"launch": True, **signal}

    def tick(self, n, timeout=None):
        """供目录事件与失联补查共用：有结果就结束；到期就按超时结束；否则继续等。"""
        timeout = timeout or self.cfg["matching"]["timeout_seconds"]
        if timeout <= 0:
            raise ValueError("超时须大于零")
        if (self.job / "bundle.json").exists():
            return obj(self.job / "bundle.json")
        sig = self.signal(n)
        item = obj(sig)
        claim = self.job / f"claim-{n}.json"
        start = claim if claim.exists() else sig
        expired = time.time() - start.stat().st_mtime >= timeout
        if Path(item["result"]).exists() and claim.exists():
            return self.finish(n)
        if expired:
            return self.finish(n, expired=True)
        return {"status": "等待结果" if claim.exists() else "等待领取", "attempt": n}

    def finish(self, n, expired=False, accepted=None):
        """由宿主确认匹配进程已结束或期限已到后调用。轮询目录时不自行宣布失败。

        办理登记模式下 accepted 为办理库已采用的本代结果字节，崩溃后可凭它只重放投影。
        """
        if self.handling:
            if accepted is None:
                raise ValueError("须有当代结果回执")
            publish(Path(obj(self.signal(n))["result"]), accepted)
        elif not expired and not (self.job / f"claim-{n}.json").exists():
            raise ValueError("尝试未经领取")
        cat = self.catalog(Path(obj(self.signal(n))["trial"]))
        path = self.job / f"attempt-{n}.json"
        if not path.exists():
            try:
                state = process(cat, self.pack)
            except InvalidResult as err:
                state = {"status": "拒收", "reason": str(err), "invalid": getattr(err, "invalid", [])}
            if expired:
                state["timeout"] = True
            publish(path, data(state))
        state = obj(path)
        if state["status"] == "未完成" and n == 1:
            return self.start(2)
        complete = "attachment" in state
        if complete:
            original = Path(state["attachment"])
            if sha(original.read_bytes()) != state["attachment_sha256"]:
                raise ValueError("结果附件摘要不符")
            attachment = obj(original)
        else:
            from .scope import connect
            with connect(self.cfg) as db:
                attachment = combine(cat, db, self.pack, [])
            present(cat, attachment, dict(must=[], maybe=[], omitted={"must": [], "maybe": []},
                                          invalid=state.get("invalid", []), truncated=False,
                                          submitted_counts={"must": 0, "maybe": 0}))
            attachment["first_screen"] = "匹配待办：秘书一路未完成；此附件仅含脚本命中。\n" + attachment["first_screen"]
        attachment.update(draft_sha256=sha(data(self.draft)), package=self.pack,
                          matching="匹配完成" if complete else "匹配待办", attempt=n,
                          attempt_receipt=sha(path.read_bytes()))
        domain = self.pack.get("domain") or self.cfg.deliverables[self.pack["deliverable"]][0]
        attachment["matching_metadata"] = dict(domain=domain, prompt=cat.prompt_version,
                                               prompt_sha256=sha(cat.prompt.read_bytes()), catalog=cat.version,
                                               model=cat.model)
        attachment["relevance_template"] = dict(must=[[r["anchor"], None] for r in attachment["required_reading"]],
                                                missing=[])
        if self.handling:
            attachment["dispatch_id"] = self.job.name
        raw = data(attachment)
        digest = sha(raw)
        file = self.job / "attachments" / (digest + ".json")
        publish(file, raw)
        receipt = dict(order=self.job.name, matching=attachment["matching"], file=str(file), sha256=digest,
                       invalid=attachment["selection"]["invalid"], eligible_for_send=complete)
        publish(self.job / "bundle.json", data(receipt))
        return receipt

    def seal(self):
        """把附件路径、摘要和首屏附在原 instruction 末尾，生成最终派工单。匹配待办不放行。"""
        self.gate.check(self.line)
        if not (self.job / "bundle.json").is_file():
            raise ValueError("匹配待办，尚无随单附件")
        ref = obj(self.job / "bundle.json")
        file = Path(ref["file"])
        if not ref["eligible_for_send"] or sha(file.read_bytes()) != ref["sha256"]:
            raise ValueError("匹配待办或附件摘要不符，不能送交派工入口")
        attachment = obj(file)
        if attachment["draft_sha256"] != sha(data(self.draft)) or attachment["matching"] != "匹配完成":
            raise ValueError("附件与派工草稿不符")
        env = self.draft["envelope"].copy()
        env["instruction"] += MARK + "本单必读附件 " + str(file) + "\nSHA-256 " + ref["sha256"] + "\n" + attachment["first_screen"]
        env["instruction"] += ("\n最终回报填写 relevance，按附件 relevance_template 为全部必读原件逐一填"
                               "“用上了”“相关但没改变做法”或“不相关”。missing 填漏件号，可空；参考件用上时可填 maybe_used。")
        order = self.draft | {"envelope": env}
        publish(self.job / "dispatch.json", data(order))
        digest = sha(env["instruction"].encode())
        if self.handling:
            self.handling.register_seal(env, attachment, ref["sha256"], digest)
        return dict(file=str(self.job / "dispatch.json"), instruction_sha256=digest)

    def run_matcher(self, n, matcher, actor=None):
        """便捷入口：领取 → 调匹配器写结果 → finish。领取失败（已领取/已终结）则不重复启动。

        办理登记模式下由 actor（首办人）领取、交本代结果、凭采用的结果 finish。
        """
        if self.handling:
            return self._run_managed(n, matcher, actor or self.handling.secretary)
        claimed = self.claim(n)
        if not claimed["launch"]:
            return claimed
        try:
            matcher.run(claimed["request"], claimed["result"])
        except Exception as exc:  # noqa: BLE001 —— 匹配器崩溃按未完成处理，由流程补跑
            publish(self.job / f"matcher-error-{n}.json", data({"error": repr(exc)}))
        return self.finish(n)

    def _run_managed(self, n, matcher, actor):
        import tempfile
        signal = obj(self.signal(n))
        key, digest = (self.job.name, n), signal["request_sha256"]
        receipt = self.handling.claim(key, actor, digest)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result.json"
            try:
                matcher.run(signal["request"], str(out))
                payload = out.read_bytes()
            except Exception as exc:  # noqa: BLE001 —— 匹配器崩溃：不交结果，由宿主到期后按未完成处理
                publish(self.job / f"matcher-error-{n}.json", data({"error": repr(exc)}))
                return {"status": "匹配器失败", "attempt": n}
        adopted = self.handling.submit(key, actor, digest, receipt["generation"], payload)
        if not adopted["adopted"]:
            return adopted
        return self.finish(n, accepted=payload)
