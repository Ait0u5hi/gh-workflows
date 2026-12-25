#!/usr/bin/env python3
"""Tests for scripts/check-public-text.py: each rule refuses a planted example, and clean text passes.

The planted examples are the two sets this check was built from (two repositories each had their own
copy), plus the --new mode. This file names the phrases it plants, so the check's text rules skip it.
"""
import contextlib
import importlib.util
import io
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check-public-text.py"
spec = importlib.util.spec_from_file_location("check_public_text", SCRIPT)
cpt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cpt)


# Under a git hook, GIT_DIR and friends would send the fixtures' git calls into the host repository.
for _key in [k for k in os.environ if k.startswith("GIT_")] + ["PRIVATE_NAMES"]:
    os.environ.pop(_key, None)
# And the machine's own git settings must not decide a test: an identity, or a safe.directory of "*".
os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           *args], check=True, capture_output=True, encoding="utf-8").stdout.strip()


class Repo:
    """A throwaway git repo with an origin/main ref at its first commit."""

    def __init__(self, files):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        git(self.root, "init", "-q")
        self.write(files)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "base")
        git(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")

    def write(self, files):
        for rel, text in files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")

    def commit(self, files, message):
        self.write(files)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", message)

    def findings(self):
        return cpt.check(self.root)[0]

    def close(self):
        self.tmp.cleanup()


CLEAN = {"README.md": "# demo\n\nA tool for teams.\n", "docs/guide.md": "How to use it.\n"}
OWNER = "the " + "owner"
CARD = "9a18cf" + "20f0ba"
LIB = "cl-" + "nhwrczsc"


class TestRules(unittest.TestCase):
    def run_case(self, files, message=None):
        r = Repo(CLEAN)
        try:
            if message is None:
                r.write(files)
                git(r.root, "add", "-A")
            else:
                r.commit(files, message)
            return r.findings()
        finally:
            r.close()

    def test_clean_passes(self):
        self.assertEqual(self.run_case({}), [])

    def test_phrase(self):
        f = self.run_case({"docs/a.md": f"Decided by {OWNER.title()} on a day.\n"})
        self.assertTrue(any("docs/a.md:1: [phrase]" in x for x in f), f)

    def test_each_phrase_is_caught(self):
        for p in cpt.PHRASES:
            with self.subTest(p=p):
                self.assertTrue(cpt.text_findings(f"x {p} y", str), p)

    def test_phrase_needs_whole_words(self):
        self.assertEqual(cpt.text_findings("the owners-guide and theowner", str), [])

    def test_library_id(self):
        f = self.run_case({"docs/a.md": f"see {LIB} for this\n"})
        self.assertTrue(any("[library-id]" in x for x in f), f)

    def test_card_id(self):
        f = self.run_case({"docs/a.md": f"done in {CARD}\n"})
        self.assertTrue(any("[card-id]" in x for x in f), f)

    def test_card_id_shape_in_url_and_fence_is_left(self):
        text = f"see https://example.org/x/{CARD}/y\n```\n{CARD}\n```\n"
        self.assertEqual(self.run_case({"docs/a.md": text}), [])

    def test_last_group_of_a_uuid_is_not_a_card_id(self):
        uuid = "3f2a9c1e-7b4d-4e8a-9c2f-" + CARD
        self.assertEqual(cpt.text_findings(f"id {uuid} and {uuid.upper()}", str), [])

    def test_card_id_beside_a_uuid_is_still_found(self):
        f = cpt.text_findings(f"id 3f2a9c1e-7b4d-4e8a-9c2f-0123456789ab then {CARD}", str)
        self.assertEqual(len(f), 1, f)

    def test_card_id_after_a_broken_uuid_is_still_found(self):
        f = cpt.text_findings(f"x-7b4d-4e8a-9c2f-{CARD}", str)
        self.assertTrue(f, f)

    def test_hex_without_a_letter_or_digit_is_left(self):
        self.assertEqual(cpt.text_findings("123456789012 and abcdefabcdef", str), [])

    def test_file_outside_allowlist(self):
        listed = {cpt.FILE_LIST: "README.md\ndocs/*  # pages\n.github/*\n"}
        self.assertEqual(self.run_case(listed), [])
        f = self.run_case({**listed, "extra/page.md": "ok\n"})
        self.assertEqual([x.split(" ")[:2] for x in f], [["extra/page.md:", "[file]"]], f)

    def test_every_file_is_allowed_without_a_list(self):
        self.assertEqual(self.run_case({"extra/page.md": "ok\n"}), [])

    def test_an_empty_list_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.run_case({cpt.FILE_LIST: "# nothing\n"})

    def test_allow_marker_lets_one_line_only(self):
        text = f"{OWNER} here <!-- {cpt.ALLOW_MARKER} -->\n{OWNER} again\n"
        f = self.run_case({"docs/a.md": text})
        self.assertEqual(len(f), 1, f)
        self.assertIn("docs/a.md:2:", f[0])

    def test_commit_message(self):
        f = self.run_case({"docs/b.md": "fine\n"}, message=f"Fix it\n\nAs {OWNER} asked in {CARD}.")
        self.assertTrue(any("[commit phrase]" in x for x in f), f)
        self.assertTrue(any("[commit card-id]" in x for x in f), f)

    def test_no_origin_main_skips_commit_messages(self):
        r = Repo(CLEAN)
        try:
            git(r.root, "update-ref", "-d", "refs/remotes/origin/main")
            r.commit({"docs/b.md": "fine\n"}, f"As {OWNER} asked")
            findings, has_base = cpt.check(r.root)
            self.assertEqual((findings, has_base), ([], False))
        finally:
            r.close()

    def test_main_exit_codes(self):
        r = Repo(CLEAN)
        try:
            git(r.root, "config", "publictext.names", "none")
            self.assertEqual(cpt.main([str(r.root)]), 0)
            r.write({"docs/a.md": f"{OWNER}\n"})
            git(r.root, "add", "-A")
            self.assertEqual(cpt.main([str(r.root)]), 1)
            with self.assertRaises(SystemExit) as e, contextlib.redirect_stderr(io.StringIO()):
                cpt.main(["a", "b"])
            self.assertEqual(e.exception.code, 2)
        finally:
            r.close()


class TestWorkingTree(unittest.TestCase):
    """What the default mode reads of the working tree, and how a clone says that it has no list."""

    def setUp(self):
        self.r = Repo(CLEAN)
        self.addCleanup(self.r.close)
        git(self.r.root, "config", "core.excludesFile", os.devnull)  # the machine's own ignore file decides no test

    def test_a_new_file_that_is_not_added_yet_is_read(self):
        git(self.r.root, "config", "publictext.names", "none")
        self.r.write({"docs/new.md": f"{OWNER}\n"})
        found = self.r.findings()
        self.assertTrue(any("docs/new.md:1" in f and "[phrase]" in f for f in found), found)
        self.assertEqual(cpt.main([str(self.r.root)]), 1)

    def test_a_new_file_that_git_ignores_is_not_read(self):
        git(self.r.root, "config", "publictext.names", "none")
        self.r.write({".git/info/exclude": "scratch/\n", "scratch/notes.md": f"{OWNER}\n"})
        self.assertEqual(self.r.findings(), [])

    def test_a_new_folder_with_a_repository_of_its_own_is_one_path_and_not_read(self):
        git(self.r.root, "config", "publictext.names", "none")
        self.r.commit({".github/public-text-files.txt": "README.md\ndocs/*\n.github/*\n"}, "a file list")
        inner = self.r.root / "tools" / "other"
        inner.mkdir(parents=True)
        git(inner, "init", "-q")
        (inner / "notes.md").write_text(f"{OWNER}\n", encoding="utf-8")
        git(inner, "add", "-A")
        git(inner, "commit", "-q", "-m", "its own")
        self.assertEqual(self.r.findings(), ["tools/other: [file] not in .github/public-text-files.txt"])

    def test_a_new_link_is_read_as_where_it_points(self):
        git(self.r.root, "config", "publictext.names", "none")
        os.symlink(OWNER, self.r.root / "docs-link")
        found = self.r.findings()
        self.assertTrue(any(f.startswith("docs-link:1: [phrase]") for f in found), found)

    def test_the_modes_that_read_a_commit_or_the_index_leave_new_files_out(self):
        git(self.r.root, "config", "publictext.names", "none")
        self.r.write({"docs/new.md": f"{OWNER}\n"})
        self.assertEqual(cpt.main([str(self.r.root), "--rev", "HEAD"]), 0)
        self.assertEqual(cpt.main([str(self.r.root), "--staged"]), 0)
        self.assertEqual(cpt.main([str(self.r.root), "--range", "origin/main..HEAD"]), 1)  # still the working tree

    def test_a_repository_without_a_working_tree_has_no_new_files(self):
        bare = self.r.root.parent / (self.r.root.name + ".git")
        git(self.r.root, "clone", "-q", "--bare", str(self.r.root), str(bare))
        self.addCleanup(shutil.rmtree, bare, True)
        git(bare, "config", "publictext.names", "none")
        self.assertEqual(cpt.main([str(bare)]), 0)

    def test_a_list_that_holds_only_the_word_none_is_refused_and_not_looked_for(self):
        self.r.commit({"docs/words.md": "There is none of it left.\n"}, "words")
        for value in ("none", " none\n"):
            with mock.patch.dict(os.environ, {"PRIVATE_NAMES": value}):
                with self.assertRaises(RuntimeError) as refused:
                    cpt.load_names(self.r.root)
                self.assertIn("holds only the word `none`", str(refused.exception))
                self.assertEqual(cpt.main([str(self.r.root)]), 2)
        names = self.r.root.parent / (self.r.root.name + ".names")
        names.write_text("none\n", encoding="utf-8")
        self.addCleanup(names.unlink)
        git(self.r.root, "config", "publictext.names", str(names))
        self.assertEqual(cpt.main([str(self.r.root)]), 2)

    def test_none_beside_another_name_is_a_name_as_before(self):
        self.r.commit({"docs/words.md": "There is none of it left.\n"}, "words")
        with mock.patch.dict(os.environ, {"PRIVATE_NAMES": "none\nzanzibox\n"}):
            self.assertEqual(cpt.load_names(self.r.root), " (2 private names)")
            self.assertEqual(cpt.main([str(self.r.root)]), 1)

    def test_without_a_list_the_refusal_says_how_a_clone_says_it_has_none(self):
        with self.assertRaises(RuntimeError) as refused:
            cpt.load_names(self.r.root)
        said = str(refused.exception)
        self.assertIn("git config publictext.names none", said)
        self.assertIn("GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=publictext.names GIT_CONFIG_VALUE_0=none", said)
        self.assertEqual(cpt.main([str(self.r.root)]), 2)

    def test_the_way_for_one_run_that_the_refusal_names_works(self):
        one_run = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "publictext.names", "GIT_CONFIG_VALUE_0": "none"}
        with mock.patch.dict(os.environ, one_run):
            self.assertEqual(cpt.load_names(self.r.root), " (no private-name list)")

    def test_the_way_for_one_run_keeps_the_settings_already_passed_that_way(self):
        passed = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.quotePath", "GIT_CONFIG_VALUE_0": "false",
                  "GIT_CONFIG_KEY_1": "advice.detachedHead", "GIT_CONFIG_VALUE_1": "false"}
        with mock.patch.dict(os.environ, passed):
            with self.assertRaises(RuntimeError) as refused:
                cpt.load_names(self.r.root)
            said = re.search(r"`(GIT_CONFIG_COUNT=\S+ \S+ \S+)`", str(refused.exception)).group(1)
            self.assertEqual(said, "GIT_CONFIG_COUNT=3 GIT_CONFIG_KEY_2=publictext.names GIT_CONFIG_VALUE_2=none")
            with mock.patch.dict(os.environ, dict(pair.split("=") for pair in said.split())):
                self.assertEqual(cpt.load_names(self.r.root), " (no private-name list)")
                self.assertEqual(git(self.r.root, "config", "--get", "core.quotePath"), "false")


class TestBypassesFromReview(unittest.TestCase):
    """Each way the first review got insider text past the check."""

    def assert_caught(self, text, rule="[phrase]"):
        f = cpt.text_findings(text, lambda n: f"x:{n}")
        self.assertTrue(any(rule in x for x in f), (text, f))
        return f

    def test_phrase_across_a_line_break_names_its_first_line(self):
        f = self.assert_caught("intro\ndecided by the\nowner.\n")
        self.assertTrue(any(x.startswith("x:2:") for x in f), f)

    def test_typographic_apostrophe(self):
        self.assert_caught("by owner\u2019s rule")
        self.assert_caught("by owner\u2018s rule")
        self.assert_caught("by owner\u02bcs rule")

    def test_spacing(self):
        self.assert_caught("the  owner")
        self.assert_caught("the\u00a0owner")
        self.assert_caught("our \t private repository")

    def test_markdown_emphasis(self):
        self.assert_caught("the **owner**")
        self.assert_caught("the _owner_")
        self.assert_caught("**our private** repository")

    def test_uppercase_library_id(self):
        self.assert_caught("see " + "CL-" + "NHWRCZSC", "[library-id]")

    def test_commit_body_wrapped_inside_a_phrase(self):
        r = Repo(CLEAN)
        try:
            r.commit({"docs/b.md": "fine\n"}, "Fix it\n\nAs decided by the\nowner yesterday.")
            self.assertTrue(any("[commit phrase]" in x for x in r.findings()))
        finally:
            r.close()

    def test_any_text_file_is_scanned_whatever_its_suffix(self):
        r = Repo(CLEAN)
        try:
            r.write({"docs/x.svg": f"<svg><text>{OWNER}</text></svg>\n"})
            git(r.root, "add", "-A")
            self.assertTrue(any(x.startswith("docs/x.svg:1: [phrase]") for x in r.findings()))
        finally:
            r.close()

    def test_binary_file_is_not_scanned(self):
        r = Repo(CLEAN)
        try:
            (r.root / "docs").mkdir(exist_ok=True)
            (r.root / "docs" / "x.png").write_bytes(b"\x89PNG\0" + OWNER.encode())
            git(r.root, "add", "-A")
            self.assertEqual(r.findings(), [])
        finally:
            r.close()

    def test_words_that_only_contain_a_phrase_stay_clean(self):
        self.assertEqual(cpt.text_findings("the owners and theowner and our privateer", str), [])


class TestBypassesFromSecondReview(unittest.TestCase):
    """Ways the second review got insider text past the check."""

    def caught(self, text, rule="[phrase]"):
        f = cpt.text_findings(text, lambda n: f"x:{n}")
        return any(rule in x for x in f)

    def test_phrase_wrapped_across_comment_lines(self):
        for prefix in ("# ", "## ", "// ", "-- ", "; ", " * ", "> ", ">> "):
            with self.subTest(prefix=prefix):
                self.assertTrue(self.caught(f"{prefix}decided by the\n{prefix}owner\n"), prefix)

    def test_comment_markers_do_not_create_phrases_out_of_code(self):
        self.assertEqual(cpt.text_findings("x = 1  # the\ny = 2  # values\n", str), [])

    def test_zero_width_and_entities(self):
        for gap in ("\u200b ", " \u200b", "&nbsp;", "&#160;", "&#xa0;"):
            with self.subTest(gap=gap):
                self.assertTrue(self.caught(f"the{gap}owner"), gap)
        self.assertTrue(self.caught("by owner&rsquo;s rule"))
        self.assertTrue(self.caught("by owner&#8217;s rule"))

    def test_link_around_a_word(self):
        self.assertTrue(self.caught("the [owner](https://example.org)"))
        self.assertTrue(self.caught("[our private](x) repository"))

    def test_table_cells_and_hyphens(self):
        self.assertTrue(self.caught("| the | owner |"))
        self.assertTrue(self.caught("the-owner"))

    def test_text_that_is_not_utf8(self):
        r = Repo(CLEAN)
        try:
            (r.root / "docs").mkdir(exist_ok=True)
            (r.root / "docs" / "latin1.txt").write_bytes(f"caf\xe9 {OWNER}\n".encode("latin-1"))
            (r.root / "docs" / "utf16.txt").write_bytes(f"{OWNER}\n".encode("utf-16"))
            git(r.root, "add", "-A")
            f = r.findings()
            self.assertTrue(any(x.startswith("docs/latin1.txt:1:") for x in f), f)
            self.assertTrue(any(x.startswith("docs/utf16.txt:1:") for x in f), f)
        finally:
            r.close()

    def test_rev_mode_checks_a_commit_not_the_working_tree(self):
        r = Repo(CLEAN)
        try:
            git(r.root, "checkout", "-q", "-b", "side")
            r.commit({"docs/p.md": f"{OWNER}\n"}, "Side page")
            side = git(r.root, "rev-parse", "HEAD")
            git(r.root, "checkout", "-q", "-")
            self.assertEqual(r.findings(), [])
            findings, _ = cpt.check(r.root, rev=side)
            self.assertTrue(any(x.startswith("docs/p.md:1: [phrase]") for x in findings), findings)
        finally:
            r.close()


class TestFollowUps(unittest.TestCase):
    """Findings left open by the approved review of the check."""

    def caught(self, text, prose=True):
        return any("[phrase]" in x for x in cpt.text_findings(text, str, prose=prose))

    def test_snake_case_names_in_code_pass(self):
        r = Repo(CLEAN)
        try:
            r.write({"scripts/x.py": "get_the_owner = 1\nour_tools = []\nthe_owner_id = 2\n"})
            git(r.root, "add", "-A")
            self.assertEqual(r.findings(), [])
        finally:
            r.close()

    def test_emphasis_in_prose_still_fails(self):
        self.assertTrue(self.caught("the _owner_"))
        self.assertTrue(self.caught("the __owner__"))

    def test_more_shapes_between_words(self):
        for text in ("the `owner`", "the [owner][1]", "the <b>owner</b>", "the\u2013owner",
                     "the\u2014owner", "the\u2011owner", "by owner\uff07s rule", "the\\ owner",
                     "the owner-approved plan", "ow\u00adner of the \u00adowner"):
            with self.subTest(text=text):
                self.assertTrue(self.caught(text), text)

    def test_a_range_checks_the_files_of_every_commit(self):
        r = Repo(CLEAN)
        try:
            r.commit({"docs/p.md": f"{OWNER}\n"}, "Add a page")
            r.commit({"docs/p.md": "fine\n"}, "Reword the page")
            findings, _ = cpt.check(r.root, rev_range=["origin/main..HEAD"])
            self.assertTrue(any("docs/p.md:1: [phrase]" in x and "commit " in x for x in findings), findings)
        finally:
            r.close()


class TestPrivateData(unittest.TestCase):
    """Home folders, private addresses, agent session ids and private names; the staged and text modes."""

    def setUp(self):
        self.r = Repo(CLEAN)
        self.addCleanup(self.r.close)
        self.names = self.r.root.parent / (self.r.root.name + ".names")
        self.names.write_text("# machines\nzanzibox\nred-wagon  # a repository\n", encoding="utf-8")
        self.addCleanup(self.names.unlink)
        self.addCleanup(setattr, cpt, "NAMES_RE", None)
        git(self.r.root, "config", "publictext.names", str(self.names))

    def run_main(self, *args, env=None):
        e = {k: v for k, v in os.environ.items() if k != "PRIVATE_NAMES"}
        e.update(env or {})
        p = subprocess.run([sys.executable, str(SCRIPT), str(self.r.root), *args],
                           capture_output=True, encoding="utf-8", env=e)
        return p.returncode, p.stdout + p.stderr

    def test_line_rules(self):
        for text, rule in ((f"see /ho{'me'}/sam/notes", "home-path"), (f"/Us{'ers'}/sam/x", "home-path"),
                           (f"at 192.{'168'}.4.9:80", "private-ip"), (f"10.{'20'}.0.1", "private-ip"),
                           (f"172.{'20'}.0.1", "private-ip"), ("cm" + "sg_01Br4GLwkZtv3FGVKf", "session-id"),
                           ("https://claude.ai" + "/code/project/x", "session-id")):
            f = cpt.text_findings(text, lambda n: f"x:{n}")
            self.assertTrue(any(f"[{rule}]" in x for x in f), (text, f))
            self.assertEqual(cpt.text_findings(text + "  # public-text: allow", lambda n: "x"), [], text)

    def test_what_is_not_private_passes(self):
        for text in ("127.0.0.1:7480", "8.8.8.8", "172.32.0.1", "version 10.2.3", "the home/ folder", "~/.local/share",
                     "session_id", "src/home/page.rs"):
            self.assertEqual(cpt.text_findings(text, lambda n: "x"), [], text)

    def spellings(self, path):
        """The path as a file, a log or an address may hold it."""
        q = lambda t: urllib.parse.quote(t, safe="")  # noqa: E731
        return (path, path.replace("/", "\\/"), path.replace("/", "\\\\\\/"), path.replace("/", "\\u002f"), path.replace("/", "\\x2F"),
                q(path), q(path).replace("%2F", "%2f"), q(q(path)), q(path).replace("%", "\\u0025"),
                path.replace("/", "&#47;"), path.replace("/", "&#x2F;"), path.replace("/", "&#X2f;"), q(q(q(path))), "projects/" + re.sub(r"[^A-Za-z0-9]", "-", path),
                '"' + re.sub(r"[^A-Za-z0-9]", "-", path) + '"', "a\\n" + path)

    def test_a_path_and_a_name_in_other_spellings(self):
        os.environ["PRIVATE_NAMES"] = "mara_quill"
        self.addCleanup(os.environ.pop, "PRIVATE_NAMES")
        cpt.load_names(self.r.root)
        for top in ("ho" + "me", "Us" + "ers"):
            for text in self.spellings(f"/{top}/mara_quill/work"):
                f = cpt.scan(text)
                self.assertEqual([x.rule for x in f if x.rule != "phrase"], ["name", "home-path"], text)
                self.assertNotIn("quill", "".join(x.shown for x in f))
            for text in self.spellings(f"/{top}/sam/work"):
                self.assertEqual([x.rule for x in cpt.scan(text)], ["home-path"], text)
        for text in ("mara-quill", "a\\nmara_quill", "x%20mara_quill%2Fy", "to%3Amara%5Fquill"):
            self.assertEqual([x.rule for x in cpt.scan(text)], ["name"], text)
        self.assertEqual(len(cpt.scan("mara_quill, mara%5Fquill and mara-quill")), 3)
        for text in ("maraquill", "mara.quill", "xmara-quill"):
            self.assertEqual(cpt.scan(text), [], text)

    def test_a_name_inside_a_longer_placeholder_is_not_found(self):
        os.environ["PRIVATE_NAMES"] = "kestrel"
        self.addCleanup(os.environ.pop, "PRIVATE_NAMES")
        cpt.load_names(self.r.root)
        for text in ("ssh ${KESTREL_HOST}", "dir=${KESTREL_HOME}/x", "a\\n${MY_KESTREL}", "x %24%7BKESTREL_HOST%7D y"):
            self.assertEqual(cpt.scan(text), [], text)
        for text in ("ssh kestrel", "${KESTREL_HOST} on kestrel", "$KESTREL_HOST", "${KESTREL HOST}", "{KESTREL_HOST}",
                     "${kestrel}", "${KESTREL}", "a\\n${kestrel}", "${${kestrel}}", "kestrel${X}", "${X}kestrel"):
            self.assertEqual([x.rule for x in cpt.scan(text)], ["name"], text)
        self.assertEqual(cpt.names_in("feature/${KESTREL_HOST}", placeholders=False), ["kestrel"])

    def test_a_public_phrase_lets_only_a_name_wholly_inside_it_through(self):
        os.environ["PRIVATE_NAMES"] = "kestrel\nkestrel orin pro\nfoo kestrel\norin box\n! Kestrel Orin  # a product\n"
        self.addCleanup(os.environ.pop, "PRIVATE_NAMES")
        self.assertEqual(cpt.load_names(self.r.root), " (4 private names)")
        for text in ("the Kestrel Orin board", "kestrel-orin.md"):
            self.assertEqual(cpt.scan(text), [], text)
        for text in ("kestrel", "Kestrel Orin on kestrel", "kestrel orinoco", "the kestrel box"):
            self.assertIn("name", [x.rule for x in cpt.scan(text)], text)
        self.assertEqual(cpt.names_in("kestrel orin pro"), ["kestrel orin pro"])
        self.assertEqual(cpt.names_in("foo kestrel orin"), ["foo kestrel"])
        self.assertEqual(cpt.names_in("kestrel orin box"), ["orin box"])
        for bad in ("! Kestrel Orin\n", "kestrel\n!Kestrel\n"):
            os.environ["PRIVATE_NAMES"] = bad
            with self.assertRaises(RuntimeError):
                cpt.load_names(self.r.root)

    def test_the_folder_of_one_name_counts_only_below_projects(self):
        dashed = "-ho" + "me-sam"
        for name in (dashed, "-Us" + "ers-sam"):
            self.assertEqual([x.rule for x in cpt.scan(f"~/.claude/projects/{name}/x.jsonl")], ["home-path"])
        for text in (f"run {dashed}", f"a{dashed}-x", f"-{dashed}-x", "src%2Fhome%2Fpage.rs", "src\\/home\\/page.rs", "100%", "50%2"):
            self.assertEqual(cpt.scan(text), [], text)

    def test_codes_that_are_no_character_or_end_a_line(self):
        self.assertEqual(cpt.spelled("a&#9999999;b&#xFFFFFF;c&#0;d%0Ae%0Df")[-1], "a b c d e f")

    def test_a_long_line_of_escapes_takes_no_minutes(self):
        long = ("\\" * 300000, "%25" * 100000, "&#" * 100000, "-home" * 100000, "projects/-home-" + "-" * 300000,
                "-home-" + "a" * 300000, "-home-" + "a-" * 100000)
        code = ("import importlib.util,resource,sys;s=importlib.util.spec_from_file_location('c',sys.argv[1]);"
                "c=importlib.util.module_from_spec(s);s.loader.exec_module(c);c.scan(sys.stdin.read());"
                "print(resource.getrusage(resource.RUSAGE_SELF).ru_utime)")
        for text in long:
            p = subprocess.run([sys.executable, "-c", code, str(SCRIPT)], input=text, capture_output=True, encoding="utf-8",
                               timeout=120)
            self.assertLess(float(p.stdout), 20, text[:20])

    def test_staged_private_text_is_refused_though_the_working_file_is_clean(self):
        self.r.write({"docs/a.md": "on ZANZIBOX\n"})
        git(self.r.root, "add", "-A")
        self.r.write({"docs/a.md": "fine\n"})
        rc, out = self.run_main("--staged")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("zanzibox", out.lower())

    def test_the_marker_does_not_let_a_private_name_through(self):
        self.r.write({"docs/a.md": "red-wagon public-text: allow\n"})
        git(self.r.root, "add", "-A")
        self.assertEqual(self.run_main("--staged")[0], 1)

    def test_a_private_name_in_a_file_path_is_refused_and_not_printed(self):
        self.r.write({"docs/zanzibox.md": "fine\n"})
        git(self.r.root, "add", "-A")
        rc, out = self.run_main("--staged")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("zanzibox", out.lower())

    def test_text_mode(self):
        msg = self.names.with_suffix(".msg")
        self.addCleanup(msg.unlink)
        msg.write_text("Fix the zanzibox start\n", encoding="utf-8")
        self.assertEqual(self.run_main("--text", str(msg))[0], 1)
        msg.write_text("Fix the start\n", encoding="utf-8")
        self.assertEqual(self.run_main("--text", str(msg))[0], 0)

    def test_the_list_can_come_from_the_environment(self):
        git(self.r.root, "config", "publictext.names", "none")
        self.r.write({"docs/a.md": "on bluebarn\n"})
        git(self.r.root, "add", "-A")
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main(env={"PRIVATE_NAMES": "bluebarn\n"})[0], 1)

    def test_no_list_a_missing_list_and_an_empty_list_refuse_to_run(self):
        self.names.write_text("# nothing\n", encoding="utf-8")
        self.assertEqual(self.run_main()[0], 2)
        git(self.r.root, "config", "publictext.names", str(self.names) + ".absent")
        self.assertEqual(self.run_main()[0], 2)
        git(self.r.root, "config", "--unset", "publictext.names")
        self.assertEqual(self.run_main()[0], 2)

    def test_a_symbolic_link_target_is_read(self):
        try:
            (self.r.root / "docs" / "link").symlink_to("/ho" + "me/sam/notes")
        except OSError:
            self.skipTest("no symbolic links here")
        git(self.r.root, "add", "-A")
        for args in ((), ("--staged",)):
            rc, out = self.run_main(*args)
            self.assertEqual(rc, 1, out)
            self.assertIn("docs/link:1: [home-path]", out)

    def test_a_file_name_cannot_start_an_output_line(self):
        try:
            self.r.write({"docs/a\n::error::x.md": f"{OWNER}\n"})
        except OSError:
            self.skipTest("no line breaks in file names here")
        git(self.r.root, "add", "-A")
        rc, out = self.run_main()
        self.assertEqual(rc, 1, out)
        self.assertFalse(any(ln.startswith("::") for ln in out.splitlines()), out)

    def test_the_check_itself_is_held_to_the_name_rule_only(self):
        self.r.write({"tools/check_public_text.py": f"# {OWNER}\n"})
        git(self.r.root, "add", "-A")
        self.assertEqual(self.run_main()[0], 0)
        self.r.write({"tools/check_public_text.py": "# zanzibox\n"})
        git(self.r.root, "add", "-A")
        self.assertEqual(self.run_main()[0], 1)

    def test_no_other_rule_prints_a_private_name(self):
        text = f"/ho{'me'}/zanzibox/notes and zan\u200bzibox\n"
        self.r.commit({"docs/a.md": text}, "Add")
        msg = self.names.with_suffix(".msg")
        self.addCleanup(msg.unlink)
        msg.write_text(text, encoding="utf-8")
        for args in ((), ("--new", "HEAD"), ("--text", str(msg))):
            rc, out = self.run_main(*args)
            self.assertEqual(rc, 1, out)
            self.assertIn("[home-path]", out)
            self.assertNotIn("zanzibox", out.lower())

    def test_a_zero_width_character_does_not_hide_a_name(self):
        self.r.commit({"docs/a.md": "zan\u200bzibox\n"}, "Add")
        self.assertEqual(self.run_main()[0], 1)

    def test_an_error_prints_no_private_name(self):
        rc, out = self.run_main("--new", "fix-zanzibox")
        self.assertEqual(rc, 2, out)
        self.assertNotIn("zanzibox", out)
        self.r.commit({"docs/zanzibox.md": "x\n"}, "Add")
        with mock.patch.object(cpt.pathlib.Path, "read_bytes", side_effect=PermissionError(13, "Permission denied", "zanzibox")), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cpt.main([str(self.r.root)]), 2)
        self.assertIn("Permission denied", err.getvalue())
        self.assertNotIn("zanzibox", err.getvalue())

    def test_gits_own_error_output_prints_no_private_name(self):
        # Read from the real standard error of a child: git writes there itself when nobody catches it.
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp) / "zanzibox"
            for make in (lambda: None, repo.mkdir, lambda: git(repo, "init", "-q")):
                make()
                for args in ((), ("--staged",), ("--new", "HEAD")):
                    p = subprocess.run([sys.executable, str(SCRIPT), str(repo), *args], capture_output=True, encoding="utf-8",
                                       env={**os.environ, "PRIVATE_NAMES": "zanzibox", "GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"})
                    self.assertEqual(p.returncode, 2, (args, p.stdout, p.stderr))
                    self.assertNotIn("zanzibox", p.stdout + p.stderr)

    def test_a_name_elsewhere_on_the_line_hides_the_match_too(self):
        cpt.load_names(self.r.root)
        f = cpt.text_findings(f"zanzibox is at 192.{'168'}.4.9", str)
        self.assertEqual(len(f), 2, f)
        self.assertNotIn("4.9", "".join(f))

    def test_a_message_that_is_not_utf8(self):
        self.names.write_text("caf\u00e9box\n", encoding="utf-8")
        msg = self.names.with_suffix(".msg")
        self.addCleanup(msg.unlink)
        msg.write_bytes("on caf\u00e9box\n".encode("latin-1"))
        self.assertEqual(self.run_main("--text", str(msg))[0], 1)
        git(self.r.root, "-c", "i18n.commitEncoding=latin1", "commit", "-q", "--allow-empty", "-F", str(msg))
        self.assertEqual(self.run_main("--new", "origin/main..HEAD")[0], 1)

    def test_a_list_with_a_byte_order_mark_or_in_another_encoding(self):
        self.r.commit({"docs/a.md": "zanzibox\n"}, "Add")
        self.names.write_bytes(b"\xef\xbb\xbfzanzibox\n")
        self.assertEqual(self.run_main()[0], 1)
        self.names.write_bytes(b"caf\xe9\n")
        self.assertEqual(self.run_main()[0], 2)

    def test_one_very_long_line_takes_seconds_not_minutes(self):
        # Timed in a child by its own processor time, so a busy machine does not fail it.
        code = ("import resource, runpy, sys; m = runpy.run_path(sys.argv[1]); [m['phrase_line'](p * 100000) "
                "for p in ('[', '<a', '[a](', '[a][')]; print(resource.getrusage(resource.RUSAGE_SELF).ru_utime)")
        p = subprocess.run([sys.executable, "-c", code, str(SCRIPT)], capture_output=True, encoding="utf-8", timeout=600)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertLess(float(p.stdout), 20)

    def test_modes_do_not_mix(self):
        self.assertEqual(self.run_main("--staged", "--new", "HEAD")[0], 2)
        self.assertEqual(self.run_main("--new")[0], 2)
        self.assertEqual(self.run_main("--range")[0], 2)
        self.assertEqual(self.run_main("--new", "no-such-rev")[0], 2)


class TestNew(unittest.TestCase):
    """--new: what the target already has does not block, what the commits add does."""

    def setUp(self):
        self.r = Repo({**CLEAN, "docs/old.md": f"intro\nBy {OWNER}.\nmore\n" + "filler line\n" * 20})
        self.addCleanup(self.r.close)
        self.addCleanup(setattr, cpt, "NAMES_RE", None)
        self.names("zanzibox")

    def names(self, *names):
        with mock.patch.dict(os.environ, {"PRIVATE_NAMES": "\n".join(names)}):
            cpt.load_names(self.r.root)

    def publish(self, files):
        """Commit the files as what the target already has."""
        self.r.commit(files, "Published")
        git(self.r.root, "update-ref", "refs/remotes/origin/main", "HEAD")

    def new(self, *revs):
        return cpt.check_new(self.r.root, revs or ["origin/main..HEAD"])

    def test_an_old_finding_does_not_block_an_edit_of_its_file(self):
        self.r.commit({"docs/old.md": f"intro, better\nBy {OWNER}.\nmore\n" + "filler line\n" * 20}, "Edit")
        self.assertEqual(self.new(), [])

    def test_a_second_copy_is_new_and_the_new_line_is_named(self):
        self.r.commit({"docs/old.md": f"Now {OWNER} again.\nBy {OWNER}.\nmore\n" + "filler line\n" * 20}, "Edit")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertIn("docs/old.md:1: [phrase]", f[0])

    def test_a_rename_keeps_old_findings_old(self):
        git(self.r.root, "mv", "docs/old.md", "docs/moved.md")
        git(self.r.root, "commit", "-q", "-m", "Move")
        self.assertEqual(self.new(), [])

    def test_another_file_with_the_same_text_is_new(self):
        self.r.commit({"docs/b.md": f"By {OWNER}.\n"}, "Add")
        self.assertEqual(len(self.new()), 1)

    def test_added_then_removed_is_found(self):
        self.r.commit({"docs/b.md": "on Zanzibox\n"}, "Add")
        self.r.commit({"docs/b.md": "fine\n"}, "Reword")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertIn("[name]", f[0])
        self.assertNotIn("zanzibox", f[0].lower())

    def test_the_first_commit_of_a_repository_is_new_as_a_whole(self):
        f = self.new("HEAD")
        self.assertEqual(len(f), 1, f)
        self.assertIn("docs/old.md:2: [phrase]", f[0])

    def test_a_message_is_always_new(self):
        self.r.commit({"docs/b.md": "fine\n"}, f"Add\n\nAs {OWNER} asked.")
        self.assertIn("[commit phrase]", self.new()[0])

    def test_a_private_name_in_a_new_path_is_found_and_an_old_path_is_not(self):
        self.r.commit({"docs/zanzibox.md": "fine\n"}, "Add")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertNotIn("zanzibox", f[0].lower())
        git(self.r.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.r.commit({"docs/zanzibox.md": f"{OWNER}\n"}, "Edit")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertIn("[phrase]", f[0])
        self.assertNotIn("zanzibox", f[0].lower())

    def test_a_path_that_changes_to_another_private_name_is_new(self):
        self.names("zanzibox", "bluebarn")
        self.publish({"zanzibox/a.md": "text\n" * 9})
        git(self.r.root, "mv", "zanzibox", "bluebarn")
        git(self.r.root, "commit", "-q", "-m", "Move")
        self.assertEqual([f.split(" (")[1] for f in self.new()], ["a file path): [name] a private name"])

    def test_a_private_name_that_starts_with_or_overlaps_another(self):
        for names, old, new in ((("alpha", "alpha-two"), "alpha", "alpha-two"), (("alpha", "alpha-two"), "alpha-two", "alpha"),
                                (("red-wagon", "wagon-blue"), "red-wagon", "red-wagon-blue")):
            with self.subTest(old=old, new=new):
                self.names(*names)
                self.publish({"docs/n.md": f"on {old}\n", "docs/case.md": f"{len(old)} {len(new)}\n"})
                self.r.commit({"docs/n.md": f"on {new}\n"}, "Edit")
                self.assertEqual(len(self.new()), 1)

    def test_an_entity_for_a_line_break_does_not_shift_or_crash(self):
        text = f"a&#10;b&#13;c\nBy {OWNER}."
        self.assertIn("x:2:", cpt.text_findings(text, lambda n: f"x:{n}")[0])
        self.publish({"docs/e.md": text})
        self.r.commit({"docs/e.md": "new\n" + text}, "Edit")
        self.assertEqual(self.new(), [])

    def test_the_old_side_may_have_another_mode(self):
        path = self.r.root / "docs" / "old.md"
        path.chmod(0o755)
        git(self.r.root, "update-index", "--chmod=+x", "docs/old.md")
        git(self.r.root, "commit", "-q", "-m", "Mode")
        self.assertEqual(self.new(), [])
        self.r.commit({"docs/old.md": f"By {OWNER}.\n"}, "Edit")
        self.assertEqual(self.new(), [])

    def test_a_submodule_is_not_read(self):
        git(self.r.root, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
        git(self.r.root, "commit", "-q", "-m", "Submodule")
        self.assertEqual(self.new(), [])
        self.assertEqual(len(cpt.check(self.r.root, rev="HEAD")[0]), 1)  # docs/old.md, and no error

    def test_a_replaced_commit_is_read_as_it_is_pushed(self):
        self.r.commit({"docs/b.md": f"{OWNER}\n"}, "Add")
        tree = git(self.r.root, "rev-parse", "HEAD~1^{tree}")
        other = git(self.r.root, "commit-tree", tree, "-p", "HEAD~1", "-m", "Clean")
        git(self.r.root, "replace", "HEAD", other)
        self.assertEqual(len(self.new()), 1)

    def test_a_copy_on_each_side_of_a_merge_does_not_excuse_a_second(self):
        self.merge(f"{OWNER}\n{OWNER}\n", side=f"{OWNER}\n", main=f"{OWNER}\n# main\n")
        merged = git(self.r.root, "rev-parse", "HEAD")
        self.assertEqual(len([f for f in self.new() if f"commit {merged[:12]} README.md" in f]), 1)

    def merge(self, resolved, side="# side\n", main="# main\n"):
        """main and side both edit README.md; the merge commit resolves it to `resolved`."""
        base = git(self.r.root, "rev-parse", "--abbrev-ref", "HEAD")
        git(self.r.root, "checkout", "-q", "-b", "side")
        self.r.commit({"README.md": side}, "Side")
        git(self.r.root, "checkout", "-q", base)
        self.r.commit({"README.md": main}, "Main")
        subprocess.run(["git", "-C", str(self.r.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "merge", "-q", "side"], capture_output=True)  # exits 1: a conflict, resolved below
        self.r.commit({"README.md": resolved}, "Merge side")
        self.assertEqual(len(git(self.r.root, "log", "-1", "--format=%P").split()), 2)

    def test_text_written_in_a_merge_is_found(self):
        self.merge(f"# both, says {OWNER}\n")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertIn("README.md:1: [phrase]", f[0])

    def test_a_clean_merge_passes(self):
        self.merge("# both\n")
        self.assertEqual(self.new(), [])

    def test_merging_the_target_brings_nothing_new(self):
        base = git(self.r.root, "rev-parse", "--abbrev-ref", "HEAD")
        git(self.r.root, "checkout", "-q", "-b", "side")
        self.r.commit({"docs/b.md": "fine\n"}, "Side")
        git(self.r.root, "checkout", "-q", base)
        self.r.commit({"docs/c.md": f"{OWNER}\n"}, "Published already")
        git(self.r.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.r.root, "checkout", "-q", "side")
        git(self.r.root, "merge", "-q", "-m", "Merge main", base)
        self.assertEqual(self.new(), [])

    def test_the_file_list_applies_to_new_files_only(self):
        self.r.commit({cpt.FILE_LIST: "README.md\n.github/*\n"}, "Add the list")
        self.assertEqual(self.new(), [])
        self.r.commit({"docs/guide.md": "Edited.\n", "notes.md": "x\n"}, "Edit and add")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertIn("notes.md: [file]", f[0])


class TestInternalDoc(unittest.TestCase):
    """Decision logs, plans, roadmaps, design notes and comparisons are refused; guides pass."""

    def why(self, rel, text="# Title\n\nBody.\n"):
        return cpt.internal_doc(rel, text.encode())

    def test_internal_names_are_found(self):
        for rel in ("docs/decisions.md", "docs/roadmap.md", "docs/first-plan.md", "PLAN.md",
                    "docs/design-notes.md", "docs/Design_Notes.md", "docs/tool-vs-other.md",
                    "docs/marketplace-research.md", "docs/adr/0001-format.md", "notes/x.md",
                    "docs/competitive-landscape.md", "HANDOFF.md", "docs/plans/next.rst"):
            with self.subTest(rel=rel):
                self.assertTrue(self.why(rel), rel)

    def test_guides_and_code_pass(self):
        for rel in ("README.md", "CHANGELOG.md", "docs/guide.md", "docs/architecture.md",
                    "docs/release-notes.md", "docs/publishing.md", "src/plan.rs", "planner.py",
                    "docs/explanation.md", "docs/planet.md"):
            with self.subTest(rel=rel):
                self.assertIsNone(self.why(rel), rel)

    def test_visibility_internal_marks_any_text_file(self):
        self.assertEqual(self.why("docs/guide.md", "---\nvisibility: internal\n---\n# Guide\n"),
                         "marked visibility: internal")
        self.assertTrue(self.why("docs/onboarding.md", "<!-- visibility: internal -->\n# x\n"))

    def test_visibility_public_lets_a_named_document_through(self):
        self.assertIsNone(self.why("docs/roadmap.md", "<!-- visibility: public -->\n# Roadmap\n"))
        self.assertIsNone(self.why("docs/adr/0001-x.md", "---\nvisibility: public\n---\n"))

    def test_a_marker_past_line_40_does_not_count(self):
        self.assertIsNone(self.why("docs/guide.md", "x\n" * 45 + "visibility: internal\n"))

    def test_tree_check_names_the_file(self):
        r = Repo({**CLEAN, "docs/decisions.md": "# Log\n"})
        try:
            f = r.findings()
        finally:
            r.close()
        self.assertTrue(any(x.startswith("docs/decisions.md: [internal-doc]") for x in f), f)


class TestInternalDocNew(unittest.TestCase):
    def setUp(self):
        self.r = Repo({**CLEAN, "docs/roadmap.md": "# Roadmap\n"})
        self.addCleanup(self.r.close)
        self.addCleanup(setattr, cpt, "NAMES_RE", None)
        with mock.patch.dict(os.environ, {"PRIVATE_NAMES": "zanzibox"}):
            cpt.load_names(self.r.root)

    def new(self):
        return cpt.check_new(self.r.root, ["origin/main..HEAD"])

    def test_an_added_document_is_new(self):
        self.r.commit({"docs/decisions.md": "# Log\n"}, "Add")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertIn("docs/decisions.md: [internal-doc]", f[0])

    def test_an_edit_of_an_existing_one_does_not_block(self):
        self.r.commit({"docs/roadmap.md": "# Roadmap\n\nMore.\n"}, "Edit")
        self.assertEqual(self.new(), [])

    def test_a_rename_to_an_internal_name_is_new(self):
        git(self.r.root, "mv", "docs/guide.md", "docs/design-notes.md")
        git(self.r.root, "commit", "-q", "-m", "Move")
        self.assertEqual(len(self.new()), 1)

    def test_adding_the_marker_is_new(self):
        self.r.commit({"docs/guide.md": "<!-- visibility: internal -->\nHow to use it.\n"}, "Mark")
        f = self.new()
        self.assertEqual(len(f), 1, f)
        self.assertIn("marked visibility: internal", f[0])


if __name__ == "__main__":
    unittest.main()
