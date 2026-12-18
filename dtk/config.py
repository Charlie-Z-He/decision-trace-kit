"""项目配置。原脚本里写死的领域名单、交付物、任务映射、路径、模型名和阈值都从这里来。

配置文件是 JSON（只用标准库）。相对路径以配置文件所在目录为基准。
字段逐项说明见 docs/zh-CN/integration-guide.md。
"""
import copy
import json
import os
import re
from pathlib import Path

DEFAULTS = {
    "schema": "dtk-config-v1",
    "project": "未命名项目",
    # 领域键：收件 domains 只能取这些值。
    "domains": [],
    # 交付物 → 相关领域；第一个为主领域。
    "deliverables": {},
    # 任务号 → 默认交付物；开工简报没有工作包时用它回退。
    "task_deliverables": {},
    "default_deliverable": None,
    "task_pattern": r"[A-Za-z][A-Za-z0-9-]*",
    "paths": {
        # 外置交接目录（收件原件、收件库、台账）。环境变量 DTK_HANDOFF_DIR 优先。
        "handoff": None,
        # 义务定义：obligations.jsonl、fragment-claims.jsonl、non-obligations.jsonl、
        # question-events.jsonl、fragment-breaks.jsonl、intake-policy.json、
        # inventory.jsonl、module-dispositions.jsonl、edge-resolutions.jsonl
        "obligations": "obligations",
        # 范围与目录：sources.jsonl、pending.jsonl、fragments.jsonl、relations.jsonl、
        # receipt-relations.jsonl、concepts.json
        "scope": "obligations/scope",
        # 裁决清单（可选，供 rule_ids 校验与 search 使用）
        "claims": None,
        # search 的概念表（可选）
        "search_concepts": None,
        # 范围索引缓存目录；空则用系统临时目录
        "cache": None,
    },
    "intake": {
        # 交接目录不得位于 Git 工作树内（防止办理文件混进代码或文档仓）。
        "forbid_handoff_in_worktree": True,
        "max_bytes": 1024 * 1024,
        # 首次处置期限（分钟）
        "due_minutes": {"urgent": 15, "normal": 120},
        # 旧格式未决件缺回看点时，按收件时间后多少小时回看
        "open_default_review_hours": 24,
    },
    "ledger": {
        "major_marker": "【主要】",
        "minor_marker": "【次要】",
        "open_marker": "【未决】",
        # 整句只说这些时自动记为未决
        "open_phrase": r"\s*(以后再说|暂缓|之后再定|等[^。；\n]+再定)[。！!\s]*",
        # 自动片段边界
        "fragment_boundary": r"[。！？；;，,、\n]+",
        "summary_chars": 120,
    },
    "relations": {
        # 标题或问题出现这些字样而声明为 new 时，须显式 --confirm-new
        "hint": "更正|纠正|取代|替代|改为|改成|修正|不再|补充",
        "previous": r"(?:更正|修正|补充)(?:前|上)一条",
    },
    "matching": {
        "prompt": None,                 # 匹配指令文件
        "prompt_version": "dispatch-v4",
        "model": "unspecified",         # 只记入元数据；真正调用由匹配器决定
        "limits": {"must": 12, "maybe": 12},
        "full_catalog_chars": 80000,    # 目录总字符不超过此值时首轮一次给全目录
        "book_rows": 32,                # 每册最多行数（仅超阈值时分册）
        "page": 6,                      # 首屏每页条数
        "pending_leads": 3,
        "answer_clip": 70,
        "question_clip": 70,
        "short_answer_question_clip": 200,
        "short_answer_chars": 16,
        "timeout_seconds": 300,
    },
    "handling": {
        # 办理登记（领取、接管代次、封单）。secretary 留空则派工走文件领取的简易模式。
        "db": "handling.sqlite3",       # 相对派工根目录
        "secretary": None,              # 首办人（唯一能首次领取的承办人）
        "fallbacks": [],                # 后备人（可写明原因接管）
    },
    "clauses": {
        # 正式条款一路（派工前与近期裁定一路同时匹配）。dir 留空则不启用，派工只走近期裁定一路。
        # 目录下的文件见 dtk/clauses.py 开头的说明。
        "dir": None,
        "prompt": None,                 # 读取指令文件；空则用 dtk/prompts/clause-reading-v2.txt
        "prompt_version": "clause-reading-v2",
        "prompt_sha256": None,          # 设了就核对指令文件摘要，不符不出请求
        "model": "unspecified",
        "top": 150,                     # 清单取查表前多少名（另加常驻条款）
        "limits": {"must": 12, "maybe": 12},
        # 这一路在提示与报错里的称呼（“<称呼>一路”“<称呼>读取指令…”）；已有项目可沿用自己的叫法。
        "label": "正式条款",
        "manifest_schema": "clause-request-v1",
        "manifest_limits": True,        # 清单里记下两档上限；关掉时校验按默认 12/12
    },
    "brief": {
        "max_chars": 1400,
        # 固定提示行，按顺序放在简报里；项目自定
        "blocks": [],
    },
}


def merge(base, extra):
    result = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


class Config:
    def __init__(self, data, base):
        self.data = merge(DEFAULTS, data)
        self.base = Path(base).resolve()
        d = self.data
        if d["schema"] != "dtk-config-v1":
            raise ValueError("未知配置版本 " + str(d["schema"]))
        if not isinstance(d["domains"], list) or not d["domains"]:
            raise ValueError("配置须列出至少一个领域 domains")
        if len(set(d["domains"])) != len(d["domains"]):
            raise ValueError("领域重复")
        for name, domains in d["deliverables"].items():
            if not domains or set(domains) - set(d["domains"]):
                raise ValueError("交付物引用未登记的领域 " + name)
        h = d["handling"]
        if h["secretary"] is not None and (not isinstance(h["fallbacks"], list) or h["secretary"] in h["fallbacks"]):
            raise ValueError("handling.fallbacks 须为列表且不含首办人")
        for task, kind in d["task_deliverables"].items():
            if kind not in d["deliverables"]:
                raise ValueError("任务映射到未登记的交付物 " + task)

    # ---- 常用访问 ----
    def __getitem__(self, key):
        return self.data[key]

    @property
    def domains(self):
        return frozenset(self.data["domains"])

    @property
    def deliverables(self):
        return self.data["deliverables"]

    def path(self, key):
        return self.path_of(self.data["paths"].get(key))

    def path_of(self, value):
        """配置里的路径：相对路径以配置文件所在目录为基准；None 原样返回。"""
        if value is None:
            return None
        p = Path(value).expanduser()
        return p if p.is_absolute() else self.base / p

    @property
    def obligations_dir(self):
        return self.path("obligations")

    @property
    def scope_dir(self):
        return self.path("scope")

    def handoff(self, override=None):
        selected = override or os.environ.get("DTK_HANDOFF_DIR")
        if selected:
            return Path(selected).expanduser().absolute()
        return self.path("handoff")

    def prompt_path(self):
        value = self.data["matching"]["prompt"]
        if value is None:
            return Path(__file__).with_name("prompts") / "dispatch-v4.txt"
        p = Path(value)
        return p if p.is_absolute() else self.base / p

    def task_ok(self, task):
        return bool(re.fullmatch(self.data["task_pattern"], task or ""))

    def deliverable_for(self, task):
        return self.data["task_deliverables"].get(task) or self.data["default_deliverable"] \
            or next(iter(self.deliverables), None)


def load(path):
    path = Path(path)
    raw = json.loads(path.read_bytes().decode("utf-8-sig"))
    cfg = Config(raw, path.parent)
    cfg.source = path.resolve()
    return cfg


def from_dict(data, base="."):
    return Config(data, base)
