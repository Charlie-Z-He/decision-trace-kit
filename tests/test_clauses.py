"""正式条款一路：条款目录与转向、词表、标签、查表、结果校验、更正关系、合并排序、两路提交封装、
受管只采用本代结果、按来源 × 主次的事后统计。对应原 clause_catalog_test / clause_tags_test /
clause_lookup_test / clause_route_test 与 match_channel_test、reading_review_test 新增用例的行为。"""
import json
from pathlib import Path

from dtk import clause_route as cr
from dtk import clauses as cl
from dtk.dispatch import Match, init_root, obj
from dtk.handling import Handling
from dtk.matcher import FakeMatcher
from dtk.review import capture, render, split as review_split
from dtk.util import data, publish
from helpers import rid, write_jsonl
from test_catalog_dispatch import CatalogCase

A, B, OLD, C, D = ("rules/oven.md#rule-preheat", "rules/oven.md#rule-clean", "rules/oven.md#rule-preheat-old",
                   "rules/front.md#rule-cash", "rules/menu.md#rule-allergen")


def clause(anchor, domain, title, text, state="C", successors=()):
    return dict(anchor=anchor, domain=domain, title=title, scope="全店", state=state,
                points=[dict(state=state, text=text)], successors=list(successors))


def tag(tid, cls, name, syn=(), **kw):
    return dict(id=tid, **{"class": cls}, name=name, includes="算", excludes="不算", synonyms=list(syn), **kw)


class ClauseCase(CatalogCase):
    extra_config = {"clauses": {"dir": "clauses", "limits": {"must": 2, "maybe": 2}}}

    def setUp(self):
        super().setUp()
        self.cdir = self.base / "clauses"
        self.cdir.mkdir()
        write_jsonl(self.cdir / "clauses.jsonl", [
            clause(A, "bakery", "烤炉预热", "燃气烤炉开工前须预热十分钟"),
            clause(B, "bakery", "烤炉清洁", "每晚清理烤炉炉膛"),
            clause(OLD, "bakery", "烤炉预热（旧）", "预热五分钟", state="S", successors=[A]),
            clause(C, "front", "收银", "收银台收现金与扫码"),
            clause(D, "bakery", "过敏原标注", "所有面包标注过敏原"),
        ])
        self.vocab([tag("d.menu", "交付物", "菜单"), tag("d.manual", "交付物", "手册"),
                    tag("c.oven", "概念", "烤炉", ["炉子"], related=["c.clean"]), tag("c.clean", "概念", "清洁"),
                    tag("c.cash", "概念", "收银"), tag("m.kitchen", "模块或目录", "厨房文档", paths=["docs/kitchen/**"])])
        write_jsonl(self.cdir / "labels.jsonl", [
            dict(anchor=A, tags=["c.oven"], basis="预热十分钟"), dict(anchor=B, tags=["c.clean", "m.kitchen"], basis="清理烤炉"),
            dict(anchor=C, tags=["c.cash"], basis="收银台"), dict(anchor=D, tags=["d.menu"], basis="过敏原")])
        write_jsonl(self.cdir / "grades.jsonl", [dict(anchor=A, grade="主要", basis="会议", by="店长"),
                                                 dict(anchor=B, grade="次要", basis="会议", by="店长")])
        write_jsonl(self.cdir / "relations.jsonl", [])
        self.package = dict(self.package, topics=["烤炉预热"])

    def vocab(self, tags):
        (self.cdir / "vocabulary.json").write_text(json.dumps({"version": "t", "tags": tags}, ensure_ascii=False),
                                                   encoding="utf8")


class CatalogAndVocabularyTest(ClauseCase):
    def test_catalog_redirects_and_problems(self):
        rows, redirects, problems = cl.load_catalog(self.cdir)
        self.assertEqual(problems, [])
        self.assertNotIn(OLD, rows)
        self.assertEqual(redirects, {OLD: [A]})
        write_jsonl(self.cdir / "clauses.jsonl", [clause(A, "bakery", "x", "y"), clause(A, "bakery", "x", "y")])
        self.assertTrue(cl.load_catalog(self.cdir)[2])

    def test_vocabulary_checks(self):
        tags, problems = cl.load_vocabulary(self.cdir / "vocabulary.json", self.cfg.deliverables)
        self.assertEqual(problems, [])
        self.assertEqual({t["id"]: t.get("related") for t in tags}["c.clean"], ["c.oven"])  # 相关按无向边补全
        self.vocab([tag("d.menu", "交付物", "菜单"), tag("x.bad", "概念", "坏"), tag("c.a", "模块或目录", "错类")])
        _, problems = cl.load_vocabulary(self.cdir / "vocabulary.json", self.cfg.deliverables)
        joined = "；".join(problems)
        self.assertIn("标识格式不对：x.bad", joined)
        self.assertIn("标识前缀与类别不符：c.a", joined)
        self.assertIn("没有对应标签：manual", joined)
        self.assertEqual(cl.modules_for("docs/kitchen/oven.md", tags), ["m.kitchen"])

    def test_labels_must_quote_and_explain(self):
        rows, _, _ = cl.load_catalog(self.cdir)
        ids = {"c.oven"}
        write_jsonl(self.cdir / "labels.jsonl", [dict(anchor=A, tags=["c.oven"], basis="没说过的话"),
                                                 dict(anchor=B, tags=[], basis="清理烤炉"),
                                                 dict(anchor=C, tags=["c.nope"], basis="收银台")])
        _, problems = cl.load_labels(self.cdir / "labels.jsonl", rows, ids)
        joined = "；".join(problems)
        self.assertIn("依据须逐字出现", joined)
        self.assertIn("须写明词表不足", joined)
        self.assertIn("标签不在词表", joined)
        with self.assertRaises(ValueError):
            cl.snapshot(self.cfg)


class LookupTest(ClauseCase):
    def test_package_tags_and_refusal(self):
        snap = cl.snapshot(self.cfg)
        self.assertEqual(cl.package_tags(self.package, snap["vocab"]), (["c.oven"], "按主题文字匹配"))
        self.assertEqual(cl.package_tags(dict(self.package, tags=["c.cash"]), snap["vocab"])[1], "工作包登记")
        with self.assertRaises(ValueError) as ctx:
            cl.package_tags(dict(self.package, tags=["c.unknown"]), snap["vocab"])
        self.assertIn("不在词表", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            cl.package_tags(dict(self.package, topics=["换一盏台灯"]), snap["vocab"])
        self.assertIn("工作包须登记至少一个词表标签", str(ctx.exception))
        with self.assertRaises(ValueError):
            cl.package_tags(dict(self.package, tags=["d.menu"]), snap["vocab"])  # 只有交付物标签也不行

    def test_query_ranks_and_standing(self):
        snap = cl.snapshot(self.cfg)
        res, ranked, listed, tags, source, cov = cl.lookup(self.cfg, dict(self.package, paths=["docs/kitchen/a.md"]), snap)
        self.assertEqual([e["anchor"] for e in res["must"]], [A])      # must 须有直接概念命中
        self.assertEqual(res["standing"], [D])                           # 常驻条款另列，不占名额
        self.assertIn(B, [e["anchor"] for e in res["maybe"]])            # 模块命中与一跳相关进 maybe
        self.assertNotIn(C, listed)
        self.assertEqual(set(listed), {A, B, D})
        self.assertEqual(cov["count"], 0)


class RouteTest(ClauseCase):
    def manifest(self, folder):
        sig = cr.prepare(self.cfg, self.package, folder, {}, None)
        return sig, cr.load_manifest(sig)

    def test_request_is_stable_and_validated(self):
        sig, manifest = self.manifest(self.base / "r1")
        again, _ = self.manifest(self.base / "r2")
        self.assertEqual(sig["clause_request_sha256"], again["clause_request_sha256"])  # 字节只依赖内容
        text = Path(sig["clause_request"]).read_text(encoding="utf8")
        self.assertIn("rule-preheat\tbakery\t烤炉预热", text)
        self.assertEqual(cr.validate(None, manifest)["status"], "缺结果")
        self.assertEqual(cr.validate(b"not json", manifest)["status"], "拒收")
        self.assertEqual(cr.validate(data({"must": []}), manifest)["status"], "拒收")
        self.assertEqual(cr.validate(data({"must": ["x"], "maybe": []}), manifest)["reason"], "全部编号无效")
        state = cr.validate(data({"must": ["rule-preheat", B, "rules/other.md#rule-clean", "rule-preheat-old"],
                                  "maybe": [D, "rule-clean"]}), manifest)
        self.assertEqual(state["status"], "收下")
        self.assertEqual(state["must"], [A, B])                          # 短号、完整锚都认；截断到上限 2
        reasons = [i["reason"] for i in state["invalid"]]
        self.assertTrue(any(r.startswith("疑似抄写错误") for r in reasons))
        self.assertEqual(state["redirected"][0]["to"], [A])              # 旧锚按登记转向
        self.assertEqual([d["value"] for d in state["duplicates"]], [A, B])
        self.assertEqual(state["maybe"], [D])

    def test_relations_and_merge_order(self):
        receipt = rid(3)
        write_jsonl(self.cdir / "relations.jsonl", [
            dict(old=A, new=receipt, kind="narrow", scope="仅燃气炉", basis="同意改为六点半出炉", by="店长", date="2030-01-01"),
            dict(old=B, new=receipt, kind="replace", scope="", basis="没说过", by="店长", date="2030-01-01"),
            dict(old=OLD, new=receipt, kind="replace", scope="", basis="同意", by="店长", date="2030-01-01")])
        cat = self.cfg
        from dtk.catalog import Catalog
        sources = Catalog(cat, self.base / "t").sources
        sig = cr.prepare(self.cfg, self.package, self.base / "r", sources, None)
        manifest = cr.load_manifest(sig)
        self.assertEqual(len(manifest["relations"]), 1)
        problems = "；".join(manifest["relation_problems"])
        self.assertIn("逐字片段", problems)
        self.assertIn("请把关系挪到后继", problems)
        state = cr.validate(data({"must": [A, B], "maybe": []}), manifest)
        # 近期裁定的主次取收件原件标题上的标记（rid(1) 的标题没有标记），不取附件里的标题。
        attachment = dict(required_reading=[dict(anchor=rid(1), title="【次要】附件里的标题", reviewed_fragments=["x"])],
                          reference_titles=[], selection={})
        merged = cr.merge(self.cfg, attachment, state, manifest, sources, 1)
        order = [(e["origin"], e["grade"], e["anchor"]) for e in merged["required_reading"]]
        self.assertEqual(order, [("正式条款", "主要", A), ("近期裁定", "未分级", rid(1)),
                                 ("近期裁定", "未分级", receipt), ("正式条款", "次要", B)])
        self.assertIn("适用范围已被收件收窄", merged["required_reading"][0]["relation_notes"][0])
        self.assertEqual(merged["relation_ids"], [receipt])
        self.assertTrue(merged["first_screen"].startswith("必读共 4 条（近期裁定 2、正式条款 2），本页 4 条。"))
        self.assertEqual(cr.ungraded(merged), [])
        failed = cr.merge(self.cfg, dict(required_reading=[], reference_titles=[], selection={}),
                          dict(status="拒收", reason="坏"), manifest, sources, 2)
        self.assertEqual(failed["clause_selection"]["lookup"]["read"], "未读")
        self.assertIn("正式条款匹配待办", failed["first_screen"])

    def test_receipt_grade_and_envelope(self):
        self.assertEqual(cr.receipt_grade(self.cfg, "【主要】甲"), "主要")
        self.assertEqual(cr.receipt_grade(self.cfg, "  【次要】乙"), "次要")
        self.assertEqual(cr.receipt_grade(self.cfg, "丙【主要】"), "未分级")
        self.assertEqual(cr.split(cr.pack(b"r", None)), (b"r", None))
        self.assertEqual(cr.split(cr.pack(None, b"not json")), (None, b"not json"))
        self.assertEqual(cr.split(b'{"must":[]}'), (b'{"must":[]}', None))   # 没有封装的整份视为近期裁定一路
        with self.assertRaises(ValueError):
            cr.split(data({"format": cr.SUBMIT_FORMAT, "other": "x"}))
        with self.assertRaises(ValueError):
            cr.pack()


class DispatchTwoRoutesTest(ClauseCase):
    def order(self, root, name, handling=None, **pack):
        job = root / "jobs" / name
        publish(job / "draft.json", data(dict(sequence=1, envelope=dict(id=name, task="M01", line="l", instruction="做事。"))))
        publish(job / "package.json", data(dict(self.package, id=name, **pack)))
        return Match(self.cfg, root, name, handling=handling)

    def test_no_tags_refused_before_any_file(self):
        root = init_root(self.base / "dispatch")
        m = self.order(root, "n1", topics=["换一盏台灯"])
        with self.assertRaises(ValueError):
            m.start(1)
        self.assertFalse((m.job / "run-1").exists())

    def test_managed_adopts_only_this_generation(self):
        root = init_root(self.base / "dispatch")
        h = Handling(root / "h.sqlite3", "sec", ["backup"])
        m = self.order(root, "g1", handling=h)
        sig = m.start(1)
        self.assertEqual(h.clause_digest(("g1", 1)), sig["clause_request_sha256"])
        key, digest = ("g1", 1), sig["request_sha256"]
        gen = h.claim(key, "sec", digest)["generation"]
        # 匹配器在结果路径留下的文件（例如接管前遗留）不会被采用：本代只交了近期裁定一路。
        FakeMatcher(must_min=2, maybe_min=1).run(sig["clause_request"], sig["clause_result"])
        FakeMatcher(must_min=2, maybe_min=1).run(sig["request"], self.base / "res.json")
        self.assertTrue(h.submit(key, "sec", digest, gen, (self.base / "res.json").read_bytes())["adopted"])
        retry = m.finish(1, accepted=h.result(key))
        self.assertEqual(retry["routes"], ["正式条款"])                  # 未交的一路按缺件重跑
        self.assertEqual(obj(m.job / "clauses-1.json")["status"], "缺结果")
        self.assertTrue((m.job / "adopted-1").is_dir())

    def test_clause_bytes_bound_once(self):
        root = init_root(self.base / "dispatch")
        h = Handling(root / "h.sqlite3", "sec", ["backup"])
        m = self.order(root, "g2", handling=h)
        sig = m.start(1)
        other = self.base / "other.txt"
        other.write_bytes(b"x\n")
        from dtk.util import sha
        with self.assertRaises(ValueError):
            h.register(dict(sig, clause_request=str(other), clause_request_sha256=sha(b"x\n")), "l")


class ReviewOriginGradeTest(ClauseCase):
    def test_capture_and_table_split(self):
        root = init_root(self.base / "dispatch")
        job = root / "jobs" / "v1"
        publish(job / "draft.json", data(dict(sequence=1, envelope=dict(id="v1", task="M01", line="l", instruction="做事。"))))
        publish(job / "package.json", data(dict(self.package, id="v1")))
        m = Match(self.cfg, root, "v1")
        m.start(1)
        bundle = m.run_matcher(1, FakeMatcher(must_min=2, maybe_min=1))
        sealed = m.seal()
        attachment = obj(bundle["file"])
        must = [[r["anchor"], "用上了"] for r in attachment["required_reading"]]
        self.assertIn(A, [x[0] for x in must])
        env = obj(sealed["file"])["envelope"]
        row = capture(env, dict(id="rep", final=True, relevance=dict(must=must, missing=[C])), [root])
        origins = {i["anchor"]: (i["origin"], i["grade"], i["source"]) for i in row["items"]}
        self.assertEqual(origins[A], ("正式条款", "主要", "秘书"))
        row["received"] = "2030-01-07T00:00:00+00:00"
        groups = review_split([row])
        self.assertIn(("正式条款", "主要"), groups)
        text = render([row])
        for heading in ("## 按来源与主次合计", "## 逐单按来源与主次", "## 缺件按来源"):
            self.assertIn(heading, text)


class ProjectHooksTest(ClauseCase):
    """供已有项目沿用原有对外行为的接缝：称呼、清单格式、缺表报告、项目自己的路径换算与词表提示。"""
    extra_config = {"clauses": {"dir": "clauses", "label": "老条款", "manifest_schema": "legacy-v1",
                                "manifest_limits": False}}

    def test_hooks(self):
        snap = cl.snapshot(self.cfg)
        snap.update(vocab_hint="项目词表说明", path_modules=lambda path, vocab: ["m.kitchen"] if path == "k" else [],
                    relations_path=self.base / "missing.jsonl", relations_required=True)
        with self.assertRaises(ValueError) as ctx:
            cr.check_tags(self.cfg, dict(self.package, topics=["无关"]), snap)
        self.assertIn("词表：项目词表说明", str(ctx.exception))
        sig = cr.prepare(self.cfg, dict(self.package, paths=["k"]), self.base / "r", {}, snap)
        manifest = cr.load_manifest(sig, "老条款")
        self.assertEqual(manifest["schema"], "legacy-v1")
        self.assertNotIn("limits", manifest)
        self.assertEqual(manifest["modules"], ["m.kitchen"])
        self.assertTrue(manifest["relation_problems"][0].startswith("缺少更正关系表 "))
        failed = cr.merge(self.cfg, dict(required_reading=[], reference_titles=[], selection={}),
                          dict(status="缺结果"), manifest, {}, 2)
        self.assertIn("老条款一路未得到有效结果", failed["first_screen"])
        many = cr.validate(data({"must": [A, B, D], "maybe": []}), manifest)
        self.assertEqual(len(many["must"]), 3)                           # 清单不记上限时按默认 12
