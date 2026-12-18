"""可插拔的匹配器（“秘书”）。

匹配器只做一件事：读一份纯文本请求（指令＋工作包＋目录），按请求里的“结果路径”
写回一个 JSON 对象 {"must": [...], "maybe": [...]}（或分册模式下 {"request_books": [...]}）。
脚本随后逐个核对编号、剔除坏编号、套用登记的沿革并生成附件——匹配器的输出不直接给工作线看。

内置两种：
- FakeMatcher：确定性词面打分，无模型、无网络，供示例演练和测试；认得近期裁定与正式条款两种请求；
  它在换说法的题上会漏，
  不能代表真实效果（见 docs/zh-CN/design-notes.md）。
- CommandMatcher：调用外部命令，把请求文件路径和结果文件路径传给它；接真实小模型走这里，
  示例见 examples/matchers/anthropic_messages.py。
"""
import json
import shlex
import subprocess
from pathlib import Path

from .catalog import parse_request
from .clause_route import FIELDS as CLAUSE_FIELDS
from .terms import terms
from .util import data, publish, run


class Matcher:
    name = "abstract"

    def match(self, request_text):
        """返回结果对象（dict）。"""
        raise NotImplementedError

    def run(self, request_path, result_path):
        result = self.match(Path(request_path).read_text(encoding="utf8"))
        publish(Path(result_path), data(result))
        return result


class FakeMatcher(Matcher):
    """按工作包与目录行的共有词数打分：≥must_min 进 must，≥maybe_min 进 maybe。"""
    name = "fake-lexical"

    def __init__(self, must_min=4, maybe_min=2, limit=12):
        self.must_min = must_min
        self.maybe_min = maybe_min
        self.limit = limit

    def match(self, request_text):
        if request_text.lstrip().startswith("{") and '"fulltext-expand-v1"' in request_text:
            return {}   # 全文扩词需要真模型；假匹配器不扩词（调用方按“无扩词”处理）
        if CLAUSE_FIELDS in request_text:
            return self.match_clauses(request_text)
        req = parse_request(request_text)
        p = req["package"] or {}
        query = set(terms(" ".join([p.get("goal", ""), p.get("decision", ""), *p.get("topics", []),
                                    *p.get("paths", [])])))
        scored = []
        for row in req["rows"]:
            body = set(terms(" ".join((row["title"], row["question"], row["answer"]))))
            scored.append((len(query & body), row["id"]))
        scored.sort(key=lambda x: (-x[0], x[1]))
        must = [k for n, k in scored if n >= self.must_min][:self.limit]
        maybe = [k for n, k in scored if self.maybe_min <= n < self.must_min][:self.limit]
        return {"must": must, "maybe": maybe}


    def match_clauses(self, request_text):
        """正式条款读取请求：清单是“工作包”行之后、字段说明行之下的制表符分隔行，第一栏为编号。"""
        package, rows, listing = {}, [], False
        for line in request_text.splitlines():
            if line.startswith("工作包 ") and not package:
                package = json.loads(line[len("工作包 "):])
            elif line.startswith(CLAUSE_FIELDS):
                listing = True
            elif listing and line.strip():
                rows.append(line.split("\t"))
        query = set(terms(" ".join([package.get("goal", ""), package.get("decision", ""),
                                    *package.get("topics", []), *package.get("paths", [])])))
        scored = sorted(((len(query & set(terms(" ".join(r[2:])))), r[0]) for r in rows), key=lambda x: (-x[0], x[1]))
        must = [k for n, k in scored if n >= self.must_min][:self.limit]
        maybe = [k for n, k in scored if self.maybe_min <= n < self.must_min][:self.limit]
        return {"must": must, "maybe": maybe}


class CommandMatcher(Matcher):
    """外部命令：模板里的 {request} 与 {result} 会替换为绝对路径。命令须自己写结果文件。"""
    name = "command"

    def __init__(self, template, timeout=600):
        self.template = template
        self.timeout = timeout

    def run(self, request_path, result_path):
        argv = [part.format(request=str(Path(request_path).resolve()), result=str(Path(result_path).resolve()))
                for part in shlex.split(self.template, posix=True)]
        Path(result_path).parent.mkdir(parents=True, exist_ok=True)
        run(argv, check=True, timeout=self.timeout)
        if not Path(result_path).exists():
            return None   # 视为未完成，由派工流程补跑一次
        return json.loads(Path(result_path).read_bytes())


def from_spec(spec):
    if spec in (None, "", "fake"):
        return FakeMatcher()
    if spec.startswith("command:"):
        return CommandMatcher(spec[len("command:"):])
    raise ValueError("未知匹配器 " + spec + "（可用 fake 或 command:<命令模板>）")
