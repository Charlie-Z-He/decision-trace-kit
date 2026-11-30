"""事后相关性、孤儿检查、裁决清单检索、开工简报、配置。"""
import json
import subprocess
import unittest

from dtk import config as configuration
from dtk.brief import compact
from dtk.orphans import doc_edges, inventory
from dtk.review import LABELS, render, validate
from dtk.search import search_results
from helpers import ProjectCase, write_jsonl


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.c = [f"20300101T000000Z-fixture-{n:08x}" for n in range(3)]
        self.bundle = dict(required_reading=[{"anchor": self.a}], reference_titles=[{"anchor": self.b}])

    def test_complete_once(self):
        base = dict(must=[[self.a, LABELS[0]]], missing=[])
        self.assertEqual(validate(base, self.bundle), ({self.a: LABELS[0]}, [], []))
        for bad in ({"must": []}, {"must": [*base["must"], *base["must"]]},
                    {"must": [[self.a, "同意"]]}, {"must": [[self.c, LABELS[0]]]},
                    {"missing": [self.a]}, {"maybe_used": [self.a]}, {"maybe_used": [self.c]},
                    {"missing": [self.c, self.c]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(base | bad, self.bundle)
        self.assertEqual(validate(base | {"maybe_used": [self.b], "missing": [self.c]}, self.bundle)[1:], ([self.b], [self.c]))

    def test_zero_and_multiweek(self):
        def row(order, day, items, missing):
            return dict(task="T", domain="test", order=order, prompt="v4", catalog="fixed", model="model",
                        items=[dict(anchor=str(i), label=v, source="脚本") for i, v in enumerate(items)],
                        maybe_used=[], missing=missing, received=day)
        out = render([row("a", "2030-01-06", [], []), row("b", "2030-01-13", [LABELS[0]], [self.c]),
                      row("c", "2030-01-20", [LABELS[2], LABELS[2]], [self.c])])
        for text in ("0/0（无必读）", "1/3（33.3%）", "2/2（100.0%）", "+100.0", self.c + "|2|b、c"):
            self.assertIn(text, out)


class OrphanTest(ProjectCase):
    def test_document_edges_both_parsers(self):
        files = {"a(b).md", "x y.md", "public/helper.js"}
        body = "[A](a(b).md)[B][b] [缺](gone.md)\n\n[b]: <x y.md>\n\n`[例](fake.md)`\n\n```\n[围栏](fence.md)\n```"
        for use in (True, False):
            with self.subTest(markdown_it=use):
                edges, holes, broken = doc_edges("README.md", body, files, use_markdown_it=use)
                self.assertEqual(edges, {"a(b).md", "x y.md"})
                self.assertEqual(holes, set())
                self.assertEqual(broken, {"1 gone.md"})
                self.assertIn("inline-script@1", doc_edges("README.md", "inline <script>load()</script>", files,
                                                           use_markdown_it=use)[1])
        self.assertEqual(doc_edges("index.html", '<script src="/helper.js"></script>', files, "", "public")[0],
                         {"public/helper.js"})

    def test_orphan_module_and_document(self):
        repo = self.base / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for name, text in {"entry.py": "import used", "used.py": "", "orphan.py": "", "README.md": "[正文](used.md)",
                           "used.md": "正文", "orphan.md": "旧页"}.items():
            (repo / name).write_text(text, encoding="utf8")

        def commit():
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=fixture", "-c", "user.email=test@invalid",
                            "commit", "-qm", "sample"], check=True)
            return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"]).decode().strip()
        head = commit()
        spec = dict(modules={"entries": ["entry.py"], "directories": [""]},
                    documents={"entries": ["README.md"], "directories": [""]})

        def inspect(c, rows=(), proofs=()):
            return inventory("example", c, repo, spec, rows, proofs, use_markdown_it=False)["inventory"]
        self.assertEqual(inspect(head)["modules"]["orphans"], ["orphan.py"])
        self.assertEqual(inspect(head)["documents"]["orphans"], ["orphan.md"])
        reg = [dict(deliverable="example", commit=head, path=f, status="暂存", reason="样本") for f in ("orphan.py", "orphan.md")]
        self.assertFalse(any(x["orphans"] for x in inspect(head, reg).values()))
        (repo / "entry.py").write_text("__import__(name)")
        head2 = commit()
        blob = subprocess.check_output(["git", "-C", str(repo), "rev-parse", head2 + ":entry.py"]).decode().strip()
        rule = dict(deliverable="example", commit=head2, columns=["modules"], entries={"modules": ["entry.py"]},
                    file="entry.py", hole="__import__@1", targets=["used.py"], reason="固定样本的候选集合",
                    blobs={"entry.py": blob})
        self.assertEqual(inspect(head2, proofs=[rule])["modules"]["orphans"], ["orphan.py"])
        with self.assertRaises(ValueError):
            inspect(head2, proofs=[dict(rule, blobs={"entry.py": "old"})])
        with self.assertRaises(ValueError):
            inspect(head2, proofs=[dict(rule, hole="__import__@2")])
        item = inspect(head2)["modules"]  # 有未闭合边：不判孤儿，记未知
        self.assertFalse(item["orphans"])
        self.assertIn("orphan.py", item["unknown"])


class SearchTest(ProjectCase):
    extra_config = {"paths": {"claims": "claims.jsonl", "search_concepts": "concepts.json",
                              "obligations": "obligations", "scope": "obligations/scope"}}

    def setUp(self):
        super().setUp()

        def claim(key, title, rule, state="C", successors=(), aliases=(), questions=(), old=()):
            return dict(key=key, title=title, rule=rule, scope="全店", state=state, domain="bakery", page="rules.md",
                        anchor=key, ids=[], aliases=list(aliases), questions=list(questions), successors=list(successors),
                        clauses=[dict(state=state, text=rule)], old=list(old), titles=[])
        write_jsonl(self.base / "claims.jsonl", [
            claim("k-old", "面团冷藏一夜", "面团冷藏一夜后再整形", state="S", successors=["k-new"]),
            claim("k-new", "面团冷藏十二小时", "面团冷藏十二小时后再整形", questions=["面团要冷藏多久"]),
            claim("k-cash", "收银只收现金", "收银台只收现金"),
        ])
        (self.base / "concepts.json").write_text(json.dumps([{"phrases": ["醒面多久"], "rules": ["k-new"]}],
                                                            ensure_ascii=False), encoding="utf8")
        self.cfg = configuration.load(self.base / "dtk.json")

    def test_old_phrase_follows_successor(self):
        hits, _ = search_results(self.cfg, "面团冷藏一夜", limit=3)
        self.assertEqual(hits[0]["key"], "k-new")
        self.assertTrue(all(h["state"] != "S" for h in hits))
        self.assertEqual(hits[0]["matchedHistory"][0]["key"], "k-old")

    def test_concept_and_history(self):
        hits, _ = search_results(self.cfg, "醒面多久", limit=3)
        self.assertEqual(hits[0]["key"], "k-new")
        self.assertEqual(hits[0]["matchedConcepts"], ["醒面多久"])
        hits, _ = search_results(self.cfg, "面团冷藏一夜", include_history=True, limit=3)
        self.assertIn("k-old", [h["key"] for h in hits])


class BriefTest(ProjectCase):
    extra_config = {"brief": {"max_chars": 120, "blocks": ["固定提示甲" * 5, "固定提示乙" * 30]}}

    def test_cap(self):
        text = compact(self.cfg, "M01", "line-a", gate=False)
        self.assertLessEqual(len(text), 120)
        self.assertTrue(text.endswith("其余内容见完整简报。"))
        self.assertIn("固定提示甲", text)
        with self.assertRaises(ValueError):
            compact(self.cfg, "bad task", gate=False)


class ConfigTest(unittest.TestCase):
    def test_validation(self):
        with self.assertRaises(ValueError):
            configuration.from_dict({"schema": "dtk-config-v1", "domains": []})
        with self.assertRaises(ValueError):
            configuration.from_dict({"schema": "dtk-config-v1", "domains": ["a"], "deliverables": {"x": ["b"]}})
        cfg = configuration.from_dict({"schema": "dtk-config-v1", "domains": ["a"], "deliverables": {"x": ["a"]}})
        self.assertEqual(cfg["matching"]["limits"], {"must": 12, "maybe": 12})
        self.assertEqual(cfg["brief"]["max_chars"], 1400)


if __name__ == "__main__":
    unittest.main()
