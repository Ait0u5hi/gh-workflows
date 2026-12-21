#!/usr/bin/env python3
"""Tests for artifact-cleanup.py: which artifacts go, and that the delete loop honours --dry-run."""
import importlib.util
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location(
    "ac", Path(__file__).resolve().parents[1] / "artifact-cleanup.py"
)
ac = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ac)


def art(i, name, day, expired=False, size=1000):
    return {"id": i, "name": name, "created_at": f"2026-12-{day:02d}T00:00:00Z",
            "expired": expired, "size_in_bytes": size}


class KindOf(unittest.TestCase):
    def test_run_counter_is_dropped(self):
        self.assertEqual(ac.kind_of("game-ci-229"), "game-ci")

    def test_versions_and_arch_names_stay(self):
        self.assertEqual(ac.kind_of("coverage-python-3.12"), "coverage-python-3.12")
        self.assertEqual(ac.kind_of("tool-linux-arm64"), "tool-linux-arm64")
        self.assertEqual(ac.kind_of("osv-scanner-sarif"), "osv-scanner-sarif")

    def test_all_digit_name_is_not_emptied(self):
        self.assertEqual(ac.kind_of("-42"), "-42")


class Plan(unittest.TestCase):
    def test_keeps_newest_per_kind_and_deletes_the_rest(self):
        arts = [art(1, "build-1", 1), art(2, "build-2", 3), art(3, "build-3", 2),
                art(4, "sarif", 1), art(5, "sarif", 2)]
        self.assertEqual(sorted(a["id"] for a in ac.plan(arts, keep=1)), [1, 3, 4])

    def test_keep_two(self):
        arts = [art(i, f"b-{i}", i) for i in range(1, 6)]
        self.assertEqual(sorted(a["id"] for a in ac.plan(arts, keep=2)), [1, 2, 3])

    def test_expired_artifacts_are_neither_deleted_nor_counted_as_kept(self):
        arts = [art(1, "b-1", 1), art(2, "b-2", 5, expired=True)]
        self.assertEqual(ac.plan(arts, keep=1), [])

    def test_keep_zero_deletes_every_unexpired(self):
        arts = [art(1, "b-1", 1), art(2, "x", 2), art(3, "y", 3, expired=True)]
        self.assertEqual(sorted(a["id"] for a in ac.plan(arts, keep=0)), [1, 2])

    def test_same_time_ties_break_on_id(self):
        arts = [art(7, "b-7", 1), art(9, "b-9", 1)]
        self.assertEqual([a["id"] for a in ac.plan(arts, keep=1)], [7])


class GracePeriod(unittest.TestCase):
    NOW = ac.datetime(2026, 12, 10, 1, 0, tzinfo=ac.timezone.utc)

    def test_young_artifact_past_keep_is_spared(self):
        arts = [art(1, "b-1", 10), art(2, "b-2", 10)]  # both 60 min old at NOW
        arts[1]["created_at"] = "2026-12-10T00:30:00Z"
        arts[0]["created_at"] = "2026-12-10T00:45:00Z"  # newest, kept
        self.assertEqual(ac.plan(arts, keep=1, min_age_minutes=60, now=self.NOW), [])
        self.assertEqual([a["id"] for a in ac.plan(arts, keep=1, min_age_minutes=10, now=self.NOW)], [2])


class Main(unittest.TestCase):
    ENV = {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "t", "GITHUB_API_URL": "https://api.example"}

    def run_main(self, argv, arts):
        calls = []

        def fake(method, url, token):
            calls.append((method, url))
            return 200, {"artifacts": arts} if method == "GET" else {}

        with mock.patch.dict("os.environ", self.ENV, clear=True), \
                mock.patch.object(ac, "_request", side_effect=fake), redirect_stdout(io.StringIO()):
            rc = ac.main(argv)
        return rc, calls

    def test_dry_run_deletes_nothing(self):
        rc, calls = self.run_main(["--dry-run"], [art(1, "b-1", 1), art(2, "b-2", 2)])
        self.assertEqual(rc, 0)
        self.assertEqual([m for m, _ in calls], ["GET"])

    def test_deletes_the_planned_ids_only(self):
        rc, calls = self.run_main([], [art(1, "b-1", 1), art(2, "b-2", 2)])
        self.assertEqual(rc, 0)
        self.assertEqual([c for c in calls if c[0] == "DELETE"],
                         [("DELETE", "https://api.example/repos/o/r/actions/artifacts/1")])

    def test_missing_token_is_usage_error(self):
        with mock.patch.dict("os.environ", {"GITHUB_REPOSITORY": "o/r"}, clear=True), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ac.main([]), 2)

    def test_negative_keep_is_usage_error(self):
        with mock.patch.dict("os.environ", self.ENV, clear=True):
            self.assertEqual(ac.main(["--keep", "-1"]), 2)

    def test_timeout_on_delete_is_reported_not_raised(self):
        def fake(method, url, token):
            if method == "DELETE":
                raise TimeoutError("timed out")
            return 200, {"artifacts": [art(1, "b-1", 1), art(2, "b-2", 2)]}

        with mock.patch.dict("os.environ", self.ENV, clear=True), \
                mock.patch.object(ac, "_request", side_effect=fake), redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(ac.main([]), 1)


if __name__ == "__main__":
    unittest.main()
