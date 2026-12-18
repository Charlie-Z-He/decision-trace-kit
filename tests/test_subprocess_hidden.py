"""子进程一律经 dtk.util 的 run/check_output/popen：Windows 下不弹控制台窗口。"""
import os
import re
import subprocess
import unittest
from pathlib import Path

from dtk import util

REPO = Path(__file__).resolve().parents[1]
DIRECT = re.compile(r"\bsubprocess\.(run|Popen|check_output|check_call|call)\(|\bos\.(system|popen)\(")


class TestHiddenSubprocess(unittest.TestCase):
    def test_no_direct_subprocess_calls_outside_util(self):
        offenders = []
        for path in sorted((REPO / "dtk").glob("*.py")):
            if path.name == "util.py":
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if DIRECT.search(line):
                    offenders.append(f"{path.name}:{n}: {line.strip()}")
        self.assertEqual(offenders, [], "请改用 dtk.util.run/check_output/popen")

    def test_example_matcher_hides_its_window(self):
        text = (REPO / "examples" / "matchers" / "claude_cli.py").read_text(encoding="utf-8")
        self.assertIn("CREATE_NO_WINDOW", text)
        self.assertIn("STARTF_USESHOWWINDOW", text)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_hidden_flags_on_windows(self):
        kw = util.hidden()
        self.assertTrue(kw["creationflags"] & subprocess.CREATE_NO_WINDOW)
        self.assertEqual(kw["startupinfo"].wShowWindow, 0)
        self.assertTrue(kw["startupinfo"].dwFlags & subprocess.STARTF_USESHOWWINDOW)
        r = util.run(["git", "--version"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
