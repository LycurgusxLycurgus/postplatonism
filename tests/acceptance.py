"""Acceptance tests for the Postplatonism v1 workflow.

Run from the repository root:

    python tests/acceptance.py

The tests use temporary clones and a temporary bare Git remote.  They never
touch the live inbox or the configured GitHub remote.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
PASSED = []


def run(args, cwd=None, env=None, check=True):
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    result = subprocess.run(
        [str(arg) for arg in args],
        cwd=cwd,
        env=full_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"command failed ({result.returncode}): {' '.join(map(str, args))}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def git(repo, *args, check=True):
    return run(["git", "-C", str(repo), *args], check=check)


def git_out(repo, *args):
    return git(repo, *args).stdout.strip()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clone_template(destination: Path):
    ignored = shutil.ignore_patterns(".git", "tests", "__pycache__", "*.pyc")
    shutil.copytree(ROOT, destination, ignore=ignored)
    git(destination, "init", "-b", "main")
    git(destination, "config", "user.name", "Postplatonism Test")
    git(destination, "config", "user.email", "test@example.invalid")
    git(destination, "add", ".")
    git(destination, "commit", "-m", "seed: v1 test template")


class Env:
    def __init__(self, root: Path):
        self.root = root
        self.remote = root / "remote.git"
        self.seed = root / "seed"
        self.external = root / "external"
        self.inbox = self.external / "inbox"
        self.incoming = self.inbox / "incoming"
        self.originals = self.inbox / "originals"
        self.incoming.mkdir(parents=True)
        self.originals.mkdir(parents=True)

        clone_template(self.seed)
        run(["git", "init", "--bare", "--initial-branch=main", str(self.remote)])
        git(self.seed, "remote", "add", "origin", str(self.remote))
        git(self.seed, "push", "-u", "origin", "main")
        self.initial_count = int(git_out(self.remote, "rev-list", "--count", "refs/heads/main"))

    def clone(self, name="work"):
        destination = self.root / name
        run(["git", "clone", str(self.remote), str(destination)])
        git(destination, "config", "user.name", "Postplatonism Inbox")
        git(destination, "config", "user.email", "inbox@example.invalid")
        return destination

    def begin(self, clone):
        result = run([
            PY, clone / "inbox.py", "begin",
            "--repo", clone,
            "--inbox", self.inbox,
            "--branch", "main",
        ], cwd=self.root)
        journal = self.journal()
        assert journal["status"] == "editing", result.stdout
        return journal

    def journal(self):
        return json.loads((self.inbox / "batch-journal.json").read_text(encoding="utf-8"))

    def publish(self, clone, message="test batch", env=None, paths=None):
        journal = self.journal()
        if paths is None:
            paths = self.changed_paths(clone)
        args = [
            PY, clone / "inbox.py", "publish",
            "--repo", clone,
            "--inbox", self.inbox,
            "--batch", journal["batch"],
            "--message", message,
        ]
        for path in paths:
            args.extend(["--paths", path])
        return run(args, cwd=self.root, env=env, check=False)

    def changed_paths(self, clone):
        tracked = git(clone, "diff", "--name-only", "--no-renames", "HEAD", "--").stdout
        untracked = git(clone, "ls-files", "--others", "--exclude-standard").stdout
        return sorted({line.strip() for line in (tracked + "\n" + untracked).splitlines()
                       if line.strip()})

    def remote_has(self, path):
        result = git(self.remote, "cat-file", "-e", f"refs/heads/main:{path}", check=False)
        return result.returncode == 0

    def remote_read(self, path):
        return git_out(self.remote, "show", f"refs/heads/main:{path}")

    def remote_count(self):
        return int(git_out(self.remote, "rev-list", "--count", "refs/heads/main"))


@contextmanager
def environment():
    with tempfile.TemporaryDirectory(prefix="postplatonism-acceptance-") as temp:
        yield Env(Path(temp))


def write_source(env, name, text):
    path = env.incoming / name
    path.write_bytes(text.encode("utf-8"))
    return path, text.encode("utf-8")


def source_lines(data: bytes):
    return data.decode("utf-8-sig").splitlines()


def marker(key, a, b):
    return f"<!-- source {key} L{a}-L{b} -->"


def quote(data: bytes, a, b):
    lines = source_lines(data)[a - 1:b]
    longest = max((len(run) for line in lines for run in re.findall(r"`+", line)), default=0)
    fence = "`" * max(3, longest + 1)
    return "\n".join([fence + "text", *lines, fence])


SEED_KEY = "7da8437130fd14adad7a5ab736336e63ff156250b1babffc6d797cc4d7e26ae3"


def quoted_lines(path, key, a, b):
    rows = path.read_text(encoding="utf-8").splitlines()
    marker_line = marker(key, a, b)
    start = rows.index(marker_line) + 2  # skip the opening fence
    return rows[start:start + (b - a + 1)]


def seed_original(clone):
    """Rebuild the supplied seed from the exact quotations, byte for byte."""
    eu = clone / "notes" / "eu-reification.md"
    logic = clone / "notes" / "logic-primitives.md"
    lines = ["", ""]
    lines.extend(quoted_lines(eu, SEED_KEY, 3, 17))
    lines.extend(quoted_lines(eu, SEED_KEY, 18, 26))
    lines.append("")
    lines.extend(quoted_lines(logic, SEED_KEY, 28, 34))
    data = "\r\n".join(lines).encode("utf-8")
    assert sha(data) == SEED_KEY, sha(data)
    return data


def write_note(clone, relative, text):
    path = clone / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_receipt(clone, key, passages):
    path = clone / "records" / f"{key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source": key, "passages": passages}, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def read_receipt(clone, key):
    return json.loads((clone / "records" / f"{key}.json").read_text(encoding="utf-8"))


def check_batch(clone, env, extra=None):
    args = [
        PY, clone / "check.py", "batch",
        "--repo", clone,
        "--originals", env.originals,
        "--base", "HEAD",
        "--no-fetch",
    ]
    if extra:
        args.extend(extra)
    return run(args, cwd=clone, check=False)


def valid_batch(env, clone, source_name="note.txt", text="Alpha beta gamma.\nSecond source line.\n"):
    _, data = write_source(env, source_name, text)
    key = sha(data)
    env.begin(clone)
    return key, data


def test_open_repo():
    result = run([PY, ROOT / "check.py", "repo"], cwd=ROOT)
    assert "repo: OK" in result.stdout
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    index = (ROOT / "INDEX.md").read_text(encoding="utf-8")
    epistemology = (ROOT / "branches" / "epistemology.md").read_text(encoding="utf-8")
    logic = (ROOT / "branches" / "logic.md").read_text(encoding="utf-8")
    unplaced = (ROOT / "notes" / "unplaced.md").read_text(encoding="utf-8")
    assert "**Corregibilism**" in readme
    assert "**Fallibilism** (epistemic & sophic)" in readme
    for connector in ("*explains*", "*grounds*", "*yields*"):
        assert connector in readme, connector
    assert "→" not in readme
    assert "Access limitation & Resource limitation" in readme
    assert "| Logic (logo-isagoge) | Reification and formalization" in readme
    assert "[Theories, subsystems, and source notes](INDEX.md)" in readme
    assert "Postplatonism is a philosophical system being built branch by branch" in index
    assert "to correct is to understand and to understand is to transform" in index
    assert [row for row in index.splitlines() if row.startswith("## ")] == [
        "## General",
        "## Ontology (monadology)",
        "## Epistemology (logo-zetesis)",
        "## Axiology (ode-to-the-goat)",
        "## Logic (logo-isagoge)",
    ]
    assert "notes/unplaced.md" in index
    assert "map.html" in index
    assert "Epistemic fallibilism" in index
    assert "Sophic fallibilism (Sophofallibilism)" in index
    assert "Epsilon" not in index
    assert "eu-reification" not in index
    assert "## Unplaced" not in index
    for required in [
        "eu-reification", "synoptic-reification", "Primitive vocabulary",
        "**Status:** Working", "notes/eu-reification.md", "notes/logic-primitives.md",
    ]:
        assert required in logic, required
    for required in [
        "### Epsilon", "**Also called:** Catallaxy", "Ephexis", "Metamorphosis",
        "Archeology games [?]", "Agora games [?]",
        "Ephexis epsilon", "Metamorphosis epsilon",
    ]:
        assert required in epistemology, required
    for branch_name in ("ontology", "epistemology", "axiology", "logic"):
        text = (ROOT / "branches" / f"{branch_name}.md").read_text(encoding="utf-8")
        for row in text.splitlines():
            if row.startswith("**Status:**"):
                assert row.split("**Status:**", 1)[1].strip() in (
                    "Working", "Draft", "Finished", "Superseded"), row
    assert "intake utility" in unplaced
    assert "Epsilon" not in index
    assert (ROOT / "map.html").is_file()
    PASSED.append("open repository before intake")


def test_mixed_note():
    with environment() as env:
        clone = env.clone()
        text = (
            "Rename: Catallaxy is now Epsilon.\n"
            "Possible breakthrough: archeology games may be synoptic reifications.\n"
            "Unplaced thought: keep a note on goat-like exploration.\n"
        )
        _, data = write_source(env, "mixed.txt", text)
        key = sha(data)
        env.begin(clone)
        note = f"""# Mixed note

## Rename

The old name Catallaxy now finds [Epsilon](../branches/epistemology.md#epsilon). This is an explicit author rename.

{marker(key, 1, 1)}
{quote(data, 1, 1)}

## Possible breakthrough

Working note only. This is not adopted as a theory.

{marker(key, 2, 2)}
{quote(data, 2, 2)}

## Unplaced

The home of this thought is not settled.

{marker(key, 3, 3)}
{quote(data, 3, 3)}
"""
        write_note(clone, "notes/mixed.md", note)
        write_receipt(clone, key, [
            {"start": 1, "end": 1, "state": "adopted", "target": "notes/mixed.md"},
            {"start": 2, "end": 2, "state": "working", "target": "notes/mixed.md"},
            {"start": 3, "end": 3, "state": "unplaced", "target": "notes/mixed.md"},
        ])
        unplaced_path = clone / "notes" / "unplaced.md"
        unplaced_text = unplaced_path.read_text(encoding="utf-8")
        unplaced_text += (
            "\n- [Mixed note — unplaced thought](mixed.md#unplaced)\n"
        )
        unplaced_path.write_text(unplaced_text, encoding="utf-8", newline="\n")

        result = env.publish(clone, "mixed note")
        assert result.returncode == 0, result.stderr + result.stdout
        assert not list(env.incoming.iterdir())
        assert env.remote_has(f"records/{key}.json")
        remote_unplaced = env.remote_read("notes/unplaced.md")
        assert "mixed.md#unplaced" in remote_unplaced
        remote_note = env.remote_read("notes/mixed.md")
        assert "Catallaxy now finds [Epsilon]" in remote_note
        assert "Working note only" in remote_note
        assert "Unplaced" in remote_note
        assert env.journal()["status"] == "done"
        PASSED.append("mixed note: rename, possible breakthrough, unplaced")


def test_quote_and_staging_defects():
    with environment() as env:
        clone = env.clone()
        key, data = valid_batch(env, clone)
        note_path = clone / "notes" / "defects.md"
        note = f"""# Defects

{marker(key, 1, 2)}
{quote(data, 1, 2)}
"""
        write_note(clone, "notes/defects.md", note)
        write_receipt(clone, key, [
            {"start": 1, "end": 2, "state": "working", "target": "notes/defects.md"},
        ])
        good = check_batch(clone, env)
        assert good.returncode == 0, good.stderr
        commits = env.remote_count()

        altered = note.replace("beta", "delta")
        write_note(clone, "notes/defects.md", altered)
        result = check_batch(clone, env)
        assert result.returncode != 0
        assert "Quote changed" in (result.stderr + result.stdout)

        write_note(clone, "notes/defects.md", f"""# Defects

{marker(key, 1, 1)}
{quote(data, 1, 1)}
""")
        write_receipt(clone, key, [
            {"start": 1, "end": 1, "state": "working", "target": "notes/defects.md"},
        ])
        result = check_batch(clone, env)
        assert result.returncode != 0
        assert "Missing source lines" in (result.stderr + result.stdout)

        write_note(clone, "notes/defects.md", note)
        write_receipt(clone, key, [
            {"start": 1, "end": 2, "state": "working", "target": "notes/defects.md"},
        ])
        (clone / "evil.py").write_text("raise SystemExit('unrelated')\n", encoding="utf-8")
        git(clone, "add", "evil.py")
        result = check_batch(clone, env)
        assert result.returncode != 0
        assert "whitelist" in (result.stderr + result.stdout)

        git(clone, "reset", "--", "evil.py")
        (clone / "evil.py").unlink()
        write_note(clone, "notes/defects.md", "# Defects\n\nA note with no receipt marker.\n")
        (clone / "records" / f"{key}.json").unlink()
        result = env.publish(clone, "missing receipt")
        assert result.returncode != 0
        assert "Missing receipt" in (result.stderr + result.stdout)
        assert env.remote_count() == commits
        assert (env.inbox / "batch-journal.json").is_file()
        PASSED.append("altered quote, omitted line, staged code and missing receipt each fail")


def test_disconnected_remote_retry():
    with environment() as env:
        clone = env.clone()
        key, data = valid_batch(env, clone, text="Retry source.\nBody.\n")
        write_note(clone, "notes/retry.md", f"""# Retry

{marker(key, 1, 2)}
{quote(data, 1, 2)}
""")
        write_receipt(clone, key, [
            {"start": 1, "end": 2, "state": "working", "target": "notes/retry.md"},
        ])
        original = env.incoming / "note.txt"
        assert original.is_file()

        offline = env.root / "remote.offline"
        os.replace(env.remote, offline)
        result = env.publish(clone, "retry")
        assert result.returncode != 0
        assert original.is_file(), "incoming source must survive a failed push"
        assert any((env.originals / key).iterdir()), "retained original must survive"

        os.replace(offline, env.remote)
        result = env.publish(clone, "retry")
        assert result.returncode == 0, result.stderr + result.stdout
        assert not original.exists()
        assert env.remote_has(f"records/{key}.json")
        assert env.remote_count() == env.initial_count + 1
        assert env.journal()["status"] == "done"
        PASSED.append("disconnected remote, retry publishes once and empties verified source")


def test_lost_push_response():
    with environment() as env:
        clone = env.clone()
        key, data = valid_batch(env, clone, text="Lost response source.\nLine two.\n")
        write_note(clone, "notes/lost.md", f"""# Lost response

{marker(key, 1, 2)}
{quote(data, 1, 2)}
""")
        write_receipt(clone, key, [
            {"start": 1, "end": 2, "state": "working", "target": "notes/lost.md"},
        ])
        original = env.incoming / "note.txt"
        result = env.publish(clone, "lost response",
                             env={"POSTPLATONISM_TEST_LOST_PUSH_RESPONSE": "1"})
        assert result.returncode != 0
        assert original.is_file()
        assert env.remote_has(f"records/{key}.json")
        published_count = env.remote_count()

        result = env.publish(clone, "lost response")
        assert result.returncode == 0, result.stderr + result.stdout
        assert not original.exists()
        assert env.remote_has(f"records/{key}.json")
        assert env.remote_count() == published_count, "retry must not add a duplicate commit"
        assert env.journal()["status"] == "done"
        PASSED.append("lost push response retry uses fetched remote and avoids duplicates")


def test_new_and_changed_inputs_survive():
    with environment() as env:
        clone = env.clone()
        source = "Original line one.\nOriginal line two.\n"
        write_source(env, "note.txt", source)
        data = source.encode("utf-8")
        key = sha(data)
        env.begin(clone)
        write_note(clone, "notes/changed.md", f"""# Changed

{marker(key, 1, 2)}
{quote(data, 1, 2)}
""")
        write_receipt(clone, key, [
            {"start": 1, "end": 2, "state": "working", "target": "notes/changed.md"},
        ])

        changed = "Changed after the snapshot.\n"
        (env.incoming / "note.txt").write_text(changed, encoding="utf-8")
        (env.incoming / "late.txt").write_text("Late arrival.\n", encoding="utf-8")

        result = env.publish(clone, "changed inputs")
        assert result.returncode == 0, result.stderr + result.stdout
        assert (env.incoming / "note.txt").read_text(encoding="utf-8") == changed
        assert (env.incoming / "late.txt").read_text(encoding="utf-8") == "Late arrival.\n"
        assert env.remote_has(f"records/{key}.json")
        assert (env.originals / key).is_dir()
        journal = env.journal()
        outcomes = {source["name"]: source["outcome"] for source in journal["sources"]}
        assert outcomes["note.txt"] == "changed-since-snapshot"
        PASSED.append("new and changed inputs remain for a later run")


def test_duplicate_sources():
    with environment() as env:
        clone = env.clone()
        text = "A duplicate source.\n"
        data = text.encode("utf-8")
        key = sha(data)
        write_source(env, "dup-a.txt", text)
        write_source(env, "dup-b.txt", text)
        env.begin(clone)
        write_note(clone, "notes/duplicate.md", f"""# Duplicate

{marker(key, 1, 1)}
{quote(data, 1, 1)}
""")
        write_receipt(clone, key, [
            {"start": 1, "end": 1, "state": "working", "target": "notes/duplicate.md"},
        ])
        result = env.publish(clone, "duplicate source")
        assert result.returncode == 0, result.stderr + result.stdout
        assert not list(env.incoming.iterdir())
        assert env.remote_has(f"records/{key}.json")
        retained = sorted(path.name for path in (env.originals / key).iterdir())
        assert retained == ["dup-a.txt", "dup-b.txt"]
        assert env.journal()["status"] == "done"
        PASSED.append("duplicate source snapshots finalize independently with one receipt")


def test_implementation_advanced_first():
    with environment() as env:
        inbox_clone = env.clone("inbox-work")
        implementation_clone = env.clone("implementation-work")
        key, data = valid_batch(env, inbox_clone, text="Concurrent source.\nBody.\n")
        write_note(inbox_clone, "notes/concurrent.md", f"""# Concurrent

{marker(key, 1, 2)}
{quote(data, 1, 2)}
""")
        write_receipt(inbox_clone, key, [
            {"start": 1, "end": 2, "state": "working", "target": "notes/concurrent.md"},
        ])

        check_py = implementation_clone / "check.py"
        check_py.write_text(check_py.read_text(encoding="utf-8")
                            + "\n# implementation marker: preserved\n",
                            encoding="utf-8", newline="\n")
        git(implementation_clone, "add", "check.py")
        git(implementation_clone, "commit", "-m", "implement: marker")
        git(implementation_clone, "push", "origin", "main")
        implementation_tip = git_out(implementation_clone, "rev-parse", "HEAD")
        assert implementation_tip

        result = env.publish(inbox_clone, "concurrent content")
        assert result.returncode == 0, result.stderr + result.stdout
        assert env.remote_has(f"records/{key}.json")
        assert "implementation marker: preserved" in env.remote_read("check.py")
        assert env.remote_has("notes/concurrent.md")
        PASSED.append("content run preserves an implementation change and rechecks after rebase")


def test_supersede_working_theory():
    with environment() as env:
        clone = env.clone()
        old_text = "Theory X: old formulation.\n"
        _, old_data = write_source(env, "old.txt", old_text)
        old_key = sha(old_data)
        env.begin(clone)
        old_note = f"""# Theory X

Working formulation.

{marker(old_key, 1, 1)}
{quote(old_data, 1, 1)}
"""
        write_note(clone, "notes/theory-x.md", old_note)
        write_receipt(clone, old_key, [
            {"start": 1, "end": 1, "state": "working", "target": "notes/theory-x.md"},
        ])
        result = env.publish(clone, "theory x working")
        assert result.returncode == 0, result.stderr + result.stdout

        new_text = "Theory X: new formulation.\n"
        _, new_data = write_source(env, "new.txt", new_text)
        new_key = sha(new_data)
        env.begin(clone)

        write_note(clone, "archive/theory-x-v1.md", f"""# Theory X (superseded working formulation)

Retained for retrieval. Superseded by [the current working formulation](../notes/theory-x.md).

{marker(old_key, 1, 1)}
{quote(old_data, 1, 1)}
""")
        write_note(clone, "notes/theory-x.md", f"""# Theory X

Current working formulation. Still provisional; no finished document exists.

{marker(new_key, 1, 1)}
{quote(new_data, 1, 1)}

Superseded formulation: [archive/theory-x-v1.md](../archive/theory-x-v1.md)
""")
        write_receipt(clone, old_key, [
            {"start": 1, "end": 1, "state": "superseded", "target": "archive/theory-x-v1.md"},
        ])
        write_receipt(clone, new_key, [
            {"start": 1, "end": 1, "state": "working", "target": "notes/theory-x.md"},
        ])

        result = env.publish(clone, "theory x replacement")
        assert result.returncode == 0, result.stderr + result.stdout
        archive = env.remote_read("archive/theory-x-v1.md")
        current = env.remote_read("notes/theory-x.md")
        assert old_text.strip() in archive
        assert new_text.strip() in current
        assert "old formulation" not in current
        assert "Still provisional" in current
        assert "superseded" in env.remote_read(f"records/{old_key}.json")
        assert "Theory X" not in env.remote_read("INDEX.md")
        current_lower = current.lower()
        assert "status: finished" not in current_lower
        assert "finished theory" not in current_lower
        PASSED.append("superseded working theory stays retrievable with no false final status")


def test_issue_1_append_to_seeded_document():
    with environment() as env:
        clone = env.clone()
        assert not (env.originals / SEED_KEY).exists(), "seed original must not be pre-retained"
        text = "An appended quotation for the seeded document.\n"
        _, data = write_source(env, "append.txt", text)
        key = sha(data)
        env.begin(clone)

        note_path = clone / "notes" / "eu-reification.md"
        seeded = note_path.read_text(encoding="utf-8")
        appended = seeded + (
            "\n\n## Appended passage\n\n"
            + marker(key, 1, 1) + "\n"
            + quote(data, 1, 1) + "\n"
        )
        note_path.write_text(appended, encoding="utf-8", newline="\n")
        write_receipt(clone, key, [
            {"start": 1, "end": 1, "state": "working", "target": "notes/eu-reification.md"},
        ])

        good = check_batch(clone, env)
        assert good.returncode == 0, good.stderr + good.stdout

        altered = appended.replace(
            "caloric-low-cost easy-frictionless stories", "cheap stories")
        assert altered != appended
        note_path.write_text(altered, encoding="utf-8", newline="\n")
        bad = check_batch(clone, env)
        assert bad.returncode != 0
        output = bad.stderr + bad.stdout
        assert "Missing original" in output and SEED_KEY in output, output

        note_path.write_text(appended, encoding="utf-8", newline="\n")
        result = env.publish(
            clone, "append seeded document",
            paths=["notes/eu-reification.md", f"records/{key}.json"],
        )
        assert result.returncode == 0, result.stderr + result.stdout
        remote_note = env.remote_read("notes/eu-reification.md")
        assert "An appended quotation" in remote_note
        assert env.remote_has(f"records/{key}.json")
        assert env.journal()["status"] == "done"
        PASSED.append("issue #1: append verifies only the new quotation; editing an old one requires its original")


def test_issue_2_explicit_batch_paths():
    with environment() as env:
        clone = env.clone()
        key, data = valid_batch(env, clone, source_name="selected.txt",
                                text="Selected source line.\n")
        selected_note = "notes/selected.md"
        write_note(clone, selected_note, f"""# Selected

{marker(key, 1, 1)}
{quote(data, 1, 1)}
""")
        write_receipt(clone, key, [
            {"start": 1, "end": 1, "state": "working", "target": selected_note},
        ])
        write_note(clone, "notes/unrelated-draft.md", "# Unrelated draft\n\nNot part of this batch.\n")
        (clone / "evil.py").write_text("raise SystemExit('no')\n", encoding="utf-8")

        before = env.remote_count()
        rejected = env.publish(
            clone, "selected batch",
            paths=[selected_note, f"records/{key}.json", "evil.py"],
        )
        assert rejected.returncode != 0
        assert "whitelist" in (rejected.stderr + rejected.stdout)
        assert env.remote_count() == before
        git(clone, "reset", "--", "evil.py")
        (clone / "evil.py").unlink()

        result = env.publish(
            clone, "selected batch",
            paths=[selected_note, f"records/{key}.json"],
        )
        assert result.returncode == 0, result.stderr + result.stdout
        assert env.remote_has(selected_note)
        assert not env.remote_has("notes/unrelated-draft.md")
        assert (clone / "notes" / "unrelated-draft.md").is_file()
        assert env.journal()["paths"] == sorted([selected_note, f"records/{key}.json"])
        assert env.remote_count() == before + 1
        (clone / "notes" / "unrelated-draft.md").unlink()

        key2, data2 = valid_batch(env, clone, source_name="staged.txt",
                                  text="Staged source line.\n")
        staged_note = "notes/staged.md"
        write_note(clone, staged_note, f"""# Staged

{marker(key2, 1, 1)}
{quote(data2, 1, 1)}
""")
        write_receipt(clone, key2, [
            {"start": 1, "end": 1, "state": "working", "target": staged_note},
        ])
        git(clone, "add", "--", staged_note, f"records/{key2}.json")
        write_note(clone, "notes/unrelated-draft-2.md", "# Another draft\n\nStill unrelated.\n")

        journal = env.journal()
        result = run([
            PY, clone / "inbox.py", "publish",
            "--repo", clone,
            "--inbox", env.inbox,
            "--batch", journal["batch"],
            "--message", "staged batch",
        ], cwd=env.root, check=False)
        assert result.returncode == 0, result.stderr + result.stdout
        assert env.remote_has(staged_note)
        assert env.remote_has(f"records/{key2}.json")
        assert not env.remote_has("notes/unrelated-draft-2.md")
        assert (clone / "notes" / "unrelated-draft-2.md").is_file()
        PASSED.append("issue #2: publish commits only the explicit or separately staged batch paths")


def test_issue_3_actual_original_reimport():
    with environment() as env:
        clone = env.clone()
        data = seed_original(clone)
        incoming = env.incoming / "synoptic_eureification_p1.5.txt"
        incoming.write_bytes(data)
        journal = env.begin(clone)
        source = journal["sources"][0]
        assert source["hash"] == SEED_KEY
        assert source["already_imported"] is True

        before = env.remote_count()
        original_records = git_out(env.remote, "ls-tree", "-r", "--name-only",
                                   "refs/heads/main", "records").splitlines()
        result = env.publish(clone, "reimport seed", paths=[])
        assert result.returncode == 0, result.stderr + result.stdout
        assert env.remote_count() == before
        records = git_out(env.remote, "ls-tree", "-r", "--name-only",
                          "refs/heads/main", "records").splitlines()
        assert f"records/{SEED_KEY}.json" in original_records
        assert records == original_records
        receipt = json.loads(env.remote_read(f"records/{SEED_KEY}.json"))
        assert len(receipt["passages"]) == 3
        assert not list(env.incoming.iterdir())
        assert env.journal()["status"] == "done"
        PASSED.append("issue #3: resubmitting the actual seed original creates no second receipt")


def test_branch_index_publishing():
    with environment() as env:
        clone = env.clone()
        key, data = valid_batch(env, clone, source_name="branch.txt",
                                text="A branch-index working entry.\n")
        unique = "Temporary branch wording 7Q"
        entry = f"""### {unique}
<a id="temporary-branch-entry"></a>
Working note added by intake. This wording must appear in the map without editing HTML.

**Status:** Working

{marker(key, 1, 1)}
{quote(data, 1, 1)}

"""
        branch_path = clone / "branches" / "logic.md"
        branch = branch_path.read_text(encoding="utf-8")
        branch_path.write_text(branch.replace("## Game-systems", entry + "## Game-systems"),
                               encoding="utf-8", newline="\n")
        write_receipt(clone, key, [
            {"start": 1, "end": 1, "state": "working", "target": "branches/logic.md"},
        ])
        result = env.publish(clone, "branch entry",
                             paths=["branches/logic.md", f"records/{key}.json"])
        assert result.returncode == 0, result.stderr + result.stdout
        remote_branch = env.remote_read("branches/logic.md")
        assert unique in remote_branch
        assert unique not in env.remote_read("INDEX.md")
        assert unique not in (ROOT / "map.html").read_text(encoding="utf-8")
        assert env.journal()["status"] == "done"
        PASSED.append("branch index publishes as Markdown and remains the map's only entry source")


def test_quotes_are_verbatim_fenced_text():
    with environment() as env:
        clone = env.clone()
        text = "# Heading-like line\n\t- tab-indented item \\n\n> looks like a quote\n```js\nnot code\n"
        key, data = valid_batch(env, clone, source_name="markdownish.txt", text=text)
        block = quote(data, 1, 5)
        assert block.startswith("````text\n") and block.endswith("\n````"), block
        note = f"# Fenced\n\n{marker(key, 1, 5)}\n{block}\n"
        write_note(clone, "notes/fenced.md", note)
        write_receipt(clone, key, [
            {"start": 1, "end": 5, "state": "working", "target": "notes/fenced.md"},
        ])
        good = check_batch(clone, env)
        assert good.returncode == 0, good.stderr + good.stdout

        rows = source_lines(data)
        old_style = f"# Fenced\n\n{marker(key, 1, 5)}\n" + "\n".join("> " + r for r in rows) + "\n"
        write_note(clone, "notes/fenced.md", old_style)
        bad = check_batch(clone, env)
        assert bad.returncode != 0
        assert "fenced text quote" in (bad.stderr + bad.stdout)
        PASSED.append("source passages stay verbatim in fenced text, whatever Markdown they resemble")


def test_status_vocabulary():
    with environment() as env:
        clone = env.clone()
        branch_path = clone / "branches" / "logic.md"
        branch = branch_path.read_text(encoding="utf-8")
        branch_path.write_text(
            branch.replace("**Status:** Working", "**Status:** Working theory; imported and quoted.", 1),
            encoding="utf-8", newline="\n")
        result = run([PY, clone / "check.py", "repo", "--repo", clone], cwd=clone, check=False)
        assert result.returncode != 0, result.stdout
        assert "status must be one of" in (result.stderr + result.stdout)
        PASSED.append("branch status uses one of Working, Draft, Finished, Superseded")


def main():
    tests = [
        test_open_repo,
        test_mixed_note,
        test_quote_and_staging_defects,
        test_disconnected_remote_retry,
        test_lost_push_response,
        test_new_and_changed_inputs_survive,
        test_duplicate_sources,
        test_implementation_advanced_first,
        test_supersede_working_theory,
        test_issue_1_append_to_seeded_document,
        test_issue_2_explicit_batch_paths,
        test_issue_3_actual_original_reimport,
        test_branch_index_publishing,
        test_status_vocabulary,
        test_quotes_are_verbatim_fenced_text,
    ]
    for test in tests:
        print(f"RUN {test.__name__}")
        test()
        print(f"PASS {test.__name__}")
    print()
    print(f"All {len(PASSED)} acceptance cases passed:")
    for item in PASSED:
        print(f"  - {item}")


if __name__ == "__main__":
    main()
