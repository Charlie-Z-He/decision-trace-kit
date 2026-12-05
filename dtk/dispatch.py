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
- finish 须给出办理库里已采用的本代结果（accepted）；原字节另存到 adopted-<N>/ 并只从那里读，
  匹配器写过的结果路径既不读也不回写；
- 附件带 dispatch_id；seal 在办理库登记封单（单号 → 正文摘要、附件摘要），同单不可改；
- 发送器发送前调用 Handling.verify_dispatch() 核对。
两种模式下 seal 都要求已有随单附件（bundle.json），否则报“匹配待办”。

正式条款一路（配置 clauses.dir 时启用，见 dtk/clause_route.py）：一单两请求、一次领取。
- start 先查工作包标签，没有可用标签就拒绝起单；同时生成近期裁定一路与正式条款一路的请求，
  信号里带两份路径与摘要、本次要跑的路 routes；
- 任一路缺结果或失败按现有规则重跑一次（请求字节相同，只跑失败的那一路，另一路沿用首轮结果）；
  正式条款一路仍失败则照发，首屏写“正式条款匹配待办”；近期裁定一路失败仍是匹配待办、不发；
- 必读按“主要 → 未分级 → 次要”排，同级近期裁定在前；seal 列出进了必读的未分级条款。

目录结构（ROOT 为派工根，须含 .dtk-dispatch 标记）：
  jobs/<单号>/draft.json      派发方定稿（含 envelope.id/task/line/instruction）
  jobs/<单号>/package.json    工作包（id、task、deliverable、paths、topics、tags?、goal…）
  signals/<单号>-<N>.json     待领取信号
  jobs/<单号>/run-<N>/        第 N 次尝试的匹配目录（请求、结果、附件；正式条款一路在 clauses/ 下）
  jobs/<单号>/attempt-<N>.json 第 N 次近期裁定一路办理结论（晚到件不能改写）
  jobs/<单号>/clauses-<N>.json 第 N 次正式条款一路办理结论
  jobs/<单号>/adopted-<N>/    办理登记模式下已采用结果的原字节
  jobs/<单号>/attachments/<sha256>.json  最终随单附件；bundle.json 为回执
  jobs/<单号>/dispatch.json   最终派工单（instruction 末尾附附件路径、摘要与首屏）
  jobs/<单号>/ungraded-clauses.json  进了必读的未分级条款（有才写）
"""
import json
import re
import tempfile
import time
from pathlib import Path

from .catalog import Catalog, InvalidResult, combine, present, process, trial_dir
from .util import data, publish, sha

MARK = "\n[收尾相关性 v1]\n"
RECEIPTS, CLAUSES = "近期裁定", "正式条款"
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
        from .clauses import enabled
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
        self.clauses = enabled(cfg)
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

    def routes(self, n):
        """本次尝试要跑的路：首轮都跑；重跑只跑首轮未完成的近期裁定一路和/或未收下的正式条款一路。"""
        if n == 1:
            return [RECEIPTS, CLAUSES] if self.clauses else [RECEIPTS]
        first = obj(self.job / "attempt-1.json")["status"]
        need = [RECEIPTS] if first == "未完成" else []
        clause_file = self.job / "clauses-1.json"
        if self.clauses and first != "拒收" and clause_file.exists() and obj(clause_file)["status"] != "收下":
            need.append(CLAUSES)
        return need

    def start(self, n=1):
        if n not in (1, 2):
            raise ValueError("尝试号只允许 1、2")
        if n == 2 and not self.routes(2):
            raise ValueError("首轮未授权重跑")
        self.gate.check(self.line)
        signal = self.signal(n)
        if signal.exists():
            item = obj(signal)
            if self.handling:
                self.handling.register(item, self.line)
            return item
        snap = None
        if self.clauses:
            from .clause_route import check_tags
            # 先查正式条款一路的标签：没有可用标签就拒绝起单，不留下半份请求。
            snap = check_tags(self.cfg, self.pack)
        home = trial_dir(self.job / f"run-{n}", True)
        cat = self.catalog(home)
        cat.export()
        work = process(cat, self.pack)
        path = Path(work["request"])
        item = dict(order=self.job.name, attempt=n, trial=str(home), request=str(path),
                    result=work["result"], request_sha256=sha(path.read_bytes()), model=cat.model,
                    routes=self.routes(n))
        keys = ["request_sha256"]
        if self.clauses:
            from .clause_route import prepare
            item.update(prepare(self.cfg, self.pack, home, cat.sources, snap))
            keys.append("clause_request_sha256")
        if n == 2 and any(item[k] != obj(self.signal(1))[k] for k in keys):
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
        if "clause_request" in signal and sha(Path(signal["clause_request"]).read_bytes()) != signal["clause_request_sha256"]:
            raise ValueError("正式条款请求发生变化")
        claim = self.job / f"claim-{n}.json"
        if claim.exists() or (self.job / f"attempt-{n}.json").exists():
            return {"launch": False, "reason": "已领取或已终结"}
        publish(claim, data(signal))
        return {"launch": True, **signal}

    @staticmethod
    def result_paths(signal):
        out = {RECEIPTS: Path(signal["result"])}
        if "clause_result" in signal:
            out[CLAUSES] = Path(signal["clause_result"])
        return out

    def tick(self, n, timeout=None):
        """供目录事件与失联补查共用：本次各路结果都到了就结束；到期就按超时结束；否则继续等。"""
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
        paths = self.result_paths(item)
        if claim.exists() and all(paths[r].exists() for r in item.get("routes", [RECEIPTS])):
            return self.finish(n)
        if expired:
            return self.finish(n, expired=True)
        return {"status": "等待结果" if claim.exists() else "等待领取", "attempt": n}

    def finish(self, n, expired=False, accepted=None):
        """由宿主确认匹配进程已结束或期限已到后调用。轮询目录时不自行宣布失败。

        办理登记模式下 accepted 为办理库已采用的本代结果（两路封装，见 clause_route.pack）；
        崩溃后可凭它只重放投影。
        """
        from . import clause_route as cr
        signal = obj(self.signal(n))
        routes = signal.get("routes", [RECEIPTS])
        trial = Path(signal["trial"])
        if self.handling:
            if accepted is None:
                raise ValueError("须有当代结果回执")
            if self.clauses and self.handling.clause_digest((self.job.name, n)) != signal.get("clause_request_sha256"):
                raise ValueError("正式条款请求未经登记或摘要不符")
            results = self.job / f"adopted-{n}"
            receipt_part, clause_part = cr.split(accepted)
            if receipt_part is not None and RECEIPTS in routes:
                publish(results / Path(signal["result"]).relative_to(trial), receipt_part)
            if clause_part is not None and CLAUSES in routes:
                publish(results / cr.RESULT, clause_part)
        else:
            if not expired and not (self.job / f"claim-{n}.json").exists():
                raise ValueError("尝试未经领取")
            results = trial
        cat = self.catalog(trial)
        path = self.job / f"attempt-{n}.json"
        if not path.exists():
            if RECEIPTS not in routes:
                state = obj(self.job / "attempt-1.json") | {"reused_attempt": 1}
            else:
                try:
                    state = process(cat, self.pack, result_root=results)
                except InvalidResult as err:
                    state = {"status": "拒收", "reason": str(err), "invalid": getattr(err, "invalid", [])}
                if expired:
                    state["timeout"] = True
            publish(path, data(state))
        state = obj(path)
        clause_state = clause_path = manifest = None
        if self.clauses:
            manifest = cr.load_manifest(signal, self.cfg["clauses"]["label"])
            clause_path = self.job / f"clauses-{n}.json"
            if not clause_path.exists():
                if CLAUSES not in routes:
                    clause_state = obj(self.job / "clauses-1.json") | {"reused_attempt": 1}
                else:
                    raw = results / cr.RESULT
                    clause_state = cr.validate(raw.read_bytes() if raw.exists() else None, manifest)
                    if expired:
                        clause_state["timeout"] = True
                publish(clause_path, data(clause_state))
            clause_state = obj(clause_path)
        if n == 1 and self.routes(2):
            return self.start(2)
        complete = "attachment" in state
        prefix = []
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
            prefix = ["匹配待办：秘书一路未完成；此附件仅含脚本命中。"]
            if not self.clauses:
                attachment["first_screen"] = prefix[0] + "\n" + attachment["first_screen"]
        if self.clauses:
            cr.merge(self.cfg, attachment, clause_state, manifest, cat.sources, n, prefix)
            attachment.update(clause_matching="匹配完成" if clause_state["status"] == "收下" else "正式条款匹配待办",
                              clause_attempt_receipt=sha(clause_path.read_bytes()))
        attachment.update(draft_sha256=sha(data(self.draft)), package=self.pack,
                          matching="匹配完成" if complete else "匹配待办", attempt=n,
                          attempt_receipt=sha(path.read_bytes()))
        domain = self.pack.get("domain") or self.cfg.deliverables[self.pack["deliverable"]][0]
        attachment["matching_metadata"] = dict(domain=domain, prompt=cat.prompt_version,
                                               prompt_sha256=sha(cat.prompt.read_bytes()), catalog=cat.version,
                                               model=cat.model)
        if self.clauses:
            attachment["matching_metadata"].update(clause_prompt=manifest["instruction"],
                                                   clause_prompt_sha256=manifest["instruction_sha256"],
                                                   clause_catalog=manifest["catalog_sha256"])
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
        if self.clauses:
            receipt.update(clause_matching=attachment["clause_matching"],
                           clause_invalid=attachment["clause_selection"].get("invalid", []))
        publish(self.job / "bundle.json", data(receipt))
        return receipt

    def seal(self):
        """把附件路径、摘要和首屏附在原 instruction 末尾，生成最终派工单。匹配待办不放行。

        启用正式条款一路时，进了必读的“未分级”条款列进 ungraded-clauses.json 交维护方补定主次；不阻塞发送。
        """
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
        result = dict(file=str(self.job / "dispatch.json"), instruction_sha256=digest)
        if self.clauses:
            from .clause_route import ungraded
            pending = ungraded(attachment)
            if pending:
                publish(self.job / "ungraded-clauses.json", data(dict(order=self.job.name, clauses=pending)))
            result["ungraded_clauses"] = pending
        return result

    def run_matcher(self, n, matcher, actor=None, clause_matcher=None):
        """便捷入口：领取 → 按本次要跑的路调匹配器写结果 → finish。领取失败（已领取/已终结）则不重复启动。

        正式条款一路默认用同一个匹配器（内置 FakeMatcher 认得两种请求）。
        办理登记模式下由 actor（首办人）领取、一次交回各路结果、凭采用的结果 finish。
        """
        clause_matcher = clause_matcher or matcher
        if self.handling:
            return self._run_managed(n, matcher, clause_matcher, actor or self.handling.secretary)
        claimed = self.claim(n)
        if not claimed["launch"]:
            return claimed
        paths = self.result_paths(claimed)
        jobs = {RECEIPTS: (matcher, claimed["request"]), CLAUSES: (clause_matcher, claimed.get("clause_request"))}
        for number, route in enumerate(claimed.get("routes", [RECEIPTS])):
            runner, request = jobs[route]
            try:
                runner.run(request, paths[route])
            except Exception as exc:  # noqa: BLE001 —— 匹配器崩溃按缺结果处理，由流程补跑
                publish(self.job / f"matcher-error-{n}-{number}.json", data({"route": route, "error": repr(exc)}))
        return self.finish(n)

    def _run_managed(self, n, matcher, clause_matcher, actor):
        signal = obj(self.signal(n))
        key, digest = (self.job.name, n), signal["request_sha256"]
        receipt = self.handling.claim(key, actor, digest)
        parts = {}
        jobs = {RECEIPTS: (matcher, signal["request"]), CLAUSES: (clause_matcher, signal.get("clause_request"))}
        with tempfile.TemporaryDirectory() as tmp:
            for number, route in enumerate(signal.get("routes", [RECEIPTS])):
                runner, request = jobs[route]
                out = Path(tmp) / f"{number}.json"
                try:
                    runner.run(request, str(out))
                    parts[route] = out.read_bytes()
                except Exception as exc:  # noqa: BLE001 —— 这一路不交结果，按缺件处理
                    publish(self.job / f"matcher-error-{n}-{number}.json", data({"route": route, "error": repr(exc)}))
        if not parts:
            return {"status": "匹配器失败", "attempt": n}
        adopted = self.handling.submit(key, actor, digest, receipt["generation"], parts.get(RECEIPTS),
                                       clause_payload=parts.get(CLAUSES))
        if not adopted["adopted"]:
            return adopted
        return self.finish(n, accepted=self.handling.result(key))
