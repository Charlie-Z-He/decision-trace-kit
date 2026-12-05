
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from dtk import concepts
from dtk.util import encode, file_hash


def rule(anchor, criterion, **extra):
    return dict(anchor=anchor, criterion=criterion, condition=criterion, status="active", **extra)


class ConceptTests(unittest.TestCase):
    groups = [
        dict(name="loans", paths=["library/loan.py"], products=["counter"],
             concepts=[rule("A", "return dates", stage_terms=["renewal"]),
                       rule("B", "hold dates", probe={"entry": "runner.py"})]),
        dict(name="hours", paths=["library/hours.py"], products=[],
             concepts=[rule("C", "opening hours")]),
    ]

    def test_selection_precedence_and_deterministic_attachment(self):
        rows = concepts.select(dict(mechanisms=["loans"], stage="renewal",
                                    paths=[r"library\hours.py"]), self.groups)
        self.assertEqual([row["tier"] for row in rows], ["必须交", "自动过", "可待证"])
        named = concepts.select(dict(mechanisms=["loans"], required_concept_anchors=["B"]), self.groups)
        self.assertEqual([row["tier"] for row in named], ["可待证", "必须交"])
        with self.assertRaises(ValueError):
            concepts.select(dict(mechanisms=["loans"], required_concept_anchors=["C"]), self.groups)
        attachment = dict(required_reading=[], reference_titles=[dict(anchor="A")],
                          planned_anchors=[], script_ids=[])
        concepts.attach(attachment, rows + rows[:1], {})
        self.assertEqual([row["anchor"] for row in attachment["required_reading"]], ["A", "B", "C"])
        self.assertEqual(attachment["reference_titles"], [])

    def test_digest_bound_comparison_and_per_concept_states(self):
        rows = concepts.select(dict(paths=["library/loan.py", "library/hours.py"]), self.groups)
        reading = dict(mechanism="loans", anchor="A", criterion="return dates", release="r1",
                       passed=True, observations=dict(enabled={"renewals": 2}, disabled={"renewals": 0}))
        with TemporaryDirectory() as directory:
            def evidence(name, payload):
                path = Path(directory) / name
                path.write_bytes(encode(payload))
                return dict(path=str(path), sha256=file_hash(path))

            reading_ref = evidence("reading.json", reading)
            diff = evidence("concept-differences.json",
                            dict(differences=[dict(mechanism="loans", anchor="B", criterion="hold dates",
                                                   state="不适用", reason="No holds in this release")],
                                 readings=[dict(anchor="A", sha256=reading_ref["sha256"])]))
            report = concepts.review(rows, [diff, reading_ref], "r1")
            self.assertEqual(report["counts"], {"已验证": 1, "已说明": 1, "待证": 1, "已改动": 0})
            self.assertEqual(report["pending"], [["hours", "C", "opening hours"]])
            self.assertNotIn(["loans", "A", "return dates"], report["required_missing"])
            self.assertFalse(concepts.review(rows, [diff, reading_ref], "other")["verified_readings"])
            Path(reading_ref["path"]).write_bytes(b"{}")
            self.assertFalse(concepts.review(rows, [diff, reading_ref], "r1")["verified_readings"])
        self.assertFalse(concepts.comparison(dict(enabled="yes", disabled="no")))
