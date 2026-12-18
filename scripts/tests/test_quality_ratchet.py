"""Tests for scripts/quality-ratchet.py: fail only on findings the baseline does not hold.

The tools themselves are not installed in this repo's CI, so the tests feed saved tool
output (--report) or put small fake tools first on PATH. The output shapes copy what
ruff 0.17, vulture 2.16, pylint 4.1 and basedpyright 1.40 print.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "quality-ratchet.py"


def ruff_item(path: str, row: int, code: str, message: str) -> dict:
    return {"filename": path, "location": {"row": row, "column": 1}, "code": code, "message": message}


DUP_MSG = "Similar lines in 2 files\n==a:[{a}:{a2}]\n==b:[{b}:{b2}]\n    total = 0\n    total += 1\n    return total"


class RatchetCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, content) -> str:
        text = content if isinstance(content, str) else json.dumps(content)
        (self.root / name).write_text(text, encoding="utf-8")
        return name

    def run_ratchet(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.root, capture_output=True,
                              text=True, encoding="utf-8", env=env, check=False)


class LintRatchetTests(RatchetCase):
    def baseline_from(self, items: list[dict]) -> None:
        rep = self.write("ruff0.json", items)
        proc = self.run_ratchet("update", "--probe", "lint", "--report", f"lint={rep}")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_old_findings_pass_even_when_their_lines_move(self):
        self.baseline_from([ruff_item("a.py", 3, "F401", "`os` imported but unused")])
        moved = self.write("ruff1.json", [ruff_item(str(self.root / "a.py"), 40, "F401", "`os` imported but unused")])
        proc = self.run_ratchet("check", "--enforce", "--probe", "lint", "--report", f"lint={moved}")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("0 new", proc.stdout)

    def test_a_new_finding_fails_under_enforce(self):
        self.baseline_from([ruff_item("a.py", 3, "F401", "`os` imported but unused")])
        grown = self.write("ruff1.json", [ruff_item("a.py", 3, "F401", "`os` imported but unused"),
                                          ruff_item("b.py", 7, "E722", "Do not use bare `except`")])
        proc = self.run_ratchet("check", "--enforce", "--probe", "lint", "--report", f"lint={grown}")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("b.py:7: [lint E722]", proc.stdout)
        self.assertNotIn("a.py:3", proc.stdout)

    def test_a_second_copy_of_an_old_finding_counts_as_new(self):
        self.baseline_from([ruff_item("a.py", 3, "F401", "`os` imported but unused")])
        twice = self.write("ruff1.json", [ruff_item("a.py", 3, "F401", "`os` imported but unused"),
                                          ruff_item("a.py", 9, "F401", "`os` imported but unused")])
        proc = self.run_ratchet("check", "--enforce", "--probe", "lint", "--report", f"lint={twice}")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("1 new", proc.stdout)

    def test_report_mode_prints_but_passes(self):
        self.baseline_from([])
        grown = self.write("ruff1.json", [ruff_item("b.py", 7, "E722", "Do not use bare `except`")])
        proc = self.run_ratchet("check", "--probe", "lint", "--report", f"lint={grown}")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("b.py:7: [lint E722]", proc.stdout)
        self.assertIn("report mode", proc.stdout)

    def test_fixed_findings_are_reported_and_update_shrinks_the_baseline(self):
        self.baseline_from([ruff_item("a.py", 3, "F401", "`os` imported but unused")])
        empty = self.write("ruff1.json", [])
        proc = self.run_ratchet("check", "--enforce", "--probe", "lint", "--report", f"lint={empty}")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("1 fixed", proc.stdout)
        self.run_ratchet("update", "--probe", "lint", "--report", f"lint={empty}")
        data = json.loads((self.root / ".quality-baseline.json").read_text(encoding="utf-8"))
        self.assertEqual(data["findings"], {})

    def test_a_partial_update_keeps_other_probes_entries(self):
        self.baseline_from([ruff_item("a.py", 3, "F401", "`os` imported but unused")])
        dead = self.write("vulture.txt", "a.py:4: unused function 'helper' (60% confidence)\n")
        self.run_ratchet("update", "--accept-new", "--probe", "dead-code", "--report", f"dead-code={dead}")
        data = json.loads((self.root / ".quality-baseline.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(e["probe"] for e in data["findings"].values()), ["dead-code", "lint"])

    def test_the_baseline_stores_no_quoted_code(self):
        self.baseline_from([ruff_item("a.py", 3, "FLY002", 'Consider `"user@example-host"` instead of string join')])
        text = (self.root / ".quality-baseline.json").read_text(encoding="utf-8")
        self.assertNotIn("example-host", text)
        self.assertIn("Consider ... instead of string join", text)

    def test_an_apostrophe_does_not_expose_a_quoted_name(self):
        self.baseline_from([ruff_item("a.py", 3, "X1", "Don't use 'example-private-name' here")])
        text = (self.root / ".quality-baseline.json").read_text(encoding="utf-8")
        self.assertNotIn("example-private-name", text)

    def test_a_prefixed_string_literal_is_elided(self):
        self.baseline_from([ruff_item("a.py", 3, "X2", "Type Literal[b'example-token'] is unused")])
        text = (self.root / ".quality-baseline.json").read_text(encoding="utf-8")
        self.assertNotIn("example-token", text)

    def test_numbers_in_a_message_do_not_make_a_finding_new(self):
        self.baseline_from([ruff_item("a.py", 3, "E501", "Line too long (101 > 88)")])
        longer = self.write("ruff1.json", [ruff_item("a.py", 5, "E501", "Line too long (120 > 88)")])
        proc = self.run_ratchet("check", "--enforce", "--probe", "lint", "--report", f"lint={longer}")
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_a_renamed_identifier_with_digits_is_new(self):
        self.baseline_from([ruff_item("a.py", 3, "F841", "Local variable `a1` is assigned to but never used")])
        renamed = self.write("ruff1.json", [ruff_item("a.py", 3, "F841", "Local variable `a2` is assigned to but never used")])
        proc = self.run_ratchet("check", "--enforce", "--probe", "lint", "--report", f"lint={renamed}")
        self.assertEqual(proc.returncode, 1, proc.stdout)

    def test_update_refuses_to_absorb_a_new_finding(self):
        self.baseline_from([])
        grown = self.write("ruff1.json", [ruff_item("b.py", 7, "E722", "Do not use bare `except`")])
        proc = self.run_ratchet("update", "--probe", "lint", "--report", f"lint={grown}")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("refusing to add 1", proc.stdout)
        proc = self.run_ratchet("update", "--accept-new", "--probe", "lint", "--report", f"lint={grown}")
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_a_file_ruff_cannot_read_gives_no_verdict(self):
        rep = self.write("ruff1.json", [ruff_item("nope", 1, "E902", "No such file or directory (os error 2)")])
        proc = self.run_ratchet("check", "--probe", "lint", "--report", f"lint={rep}")
        self.assertEqual(proc.returncode, 2, proc.stdout)

    def test_no_baseline_counts_everything_as_new(self):
        rep = self.write("ruff1.json", [ruff_item("a.py", 3, "F401", "`os` imported but unused")])
        proc = self.run_ratchet("check", "--enforce", "--probe", "lint", "--report", f"lint={rep}")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no baseline", proc.stdout)


class OtherProbeTests(RatchetCase):
    def test_dead_code_new_function_is_caught_and_confidence_is_ignored(self):
        old = self.write("v0.txt", "a.py:4: unused function 'helper' (60% confidence)\n")
        self.run_ratchet("update", "--probe", "dead-code", "--report", f"dead-code={old}")
        new = self.write("v1.txt", "a.py:9: unused function 'helper' (70% confidence)\n"
                                   "b.py:2: unused import 'os' (90% confidence)\n")
        proc = self.run_ratchet("check", "--enforce", "--probe", "dead-code", "--report", f"dead-code={new}")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("b.py:2: [dead-code unused import]", proc.stdout)
        self.assertIn("1 new", proc.stdout)

    def test_duplicate_block_that_moves_stays_old_and_a_new_copy_is_new(self):
        old = [{"symbol": "duplicate-code", "path": "b.py", "line": 1,
                "message": DUP_MSG.format(a=4, a2=7, b=1, b2=4)}]
        self.run_ratchet("update", "--probe", "duplicates", "--report", f"duplicates={self.write('p0.json', old)}")
        moved = [{"symbol": "duplicate-code", "path": "a.py", "line": 30,
                  "message": DUP_MSG.format(a=30, a2=33, b=1, b2=4)}]
        proc = self.run_ratchet("check", "--enforce", "--probe", "duplicates",
                                "--report", f"duplicates={self.write('p1.json', moved)}")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        third = moved + [{"symbol": "duplicate-code", "path": "c.py", "line": 1,
                          "message": DUP_MSG.replace("==b", "==c").format(a=30, a2=33, b=1, b2=4)}]
        proc = self.run_ratchet("check", "--enforce", "--probe", "duplicates",
                                "--report", f"duplicates={self.write('p2.json', third)}")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("similar lines in a, c", proc.stdout)

    def test_a_duplicate_quoted_differently_on_a_rerun_stays_old(self):
        # pylint 4.1 quoted a different span of the same duplicate on repeated runs over
        # one unchanged tree, so the quoted text must not be part of the fingerprint.
        first = [{"symbol": "duplicate-code", "path": "a.py", "line": 1,
                  "message": "Similar lines in 2 files\n==a:[1:4]\n==b:[1:4]\n    x = 1\n    y = 2\n    return x"}]
        self.run_ratchet("update", "--probe", "duplicates", "--report", f"duplicates={self.write('p0.json', first)}")
        rerun = [{"symbol": "duplicate-code", "path": "a.py", "line": 1,
                  "message": "Similar lines in 2 files\n==a:[0:5]\n==b:[0:5]\n    def f():\n    x = 1\n    y = 2\n    return x\n"}]
        proc = self.run_ratchet("check", "--enforce", "--probe", "duplicates",
                                "--report", f"duplicates={self.write('p1.json', rerun)}")
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_a_second_separate_block_between_the_same_modules_is_new(self):
        block = {"symbol": "duplicate-code", "path": "a.py", "line": 1,
                 "message": "Similar lines in 2 files\n==a:[1:4]\n==b:[1:4]\n    x = 1"}
        self.run_ratchet("update", "--probe", "duplicates", "--report", f"duplicates={self.write('p0.json', [block])}")
        proc = self.run_ratchet("check", "--enforce", "--probe", "duplicates",
                                "--report", f"duplicates={self.write('p1.json', [block, block])}")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("1 new", proc.stdout)

    def test_a_grown_block_between_the_same_modules_is_not_reported(self):
        # Documented blind spot (checks.yaml): the fingerprint is the module set only.
        small = {"symbol": "duplicate-code", "path": "a.py", "line": 1,
                 "message": "Similar lines in 2 files\n==a:[1:4]\n==b:[1:4]\n    x = 1"}
        grown = {**small, "message": "Similar lines in 2 files\n==a:[1:14]\n==b:[1:14]\n    x = 1\n    y = 2"}
        self.run_ratchet("update", "--probe", "duplicates", "--report", f"duplicates={self.write('p0.json', [small])}")
        proc = self.run_ratchet("check", "--enforce", "--probe", "duplicates",
                                "--report", f"duplicates={self.write('p1.json', [grown])}")
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_types_counts_errors_and_warnings_only(self):
        diag = lambda sev, rule: {"file": "a.py", "severity": sev, "message": "bad", "rule": rule,
                                  "range": {"start": {"line": 0, "character": 0}}}
        rep = {"generalDiagnostics": [diag("error", "reportReturnType"), diag("information", "x"),
                                      diag("warning", "reportUnusedVariable")]}
        proc = self.run_ratchet("check", "--enforce", "--probe", "types", "--report", f"types={self.write('t.json', rep)}")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("2 new", proc.stdout)
        self.assertIn("a.py:1: [types reportReturnType]", proc.stdout)


class NoVerdictTests(RatchetCase):
    """A check that cannot run must never look green: exit 2, report mode included."""

    def fake_tool(self, name: str, body: str) -> dict:
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        tool = bindir / name
        tool.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        return {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"}

    def test_runs_the_real_command_and_accepts_vulture_exit_3(self):
        env = self.fake_tool("vulture", "echo \"a.py:1: unused import 'os' (90% confidence)\"; exit 3")
        proc = self.run_ratchet("check", "--probe", "dead-code", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("a.py:1: [dead-code unused import]", proc.stdout)

    def test_a_crashing_tool_gives_no_verdict(self):
        env = self.fake_tool("ruff", "echo boom >&2; exit 2")
        proc = self.run_ratchet("check", "--probe", "lint", env=env)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no verdict", proc.stderr)

    def test_a_missing_tool_gives_no_verdict(self):
        env = {**os.environ, "PATH": str(self.root)}
        proc = self.run_ratchet("check", "--probe", "duplicates", env=env)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not installed", proc.stderr)

    def test_unreadable_output_gives_no_verdict(self):
        proc = self.run_ratchet("check", "--probe", "lint", "--report", f"lint={self.write('r.json', 'not json')}")
        self.assertEqual(proc.returncode, 2)

    def test_a_corrupt_baseline_gives_no_verdict(self):
        self.write(".quality-baseline.json", {"version": 99})
        proc = self.run_ratchet("check", "--probe", "lint", "--report", f"lint={self.write('r.json', [])}")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("baseline", proc.stderr)

    def test_a_pylint_parse_failure_gives_no_verdict(self):
        for item in ({"type": "error", "symbol": "syntax-error", "path": "b.py", "message": "invalid syntax"},
                     {"type": "fatal", "symbol": "fatal", "path": "nope", "message": "No module named nope"}):
            with self.subTest(symbol=item["symbol"]):
                proc = self.run_ratchet("check", "--probe", "duplicates",
                                        "--report", f"duplicates={self.write('p.json', [item])}")
                self.assertEqual(proc.returncode, 2, proc.stdout)

    def test_vulture_stderr_gives_no_verdict(self):
        env = self.fake_tool("vulture", "echo 'b.py:1: invalid syntax' >&2; exit 3")
        proc = self.run_ratchet("check", "--probe", "dead-code", env=env)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("invalid syntax", proc.stderr)

    def test_an_unexpected_output_shape_gives_no_verdict_not_a_failure(self):
        rep = {"generalDiagnostics": ["not a dict"]}
        proc = self.run_ratchet("check", "--probe", "types", "--report", f"types={self.write('t.json', rep)}")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("no verdict", proc.stderr)

    def test_a_bad_report_argument_is_a_usage_error(self):
        proc = self.run_ratchet("check", "--report", "nonsense")
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
