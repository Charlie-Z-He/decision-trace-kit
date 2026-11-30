"""把交接目录里已收的 ruling 原件机械编入范围目录的 pending.jsonl。

新增的胶水（原项目由一次性脚本从固定副本提取）。只提取标题、所答问题、答复、领域、原件摘要
和沿革声明，不做任何语义判断；已在 sources.jsonl（已读并拆片段）或 pre-cutover-receipts.jsonl
（关系声明强制前的过渡原件）里的原件跳过。
"""
import hashlib
import json

from . import intake
from .util import records, write_records


def sync_pending(cfg, handoff=None):
    path = intake.require_location(intake.location(cfg, handoff))
    folder = cfg.scope_dir
    reviewed = {r["id"] for name in ("sources.jsonl", intake.LEGACY) for r in records(folder / name)}
    rows = []
    with intake.receipt_db(path) as db:
        received = [] if db is None else db.execute(
            "SELECT id, raw FROM receipts WHERE record IS NOT NULL AND status<>'returned' ORDER BY id").fetchall()
    for identifier, raw in received:
        raw = bytes(raw)
        r = json.loads(raw.decode("utf-8-sig"))
        if r["type"] != "ruling" or identifier in reviewed:
            continue
        row = dict(id=r["id"], subject=r["subject"], question=r["question"], answer=r["answer"],
                   domains=r["domains"], sha256=hashlib.sha256(raw).hexdigest())
        if "receipt_relation" in r:
            row["receipt_relation"] = r["receipt_relation"]
        rows.append(row)
    write_records(folder / "pending.jsonl", rows)
    return len(rows)
