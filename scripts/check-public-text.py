#!/usr/bin/env python3
"""Check that a repository reads as an open project: text written for an outside reader.

A secret scan looks for keys. This check looks for what is not a key but should not be in public
text either: private names, machine paths and addresses, ids of private systems, and phrases written
for insiders. It refuses (exit 1), naming file:line and the rule:

  phrase      internal-voice phrases: "the owner", "owner's", "our private", "our tools",
              "our fleet", "private while" (any letter case, whole words). A phrase is found
              across a line break (also when each line starts with a comment or quote marker:
              #, //, --, ;, *, >), extra, no-break or zero-width spaces, soft hyphens, HTML
              entities and tags, inline code marks, Markdown links (inline or reference), a
              table-cell bar, a backslash, or a hyphen or dash between its words, with a
              typographic or full-width apostrophe, and when a hyphen follows it (the owner-led).
              In code files (anything but .md, .mdx, .txt, .rst and suffix-less files such as
              LICENSE) an underscore is part of a name, so snake_case names such as our_tools
              pass; in prose and commit messages it is an emphasis mark and does not.
              The finding names the phrase's first line;
  library-id  ids of a private research library: cl-/q-/an-/src- followed by 8 letters or
              digits, in any letter case;
  card-id     a 12-character hex token with at least one letter and one digit (the shape of an
              internal work-card id), outside fenced code blocks, URLs and UUIDs (8-4-4-4-12
              hex, whose last group has the same shape);
  home-path   a path inside a named person's home folder (/home/NAME/, /Users/NAME/), also in other
              spellings (see "Spellings");
  private-ip  an address from the private ranges 10/8, 172.16/12 and 192.168/16;
  session-id  an id or link of an agent session or chat (session_..., cse_..., cmsg_..., chan_...,
              claude.ai/code/ and claude.ai/chat/ links);
  name        a name from the maintainer's private list (see "Private names"), in text or in a file
              path. The name itself is never printed, and neither is what another rule finds on a line
              that holds one: build logs of a public repository are public;
  file        a file outside the repository's own file list (see "File list");
  internal-doc a document written for the maintainers, not for users (see "Internal documents").

What is checked:

  (default)        every file of the working tree that git tracks, and every new one that it does not
                   ignore (written, not yet added; what git ignores is what `git status` leaves out,
                   by the repository's and the machine's ignore files; a new folder with a repository
                   of its own is one path, and its files are not read), plus the commits of
                   origin/main..HEAD when
                   origin/main exists: each message, and each file a commit changes as it is in that
                   commit, so text added by one commit and removed by the next is still found.
  --rev REV        the files of that commit instead of the working tree.
  --range REV...   (last) the commits `git log REV...` lists, instead of origin/main..HEAD. The files
                   are still the working tree's, unless --rev names a commit.
  --staged         only the staged files (a pre-commit hook).
  --text FILE      only that text ("-" for standard input): a commit message, or a pull request's
                   title and body.
  --new REV...     (last) only what the commits `git rev-list REV...` lists ADD: each message, and in
                   each changed file the findings its parent commits do not already have. For a
                   push to a repository with older findings: they do not block, new ones do. Findings
                   are counted per file and text, following renames, so a finding that only moves
                   within its file is not new, and a second copy of it is.

Not read: author and committer lines, and the messages of annotated tags.

Private names. The names to keep out (machines, private repositories, people) cannot be listed in
a public repository, since the list would publish them. They come from outside it: the environment
variable PRIVATE_NAMES (the list itself, for CI) or the file named by the git config key
publictext.names. One name per line, "#" starts a comment, whole words, any letter case. A name of
several words is found only when it stands on one line; see "Spellings" for how it may be written. The config
value "none" says this clone has no list, which is right for an outside contributor. With neither
set the check refuses to run (exit 2), so a forgotten setup is never read as "clean". "none" is a word
of the config key only: a list that holds nothing but that word, in PRIVATE_NAMES or in the file, is
refused (exit 2) as a mistake, and the refusal says how a clone without a list says so.

Placeholders and public phrases. A placeholder such as ${MAIN_HOST} (a dollar sign, braces, letters,
digits and underscores) stands for a value kept outside the repository, so a name inside one is not a
finding when the placeholder's key is more than the name: ${KESTREL_HOST} passes, ${KESTREL} does not.
This holds in every spelling (see "Spellings"), and not in ref names and identities (push-check.py).
A line of the list that starts with "!" is a public phrase, not a name: a name that stands wholly
inside it is not a finding ("!Acme Falcon" for a public product whose name holds a private one). As in
a name, a dash may stand for any character in the phrase that is no letter or digit. A name that only
overlaps the phrase, or stands next to it, is still found. A phrase equal to a name is an error (exit 2).
Before this, a list line could not start with "!".

Spellings. The line rules (home-path, private-ip, session-id, name) also read each line with its
escapes undone, up to three deep: backslashes before a slash (JSON), the codes \\u00XX, \\xXX, \\n, \\r
and \\t, percent codes (a web address) and numeric HTML entities. home-path also finds the name Claude
Code gives a project's folder, the path with a dash for every other character (-home-NAME-repo): after
"projects/", or with two or more names after "-home-". In a private name, a character that is no letter
or digit may also be a dash. Not found: base64, a path joined in another way, and the home folder of
Windows (a private name in them is found where it stands as a word).

File list. Every file is allowed unless the repository has .github/public-text-files.txt: one glob
per line ("*" also matches "/"), "#" starts a comment. Then a file that matches no line is a
finding. The list is read from the same place as the files: the working tree, the index or the commit.
An empty list is an error (exit 2).

Internal documents. Code and guides for users are public; decision logs and records (ADRs), plans,
roadmaps, design notes, comparisons with other tools, market or peer research, handoffs and
retrospectives are not, and belong in a private repository. A document is a file whose suffix is in
DOC_SUFFIXES. One is internal when a word of its name (split at "-", "_", "." and spaces, any letter
case) is in INTERNAL_WORDS, when two words of it are a pair in INTERNAL_PAIRS ("design notes"), when
a folder on its path is in INTERNAL_DIRS ("docs/adr/0001-x.md"), or, for any text file whatever its
name, when one of its first 40 lines is "visibility: internal" (front matter, or inside an HTML
comment). A document meant for the public that only has such a name says so: one of its first 40
lines is "visibility: public" (in Markdown: <!-- visibility: public -->). The finding names the
reason. In --new mode a file is a finding only where the commit makes it internal: added, renamed
to such a name, or given the marker; a file that already was one does not block.

To let one line through, end it with the marker `public-text: allow` (in Markdown, inside an HTML
comment: <!-- public-text: allow -->). The marker lets exactly that line through, never the next. It
never lets a private name through.

Every file that is text is scanned, whatever its suffix: UTF-16 with a byte-order mark,
otherwise anything with no NUL byte (UTF-8, or Latin-1 when it is not valid UTF-8). The target of a
symbolic link is scanned as text. Binary files are held to the file and name rules on their path only.
This script and its tests name the phrases they look for, so only the name and file rules apply to files
with their names (SELF below), here and in a repository that carries a copy.

Usage: check-public-text.py [repo-root] [--staged | --text FILE | --new REV... | [--rev REV] [--range REV...]]
Exit 0 clean, 1 findings, 2 usage, setup or git error.
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import html
import os
import pathlib
import re
import subprocess
import sys
import urllib.parse

FILE_LIST = ".github/public-text-files.txt"
SELF = ("check-public-text.py", "check_public_text.py", "test_check_public_text.py")  # file names, in any folder
ALLOW_MARKER = "public-text: allow"

PHRASES = ("the owner", "owner's", "our private", "our tools", "our fleet", "private while")
# Between words: whitespace (a line break, a no-break space), emphasis and inline-code marks, a
# table-cell bar, a backslash, a hyphen or dash. An underscore joins only in prose (see below).
_GAP_CODE = r"(?:[\s\u00a0*~`|\\\-\u2010\u2011\u2012\u2013\u2014\u2015])+"
_GAP_PROSE = r"(?:[\s\u00a0*_~`|\\\-\u2010\u2011\u2012\u2013\u2014\u2015])+"
_APOS = "['\u2018\u2019\u02bc\uff07]"


def _phrase_re(gap, edge):
    alt = "|".join(gap.join(re.escape(w).replace("'", _APOS) for w in p.split(" ")) for p in PHRASES)
    return re.compile(r"(?i)(?<!" + edge + r")(?:" + alt + r")(?!" + edge + r")")


# Word edges: a letter or digit always continues a word; in code an underscore does too.
PHRASE_RE = _phrase_re(_GAP_PROSE, r"[A-Za-z0-9]")
PHRASE_RE_CODE = _phrase_re(_GAP_CODE, r"[A-Za-z0-9_]")
PROSE_SUFFIXES = {".md", ".mdx", ".txt", ".rst", ""}
LIBRARY_RE = re.compile(r"(?i)(?<![\w-])(?:cl|q|an|src)-[a-z0-9]{8}(?![\w-])")
CARD_RE = re.compile(r"(?i)(?<![0-9a-z])(?=[0-9a-f]{0,11}[a-f])(?=[0-9a-f]{0,11}[0-9])[0-9a-f]{12}(?![0-9a-z])")
HOME_RE = re.compile(r"(?<![\w.])/(?:home|Users)/[A-Za-z_][\w.-]*(?=/|\b)")
# The path with dashes. One name after -home- may be an option (-home-dir), so it counts only after projects/.
DASHED_RE = re.compile(r"(?:(?<=projects/)|(?<![\w-]))-(?:home|Users)-(?:(?<=projects/-home-)|(?<=projects/-Users-)"
                       r"|(?=[A-Za-z0-9]+-+[A-Za-z0-9]))[A-Za-z0-9][A-Za-z0-9-]*")
IP_RE = re.compile(r"(?<![\d.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}(?![\d.]*\d)")
SESSION_RE = re.compile(r"(?<![A-Za-z0-9])(?:session|cse|cmsg|chan)_[A-Za-z0-9]{16,}|claude\.ai/(?:code|chat)/[\w/-]+")
LINE_RULES = (("home-path", HOME_RE), ("home-path", DASHED_RE), ("private-ip", IP_RE), ("session-id", SESSION_RE))
NAMES_RE = None  # set by load_names()
PUBLIC_RE = None  # the list's "!" phrases, set by load_names()
PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
ESCAPE_RE = re.compile(r"(?<!\\)\\+(?:(?=/)|(?:u00|x)([0-9A-Fa-f]{2})|[nrt])|&#(?:[xX]([0-9A-Fa-f]{1,6})|([0-9]{1,7}));")
URL_RE = re.compile(r"https?://\S+")
UUID_RE = re.compile(r"(?i)(?<![0-9a-z-])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-z-])")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
ZERO_WIDTH_RE = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
# Bounded, and no bracket inside a bracket: one very long line must not take minutes.
LINK_RE = re.compile(r"\[([^\[\]]{0,1000})\](?:\([^)]{0,1000}\)|\[[^\[\]]{0,1000}\])")
TAG_RE = re.compile(r"</?[A-Za-z][^<>]*>")
# A comment or quote marker at the start of a line: #, //, --, ;, a block-comment *, > (nested).
PREFIX_RE = re.compile(r"^\s*(?:#+|//+|--|;+|\*+(?!\*)|>(?:\s*>)*)[ \t]?")

# Internal documents (see "Internal documents" above).
DOC_SUFFIXES = {".md", ".mdx", ".markdown", ".txt", ".rst", ".adoc", ".org", ".docx", ".odt", ".pdf"}
INTERNAL_WORDS = {
    "decision", "decisions", "adr", "adrs", "roadmap", "roadmaps", "plan", "plans", "planning",
    "comparison", "comparisons", "compare", "vs", "versus", "competitive", "competitor", "competitors",
    "alternatives", "market", "marketplace", "survey", "landscape", "peers", "handoff", "handoffs",
    "retro", "retrospective", "postmortem", "brainstorm", "backlog", "todo", "internal",
}
INTERNAL_PAIRS = {("design", "notes"), ("design", "note"), ("meeting", "notes"), ("session", "notes"),
                  ("working", "notes"), ("research", "notes"), ("design", "doc"), ("design", "docs")}
INTERNAL_DIRS = {"adr", "adrs", "decisions", "plans", "planning", "roadmap", "design-notes", "research",
                 "handoffs", "internal", "notes", "rfcs-internal"}
VISIBILITY_RE = re.compile(r"(?im)^\s*(?:<!--\s*|#\s*|//\s*)?visibility\s*:\s*[\"']?(internal|public)\b")


def no_list_how():
    """How a clone says that it has no list. The second way is git's own, for a copy whose settings cannot be
    written; it is numbered after the settings this environment already passes that way, which it would replace."""
    count = os.environ.get("GIT_CONFIG_COUNT", "")
    n = int(count) if count.isascii() and count.isdigit() else 0
    return ("A clone without a list says so in git's settings: `git config publictext.names none`, or for one run "
            f"`GIT_CONFIG_COUNT={n + 1} GIT_CONFIG_KEY_{n}=publictext.names GIT_CONFIG_VALUE_{n}=none` before the "
            "command")


def load_names(root):
    """Set NAMES_RE from PRIVATE_NAMES or the file in git config publictext.names. Returns a note for
    the result line. Raises RuntimeError when neither is set, when the list is missing or empty, or when
    all it holds is the config key's word "none"."""
    global NAMES_RE, PUBLIC_RE
    PUBLIC_RE = None
    text = os.environ.get("PRIVATE_NAMES", "")
    if not text.strip():
        p = subprocess.run(["git", "-C", str(root), "config", "--get", "publictext.names"],
                           capture_output=True, encoding="utf-8", errors="replace")
        value = p.stdout.strip()
        if value == "none":
            NAMES_RE = None
            return " (no private-name list)"
        if not value:
            raise RuntimeError("no private-name list: set PRIVATE_NAMES to the names themselves, or `git config "
                               "publictext.names <file>`. " + no_list_how())
        try:
            text = pathlib.Path(value).expanduser().read_text(encoding="utf-8")
        except OSError as e:
            raise RuntimeError(f"cannot read the private-name list: {e.strerror}") from None
        except UnicodeDecodeError:
            raise RuntimeError("the private-name list is not UTF-8") from None
    if text.strip() == "none":  # the config key's word: as a list it would be looked for as a name, in every file
        raise RuntimeError("the private-name list holds only the word `none`, which is the git setting's word "
                           "and no name to look for. " + no_list_how())
    entries = [n for n in (ln.split("#", 1)[0].strip() for ln in text.lstrip("\ufeff").splitlines()) if n]
    names = [n for n in entries if not n.startswith("!")]
    public = [n[1:].strip() for n in entries if n.startswith("!") and n[1:].strip()]
    if not names:
        raise RuntimeError("the private-name list is empty")
    same = {re.sub(r"[^a-z0-9]+", "-", n.lower()) for n in names} & {re.sub(r"[^a-z0-9]+", "-", n.lower()) for n in public}
    if same:
        raise RuntimeError(f"{len(same)} public phrase(s) in the private-name list equal a name and would switch it off")
    NAMES_RE = re.compile(r"(?i)(?<![A-Za-z0-9])(?=(" + _alternatives(names) + r")(?![A-Za-z0-9]))")
    if public:
        PUBLIC_RE = re.compile(r"(?i)(?<![A-Za-z0-9])(?:" + _alternatives(public) + r")(?![A-Za-z0-9])")
    return f" ({len(names)} private names)"


def _alternatives(names):
    """Longest first: a name that starts with another one, or overlaps the next one, counts (NAMES_RE puts them
    in a lookahead). A dash may stand for any character that is no letter or digit (see "Spellings")."""
    return "|".join("".join(c if c.isalnum() else "-" if c == "-" else f"[{re.escape(c)}-]" for c in n)
                    for n in sorted(names, key=len, reverse=True))


def _unescape(m):
    code = m.group(1) or m.group(2)
    n = int(code, 16) if code else int(m.group(3)) if m.group(3) else None
    if n is None:
        return "" if m.group(0).endswith("\\") else " "  # before a slash; \\n, \\r, \\t
    return chr(n) if 32 <= n < 0x110000 else " "


def spelled(line):
    """The line, and the line with one, two and three layers of escapes undone (see "Spellings")."""
    out = [line]
    while len(out) < 4 and ("\\" in line or "%" in line or "&#" in line):
        line = re.sub(r"[\r\n]", " ", urllib.parse.unquote(ESCAPE_RE.sub(_unescape, line)))
        if line == out[-1]:
            break
        out.append(line)
    return out


def found_in(rx, line, group=0):
    """What rx finds in the line in any spelling. The same text in two spellings is one find: as many of it count as
    the spelling with the most has."""
    most = collections.Counter()
    for text in spelled(line):
        most |= collections.Counter(m.group(group) for m in rx.finditer(text))
    return list(most.elements())


def _exempt(line, m, placeholders):
    """Whether the name NAMES_RE found at m stands wholly inside a public phrase, or inside a placeholder whose key
    is longer than the name (${NAME} itself is the name, published)."""
    a, b = m.start(1), m.start(1) + len(m.group(1))
    if PUBLIC_RE and any(p.start() <= a and b <= p.end() for p in PUBLIC_RE.finditer(line)):
        return True
    name = re.sub(r"[^a-z0-9]", "_", m.group(1).lower())
    return placeholders and any(p.start() <= a and b <= p.end() and p.group(1).lower() != name
                                for p in PLACEHOLDER_RE.finditer(line))


def names_in(text, placeholders=True):
    """The private names in a text, in lower case. placeholders=False: a placeholder is no exception (ref names
    and identities, where it has no meaning)."""
    if not NAMES_RE:
        return []
    most = collections.Counter()
    for line in spelled(ZERO_WIDTH_RE.sub("", text)):
        most |= collections.Counter(m.group(1) for m in NAMES_RE.finditer(line) if not _exempt(line, m, placeholders))
    return [n.lower() for n in most.elements()]


def phrase_line(line):
    """The line as phrase matching sees it: entities decoded, zero-width characters and link
    syntax removed, and a leading comment or quote marker dropped, so that a phrase wrapped over
    two comment lines reads as one."""
    line = TAG_RE.sub("", line)
    line = re.sub(r"[\r\n]", " ", ZERO_WIDTH_RE.sub("", html.unescape(line)))  # &#10; must not add a line
    line = LINK_RE.sub(r"\1", line)
    return PREFIX_RE.sub("", line, count=1)


Finding = collections.namedtuple("Finding", "line rule shown key")


def scan(text, code_aware=True, prose=True, names_only=False):
    """Every finding in one text. Phrases are matched over the whole text, so one split across lines is
    found; the rest is matched line by line. `key` identifies the matched text (never printed)."""
    out, fenced, kept, named = [], False, [], set()

    def add(n, rule, matched):
        matched = re.sub(r"\s+", " ", matched)
        hidden = n in named or names_in(matched)
        out.append(Finding(n, rule, "(not shown: a private name is there)" if hidden else repr(matched),
                           (rule, matched.lower())))

    for n, line in enumerate(text.splitlines(), 1):
        for name in names_in(line):
            named.add(n)
            out.append(Finding(n, "name", "a private name (not shown)", ("name", name)))
        if names_only:
            continue
        allowed = ALLOW_MARKER in line
        if not allowed:
            for rule, rx in LINE_RULES:
                for matched in found_in(rx, line):
                    add(n, rule, matched)
        if code_aware and FENCE_RE.match(line):
            fenced = not fenced
            kept.append("")
            continue
        if allowed:
            kept.append("")
            continue
        kept.append(phrase_line(line))
        for m in LIBRARY_RE.finditer(line):
            add(n, "library-id", m.group(0))
        if not fenced:
            for m in CARD_RE.finditer(UUID_RE.sub(" ", URL_RE.sub(" ", line))):
                add(n, "card-id", m.group(0))
    joined = "\n".join(kept)
    for m in (PHRASE_RE if prose else PHRASE_RE_CODE).finditer(joined):
        add(joined.count("\n", 0, m.start()) + 1, "phrase", m.group(0))
    return sorted(out, key=lambda f: f.line)


def scan_file(rel, data):
    """The findings of one file's bytes (None: not read)."""
    text = None if data is None else decode(data)
    if text is None:
        return []
    suffix = pathlib.PurePosixPath(rel).suffix
    return scan(text, code_aware=suffix in {".md", ".mdx"}, prose=suffix in PROSE_SUFFIXES,
                names_only=pathlib.PurePosixPath(rel).name in SELF)  # names its own rules' phrases; private names are still refused


def text_findings(text, where, code_aware=True, prose=True):
    """The printed form of scan(); `where(n)` names line n (1-based)."""
    return [f"{where(f.line)}: [{f.rule}] {f.shown}" for f in scan(text, code_aware, prose)]


def message_findings(sha, message):
    return [f"commit {sha[:12]} line {f.line}: [commit {f.rule}] {f.shown}"
            for f in scan(message, code_aware=False)]


def printable(rel):
    """A path as one line of output: a file name may hold a line break or bytes that are not UTF-8."""
    return rel if rel.isprintable() else ascii(rel)


def file_list(data):
    """The globs of a FILE_LIST's bytes; None (every file is allowed) when there is no such file."""
    if data is None:
        return None
    globs = [g for g in (ln.split("#", 1)[0].strip() for ln in data.decode("utf-8", "replace").splitlines()) if g]
    if not globs:
        raise RuntimeError(f"{FILE_LIST} is empty; delete it to allow every file")
    return globs


def outside(globs, rel):
    return globs is not None and not any(fnmatch.fnmatchcase(rel, g) for g in globs)


def internal_doc(rel, data):
    """Why the file is an internal document, or None (see "Internal documents")."""
    text = None if data is None else decode(data)
    head = "\n".join(text.splitlines()[:40]) if text is not None else ""
    marks = {m.lower() for m in VISIBILITY_RE.findall(head)}
    if "internal" in marks:
        return "marked visibility: internal"
    path = pathlib.PurePosixPath(rel)
    if path.suffix.lower() not in DOC_SUFFIXES or "public" in marks:
        return None
    for folder in path.parts[:-1]:
        if folder.lower() in INTERNAL_DIRS:
            return f"in a folder named {folder}"
    words = [w for w in re.split(r"[-_. ]+", path.stem.lower()) if w]
    for w in words:
        if w in INTERNAL_WORDS:
            return f"its name has the word {w}"
    for pair in zip(words, words[1:]):
        if pair in INTERNAL_PAIRS:
            return f"its name has the words {' '.join(pair)}"
    return None


def internal_finding(where, why):
    return (f"{where}: [internal-doc] {why}: a document for maintainers goes in a private repository; "
            "if it is for users, put `visibility: public` in its first lines")


def git_env():
    """A local `git replace` must not hide what a push sends."""
    return {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}


def git_bytes(root, *args):
    p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, env=git_env())
    if p.returncode != 0:
        raise RuntimeError(f"git {args[0]}: {p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout


def git(root, *args):
    return git_bytes(root, *args).decode("utf-8", "surrogateescape")


def has_rev(root, rev):
    return subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "-q", rev + "^{object}"],
                          capture_output=True).returncode == 0


def decode(data):
    """The text of a file's bytes, or None when it is binary."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def plain(data):
    """The text of a message: read like a file, and never skipped as binary."""
    text = decode(data)
    return data.decode("utf-8", "replace") if text is None else text


class Objects:
    """Reads git objects through one `git cat-file --batch` process."""

    def __init__(self, root):
        git_bytes(root, "rev-parse", "--git-dir")  # an unusable repository: an error that main() can filter
        self.proc = subprocess.Popen(["git", "-C", str(root), "cat-file", "--batch"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=git_env())

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.proc.wait()

    def find(self, spec):
        """The object's bytes, or None when git has no such object."""
        self.proc.stdin.write(spec.encode() + b"\n")
        self.proc.stdin.flush()
        header = self.proc.stdout.readline()
        if header.endswith(b" missing\n"):
            return None
        fields = header.split()
        if len(fields) != 3:
            raise RuntimeError(f"cannot read git object {spec}")
        data = self.proc.stdout.read(int(fields[2]))
        self.proc.stdout.read(1)
        return data

    def read(self, sha):
        data = self.find(sha)
        if data is None:
            raise RuntimeError(f"git object {sha} is missing")
        return data


GITLINK = "160000"  # a submodule: a commit id, no content of this repository


def staged(root, objects):
    """(path, bytes or None) for every staged added, copied, modified or renamed file."""
    for rel, (_old, mode, sha) in changes(root, "diff-index", "--cached", "HEAD" if has_rev(root, "HEAD")
                                          else git(root, "hash-object", "-t", "tree", os.devnull).strip()).items():
        yield rel, (None if mode == GITLINK else objects.read(sha))


def tracked(root, rev, objects):
    """(path, bytes or None) for every file of the working tree, or of the commit `rev`. The working tree's are
    the files git tracks and the new ones it does not ignore, so a file that was written and not yet added is
    read too. None marks a file that is not read (a submodule, or one missing from the working tree)."""
    if rev is None:
        new = []
        if git(root, "rev-parse", "--is-inside-work-tree").strip() == "true":  # a bare repository has no new files
            # A new folder with a repository of its own is listed as one path, with "/" at its end. Like a
            # submodule's, its path is judged and its files are not read.
            new = [rel.rstrip("/")
                   for rel in git(root, "ls-files", "-z", "--others", "--exclude-standard").split("\0")]
        for rel in filter(None, git(root, "ls-files", "-z").split("\0") + new):
            path = pathlib.Path(root) / rel
            if path.is_symlink():
                yield rel, os.fsencode(os.readlink(path))
            else:
                yield rel, (path.read_bytes() if path.is_file() else None)
        return
    for entry in filter(None, git(root, "ls-tree", "-r", "-z", rev).split("\0")):
        meta, _, rel = entry.partition("\t")
        mode, _kind, sha = meta.split()
        yield rel, (None if mode == GITLINK else objects.read(sha))


def changes(root, *diff):
    """{new path: ((old path, old mode, old sha) or None, new mode, new sha)} of a raw git diff, without
    deletions. A renamed file keeps its old side; an added (or copied) one has none."""
    fields = iter(git(root, *diff[:1], "-r", "-M", "--raw", "-z", "--no-abbrev", *diff[1:]).split("\0"))
    out = {}
    for meta in fields:
        if not meta.startswith(":"):
            continue  # the commit id line of diff-tree --root, or the end
        old_mode, new_mode, old_sha, new_sha, status = meta[1:].split()
        old = new = next(fields)
        if status[0] in "RC":
            new = next(fields)
        if status[0] != "D":
            out[new] = (None if status[0] in "AC" else (old, old_mode, old_sha), new_mode, new_sha)
    return out


def files_findings(files, globs):
    findings = []
    for rel, data in files:
        if names_in(rel):
            findings.append("(a file path): [name] a private name (not shown)")
            continue
        if outside(globs, rel):
            findings.append(f"{printable(rel)}: [file] not in {FILE_LIST}")
        why = internal_doc(rel, data)
        if why:
            findings.append(internal_finding(printable(rel), why))
        findings += [f"{printable(rel)}:{f.line}: [{f.rule}] {f.shown}" for f in scan_file(rel, data)]
    return findings


def commits(root, *revs):
    """(sha, [parents]) for each commit of `git rev-list revs...`, newest first."""
    for line in git(root, "rev-list", "--parents", *revs).splitlines():
        sha, *parents = line.split()
        yield sha, parents


def message(objects, sha):
    return plain(objects.read(sha).partition(b"\n\n")[2])


def own_changes(root, sha, parents):
    """(path, [its old sides], new mode, new sha) for each file the commit itself changes: compared with
    every parent, so a file that a merge took unchanged from one of them is not the merge's own."""
    sides = ([changes(root, "diff-tree", p, sha) for p in parents]
             or [changes(root, "diff-tree", "--root", sha)])
    for rel, (_old, mode, blob) in sides[0].items():
        if all(rel in side for side in sides):
            yield rel, [side[rel][0] for side in sides if side[rel][0]], mode, blob


def check(root, rev_range=None, rev=None):
    """(findings, whether commits were checked): the whole tree, and each commit of the range."""
    root = pathlib.Path(root)
    with Objects(root) as objects:
        path = root / FILE_LIST
        globs = file_list(objects.find(f"{rev}:{FILE_LIST}") if rev
                          else path.read_bytes() if path.is_file() else None)
        findings = files_findings(tracked(root, rev, objects), globs)
        if not rev_range and not has_rev(root, "origin/main"):
            return findings, False
        for sha, parents in commits(root, *(rev_range or ["origin/main..HEAD"])):
            findings += message_findings(sha, message(objects, sha))
            for rel, _olds, mode, blob in own_changes(root, sha, parents):
                if names_in(rel):
                    findings.append(f"commit {sha[:12]} (a file path): [name] a private name (not shown)")
                elif mode != GITLINK:
                    findings += [f"commit {sha[:12]} {printable(rel)}:{f.line}: [{f.rule}] {f.shown}"
                                 for f in scan_file(rel, objects.read(blob))]
        return findings, True


def check_new(root, revs):
    """What the commits of `git rev-list revs...` add. Walking commit by commit is complete: anything in
    a pushed tree that the target lacks was added by one of these commits."""
    root = pathlib.Path(root)
    findings = []
    with Objects(root) as objects:
        for sha, parents in commits(root, *revs):
            findings += message_findings(sha, message(objects, sha))
            globs = file_list(objects.find(f"{sha}:{FILE_LIST}"))
            for rel, olds, mode, blob in own_changes(root, sha, parents):
                where = f"commit {sha[:12]} {printable(rel)}"
                if names_in(rel):
                    if set(names_in(rel)) - {name for old in olds for name in names_in(old[0])}:
                        findings.append(f"commit {sha[:12]} (a file path): [name] a private name (not shown)")
                    where = f"commit {sha[:12]} (a file path that is not shown)"
                elif outside(globs, rel) and rel not in [old[0] for old in olds]:
                    findings.append(f"{where}: [file] not in {FILE_LIST}")
                if mode == GITLINK:
                    continue
                data = objects.read(blob)
                why = internal_doc(rel, data)
                if why and not any(old_mode != GITLINK and internal_doc(old_rel, objects.read(old_blob))
                                   for old_rel, old_mode, old_blob in olds):
                    findings.append(internal_finding(where, why))
                found = scan_file(rel, data)
                if not found:
                    continue
                known, old_lines = collections.Counter(), set()
                for old_rel, old_mode, old_blob in olds:
                    if old_mode == GITLINK:
                        continue
                    old = objects.read(old_blob)
                    known |= collections.Counter(f.key for f in scan_file(old_rel, old))  # the larger count
                    old_lines.update((decode(old) or "").splitlines())
                lines = decode(data).splitlines()
                # Name the lines the commit wrote: forgive findings on lines the old file had first.
                fresh = []
                for f in sorted(found, key=lambda f: lines[f.line - 1] not in old_lines):
                    if known[f.key] > 0:
                        known[f.key] -= 1
                    else:
                        fresh.append(f)
                findings += [f"{where}:{f.line}: [{f.rule}] {f.shown}" for f in sorted(fresh, key=lambda f: f.line)]
    return findings


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", nargs="?", default=".", help="the repository (default: the current folder)")
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--text", metavar="FILE")
    ap.add_argument("--rev", metavar="REV")
    # REMAINDER: these take git's own revision arguments (--not, ^x, a..b), so they come last.
    ap.add_argument("--range", nargs=argparse.REMAINDER, metavar="REV")
    ap.add_argument("--new", nargs=argparse.REMAINDER, metavar="REV")
    a = ap.parse_args(argv)
    for name in ("range", "new"):
        if getattr(a, name) is not None and not getattr(a, name):
            ap.error(f"--{name} needs at least one revision argument")
    modes = [a.staged, a.text is not None, a.new is not None, a.rev is not None or a.range is not None]
    if sum(modes) > 1:
        ap.error("--staged, --text, --new and --rev/--range do not go together")
    return a


def main(argv=None):
    a = parse_args(argv)
    sys.stdout.reconfigure(errors="backslashreplace")
    has_base = True
    try:
        names_note = load_names(a.root)
        if a.text is not None:
            data = sys.stdin.buffer.read() if a.text == "-" else pathlib.Path(a.text).read_bytes()
            findings = text_findings(plain(data), lambda n: f"text line {n}", code_aware=False)
        elif a.staged:
            with Objects(a.root) as objects:
                findings = files_findings(staged(a.root, objects), file_list(objects.find(f":{FILE_LIST}")))
        elif a.new is not None:
            findings = check_new(a.root, a.new)
        else:
            findings, has_base = check(a.root, a.range, a.rev)
    except Exception as e:  # a check that did not finish is an error, never "clean"; the text may hold a path
        why = str(e) if isinstance(e, RuntimeError) else getattr(e, "strerror", None) or type(e).__name__
        print(f"check-public-text: {'failed (the message holds a private name)' if names_in(why) else why}",
              file=sys.stderr)
        return 2
    for f in findings:
        print(f"FAIL {f}")
    note = names_note + ("" if has_base else " (no origin/main: commits not checked)")
    if findings:
        print(f"check-public-text: {len(findings)} finding(s){note}")
        return 1
    print(f"check-public-text: clean{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
