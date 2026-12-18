"""命令行入口：python -m dtk --config <项目配置> <命令> ...

各命令的用途与参数见 docs/zh-CN/integration-guide.md。
"""
import argparse
from datetime import datetime, timezone
import json
import os
import sys
from pathlib import Path

from . import config as configuration
from .util import atomic, encode, read_json, records


def out(value, path=None):
    if path:
        atomic(path, encode(value))
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2))


def instant(value):
    from .ledger import instant as parse
    return parse(value)


# ---------- 收件 ----------

def cmd_submit(cfg, a):
    from . import intake
    target = intake.submit_raw(cfg, intake.submitted_bytes(a), a.handoff_dir)
    print("已交本机请求", target)
    print("交件只进入待核队列，效力依正式裁决和语义复核。")


def cmd_receive(cfg, a):
    from . import intake
    keys = intake.rule_keys(cfg)
    path = intake.require_location(intake.location(cfg, a.handoff_dir))
    if a.all_local:
        if intake.receive_local_all(cfg, path, keys):
            raise ValueError("本机有退回或不可读项；其他有效件已入账")
        return
    if not a.id:
        raise ValueError("请给 --id 或 --all-local")
    row = intake.receive_one(cfg, path, a.id, keys)
    print(intake.STATUS[row["status"]], row["id"], row["sha256"], row["source"])
    if row["status"] == "returned":
        raise ValueError(row["reason"] or "退回待修正")


def cmd_resolve(cfg, a):
    from . import intake
    path = intake.location(cfg, a.handoff_dir)
    digest = intake.resolve(cfg, path, a.id, a.status, a.result, sha256=a.sha256, doc_ref=a.doc_ref, doc_path=a.doc_path)
    print(intake.STATUS[a.status], a.id, digest)


def cmd_pending(cfg, a):
    from . import intake
    rows = intake.queue_items(cfg, intake.location(cfg, a.handoff_dir), domain=a.domain, line=a.line,
                              all_status=a.all, keys=intake.rule_keys(cfg))
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for item in rows:
        intake.show_item(item)
    if not rows:
        print("没有符合条件的收件")


def cmd_witness(cfg, a):
    from . import intake
    for identifier, witness in intake.witness_check(cfg, a.witnessed, a.request_id or [], a.line, a.handoff_dir):
        print("亲见答复请求已核", identifier, "亲见者", json.dumps(witness, ensure_ascii=False))


# ---------- 台账 ----------

def cmd_ledger(cfg, a):
    from . import intake, ledger
    path = intake.require_location(intake.location(cfg, a.handoff_dir))
    if a.action == "rebuild":
        ledger.rebuild(cfg, path)
    out(ledger.inspect(cfg, path, a.as_of), a.out)


def cmd_gate(cfg, a):
    from . import intake, ledger
    path = intake.location(cfg, a.handoff_dir)
    report = ledger.gate_report(cfg, path if path and path.exists() else None, a.as_of)
    out(report, a.out)
    if a.domain:
        ledger.enforce(cfg, path, a.domain, now=a.as_of)


def cmd_relations(cfg, a):
    from .relations import check_file
    n, digest = check_file(cfg, a.check, a.emit)
    print(f"已核 {n} 条，SHA-256 {digest}")


# ---------- 范围与目录 ----------

def cmd_sync(cfg, a):
    from .sync import sync_pending
    print("已编入 pending.jsonl", sync_pending(cfg, a.handoff_dir), "件")


def cmd_scope(cfg, a):
    from . import intake
    from .scope import brief_text, connect, fragment, lookup
    store = intake.location(cfg, a.handoff_dir)
    with connect(cfg, store) as db:
        if a.fragment:
            print(json.dumps(fragment(db, a.fragment), ensure_ascii=False))
            return
        if a.observe:
            from .scope import observe
            n = observe(db, a.task, a.repo, a.base, a.head, a.observe)
            print("已记曾参考", n, "条")
            return
        deliverable = a.deliverable or cfg.deliverable_for(a.task)
        page = cfg["matching"]["page"]
        result = lookup(db, deliverable, a.path, a.topic, a.page, a.history, task=a.task, page_size=page)
        if a.since:
            old = read_json(a.since)
            if old["kind"] != result["kind"]:
                raise ValueError("上次查询的交付物不同")
            result["added"] = sorted(set(result["all_ids"]) - set(old["all_ids"]))
            result["withdrawn"] = sorted(set(old["all_ids"]) - set(result["all_ids"]))
            if not a.json:
                print("新增", *result["added"], "退出本次范围", *result["withdrawn"])
                return
        if a.pending:
            for lead in result["pending_leads"]:
                print(lead["status"], lead["anchor"], lead["subject"], lead["question"])
            for domain in result["domains"]:
                for key, in db.execute("SELECT id FROM pending WHERE domain=? ORDER BY id", (domain,)):
                    print(domain, key)
        elif a.json:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        else:
            print(brief_text(result, page))


def cmd_score(cfg, a):
    from .score import score_scope
    groups, report = score_scope(cfg, a.inputs, a.answers)
    atomic(a.out, json.dumps({"groups": groups, "packages": report}, ensure_ascii=False, indent=2).encode())
    print(json.dumps(groups, ensure_ascii=False))


def cmd_match(cfg, a):
    """离线批量试验：prepare 写请求；replay 收已有结果生成附件；score 用显式答案评分。"""
    from .catalog import Catalog, process, score_package, trial_dir
    cat = Catalog(cfg, trial_dir(a.trial, a.action == "prepare"), a.receipts, a.receipt_relations)
    if a.action == "prepare":
        cat.export()
    if a.action == "score" and not a.answers:
        raise ValueError("评分须显式提供答案文件")
    answers = {r["id"]: r for r in records(a.answers)} if a.answers else {}
    totals = {}
    seen = scored = 0
    for p in records(a.packages):
        seen += 1
        if a.action == "score":
            state = score_package(cat, p, a.import_results, answers.get(p["id"]))
            if state.get("scored"):
                scored += 1
                for key in ("must_recall", "must_outside", "both_recall"):
                    pair = totals.setdefault(key, [0, 0])
                    for i, value in enumerate(state["evaluation"]["tiers"][key]):
                        pair[i] += value
        else:
            state = process(cat, p, a.import_results)
        print(json.dumps(state, ensure_ascii=False))
    if a.action == "score":
        print(json.dumps(dict(packages=seen, scored=scored, totals=totals), ensure_ascii=False), file=sys.stderr)


# ---------- 派工 ----------

def cmd_dispatch(cfg, a):
    from .dispatch import Match, init_root
    if a.action == "init":
        print(init_root(a.root))
        return
    if a.action == "read-back":
        from .review import read_back
        print(json.dumps(read_back(a.dispatch, a.evidence_root or [], a.out), ensure_ascii=False))
        return
    handling = None
    if cfg["handling"]["secretary"] is not None:
        from .handling import Handling
        handling = Handling.from_config(cfg, a.root)
    if a.action == "status":
        if handling is None:
            raise ValueError("未登记 handling.secretary，没有办理库")
        print(json.dumps(handling.status(a.order), ensure_ascii=False))
        return
    if not a.order:
        raise ValueError("办理单件需要 --order")
    m = Match(cfg, a.root, a.order, handling=handling)
    if a.action == "verify":
        if handling is None:
            raise ValueError("未登记 handling.secretary，没有封单登记")
        env = json.loads(Path(a.dispatch or m.job / "dispatch.json").read_bytes())["envelope"]
        result = handling.verify_dispatch(env, a.evidence_root or [str(m.root)])
    elif handling is not None and a.action in ("claim", "takeover", "submit"):
        key = (a.order, a.attempt)
        digest = json.loads(m.signal(a.attempt).read_bytes())["request_sha256"]
        actor = a.actor or (handling.secretary if a.action == "claim" else None)
        if a.action == "claim":
            result = handling.claim(key, actor, digest)
        elif a.action == "takeover":
            result = handling.takeover(key, actor, digest, a.reason)
        else:
            if not a.result and not a.clause_result:
                raise ValueError("须提交至少一路结果（--result 和/或 --clause-result）")
            receipt = handling.submit(key, actor, digest, a.generation,
                                      a.result.read_bytes() if a.result else None,
                                      clause_payload=a.clause_result.read_bytes() if a.clause_result else None)
            result = receipt | ({"projection": m.finish(a.attempt, accepted=handling.result(key))}
                                if receipt["adopted"] else {})
    elif handling is not None and a.action == "finish":
        result = m.finish(a.attempt, accepted=handling.result((a.order, a.attempt)))
    elif a.action == "seal":
        result = m.seal()
    elif a.action == "tick":
        result = m.tick(a.attempt, a.timeout)
    elif a.action == "run-matcher":
        from .matcher import from_spec
        result = m.run_matcher(a.attempt, from_spec(a.matcher), a.actor)
    elif a.action == "start":
        result = m.start(a.attempt)
    elif a.action in ("takeover", "submit"):
        raise ValueError("未登记 handling.secretary，不支持 " + a.action)
    else:
        result = getattr(m, a.action)(a.attempt)
    print(json.dumps(result, ensure_ascii=False))


def cmd_clauses(cfg, a):
    from . import clauses
    from .catalog import Catalog
    if not clauses.enabled(cfg):
        raise ValueError("配置未设 clauses.dir，没有启用正式条款一路")
    if a.action == "check":
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            sources = Catalog(cfg, tmp).sources
        result = clauses.check(cfg, sources)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        if result["relation_problems"]:
            sys.exit(1)
        return
    pack = json.loads(Path(a.package).read_bytes())
    snap = clauses.snapshot(cfg)
    res, ranked, listed, tags, source, cov = clauses.lookup(cfg, pack, snap)
    print(json.dumps(dict(package_tags=tags, tag_source=source, offered=len(listed), standing=res["standing"],
                          must=[e["anchor"] for e in res["must"]], maybe=[e["anchor"] for e in res["maybe"]],
                          beyond_top=len(ranked[cfg["clauses"]["top"]:]), uncovered=cov["by_domain"]),
                     ensure_ascii=False, indent=1))


def cmd_review(cfg, a):
    from . import review
    if a.action == "receive":
        roots = a.evidence_root or []
        print(json.dumps(review.receive(a.db, a.dispatch, a.report, roots, a.received_at), ensure_ascii=False))
    else:
        print("已汇总最终回报", review.project(a.db, a.out), "单")


# ---------- 其它 ----------

def cmd_orphans(cfg, a):
    from .orphans import inventory
    folder = cfg.obligations_dir
    spec = next((s for s in records(folder / "inventory.jsonl") if s["deliverable"] == a.deliverable), None)
    if spec is None:
        raise ValueError("inventory.jsonl 未登记该交付物")
    repo = Path(spec["root"]) if Path(spec["root"]).is_absolute() else cfg.base / spec["root"]
    result = inventory(a.deliverable, a.commit, repo, spec, records(folder / "module-dispositions.jsonl"),
                       records(folder / "edge-resolutions.jsonl"), use_markdown_it=not a.stdlib_markdown)
    out(result, a.out)


def cmd_search(cfg, a):
    from .search import search_results
    if not 1 <= a.limit <= 20:
        raise ValueError("--limit 须为 1–20")
    hits, history = search_results(cfg, a.query, domain=a.domain, include_history=a.include_history,
                                   literal=a.literal, limit=a.limit)
    print(json.dumps({"results": hits, "historySuggestions": history}, ensure_ascii=False, indent=2))


def weights_arg(value):
    """--weights：JSON 文本，或 @文件。"""
    if not value:
        return None
    text = Path(value[1:]).read_text(encoding="utf-8") if value.startswith("@") else value
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("--weights 须为 JSON 对象")
    return data


def cmd_fulltext(cfg, a):
    from . import fulltext
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")   # 查询结果常含中文；Windows 控制台默认编码会出错
    if a.action == "build":
        out(fulltext.build(cfg, a.out, incremental=a.incremental))
    elif a.action == "query":
        text = " ".join(a.text or [])
        if not text.strip():
            raise ValueError("请给查询文本")
        idx = fulltext.load_or_build(cfg, a.index, notice=lambda m: print(m, file=sys.stderr))
        result = fulltext.query(idx, text, limit=a.limit, extra=a.extra, exclude=a.exclude, weights=weights_arg(a.weights))
        if a.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            for i, r in enumerate(result["results"], 1):
                mark = "（已取代→" + "、".join(x["key"] for x in r["successors"]) + "）" if r["superseded"] else ""
                print(f"{i}. {r['path']} ｜{r['authority']}{mark} ｜{r['why']}")
    elif a.action == "serve":
        if not a.port_file:
            raise ValueError("serve 须给 --port-file")
        fulltext.serve(cfg, a.port_file, log=a.log)
    elif a.action == "expand":
        jobs = read_json(a.jobs)
        result = fulltext.expand(cfg, jobs, matcher_spec=a.matcher, workdir=a.workdir, weights=weights_arg(a.weights))
        out(result, a.out)


def cmd_brief(cfg, a):
    from .brief import compact
    package = read_json(a.package) if a.package else None
    print(compact(cfg, a.task, a.line, package, a.handoff_dir, gate=not a.no_gate))


def parser():
    p = argparse.ArgumentParser(prog="dtk", description="决策留痕与派工前匹配工具包")
    p.add_argument("--config", default=os.environ.get("DTK_CONFIG", "dtk.json"), help="项目配置文件，默认 ./dtk.json 或 DTK_CONFIG")
    sub = p.add_subparsers(dest="command", required=True)

    def handoff(c):
        c.add_argument("--handoff-dir", help="外置交接目录；默认取配置 paths.handoff 或 DTK_HANDOFF_DIR")

    c = sub.add_parser("submit", help="校验并交一份收件（ruling/question/fix/lookup）")
    c.add_argument("--request", help="导入完整 UTF-8 JSON，不能与按字段生成并用")
    c.add_argument("--type", choices=("ruling", "question", "fix", "lookup"))
    c.add_argument("--line", help="来件线别（小写英文键，可用连字符）")
    c.add_argument("--domain", action="append", help="相关领域，可重复")
    c.add_argument("--subject")
    c.add_argument("--description")
    c.add_argument("--witness", help="ruling 的亲见者")
    c.add_argument("--session", help="ruling 问答所在会话（自定标识）")
    c.add_argument("--question", help="问题原话")
    c.add_argument("--answer", help="用户答复原话")
    c.add_argument("--ruling-kind", choices=("major", "minor", "open"))
    c.add_argument("--review-at", help="未决条目的带时区回看时刻")
    c.add_argument("--trigger", help="未决条目的具名触发事件")
    c.add_argument("--resolves", help="本裁定解除的未决收件号")
    c.add_argument("--receipt-relation", choices=("new", "replace", "narrow", "supplement"))
    c.add_argument("--related-receipt", action="append", help="旧收件号，可重复")
    c.add_argument("--relation-scope", help="局部改用的适用范围")
    c.add_argument("--confirm-new", action="store_true", default=None)
    c.add_argument("--relation", choices=("new", "confirm", "supplement", "modify", "unclassified"))
    c.add_argument("--rule", action="append", help="既有裁决清单键，可重复")
    c.add_argument("--priority", choices=("normal", "urgent"))
    handoff(c)
    c.set_defaults(run=cmd_submit)

    c = sub.add_parser("receive", help="从交接目录接件入账")
    c.add_argument("--id")
    c.add_argument("--all-local", action="store_true")
    handoff(c)
    c.set_defaults(run=cmd_receive)

    c = sub.add_parser("resolve", help="回填处置结果")
    c.add_argument("--id", required=True)
    c.add_argument("--sha256")
    c.add_argument("--status", required=True, choices=("reviewing", "published", "answered", "returned", "declined"))
    c.add_argument("--result", required=True)
    c.add_argument("--doc-ref")
    c.add_argument("--doc-path")
    handoff(c)
    c.set_defaults(run=cmd_resolve)

    c = sub.add_parser("pending", help="待并入、退回、紧急与过期收件")
    c.add_argument("--domain")
    c.add_argument("--line")
    c.add_argument("--all", action="store_true")
    c.add_argument("--json", action="store_true")
    handoff(c)
    c.set_defaults(run=cmd_pending)

    c = sub.add_parser("witness-check", help="亲见门禁：亲见了用户答复须已交对应 ruling")
    c.add_argument("--witnessed", required=True, choices=("yes", "no"))
    c.add_argument("--request-id", action="append")
    c.add_argument("--line")
    handoff(c)
    c.set_defaults(run=cmd_witness)

    now = datetime.now(timezone.utc)
    c = sub.add_parser("ledger", help="待拆台账对账（check 只读；rebuild 只补缺行）")
    c.add_argument("action", choices=("check", "rebuild"))
    c.add_argument("--as-of", type=instant, default=now)
    c.add_argument("--out", type=Path)
    handoff(c)
    c.set_defaults(run=cmd_ledger)

    c = sub.add_parser("gate", help="门禁报告；给 --domain 时按拦截开关实际检查")
    c.add_argument("--as-of", type=instant, default=now)
    c.add_argument("--domain", action="append")
    c.add_argument("--out", type=Path)
    handoff(c)
    c.set_defaults(run=cmd_gate)

    c = sub.add_parser("relations", help="校验原件沿革登记")
    c.add_argument("--check", type=Path, required=True)
    c.add_argument("--emit", type=Path)
    c.set_defaults(run=cmd_relations)

    c = sub.add_parser("sync", help="把已收 ruling 机械编入 pending.jsonl")
    handoff(c)
    c.set_defaults(run=cmd_sync)

    c = sub.add_parser("scope", help="按交付物、路径、话题查现行原话片段")
    c.add_argument("--deliverable")
    c.add_argument("--task")
    c.add_argument("--path", action="append", default=[])
    c.add_argument("--topic", action="append", default=[])
    c.add_argument("--page", type=int, default=1)
    c.add_argument("--since", type=Path)
    c.add_argument("--history", action="store_true")
    c.add_argument("--pending", action="store_true")
    c.add_argument("--json", action="store_true")
    c.add_argument("--fragment")
    c.add_argument("--observe", action="append", help="收尾回填：原件号，可重复；需 --task --repo --base --head")
    c.add_argument("--repo")
    c.add_argument("--base")
    c.add_argument("--head")
    handoff(c)
    c.set_defaults(run=cmd_scope)

    c = sub.add_parser("score", help="用显式答案给范围索引评分")
    for name in ("inputs", "answers", "out"):
        c.add_argument("--" + name, required=True, type=Path)
    c.set_defaults(run=cmd_score)

    c = sub.add_parser("match", help="离线批量匹配试验（prepare/replay/score）")
    c.add_argument("action", choices=("prepare", "replay", "score"))
    c.add_argument("--trial", type=Path, required=True)
    c.add_argument("--packages", type=Path, required=True)
    c.add_argument("--answers", type=Path)
    c.add_argument("--receipts", type=Path)
    c.add_argument("--receipt-relations", type=Path)
    c.add_argument("--import-results", type=Path)
    c.set_defaults(run=cmd_match)

    c = sub.add_parser("dispatch", help="派工前匹配：init/start/claim/takeover/submit/tick/finish/seal/"
                                        "verify/read-back/status/run-matcher")
    c.add_argument("action", choices=("init", "start", "claim", "takeover", "submit", "tick", "finish", "seal",
                                      "verify", "read-back", "status", "run-matcher"))
    c.add_argument("--root", type=Path, required=True)
    c.add_argument("--order")
    c.add_argument("--attempt", type=int, choices=(1, 2), default=1)
    c.add_argument("--timeout", type=int)
    c.add_argument("--matcher", default="fake", help="fake 或 command:<命令模板，含 {request} {result}>")
    c.add_argument("--actor", help="办理登记模式：承办人")
    c.add_argument("--reason", default="", help="takeover：接管原因")
    c.add_argument("--generation", type=int, default=0, help="submit：领取时拿到的代次")
    c.add_argument("--result", type=Path, help="submit：近期裁定一路本代结果文件")
    c.add_argument("--clause-result", type=Path, help="submit：正式条款一路本代结果文件（与 --result 同一次提交）")
    c.add_argument("--dispatch", type=Path, help="verify/read-back：最终派工单")
    c.add_argument("--evidence-root", action="append", help="verify/read-back：允许的附件目录，可重复")
    c.add_argument("--out", type=Path, help="read-back：读回回执路径")
    c.set_defaults(run=cmd_dispatch)

    c = sub.add_parser("clauses", help="正式条款一路：check 校验条款数据与更正关系；preview 看工作包查表结果")
    c.add_argument("action", choices=("check", "preview"))
    c.add_argument("--package", type=Path, help="preview：工作包 JSON")
    c.set_defaults(run=cmd_clauses)

    c = sub.add_parser("review", help="事后相关性：receive 入账；table 出统计表")
    c.add_argument("action", choices=("receive", "table"))
    c.add_argument("--db", type=Path, required=True)
    c.add_argument("--dispatch", type=Path)
    c.add_argument("--report", type=Path)
    c.add_argument("--evidence-root", action="append", help="允许的附件目录，可重复")
    c.add_argument("--received-at")
    c.add_argument("--out", type=Path)
    c.set_defaults(run=cmd_review)

    c = sub.add_parser("orphans", help="固定提交上的孤儿模块与文档清单")
    c.add_argument("--deliverable", required=True)
    c.add_argument("--commit", required=True)
    c.add_argument("--stdlib-markdown", action="store_true", help="强制用标准库 Markdown 回退解析")
    c.add_argument("--out", type=Path)
    c.set_defaults(run=cmd_orphans)

    c = sub.add_parser("search", help="按问法查裁决清单")
    c.add_argument("query")
    c.add_argument("--domain")
    c.add_argument("--include-history", action="store_true")
    c.add_argument("--literal", action="store_true")
    c.add_argument("--limit", type=int, default=5)
    c.set_defaults(run=cmd_search)

    c = sub.add_parser("fulltext", help="全文小节检索（search 的扩展）：build 建索引；query 查；serve 常驻；expand 模型扩词后再查")
    c.add_argument("action", choices=["build", "query", "serve", "expand"])
    c.add_argument("text", nargs="*", help="query 的查询文本")
    c.add_argument("--json", action="store_true")
    c.add_argument("--incremental", action="store_true", help="build：只重切改动的文件（与全量结果一致）")
    c.add_argument("--limit", "-n", type=int, default=None)
    c.add_argument("--extra", action="append", default=[], help="附加检索词（可多次）")
    c.add_argument("--exclude", action="append", default=[], help="排除的出处路径（可多次）")
    c.add_argument("--index", type=Path, help="索引文件；默认取配置 fulltext.index")
    c.add_argument("--weights", help="本次覆盖排名参数（JSON 或 @文件）：authority{级:权重}、aggregate{second,rest}、"
                                     "hop、hop_from、superseded_weight、low_score、alias_share、name_boost、scope")
    c.add_argument("--port-file", type=Path, help="serve：写入端口与令牌的文件")
    c.add_argument("--log", type=Path, help="serve：日志文件")
    c.add_argument("--jobs", type=Path, help="expand：[{id,text,exclude?}] 的 JSON 文件")
    c.add_argument("--matcher", help="expand：匹配器（command:<模板>）；默认取配置 fulltext.expand.matcher")
    c.add_argument("--workdir", type=Path, help="expand：请求与结果文件目录")
    c.add_argument("--out", type=Path)
    c.set_defaults(run=cmd_fulltext)

    c = sub.add_parser("brief", help="有上限的开工简报")
    c.add_argument("--task", required=True)
    c.add_argument("--line")
    c.add_argument("--package", type=Path)
    c.add_argument("--no-gate", action="store_true")
    handoff(c)
    c.set_defaults(run=cmd_brief)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    cfg = configuration.load(args.config)
    try:
        args.run(cfg, args)
    except ValueError as exc:
        print("错误：" + str(exc), file=sys.stderr)
        return 1
    return 0
