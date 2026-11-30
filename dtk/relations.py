"""原件级沿革（取代关系）。新裁定的显式声明与人工回填共用一种有向关系。

来源：checks/receipt_relations.py（原项目防漏体系，已对照其正式版同步）。通用化改动：
“更正/取代”等提示字样、“更正上一条”句式由配置给出；冻结原件目录由配置给出。

三种关系：
- replace   完全取代：旧件退出日常，查旧件转向后继；
- narrow    局部改用：只在 scope 写明的范围里改用新件，旧件在其余范围继续有效；
- supplement 补充：两件都有效，合列。
日期先后、模型判断、某次漏选都不足以宣布取代；只认登记的边。
"""
from collections import defaultdict
import hashlib
import json
import re

from .util import encode, records

KINDS = {"replace", "narrow", "supplement"}
REF = re.compile(r"(?<![a-f0-9])[a-f0-9]{8}(?![a-f0-9])")


def check_edge(row, sources):
    old, new, kind = (row.get(k) for k in ("old", "new", "kind"))
    if kind not in KINDS or old not in sources or new not in sources or old == new:
        raise ValueError("沿革缺原件、关系非法或自指 " + str(row))
    if old[:16] > new[:16]:
        raise ValueError("旧件时间晚于新件 " + old)
    fields = {"old", "new", "kind", "basis"} | ({"scope"} if kind == "narrow" else set())
    if set(row) != fields:
        raise ValueError("沿革字段不符 " + str(new))
    basis = row["basis"]
    if not isinstance(basis, str) or not basis.strip() or basis not in sources[new]["answer"]:
        raise ValueError("依据须逐字出现在新件答复 " + new)
    if kind == "narrow" and (not isinstance(row["scope"], str) or not row["scope"].strip()):
        raise ValueError("局部改用缺适用范围 " + new)


def declaration(cfg, record, exists):
    """校验一份新 ruling 的 receipt_relation 声明，返回它产生的沿革边。"""
    from .intake import request_id
    if record["type"] != "ruling":
        return []
    d = record.get("receipt_relation")
    if not isinstance(d, dict):
        raise ValueError("裁定须显式声明 receipt_relation（new/replace/narrow/supplement）")
    kind = d.get("kind")
    olds = d.get("old")
    if not isinstance(olds, list) or not all(isinstance(k, str) for k in olds) or len(set(olds)) != len(olds):
        raise ValueError("old 须为不重复的原件号数组")
    allowed = {"kind", "old"} | ({"scope"} if kind == "narrow" else set()) | ({"confirmed_new"} if kind == "new" else set())
    if set(d) - allowed:
        raise ValueError("receipt_relation 有不适用的字段")
    if kind == "new":
        if olds or not isinstance(d.get("confirmed_new", False), bool):
            raise ValueError("新事项须明确声明且不引用旧件")
        if re.search(cfg["relations"]["hint"], record["subject"] + " " + record["question"]) and not d.get("confirmed_new"):
            raise ValueError("标题或问题提示沿革；请核对旧件，确为新事项再显式 --confirm-new")
        return []
    if kind not in KINDS or not olds:
        raise ValueError("关系须为 new/replace/narrow/supplement，非新事项须列旧收件号")
    result = []
    for old in olds:
        request_id(old)
        if not exists(old):
            raise ValueError("引用的旧裁定不存在 " + old)
        row = dict(old=old, new=record["id"], kind=kind, basis=record["answer"])
        if kind == "narrow":
            row["scope"] = d.get("scope")
        check_edge(row, {old: {}, record["id"]: record})
        result.append(row)
    return result


class Relations:
    def __init__(self, cfg, sources, rows):
        self.sources = sources
        self.rows = []
        self.edges = defaultdict(list)
        pairs = {}
        for row in rows:
            check_edge(row, sources)
            pair = (row["old"], row["new"])
            if pair in pairs:
                if pairs[pair] != row:
                    raise ValueError("同一对原件存在冲突声明 " + str(pair))
                continue
            pairs[pair] = row
            self.rows.append(row)
            self.edges[row["old"]].append(row)
        done = set()

        def visit(node, path):
            if node in path:
                raise ValueError("沿革关系有环 " + node)
            if node in done:
                return
            for edge in self.edges.get(node, []):
                visit(edge["new"], path | {node})
            done.add(node)
        for key in list(self.edges):
            visit(key, set())
        # 有更正字样而无登记的件：只提示核对，绝不据此屏蔽前件。
        hint = re.compile(cfg["relations"]["hint"])
        previous_rule = re.compile(cfg["relations"]["previous"])
        self.hints = {}
        suffix = defaultdict(list)
        for key in sources:
            suffix[key.rsplit("-", 1)[-1]].append(key)
        declared = {r["new"] for r in self.rows}
        previous = {}
        for key in sorted(sources):
            r = sources[key]
            line = key[17:].rsplit("-", 1)[0]
            prior = previous.get(line)
            previous[line] = key
            body = r.get("subject", "") + " " + r.get("question", "")
            if key in declared or not hint.search(body) or r.get("reviewed_new")                     or r.get("receipt_relation", {}).get("confirmed_new"):
                continue
            if prior and previous_rule.search(body):
                self.hints[prior] = key
            self.hints[key] = key
            for token in REF.findall(body):
                if len(suffix[token]) == 1:
                    self.hints[suffix[token][0]] = key

    def resolve(self, anchors):
        """沿边走到现行件，返回 (现行件列表, 每件的沿革说明)。"""
        effective = []
        notes = defaultdict(list)
        visited = set()

        def walk(key):
            if key in visited:
                return
            visited.add(key)
            edges = self.edges.get(key, [])
            if not any(r["kind"] == "replace" for r in edges):
                effective.append(key)
            for r in edges:
                label = {"replace": "取代了 " + key, "narrow": "局部改用（" + r.get("scope", "") + "）",
                         "supplement": "补充"}[r["kind"]]
                notes[r["new"]].append(label if r["kind"] == "replace" else label + "，前件 " + key)
                if r["kind"] != "replace":
                    notes[key].append(label + "，后件 " + r["new"])
                walk(r["new"])
                if r["new"] not in effective:
                    for dest in self.terminal(r["new"]):
                        notes[dest].append(label + "（沿革链）")
        for key in anchors:
            walk(key)
        for key in effective:
            if key in self.hints:
                notes[key].append("可能已被更正，待核（提示来源 " + self.hints[key] + "）")
        return effective, {k: list(dict.fromkeys(v)) for k, v in notes.items()}

    def terminal(self, key):
        targets = [r["new"] for r in self.edges.get(key, []) if r["kind"] == "replace"]
        if not targets:
            return {key}
        return set().union(*(self.terminal(k) for k in targets))

    def replaced(self, key):
        return any(r["kind"] == "replace" for r in self.edges.get(key, []))


def registry(cfg, sources, extra_rows=()):
    """登记表 + 原件自带声明，合成一份已核关系。"""
    rows = records(cfg.scope_dir / "receipt-relations.jsonl") + list(extra_rows)
    for src in sources.values():
        if "receipt_relation" in src:
            rows += declaration(cfg, {"type": "ruling", **src}, sources.__contains__)
    return Relations(cfg, sources, rows)


def check_file(cfg, path, emit=None):
    from .intake import frozen_sources, legacy_receipts
    sources = dict(frozen_sources(cfg))
    sources.update((r["id"], r) for r in legacy_receipts(cfg))
    verified = registry(cfg, sources, records(path))
    raw = "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in verified.rows).encode()
    if emit:
        with open(emit, "xb") as f:
            f.write(raw)
    return len(verified.rows), hashlib.sha256(raw).hexdigest()
