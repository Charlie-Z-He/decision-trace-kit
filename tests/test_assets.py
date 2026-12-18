import tempfile
import unittest
from pathlib import Path

from dtk.assets import (candidate_notes, conflicts, corpus_export, coverage,
                        find, impact, structure_hint, validate)
from dtk.util import check_output
from dtk.worktrees import inventory


def sample():
    return {
        "ink": dict(slot="mix", path="mix1.py", entries=["blend"], gives=["tone"],
                    version="2", state="selected", title="Marine ink"),
        "print": dict(slot="press", path="press.py", entries=["apply"], needs=["tone"],
                      version="1", state="candidate", affects=["proof"]),
        "proof": dict(slot="verify", path="verify.py", entries=["compare"],
                      state="candidate", version="3"),
        "old": dict(slot="mix", path="mix0.py", entries=["blend"], successor="ink",
                    version="1", state="candidate"),
    }


class Assets(unittest.TestCase):
    def test_lookup(self):
        rows = sample()
        self.assertEqual(find(rows, "mix blend"), ["ink"])
        self.assertEqual(find(rows, "marine"), ["ink"])
        self.assertEqual(impact(rows, "mix")["downstream"], ["print", "proof"])
        self.assertEqual(conflicts(rows, {"ink":"1", "print":"1"}), {"ink":("2","1"),"proof":("3",None)})
        rows["duplicate"] = dict(rows["ink"], implementation="ink", state="candidate")
        with self.assertRaises(ValueError):
            validate(rows)
        del rows["duplicate"]
        rows["old"].pop("successor")
        rows["old"]["state"] = "selected"
        with self.assertRaises(ValueError):
            validate(rows)

    def test_edges(self):
        rows = sample()
        rows["ink"]["references"] = ["call:proof:absent"]
        with self.assertRaises(ValueError):
            validate(rows)
        rows["ink"]["references"] = ["call:proof:compare"]
        self.assertIn("proof", impact(rows,"ink")["downstream"])
        rows["proof"]["successor"] = "proof"
        with self.assertRaises(ValueError):
            validate(rows)

    def test_evidence(self):
        old = {"mix1.py":"def blend(): pass"}
        new = {"mix1.py":"def stain(): pass"}
        result = candidate_notes(sample(), old, new, {"ink":"outdated"})
        self.assertEqual([r[-1] for r in result], ["possible rename: stain","stale pin","new"])
        self.assertIn(("mix1.py","blend","missing"), candidate_notes(sample(),old,{}))
        audit = coverage(old, [("extra.py","run")], sample())
        self.assertEqual([r["entry"] for r in audit if r["observed"]], ["run"])
        self.assertEqual([r["entry"] for r in audit if r["defined"]], ["blend"])
        self.assertEqual(sum(r["registered"] for r in audit),3)
        for fn in (structure_hint, candidate_notes):
            self.assertEqual(fn(sample(),old,{"mix1.py":"("})[0][0],"unchecked")

    def test_delta(self):
        rows = sample()
        rows["alt"] = dict(rows["ink"], path="mix2.py", state="candidate")
        source = "def blend():\n"+"    pass\n"*40
        old = {"mix1.py":source}
        new = dict(old, **{"mix2.py":source, "vendor/other.py":source})
        self.assertEqual([r[1] for r in structure_hint(rows,old,new,limit=35)],["large","similar"])
        self.assertFalse(structure_hint(rows,new,new,limit=35))
        table = "values = [\n"+"1,\n"*100+"]\n"+source
        self.assertFalse(structure_hint(rows,{},{"table.py":table},limit=35))
        rows["alt"]["slot"] = "dry"
        self.assertFalse(structure_hint(rows,old,new))
        self.assertTrue(structure_hint(rows,{},{"a.txt":"example"},limit=0,languages={".txt":lambda _:["item"]}))


class Snapshot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init","-q")
        self.file = self.root/"sheet.txt"
        self.file.write_bytes(b"first\nsecond\nthird\n")
        (self.root/".gitignore").write_bytes(b"*.tmp\n")
        self.git("add",".")
        self.git("commit","-qm","example")
        self.head = self.git("rev-parse","HEAD")
        self.path = inventory(self.root,"HEAD")[0]["path"]
        self.facts = {self.path:dict(head=self.head, active=False, running=False, referenced=False)}

    def git(self,*args):
        return check_output(["git","-C",str(self.root),"-c","user.name=Example",
                             "-c","user.email=sample@example.invalid","-c","core.autocrlf=false","-c","commit.gpgsign=false",*args]).decode().strip()

    def test_context(self):
        self.file.write_bytes(b"later")
        export = corpus_export(self.root,self.head,[("sheet.txt",2,2)])
        section = export["sections"][0]
        self.assertEqual((section["before"],section["text"],section["after"]),(["first"],["second"],["third"]))
        with self.assertRaises(ValueError):
            corpus_export(self.root,self.head,[("sheet.txt",4,4)])

    def test_checkout(self):
        def status(**kw):
            return inventory(self.root,self.head,evidence=self.facts,**kw)[0]["status"]
        self.assertEqual(inventory(self.root,self.head)[0]["status"],"review")
        self.assertEqual(status(),"candidate")
        self.assertEqual(status(protected=[self.head]),"review")
        (self.root/"scratch.tmp").write_bytes(b"temporary")
        self.assertEqual(status(),"review")
        cache = lambda name, flag: name=="scratch.tmp" and flag=="!!"
        self.assertEqual(status(regenerable=cache),"candidate")
        self.file.write_bytes(b"synced")
        self.assertEqual(status(regenerable=cache),"review")
        sync = lambda name, old, new: name=="sheet.txt" and new==b"synced"
        self.assertEqual(status(regenerable=cache,synchronized=sync),"candidate")
        self.git("add","sheet.txt")
        self.assertEqual(status(regenerable=cache,synchronized=sync),"review")
