"""全文小节检索（fulltext）：建索引、查询、问法、专名、取代与后继、常驻服务、模型扩词。
夹具是临时目录里的虚构小语料（Git 仓库），不访问本机其它目录、不联网、不调模型。"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from dtk import config as configuration
from dtk import fulltext
from helpers import REPO, write_jsonl

DOCS = {
    "guide/kitchen.md": "# 后厨守则\n\n## 面团发酵与室温\n面团发酵按室温调整时长，冬季延长发酵。见 [排班](../work/S01/shift.md)。\n\n"
                        "## 刀具\n刀具每日清点。\n",
    "guide/front.md": "# 前台守则\n\n## 收银与找零\n收银台每班交接时清点找零。\n",
    "work/S01/shift.md": "# S01 排班\n\n## 早班\n早班五点到岗，先开烤炉预热。\n",
    "archive/old-front.md": "# 旧前台守则\n\n## 收银\n旧做法：收银不交接。\n",
    "index/phrases.md": "# 按日常问法查\n\n[前台守则](../guide/front.md)　钱对不上怎么办？找零少了？\n",
}
CLAIMS = [
    {"key": "k-oven-01", "title": "烤炉先预热再进炉", "rule": "烤炉预热到位才放面包", "state": "C", "scope": "全店",
     "domain": "bakery", "aliases": ["炉子没热能不能烤"], "questions": [], "page": "guide/kitchen.md", "anchor": "oven",
     "ids": [], "successors": [], "refs": [["work/S01/shift.md", 1, 3]]},
    {"key": "k-cash-old", "title": "收银不必交接", "rule": "每班不交接收银", "state": "S", "scope": "旧",
     "domain": "front", "aliases": [], "questions": [], "page": "guide/front.md", "anchor": "cash-old",
     "ids": [], "successors": ["k-cash-new"], "refs": []},
    {"key": "k-cash-new", "title": "收银每班交接清点", "rule": "每班交接时清点找零", "state": "C", "scope": "全店",
     "domain": "front", "aliases": [], "questions": [], "page": "guide/front.md", "anchor": "cash",
     "ids": [], "successors": [], "refs": []},
]
CONCEPTS = [{"phrases": ["钱箱对不上", "账对不上"], "rules": ["k-cash-new"], "formal": "收银每班交接清点"}]
FULLTEXT = {"root": "corpus", "include": ["guide/", "work/", "archive/"], "names": [r"\b(S\d{2})\b"],
            "authority": [{"match": "^guide/", "label": "守则", "weight": 1.2},
                          {"match": "^archive/", "label": "归档", "weight": 0.6},
                          {"match": "^work/", "label": "任务", "weight": 1.0}],
            "alias_pages": ["index/phrases.md"], "index": "cache/fulltext.pkl", "catalog": "catalog.md"}


def git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=fixture", "-c", "user.email=fixture@invalid",
                    "-c", "core.autocrlf=false", *args], check=True, capture_output=True)


def ask(obj, port_file):
    import socket
    info = json.loads(port_file.read_text(encoding="utf8"))
    with socket.create_connection(("127.0.0.1", info["port"]), timeout=5) as sock:
        sock.sendall((json.dumps({**obj, "token": info["token"]}, ensure_ascii=False) + "\n").encode("utf8"))
        buf = b""
        while not buf.endswith(b"\n"):
            buf += sock.recv(65536)
    return json.loads(buf.decode("utf8"))


def wait_ready(port_file, deadline):
    """端口文件先于索引出现：等到 status 报出提交号（索引就绪）。"""
    while time.time() < deadline:
        try:
            if port_file.exists() and ask({"op": "status"}, port_file).get("commit"):
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.1)


class FulltextCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.corpus = self.base / "corpus"
        for path, text in DOCS.items():
            f = self.corpus / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf8")
        git(self.corpus, "init", "-q")
        git(self.corpus, "add", "-A")
        git(self.corpus, "commit", "-q", "-m", "fixture")
        write_jsonl(self.base / "claims.jsonl", CLAIMS)
        (self.base / "catalog.md").write_text("# 目录\nA1｜guide/kitchen.md｜后厨守则\nA2｜work/S01/shift.md｜排班\n", encoding="utf8")
        (self.base / "concepts.json").write_text(json.dumps(CONCEPTS, ensure_ascii=False), encoding="utf8")
        data = {"schema": "dtk-config-v1", "domains": ["bakery", "front"],
                "paths": {"claims": "claims.jsonl", "search_concepts": "concepts.json"}, "fulltext": FULLTEXT}
        (self.base / "dtk.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        self.cfg = configuration.load(self.base / "dtk.json")
        self.info = fulltext.build(self.cfg)
        self.idx = fulltext.load(fulltext.index_path(self.cfg))

    def q(self, text, **kw):
        return fulltext.query(self.idx, text, **kw)


class TestBuildAndQuery(FulltextCase):
    def test_build_counts_and_commit(self):
        head = subprocess.run(["git", "-C", str(self.corpus), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(self.info["commit"], head)
        self.assertEqual((self.info["docs"], self.info["claims"]), (4, 3))   # index/ 不在 include 里

    def test_best_section_hit_words_and_authority(self):
        top = self.q("冬天面团发酵要多久")["results"][0]
        self.assertEqual((top["path"], top["section"], top["authority"]), ("guide/kitchen.md", "面团发酵与室温", "守则"))
        self.assertIn("面团发酵", top["hits"])

    def test_superseded_claim_is_down_weighted_and_names_successor(self):
        r = self.q("收银不必交接", limit=10)["results"]
        old = next(x for x in r if x["path"] == "guide/front.md#cash-old")
        self.assertTrue(old["superseded"])
        self.assertEqual(old["successors"][0]["key"], "k-cash-new")
        self.assertEqual(old["successors"][0]["path"], "guide/front.md#cash")

    def test_everyday_phrases_need_the_whole_phrase(self):
        r = self.q("今天钱箱对不上")["results"]
        self.assertEqual(r[0]["path"], "guide/front.md#cash")
        self.assertIn("问法「钱箱对不上」", r[0]["why"])
        page = self.q("找零少了怎么查")["results"]
        self.assertIn("guide/front.md", [x["path"] for x in page])
        self.assertFalse(any("问法" in x["why"] for x in self.q("钱箱")["results"]))

    def test_names_are_exact_and_reach_their_directory(self):
        r = self.q("S01 早班")["results"]
        self.assertEqual(r[0]["path"], "work/S01/shift.md")
        self.assertIn("专名 S01", r[0]["why"])
        self.assertFalse(any("专名" in x["why"] for x in self.q("S0 早班")["results"]))
        self.assertEqual(self.q("k-oven-01")["results"][0]["path"], "guide/kitchen.md#oven")

    def test_one_hop_exclude_and_confidence(self):
        r = self.q("面团发酵与室温", exclude=["guide/kitchen.md"])
        self.assertNotIn("guide/kitchen.md", [x["path"] for x in r["results"]])
        self.assertTrue(any("一跳" in x["why"] or x["path"] == "work/S01/shift.md" for x in r["results"]))
        low = self.q("星际航线燃料补充")
        self.assertTrue(low["low_confidence"])
        self.assertIn("星际航线燃料补充", low["novel"])


class TestTuning(FulltextCase):
    def test_catalog_scope(self):
        self.assertEqual(self.info["catalog_docs"], 2)
        paths = [x["path"] for x in self.q("收银交接清点找零", weights={"scope": "catalog-docs"}, limit=10)["results"]]
        self.assertFalse(any(p.startswith("guide/front") for p in paths))
        both = [x["path"] for x in self.q("收银交接清点找零", weights={"scope": "catalog"}, limit=10)["results"]]
        self.assertIn("guide/front.md#cash", both)          # 裁决条目留在 catalog 范围里
        self.assertNotIn("guide/front.md", both)

    def test_weights_override_at_query_time(self):
        self.assertEqual(self.q("烤炉预热")["results"][0]["path"], "work/S01/shift.md")
        low = {"authority": {"任务": 0.01}}
        self.assertEqual(self.q("烤炉预热", weights=low)["results"][0]["path"], "guide/kitchen.md#oven")
        self.assertEqual(self.q("烤炉预热")["results"][0]["path"], "work/S01/shift.md")   # 不留状态
        r = self.q("收银不必交接", limit=10, weights={"superseded_weight": 1.0})["results"]
        self.assertEqual(r[0]["path"], "guide/front.md#cash-old")
        self.assertTrue(self.q("冬天面团发酵", weights={"low_score": 1000})["low_confidence"])
        with self.assertRaises(ValueError):
            self.q("烤炉", weights={"bogus": 1})

    def test_config_defaults_apply_without_rebuilding(self):
        data = json.loads((self.base / "dtk.json").read_text(encoding="utf8"))
        data["fulltext"]["authority"][2]["weight"] = 0.01          # 任务
        (self.base / "dtk.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        cfg = configuration.load(self.base / "dtk.json")
        idx = fulltext.load_or_build(cfg)                            # 同一份索引，不重建
        self.assertEqual(fulltext.query(idx, "烤炉预热")["results"][0]["path"], "guide/kitchen.md#oven")

    def test_phrase_document_frequency(self):
        n_units = len(self.idx["units"])
        self.assertEqual(fulltext.phrase_df(self.idx, "面团发酵"), (1, 1 / n_units))       # 只在后厨守则
        self.assertEqual(fulltext.phrase_df(self.idx, "收银交接")[0], 0)                 # 片段分散在不同单元也可能计入，这里没有
        self.assertGreaterEqual(fulltext.phrase_df(self.idx, "收银")[0], 2)
        self.assertEqual(fulltext.phrase_df(self.idx, "星际航线"), (0, 0.0))

    def test_claims_carry_page_and_key(self):
        top = self.q("炉子没热能不能烤")["results"][0]
        self.assertEqual((top["page"], top["key"]), ("guide/kitchen.md", "k-oven-01"))
        doc = self.q("冬天面团发酵要多久")["results"][0]
        self.assertEqual((doc["page"], doc["key"]), ("guide/kitchen.md", None))


class TestStaleIndex(FulltextCase):
    def stale(self, payload):
        import pickle
        path = fulltext.index_path(self.cfg)
        with open(path, "wb") as f:
            pickle.dump(payload, f)
        return path

    def test_load_reports_mismatch_and_load_or_build_rebuilds(self):
        path = self.stale({"schema": "dtk-fulltext-v1"})
        with self.assertRaises(fulltext.IndexMismatch):
            fulltext.load(path)
        notes = []
        idx = fulltext.load_or_build(self.cfg, notice=notes.append)
        self.assertEqual(idx["schema"], fulltext.SCHEMA)
        self.assertIn("版本不符", notes[0])
        path.write_bytes(b"not a pickle")
        self.assertEqual(fulltext.load_or_build(self.cfg)["schema"], fulltext.SCHEMA)

    def test_cli_query_and_serve_rebuild_a_stale_index(self):
        self.stale({"schema": "dtk-fulltext-v1"})
        r = subprocess.run([sys.executable, "-B", "-m", "dtk", "--config", str(self.base / "dtk.json"), "fulltext", "query",
                            "--json", "冬天面团发酵要多久"], cwd=str(REPO), capture_output=True)
        self.assertEqual(json.loads(r.stdout.decode("utf8"))["results"][0]["path"], "guide/kitchen.md")
        self.assertIn("版本不符", r.stderr.decode("utf8"))
        self.stale({"schema": "dtk-fulltext-v1"})
        port_file = self.base / "serve.json"
        proc = subprocess.Popen([sys.executable, "-B", "-m", "dtk", "--config", str(self.base / "dtk.json"), "fulltext",
                                 "serve", "--port-file", str(port_file)], cwd=str(REPO))
        try:
            deadline = time.time() + 60
            wait_ready(port_file, deadline)
            r = TestServe.request(self, {"op": "query", "q": "冬天面团发酵要多久"}, port_file)
            self.assertEqual(r["results"][0]["path"], "guide/kitchen.md")
        finally:
            try:
                TestServe.request(self, {"op": "stop"}, port_file)
            except OSError:
                pass
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()


class TestExtraRoots(FulltextCase):
    """另一语料（非 Git）：include/exclude、整目录剪掉的私存目录从不进入、按修改时间判断变化。"""

    def setUp(self):
        super().setUp()
        self.extra = self.base / "handoff-root"
        files = {"plans/plan.md": "# 交班方案\n\n## 钱箱交接\n交班时两人一起点钱箱并签字。\n",
                 "plans/private-answers/key.md": "# 不得读取\n\n## 钱箱交接\n这是私存答案。\n",
                 "reports/R1/notes.md": "# R1 交件说明\n\n## 钱箱\n报告：钱箱交接已试行一周。\n",
                 "reports/R1/big.json": '{"钱箱交接": 1}'}
        for rel, text in files.items():
            f = self.extra / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf8")
        data = json.loads((self.base / "dtk.json").read_text(encoding="utf8"))
        data["fulltext"]["roots"] = [{"name": "accept", "root": "handoff-root", "include": ["plans/*.md", "reports/*.md"],
                                      "exclude": ["plans/private-*"], "max_bytes": 100000}]
        data["fulltext"]["authority"] = [{"match": "^accept:plans/", "label": "交接", "weight": 1.0},
                                         {"match": "^accept:reports/", "label": "交件报告", "weight": 0.9}] + data["fulltext"]["authority"]
        (self.base / "dtk.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        self.cfg = configuration.load(self.base / "dtk.json")

    def test_private_folder_is_never_entered_or_read(self):
        from unittest import mock
        visited, opened = [], []
        real_walk, real_read = os.walk, Path.read_text

        def walk(top, *a, **k):
            for dirpath, dirnames, filenames in real_walk(top, *a, **k):
                visited.append(dirpath)
                yield dirpath, dirnames, filenames

        def read_text(path, *a, **k):
            opened.append(str(path))
            return real_read(path, *a, **k)
        with mock.patch.object(fulltext.os, "walk", walk), mock.patch.object(Path, "read_text", read_text):
            info = fulltext.build(self.cfg)
        self.assertFalse([p for p in visited + opened if "private-" in p], "私存目录被进入或读取")
        idx = fulltext.load(fulltext.index_path(self.cfg))
        ids = [u["id"] for u in idx["units"]]
        self.assertFalse([i for i in ids if "private-" in i])
        self.assertIn("accept:plans/plan.md", ids)
        self.assertIn("accept:reports/R1/notes.md", ids)
        self.assertFalse([i for i in ids if i.endswith(".json")])
        self.assertTrue(info["corpora"]["accept"].startswith("mtime:"))

    def test_extra_corpus_is_searched_with_its_authority(self):
        fulltext.build(self.cfg)
        idx = fulltext.load(fulltext.index_path(self.cfg))
        r = fulltext.query(idx, "交班钱箱交接签字")
        self.assertEqual(r["results"][0]["path"], "accept:plans/plan.md")
        self.assertEqual(r["results"][0]["authority"], "交接")
        rep = next(x for x in r["results"] if x["path"] == "accept:reports/R1/notes.md")
        self.assertEqual(rep["authority"], "交件报告")
        self.assertIn("accept", r["corpora"])

    def test_marker_moves_when_a_file_changes(self):
        spec = settings = fulltext.settings(self.cfg)["roots"][0]
        before, _ = fulltext.root_marker(spec, self.cfg)
        time.sleep(1.1)
        (self.extra / "plans" / "plan.md").write_text("# 交班方案\n\n改了。\n", encoding="utf8")
        after, _ = fulltext.root_marker(spec, self.cfg)
        self.assertNotEqual(before, after)
        (self.extra / "plans" / "private-answers" / "key.md").write_text("改私存不影响标记", encoding="utf8")
        self.assertEqual(after, fulltext.root_marker(spec, self.cfg)[0])


class TestIncremental(FulltextCase):
    """增量重建只重切改动的文件；结果与全量逐条相同（Git 语料与另外语料，改、增、删）。"""
    QUERIES = ["冬天面团发酵要多久", "收银交接清点找零", "交班钱箱签字", "早班烤炉预热", "节日限购两盒", "S01 早班", "钱箱对不上"]

    def setUp(self):
        super().setUp()
        self.extra = self.base / "handoff-root"
        for rel, text in {"plans/plan.md": "# 交班方案\n\n## 钱箱交接\n交班时两人一起点钱箱并签字。\n",
                          "plans/old.md": "# 旧方案\n\n## 旧做法\n收银不交接。\n",
                          "reports/R1/notes.md": "# R1 交件说明\n\n## 钱箱\n钱箱交接已试行一周。\n"}.items():
            f = self.extra / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf8")
        data = json.loads((self.base / "dtk.json").read_text(encoding="utf8"))
        data["fulltext"]["roots"] = [{"name": "accept", "root": "handoff-root", "include": ["plans/*.md", "reports/*.md"]}]
        data["fulltext"]["full_ratio"] = 0.9            # 小语料一改就过 20 %：这里要看增量本身
        (self.base / "dtk.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        self.cfg = configuration.load(self.base / "dtk.json")
        self.out = self.base / "inc" / "fulltext.pkl"

    def answers(self, idx):
        return [[(r["path"], r["score"], r["section"], tuple(r["hits"])) for r in fulltext.query(idx, q, limit=20)["results"]]
                for q in self.QUERIES]

    def test_incremental_equals_full(self):
        first = fulltext.build(self.cfg, self.out, incremental=True)
        self.assertEqual(first["mode"], "full")
        again = fulltext.build(self.cfg, self.out, incremental=True)
        self.assertEqual((again["mode"], again["reparsed"], again["removed"]), ("incremental", 0, 0))
        # Git 语料：改一个、加一个；另外语料：改一个、删一个、加一个。
        time.sleep(0.05)
        (self.corpus / "guide/front.md").write_text("# 前台守则\n\n## 收银与找零\n收银台每班交接时清点找零并签字。\n", encoding="utf8")
        (self.corpus / "guide/new.md").write_text("# 新守则\n\n## 节日限购\n节日每人限购两盒。见 [前台](front.md)。\n", encoding="utf8")
        git(self.corpus, "add", "-A")
        git(self.corpus, "commit", "-q", "-m", "more")
        (self.extra / "plans/plan.md").write_text("# 交班方案\n\n## 钱箱交接\n交班时两人一起点钱箱、签字并拍照。\n", encoding="utf8")
        (self.extra / "plans/old.md").unlink()
        (self.extra / "reports/R1/more.md").write_text("# 补充\n\n## 早班\n早班烤炉预热十分钟。\n", encoding="utf8")
        inc = fulltext.build(self.cfg, self.out, incremental=True)
        self.assertEqual((inc["mode"], inc["reparsed"], inc["removed"]), ("incremental", 4, 1))
        full = fulltext.build(self.cfg, self.base / "full" / "fulltext.pkl")
        a, b = fulltext.load(self.out), fulltext.load(self.base / "full" / "fulltext.pkl")
        for key in ("units", "secs", "df", "post", "links", "names", "dirs", "alias", "N", "avg", "commit"):
            self.assertEqual(a[key], b[key], key)
        self.assertEqual(self.answers(a), self.answers(b))
        self.assertTrue(any(r["path"] == "guide/new.md" for r in fulltext.query(a, "节日限购两盒")["results"]))
        self.assertFalse(any(u["id"] == "accept:plans/old.md" for u in a["units"]))

    def test_many_changes_fall_back_to_full(self):
        fulltext.build(self.cfg, self.out, incremental=True)
        time.sleep(0.05)
        for rel in ("guide/kitchen.md", "guide/front.md", "work/S01/shift.md"):
            f = self.corpus / rel
            f.write_text(f.read_text(encoding="utf8") + "\n补一句。\n", encoding="utf8")
        data = json.loads((self.base / "dtk.json").read_text(encoding="utf8"))
        data["fulltext"]["full_ratio"] = 0.3
        (self.base / "dtk.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        r = fulltext.build(configuration.load(self.base / "dtk.json"), self.out, incremental=True)
        self.assertEqual(r["mode"], "full")

    def test_english_words_rules_at_query_time(self):
        idx = fulltext.load(fulltext.index_path(self.cfg))
        idx["params"]["ascii_min_len"] = 2
        self.assertEqual(fulltext.query(idx, "the and of")["results"], [])        # 内置停用词
        r = fulltext.query(idx, "k-oven", weights={"ascii_min_len": 4})
        self.assertIsInstance(r["results"], list)


class TestCommandLine(FulltextCase):
    def run_cli(self, *args, **kw):
        return subprocess.run([sys.executable, "-B", "-m", "dtk", "--config", str(self.base / "dtk.json"), *args],
                              cwd=str(REPO), capture_output=True, **kw)

    def test_query_json(self):
        r = self.run_cli("fulltext", "query", "--json", "冬天面团发酵要多久")
        d = json.loads(r.stdout.decode("utf8"))
        self.assertEqual(d["results"][0]["path"], "guide/kitchen.md")
        for key in ("path", "section", "hits", "authority", "superseded", "successors", "why"):
            self.assertIn(key, d["results"][0])
        self.assertEqual(len(d["commit"]), 40)

    def test_query_weights_switch(self):
        r = self.run_cli("fulltext", "query", "--json", "--weights", '{"authority": {"任务": 0.01}}', "烤炉预热")
        self.assertEqual(json.loads(r.stdout.decode("utf8"))["results"][0]["path"], "guide/kitchen.md#oven")
        f = self.base / "w.json"
        f.write_text('{"scope": "catalog-docs"}', encoding="utf8")
        d = json.loads(self.run_cli("fulltext", "query", "--json", "--weights", "@" + str(f), "收银交接").stdout.decode("utf8"))
        self.assertEqual(d["scope"], "catalog-docs")

    def test_expand_through_command_matcher(self):
        script = self.base / "fake_model.py"
        script.write_text("import json,sys\nreq=json.load(open(sys.argv[1],encoding='utf8'))\n"
                          "assert req['schema']=='fulltext-expand-v1' and '收银每班交接清点' in req['system']\n"
                          "n=req['input'].count('\\n\\n')+1\n"
                          "out={str(i):['收银','找零'] for i in range(1,n+1)}\nout['_usage']={'input':3,'output':5}\n"
                          "json.dump(out,open(sys.argv[2],'w',encoding='utf8'),ensure_ascii=False)\n", encoding="utf8")
        jobs = self.base / "jobs.json"
        jobs.write_text(json.dumps([{"id": "a", "text": "交班时要做什么"}, {"id": "b", "text": "钱怎么对"}], ensure_ascii=False), encoding="utf8")
        r = self.run_cli("fulltext", "expand", "--jobs", str(jobs), "--matcher",
                         f'command:"{sys.executable}" "{script}" {{request}} {{result}}')
        d = json.loads(r.stdout.decode("utf8"))
        self.assertEqual(d["usage"], {"input": 3, "output": 5})
        self.assertEqual(d["results"]["a"]["terms"], ["收银", "找零"])
        self.assertIn("guide/front.md", [x["path"] for x in d["results"]["b"]["query"]["results"]])

    def test_expand_with_failing_or_fake_matcher_returns_no_terms(self):
        jobs = self.base / "jobs.json"
        jobs.write_text(json.dumps([{"id": "a", "text": "交班"}], ensure_ascii=False), encoding="utf8")
        for spec in ("fake", f'command:"{sys.executable}" -c "import sys; sys.exit(2)" {{request}} {{result}}'):
            d = json.loads(self.run_cli("fulltext", "expand", "--jobs", str(jobs), "--matcher", spec).stdout.decode("utf8"))
            self.assertEqual(d["results"]["a"], {"terms": [], "query": None})


class TestServe(FulltextCase):
    def request(self, obj, port_file):
        import socket
        info = json.loads(port_file.read_text(encoding="utf8"))
        with socket.create_connection(("127.0.0.1", info["port"]), timeout=5) as s:
            s.sendall((json.dumps({**obj, "token": info["token"]}, ensure_ascii=False) + "\n").encode("utf8"))
            buf = b""
            while not buf.endswith(b"\n"):
                buf += s.recv(65536)
        return json.loads(buf.decode("utf8"))

    def test_only_one_service_per_port_file(self):
        port_file = self.base / "serve.json"
        log = self.base / "serve.log"
        cmd = [sys.executable, "-B", "-m", "dtk", "--config", str(self.base / "dtk.json"), "fulltext", "serve",
               "--port-file", str(port_file), "--log", str(log)]
        first = subprocess.Popen(cmd, cwd=str(REPO))
        try:
            wait_ready(port_file, time.time() + 60)
            owner = json.loads(port_file.read_text(encoding="utf8"))["pid"]
            second = subprocess.run(cmd, cwd=str(REPO), timeout=30)
            self.assertEqual(second.returncode, 0)
            self.assertEqual(json.loads(port_file.read_text(encoding="utf8"))["pid"], owner)
            self.assertIn("退出", log.read_text(encoding="utf8"))
            self.assertIsNone(first.poll())
            self.assertIn("results", ask({"op": "query", "q": "面团发酵"}, port_file))
        finally:
            try:
                ask({"op": "stop"}, port_file)
            except OSError:
                pass
            try:
                first.wait(10)
            except subprocess.TimeoutExpired:
                first.kill()

    def test_serve_answers_and_rebuilds_when_corpus_moves(self):
        port_file = self.base / "serve.json"
        proc = subprocess.Popen([sys.executable, "-B", "-m", "dtk", "--config", str(self.base / "dtk.json"), "fulltext",
                                 "serve", "--port-file", str(port_file)], cwd=str(REPO))
        try:
            deadline = time.time() + 30
            wait_ready(port_file, deadline)
            r = self.request({"op": "query", "q": "冬天面团发酵要多久"}, port_file)
            self.assertEqual(r["results"][0]["path"], "guide/kitchen.md")
            self.assertIn("ms", r)
            self.assertEqual(self.request({"op": "query", "q": "x", "token": "bad"}, port_file).get("error"), None)
            old = self.request({"op": "status"}, port_file)["commit"]
            (self.corpus / "guide/new.md").write_text("# 新守则\n\n## 节日限购\n节日每人限购两盒。\n", encoding="utf8")
            git(self.corpus, "add", "-A")
            git(self.corpus, "commit", "-q", "-m", "more")
            deadline = time.time() + 60
            while time.time() < deadline and self.request({"op": "status"}, port_file)["commit"] == old:
                time.sleep(0.3)
            self.assertEqual(self.request({"op": "query", "q": "节日限购"}, port_file)["results"][0]["path"], "guide/new.md")
            self.assertEqual(self.request({"op": "query", "q": "烤炉预热"}, port_file)["results"][0]["path"], "work/S01/shift.md")
            data = json.loads((self.base / "dtk.json").read_text(encoding="utf8"))
            data["fulltext"]["authority"][2]["weight"] = 0.01      # 改配置，服务不重启
            time.sleep(1.1)
            (self.base / "dtk.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
            self.assertEqual(self.request({"op": "query", "q": "烤炉预热"}, port_file)["results"][0]["path"], "guide/kitchen.md#oven")
        finally:
            try:
                self.request({"op": "stop"}, port_file)
            except OSError:
                pass
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    unittest.main()
