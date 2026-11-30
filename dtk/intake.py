"""一项一文件收件、办理回执、待办队列及亲见门禁。

来源：checks/intake.py（原项目防漏体系，已对照其正式版同步）。通用化改动：
- 领域名单、交接目录、首次处置期限从配置读取；
- 远端 Git 短分支传输（intake_git.py）未迁入。任何传输只要把原始字节交给
  receive_record(cfg, path, 请求号, 原字节, 裁决键, 来源描述) 即可接入，见 docs/zh-CN/integration-guide.md；
- 正式发布用的 document_ref 回填核对未迁入，resolve 只登记文档提交号与路径。
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .util import records, strict_object

RELATIONS = frozenset(("new", "confirm", "supplement", "modify", "unclassified"))
IDENTIFIER = re.compile(r"([0-9]{8}T[0-9]{6}Z)-([a-z0-9]+(?:-[a-z0-9]+)*)-([0-9a-f]{8})")
COMMON = frozenset(("id", "type", "line", "time", "domains", "relation", "rule_ids", "subject", "priority"))
EXTRA = {"ruling": frozenset(("witness", "session", "question", "answer")),
         "question": frozenset(("question",)),
         "fix": frozenset(("description",)), "lookup": frozenset(("description",))}
OUTCOMES = ("reviewing", "published", "answered", "returned", "declined")
STATUS = {"pending": "待并入", "reviewing": "已首次处置，待回填", "published": "已回填发布", "answered": "已回填答复",
          "returned": "退回待修正", "declined": "已回填不并入", "unrefreshed": "远端未刷新"}


def request_id(value):
    match = IDENTIFIER.fullmatch(value) if isinstance(value, str) and len(value) <= 110 else None
    if not match:
        raise ValueError("请求号须为 YYYYMMDDTHHMMSSZ-<小写线名>-<8 位小写十六进制>")
    datetime.strptime(match[1], "%Y%m%dT%H%M%SZ")
    return match


def request_path(value):
    request_id(value)
    return f"requests/{value}.json"


def plain_path(path, *, directory=False):
    """拒绝符号链接、重解析点等非普通文件。"""
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if reparse or stat.S_ISLNK(info.st_mode) or not kind(info.st_mode):
        raise ValueError(f"收件路径必须为普通{'目录' if directory else '文件'}：{path}")
    return info


def relative_path(base, *parts, directory=False):
    path = base
    for index, part in enumerate(parts):
        path = path / part
        plain_path(path, directory=directory or index < len(parts) - 1)
    return path


def string_field(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 必须是非空字符串")
    if any(ord(char) < 32 and char not in "\t\r\n" or 127 <= ord(char) <= 159
           or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError(f"{key} 包含无效文本字符")
    return value


def string_list(record, key):
    values = record.get(key)
    if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
        raise ValueError(f"{key} 必须是字符串数组")
    if len(set(values)) != len(values):
        raise ValueError(f"{key} 有重复项")
    return values


def parse_time(value):
    try:
        time = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("time 须为带时区的 ISO 8601 日期时间") from exc
    if time.utcoffset() is None or not re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", value):
        raise ValueError("time 须为带时区的 ISO 8601 日期时间")
    try:
        return time.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("time 换算为 UTC 后超出日期范围") from exc


def validate(cfg, raw, keys, expected=None):
    if len(raw) > cfg["intake"]["max_bytes"]:
        raise ValueError("单个请求超过上限")
    try:
        record = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=strict_object)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("请求须为可读的 UTF-8 JSON 对象") from exc
    if not isinstance(record, dict):
        raise ValueError("请求须为 JSON 对象")
    identifier = string_field(record, "id")
    stamp, line, _ = request_id(identifier).groups()
    if expected is not None and identifier != expected:
        raise ValueError("请求号与文件名不一致")
    if string_field(record, "line") != line:
        raise ValueError("line 须与请求号的线名一致")
    date = parse_time(string_field(record, "time"))
    if date.strftime("%Y%m%dT%H%M%SZ") != stamp:
        raise ValueError("time 换算为 UTC 后须与请求号时刻一致")
    kind = string_field(record, "type")
    if kind not in EXTRA:
        raise ValueError("type 须为 ruling、question、fix 或 lookup")
    optional = {"ruling_kind", "review_at", "trigger", "fragment_breaks", "resolves"} if kind in ("ruling", "question") else set()
    if kind == "ruling":
        optional.add("receipt_relation")
    required = COMMON | EXTRA[kind]
    if not required <= set(record) or set(record) - (required | optional):
        raise ValueError(f"{kind} 请求的字段须与格式一致")
    for field in sorted(EXTRA[kind] | {"subject"}):
        string_field(record, field)
    domains = string_list(record, "domains")
    if not domains or set(domains) - cfg.domains:
        raise ValueError("domains 须使用配置登记的领域键，且至少一项")
    relation = string_field(record, "relation")
    if relation not in RELATIONS:
        raise ValueError("relation 须为 new、confirm、supplement、modify 或 unclassified")
    rule_ids = string_list(record, "rule_ids")
    if set(rule_ids) - keys:
        raise ValueError("rule_ids 包含未在裁决清单登记的键")
    if relation in {"confirm", "supplement", "modify"} and not rule_ids:
        raise ValueError("confirm、supplement、modify 须关联既有条目")
    if string_field(record, "priority") not in {"normal", "urgent"}:
        raise ValueError("priority 只能是 normal 或 urgent")
    if kind in ("ruling", "question"):
        from . import ledger
        for key in ("ruling_kind", "review_at", "trigger", "resolves"):
            if key in record:
                string_field(record, key)
        if "resolves" in record:
            request_id(record["resolves"])
        if "fragment_breaks" in record and not isinstance(record["fragment_breaks"], list):
            raise ValueError("fragment_breaks 须为原话字符偏移列表")
        if kind == "question" and record.get("ruling_kind", "open") != "open":
            raise ValueError("问题类别须为未决")
        ledger.projection(cfg, record, raw)
        ledger.fragments(cfg, record)
    return record


def rule_keys(cfg):
    """裁决清单的条目键。未配置清单时为空集（此时 rule_ids 只能为空）。"""
    path = cfg.path("claims")
    if path is None or not path.exists():
        return set()
    return {row["key"] for row in records(path)}


def location(cfg, override=None):
    path = cfg.handoff(override)
    if path is None:
        return None
    resolved = path.resolve()
    if cfg["intake"]["forbid_handoff_in_worktree"] and any(
            (parent / ".git").exists() or (parent / "HEAD").is_file() and (parent / "objects").is_dir()
            for parent in (resolved, *resolved.parents)):
        raise ValueError("本机交接目录须外置在 Git 工作树以外")
    if path.exists() or path.is_symlink():
        plain_path(path, directory=True)
    return path


def require_location(path):
    if path is None or not path.exists():
        raise ValueError("请先创建外置本机交接目录，或用 --handoff-dir 指定已有目录")
    plain_path(path, directory=True)
    return path


def read_file(cfg, path):
    plain_path(path)
    limit = cfg["intake"]["max_bytes"]
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("单个请求超过上限；原文件保留在来源处")
    return raw


def put_request(cfg, path, identifier, raw):
    folder = path / "requests"
    folder.mkdir(exist_ok=True)
    plain_path(folder, directory=True)
    target = folder / (identifier + ".json")
    stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".request-", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, target)
        except FileExistsError:
            if read_file(cfg, target) != raw:
                raise ValueError("请求号已有不同原文；请创建新请求号") from None
    finally:
        temp.unlink()
    return target


@contextmanager
def receipt_db(path, *, write=False):
    db = None if path is None else path / "receipts.sqlite3"
    if not write and (db is None or not db.exists()):
        yield None
        return
    if write:
        require_location(path)
    if db.exists() or db.is_symlink():
        plain_path(db)
    address = db.as_uri() + ("?mode=rwc" if write else "?mode=ro")
    con = sqlite3.connect(address, uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        if write:
            con.execute("CREATE TABLE IF NOT EXISTS receipts ("
                        "id TEXT NOT NULL, sha256 TEXT NOT NULL, raw BLOB NOT NULL, "
                        "source TEXT NOT NULL, received_at TEXT NOT NULL, "
                        "record TEXT, status TEXT NOT NULL, reason TEXT, "
                        "result TEXT, doc_ref TEXT, doc_path TEXT, first_action TEXT, updated_at TEXT, "
                        "PRIMARY KEY (id, sha256))")
            con.execute("CREATE TABLE IF NOT EXISTS source_issues ("
                        "source TEXT NOT NULL, commit_id TEXT NOT NULL, status TEXT NOT NULL, "
                        "request_id TEXT, reason TEXT NOT NULL, observed_at TEXT NOT NULL, "
                        "PRIMARY KEY (source, commit_id, status))")
            con.execute("BEGIN IMMEDIATE")
        with con:
            yield con
    finally:
        con.close()


def frozen_sources(cfg):
    """范围目录里已冻结的原件（sources.jsonl 与 pending.jsonl）。"""
    folder = cfg.scope_dir
    if folder is None:
        return {}
    return {r["id"]: r for name in ("sources.jsonl", "pending.jsonl") for r in records(folder / name)}


LEGACY = "pre-cutover-receipts.jsonl"


def legacy_receipts(cfg):
    """关系声明强制之前已落盘、尚未进目录的原件（范围目录 pre-cutover-receipts.jsonl）。"""
    folder = cfg.scope_dir
    return records(folder / LEGACY) if folder is not None else []


def legacy_receipt_hashes(cfg):
    """只供接收端读回切换前已落盘的原件；不赋予关系或裁定效力。

    来源：receipt_relations.legacy_receipt_hashes（原项目正式版）。
    """
    pins = {key: r["sha256"] for key, r in frozen_sources(cfg).items()}
    for r in legacy_receipts(cfg):
        if r["id"] in pins or not re.fullmatch(r"[a-f0-9]{64}", r.get("sha256", "")):
            raise ValueError("过渡原件登记冲突或摘要无效 " + r["id"])
        pins[r["id"]] = r["sha256"]
    return pins


def check_receipt_relation(cfg, record, path, keys, extra_lookup=None):
    from .relations import declaration
    frozen = frozen_sources(cfg)

    def exists(identifier):
        if identifier in frozen:
            return True
        prior = submitted(cfg, path, identifier, keys)
        if prior and prior["type"] == "ruling":
            return True
        if extra_lookup:
            prior = extra_lookup(identifier)
            return prior is not None and prior.get("type") == "ruling"
        return False
    return declaration(cfg, record, exists)


def receive_record(cfg, path, identifier, raw, keys, source, *, refresh_source=None):
    """任何传输（本机目录、Git、HTTP…）收到原字节后都走这里入账。"""
    from .ledger import register as enter_ledger
    digest = hashlib.sha256(raw).hexdigest()
    now = datetime.now(UTC).isoformat()
    record = None
    try:
        record = validate(cfg, raw, keys, identifier)
        reason = None
    except ValueError as exc:
        reason = str(exc)
    with receipt_db(path, write=True) as db:
        if source.startswith("requests/"):
            db.execute("DELETE FROM source_issues WHERE source=? AND commit_id='' AND status='returned'", (source,))
        if refresh_source:
            db.execute("DELETE FROM source_issues WHERE source=? AND status='unrefreshed'", (refresh_source,))
        previous = db.execute("SELECT * FROM receipts WHERE id=? AND sha256=?", (identifier, digest)).fetchone()
        if previous:
            if previous["record"]:
                enter_ledger(cfg, db, json.loads(previous["record"]), raw)
            return dict(previous)
        if record and record["type"] == "ruling":
            if digest != legacy_receipt_hashes(cfg).get(identifier):
                try:
                    check_receipt_relation(cfg, record, path, keys)
                except ValueError as exc:
                    reason = str(exc)
                    record = None
        if record and db.execute("SELECT 1 FROM receipts WHERE id=? AND record IS NOT NULL AND status<>'returned'",
                                 (identifier,)).fetchone():
            reason = "请求号对应另一份已收原文；改件请使用新请求号"
            record = None
        status = "returned" if reason else "pending"
        if record:
            enter_ledger(cfg, db, record, raw)
        db.execute("INSERT INTO receipts (id,sha256,raw,source,received_at,record,status,reason,first_action,updated_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?)", (identifier, digest, raw, source, now,
                    json.dumps(record, ensure_ascii=False) if record else None, status, reason,
                    now if reason else None, now))
        return dict(db.execute("SELECT * FROM receipts WHERE id=? AND sha256=?", (identifier, digest)).fetchone())


def store_issue(path, source, status, reason, *, identifier=None, commit=None):
    with receipt_db(path, write=True) as db:
        db.execute("INSERT OR REPLACE INTO source_issues VALUES (?,?,?,?,?,?)",
                   (source, commit or "", status, identifier, reason, datetime.now(UTC).isoformat()))
        if status == "returned":
            db.execute("DELETE FROM source_issues WHERE source=? AND status='unrefreshed'", (source,))


def issue_item(issue):
    return {"id": issue["request_id"], "source": issue["source"], "commit": issue["commit_id"] or None,
            "sha256": None, "status": issue["status"], "label": STATUS[issue["status"]],
            "domains": [], "line": None, "type": None, "subject": None, "priority": "normal",
            "due_at": None, "overdue": False, "reason": issue["reason"],
            "first_action": None, "updated_at": issue["observed_at"]}


def queue_items(cfg, path, *, domain=None, line=None, all_status=False, keys=None, priority_for=None, now=None):
    now = now or datetime.now(UTC)
    due_minutes = cfg["intake"]["due_minutes"]
    with receipt_db(path) as db:
        receipts = [] if db is None else [dict(row) for row in db.execute("SELECT * FROM receipts")]
        issues = [] if db is None or keys is None else [issue_item(row) for row in db.execute("SELECT * FROM source_issues")]
    seen = {(row["id"], row["sha256"]) for row in receipts}
    # 本机尚未接收的交件同样进入待办视图。
    if keys is not None and path is not None and (path / "requests").exists():
        folder = relative_path(path, "requests", directory=True)
        for file in sorted(folder.glob("*.json")):
            try:
                request_id(file.stem)
                raw = read_file(cfg, file)
            except (OSError, ValueError) as exc:
                source = "requests/" + file.name
                if not any(issue["source"] == source for issue in issues):
                    issues.append(issue_item({"request_id": None, "source": source, "commit_id": "",
                                              "status": "returned", "reason": str(exc), "observed_at": None}))
                continue
            digest = hashlib.sha256(raw).hexdigest()
            if (file.stem, digest) not in seen:
                try:
                    record = validate(cfg, raw, keys, file.stem)
                    error = None
                except ValueError as exc:
                    record, error = None, str(exc)
                receipts.append({"id": file.stem, "sha256": digest, "source": request_path(file.stem),
                                 "status": "pending" if record else "returned", "reason": error,
                                 "record": json.dumps(record) if record else None, "received_at": None})
    items = []
    for row in receipts:
        if not all_status and row["status"] not in {"pending", "reviewing", "returned"}:
            continue
        parsed = json.loads(row["record"]) if row["record"] else {}
        stamp, author_line, _ = request_id(row["id"]).groups()
        if parsed and ((line and author_line != line) or (domain and domain not in parsed["domains"])):
            continue
        started = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        if row["received_at"]:
            started = min(started, parse_time(row["received_at"]))
        priority = parsed.get("priority", "normal")
        due = started + timedelta(minutes=due_minutes["urgent" if priority == "urgent" else "normal"])
        check_at = parse_time(row["first_action"]) if row.get("first_action") else now
        items.append({
            "id": row["id"], "sha256": row["sha256"], "source": row["source"],
            "received_at": row["received_at"], "status": row["status"], "label": STATUS[row["status"]],
            "line": author_line, "domains": parsed.get("domains", []), "type": parsed.get("type"),
            "subject": parsed.get("subject"), "relation": parsed.get("relation"), "rule_ids": parsed.get("rule_ids", []),
            "priority": priority, "due_at": due.isoformat(), "overdue": check_at > due,
            "reason": row.get("reason"), "result": row.get("result"), "doc_ref": row.get("doc_ref"),
            "doc_path": row.get("doc_path"), "first_action": row.get("first_action"), "updated_at": row.get("updated_at"),
        })
        if priority_for is not None and parsed:
            items[-1]["for_brief"] = priority_for(parsed)
    return sorted(items + issues, key=lambda row: (
        row["status"] != "unrefreshed", row["priority"] != "urgent", not row["overdue"],
        row["due_at"] or "", row["sha256"] or "", row["source"]))


def show_item(item):
    flags = (" 紧急" if item["priority"] == "urgent" else "") + (" 过期" if item["overdue"] else "")
    text = item.get("result") or item["reason"] or item["subject"] or "待校验"
    if item.get("sha256") and not item.get("received_at"):
        flags += " 未入账"
    if not item["due_at"]:
        print(f"[{item['label']}] {json.dumps(item['source'], ensure_ascii=False)} {json.dumps(text, ensure_ascii=False)}")
        return
    print(f"{item['id']} [{item['label']}{flags}] 首次处置期限 {item['due_at']} {json.dumps(text, ensure_ascii=False)}")


def submitted(cfg, path, identifier, keys):
    with receipt_db(path) as db:
        rows = [] if db is None else db.execute(
            "SELECT raw FROM receipts WHERE id=? AND record IS NOT NULL ORDER BY received_at DESC", (identifier,)).fetchall()
    if rows:
        return json.loads(rows[0]["raw"].decode("utf-8-sig"))
    if path is not None:
        try:
            file = relative_path(path, *request_path(identifier).split("/"))
        except FileNotFoundError:
            return None
        return validate(cfg, read_file(cfg, file), keys, identifier)
    return None


def witness_check(cfg, witnessed, identifiers, line=None, handoff=None):
    """亲见门禁：亲见了用户答复，就必须已交对应 ruling 收件。"""
    if witnessed not in {"yes", "no"}:
        raise ValueError("亲见答复请选择 yes 或 no")
    if witnessed == "no":
        if identifiers:
            raise ValueError("给出亲见请求号时须声明 --witnessed yes")
        return []
    if not identifiers:
        raise ValueError("已亲见用户答复，须先交 ruling 请求并传 --request-id")
    keys = rule_keys(cfg)
    path = location(cfg, handoff)
    result = []
    for identifier in identifiers:
        record = submitted(cfg, path, identifier, keys)
        if record is None or record["type"] != "ruling":
            raise ValueError(f"{identifier} 不对应实际存在的 ruling 请求")
        if line and record["line"] != line:
            raise ValueError(f"{identifier} 归属 {record['line']}，与收口工作线不符")
        result.append((identifier, record["witness"]))
    return result


FIELDS = ("type", "line", "domain", "subject", "description", "witness", "session", "question",
          "answer", "relation", "rule", "priority", "ruling_kind", "review_at", "trigger", "resolves",
          "receipt_relation", "related_receipt", "relation_scope", "confirm_new")


def submitted_bytes(args, now=None):
    if args.request:
        if any(getattr(args, field, None) is not None for field in FIELDS):
            raise ValueError("--request 导入与按字段生成请选择一种")
        return Path(args.request).read_bytes()
    if not args.type or not args.line or not args.domain or not args.subject:
        raise ValueError("按字段生成须给 --type、--line、至少一个 --domain 和 --subject")
    now = now or datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    record = {
        "id": f"{stamp}-{args.line}-{secrets.token_hex(4)}",
        "type": args.type, "line": args.line, "time": now.isoformat(timespec="seconds"),
        "domains": args.domain, "subject": args.subject, "relation": args.relation or "unclassified",
        "rule_ids": args.rule or [], "priority": args.priority or "normal",
    }
    for field in ("witness", "session", "question", "answer", "description"):
        if getattr(args, field) is not None:
            record[field] = getattr(args, field)
    for field in sorted(EXTRA[args.type]):
        if field not in record:
            raise ValueError(f"{args.type} 请求还须给 --{field}")
    for field in ("ruling_kind", "review_at", "trigger", "resolves"):
        if getattr(args, field, None) is not None:
            record[field] = getattr(args, field)
    if any(getattr(args, k, None) is not None for k in ("receipt_relation", "related_receipt", "relation_scope", "confirm_new")):
        decl = {"kind": args.receipt_relation, "old": args.related_receipt or []}
        if args.relation_scope is not None:
            decl["scope"] = args.relation_scope
        if args.confirm_new:
            decl["confirmed_new"] = True
        record["receipt_relation"] = decl
    return (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def submit_raw(cfg, raw, handoff=None):
    """校验并交一份原件到本机交接目录；ruling/question 同一事务写入待拆台账。"""
    from . import ledger
    keys = rule_keys(cfg)
    record = validate(cfg, raw, keys)
    path = require_location(location(cfg, handoff))
    if record["type"] == "ruling" and hashlib.sha256(raw).hexdigest() != frozen_sources(cfg).get(record["id"], {}).get("sha256"):
        check_receipt_relation(cfg, record, path, keys)
    ledger.publish_pending(cfg, path)
    if record["type"] in ("ruling", "question"):
        return ledger.submit_local(cfg, path, record, raw)
    ledger.enforce(cfg, path, record["domains"])
    return put_request(cfg, path, record["id"], raw)


def receive_local_all(cfg, path, keys, out=print):
    """从原始交件目录对账，保留同号同摘要的既有处置。"""
    from .ledger import publish_pending
    publish_pending(cfg, path)
    folder = path / "requests"
    if not folder.exists() and not folder.is_symlink():
        return 0
    folder = relative_path(path, "requests", directory=True)
    with receipt_db(path) as db:
        seen = set() if db is None else {(row["id"], row["sha256"])
                                         for row in db.execute("SELECT id, sha256 FROM receipts")}
        issues = {} if db is None else {row["source"]: row["reason"] for row in db.execute(
            "SELECT source, reason FROM source_issues WHERE status='returned' AND commit_id=''")}
    count, failed = 0, 0
    for file in sorted(folder.glob("*.json")):
        identifier = file.stem
        source = "requests/" + file.name
        valid_id = None
        try:
            request_id(identifier)
            valid_id = identifier
            raw = read_file(cfg, file)
        except (ValueError, OSError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "本机请求文件无法读取"
            if issues.get(source) != reason:
                store_issue(path, source, "returned", reason, identifier=valid_id)
            out("本机收件待修正", source, reason)
            failed += 1
            continue
        digest = hashlib.sha256(raw).hexdigest()
        identity = (identifier, digest)
        if identity in seen and source not in issues:
            continue
        row = receive_record(cfg, path, identifier, raw, keys, source)
        if identity in seen:
            continue
        out(STATUS[row["status"]], row["id"], row["sha256"], source)
        count += 1
        failed += row["status"] == "returned"
    out(f"本机收件对账：新增记录 {count}，本次需修正 {failed}")
    return int(bool(failed))


def receive_one(cfg, path, identifier, keys):
    try:
        source = request_path(identifier)
    except ValueError as exc:
        store_issue(path, "本机请求 " + str(identifier), "returned", str(exc))
        raise
    try:
        raw = read_file(cfg, relative_path(path, *source.split("/")))
    except ValueError as exc:
        store_issue(path, source, "returned", str(exc), identifier=identifier)
        raise
    return receive_record(cfg, path, identifier, raw, keys, source)


def resolve(cfg, path, identifier, status, result, *, sha256=None, doc_ref=None, doc_path=None):
    request_id(identifier)
    result = string_field({"result": result}, "result")
    if status not in OUTCOMES:
        raise ValueError("未知处置状态")
    if (doc_ref or doc_path) and not (doc_ref and doc_path):
        raise ValueError("文档引用须同时给 --doc-ref 和 --doc-path")
    if status == "published" and not doc_ref:
        raise ValueError("回填已发布须给正式文档固定提交和路径")
    now = datetime.now(UTC).isoformat()
    with receipt_db(require_location(path), write=True) as db:
        if sha256:
            row = db.execute("SELECT * FROM receipts WHERE id=? AND sha256=?", (identifier, sha256)).fetchone()
        else:
            rows = db.execute("SELECT * FROM receipts WHERE id=?", (identifier,)).fetchall()
            if len(rows) > 1:
                raise ValueError("此请求号有多份收件，请用 --sha256 选择")
            row = rows[0] if rows else None
        if not row:
            raise ValueError("请先接收并核对请求原件")
        if row["record"] is None and status not in {"returned", "declined"}:
            raise ValueError("格式退回的材料需修正并重新收件")
        if row["status"] in {"published", "answered", "declined"}:
            existing = (row["status"], row["result"], row["doc_ref"], row["doc_path"])
            if existing != (status, result, doc_ref, doc_path):
                raise ValueError("已有终态回执；后续变化须使用新请求")
        else:
            db.execute("UPDATE receipts SET status=?,result=?,doc_ref=?,doc_path=?,"
                       "first_action=COALESCE(first_action,?),updated_at=? WHERE id=? AND sha256=?",
                       (status, result, doc_ref, doc_path, now, now, identifier, row["sha256"]))
    return row["sha256"]
