"""测试夹具：在临时目录里搭一个虚构的小项目。不访问本机其它目录、不联网。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from dtk import config as configuration
from dtk.util import encode

REPO = Path(__file__).resolve().parents[1]
DOMAINS = ["bakery", "front", "supply", "events"]
DELIVERABLES = {"menu": ["bakery", "front"], "manual": ["front", "supply", "events"]}


def rid(n, line="fixture", stamp=None):
    stamp = stamp or f"20300101T0000{n:02d}Z"
    return f"{stamp}-{line}-{n:08x}"


def ruling(n, answer="同意。", subject="样本", question="样本？", domains=("bakery",), relation=None, **extra):
    identifier = rid(n)
    stamp = identifier[:16]
    time = f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]}T{stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}Z"
    r = dict(id=identifier, type="ruling", line="fixture", time=time, domains=list(domains),
             rule_ids=[], priority="normal", relation="unclassified", subject=subject, witness="夹具",
             session="fixture", question=question, answer=answer)
    r["receipt_relation"] = relation or {"kind": "new", "old": []}
    r.update(extra)
    return r


def question(n, text="以后再定吗？", **extra):
    r = ruling(n, **extra)
    for key in ("answer", "witness", "session", "receipt_relation"):
        r.pop(key, None)
    r.update(type="question", question=text)
    return r


def source_row(r):
    raw = encode(r)
    return dict(id=r["id"], subject=r["subject"], question=r["question"], answer=r["answer"],
                domains=r["domains"], sha256=hashlib.sha256(raw).hexdigest())


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf8")


class ProjectCase(unittest.TestCase):
    """每个测试一个独立的临时项目：配置、义务目录、范围目录、交接目录、索引缓存。"""

    extra_config = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.handoff = self.base / "handoff"
        self.handoff.mkdir()
        self.defs = self.base / "obligations"
        self.scope_dir = self.defs / "scope"
        self.scope_dir.mkdir(parents=True)
        (self.defs / "intake-policy.json").write_text('{"enforce_domains":[]}', encoding="utf8")
        data = {"schema": "dtk-config-v1", "domains": DOMAINS, "deliverables": DELIVERABLES,
                "task_deliverables": {"M01": "menu", "S01": "manual"}, "task_pattern": "[A-Z][0-9]{2}",
                "paths": {"handoff": str(self.handoff), "obligations": "obligations",
                          "scope": "obligations/scope", "cache": str(self.base / "cache")}}
        data.update(self.extra_config)
        (self.base / "dtk.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        self.cfg = configuration.load(self.base / "dtk.json")

    def scope(self, sources=(), fragments=(), relations=(), pending=(), concepts=None, receipt_relations=()):
        write_jsonl(self.scope_dir / "sources.jsonl", list(sources))
        write_jsonl(self.scope_dir / "fragments.jsonl", list(fragments))
        write_jsonl(self.scope_dir / "relations.jsonl", list(relations))
        write_jsonl(self.scope_dir / "pending.jsonl", list(pending))
        write_jsonl(self.scope_dir / "receipt-relations.jsonl", list(receipt_relations))
        (self.scope_dir / "concepts.json").write_text(json.dumps(concepts or {}, ensure_ascii=False), encoding="utf8")
