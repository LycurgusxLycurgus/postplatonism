"""Deterministic checks for the Postplatonism notebook.

Two modes:

    python check.py repo
    python check.py batch --originals PATH [--base REV] [--expected PATH ...]

``repo`` performs structural checks that do not need the raw sources: receipt
shape and states, target safety, marker uniqueness, quote lengths, and relative
Markdown links.  ``batch`` additionally verifies quotation bytes against the
locally retained originals, requires originals for every new or modified
receipt and every quotation in a changed Markdown document, and audits staged
paths.

The functions at the top are the checker core supplied in the handoff.  They
use explicit exceptions rather than ``assert`` so the checks still run under
``python -O``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path, PurePosixPath


# ---------------------------------------------------------------------------
# Checker core (copied from the handoff)

def require(ok, message):
    if not ok:
        raise ValueError(message)


def content_id(data):
    return hashlib.sha256(data).hexdigest()


def repo_file(root, name):
    path = PurePosixPath(name)
    require(not path.is_absolute() and ".." not in path.parts
            and "\\" not in name and ":" not in name, f"Invalid target: {name}")
    dest = (root / path).resolve()
    require(dest.is_relative_to(root.resolve()) and dest.is_file(),
            f"Missing repository file: {name}")
    return dest


def verify_record(root, source_bytes, record_path):
    record = json.loads(record_path.read_text(encoding="utf-8"))
    key = content_id(source_bytes)
    require(record_path.stem == key == record["source"], "Source hash mismatch")
    lines = source_bytes.decode("utf-8-sig").splitlines()
    covered = set()
    for passage in record["passages"]:
        a, b = passage["start"], passage["end"]
        require(type(a) is int and type(b) is int and 1 <= a <= b <= len(lines),
                f"Invalid line range: {a}, {b}")
        positions = set(range(a, b + 1))
        require(not covered.intersection(positions), "Overlapping passages")
        covered.update(positions)
        state = passage["state"]
        if state == "omit":
            require(passage.get("reason", "").strip(), "Missing omission reason")
            continue
        require(state in {"working", "adopted", "superseded", "unplaced"},
                f"Unknown state: {state}")
        doc = repo_file(root, passage["target"]).read_text(encoding="utf-8")
        marker = marker_line(key, a, b)
        rows = doc.splitlines()
        require(rows.count(marker) == 1, f"Missing or duplicate marker: {marker}")
        first = rows.index(marker) + 1
        require(read_quote(rows, first) == lines[a - 1:b], f"Quote changed: {marker}")
        quote = quote_rows(lines[a - 1:b])
        require(rows[first:first + len(quote)] == quote, f"Quote changed: {marker}")
    needed = {i for i, line in enumerate(lines, 1) if line.strip()}
    require(needed <= covered, f"Missing source lines: {sorted(needed - covered)}")


# ---------------------------------------------------------------------------
# Shared helpers

STATES = {"working", "adopted", "superseded", "unplaced"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
# A source passage is an invisible marker followed by a fenced text block that
# holds the original lines exactly, so Markdown never reinterprets them.
MARKER = re.compile(r"^<!-- source ([0-9a-f]{64}) L([0-9]+)-L([0-9]+) -->$")
QUOTE_OPEN = re.compile(r"^(`{3,})text$")


def marker_line(key, a, b):
    return f"<!-- source {key} L{a}-L{b} -->"


def quote_rows(lines):
    """The exact rows that quote ``lines``: a fence longer than any backtick run inside."""
    longest = max((len(run) for line in lines for run in re.findall(r"`+", line)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence + "text", *lines, fence]


def read_quote(rows, first):
    """Return the quoted lines of the fenced block opening at rows[first], or None."""
    if first >= len(rows):
        return None
    opening = QUOTE_OPEN.fullmatch(rows[first])
    if not opening:
        return None
    fence = opening.group(1)
    for end in range(first + 1, len(rows)):
        if rows[end] == fence:
            return rows[first + 1:end]
    return None
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
LINK = re.compile(
    r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)"
)
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
DOC_DIRS = ("notes", "theories", "archive", "branches")
MARKER_DIRS = {"notes", "theories", "archive", "branches"}
BRANCH_FILES = {
    "branches/ontology.md",
    "branches/epistemology.md",
    "branches/axiology.md",
    "branches/logic.md",
}
ROOT_DOCS = ("README.md", "INDEX.md")
RECORD_DIR = "records"

WHITELIST_ERROR = (
    "Staged path is outside the intake whitelist "
    "(README.md, INDEX.md, branches/*.md, notes/*.md, theories/*.md, "
    "archive/*.md, records/*.json): "
)


class CheckError(ValueError):
    pass


def fail(message):
    raise CheckError(message)


def git(root, *args, check=True, text=True, env=None):
    command = ["git", "-C", str(root), *args]
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
        encoding="utf-8" if text else None,
        errors="strict" if text else None,
        env=env,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        fail(f"git {' '.join(args)} failed: {detail}")
    return result


def git_bytes(root, *args):
    return git(root, *args, text=False).stdout


def git_ref(root, ref):
    result = git(root, "rev-parse", "--verify", "--quiet", ref, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"Invalid JSON in {path.name}: {exc}")
    except OSError as exc:
        fail(f"Cannot read {path.name}: {exc}")


def valid_marker_target(name):
    path = PurePosixPath(name)
    return (
        len(path.parts) >= 2
        and path.parts[0] in MARKER_DIRS
        and path.suffix == ".md"
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in name
        and ":" not in name
        and (path.parts[0] != "branches" or name in BRANCH_FILES)
    )


def structural_record(root, record_path, marker_owner):
    """Check a receipt without access to the original source bytes."""
    record = read_json(record_path)
    require(isinstance(record, dict), f"{record_path.name}: receipt must be an object")
    require(set(record) == {"source", "passages"},
            f"{record_path.name}: receipt keys must be source and passages")

    key = record["source"]
    require(isinstance(key, str) and HEX64.fullmatch(key),
            f"{record_path.name}: source must be 64 lowercase hex digits")
    require(record_path.suffix == ".json" and record_path.stem == key,
            f"{record_path.name}: filename does not match source hash")

    passages = record["passages"]
    require(isinstance(passages, list) and passages,
            f"{record_path.name}: passages must be a non-empty list")

    covered = set()
    for index, passage in enumerate(passages):
        where = f"{record_path.name} passage {index + 1}"
        require(isinstance(passage, dict), f"{where}: passage must be an object")
        allowed = {"start", "end", "state", "target", "reason"}
        require(set(passage) <= allowed, f"{where}: unknown receipt fields")
        require({"start", "end", "state"} <= set(passage),
                f"{where}: missing start, end, or state")
        a, b = passage["start"], passage["end"]
        require(type(a) is int and type(b) is int and 1 <= a <= b,
                f"{where}: invalid line range")
        positions = set(range(a, b + 1))
        require(not covered.intersection(positions), f"{where}: overlapping passages")
        covered.update(positions)

        state = passage["state"]
        require(isinstance(state, str), f"{where}: state must be a string")
        if state == "omit":
            require("reason" in passage and str(passage["reason"]).strip(),
                    f"{where}: missing omission reason")
            require("target" not in passage, f"{where}: omit passages have no target")
            continue
        require(state in STATES, f"{where}: unknown state {state!r}")
        require("reason" not in passage, f"{where}: reason is only valid for omit")
        target = passage.get("target")
        require(isinstance(target, str) and valid_marker_target(target),
                f"{where}: target must be a Markdown file under notes/, theories/, "
                "archive/, or one of the four branch files")
        doc = repo_file(root, target).read_text(encoding="utf-8")
        marker = marker_line(key, a, b)
        rows = doc.splitlines()
        require(rows.count(marker) == 1,
                f"{where}: missing or duplicate marker {marker}")
        quote_length = b - a + 1
        quoted = read_quote(rows, rows.index(marker) + 1)
        require(quoted is not None and len(quoted) == quote_length
                and rows[rows.index(marker) + 1:rows.index(marker) + quote_length + 3]
                == quote_rows(quoted),
                f"{where}: marker is not followed by a {quote_length}-line fenced text quote")
        if marker in marker_owner:
            fail(f"Duplicate source marker across documents: {marker}")
        marker_owner[marker] = target

    return key


def collect_doc_files(root):
    files = []
    for name in ROOT_DOCS:
        path = root / name
        if path.is_file():
            files.append(path)
    for dirname in DOC_DIRS:
        base = root / dirname
        if base.is_dir():
            files.extend(sorted(base.rglob("*.md")))
    return files



ANCHOR = re.compile(r'<a\s+(?:id|name)="([^"]+)"\s*</a>|<a\s+(?:id|name)="([^"]+)"', re.I)
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def heading_slug(text):
    """Approximate the GitHub heading anchor for a Markdown heading."""
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("`", "")
    text = text.lower()
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"\s+", "-", text.strip())
    return text


def anchor_ids(path):
    ids = set()
    fence = None
    for row in path.read_text(encoding="utf-8").splitlines():
        match = FENCE.match(row)
        if fence:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                fence = None
            continue
        if match:
            fence = match.group(1)
            continue
        for anchor in ANCHOR.finditer(row):
            value = anchor.group(1) or anchor.group(2)
            if value:
                ids.add(value)
        heading = HEADING.match(row)
        if heading:
            ids.add(heading_slug(heading.group(2)))
        comment = re.fullmatch(r"<!--\s*id:\s*([^\s]+)\s*-->", row.strip())
        if comment:
            ids.add(comment.group(1))
    return ids


def markdown_links(path):
    """Yield (line number, target) for relative Markdown links.

    Fenced blocks, including source passages, are skipped.  Links inside inline
    code spans are ignored as well.
    """
    rows = path.read_text(encoding="utf-8").splitlines()
    fence = None
    for number, row in enumerate(rows, 1):
        match = FENCE.match(row)
        if fence:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                fence = None
            continue
        if match:
            fence = match.group(1)
            continue
        row = re.sub(r"`[^`]*`", "", row)
        row = re.sub(r"<https?://[^>]+>", "", row)
        for link in LINK.finditer(row):
            yield number, link.group(1)


def check_links(root):
    checked = 0
    for doc in collect_doc_files(root):
        for number, raw in markdown_links(doc):
            target = raw.strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            if not target or target.startswith("#") or target.startswith("//"):
                continue
            if SCHEME.match(target):
                continue
            path_part, _, fragment = target.partition("#")
            if not path_part:
                continue
            target = urllib.parse.unquote(path_part)
            resolved = (doc.parent / target).resolve()
            require(resolved.is_relative_to(root.resolve()),
                    f"{doc.relative_to(root)}:{number}: link escapes repository: {target}")
            require(resolved.is_file(),
                    f"{doc.relative_to(root)}:{number}: broken relative link: {target}")
            if fragment and resolved.suffix.lower() == ".md":
                fragment = urllib.parse.unquote(fragment)
                require(fragment in anchor_ids(resolved),
                        f"{doc.relative_to(root)}:{number}: broken anchor: {target}#{fragment}")
            checked += 1
    return checked


EXPECTED_INDEX_SECTIONS = (
    ("General", None),
    ("Ontology (monadology)", "branches/ontology.md"),
    ("Epistemology (logo-zetesis)", "branches/epistemology.md"),
    ("Axiology (ode-to-the-goat)", "branches/axiology.md"),
    ("Logic (logo-isagoge)", "branches/logic.md"),
)
BRANCH_GROUPS = ("Theories", "Game-systems")
STATUS_LABELS = ("Working", "Draft", "Finished", "Superseded")
STATUS_LINE = re.compile(r"^\*\*Status:\*\*\s*(.*?)\s*$")


def check_status_labels(path):
    """Branch index entries use one status word; provenance lives in receipts."""
    fence = None
    for number, row in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        match = FENCE.match(row)
        if fence:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                fence = None
            continue
        if match:
            fence = match.group(1)
            continue
        status = STATUS_LINE.match(row)
        if status:
            require(status.group(1) in STATUS_LABELS,
                    f"{path.name}:{number}: status must be one of "
                    + ", ".join(STATUS_LABELS) + f"; found {status.group(1)!r}")


def h2_sections(path):
    """Return (intro rows, [(heading, body rows), ...]) outside fences."""
    intro = []
    sections = []
    current = None
    fence = None
    for row in path.read_text(encoding="utf-8").splitlines():
        match = FENCE.match(row)
        if fence:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                fence = None
            if current is not None:
                current[1].append(row)
            else:
                intro.append(row)
            continue
        if match:
            fence = match.group(1)
            if current is not None:
                current[1].append(row)
            else:
                intro.append(row)
            continue
        heading = re.match(r"^##\s+(.+?)\s*$", row)
        if heading:
            current = (heading.group(1), [])
            sections.append(current)
        elif current is None:
            intro.append(row)
        else:
            current[1].append(row)
    return intro, sections


def check_index_structure(root):
    index = root / "INDEX.md"
    intro, sections = h2_sections(index)
    actual = [title for title, _ in sections]
    expected = [title for title, _ in EXPECTED_INDEX_SECTIONS]
    require(actual == expected,
            "INDEX.md must have exactly five level-two sections in this order: "
            + ", ".join(expected))

    intro_text = "\n".join(intro)
    require(re.search(r"\]\(notes/unplaced\.md\)", intro_text),
            "INDEX.md introduction must link Unplaced material at notes/unplaced.md")

    for title, branch in EXPECTED_INDEX_SECTIONS:
        if branch is None:
            continue
        body = "\n".join(dict(sections)[title])
        require(f"]({branch})" in body,
                f"INDEX.md section {title} must link its branch index: {branch}")
        require("**Primitive:**" in body,
                f"INDEX.md section {title} must retain its primitive")
        require("**Fundamental concepts:**" in body,
                f"INDEX.md section {title} must retain its fundamental concepts")
        branch_path = root / branch
        require(branch_path.is_file(), f"Missing branch index: {branch}")
        _, groups = h2_sections(branch_path)
        require([name for name, _ in groups] == list(BRANCH_GROUPS),
                f"{branch} must contain Theories and Game-systems, in that order")
        check_status_labels(branch_path)

    require((root / "map.html").is_file(), "Missing map.html")


def scan_doc_markers(root, marker_owner):
    """A marker may only appear in its receipt's target."""
    for doc in collect_doc_files(root):
        rows = doc.read_text(encoding="utf-8").splitlines()
        for row in rows:
            if not MARKER.fullmatch(row):
                continue
            marker = row
            require(marker in marker_owner,
                    f"Marker without receipt: {doc.relative_to(root)}: {marker}")
            require(doc.relative_to(root).as_posix() == marker_owner[marker],
                    f"Marker in wrong document: {doc.relative_to(root)}: {marker}")


def repo_mode(root):
    require((root / "README.md").is_file(), "Missing README.md")
    require((root / "INDEX.md").is_file(), "Missing INDEX.md")
    check_index_structure(root)
    records = sorted((root / RECORD_DIR).glob("*.json"))
    require(records, "No receipts in records/")
    marker_owner = {}
    keys = set()
    for record_path in records:
        key = structural_record(root, record_path, marker_owner)
        require(key not in keys, f"Duplicate receipt for source {key}")
        keys.add(key)
    scan_doc_markers(root, marker_owner)

    links = check_links(root)
    print(f"repo: OK ({len(records)} receipt(s), {len(marker_owner)} source marker(s), "
          f"{links} relative link(s))")
    return keys


# ---------------------------------------------------------------------------
# Batch checks

def fetch_if_possible(root):
    has_remote = git(root, "remote", check=False).stdout.strip()
    if not has_remote:
        return False
    result = git(root, "fetch", "--prune", "--quiet", check=False)
    if result.returncode != 0:
        fail(f"git fetch failed: {(result.stderr or result.stdout).strip()}")
    return True


def current_base(root, explicit, do_fetch):
    if do_fetch:
        fetch_if_possible(root)
    if explicit:
        rev = git_ref(root, f"{explicit}^{{commit}}")
        require(rev, f"Unknown base revision: {explicit}")
        return rev
    upstream = git_ref(root, "@{upstream}")
    if upstream:
        return upstream
    branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).stdout.strip()
    if branch:
        remote_ref = git_ref(root, f"origin/{branch}")
        if remote_ref:
            return remote_ref
    head = git_ref(root, "HEAD")
    require(head, "Cannot determine a base revision")
    return head


def split_z(data):
    return [part for part in data.split(b"\0") if part]


def changed_paths(root, base):
    tracked = split_z(git_bytes(root, "diff", "--name-only", "-z", "--no-renames", base, "--"))
    untracked = split_z(git_bytes(root, "ls-files", "--others", "--exclude-standard", "-z"))
    paths = {os.fsdecode(item) for item in tracked + untracked}
    return sorted(paths)


def originals_for(originals, key):
    """Return the exact retained bytes for a hash, if present."""
    base = Path(originals) / key
    candidates = []
    if base.is_file():
        candidates.append(base)
    elif base.is_dir():
        candidates.extend(path for path in base.rglob("*") if path.is_file())
    for path in sorted(candidates):
        data = path.read_bytes()
        if content_id(data) == key:
            return data
    return None


def record_source(record_path):
    data = read_json(record_path)
    source = data.get("source") if isinstance(data, dict) else None
    return source if isinstance(source, str) else None


def markers_in_doc(path):
    for row in path.read_text(encoding="utf-8").splitlines():
        match = MARKER.fullmatch(row)
        if match:
            yield match.group(1)


def marker_blocks(path_or_text):
    """Return marker line -> quoted block text for a path or document text."""
    if isinstance(path_or_text, Path):
        rows = path_or_text.read_text(encoding="utf-8").splitlines()
    else:
        rows = path_or_text.splitlines()
    blocks = {}
    for index, row in enumerate(rows):
        match = MARKER.fullmatch(row)
        if not match:
            continue
        quoted = read_quote(rows, index + 1)
        end = index + 1 + (len(quoted) + 2 if quoted is not None else 0)
        blocks[row] = "\n".join(rows[index:end])
    return blocks


def base_marker_blocks(root, base, rel):
    try:
        text = git(root, "show", f"{base}:{rel}", text=False).stdout.decode("utf-8")
    except (CheckError, UnicodeDecodeError):
        return {}
    return marker_blocks(text)


def changed_source_requirements(root, changes, base):
    """Return the hashes that this batch must verify against originals.

    A marker inherited unchanged from the batch base does not need its original
    again.  A new or edited quotation does, as does any new or modified receipt.
    """
    required = {}
    for rel in changes:
        path = root / rel
        if rel.startswith(RECORD_DIR + "/") and rel.endswith(".json") and path.is_file():
            key = record_source(path)
            if key:
                required[key] = f"new or modified receipt {rel}"
        if rel.endswith(".md") and PurePosixPath(rel).parts[0] in DOC_DIRS and path.is_file():
            current = marker_blocks(path)
            previous = base_marker_blocks(root, base, rel)
            for marker, block in current.items():
                if previous.get(marker) == block:
                    continue
                key = MARKER.fullmatch(marker).group(1)
                required.setdefault(key, f"changed quotation {marker} in {rel}")
    # A changed receipt points at a target that may itself be unchanged; the
    # receipt is enough to require the bytes.
    return required


def audit_staged(root, expected=None):
    raw = split_z(git_bytes(root, "diff", "--cached", "--raw", "-z", "--no-renames"))
    staged = set()
    index = 0
    while index < len(raw):
        header = raw[index].decode("utf-8", "surrogateescape")
        index += 1
        require(header.startswith(":"), "Unexpected git diff --raw output")
        require(index < len(raw), "Incomplete git diff --raw output")
        path = raw[index].decode("utf-8", "surrogateescape")
        index += 1
        fields = header[1:].split()
        require(len(fields) >= 5, f"Unexpected git diff --raw header: {header}")
        old_mode, new_mode, _old_sha, _new_sha, status = fields[:5]
        require("120000" not in {old_mode, new_mode},
                f"Refusing staged symlink: {path}")
        require("160000" not in {old_mode, new_mode},
                f"Refusing staged submodule: {path}")
        require(status[0] in {"A", "C", "D", "M", "R", "T", "U", "X", "B"},
                f"Refusing unusual staged status {status!r}: {path}")
        if status[0] in {"U", "X", "B"}:
            fail(f"Refusing unresolved or unmerged staged path: {path}")
        pure = PurePosixPath(path)
        allowed = (
            path in ROOT_DOCS
            or (len(pure.parts) >= 2 and pure.parts[0] in DOC_DIRS
                and pure.suffix == ".md"
                and (pure.parts[0] != "branches" or path in BRANCH_FILES))
            or (len(pure.parts) == 2 and pure.parts[0] == RECORD_DIR
                and pure.suffix == ".json")
        )
        require(allowed, WHITELIST_ERROR + path)
        staged.add(path)

    if expected is not None:
        missing = set(expected) - staged
        extra = staged - set(expected)
        require(not missing, f"Expected paths were not staged: {sorted(missing)}")
        require(not extra, f"Unexpected staged paths: {sorted(extra)}")

    for path in staged:
        filesystem_path = root / path
        if filesystem_path.exists():
            require(not filesystem_path.is_symlink(), f"Refusing staged symlink: {path}")
    return sorted(staged)


def batch_mode(root, originals, explicit_base, do_fetch, expected):
    originals = Path(originals).resolve()
    require(originals.is_dir(), f"Originals directory not found: {originals}")

    # Structural pass first so malformed receipts fail early.
    records = sorted((root / RECORD_DIR).glob("*.json"))
    require(records, "No receipts in records/")
    marker_owner = {}
    for record_path in records:
        structural_record(root, record_path, marker_owner)
    scan_doc_markers(root, marker_owner)

    base = current_base(root, explicit_base, do_fetch)
    changes = changed_paths(root, base)
    required = changed_source_requirements(root, changes, base)

    verified = set()
    for record_path in records:
        record = read_json(record_path)
        key = record["source"]
        data = originals_for(originals, key)
        if data is None:
            if key in required:
                fail(f"Missing original {key} ({required[key]})")
            continue
        verify_record(root, data, record_path)
        verified.add(key)

    for key, reason in sorted(required.items()):
        require(key in verified, f"Missing original {key} ({reason})")

    staged = audit_staged(root, expected)
    links = check_links(root)
    print(f"batch: OK (base {base[:12]}, {len(changes)} changed path(s), "
          f"{len(staged)} staged path(s), {len(verified)} source(s) byte-verified, "
          f"{links} relative link(s))")
    if verified:
        print("Byte-verified sources:")
        for key in sorted(verified):
            print(f"  {key}")
    else:
        print("Byte-verified sources: none (structural checks only)")
    return base, changes, verified


# ---------------------------------------------------------------------------
# CLI

def parser():
    p = argparse.ArgumentParser(description="Postplatonism deterministic checks")
    sub = p.add_subparsers(dest="mode", required=True)

    repo = sub.add_parser("repo", help="structural checks; no originals needed")
    repo.add_argument("--repo", default=".", help="repository root (default: .)")

    batch = sub.add_parser("batch", help="batch checks against retained originals")
    batch.add_argument("--repo", default=".", help="repository root (default: .)")
    batch.add_argument("--originals", required=True, help="retained-originals directory")
    batch.add_argument("--base", default=None, help="fetched base revision (default: upstream)")
    batch.add_argument("--no-fetch", action="store_true", help="do not fetch before choosing the base")
    batch.add_argument("--expected", action="append", default=None,
                       help="exact path expected in the index; repeat for each path")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    root = Path(args.repo).resolve()
    require(root.is_dir(), f"Repository root not found: {root}")
    try:
        if args.mode == "repo":
            repo_mode(root)
        else:
            expected = args.expected if args.expected is not None else None
            batch_mode(root, args.originals, args.base, not args.no_fetch, expected)
    except (CheckError, ValueError, OSError) as exc:
        print(f"check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
