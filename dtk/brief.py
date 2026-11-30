"""有上限的开工简报：范围命中、本线待并入收件、项目固定提示，总长不超过配置上限（默认 1,400 字）。

来源：checks/startup_brief.py 的 compact() 与 scope_lookup.startup_section/package_brief
（原项目防漏体系，已对照其正式版同步）。通用化改动：
- 原脚本按 Git 远端地址、分支登记表、线别档案识别工作树并拼入项目专用提示行；
  这里改成调用方直接给任务号、线别和（可选）工作包，固定提示行来自配置 brief.blocks；
- 截断规则不变：逐块累加，超过“上限−24”时停在上一块并注明“其余内容见完整简报。”
"""
import re
import sqlite3

from . import intake


def pending_matcher(task, line):
    task_id = re.compile(rf"(?<![a-z0-9]){re.escape(task)}(?![a-z0-9]|-\d)", re.I)

    def matches(record):
        if line and record["line"] == line:
            return True
        text = (record["subject"] + "\n" + record.get("description", "")).casefold()
        return bool(task_id.search(text))
    return matches


def compact(cfg, task, line=None, package=None, handoff=None, gate=True):
    if not cfg.task_ok(task):
        raise ValueError("任务号格式不符配置 task_pattern")
    if package and package.get("task") != task:
        raise ValueError("工作包任务不符")
    deliverable = (package or {}).get("deliverable") or cfg.deliverable_for(task)
    path = intake.location(cfg, handoff)
    if gate and deliverable:
        from .ledger import enforce
        enforce(cfg, path, cfg.deliverables[deliverable])
    blocks = [f"开工简报 {task}" + (f" / {line}" if line else "")]
    if deliverable and cfg.scope_dir and (cfg.scope_dir / "sources.jsonl").exists():
        from .scope import brief_text, connect, lookup
        paths = (package or {}).get("paths", [])
        topics = (package or {}).get("topics", [])
        with connect(cfg, path) as db:
            result = lookup(db, deliverable, paths, topics, task=task, page_size=cfg["matching"]["page"])
        blocks.append(brief_text(result, cfg["matching"]["page"]))
    blocks.extend(cfg["brief"]["blocks"])
    try:
        queue = intake.queue_items(cfg, path, keys=intake.rule_keys(cfg), priority_for=pending_matcher(task, line))
        pending = [item for item in queue if item.get("for_brief") and item.get("id")]
        if pending:
            pending.sort(key=lambda row: (row["priority"] == "urgent", row["id"]), reverse=True)
            summary = "、".join(f"{row['id']}（{row['label']}）" for row in pending[:3])
            more = f"等 {len(pending)} 项" if len(pending) > 3 else ""
            blocks.append(f"本线待并入（可能补充下列发布状态）：{summary}{more}。用完整简报核对。")
    except (OSError, ValueError, sqlite3.Error):
        blocks.append("本机收件暂不可读；用完整简报核对。")
    limit = cfg["brief"]["max_chars"]
    text = ""
    for block in blocks:
        candidate = (text + "\n" if text else "") + block
        if len(candidate) > limit - 24:
            return text + "\n其余内容见完整简报。"
        text = candidate
    return text
